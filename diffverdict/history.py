"""History features for the defect-risk model: who changes the code, and how the files have fared.

JIT defect-prediction studies group change metrics into size, diffusion, purpose, *history* and
*experience* (Kamei et al. 2013). The last two need the repository, not just the diff:

    exp          commits by the change's author in the previous 180 days (developer experience;
                 Mockus & Weiss 2000: experienced authors introduce fewer defects)
    file_fixes   bug-fix commits that touched the changed files in the previous 90 days
                 (files that keep needing fixes keep needing fixes; Kim et al. 2007, "bug cache")
    ndev         distinct authors of the changed files in the previous 90 days (NDEV, Kamei et al.;
                 more hands on a file correlate with more defects)

The same definitions are used live (`from_git`, when DiffVerdict runs inside a checkout) and in the
git backtest (`Tracker`, which walks history once), so a model fitted on the backtest means the same
thing at review time. When no history is available the features are left out and the model uses its
training mean for them.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict, deque
from typing import Iterable

from .gitutil import GitError, _check_rev, run_git

FIX = re.compile(r"(?i)\b(fix(es|ed)?|bug|hotfix|regression|broken|crash(es)?|repair|patch|"
                 r"correct(s|ed)?|resolve[sd]?)\b")
EXP_DAYS, FILE_DAYS = 180, 90


def from_payload(value: object) -> dict[str, float]:
    """The three counts as a client sent them to a server that has no checkout. ValueError when they aren't counts."""
    keys = {"exp", "file_fixes", "ndev"}
    if not isinstance(value, dict) or set(value) != keys or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1e6 for v in value.values()):
        raise ValueError("'history' must hold the numbers exp, file_fixes and ndev, each from 0 to 1,000,000")
    return {k: float(value[k]) for k in sorted(keys)}


class Tracker:
    """Incremental history over commits visited oldest first (used by the git backtest)."""

    def __init__(self) -> None:
        self.by_author: dict[str, deque] = defaultdict(deque)
        self.fixes_by_file: dict[str, deque] = defaultdict(deque)
        self.authors_by_file: dict[str, deque] = defaultdict(deque)

    @staticmethod
    def _trim(q: deque, cutoff: dt.datetime) -> None:
        while q and q[0][0] < cutoff:
            q.popleft()

    def features(self, author: str, when: dt.datetime, files: Iterable[str]) -> dict[str, float]:
        a = self.by_author[author.lower()]
        self._trim(a, when - dt.timedelta(days=EXP_DAYS))
        fixes, devs = 0, set()
        for f in files:
            q = self.fixes_by_file[f]
            self._trim(q, when - dt.timedelta(days=FILE_DAYS))
            fixes += len(q)
            d = self.authors_by_file[f]
            self._trim(d, when - dt.timedelta(days=FILE_DAYS))
            devs |= {x[1] for x in d}
        return {"exp": float(len(a)), "file_fixes": float(fixes), "ndev": float(len(devs - {author.lower()}))}

    def add(self, author: str, when: dt.datetime, files: Iterable[str], title: str) -> None:
        self.by_author[author.lower()].append((when, 1))
        fix = bool(FIX.search(title or ""))
        for f in files:
            self.authors_by_file[f].append((when, author.lower()))
            if fix:
                self.fixes_by_file[f].append((when, 1))


def from_git(repo: str, files: list[str], author: str | None = None, rev: str = "HEAD") -> dict[str, float] | None:
    """Live history features for a change about to land on top of `rev`. None outside a git checkout."""
    try:
        _check_rev(rev)
        if not author:
            author = run_git(["log", "-1", "--format=%ae", "--end-of-options", rev], repo).strip()
        exp = run_git(["rev-list", "--count", f"--since={EXP_DAYS}.days", f"--author={author}",
                       "--end-of-options", rev], repo).strip()
        paths = [f for f in files if f][:200]
        log = run_git(["log", f"--since={FILE_DAYS}.days", "--name-only", "--format=%x1e%ae%x1f%s",
                       "--end-of-options", rev, "--", *paths], repo) if paths else ""
    except GitError:
        return None
    wanted, fixes, devs = set(paths), 0, set()
    for rec in log.split("\x1e"):
        if not rec.strip():
            continue
        head, *names = rec.strip("\n").split("\n")
        email, _, subject = head.partition("\x1f")
        devs.add(email.lower())
        if FIX.search(subject):        # per touched file, as Tracker counts it
            fixes += sum(1 for n in names if n.strip() in wanted)
    return {"exp": float(int(exp or 0)), "file_fixes": float(fixes), "ndev": float(len(devs - {author.lower()}))}


def for_diff(repo: str, diff: str, base: str, head: str = "HEAD") -> dict[str, float] | None:
    """History features for a diff between `base` and `head`: author of `head`, files in the diff,
    history as of `base` (what the repository looked like before the change)."""
    from .diff_parser import parse_diff
    try:
        author = run_git(["log", "-1", "--format=%ae", "--end-of-options", _check_rev(head)], repo).strip()
    except GitError:
        return None
    files = sorted({p for f in parse_diff(diff) for p in (f.path, f.old_path) if p})
    return from_git(repo, files, author, base)
