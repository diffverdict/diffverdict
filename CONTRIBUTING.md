# Contributing to DiffVerdict

Thanks for helping. The most valuable contributions are **real-world false positives and misses**:
a rule that fired on code that is fine, or a dangerous change that passed. Open an issue with the
smallest diff that shows it (redact anything private).

## Set up

Python 3.11 or newer. Nothing to install: DiffVerdict and agent-eval-kit use only the standard library
(`pip install anthropic` is optional, for the LLM features).

```bash
make test                                   # all tests, includes the benchmark regression gate
python3 -m diffverdict review --git main...HEAD
python3 -m diffverdict serve --port 8080    # web UI
```

## Before you open a pull request

1. `make test` passes. Never fix a benchmark failure by changing a label.
2. A new or changed rule has a positive test, a benign near-miss test, and usually a benchmark case.
   If you can, replay real history with `diffverdict backtest` and compare with `scripts/backtest_diff.py`:
   false blocks on real code matter more than one more true positive.
3. Docs match the code: README tables, `docs/`, `benchmark/REPORT.md` and `diffverdict.toml`.
4. DiffVerdict reviews its own pull requests in CI. A REVIEW verdict is fine; explain it in the PR.

## Style

`from __future__ import annotations`, type hints, 4-space indent, lines up to about 110 characters,
short docstrings that say *why*. Coding agents: read [AGENTS.md](AGENTS.md).

## How changes land

This repository is published from the maintainers' development tree at each release. Accepted pull
requests are applied there and appear here with the next release, with credit to you in the
changelog. By contributing you agree that your contribution is licensed under the Apache License 2.0.
