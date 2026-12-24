# 0016: Inline ignore comments count in the author's local review only

**Status:** Accepted

## Context

Someone who works alone wants to accept one finding on one line, with the reason next to the code. Until now the
only ways were a rule setting or a `[[suppress]]` waiver for a path, which are wider than the exception.

A comment is written by the author of the change under review, more and more often a coding agent that wants a
pass. If CI obeyed it, a pull request could loosen its own gate, which decisions 0002 and 0006 rule out. Studies
of suppressions in other analysers also find that about half of them no longer suppress anything.

## Decision

- The form is `diffverdict: ignore RULE -- reason` in a comment, on the line of the finding or alone on the line
  above. It needs one or more exact rule ids and a reason. `noqa`, `nosemgrep` and the like are not honoured: they
  were written for another tool.
- `diffverdict review` honours it. `diffverdict ci` does so only when the configuration it trusts, the base
  branch's, sets `[gates] inline_ignores = true`; `--config-from-head` doesn't qualify. The MCP server, the Claude
  Code hook, the git hooks (`--staged`, `--pre-push`), the web UI and the hosted service never honour it.
- It never applies to `SEC-SECRET-*`, hard-coded keys and `.env` files, to `RISK-*`, or to a finding that would
  fail the change (blocking, or at or above `gates.fail_on`).
- The report always lists what was ignored, with the reason. A comment without a reason, with an unknown rule or
  for a finding that can't be ignored is reported as `QUAL-IGNORE-INVALID`, and a new one that matches nothing as
  `QUAL-IGNORE-UNUSED`. Both are advisory and never change the score.
- It is a constructor argument of `ReviewEngine`, off by default, so no diff, request or project policy can
  switch it on.

## Consequences

- A local PASS with ignored findings may be a REVIEW in CI. The report says so next to the list.
- Findings about a whole file or the PR have no line and can't be ignored this way; `[[suppress]]` covers them.
