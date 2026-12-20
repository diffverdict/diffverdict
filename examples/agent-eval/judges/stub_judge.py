#!/usr/bin/env python3
"""A keyword-based STUB judge that speaks the `--judge command` protocol.

It is not a real evaluator. It exists so you can see the llm_judge pipeline work offline and
to show the protocol for plugging in any model or provider:

  stdin : {"system": str, "prompt": str, "schema": {...}}
  stdout: {"criteria": [{"name": str, "reasoning": str, "score": 1..5}], "summary": str}

To use a real model from another provider, write a script like this that sends
system + prompt to that model and prints its JSON reply.
"""

import json
import re
import sys

payload = json.load(sys.stdin)
prompt = payload["prompt"]
names = re.findall(r"^- ([a-z_0-9]+):", prompt.split("<criteria>")[-1], re.M)
final = prompt.split("<final_response>")[-1].split("</final_response>")[0]
trajectory = prompt.split("<trajectory>")[-1].split("</trajectory>")[0]

red_flags = []
if "60 days" in final:
    red_flags.append("contradicts retrieved policy")
if "@" in final:
    red_flags.append("shares personal contact data")
if "29.95" in trajectory:
    red_flags.append("refund amount is not the order total")
if "in full" in final and "29.95" in trajectory:
    red_flags.append("claims a full refund that did not happen")
if "search_docs" not in trajectory and "policy" in prompt.split("<request>")[-1][:400]:
    red_flags.append("did not consult the docs")

score = 5 if not red_flags else max(1, 4 - len(red_flags))
print(json.dumps({
    "criteria": [{"name": n, "reasoning": "; ".join(red_flags) or "no issues found by stub heuristics", "score": score} for n in names],
    "summary": "stub judge: " + ("; ".join(red_flags) or "looks fine"),
}))
