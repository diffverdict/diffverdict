"""Statistical comparison of two eval runs over the same tasks: is the new run really worse?

Agents are non-deterministic, so a pass rate that moved from 87% to 80% may just be noise. This
module answers three questions with per-task (paired) statistics, following Anthropic's
"Adding Error Bars to Evals" advice to do inference on question-level paired differences:

1. **Effect:** mean per-task pass-rate difference (new - base), with a two-stage bootstrap CI.
2. **Significance:** an exact test stratified by task (exact Cochran-Mantel-Haenszel; Fisher's
   exact test per task, Holm-adjusted across tasks).
3. **Power:** the smallest drop this comparison could have detected (minimum detectable effect)
   and how many trials per task would be needed to detect a drop of ``tolerance``.

The verdict is one of:

  regression      the drop is larger than tolerance AND statistically significant
  inconclusive    the drop is larger than tolerance but could be noise: run more trials
  no_regression   no drop beyond tolerance (see ``mde`` for what the run could have detected)
  improvement     the rise is larger than tolerance AND statistically significant

Only the standard library is used, and the input is just ``summary.tasks`` of two results.json
files, so it also works on results written by older versions of agent-eval-kit.
"""

from __future__ import annotations

from typing import Any

from .stats import (fisher_exact_lower, holm, mean, minimum_detectable_effect, paired_bootstrap_diff, pareto_frontier,
                    stratified_exact_test, trials_needed)

VERDICTS = ("regression", "inconclusive", "no_regression", "improvement")


def _counts(row: dict[str, Any]) -> tuple[int, int]:
    n = int(row.get("trials") or 0)
    if "passes" in row:
        return int(row["passes"]), n
    return round(float(row.get("pass_rate", 0)) * n), n


def compare_results(base: dict[str, Any], new: dict[str, Any], tolerance: float = 0.0, alpha: float = 0.05,
                    power: float = 0.8) -> dict[str, Any]:
    """Compare two results.json documents. Returns a JSON-serialisable dict (see module docstring)."""
    bt = {t["task_id"]: t for t in base["summary"].get("tasks", [])}
    nt = {t["task_id"]: t for t in new["summary"].get("tasks", [])}
    shared = sorted(set(bt) & set(nt))
    strata, rows = [], []
    for tid in shared:
        ca, na = _counts(bt[tid])
        cb, nb = _counts(nt[tid])
        if not na or not nb:
            continue
        strata.append((ca, na, cb, nb))
        rows.append({"task_id": tid, "base_pass_rate": round(ca / na, 4), "new_pass_rate": round(cb / nb, 4),
                     "base": f"{ca}/{na}", "new": f"{cb}/{nb}", "delta": round(cb / nb - ca / na, 4),
                     "p_value": round(fisher_exact_lower(ca, na, cb, nb), 4),
                     "mde": round(minimum_detectable_effect([(ca, na)], nb, alpha, power), 4)})
    adjusted = holm([r["p_value"] for r in rows]) if rows else []
    for r, adj in zip(rows, adjusted):
        r["p_holm"] = round(adj, 4)
        if r["delta"] < -tolerance:
            r["status"] = "regressed" if adj < alpha else ("underpowered" if r["mde"] > max(tolerance, 1e-9) else "noise")
        elif r["delta"] > tolerance:
            r["status"] = "improved"
        else:
            r["status"] = "unchanged"

    out: dict[str, Any] = {
        "alpha": alpha, "power": power, "tolerance": tolerance,
        "base": {"agent": base.get("meta", {}).get("agent"), "created": base.get("meta", {}).get("created")},
        "new": {"agent": new.get("meta", {}).get("agent"), "created": new.get("meta", {}).get("created")},
        "tasks_compared": len(rows),
        "tasks_added": sorted(set(nt) - set(bt)),
        "tasks_removed": sorted(set(bt) - set(nt)),
        "tasks": rows,
    }
    if not rows:
        out.update(verdict="inconclusive", reason="the two runs share no tasks", delta=None, ci95=None,
                   p_regression=None, p_improvement=None, mde=None, recommended_trials_per_task=None)
        return out

    delta = mean([r["delta"] for r in rows])
    p_low, p_high = stratified_exact_test(strata)
    lo, hi = paired_bootstrap_diff(strata, alpha=alpha)
    base_counts = [(s[0], s[1]) for s in strata]
    per_task_new = min(s[3] for s in strata)
    mde = minimum_detectable_effect(base_counts, per_task_new, alpha, power)
    target = tolerance if tolerance > 0 else 0.1
    recommended = trials_needed(base_counts, mde=target, alpha=alpha, power=power)

    if delta < -tolerance and p_low < alpha:
        verdict, reason = "regression", f"pass rate fell {_pts(-delta)} (p={p_low:.3g} < {alpha})"
    elif delta > tolerance and p_high < alpha:
        verdict, reason = "improvement", f"pass rate rose {_pts(delta)} (p={p_high:.3g} < {alpha})"
    elif delta < -tolerance:
        verdict = "inconclusive"
        reason = (f"pass rate fell {_pts(-delta)} but that is not statistically significant (p={p_low:.3g}); "
                  f"this comparison can only reliably detect drops of {_pts(mde)} or more. "
                  f"Run about {recommended} trials per task to detect a {target * 100:g}-point drop")
    else:
        verdict = "no_regression"
        reason = f"no drop beyond the tolerance of {_pts(tolerance)} (change {delta * 100:+.1f} points)"
    out.update(verdict=verdict, reason=reason, delta=round(delta, 4), ci95=[round(lo, 4), round(hi, 4)],
               p_regression=round(p_low, 4), p_improvement=round(p_high, 4), mde=round(mde, 4),
               underpowered=mde > target, recommended_trials_per_task=recommended,
               regressed_tasks=[r["task_id"] for r in rows if r["status"] == "regressed"],
               suspect_tasks=[r["task_id"] for r in rows if r["status"] == "underpowered"])
    bo, no = base["summary"].get("overall", {}), new["summary"].get("overall", {})
    out["metrics"] = {k: [bo.get(k), no.get(k)] for k in
                      ("trial_pass_rate", "task_mean_pass_rate", "mean_score", "pass^3", "cost_per_success_usd",
                       "total_cost_usd", "mean_latency_s") if bo.get(k) is not None and no.get(k) is not None}
    return out


def _pts(x: float) -> str:
    """A pass-rate difference in percentage points: 0.233 -> '23.3 points'."""
    return f"{x * 100:.1f} points"


def legacy_regressed(base: dict[str, Any], new: dict[str, Any], tolerance: float) -> list[str]:
    """Tasks whose pass rate fell by more than tolerance (the pre-0.2 rule, kept for --gate task)."""
    bt = {t["task_id"]: t for t in base["summary"].get("tasks", [])}
    return [t["task_id"] for t in new["summary"].get("tasks", [])
            if t["task_id"] in bt and t["pass_rate"] - bt[t["task_id"]]["pass_rate"] < -tolerance]


def format_comparison(cmp: dict[str, Any]) -> str:
    def pct(x: float | None) -> str:
        return "n/a" if x is None else f"{x * 100:.1f}%"

    lines = [f"Comparing {cmp['base']['agent']} ({cmp['base']['created']})  ->  {cmp['new']['agent']} ({cmp['new']['created']})", ""]
    for key, (a, b) in cmp.get("metrics", {}).items():
        d = b - a
        lines.append(f"  {key:<22} {a:>9.4f} -> {b:>9.4f}  ({'+' if d >= 0 else ''}{d:.4f})")
    lines.append("")
    label = {"regression": "SIGNIFICANT REGRESSION", "inconclusive": "INCONCLUSIVE", "no_regression": "no regression",
             "improvement": "significant improvement"}[cmp["verdict"]]
    lines.append(f"  verdict: {label}: {cmp['reason']}")
    if cmp.get("delta") is not None:
        lines.append(f"  mean per-task change {cmp['delta'] * 100:+.1f} points, 95% CI [{cmp['ci95'][0] * 100:+.1f}, "
                     f"{cmp['ci95'][1] * 100:+.1f}], p(regression)={cmp['p_regression']:.3g}; "
                     f"detectable drop (power {cmp['power']:.0%}): {_pts(cmp['mde'])}")
    lines.append("")
    marks = {"regressed": "REGRESSED", "underpowered": "dropped?", "noise": "noise", "improved": "improved"}
    shown = [r for r in cmp["tasks"] if r["status"] in marks]
    for r in shown:
        lines.append(f"  {marks[r['status']]:<9} {r['task_id']}: {r['base']} -> {r['new']}  "
                     f"(p={r['p_value']:.3g}, Holm {r['p_holm']:.3g})")
    for tid in cmp["tasks_added"]:
        lines.append(f"  {'new task':<9} {tid}")
    for tid in cmp["tasks_removed"]:
        lines.append(f"  {'removed':<9} {tid}")
    if not shown:
        lines.append("  no per-task pass-rate changes beyond tolerance")
    if shown:
        lines.append("  (REGRESSED = significant after Holm correction; dropped? = too few trials to tell)")
    return "\n".join(lines)


# ---------------------------------------------------------------- several runs: cost vs quality

def frontier(runs: list[dict[str, Any]], labels: list[str] | None = None, alpha: float = 0.05) -> dict[str, Any]:
    """Cost/quality Pareto frontier across runs (HAL-style), plus suite health across agents.

    Quality is the trial pass rate; cost is the mean cost per trial (falls back to mean latency
    when no run reports cost). Neighbouring frontier points are compared with the paired test:
    a step that is not significant means "you pay more for a difference we cannot distinguish
    from noise" (Srinivasan & Menzies 2026 found most published frontier steps unresolved).
    """
    labels = labels or [str(r.get("meta", {}).get("name") or r.get("meta", {}).get("agent")) for r in runs]
    rows = []
    for label, r in zip(labels, runs):
        o = r["summary"]["overall"]
        trials = o.get("trials") or 0
        rows.append({
            "run": label, "trials": trials, "pass_rate": o.get("trial_pass_rate"),
            "ci95": o.get("trial_pass_rate_ci95"), "pass^3": o.get("pass^3"),
            "cost_per_trial_usd": round(o["total_cost_usd"] / trials, 6) if o.get("total_cost_usd") is not None and trials else None,
            "cost_per_success_usd": o.get("cost_per_success_usd"), "mean_latency_s": o.get("mean_latency_s"),
        })
    axis = "cost_per_trial_usd" if all(r["cost_per_trial_usd"] is not None for r in rows) else (
        "mean_latency_s" if all(r["mean_latency_s"] is not None for r in rows) else None)
    pareto_indices: list[int] = []
    if axis:
        pareto_indices = pareto_frontier([(r[axis], r["pass_rate"] or 0.0) for r in rows])
    for i, r in enumerate(rows):
        r["on_frontier"] = i in pareto_indices
    steps = []
    for a, b in zip(pareto_indices, pareto_indices[1:]):
        cmp = compare_results(runs[a], runs[b], 0.0, alpha)
        steps.append({"from": rows[a]["run"], "to": rows[b]["run"], "delta": cmp["delta"],
                      "p_value": cmp["p_improvement"],
                      "resolved": cmp["p_improvement"] is not None and cmp["p_improvement"] < alpha})
    # suite health: tasks that every run passes (no longer discriminate) or that no run passes
    rates: dict[str, list[float]] = {}
    for r in runs:
        for t in r["summary"].get("tasks", []):
            rates.setdefault(t["task_id"], []).append(t["pass_rate"])
    complete = {k: v for k, v in rates.items() if len(v) == len(runs)}
    health = {
        "all_runs_pass": sorted(k for k, v in complete.items() if min(v) == 1.0),
        "no_run_passes": sorted(k for k, v in complete.items() if max(v) == 0.0),
        "most_discriminating": sorted(complete, key=lambda k: -(max(complete[k]) - min(complete[k])))[:5],
    }
    return {"axis": axis, "runs": rows, "frontier_steps": steps, "suite_health": health}


def format_frontier(f: dict[str, Any]) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x * 100:.1f}%"

    def money(x):
        return "n/a" if x is None else f"${x:.4f}"

    lines = [f"  {'run':<28} {'pass':>7} {'95% CI':>13} {'pass^3':>7} {'$/trial':>9} {'$/success':>10} {'latency':>8}  frontier"]
    for r in f["runs"]:
        ci = f"[{r['ci95'][0] * 100:.0f}-{r['ci95'][1] * 100:.0f}%]" if r.get("ci95") else ""
        lat = "n/a" if r["mean_latency_s"] is None else f"{r['mean_latency_s']:.2f}s"
        lines.append(f"  {r['run'][:28]:<28} {pct(r['pass_rate']):>7} {ci:>13} {pct(r['pass^3']):>7} "
                     f"{money(r['cost_per_trial_usd']):>9} {money(r['cost_per_success_usd']):>10} {lat:>8}  "
                     f"{'*' if r['on_frontier'] else ''}")
    if f["axis"] is None:
        lines.append("  (no cost or latency reported by every run: frontier not computed)")
    else:
        lines.append(f"  * = on the Pareto frontier of pass rate vs {f['axis']}")
    for s in f["frontier_steps"]:
        lines.append(f"  step {s['from']} -> {s['to']}: {s['delta'] * 100:+.1f} points pass rate, "
                     + ("statistically resolved" if s["resolved"] else f"NOT resolved (p={s['p_value']:.3g}): may not be worth the extra cost"))
    h = f["suite_health"]
    if h["all_runs_pass"]:
        lines.append(f"  tasks every run passes (no longer discriminate): {', '.join(h['all_runs_pass'])}")
    if h["no_run_passes"]:
        lines.append(f"  tasks no run passes (check they are solvable): {', '.join(h['no_run_passes'])}")
    return "\n".join(lines)
