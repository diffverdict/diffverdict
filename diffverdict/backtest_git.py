"""Git-history backtest: replay every mainline commit of a repository and label it with B-SZZ.

Why a second backtest source: the PR backtest (backtest.py) fetches one diff per API call, and
GitHub allows 5,000 calls an hour. A few hundred PRs per repository cover only days to weeks of
history in busy projects, which is too short for bug-fixing commits to land, so labels are scarce
and every AUC comes with a confidence interval too wide to compare versions. A shallow clone has
no such limit, and it gives the two things the API route lacks:

  * real SZZ labels (Sliwerski, Zimmermann & Zeller 2005): for every bug-fix commit, `git blame`
    the lines it deleted or changed (on its parent, ignoring whitespace) to find the commit that
    introduced them;
  * history features at the time of each change (history.py: author experience, file fix density,
    number of developers), the feature groups JIT studies rank among the strongest.

Mainline = `--first-parent` of the default branch. In squash/rebase workflows each commit is a PR;
in merge workflows the merge commit is the PR, its diff is taken against the first parent, and its
title is the PR title from the merge message. Blamed commits that live inside a merged branch are
mapped to the merge that brought them in.

Timeline per repository (all relative to the newest commit):
    [ warm-up: history only ][ scored commits ........................ ][ censored ]
     `--warmup-days` (180)                                               `--censor-days` (30)

Commits in the warm-up only feed the history features; commits in the last `--censor-days` are not
scored because a bug they introduced has had little time to be fixed. Known SZZ limits (fixes that
only add lines, cross-file bugs, refactorings blamed as causes) make labels noisy but unbiased
between engine versions, which is what a backtest needs.

Repositories are cloned under ~/.cache/diffverdict/git (shallow, single branch, no tags); git only
reads them, no repository code runs (no hooks, external diff drivers or textconv filters).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import context as ctx
from .backtest import FIX_TITLE, MAX_DIFF_BYTES, _significant, build_report, print_report
from .diff_parser import parse_diff
from .engine import ReviewEngine
from .history import Tracker

GIT_CACHE = Path(os.environ.get("DIFFVERDICT_CACHE", Path.home() / ".cache" / "diffverdict")) / "git"
MERGE_PR = re.compile(r"^Merge (?:pull request|PR) #(\d+)")
SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")
REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})")
SAFE_REPO = re.compile(r"^[\w.\-]+/[\w.\-]+$")
SEP_C, SEP_F = "\x1e", "\x1f"


def _git(repo: Path, args: list[str], timeout: int = 600) -> str:
    p = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300] or f"git {args[0]} failed")
    return p.stdout


def clone(name: str, months: int, refresh: bool = False, log=print) -> Path:
    if not SAFE_REPO.match(name):
        raise ValueError(f"not an owner/name repository: {name!r}")
    dest = GIT_CACHE / name.replace("/", "__")
    since = (dt.date.today() - dt.timedelta(days=int(months * 30.5))).isoformat()
    if dest.exists() and not refresh and _covers(dest, since):
        return dest
    # `--shallow-since` cuts every path at the date, so one merge whose first parent is older than the
    # window ends the --first-parent chain early (rails: 18 months requested, 6 months walked), and
    # `git fetch --deepen` then fails on such clones ("error in object: unshallow"). Re-cloning from an
    # earlier date is the reliable fix; the extra history only feeds the warm-up.
    for extra_years in (0, 1, 2, 4):
        if dest.exists():                      # our own cache entry
            import shutil
            shutil.rmtree(dest)
        frm = (dt.date.fromisoformat(since) - dt.timedelta(days=365 * extra_years)).isoformat()
        dest.parent.mkdir(parents=True, exist_ok=True)
        log(f"  cloning {name} (history since {frm}) ...")
        subprocess.run(["git", "clone", "--quiet", "--bare", "--single-branch", "--no-tags",
                        f"--shallow-since={frm}", f"https://github.com/{name}.git", str(dest)],
                       check=True, timeout=3600, capture_output=True)
        if _covers(dest, since):
            break
    return dest


def _covers(repo: Path, since: str) -> bool:
    """Does the first-parent chain reach back to `since` (or to the repository's first commit)?"""
    out = _git(repo, ["log", "--first-parent", "--format=%cI %P", "HEAD"]).strip().splitlines()
    if not out:
        return False
    last = out[-1].split()
    return last[0][:10] <= since or (len(last) == 1 and not (repo / "shallow").exists())


def mainline(repo: Path) -> list[dict[str, Any]]:
    """First-parent commits, oldest first, without the shallow boundary (its parent is missing)."""
    shallow = set()
    sf = repo / "shallow"
    if sf.exists():
        shallow = set(sf.read_text().split())
    out = _git(repo, ["log", "--first-parent", "--reverse",
                      f"--format={SEP_C}%H{SEP_F}%P{SEP_F}%an{SEP_F}%ae{SEP_F}%cI{SEP_F}%B", "HEAD"])
    commits = []
    for rec in out.split(SEP_C):
        if not rec.strip():
            continue
        sha, parents, an, ae, when, body = rec.split(SEP_F, 5)
        ps = parents.split()
        if not ps or sha in shallow:          # boundary commit: its parent was cut off
            continue
        lines = [ln for ln in body.strip().splitlines()]
        subject = lines[0] if lines else ""
        rest = "\n".join(lines[1:]).strip()
        pr = None
        m = MERGE_PR.match(subject)
        if m and len(ps) > 1:                                  # merge workflow: title is in the body
            pr = int(m.group(1))
            title = next((ln.strip() for ln in lines[1:] if ln.strip()), subject)
        else:
            title = subject
            m2 = SQUASH_PR.search(subject)
            pr = int(m2.group(1)) if m2 else None
        commits.append({"sha": sha, "parents": ps, "author": an, "email": ae, "when": when,
                        "title": title, "body": rest, "pr": pr})
    return commits


def file_lists(repo: Path) -> dict[str, list[str]]:
    """sha -> paths changed against the first parent, for every mainline commit (one git call)."""
    out = _git(repo, ["log", "--first-parent", "--diff-merges=first-parent", "--name-only",
                      f"--format={SEP_C}%H", "HEAD"])
    res = {}
    for rec in out.split(SEP_C):
        lines = [ln for ln in rec.strip().splitlines() if ln.strip()]
        if lines:
            res[lines[0]] = lines[1:]
    return res


def commit_diff(repo: Path, c: dict[str, Any]) -> str:
    out = _git(repo, ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", c["parents"][0], c["sha"]],
               timeout=300)
    return out[:MAX_DIFF_BYTES]


def _blame(repo: Path, fix: dict[str, Any], path: str, ranges: list[tuple[int, int]]) -> list[tuple[str, str]]:
    """(blamed sha, line text) for each line in `ranges` of `path` at the fix's parent."""
    args = ["blame", "--porcelain", "-w"]
    for a, b in ranges[:50]:
        args += ["-L", f"{a},{b}"]
    try:
        out = _git(repo, [*args, fix["parents"][0], "--", path], timeout=120)
    except (RuntimeError, subprocess.TimeoutExpired):
        return []
    res, cur = [], None
    for line in out.splitlines():
        if re.match(r"^[0-9a-f]{40} \d+ \d+", line):
            cur = line[:40]
        elif line.startswith("\t") and cur:
            res.append((cur, line[1:]))
    return res


def _ranges(nums: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for n in sorted(nums):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def _owner_map(repo: Path, commits: list[dict[str, Any]]) -> dict[str, str]:
    """Branch commit -> the mainline merge that brought it in (merge workflows only)."""
    owner = {}
    for c in commits:
        if len(c["parents"]) > 1:
            try:
                inner = _git(repo, ["rev-list", f"{c['parents'][0]}..{c['parents'][1]}"], timeout=120).split()
            except (RuntimeError, subprocess.TimeoutExpired):
                continue
            for s in inner:
                owner.setdefault(s, c["sha"])
    return owner


def szz(repo: Path, commits: list[dict[str, Any]], diffs: dict[str, list], log=print) -> tuple[dict, dict]:
    """B-SZZ over the sample. Returns (inducing sha -> fix shas, reverted sha -> reverting sha)."""
    index = {c["sha"]: c for c in commits}
    owner = _owner_map(repo, commits) if any(len(c["parents"]) > 1 for c in commits) else {}
    induced: dict[str, list[str]] = {}
    reverted: dict[str, str] = {}
    fixes = 0
    for c in commits:
        for m in REVERTS.finditer(c["body"] or ""):
            tgt = next((s for s in index if s.startswith(m.group(1))), None) or owner.get(m.group(1))
            if tgt:
                reverted.setdefault(tgt, c["sha"])
        if not FIX_TITLE.search(c["title"]) or c["title"].lower().startswith("revert"):
            continue
        files = diffs.get(c["sha"]) or []
        fixes += 1
        hit = set()
        for f in files:
            if f.status != "modified" and f.status != "renamed":
                continue
            src = f.old_path or f.path
            if not ctx.is_code(src) or ctx.is_test(src) or ctx.is_docs(src) or ctx.is_generated(src):
                continue
            nums = [ln.number for ln in f.removed if _significant(ln.text)]
            if not nums:
                continue
            for sha, text in _blame(repo, c, src, _ranges(nums)):
                if not _significant(text):
                    continue
                sha = sha if sha in index else owner.get(sha, sha)
                if sha in index and sha != c["sha"] and index[sha]["when"] < c["when"]:
                    hit.add(sha)
        for s in hit:
            induced.setdefault(s, []).append(c["sha"])
    log(f"    {fixes} fix commits blamed; {len(induced)} inducing commits, {len(reverted)} reverted")
    return induced, reverted


def backtest_git(names: list[str], engine: ReviewEngine, months: int = 18, warmup_days: int = 180,
                 censor_days: int = 30, max_commits: int = 1500, refresh: bool = False,
                 log=print) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in names:
        try:
            repo = clone(name, months, refresh, log)
            commits = mainline(repo)
        except (RuntimeError, ValueError, subprocess.SubprocessError) as e:
            log(f"  {name}: skipped ({str(e)[:200]})")
            continue
        if not commits:
            continue
        newest = dt.datetime.fromisoformat(commits[-1]["when"])
        start = dt.datetime.fromisoformat(commits[0]["when"]) + dt.timedelta(days=warmup_days)
        end = newest - dt.timedelta(days=censor_days)
        in_range = [c for c in commits if start <= dt.datetime.fromisoformat(c["when"]) <= end]
        scored = {c["sha"] for c in in_range[-max_commits:]}
        # diffs are needed for every commit that is scored or might be a fix of a scored commit
        first = next((i for i, c in enumerate(commits) if c["sha"] in scored), len(commits))
        diffs: dict[str, list] = {}
        raw: dict[str, str] = {}
        for c in commits[first:]:
            try:
                raw[c["sha"]] = commit_diff(repo, c)
            except (RuntimeError, subprocess.TimeoutExpired):
                continue
            diffs[c["sha"]] = parse_diff(raw[c["sha"]])
        induced, reverted = szz(repo, commits[first:], diffs, log)
        names = file_lists(repo)
        tracker = Tracker()
        n = 0
        for c in commits:
            when = dt.datetime.fromisoformat(c["when"])
            files = names.get(c["sha"], [])
            hist = tracker.features(c["email"] or c["author"], when, files)
            if c["sha"] in scored and diffs.get(c["sha"]):
                bot = bool(re.search(r"(?i)\[bot\]|dependabot|renovate|github-actions", c["author"] + c["email"]))
                rep = engine.review(_pr(diffs[c["sha"]], c, hist, bot))
                if c["sha"] in reverted:
                    outcome, label, ev = "reverted", "troubled", f"reverted by {reverted[c['sha']][:10]}"
                elif c["sha"] in induced:
                    outcome, label = "fix_induced", "troubled"
                    ev = "lines blamed by fix " + ", ".join(s[:10] for s in induced[c["sha"]][:3])
                else:
                    outcome, label, ev = "clean", "clean", "no fix commit blamed its lines"
                top = sorted(rep.findings, key=lambda f: -f.severity.rank)[:5]
                rows.append({
                    "repo": name, "number": c["pr"] or 0, "sha": c["sha"][:12], "title": c["title"][:200],
                    "url": f"https://github.com/{name}/commit/{c['sha']}", "merged_at": c["when"],
                    "author_association": "BOT" if bot else "",
                    "decision": rep.decision.value, "score": round(rep.score, 1), "risk": rep.risk_level,
                    "jit_risk": rep.stats.get("jit_risk"), "jit_features": rep.stats.get("jit_features"),
                    "label": label, "label_file": None, "outcome": outcome, "evidence": ev,
                    "additions": rep.stats["additions"], "deletions": rep.stats["deletions"],
                    "top_findings": [f"{f.severity.value}:{f.rule}" + (f" ({f.file})" if f.file else "") for f in top],
                    "rules": sorted({f.rule for f in rep.findings if f.severity.rank >= 2}),
                    "ai_agents": (rep.stats.get("provenance") or {}).get("agents") or [],
                })
                n += 1
            tracker.add(c["email"] or c["author"], when, files, c["title"])
        log(f"  {name}: {n} commits reviewed ({sum(r['repo'] == name and r['label'] == 'troubled' for r in rows)} troubled)")
    return rows


def provenance_split(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """SZZ outcomes of commits that declare a coding agent (Co-authored-by trailers and the like) vs the rest:
    the question buyers ask first ("is our AI-written code buggier?"), answered on the repository's history."""
    def part(rs: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rs)
        troubled = sum(r["label"] == "troubled" for r in rs)
        flagged = [r for r in rs if r["decision"] != "pass"]
        return {"commits": n, "troubled": troubled, "troubled_rate": round(troubled / n, 4) if n else None,
                "flag_rate": round(len(flagged) / n, 4) if n else None,
                "flagged_troubled_rate": round(sum(r["label"] == "troubled" for r in flagged) / len(flagged), 4)
                if flagged else None,
                "median_additions": sorted(r["additions"] for r in rs)[n // 2] if n else None}
    ai = [r for r in rows if r.get("ai_agents")]
    agents: dict[str, list[dict[str, Any]]] = {}
    for r in ai:
        for a in r["ai_agents"]:
            agents.setdefault(a, []).append(r)
    return {"ai_assisted": part(ai), "human": part([r for r in rows if not r.get("ai_agents")]),
            "agents": {a: part(rs) for a, rs in sorted(agents.items(), key=lambda x: -len(x[1]))}}


def _pr(files, c, hist, bot):
    from .models import PullRequest
    extras = {"history": hist}
    if bot:
        extras["author_association"] = "BOT"
    return PullRequest(files=files, title=c["title"], description=c["body"], author=c["author"], extras=extras)


def run(a) -> int:
    from .config import load_config
    engine = ReviewEngine(load_config(a.config))
    log = (lambda *x: print(*x, file=sys.stderr))
    rows = backtest_git(a.clone, engine, a.months, a.warmup_days, a.censor_days, a.max_commits, a.refresh, log)
    rep = build_report(a.name or f"Git backtest: {', '.join(a.clone[:3])}{'…' if len(a.clone) > 3 else ''}",
                       f"Mainline commits replayed through the gate; labels from B-SZZ (git blame of later fix "
                       f"commits) and reverts. First {a.warmup_days} days are history-only; the last "
                       f"{a.censor_days} days are censored.", rows)
    rep["source"] = "git"
    rep["provenance"] = provenance_split(rows)
    if a.format == "json":
        import json
        print(json.dumps(rep, indent=2))
    else:
        print_report(rep)
        pv = rep["provenance"]
        for k in ("ai_assisted", "human"):
            x = pv[k]
            print(f"  {k:<14} commits={x['commits']} troubled_rate={x['troubled_rate']} flag_rate={x['flag_rate']}")
    if a.save:
        import json
        Path(a.save).parent.mkdir(parents=True, exist_ok=True)
        Path(a.save).write_text(json.dumps(rep, indent=2))
        log(f"saved → {a.save}")
    return 0
