"""What changed since the previous local review: fixed, left, new. For someone (often a coding agent) who works
a change toward a pass and wants to know whether the last edit helped.

Kept in the git directory (`git rev-parse --git-path diffverdict/last.json`), so it is private to this clone,
separate per worktree and never committed. It is information only: nothing here reaches the engine or the exit
code. A run that got greener because tests went away or findings were silenced is called out, since that is the
shortcut a review gate invites.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from . import context as ctx
from . import gitutil
from .diff_parser import parse_diff
from .models import ReviewReport
from .scope import Scope

COMPARED = ("worktree", "uncommitted", "range")      # not hooks: what is staged says nothing about progress
KEEP = 20                                            # scopes remembered (branch and base), newest last
STRICTNESS = {"pass": 0, "review": 1, "fail": 2}
CONFIG_KEYS = ("rules", "suppress", "ignore", "gates", "thresholds", "pillars")


@dataclass
class Since:
    fixed: list[str] = field(default_factory=list)   # "RULE file:line"
    left: int = 0
    new: list[str] = field(default_factory=list)
    before: str = ""                                 # "FAIL 62.0"
    shortcuts: list[str] = field(default_factory=list)

    def line(self) -> str:
        return f"fixed {len(self.fixed)}, left {self.left}, new {len(self.new)} (it was {self.before})"

    def warning(self) -> str:
        return ("this run looks better than the last one, but " + "; ".join(self.shortcuts)
                + ". Check that the problem was fixed, not hidden.") if self.shortcuts else ""


def config_id(config: dict[str, Any]) -> str:
    """Identifies the settings that decide; take it before any flag or scope adjusts the loaded file."""
    cfg = json.dumps({k: config.get(k) for k in CONFIG_KEYS}, sort_keys=True, default=str)
    return hashlib.sha256(cfg.encode()).hexdigest()[:16]


def _signals(diff: str, report: ReviewReport, config: str) -> dict[str, Any]:
    """Counts whose movement explains a score that rose without a fix."""
    from .pillars.quality import CS_SUPPRESS, SUPPRESS
    from .pillars.testing import TEST_DEF, _skips
    tests = skips = silenced = 0
    for f in parse_diff(diff):
        if not ctx.is_code(f.path):
            continue
        csharp = ctx.language(f.path) == "csharp"
        for lines, sign in ((f.added, 1), (f.removed, -1)):
            for l in lines:
                if ctx.is_test(f.path):
                    tests += sign * bool(TEST_DEF.search(l.text))
                    skips += sign * _skips(l.text, f.path)
                silenced += sign * bool(SUPPRESS.search(l.text) or csharp and CS_SUPPRESS.search(l.text))
    return {"tests": tests, "skips": skips, "silenced": silenced, "config": config,
            "ignored": len(report.stats.get("ignored") or [])}


def _snapshot(scope: Scope, report: ReviewReport, signals: dict[str, Any]) -> dict[str, Any]:
    found = []
    for f in report.findings:
        if f.rule.startswith("LLM-"):       # a model words and finds things differently each time
            continue
        # line numbers and counts move with every edit; the quoted line (or the message) says which finding it is
        what = re.sub(r"\d+", "#", f.evidence or f.message)
        where = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "PR")
        found.append({"id": hashlib.sha256(f"{f.rule}|{f.file}|{what}".encode()).hexdigest()[:16],
                      "at": f"{f.rule} {where}"})
    return {"start": scope.start, "decision": report.decision.value, "score": round(report.score, 1),
            "findings": found, "signals": signals}


def compare(old: dict[str, Any], new: dict[str, Any]) -> Since:
    before, after = Counter(f["id"] for f in old["findings"]), Counter(f["id"] for f in new["findings"])

    def only(run: dict[str, Any], other: Counter) -> list[str]:
        spare, out = Counter(other), []
        for f in run["findings"]:
            if spare[f["id"]] > 0:
                spare[f["id"]] -= 1
            else:
                out.append(f["at"])
        return out

    s = Since(only(old, after), sum((before & after).values()), only(new, before),
              f"{old['decision'].upper()} {old['score']:.1f}")
    rank = STRICTNESS[new["decision"]] - STRICTNESS[old["decision"]]
    if rank < 0 or (rank == 0 and new["score"] > old["score"]):
        a, b = old["signals"], new["signals"]
        for key, less, text in (("tests", True, "{n} test case(s) went away"),
                                ("skips", False, "{n} test(s) got skipped"),
                                ("silenced", False, "{n} linter suppression(s) were added"),
                                ("ignored", False, "{n} finding(s) got an ignore comment")):
            n = (a[key] - b[key]) if less else (b[key] - a[key])
            if n > 0:
                s.shortcuts.append(text.format(n=n))
        if a["config"] != b["config"]:
            s.shortcuts.append("the DiffVerdict configuration changed")
    return s


def record(scope: Scope, report: ReviewReport, config: str, repo: str, sources: tuple[str, ...] = ()) -> Since | None:
    """Remember this run and return how it differs from the previous one of the same scope, if there is one.
    `sources` names the optional inputs that ran: without them their findings are missing, not fixed."""
    if scope.kind not in COMPARED or not scope.start:
        return None
    try:
        path = gitutil.private_path("last.json", repo)
        key = f"{gitutil.current_branch(repo) or 'detached'} {scope.kind} {scope.label} {' '.join(sources)}".strip()
    except gitutil.GitError:
        return None
    runs = _load(path)
    now = _snapshot(scope, report, _signals(scope.diff, report, config))
    old = runs.pop(key, None)
    runs[key] = now
    _save(path, dict(list(runs.items())[-KEEP:]))
    try:
        # a commit, a rebase or a merge moves the starting point: findings that left the diff weren't fixed
        return compare(old, now) if old and old.get("start") == now["start"] else None
    except (KeyError, TypeError, AttributeError):        # written by another version
        return None


def _load(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            runs = json.load(fh).get("runs")
        return runs if isinstance(runs, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _save(path: str, runs: dict[str, Any]) -> None:
    """Best effort: a read-only checkout still gets its review."""
    folder, tmp = os.path.dirname(path), ""
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix="last-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "runs": runs}, fh)
        os.replace(tmp, path)
    except OSError:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
