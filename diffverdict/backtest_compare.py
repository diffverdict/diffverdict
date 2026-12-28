"""Compare two `diffverdict backtest` reports change by change, so a rule or setting shows its real-history cost.

The worst flips come first. A newly failed change whose outcome label is clean is a false block on real code.
A newly passed change that was later reverted or fixed is a miss.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

STRICT = {"pass": 0, "review": 1, "fail": 2}


def key(pr: dict) -> str:
    # advisories all have number 0, so the URL (unique per PR / advisory) is the real identity
    return pr.get("url") or pr.get("sha") or f"{pr.get('repo', '?')}#{pr.get('number', '?')}"


def short(pr: dict) -> str:
    url = pr.get("url") or ""
    if "/advisories/" in url:
        return url.rsplit("/", 1)[-1]
    return f"{pr.get('repo', '?')}#{pr['number']}" if pr.get("number") else f"{pr.get('repo', '?')}@{pr.get('sha', '?')}"


def by_key(rows: list[dict]) -> dict[str, dict]:
    return {key(p): p for p in rows}


def load(path: str) -> dict[str, dict]:
    with open(path, encoding="utf-8") as f:
        return by_key(json.load(f).get("prs", []))


def severity(old: dict, new: dict) -> tuple[int, str]:
    """(rank, label): lower rank = worse. Uses the outcome label: clean, bad (anything else), or none."""
    o, n = old["decision"], new["decision"]
    label = new.get("label")
    if not label:   # censored / not enough history to tell
        return 6, "stricter (unlabelled)" if STRICT[n] > STRICT[o] else "looser (unlabelled)"
    clean = label == "clean"
    if n == "fail" and clean:
        return 0, "NEW FALSE BLOCK (clean PR now fails)"
    if n == "pass" and not clean and STRICT[o] > 0:
        return 1, "NEW MISS (bad PR now passes)"
    if STRICT[n] > STRICT[o]:
        return 2 if clean else 4, "stricter" + (" on a clean PR" if clean else " on a bad PR (good)")
    return 3 if not clean else 5, "looser" + (" on a bad PR" if not clean else " on a clean PR (good)")


def print_diff(old: dict[str, dict], new: dict[str, dict], show_all: bool = False, titles: bool = True) -> int:
    """Every changed verdict between two runs over the same changes. Returns 1 when they share none."""
    common = sorted(set(old) & set(new))
    if not common:
        print("No PRs in common: were both reports run on the same repositories and --limit?", file=sys.stderr)
        return 1

    trans = Counter((old[k]["decision"], new[k]["decision"]) for k in common)
    flips = []
    for k in common:
        o, n = old[k], new[k]
        if o["decision"] != n["decision"]:
            rank, label = severity(o, n)
            flips.append((rank, k, o, n, label))
    flips.sort(key=lambda t: (t[0], t[1]))

    print(f"PRs compared: {len(common)}  (only in old: {len(set(old) - set(new))}, only in new: {len(set(new) - set(old))})")
    print(f"decision changes: {len(flips)}")
    print("\ntransition matrix (rows = old, cols = new)")
    print(" " * 10 + "".join(f"{d:>9}" for d in STRICT))
    for d in STRICT:
        print(f"{d:>10}" + "".join(f"{trans[(d, e)]:>9}" for e in STRICT))

    summary = Counter(label for *_, label in flips)
    if summary:
        print("\nby kind")
        for label, n in sorted(summary.items(), key=lambda kv: min(r for r, *_, l in flips if l == kv[0])):
            print(f"  {n:4}  {label}")

    shown = flips if show_all else flips[:25]
    if shown:
        print("\nflips (worst first)")
    for _, k, o, n, label in shown:
        title = "" if not titles else f"  {o.get('title', '')[:70]}"
        new_rules = sorted(set(n.get("rules", [])) - set(o.get("rules", [])))
        gone_rules = sorted(set(o.get("rules", [])) - set(n.get("rules", [])))
        rules = (f"  +{','.join(new_rules)}" if new_rules else "") + (f"  -{','.join(gone_rules)}" if gone_rules else "")
        print(f"  {o['decision']:>6} -> {n['decision']:<6} {short(n):<32} [{n.get('label') or '-'}] {label}{rules}{title}")
    if len(flips) > len(shown):
        print(f"  … {len(flips) - len(shown)} more (use --all)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--all", action="store_true", help="list every flip")
    ap.add_argument("--no-titles", action="store_true", help="omit PR titles (private reports)")
    a = ap.parse_args(argv)

    return print_diff(load(a.old), load(a.new), a.all, not a.no_titles)
