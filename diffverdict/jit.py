"""Just-in-time defect risk: a logistic estimate of how likely a change is to need a follow-up fix.

The composite score answers "how clean is this diff?"; this answers "how likely is it to break
something?". JIT defect-prediction research (Kamei et al. 2013; Zeng et al. 2021; Meta's Diff Risk
Score) finds the second question is dominated by *size* and *spread*, which a findings-based score
barely sees. The backtests confirmed it: on 900+ public PRs, ranking by lines added beat the
composite score (benchmark/REPORT.md).

    z = b0 + b1·ln(1+LA) + b2·ln(1+LD) + b3·ln(1+NF) + b4·H + b5·FIX + b6·SENSITIVE + b7·FINDINGS
        + b8·NEWCOMER + b9·BOT
    p = 1 / (1 + e^-z)

LA/LD = new lines added/deleted in production code (moved lines, tests, docs, generated files
excluded), NF = production files, H = normalised change entropy, FIX = bug-fix intent,
SENSITIVE = auth/payments/crypto paths, FINDINGS = high+critical findings (capped).
NEWCOMER / BOT come from GitHub's author_association (FIRST_TIME_CONTRIBUTOR, FIRST_TIMER, NONE /
a bot account); developer experience is one of the classic JIT feature groups (Mockus & Weiss 2000,
Kamei et al. 2013). Both are 0 when the association is unknown (local runs).

The default coefficients were fitted on 20 public repositories (v7; v6 used literature priors);
`[jit]` in diffverdict.toml overrides them per repository,
and the backtest reports how well they rank (`auc_jit`). `p` is a ranking signal, not a calibrated
probability, until fitted on a repository's own history with `diffverdict calibrate`.
"""
from __future__ import annotations

import math
import re
from typing import Any

from . import context as ctx
from .models import PullRequest, Severity

# v7: fitted (L2 logistic regression, `diffverdict calibrate`) on 16,492 mainline commits of 20 public
# repositories with B-SZZ labels (benchmark/REPORT.md, "v7"). Cross-project check: trained on either half
# and tested on the other, it matched or beat the v6 priors (holdout->dev AUC 0.79 vs 0.74). The v6 priors
# were {"b0": -4.0, "la": 0.6, "ld": 0.15, "nf": 0.3, "entropy": 0.5, "fix": 0.4, "sensitive": 0.6, "findings": 0.35}.
DEFAULT_COEF = {"b0": -4.957, "la": 0.623, "ld": 0.111, "nf": 0.024, "entropy": -0.168, "fix": 1.064, "sensitive": 0.004, "findings": -0.152, "newcomer": 0.0, "bot": -2.051, "exp": 0.058, "file_fixes": 0.492, "ndev": -0.484, "mean_exp": 3.624, "mean_file_fixes": 0.827, "mean_ndev": 1.336}
FEATURES = ["la", "ld", "nf", "entropy", "fix", "sensitive", "findings", "newcomer", "bot", "exp", "file_fixes",
            "ndev"]
LOG_FEATURES = {"la", "ld", "nf", "exp", "file_fixes", "ndev"}          # enter the model as ln(1 + x)
HISTORY = ("exp", "file_fixes", "ndev")    # need the repository (history.py); None when unavailable
NEWCOMER = {"FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE"}
FIX = re.compile(r"(?i)\b(fix(es|ed)?|bug|hotfix|regression|crash|broken|patch)\b")


def features(pr: PullRequest, findings: list) -> dict[str, float]:
    moved = ctx.moved_lines(pr.files)
    prod = [f for f in pr.files if ctx.is_code(f.path) and not ctx.is_test(f.path) and not ctx.is_docs(f.path)
            and not ctx.is_generated(f.path)]
    la = sum(ctx.new_line_count(f, moved) for f in prod)
    ld = sum(len(ctx.read_lines(f, "-")) for f in prod)
    churn = [ctx.new_line_count(f, moved) + len(ctx.read_lines(f, "-")) for f in prod]
    churn = [c for c in churn if c > 0]
    nf, total = len(churn), sum(churn)
    h = (-sum(c / total * math.log2(c / total) for c in churn) / math.log2(nf)) if nf >= 2 else 0.0
    assoc = str(pr.extras.get("author_association") or "").upper()
    hist = pr.extras.get("history") or {}
    serious = sum(1 for f in findings if f.severity.rank >= Severity.HIGH.rank and f.confidence != "low")
    return {"la": la, "ld": ld, "nf": nf, "entropy": round(h, 3),
            "fix": 1.0 if FIX.search(pr.title or "") else 0.0,
            "sensitive": 1.0 if any(ctx.sensitive_area(f.path) for f in prod) else 0.0,
            "findings": float(min(serious, 4)),
            "newcomer": 1.0 if assoc in NEWCOMER else 0.0,
            "bot": 1.0 if assoc == "BOT" else 0.0,
            **{k: (float(hist[k]) if hist.get(k) is not None else None) for k in HISTORY}}


def risk(pr: PullRequest, findings: list, coef: dict[str, Any] | None = None) -> dict[str, Any]:
    c = {**DEFAULT_COEF, **(coef or {})}
    x = features(pr, findings)
    p = predict(x, c)
    return {"probability": round(p, 3), "features": x}


def transform(x: dict[str, Any], means: dict[str, Any] | None = None) -> list[float]:
    """Model inputs. A feature that is unknown (None/missing) takes its training mean (`mean_<name>`
    in the coefficients), so it contributes the average effect instead of pretending to be zero."""
    out = []
    for k in FEATURES:
        v = x.get(k)
        if v is None:
            out.append(float((means or {}).get(f"mean_{k}", 0.0)))
        else:
            out.append(math.log1p(float(v)) if k in LOG_FEATURES else float(v))
    return out


def predict(x: dict[str, Any], coef: dict[str, Any] | None = None) -> float:
    c = {**DEFAULT_COEF, **(coef or {})}
    z = c["b0"] + sum(float(c.get(k, 0.0)) * v for k, v in zip(FEATURES, transform(x, c)))
    return 1 / (1 + math.exp(-max(-50.0, min(50.0, z))))
