# 0025: Two rules that people write as paths

**Status:** Accepted

## Context

Some things only the team knows: the API docs are written by hand, the schema has a migration beside it. And a person who hands a task
to a coding agent often knows which folders it may touch, but finds out afterwards that it edited others.

## Decision

- `[[together]]` in `diffverdict.toml`: when a file under `when` changes and none under `expect` does, `RISK-TOGETHER` says so. `mode` is
  `comment` (advice, the default) or `review`; there is no mode that fails a change.
- `--allowed-paths GLOB` on the command line, `allowed_paths` in the MCP tool: a changed file outside is
  `RISK-OUT-OF-SCOPE` and asks for a review. It isn't called `--scope`, because the report already has a "Scope" line with another meaning.
- The limit belongs to the person who started the review, so the configuration, waivers and ignore comments can't turn it
  off: the reviewed change can edit those. Without the option it is never mentioned, and never guessed from the title.
- Patterns are CODEOWNERS patterns, as in `[actions]`. No regular expressions. A pattern that can't match is reported; for
  `--allowed-paths` it is an error, because a limit that is believed to hold and doesn't is worse than none.
- In CI, pairs come from the base branch like the rest of the file (decision 0006).

## Consequences

- An agent that edits the command it runs can still drop the limit. This is a check on accidents, not a sandbox.
- `LINT.IfChange` comments in code are left out until somebody asks.
