# 0029: A REVIEW says what it asks for

**Status:** Accepted

## Context

On 7,786 public pull requests, REVIEW was the answer to 23%. In about a quarter of those no finding decided: the defect-risk
estimate did. The comment then listed findings under "What cost the most points", and `--format agent` said "fix the findings, then run
again", although no fix could change the answer. Of 42 REVIEW comments read by one reader (an AI agent), 10 led with something that didn't
decide, and 76% of all REVIEW comments gave the same reason twice.

## Decision

A REVIEW is one of three kinds (`reporters.review_kind`), said first in the comment, the terminal and the agent format:

- **To fix:** a finding the author can settle decides, or the score, a weak pillar or several likely defects do.
- **For a person to decide:** only findings marked `Who: human` in `rules.md` decide.
- **Nothing to fix, read closely:** only the defect-risk estimate decides. The text gives the measured share (188 of 859 such commits needed
  a later fix, 387 of 7,069 overall) instead of the raw estimate, which runs high. With another threshold or model the share is left out.

The comment gives reasons in plain words and once. `reasons` in JSON keeps its wording, because pages and scripts read it.

## Consequences

- No verdict changes. The share must be measured again when the model or the default threshold changes.
- Someone may skip a review that has nothing to fix. That is why it says how often such changes went wrong.
