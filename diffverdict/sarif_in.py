"""Import findings from other analyzers (Semgrep, CodeQL, Bandit, gosec, ...) via SARIF 2.1.0.

AI review products run dozens of linters and SAST tools and merge the results; this is the
stdlib way to do the same. Only results on lines the PR adds are kept (pre-existing problems are
not this PR's fault). Mapping:

    level error   -> high        security-tagged (CWE / "security" tag) -> Security pillar
    level warning -> medium      everything else                         -> Code Quality pillar
    level note    -> low

    diffverdict review --git main...HEAD --sarif semgrep.sarif --sarif codeql.sarif
"""
from __future__ import annotations

import json
from typing import Any

from .models import FileChange, Finding, Severity

LEVEL = {"error": Severity.HIGH, "warning": Severity.MEDIUM, "note": Severity.LOW, "none": Severity.INFO}


def _d(v: Any) -> dict[str, Any]:
    """SARIF arrives from the network on the platform: treat a field of the wrong type as absent."""
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _s(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _norm_path(uri: str) -> str:
    uri = _s(uri).replace("file://", "")
    for prefix in ("./", "/github/workspace/", "/builds/"):
        if uri.startswith(prefix):
            uri = uri[len(prefix):]
    return uri.lstrip("/")


def _rule_meta(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rules = {}
    for r in _l(_d(_d(run.get("tool")).get("driver")).get("rules")):
        if isinstance(r, dict) and _s(r.get("id")):
            rules[r["id"]] = r
    return rules


def _is_security(rule: dict[str, Any], result: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in _l(_d(rule.get("properties")).get("tags"))] + \
           [str(t).lower() for t in _l(_d(result.get("properties")).get("tags"))]
    return any("security" in t or t.startswith("cwe") or "external/cwe" in t for t in tags) or \
        "security-severity" in _d(rule.get("properties"))


def load_sarif(docs: list[dict[str, Any]], files: list[FileChange]) -> list[Finding]:
    added = {f.path: {l.number for l in f.added} for f in files}
    out: list[Finding] = []
    seen = set()
    for doc in docs:
        for run in _l(_d(doc).get("runs")):
            run = _d(run)
            tool = _s(_d(_d(run.get("tool")).get("driver")).get("name")) or "sarif"
            meta = _rule_meta(run)
            for res in _l(run.get("results")):
                res = _d(res)
                locs = _l(res.get("locations"))
                if not locs:
                    continue
                phys = _d(_d(locs[0]).get("physicalLocation"))
                path = _norm_path(_d(phys.get("artifactLocation")).get("uri", ""))
                line = _d(phys.get("region")).get("startLine")
                if not isinstance(line, int) or isinstance(line, bool):
                    continue
                match = next((p for p in added if p == path or p.endswith("/" + path) or path.endswith("/" + p)), None)
                if match is None or line not in added[match]:
                    continue
                rid = _s(res.get("ruleId")) or "rule"
                rule = meta.get(rid, {})
                level = _s(res.get("level")) or _s(_d(rule.get("defaultConfiguration")).get("level")) or "warning"
                sev = LEVEL.get(level, Severity.MEDIUM)
                sec_sev = _d(rule.get("properties")).get("security-severity")
                try:   # CodeQL's CVSS-like score
                    if sec_sev is not None and float(sec_sev) >= 9.0:
                        sev = Severity.CRITICAL
                except (TypeError, ValueError):
                    pass
                key = (match, line, rid)
                if key in seen:
                    continue
                seen.add(key)
                msg = (_s(_d(res.get("message")).get("text")) or _s(_d(rule.get("shortDescription")).get("text"))
                       or rid)
                out.append(Finding(pillar="security" if _is_security(rule, res) else "quality",
                                   rule=f"EXT-{tool}-{rid}"[:80], severity=sev, message=f"[{tool}] {msg}"[:300],
                                   file=match, line=line, confidence="medium",
                                   suggestion=_s(_d(rule.get("help")).get("text"))[:300] or None))
    return out


def read_sarif_files(paths: list[str]) -> list[dict[str, Any]]:
    docs = []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            docs.append(json.load(fh))
    return docs
