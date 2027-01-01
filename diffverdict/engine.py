"""The review engine: runs every pillar, aggregates scores, applies gates, returns a decision.

Decision model (v2)
-------------------
1. Each pillar scores 0-100 from its findings (severity penalties with diminishing repeats).
2. The composite score is the weighted mean of pillar scores.
3. Gates are applied in order. Each gate can only make the decision stricter:
     FAIL    any blocking finding, any finding >= `gates.fail_on`, or score < review threshold
     REVIEW  any finding >= `gates.review_on`, any pillar below `gates.pillar_floor`,
             or score below the *risk-adjusted* pass threshold
     PASS    otherwise
   The pass threshold rises with the risk level computed by the Risk pillar, so a risky change
   needs a cleaner score to merge unattended, and a critical-risk change always needs a human.

v1 used only the weighted mean; one serious issue was diluted by five clean pillars
(see benchmark/REPORT.md).
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
from typing import Any

from . import __version__, jit, langs, provenance, rulebook
from . import context as ctx
from .config import DEFAULTS, is_ignored
from .diff_parser import MAX_LINE, parse_diff
from .notebook import as_python, is_notebook
from .path_rules import CALLER_RULES
from .models import Decision, Finding, PullRequest, ReviewReport, Severity
from .pillars import ALL_PILLARS
from .pillars.base import score_findings

STRICTNESS = {Decision.PASS: 0, Decision.REVIEW: 1, Decision.FAIL: 2}
RULE_SEVERITIES = {s.value for s in Severity}
RULE_MODES = ("off", "monitor", "comment", "block")


class ReviewEngine:
    def __init__(self, config: dict[str, Any] | None = None, inline_ignores: bool = False):
        self.config = config or DEFAULTS
        pcfg = self.config.get("pillars", {})
        # `diffverdict: ignore` comments are the change author's word (decision 0016), so honouring them is the
        # caller's choice, never something the diff, the request or the working tree's config can switch on
        self.inline_ignores = inline_ignores
        self.pillars = [cls(pcfg.get(cls.name, {})) for cls in ALL_PILLARS]

    # -- public API ----------------------------------------------------------------------------
    def review_diff(self, diff: str, title: str = "", description: str = "", **kw: Any) -> ReviewReport:
        return self.review(PullRequest(files=parse_diff(diff), title=title, description=description, **kw))

    def review(self, pr: PullRequest) -> ReviewReport:
        not_reviewed = self._not_reviewed(pr)
        pr.extras["together"] = self.config.get("together")
        pr.extras["ignored_paths"] = [f.path for f in pr.files if is_ignored(f.path, self.config)]
        pr = PullRequest(files=[f for f in pr.files if not is_ignored(f.path, self.config)],
                         title=pr.title, description=pr.description, author=pr.author, labels=pr.labels,
                         extras=pr.extras)
        pr.files = [as_python(f) if is_notebook(f.path) else f for f in pr.files]
        ctx.read_shared_extensions(pr.files)
        results = []
        suppressed: list[Finding] = []   # local, not on self: one engine serves many threads
        monitored: list[Finding] = []    # rules.X = "monitor": recorded, never shown or scored
        ignores = None
        if self.inline_ignores:
            from .inline_ignores import Ignores
            ignores = Ignores(pr.files, Severity(self.config.get("gates", {}).get("fail_on", "critical")))
        for p in self.pillars:
            if p.name == "llm_review":   # the reviewer model gets the deterministic findings as context
                pr.extras["prior_findings"] = [f.to_dict() for r0 in results for f in r0.findings
                                               if f.severity.rank >= 1]
            r = p.analyze(pr)
            if r is None:  # optional pillar with nothing to say (e.g. no agent changes)
                continue
            # findings imported from other analyzers (SARIF) join the pillar they belong to
            r.findings += [f for f in pr.extras.get("external_findings", []) if f.pillar == r.name]
            r.findings = self._apply_rule_overrides(r.findings, suppressed, monitored)
            if ignores:
                r.findings = ignores.apply(r.findings)
            r.score = score_findings([f for f in r.findings if f.mode == "enforce"])
            results.append(r)

        if ignores:
            quality = next(r for r in results if r.name == "quality")
            quality.findings += self._apply_rule_overrides(ignores.notices())

        total_w = sum(r.weight for r in results) or 1.0
        score = sum(r.score * r.weight for r in results) / total_w
        risk = next((r for r in results if r.name == "risk"), None)
        risk_level = risk.metrics.get("risk_level", "low") if risk else "low"
        # only enforced findings decide; advisory ones (rules.X = "comment") are reported alongside
        all_findings = [f for r in results for f in r.findings if f.mode == "enforce"]
        advisory = [f for r in results for f in r.findings if f.mode != "enforce"]

        th = self.config.get("thresholds", {})
        gates = self.config.get("gates", {})
        risk_pass = th.get("pass_by_risk", {})
        t_pass = float(risk_pass.get(risk_level, th.get("pass", 75)))
        t_review = float(th.get("review", 55))
        fail_on = Severity(gates.get("fail_on", "critical"))
        review_on = Severity(gates.get("review_on", "high"))
        floor = float(gates.get("pillar_floor", 60))

        decision = Decision.PASS
        reasons: list[str] = []

        decided_by: list[str] = []      # what kinds of reason, so that a report can say what to do about them

        def escalate(to: Decision, why: str, by: str = "finding") -> None:
            nonlocal decision
            decided_by.append(by)
            if STRICTNESS[to] > STRICTNESS[decision]:
                decision = to
            reasons.append(f"[{to.value.upper()}] {why}")

        # v6: low-confidence (heuristic) findings can ask for a human but never fail a PR on their own
        blockers = [f for f in all_findings if f.blocking and f.confidence != "low"]
        if blockers:
            escalate(Decision.FAIL, f"{len(blockers)} blocking finding(s): " +
                     "; ".join(sorted({b.message for b in blockers}))[:300])
        severe = [f for f in all_findings if f.severity.rank >= fail_on.rank and not f.blocking
                  and f.confidence != "low"]
        if severe:
            escalate(Decision.FAIL, f"{len(severe)} finding(s) at or above '{fail_on.value}': " +
                     "; ".join(sorted({f.message for f in severe}))[:300])
        unsure = [f for f in all_findings if f.confidence == "low" and
                  (f.blocking or f.severity.rank >= fail_on.rank)]
        if unsure:
            escalate(Decision.REVIEW, f"{len(unsure)} serious but heuristic finding(s) need a human to confirm: " +
                     "; ".join(sorted({f.message for f in unsure}))[:300])
        if score < t_review:
            escalate(Decision.FAIL, f"Score {score:.1f} is below the review threshold {t_review:.0f}.", "score")

        high = [f for f in all_findings if review_on.rank <= f.severity.rank < fail_on.rank
                and not (f.confidence == "low" and f.severity.rank < fail_on.rank and f.pillar != "security")]
        if high:
            escalate(Decision.REVIEW, f"{len(high)} '{review_on.value}' finding(s) need a human: " +
                     "; ".join(sorted({f.message for f in high}))[:300])
        asked = [f for f in all_findings if f.rule in CALLER_RULES]
        if asked and decision == Decision.PASS:                     # whatever `review_on` says
            escalate(Decision.REVIEW, "; ".join(f.message for f in asked)[:300])
        # v7.7: one probable bug is a comment, several in one PR mean that nobody has read it closely yet. The
        # score alone can't say so: repeats decay, and each pillar is only a share of it.
        defects = langs.likely_defects(all_findings)
        most = int(gates.get("review_on_likely_defects", 0) or 0)
        if most and len(defects) >= most:
            escalate(Decision.REVIEW, f"{len(defects)} likely defects in one pull request: " +
                     "; ".join(dict.fromkeys(f.message for f in defects))[:300], "defects")
        weak = [r for r in results if r.score < floor]
        if weak:
            escalate(Decision.REVIEW, "Pillar(s) below floor " + f"{floor:.0f}: " +
                     ", ".join(f"{r.name}={r.score:.0f}" for r in weak), "floor")
        if score < t_pass:
            escalate(Decision.REVIEW, f"Score {score:.1f} is below the pass threshold {t_pass:.0f} "
                                      f"for {risk_level}-risk changes.", "score")
        jit_risk = jit.risk(pr, all_findings, self.config.get("jit"))
        # v7: Meta-style risk gating (Diff Risk Score): the riskiest few percent of changes get a human even
        # when no rule fired. The threshold comes from `diffverdict calibrate` (see benchmark/REPORT.md);
        # 0 turns it off. It can only ask for a review, never fail a PR.
        jit_gate = float(gates.get("review_on_defect_risk", 0) or 0)
        if jit_gate and jit_risk["probability"] >= jit_gate:
            escalate(Decision.REVIEW, f"Defect-risk estimate {jit_risk['probability']:.0%} is in the riskiest band "
                                      f"(≥ {jit_gate:.0%}): size, spread and history"
                                      + (", and a title that says it fixes a bug," if jit_risk["features"].get("fix") else "")
                                      + " say a human should look.", "defect-risk")
        if decision == Decision.PASS:
            reasons.append(f"Score {score:.1f} ≥ pass threshold {t_pass:.0f} for a {risk_level}-risk change; "
                           "no gating findings.")

        observe = str(gates.get("mode", "enforce")) == "observe" and not asked
        if observe:
            reasons.append(f"[OBSERVE] Observe mode: this PR would get {decision.value.upper()}; the gate reports "
                           "but does not block yet.")
        stats = {
            "jit_risk": jit_risk["probability"],          # v6: defect-risk ranking signal (see jit.py)
            "jit_features": jit_risk["features"],
            "files": len(pr.files),
            "additions": pr.additions,
            "deletions": pr.deletions,
            "findings": len(all_findings),
            "suppressed": len(suppressed),
            "advisory": len(advisory),
            "monitored": [{"rule": f.rule, "severity": f.severity.value, "file": f.file, "line": f.line,
                           "blocking": f.blocking} for f in monitored[:200]],
            "mode": "observe" if observe else "enforce",
            "decided_by": list(dict.fromkeys(decided_by)),
            "gates": {"fail_on": fail_on.value, "review_on": review_on.value},      # what a single finding can decide
            "by_severity": {s.value: sum(1 for f in all_findings if f.severity == s) for s in Severity},
            # v7.4: which coding agents the change declares (trailers, PR text, bot author); never gates
            "provenance": provenance.detect(pr.extras.get("commit_messages") or [], pr.description, pr.author,
                                            pr.extras.get("ai_notes") or [], pr.extras.get("mcp_caller")),
        }
        if jit_gate == DEFAULTS["gates"]["review_on_defect_risk"] and not self.config.get("jit"):
            stats["defect_risk_measured"] = True        # the published share of such changes that went wrong applies
        if not_reviewed:
            stats["not_reviewed"] = not_reviewed
        if ignores:
            stats["ignored"] = ignores.ignored
        for f in all_findings + advisory:       # every finding says how to fix it (rules.md has the standard fix)
            f.suggestion = f.suggestion or rulebook.fix_for(f.rule)
        return ReviewReport(decision=decision, score=score, threshold_pass=t_pass, threshold_review=t_review,
                            risk_level=risk_level, pillars=results, blockers=blockers, stats=stats,
                            reasons=reasons, engine_version=__version__)

    # -- helpers -------------------------------------------------------------------------------
    def _not_reviewed(self, pr: PullRequest) -> list[dict[str, Any]]:
        """Files that a pass says nothing about, by reason: [{"why", "count", "files"}]. Lockfiles are left out,
        because the dependency rules read them."""
        why: dict[str, list[str]] = {}
        for f in pr.files:
            if f.status == "deleted" or not f.is_binary and not f.added and not f.removed:      # nothing new to read
                continue
            if is_ignored(f.path, self.config):
                why.setdefault("ignored by the configuration", []).append(f.path)
            elif f.is_binary:
                why.setdefault("binary", []).append(f.path)
            elif ctx.is_generated(f.path) and not ctx.is_lockfile(f.path):
                why.setdefault("generated (security checks only)", []).append(f.path)
            elif any(len(l.text) >= MAX_LINE for l in f.added):
                why.setdefault("read only in part (very long lines)", []).append(f.path)
        return [{"why": k, "count": len(v), "files": v[:50]} for k, v in why.items()]

    def _apply_rule_overrides(self, findings: list[Finding], suppressed: list[Finding] | None = None,
                              monitored: list[Finding] | None = None) -> list[Finding]:
        """rules.X: off drops the finding; monitor records it out of sight; comment keeps it as advisory;
        block makes it blocking; a severity name re-grades it. Waivers ([[suppress]]) apply first."""
        rules = self.config.get("rules", {})
        suppress = active_suppressions(self.config)
        out = []
        for f in findings:
            if f.rule in CALLER_RULES:
                out.append(f)
                continue
            ov = rules.get(f.rule)
            if ov == "off":
                continue
            if suppress and is_suppressed(f, suppress):
                if suppressed is not None:
                    suppressed.append(f)
                continue
            if ov == "monitor":
                if monitored is not None:
                    monitored.append(f)
                continue
            if ov == "comment":
                f.mode = "advisory"
            elif ov == "block":
                f.blocking, f.confidence, f.mode = True, "high", "enforce"
            elif ov:
                # an unknown value raises, as before: a typo must not pass quietly. A rule that only advises by
                # default (TEST-UNCOVERED-LINES) counts once somebody gives it a severity
                f.severity, f.mode = Severity(ov), "enforce"
            out.append(f)
        return out


def active_suppressions(config: dict[str, Any], today: _dt.date | None = None) -> list[dict[str, Any]]:
    """`[[suppress]]` entries that haven't expired.

    A suppression is a reviewed, team-level waiver ("this rule is a false positive under legacy/**"),
    narrower than `rules.X = "off"`. Entries carry an optional `expires` date so waivers don't live forever.
    """
    today = today or _dt.date.today()
    out = []
    for s in config.get("suppress") or []:
        if not isinstance(s, dict) or not s.get("rule"):
            continue
        exp = s.get("expires")
        if exp:
            try:
                if _dt.date.fromisoformat(str(exp)[:10]) < today:
                    continue
            except ValueError:
                continue          # an unreadable date never widens a waiver
        out.append(s)
    return out


def is_suppressed(f: Finding, suppress: list[dict[str, Any]]) -> bool:
    for s in suppress:
        if not fnmatch.fnmatchcase(f.rule, str(s["rule"])):
            continue
        path = s.get("path")
        if path and not (f.file and fnmatch.fnmatch(f.file, str(path))):
            continue
        return True
    return False
