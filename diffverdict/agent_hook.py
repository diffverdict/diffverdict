"""Hooks for coding agents: review a branch before the agent pushes it or opens a pull request, and, if asked to, when
the agent says it is done. Claude Code, Codex and Copilot send the call as JSON and read a decision back.

A shell command is reviewed when it holds `git push`, `gh pr create` or `glab mr create`, and what would be pushed
(base...branch) is judged by the diffverdict.toml of the commit the branch started from: settings the agent edited on
the way count once they are merged. The hook runs before the command does, so when the same command also
commits, it reviews the working tree: the commit doesn't exist yet.

    PASS    say nothing; the normal permission flow continues
    REVIEW  ask the user to confirm. Codex and Copilot's cloud agent can't ask, so there the push is refused and the
            agent hands it to the person
    FAIL    deny; the agent sees the findings and is expected to fix them

Environment:
    DIFFVERDICT_BASE            base to compare against (default: the remote's default branch)
    DIFFVERDICT_HOOK_ON_REVIEW  what to do on REVIEW: ask (default), allow or deny
    DIFFVERDICT_HOOK_ON_STOP=1  also review when the agent says it is done, and send it back once for what it can fix
    DIFFVERDICT_HOOK_DISABLE=1  turn the hooks off

A script, an alias or another tool still gets a push past any hook. The required check in CI is the real gate.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field

AGENTS = ("claude", "codex", "copilot")
SHELLS = ("bash", "powershell")
GITHUB_TOOL = re.compile(r"mcp__.+__(create_pull_request|push_files|create_or_update_file)")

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


def _call(payload: dict) -> tuple[str, dict]:
    """(tool name, its arguments), whatever the agent calls them. Copilot may send the arguments as JSON text."""
    name = payload.get("tool_name") or payload.get("toolName") or ""
    args = next((payload[k] for k in ("tool_input", "toolArgs") if payload.get(k)), {})
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {"command": args}
    return str(name), args if isinstance(args, dict) else {}


@dataclass
class Reviewed:
    decision: str                       # pass | review | fail
    text: str
    what: str
    note: str = ""
    unclear: str = ""


def decide(payload: dict, agent: str = "claude") -> dict | None:
    """What to answer a tool call with, or None to stay silent."""
    if os.environ.get("DIFFVERDICT_HOOK_DISABLE") == "1":
        return None
    name, args = _call(payload)
    cwd = payload.get("cwd") or os.getcwd()
    if name.lower() in SHELLS:
        command = args.get("command") or ""
        command = shlex.join(map(str, command)) if isinstance(command, list) else str(command)
        got = _shell(command, cwd) if triggered(command) else None
    elif m := GITHUB_TOOL.fullmatch(name):
        got = _github(m.group(1), args, cwd)
    else:
        return None
    if got is None:
        return None
    if got.decision == "pass":
        return {"systemMessage": f"DiffVerdict reviewed {got.what}, which may not be all of this push: {got.unclear}."} \
            if got.unclear else None
    if got.decision == "fail":
        answer = "deny"
        reason = (f"DiffVerdict FAILED this branch ({got.what}), so the push/PR was stopped. "
                  f"Fix the blocking and critical findings, commit, and try again. Don't disable rules "
                  f"or weaken tests to get past the gate; ask the user if a finding looks wrong.\n\n{got.text}")
    else:
        answer = os.environ.get("DIFFVERDICT_HOOK_ON_REVIEW", "ask")
        answer = answer if answer in ("ask", "allow", "deny") else "ask"
        reason = f"DiffVerdict says this branch ({got.what}) needs a human review before merging.\n\n{got.text}"
        if answer == "ask" and agent == "codex":
            answer = "deny"
            reason = CANT_ASK + reason
    if got.note:
        reason = f"Note: {got.note}\n{reason}"
    if got.unclear:
        reason = f"Note: this may not be all of the push: {got.unclear}.\n{reason}"
    return _answer(answer, reason, agent)


CANT_ASK = ("This push needs a person's yes, and this agent can't ask for one here. Don't try another way to push. Fix what is yours to "
            "fix, then tell the user what is left; they can push themselves, or start you with DIFFVERDICT_HOOK_ON_REVIEW=allow.\n\n")


def _answer(decision: str, reason: str, agent: str) -> dict:
    out = {"permissionDecision": decision, "permissionDecisionReason": reason[:8000]}
    return out if agent == "copilot" else {"hookSpecificOutput": {"hookEventName": "PreToolUse", **out}}


def _shell(command: str, cwd: str) -> Reviewed | None:
    from . import gitutil
    from .scope import Scope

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
    if not diff.strip():
        return Reviewed("pass", "", what, unclear=push.unclear)

    title, body = pr_text(command) if re.search(r"\b(gh|glab)\b", command) else ("", "")
    if not title:
        if push.commits and push.message:
            title, _, msg_body = push.message.partition("\n")
        else:
            title, msg_body = gitutil.last_commit_message(head, root)
        body = body or msg_body.strip()
    start = gitutil.merge_base(base, root, head)
    report, note = _judge(Scope("range", what, diff, title, body, base=start, head=head, start=start, commits=True), root)
    return Reviewed(report.decision.value, _text(report), what, note, push.unclear)


def _judge(scope, root: str):
    """(report, note about the settings) by the merged settings. The change's own ignore comments don't count."""
    from . import agent_review
    return agent_review.judge(scope, root)[:2]


def _text(report) -> str:
    from .reporters import to_agent
    return to_agent(report)


# -- GitHub's MCP server: the push doesn't go through a shell --------------------------------------
def _github(tool: str, args: dict, cwd: str) -> Reviewed | None:
    """Review what a GitHub tool is about to open or push, when it is about the repository we are in."""
    from . import gitutil
    from .scope import Scope
    if not gitutil.is_repo(cwd):
        return None
    root = gitutil.toplevel(cwd)
    repo = f"{args.get('owner')}/{args.get('repo')}".lower()
    urls = gitutil.run_git(["remote", "-v"], root, check=False).lower()
    if not re.search(rf"[/:]{re.escape(repo)}(?:\.git)?(?=\s|/|$)", urls):
        return None                                     # some other repository: nothing here to review it with
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(root)
    if not base:
        return None
    if tool == "create_pull_request":
        wanted = str(args.get("base") or "")
        if wanted and not os.environ.get("DIFFVERDICT_BASE"):
            base = next((b for b in (f"origin/{wanted}", wanted) if gitutil.rev_exists(b, root)), base)
        branch = str(args.get("head") or "").rsplit(":", 1)[-1]
        head = next((h for h in (f"origin/{branch}", branch) if branch and gitutil.rev_exists(h, root)), "")
        what, title, body = f"{base}...{head or 'HEAD'}", str(args.get("title") or ""), str(args.get("body") or "")
        diff = gitutil.diff_range(what, root)
        unclear = "" if head else f"{branch!r} is not a branch here"
    else:
        files = args.get("files") if tool == "push_files" else [args]
        head, title, body = base, *(str(args.get("message") or "").partition("\n")[::2])
        diff = "".join(_as_diff(f, gitutil.merge_base(base, root), root) for f in files or [] if isinstance(f, dict))
        what, unclear = f"the files sent to {args.get('branch') or 'GitHub'}, compared with {base}", ""
    if not diff.strip():
        return Reviewed("pass", "", what, unclear=unclear)
    start = gitutil.merge_base(base, root, head or "HEAD")
    report, note = _judge(Scope("range", what, diff, title, body.strip(), base=start, head=head or "HEAD", start=start,
                                commits=tool == "create_pull_request"), root)
    return Reviewed(report.decision.value, _text(report), what, note, unclear)


def _as_diff(f: dict, start: str, root: str) -> str:
    """One file of a GitHub tool call as a unified diff against the commit `start`."""
    from . import gitutil
    path, new = str(f.get("path") or "").lstrip("/"), str(f.get("content") or "")
    if not path or "\n" in path:
        return ""
    known = gitutil.run_git(["cat-file", "-t", f"{start}:{path}"], root, check=False).strip() == "blob"
    old = gitutil.run_git(["show", f"{start}:{path}"], root) if known else ""
    lines = list(difflib.unified_diff(old.split("\n"), new.split("\n"), f"a/{path}" if known else "/dev/null", f"b/{path}", lineterm=""))
    return "\n".join([f"diff --git a/{path} b/{path}", *([] if known else ["new file mode 100644"]), *lines, ""]) if lines else ""


# -- when the agent says it is done ----------------------------------------------------------------
def at_stop(payload: dict) -> dict | None:
    """Send the agent back once when the review finds something it can fix. Never for what a person decides, never twice
    for the same findings, and never when the check itself fails: this is a reminder, not a gate."""
    if os.environ.get("DIFFVERDICT_HOOK_DISABLE") == "1" or os.environ.get("DIFFVERDICT_HOOK_ON_STOP") != "1" \
            or payload.get("stop_hook_active"):
        return None
    from . import agent_review, gitutil, rulebook
    from .reporters import _gates, to_agent
    cwd = payload.get("cwd") or os.getcwd()
    if not gitutil.is_repo(cwd):
        return None
    root = gitutil.toplevel(cwd)
    done = agent_review.branch(root)
    if not done or done.report.decision.value == "pass" or done.report.stats.get("mode") == "observe":
        return None
    own = sorted(f"{f.rule} {f.file}" for f in done.report.findings if _gates(f, done.report) and not rulebook.needs_human(f.rule))
    if not own:
        return None
    seen, mark = gitutil.private_path("stop", root), hashlib.sha256("\n".join(own).encode()).hexdigest()
    try:
        with open(seen, encoding="utf-8") as fh:
            if fh.read() == mark:
                return None
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(seen), exist_ok=True)
        with open(seen, "w", encoding="utf-8") as fh:
            fh.write(mark)
    except OSError:
        return None                                     # can't remember it, so it would come back at every stop
    return {"decision": "block", "reason": ("Before you finish: DiffVerdict found something in this branch that you can fix. If it is not part "
                                            "of your task, or you are waiting for the user, say so and stop.\n\n"
                                            + to_agent(done.report, since=done.since))[:8000]}


def main(agent: str = "claude") -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
    except ValueError:
        return 0
    stop = payload.get("hook_event_name") in ("Stop", "agentStop") or "stopReason" in payload
    try:
        out = at_stop(payload) if stop else decide(payload, agent)
    except Exception as e:  # noqa: BLE001 - a broken gate must not wedge the session, nor open without a word
        out = None if stop else _answer("deny" if agent == "codex" else "ask", (CANT_ASK if agent == "codex" else "") +
                                        f"DiffVerdict could not check this push: {e}", agent)
    if out and not (agent == "copilot" and set(out) == {"systemMessage"}):
        print(json.dumps(out))
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    h = sub.add_parser("hook", help="answer a coding agent's hook: review before it pushes (Claude Code, Codex, Copilot)")
    h.add_argument("--agent", choices=AGENTS, required=True)
    h.set_defaults(func=lambda a: main(a.agent))
