"""Two rules that a person writes as paths: "if this changes, that must change too" (`[[together]]` in
diffverdict.toml) and "for this task, touch only these" (`diffverdict review --allowed-paths GLOB`).

Patterns are those of CODEOWNERS, like everywhere else in the configuration (actions.path_matches); no regular
expressions. Decision 0025.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from . import context as ctx
from .actions import path_matches
from .models import FileChange, PullRequest

KEYS = ("when", "expect", "message", "mode")
MODES = ("comment", "review")
# asked for by the person who started the review. The reviewed change can edit the configuration, so no setting of it
# (rules, waivers, gates, observe mode) weakens them
CALLER_RULES = frozenset({"RISK-OUT-OF-SCOPE"})


def glob_problem(pattern: Any) -> str:
    """Why a pattern can't work, or ""."""
    if not isinstance(pattern, str) or not pattern.strip():
        return "is empty or not text"
    if pattern.startswith("!") or re.search(r"[\[\]{}\\]", pattern):
        return "uses !, [ ], { } or \\, which these patterns don't have (only *, ** and ?)"
    if ".." in pattern.split("/"):
        return "has .. in it; paths start at the top of the repository"
    return ""


def matches_any(paths: Iterable[str], patterns: Iterable[str]) -> bool:
    patterns = list(patterns)
    return any(path_matches(p, g) for p in paths for g in patterns)


def _names(f: FileChange) -> list[str]:
    return list(dict.fromkeys(p for p in (f.path, f.old_path) if p))


# -- [[together]] -----------------------------------------------------------------------------
def pair_problems(pairs: Any, tracked: Iterable[str] = ()) -> list[str]:
    """What is wrong with the `[[together]]` tables. Such an entry is skipped, so it has to be said."""
    if not pairs:
        return []
    if not isinstance(pairs, list):
        return ["`together` must be written as [[together]], one table for each pair"]
    out, tracked = [], list(tracked)
    for i, pair in enumerate(pairs, 1):
        name = f"[[together]] number {i}"
        if not isinstance(pair, dict):
            out.append(f"{name} is not a table")
            continue
        if unknown := sorted(set(pair) - set(KEYS)):
            out.append(f"{name} has the unknown key {', '.join(unknown)} (known: {', '.join(KEYS)})")
        if pair.get("mode", "comment") not in MODES:
            out.append(f"{name}: mode must be comment or review, so it has no effect")
        if not isinstance(pair.get("message", ""), str):
            out.append(f"{name}: message must be text, so it has no effect")
        for key in ("when", "expect"):
            globs = pair.get(key)
            if not isinstance(globs, list) or not globs:
                out.append(f"{name} needs `{key}`, a list of paths, so it has no effect")
                continue
            for g in globs:
                if why := glob_problem(g):
                    out.append(f"{name}: {key} {g!r} {why}")
                elif tracked and not any(path_matches(p, g) for p in tracked):
                    out.append(f"{name}: {key} {g!r} matches no file of this repository")
    return out


def _usable(pair: Any) -> bool:
    return isinstance(pair, dict) and pair.get("mode", "comment") in MODES and isinstance(pair.get("message", ""), str) \
        and all(isinstance(pair.get(k), list) and pair[k] and not any(glob_problem(g) for g in pair[k])
                for k in ("when", "expect"))


def _content_changed(f: FileChange) -> bool:
    """False when only the file mode or white space differs."""
    if f.status != "modified" or f.is_binary:
        return True
    flat = lambda lines: re.sub(r"\s+", "", "".join(l.text for l in lines))         # noqa: E731
    return flat(f.added) != flat(f.removed)


def missing_partners(pairs: Any, pr: PullRequest) -> list[tuple[dict[str, Any], list[str]]]:
    """(pair, the files that triggered it) for each pair of which only the first half changed."""
    if not isinstance(pairs, list) or not pairs:
        return []
    present = [n for f in pr.files for n in _names(f)] + list(pr.extras.get("ignored_paths") or [])
    out = []
    for pair in pairs:
        if not _usable(pair) or matches_any(present, pair["expect"]):
            continue
        if hits := [f.path for f in pr.files if _content_changed(f) and matches_any(_names(f), pair["when"])]:
            out.append((pair, hits))
    return out


# -- --allowed-paths --------------------------------------------------------------------------
def check_globs(globs: Any) -> None:
    if not isinstance(globs, list) or not globs:
        raise ValueError("the allowed paths must be a list with at least one path")
    for g in globs:
        if why := glob_problem(g):
            raise ValueError(f"allowed path {g!r} {why}")


def check_allowed(globs: list[str], files: list[FileChange], tracked: Iterable[str] = ()) -> None:
    """A limit that can't work is an error: it would flag everything, or be believed to hold."""
    check_globs(globs)
    known = {*tracked, *(n for f in files for n in _names(f))}
    for g in globs:
        if not any(path_matches(p, g) for p in known):
            raise ValueError(f"allowed path {g!r} matches no file of the repository or of this change; "
                             "is it spelled right, and does it start at the top of the repository?")


def outside(files: list[FileChange], globs: list[str]) -> list[str]:
    """The changed files outside every allowed path. A rename counts with both of its names. Nothing is allowed
    silently: a lockfile is listed too, and called one."""
    out = []
    for f in files:
        for name in _names(f):
            if not matches_any([name], globs):
                out.append(name + (" (lockfile)" if ctx.is_lockfile(name) else ""))
    return sorted(set(out))
