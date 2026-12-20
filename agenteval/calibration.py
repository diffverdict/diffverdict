"""How far can the LLM judge be trusted? Agreement with human labels, chance-corrected.

Every major guide (Anthropic, OpenAI, Microsoft, the 2026 judge-bias literature) says the same:
calibrate model graders against human labels before gating on them, and keep re-checking. This
module measures:

* pass/fail agreement and **Cohen's kappa** (agreement beyond chance) with a bootstrap CI;
* the confusion matrix, i.e. whether the judge is **lenient** (passes what humans fail) or strict;
* **Spearman** rank correlation of the raw scores and the mean judge-minus-human **bias**;
* **verbosity bias**: whether the judge over-scores longer answers relative to humans
  (rank correlation between response length and judge-minus-human error);
* the largest disagreements, which are the transcripts to read before fixing the rubric.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .stats import cohen_kappa, mean, spearman


def kappa_label(k: float) -> str:
    """Landis & Koch (1977) bands."""
    if k != k:  # nan
        return "undefined"
    for bound, label in ((0.8, "near-perfect"), (0.6, "substantial"), (0.4, "moderate"), (0.2, "fair"), (0.0, "slight")):
        if k > bound:
            return label
    return "no better than chance"


def _output_length(trial: dict[str, Any]) -> int | None:
    p = trial.get("trace_path")
    if not p or not Path(p).exists():
        return None
    try:
        return len(json.loads(Path(p).read_text()).get("final_output") or "")
    except (OSError, ValueError):
        return None


def calibrate(results: dict[str, Any], labels: dict[tuple[str, int, str], float], human_grader: str = "human",
              threshold: float = 0.5, min_kappa: float = 0.6, judge_grader: str | None = None,
              iters: int = 1000) -> dict[str, Any]:
    pairs = []
    for tr in results["trials"]:
        for g in tr["grades"]:
            if g["type"] != "llm_judge" or g["score"] is None:
                continue
            if judge_grader and g["grader"] != judge_grader:
                continue
            h = labels.get((tr["task_id"], tr["trial"], human_grader))
            if h is not None:
                pairs.append({"task_id": tr["task_id"], "trial": tr["trial"], "judge": g["score"], "human": h,
                              "length": _output_length(tr)})
    out: dict[str, Any] = {"pairs": len(pairs), "threshold": threshold, "min_kappa": min_kappa}
    if len(pairs) < 2:
        out["error"] = f"need at least 2 trials with both a judge score and a human label; found {len(pairs)}"
        return out
    j = [p["judge"] for p in pairs]
    h = [p["human"] for p in pairs]
    jb = [x >= threshold for x in j]
    hb = [x >= threshold for x in h]
    kappa = cohen_kappa(jb, hb)
    rng = random.Random(0)
    boots = []
    for _ in range(iters):
        idx = [rng.randrange(len(pairs)) for _ in pairs]
        try:
            boots.append(cohen_kappa([jb[i] for i in idx], [hb[i] for i in idx]))
        except (ValueError, ZeroDivisionError):
            continue
    boots.sort()
    ci = [round(boots[int(0.025 * len(boots))], 3), round(boots[min(len(boots) - 1, int(0.975 * len(boots)))], 3)] if boots else None
    tp = sum(a and b for a, b in zip(jb, hb))
    fp = sum(a and not b for a, b in zip(jb, hb))
    fn = sum(b and not a for a, b in zip(jb, hb))
    tn = sum(not a and not b for a, b in zip(jb, hb))
    with_len = [p for p in pairs if p["length"] is not None]
    verbosity = spearman([p["length"] for p in with_len], [p["judge"] - p["human"] for p in with_len]) if len(with_len) >= 5 else None
    out.update(
        agreement=round(mean([a == b for a, b in zip(jb, hb)]), 4),
        kappa=round(kappa, 4), kappa_ci95=ci, kappa_label=kappa_label(kappa),
        confusion={"judge_pass_human_pass": tp, "judge_pass_human_fail": fp, "judge_fail_human_pass": fn,
                   "judge_fail_human_fail": tn},
        judge_precision=round(tp / (tp + fp), 4) if tp + fp else None,  # of judge passes, share humans agree with
        judge_recall=round(tp / (tp + fn), 4) if tp + fn else None,  # of human passes, share the judge found
        spearman=None if spearman(j, h) != spearman(j, h) else round(spearman(j, h), 4),
        bias=round(mean([a - b for a, b in zip(j, h)]), 4),
        verbosity_bias=None if verbosity is None or verbosity != verbosity else round(verbosity, 4),
        disagreements=sorted(({k: p[k] for k in ("task_id", "trial", "judge", "human")} for p in pairs),
                             key=lambda p: -abs(p["judge"] - p["human"]))[:5],
    )
    out["trusted"] = kappa >= min_kappa
    advice = []
    if not out["trusted"]:
        advice.append(f"kappa {kappa:.2f} is below {min_kappa}: do not gate on this judge yet; read the "
                      "disagreements and tighten the rubric")
    if fp > fn and fp >= 2:
        advice.append("the judge is lenient (passes trials humans fail): make criteria stricter or ask for evidence")
    if fn > fp and fn >= 2:
        advice.append("the judge is strict (fails trials humans pass): check it is not penalising valid alternatives")
    if out["verbosity_bias"] is not None and out["verbosity_bias"] > 0.3:
        advice.append("the judge over-scores longer answers relative to humans (verbosity bias): tell it length is not quality")
    if len(pairs) < 30:
        advice.append(f"only {len(pairs)} labelled pairs: label at least 30-50 for a stable kappa")
    out["advice"] = advice
    return out


def format_calibration(c: dict[str, Any]) -> str:
    if "error" in c:
        return c["error"]
    cm = c["confusion"]
    ci = f"  95% CI [{c['kappa_ci95'][0]:.2f}, {c['kappa_ci95'][1]:.2f}]" if c.get("kappa_ci95") else ""
    lines = [
        f"pairs: {c['pairs']}",
        f"pass/fail agreement:  {c['agreement'] * 100:.1f}%",
        f"Cohen's kappa:        {c['kappa']:.3f}{ci}  ({c['kappa_label']}; >0.6 substantial, >0.8 near-perfect)",
        f"Spearman correlation: {c['spearman'] if c['spearman'] is not None else 'n/a'}",
        f"mean judge - human:   {c['bias']:+.3f}  (positive = judge is lenient)",
        "confusion (judge vs human):  "
        f"both pass {cm['judge_pass_human_pass']} · judge pass/human fail {cm['judge_pass_human_fail']} · "
        f"judge fail/human pass {cm['judge_fail_human_pass']} · both fail {cm['judge_fail_human_fail']}",
    ]
    if c.get("verbosity_bias") is not None:
        lines.append(f"verbosity bias:       {c['verbosity_bias']:+.3f}  (rank corr. of answer length with judge error)")
    lines.append(f"verdict:              {'judge can be trusted' if c['trusted'] else 'DO NOT TRUST the judge yet'} "
                 f"(min kappa {c['min_kappa']})")
    lines.append("largest disagreements (read these transcripts and fix the rubric):")
    for d in c["disagreements"]:
        lines.append(f"  {d['task_id']} t{d['trial']}: judge {d['judge']:.2f} vs human {d['human']:.2f}")
    for a in c["advice"]:
        lines.append(f"  - {a}")
    return "\n".join(lines)
