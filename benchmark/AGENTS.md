# benchmark/: notes for coding agents

The root `AGENTS.md` still applies; these rules are on top. Human-facing guide: `README.md` in this
folder. Background: `docs/decisions/0003-measurements-are-history.md`.

1. `cases/` is generated. Edit `build_*.py`, then run `make corpus`. Hooks refuse direct edits.
2. `results/` and `backtest/` are history. Add new versioned files; never overwrite. Hooks refuse it.
3. Holdout builders (`build_holdout*.py`) are written blind and their labels are fixed at first sight.
   Adding cases is allowed (the hook asks first); relabelling to match the engine never is.
4. `backtest/private-*.json` stays local: don't commit it, quote it, or copy its PR titles into cases.
5. Any engine change ends with the `measure-change` skill: benchmark, saved results, backtest diff,
   and an honest `REPORT.md` entry, including where accuracy went down.
