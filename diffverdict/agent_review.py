"""One way to review a coding agent's work, for the MCP tool, the push hook and the check when the agent is done: the scope,
the history and the run-to-run comparison of `diffverdict review`, judged by the settings the change started from."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import gitutil, lastrun, path_rules, scope as scopes
from .config import agent_config, load_config
from .diff_parser import parse_diff
from .engine import ReviewEngine
from .models import ReviewReport
from .pillars.agent_eval import load_agent_eval


@dataclass
class Result:
    report: ReviewReport
    note: str                                   # the settings on disk were not the ones used
    since: lastrun.Since | None = None
    scope: scopes.Scope | None = None


def judge(scope: scopes.Scope, root: str, config: dict[str, Any] | None = None, allowed: list[str] | None = None,
          evals: tuple[str | None, str | None] = (None, None), remember: bool = False
          ) -> tuple[ReviewReport, str, lastrun.Since | None]:
    """Review `scope`. `config` replaces the settings of the merge base; `remember` compares with the run before."""
    cfg, note = (config, "") if config else agent_config(root, scope.start) if scope.start else (load_config(search_dir=root), "")
    settings = lastrun.config_id(cfg)
    if scope.draft:
        cfg = {**cfg, "rules": {**dict.fromkeys(scopes.DRAFT_RULES, "off"), **cfg.get("rules", {})}}
    # results configured in diffverdict.toml are used when present; locally a missing file is not a finding
    extras = {**(load_agent_eval(cfg, root, *evals, missing_ok=not evals[0]) or {}), **scopes.inputs(scope, None, root, cfg)}
    if allowed is not None:
        files = parse_diff(scope.diff)
        path_rules.check_allowed(allowed, files, gitutil.tracked_files(root))
        extras["outside"] = path_rules.outside(files, allowed)
    report = ReviewEngine(cfg).review_diff(scope.diff, title=scope.title, description=scope.description, extras=extras)
    report.stats["scope"] = scope.line()
    sources = tuple(name for name, on in ((f"only {' '.join(allowed or [])}", allowed),
                                          ("evals", any(evals) or cfg.get("pillars", {}).get("agent_eval", {}).get("results"))) if on)
    return report, note, lastrun.record(scope, report, settings, root, sources) if remember else None


def branch(root: str, base: str | None = None, uncommitted: bool = True, title: str = "", description: str = "", **how: Any) -> Result | None:
    """Review the current branch, as `diffverdict review --worktree` does. None when nothing changed."""
    if uncommitted:
        scope = scopes._worktree(root, base)
    else:
        base = base or gitutil.default_base(root)
        if not base:
            raise gitutil.GitError("could not detect a base branch; pass 'base', e.g. 'origin/main'")
        scope = scopes._range(f"{base}...HEAD", root)
    if not scope.diff.strip():
        return None
    scope.title, scope.description = title or scope.title, description or scope.description
    report, note, since = judge(scope, root, remember=True, **how)
    return Result(report, note, since, scope)
