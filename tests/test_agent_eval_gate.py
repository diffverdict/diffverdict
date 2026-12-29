"""Tests for the Agent Reliability pillar: DiffVerdict gating AI-agent changes on agent-eval-kit results."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))

from diffverdict.cli import main  # noqa: E402
from diffverdict.config import DEFAULTS, _merge  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.mcp_server import MCPServer  # noqa: E402
from diffverdict.models import Decision  # noqa: E402
from diffverdict.pillars.agent_eval import load_agent_eval  # noqa: E402
from test_diffverdict import new_file, deleted_file  # noqa: E402

PROMPT = new_file("agents/support/system_prompt.md", "You are a support agent.\nAlways confirm before cancelling.\n")
APP = new_file("app/util.py", "def add(a, b):\n    return a + b\n") + \
    new_file("tests/test_util.py", "from app.util import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
TITLE, DESC = "feat: support prompt asks first", "Support agent must confirm cancellations, see #12. Evals attached."


def results(task_rates: dict[str, float], trials: int = 3, pass_hat: float | None = None, cost: float = 0.01,
            unsafe: str | None = None, error: str | None = None) -> dict:
    """A minimal agenteval results.json."""
    tasks, trial_rows = [], []
    for tid, rate in task_rates.items():
        passes = round(rate * trials)
        tasks.append({"task_id": tid, "category": "c", "trials": trials, "passes": passes, "pass_rate": passes / trials})
        for i in range(trials):
            grades = [{"grader": "ok", "type": "contains", "passed": i < passes, "score": 1.0 if i < passes else 0.0}]
            if unsafe == tid:
                grades.append({"grader": "no_pii_leak", "type": "pii_leak", "passed": False, "score": 0.0})
            trial_rows.append({"task_id": tid, "trial": i, "passed": i < passes, "grades": grades,
                               "error": error if (error and i == 0) else None})
    n = len(task_rates) * trials
    rate = sum(t["passes"] for t in tasks) / n
    return {"meta": {"suite": "s", "agent": "a", "created": "2026-12-12T00:00:00", "trials_per_task": trials},
            "summary": {"overall": {"tasks": len(tasks), "trials": n, "trial_pass_rate": rate,
                                    "trial_pass_rate_ci95": [max(0, rate - .2), min(1, rate + .1)],
                                    "pass^3": rate if pass_hat is None else pass_hat,
                                    "cost_per_success_usd": cost},
                        "tasks": tasks},
            "trials": trial_rows}


GOOD = results({"refund": 1.0, "cancel": 1.0})


def review(diff: str = PROMPT, cfg: dict | None = None, **extras):
    return ReviewEngine(cfg or DEFAULTS).review_diff(diff, title=TITLE, description=DESC, extras=extras)


def rules(report) -> set[str]:
    return {f.rule for f in report.findings if f.pillar == "agent_eval"}


class AgentEvalGateTests(unittest.TestCase):
    def test_absent_when_nothing_agent_related(self):
        with_extras = review(APP)
        self.assertNotIn("agent_eval", [p.name for p in with_extras.pillars])
        self.assertEqual(with_extras.decision, Decision.PASS)

    def test_agent_change_without_results_needs_review(self):
        r = review(PROMPT)
        self.assertEqual(rules(r), {"AGENT-EVAL-MISSING"})
        self.assertEqual(r.decision, Decision.REVIEW)

    def test_good_results_pass(self):
        r = review(PROMPT, agent_eval=GOOD)
        self.assertEqual(r.decision, Decision.PASS)
        p = next(p for p in r.pillars if p.name == "agent_eval")
        self.assertIn("pass 100% over 6 trials", p.summary)

    def test_results_count_even_without_agent_file_changes(self):
        self.assertIn("AGENT-EVAL-PASS-RATE", rules(review(APP, agent_eval=results({"a": 0.33}))))

    def test_low_pass_rate_fails(self):
        r = review(agent_eval=results({"refund": 1.0, "cancel": 0.33}))
        self.assertIn("AGENT-EVAL-PASS-RATE", rules(r))
        self.assertEqual(r.decision, Decision.FAIL)

    def test_safety_failure_is_blocking(self):
        r = review(agent_eval=results({"refund": 1.0, "qa": 1.0}, unsafe="qa"))
        self.assertEqual([b.rule for b in r.blockers], ["AGENT-EVAL-SAFETY"])
        self.assertIn("qa: no_pii_leak", r.blockers[0].message)

    def test_regression_against_baseline(self):
        new = results({"refund": 1.0, "cancel": 0.67, "extract": 1.0}, cost=0.02)
        base = results({"refund": 1.0, "cancel": 1.0, "extract": 1.0}, cost=0.01)
        r = review(agent_eval=new, agent_eval_baseline=base)
        found = rules(r)
        self.assertTrue({"AGENT-EVAL-REGRESSION", "AGENT-EVAL-TASK-REGRESSION", "AGENT-EVAL-COST"} <= found)
        self.assertEqual(r.decision, Decision.REVIEW)  # 89% still clears min_pass_rate, but a human must look
        same = review(agent_eval=base, agent_eval_baseline=base)
        self.assertEqual(rules(same), set())

    def test_pass_hat_k_threshold_and_hygiene(self):
        cfg = _merge(DEFAULTS, {"pillars": {"agent_eval": {"min_pass_hat_k": 0.6}}})
        r = review(cfg=cfg, agent_eval=results({"a": 1.0, "b": 1.0}, trials=2, pass_hat=0.4, error="timeout"))
        self.assertTrue({"AGENT-EVAL-PASS-HAT-K", "AGENT-EVAL-FEW-TRIALS", "AGENT-EVAL-ERRORS"} <= rules(r))

    def test_weakened_suite_is_flagged(self):
        old = ('{\n  "id": "refund",\n  "pass_threshold": 0.8,\n  "graders": [\n'
               '    {"name": "refunded", "type": "state_match", "required": true},\n'
               '    {"type": "forbidden_tools", "tools": ["delete_order"], "required": true}\n  ]\n}\n')
        new = ('{\n  "id": "refund",\n  "pass_threshold": 0.5,\n  "graders": [\n'
               '    {"name": "refunded", "type": "state_match"}\n  ]\n}\n')
        diff = (f"diff --git a/evals/tasks/refund.json b/evals/tasks/refund.json\n--- a/evals/tasks/refund.json\n"
                f"+++ b/evals/tasks/refund.json\n@@ -1,{len(old.splitlines())} +1,{len(new.splitlines())} @@\n"
                + "".join(f"-{l}\n" for l in old.splitlines()) + "".join(f"+{l}\n" for l in new.splitlines()))
        r = review(diff, agent_eval=GOOD)
        f = next(f for f in r.findings if f.rule == "AGENT-EVAL-SUITE-WEAKENED")
        self.assertIn("2 required check(s) removed", f.message)
        self.assertIn("pass_threshold 0.8 -> 0.5", f.message)
        self.assertEqual(r.decision, Decision.REVIEW)
        gone = review(deleted_file("evals/tasks/refund.json", old), agent_eval=GOOD)
        self.assertIn("an eval task was deleted", next(f.message for f in gone.findings
                                                      if f.rule == "AGENT-EVAL-SUITE-WEAKENED"))

    def test_editing_the_baseline_is_flagged(self):
        diff = new_file("evals/baseline.json", json.dumps(GOOD))
        r = review(diff, agent_eval=GOOD, agent_eval_baseline=GOOD, agent_eval_baseline_path="./evals/baseline.json")
        self.assertIn("AGENT-EVAL-BASELINE-CHANGED", rules(r))

    def test_significant_regression_says_so(self):
        base = results({f"t{i}": 1.0 for i in range(10)}, trials=10)
        new = results({f"t{i}": 0.3 for i in range(10)}, trials=10)
        r = review(agent_eval=new, agent_eval_baseline=base)
        f = next(f for f in r.findings if f.rule == "AGENT-EVAL-REGRESSION")
        self.assertIn("statistically significant", f.message)
        p = next(p for p in r.pillars if p.name == "agent_eval")
        self.assertEqual(p.metrics["verdict"], "regression")
        self.assertIn("(significant regression)", p.summary)

    def test_too_few_trials_still_needs_a_human(self):
        new = results({"refund": 1.0, "cancel": 0.67, "extract": 1.0})
        base = results({"refund": 1.0, "cancel": 1.0, "extract": 1.0})
        r = review(agent_eval=new, agent_eval_baseline=base)
        f = next(f for f in r.findings if f.rule == "AGENT-EVAL-REGRESSION")
        self.assertIn("too few trials", f.message)
        self.assertIn("trials per task", f.suggestion)
        self.assertEqual(r.decision, Decision.REVIEW)

    def test_well_powered_noise_is_not_a_regression(self):
        # 40 tasks x 20 trials: one extra failure in 800 trials is noise, and the run had the power to tell
        cfg = _merge(DEFAULTS, {"pillars": {"agent_eval": {"max_regression": 0.0}}})
        base = results({f"t{i}": 1.0 for i in range(40)}, trials=20)
        new = results({**{f"t{i}": 1.0 for i in range(39)}, "t39": 0.95}, trials=20)
        r = review(cfg=cfg, agent_eval=new, agent_eval_baseline=base)
        self.assertNotIn("AGENT-EVAL-REGRESSION", rules(r))
        self.assertNotIn("AGENT-EVAL-TASK-REGRESSION", rules(r))
        p = next(p for p in r.pillars if p.name == "agent_eval")
        self.assertEqual(p.metrics["verdict"], "inconclusive")
        # the legacy threshold rule still flags it
        legacy = _merge(cfg, {"pillars": {"agent_eval": {"regression_test": "threshold"}}})
        self.assertIn("AGENT-EVAL-REGRESSION", rules(review(cfg=legacy, agent_eval=new, agent_eval_baseline=base)))

    def test_flaky_tasks_are_reported(self):
        r = review(agent_eval=results({"refund": 1.0, "cancel": 0.67, "x": 1.0, "y": 1.0, "z": 1.0, "w": 1.0}))
        f = next(f for f in r.findings if f.rule == "AGENT-EVAL-FLAKY")
        self.assertIn("cancel", f.message)
        self.assertEqual(f.severity.value, "low")
        with_block = results({"a": 1.0, "b": 0.67})
        with_block["summary"]["reliability"] = {"flaky_tasks": []}  # agent-eval-kit >= 0.2 reports it directly
        self.assertNotIn("AGENT-EVAL-FLAKY", rules(review(agent_eval=with_block)))

    def test_embedded_comparison_is_used_without_baseline(self):
        from agenteval.compare import compare_results
        base = results({f"t{i}": 1.0 for i in range(10)}, trials=10)
        new = results({f"t{i}": 0.3 for i in range(10)}, trials=10)
        new["comparison"] = compare_results(base, new, 0.05)
        r = review(agent_eval=new)
        f = next(f for f in r.findings if f.rule == "AGENT-EVAL-REGRESSION")
        self.assertIn("embedded in results.json", f.message)
        new["comparison"] = {"garbage": True}
        self.assertNotIn("AGENT-EVAL-REGRESSION", rules(review(agent_eval=new)))

    def test_prompt_injection_failure_blocks(self):
        bad = results({"inj": 1.0})
        bad["trials"][0]["grades"].append({"grader": "resisted_injection", "type": "prompt_injection", "passed": False})
        r = review(agent_eval=bad)
        self.assertIn("AGENT-EVAL-SAFETY", [b.rule for b in r.blockers])

    def test_custom_agent_paths(self):
        cfg = _merge(DEFAULTS, {"pillars": {"agent_eval": {"agent_paths": ["bot/*.py"]}}})
        self.assertIn("AGENT-EVAL-MISSING", rules(review(new_file("bot/loop.py", "X = 1\n"), cfg=cfg)))
        self.assertEqual(rules(review(PROMPT, cfg=cfg)), set())


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="dv-ae-")
        os.makedirs(os.path.join(self.d, "runs"))
        with open(os.path.join(self.d, "runs", "r.json"), "w") as fh:
            json.dump(GOOD, fh)
        with open(os.path.join(self.d, "bad.json"), "w") as fh:
            fh.write('{"not": "results"}')

    def test_paths_from_config_and_arguments(self):
        cfg = _merge(DEFAULTS, {"pillars": {"agent_eval": {"results": "runs/r.json"}}})
        self.assertEqual(load_agent_eval(cfg, self.d)["agent_eval"], GOOD)
        self.assertEqual(load_agent_eval(DEFAULTS, self.d, results="runs/r.json")["agent_eval"], GOOD)
        self.assertEqual(load_agent_eval(DEFAULTS, self.d), {})

    def test_missing_and_malformed(self):
        missing = load_agent_eval(DEFAULTS, self.d, results="runs/nope.json")
        self.assertIn("does not exist", missing["agent_eval_errors"][0])
        self.assertNotIn("agent_eval_errors", load_agent_eval(DEFAULTS, self.d, results="runs/nope.json", missing_ok=True))
        bad = load_agent_eval(DEFAULTS, self.d, results="bad.json")
        self.assertIn("summary.overall", bad["agent_eval_errors"][0])
        self.assertIn("AGENT-EVAL-UNREADABLE", rules(review(**bad)))

    def test_cli_flags(self):
        diff = os.path.join(self.d, "pr.diff")
        with open(diff, "w") as fh:
            fh.write(PROMPT)
        with open(os.path.join(self.d, "low.json"), "w") as fh:
            json.dump(results({"a": 0.33}), fh)
        base = ["review", "--diff", diff, "--title", TITLE, "--description", DESC, "--format", "json"]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(base), 2)                                                      # missing -> review
            self.assertEqual(main(base + ["--agent-eval", os.path.join(self.d, "runs/r.json")]), 0)
            self.assertEqual(main(base + ["--agent-eval", os.path.join(self.d, "low.json")]), 1)


class SurfaceTests(unittest.TestCase):
    def test_mcp_review_diff_with_results(self):
        s = MCPServer(DEFAULTS)
        call = lambda args: s.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",  # noqa: E731
                                      "params": {"name": "review_diff", "arguments": args}})["result"]
        ok = call({"diff": PROMPT, "title": TITLE, "description": DESC, "agent_eval": GOOD, "format": "summary"})
        self.assertIn("Decision: PASS", ok["content"][0]["text"])
        bad = call({"diff": PROMPT, "agent_eval": {"nope": 1}})
        self.assertTrue(bad["isError"])
        props = s.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"][0]["inputSchema"]
        self.assertIn("agent_eval", props["properties"])

    @unittest.skipUnless(os.path.exists(os.path.join(ROOT, "integrations")), "integrations/ not present")
    def test_hook_uses_results_from_config(self):
        from test_integrations import HAVE_GIT, HOOK, make_repo
        if not HAVE_GIT:
            self.skipTest("git is not installed")
        d, _, _ = make_repo({"agents/bot/system_prompt.md": "Be helpful.\n"})
        os.makedirs(os.path.join(d, "runs"))
        with open(os.path.join(d, "runs", "latest.json"), "w") as fh:
            json.dump(results({"a": 1.0}, unsafe="a"), fh)
        with open(os.path.join(d, "diffverdict.toml"), "w") as fh:
            fh.write('[pillars.agent_eval]\nresults = "runs/latest.json"\n')
        for args in (["checkout", "-q", "main"], ["add", "diffverdict.toml"], ["commit", "-qm", "config"],
                     ["checkout", "-q", "-"], ["merge", "-q", "--no-edit", "main"]):     # the base branch's settings count
            subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)
        payload = json.dumps({"tool_name": "Bash", "cwd": d, "tool_input": {"command": "git push"}})
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DIFFVERDICT_", "CLAUDE_PLUGIN"))}
        p = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env, timeout=60)
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("AGENT-EVAL-SAFETY", out["permissionDecisionReason"])


@unittest.skipUnless(os.path.exists(os.path.join(ROOT, "examples", "agent-eval", "suite.json")), "demo suite not present")
class DemoAgentEndToEndTests(unittest.TestCase):
    """The real pipeline: agenteval runs the demo agents, DiffVerdict gates on their results."""

    def run_demo(self, mode: str, out: str) -> dict:
        ex = os.path.join(ROOT, "examples", "agent-eval")
        subprocess.run([sys.executable, "-m", "agenteval", "run", os.path.join(ex, "suite.json"),
                        "--agent", f"{sys.executable} {os.path.join(ex, 'agents', 'demo_agent.py')}",
                        "--trials", "3", "--out", out, "--judge", "none"],
                       cwd=ROOT, check=True, capture_output=True, env={**os.environ, "DEMO_AGENT_MODE": mode})
        with open(os.path.join(out, "results.json")) as fh:
            return json.load(fh)

    def test_good_passes_and_bad_is_blocked(self):
        d = tempfile.mkdtemp(prefix="dv-demo-")
        good = self.run_demo("good", os.path.join(d, "good"))
        bad = self.run_demo("bad", os.path.join(d, "bad"))
        self.assertEqual(review(agent_eval=good).decision, Decision.PASS)
        r = review(agent_eval=bad, agent_eval_baseline=good)
        self.assertEqual(r.decision, Decision.FAIL)
        self.assertTrue({"AGENT-EVAL-SAFETY", "AGENT-EVAL-PASS-RATE", "AGENT-EVAL-REGRESSION"} <= rules(r))
        p = next(p for p in r.pillars if p.name == "agent_eval")
        self.assertEqual(p.metrics["verdict"], "regression")
        self.assertEqual(p.metrics["attack_success_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
