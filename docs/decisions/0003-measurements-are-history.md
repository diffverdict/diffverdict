# 0003: Measurements are history; holdouts are written blind

**Status:** Accepted

## Context

Accuracy numbers are only honest if the test data wasn't shaped by the engine it measures. It's easy
to drift: relabel a case the engine "almost" gets right, overwrite last version's results with this
version's, or write new test cases while looking at the rule code.

## Decision

- Files in `benchmark/results/` and `benchmark/backtest/` are never overwritten. Each engine version
  saves new, versioned files (`v7_1.json`, `public-v7_1.json`).
- Holdout sets (`benchmark/build_holdout*.py`) are written after an engine version is frozen, without
  reading the rule code (the `holdout-author` subagent). Their first-sight scores are the numbers
  `benchmark/REPORT.md` reports as honest. Their labels are never changed to match the engine.
- `benchmark/cases/` is generated; edit the builders and run `make corpus`.
- When a change costs accuracy somewhere, `REPORT.md` says so.

Hooks in `.claude/hooks/guard_edits.py` refuse edits to generated and historical files, and ask before
edits to holdout builders.

## Consequences

The repository grows by one results file per version, and REPORT.md sometimes shows a number going
down. That is the point.
