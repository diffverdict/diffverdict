# 0002: Gates may only make a decision stricter

**Status:** Accepted

## Context

A decision comes from a weighted pillar score plus explicit gates (blocking findings, weak pillars,
risk-adjusted thresholds). If a gate could also loosen a decision, a single noisy signal could turn a
FAIL into a PASS, and nobody would notice until something bad merged.

## Decision

In `diffverdict/engine.py`, gates can only move a decision towards FAIL (PASS → REVIEW → FAIL), never
back. Loosening is done only by configuration the repository owner (or the platform's project policy)
chooses explicitly.

`BenchmarkRegressionTests` enforces the outcome: zero false passes, zero false blocks and at least
95% tolerant accuracy on the labelled corpus.

## Consequences

- A false block is fixed by making the rule more precise, not by adding an exception gate.
- Low-confidence heuristics report `confidence="low"` findings instead of blocking.
