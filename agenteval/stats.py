"""Statistics for non-deterministic agents: pass@k, pass^k, confidence intervals, agreement."""

from __future__ import annotations

import math
import random
from collections import Counter
from math import comb
from statistics import NormalDist
from typing import Sequence


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimate of P(at least one of k samples passes), given c passes in n trials.

    From the HumanEval/Codex paper. Answers "can the agent do it at all if we retry?".
    """
    if k > n:
        k = n
    if n == 0:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """Estimate of P(all k samples pass) - tau-bench's pass^k reliability metric.

    Answers "will it work every time a customer asks?". Drops fast for flaky agents.
    """
    if k > n:
        k = n
    if n == 0 or k == 0:
        return 0.0
    return comb(c, k) / comb(n, k)


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a pass rate (well-behaved for small n and 0%/100%)."""
    if n == 0:
        return (0.0, 0.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def bootstrap_ci(values: Sequence[float], iters: int = 2000, alpha: float = 0.05, seed: int = 0) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(n)) / n for _ in range(iters))
    lo = means[int(alpha / 2 * iters)]
    hi = means[min(iters - 1, int((1 - alpha / 2) * iters))]
    return (lo, hi)


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stdev(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


def cohen_kappa(a: Sequence, b: Sequence) -> float:
    """Agreement between two raters beyond chance (1 = perfect, 0 = chance level)."""
    if len(a) != len(b) or not a:
        raise ValueError("need two equal-length, non-empty label lists")
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb.get(k, 0) for k in ca) / (n * n)
    if pe == 1:
        return 1.0
    return (po - pe) / (1 - pe)


def _ranks(xs: Sequence[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for t in range(i, j + 1):
            ranks[order[t]] = avg
        i = j + 1
    return ranks


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or len(a) < 2:
        return float("nan")
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = mean(ra), mean(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = math.sqrt(sum((x - ma) ** 2 for x in ra))
    vb = math.sqrt(sum((y - mb) ** 2 for y in rb))
    return cov / (va * vb) if va and vb else float("nan")


# ---------------------------------------------------------------- exact intervals

def _binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson(successes: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact (Clopper-Pearson) interval for a pass rate. Conservative: covers at least 1 - alpha.

    Solved by bisection on the binomial CDF, so it needs no scipy.
    """
    if n == 0:
        return (0.0, 0.0)

    def solve(f, lo=0.0, hi=1.0) -> float:  # f is decreasing in p; find f(p) = target crossing
        for _ in range(60):
            mid = (lo + hi) / 2
            if f(mid):
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    lower = 0.0 if successes == 0 else solve(lambda p: 1 - _binom_cdf(successes - 1, n, p) < alpha / 2)
    upper = 1.0 if successes == n else solve(lambda p: _binom_cdf(successes, n, p) > alpha / 2)
    return (lower, upper)


# ---------------------------------------------------------------- comparing two runs

def _hypergeom_pmf(n_total: int, n_success: int, n_draw: int) -> dict[int, float]:
    """Distribution of successes in a draw of n_draw from n_total items holding n_success successes."""
    denom = comb(n_total, n_draw)
    lo, hi = max(0, n_draw - (n_total - n_success)), min(n_draw, n_success)
    return {x: comb(n_success, x) * comb(n_total - n_success, n_draw - x) / denom for x in range(lo, hi + 1)}


def stratified_exact_test(strata: Sequence[tuple[int, int, int, int]]) -> tuple[float, float]:
    """Exact conditional test that run B has a lower (or higher) pass rate than run A, stratified by task.

    ``strata`` holds one tuple per task: (passes_a, trials_a, passes_b, trials_b). Within each task
    the pass/fail totals are held fixed and, under "no difference", the passes are spread over the
    two runs at random (a hypergeometric draw). The statistic is the total number of passes in B;
    its exact null distribution is the convolution of the per-task hypergeometrics. This is the
    exact form of the Cochran-Mantel-Haenszel test: with one task it is Fisher's exact test, and
    with one trial per run it is close to an exact McNemar test on the discordant tasks.

    Returns (p_lower, p_higher): one-sided p-values for "B is worse" and "B is better".
    """
    dist = {0: 1.0}
    observed = 0
    for ca, na, cb, nb in strata:
        observed += cb
        pmf = _hypergeom_pmf(na + nb, ca + cb, nb)
        new: dict[int, float] = {}
        for s, ps in dist.items():
            for x, px in pmf.items():
                new[s + x] = new.get(s + x, 0.0) + ps * px
        dist = new
    p_lower = sum(p for s, p in dist.items() if s <= observed)
    p_higher = sum(p for s, p in dist.items() if s >= observed)
    return (min(1.0, p_lower), min(1.0, p_higher))


def fisher_exact_lower(ca: int, na: int, cb: int, nb: int) -> float:
    """One-sided Fisher exact p-value that B's pass rate is lower than A's (one task)."""
    return stratified_exact_test([(ca, na, cb, nb)])[0]


def holm(pvalues: Sequence[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values (controls the chance of any false alarm across tasks)."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def paired_bootstrap_diff(strata: Sequence[tuple[int, int, int, int]], iters: int = 2000, alpha: float = 0.05,
                          seed: int = 0) -> tuple[float, float]:
    """CI for the mean per-task pass-rate difference (B - A).

    Two-stage bootstrap: resample tasks (the paired unit), then re-draw each run's trials from its
    observed per-task rate, so both task sampling and trial noise are reflected.
    """
    if not strata:
        return (0.0, 0.0)
    rng = random.Random(seed)
    t = len(strata)
    diffs = []
    for _ in range(iters):
        total = 0.0
        for _ in range(t):
            ca, na, cb, nb = strata[rng.randrange(t)]
            pa, pb = ca / na, cb / nb
            total += sum(rng.random() < pb for _ in range(nb)) / nb - sum(rng.random() < pa for _ in range(na)) / na
        diffs.append(total / t)
    diffs.sort()
    return (diffs[int(alpha / 2 * iters)], diffs[min(iters - 1, int((1 - alpha / 2) * iters))])


# ---------------------------------------------------------------- power: how many trials do I need?

def _z(q: float) -> float:
    return NormalDist().inv_cdf(q)


def _smoothed_var(passes: int, trials: int) -> float:
    """Bernoulli variance with a +0.5/+1 smoothing so 0/n and n/n tasks don't claim zero noise."""
    p = (passes + 0.5) / (trials + 1)
    return p * (1 - p)


def minimum_detectable_effect(task_counts: Sequence[tuple[int, int]], trials_new: int | None = None,
                              alpha: float = 0.05, power: float = 0.8) -> float:
    """Smallest drop in mean task pass rate a same-tasks comparison can reliably detect.

    ``task_counts`` holds (passes, trials) per task for the run you have. The comparison is paired
    by task (the same tasks in both runs), so task difficulty cancels and only trial-to-trial noise
    remains: Var(diff_t) = v_t / n_a + v_t / n_b. One-sided test at ``alpha`` with ``power``.
    """
    if not task_counts:
        return 1.0
    t = len(task_counts)
    var = sum(_smoothed_var(c, n) * (1 / n + 1 / (trials_new or n)) for c, n in task_counts)
    return min(1.0, (_z(1 - alpha) + _z(power)) * math.sqrt(var) / t)


def trials_needed(task_counts: Sequence[tuple[int, int]] | None = None, mde: float = 0.1, alpha: float = 0.05,
                  power: float = 0.8, n_tasks: int | None = None, pass_rate: float | None = None) -> int:
    """Trials per task (in each run) needed to detect a drop of ``mde`` in mean task pass rate.

    Either give observed ``task_counts`` [(passes, trials), ...], or plan ahead with ``n_tasks`` and
    an expected ``pass_rate``. Assumes a paired comparison over the same tasks.
    """
    if mde <= 0:
        raise ValueError("mde must be > 0")
    zz = (_z(1 - alpha) + _z(power)) ** 2
    if task_counts:
        t = len(task_counts)
        vsum = sum(_smoothed_var(c, n) for c, n in task_counts)
    else:
        if not n_tasks or pass_rate is None:
            raise ValueError("give task_counts, or n_tasks and pass_rate")
        t, p = n_tasks, min(max(pass_rate, 0.02), 0.98)
        vsum = t * p * (1 - p)
    return max(1, math.ceil(2 * zz * vsum / (t * t * mde * mde)))


# ---------------------------------------------------------------- reliability across trials

def outcome_consistency(rates: Sequence[float]) -> float:
    """Mean of (2p - 1)^2 over tasks: 1 = every task always passes or always fails, 0 = coin flips.

    Rabanser et al. 2026, "Towards a Science of AI Agent Reliability".
    """
    return mean([(2 * p - 1) ** 2 for p in rates]) if rates else 0.0


def coefficient_of_variation(values: Sequence[float]) -> float | None:
    vals = [v for v in values if v is not None]
    if len(vals) < 2 or mean(vals) == 0:
        return None
    return stdev(vals) / mean(vals)


def pareto_frontier(points: Sequence[tuple[float, float]]) -> list[int]:
    """Indices of points not dominated on (cost: lower is better, quality: higher is better)."""
    keep = []
    for i, (ci, qi) in enumerate(points):
        dominated = any((cj <= ci and qj >= qi) and (cj < ci or qj > qi) for j, (cj, qj) in enumerate(points) if j != i)
        if not dominated:
            keep.append(i)
    return sorted(keep, key=lambda i: points[i][0])
