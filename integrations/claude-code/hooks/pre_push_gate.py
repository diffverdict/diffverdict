#!/usr/bin/env python3
"""Claude Code PreToolUse hook: run DiffVerdict before Claude pushes a branch or opens a PR/MR.

Triggers on Bash commands containing `git push`, `gh pr create` or `glab mr create`, and reviews what would
be pushed (base...branch) with the repository's diffverdict.toml. The hook runs before the command does, so when
the same command also commits, it reviews the working tree: the commit doesn't exist yet.

    PASS    say nothing; the normal permission flow continues
    REVIEW  ask the user to confirm (DIFFVERDICT_HOOK_ON_REVIEW=allow|ask|deny, default ask)
    FAIL    deny; Claude sees the findings and is expected to fix them

Environment:
    DIFFVERDICT_BASE           base to compare against (default: the remote's default branch)
    DIFFVERDICT_HOOK_ON_REVIEW what to do on REVIEW: ask (default), allow or deny
    DIFFVERDICT_HOOK_DISABLE=1 turn the hook off

Works as a plugin hook (CLAUDE_PLUGIN_ROOT is set) or copied anywhere inside a DiffVerdict checkout.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or str(Path(__file__).resolve().parents[3])
sys.path.insert(0, ROOT)

TRIGGER = re.compile(
    r"(?:^|[\s;&|(`])(?:"
    r"git(?:\s+-{1,2}[\w-]+(?:[= ](?!push\b)\S+)?)*\s+push\b"   # git [-C dir] [-c k=v] push
    r"|gh\s+pr\s+create\b"
    r"|glab\s+mr\s+create\b)")


def triggered(command: str) -> bool:
    return bool(TRIGGER.search(command))


@dataclass
class Push:
    """What a shell command is about to push, as far as it can be read without running it."""
    folder: str
    heads: list[str] = field(default_factory=list)      # branches named in the command; none = the current one
    commits: bool = False                               # it commits first
    message: str = ""
    sends: bool = False                                 # False: only tags or deletions
    unclear: str = ""                                   # what we could not work out


SEPARATORS = ";&|()\n"
PUSH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
PR_VALUE = {"--head", "-H", "--source-branch", "-s"}


def _commands(line: str) -> list[list[str]] | None:
    """The simple commands of a shell line, in order. None when its quoting can't be read."""
    # `2>&1` and `> log`: not arguments, and the `&` in the first is no separator
    line = re.sub(r"\d?>&\d|&>>?\s*\S+", " ", line.replace("\\\n", " "))
    lex = shlex.shlex(line, posix=True, punctuation_chars=SEPARATORS)
    lex.whitespace, lex.commenters, lex.whitespace_split = " \t\r", "", True
    out: list[list[str]] = [[]]
    try:
        for tok in lex:
            if tok and not tok.strip(SEPARATORS):
                out += [[c] for c in tok if c in "()"] + [[]]
            elif not (not out[-1] and re.match(r"\w+=", tok)):      # FOO=1 git push
                out[-1].append(tok)
    except ValueError:
        return None
    return [c for c in map(_without_redirects, out) if c]


def _without_redirects(argv: list[str]) -> list[str]:
    out, skip = [], False
    for tok in argv:
        m = re.match(r"\d?(>>?|<)", tok)
        if not skip and not m:
            out.append(tok)
        skip = bool(m) and m.end() == len(tok)          # `> log`: the file is the next word
    return out


def _message(text: str) -> str:
    """A commit message, also when it is written as `-m "$(cat <<'EOF' ... EOF)"`."""
    m = re.match(r"\$\(cat <<-?\s*['\"]?(\w+)['\"]?\n(.*?)\n\s*\1\s*\)?\s*$", text, re.S)
    return (m.group(2) if m else text).strip()


def _git_args(argv: list[str], folder: str) -> tuple[str, list[str]]:
    """(folder, arguments from the subcommand on) of a git command: `git -C x -c k=v push` -> (x, [push])."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "-C" and i + 1 < len(argv):
            folder = os.path.join(folder, os.path.expanduser(argv[i + 1]))
        i += 2 if argv[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
    return folder, argv[i:]


def _positional(args: list[str], takes_value: set[str]) -> list[str]:
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in takes_value:
            skip = True
        elif not a.startswith("-"):
            out.append(a)
    return out


def read_push(command: str, cwd: str) -> Push:
    """Follow the command up to its push or pull request: folder, branch, and whether it commits on the way."""
    p = Push(cwd)
    shell, outer = cwd, []              # the shell's folder, and those of the subshells around it
    pushes = 0
    commands = _commands(command)
    if commands is None:
        p.commits = bool(re.search(r"\bgit\b[^;&|\n]*\scommit\b", command))
        p.sends, p.unclear = True, "the command could not be read completely"
        return p
    current = ""                        # the branch a `git switch` in the command leaves us on
    for argv in commands:
        if argv[0] == "(":
            outer.append(shell)
        elif argv[0] == ")":
            shell = outer.pop() if outer else shell
        elif argv[0] == "cd" and len(argv) > 1:
            shell = os.path.join(shell, os.path.expanduser(argv[1]))
        elif argv[0] in ("gh", "glab") and argv[1:3] in (["pr", "create"], ["mr", "create"]):
            named = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a in PR_VALUE] + \
                [a.split("=", 1)[1] for a in argv if a.startswith(("--head=", "--source-branch="))]
            pushes, p.folder, p.sends = pushes + 1, shell, True
            p.heads += [h.rsplit(":", 1)[-1] for h in named[:1]] or ([current] if current else [])
        elif argv[0] == "git":
            folder, args = _git_args(argv, shell)
            sub, rest = (args[0], args[1:]) if args else ("", [])
            if sub == "commit":
                p.commits = True
                for i, a in enumerate(rest):
                    if re.fullmatch(r"-[a-zA-Z]*m|--message", a) and i + 1 < len(rest):
                        p.message = p.message or _message(rest[i + 1])
                    elif a.startswith("--message="):
                        p.message = p.message or _message(a.split("=", 1)[1])
            elif sub in ("checkout", "switch") and "--" not in rest:
                names = _positional(rest, set())
                new = any(a in ("-b", "-B", "-c", "-C", "--create", "--orphan") for a in rest)
                current = names[0] if names and not new else ""
            elif sub == "merge" and not any(a in ("--abort", "--quit") for a in rest):
                p.heads += _positional(rest, {"-m", "-F", "-s", "-X", "--into-name"})     # what it brings in
            elif sub in ("cherry-pick", "rebase", "pull", "reset", "revert", "am"):
                p.unclear = f"it runs `git {sub}` before the push"
            elif sub == "push":
                refs = _positional(rest, PUSH_VALUE)[1:]
                if any(a in ("--all", "--branches", "--mirror") for a in rest):
                    p.unclear = "it pushes every branch"
                sources = [r.lstrip("+").split(":", 1)[0] for r in refs]
                pushes += 1
                if "--delete" in rest or "-d" in rest or refs and not any(sources) or "--tags" in rest and not refs:
                    continue                        # sends no branch; a later push in the command may
                if p.sends and p.folder != folder:
                    p.unclear = "it pushes from two folders"
                p.folder, p.sends = folder, True
                p.heads += ["HEAD" if s == "@" else s for s in sources if s] or ([current] if current else [])
    if not pushes:
        p.folder, p.sends, p.unclear = shell, True, "the push in it could not be located"
    return p


def pr_text(command: str) -> tuple[str, str]:
    """Title/body passed to `gh pr create` / `glab mr create`, if any."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return "", ""
    title = body = ""
    for i, tok in enumerate(argv):
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if tok in ("--title", "-t"):
            title = nxt
        elif tok.startswith("--title="):
            title = tok.split("=", 1)[1]
        elif tok in ("--body", "-b", "--description", "-d"):
            body = nxt
        elif tok.startswith(("--body=", "--description=")):
            body = tok.split("=", 1)[1]
    return title, body


def decide(payload: dict) -> dict | None:
    """Return the hook's JSON output, or None to stay silent."""
    if os.environ.get("DIFFVERDICT_HOOK_DISABLE") == "1" or payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not triggered(command):
        return None

    from diffverdict import gitutil
    from diffverdict.config import load_config
    from diffverdict.engine import ReviewEngine
    from diffverdict.mcp_server import summarize
    from diffverdict.models import Decision
    from diffverdict.pillars.agent_eval import load_agent_eval

    cwd = payload.get("cwd") or os.getcwd()
    push = read_push(command, cwd)
    if not push.sends:
        return None
    if not gitutil.is_repo(push.folder):
        if not gitutil.is_repo(cwd):
            return None
        push.folder, push.unclear = cwd, f"{push.folder} is not a git repository here"
    root = gitutil.toplevel(push.folder)
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(root)
    if not base:
        return None
    here = gitutil.current_branch(root)
    heads, tags = [], 0
    for h in dict.fromkeys(push.heads):
        name = h.removeprefix("refs/heads/")
        if h == "HEAD":
            heads.append(here or h)
            continue
        if gitutil.rev_exists("refs/heads/" + name, root):
            heads.append(name)
        elif h.startswith("refs/tags/") or gitutil.rev_exists("refs/tags/" + h, root):
            tags += 1
        elif gitutil.rev_exists(h, root):
            heads.append(h)
        elif not push.commits:                  # a new branch the same command creates and commits to is this one
            push.unclear = f"{h!r} is not a branch here"
    if tags and not heads:
        return None
    if len(heads) > 1:
        push.unclear = f"it pushes {len(heads)} branches and only {heads[0]} was reviewed"
    head = heads[0] if heads and heads[0] != here else "HEAD"
    if push.commits and head == "HEAD":
        what = f"{base}...working tree, because the command also commits"
        diff = gitutil.diff_against_worktree(base, root)
    else:
        what = f"{base}...{head}"
        diff = gitutil.diff_range(what, root)
        if push.commits:
            push.unclear = f"it commits to one branch and pushes {head}"
    warning = {"systemMessage": f"DiffVerdict reviewed {what}, which may not be all of this push: {push.unclear}."} \
        if push.unclear else None
    if not diff.strip():
        return warning

    title, body = pr_text(command) if re.search(r"\b(gh|glab)\b", command) else ("", "")
    if not title:
        if push.commits and push.message:
            title, _, msg_body = push.message.partition("\n")
        else:
            title, msg_body = gitutil.last_commit_message(head, root)
        body = body or msg_body.strip()
    cfg = load_config(search_dir=root)
    # results configured in diffverdict.toml are used when present; locally a missing file is not a finding
    extras = load_agent_eval(cfg, root, missing_ok=True)
    report = ReviewEngine(cfg).review_diff(diff, title=title, description=body, extras=extras)
    summary = summarize(report)

    if report.decision == Decision.PASS:
        return warning
    if report.decision == Decision.FAIL:
        decision = "deny"
        reason = (f"DiffVerdict FAILED this branch ({what}), so the push/PR was stopped. "
                  f"Fix the blocking and critical findings, commit, and try again. Don't disable rules "
                  f"or weaken tests to get past the gate; ask the user if a finding looks wrong.\n\n{summary}")
    else:
        decision = os.environ.get("DIFFVERDICT_HOOK_ON_REVIEW", "ask")
        if decision not in ("ask", "allow", "deny"):
            decision = "ask"
        reason = f"DiffVerdict says this branch ({what}) needs a human review before merging.\n\n{summary}"
    if push.unclear:
        reason = f"Note: this may not be all of the push: {push.unclear}.\n{reason}"
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": reason[:8000]}}


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    try:
        out = decide(payload)
    except Exception as e:  # noqa: BLE001 - a broken gate must not wedge the session
        print(f"DiffVerdict hook error (push not checked): {e}", file=sys.stderr)
        return 1
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
