"""Command line: run, grade, report, compare, frontier, power, review-queue, calibrate, convert, graders."""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

from .calibration import calibrate, format_calibration
from .compare import compare_results, format_comparison, format_frontier, frontier, legacy_regressed
from .graders import REGISTRY, GradeContext
from .graders.llm_judge import make_judge
from .models import TrialResult
from .report import console_report, html_report, markdown_report, write_json
from .runner import build_results, grade_traces, load_labels, load_tasks, run_suite
from .stats import minimum_detectable_effect, trials_needed


def _ctx(args) -> GradeContext:
    judge = make_judge(args.judge, args.judge_model, args.judge_command, args.judge_effort)
    return GradeContext(judge=judge, human_labels=load_labels(args.labels), allow_commands=not args.no_commands)


def _write_outputs(results: dict, out: Path, quiet: bool = False) -> None:
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "results.json", results)
    (out / "report.md").write_text(markdown_report(results), encoding="utf-8")
    (out / "report.html").write_text(html_report(results), encoding="utf-8")
    if not quiet:
        print(console_report(results))
        print(f"\n  wrote {out / 'results.json'}, report.md, report.html")


def _gate(results: dict, args) -> int:
    """CI gates on a finished run. Returns the exit code (0 ok, 1 failed)."""
    o = results["summary"]["overall"]
    failed = []
    if args.min_pass_rate is not None:
        rate = o["trial_pass_rate"]
        if rate < args.min_pass_rate:
            failed.append(f"pass rate {rate:.3f} < required {args.min_pass_rate:.3f}")
        else:
            print(f"\n  gate ok: pass rate {rate:.3f} >= {args.min_pass_rate:.3f}")
    if getattr(args, "min_pass_hat_k", None) is not None:
        k = args.k
        hat = o.get(f"pass^{k}")
        if hat is None:
            failed.append(f"pass^{k} not available (fewer than {k} trials per task)")
        elif hat < args.min_pass_hat_k:
            failed.append(f"pass^{k} {hat:.3f} < required {args.min_pass_hat_k:.3f}")
    if getattr(args, "max_cost_per_success", None) is not None:
        cps = o.get("cost_per_success_usd")
        if cps is not None and cps > args.max_cost_per_success:
            failed.append(f"cost per success ${cps:.4f} > ${args.max_cost_per_success:.4f}")
    cmp = results.get("comparison")
    if cmp is not None and getattr(args, "fail_on_regression", False):
        why = _regression_failure(cmp, args.gate)
        if why:
            failed.append(why)
    for f in failed:
        print(f"\n  GATE FAILED: {f}")
    return 1 if failed else 0


def _regression_failure(cmp: dict, gate: str) -> str | None:
    """Apply a --gate policy to a comparison. Returns a reason when the gate fails."""
    if gate == "task":
        bad = [t["task_id"] for t in cmp["tasks"] if t["delta"] < -cmp["tolerance"]]
        return f"{len(bad)} task(s) regressed: {', '.join(bad)}" if bad else None
    if cmp["verdict"] == "regression":
        return f"significant regression: {cmp['reason']}"
    if gate == "inconclusive" and cmp["verdict"] == "inconclusive":
        return f"possible regression: {cmp['reason']}"
    return None


def _attach_baseline(results: dict, args) -> None:
    if getattr(args, "baseline", None):
        base = json.loads(Path(args.baseline).read_text())
        results["comparison"] = compare_results(base, results, args.tolerance, args.alpha)


def cmd_run(args) -> int:
    suite, tasks = load_tasks(args.tasks)
    if args.only:
        tasks = {k: v for k, v in tasks.items() if any(s in k for s in args.only)}
    ctx = _ctx(args)
    out = Path(args.out)

    def progress(r: TrialResult) -> None:
        mark = "PASS" if r.passed else "FAIL"
        print(f"  [{mark}] {r.task_id} t{r.trial} score={r.score:.3f}" + (f"  ({r.error})" if r.error else ""), flush=True)

    print(f"running {len(tasks)} tasks × {args.trials} trials with: {args.agent}"
          + (f"  (judge: {ctx.judge.label})" if ctx.judge else "  (no LLM judge: llm_judge checks skipped)"))
    res = run_suite(tasks, args.agent, out, args.trials, ctx, args.workers, args.name, progress)
    results = build_results(suite, args.name or args.agent, tasks, res, ctx, {"trials_per_task": args.trials})
    _attach_baseline(results, args)
    _write_outputs(results, out)
    return _gate(results, args)


def cmd_grade(args) -> int:
    suite, tasks = load_tasks(args.tasks)
    paths: list[Path] = []
    for t in args.traces:
        p = Path(t)
        paths += sorted(p.glob("*.json")) if p.is_dir() else [p]
    ctx = _ctx(args)
    res = grade_traces(tasks, paths, ctx)
    if not res:
        print("no traces matched any task")
        return 2
    results = build_results(suite, args.name or "offline-traces", tasks, res, ctx, {"traces": [str(p) for p in paths]})
    _attach_baseline(results, args)
    _write_outputs(results, Path(args.out))
    return _gate(results, args)


def cmd_report(args) -> int:
    results = json.loads(Path(args.results).read_text())
    if args.format == "console":
        print(console_report(results))
    elif args.format == "md":
        print(markdown_report(results))
    else:
        print(html_report(results))
    return 0


def cmd_compare(args) -> int:
    base = json.loads(Path(args.base).read_text())
    new = json.loads(Path(args.new).read_text())
    cmp = compare_results(base, new, args.tolerance, args.alpha)
    print(format_comparison(cmp))
    if args.json:
        write_json(args.json, cmp)
    if args.fail_on_regression:
        why = _regression_failure(cmp, args.gate)
        if why:
            print(f"\n  GATE FAILED: {why}")
            return 1
    return 0


def cmd_frontier(args) -> int:
    runs = [json.loads(Path(p).read_text()) for p in args.results]
    labels = [Path(p).parent.name or Path(p).stem for p in args.results]
    f = frontier(runs, labels, args.alpha)
    print(format_frontier(f))
    if args.json:
        write_json(args.json, f)
    return 0


def cmd_power(args) -> int:
    """How many trials per task are needed to detect a drop of --mde?"""
    if args.results:
        res = json.loads(Path(args.results).read_text())
        counts = [(t["passes"], t["trials"]) for t in res["summary"]["tasks"] if t.get("trials")]
        n = trials_needed(counts, mde=args.mde, alpha=args.alpha, power=args.power)
        mde_now = minimum_detectable_effect(counts, alpha=args.alpha, power=args.power)
        per = min(c[1] for c in counts)
        print(f"{len(counts)} tasks, {per} trials per task: a re-run of the same size can reliably detect a drop "
              f"of {mde_now * 100:.1f} points or more in mean task pass rate.")
    else:
        if not args.tasks or args.pass_rate is None:
            print("give a results.json, or --tasks N and --pass-rate P to plan a new suite")
            return 2
        n = trials_needed(None, mde=args.mde, alpha=args.alpha, power=args.power, n_tasks=args.tasks, pass_rate=args.pass_rate)
        print(f"planning: {args.tasks} tasks at an expected pass rate of {args.pass_rate:.0%}.")
    print(f"to detect a {args.mde * 100:g}-point drop (one-sided alpha {args.alpha}, power {args.power:.0%}): "
          f"run {n} trials per task in each run.")
    return 0


def cmd_review_queue(args) -> int:
    """Export trials for human review, prioritising disagreement and borderline scores."""
    results = json.loads(Path(args.results).read_text())
    rows = []
    for tr in results["trials"]:
        judge = next((g for g in tr["grades"] if g["type"] == "llm_judge" and g["score"] is not None), None)
        code = [g for g in tr["grades"] if g["type"] not in ("llm_judge", "human") and g["score"] is not None]
        code_pass = all(g["passed"] for g in code) if code else None
        disagreement = judge is not None and code_pass is not None and bool(judge["passed"]) != code_pass
        borderline = abs(tr["score"] - 0.5) < 0.25
        priority = 2 * disagreement + borderline + (tr.get("error") is not None)
        trace = {}
        if tr.get("trace_path") and Path(tr["trace_path"]).exists():
            trace = json.loads(Path(tr["trace_path"]).read_text())
        rows.append({
            "priority": priority, "task_id": tr["task_id"], "trial": tr["trial"], "grader": args.grader,
            "auto_score": tr["score"], "auto_passed": tr["passed"],
            "judge_score": judge["score"] if judge else "", "final_output": (trace.get("final_output") or "")[:2000],
            "trace_path": tr.get("trace_path") or "", "score": "",
        })
    random.Random(0).shuffle(rows)
    rows.sort(key=lambda r: -r["priority"])
    rows = rows[: args.limit]
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["task_id"])
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} items to {args.out}. Fill the 'score' column (0-1), then:\n"
          f"  python -m agenteval labels-import {args.out} --out labels.jsonl")
    return 0


def cmd_labels_import(args) -> int:
    n = 0
    with open(args.csv, encoding="utf-8") as fh, open(args.out, "a", encoding="utf-8") as out:
        for row in csv.DictReader(fh):
            if row.get("score", "").strip():
                out.write(json.dumps({"task_id": row["task_id"], "trial": int(row["trial"]), "grader": row.get("grader") or "human",
                                      "score": float(row["score"])}) + "\n")
                n += 1
    print(f"appended {n} labels to {args.out}")
    return 0


def cmd_calibrate(args) -> int:
    """How well does the LLM judge agree with human labels?"""
    results = json.loads(Path(args.results).read_text())
    c = calibrate(results, load_labels(args.labels), args.human_grader, args.threshold,
                  args.min_kappa if args.min_kappa is not None else 0.6, args.judge_grader)
    print(format_calibration(c))
    if args.json:
        write_json(args.json, c)
    if "error" in c:
        return 2
    return 1 if args.min_kappa is not None and not c["trusted"] else 0


def cmd_convert(args) -> int:
    from .adapters import CONVERTERS

    data = json.loads(Path(args.input).read_text())
    messages = data["messages"] if isinstance(data, dict) and "messages" in data else data
    trace = CONVERTERS[args.format](messages, args.task_id, trial=args.trial, agent=args.agent)
    if args.final_state:
        trace["final_state"] = json.loads(Path(args.final_state).read_text())
    Path(args.out).write_text(json.dumps(trace, indent=2))
    print(f"wrote {args.out} ({len(trace['steps'])} steps)")
    return 0


def cmd_graders(args) -> int:
    fams: dict[str, list[str]] = {}
    for name, (fn, fam) in REGISTRY.items():
        fams.setdefault(fam, []).append(name)
    for fam, names in fams.items():
        print(f"{fam}:")
        for n in names:
            doc = (REGISTRY[n][0].__doc__ or "").strip().splitlines()
            print(f"  {n:<22} {doc[0] if doc else ''}")
    return 0


def _judge_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--judge", choices=["auto", "anthropic", "command", "none"], default=None,
                   help="LLM judge backend (default auto: anthropic if installed, else skip)")
    p.add_argument("--judge-model", default=None, help="judge model (default claude-opus-5-6)")
    p.add_argument("--judge-command", default=None, help="command for --judge command (reads JSON prompt on stdin)")
    p.add_argument("--judge-effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--labels", default=None, help="human labels JSONL used by 'human' graders")
    p.add_argument("--no-commands", action="store_true", help="skip 'command' graders")
    p.add_argument("--min-pass-rate", type=float, default=None, help="exit 1 if trial pass rate is below this (CI gate)")
    p.add_argument("--min-pass-hat-k", type=float, default=None, help="exit 1 if pass^k is below this (CI gate)")
    p.add_argument("--k", type=int, default=3, help="k for --min-pass-hat-k (default 3)")
    p.add_argument("--max-cost-per-success", type=float, default=None, help="exit 1 if cost per success (USD) is above this")
    p.add_argument("--baseline", default=None, help="baseline results.json: adds a statistical comparison to the results")
    _regression_args(p)
    p.add_argument("--name", default=None, help="label for the agent in reports")


def _regression_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tolerance", type=float, default=0.0, help="ignore pass-rate changes this small")
    p.add_argument("--alpha", type=float, default=0.05, help="significance level for regression tests (default 0.05)")
    p.add_argument("--fail-on-regression", action="store_true", help="exit 1 on a regression (see --gate)")
    p.add_argument("--gate", choices=["task", "inconclusive", "significant"], default="task",
                   help="what counts as a regression: task = any task fell more than tolerance (default, strict); "
                        "inconclusive = a significant drop or a drop too noisy to rule out; "
                        "significant = only a statistically significant drop")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="agenteval", description="Evaluate AI agents against what they were asked to do.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="run an agent on tasks and grade it")
    p.add_argument("tasks", nargs="+", help="suite file(s), task files, dirs or globs")
    p.add_argument("--agent", required=True, help="command that runs your agent (see README)")
    p.add_argument("--trials", type=int, default=3, help="trials per task (default 3)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--only", nargs="*", help="only tasks whose id contains one of these")
    p.add_argument("--out", default="runs/latest")
    _judge_args(p)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("grade", help="grade existing traces (offline / production)")
    p.add_argument("tasks", nargs="+")
    p.add_argument("--traces", nargs="+", required=True, help="trace files or directories")
    p.add_argument("--out", default="runs/graded")
    _judge_args(p)
    p.set_defaults(fn=cmd_grade)

    p = sub.add_parser("report", help="print a report from results.json")
    p.add_argument("results")
    p.add_argument("--format", choices=["console", "md", "html"], default="console")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("compare", help="diff two runs: statistical regression verdict per run and per task")
    p.add_argument("base")
    p.add_argument("new")
    _regression_args(p)
    p.add_argument("--json", default=None, help="also write the comparison as JSON to this path")
    p.set_defaults(fn=cmd_compare)

    p = sub.add_parser("frontier", help="cost vs pass-rate Pareto frontier across several runs")
    p.add_argument("results", nargs="+", help="results.json files (one per agent/config)")
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--json", default=None, help="also write the frontier as JSON to this path")
    p.set_defaults(fn=cmd_frontier)

    p = sub.add_parser("power", help="how many trials per task you need to detect a given drop")
    p.add_argument("results", nargs="?", help="a results.json to base the estimate on")
    p.add_argument("--mde", type=float, default=0.10, help="smallest drop in pass rate to detect (default 0.10)")
    p.add_argument("--tasks", type=int, default=None, help="planning without results: number of tasks")
    p.add_argument("--pass-rate", type=float, default=None, help="planning without results: expected pass rate")
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--power", type=float, default=0.8)
    p.set_defaults(fn=cmd_power)

    p = sub.add_parser("review-queue", help="export trials for human labelling (CSV)")
    p.add_argument("results")
    p.add_argument("--out", default="review_queue.csv")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--grader", default="human", help="grader name the labels will be stored under")
    p.set_defaults(fn=cmd_review_queue)

    p = sub.add_parser("labels-import", help="turn a filled review CSV into labels JSONL")
    p.add_argument("csv")
    p.add_argument("--out", default="labels.jsonl")
    p.set_defaults(fn=cmd_labels_import)

    p = sub.add_parser("calibrate", help="measure LLM-judge agreement with human labels")
    p.add_argument("results")
    p.add_argument("--labels", required=True)
    p.add_argument("--human-grader", default="human")
    p.add_argument("--judge-grader", default=None, help="only this llm_judge grader name (default: all)")
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--min-kappa", type=float, default=None,
                   help="exit 1 if Cohen's kappa is below this (default: report only; 0.6 used for the verdict)")
    p.add_argument("--json", default=None, help="also write the calibration as JSON to this path")
    p.set_defaults(fn=cmd_calibrate)

    p = sub.add_parser("convert", help="convert an Anthropic/OpenAI transcript into a trace")
    p.add_argument("input")
    p.add_argument("--format", choices=["anthropic", "openai"], required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--trial", type=int, default=0)
    p.add_argument("--agent", default="imported")
    p.add_argument("--final-state", default=None, help="JSON file with the environment state after the run")
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_convert)

    p = sub.add_parser("graders", help="list available grader types")
    p.set_defaults(fn=cmd_graders)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
