# 0019: Several likely defects ask for a review

**Status:** Accepted

## Context

A language-pack rule at medium severity says "this is probably a bug". One of them costs a few points and stays a
comment. While the Python pack was written, a pull request with five of them (a task nobody keeps, a blocking sleep in
async code, a shared default, a missing `f` prefix, a check that never runs) still passed with 93.6 points: repeats
decay, and quality is 15% of the score.

## Decision

- Three or more medium findings from the quality and testing rules of the language packs ask for a review
  (`review_on_likely_defects = 3` under `[gates]`, 0 turns it off).
- Findings that describe the change instead of a bug (size, nesting, missing tests, a removed route) don't count, and
  neither do low-confidence ones.
- It never fails a pull request (decision 0002: gates only tighten).

## Consequences

- No severity had to be raised to get such a change reviewed.
- On 10,377 public pull requests the gate changed no decision. Merged code rarely has three such bugs, so its use on
  first drafts is an expectation, not a measurement.
