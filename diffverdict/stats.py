"""Small-sample statistics shared by the backtest and the conversation metrics (standard library only)."""
from __future__ import annotations

from typing import Any, Callable

SIZE_BANDS = (10, 50, 150, 300, 1000)      # changed lines; the last band is open-ended


def size_band(row: dict[str, Any]) -> int:
    churn = (row.get("additions") or 0) + (row.get("deletions") or 0)
    return sum(churn > limit for limit in SIZE_BANDS)


def risk_ratio(rows: list[dict[str, Any]], fired: Callable[[dict[str, Any]], bool],
               bad: Callable[[dict[str, Any]], bool],
               band: Callable[[dict[str, Any]], Any] | None = None) -> float | None:
    """P(bad | fired) / P(bad | not fired); 1.0 means firing says nothing. With `band` it is the
    Mantel-Haenszel ratio over those strata, so "bigger PRs have more of everything" cancels out.

    `lift` divides by the rate over *all* rows, including those that fired. That caps it at 1 / firing rate: a
    pillar firing on two PRs in three can never show more than 1.5, however good it is.
    None when there is nothing to compare (nothing fired, everything fired, or no bad row among the rest)."""
    strata: dict[Any, list[int]] = {}
    for r in rows:
        s = strata.setdefault(band(r) if band else 0, [0, 0, 0, 0])    # bad fired, fired, bad quiet, quiet
        i = 0 if fired(r) else 2
        s[i] += bool(bad(r))
        s[i + 1] += 1
    num = sum(a * n0 / (n1 + n0) for a, n1, _, n0 in strata.values())
    den = sum(c * n1 / (n1 + n0) for _, n1, c, n0 in strata.values())
    return round(num / den, 2) if den else None
