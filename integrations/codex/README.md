# DiffVerdict for Codex

Codex's push stops until DiffVerdict has looked at it: when Codex runs `git push`, `gh pr create` or `glab mr create`, or opens a
pull request with GitHub's MCP server, DiffVerdict reviews the branch first.

* **PASS:** nothing happens.
* **FAIL:** the push is refused, and Codex gets the findings to fix.
* **REVIEW:** the push is refused too, because a Codex hook can't ask you. Codex tells you what needs your decision, and you push yourself,
  or start Codex with `DIFFVERDICT_HOOK_ON_REVIEW=allow`.

**Time:** 3 minutes. **You need:** Python 3.11+. **No account needed.**

> Written from [Codex's hook documentation](https://learn.chatgpt.com/docs/hooks.md) of December 2026 and tested with the messages it
> describes, not yet in a live Codex session. If something differs, please
> [open an issue](https://github.com/diffverdict/diffverdict/issues).

## Set it up

1. `uv tool install diffverdict` (or `pipx install diffverdict`).
2. Copy [hooks.json](hooks.json) to `.codex/hooks.json` in your repository, or to `~/.codex/hooks.json` for all of them. If you
   have a `hooks.json` already, add the entries to it.
3. Start Codex, run `/hooks`, and trust the DiffVerdict hooks. Codex skips a hook until you do, and again after it changes.
4. For reviews on request, add the [MCP server](../mcp/README.md): `codex mcp add diffverdict -- diffverdict mcp`.

## Check it worked

On a branch with changes that need a look, ask Codex to push. It should say that DiffVerdict stopped it, and why.

## A check when Codex says it is done

Start Codex with `DIFFVERDICT_HOOK_ON_STOP=1`. If the branch has findings that Codex can fix, it is sent back once.

## Limits

A push from a script, an alias or another tool gets past any hook. The [required check in CI](../README.md) is the real gate.
