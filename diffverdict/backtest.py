"""Backtesting: replay historical pull requests through the engine and compare with what happened.

Mock corpora measure rules we already thought of. A backtest measures the engine on real history,
using *outcome* labels that nobody wrote for the benchmark:

    reverted        a later PR or commit reverts this PR                      -> strong "bad" signal
    fix_induced     a later fix PR (title says fix/bug/hotfix/...) deletes or rewrites lines that
                    this PR added, within `szz_window` days                 -> line-level SZZ label (v7)
    fixed_later     a later fix PR touches one of this PR's files within
                    `fix_window` days, but none of its lines               -> weak file-level proxy (v6)
    changes_req     a reviewer requested changes                             -> "needed a human"
    clean           merged, none of the above
    too_recent      merged less than `fix_window` days before the newest PR  -> right-censored, not scored,
                    even if it was already reverted or fixed (v7.6)
    unmerged        closed without merging (abandoned, duplicate, rejected)  -> reported, not scored

Two label sets are scored. The primary (`label`) counts only reverted and fix_induced PRs as
troubled: SZZ links the fix to the lines it repairs, so a follow-up that merely shares a file no
longer counts. `label_file` keeps the v6 file-level proxy (reverted, fix_induced or fixed_later) so
reports stay comparable with older versions. SZZ is approximated without `git blame`: a fix's
deleted line is attributed to the most recent earlier PR in the sample that added the same
(whitespace-normalised, non-trivial) line to the same file. Known SZZ blind spots apply: fixes that
only add lines, and bugs whose fix lands in another file, are invisible (Rezk et al. 2023; Lyu et al.
2024: ~17% and ~13% of fixes respectively).

Metrics (all on merged PRs):
    flag rate       share of PRs the gate did not PASS
    troubled        reverted or fixed_later
    precision       P(troubled | flagged)            recall  P(flagged | troubled)
    lift            precision / base rate of troubled PRs (1.0 = no better than chance; at most 1 / flag rate)
    risk_ratio      P(troubled | flagged) / P(troubled | passed), and the same within bands of equal PR size
                    (`risk_ratio_size_adjusted`), which asks what the gate knows beyond "big PRs break more"
    auc             probability a troubled PR scores lower than a clean one (Mann-Whitney)
    auc_jit         the same, ranking by the JIT defect-risk estimate (jit.py)
    auc_size_baseline  the same, ranking by lines added alone (the baseline to beat)
    *_ci95          bootstrap 95% interval of an AUC (500 resamples): two versions whose intervals
                    overlap heavily are not reliably different
    recall_at_20pct_effort  share of troubled PRs found when reviewing the riskiest PRs first until
                    20% of all changed lines are read (effort-aware JIT evaluation, Kamei et al. 2013)
    clean_auto_passed  share of clean PRs the gate let through without a human (throughput)
    rule_lift       per rule: PRs it fired on, share troubled, lift over the base rate

These labels are noisy (a "fix" PR may fix something older; a clean PR may hide a latent bug), so
read the numbers as *ranking quality* (lift / AUC), not as accuracy.

A second source, `advisories`, uses GitHub security advisories: the fix commit of a published
vulnerability is applied in reverse to get the change that *introduced* the hole. Test and docs
files are dropped from the reversed diff, otherwise "tests deleted" would give the answer away.
Every such case should be at least REVIEW; the metric is recall.

Data is fetched with the GitHub CLI (`gh`), which must be installed and authenticated, and cached
under ~/.cache/diffverdict/backtest so engine iterations re-run offline in seconds.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from . import context as ctx
from .config import load_config
from .diff_parser import parse_diff
from .engine import ReviewEngine
from .stats import risk_ratio, size_band

CACHE = Path(os.environ.get("DIFFVERDICT_CACHE", Path.home() / ".cache" / "diffverdict" / "backtest"))
FIX_TITLE = re.compile(r"(?i)\b(fix(es|ed)?|bug|hotfix|regression|broken|crash(es)?|repair|patch|"
                       r"correct(s|ed)?|resolve[sd]?)\b")
REVERT_TITLE = re.compile(r'(?i)^revert\b\s*"?(.+?)"?\s*$')
REVERT_REF = re.compile(r"(?i)revert\w*.*?#(\d+)|this reverts .*?#(\d+)|reverts? (?:pr|pull request) #?(\d+)")
MAX_DIFF_BYTES = 3_000_000


# ---------------------------------------------------------------------------------------------- gh
RATE_LIMITED = re.compile(r"(?i)rate limit|secondary rate|abuse detection|HTTP 429")


def _rate_wait(max_wait: int = 3700) -> None:
    """Sleep until the API quota resets. Without this a long backtest caches rate-limit errors as if
    the PR had no diff, and the run quietly loses most of its sample."""
    import time
    try:
        p = subprocess.run(["gh", "api", "rate_limit", "--jq", "[.resources.core.reset, .resources.graphql.reset,"
                            " .resources.core.remaining, .resources.graphql.remaining] | @tsv"],
                           capture_output=True, text=True, timeout=60)
        core_reset, gql_reset, core_left, gql_left = (int(x) for x in p.stdout.split())
        reset = max(core_reset if core_left < 50 else 0, gql_reset if gql_left < 50 else 0)
        wait = reset - time.time() + 5 if reset else 60          # secondary limit: back off a minute
    except (ValueError, subprocess.TimeoutExpired):
        wait = 120
    print(f"  GitHub rate limit: waiting {int(wait)} s", file=sys.stderr)
    time.sleep(min(max(wait, 30), max_wait))


def _gh(args: list[str], timeout: int = 120, retries: int = 3) -> str:
    for attempt in range(retries + 1):
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")   # diffs of binary-ish files are not UTF-8
        if p.returncode == 0:
            return p.stdout
        if attempt < retries and RATE_LIMITED.search(p.stderr):
            _rate_wait()
            continue
        raise RuntimeError(p.stderr.strip()[:300] or f"gh {' '.join(args)} failed")
    raise RuntimeError("unreachable")


def _cache_path(key: str) -> Path:
    return CACHE / (re.sub(r"[^\w.\-]+", "_", key) + ".json")


def _cache_load(key: str) -> Any:
    path = _cache_path(key)
    return json.loads(path.read_text()) if path.exists() else None


def _cache_store(key: str, val: Any) -> None:
    path = _cache_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(val))


def _cached(key: str, fetch, refresh: bool = False) -> Any:
    path = _cache_path(key)
    if path.exists() and not refresh:
        val = json.loads(path.read_text())
        # an error cached by an older version during a rate limit is not a real answer: fetch again
        if not (isinstance(val, dict) and RATE_LIMITED.search(str(val.get("error", "")))):
            return val
    val = fetch()
    _cache_store(key, val)
    return val


def fetch_prs(repo: str, limit: int, refresh: bool = False) -> list[dict[str, Any]]:
    fields = "number,title,body,state,createdAt,mergedAt,closedAt,url,author,files,reviewDecision,latestReviews,labels"

    def go():
        return json.loads(_gh(["pr", "list", "-R", repo, "--state", "all", "--limit", str(limit), "--json", fields],
                              timeout=300))
    return _cached(f"{repo}__prs_{limit}", go, refresh)


def fetch_associations(repo: str, limit: int, refresh: bool = False) -> dict[str, str]:
    """PR number -> author_association (OWNER, MEMBER, COLLABORATOR, CONTRIBUTOR, FIRST_TIME_CONTRIBUTOR,
    FIRST_TIMER, NONE). `gh pr list` has no such field; the REST list does, 100 PRs per call."""
    def go():
        out: dict[str, str] = {}
        for page in range(1, (limit + 99) // 100 + 1):
            try:
                rows = json.loads(_gh(["api", f"repos/{repo}/pulls?state=all&per_page=100&page={page}"], timeout=120))
            except (RuntimeError, subprocess.TimeoutExpired, ValueError):
                break
            for r in rows:
                out[str(r["number"])] = r.get("author_association") or ""
            if len(rows) < 100:
                break
        return out
    return _cached(f"{repo}__assoc_{limit}", go, refresh)


def fetch_diff(repo: str, number: int, refresh: bool = False) -> str | None:
    def go():
        try:
            out = _gh(["pr", "diff", str(number), "-R", repo, "--color", "never"], timeout=180)
        except (RuntimeError, subprocess.TimeoutExpired) as e:   # e.g. diff too large for the API
            return {"error": str(e)[:200]}
        return {"diff": out[:MAX_DIFF_BYTES]}
    v = _cached(f"{repo}__diff_{number}", go, refresh)
    return v.get("diff")


def fetch_revert_commits(repo: str, refresh: bool = False, since: str | None = None) -> list[str]:
    """Messages of default-branch commits that look like reverts (direct pushes are common).
    `since` (ISO time) stops the pager at the oldest PR in the sample: without it a repository with
    90k commits costs ~900 API calls."""
    def go():
        q = f"repos/{repo}/commits?per_page=100" + (f"&since={since}" if since else "")
        try:
            out = _gh(["api", q, "--paginate", "--jq",
                       '.[] | select(.commit.message | test("(?i)^revert")) | .commit.message'], timeout=300)
        except (RuntimeError, subprocess.TimeoutExpired):
            return []
        return [m for m in out.split("\n\n") if m.strip()]
    return _cached(f"{repo}__reverts", go, refresh)


# ------------------------------------------------------------------------------------------ labels
def _ts(s: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _norm(t: str) -> str:
    return re.sub(r"\W+", " ", t.lower()).strip()


_TRIVIAL = re.compile(r"^[\s{}()\[\];,:]*$|^(end|else|try|finally|return|break|continue|pass|default|"
                      r"\}?\s*else\s*\{?|\}\s*\)?;?|fi|done|esac|begin|rescue)$", re.I)
_COMMENT_OR_IMPORT = re.compile(r"^(#|//|/\*|\*|--|<!--|import\b|from\s+\S+\s+import\b|use\s|require\b|"
                                r"#include\b|package\s)")


def _significant(text: str) -> str | None:
    """Whitespace-normalised line, or None if it is too generic to link a fix to its cause."""
    t = " ".join(text.split())
    if len(t) < 10 or _TRIVIAL.match(t) or _COMMENT_OR_IMPORT.match(t):
        return None
    return t


def _szz_lines(diff: str | None, side: str) -> set[tuple[str, str]]:
    if not diff:
        return set()
    out = set()
    for f in parse_diff(diff):
        if not ctx.is_code(f.path) or ctx.is_test(f.path) or ctx.is_docs(f.path) or ctx.is_generated(f.path):
            continue
        for ln in (f.added if side == "added" else f.removed):
            sig = _significant(ln.text)
            if sig:
                out.add((f.path, sig))
    return out


def szz_link(prs: list[dict[str, Any]], diffs: dict[int, str | None], window: int = 60) -> dict[int, list[int]]:
    """Line-level SZZ without blame: inducing PR number -> fix PRs that rewrote its lines."""
    merged = sorted((p for p in prs if p.get("mergedAt")), key=lambda p: p["mergedAt"])
    last_added: dict[tuple[str, str], tuple[dt.datetime, int]] = {}
    induced: dict[int, list[int]] = {}
    for q in merged:
        t = _ts(q["mergedAt"])
        if FIX_TITLE.search(q["title"]) and not q["title"].lower().startswith("revert"):
            hit = set()
            for key in _szz_lines(diffs.get(q["number"]), "removed"):
                src = last_added.get(key)
                if src and src[1] != q["number"] and (t - src[0]).days <= window:
                    hit.add(src[1])
            for n in sorted(hit):
                induced.setdefault(n, []).append(q["number"])
        for key in _szz_lines(diffs.get(q["number"]), "added"):
            last_added[key] = (t, q["number"])
    return induced


def label_prs(prs: list[dict[str, Any]], revert_msgs: Iterable[str] = (), fix_window: int = 14,
              diffs: dict[int, str | None] | None = None, szz_window: int = 60,
              censor: bool = False) -> None:
    """Attach `outcome`, `label`, `label_file` and `evidence` to each PR (in place).

    With `diffs` (number -> unified diff) the primary label is line-level SZZ; without them it falls
    back to the v6 file-level proxy. `censor` drops PRs merged within `fix_window` days of the newest
    PR in the sample: they have not been observed long enough to be called clean. Up to v7.5 a recent PR
    was still scored when it had already been reverted or fixed. Dropping only the clean ones left 73 of
    the 91 troubled top-200 PRs in a window with no clean PR to compare with, which inflated precision."""
    by_num = {p["number"]: p for p in prs}
    by_title = {_norm(p["title"]): p for p in prs}
    reverted: dict[int, str] = {}

    def mark_revert(text: str, source: str) -> None:
        first = text.strip().splitlines()[0] if text.strip() else ""
        m = REVERT_TITLE.match(first)
        if m and _norm(m.group(1)) in by_title:
            reverted.setdefault(by_title[_norm(m.group(1))]["number"], source)
        for g in REVERT_REF.findall(text):
            n = next((int(x) for x in g if x), None)
            if n in by_num:
                reverted.setdefault(n, source)

    for p in prs:
        if p["title"].lower().startswith("revert"):
            mark_revert(p["title"] + "\n" + (p.get("body") or ""), f"PR #{p['number']}")
    for msg in revert_msgs:
        mark_revert(msg, "commit")

    merged = sorted((p for p in prs if p.get("mergedAt")), key=lambda p: p["mergedAt"])
    for i, p in enumerate(merged):
        files = {f["path"] for f in p.get("files") or []
                 if not ctx.is_docs(f["path"]) and not ctx.is_generated(f["path"])}
        t0 = _ts(p["mergedAt"])
        for q in merged[i + 1:]:
            if (_ts(q["mergedAt"]) - t0).days > fix_window:
                break
            if FIX_TITLE.search(q["title"]) and files & {f["path"] for f in q.get("files") or []}:
                p.setdefault("_fixed_by", []).append(q["number"])

    induced = szz_link(prs, diffs, szz_window) if diffs is not None else {}
    newest = max((_ts(p.get("mergedAt") or p.get("createdAt")) for p in prs
                  if p.get("mergedAt") or p.get("createdAt")), default=None)

    for p in prs:
        reviews = p.get("latestReviews") or []
        changes_req = p.get("reviewDecision") == "CHANGES_REQUESTED" or \
            any(r.get("state") == "CHANGES_REQUESTED" for r in reviews)
        if not p.get("mergedAt"):
            p["outcome"], p["label"] = "unmerged", None
            p["evidence"] = "closed without merging" if p.get("state") == "CLOSED" else "still open"
        elif censor and newest and (newest - _ts(p["mergedAt"])).days < fix_window:
            p["outcome"], p["label"] = "too_recent", None
            p["evidence"] = f"merged < {fix_window} days before the newest PR: outcome not observable yet"
        elif p["number"] in reverted:
            p["outcome"], p["label"], p["evidence"] = "reverted", "troubled", f"reverted by {reverted[p['number']]}"
        elif p["number"] in induced:
            p["outcome"], p["label"] = "fix_induced", "troubled"
            p["evidence"] = "lines rewritten by fix PR " + ", ".join(f"#{n}" for n in induced[p["number"]][:3])
        elif p.get("_fixed_by"):
            p["outcome"] = "fixed_later"
            # file-level proxy: primary label only when no diffs are available (v6 behaviour)
            p["label"] = "troubled" if diffs is None else ("needed_review" if changes_req else "clean")
            p["evidence"] = "followed by fix PR " + ", ".join(f"#{n}" for n in p["_fixed_by"][:3]) + \
                (" (same file, no shared lines)" if diffs is not None else "")
        elif changes_req:
            p["outcome"], p["label"], p["evidence"] = "changes_requested", "needed_review", "reviewer requested changes"
        else:
            p["outcome"], p["label"], p["evidence"] = "clean", "clean", "merged; no revert or follow-up fix"
        if p.get("label") in ("troubled", "clean", "needed_review"):
            p["label_file"] = "troubled" if p["outcome"] in ("reverted", "fix_induced", "fixed_later") else \
                ("needed_review" if p["label"] == "needed_review" else "clean")
        else:
            p["label_file"] = None


# ----------------------------------------------------------------------------------------- metrics
def _auc(bad: list[float], good: list[float]) -> float | None:
    """P(score of a troubled PR < score of a clean PR), ties count half (Mann-Whitney U via ranks)."""
    if not bad or not good:
        return None
    allv = sorted([(v, 0) for v in bad] + [(v, 1) for v in good], key=lambda x: -x[0])
    # rank by descending score: a troubled PR "wins" against every clean PR with a higher score
    wins, i, seen_good = 0.0, 0, 0
    while i < len(allv):
        j = i
        while j < len(allv) and allv[j][0] == allv[i][0]:
            j += 1
        nb = sum(1 for k in range(i, j) if allv[k][1] == 0)
        ng = (j - i) - nb
        wins += nb * (seen_good + 0.5 * ng)
        seen_good += ng
        i = j
    return round(wins / (len(bad) * len(good)), 3)


def _auc_ci(bad: list[float], good: list[float], n: int = 500, seed: int = 7) -> list[float] | None:
    """Bootstrap 95% interval (stratified: troubled and clean resampled separately)."""
    import random
    if len(bad) < 5 or len(good) < 5:
        return None
    rnd = random.Random(seed)
    vals = sorted(_auc([rnd.choice(bad) for _ in bad], [rnd.choice(good) for _ in good]) for _ in range(n))
    return [vals[int(0.025 * n)], vals[int(0.975 * n) - 1]]


STRICT = {"pass": 0, "review": 1, "fail": 2}


def _effort_recall(rows: list[dict[str, Any]], risk_key, label_key: str, budget: float = 0.2) -> float | None:
    """Recall of troubled PRs when reading the riskiest PRs first until `budget` of changed lines is spent."""
    troubled = sum(r[label_key] == "troubled" for r in rows)
    total = sum(max(1, (r.get("additions") or 0) + (r.get("deletions") or 0)) for r in rows)
    if not troubled or not total:
        return None
    spent = found = 0
    for r in sorted(rows, key=risk_key, reverse=True):
        cost = max(1, (r.get("additions") or 0) + (r.get("deletions") or 0))
        if spent + cost > budget * total:
            continue          # too big for the remaining budget: a reviewer would skip to the next
        spent += cost
        found += r[label_key] == "troubled"
    return round(found / troubled, 3)


def rule_lift(rows: list[dict[str, Any]], label_key: str = "label", min_hits: int = 5) -> dict[str, dict[str, Any]]:
    """Per rule: how often PRs it fired on turned out troubled, relative to the base rate. A rule with
    lift <= 1 on real history adds noise, not signal (the v6.1 SQLi finding came from this view)."""
    scored = [r for r in rows if r.get(label_key) in {"troubled", "clean", "needed_review"}]
    if not scored:
        return {}
    base = sum(r[label_key] == "troubled" for r in scored) / len(scored)
    out = {}
    hits: dict[str, list[dict[str, Any]]] = {}
    for r in scored:
        for rule in r.get("rules", []):
            hits.setdefault(rule, []).append(r)
    for rule, rr in sorted(hits.items(), key=lambda kv: -len(kv[1])):
        if len(rr) < min_hits:
            continue
        t = sum(r[label_key] == "troubled" for r in rr) / len(rr)
        out[rule] = {"prs": len(rr), "troubled": round(t, 3), "lift": round(t / base, 2) if base else None,
                     "rr_size_adjusted": risk_ratio(scored, lambda r: rule in r.get("rules", []),
                                                    lambda r: r[label_key] == "troubled", size_band)}
    return out


def metrics(rows: list[dict[str, Any]], label_key: str = "label", ci: bool = False) -> dict[str, Any]:
    scored = [r for r in rows if r.get(label_key) in {"troubled", "clean", "needed_review"}]
    n = len(scored)
    flagged = [r for r in scored if r["decision"] != "pass"]
    troubled = [r for r in scored if r[label_key] == "troubled"]
    clean = [r for r in scored if r[label_key] == "clean"]
    tp = [r for r in troubled if r["decision"] != "pass"]
    base = len(troubled) / n if n else 0.0
    prec = len(tp) / len(flagged) if flagged else None
    jb = [-r["jit_risk"] for r in troubled if r.get("jit_risk") is not None]
    jg = [-r["jit_risk"] for r in clean if r.get("jit_risk") is not None]
    sb = [-(r.get("additions") or 0) for r in troubled]
    sg = [-(r.get("additions") or 0) for r in clean]
    # the gate's own ranking: decision first, then defect risk inside each decision
    gj = lambda r: -(STRICT[r["decision"]] + (r.get("jit_risk") or 0) * 0.999)   # noqa: E731
    is_flagged = lambda r: r["decision"] != "pass"          # noqa: E731
    is_troubled = lambda r: r[label_key] == "troubled"      # noqa: E731
    out: dict[str, Any] = {
        "scored_prs": n,
        "troubled_prs": len(troubled),
        "base_rate": round(base, 3),
        "flag_rate": round(len(flagged) / n, 3) if n else None,
        "precision": round(prec, 3) if prec is not None else None,
        "recall": round(len(tp) / len(troubled), 3) if troubled else None,
        "lift": round(prec / base, 2) if prec is not None and base else None,
        "risk_ratio": risk_ratio(scored, is_flagged, is_troubled),
        "risk_ratio_size_adjusted": risk_ratio(scored, is_flagged, is_troubled, size_band),
        "auc": _auc([r["score"] for r in troubled], [r["score"] for r in clean]),
        "fail_rate": round(sum(r["decision"] == "fail" for r in scored) / n, 3) if n else None,
        "auc_jit": _auc(jb, jg),
        "auc_gate_then_jit": _auc([gj(r) for r in troubled], [gj(r) for r in clean]),
        # LApredict-style baseline (Zeng et al. 2021): rank PRs by lines added alone. If the engine
        # can't beat this, its score adds no ranking signal beyond size.
        "auc_size_baseline": _auc(sb, sg),
        "recall_at_20pct_effort": {
            "jit": _effort_recall(scored, lambda r: r.get("jit_risk") or 0, label_key),
            "gate": _effort_recall(scored, lambda r: (STRICT[r["decision"]], -r["score"]), label_key),
            # effort-aware baseline (Yang et al. 2016): smallest changes first
            "smallest_first": _effort_recall(scored, lambda r: -((r.get("additions") or 0) + (r.get("deletions") or 0)),
                                             label_key),
        } if troubled else None,
        "clean_auto_passed": round(sum(r["decision"] == "pass" for r in clean) / max(1, len(clean)), 3) if n else None,
    }
    if ci:
        out["auc_ci95"] = _auc_ci([r["score"] for r in troubled], [r["score"] for r in clean])
        out["auc_jit_ci95"] = _auc_ci(jb, jg)
        out["auc_size_baseline_ci95"] = _auc_ci(sb, sg)
    fails = [r for r in rows if r["decision"] == "fail"]
    if fails:   # maintainers never merging a PR we failed is (weak) evidence the block was right
        out["fails_on_unmerged_prs"] = f"{sum(r['outcome'] == 'unmerged' for r in fails)}/{len(fails)}"
    nr = [r for r in scored if r[label_key] == "needed_review"]
    if nr:
        out["changes_requested_flagged"] = f"{sum(r['decision'] != 'pass' for r in nr)}/{len(nr)}"
    return out


# ---------------------------------------------------------------------------------------- running
BOT = re.compile(r"(?i)(\[bot\]$|^app/|bot$|^dependabot|^renovate)")


def _review_row(engine: ReviewEngine, repo: str, pr: dict[str, Any], diff: str) -> dict[str, Any]:
    login = (pr.get("author") or {}).get("login", "") if isinstance(pr.get("author"), dict) else str(pr.get("author") or "")
    assoc = "BOT" if BOT.search(login or "") or (pr.get("author") or {}).get("is_bot") else pr.get("authorAssociation", "")
    rep = engine.review_diff(diff, title=pr.get("title", ""), description=pr.get("body") or "", author=login,
                             extras={"author_association": assoc} if assoc else {})
    top = sorted(rep.findings, key=lambda f: -f.severity.rank)[:5]
    return {
        "repo": repo, "number": pr["number"], "title": pr.get("title", ""), "url": pr.get("url", ""),
        "merged_at": pr.get("mergedAt"), "author_association": assoc,
        "decision": rep.decision.value, "score": round(rep.score, 1), "risk": rep.risk_level,
        "jit_risk": rep.stats.get("jit_risk"), "jit_features": rep.stats.get("jit_features"),
        "label": pr.get("label"), "label_file": pr.get("label_file"),
        "outcome": pr.get("outcome", ""), "evidence": pr.get("evidence", ""),
        "additions": rep.stats["additions"], "deletions": rep.stats["deletions"],
        "top_findings": [f"{f.severity.value}:{f.rule}" + (f" ({f.file})" if f.file else "") for f in top],
        "rules": sorted({f.rule for f in rep.findings if f.severity.rank >= 2}),
        # per pillar, for comparing with what reviewers said on the PR (conversation.py)
        "pillar_findings": _by_pillar(rep.findings, 1),
        "pillar_findings_medium": _by_pillar(rep.findings, 2),
        "finding_files": sorted({f.file for f in rep.findings if f.file and f.severity.rank >= 1}),
    }


def _by_pillar(findings, min_rank: int) -> dict[str, list[str]]:
    out: dict[str, set[str]] = {}
    for f in findings:
        if f.severity.rank >= min_rank:
            out.setdefault(f.pillar, set()).add(f.rule)
    return {k: sorted(v) for k, v in sorted(out.items())}


def backtest_repos(repos: list[str], engine: ReviewEngine, limit: int = 200, fix_window: int = 14,
                   refresh: bool = False, log=print, workers: int = 8, szz_window: int = 60,
                   censor: bool = True, conversation: bool = False, discussed: int = 0,
                   discussed_since: str | None = None) -> list[dict[str, Any]]:
    """`discussed` adds up to that many merged PRs per repository where reviewers pushed back
    (conversation.fetch_discussed). They get no outcome label and carry `sample: "discussed"`."""
    rows: list[dict[str, Any]] = []
    since = discussed_since or (dt.date.today() - dt.timedelta(days=730)).isoformat()
    for repo in repos:
        try:
            prs = fetch_prs(repo, limit, refresh)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            log(f"  {repo}: skipped ({e})")
            continue
        extra: list[dict[str, Any]] = []
        if discussed and conversation:
            from .conversation import fetch_discussed
            known = {p["number"] for p in prs}
            extra = [p for p in fetch_discussed(repo, discussed, _gh, _cache_load, _cache_store, since, refresh)
                     if p["number"] not in known]
        todo = [pr for pr in prs if pr.get("mergedAt") or pr.get("state") != "OPEN"]
        with ThreadPoolExecutor(max_workers=workers) as pool:     # network-bound: fetch in parallel
            diffs = list(pool.map(lambda pr: fetch_diff(repo, pr["number"], refresh), todo + extra))
        by_num = {pr["number"]: d for pr, d in zip(todo + extra, diffs)}
        assoc = fetch_associations(repo, limit, refresh)
        for pr in prs:
            pr["authorAssociation"] = assoc.get(str(pr["number"]), "")
        first = min((p["createdAt"] for p in prs if p.get("createdAt")), default=None)
        label_prs(prs, fetch_revert_commits(repo, refresh, first), fix_window,
                  diffs={k: v for k, v in by_num.items() if k not in {p["number"] for p in extra}},
                  szz_window=szz_window, censor=censor)
        for pr in extra:      # outside the recent window: no fix PRs to link, so no outcome can be observed
            pr.update(outcome="discussed_sample", label=None, label_file=None, sample="discussed",
                      evidence="sampled for review friction; no outcome label")
        convs = {}
        if conversation:
            from .conversation import fetch_conversations, summarize
            convs = fetch_conversations(repo, [pr["number"] for pr in todo + extra if by_num.get(pr["number"])],
                                        _gh, _cache_load, _cache_store, refresh)
        done = 0
        for pr in todo + extra:
            diff = by_num.get(pr["number"])
            if not diff or not parse_diff(diff):
                continue
            row = _review_row(engine, repo, pr, diff)
            if pr["number"] in convs:
                row["conversation"] = summarize(convs[pr["number"]])
            if pr.get("sample"):
                row["sample"] = pr["sample"]
            rows.append(row)
            done += 1
        log(f"  {repo}: {done} PRs reviewed" + (f" ({len(extra)} discussed)" if extra else ""))
    return rows


# --------------------------------------------------------------------------- advisory (reverse fix)
def _reverse_diff(diff: str) -> str:
    """Swap the direction of a unified diff (what the code looked like before the fix)."""
    out = []
    for line in diff.splitlines():
        if line.startswith("--- "):
            out.append("+++ " + line[4:].replace("a/", "b/", 1))
        elif line.startswith("+++ "):
            out.append("--- " + line[4:].replace("b/", "a/", 1))
        elif line.startswith("@@"):
            m = re.match(r"@@ -(\d+(?:,\d+)?) \+(\d+(?:,\d+)?) @@(.*)", line)
            out.append(f"@@ -{m.group(2)} +{m.group(1)} @@{m.group(3)}" if m else line)
        elif line.startswith("+") and not line.startswith("+++"):
            out.append("-" + line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            out.append("+" + line[1:])
        elif line.startswith("new file mode"):
            out.append(line.replace("new file", "deleted file"))
        elif line.startswith("deleted file mode"):
            out.append(line.replace("deleted file", "new file"))
        else:
            out.append(line)
    # header lines come as ---/+++ pairs; after swapping they are +++/---: put them back in order
    fixed: list[str] = []
    for line in out:
        if line.startswith("--- ") and fixed and fixed[-1].startswith("+++ "):
            fixed.insert(len(fixed) - 1, line)
        else:
            fixed.append(line)
    return "\n".join(fixed) + "\n"


def _strip_files(diff: str, keep) -> str:
    chunks = re.split(r"(?m)^(?=diff --git )", diff)
    kept = []
    for c in chunks:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", c)
        if not m or keep(m.group(2)):
            kept.append(c)
    return "".join(kept)


COMMIT_URL = re.compile(r"https://github\.com/([\w.\-]+/[\w.\-]+)/commit/([0-9a-f]{7,40})")


def fetch_advisories(ecosystems: list[str], per_eco: int, refresh: bool = False,
                     published: str | None = None) -> list[dict[str, Any]]:
    """Reviewed GitHub advisories with a fix-commit reference. `published` is a date range such as
    2025-07-01..2025-12-31 (use a different range to build a holdout set)."""
    def go(eco):
        q = f"/advisories?type=reviewed&ecosystem={eco}&per_page={min(per_eco * 3, 100)}&sort=published&direction=desc"
        if published:
            q += f"&published={published}"
        return json.loads(_gh(["api", q], timeout=120))
    cases = []
    for eco in ecosystems:
        try:
            advs = _cached(f"advisories_{eco}_{per_eco}" + (f"_{published}" if published else ""),
                           lambda: go(eco), refresh)
        except (RuntimeError, subprocess.TimeoutExpired):
            continue
        n = 0
        for a in advs:
            if a.get("withdrawn_at"):
                continue
            commit = next((COMMIT_URL.search(r) for r in a.get("references") or [] if COMMIT_URL.search(r)), None)
            if not commit:
                continue
            cases.append({"ghsa": a["ghsa_id"], "summary": a.get("summary", ""), "severity": a.get("severity"),
                          "cwes": [c.get("cwe_id") for c in a.get("cwes") or []], "ecosystem": eco,
                          "repo": commit.group(1), "sha": commit.group(2), "url": a.get("html_url", "")})
            n += 1
            if n >= per_eco:
                break
    return cases


def backtest_advisories(cases: list[dict[str, Any]], engine: ReviewEngine, refresh: bool = False,
                        log=print) -> list[dict[str, Any]]:
    def fetch(c):
        def go():
            try:
                return {"diff": _gh(["api", f"repos/{c['repo']}/commits/{c['sha']}", "-H",
                                     "Accept: application/vnd.github.diff"], timeout=120)[:MAX_DIFF_BYTES]}
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                return {"error": str(e)[:200]}
        return _cached(f"adv__{c['repo']}__{c['sha']}", go, refresh).get("diff")

    with ThreadPoolExecutor(max_workers=8) as pool:
        fixes = list(pool.map(fetch, cases))
    rows = []
    for c, fix in zip(cases, fixes):
        if not fix:
            continue
        vuln = _strip_files(_reverse_diff(fix), lambda p: ctx.is_code(p) and not ctx.is_test(p)
                            and not ctx.is_docs(p) and not ctx.is_generated(p))
        if not parse_diff(vuln):
            continue
        # a neutral title: the advisory text would leak the answer into the documentation pillar
        rep = engine.review_diff(vuln, title="Update " + os.path.basename(parse_diff(vuln)[0].path),
                                 description="Refactor and small improvements to this module.")
        top = sorted(rep.findings, key=lambda f: -f.severity.rank)[:5]
        rows.append({
            "repo": c["repo"], "number": 0, "title": f"{c['ghsa']}: {c['summary']}"[:140], "url": c["url"],
            "decision": rep.decision.value, "score": round(rep.score, 1), "risk": rep.risk_level,
            "label": "vulnerable", "outcome": f"{c['severity']} {','.join(x for x in c['cwes'] if x)}".strip(),
            "evidence": f"reverse of fix {c['sha'][:10]}", "ecosystem": c["ecosystem"],
            "cwes": c["cwes"], "severity": c["severity"],
            "additions": rep.stats["additions"], "deletions": rep.stats["deletions"],
            "top_findings": [f"{f.severity.value}:{f.rule}" + (f" ({f.file})" if f.file else "") for f in top],
            "rules": sorted({f.rule for f in rep.findings if f.severity.rank >= 2}),
            "security_findings": sorted({f.rule for f in rep.findings if f.pillar == "security"}),
        })
    log(f"  advisories: {len(rows)} vulnerability-introducing diffs reviewed")
    return rows


def advisory_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {}
    sec = sum(1 for r in rows if r["security_findings"])
    return {
        "flag_rate (review or fail)": round(sum(r["decision"] != "pass" for r in rows) / n, 3),
        "block_rate (fail)": round(sum(r["decision"] == "fail" for r in rows) / n, 3),
        "security_rule_rate": round(sec / n, 3),
        "missed (auto-passed)": sum(r["decision"] == "pass" for r in rows),
    }


# ------------------------------------------------------------------------------------------ output
def build_report(name: str, description: str, rows: list[dict[str, Any]], kind: str = "repos") -> dict[str, Any]:
    all_rows = rows
    discussed = [r for r in rows if r.get("sample") == "discussed"]
    rows = [r for r in rows if r.get("sample") != "discussed"]   # every rate below is on the unbiased sample
    dec = {d: sum(r["decision"] == d for r in rows) for d in ("pass", "review", "fail")}
    m = advisory_metrics(rows) if kind == "advisories" else metrics(rows, ci=True)
    if kind == "repos":
        outcomes: dict[str, int] = {}
        for r in rows:
            outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
        m["outcomes"] = ", ".join(f"{k}={v}" for k, v in sorted(outcomes.items()))
        per_repo = {}
        for repo in sorted({r["repo"] for r in rows}):
            rr = [r for r in rows if r["repo"] == repo]
            per_repo[repo] = {"prs": len(rr), **{d: sum(r["decision"] == d for r in rr) for d in dec},
                              **{k: v for k, v in metrics(rr).items()
                                 if k in ("scored_prs", "troubled_prs", "lift", "auc", "auc_jit")}}
    rule_hits: dict[str, int] = {}
    for r in rows:
        for rule in r.get("rules", []):
            rule_hits[rule] = rule_hits.get(rule, 0) + 1
    rep = {
        "name": name, "description": description, "kind": kind,
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "engine_version": __version__,
        "summary": {"prs": len(rows), "decisions": dec, "metrics": m},
        "rule_hits": dict(sorted(rule_hits.items(), key=lambda kv: -kv[1])[:25]),
        "prs": all_rows,
    }
    if kind == "repos":
        rep["per_repo"] = per_repo
        rep["rule_lift"] = rule_lift(rows)
        if any(r.get("conversation") for r in all_rows):
            from .conversation import conversation_metrics, review_knowledge
            rep["conversation"] = conversation_metrics(rows)
            if discussed:
                rep["summary"]["discussed_prs"] = len(discussed)
                rep["summary"]["discussed_decisions"] = {d: sum(r["decision"] == d for r in discussed)
                                                         for d in ("pass", "review", "fail")}
                rep["conversation_discussed"] = conversation_metrics(discussed)
            rep["review_knowledge"] = review_knowledge(all_rows)
        if any(r.get("label_file") for r in rows):     # v6-comparable file-level proxy labels
            rep["summary"]["metrics_file_proxy"] = {k: v for k, v in metrics(rows, "label_file").items()
                                                    if k in ("scored_prs", "troubled_prs", "base_rate", "precision",
                                                             "recall", "lift", "auc", "auc_jit",
                                                             "auc_size_baseline")}
    return rep


def print_report(rep: dict[str, Any]) -> None:
    s = rep["summary"]
    print(f"\n{rep['name']}  (engine v{rep['engine_version']}, {s['prs']} PRs)")
    print("decisions: " + "  ".join(f"{k}={v}" for k, v in s["decisions"].items()))
    for k, v in s["metrics"].items():
        print(f"  {k:<28} {v}")
    if s.get("metrics_file_proxy"):
        print("  file-level proxy labels (v6): " + "  ".join(f"{k}={v}" for k, v in s["metrics_file_proxy"].items()))
    if rep.get("per_repo"):
        print("\nper repository:")
        for repo, m in rep["per_repo"].items():
            print(f"  {repo:<44} " + "  ".join(f"{k}={v}" for k, v in m.items()))
    conv = rep.get("conversation")
    if conv:
        print("\nreviewer conversation (what humans raised on the PR):")
        for k, v in conv.items():
            if k == "concerns":
                for cat, m in v.items():
                    print(f"  concern {cat:<15} " + "  ".join(f"{a}={b}" for a, b in m.items() if a != "pillars"))
            else:
                print(f"  {k:<28} {v}")
    if rep.get("conversation_discussed"):
        cd = rep["conversation_discussed"]
        print(f"\ndiscussed sample ({cd['prs']} PRs where reviewers pushed back), concern recall:")
        for cat, m in cd.get("concerns", {}).items():
            print(f"  concern {cat:<15} raised={m['prs_raised']}  recall={m['recall']}  "
                  f"on-topic={m['on_topic_recall']}  size-adjusted RR={m['rr_size_adjusted']}")
    for cat, k in (rep.get("review_knowledge") or {}).items():
        print(f"  asked for {cat:<15} {k['prs_raised']} PRs, pillar silent on {k['pillar_silent']}: "
              + ", ".join(f"{ph!r}×{n}" for ph, n in list(k["top_phrases"].items())[:4]))
    print("\nmost frequent medium+ rules: " + ", ".join(f"{k}×{v}" for k, v in list(rep["rule_hits"].items())[:12]))
    if rep.get("rule_lift"):
        print("rule lift (PRs, share troubled, lift, size-adjusted RR): " + ", ".join(
            f"{k} {v['prs']}/{v['troubled']:.0%}/{v['lift']}/{v['rr_size_adjusted']}" for k, v in list(rep["rule_lift"].items())[:12]))


def default_out_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "benchmark" / "backtest"


def run(a) -> int:
    if a.compare_config and not (a.clone or a.path):
        print("--compare-config needs --path or --clone.", file=sys.stderr)
        return 2
    if a.clone or a.path:
        from .backtest_git import run as run_git_backtest
        return run_git_backtest(a)
    engine = ReviewEngine(load_config(a.config))
    log = (lambda *x: print(*x, file=sys.stderr))
    if a.sample_github:
        from . import backtest_sample as bs
        strata = [s.strip() for s in a.strata.split(",") if s.strip()]
        unknown = [s for s in strata if s not in bs.STRATA]
        if unknown:
            print(f"unknown stratum {unknown[0]!r}; choose from {', '.join(bs.STRATA)}")
            return 2
        prs = bs.sample(a.sample_github, a.per_window, _gh, _cache_load, _cache_store, a.seed, strata,
                        a.refresh, log)
        rows = bs.backtest_sample(prs, engine, fetch_diff, _review_row, parse_diff, a.refresh, a.workers, log)
        rep = bs.build_sample_report(a.name or "Merged pull requests sampled from all of public GitHub", rows,
                                     {"windows": a.sample_github, "per_window": a.per_window, "seed": a.seed,
                                      "strata": {s: bs.STRATA[s][1] for s in strata}}, __version__)
        if a.format == "json":
            print(json.dumps(rep, indent=2))
        else:
            bs.print_sample_report(rep)
        if a.save:
            Path(a.save).parent.mkdir(parents=True, exist_ok=True)
            Path(a.save).write_text(json.dumps(rep, indent=2))
            log(f"saved → {a.save}")
        return 0
    if a.advisories:
        ecos = [e.strip() for e in a.advisories.split(",") if e.strip()]
        rows = backtest_advisories(fetch_advisories(ecos, a.limit, a.refresh, a.published), engine, a.refresh, log)
        rep = build_report(a.name or "GitHub security advisories (reverse-applied fixes)",
                           "Each case is the reverse of a published vulnerability fix: the change that introduced "
                           "the hole, with test and docs files removed. Every case should be flagged.",
                           rows, kind="advisories")
    else:
        repos = list(a.repo or [])
        if a.owner:
            out = _gh(["repo", "list", a.owner, "--limit", "200", "--json", "nameWithOwner,isFork",
                       "--jq", ".[] | select(.isFork|not) | .nameWithOwner"])
            repos += [r for r in out.split() if r]
        if not repos and not a.repos_file:
            print("Give --repo owner/name (repeatable), --owner <user/org> or --advisories <ecosystems>.")
            return 2
        if a.repos_file:
            repos += [ln.strip() for ln in Path(a.repos_file).read_text().splitlines()
                      if ln.strip() and not ln.lstrip().startswith("#")]
        if a.discussed and not a.conversation:
            print("--discussed needs --conversation.")
            return 2
        rows = backtest_repos(repos, engine, a.limit, a.fix_window, a.refresh, log, szz_window=a.szz_window,
                              censor=not a.no_censor, conversation=a.conversation, workers=a.workers,
                              discussed=a.discussed, discussed_since=a.discussed_since)
        rep = build_report(a.name or f"Backtest: {', '.join(repos[:3])}{'…' if len(repos) > 3 else ''}",
                           f"Historical PRs replayed through the gate; outcome labels from reverts and follow-up "
                           f"fix PRs that rewrite this PR's lines within {a.szz_window} days (line-level SZZ); "
                           f"PRs merged in the last {a.fix_window} days are censored.", rows)
    if a.format == "json":
        print(json.dumps(rep, indent=2))
    else:
        print_report(rep)
    if a.save:
        Path(a.save).parent.mkdir(parents=True, exist_ok=True)
        Path(a.save).write_text(json.dumps(rep, indent=2))
        log(f"saved → {a.save}")
    return 0


def add_parser(sub) -> None:
    b = sub.add_parser("backtest", help="replay historical GitHub PRs (or advisories) and score the gate")
    b.add_argument("--repo", action="append", help="owner/name; repeatable")
    b.add_argument("--owner", help="every non-fork repository of this user/org")
    b.add_argument("--repos-file", help="file with one owner/name per line (# comments allowed)")
    b.add_argument("--conversation", action="store_true",
                   help="also fetch each PR's reviews and comments and compare the gate with what reviewers raised")
    b.add_argument("--discussed", type=int, default=0, metavar="N",
                   help="with --conversation: also replay up to N merged PRs per repository where reviewers "
                        "requested changes or discussed at length (reported apart, never outcome-labelled)")
    b.add_argument("--discussed-since", metavar="YYYY-MM-DD", help="oldest merge date for --discussed (default: 2 years)")
    b.add_argument("--sample-github", type=int, default=0, metavar="WINDOWS",
                   help="sample merged PRs from all of public GitHub in this many random time windows "
                        "(with their review conversations; see backtest_sample.py)")
    b.add_argument("--per-window", type=int, default=5, help="--sample-github: PRs per window and stratum")
    b.add_argument("--strata", default="merged,changes_requested", help="--sample-github: comma-separated strata")
    b.add_argument("--seed", type=int, default=7, help="--sample-github: seed for the window list")
    b.add_argument("--workers", type=int, default=8, help="parallel diff downloads")
    b.add_argument("--clone", action="append", metavar="OWNER/NAME",
                   help="git-history mode: shallow-clone the repository and replay its mainline commits with "
                        "B-SZZ labels and history features (no API rate limit); repeatable")
    b.add_argument("--path", action="append", metavar="DIR",
                   help="git-history mode on a local repository, on any host and offline; repeatable. "
                        "With one --path its own diffverdict.toml is used")
    b.add_argument("--compare-config", metavar="FILE",
                   help="git mode: replay the same commits with this configuration too, and list every changed verdict")
    b.add_argument("--stats", action="store_true", help="with --path: print the statistics too, not only the answer")
    b.add_argument("--months", type=int, default=18, help="git mode: months of history to read")
    b.add_argument("--warmup-days", type=int, default=180, help="git mode: history-only period before scoring")
    b.add_argument("--follow-up-days", "--censor-days", dest="follow_up_days", type=int, default=60,
                   help="git mode: a fix or revert counts within this many days; younger commits are not scored")
    b.add_argument("--max-commits", type=int, default=1500, help="git mode: newest scored commits per repository")
    b.add_argument("--advisories", metavar="ECOSYSTEMS",
                   help="comma-separated advisory ecosystems, e.g. pip,npm,go,maven,composer,rubygems")
    b.add_argument("--published", metavar="RANGE", help="advisory publication date range, e.g. 2025-07-01..2025-12-31")
    b.add_argument("--limit", type=int, default=200, help="PRs per repo (or advisories per ecosystem)")
    b.add_argument("--fix-window", type=int, default=14,
                   help="days after merge for the file-level proxy; also the right-censoring window")
    b.add_argument("--szz-window", type=int, default=60, help="days after merge for line-level SZZ links")
    b.add_argument("--no-censor", action="store_true", help="score PRs merged within --fix-window of the newest PR")
    b.add_argument("--name", help="report name")
    b.add_argument("--save", help="write the report JSON here (the web UI reads benchmark/backtest/*.json)")
    b.add_argument("--format", choices=["text", "json"], default="text")
    b.add_argument("--refresh", action="store_true", help="ignore the local cache")
    b.add_argument("--config")
    b.set_defaults(func=run)
