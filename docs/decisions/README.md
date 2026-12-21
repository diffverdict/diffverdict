# Decision records

The project's long-term memory. Each file records one decision: the context, what was decided, and
what it costs. Read the relevant record before changing something it covers. If you want to reverse a
decision, write a new record that supersedes the old one; don't edit history.

| # | Decision | Status |
|---|---|---|
| [0001](0001-standard-library-only.md) | Standard library only | Accepted |
| [0002](0002-gates-only-tighten.md) | Gates may only make a decision stricter | Accepted |
| [0003](0003-measurements-are-history.md) | Measurements are history; holdouts are written blind | Accepted |
| [0005](0005-rename-to-diffverdict.md) | Rename MergeGuard to DiffVerdict | Accepted |
| [0006](0006-ci-config-from-base.md) | CI reads the gate's configuration from the base branch | Accepted |
| [0007](0007-verdict-actions.md) | The verdict may drive actions (approve, route, label), but never changes | Accepted |
| [0008](0008-rule-modes-and-observe.md) | Rule modes (monitor/comment/block) and observe mode, only by explicit configuration | Accepted |
| [0013](0013-iac-examples-review-not-block.md) | IaC example configurations are reviewed, never blocked | Accepted |

## Writing a new record

Copy the shape of an existing one, number it next, keep it under a page, and add it to the table.
Write it in the same pull request as the change it explains.
