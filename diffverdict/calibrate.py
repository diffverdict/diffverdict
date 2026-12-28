"""`diffverdict calibrate`: fit the defect-risk model (jit.py) to a repository's own history.

JIT defect-prediction studies agree that a model fitted to the project itself beats any generic
one (Kamei et al. 2013; Meta's Diff Risk Score is refitted per codebase). This command takes
backtest reports (`diffverdict backtest --save ...`), which already carry each PR's features and
outcome label, and fits an L2-regularised logistic regression with the standard library only.

Honest evaluation:
  * by default the newest 30% of each repository's PRs are held out (a time-ordered split: random
    splits leak the future into training, Bludau & Pretschner 2022);
  * `--holdout other.json` evaluates on a different set of repositories instead (cross-project);
  * the out-of-sample AUC of the fitted model is printed next to the current coefficients and the
    lines-added baseline, so a fit that does not help is visible before anyone adopts it.

Output is a `[jit]` table to paste into diffverdict.toml.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import jit
from .backtest import _auc

MIN_TEST = 10          # troubled changes in the test part
MIN_GAIN = 0.01        # AUC; less is noise at these sample sizes
POSITIVE, NEGATIVE = {"troubled"}, {"clean", "needed_review"}


def load_rows(paths: list[str], label_key: str = "label") -> list[dict[str, Any]]:
    rows = []
    for p in paths:
        rep = json.loads(Path(p).read_text())
        for r in rep.get("prs", []):
            if r.get("jit_features") and r.get(label_key) in POSITIVE | NEGATIVE:
                rows.append({**r, "_y": 1 if r[label_key] in POSITIVE else 0})
    return rows


def time_split(rows: list[dict[str, Any]], test_share: float = 0.3) -> tuple[list, list]:
    train, test = [], []
    for repo in sorted({r["repo"] for r in rows}):
        rr = sorted((r for r in rows if r["repo"] == repo), key=lambda r: (r.get("merged_at") or "", r["number"]))
        cut = int(round(len(rr) * (1 - test_share)))
        train += rr[:cut]
        test += rr[cut:]
    return train, test


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (the systems here are ~10x10)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        if abs(m[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def fit(xs: list[list[float]], ys: list[int], l2: float = 1.0, iters: int = 50) -> tuple[list[float], float]:
    """Newton/IRLS logistic regression on standardised features; returns (weights, bias) in raw scale.
    The intercept is not penalised. Constant features get weight 0."""
    n, d = len(xs), len(xs[0])
    mu = [sum(x[j] for x in xs) / n for j in range(d)]
    sd = [math.sqrt(sum((x[j] - mu[j]) ** 2 for x in xs) / n) or 0.0 for j in range(d)]
    z = [[(x[j] - mu[j]) / sd[j] if sd[j] else 0.0 for j in range(d)] + [1.0] for x in xs]
    w = [0.0] * (d + 1)
    prior = sum(ys) / n
    w[d] = math.log(max(prior, 1e-6) / max(1 - prior, 1e-6))

    def loss(w: list[float]) -> float:
        total = 0.5 * l2 * sum(v * v for v in w[:d])
        for row, y in zip(z, ys):
            e = sum(wi * zi for wi, zi in zip(w, row))
            total += max(e, 0) + math.log1p(math.exp(-abs(e))) - y * e
        return total

    current = loss(w)
    for _ in range(iters):
        p = [1 / (1 + math.exp(-max(-50, min(50, sum(wi * zi for wi, zi in zip(w, row)))))) for row in z]
        g = [sum((p[i] - ys[i]) * z[i][j] for i in range(n)) + (l2 * w[j] if j < d else 0.0) for j in range(d + 1)]
        h = [[sum(p[i] * (1 - p[i]) * z[i][j] * z[i][k] for i in range(n)) + (l2 if j == k and j < d else 0.0)
              for k in range(d + 1)] for j in range(d + 1)]
        step = _solve(h, g)
        # A full Newton step can overshoot when the classes are nearly separable, and then runs away (3 of 18
        # repositories ended at a bias of -7000 and an AUC of 0.5). Halve it until the fit gets better.
        size = 1.0
        while size > 1e-4 and loss([wi - size * si for wi, si in zip(w, step)]) > current:
            size /= 2
        w = [wi - size * si for wi, si in zip(w, step)]
        better = loss(w)
        if current - better < 1e-9:
            break
        current = better
    raw = [w[j] / sd[j] if sd[j] else 0.0 for j in range(d)]
    bias = w[d] - sum(raw[j] * mu[j] for j in range(d))
    return raw, bias


def to_coef(weights: list[float], bias: float, means: dict[str, float] | None = None) -> dict[str, float]:
    out = {"b0": round(bias, 4), **{k: round(v, 4) for k, v in zip(jit.FEATURES, weights)}}
    out.update({f"mean_{k}": round(v, 4) for k, v in (means or {}).items()})
    return out


def feature_means(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Training means (in model scale) of features that can be unknown at review time."""
    out = {}
    for k in jit.HISTORY:
        vals = [jit.transform({k: r["jit_features"][k]})[jit.FEATURES.index(k)]
                for r in rows if r["jit_features"].get(k) is not None]
        if vals:
            out[k] = sum(vals) / len(vals)
    return out


def matrix(rows: list[dict[str, Any]], means: dict[str, float]) -> list[list[float]]:
    m = {f"mean_{k}": v for k, v in means.items()}
    return [jit.transform(r["jit_features"], m) for r in rows]


def evaluate(rows: list[dict[str, Any]], coef: dict[str, Any] | None) -> float | None:
    bad = [-jit.predict(r["jit_features"], coef) for r in rows if r["_y"]]
    good = [-jit.predict(r["jit_features"], coef) for r in rows if not r["_y"]]
    return _auc(bad, good)


def size_auc(rows: list[dict[str, Any]]) -> float | None:
    return _auc([-(r.get("additions") or 0) for r in rows if r["_y"]],
                [-(r.get("additions") or 0) for r in rows if not r["_y"]])


def advice(test: list[dict[str, Any]], fitted: float | None, shipped: float | None) -> str:
    """Why not to use the fitted model, or "" when it did better on changes it had not seen."""
    troubled = sum(r["_y"] for r in test)
    if fitted is None or shipped is None or troubled < MIN_TEST:
        return f"only {troubled} troubled changes to test on (need {MIN_TEST}+), too few to tell whether the fit helps"
    if fitted < shipped + MIN_GAIN:
        return f"it ranks unseen changes no better than the model that ships (AUC {fitted} against {shipped})"
    return ""


def _sd(x: list[list[float]], j: int) -> float:
    mu = sum(r[j] for r in x) / len(x)
    return math.sqrt(sum((r[j] - mu) ** 2 for r in x) / len(x))


def run(a) -> int:
    rows = load_rows(a.report, a.label)
    if a.holdout:
        train, test = rows, load_rows(a.holdout, a.label)
        how = f"cross-project: trained on {', '.join(a.report)}, tested on {', '.join(a.holdout)}"
    else:
        train, test = time_split(rows, a.test_share)
        how = f"time-ordered split per repository (newest {a.test_share:.0%} held out)"
    if sum(r["_y"] for r in train) < 10:
        print(f"Too few troubled PRs to fit ({sum(r['_y'] for r in train)} in training; need 10+).")
        return 2
    means = feature_means(train)
    w, b = fit(matrix(train, means), [r["_y"] for r in train], a.l2)
    coef = to_coef(w, b, means)
    res = {
        "evaluation": how,
        "train": {"prs": len(train), "troubled": sum(r["_y"] for r in train)},
        "test": {"prs": len(test), "troubled": sum(r["_y"] for r in test)},
        "test_auc": {"fitted": evaluate(test, coef), "current_defaults": evaluate(test, None),
                     "lines_added_baseline": size_auc(test)},
        "coefficients": coef,
    }
    res["keep_defaults"] = keep = advice(test, res["test_auc"]["fitted"], res["test_auc"]["current_defaults"])
    if a.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(f"Evaluation: {how}")
        print(f"  train {res['train']}   test {res['test']}")
        print("  out-of-sample AUC: " + "  ".join(f"{k}={v}" for k, v in res["test_auc"].items()))
        if keep:
            print(f"\nKeep the model that ships: {keep}.\nThe fitted coefficients are in --format json.")
        else:
            print("\nPaste into diffverdict.toml to use the fitted model:\n\n[jit]")
            for k, v in coef.items():
                print(f"{k} = {v}")
        print("\nStandardised effect (weight × feature SD), largest first:")
        x = matrix(train, means)
        for j, k in sorted(enumerate(jit.FEATURES), key=lambda t: -abs(w[t[0]]) * _sd(x, t[0])):
            print(f"  {k:<11} {w[j] * _sd(x, j):+.3f}")
    return 0


def add_parser(sub) -> None:
    c = sub.add_parser("calibrate", help="fit the defect-risk model to backtest reports of your own history")
    c.add_argument("report", nargs="+", help="backtest report JSON(s) to train on")
    c.add_argument("--holdout", action="append", help="evaluate on these reports instead of a time split")
    c.add_argument("--test-share", type=float, default=0.3, help="newest share of each repo held out")
    c.add_argument("--label", choices=["label", "label_file"], default="label",
                   help="label: reverted + line-level SZZ (default); label_file: v6 file-level proxy")
    c.add_argument("--l2", type=float, default=1.0, help="L2 penalty on standardised weights")
    c.add_argument("--format", choices=["text", "json"], default="text")
    c.set_defaults(func=run)
