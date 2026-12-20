# 0006: CI reads the gate's configuration from the base branch

**Status:** Accepted

## Context

`diffverdict ci` used to load `diffverdict.toml` from the checked-out pull request. That file is part
of the change being judged, so a PR could lower its own thresholds, switch rules off, add waivers, or set
`[pillars.llm_review] backend = "command"` and have the job run an arbitrary program with the CI token
and secrets. The hosted platform never had this problem: it ignores the repository's config and applies
the project policy (on DiffVerdict Cloud).

## Decision

In CI, the configuration comes from the merge-base commit: the default file names, and a `--config` path
that git tracks in the repository, are read with `git show <merge-base>:<path>`. A PR that adds or edits
the config gets a warning that it takes effect once merged. A `--config` file that git doesn't track
(written by the pipeline) is read from disk. `--config-from-head` restores the old behaviour for
pipelines that only build trusted branches.

Local commands (`review`, the MCP server, the Claude Code hook) still read the working tree: there the
person running the gate owns the code.

## Consequences

- Changing the gate takes two PRs' worth of patience: the config change itself is reviewed under the old
  config, then applies to later PRs. This is the same rule as for branch protection settings.
- Repositories that first add `diffverdict.toml` in a PR see engine defaults on that PR.
