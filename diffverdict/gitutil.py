"""Small git helpers shared by the CI runner, the MCP server and the Claude Code hook.

Revisions are always passed after `--end-of-options`, so a value such as `--output=/x` can never be
read by git as an option (several callers take the revision range from outside input).
"""
from __future__ import annotations

import os
import re
import subprocess

_SAFE_REV = re.compile(r"^[\w./@^~{}:+-]+$")


class GitError(RuntimeError):
    pass


def _check_rev(rev: str) -> str:
    if not rev or rev.startswith("-") or not _SAFE_REV.match(rev):
        raise GitError(f"refusing unsafe git revision {rev!r}")
    return rev


def run_git(args: list[str], repo: str = ".", check: bool = True) -> str:
    try:
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise GitError("git is not installed") from e
    if check and p.returncode != 0:
        raise GitError(p.stderr.strip() or f"git {' '.join(args)} failed")
    return p.stdout


def is_repo(repo: str = ".") -> bool:
    try:
        return run_git(["rev-parse", "--is-inside-work-tree"], repo).strip() == "true"
    except GitError:
        return False


def toplevel(repo: str = ".") -> str:
    return run_git(["rev-parse", "--show-toplevel"], repo).strip()


def rev_exists(rev: str, repo: str = ".") -> bool:
    try:
        run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", _check_rev(rev) + "^{commit}"], repo)
        return True
    except GitError:
        return False


def default_base(repo: str = ".") -> str | None:
    """The branch a feature branch is most likely compared against."""
    try:
        ref = run_git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], repo).strip()
        if ref:
            return ref.removeprefix("refs/remotes/")
    except GitError:
        pass
    for cand in ("origin/main", "origin/master", "main", "master", "origin/develop", "develop"):
        if rev_exists(cand, repo):
            return cand
    return None


def diff_range(rng: str, repo: str = ".") -> str:
    """`git diff` for a range like `main...HEAD` or `abc123..def456`."""
    parts = [p for p in re.split(r"\.{2,3}", rng) if p]
    if not parts:
        raise GitError(f"empty revision range {rng!r}")
    for part in parts:
        _check_rev(part)
    return run_git(["diff", "--no-color", "--no-ext-diff", "-M", "--end-of-options", rng], repo)


def diff_against_worktree(base: str, repo: str = ".", include_untracked: bool = True) -> str:
    """Everything that differs from the merge base of `base`: commits, staged, unstaged and new files."""
    mb = run_git(["merge-base", "--end-of-options", _check_rev(base), "HEAD"], repo).strip()
    out = run_git(["diff", "--no-color", "--no-ext-diff", "-M", "--end-of-options", mb], repo)
    if include_untracked:
        root = toplevel(repo)
        for path in run_git(["ls-files", "--others", "--exclude-standard", "-z"], root).split("\0"):
            if not path:
                continue
            # --no-index exits 1 when the files differ, which is always the case here
            out += run_git(["diff", "--no-color", "--no-ext-diff", "--no-index", "--", os.devnull, path],
                           root, check=False)
    return out


def commit_messages(base: str, head: str, repo: str = ".", limit: int = 200) -> list[str]:
    """Full messages of the commits in base..head (newest first), for AI provenance trailers."""
    out = run_git(["log", f"--max-count={limit}", "--format=%B%x00", "--end-of-options",
                   f"{_check_rev(base)}..{_check_rev(head)}"], repo, check=False)
    return [m.strip() for m in out.split("\x00") if m.strip()]


def ai_notes(base: str, head: str, repo: str = ".", limit: int = 200) -> list[str]:
    """Git AI notes (`refs/notes/ai`, written by git-ai and similar tools) on the commits in base..head."""
    if not run_git(["rev-parse", "--verify", "--quiet", "refs/notes/ai"], repo, check=False).strip():
        return []
    out = run_git(["log", f"--max-count={limit}", "--notes=ai", "--format=%N%x00", "--end-of-options",
                   f"{_check_rev(base)}..{_check_rev(head)}"], repo, check=False)
    return [n.strip() for n in out.split("\x00") if n.strip()]


def last_commit_message(rev: str = "HEAD", repo: str = ".") -> tuple[str, str]:
    msg = run_git(["log", "-1", "--format=%s%n%b", "--end-of-options", _check_rev(rev)], repo, check=False)
    title, _, body = msg.partition("\n")
    return title.strip(), body.strip()
