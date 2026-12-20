"""What `diffverdict ci` does with a verdict beyond reporting it: approve, route, label.

A verdict that only comments leaves the work where it was: someone still has to approve the clean PRs and
find the right reviewer for the risky ones. Opt-in actions turn the verdict into that work:

* **approve** a PASS when the change is low risk, touches no protected path (CI, CODEOWNERS, the gate's own
  config) and, where the forge says so, comes from someone with write access. The approval is withdrawn
  when a later push makes the PR stop qualifying, so it never outlives the code it was given for.
* **request reviewers** on a REVIEW: the CODEOWNERS of the changed files (read from the base branch, like
  the config) plus any `[actions.route]` owners for sensitive paths, e.g. a security team for `auth/`.
* **label** every PR with its decision, risk and size (`diffverdict/pass`, `diffverdict/risk-low`, ...).

None of this changes the decision (docs/decisions/0007-verdict-actions.md). This module only plans; the
forge calls live in ci.py. Patterns use CODEOWNERS syntax everywhere, so one mental model covers
`never_approve_paths`, `[actions.route]` and the CODEOWNERS file itself.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterable

from .models import Decision, ReviewReport

RISK_ORDER = ("low", "medium", "high", "critical")
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
LABEL_PREFIX = "diffverdict/"
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS", ".gitlab/CODEOWNERS",
                    ".bitbucket/CODEOWNERS")
# sizes count changed lines (additions + deletions), like most "size/" labelers
SIZES = ((10, "xs"), (50, "s"), (250, "m"), (1000, "l"))


@dataclass
class ActionPlan:
    approve: bool | None = None          # True: approve, False: withdraw an earlier approval, None: leave it
    approve_reason: str = ""
    reviewers: list[str] = field(default_factory=list)   # CODEOWNERS handles: @user, @org/team
    labels: list[str] | None = None      # the complete set of diffverdict/* labels wanted; None: don't touch
    notes: list[str] = field(default_factory=list)       # what was decided and why, for the job log

    @property
    def empty(self) -> bool:
        return self.approve is None and not self.reviewers and self.labels is None


# -- CODEOWNERS-style patterns ----------------------------------------------------------------
@lru_cache(maxsize=512)
def _pattern_regex(pattern: str) -> re.Pattern[str]:
    """gitignore semantics as CODEOWNERS uses them: a pattern with a slash before its end is anchored at the
    root, one without matches at any depth; a match on a directory covers everything below it."""
    p = pattern.strip()
    anchored = "/" in p.rstrip("/")
    p = p.lstrip("/").rstrip("/") if p != "/" else ""
    out, i = [], 0
    while i < len(p):
        if p.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif p.startswith("**", i):
            out.append(".*")
            i += 2
        elif p[i] == "*":
            out.append("[^/]*")
            i += 1
        elif p[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(p[i]))
            i += 1
    body = "".join(out)
    return re.compile(("" if anchored else "(?:.*/)?") + body + "(?:/.*)?")


def path_matches(path: str, pattern: str) -> bool:
    if not pattern.strip():
        return False
    return bool(_pattern_regex(pattern).fullmatch(path.lstrip("/")))


def parse_codeowners(text: str) -> list[tuple[str, list[str]]]:
    """[(pattern, owners)] in file order. GitLab section headers and email owners are skipped."""
    rules = []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or re.match(r"^\^?\[[^\]]*\]", line):
            continue
        parts = line.split()
        owners = [o for o in parts[1:] if o.startswith("@") and len(o) > 1]
        rules.append((parts[0].replace("\\ ", " "), owners))
    return rules


def owners_for(path: str, rules: list[tuple[str, list[str]]]) -> list[str]:
    """CODEOWNERS: the last matching rule wins (an empty owner list un-owns the path)."""
    found: list[str] = []
    for pattern, owners in rules:
        if path_matches(path, pattern):
            found = owners
    return found


# -- planning ---------------------------------------------------------------------------------
def size_label(lines: int) -> str:
    return next((name for limit, name in SIZES if lines < limit), "xl")


def labels_for(report: ReviewReport, ai_assisted: bool = False) -> list[str]:
    churn = int(report.stats.get("additions", 0)) + int(report.stats.get("deletions", 0))
    out = [f"{LABEL_PREFIX}{report.decision.value}", f"{LABEL_PREFIX}risk-{report.risk_level}",
           f"{LABEL_PREFIX}size-{size_label(churn)}"]
    if ai_assisted:
        out.append(f"{LABEL_PREFIX}ai-assisted")
    return out


def _approvable(report: ReviewReport, files: Iterable[str], cfg: dict[str, Any],
                author_association: str) -> tuple[bool, str]:
    if report.decision != Decision.PASS:
        return False, f"decision is {report.decision.value.upper()}"
    max_risk = str(cfg.get("approve_max_risk", "low"))
    if max_risk not in RISK_ORDER:
        max_risk = "low"
    if report.risk_level not in RISK_ORDER or RISK_ORDER.index(report.risk_level) > RISK_ORDER.index(max_risk):
        return False, f"risk is {report.risk_level} (approve_max_risk = {max_risk})"
    protected = [f for f in files if any(path_matches(f, p) for p in cfg.get("never_approve_paths") or [])]
    if protected:
        return False, f"it changes protected path(s): {', '.join(sorted(protected)[:3])}"
    if cfg.get("approve_authors", "trusted") != "any" and author_association \
            and author_association not in TRUSTED_ASSOCIATIONS:
        return False, f"the author is {author_association.lower().replace('_', ' ')}, not a member or collaborator"
    return True, f"PASS on a {report.risk_level}-risk change"


def plan(report: ReviewReport, files: list[str], cfg: dict[str, Any], *, codeowners: str = "",
         author_association: str = "", author: str = "", ai_assisted: bool = False,
         observe: bool = False) -> ActionPlan:
    """Decide the actions for one review. `cfg` is the `[actions]` table; `files` the changed paths."""
    out = ActionPlan()
    if cfg.get("labels"):
        out.labels = labels_for(report, ai_assisted)
    if observe:
        if cfg.get("approve"):          # an approval given before observe mode must not outlive later pushes
            out.approve, out.approve_reason = False, "observe mode"
        if cfg.get("approve") or cfg.get("request_reviewers"):
            out.notes.append("observe mode: no approvals (an earlier one is withdrawn) or reviewer requests")
        return out
    if cfg.get("approve"):
        ok, why = _approvable(report, files, cfg, author_association)
        out.approve, out.approve_reason = ok, why
        out.notes.append(("approve: " if ok else "no approval: ") + why)
    if cfg.get("request_reviewers") and report.decision == Decision.REVIEW:
        wanted: list[str] = []
        if cfg.get("codeowners", True) and codeowners:
            rules = parse_codeowners(codeowners)
            for f in files:
                wanted += owners_for(f, rules)
        for pattern, owners in (cfg.get("route") or {}).items():
            if any(path_matches(f, pattern) for f in files):
                wanted += [o if o.startswith("@") else "@" + o for o in
                           (owners if isinstance(owners, list) else [owners])]
        me = "@" + author.lower() if author else ""
        seen: list[str] = []
        for o in wanted:
            if o.lower() != me and o.lower() not in (s.lower() for s in seen):
                seen.append(o)
        out.reviewers = seen[:max(0, int(cfg.get("max_reviewers", 10)))]
        if out.reviewers:
            out.notes.append("request review from " + ", ".join(out.reviewers))
    return out


def split_owners(owners: list[str]) -> tuple[list[str], list[str]]:
    """(@user -> user, @org/team -> team slug), as the GitHub and Gitea reviewer APIs want them."""
    users, teams = [], []
    for o in owners:
        name = o.lstrip("@")
        if "/" in name:
            teams.append(name.split("/", 1)[1])
        elif name:
            users.append(name)
    return users, teams
