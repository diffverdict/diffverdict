# 0001: Standard library only

**Status:** Accepted

## Context

DiffVerdict runs inside other people's CI on every pull request, often on locked-down runners, and is
itself a security tool. Every dependency is something to install, pin, audit and keep compatible
across Python versions, and a supply-chain risk inside a supply-chain control.

## Decision

`diffverdict/` and `agenteval/` import only the Python standard library, on Python 3.11+. The single
optional dependency, `anthropic`, is imported lazily inside the function that needs it, so everything
else works without it. A hook (`.claude/hooks/check_python.py`) checks imports after every edit.

## Consequences

- Install is "copy the folder" or a single `.pyz`; the GitHub Action and CI templates need no `pip`.
- We write our own small pieces instead of using libraries: TOML via `tomllib`, HTTP via `urllib`,
  SQLite for the platform, `http.server` for the web UI.
- No syntax or stdlib APIs newer than 3.11, even though development machines run newer Pythons.
