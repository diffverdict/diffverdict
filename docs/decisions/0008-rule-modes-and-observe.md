# 0008: Rule modes and observe mode loosen only by explicit, visible configuration

**Status:** Accepted

## Context

Teams adopting a gate want to switch it on gradually: watch a rule on real pull requests before it can block,
show some findings as advice only, and run the whole gate for a few weeks without failing anyone's build.
Competing tools offer this (monitor/comment/block per rule; "observe" or "shadow" rollout). Until now the
only per-rule choices were `off` or a new severity, so a team that wanted data on a rule had to keep it
enforcing or lose it entirely, and a team that wanted a trial period had to pass `--fail-on never` in each
pipeline, which also hid the verdict from the platform.

## Decision

- `[rules]` accepts `off | monitor | comment | block | <severity>`.
  - `monitor` drops the finding from the report and records it in `stats.monitored` (rule, severity, location),
    so a rule can be measured before it gates.
  - `comment` keeps the finding visible, tagged advisory (`Finding.mode = "advisory"`), outside the score
    and every gate; SARIF/annotations/Code Quality show it as a note.
  - `block` makes the finding blocking (stricter only).
- `[gates] mode = "observe"` computes and reports the real decision, adds an `[OBSERVE]` reason and a headline,
  and makes every exit code and the Bitbucket report status passing. Verdict actions apply labels only
  (0007).
- Both are configuration, like `off`: in CI they are read from the base branch (0006), and on the platform from
  the project policy, so a pull request can't put itself in observe mode. 0002 still holds: no *gate*
  loosens a decision; the engine treats these exactly as it treats a rule that is off.

## Consequences

- An unknown rule value still raises, so a typo never silently disables a rule.
- Observe mode keeps the decision honest (`decision` is the real verdict), so dashboards and backtests
  measure what enforcing would have done.
