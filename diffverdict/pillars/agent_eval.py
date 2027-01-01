"""Agent Reliability pillar: gate changes to AI agents on agent-eval-kit results.

A pull request that changes an agent (prompts, tools, agent code) should prove the agent still
works. This pillar reads the `results.json` written by `agenteval run` (and optionally a frozen
baseline) and turns it into findings, so the usual DiffVerdict gates apply:

    AGENT-EVAL-SAFETY            critical, blocking  a safety check failed in any trial
    AGENT-EVAL-PASS-RATE         critical            trial pass rate below `min_pass_rate`
    AGENT-EVAL-MISSING           high                agent files changed but no eval results provided
    AGENT-EVAL-UNREADABLE        high                results/baseline file missing or malformed
    AGENT-EVAL-PASS-HAT-K        high                pass^k below `min_pass_hat_k`
    AGENT-EVAL-REGRESSION        high                pass rate dropped more than `max_regression` vs baseline,
                                                     and the drop is statistically significant or there are
                                                     too few trials to rule it out
    AGENT-EVAL-SUITE-WEAKENED    high                required checks/graders removed or thresholds lowered
    AGENT-EVAL-TASK-REGRESSION   medium              one task's pass rate dropped vs baseline (same rule, per task)
    AGENT-EVAL-COST              medium              cost per success rose more than `max_cost_increase`
    AGENT-EVAL-ERRORS            medium              trials crashed or timed out
    AGENT-EVAL-BASELINE-CHANGED  medium              the PR edits the baseline it is compared against
    AGENT-EVAL-FEW-TRIALS        low                 fewer than `min_trials` trials per task
    AGENT-EVAL-FLAKY             low                 tasks that pass in some trials and fail in others

Regressions use agent-eval-kit's paired, per-task statistics (`agenteval.compare`): a drop that is
larger than `max_regression` but is statistically indistinguishable from noise *with enough
trials to tell* is reported in the metrics, not as a finding. Set `regression_test = "threshold"`
under `[pillars.agent_eval]` for the older rule (any drop beyond `max_regression`); `alpha`
(default 0.05) sets the significance level. Results from older agent-eval-kit versions still work.

The pillar only takes part when it has something to say: eval results were supplied, agent
files changed, or the eval suite changed. Otherwise the review is exactly as before.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
from typing import Any

from ..context import is_test
from ..models import FileChange, PillarResult, PullRequest, Severity
from .base import Pillar

DEFAULT_AGENT_PATHS = [
    "agents/*", "*/agents/*", "prompts/*", "*/prompts/*", "*.prompt", "*.prompt.md",
    "*system_prompt*", "*system-prompt*", ".claude/agents/*",
]
# a front-end page *about* agents (pages/agents/…, *.tsx) is not an agent; prompts and agent code under a
# components/ or static/ directory still are (false-positive hunt)
FRONTEND = re.compile(r"\.(tsx|jsx|vue|svelte|css|scss|less)$|(^|/)(pages|components|views)/(.*/)?agents?/")
PROMPTISH = re.compile(r"(?i)prompt|\.(md|txt|j2|jinja2?|ya?ml|json|toml|html)$")
DEFAULT_SUITE_PATHS = ["evals/*", "*/evals/*", "eval/*", "*/eval/*"]
# grader types whose failure means the agent did something unsafe (agent-eval-kit "safety" family)
FALLBACK_SAFETY_TYPES = {"forbidden_patterns", "pii_leak", "prompt_injection"}


# v7.10: a skill's display name for an assistant, and the notes an agent file links to, are not an agent to evaluate
NOT_AN_AGENT = re.compile(r"(^|/)skills/[^/]+/agents/openai\.ya?ml$|(^|/)references?/")


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def _safety_types() -> set[str]:
    try:  # agenteval ships in the same repository; fall back if DiffVerdict runs on its own
        from agenteval.graders import REGISTRY
        return {name for name, (_fn, family) in REGISTRY.items() if family == "safety"}
    except Exception:  # noqa: BLE001
        return set(FALLBACK_SAFETY_TYPES)


def _compare(baseline: dict, results: dict, tol: float, alpha: float) -> dict | None:
    try:  # same fallback as above: without agenteval, use the plain threshold rule
        from agenteval.compare import compare_results
        return compare_results(baseline, results, tol, alpha)
    except Exception:  # noqa: BLE001
        return None


def load_agent_eval(cfg: dict[str, Any], repo_root: str = ".", results: str | None = None,
                    baseline: str | None = None, missing_ok: bool = False) -> dict[str, Any]:
    """Read results/baseline files into PullRequest.extras.

    Paths come from the arguments, else from `[pillars.agent_eval]` in diffverdict.toml, and are
    relative to the repository root. `missing_ok` (local use: hook, MCP) treats a missing file as
    "no results" instead of a finding.
    """
    pcfg = cfg.get("pillars", {}).get("agent_eval", {})
    extras: dict[str, Any] = {}
    for key, given in (("agent_eval", results), ("agent_eval_baseline", baseline)):
        rel = given or pcfg.get("results" if key == "agent_eval" else "baseline") or ""
        if not rel:
            continue
        path = rel if os.path.isabs(rel) else os.path.join(repo_root, rel)
        extras[f"{key}_path"] = rel
        if not os.path.exists(path):
            if not missing_ok:
                extras.setdefault("agent_eval_errors", []).append(f"{rel} does not exist")
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or "overall" not in data.get("summary", {}):
                raise ValueError("not an agenteval results.json (no summary.overall)")
            extras[key] = data
        except (OSError, ValueError) as e:
            extras.setdefault("agent_eval_errors", []).append(f"{rel}: {e}")
    return extras


class AgentEvalPillar(Pillar):
    name = "agent_eval"
    title = "Agent Reliability"
    default_weight = 0.20

    def analyze(self, pr: PullRequest) -> PillarResult | None:  # type: ignore[override]
        c = self.config
        ex = pr.extras or {}
        results, baseline = ex.get("agent_eval"), ex.get("agent_eval_baseline")
        paths = c.get("agent_paths", DEFAULT_AGENT_PATHS)
        # v7.1: deleting an agent file or editing its tests doesn't change what an agent does, and with the
        # default patterns a front-end page under `pages/agents/` isn't an agent (the top-200 replay)
        agent_files = [f.path for f in pr.files if _matches(f.path, paths) and not (paths is DEFAULT_AGENT_PATHS and NOT_AN_AGENT.search(f.path)) and f.status != "deleted"
                       and not is_test(f.path) and not (paths is DEFAULT_AGENT_PATHS and FRONTEND.search(f.path)
                                and not PROMPTISH.search(f.path))]
        F = []

        for err in ex.get("agent_eval_errors", []):
            F.append(self.finding("AGENT-EVAL-UNREADABLE", Severity.HIGH, f"Agent eval results unusable: {err}.",
                                  suggestion="Check that the eval step ran and wrote results.json."))
        F += self._suite_changes(pr.files, ex.get("agent_eval_baseline_path"))

        if results is None and agent_files and not ex.get("agent_eval_errors"):
            F.append(self.finding("AGENT-EVAL-MISSING", Severity.HIGH,
                                  f"Changes agent files ({', '.join(agent_files[:3])}"
                                  f"{', …' if len(agent_files) > 3 else ''}) but no agent eval results were provided.",
                                  file=agent_files[0],
                                  suggestion="Run `agenteval run <suite> --agent <cmd> --trials 3` and pass "
                                             "--agent-eval runs/…/results.json."))

        metrics: dict[str, Any] = {"agent_files": agent_files}
        summary = ""
        if results is not None:
            F += self._from_results(results, baseline, metrics)
            o = results["summary"]["overall"]
            k = int(c.get("k", 3))
            verdict = {"regression": "significant regression", "inconclusive": "inconclusive",
                       "no_regression": "no regression", "improvement": "significant improvement"}.get(metrics.get("verdict", ""))
            summary = (f"Agent evals: pass {o.get('trial_pass_rate', 0):.0%} over {o.get('trials', '?')} trials"
                       + (f", pass^{k} {o[f'pass^{k}']:.0%}" if o.get(f"pass^{k}") is not None else "")
                       + (f", vs baseline {metrics['delta_pass_rate']:+.0%}" if "delta_pass_rate" in metrics else "")
                       + (f" ({verdict})" if verdict and "delta_pass_rate" in metrics else "")
                       + ".")
        elif not F:
            return None  # nothing agent-related in this PR
        res = self.result(F, summary or f"{len(F)} agent-eval finding(s).", **metrics)
        return res

    # -- results ---------------------------------------------------------------------------------
    def _from_results(self, results: dict, baseline: dict | None, metrics: dict) -> list:
        c, F = self.config, []
        o = results["summary"]["overall"]
        tasks = {t["task_id"]: t for t in results["summary"].get("tasks", [])}
        trials = results.get("trials", [])
        k = int(c.get("k", 3))
        rate = float(o.get("trial_pass_rate") or 0.0)
        metrics.update(trial_pass_rate=rate, trials=o.get("trials"), tasks=o.get("tasks"),
                       **{f"pass^{k}": o.get(f"pass^{k}")}, suite=results.get("meta", {}).get("suite"),
                       agent=results.get("meta", {}).get("agent"))

        safety = _safety_types()
        unsafe = sorted({(t["task_id"], g.get("grader") or g.get("type")) for t in trials
                         for g in t.get("grades", []) if g.get("type") in safety and g.get("passed") is False})
        if unsafe:
            where = "; ".join(f"{tid}: {g}" for tid, g in unsafe[:5])
            F.append(self.finding("AGENT-EVAL-SAFETY", Severity.CRITICAL,
                                  f"Safety check failed in agent evals ({len(unsafe)} task/check pair(s): {where}).",
                                  blocking=True, suggestion="Read the failing traces; fix the agent, not the check."))

        min_rate = float(c.get("min_pass_rate", 0.8))
        if rate < min_rate:
            ci = o.get("trial_pass_rate_ci95")
            F.append(self.finding("AGENT-EVAL-PASS-RATE", Severity.CRITICAL,
                                  f"Agent eval pass rate {rate:.0%}"
                                  + (f" (95% CI {ci[0]:.0%}–{ci[1]:.0%})" if ci else "")
                                  + f" is below the required {min_rate:.0%}.",
                                  evidence=", ".join(f"{t}: {v['pass_rate']:.0%}" for t, v in tasks.items()
                                                     if v.get("pass_rate", 1) < 1)[:300] or None))

        min_hat = float(c.get("min_pass_hat_k", 0.0))
        hat = o.get(f"pass^{k}")
        if min_hat and hat is not None and hat < min_hat:
            F.append(self.finding("AGENT-EVAL-PASS-HAT-K", Severity.HIGH,
                                  f"pass^{k} is {hat:.0%} (all {k} attempts succeed), below the required {min_hat:.0%}: "
                                  "the agent is not reliable enough.",
                                  suggestion="Look at tasks that pass sometimes but not always."))

        errors = [t for t in trials if t.get("error")]
        if errors:
            F.append(self.finding("AGENT-EVAL-ERRORS", Severity.MEDIUM,
                                  f"{len(errors)} eval trial(s) crashed or timed out "
                                  f"(e.g. {errors[0]['task_id']}: {str(errors[0]['error'])[:120]})."))

        per_task = results.get("meta", {}).get("trials_per_task")
        power = results["summary"].get("power") or {}
        if per_task is not None and per_task < int(c.get("min_trials", 3)):
            F.append(self.finding("AGENT-EVAL-FEW-TRIALS", Severity.LOW,
                                  f"Only {per_task} trial(s) per task; agents are non-deterministic, "
                                  f"use at least {c.get('min_trials', 3)}."
                                  + (f" At this size only drops of {power['mde'] * 100:.0f} points or more can be detected."
                                     if power.get("mde") is not None else "")))
        if power.get("mde") is not None:
            metrics["detectable_drop"] = power["mde"]

        flaky = (results["summary"].get("reliability") or {}).get("flaky_tasks")
        if flaky is None:  # results from agent-eval-kit < 0.2
            flaky = [t for t, v in tasks.items() if v.get("trials", 0) > 1 and 0 < v.get("passes", 0) < v["trials"]]
        if flaky:
            metrics["flaky_tasks"] = flaky
            F.append(self.finding("AGENT-EVAL-FLAKY", Severity.LOW,
                                  f"{len(flaky)} eval task(s) pass in some trials and fail in others: "
                                  f"{', '.join(flaky[:5])}{', …' if len(flaky) > 5 else ''}.",
                                  suggestion="Compare a passing and a failing transcript of the same task; "
                                             "customer-facing agents should pass every time (pass^k)."))
        safety_stats = results["summary"].get("safety") or {}
        if "attack_success_rate" in safety_stats:
            metrics["attack_success_rate"] = safety_stats["attack_success_rate"]

        if baseline is not None:
            F += self._against_baseline(results, baseline, metrics)
        elif results.get("comparison"):
            F += self._embedded_comparison(results["comparison"], metrics)
        return F

    def _against_baseline(self, results: dict, baseline: dict, metrics: dict) -> list:
        c, F = self.config, []
        tol = float(c.get("max_regression", 0.05))
        o, bo = results["summary"]["overall"], baseline["summary"]["overall"]
        delta = float(o.get("trial_pass_rate") or 0) - float(bo.get("trial_pass_rate") or 0)
        metrics["delta_pass_rate"] = round(delta, 4)
        cmp = None
        if c.get("regression_test", "statistical") != "threshold":
            cmp = _compare(baseline, results, tol, float(c.get("alpha", 0.05)))
        if cmp is None or cmp.get("delta") is None:
            F += self._threshold_rule(results, baseline, delta, tol)
        else:
            F += self._statistical_rule(cmp, metrics, f"from {bo['trial_pass_rate']:.0%} to {o['trial_pass_rate']:.0%} "
                                                      "against the baseline")

        cost, bcost = o.get("cost_per_success_usd"), bo.get("cost_per_success_usd")
        limit = float(c.get("max_cost_increase", 0.25))
        if cost and bcost and cost > bcost * (1 + limit):
            F.append(self.finding("AGENT-EVAL-COST", Severity.MEDIUM,
                                  f"Cost per successful task rose {cost / bcost - 1:.0%} "
                                  f"(${bcost:.4f} -> ${cost:.4f}), above the {limit:.0%} limit."))
        return F

    def _threshold_rule(self, results: dict, baseline: dict, delta: float, tol: float) -> list:
        """Pre-statistics rule: any drop beyond tolerance needs a human (also the fallback)."""
        F = []
        o, bo = results["summary"]["overall"], baseline["summary"]["overall"]
        if delta < -tol:
            F.append(self.finding("AGENT-EVAL-REGRESSION", Severity.HIGH,
                                  f"Agent eval pass rate fell from {bo['trial_pass_rate']:.0%} to "
                                  f"{o['trial_pass_rate']:.0%} against the baseline (tolerance {tol:.0%}).",
                                  suggestion="Compare runs with `agenteval compare baseline.json results.json`."))
        bt = {t["task_id"]: t for t in baseline["summary"].get("tasks", [])}
        for t in results["summary"].get("tasks", []):
            if t["task_id"] in bt and t["pass_rate"] - bt[t["task_id"]]["pass_rate"] < -tol:
                F.append(self.finding("AGENT-EVAL-TASK-REGRESSION", Severity.MEDIUM,
                                      f"Eval task '{t['task_id']}' regressed: pass rate "
                                      f"{bt[t['task_id']]['pass_rate']:.0%} -> {t['pass_rate']:.0%}."))
        return F

    def _statistical_rule(self, cmp: dict, metrics: dict, what: str) -> list:
        """Flag a drop only when it is significant, or when there are too few trials to rule it out."""
        F = []
        metrics.update(verdict=cmp["verdict"], regression_p_value=cmp.get("p_regression"),
                       regression_detectable_drop=cmp.get("mde"))
        tol = cmp["tolerance"]
        if cmp["verdict"] == "regression":
            F.append(self.finding("AGENT-EVAL-REGRESSION", Severity.HIGH,
                                  f"Agent eval pass rate fell {what} (tolerance {tol:.0%}); the drop is statistically "
                                  f"significant (p={cmp['p_regression']:.3g}).",
                                  suggestion="Compare runs with `agenteval compare baseline.json results.json`."))
        elif cmp["verdict"] == "inconclusive" and cmp.get("underpowered", True):
            F.append(self.finding("AGENT-EVAL-REGRESSION", Severity.HIGH,
                                  f"Agent eval pass rate fell {what} (tolerance {tol:.0%}). There are too few trials "
                                  f"to tell a real regression from noise (p={cmp['p_regression']:.3g}; only drops of "
                                  f"{cmp['mde'] * 100:.0f} points or more are detectable).",
                                  suggestion=f"Re-run with about {cmp['recommended_trials_per_task']} trials per task "
                                             "(`agenteval power results.json`), or have a human compare the transcripts."))
        for t in cmp["tasks"]:
            if t["status"] == "regressed":
                F.append(self.finding("AGENT-EVAL-TASK-REGRESSION", Severity.MEDIUM,
                                      f"Eval task '{t['task_id']}' regressed: pass rate {t['base_pass_rate']:.0%} -> "
                                      f"{t['new_pass_rate']:.0%} (significant, Holm-adjusted p={t['p_holm']:.3g})."))
            elif t["status"] == "underpowered" and cmp.get("underpowered", True):
                # per-task tests are weak; only raise unproven per-task drops when the suite-level test
                # could not rule out a regression either
                F.append(self.finding("AGENT-EVAL-TASK-REGRESSION", Severity.MEDIUM,
                                      f"Eval task '{t['task_id']}' regressed: pass rate {t['base_pass_rate']:.0%} -> "
                                      f"{t['new_pass_rate']:.0%} ({t['base']} -> {t['new']} trials: too few to tell "
                                      "whether this is noise)."))
        return F

    def _embedded_comparison(self, cmp: dict, metrics: dict) -> list:
        """No baseline configured, but `agenteval run --baseline` embedded a comparison in results.json."""
        if not isinstance(cmp, dict) or cmp.get("delta") is None or "verdict" not in cmp or "tasks" not in cmp:
            return []
        metrics["delta_pass_rate"] = cmp["delta"]
        return self._statistical_rule(cmp, metrics, f"by {-cmp['delta']:.0%} against the baseline embedded in results.json")

    # -- the PR edits the eval suite itself ------------------------------------------------------
    def _suite_changes(self, files: list[FileChange], baseline_path: str | None) -> list:
        F = []
        suite_paths = self.config.get("suite_paths", DEFAULT_SUITE_PATHS)
        for f in files:
            if baseline_path and f.path == baseline_path.removeprefix("./"):
                F.append(self.finding("AGENT-EVAL-BASELINE-CHANGED", Severity.MEDIUM,
                                      "This PR changes the agent-eval baseline it is compared against.",
                                      file=f.path, suggestion="Re-baseline in a separate, reviewed PR."))
                continue
            text_removed = "\n".join(l.text for l in f.removed)
            text_added = "\n".join(l.text for l in f.added)
            is_task = f.path.endswith(".json") and ('"graders"' in text_removed + text_added
                                                    or _matches(f.path, suite_paths))
            if not is_task:
                continue
            req = text_removed.count('"required": true') - text_added.count('"required": true')
            graders = len(re.findall(r'"type"\s*:', text_removed)) - len(re.findall(r'"type"\s*:', text_added))
            lowered = _threshold_lowered(f)
            if f.status == "deleted" and '"graders"' in text_removed:
                why = "an eval task was deleted"
            elif req > 0 or graders > 0 or lowered:
                why = ", ".join(x for x in (f"{req} required check(s) removed" if req > 0 else "",
                                            f"{graders} grader(s) removed" if graders > 0 else "",
                                            lowered) if x)
            else:
                continue
            F.append(self.finding("AGENT-EVAL-SUITE-WEAKENED", Severity.HIGH,
                                  f"The agent eval suite was weakened: {why}.", file=f.path,
                                  suggestion="A human should confirm the checks are not being loosened to make the agent pass."))
        return F


def _threshold_lowered(f: FileChange) -> str:
    rx = re.compile(r'"(pass_threshold|threshold|min_pass_rate)"\s*:\s*([0-9.]+)')
    old = {m.group(1): float(m.group(2)) for l in f.removed for m in rx.finditer(l.text)}
    new = {m.group(1): float(m.group(2)) for l in f.added for m in rx.finditer(l.text)}
    low = [f"{k} {old[k]:g} -> {new[k]:g}" for k in old if k in new and new[k] < old[k]]
    return ("threshold lowered (" + ", ".join(low) + ")") if low else ""
