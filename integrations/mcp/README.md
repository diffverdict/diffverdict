# DiffVerdict MCP server (Claude Desktop, Cursor, VS Code and other MCP clients)

`diffverdict mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server. Add it to your AI
assistant and ask *"is this branch safe to merge?"*: the assistant calls DiffVerdict and shows the verdict
and findings.

<p align="center"><img src="../../docs/images/flow-mcp.svg" alt="Add the server, ask, the assistant calls review_git, verdict in the chat" width="100%"></p>

| Tool | Arguments | What it does |
|---|---|---|
| `review_git` | `repo`, `base`, `include_uncommitted`, `title`, `description`, `format` | Reviews a local branch against its base (auto-detected); includes uncommitted changes by default |
| `review_diff` | `diff`, `title`, `description`, `format`, `branch`, `pr_url` | Reviews a diff passed in the call |

`format` is `agent` (default: what to fix, how, and what only a person can decide), `markdown` (a full report), `json` or `summary`.

**Time:** 3 minutes. **You need:** Python 3.11+. **No account needed.**

## Set it up

### 1. Install DiffVerdict and find its path

```bash
uv tool install diffverdict        # or: pipx install diffverdict, or in a virtual environment: pip install diffverdict
which diffverdict          # Windows: where diffverdict
```

Copy the path it prints.

### 2. Add the server to your client

**Claude Desktop:** **Settings → Developer → Edit Config** opens `claude_desktop_config.json`. Add (or
merge into an existing `"mcpServers"`):

```json
{
  "mcpServers": {
    "diffverdict": {
      "command": "/the/path/from/step/1/diffverdict",
      "args": ["mcp"]
    }
  }
}
```

**Cursor** (`~/.cursor/mcp.json`), **VS Code** (`.vscode/mcp.json`, key `"servers"`), **Windsurf** and
others take the same `command` and `args` in their own MCP settings.

**Claude Code:** `claude mcp add diffverdict -- /the/path/from/step/1/diffverdict mcp`, or install the
[plugin](../claude-code/README.md), which also adds a push gate.

### 3. Restart the client

## Check it worked

Ask: *"Use DiffVerdict to review my branch in /path/to/repo"*. The assistant calls `review_git` and
replies with the decision, score and findings.

## Over HTTP (a shared server)

`diffverdict serve` (or the Docker image) also answers MCP at `POST /mcp`. Over HTTP only `review_diff` is
offered, since `review_git` would let callers read repositories on the server. Set
`DIFFVERDICT_MCP_TOKEN` to require `Authorization: Bearer <token>`. Details:
[docs/integrations.md#mcp-server](../../docs/integrations.md#mcp-server).

## Troubleshooting

| Symptom | Fix |
|---|---|
| The client shows the server as failed | Use the absolute path from `which diffverdict`; GUI apps don't see your shell's `PATH` or virtualenv. |
| `SyntaxError` or `ImportError` in the client's log | That `diffverdict` was installed with a Python older than 3.11; reinstall it with 3.11+. |
| The assistant doesn't use it | Name it: *"use the DiffVerdict tool"*. |

More: [how DiffVerdict decides](../../docs/how-it-works.md)
