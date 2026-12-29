# DiffVerdict plugin for Claude Code

Claude checks its own work before it pushes. The plugin adds:

* **`/diffverdict:review [base-branch]`**: Claude runs DiffVerdict on the branch, explains the findings,
  fixes them and runs it again until it passes;
* **a push gate**: when Claude runs `git push`, `gh pr create` or `glab mr create`, or uses GitHub's MCP server to open a pull request or push
  files, DiffVerdict reviews the branch first. FAIL blocks the command and hands Claude the findings; REVIEW asks you; PASS says nothing;
* **MCP tools** `review_diff` and `review_git` that Claude can call any time.

<p align="center"><img src="../../docs/images/flow-claude-code.svg" alt="Claude pushes, the push gate reviews, Claude fixes" width="100%"></p>

**Time:** 2 minutes. **You need:** Claude Code and Python 3.11+ on the machine. **No account needed.**

## Set it up

In Claude Code:

```
/plugin marketplace add diffverdict/diffverdict
/plugin install diffverdict@diffverdict
```

Restart Claude Code if it asks. (Newer versions also take it in one line:
`/plugin install diffverdict --marketplace diffverdict/diffverdict`.)

The plugin carries its own copy of the engine, so nothing else is installed. It is the same code as this
repository: [hooks/](hooks/), [skills/review/](skills/review/SKILL.md) and the MCP server
(`python3 -m diffverdict mcp`), declared in [.claude-plugin/plugin.json](../../.claude-plugin/plugin.json).

## Check it worked

On a branch with changes, type `/diffverdict:review`. Claude runs DiffVerdict against your main branch,
shows the verdict and the findings, and offers to fix them. `/plugin` lists **diffverdict** as installed.

## Everyday use

* *"Check this branch before I open a PR"*: Claude uses the review skill by itself.
* Compare against another branch: `/diffverdict:review develop`, or set `DIFFVERDICT_BASE=origin/develop`.
* Have Claude check its work when it says it is done: start Claude Code with `DIFFVERDICT_HOOK_ON_STOP=1`. It is sent back once for
  what it can fix, never for what you have to decide.
* Turn the push gate off for a session: start Claude Code with `DIFFVERDICT_HOOK_DISABLE=1`.
* Tune the rules in `diffverdict.toml` at the repository root ([reference](../../diffverdict.toml)); the
  plugin uses the same file as your CI.

## Update and remove

`/plugin marketplace update diffverdict` fetches new releases; `/plugin uninstall diffverdict@diffverdict`
removes the plugin.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `python3: command not found`, or `SyntaxError` on start | Install Python 3.11+ and make sure `python3` is on the `PATH` Claude Code sees. |
| The push gate never runs | Check `/plugin` shows the plugin enabled; hooks load at session start, so restart Claude Code. |
| It reviews against the wrong branch | Pass the base: `/diffverdict:review main`, or set `DIFFVERDICT_BASE`. |

**Other assistants** (Claude Desktop, Cursor, VS Code, Windsurf): use the [MCP server](../mcp/README.md).

More: [docs/integrations.md#claude-code](../../docs/integrations.md#claude-code) · [how DiffVerdict decides](../../docs/how-it-works.md)
