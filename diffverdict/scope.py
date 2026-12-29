"""What a `diffverdict review` looks at: which diff, compared with what, and how to say so in one line.

A review that silently covered less than its reader believes is worse than none, so every scope carries a
label for the report, and input that holds no diff is an error (`EmptyInput`) instead of a clean result.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import threading
from dataclasses import dataclass, field

from . import gitutil
from .diff_parser import parse_diff

# a change that isn't committed yet has no PR title or description; don't count that against it
DRAFT_RULES = ("DOC-NO-TITLE", "DOC-NO-DESC", "DOC-SHORT-DESC", "DOC-NO-WHY")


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
        return _push(repo)
    if a.git:
        return _range(a.git, repo)
    if a.uncommitted:
        return _uncommitted(repo)
    if a.worktree or a.base:
        return _worktree(repo, a.base)
    if a.diff and a.diff != "-":
        with open(a.diff, encoding="utf-8", errors="replace", newline="") as fh:
            return _given(Scope("file", a.diff, fh.read()), a.allow_empty)
    if not a.diff and sys.stdin is not None and sys.stdin.isatty():
        if not gitutil.is_repo(repo):
            raise gitutil.GitError(f"{os.path.abspath(repo)} is not in a git repository; run this in one, or "
                                   "give a diff with --diff FILE")
        return _worktree(repo, None)
    text = _stdin_text() if a.diff else _piped_text(repo)
    if text is None:
        scope = _worktree(repo, None)
        scope.notes.insert(0, "standard input is open but sent no diff, so this is the review of the working tree; "
                              "`--diff -` waits for one")
        return scope
    return _given(Scope("stdin", "diff on standard input", text), a.allow_empty)


# -- standard input ---------------------------------------------------------------------------
FIRST_BYTE = 1.0          # seconds an open but silent input gets before we say something
GIVE_UP = 30.0            # `gh pr diff | diffverdict review` can take a while to print its first line


class _Input:
    """Reads a file descriptor in the background, so that an input nobody writes to can be given up on.
    It reads the descriptor itself: a thread blocked in `sys.stdin.read()` makes the interpreter crash at exit."""

    def __init__(self, fd: int):
        self.fd, self.data = fd, bytearray()
        self.started, self.ended = threading.Event(), threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            while chunk := os.read(self.fd, 1 << 16):
                self.data += chunk
                self.started.set()
        except OSError:
            pass
        self.ended.set()
        self.started.set()

    def text(self) -> str:
        self.ended.wait()
        return self.data.decode("utf-8", "replace")


def _stdin_fd() -> int | None:
    """The descriptor of standard input when it can stay open without sending anything: a pipe or a socket."""
    try:
        fd = sys.stdin.fileno()
        mode = os.fstat(fd).st_mode
    except (AttributeError, OSError, ValueError):       # no stdin, or one that a test replaced
        return None
    return fd if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) else None


def _stdin_text() -> str:
    raw = getattr(sys.stdin, "buffer", None)
    return raw.read().decode("utf-8", "replace") if raw else (sys.stdin.read() if sys.stdin else "")


def _piped_text(repo: str) -> str | None:
    """The diff piped to a bare `diffverdict review`; None to review the working tree instead.

    A coding agent's shell often leaves standard input open with nobody writing to it, and reading that waits
    forever. A shell pipeline is always a pipe, so a silent socket is never a slow `git diff |`. A silent pipe
    may be one, and reviewing something else than the diff that is on its way would be worse than waiting: say
    what we wait for, and stop with an error if nothing comes.
    """
    fd = _stdin_fd()
    if fd is None:
        return _stdin_text()
    source = _Input(fd)
    if not source.started.wait(FIRST_BYTE):
        if stat.S_ISSOCK(os.fstat(fd).st_mode) and gitutil.is_repo(repo):
            return None
        print("diffverdict: waiting for a diff on standard input. To review your working tree instead, run "
              "`diffverdict review --worktree`.", file=sys.stderr, flush=True)
        if not source.started.wait(GIVE_UP):
            raise EmptyInput(f"nothing was reviewed: standard input is open but sent nothing for {GIVE_UP:.0f} "
                             "seconds; --worktree reviews your working tree, `--diff -` waits as long as it takes")
    return source.text()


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
    diff = gitutil.git_diff(["--cached", "-M"], repo, "HEAD" if _has_commits(repo) else "")
    return Scope("staged", "staged changes", diff, draft=True)


def _range(rng: str, repo: str) -> Scope:
    parts = [p for p in re.split(r"\.{2,3}", rng) if p]
    wanted, note = _since_branch_point(rng, repo)
    # not gitutil.diff_range: it refuses branch names with unusual characters, which are fine from a local user
    ends = [p or "HEAD" for p in re.split(r"\.{2,3}", wanted)]
    start = gitutil.run_git(["merge-base", "--end-of-options", ends[0], ends[-1]], repo, check=False).strip()
    diff = gitutil.git_diff(["-M", "--end-of-options", wanted], repo, start or ends[0])
    head = re.split(r"\.{2,3}", rng)[-1] or "HEAD"            # main...HEAD as well as main..HEAD
    msg = gitutil.run_git(["log", "-1", "--format=%s%n%b", "--end-of-options", head, "--"], repo, check=False)
    title, _, body = msg.partition("\n")
    scope = Scope("range", rng, diff, title.strip(), body.strip(), notes=[note] if note else [])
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


def _since_branch_point(rng: str, repo: str) -> tuple[str, str]:
    """`A..B` as `A...B`, and a note when that makes a difference. `git diff A..B` compares the two tips, so what
    others merged into A since B branched off shows up as removed by B. A pull request never shows that."""
    m = re.fullmatch(r"(.*?)\.\.(?!\.)(.*)", rng)
    if not m:
        return rng, ""
    base, head = m.group(1) or "HEAD", m.group(2) or "HEAD"
    ids = [gitutil.run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", x + "^{commit}"], repo,
                           check=False).strip() for x in (base, head)]
    if not all(ids):
        return rng, ""                      # let git say what is wrong with the name
    start = gitutil.run_git(["merge-base", *ids], repo, check=False).strip()
    if not start or start == ids[0]:
        return rng, ""                      # no common history, or nothing happened on the base since
    return f"{base}...{head}", (f"compared with {start[:10]}, where {head} branched off, because {base} has commits "
                                f"that {head} doesn't have")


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


PUSHED = re.compile(r"(\S+) ([0-9a-f]{40,64}) (\S+) ([0-9a-f]{40,64})")


def _pushed_refs() -> list[tuple[str, str, str, str]]:
    """What git tells a pre-push hook on standard input: (local ref, its commit, remote ref, its commit) for each
    ref. Empty when a hook manager or a person runs the command without passing that on."""
    if sys.stdin is None or sys.stdin.isatty():
        return []
    fd = _stdin_fd()
    if fd is None:
        text = _stdin_text()
    else:
        source = _Input(fd)
        text = source.text() if source.started.wait(FIRST_BYTE) else ""
    return [m.groups() for line in text.splitlines() if (m := PUSHED.fullmatch(line.strip()))]


def _push(repo: str) -> Scope:
    refs = [] if os.environ.get("PRE_COMMIT_TO_REF") or os.environ.get("PRE_COMMIT_SOURCE") else _pushed_refs()
    if not refs:
        rng = pre_push_range(repo)
        scope = _range(rng, repo)
        scope.kind, scope.label = "push", f"commits being pushed ({rng})"
        return scope
    # a deletion sends no commits, and a tag's commits are reviewed with their branch
    branches = {sha: (local, remote, old) for local, sha, remote, old in refs
                if sha.strip("0") and not remote.startswith("refs/tags/")}
    scopes = [_pushed_branch(repo, sha, *names) for sha, names in branches.items()]
    if not scopes:
        return Scope("push", "push of tags or deletions, which send no branch", "")
    first = scopes[0]
    if len(scopes) > 1:
        first.diff = "".join(s.diff if s.diff.endswith("\n") or not s.diff else s.diff + "\n" for s in scopes)
        first.label = "commits being pushed (" + ", ".join(s.label for s in scopes) + ")"
        first.notes = [n for s in scopes for n in s.notes] + \
            ["several branches are reviewed as one change, with the message of the first"]
    else:
        first.label = f"commits being pushed ({first.label})"
    return first


def _pushed_branch(repo: str, sha: str, local: str, remote: str, old: str) -> Scope:
    short = lambda ref: re.sub(r"^refs/(heads|remotes)/", "", ref)     # noqa: E731
    name = short(local) if local.startswith("refs/") else short(remote)
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(repo)
    known = bool(old.strip("0")) and gitutil.rev_exists(old, repo)
    if known and (not base or short(remote) == base.removeprefix("origin/")):
        base = old                                      # the default branch itself: what the remote has of it
    elif base and base == short(remote) and not os.environ.get("DIFFVERDICT_BASE"):
        base = None                                     # the local branch being pushed is no base for itself
    if base:
        scope = _range(f"{base}...{sha}", repo)
        scope.label = f"{base[:10] if base == old else base}...{name}"
    else:
        scope = _range(sha, repo)                       # for its message; the diff is replaced below
        scope.diff = gitutil.git_diff(["-M", gitutil.empty_tree(repo), sha], repo)
        scope.base, scope.head, scope.start, scope.commits = "", sha, "", False
        scope.label = f"every file of {name}"
        scope.notes = [f"the remote has no {short(remote)} to compare with, so all files count as new"]
    scope.kind = "push"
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
        return related.from_range(repo, _since_branch_point(rng, repo)[0], cfg)
    return related.checkout(repo, scope.start or scope.base, scope.head, cfg)


def inputs(scope: Scope, rng: str | None, repo: str, cfg: dict) -> dict:
    """What a review takes from the checkout besides the diff: history for the defect risk, provenance, nearby code."""
    from .history import for_diff
    out: dict = {"checkout": lambda: checkout(scope, rng, repo, cfg)} if scope.kind not in ("file", "stdin") else {}
    if scope.base:
        if hist := for_diff(repo, scope.diff, scope.base, scope.head):
            out["history"] = hist
        out.update(provenance_inputs(scope, repo))
    return out


def provenance_inputs(scope: Scope, repo: str) -> dict:
    """Commit messages and Git AI notes of the commits in scope, for AI provenance (provenance.py)."""
    if not scope.commits:
        return {}
    try:
        return {"commit_messages": gitutil.commit_messages(scope.base, scope.head, repo),
                "ai_notes": gitutil.ai_notes(scope.base, scope.head, repo)}
    except gitutil.GitError:
        return {}
