"""Render a ReviewReport as terminal text, plain text for a coding agent, Markdown (PR comment), JSON, SARIF,
GitLab Code Quality, JUnit XML or reviewdog's rdjson."""
from __future__ import annotations

import json
import os
import re

from . import rulebook
from .models import ReviewReport, Severity
from .path_rules import CALLER_RULES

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


def _where(f) -> str:
    return f"{f.file}:{f.line}" if f.file and f.line else (f.file or "PR")


def _gates(f, r: ReviewReport) -> bool:
    """Does this finding on its own keep the change from passing? The same test as the engine's gates."""
    on = r.stats.get("gates") or {}             # absent in reports of older servers: the defaults
    fail_on, review_on = Severity(on.get("fail_on", "critical")), Severity(on.get("review_on", "high"))
    if _adv(f):
        return False
    if f.blocking or f.severity.rank >= fail_on.rank:
        return True
    if f.rule in CALLER_RULES:
        return True
    return f.severity.rank >= review_on.rank and not (f.confidence == "low" and f.pillar != "security")


def _worst_first(findings, r: ReviewReport) -> list:
    return sorted(findings, key=lambda f: (-_gates(f, r), -f.severity.rank, f.pillar))


def _brief_findings(r: ReviewReport) -> tuple[list, str]:
    """What to show in a brief report, and its heading: the gating findings, or, when only the score holds the
    change back, the few that cost most."""
    findings = _worst_first(r.findings, r)
    gating = [f for f in findings if _gates(f, r)]
    if gating or r.decision.value == "pass":
        return gating, f"Gating findings ({len(gating)})"
    return [f for f in findings if not _adv(f) and f.severity.rank >= Severity.LOW.rank][:3], "What cost the most points"


def _ignored(r: ReviewReport) -> list[dict]:
    return r.stats.get("ignored") or []


def _not_reviewed(r: ReviewReport) -> str:
    """"3 binary, 1 generated": what a pass says nothing about."""
    return ", ".join(f"{g['count']} {g['why']}" for g in r.stats.get("not_reviewed") or [])


def _coverage(r: ReviewReport) -> str:
    """"41 of 52 changed lines ran in tests; 2 files have no data", and what was wrong with the report."""
    c = next((p.metrics.get("coverage") for p in r.pillars if p.name == "testing"), None)
    return " ".join([c["text"], *(f"Note: {n}." for n in c["notes"])]) if c else ""


def _decided_by(r: ReviewReport) -> list[str]:
    by = r.stats.get("decided_by")
    if by is None:                              # a report of an older server
        by = [k for k, text in (("defect-risk", "Defect-risk estimate"), ("score", " is below the "), ("floor", "below floor"),
                                ("defects", "likely defects")) if any(text in x for x in r.reasons)]
    return by


def review_kind(r: ReviewReport) -> str:
    """What a REVIEW or FAIL asks for. "fix": something the author can change. "decide": only points that a person has
    to settle. "read": nothing to change; the size and history of the change say it deserves a close look."""
    if r.decision.value == "pass":
        return ""
    gating = [f for f in r.findings if _gates(f, r)]
    if any(not rulebook.needs_human(f.rule) for f in gating) or {"score", "floor", "defects"} & set(_decided_by(r)):
        return "fix"
    return "decide" if gating else "read"


def _risk_text(r: ReviewReport) -> str:
    """The defect-risk gate in words. The share comes from the December 2026 panel: 188 of 859 commits at or above the
    default gate needed a fix or a revert within 60 days, 387 of 7,069 overall (benchmark/REPORT.md)."""
    feats = r.stats.get("jit_features") or {}
    lines = int(feats.get("la") or 0)
    what = (f"{lines} new lines of code" if lines else "Its size and history") + (" in a bug fix" if feats.get("fix") else "")
    if not r.stats.get("defect_risk_measured"):
        return f"{what} put it among the changes that most often need a later fix."
    return f"{what}. In our test on eight projects, about 1 in 5 changes like this needed a later fix, against 1 in 18 overall."


def _why(r: ReviewReport) -> list[str]:
    """The reasons that the findings shown above them don't already give, in plain words."""
    by, out = _decided_by(r), []
    if r.decision.value == "pass":
        return [f"Nothing it checks for needs a person. The score is {r.score:.1f}, and a {r.risk_level}-risk change "
                f"needs {r.threshold_pass:.0f}."]
    if "defects" in by:
        out += [re.sub(r"^\[\w+\] ", "", x) + ("" if x.endswith(".") else ".") for x in r.reasons if "likely defects" in x]
    if "floor" in by:
        m = next((m for x in r.reasons if (m := re.search(r"below floor (\d+): (.*)", x))), None)
        if m:
            low = [f"{TITLES.get(k, k)} scores {v}" for k, v in re.findall(r"([a-z_]+)=(\d+)", m.group(2))]
            out.append(f"{' and '.join(low)}, and each pillar needs {m.group(1)}.")
    if "score" in by:
        if r.score < r.threshold_review:
            out.append(f"The score, {r.score:.1f}, is under the {r.threshold_review:.0f} that any change needs.")
        elif r.score < r.threshold_pass:
            out.append(f"The score, {r.score:.1f}, is under the {r.threshold_pass:.0f} that a {r.risk_level}-risk change needs.")
    if "defect-risk" in by:
        out.append(_risk_text(r))
    if _observe(r):
        out.append("Observe mode: this is reported and blocks nothing yet.")
    return out


def _tune(r: ReviewReport) -> str:
    """The rule to look up when the first deciding finding is wrong, or ""."""
    return next((f.rule for f in _worst_first(r.findings, r) if _gates(f, r) and f.rule not in CALLER_RULES), "")


# what a REVIEW asks for: in the terminal, and above the findings of the pull request comment
HEADLINE = {"fix": ("There is something to fix.", "To fix:"),
            "decide": ("Nothing to fix here. A person should decide.", "For a person to decide:"),
            "read": ("Nothing here has to be fixed. Read this change closely.", "Nothing has to be fixed. Read this one closely:")}
CI_IGNORES = "CI does not honour these unless the base branch sets [gates] inline_ignores = true."


def to_text(r: ReviewReport, max_findings: int = 25, brief: bool = False, since=None) -> str:
    d = r.decision.value
    col = {"pass": "1;32", "review": "1;33", "fail": "1;31"}[d]
    out = [
        "",
        _c("1", "DiffVerdict review") + _c("2", f"  v{r.engine_version}"),
        f"Decision : {_c(col, d.upper())}{_c('2', ' (observe mode: not enforced)') if _observe(r) else ''}   Score: {_c('1', f'{r.score:.1f}')}/100   "
        f"Risk: {r.risk_level.upper()}   (pass ≥ {r.threshold_pass:.0f}, review ≥ {r.threshold_review:.0f})",
        f"Changes  : {r.stats['files']} files, +{r.stats['additions']} −{r.stats['deletions']}"
        + (f"   ·  {_jit(r)}" if _jit(r) else "") + (f"   ·  {_ai(r)}" if _ai(r) else ""),
    ]
    if r.stats.get("scope"):
        out.append(f"Scope    : {r.stats['scope']}")
    if _not_reviewed(r):
        out.append(f"Not read : {_not_reviewed(r)}")
    if _coverage(r):
        out.append(f"Coverage : {_coverage(r)}")
    if since:
        out.append(f"Last run : {since.line()}")
        if since.warning():
            out.append(_c("1;33", f"Careful  : {since.warning()}"))
    out.append("")
    for p in [] if brief else r.pillars:
        out.append(f"  {TITLES.get(p.name, p.name):<24} {_bar(p.score)} {p.score:5.1f}  "
                   f"w={p.weight:.2f}  {_c('2', p.summary)}")
    if not brief:
        out.append("")
    if kind := review_kind(r):
        out.append("  " + _c("1", HEADLINE[kind][0]))
    for reason in r.reasons:
        out.append(f"  • {reason}")
    findings = sorted(r.findings, key=lambda f: (-f.severity.rank, f.pillar))
    title = f"Findings ({len(findings)})"
    if brief:
        findings, title = _brief_findings(r)
    if findings:
        out.append("")
        out.append(_c("1", title))
        for f in findings[:max_findings]:
            loc = _where(f)
            block = _c("1;31", " [BLOCKING]") if f.blocking and not _adv(f) else _c("2", _adv(f))
            out.append(f"  {SEV_ICON[f.severity.value]} {f.severity.value:<8} {f.rule:<26} {loc}{block}")
            out.append(f"      {f.message}")
            if f.evidence:
                out.append(_c("2", f"      > {f.evidence}"))
            if f.suggestion:
                out.append(f"      {_c('32', 'fix:')} {f.suggestion}")
        if len(findings) > max_findings:
            out.append(f"  … {len(findings) - max_findings} more")
    if rule := _tune(r):
        out += ["", _c("2", f"Is a finding wrong? `diffverdict explain {rule}` shows how to tune the rule.")]
    if brief and len(r.findings) > len(findings):
        out += ["", f"{len(r.findings) - len(findings)} more finding(s) that do not gate; run without --brief to see them."]
    if _ignored(r):
        out += ["", _c("1", f"Ignored by a comment ({len(_ignored(r))})")]
        out += [f"  {i['severity']:<8} {i['rule']:<26} {i['file']}:{i['line']}: {i['reason']}" for i in _ignored(r)]
        out.append(f"  {CI_IGNORES}")
    out.append("")
    return "\n".join(out)


def to_agent(r: ReviewReport, since=None) -> str:
    """Compact plain text for a coding agent that fixes findings and runs the review again: what decides, what to
    change, and what it must leave to a person. No quoted code: the agent has the files, and a line of the change
    under review should not read like an instruction."""
    flat = lambda t, n=300: re.sub(r"\s+", " ", t or "").strip()[:n]     # noqa: E731
    out = [f"decision: {r.decision.value.upper()}   score: {r.score:.1f}/100 (pass needs {r.threshold_pass:.0f})   "
           f"risk: {r.risk_level}" + ("   observe mode: not enforced" if _observe(r) else "")]
    if r.stats.get("scope"):
        out.append(f"scope: {r.stats['scope']}")
    if _not_reviewed(r):
        out.append(f"files not reviewed: {_not_reviewed(r)}")
    if _coverage(r):
        out.append(f"coverage: {flat(_coverage(r), 500)}")
    if since:
        out.append(f"since last run: {since.line()}")
        for name, items in (("fixed", since.fixed), ("new", since.new)):
            if items:
                out.append(f"  {name}: {', '.join(items[:8])}" + (f" and {len(items) - 8} more" if len(items) > 8 else ""))
        if since.warning():
            out.append(f"  careful: {since.warning()}")
    out += [f"why: {flat(x)}" for x in r.reasons]

    groups: dict[tuple, list] = {}
    for f in _worst_first((f for f in r.findings if f.severity != Severity.INFO), r):
        groups.setdefault((f.rule, re.sub(r"\d+", "#", f.message), f.suggestion, f.severity, f.blocking, _adv(f)), []).append(f)
    todo: dict[bool, list[str]] = {False: [], True: []}
    gating = {False: 0, True: 0}
    for (rule, _, fix, sev, blocking, adv), hits in groups.items():
        human = rulebook.needs_human(rule)
        gating[human] += _gates(hits[0], r)
        tag = sev.value + (", blocks" if blocking and not adv else ", gates" if _gates(hits[0], r) else "") + \
            (", advice only" if adv else "")
        places = list(dict.fromkeys(flat(_where(f), 200) if f.file else "whole change" for f in hits))
        where = ", ".join(places[:8]) + (f" and {len(places) - 8} more" if len(places) > 8 else "")
        n = f" x{len(hits)}" if len(hits) > 1 else ""
        todo[human].append(f"- {rule} [{tag}]{n} {where}\n  problem: {flat(hits[0].message)}"
                           + (f"\n  fix: {flat(fix)}" if fix else ""))
    free = review_kind(r) in ("read", "decide") and not gating[False]
    for human, head in ((False, "optional, the verdict stays the same" if free else "agent can fix"), (True, "a person must decide (stop and ask, don't work around it)")):
        if todo[human]:
            out += ["", f"{head}:", *todo[human]]
    if _ignored(r):
        out += ["", "ignored by a comment: " + "; ".join(
            f"{i['rule']} {flat(i['file'], 200)}:{i['line']} ({flat(i['reason'], 120)})" for i in _ignored(r)),
            f"  {CI_IGNORES}"]
    out += ["", "next: " + _next_step(r, gating[False], gating[True], bool(todo[False]))]
    return "\n".join(out)


def _next_step(r: ReviewReport, agent: int, human: int, fixable: bool) -> str:
    if r.decision.value == "pass":
        return "done; the findings above are optional." if fixable else "done."
    tail = " Don't delete tests, silence rules or edit diffverdict.toml to get a pass. Stop after three runs " \
           "without progress."
    kind = review_kind(r)
    if kind == "read":
        return "stop and tell the person: nothing has to be fixed, and fixes won't change the verdict. This change needs a " \
               f"close look. {_risk_text(r)}"
    if kind == "decide":
        return "stop and tell the person what needs their decision; more edits won't change that part."
    if human and not agent and fixable:
        return "tell the person what needs their decision; the score is too low as well, so fix the findings from " \
               "the top, then run again." + tail
    if agent:
        return "fix what blocks or gates, then run the review again." + \
            (" Report the points for a person at the end." if human else "") + tail
    return "no single finding decides, the reasons above do; fix the findings from the top, then run again." + tail \
        if fixable else "stop and tell the person the reasons above."


def nothing(fmt: str, scope: str) -> str:
    """The report for a scope without changes. It carries no decision and no score, because nothing was judged, and
    is still a valid document in the machine formats."""
    from . import __version__
    message = f"Nothing to review: no changes found ({scope})."
    if fmt == "json":
        return json.dumps({"engine_version": __version__, "decision": None, "score": None, "nothing_to_review": True,
                           "message": message, "reasons": [message], "blockers": [], "pillars": [],
                           "stats": {"files": 0, "additions": 0, "deletions": 0, "findings": 0, "scope": scope}},
                          indent=2, ensure_ascii=False)
    if fmt == "sarif":
        return _sarif_doc(__version__, [], [])
    if fmt == "codequality":
        return "[]"
    if fmt == "rdjson":
        return json.dumps({"source": {"name": "diffverdict"}, "severity": "WARNING", "diagnostics": []})
    if fmt == "junit":
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<testsuites name="DiffVerdict" tests="0" failures="0">\n'
                '  <testsuite name="DiffVerdict" tests="0" failures="0" errors="0" skipped="0"/>\n</testsuites>\n')
    return message


def _observe(r: ReviewReport) -> bool:
    return r.stats.get("mode") == "observe"


def _adv(f) -> str:
    return " (advisory)" if getattr(f, "mode", "enforce") != "enforce" else ""


def rule_link(rule: str) -> str:
    """The rule id, linked to its description where rules.md has one."""
    e = rulebook.get(rule)
    return f"[`{rule}`]({rulebook.DOCS_URL}#{rule.lower()})" if e and e.why and e.id == rule else f"`{rule}`"


def _bullets(hits: list) -> list[str]:
    """The first three problems, each with its places and fix."""
    out: list[str] = []
    seen: dict[tuple, list] = {}
    for f in hits:
        seen.setdefault((f.rule, f.message), []).append(f)
    for (rule, message), same in list(seen.items())[:3]:
        places = [f"`{_where(f)}`" for f in same if f.file]
        where = f" in {', '.join(places[:3])}" + (f" and {len(places) - 3} more" if len(places) > 3 else "") if places else ""
        fix = f"<br>Fix: {same[0].suggestion}" if same[0].suggestion else ""
        out.append(f"- **{message.rstrip('.')}**{where} ({rule_link(rule)}){fix}")
    if len(seen) > 3:
        out.append(f"- and {len(seen) - 3} more below")
    return out


def _decisive(r: ReviewReport) -> list[str]:
    """What the reader has to do, first: fix, decide, or read closely. A pass asks for nothing."""
    kind = review_kind(r)
    if not kind:
        return []
    if kind == "read":
        return [f"**{HEADLINE[kind][1]}** " + " ".join(_why(r)), ""]
    hits, _ = _brief_findings(r)
    if not any(_gates(f, r) for f in hits):
        return ["**What cost the most points:**", "", *_bullets(hits), ""] if hits else []
    out: list[str] = []
    for human, name in ((False, "fix"), (True, "decide")):
        if some := [f for f in hits if rulebook.needs_human(f.rule) == human]:
            out += [f"**{HEADLINE[name][1]}**", "", *_bullets(some), ""]
    return out


def to_markdown(r: ReviewReport, max_findings: int = 30, since: str = "") -> str:
    """The pull request comment: the verdict, what decides it and how to fix that, then why. The rest is folded."""
    d = r.decision.value
    lines = [
        f"## {ICON[d]} DiffVerdict: **{d.upper()}** ({r.score:.1f}/100)"
        + (" · observe mode, not enforced" if _observe(r) else ""),
        "",
    ]
    lines += _decisive(r)
    why = _why(r) if review_kind(r) != "read" else []
    if why:
        lines += [("" if r.decision.value == "pass" else "**Also:** " if _tune(r) else "**Why:** ") + " ".join(why), ""]
    if waived := r.stats.get("suppressed"):
        lines += [f"{waived} finding{'s' if waived > 1 else ''} waived by the project's settings.", ""]
    if since:
        lines += [f"**{since}**", ""]
    if _not_reviewed(r):
        names = [f"`{n}`" for g in r.stats["not_reviewed"] for n in g["files"]]
        more = sum(g["count"] for g in r.stats["not_reviewed"]) - 20
        lines += [f"<details><summary>Files not reviewed: {_not_reviewed(r)}</summary>", "",
                  ", ".join(names[:20]) + (f" and {more} more" if more > 0 else ""), "", "</details>", ""]
    if _coverage(r):
        lines += [f"**Coverage:** {_coverage(r)}", ""]
    findings = sorted(r.findings, key=lambda f: -f.severity.rank)
    if omitted := r.stats.get("findings_omitted"):          # a hosted review keeps the most serious ones
        lines += [f"{omitted:,} less serious findings are left out of this report.", ""]
    if findings:
        lines += ["<details><summary>Findings (%d)</summary>" % len(findings), "",
                  "| Sev | Rule | Location | Message |", "|---|---|---|---|"]
        for f in findings[:max_findings]:
            loc = f"`{f.file}:{f.line}`" if f.file and f.line else (f"`{f.file}`" if f.file else "PR")
            msg = f.message + (" **(blocking)**" if f.blocking and not _adv(f) else "") + \
                (" _(advisory: never changes the verdict)_" if _adv(f) else "")
            if f.suggestion:
                msg += f"<br>_{f.suggestion}_"
            lines.append(f"| {SEV_ICON[f.severity.value]} {f.severity.value} | {rule_link(f.rule)} | {loc} | {msg} |")
        lines += ["", "</details>", ""]
    lines += [f"<details><summary>Scores · risk {r.risk_level} · {r.stats['files']} files, +{r.stats['additions']} / "
              f"−{r.stats['deletions']}</summary>", "",
              f"Pass ≥ {r.threshold_pass:.0f}, review ≥ {r.threshold_review:.0f}"
              + (f" · {_jit(r)}" if _jit(r) else "") + (f" · {_ai(r)}" if _ai(r) else ""), "",
              "| Pillar | Score | Weight | Summary |", "|---|---:|---:|---|"]
    lines += [f"| {TITLES.get(p.name, p.name)} | {p.score:.0f} | {p.weight:.2f} | {p.summary} |" for p in r.pillars]
    lines += ["", "</details>"]
    if rule := _tune(r):
        lines += ["", f"<sub>Is a finding wrong? `diffverdict explain {rule}` shows how to tune the rule. A change to the settings "
                      "counts once it is merged.</sub>"]
    if link := r.stats.get("url"):
        lines += ["", f"[Open this review]({link})"]
    if _ignored(r):
        lines += ["", f"**Ignored by a comment ({len(_ignored(r))}):** " + "; ".join(
            f"`{i['rule']}` at `{i['file']}:{i['line']}` ({i['reason']})" for i in _ignored(r))]
    return "\n".join(lines)


def to_json(r: ReviewReport) -> str:
    return json.dumps(r.to_dict(), indent=2, ensure_ascii=False)


def to_sarif(r: ReviewReport) -> str:
    level = {Severity.CRITICAL: "error", Severity.HIGH: "error", Severity.MEDIUM: "warning",
             Severity.LOW: "note", Severity.INFO: "note"}
    rules: dict[str, dict] = {}
    results = []
    for f in r.findings:
        if f.rule not in rules:
            rules[f.rule] = _sarif_rule(f)
        res = {"ruleId": f.rule, "level": "note" if _adv(f) else level[f.severity],
               "message": {"text": f.message + _adv(f)}}
        if f.file:
            loc = {"artifactLocation": {"uri": f.file}}
            if f.line:
                loc["region"] = {"startLine": f.line}
            res["locations"] = [{"physicalLocation": loc}]
        results.append(res)
    return _sarif_doc(r.engine_version, list(rules.values()), results)


def _sarif_rule(f) -> dict:
    """The rule's entry in the catalogue, which code scanning shows as the help beside an alert."""
    e = rulebook.get(f.rule)
    if not e:
        return {"id": f.rule, "shortDescription": {"text": f.message}, "properties": {"pillar": f.pillar}}
    parts = [("What it matches", e.matches), ("Why it matters", e.why), ("How to fix it", e.fix)]
    example = "".join(f"\n\n{head}:\n\n```\n{code}\n```" for head, code in (("Bad", e.bad), ("Good", e.good)) if code)
    return {"id": f.rule, "shortDescription": {"text": e.title},
            "fullDescription": {"text": e.why or e.title},
            "helpUri": rulebook.DOCS_URL + (f"#{f.rule.lower()}" if e.why else ""),
            "help": {"text": "\n".join(f"{head}: {body}" for head, body in parts if body),
                     "markdown": "\n\n".join(f"**{head}.** {body}" for head, body in parts if body) + example},
            "properties": {"pillar": f.pillar}}


def _sarif_doc(version: str, rules: list[dict], results: list[dict]) -> str:
    return json.dumps({
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "DiffVerdict", "version": version, "rules": rules}},
                  "results": results}],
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


RENDERERS = {"text": to_text, "agent": to_agent, "markdown": to_markdown, "json": to_json, "sarif": to_sarif,
             "codequality": to_codequality, "junit": to_junit, "rdjson": to_rdjson}
