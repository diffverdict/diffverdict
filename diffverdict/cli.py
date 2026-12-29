"""Command line interface.

    diffverdict init                                                        # add DiffVerdict to this repo's CI
    diffverdict doctor                                                      # check the setup (locally or in CI)
    diffverdict review                                                      # what you have now: branch + uncommitted + new files
    diffverdict review  --uncommitted                                       # only what isn't committed yet
    diffverdict review  --worktree --format agent                           # the same review, written for a coding agent
    diffverdict explain QUAL-SWALLOW                                        # what a rule means (`diffverdict rules` lists them)
    diffverdict review  --diff pr.diff --title "..." --description "..."   # or pipe a diff on stdin
    diffverdict review  --git main...HEAD                                   # review a local branch
    diffverdict serve   --port 8080                                         # web UI + JSON API
    diffverdict benchmark                                                   # score the mock PR corpus
    diffverdict review  --staged --fail-on fail                             # pre-commit hook (staged changes)
    diffverdict review  --pre-push --fail-on fail                           # pre-push hook (commits being pushed)
    diffverdict ci                                                          # inside GitHub, GitLab, Bitbucket, Azure, Jenkins, CircleCI
    diffverdict backtest --owner <user> --save benchmark/backtest/me.json   # replay real PR history
    diffverdict mcp                                                         # MCP server on stdio (Claude etc.)
    diffverdict platform --db diffverdict.db                                 # multi-tenant SaaS: dashboard + API
    DIFFVERDICT_SERVER=https://... DIFFVERDICT_API_KEY=dvk_... diffverdict review --git main...HEAD   # hosted gate

Exit codes for `review`: 0 = pass (or nothing to review), 1 = fail, 2 = needs human review, 3 = could not run.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .config import ConfigError, load_config
from .engine import ReviewEngine
from .gitutil import GitError
from .pillars.agent_eval import load_agent_eval
from .reporters import RENDERERS, nothing, to_agent, to_text

EXIT = {"pass": 0, "fail": 1, "review": 2}
NOT_RUN = 3             # nothing was judged: bad input, no repository, unreadable config


def cmd_review(a: argparse.Namespace) -> int:
    from . import gitutil, lastrun, path_rules, rulebook, scope as scopes
    from .diff_parser import parse_diff
    repo = a.repo or "."
    if a.brief and a.format != "text":
        _note(f"note: --brief only shortens the text report, not --format {a.format}")
    cfg = load_config(a.config, search_dir=a.repo or os.getcwd())
    settings = lastrun.config_id(cfg)
    server = a.server or os.environ.get("DIFFVERDICT_SERVER")
    tracked = gitutil.tracked_files(repo) if cfg.get("together") or a.allowed_paths else []
    for problem in [] if server else rulebook.config_problems(cfg, tracked):
        _note(f"warning: configuration: {problem}")
    try:
        scope = scopes.from_args(a)
    except scopes.EmptyInput as e:
        _note(str(e))
        return NOT_RUN
    for note in scope.notes:
        _note(f"note: {note}")
    evals = a.agent_eval or a.agent_baseline or cfg.get("pillars", {}).get("agent_eval", {}).get("results")
    if not scope.diff.strip() and not evals and not a.sarif:
        # no decision and no score: nothing was judged. Exit 0, or a commit without changes could not be made
        _write_report(a, nothing(a.format, scope.label))
        if a.format == "text" and scope.kind == "worktree" and not a.output:
            _try_next(repo)
        return 0
    if scope.draft:
        for rule in scopes.DRAFT_RULES:
            cfg.setdefault("rules", {}).setdefault(rule, "off")
    if a.allowed_paths:
        try:
            path_rules.check_allowed(a.allowed_paths, parse_diff(scope.diff), tracked)
        except ValueError as e:
            raise ConfigError(str(e)) from None
    title, desc = a.title or scope.title, a.description or scope.description
    if a.description_file:
        with open(a.description_file, encoding="utf-8") as fh:
            desc = fh.read()
    if server:
        return _review_remote(a, server, scope, title, desc)
    if a.llm:
        cfg.setdefault("pillars", {}).setdefault("llm_review", {})["enabled"] = True
    if getattr(a, "osv", False):
        cfg.setdefault("pillars", {}).setdefault("security", {})["osv"] = True
    extras = load_agent_eval(cfg, a.repo or os.getcwd(), a.agent_eval, a.agent_baseline)
    if a.sarif:
        from .sarif_in import load_sarif, read_sarif_files
        extras = dict(extras or {})
        extras["external_findings"] = load_sarif(read_sarif_files(a.sarif), parse_diff(scope.diff))
    if a.allowed_paths:
        extras = {**(extras or {}), "outside": path_rules.outside(parse_diff(scope.diff), a.allowed_paths)}
    if a.coverage:
        extras = {**(extras or {}), "coverage": _coverage(a, scope, repo)}
    extras = {**(extras or {}), **scopes.inputs(scope, a.git, repo, cfg)}
    # hooks are gates, so there the change's own ignore comments don't count (decision 0016)
    engine = ReviewEngine(cfg, inline_ignores=scope.kind not in ("staged", "push"))
    try:
        report = engine.review_diff(scope.diff, title=title, description=desc, extras=extras)
    except ValueError as e:
        if "is not a valid Severity" in str(e):
            raise ConfigError(f"configuration: {e} (use info, low, medium, high or critical)") from None
        raise
    if scope.kind not in ("file", "stdin"):
        report.stats["scope"] = scope.line()
    pillars = cfg.get("pillars", {})
    sources = tuple(name for name, on in (("llm", pillars.get("llm_review", {}).get("enabled")), ("sarif", a.sarif), ("coverage", a.coverage),
                                          (f"only {' '.join(a.allowed_paths or [])}", a.allowed_paths),
                                          ("osv", pillars.get("security", {}).get("osv")), ("evals", evals)) if on)
    return _finish(a, report, lastrun.record(scope, report, settings, repo, sources))


def _try_next(repo: str) -> None:
    """After "nothing to review" on a clean checkout, the first thing many people see: commands that show something."""
    from . import gitutil
    if not gitutil.rev_exists("HEAD~1", repo):
        return
    print("\nTry instead:\n"
          "  diffverdict review --git HEAD~1..HEAD   # the last commit\n"
          "  diffverdict backtest --path .           # what it would have said about your recent history")


def _coverage(a: argparse.Namespace, scope, repo: str) -> dict:
    from . import coverage_in, gitutil
    from .diff_parser import parse_diff
    top = gitutil.toplevel(repo) if gitutil.is_repo(repo) else repo
    differ: list[str] = []          # the report is about the files on disk; where the reviewed ones differ, lines don't fit
    if scope.kind == "staged":
        differ = gitutil.differs("", top)
    elif scope.head and (scope.kind == "push" or scope.kind == "range" and scope.commits):
        differ = gitutil.differs(scope.head, top)
    found = coverage_in.load(a.coverage, parse_diff(scope.diff), top, gitutil.tracked_files(repo), differ)
    for note in found["notes"]:
        _note(f"warning: coverage: {note}")
    for made in found["made"]:
        _note(f"note: coverage: {made}")
    return found


def _note(text: str) -> None:
    print(f"diffverdict: {text}", file=sys.stderr)


def _write_report(a: argparse.Namespace, rendered: str) -> None:
    if a.output:
        with open(a.output, "w", encoding="utf-8") as fh:
            fh.write(rendered)
    else:
        print(rendered)


def _finish(a: argparse.Namespace, report, since=None) -> int:
    if a.format == "text":
        rendered = to_text(report, brief=a.brief, since=since)
    elif a.format == "agent":
        rendered = to_agent(report, since=since)
    else:                               # machine formats: the same input gives the same output, run after run
        rendered = RENDERERS[a.format](report)
        ignored = len(report.stats.get("ignored") or [])
        if ignored and a.format not in ("markdown", "json"):
            _note(f"note: {ignored} finding(s) left out because of an ignore comment")
    _write_report(a, rendered)
    if a.no_fail or a.fail_on == "never" or report.stats.get("mode") == "observe":
        return 0
    if a.fail_on == "fail" and report.decision.value == "review":
        return 0
    return EXIT[report.decision.value]


def _review_remote(a: argparse.Namespace, server: str, scope, title: str, desc: str) -> int:
    """Send the diff to a hosted DiffVerdict: the server's project policy applies and the review is recorded."""
    from .client import ClientError, DiffVerdictClient
    from . import gitutil
    from .models import report_from_dict
    from .scope import provenance_inputs
    body: dict = {}
    if scope.kind not in ("file", "stdin"):     # the server counts reviews of one branch as one pull request
        body["branch"] = gitutil.current_branch(a.repo or ".")
    if scope.base:
        from .history import for_diff
        body["commit_messages"] = provenance_inputs(scope, a.repo or ".").get("commit_messages") or None
        body["history"] = for_diff(a.repo or ".", scope.diff, scope.base, scope.head) or None
    if a.sarif:
        from .sarif_in import read_sarif_files
        body["sarif"] = read_sarif_files(a.sarif)
    if a.allowed_paths:
        body["allowed_paths"] = a.allowed_paths
    if a.coverage:
        body["coverage"] = _coverage(a, scope, a.repo or ".")
    try:
        out = DiffVerdictClient(server).review(scope.diff, project=a.project, title=title, description=desc,
                                              source="cli", llm=a.llm or None, **body)
    except ClientError as e:
        print(f"diffverdict: hosted review failed: {e}", file=sys.stderr)
        return NOT_RUN
    print(f"diffverdict: recorded as {out.get('id')} · {out.get('url')}", file=sys.stderr)
    report = report_from_dict(out)
    if scope.kind not in ("file", "stdin"):
        report.stats["scope"] = scope.line()
    return _finish(a, report)


def cmd_platform(a: argparse.Namespace) -> int:
    print("diffverdict platform: the hosted platform is not part of the open-source package; "
          "use DiffVerdict Cloud (https://diffverdict.com) with DIFFVERDICT_SERVER", file=sys.stderr)
    return 2


def cmd_serve(a: argparse.Namespace) -> int:
    from .server import serve
    serve(a.host, a.port, load_config(a.config, search_dir=os.getcwd()))
    return 0


def cmd_benchmark(a: argparse.Namespace) -> int:
    from .benchmark import run_benchmark
    return run_benchmark(a.cases, a.config, a.save, a.verbose)


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_server import serve_stdio
    serve_stdio(load_config(a.config) if a.config else None, config_is_explicit=bool(a.config))
    return 0


def build_parser() -> argparse.ArgumentParser:
    from . import __version__
    ap = argparse.ArgumentParser(prog="diffverdict", description="Pillar-based PR review & merge gate")
    ap.add_argument("--version", action="version", version=f"diffverdict {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("review", help="review a diff")
    r.add_argument("--diff", help="path to a unified diff ('-' = stdin, also the default when input is piped)")
    r.add_argument("--worktree", action="store_true",
                   help="review everything since the base branch: commits, uncommitted changes and new files "
                        "(the default in a terminal)")
    r.add_argument("--base", metavar="BRANCH", help="with --worktree (implied): the branch to compare with "
                                                    "(default: DIFFVERDICT_BASE, then origin's default branch)")
    r.add_argument("--uncommitted", action="store_true", help="review only what isn't committed yet, new files included")
    r.add_argument("--git", metavar="RANGE", help="git revision range, e.g. main...HEAD")
    r.add_argument("--repo", help="repository path (default: cwd)")
    r.add_argument("--title", help="PR title")
    r.add_argument("--description", help="PR description text")
    r.add_argument("--description-file", help="read PR description from a file")
    r.add_argument("--format", choices=sorted(RENDERERS), default="text",
                   help="text (default); agent: compact plain text for a coding agent; the rest are for tools")
    r.add_argument("--brief", action="store_true", help="text report with the verdict, the reasons and the findings "
                                                        "that gate, nothing else")
    r.add_argument("--allow-empty", action="store_true",
                   help="accept an empty --diff file or empty piped input (default: exit 3, because the command "
                        "that should have written it probably failed)")
    r.add_argument("--output", "-o", help="write the report to a file")
    r.add_argument("--config", help="path to diffverdict.toml")
    r.add_argument("--staged", action="store_true", help="review the staged changes (git pre-commit hook)")
    r.add_argument("--pre-push", action="store_true",
                   help="review the commits being pushed (pre-commit's pre-push stage, or <base>...HEAD)")
    r.add_argument("--fail-on", choices=["review", "fail", "never"], default="review",
                   help="review (default): exit 1 on FAIL, 2 on REVIEW; fail: exit 0 on REVIEW; never: always 0")
    r.add_argument("--no-fail", action="store_true", help="exit 0 whatever the verdict (same as --fail-on never)")
    r.add_argument("--agent-eval", metavar="RESULTS", help="agent-eval-kit results.json to gate on")
    r.add_argument("--agent-baseline", metavar="RESULTS", help="baseline results.json to compare against")
    r.add_argument("--sarif", action="append", metavar="FILE",
                   help="merge findings from another analyzer's SARIF output (repeatable)")
    r.add_argument("--allowed-paths", action="append", metavar="GLOB",
                   help="the only paths this change may touch, e.g. 'src/billing/**' (repeatable); anything else asks "
                        "for a review. For work handed to a coding agent")
    r.add_argument("--coverage", action="append", metavar="FILE",
                   help="show the changed lines that no test ran, from the coverage report your tests made "
                        "(LCOV, Cobertura, JaCoCo or coverage.py JSON; repeatable)")
    r.add_argument("--osv", action="store_true",
                   help="check every dependency the diff adds against OSV.dev (malware fails, known "
                        "vulnerabilities need a human); network, same as [pillars.security] osv = true")
    r.add_argument("--llm", action="store_true",
                   help="add the LLM Review pillar (needs `pip install anthropic` and credentials)")
    r.add_argument("--server", help="hosted DiffVerdict URL (or DIFFVERDICT_SERVER); needs DIFFVERDICT_API_KEY")
    r.add_argument("--project", help="project slug on the server (or DIFFVERDICT_PROJECT)")
    r.set_defaults(func=cmd_review)

    s = sub.add_parser("serve", help="run the web UI and JSON API")
    s.add_argument("--host", default=os.environ.get("DIFFVERDICT_HOST", "127.0.0.1"),
                   help="interface to listen on (default 127.0.0.1; 0.0.0.0 exposes it to the network)")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    s.add_argument("--config")
    s.set_defaults(func=cmd_serve)

    b = sub.add_parser("benchmark", help="evaluate the engine on the labelled mock PR corpus")
    b.add_argument("--cases", default=None, help="corpus directory (default: bundled benchmark/cases)")
    b.add_argument("--config")
    b.add_argument("--save", help="write per-case results JSON here")
    b.add_argument("--verbose", "-v", action="store_true")
    b.set_defaults(func=cmd_benchmark)

    from .ci import add_parser as add_ci_parser
    add_ci_parser(sub)

    from .onboarding import add_parsers as add_onboarding_parsers
    add_onboarding_parsers(sub)

    from .rulebook import add_parsers as add_rule_parsers
    add_rule_parsers(sub)

    from .backtest import add_parser as add_backtest_parser
    add_backtest_parser(sub)

    from .calibrate import add_parser as add_calibrate_parser
    add_calibrate_parser(sub)

    pl = sub.add_parser("platform", help="run DiffVerdict Cloud: multi-tenant dashboard, REST API, webhooks")
    pl.add_argument("--host", default=os.environ.get("DIFFVERDICT_HOST", "127.0.0.1"),
                    help="interface to listen on (default 127.0.0.1; containers set DIFFVERDICT_HOST=0.0.0.0)")
    pl.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    pl.add_argument("--db", default=os.environ.get("DIFFVERDICT_DB", "diffverdict.db"), help="SQLite database file")
    pl.add_argument("--config", help="base diffverdict.toml every project policy starts from")
    pl.set_defaults(func=cmd_platform)

    m = sub.add_parser("mcp", help="run as a Model Context Protocol server on stdio")
    m.add_argument("--config")
    m.set_defaults(func=cmd_mcp)
    from .agent_hook import add_parser as add_hook_parser
    add_hook_parser(sub)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.func(a)
    except BrokenPipeError:                 # `diffverdict review | head`: the reader left, that is all
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        return NOT_RUN
    except (GitError, ConfigError, OSError, json.JSONDecodeError) as e:
        # an uncaught exception exits 1, which means FAIL; this is "could not run", in one line
        if os.environ.get("DIFFVERDICT_DEBUG"):
            raise
        _note(_one_line(e))
        return NOT_RUN


def _one_line(e: Exception) -> str:
    if isinstance(e, OSError) and e.strerror:
        return f"{e.filename}: {e.strerror}" if e.filename else str(e.strerror)
    if isinstance(e, json.JSONDecodeError):
        return f"not valid JSON: {e}"
    return next((line.strip() for line in str(e).splitlines() if line.strip()), type(e).__name__)
