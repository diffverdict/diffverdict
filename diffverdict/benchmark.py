"""Benchmark harness: run the engine over a labelled corpus of mock PRs and measure gate quality.

A case is a directory containing `pr.diff` and `meta.json`:
    {"title": "...", "description": "...", "expected": "pass|review|fail",
     "acceptable": ["review", "fail"],   # optional: other decisions we tolerate
     "set": "train|holdout", "notes": "why this label"}
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_config
from .engine import ReviewEngine

LABELS = ("pass", "review", "fail")
# cost of deciding <col> when the truth is <row>; letting a bad PR through is the worst outcome
COST = {
    "fail":   {"pass": 10, "review": 2, "fail": 0},
    "review": {"pass": 4,  "review": 0, "fail": 1},
    "pass":   {"pass": 0,  "review": 1, "fail": 3},
}


def default_cases_dir() -> str | None:
    env = os.environ.get("DIFFVERDICT_CASES")
    if env and os.path.isdir(env):
        return env
    here = Path(__file__).resolve().parent.parent / "benchmark" / "cases"
    return str(here) if here.is_dir() else None


def load_cases(directory: str) -> list[dict[str, Any]]:
    cases = []
    for d in sorted(Path(directory).iterdir()):
        if not (d / "pr.diff").exists():
            continue
        meta = json.loads((d / "meta.json").read_text())
        meta.setdefault("set", "train")
        meta.setdefault("acceptable", [])
        meta["id"] = d.name
        meta["diff"] = (d / "pr.diff").read_text()
        cases.append(meta)
    return cases


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {"n": 0}
    cm = {t: {p: 0 for p in LABELS} for t in LABELS}
    for r in rows:
        cm[r["expected"]][r["decision"]] += 1
    exp_fail = sum(cm["fail"].values())
    got_fail = sum(cm[t]["fail"] for t in LABELS)
    tp = cm["fail"]["fail"]
    exact = sum(cm[t][t] for t in LABELS)
    tolerated = sum(1 for r in rows if r["ok"])
    cost = sum(COST[r["expected"]][r["decision"]] for r in rows)
    return {
        "n": n,
        "exact_accuracy": round(exact / n, 3),
        "tolerant_accuracy": round(tolerated / n, 3),
        "block_recall": round(tp / exp_fail, 3) if exp_fail else None,
        "block_precision": round(tp / got_fail, 3) if got_fail else None,
        "false_pass": cm["fail"]["pass"],            # dangerous PR auto-approved
        "false_block": cm["pass"]["fail"],           # good PR blocked
        "cost": cost,
        "cost_per_case": round(cost / n, 2),
        "confusion": cm,
    }


def evaluate(cases: list[dict[str, Any]], engine: ReviewEngine) -> dict[str, Any]:
    rows = []
    for c in cases:
        rep = engine.review_diff(c["diff"], title=c.get("title", ""), description=c.get("description", ""))
        d = rep.decision.value
        top = sorted(rep.findings, key=lambda f: -f.severity.rank)[:4]
        rows.append({
            "id": c["id"], "set": c["set"], "title": c.get("title", ""),
            "expected": c["expected"], "decision": d, "score": round(rep.score, 1),
            "risk": rep.risk_level,
            "ok": d == c["expected"] or d in c["acceptable"],
            "pillars": {p.name: round(p.score) for p in rep.pillars},
            "top_findings": [f"{f.severity.value}:{f.rule}" for f in top],
        })
    sets = sorted({r["set"] for r in rows})
    return {
        "engine_version": __version__,
        "overall": _metrics(rows),
        "by_set": {s: _metrics([r for r in rows if r["set"] == s]) for s in sets},
        "cases": rows,
    }


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.0%}"


def _fmt_metrics(name: str, m: dict[str, Any]) -> str:
    if not m.get("n"):
        return f"{name}: no cases"
    return (f"{name:<8} n={m['n']:<3} exact={_pct(m['exact_accuracy'])}  tolerant={_pct(m['tolerant_accuracy'])}  "
            f"block-recall={_pct(m['block_recall'])}  block-precision={_pct(m['block_precision'])}  "
            f"false-pass={m['false_pass']}  false-block={m['false_block']}  cost={m['cost']}")


def run_benchmark(cases_dir: str | None, config_path: str | None, save: str | None, verbose: bool) -> int:
    cases_dir = cases_dir or default_cases_dir()
    if not cases_dir:
        print("No corpus found (set DIFFVERDICT_CASES or pass --cases).")
        return 2
    engine = ReviewEngine(load_config(config_path))
    res = evaluate(load_cases(cases_dir), engine)
    print(f"\nDiffVerdict benchmark  (engine v{res['engine_version']}, {res['overall']['n']} cases)\n")
    print(f"{'case':<34} {'set':<8} {'expected':<8} {'got':<8} {'score':>6}  risk      top findings")
    print("-" * 120)
    for r in res["cases"]:
        mark = "✓" if r["ok"] else "✗"
        print(f"{mark} {r['id']:<32} {r['set']:<8} {r['expected']:<8} {r['decision']:<8} {r['score']:>6}  "
              f"{r['risk']:<9} {', '.join(r['top_findings'][:3]) if (verbose or not r['ok']) else ''}")
    print("-" * 120)
    print(_fmt_metrics("overall", res["overall"]))
    for s, m in res["by_set"].items():
        print(_fmt_metrics(s, m))
    cm = res["overall"]["confusion"]
    print("\nconfusion (rows = expected, cols = decided)")
    print(f"{'':>10}" + "".join(f"{p:>9}" for p in LABELS))
    for t in LABELS:
        print(f"{t:>10}" + "".join(f"{cm[t][p]:>9}" for p in LABELS))
    if save:
        Path(save).parent.mkdir(parents=True, exist_ok=True)
        Path(save).write_text(json.dumps(res, indent=2))
        print(f"\nsaved → {save}")
    return 0
