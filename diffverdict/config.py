"""Configuration: built-in defaults merged with an optional diffverdict.toml."""
from __future__ import annotations

import copy
import fnmatch
import os
import tomllib
from typing import Any

DEFAULTS: dict[str, Any] = {
    "thresholds": {
        "pass": 75.0,
        "review": 55.0,
        # v2: the bar to merge unattended rises with risk; critical risk always needs a human
        "pass_by_risk": {"low": 75.0, "medium": 80.0, "high": 88.0, "critical": 101.0},
    },
    "gates": {
        "fail_on": "critical",     # any finding at/above this severity fails the PR
        "review_on": "high",       # any finding at/above this severity requires a human
        "pillar_floor": 60.0,      # any pillar below this requires a human
        # v7: defect-risk gate; the riskiest ~5% of changes in the backtest (benchmark/REPORT.md). 0 = off
        "review_on_defect_risk": 0.25,
        # v7.7: this many medium findings that are probable bugs (language-pack rules for quality and tests) ask for a
        # human, although each alone would not. 0 = off
        "review_on_likely_defects": 3,
        # enforce: the decision sets the exit code. observe: the decision is computed, reported and labelled
        # ("would fail") but every exit code is 0, for rolling the gate out before it can block anyone.
        "mode": "enforce",
        # true: `diffverdict: ignore` comments written in a change count in CI too (decision 0016)
        "inline_ignores": False,
    },
    "pillars": {
        # osv: check every dependency the PR adds against OSV.dev (network; deps.py). Malware fails the PR,
        # known vulnerabilities ask for a human. The endpoint is DIFFVERDICT_OSV_URL, never project config.
        "security": {"weight": 0.30, "osv": False, "osv_timeout": 10},
        "risk": {"weight": 0.20, "size_medium": 400, "size_high": 1000, "files_medium": 15, "files_high": 40,
                 "mechanical_lines_per_file": 5, "ci_small_lines": 6, "public_api": []},
        "quality": {"weight": 0.15, "max_line_length": 120, "max_function_lines": 60, "max_nesting": 4},
        "testing": {"weight": 0.20, "min_source_lines": 10, "block_untested": "sensitive", "block_erosion": False,
                    # percent of the changed lines that tests must run (`--coverage`); below it a human looks. 0 = off
                    "min_patch_coverage": 0},
        "documentation": {"weight": 0.05},
        "ai_hygiene": {"weight": 0.10},
        # only takes part when agent-eval results are given or agent/eval files change
        "agent_eval": {"weight": 0.20, "min_pass_rate": 0.8, "min_pass_hat_k": 0.0, "k": 3,
                       "max_regression": 0.05, "max_cost_increase": 0.25, "min_trials": 3,
                       # "significant": flag a drop only if a paired exact test says it's real (or too few
                       # trials to tell); "threshold": the old rule (any drop > max_regression)
                       "regression_test": "statistical", "alpha": 0.05},
        # optional model-based reviewer (off by default; `--llm` or DIFFVERDICT_LLM=1 turns it on)
        "llm_review": {"enabled": False, "weight": 0.20, "backend": "anthropic", "model": "claude-opus-5-6",
                       "effort": "high", "min_confidence": 0.6, "max_severity": "high", "max_diff_chars": 120000,
                       # code around the change (callers, definitions, tests) from the local checkout; 0 = diff only
                       "max_context_chars": 40000, "cache": True, "verify": True},
    },
    # rule id -> off | monitor | comment | block | <severity>; lets teams tune without code changes.
    # monitor: recorded in stats.monitored only (shadow mode, to measure a rule before enforcing it);
    # comment: shown as advisory, never changes the score or decision; block: always fails the PR.
    "rules": {},
    # glob patterns excluded from analysis entirely
    "ignore": {"paths": []},
    # waivers: [{rule = "QUAL-*", path = "legacy/**", reason = "...", expires = "2027-06-30"}]
    "suppress": [],
    # pairs of paths: [{when = ["api/*.proto"], expect = ["docs/api/"], message = "...", mode = "comment"}] (path_rules.py)
    "together": [],
    # what `diffverdict ci` does with the verdict (actions.py); all off by default. Never changes the decision.
    "actions": {
        "comment_on": "always",           # problems: no comment while everything passes; one that exists shrinks to a line
        "approve": False,                 # approve PASS pull requests that qualify (below)
        "approve_max_risk": "low",        # highest risk level that may be approved: low | medium | high
        "approve_authors": "trusted",     # trusted: GitHub owners, members, collaborators only; any: everyone
        # CODEOWNERS-style patterns; a PR touching any of them is never approved automatically
        "never_approve_paths": [".github/", ".gitlab-ci.yml", ".gitlab/", ".circleci/", "bitbucket-pipelines.yml",
                                "azure-pipelines.yml", "Jenkinsfile", "CODEOWNERS", "diffverdict.toml",
                                ".diffverdict.toml", ".pre-commit-config.yaml"],
        "request_reviewers": False,       # on REVIEW, ask the right people
        "codeowners": True,               # ... the CODEOWNERS of the changed files (base branch's file)
        "route": {},                      # ... plus pattern -> owners, e.g. "auth/" = ["@acme/security"]
        "max_reviewers": 10,
        "labels": False,                  # diffverdict/<decision>, diffverdict/risk-<level>, diffverdict/size-<s>
    },
}

CONFIG_NAMES = ("diffverdict.toml", ".diffverdict.toml")


class ConfigError(ValueError):
    """A configuration file that can't be used, with a message fit to show as it is."""


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def find_config(search_dir: str) -> str | None:
    """The config file for work done in `search_dir`: there, or at the top of its git repository."""
    from . import gitutil
    dirs = [search_dir]
    try:
        dirs.append(gitutil.toplevel(search_dir))
    except gitutil.GitError:
        pass
    return next((p for d in dirs for name in CONFIG_NAMES if os.path.exists(p := os.path.join(d, name))), None)


def _check_shape(given: dict[str, Any], default: dict[str, Any], name: str, at: str = "") -> None:
    """A table where a list belongs (or the reverse) would crash a review half way."""
    for key, value in given.items():
        want, where = default.get(key), f"{at}{key}"
        if isinstance(want, dict):
            if not isinstance(value, dict):
                raise ConfigError(f"{name}: `{where}` must be a table, written as [{where}]"
                                  + (' with paths = ["..."]' if where == "ignore" else ""))
            _check_shape(value, want, name, where + ".")
        elif isinstance(want, list) and not isinstance(value, list):
            raise ConfigError(f"{name}: `{where}` must be a list")


def parse_config(text: str, name: str) -> dict[str, Any]:
    """The text of a diffverdict.toml merged over the defaults."""
    try:
        given = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{name} is not valid TOML: {e}") from None
    _check_shape(given, DEFAULTS, name)
    return _merge(DEFAULTS, given)


def load_config(path: str | None = None, search_dir: str | None = None) -> dict[str, Any]:
    if path is None and search_dir:
        path = find_config(search_dir)
    if not path:
        return copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as fh:
            return parse_config(fh.read(), path)
    except UnicodeDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from None


def committed_config(repo: str, rev: str, names: tuple[str, ...] = CONFIG_NAMES) -> tuple[dict[str, Any], str]:
    """The configuration as the commit `rev` has it, and where it was found ("defaults" if nowhere)."""
    from . import gitutil
    for name in names:
        spec = gitutil._check_rev(f"{rev}:{name}")
        if gitutil.run_git(["cat-file", "-t", spec], repo, check=False).strip() == "blob":
            where = f"{name} at {rev[:12]}"
            return parse_config(gitutil.run_git(["show", spec], repo), where), where
    return copy.deepcopy(DEFAULTS), "defaults"


def agent_config(root: str, start: str) -> tuple[dict[str, Any], str]:
    """The configuration for judging a coding agent's work, and a note when the one on disk differs.

    An agent can edit diffverdict.toml like any other file, so the settings come from the commit its change starts
    from, as they do in CI (decisions 0006 and 0028)."""
    from . import gitutil
    cfg, _ = committed_config(root, start)
    disk = find_config(root)
    if not disk:
        return cfg, ""
    try:
        if load_config(disk) == cfg:
            return cfg, ""
    except (ConfigError, OSError):
        pass
    return cfg, (f"{os.path.basename(disk)} differs from the version this change started from ({gitutil.short(start)}). "
                 "That version was used; the new settings count once they are merged.")


def is_ignored(path: str, config: dict[str, Any]) -> bool:
    return any(fnmatch.fnmatch(path, pat) for pat in config.get("ignore", {}).get("paths", []))
