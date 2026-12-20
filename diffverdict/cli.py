"""Command line interface.

    diffverdict init                                                        # add DiffVerdict to this repo's CI
    diffverdict doctor                                                      # check the setup (locally or in CI)
    diffverdict review  --diff pr.diff --title "..." --description "..."   # or pipe a diff on stdin
    diffverdict review  --git main..HEAD                                    # review a local branch
    diffverdict serve   --port 8080                                         # web UI + JSON API
    diffverdict benchmark                                                   # score the mock PR corpus
    diffverdict review  --staged --fail-on fail                             # pre-commit hook (staged changes)
    diffverdict review  --pre-push --fail-on fail                           # pre-push hook (commits being pushed)
    diffverdict ci                                                          # inside GitHub, GitLab, Bitbucket, Azure, Jenkins, CircleCI
    diffverdict backtest --owner <user> --save benchmark/backtest/me.json   # replay real PR history
    diffverdict mcp                                                         # MCP server on stdio (Claude etc.)
    diffverdict platform --db diffverdict.db                                 # multi-tenant SaaS: dashboard + API
    DIFFVERDICT_SERVER=https://... DIFFVERDICT_API_KEY=dvk_... diffverdict review --git main..HEAD   # hosted gate

Exit codes for `review`: 0 = pass, 1 = fail, 2 = needs human review (useful as a CI gate).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

from .config import load_config
from .engine import ReviewEngine
from .pillars.agent_eval import load_agent_eval
from .reporters import RENDERERS

EXIT = {"pass": 0, "fail": 1, "review": 2}


def _git_diff(rng: str, repo: str) -> tuple[str, str, str]:
    diff = subprocess.run(["git", "-C", repo, "diff", "--no-color", "-M", rng],
                          check=True, capture_output=True, text=True).stdout
    head = re.split(r"\.{2,3}", rng)[-1] or "HEAD"   # main...HEAD as well as main..HEAD
    msg = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%s%n%b", head],
                         capture_output=True, text=True).stdout
    title, _, body = msg.partition("\n")
    return diff, title.strip(), body.strip()


ZERO_SHA = "0" * 40


def _pre_push_range(repo: str) -> str:
    """The commits a push would send: pre-commit's PRE_COMMIT_FROM_REF..TO_REF, else <default base>...HEAD."""
    from . import gitutil
    to_ref = os.environ.get("PRE_COMMIT_TO_REF") or os.environ.get("PRE_COMMIT_SOURCE") or "HEAD"
    from_ref = os.environ.get("PRE_COMMIT_FROM_REF") or os.environ.get("PRE_COMMIT_ORIGIN") or ""
    if from_ref and from_ref.strip("0") and gitutil.rev_exists(from_ref, repo):
        return f"{from_ref}...{to_ref}"
    base = os.environ.get("DIFFVERDICT_BASE") or gitutil.default_base(repo)
    if not base:
        raise SystemExit("diffverdict: can't tell what is being pushed; set DIFFVERDICT_BASE (e.g. origin/main)")
    return f"{base}...{to_ref}"


def cmd_review(a: argparse.Namespace) -> int:
    cfg = load_config(a.config, search_dir=a.repo or os.getcwd())
    title, desc = a.title or "", a.description or ""
    if a.pre_push:
        a.git = _pre_push_range(a.repo or ".")
    if a.staged:
        from . import gitutil
        diff = gitutil.run_git(["diff", "--cached", "--no-color", "--no-ext-diff", "-M"], a.repo or ".")
        # a commit being prepared has no PR title or description yet; don't count that against it
        rules = cfg.setdefault("rules", {})
        for rule in ("DOC-NO-TITLE", "DOC-NO-DESC", "DOC-SHORT-DESC", "DOC-NO-WHY", "RISK-NO-CONTEXT"):
            rules.setdefault(rule, "off")
    elif a.git:
        diff, t, d = _git_diff(a.git, a.repo or ".")
        title, desc = title or t, desc or d
    elif a.diff and a.diff != "-":
        with open(a.diff, encoding="utf-8", errors="replace") as fh:
            diff = fh.read()
    else:
        diff = sys.stdin.read()
    if a.description_file:
        with open(a.description_file, encoding="utf-8") as fh:
            desc = fh.read()
    server = a.server or os.environ.get("DIFFVERDICT_SERVER")
    if server:
        return _review_remote(a, server, diff, title, desc)
    if a.llm:
        cfg.setdefault("pillars", {}).setdefault("llm_review", {})["enabled"] = True
    if getattr(a, "osv", False):
        cfg.setdefault("pillars", {}).setdefault("security", {})["osv"] = True
    extras = load_agent_eval(cfg, a.repo or os.getcwd(), a.agent_eval, a.agent_baseline)
    if a.sarif:
        from .diff_parser import parse_diff
        from .sarif_in import load_sarif, read_sarif_files
        extras = dict(extras or {})
        extras["external_findings"] = load_sarif(read_sarif_files(a.sarif), parse_diff(diff))
    if a.git and not a.staged:          # defect-risk history features (jit.py) from the checkout
        from .history import for_diff
        parts = [p for p in re.split(r"\.{2,3}", a.git) if p]
        hist = for_diff(a.repo or ".", diff, parts[0], parts[-1] if len(parts) > 1 else "HEAD") if parts else None
        if hist:
            extras = {**(extras or {}), "history": hist}
        extras = {**(extras or {}), **_provenance_inputs(a.git, a.repo or ".")}
    report = ReviewEngine(cfg).review_diff(diff, title=title, description=desc, extras=extras)
    return _finish(a, report)


def _provenance_inputs(rng: str, repo: str) -> dict:
    """Commit messages and Git AI notes of a `--git` range, for AI provenance (provenance.py)."""
    from . import gitutil
    parts = [p for p in re.split(r"\.{2,3}", rng) if p]
    if len(parts) < 2 and not rng.endswith(("..", "...")):
        return {}
    base, head = parts[0], parts[1] if len(parts) > 1 else "HEAD"
    try:
        return {"commit_messages": gitutil.commit_messages(base, head, repo),
                "ai_notes": gitutil.ai_notes(base, head, repo)}
    except gitutil.GitError:
        return {}


def _finish(a: argparse.Namespace, report) -> int:
    rendered = RENDERERS[a.format](report)
    if a.output:
        with open(a.output, "w", encoding="utf-8") as fh:
            fh.write(rendered)
    else:
        print(rendered)
    if a.no_fail or a.fail_on == "never" or report.stats.get("mode") == "observe":
        return 0
    if a.fail_on == "fail" and report.decision.value == "review":
        return 0
    return EXIT[report.decision.value]


def _review_remote(a: argparse.Namespace, server: str, diff: str, title: str, desc: str) -> int:
    """Send the diff to a hosted DiffVerdict: the server's project policy applies and the review is recorded."""
    from .client import ClientError, DiffVerdictClient
    from .models import report_from_dict
    body: dict = {}
    if a.git and not a.staged:
        body["commit_messages"] = _provenance_inputs(a.git, a.repo or ".").get("commit_messages") or None
    if a.sarif:
        from .sarif_in import read_sarif_files
        body["sarif"] = read_sarif_files(a.sarif)
    try:
        out = DiffVerdictClient(server).review(diff, project=a.project, title=title, description=desc,
                                              source="cli", llm=a.llm or None, **body)
    except ClientError as e:
        print(f"diffverdict: hosted review failed: {e}", file=sys.stderr)
        return 3
    print(f"diffverdict: recorded as {out.get('id')} · {out.get('url')}", file=sys.stderr)
    return _finish(a, report_from_dict(out))


def cmd_platform(a: argparse.Namespace) -> int:
    try:
        from .saas.api import serve_platform
    except ImportError:
        print("diffverdict platform: the hosted platform is not part of the open-source package; "
              "use DiffVerdict Cloud (https://diffverdict.com) with DIFFVERDICT_SERVER", file=sys.stderr)
        return 2
    if a.reset_mfa:
        from .saas.service import ApiError, Platform
        try:
            Platform(a.db).admin_reset_mfa(a.reset_mfa)
        except ApiError as e:
            print(f"diffverdict platform: {e.message}", file=sys.stderr)
            return 1
        print(f"MFA is off for {a.reset_mfa}; their sessions were ended")
        return 0
    if a.set_plan:
        from .saas.service import ApiError, Platform
        try:
            Platform(a.db).admin_set_plan(a.set_plan[0], a.set_plan[1])
        except ApiError as e:
            print(f"diffverdict platform: {e.message}", file=sys.stderr)
            return 1
        print(f"{a.set_plan[0]} is now on the {a.set_plan[1]} plan")
        return 0
    serve_platform(a.host, a.port, load_config(a.config, search_dir=os.getcwd()), a.db)
    return 0


def cmd_serve(a: argparse.Namespace) -> int:
    from .server import serve
    serve(a.host, a.port, load_config(a.config, search_dir=os.getcwd()))
    return 0


def cmd_benchmark(a: argparse.Namespace) -> int:
    from .benchmark import run_benchmark
    return run_benchmark(a.cases, a.config, a.save, a.verbose)


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_server import serve_stdio
    serve_stdio(load_config(a.config, search_dir=os.getcwd()), config_is_explicit=bool(a.config))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="diffverdict", description="Pillar-based PR review & merge gate")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("review", help="review a diff")
    r.add_argument("--diff", help="path to a unified diff ('-' or omitted = stdin)")
    r.add_argument("--git", metavar="RANGE", help="git revision range, e.g. main..HEAD")
    r.add_argument("--repo", help="repository path for --git (default: cwd)")
    r.add_argument("--title", help="PR title")
    r.add_argument("--description", help="PR description text")
    r.add_argument("--description-file", help="read PR description from a file")
    r.add_argument("--format", choices=sorted(RENDERERS), default="text")
    r.add_argument("--output", "-o", help="write the report to a file")
    r.add_argument("--config", help="path to diffverdict.toml")
    r.add_argument("--staged", action="store_true", help="review the staged changes (git pre-commit hook)")
    r.add_argument("--pre-push", action="store_true",
                   help="review the commits being pushed (pre-commit's pre-push stage, or <base>...HEAD)")
    r.add_argument("--fail-on", choices=["review", "fail", "never"], default="review",
                   help="review (default): exit 1 on FAIL, 2 on REVIEW; fail: exit 0 on REVIEW; never: always 0")
    r.add_argument("--no-fail", action="store_true", help="always exit 0 (same as --fail-on never)")
    r.add_argument("--agent-eval", metavar="RESULTS", help="agent-eval-kit results.json to gate on")
    r.add_argument("--agent-baseline", metavar="RESULTS", help="baseline results.json to compare against")
    r.add_argument("--sarif", action="append", metavar="FILE",
                   help="merge findings from another analyzer's SARIF output (repeatable)")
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
    pl.add_argument("--reset-mfa", metavar="EMAIL", help="admin: turn MFA off for a user who lost their device and recovery codes")
    pl.add_argument("--set-plan", nargs=2, metavar=("ORG", "PLAN"), help="admin: move an organization to a plan")
    pl.set_defaults(func=cmd_platform)

    m = sub.add_parser("mcp", help="run as a Model Context Protocol server on stdio")
    m.add_argument("--config")
    m.set_defaults(func=cmd_mcp)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    return a.func(a)
