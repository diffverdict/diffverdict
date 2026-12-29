# DiffVerdict for GitHub Copilot (CLI and cloud agent)

When Copilot runs `git push`, `gh pr create` or `glab mr create`, DiffVerdict reviews the branch first.

* **PASS:** nothing happens.
* **FAIL:** the push is refused, and Copilot gets the findings to fix.
* **REVIEW:** the CLI asks you. The cloud agent, and the CLI on autopilot, have nobody to ask, so GitHub treats that as a refusal.

**Time:** 3 minutes. **You need:** Python 3.11+. **No account needed.**

> Written from [GitHub's hook reference](https://docs.github.com/en/copilot/reference/hooks-reference) and tested with the messages it
> describes, not yet in a live Copilot session. If something differs, please
> [open an issue](https://github.com/diffverdict/diffverdict/issues).

## Set it up

1. Copy [diffverdict.json](diffverdict.json) to `.github/hooks/diffverdict.json` in your repository, or to `~/.copilot/hooks/` for the
   CLI in all of them.
2. **CLI:** `uv tool install diffverdict` (or `pipx install diffverdict`).
   **Cloud agent:** install it in `.github/workflows/copilot-setup-steps.yml`, with the step `run: pipx install diffverdict`.

Without DiffVerdict installed, the hook does nothing, so it never blocks a colleague who doesn't have it.

## Check it worked

On a branch with changes that need a look, ask Copilot to push. It should show DiffVerdict's reason.

## A check when Copilot says it is done

Set `DIFFVERDICT_HOOK_ON_STOP=1`. If the branch has findings that Copilot can fix, it is sent back once.

## Limits

GitHub lets a call through when a hook takes longer than its limit (60 seconds here). A push from a script, an alias or another
tool gets past any hook. The [required check in CI](../README.md) is the real gate.
