# DiffVerdict: notes for coding agents

DiffVerdict is a pull request review gate: diff + PR title/description in, **PASS / REVIEW / FAIL**
out, scored on pillars (security, risk, quality, testing, documentation, AI hygiene, plus optional
agent-eval and LLM-review). The repo also ships **agent-eval-kit** (`agenteval/`) and integrations
for every major CI and for Claude Code / MCP. Human-facing docs: `README.md`, `docs/`.

## Commands

| What | Command | Notes |
|---|---|---|
| All tests | `make test` (= `python3 -m unittest discover -s tests -v`) | includes the benchmark regression gate |
| One test file | `python3 -m unittest tests.test_rules_v6 -v` | |
| Benchmark | `python3 -m diffverdict benchmark` (`-v` per case) | 112 labelled mock PRs |
| Regenerate corpus | `make corpus` | after editing `benchmark/build_*.py` |
| Review a diff | `python3 -m diffverdict review --git main...HEAD` / `--diff f.diff` | exit 0 pass, 1 fail, 2 review |
| Backtest | `python3 -m diffverdict backtest --repo pallets/flask --limit 100 --save /tmp/x.json` | needs `gh auth login` |
| Compare backtests | `python3 scripts/backtest_diff.py OLD.json NEW.json` | flips between two reports, worst first |
| Web UI | `python3 -m diffverdict serve --port 8080` | |

No linter or formatter config. Match the surrounding style: `from __future__ import annotations`,
type hints, 4-space indent, lines up to ~110 chars, short docstrings that say *why*.

## Architecture (where things go)

- `diffverdict/diff_parser.py` → `FileChange` objects; `context.py` classifies files (test/docs/config/
  generated), masks comments, computes entropy. Rules see masked code, so comments never match.
- `diffverdict/pillars/*.py`: one class per pillar, subclassing `Pillar` (`base.py`), registered in
  `pillars/__init__.py` (`ALL_PILLARS`; `LLMReviewPillar` stays last). Rules for one
  language go in `langs/<language>.py`. Security rules are rows in `RULES`
  in `pillars/security.py`; config-file rules live in `security_config.py`; dependency rules in `deps.py`.
- `diffverdict/engine.py`: weighted score + gates + risk-adjusted thresholds. Gates may only make a
  decision **stricter**, never looser.
- `diffverdict/reporters.py`: text / markdown / json / sarif / codequality / junit / rdjson.
- `diffverdict/ci.py`: one `<platform>_context()` per CI + `detect_platform()`; templates live in
  `integrations/<platform>/`, tests in `tests/test_ci_platforms.py`.
- `diffverdict/server.py` + `static/index.html`: web UI and HTTP API; `mcp_server.py`: MCP (stdio + HTTP).
- `diffverdict/client.py`: client for DiffVerdict Cloud (`review --server`, `ci` with `DIFFVERDICT_SERVER`).
- `benchmark/build_*.py` generate `benchmark/cases/`. `results/` and `backtest/` hold **historical**
  measurements, one file per engine version.

## Invariants

1. **Standard library only** in `diffverdict/` and `agenteval/` (`anthropic` is imported lazily, optional).
2. **Python 3.11+.**
3. **The gate must not get looser by accident.** `BenchmarkRegressionTests` requires 0 false passes,
   0 false blocks and ≥95% tolerant accuracy. Never "fix" a failure there by editing a label.
4. **Holdout discipline.** Holdout sets were written after an engine version was frozen; don't relabel them.
5. **Measurements are history.** Never overwrite a file in `benchmark/results/` or `benchmark/backtest/`.
6. **Generated files are generated.** Edit `benchmark/build_*.py`, then `make corpus`.
7. **Findings explain themselves.** Every finding has a message and a concrete fix; secrets are redacted.

Decisions and their reasons: `docs/decisions/`. Folder rules: `benchmark/AGENTS.md`, `integrations/AGENTS.md`.
