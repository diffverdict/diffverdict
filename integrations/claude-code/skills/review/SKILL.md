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
root, `include_uncommitted: true` (so work not yet committed is included) and `format: "agent"`.
Pass `base` only when a base branch was given.

If the MCP tool isn't available, run the CLI instead (add `--base <branch>` when one was given):

```bash
PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python3 -P -m diffverdict review --worktree --format agent --no-fail
```

If the user said which files or folders the task may touch, pass them: `allowed_paths` for the MCP tool, or
`--allowed-paths 'src/billing/**'` for the CLI (repeatable, quoted). Never guess this limit and never widen it. When
`RISK-OUT-OF-SCOPE` appears, undo those edits or ask the user to allow the paths. No limit given: leave it out.

Both cover the same scope, uncommitted work and new files included, and give the same answer: it separates what you can fix from what a
person must decide, and from the second run on says what is fixed, left and new.
To learn more about a rule, run the same command with `explain <RULE>` instead of `review`.

## 2. Act on the result

- **FAIL**: fix every blocking and critical finding first, then high ones. Re-run after each round.
- **REVIEW**: fix what is clearly fixable (missing tests, debug leftovers, vague PR text). Some
  findings are intentionally human-only, for example any change to auth, payments or migrations
  (`RISK-SENSITIVE`). Explain those to the user rather than trying to make them disappear.
- **PASS**: report the score and stop.

Stop after three rounds that don't improve the result and summarise what is left.

## 3. Rules

- Never get past the gate by weakening it: no editing `diffverdict.toml`, turning rules `off`, writing
  `diffverdict: ignore` comments, adding paths to `ignore`, deleting or skipping tests, or writing tests that assert nothing.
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
