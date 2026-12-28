# 0023: Every commit gets the same time to go wrong, and fresh repositories are named before they are read

**Status:** Accepted

## Context

The git-history backtest stopped scoring 30 days before the newest commit and counted a fix at any later date. A commit
from a year ago had a year to be fixed, one from last month had 31 days, so older changes looked worse. Squash reverts and
"Backport pull request" merges were not linked. `calibrate` could diverge and still print coefficients to paste.

## Decision

- A fix or a revert counts when it comes within 60 days (`--follow-up-days`). Commits younger than that are not scored.
  This and the revert links are **label version 2**, saved in every report. Reports with other labels stay as they are, and
  their rates are not compared with new ones.
- `calibrate` says "keep the model that ships" when a fit gains less than 0.01 AUC on unseen changes, or when there are
  too few of them.
- The quarterly check uses eight repositories never read before, chosen **before** the run by language, size and activity,
  never by result. Once read, a repository is a tuning repository.

### Panel of December 2026 (written before the run)

`zed-industries/zed` (Rust), `dotnet/efcore` (C#), `matomo-org/matomo` (PHP), `ktorio/ktor` (Kotlin),
`traefik/traefik` (Go), `withastro/astro` (TypeScript), `PrefectHQ/prefect` (Python), `duckdb/duckdb` (C++).

Up to 1,000 scored commits each, defaults otherwise. **Pass:** the defect-risk estimate ranks changes better than their
size alone (AUC) in at least 6 of 8. A repository with too few troubled commits for an AUC counts as not passed. At least
two should have commits signed by coding agents; the run counts them. No repository is swapped after seeing its numbers.

## Consequences

- Panel result: 6 of 8, so passed. `traefik` had 3 troubled commits, too few to rank, and counts as not passed. Five of the
  eight have more than 25 commits signed by agents. Numbers and limits: `benchmark/REPORT.md`.
- Reports from before 7.8 can't be compared with new ones in rates or AUC. The saved files stay as they are.
