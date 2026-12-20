"""Sample merged pull requests from all of public GitHub and compare the gate with their reviews.

The repository backtests (backtest.py) replay the most-starred repositories: projects with mature
review cultures. Most pull requests on GitHub are not merged there. This module samples the long tail
too, through the search API, in random time windows across the past year:

    merged              any merged public PR (bots excluded), one-hour windows: what GitHub merges
    changes_requested   merged after a reviewer requested changes, one-day windows (formal change
                        requests are rare: ~30 an hour across GitHub against ~12,000 merges)

At most one PR per repository per window, so a busy monorepo or an agent farm cannot fill a window.
One search call returns the PR, its repository (stars, language) and its review conversation; the only
other call is the diff. There are no outcome labels (no later history is fetched): the sample measures
how the gate's findings line up with what reviewers said (conversation.py), by stratum, popularity
band and language. The window list comes from a seed, so a run can be repeated and extended. Most
sampled repositories are personal projects: saved rows keep the link but not the title below 100 stars.
"""
from __future__ import annotations

import datetime as dt
import json
import random
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .conversation import conversation_metrics, review_knowledge, summarize

_BOTS = "-author:app/dependabot -author:app/renovate -author:app/github-actions -author:app/pre-commit-ci"
STRATA = {
    "merged": ("is:pr is:merged is:public archived:false merged:{w} " + _BOTS, "hour"),
    "changes_requested": ("is:pr is:merged is:public archived:false review:changes_requested merged:{w} " + _BOTS,
                          "day"),
}
# conversation fields kept small: GraphQL cost grows with every nested connection
_FIELDS = """... on PullRequest { number title body state createdAt mergedAt url additions deletions changedFiles
  authorAssociation author { login __typename } reviewDecision
  repository { nameWithOwner stargazerCount isFork primaryLanguage { name } }
  reviews(first: 30) { nodes { state body author { login __typename } } }
  reviewThreads(first: 40) { nodes { comments(first: 3) { nodes { body path author { login __typename } } } } }
  comments(first: 30) { nodes { body author { login __typename } } } }"""


def windows(n: int, seed: int = 7, days: int = 365, settle_days: int = 14,
            today: dt.date | None = None) -> list[dt.datetime]:
    """`n` distinct random hour starts (UTC) between `days` and `settle_days` ago. Recent PRs are left out
    so their conversations have finished."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    end = dt.datetime.combine(today - dt.timedelta(days=settle_days), dt.time(), dt.timezone.utc)
    hours = (days - settle_days) * 24
    rng = random.Random(seed)
    return sorted(end - dt.timedelta(hours=h + 1) for h in rng.sample(range(hours), min(n, hours)))


def _window(start: dt.datetime, unit: str) -> str:
    if unit == "day":
        start = start.replace(hour=0)
    stop = start + (dt.timedelta(days=1) if unit == "day" else dt.timedelta(hours=1)) - dt.timedelta(seconds=1)
    f = "%Y-%m-%dT%H:%M:%SZ"
    return f"{start.strftime(f)}..{stop.strftime(f)}"


def band(stars: int | None) -> str:
    s = stars or 0
    return "0-9" if s < 10 else "10-99" if s < 100 else "100-999" if s < 1000 else "1000+"


def sample(n_windows: int, per_window: int, gh, load, store, seed: int = 7, strata=tuple(STRATA),
           refresh: bool = False, log=print, today: dt.date | None = None) -> list[dict[str, Any]]:
    """PRs in `gh pr list` shape plus `repo`, `stars`, `language`, `is_fork`, `sample` (the stratum) and
    `_conversation` (the review conversation the search returned). Each window's search result is cached."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    used: set[tuple[str, str]] = set()     # two hours on one day share a day window: search it once
    for i, start in enumerate(windows(n_windows, seed, today=today)):
        for stratum in strata:
            template, unit = STRATA[stratum]
            w = _window(start, unit)
            if (stratum, w) in used:
                continue
            used.add((stratum, w))
            key = f"sample__{stratum}__{w}__{per_window}"
            nodes = None if refresh else load(key)
            if nodes is None:
                q = "{ search(query: %s, type: ISSUE, first: %d) { nodes { %s } } }" % (
                    json.dumps(template.format(w=w)), min(100, per_window * 4), _FIELDS)
                try:
                    data = json.loads(gh(["api", "graphql", "-f", f"query={q}"], timeout=180))
                    nodes = [x for x in ((data.get("data") or {}).get("search") or {}).get("nodes") or []
                             if x and x.get("number")]
                except (RuntimeError, ValueError) as e:      # not cached: retried on the next run
                    log(f"  {stratum} {w}: skipped ({str(e)[:80]})")
                    continue
                store(key, nodes)
            taken: set[str] = set()
            for x in nodes:
                repo = (x.get("repository") or {}).get("nameWithOwner")
                if not repo or repo in taken or (repo, x["number"]) in seen:
                    continue
                if len(taken) == per_window:
                    break
                taken.add(repo)
                seen.add((repo, x["number"]))
                # kept with the PR, not under conversation.fetch_conversations' cache key: these limits are smaller
                conv = {k: x.get(k) for k in ("number", "author", "reviewDecision", "reviews", "reviewThreads",
                                              "comments")}
                r = x["repository"]
                out.append({"number": x["number"], "title": x.get("title") or "", "body": x.get("body") or "",
                            "state": x.get("state"), "createdAt": x.get("createdAt"), "mergedAt": x.get("mergedAt"),
                            "url": x.get("url"), "author": x.get("author") or {},
                            "authorAssociation": x.get("authorAssociation") or "",
                            "repo": repo, "stars": r.get("stargazerCount") or 0, "is_fork": bool(r.get("isFork")),
                            "language": (r.get("primaryLanguage") or {}).get("name") or "(none)",
                            "changed_files": x.get("changedFiles"), "sample": stratum,
                            "_conversation": conv})
        if (i + 1) % 25 == 0:
            log(f"  {i + 1}/{n_windows} windows, {len(out)} PRs")
    return out


def backtest_sample(prs: list[dict[str, Any]], engine, fetch_diff, review_row, parse_diff, refresh: bool = False,
                    workers: int = 8, log=print) -> list[dict[str, Any]]:
    """Replay sampled PRs. `fetch_diff`, `review_row` and `parse_diff` come from backtest.py (passed in to
    avoid a circular import)."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        diffs = list(pool.map(lambda p: fetch_diff(p["repo"], p["number"], refresh), prs))
    rows = []
    for pr, diff in zip(prs, diffs):
        if not diff or not parse_diff(diff):
            continue
        row = review_row(engine, pr["repo"], pr, diff)
        row.update(outcome="sampled", label=None, label_file=None, sample=pr["sample"], stars=pr["stars"],
                   language=pr["language"], is_fork=pr["is_fork"],
                   conversation=summarize(pr["_conversation"]))
        if pr["stars"] < 100:       # mostly personal projects: keep the link and the numbers, not the title
            row["title"] = ""
        rows.append(row)
    log(f"  {len(rows)} of {len(prs)} sampled PRs reviewed")
    return rows


def _rates(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {"prs": 0}
    return {
        "prs": n,
        "repos": len({r["repo"] for r in rows}),
        "flag_rate": round(sum(r["decision"] != "pass" for r in rows) / n, 3),
        "fail_rate": round(sum(r["decision"] == "fail" for r in rows) / n, 3),
        # a human wrote something or requested changes; AI reviewers (CodeRabbit, Copilot, ...) do not count
        "human_reviewed": round(sum(r["conversation"]["human_comments"] > 0
                                    or r["conversation"].get("human_changes_requested", False) for r in rows) / n, 3),
        "ai_only_changes_requested": round(sum(r["conversation"]["changes_requested"]
                                               and not r["conversation"].get("human_changes_requested", False)
                                               and r["conversation"]["human_comments"] == 0 for r in rows) / n, 3),
        "friction_rate": round(sum(r["conversation"]["friction"] for r in rows) / n, 3),
        "ai_reviewer": round(sum(bool(r["conversation"]["ai_reviewers"]) for r in rows) / n, 3),
        "median_additions": sorted(r.get("additions") or 0 for r in rows)[n // 2],
    }


def build_sample_report(name: str, rows: list[dict[str, Any]], meta: dict[str, Any], version: str) -> dict[str, Any]:
    by = lambda key: sorted({r[key] for r in rows})   # noqa: E731
    strata = {s: [r for r in rows if r["sample"] == s] for s in by("sample")}
    base = strata.get("merged", rows)
    rule_hits: dict[str, int] = {}
    for r in base:
        for rule in r.get("rules", []):
            rule_hits[rule] = rule_hits.get(rule, 0) + 1
    langs: dict[str, int] = {}
    for r in rows:
        langs[r["language"]] = langs.get(r["language"], 0) + 1
    top_langs = [k for k, _ in sorted(langs.items(), key=lambda kv: -kv[1])[:20]]
    return {
        "name": name, "kind": "sample", "engine_version": version,
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "description": "Merged public PRs sampled from all of GitHub through the search API in random time "
                       "windows (seeded); one PR per repository per window; bots excluded. No outcome labels: "
                       "the gate is compared with each PR's review conversation.",
        "sampling": meta,
        # flat decisions/metrics (what the web UI shows) come from the unbiased `merged` stratum
        "summary": {"prs": len(rows),
                    "decisions": {d: sum(r["decision"] == d for r in base) for d in ("pass", "review", "fail")},
                    "metrics": {k: v for k, v in _rates(base).items() if k != "prs"},
                    "by_stratum": {s: _rates(rr) for s, rr in strata.items()},
                    "decisions_by_stratum": {s: {d: sum(r["decision"] == d for r in rr)
                                                 for d in ("pass", "review", "fail")} for s, rr in strata.items()}},
        "by_stars": {s: {b: _rates([r for r in rr if band(r["stars"]) == b])
                         for b in ("0-9", "10-99", "100-999", "1000+")} for s, rr in strata.items()},
        "by_language": {s: {lang: _rates([r for r in rr if r["language"] == lang]) for lang in top_langs}
                        for s, rr in strata.items()},
        "conversation": {s: conversation_metrics(rr) for s, rr in strata.items()},
        "review_knowledge": review_knowledge(rows),
        "rule_hits": dict(sorted(rule_hits.items(), key=lambda kv: -kv[1])[:25]),
        "prs": rows,
    }


def print_sample_report(rep: dict[str, Any]) -> None:
    print(f"\n{rep['name']}  (engine v{rep['engine_version']}, {rep['summary']['prs']} PRs)")
    for s, m in rep["summary"]["by_stratum"].items():
        print(f"  {s:<18} " + "  ".join(f"{k}={v}" for k, v in m.items()))
    for s, bands in rep["by_stars"].items():
        print(f"\n{s} by repository stars:")
        for b, m in bands.items():
            print(f"  {b:<8} " + "  ".join(f"{k}={v}" for k, v in m.items()))
    for s, conv in rep["conversation"].items():
        print(f"\n{s}: concerns raised (recall = the pillar that should speak had a finding)")
        for cat, m in (conv.get("concerns") or {}).items():
            print(f"  {cat:<15} raised={m['prs_raised']}  recall={m['recall']}  lift={m['lift']}")
    print("\nwhat reviewers asked for (all strata), and where the responsible pillar was silent:")
    for cat, k in rep["review_knowledge"].items():
        print(f"  asked for {cat:<15} {k['prs_raised']} PRs, pillar silent on {k['pillar_silent']}: "
              + ", ".join(f"{ph!r}×{n}" for ph, n in list(k["top_phrases"].items())[:4]))
    print("\nmost frequent medium+ rules (merged stratum): "
          + ", ".join(f"{k}×{v}" for k, v in list(rep["rule_hits"].items())[:12]))
