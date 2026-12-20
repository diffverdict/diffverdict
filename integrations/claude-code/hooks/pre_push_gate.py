#!/usr/bin/env python3
"""Claude Code PreToolUse hook: run DiffVerdict before Claude pushes a branch or opens a PR/MR.

Triggers on Bash commands containing `git push`, `gh pr create` or `glab mr create`, and reviews the
commits that would be pushed (base...HEAD) with the repository's diffverdict.toml.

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
    if not gitutil.is_repo(cwd):
        return None
    root = gitutil.toplevel(cwd)
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(root)
    if not base:
        return None
    diff = gitutil.diff_range(f"{base}...HEAD", root)
    if not diff.strip():
        return None

    title, body = pr_text(command)
    if not title:
        title, msg_body = gitutil.last_commit_message("HEAD", root)
        body = body or msg_body
    cfg = load_config(search_dir=root)
    # results configured in diffverdict.toml are used when present; locally a missing file is not a finding
    extras = load_agent_eval(cfg, root, missing_ok=True)
    report = ReviewEngine(cfg).review_diff(diff, title=title, description=body, extras=extras)
    summary = summarize(report)

    if report.decision == Decision.PASS:
        return None
    if report.decision == Decision.FAIL:
        decision = "deny"
        reason = (f"DiffVerdict FAILED this branch ({base}...HEAD), so the push/PR was stopped. "
                  f"Fix the blocking and critical findings, commit, and try again. Don't disable rules "
                  f"or weaken tests to get past the gate; ask the user if a finding looks wrong.\n\n{summary}")
    else:
        decision = os.environ.get("DIFFVERDICT_HOOK_ON_REVIEW", "ask")
        if decision not in ("ask", "allow", "deny"):
            decision = "ask"
        reason = f"DiffVerdict says this branch needs a human review before merging.\n\n{summary}"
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
