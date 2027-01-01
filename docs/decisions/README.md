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
| [0015](0015-related-code-context.md) | The LLM review sees code around the change, found by text search in git | Accepted |
| [0016](0016-inline-ignores.md) | Inline ignore comments count in the author's local review only | Accepted |
| [0017](0017-language-packs.md) | Rules for one language live in a language pack | Accepted |
| [0018](0018-public-api-changes.md) | Breaking a public API asks for a review, unless the author says so | Accepted |
| [0019](0019-several-likely-defects.md) | Several likely defects ask for a review | Accepted |
| [0021](0021-tests-each-language-keeps.md) | Tests count where each language keeps them; `#` is a comment only where the language says so | Accepted |
| [0022](0022-claims-and-the-comment.md) | Claims are checked against the diff; the comment leads with the answer | Accepted |
| [0023](0023-backtest-labels-and-fresh-panels.md) | Backtests give every commit 60 days to go wrong; fresh repositories are named before they are read | Accepted |
| [0024](0024-coverage-of-changed-lines.md) | The user's coverage report shows which changed lines no test ran; it never loosens the gate | Accepted |
| [0025](0025-rules-written-as-paths.md) | "If this changes, that must too", and the paths a task may touch | Accepted |
| [0026](0026-what-may-block.md) | Minified files, test keys and values that are no credentials don't block | Accepted |
| [0028](0028-a-change-does-not-hide-itself.md) | A change can't hide itself, or choose the settings an agent is judged by | Accepted |
| [0029](0029-what-a-review-asks-for.md) | A REVIEW says what it asks for: fix, decide or read closely | Accepted |
| [0030](0030-a-missing-tool-is-no-verdict.md) | A git hook whose DiffVerdict is gone lets the commit through, and says so | Accepted |
| [0032](0032-one-answer-for-agents.md) | Coding agents get the same review from every door, and hooks never pretend to ask | Accepted |
| [0033](0033-user-input-is-followed.md) | HTML sinks block when user input can be followed into them, and examples in tests don't block | Accepted |
| [0034](0034-panel-of-january-2027.md) | 124 repositories to learn from, 14 kept unread to check with | Accepted |
| [0035](0035-correct-before-adding.md) | Correct what is wrong before adding rules, and read more languages | Accepted |
| [0036](0036-languages-most-used-on-github.md) | Languages by how many people push them, and 64 more repositories | Accepted |

## Writing a new record

Copy the shape of an existing one, number it next, keep it under a page, and add it to the table.
Write it in the same pull request as the change it explains.
