---
name: review
description: Run the DiffVerdict pull request gate on the current branch, explain the findings and fix them until it passes. Use before pushing or opening a pull request, or when the user asks to check, gate or review a branch or diff with DiffVerdict.
argument-hint: "[base-branch]"
---

# DiffVerdict review

DiffVerdict scores a change on six pillars (security, risk, quality, testing, documentation, AI
hygiene) and decides **PASS**, **REVIEW** (a human must sign off) or **FAIL**.

## 1. Run it

Base branch: `$ARGUMENTS` if given, otherwise let DiffVerdict detect the remote's default branch.

Prefer the `review_git` tool from the `diffverdict` MCP server, with `repo` set to the project
root, `include_uncommitted: true` (so work not yet committed is included) and `format: "summary"`.
Pass `base` only when a base branch was given.

If the MCP tool isn't available, run the CLI instead (base defaults to `origin/main`):

```bash
PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python3 -P -m diffverdict review --git "<base>...HEAD" --format json --no-fail
```

The CLI only sees commits, so commit or stash-check first if there is uncommitted work.

## 2. Act on the result

- **FAIL**: fix every blocking and critical finding first, then high ones. Re-run after each round.
- **REVIEW**: fix what is clearly fixable (missing tests, debug leftovers, vague PR text). Some
  findings are intentionally human-only, for example any change to auth, payments or migrations
  (`RISK-SENSITIVE`). Explain those to the user rather than trying to make them disappear.
- **PASS**: report the score and stop.

Stop after three rounds that don't improve the result and summarise what is left.

## 3. Rules

- Never get past the gate by weakening it: no editing `diffverdict.toml`, turning rules `off`,
  adding paths to `ignore`, deleting or skipping tests, or writing tests that assert nothing.
  If a finding looks like a false positive, say so and ask the user.
- A committed secret stays in git history after it is removed: tell the user to rotate it.
- `AGENT-EVAL-*` findings come from the agent's eval results (agent-eval-kit). Fix the agent, not the
  eval: never remove graders, drop `"required": true`, lower thresholds or edit the baseline to pass.
  To refresh results, run the suite (`python3 -m agenteval run <suite> --agent <cmd> --trials 3`).
- Documentation findings are about the PR title and description: propose a better title and a
  description that says *why*, and use them when opening the PR.

## 4. Report

Finish with the decision, the score, what you fixed (file:line), and anything that still needs a
human.
