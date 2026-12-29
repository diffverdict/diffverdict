# 0032: One answer for coding agents, and hooks that don't pretend to ask

**Status:** Accepted (December 2026). Builds on 0006, 0016 and 0028.

## Context

The CLI, the MCP tool and the Claude Code hook built their reviews separately. The MCP tool and the hook lacked the history and the
provenance, so one change could get different defect risks, and the MCP tool didn't say whether the last edit helped. Other agents had
no push gate. Their hooks differ: Codex doesn't support "ask" and continues the call, and Copilot's cloud agent treats it as a refusal.

## Decision

1. **`agent_review.py` is the one path** for the MCP tool, the push hook and the check at the end of a turn. The `agent` format is the default for agents.
2. **Where a hook can't ask, REVIEW refuses,** every time and not only the first: an agent would retry. The reason says who can go on, and how.
3. **A broken check asks, or refuses where it can't ask.** The Copilot hook file does nothing when DiffVerdict isn't installed, because
   Copilot refuses every tool call whose hook fails.
4. **The check when the agent is done is off by default.** It sends the agent back once, only for findings the agent can fix, and not
   again for the same ones. When it breaks, the agent may finish: it is a reminder, not a gate.
5. **Two more agents, not five.** The formats change often. Cursor and Gemini CLI wait until someone asks.
6. **A test claim needs an added line in a test.** On 10,377 public pull requests this reports two more claims: in one the
   tests only got blank lines, and one is debatable (a CI build called a test). The rule stays low, and no verdict changed.

## Consequences

- The push hook's verdict can be stricter than before, because it now sees the repository's history, as CI does.
- Codex and Copilot support rests on their documentation until someone runs it live. The guides say so.
- Files sent through GitHub's MCP server are compared with the base, one by one, since they never exist in the checkout.
