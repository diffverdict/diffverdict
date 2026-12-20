# Scripts

Developer tools. None of them is part of the installed package.

| Script | What it does |
|---|---|
| `backtest_diff.py` | Compares two `diffverdict backtest` reports PR by PR and lists the decisions that flipped, worst first. Use it after every rule change. `--no-titles` for private reports. |
| `doc_diagrams.py` | Draws the SVG diagrams in `docs/images/` (how it works, the three verdicts, one setup flow per integration). Edit the script, not the SVGs. |
| `pick_top_repos.py` | Picks the repositories for the broad PR-conversation backtest (top languages, then top repositories per language that merge through PRs). Writes `benchmark/top200-repos.txt`. Needs `gh auth login`. |

Each script's docstring has usage examples.
