# Benchmark

How DiffVerdict's accuracy is measured. The numbers themselves are in [REPORT.md](REPORT.md).

## Layout

| Path | What it is | Edit it? |
|---|---|---|
| `build_train.py` | Builds the training set of labelled mock PRs | Yes, then `make corpus` |
| `build_holdout*.py` | Builds the blind holdout sets, written after an engine version was frozen | Only to add cases, never to relabel (ask first) |
| `corpus_lib.py` | `write_case` and the helpers the builders share | Yes |
| `cases/` | The generated corpus: one folder per PR with `pr.diff` and its label | **No**: generated |
| `results/` | Benchmark results, one file per engine version | Add new files only |
| `backtest/` | Real-history replays (public repos, advisories, PR conversations), one file per engine version | Add new files only |
| `top200-repos.txt` | The repositories used by the broad PR-conversation backtest | Regenerate with `scripts/pick_top_repos.py` |

`backtest/private-*.json` holds backtests of private repositories. It's gitignored: keep it local and
never quote it in public docs.

## Commands

```bash
python3 -m diffverdict benchmark          # score the engine on every case (-v for per-case output)
make corpus                               # regenerate cases/ after editing a build_*.py
python3 -m diffverdict backtest --repo pallets/flask --limit 100 --save /tmp/new.json
python3 scripts/backtest_diff.py benchmark/backtest/public-v7_1.json /tmp/new.json
python3 -m diffverdict backtest --clone pallets/flask --save /tmp/git.json    # whole history, labels from later fixes
```

The unit-test suite includes `BenchmarkRegressionTests`, which fails on any false pass, any false block,
or tolerant accuracy under 95%.

## Rules

- Measurements are history: never overwrite a file in `results/` or `backtest/`. Save a new versioned file.
- Never change a label to make the engine pass. Holdout labels in particular are fixed at first sight.
- New holdouts are written blind, without reading the rule code (see the `add-holdout` skill and the
  `holdout-author` subagent).
- Git-history reports carry `label_version`. Rates and AUC of reports with different label versions are not comparable
  (decision 0023).
- A fresh repository is named in writing before it is run, and is a tuning repository once its results were read.
- When a change costs accuracy somewhere, say so in `REPORT.md`.
