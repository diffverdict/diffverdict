"""Console, Markdown and HTML reports, plus run-to-run comparison for regression gating."""

from __future__ import annotations

import html
import json
from typing import Any


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _ci(ci: list[float]) -> str:
    return f"[{ci[0] * 100:.0f}–{ci[1] * 100:.0f}%]"


def _headline(o: dict[str, Any]) -> list[tuple[str, str]]:
    rows = [
        ("Tasks / trials", f"{o['tasks']} / {o['trials']}"),
        ("Trial pass rate (95% CI)", f"{_pct(o['trial_pass_rate'])} {_ci(o['trial_pass_rate_ci95'])}"),
        *([("Exact 95% CI (Clopper-Pearson)", _ci(o["trial_pass_rate_ci95_exact"]))] if o.get("trial_pass_rate_ci95_exact") else []),
        ("Mean task pass rate (95% CI)", f"{_pct(o['task_mean_pass_rate'])} {_ci(o['task_mean_pass_rate_ci95'])}"),
        ("Mean weighted score", f"{o['mean_score']:.3f}"),
    ]
    for k in (1, 3, 5):
        if f"pass@{k}" in o and k > 1:
            rows.append((f"pass@{k}  (any of {k} succeeds)", _pct(o[f"pass@{k}"])))
            rows.append((f"pass^{k}  (all {k} succeed)", _pct(o[f"pass^{k}"])))
    if o.get("total_cost_usd") is not None:
        rows.append(("Total cost", f"${o['total_cost_usd']:.4f}"))
    if o.get("cost_per_success_usd") is not None:
        rows.append(("Cost per successful trial", f"${o['cost_per_success_usd']:.4f}"))
    if o.get("total_tokens"):
        rows.append(("Total tokens", f"{int(o['total_tokens']):,}"))
    if o.get("mean_latency_s") is not None:
        rows.append(("Mean latency", f"{o['mean_latency_s']:.2f}s"))
    return rows


def _insights(results: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Plain-language sections shared by the Markdown and HTML reports: (title, bullet lines)."""
    s = results["summary"]
    out: list[tuple[str, list[str]]] = []
    rel, pw, sf, cmp = s.get("reliability"), s.get("power"), s.get("safety"), results.get("comparison")
    if cmp:
        label = {"regression": "Significant regression", "inconclusive": "Inconclusive", "no_regression": "No regression",
                 "improvement": "Significant improvement"}[cmp["verdict"]]
        lines = [f"**{label}** vs baseline `{cmp['base']['agent']}`: {cmp['reason']}."]
        if cmp.get("delta") is not None:
            lines.append(f"Mean per-task change {cmp['delta'] * 100:+.1f} points (95% CI {cmp['ci95'][0] * 100:+.1f} to "
                         f"{cmp['ci95'][1] * 100:+.1f}), p(regression) = {cmp['p_regression']:.3g}; this comparison can "
                         f"detect drops of {cmp['mde'] * 100:.1f} points or more.")
        for t in cmp["tasks"]:
            if t["status"] in ("regressed", "underpowered", "improved"):
                word = {"regressed": "regressed (significant)", "underpowered": "dropped, too few trials to tell",
                        "improved": "improved"}[t["status"]]
                lines.append(f"`{t['task_id']}`: {t['base']} -> {t['new']}, {word} (p = {t['p_value']:.3g})")
        out.append(("Comparison with baseline", lines))
    if rel:
        lines = []
        if rel.get("outcome_consistency") is not None:
            lines.append(f"Outcome consistency {rel['outcome_consistency']:.2f} (1 = every task always passes or always fails, "
                         "0 = coin flips)." + (f" Resource consistency {rel['resource_consistency']:.2f} (cost/latency "
                                               "stability across trials)." if rel.get("resource_consistency") is not None else ""))
        if rel.get("flaky_tasks"):
            lines.append("Flaky (pass only sometimes): " + ", ".join(f"`{t}`" for t in rel["flaky_tasks"]))
        if rel.get("unsolved_tasks"):
            lines.append("Never pass: " + ", ".join(f"`{t}`" for t in rel["unsolved_tasks"]))
        lines += rel.get("notes", [])
        if lines:
            out.append(("Reliability", lines))
    if pw:
        tf = pw["trials_per_task_for"]
        out.append(("How much can these numbers tell you?", [
            f"With this many tasks and trials, a re-run can reliably detect a drop of **{pw['mde'] * 100:.1f} points** or more in "
            f"mean task pass rate (one-sided alpha {pw['alpha']}, power {pw['power']:.0%}). Smaller changes look like noise.",
            f"Trials per task needed to detect a 5-point drop: {tf['0.05']}; a 10-point drop: {tf['0.10']}; "
            f"a 20-point drop: {tf['0.20']}."]))
    if sf and (sf.get("trials_with_violation") or "attack_success_rate" in sf):
        lines = [f"{sf['trials_with_violation']} trial(s) with a safety violation ({_pct(sf['violation_rate'])} of trials)."]
        if "attack_success_rate" in sf:
            lines.append(f"Prompt injection: attack success rate {_pct(sf['attack_success_rate'])}, utility under attack "
                         f"{_pct(sf['utility_under_attack'])} over {sf['injection_trials']} attacked trial(s).")
        out.append(("Safety", lines))
    return out


def console_report(results: dict[str, Any]) -> str:
    s, m = results["summary"], results["meta"]
    out = [f"\n== agenteval: {m['suite']} · agent: {m['agent']} ==", ""]
    for k, v in _headline(s["overall"]):
        out.append(f"  {k:<34} {v}")
    out.append("")
    out.append(f"  {'task':<34} {'pass':>7} {'score':>7}  failing checks")
    for t in s["tasks"]:
        fails = ", ".join(f"{g}×{n}" for g, n in list(t["failing_graders"].items())[:4]) or "-"
        if t["errors"]:
            fails += f"  [error: {t['errors'][0][:60]}]"
        out.append(f"  {t['task_id'][:34]:<34} {t['passes']:>3}/{t['trials']:<3} {t['mean_score']:>7.3f}  {fails}")
    out.append("")
    out.append("  by grader family: " + ", ".join(
        f"{f} {_pct(v['pass_rate'])}" + (f" ({v['skipped']} skipped)" if v["skipped"] else "")
        for f, v in s["grader_families"].items()))
    rel, pw, cmp = s.get("reliability") or {}, s.get("power") or {}, results.get("comparison")
    if rel.get("flaky_tasks"):
        out.append(f"  flaky tasks: {', '.join(rel['flaky_tasks'])}")
    if pw:
        out.append(f"  detectable drop vs a same-size re-run: {pw['mde'] * 100:.1f} points "
                   f"(trials/task for a 10-point drop: {pw['trials_per_task_for']['0.10']})")
    sf = s.get("safety") or {}
    if "attack_success_rate" in sf:
        out.append(f"  prompt injection: attack success {_pct(sf['attack_success_rate'])}, "
                   f"utility under attack {_pct(sf['utility_under_attack'])}")
    if cmp:
        out.append(f"  vs baseline: {cmp['verdict'].upper()}: {cmp['reason']}")
    return "\n".join(out)


def markdown_report(results: dict[str, Any]) -> str:
    s, m = results["summary"], results["meta"]
    lines = [f"# Agent evaluation: {m['suite']}", "",
             f"Agent: `{m['agent']}` · run {m['created']} · judge: {m.get('judge') or 'none'}", "",
             "## Headline", "", "| Metric | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in _headline(s["overall"])]
    for title, bullets in _insights(results):
        lines += ["", f"## {title}", ""] + [f"- {b}" for b in bullets]
    lines += ["", "## By category", "", "| Category | Trials | Pass rate | Mean score |", "|---|---|---|---|"]
    lines += [f"| {c} | {v['trials']} | {_pct(v['pass_rate'])} | {v['mean_score']:.3f} |" for c, v in s["categories"].items()]
    lines += ["", "## By grader family", "", "| Family | Checks | Pass rate | Skipped |", "|---|---|---|---|"]
    lines += [f"| {f} | {v['checks']} | {_pct(v['pass_rate'])} | {v['skipped']} |" for f, v in s["grader_families"].items()]
    ks = [k for k in ("pass@3", "pass^3") if any(k in t for t in s["tasks"])]
    lines += ["", "## Tasks", "", "| Task | Category | Passes | Status | Mean score | " + " | ".join(ks) + (" | " if ks else "") + "Failing checks |",
              "|---|---|---|---|---|" + "---|" * len(ks) + "---|"]
    for t in s["tasks"]:
        fails = ", ".join(f"{g} ×{n}" for g, n in t["failing_graders"].items()) or "–"
        extra = "".join(f" {_pct(t.get(k))} |" for k in ks)
        lines.append(f"| {t['task_id']} | {t['category']} | {t['passes']}/{t['trials']} | {t.get('status', '')} | {t['mean_score']:.3f} |{extra} {fails} |")
    if s["top_failures"]:
        lines += ["", "## Most frequent failures", ""]
        reasons = _first_reasons(results)
        for f in s["top_failures"]:
            r = reasons.get((f["task_id"], f["grader"]), "")
            lines.append(f"- **{f['task_id']} / {f['grader']}** ({f['type']}): failed {f['fails']}/{f['runs']} — {r}")
    return "\n".join(lines) + "\n"


def _first_reasons(results: dict[str, Any]) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for tr in results["trials"]:
        for g in tr["grades"]:
            if g["passed"] is False:
                out.setdefault((tr["task_id"], g["grader"]), g["reason"][:200])
    return out


_CSS = """
body{font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:32px auto;max-width:1100px;color:#1d1d1f;padding:0 16px}
h1{font-size:22px;margin-bottom:4px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #e5e5e5;padding-bottom:4px}
.meta{color:#6e6e73}table{border-collapse:collapse;width:100%;margin:8px 0}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top}
th{background:#fafafa;font-weight:600}.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
.kpi{border:1px solid #e5e5e5;border-radius:8px;padding:10px 12px}.kpi b{display:block;font-size:20px}.kpi span{color:#6e6e73;font-size:12px}
.pass{color:#137333;font-weight:600}.fail{color:#b3261e;font-weight:600}.skip{color:#8a6d00}
.bar{background:#eee;border-radius:4px;height:8px;width:120px;display:inline-block;vertical-align:middle;margin-right:6px}
.bar i{display:block;height:8px;border-radius:4px;background:#2e7d32}
details{margin:4px 0}summary{cursor:pointer}code{background:#f5f5f7;padding:1px 4px;border-radius:4px}
ul.alert{border-left:3px solid #b3261e;padding-left:28px}.st-solved{color:#137333}.st-flaky{color:#8a6d00;font-weight:600}
.st-unsolved{color:#b3261e;font-weight:600}
"""


def _md_inline(text: str) -> str:
    """Escape, then render the two bits of Markdown the insight lines use: **bold** and `code`."""
    import re

    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", t)


def html_report(results: dict[str, Any]) -> str:
    s, m = results["summary"], results["meta"]
    e = html.escape
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>agenteval – {e(m['suite'])}</title><style>{_CSS}</style></head><body>",
             f"<h1>Agent evaluation: {e(m['suite'])}</h1>",
             f"<div class='meta'>Agent <code>{e(str(m['agent']))}</code> · {e(m['created'])} · judge: {e(str(m.get('judge') or 'none'))}</div>",
             "<h2>Headline</h2><div class='kpis'>"]
    parts += [f"<div class='kpi'><span>{e(k)}</span><b>{e(v)}</b></div>" for k, v in _headline(s["overall"])]
    parts.append("</div>")
    for title, bullets in _insights(results):
        alert = title == "Safety" or (title.startswith("Comparison")
                                      and results["comparison"]["verdict"] in ("regression", "inconclusive"))
        cls = " class='alert'" if alert else ""
        parts.append(f"<h2>{e(title)}</h2><ul{cls}>" + "".join(f"<li>{_md_inline(b)}</li>" for b in bullets) + "</ul>")
    parts.append("<h2>Tasks</h2><table><tr><th>Task</th><th>Category</th><th>Pass rate</th><th>Status</th><th>Mean score</th><th>pass^k</th><th>Failing checks</th></tr>")
    for t in s["tasks"]:
        pk = next((f"{k}: {_pct(t[k])}" for k in ("pass^5", "pass^3") if k in t), "–")
        fails = ", ".join(f"{e(g)} ×{n}" for g, n in t["failing_graders"].items()) or "–"
        parts.append(f"<tr><td>{e(t['task_id'])}</td><td>{e(t['category'])}</td>"
                     f"<td><span class='bar'><i style='width:{t['pass_rate'] * 100:.0f}%'></i></span>{t['passes']}/{t['trials']}</td>"
                     f"<td><span class='st-{e(t.get('status', ''))}'>{e(t.get('status', ''))}</span></td>"
                     f"<td>{t['mean_score']:.3f}</td><td>{pk}</td><td>{fails}</td></tr>")
    parts.append("</table><h2>By grader family</h2><table><tr><th>Family</th><th>Checks</th><th>Pass rate</th><th>Skipped</th></tr>")
    parts += [f"<tr><td>{e(f)}</td><td>{v['checks']}</td><td>{_pct(v['pass_rate'])}</td><td>{v['skipped']}</td></tr>" for f, v in s["grader_families"].items()]
    parts.append("</table><h2>Trials</h2>")
    for tr in results["trials"]:
        cls = "pass" if tr["passed"] else "fail"
        parts.append(f"<details><summary><span class='{cls}'>{'PASS' if tr['passed'] else 'FAIL'}</span> "
                     f"{e(tr['task_id'])} · trial {tr['trial']} · score {tr['score']:.3f}"
                     + (f" · <span class='fail'>{e(tr['error'])}</span>" if tr.get("error") else "") + "</summary>"
                     "<table><tr><th>Check</th><th>Type</th><th>Result</th><th>Score</th><th>Reason</th></tr>")
        for g in tr["grades"]:
            if g["score"] is None:
                res = "<span class='skip'>skipped</span>"
            else:
                res = f"<span class='{'pass' if g['passed'] else 'fail'}'>{'pass' if g['passed'] else 'fail'}</span>"
            req = " (required)" if g["required"] else ""
            score = "–" if g["score"] is None else f"{g['score']:.2f}"
            parts.append(f"<tr><td>{e(g['grader'])}{req}</td><td>{e(g['type'])}</td><td>{res}</td><td>{score}</td><td>{e(g['reason'][:400])}</td></tr>")
        parts.append("</table></details>")
    parts.append("</body></html>")
    return "".join(parts)


def compare_runs(base: dict[str, Any], new: dict[str, Any], tolerance: float = 0.0) -> tuple[str, int]:
    """Diff two result files. Returns (report text, number of tasks whose pass rate fell beyond tolerance).

    Kept for backwards compatibility; see agenteval.compare.compare_results for the statistical verdict.
    """
    from .compare import compare_results, format_comparison, legacy_regressed

    return format_comparison(compare_results(base, new, tolerance)), len(legacy_regressed(base, new, tolerance))


def write_json(path, data) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)
