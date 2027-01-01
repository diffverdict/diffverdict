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
    [ warm-up: history only ][ scored commits ........................ ][ not scored ]
     `--warmup-days` (180)                                               `--follow-up-days` (60)

Commits in the warm-up only feed the history features. Every scored commit gets the same time to go wrong: a fix or
revert counts when it lands within `--follow-up-days`, and commits younger than that are not scored. (Until 7.7 the last
30 days were left out and older commits had no limit, so old commits looked worse than new ones; reports carry
`label_version` 2 since then, and rates from the two must not be compared.) Known SZZ limits (fixes that
only add lines, cross-file bugs, refactorings blamed as causes) make labels noisy but unbiased
between engine versions, which is what a backtest needs.

Repositories are cloned under ~/.cache/diffverdict/git (shallow, single branch, no tags); git only
reads them, no repository code runs (no hooks, external diff drivers or textconv filters).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from . import context as ctx
from .backtest import FIX_TITLE, MAX_DIFF_BYTES, _significant, build_report, print_report
from .diff_parser import parse_diff
from .engine import ReviewEngine
from .history import Tracker

GIT_CACHE = Path(os.environ.get("DIFFVERDICT_CACHE", Path.home() / ".cache" / "diffverdict")) / "git"
MERGE_PR = re.compile(r"^(?:Merge|Backport) (?:pull request|PR) #(\d+)")
SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")
REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})")
# what GitHub's Revert button writes when the PR was squashed: `Revert "Add x (#12)" (#15)`, `Reverts owner/name#12`
REVERT_TITLE = re.compile(r'(?i)^revert\s*:?\s*["\u201c](.+?)["\u201d]?\s*(?:\(#\d+\))?\s*$')
REVERTS_PR = re.compile(r"(?i)\breverts\s+(?:[\w.-]+/[\w.-]+)?#(\d+)")
LABEL_VERSION = 2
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


def mainline(repo: Path, since: str = "") -> list[dict[str, Any]]:
    """First-parent commits, oldest first, without the shallow boundary (its parent is missing)."""
    shallow = set()
    sf = repo / _git(repo, ["rev-parse", "--git-path", "shallow"]).strip()
    if sf.exists():
        shallow = set(sf.read_text().split())
    out = _git(repo, ["log", "--first-parent", "--reverse", *([f"--since={since}"] if since else []),
                      f"--format={SEP_C}%H{SEP_F}%P{SEP_F}%an{SEP_F}%ae{SEP_F}%cI{SEP_F}%B", "HEAD"])
    commits = []
    # a message may hold the separator itself (pasted from a terminal): a record starts where a hash follows it
    for rec in re.split(SEP_C + r"(?=[0-9a-f]{40,64}" + SEP_F + ")", out):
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
        said = subject[m.end():].strip(" :-") if m else ""            # "Backport PR #12: Fix the crash"
        if m and subject.startswith("Backport") and said and not said.startswith(("to ", "from ")):
            pr, title = int(m.group(1)), said
        elif m and (len(ps) > 1 or subject.startswith("Backport")):                                       # merge workflow: the title is in the body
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
    args = ["blame", "--porcelain", "-w", "--no-textconv"]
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


def _plain(title: str) -> str:
    return re.sub(r"\W+", " ", SQUASH_PR.sub("", title)).strip().lower()


def _revert_target(c: dict[str, Any], at: int, by_pr: dict[int, list], by_title: dict[str, list]) -> str | None:
    """The commit that a revert without "This reverts commit <hash>" takes back, by PR number or by title."""
    m = REVERT_TITLE.match(c["title"])
    refs = []
    if m or c["title"].lower().startswith("revert"):
        refs = [int(n) for n in REVERTS_PR.findall(c["body"] or "")]
    if m and (own := SQUASH_PR.search(m.group(1).rstrip(' "\u201d'))):       # its own number, not one it mentions
        refs.append(int(own.group(1)))
    # the latest one before the revert: a title or a number comes back when a change is landed again
    for found in [by_pr.get(n, []) for n in refs] + ([by_title.get(_plain(m.group(1)), [])] if m else []):
        if earlier := [sha for i, sha in found if i < at]:
            return earlier[-1]
    return None


def szz(repo: Path, commits: list[dict[str, Any]], diffs: dict[str, list], log=print) -> tuple[dict, dict]:
    """B-SZZ over the sample. Returns (inducing sha -> fix shas, reverted sha -> reverting sha)."""
    index = {c["sha"]: c for c in commits}
    owner = _owner_map(repo, commits) if any(len(c["parents"]) > 1 for c in commits) else {}
    induced: dict[str, list[str]] = {}
    reverted: dict[str, str] = {}
    # positions, not dates: `when` keeps each committer's time zone, so as text 10:00+02:00 looks later than 09:00+00:00
    order = {c["sha"]: i for i, c in enumerate(commits)}
    by_pr: dict[int, list[tuple[int, str]]] = {}
    by_title: dict[str, list[tuple[int, str]]] = {}
    for i, c in enumerate(commits):
        by_title.setdefault(_plain(c["title"]), []).append((i, c["sha"]))
        if c["pr"]:
            by_pr.setdefault(c["pr"], []).append((i, c["sha"]))
    fixes = 0
    for c in commits:
        for m in REVERTS.finditer(c["body"] or ""):
            tgt = next((s for s in index if s.startswith(m.group(1))), None) or owner.get(m.group(1))
            if tgt:
                reverted.setdefault(tgt, c["sha"])
        if tgt := _revert_target(c, order[c["sha"]], by_pr, by_title):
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
                if sha in index and sha != c["sha"] and order[sha] < order[c["sha"]]:
                    hit.add(sha)
        for s in hit:
            induced.setdefault(s, []).append(c["sha"])
    log(f"    {fixes} fix commits blamed; {len(induced)} inducing commits, {len(reverted)} reverted")
    return induced, reverted


def _row(name: str, c: dict[str, Any], rep, bot: bool, outcome: tuple[str, str, int | None], hosted: bool) -> dict[str, Any]:
    kind, ev, days = outcome
    found = sorted(rep.findings, key=lambda f: -f.severity.rank)
    counts = Counter(f"{f.severity.value}:{f.rule}" for f in found)
    return {
        "repo": name, "number": c["pr"] or 0, "sha": c["sha"][:12], "title": c["title"][:200],
        "url": f"https://github.com/{name}/commit/{c['sha']}" if hosted else "", "merged_at": c["when"],
        "author_association": "BOT" if bot else "",
        "decision": rep.decision.value, "score": round(rep.score, 1), "risk": rep.risk_level,
        "jit_risk": rep.stats.get("jit_risk"), "jit_features": rep.stats.get("jit_features"),
        "label": "clean" if kind == "clean" else "troubled", "label_file": None, "outcome": kind, "evidence": ev,
        "days_to_fix": days, "additions": rep.stats["additions"], "deletions": rep.stats["deletions"],
        "reasons": [r[:200] for r in rep.reasons],
        "top_findings": [f"{f.severity.value}:{f.rule}" + (f" ({f.file})" if f.file else "") for f in found[:5]],
        "findings": dict(counts),                      # every rule with its severity, to study thresholds afterwards
        "rules": sorted({f.rule for f in found if f.severity.rank >= 2}),
        "ai_agents": (rep.stats.get("provenance") or {}).get("agents") or [],
    }


def backtest_git(names: list[str], engines: list[ReviewEngine], months: int = 18, warmup_days: int = 180,
                 follow_up_days: int = 60, max_commits: int = 1500, refresh: bool = False, log=print,
                 paths: list[str] | None = None, failed: list[str] | None = None,
                 young: list[str] | None = None) -> list[list[dict[str, Any]]]:
    """Rows per engine, over the same commits. `names` are cloned from GitHub, `paths` are local repositories.
    The repositories that could not be read are added to `failed`. With `young`, a repository without enough
    follow-up is reviewed anyway and added there: its outcome labels mean nothing."""
    results: list[list[dict[str, Any]]] = [[] for _ in engines]
    since = (dt.date.today() - dt.timedelta(days=int(months * 30.5))).isoformat()
    for name, local in [(n, False) for n in names] + [(p, True) for p in paths or []]:
        try:
            if local:
                repo = Path(_git(Path(name), ["rev-parse", "--show-toplevel"]).strip())
                name, commits = repo.name, mainline(repo, since)
                if not commits:
                    raise ValueError(f"no commits since {since}; raise --months")
            else:
                repo = clone(name, months, refresh, log)
                commits = mainline(repo)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
            why = getattr(e, "stderr", None) or str(e)
            log(f"  {name}: skipped ({(why.decode(errors='replace') if isinstance(why, bytes) else why).strip()[:200]})")
            if failed is not None:
                failed.append(name)
            continue
        if not commits:
            continue
        times = {c["sha"]: dt.datetime.fromisoformat(c["when"]) for c in commits}
        newest, oldest = times[commits[-1]["sha"]], times[commits[0]["sha"]]
        # a young repository still gets scored: the warm-up takes at most a third of its history
        start = oldest + min(dt.timedelta(days=warmup_days), (newest - oldest) / 3)
        end = newest - dt.timedelta(days=follow_up_days)
        in_range = [c for c in commits if start <= times[c["sha"]] <= end]
        if not in_range and young is not None:
            # too young to know what went wrong later, but not too young to show what the gate would have said
            in_range = commits
            young.append(name)
        if not in_range:
            log(f"  {name}: too little history: no commit has {follow_up_days} days of follow-up; "
                "see --follow-up-days and --months")
            if failed is not None:
                failed.append(name)
            continue
        scored = {c["sha"] for c in in_range[-max_commits:]}
        # diffs are needed for every commit that is scored or might be a fix of a scored commit
        first = next((i for i, c in enumerate(commits) if c["sha"] in scored), len(commits))
        diffs: dict[str, list] = {}
        for c in commits[first:]:
            try:
                diffs[c["sha"]] = parse_diff(commit_diff(repo, c))
            except (RuntimeError, subprocess.TimeoutExpired):
                continue
        induced, reverted = szz(repo, commits[first:], diffs, log)

        def outcome(sha: str) -> tuple[str, str, int | None]:
            age = lambda later: (times[later] - times[sha]).total_seconds() / 86400     # noqa: E731
            if sha in reverted and age(reverted[sha]) <= follow_up_days:
                return "reverted", f"reverted by {reverted[sha][:10]}", int(age(reverted[sha]))
            fixes = [s for s in induced.get(sha, []) if age(s) <= follow_up_days]
            if fixes:
                return "fix_induced", "lines blamed by fix " + ", ".join(s[:10] for s in fixes[:3]), int(age(fixes[0]))
            return "clean", "no fix commit blamed its lines", None

        changed = file_lists(repo)
        tracker = Tracker()
        n = troubled = 0
        for c in commits:
            when = times[c["sha"]]
            files = changed.get(c["sha"], [])
            hist = tracker.features(c["email"] or c["author"], when, files)
            if c["sha"] in scored and diffs.get(c["sha"]):
                bot = bool(re.search(r"(?i)\[bot\]|dependabot|renovate|github-actions", c["author"] + c["email"]))
                out = outcome(c["sha"])
                for engine, rows in zip(engines, results):
                    rows.append(_row(name, c, engine.review(_pr(diffs[c["sha"]], c, hist, bot)), bot, out, not local))
                n += 1
                troubled += out[0] != "clean"
            tracker.add(c["email"] or c["author"], when, files, c["title"])
        log(f"  {name}: {n} commits reviewed ({troubled} troubled)")
    return results


def plain_summary(rows: list[dict[str, Any]], follow_up_days: int | None, titles: int = 10) -> str:
    """The answer to "what would this have done here", before any statistics. `follow_up_days` None: the
    repository is too young to tell which changes went wrong later, so nothing is said about that."""
    def later(rs: list[dict[str, Any]]) -> str:
        return f"{sum(r['label'] == 'troubled' for r in rs)} of the {len(rs)}"
    stopped = [r for r in rows if r["decision"] == "fail"]
    asked = [r for r in rows if r["decision"] == "review"]
    passed = [r for r in rows if r["decision"] == "pass"]
    out = [f"Of the last {len(rows)} changes, DiffVerdict would have passed {len(passed)}, asked for a review of "
           f"{len(asked)} and stopped {len(stopped)}."]
    if follow_up_days is None:
        out.append("The history is too short to tell which of them were fixed or reverted later.")
        lists = ((f"Stopped ({len(stopped)}):", stopped), (f"Sent to review ({len(asked)}):", asked))
    else:
        out.append(f"Fixed or reverted within {follow_up_days} days: {later(passed)} passed, {later(asked)} sent to review, "
                   f"{later(stopped)} stopped.")
        caught = [r for r in stopped + asked if r["label"] == "troubled"]
        lists = ((f"Flagged, and later fixed or reverted ({len(caught)}):", caught),
                 (f"Stopped, and nothing went wrong later ({sum(r['label'] == 'clean' for r in stopped)}): "
                  "check whether these are false alarms", [r for r in stopped if r["label"] == "clean"]))
    for head, rs in lists:
        if rs:
            out += ["", head]
            out += [f"  {r['sha']}  {r['title'][:70]}  [{', '.join(t.split(' ')[0] for t in r['top_findings'][:2])}]"
                    for r in rs[-titles:][::-1]]
            if len(rs) > titles:
                out.append(f"  ... and {len(rs) - titles} more")
    return "\n".join(out)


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
    log = (lambda *x: print(*x, file=sys.stderr))
    paths = a.path or []
    own = paths[0] if len(paths) == 1 and not a.clone else None      # one local repository: its own diffverdict.toml
    try:
        engines = [ReviewEngine(load_config(a.config, own))]
        if a.compare_config:
            engines.append(ReviewEngine(load_config(a.compare_config)))
    except (OSError, ValueError) as e:
        print(f"can't read the configuration: {e}", file=sys.stderr)
        return 3
    names, failed = list(a.clone or []), []
    young: list[str] | None = [] if own else None
    results = backtest_git(names, engines, a.months, a.warmup_days, a.follow_up_days, a.max_commits, a.refresh, log,
                           paths, failed, young)
    rows = results[0]
    if not rows:
        print("Nothing was reviewed: " + (f"could not read {', '.join(failed)}." if failed else "no commits in range."),
              file=sys.stderr)
        return 3
    shown = names + [r for r in dict.fromkeys(r["repo"] for r in rows) if r not in names]

    def report(rs: list[dict[str, Any]], suffix: str = "") -> dict[str, Any]:
        rep = build_report((a.name or f"Git backtest: {', '.join(shown[:3])}{'…' if len(shown) > 3 else ''}") + suffix,
                           f"Mainline commits replayed through the gate; labels from B-SZZ (git blame of later fix "
                           f"commits) and reverts within {a.follow_up_days} days. First {a.warmup_days} days are "
                           f"history-only; the last {a.follow_up_days} days are not scored.", rs)
        rep.update(source="git", label_version=LABEL_VERSION, follow_up_days=a.follow_up_days, provenance=provenance_split(rs))
        if failed:
            rep["skipped"] = failed
        if young:
            rep["outcomes_known"] = False       # nothing had time to be fixed or reverted: read the verdicts only
        return rep

    rep = report(rows)
    if a.format == "json":
        print(json.dumps({"report": rep, "compare": report(results[1], f" with {a.compare_config}")} if a.compare_config
                         else rep, indent=2))
    else:
        print("\n" + plain_summary(rows, None if young else a.follow_up_days))
        if paths:
            print("\nCommit messages stand in for pull request descriptions here, so expect fewer findings about a "
                  "missing description on real pull requests.")
        if a.compare_config:
            from .backtest_compare import by_key, print_diff
            print(f"\nWith {a.compare_config} instead (old = {a.config or 'the current configuration'}, new = {a.compare_config}):")
            print_diff(by_key(rows), by_key(results[1]), show_all=True)
        elif paths and not a.stats:
            print("`--stats` adds the statistics; `diffverdict explain RULE` says what a rule means.")
        else:
            print_report(rep)
            pv = rep["provenance"]
            for k in ("ai_assisted", "human"):
                x = pv[k]
                print(f"  {k:<14} commits={x['commits']} troubled_rate={x['troubled_rate']} flag_rate={x['flag_rate']}")
    if a.save:
        out = [(Path(a.save), rep)]
        if a.compare_config:
            out.append((Path(a.save).with_suffix(".compare.json"), report(results[1], f" with {a.compare_config}")))
        for path, r in out:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(r, indent=2))
            log(f"saved → {path}")
    if failed:
        print(f"Not included, because they could not be read: {', '.join(failed)}", file=sys.stderr)
    return 0
