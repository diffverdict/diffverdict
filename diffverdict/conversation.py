"""What reviewers actually said: PR conversation labels for the backtest.

Outcome labels (reverts, SZZ) say whether a merged change later hurt. They say nothing about the
review itself, and most PRs are never reverted. The conversation on a PR is a second, much denser
source of truth: when a maintainer writes "please add a test for this" or "this breaks backwards
compatibility", that is a labelled example of what a gate should have raised before a human had to.

This module fetches each PR's reviews, inline review threads and discussion comments (one GraphQL
call per ten PRs, cached), keeps the comments written by humans other than the author, and sorts
them into concern categories with keyword patterns. Each category maps to the DiffVerdict pillars
that ought to have spoken up, so the backtest can report, per category:

    recall   share of PRs where humans raised the concern and the gate had a finding in that pillar
    on_topic_recall   the same, counting only rules whose message is about that concern (ON_TOPIC); a pillar
             that fired for another reason did not raise it
    lift     how much more often humans raised it on PRs the pillar flagged than on all PRs
    risk_ratio, rr_size_adjusted   the same against PRs the pillar did *not* flag, overall and within bands of
             equal PR size: big PRs draw more findings and more comments, whatever the pillar knows

It also measures the gate against review *friction* (changes requested, or at least one substantive
human comment) and counts which AI code reviewers already comment on these repositories.

The patterns are deliberately conservative. They miss concerns phrased indirectly and sometimes
catch a passing mention, so read the numbers as agreement with reviewers, not as accuracy.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

from .stats import risk_ratio, size_band

# category -> (pattern, pillars that should have raised it). The patterns look for a request or an
# objection ("please add a test", "this is a breaking change"), not a mention: reviews often say
# "a regression test was added" or "no security concerns", and those are approvals.
CONCERNS: dict[str, tuple[re.Pattern[str], tuple[str, ...]]] = {
    "tests": (re.compile(
        r"(?i)\b((please\s+|can\s+you\s+|could\s+you\s+|should\s+|would\s+)(also\s+)?add(ing)?|needs?|missing|"
        r"lacks?|lacking|without|there\s+are\s+no|no)\s+(a\s+|an\s+|some\s+|any\s+|more\s+|new\s+)?"
        r"(unit\s+|regression\s+|integration\s+|e2e\s+|end-to-end\s+)?(tests?|test\s+cases?|test\s+coverage)\b|"
        r"\buntested\b|\bnot\s+(covered|tested)\b|\badd(ing)?\s+(a\s+|some\s+)?(unit\s+|regression\s+)?tests?\s+for\b|"
        r"\bcan\s+you\s+(also\s+)?test\b|\btests?\s+(are|is)\s+missing\b"), ("testing",)),
    "security": (re.compile(
        r"(?i)\b(security\s+(issue|concern|risk|hole|problem|vulnerability)|vulnerab\w*|insecure\w*|"
        r"(sql|command|shell|code|html|header|template|prompt)\s+injection|injectable|xss|csrf|ssrf|"
        r"unsanitized|not\s+sanitized|sanitiz(e|ing)\s+(the\s+)?(input|this|it)|"
        r"(leak|leaks|leaking|expose|exposes|exposing|log|logs|logging)\s+(the\s+|a\s+|an\s+)?"
        r"(secret|token|api\s+key|password|credential)s?|hard-?coded\s+(secret|token|key|password|credential)s?|"
        r"privilege\s+escalation|untrusted\s+(input|data|user)|path\s+traversal|remote\s+code\s+execution|"
        r"cve-\d+|auth(entication|orization)?\s+(check|bypass))\b"), ("security",)),
    "docs": (re.compile(
        r"(?i)\b((please\s+|can\s+you\s+|could\s+you\s+|should\s+|would\s+)?(also\s+)?(add|update|mention\s+(this|it)\s+in)"
        r"\s+(a\s+|an\s+|the\s+)?(docs?|documentation|docstrings?|changelog(\s+entry)?|release\s+notes?|readme|"
        r"jsdoc|javadoc|upgrade\s+guide)|(missing|needs?|no)\s+(a\s+|an\s+)?(docs?|documentation|docstrings?|"
        r"changelog(\s+entry)?|release\s+notes?)|document\s+(this|it|that|the\s+new)|undocumented)\b"),
        ("documentation",)),
    "compatibility": (re.compile(
        r"(?i)\b(breaking\s+change|breaks?\s+(backwards?\s+)?compat\w*|backwards?[-\s]incompatible|"
        r"bc\s+break|(is|be|this\s+is)\s+a\s+breaking|deprecat(e|ion)\s+(it|this|first)|needs?\s+a\s+migration|"
        r"semver\s+major|breaks?\s+(existing|the\s+public|downstream|users))\b"), ("risk", "documentation")),
    "correctness": (re.compile(
        r"(?i)\b(incorrect(ly)?|race\s+condition|deadlock|null\s+pointer|nil\s+pointer|nil\s+deref\w*|"
        r"(will|would|could|can)\s+(panic|crash|throw|overflow|break)|off[-\s]by[-\s]one|memory\s+leak|"
        r"undefined\s+behaviou?r|this\s+is\s+wrong|is\s+not\s+correct|isn't\s+correct|edge\s+case\s+(where|when|here))\b"),
        ("quality", "risk", "security", "testing")),
    "error_handling": (re.compile(
        r"(?i)(error\s+handling|handle\s+(the\s+|this\s+|that\s+)?(error|exception|failure)|swallow(s|ed|ing)?\s+"
        r"(the\s+)?(error|exception)|silently\s+(fail|ignor)\w*|unchecked\s+error|ignor(e|es|ing)\s+the\s+error|"
        r"catch[-\s]all|bare\s+except|unhandled\s+(error|exception|rejection))"), ("quality",)),
    "performance": (re.compile(
        r"(?i)\b(performance\s+(issue|concern|regression|hit|impact|problem)|(too|very|quite)\s+slow|slower|"
        r"o\(n\^?2\)|o\(n\s*\*\s*m\)|quadratic|hot\s+path|n\+1\s+quer\w*|unnecessary\s+(allocation|copy|copies)|"
        r"allocat\w*\s+(on\s+)?every)\b"), ("quality", "risk")),
    "style": (re.compile(
        r"(?i)(^|\b)(nit|nitpick|typo|naming|rename\s+(this|it|to)|formatting|code\s+style|indentation|"
        r"unused\s+(import|variable|function|code)|dead\s+code|leftover|debug(ging)?\s+(print|log|statement)s?|"
        r"commented[-\s]out\s+code)\b"), ("quality", "ai_hygiene")),
}
# "no security concerns", "not a breaking change", "no performance impact": an approval, not a concern
_NEGATABLE = {"security", "compatibility", "correctness", "performance", "error_handling"}
_NEGATION = re.compile(r"(?i)\b(no|not|non|nor|without|zero|never|n't|any)\s+(\w+\s+){0,2}$|\bn't\s+(\w+\s+){0,2}$")


# AI code reviewers that post on pull requests, by GitHub login (bots come without the [bot] suffix)
AI_REVIEWERS = {
    "coderabbitai": "CodeRabbit", "copilot-pull-request-reviewer": "GitHub Copilot",
    "copilot": "GitHub Copilot", "gemini-code-assist": "Gemini Code Assist", "cursor": "Cursor Bugbot",
    "greptile-apps": "Greptile", "sourcery-ai": "Sourcery", "qodo-merge-pro": "Qodo",
    "qodo-code-review": "Qodo", "codiumai-pr-agent-pro": "Qodo", "ellipsis-dev": "Ellipsis",
    "graphite-app": "Graphite", "korbit-ai": "Korbit", "bito-code-review": "Bito", "codeant-ai": "CodeAnt",
    "claude": "Claude", "chatgpt-codex-connector": "OpenAI Codex", "devin-ai-integration": "Devin",
    "baz-reviewer": "Baz", "mergify": None, "codecov": None,
}
_BOTLIKE = re.compile(r"(?i)(\[bot\]$|bot$|^github-actions|^dependabot|^renovate|-ci$|^ci-|automation)")
_NOISE = re.compile(r"(?is)```.*?```|<!--.*?-->|<details>.*?</details>|https?://\S+|^>.*?$", re.M)
_CHATTER = re.compile(r"(?i)^\W*(lgtm|looks good( to me)?|thanks?( you)?|thank you|ship it|approved?|"
                      r"nice|great( work| job)?|\+1|merged|done|fixed|updated|rebased)\W*$")


def _clean(body: str | None) -> str:
    return " ".join(_NOISE.sub(" ", body or "").split())


def substantive(text: str) -> bool:
    """A comment worth counting: not a one-word approval, not empty after quotes and code are removed."""
    return len(text) >= 25 and not _CHATTER.match(text)


def classify_spans(text: str) -> dict[str, str]:
    """category -> the phrase that matched (lowercased, whitespace-folded): what the reviewer asked for."""
    out: dict[str, str] = {}
    for name, (rx, _) in CONCERNS.items():
        for m in rx.finditer(text):
            if name in _NEGATABLE and _NEGATION.search(text[max(0, m.start() - 30):m.start()]):
                continue
            out[name] = " ".join(m.group(0).lower().split())
            break
    return out


def classify(text: str) -> set[str]:
    return set(classify_spans(text))


def ai_reviewer(login: str) -> str | None:
    return AI_REVIEWERS.get((login or "").lower().removesuffix("[bot]"))


# --------------------------------------------------------------------------------------------- fetch
_PR_FIELDS = """number author { login __typename } reviewDecision
  reviews(first: 40) { nodes { state body author { login __typename } } }
  reviewThreads(first: 60) { nodes { comments(first: 4) { nodes { body path author { login __typename } } } } }
  comments(first: 40) { nodes { body author { login __typename } } }"""


def fetch_conversations(repo: str, numbers: Iterable[int], gh, load, store, refresh: bool = False,
                        batch: int = 10) -> dict[int, dict[str, Any]]:
    """PR number -> raw conversation, one GraphQL query per `batch` PRs. `gh`, `load(key)` and
    `store(key, value)` are the backtest's helpers (passed in so this module stays free of subprocess
    and cache details)."""
    owner, name = repo.split("/", 1)
    numbers = sorted(set(numbers))
    out: dict[int, dict[str, Any]] = {}
    missing = []
    for n in numbers:
        hit = None if refresh else load(f"{repo}__conv_{n}")
        if hit:
            out[n] = hit
        else:
            missing.append(n)
    for i in range(0, len(missing), batch):
        chunk = missing[i:i + batch]
        q = "{ repository(owner: %s, name: %s) { %s } }" % (
            json.dumps(owner), json.dumps(name),
            " ".join(f"p{n}: pullRequest(number: {n}) {{ {_PR_FIELDS} }}" for n in chunk))
        try:
            data = json.loads(gh(["api", "graphql", "-f", f"query={q}"], timeout=180))
            repo_data = (data.get("data") or {}).get("repository") or {}
        except (RuntimeError, ValueError):
            continue
        for n in chunk:
            pr = repo_data.get(f"p{n}")
            if pr:
                store(f"{repo}__conv_{n}", pr)
                out[n] = pr
    return out


# Merged PRs where reviewers pushed back. The most recent PRs of a popular repository mostly merge
# without a word (78% in the top-200 set), so concerns other than tests and style were too rare to
# measure; this sample is where review knowledge lives. It is biased by construction: report it apart
# from the recent sample, and never use it for outcome labels or friction rates.
DISCUSSED_QUERIES = (
    "repo:{repo} is:pr is:merged review:changes_requested merged:>{since} sort:updated-desc",
    "repo:{repo} is:pr is:merged comments:>=5 merged:>{since} -author:app/dependabot "
    "-author:app/renovate sort:updated-desc",
)
_SEARCH_FIELDS = """... on PullRequest { number title body state createdAt mergedAt closedAt url author { login }
  reviewDecision files(first: 100) { nodes { path additions deletions } } labels(first: 10) { nodes { name } } }"""


def fetch_discussed(repo: str, n: int, gh, load, store, since: str, refresh: bool = False) -> list[dict[str, Any]]:
    """Up to `n` merged PRs with review friction, in `gh pr list --json` shape. One GraphQL call."""
    key = f"{repo}__discussed_{n}_{since}"
    hit = None if refresh else load(key)
    if hit is not None:
        return hit
    per = max(1, n // len(DISCUSSED_QUERIES)) + 2
    q = "{ " + " ".join(
        f"q{i}: search(query: {json.dumps(t.format(repo=repo, since=since))}, type: ISSUE, first: {per}) "
        f"{{ nodes {{ {_SEARCH_FIELDS} }} }}" for i, t in enumerate(DISCUSSED_QUERIES)) + " }"
    try:
        data = (json.loads(gh(["api", "graphql", "-f", f"query={q}"], timeout=180)).get("data") or {})
    except (RuntimeError, ValueError):
        return []                                      # not cached: a transient error is retried next run
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    # interleave the two searches so both kinds of friction are represented
    lists = [[x for x in ((data.get(f"q{i}") or {}).get("nodes") or []) if x and x.get("number")]
             for i in range(len(DISCUSSED_QUERIES))]
    for j in range(max((len(x) for x in lists), default=0)):
        for lst in lists:
            if j < len(lst) and lst[j]["number"] not in seen and len(out) < n:
                pr = dict(lst[j])
                pr["files"] = (pr.get("files") or {}).get("nodes") or []
                pr["labels"] = (pr.get("labels") or {}).get("nodes") or []
                seen.add(pr["number"])
                out.append(pr)
    store(key, out)
    return out


# ------------------------------------------------------------------------------------------ summarise
def _is_bot(author: dict[str, Any] | None) -> bool:
    if not author:
        return True                                   # deleted account ("ghost"): can't attribute
    return author.get("__typename") == "Bot" or bool(_BOTLIKE.search(author.get("login") or ""))


def summarize(conv: dict[str, Any]) -> dict[str, Any]:
    """Compact, JSON-friendly view of one PR's conversation for a backtest row."""
    pr_author = ((conv.get("author") or {}).get("login") or "").lower()
    comments: list[tuple[dict[str, Any] | None, str, str | None, str]] = []   # author, body, path, kind
    states = []
    human_cr = False    # v7.3: on GitHub at large most change requests come from AI reviewers
    for r in (conv.get("reviews") or {}).get("nodes") or []:
        comments.append((r.get("author"), r.get("body") or "", None, "review"))
        states.append(r.get("state"))
        login = ((r.get("author") or {}).get("login") or "")
        if r.get("state") == "CHANGES_REQUESTED" and not ai_reviewer(login) and not _is_bot(r.get("author")):
            human_cr = True
    for t in (conv.get("reviewThreads") or {}).get("nodes") or []:
        for c in (t.get("comments") or {}).get("nodes") or []:
            comments.append((c.get("author"), c.get("body") or "", c.get("path"), "inline"))
    for c in (conv.get("comments") or {}).get("nodes") or []:
        comments.append((c.get("author"), c.get("body") or "", None, "comment"))

    concerns: dict[str, set[str]] = {}
    phrases: dict[str, list[str]] = {}
    ai: dict[str, int] = {}
    ai_concerns: set[str] = set()
    human = 0
    inline_paths: set[str] = set()
    for author, body, path, kind in comments:
        login = (author or {}).get("login") or ""
        bot_name = ai_reviewer(login)
        text = _clean(body)
        if bot_name:
            ai[bot_name] = ai.get(bot_name, 0) + 1
            if kind == "inline" and text:
                ai_concerns |= classify(text)
            continue
        if _is_bot(author) or login.lower() == pr_author or not substantive(text):
            continue
        human += 1
        if path:
            inline_paths.add(path)
        for cat, phrase in classify_spans(text).items():
            concerns.setdefault(cat, set())
            if path:
                concerns[cat].add(path)
            if phrase not in phrases.setdefault(cat, []) and len(phrases[cat]) < 3:
                phrases[cat].append(phrase)
    changes_req = conv.get("reviewDecision") == "CHANGES_REQUESTED" or "CHANGES_REQUESTED" in states
    return {
        "human_comments": human,
        "friction": bool(changes_req or human),
        "changes_requested": bool(changes_req),
        "human_changes_requested": human_cr,
        "concerns": {k: sorted(v) for k, v in sorted(concerns.items())},
        "phrases": {k: v for k, v in sorted(phrases.items())},
        "inline_paths": sorted(inline_paths),
        "ai_reviewers": sorted(ai),
        "ai_concerns": sorted(ai_concerns),
    }


# -------------------------------------------------------------------------------------------- metrics
def _auc(pos: list[float], neg: list[float]) -> float | None:
    if not pos or not neg:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return round(wins / (len(pos) * len(neg)), 3)


# v7.6: the rules that speak about the concern itself. Add new rules here, or their coverage shows as 0.
ON_TOPIC: dict[str, set[str]] = {
    "tests": {"TEST-MISSING", "TEST-NO-REGRESSION", "TEST-UNCOVERED-FILE", "TEST-NO-ASSERT", "TEST-REMOVED",
              "TEST-DELETED-FILE", "TEST-COVERAGE-EROSION", "TEST-WEAKENED", "TEST-SKIPPED", "TEST-TRIVIAL",
              "TEST-SKIP-CONDITION", "TEST-CS-ASYNC-VOID", "TEST-CS-NO-ASSERT", "TEST-CS-SELF-COMPARE", "TEST-CS-SLEEP",
              "TEST-JS-ALWAYS-PASSES", "TEST-JS-CONDITIONAL-EXPECT", "TEST-JS-MOCKS-SUBJECT", "TEST-JS-ONLY",
              "TEST-JS-SLEEP", "TEST-JS-SOURCE-TEXT", "TEST-JS-UNAWAITED", "TEST-JAVA-CANNOT-FAIL",
              "TEST-JAVA-SWAPPED", "TEST-PY-ASSERT-AFTER-RAISE"},
    "docs": {"DOC-MISSING-DOCSTRING", "DOC-CS-MISPLACED-DOC", "DOC-CS-ORPHAN-SUMMARY", "DOC-CS-PARAM-MISMATCH",
             "DOC-CS-PUBLIC-API", "DOC-JS-ENV-EXAMPLE", "DOC-JS-PARAM-DRIFT", "DOC-JAVA-PARAM-MISMATCH",
             "DOC-PY-PARAM-DRIFT"},
    "compatibility": {"RISK-API-BREAK", "RISK-API-FIELD", "RISK-API-ROUTE", "RISK-TF-INTERFACE", "RISK-TF-ADDRESS",
                      "RISK-MIGRATION", "RISK-DESTRUCTIVE-MIGRATION",
                      "RISK-DB-REQUIRED-COLUMN", "RISK-DB-RENAME", "RISK-DB-LOCK",
                      "RISK-CS-EF-DROP", "RISK-CS-ENUM-SHIFT", "RISK-CS-ROUTE-REMOVED", "RISK-CS-TARGET",
                      "RISK-JS-PACKAGE-CONTRACT", "RISK-ENUM-SHIFT", "RISK-GO-OMITEMPTY", "RISK-JS-EXPORTS-CLOSED",
                      "RISK-JAVA-CONFIG-KEY", "RISK-JAVA-MIGRATION-EDITED", "RISK-JAVA-ROUTE-REMOVED",
                      "RISK-PY-LIVE-MODEL", "RISK-PY-NO-REVERSE"},
    "error_handling": {"QUAL-BROAD-EXCEPT", "QUAL-SWALLOW", "QUAL-CS-EMPTY-CATCH", "QUAL-CS-LOG-EXCEPTION",
                       "QUAL-CS-SWALLOW", "QUAL-CS-THROW-EX", "QUAL-JS-FETCH-OK", "QUAL-JS-LOADING-STUCK",
                       "QUAL-JS-LOST-CAUSE", "QUAL-JS-STORAGE-PARSE", "QUAL-JAVA-EMPTY-CATCH",
                       "QUAL-JAVA-LOG-EXCEPTION", "QUAL-JAVA-LOST-CAUSE", "QUAL-PY-MISSING-F",
                       "QUAL-PY-NO-TIMEOUT"},
    "performance": {"QUAL-PY-BLOCKS-LOOP"},
    "style": {"QUAL-LONG-LINES", "QUAL-DEBUG", "QUAL-TODO", "QUAL-COMMENTED-CODE", "QUAL-SUPPRESS", "QUAL-TS-ANY",
              "AI-UNUSED-IMPORT", "AI-NARRATING-COMMENTS", "AI-STUB", "AI-ELIDED-CODE"},
    "correctness": {"RISK-GUARD-REMOVED", "RISK-CONTROL-REMOVED", "QUAL-BROAD-EXCEPT", "QUAL-SWALLOW",
                    "QUAL-CS-ASYNC-VOID", "QUAL-CS-DISPOSED-EARLY", "QUAL-CS-LOCAL-TIME", "QUAL-CS-LOCK-TARGET",
                    "QUAL-CS-NOT-AWAITED", "QUAL-CS-SYNC-OVER-ASYNC", "QUAL-JS-ASYNC-CALLBACK",
                    "QUAL-JS-CONDITIONAL-HOOK", "QUAL-JS-EFFECT-CLEANUP", "QUAL-JS-EFFECT-NO-DEPS",
                    "QUAL-JS-EFFECT-RACE", "QUAL-JS-LIST-KEY", "QUAL-JS-STALE-STATE", "QUAL-JS-STATE-MUTATION",
                    "QUAL-JS-UTC-TODAY", "QUAL-JAVA-EQUALS-HASHCODE", "QUAL-JAVA-INTERRUPT",
                    "QUAL-JAVA-SPRING-PROXY", "QUAL-CS-DBCONTEXT-PARALLEL", "AI-FAKE-SUCCESS",
                    "QUAL-PY-CHANGED-IN-LOOP", "QUAL-PY-ENCODING", "QUAL-PY-MISSING-F",
                    "QUAL-PY-NOT-AWAITED", "QUAL-PY-SHARED-DEFAULT", "QUAL-PY-TASK-DROPPED"},
}


def _on_topic(row: dict[str, Any], cat: str, pillars: tuple[str, ...]) -> bool:
    fired = row.get("pillar_findings") or {}
    if cat not in ON_TOPIC:             # security: every rule of the pillar is about it
        return any(p in fired for p in pillars)
    return any(ON_TOPIC[cat] & set(rules) for rules in fired.values())


def conversation_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Agreement between the gate and what human reviewers raised. Rows need `conversation` and
    `pillar_findings` (pillar -> rules at low severity or above) from the backtest."""
    rows = [r for r in rows if r.get("conversation")]
    if not rows:
        return {}
    risky = lambda r: -r["score"]                                   # noqa: E731  lower score = riskier
    fr = [r for r in rows if r["conversation"]["friction"]]
    quiet = [r for r in rows if not r["conversation"]["friction"]]
    flag = lambda rr: round(sum(r["decision"] != "pass" for r in rr) / len(rr), 3) if rr else None   # noqa: E731
    out: dict[str, Any] = {
        "prs": len(rows),
        "friction_rate": round(len(fr) / len(rows), 3),
        "changes_requested": sum(r["conversation"]["changes_requested"] for r in rows),
        "flag_rate_on_friction": flag(fr),
        "flag_rate_on_quiet": flag(quiet),
        # ranking quality: does the gate score PRs that drew human pushback as riskier?
        "auc_friction": _auc([risky(r) for r in fr], [risky(r) for r in quiet]),
        "auc_friction_size_baseline": _auc([r.get("additions") or 0 for r in fr],
                                           [r.get("additions") or 0 for r in quiet]),
    }
    cats = {}
    for cat, (_, pillars) in CONCERNS.items():
        raised = [r for r in rows if cat in r["conversation"]["concerns"]]
        if not raised:
            continue
        hit = lambda r: any(p in (r.get("pillar_findings") or {}) for p in pillars)   # noqa: E731
        hit_med = lambda r: any(p in (r.get("pillar_findings_medium") or {}) for p in pillars)   # noqa: E731
        flagged = [r for r in rows if hit(r)]
        base = len(raised) / len(rows)
        prec = sum(cat in r["conversation"]["concerns"] for r in flagged) / len(flagged) if flagged else None
        cats[cat] = {
            "prs_raised": len(raised), "pillars": list(pillars),
            "recall": round(sum(hit(r) for r in raised) / len(raised), 3),
            "recall_medium": round(sum(hit_med(r) for r in raised) / len(raised), 3),
            "on_topic_recall": round(sum(_on_topic(r, cat, pillars) for r in raised) / len(raised), 3),
            "pillar_fired_prs": len(flagged),
            "lift": round(prec / base, 2) if prec is not None and base else None,
            "risk_ratio": risk_ratio(rows, hit, lambda r: cat in r["conversation"]["concerns"]),
            "rr_size_adjusted": risk_ratio(rows, hit, lambda r: cat in r["conversation"]["concerns"], size_band),
            "gate_flagged": flag(raised),
        }
    out["concerns"] = cats
    # inline comments: did the gate point at the file a human commented on?
    files_h = files_hit = 0
    for r in rows:
        paths = set(r["conversation"]["inline_paths"])
        files_h += len(paths)
        files_hit += len(paths & set(r.get("finding_files") or []))
    out["inline_file_agreement"] = round(files_hit / files_h, 3) if files_h else None
    ai: dict[str, set[str]] = {}
    ai_prs: dict[str, int] = {}
    for r in rows:
        for name in r["conversation"]["ai_reviewers"]:
            ai.setdefault(name, set()).add(r["repo"])
            ai_prs[name] = ai_prs.get(name, 0) + 1
    out["ai_reviewers"] = {k: {"repos": len(v), "prs": ai_prs[k]}
                           for k, v in sorted(ai.items(), key=lambda kv: -len(kv[1]))}
    out["prs_with_ai_reviewer"] = sum(bool(r["conversation"]["ai_reviewers"]) for r in rows)
    # noise: pillars that fire most on PRs humans approved without a single substantive remark
    noise: dict[str, int] = {}
    for r in quiet:
        for p in r.get("pillar_findings_medium") or {}:
            noise[p] = noise.get(p, 0) + 1
    out["medium_findings_on_quiet_prs"] = dict(sorted(noise.items(), key=lambda kv: -kv[1]))
    # per rule: how much more often PRs it fired on drew human pushback (1.0 = no different from the rest)
    base = len(fr) / len(rows)
    by_rule: dict[str, list[bool]] = {}
    for r in rows:
        for rule in r.get("rules") or []:
            by_rule.setdefault(rule, []).append(r["conversation"]["friction"])
    out["rule_friction_lift"] = {
        k: {"prs": len(v), "friction": round(sum(v) / len(v), 3),
            "lift": round(sum(v) / len(v) / base, 2) if base else None}
        for k, v in sorted(by_rule.items(), key=lambda kv: -len(kv[1])) if len(v) >= 10}
    return out


def review_knowledge(rows: list[dict[str, Any]], examples: int = 12, top: int = 10) -> dict[str, Any]:
    """What reviewers asked for, per concern category: the most common request phrases, how often the
    pillars that should have spoken did, and PRs where they stayed silent (the gaps to work on next).
    Only phrases and links are kept, never whole comments."""
    rows = [r for r in rows if r.get("conversation")]
    out: dict[str, Any] = {}
    for cat, (_, pillars) in CONCERNS.items():
        raised = [r for r in rows if cat in r["conversation"]["concerns"]]
        if not raised:
            continue
        counts: dict[str, int] = {}
        for r in raised:
            for ph in (r["conversation"].get("phrases") or {}).get(cat, []):
                counts[ph] = counts.get(ph, 0) + 1
        silent = [r for r in raised if not any(p in (r.get("pillar_findings") or {}) for p in pillars)]
        langs: dict[str, int] = {}
        for r in silent:
            for path in r["conversation"]["concerns"][cat] or ["(no file)"]:
                ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else "(none)"
                langs[ext] = langs.get(ext, 0) + 1
        out[cat] = {
            "prs_raised": len(raised), "pillars": list(pillars),
            "pillar_silent": len(silent),
            "top_phrases": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]),
            "silent_by_extension": dict(sorted(langs.items(), key=lambda kv: -kv[1])[:top]),
            "silent_examples": [
                {"url": r.get("url"), "phrase": ((r["conversation"].get("phrases") or {}).get(cat) or [""])[0],
                 "files": r["conversation"]["concerns"][cat][:3], "additions": r.get("additions"),
                 "rules": r.get("rules") or []}
                for r in sorted(silent, key=lambda r: (r.get("additions") or 0))[:examples]],
        }
    return out
