"""What a `diffverdict review` looks at: which diff, compared with what, and how to say so in one line.

A review that silently covered less than its reader believes is worse than none, so every scope carries a
label for the report, and input that holds no diff is an error (`EmptyInput`) instead of a clean result.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field

from . import gitutil
from .diff_parser import parse_diff

# a change that isn't committed yet has no PR title or description; don't count that against it
DRAFT_RULES = ("DOC-NO-TITLE", "DOC-NO-DESC", "DOC-SHORT-DESC", "DOC-NO-WHY", "RISK-NO-CONTEXT")


class EmptyInput(Exception):
    """The input that should hold a diff holds none: the command that wrote it most likely failed."""


@dataclass
class Scope:
    kind: str                         # worktree | uncommitted | staged | push | range | file | stdin
    label: str                        # "origin/main...working tree"
    diff: str
    title: str = ""
    description: str = ""
    base: str = ""                    # revisions for the history features and the commit trailers
    head: str = ""
    start: str = ""                   # commit id the change starts from; "" when it isn't known
    commits: bool = False             # base..head holds commits of the change, with their messages
    draft: bool = False               # nothing committed yet, so no title or description to judge
    untracked: int = 0
    notes: list[str] = field(default_factory=list)

    def line(self) -> str:
        n = len(parse_diff(self.diff))
        new = f" ({self.untracked} untracked)" if self.untracked else ""
        return f"{self.label}, {n} file{'' if n == 1 else 's'}{new}"


def from_args(a: argparse.Namespace) -> Scope:
    """The scope the `review` flags ask for. In a terminal with no flags: everything since the base branch."""
    repo = a.repo or "."
    asked = [flag for flag, on in (("--diff", a.diff), ("--git", a.git), ("--staged", a.staged),
                                   ("--pre-push", a.pre_push), ("--uncommitted", a.uncommitted),
                                   ("--worktree / --base", a.worktree or a.base)) if on]
    if len(asked) > 1:
        raise gitutil.GitError(f"pick one of {' and '.join(asked)}: they review different things")
    if a.staged:
        return _staged(repo)
    if a.pre_push:
        rng = pre_push_range(repo)
        scope = _range(rng, repo)
        scope.kind, scope.label = "push", f"commits being pushed ({rng})"
        return scope
    if a.git:
        return _range(a.git, repo)
    if a.uncommitted:
        return _uncommitted(repo)
    if a.worktree or a.base:
        return _worktree(repo, a.base)
    if a.diff and a.diff != "-":
        with open(a.diff, encoding="utf-8", errors="replace") as fh:
            return _given(Scope("file", a.diff, fh.read()), a.allow_empty)
    if not a.diff and sys.stdin is not None and sys.stdin.isatty():
        if not gitutil.is_repo(repo):
            raise gitutil.GitError(f"{os.path.abspath(repo)} is not in a git repository; run this in one, or "
                                   "give a diff with --diff FILE")
        return _worktree(repo, None)
    raw = getattr(sys.stdin, "buffer", None)
    text = raw.read().decode("utf-8", "replace") if raw else (sys.stdin.read() if sys.stdin else "")
    return _given(Scope("stdin", "diff on standard input", text), a.allow_empty)


def _given(scope: Scope, allow_empty: bool) -> Scope:
    where = "standard input" if scope.kind == "stdin" else scope.label
    if scope.diff.strip():
        if not parse_diff(scope.diff):
            raise EmptyInput(f"nothing was reviewed: no file changes found in {where}; it is not a unified diff "
                             "(the output of `git diff`)")
    elif not allow_empty:
        raise EmptyInput(f"nothing was reviewed: {where} is empty, so the command that should have written the "
                         "diff probably failed (--allow-empty accepts an empty diff; --worktree reviews your "
                         "working tree)")
    return scope


def _has_commits(repo: str) -> bool:
    return gitutil.rev_exists("HEAD", repo)


def _staged(repo: str) -> Scope:
    diff = gitutil.run_git([*gitutil.DIFF, "--cached", "-M"], repo)
    return Scope("staged", "staged changes", diff, draft=True)


def _range(rng: str, repo: str) -> Scope:
    # not gitutil.diff_range: it refuses branch names with unusual characters, which are fine from a local user
    diff = gitutil.run_git([*gitutil.DIFF, "-M", "--end-of-options", rng, "--"], repo)
    parts = [p for p in re.split(r"\.{2,3}", rng) if p]
    head = re.split(r"\.{2,3}", rng)[-1] or "HEAD"            # main...HEAD as well as main..HEAD
    msg = gitutil.run_git(["log", "-1", "--format=%s%n%b", "--end-of-options", head, "--"], repo, check=False)
    title, _, body = msg.partition("\n")
    scope = Scope("range", rng, diff, title.strip(), body.strip())
    if parts:
        scope.base, scope.head = parts[0], parts[-1] if len(parts) > 1 else "HEAD"
    if ".." in rng and parts:
        scope.commits = True
        try:
            scope.start = gitutil.merge_base(scope.base, repo, scope.head)
        except gitutil.GitError:
            pass
    elif ".." not in rng:
        scope.label = f"{rng}...working tree"
        new = len(gitutil.untracked_files(repo))
        if new:
            scope.notes.append(f"{new} untracked file{'s are' if new > 1 else ' is'} not part of `--git {rng}`; "
                               "--uncommitted reviews new files too")
    return scope


def _uncommitted(repo: str, notes: list[str] | None = None) -> Scope:
    new = gitutil.untracked_files(repo)
    if not _has_commits(repo):
        return Scope("uncommitted", "working tree (no commits yet)",
                     gitutil.worktree_diff(gitutil.empty_tree(repo), repo, new), draft=True, untracked=len(new),
                     notes=notes or [])
    start = gitutil.run_git(["rev-parse", "HEAD"], repo).strip()
    notes = (notes or []) + _many(new)
    return Scope("uncommitted", "uncommitted changes since HEAD", gitutil.worktree_diff(start, repo, new),
                 base="HEAD", head="HEAD", start=start, draft=True, untracked=len(new), notes=notes)


def _many(new: list[str]) -> list[str]:
    return [f"{len(new)} untracked files were read as new; list generated ones in .gitignore to leave them out"] \
        if len(new) > 200 else []


def _worktree(repo: str, base: str | None) -> Scope:
    base = base or os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(repo)
    if not _has_commits(repo):
        return _uncommitted(repo)
    if not base:
        return _uncommitted(repo, ["no base branch found (origin/HEAD, main, master or develop), so commits are not "
                                   "covered; name one with --base BRANCH"])
    if not gitutil.rev_exists(base, repo):
        raise gitutil.GitError(f"base {base!r} is not a commit or branch here; fetch it, or pass --base BRANCH")
    try:
        start = gitutil.merge_base(base, repo)
    except gitutil.GitError:
        raise gitutil.GitError(f"{base} and HEAD have no common history here; in a shallow clone run "
                               "`git fetch --unshallow`") from None
    new = gitutil.untracked_files(repo)
    scope = Scope("worktree", f"{base}...working tree", gitutil.worktree_diff(start, repo, new), base=start,
                  head="HEAD", start=start, untracked=len(new), notes=_many(new))
    if start == gitutil.run_git(["rev-parse", "HEAD"], repo).strip():
        scope.draft = True
    else:
        scope.commits = True
        scope.title, scope.description = gitutil.last_commit_message("HEAD", repo)
    return scope


def pre_push_range(repo: str) -> str:
    """The commits a push would send: pre-commit's PRE_COMMIT_FROM_REF..TO_REF, else <default base>...HEAD."""
    to_ref = os.environ.get("PRE_COMMIT_TO_REF") or os.environ.get("PRE_COMMIT_SOURCE") or "HEAD"
    from_ref = os.environ.get("PRE_COMMIT_FROM_REF") or os.environ.get("PRE_COMMIT_ORIGIN") or ""
    if from_ref and from_ref.strip("0") and gitutil.rev_exists(from_ref, repo):
        return f"{from_ref}...{to_ref}"
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(repo)
    if not base:
        raise gitutil.GitError("can't tell what is being pushed; set DIFFVERDICT_BASE (e.g. origin/main)")
    return f"{base}...{to_ref}"


def checkout(scope: Scope, rng: str | None, repo: str, cfg: dict):
    """Where the LLM reviewer can read the code around the change (related.py)."""
    from . import related
    if scope.kind == "staged":
        return related.checkout(repo, "HEAD", related.INDEX, cfg)
    if scope.kind in ("worktree", "uncommitted"):
        return related.checkout(repo, scope.start, related.WORKTREE, cfg)
    if rng:
        return related.from_range(repo, rng, cfg)
    return related.checkout(repo, scope.start or scope.base, scope.head, cfg)


def provenance_inputs(scope: Scope, repo: str) -> dict:
    """Commit messages and Git AI notes of the commits in scope, for AI provenance (provenance.py)."""
    if not scope.commits:
        return {}
    try:
        return {"commit_messages": gitutil.commit_messages(scope.base, scope.head, repo),
                "ai_notes": gitutil.ai_notes(scope.base, scope.head, repo)}
    except gitutil.GitError:
        return {}
