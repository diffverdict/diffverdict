"""Small git helpers shared by the CI runner, the MCP server and the Claude Code hook.

Revisions are always passed after `--end-of-options`, so a value such as `--output=/x` can never be
read by git as an option (several callers take the revision range from outside input).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading

# The parser reads git's a/ and b/ prefixes, which diff.noprefix and diff.mnemonicPrefix change; an external
# diff tool (diff.external) prints something that is not a diff at all; diff.relative leaves out everything outside
# the current folder. None of them may hide a change.
DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-relative", "--src-prefix=a/", "--dst-prefix=b/")

_SAFE_REV = re.compile(r"^[\w./@^~{}:+-]+$")


class GitError(RuntimeError):
    pass


def _check_rev(rev: str) -> str:
    if not rev or rev.startswith("-") or not _SAFE_REV.match(rev):
        raise GitError(f"refusing unsafe git revision {rev!r}")
    return rev


def run_git(args: list[str], repo: str = ".", check: bool = True, env: dict[str, str] | None = None,
            stdin: str | None = None) -> str:
    try:
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env={**os.environ, **env} if env else None,
                           input=stdin)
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


def current_branch(repo: str = ".") -> str:
    """The checked-out branch, or "" on a detached HEAD."""
    return run_git(["symbolic-ref", "--short", "-q", "HEAD"], repo, check=False).strip()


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
    return run_git([*DIFF, "-M", "--end-of-options", rng], repo)


def tracked_files(repo: str) -> list[str]:
    """Every file of the index, relative to the top of the repository; [] outside one."""
    try:
        return [p for p in run_git(["ls-files", "-z"], toplevel(repo)).split("\0") if p]
    except GitError:
        return []


def differs(rev: str, repo: str) -> list[str]:
    """Tracked files whose working copy isn't what `rev` holds (without one: what is staged)."""
    try:
        return [p for p in run_git(["diff", "--name-only", "-z", *(["--end-of-options", rev] if rev else []), "--"],
                                   toplevel(repo)).split("\0") if p]
    except GitError:
        return []


def untracked_files(repo: str = ".") -> list[str]:
    """New files git doesn't know yet and doesn't ignore, relative to the top of the repository."""
    return [p for p in run_git(["ls-files", "--others", "--exclude-standard", "-z"], toplevel(repo)).split("\0") if p]


def worktree_diff(rev: str, repo: str = ".", untracked: list[str] | None = None) -> str:
    """`rev` against the files on disk: later commits, staged and unstaged changes, plus the `untracked` files
    (`git diff` leaves those out without a word)."""
    args = [*DIFF, "-M", "--end-of-options", _check_rev(rev), "--"]
    if not untracked:
        return run_git(args, repo)
    root = toplevel(repo)
    try:
        # one git call for all of them: mark the new files as "to be added" in a copy of the index, so the real
        # one stays as the user left it
        with tempfile.TemporaryDirectory(prefix="diffverdict-") as tmp:
            index = os.path.join(root, run_git(["rev-parse", "--git-path", "index"], root).strip())
            env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
            if os.path.exists(index):
                # with its timestamp: git uses it to notice files edited right after the index was written
                shutil.copy2(index, env["GIT_INDEX_FILE"])
            run_git(["--literal-pathspecs", "add", "--intent-to-add", "--pathspec-from-file=-", "--pathspec-file-nul"],
                    root, env=env, stdin="\0".join(p for p in untracked if not p.endswith("/")))
            return run_git(args, root, env=env)
    except (GitError, OSError):
        pass                        # an older git, an unreadable file: read them one by one
    out = run_git(args, repo)
    for path in untracked:
        # --no-index exits 1 when the files differ, which is always the case here
        out += run_git([*DIFF, "--no-index", "--", os.devnull, path], root, check=False)
    return out


def merge_base(base: str, repo: str = ".", head: str = "HEAD") -> str:
    return run_git(["merge-base", "--end-of-options", _check_rev(base), _check_rev(head)], repo).strip()


def diff_against_worktree(base: str, repo: str = ".", include_untracked: bool = True) -> str:
    """Everything that differs from the merge base of `base`: commits, staged, unstaged and new files."""
    return worktree_diff(merge_base(base, repo), repo, untracked_files(repo) if include_untracked else None)


def empty_tree(repo: str = ".") -> str:
    """The id of the empty tree: what a repository without commits is compared against."""
    return run_git(["hash-object", "-t", "tree", os.devnull], repo).strip()


def private_path(name: str, repo: str = ".") -> str:
    """Where DiffVerdict may keep `name` inside the git directory (each worktree has its own)."""
    path = run_git(["rev-parse", "--git-path", f"diffverdict/{name}"], repo).strip()
    return path if os.path.isabs(path) else os.path.join(repo, path)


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


def read_git(args: list[str], repo: str = ".", timeout: float = 20.0, max_bytes: int = 8_000_000) -> bytes:
    """Output of a read-only git command, at most `max_bytes` of it; b"" when it fails or takes too long.

    For optional context (related.py): a slow or huge repository must cost a bounded amount of time and
    memory, and a missing object in a partial clone must not start a download.
    """
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        p = subprocess.Popen(["git", "-C", repo, "--no-pager", *args], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
    except OSError:
        return b""
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        p.kill()
    timer = threading.Timer(timeout, stop)
    timer.start()
    try:
        assert p.stdout is not None
        out = p.stdout.read(max_bytes + 1)
        if len(out) > max_bytes:
            p.kill()
    finally:
        timer.cancel()
        p.stdout.close()
        p.wait()
    return b"" if timed_out.is_set() else out[:max_bytes]
