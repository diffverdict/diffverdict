"""Render a ReviewReport as terminal text, Markdown (PR comment), JSON, SARIF, GitLab Code Quality,
JUnit XML or reviewdog's rdjson."""
from __future__ import annotations

import json
import os

from .models import ReviewReport, Severity

ICON = {"pass": "✅", "review": "🟡", "fail": "⛔"}
SEV_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵", "info": "⚪"}
TITLES = {"security": "Security", "risk": "Risk & Blast Radius", "quality": "Code Quality",
          "testing": "Testing", "documentation": "Documentation & Intent", "ai_hygiene": "AI Hygiene",
          "agent_eval": "Agent Reliability", "llm_review": "LLM Review"}


def _jit(r) -> str:
    p = r.stats.get("jit_risk")
    if p is None:
        return ""
    band = "high" if p >= 0.5 else "elevated" if p >= 0.25 else "low"
    return f"defect risk {p:.0%} ({band})"


def _ai(r) -> str:
    from .provenance import label
    p = r.stats.get("provenance") or {}
    if not p.get("ai_assisted"):
        return ""
    return "AI-assisted: " + ", ".join(label(a) for a in p.get("agents", []))


def _color() -> bool:
    return os.environ.get("NO_COLOR") is None and os.isatty(1)


def _c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if _color() else s


def _bar(score: float, width: int = 20) -> str:
    n = round(score / 100 * width)
    col = "32" if score >= 75 else "33" if score >= 55 else "31"
    return _c(col, "█" * n) + _c("2", "░" * (width - n))


def to_text(r: ReviewReport, max_findings: int = 25) -> str:
    d = r.decision.value
    col = {"pass": "1;32", "review": "1;33", "fail": "1;31"}[d]
    out = [
        "",
        _c("1", "DiffVerdict review") + _c("2", f"  v{r.engine_version}"),
        f"Decision : {_c(col, d.upper())}{_c('2', ' (observe mode: not enforced)') if _observe(r) else ''}   Score: {_c('1', f'{r.score:.1f}')}/100   "
        f"Risk: {r.risk_level.upper()}   (pass ≥ {r.threshold_pass:.0f}, review ≥ {r.threshold_review:.0f})",
        f"Changes  : {r.stats['files']} files, +{r.stats['additions']} −{r.stats['deletions']}"
        + (f"   ·  {_jit(r)}" if _jit(r) else "") + (f"   ·  {_ai(r)}" if _ai(r) else ""),
        "",
    ]
    for p in r.pillars:
        out.append(f"  {TITLES.get(p.name, p.name):<24} {_bar(p.score)} {p.score:5.1f}  "
                   f"w={p.weight:.2f}  {_c('2', p.summary)}")
    out.append("")
    for reason in r.reasons:
        out.append(f"  • {reason}")
    findings = sorted(r.findings, key=lambda f: (-f.severity.rank, f.pillar))
    if findings:
        out.append("")
        out.append(_c("1", f"Findings ({len(findings)})"))
        for f in findings[:max_findings]:
            loc = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "PR")
            block = _c("1;31", " [BLOCKING]") if f.blocking and not _adv(f) else _c("2", _adv(f))
            out.append(f"  {SEV_ICON[f.severity.value]} {f.severity.value:<8} {f.rule:<26} {loc}{block}")
            out.append(f"      {f.message}")
            if f.evidence:
                out.append(_c("2", f"      > {f.evidence}"))
        if len(findings) > max_findings:
            out.append(f"  … {len(findings) - max_findings} more")
    out.append("")
    return "\n".join(out)


def _observe(r: ReviewReport) -> bool:
    return r.stats.get("mode") == "observe"


def _adv(f) -> str:
    return " (advisory)" if getattr(f, "mode", "enforce") != "enforce" else ""


def to_markdown(r: ReviewReport, max_findings: int = 30) -> str:
    d = r.decision.value
    lines = [
        f"## {ICON[d]} DiffVerdict: **{d.upper()}** ({r.score:.1f}/100)"
        + (" · observe mode, not enforced" if _observe(r) else ""),
        "",
        f"Risk level **{r.risk_level}** · {r.stats['files']} files · +{r.stats['additions']} / "
        f"−{r.stats['deletions']} · pass ≥ {r.threshold_pass:.0f}, review ≥ {r.threshold_review:.0f}"
        + (f" · {_jit(r)}" if _jit(r) else "") + (f" · {_ai(r)}" if _ai(r) else ""),
        "",
        "| Pillar | Score | Weight | Summary |",
        "|---|---:|---:|---|",
    ]
    for p in r.pillars:
        lines.append(f"| {TITLES.get(p.name, p.name)} | {p.score:.0f} | {p.weight:.2f} | {p.summary} |")
    lines += ["", "**Why:** " + " ".join(r.reasons), ""]
    findings = sorted(r.findings, key=lambda f: -f.severity.rank)
    if findings:
        lines += ["<details><summary>Findings (%d)</summary>" % len(findings), "",
                  "| Sev | Rule | Location | Message |", "|---|---|---|---|"]
        for f in findings[:max_findings]:
            loc = f"`{f.file}:{f.line}`" if f.file and f.line else (f"`{f.file}`" if f.file else "PR")
            msg = f.message + (" **(blocking)**" if f.blocking and not _adv(f) else "") + \
                (" _(advisory: never changes the verdict)_" if _adv(f) else "")
            if f.suggestion:
                msg += f"<br>_{f.suggestion}_"
            lines.append(f"| {SEV_ICON[f.severity.value]} {f.severity.value} | `{f.rule}` | {loc} | {msg} |")
        lines += ["", "</details>"]
    return "\n".join(lines)


def to_json(r: ReviewReport) -> str:
    return json.dumps(r.to_dict(), indent=2, ensure_ascii=False)


def to_sarif(r: ReviewReport) -> str:
    level = {Severity.CRITICAL: "error", Severity.HIGH: "error", Severity.MEDIUM: "warning",
             Severity.LOW: "note", Severity.INFO: "note"}
    rules = {}
    results = []
    for f in r.findings:
        rules.setdefault(f.rule, {"id": f.rule, "shortDescription": {"text": f.message},
                                  "properties": {"pillar": f.pillar}})
        res = {"ruleId": f.rule, "level": "note" if _adv(f) else level[f.severity],
               "message": {"text": f.message + _adv(f)}}
        if f.file:
            loc = {"artifactLocation": {"uri": f.file}}
            if f.line:
                loc["region"] = {"startLine": f.line}
            res["locations"] = [{"physicalLocation": loc}]
        results.append(res)
    return json.dumps({
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "DiffVerdict", "version": r.engine_version,
                                      "rules": list(rules.values())}}, "results": results}],
    }, indent=2)


CODEQUALITY_SEVERITY = {Severity.INFO: "info", Severity.LOW: "minor", Severity.MEDIUM: "major",
                        Severity.HIGH: "critical", Severity.CRITICAL: "blocker"}


def to_codequality(r: ReviewReport) -> str:
    """GitLab Code Quality report (CodeClimate subset), shown in the merge request widget.

    GitLab needs a file path for every entry, so PR-level findings (title, description, size) are
    left out here; they are still in the markdown comment.
    """
    import hashlib
    out = []
    for f in r.findings:
        if not f.file:
            continue
        line = f.line or 1
        fp = hashlib.sha256(f"{f.rule}|{f.file}|{line}|{f.message}".encode()).hexdigest()
        out.append({
            "type": "issue",
            "check_name": f.rule,
            "description": f"{f.message}" + (" (blocking)" if f.blocking else ""),
            "categories": ["Security" if f.pillar == "security" else "Bug Risk" if f.pillar == "risk"
                           else "Style" if f.pillar == "quality" else "Clarity"],
            "severity": "info" if _adv(f) else CODEQUALITY_SEVERITY[f.severity],
            "fingerprint": fp,
            "location": {"path": f.file, "lines": {"begin": line}},
        })
    return json.dumps(out, indent=2, ensure_ascii=False)


def to_junit(r: ReviewReport) -> str:
    """JUnit XML, the test-report format every CI reads (Jenkins, Azure Pipelines, CircleCI, Bitbucket).

    One `gate` test case that fails on FAIL and REVIEW (Jenkins' junit step then marks the build
    unstable), one failing case per finding of medium severity or worse, and one passing case per
    pillar without such findings.
    """
    from xml.sax.saxutils import escape, quoteattr

    d = r.decision.value
    cases = []
    gate = f'    <testcase classname="diffverdict" name="gate: {d.upper()} ({r.score:.1f}/100)"'
    if r.decision.value == "pass":
        cases.append(gate + "/>")
    else:
        why = "\n".join(r.reasons)
        cases.append(f'{gate}>\n      <failure type="{d}" message={quoteattr(d.upper() + ": " + why[:500])}>'
                     f"{escape(why)}</failure>\n    </testcase>")
    serious = [f for f in r.findings if f.severity.rank >= Severity.MEDIUM.rank and not _adv(f)]
    for f in sorted(serious, key=lambda f: (-f.severity.rank, f.pillar)):
        loc = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "PR")
        attrs = f'classname={quoteattr("diffverdict." + f.pillar)} name={quoteattr(f"{f.rule} at {loc}")}'
        if f.file:
            attrs += f" file={quoteattr(f.file)}"
            if f.line:
                attrs += f' line="{f.line}"'
        body = "\n".join(x for x in (f.message + (" (blocking)" if f.blocking else ""),
                                     f.evidence and f"> {f.evidence}", f.suggestion) if x)
        cases.append(f"    <testcase {attrs}>\n      <failure type={quoteattr(f.severity.value)} "
                     f"message={quoteattr(f.message[:500])}>{escape(body)}</failure>\n    </testcase>")
    flagged = {f.pillar for f in serious}
    for p in r.pillars:
        if p.name not in flagged:
            name = f"{TITLES.get(p.name, p.name)}: {p.score:.0f}/100"
            cases.append(f'    <testcase classname={quoteattr("diffverdict." + p.name)} name={quoteattr(name)}/>')
    failures = sum("<failure" in c for c in cases)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<testsuites name="DiffVerdict" tests="{len(cases)}" failures="{failures}">\n'
            f'  <testsuite name="DiffVerdict" tests="{len(cases)}" failures="{failures}" errors="0" skipped="0">\n'
            + "\n".join(cases) + "\n  </testsuite>\n</testsuites>\n")


RDJSON_SEVERITY = {Severity.CRITICAL: "ERROR", Severity.HIGH: "ERROR", Severity.MEDIUM: "WARNING",
                   Severity.LOW: "INFO", Severity.INFO: "INFO"}


def to_rdjson(r: ReviewReport) -> str:
    """reviewdog Diagnostic Format (`reviewdog -f=rdjson`). reviewdog turns it into inline review
    comments on GitHub, GitLab, Bitbucket, Gitea and Gerrit. Findings without a file are left out."""
    diags = []
    for f in sorted((f for f in r.findings if f.file), key=lambda f: -f.severity.rank):
        msg = f.message + (" (blocking)" if f.blocking else "") + (f"\n{f.suggestion}" if f.suggestion else "")
        diags.append({"message": msg + _adv(f), "severity": "INFO" if _adv(f) else RDJSON_SEVERITY[f.severity],
                      "location": {"path": f.file, "range": {"start": {"line": f.line or 1}}},
                      "code": {"value": f.rule}})
    return json.dumps({"source": {"name": "diffverdict"}, "severity": "WARNING", "diagnostics": diags},
                      indent=2, ensure_ascii=False)


RENDERERS = {"text": to_text, "markdown": to_markdown, "json": to_json, "sarif": to_sarif,
             "codequality": to_codequality, "junit": to_junit, "rdjson": to_rdjson}
