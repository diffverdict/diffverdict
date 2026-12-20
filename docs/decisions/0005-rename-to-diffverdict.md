# 0005: Rename MergeGuard to DiffVerdict

**Status:** Accepted (December 2026)

## Context

Before selling the hosted platform, we checked the name. "MergeGuard" was already used by at least
three unrelated pull-request tools (a PR policy engine at mergeguard.dev, a PR conflict detector on
PyPI, and an AI PR reviewer on Product Hunt), and mergeguard.com was registered. Building a brand on
it meant confusion at best and a dispute at worst.

## Decision

Rename the product to **DiffVerdict**. Its .com, .dev, .ai and .io domains were unregistered, a US
trademark search found no conflicting marks, and no product, PyPI or npm package used the name.
It also says what the product does: every diff gets a verdict, PASS, REVIEW or FAIL.

The rename is complete and has no compatibility shims: package, CLI, config file, environment
variables, API key prefix (`dvk_`), cookie, webhook headers, PR comment marker and CI templates all
changed (see `CHANGELOG.md`). There were no external users yet, so a clean break was cheaper than
carrying two names.

## Consequences

- Saved measurements from earlier versions ran under the old name; `benchmark/REPORT.md` notes this.
- The trademark search was a US wordmark search, not legal clearance. File the mark and register the
  domains before launch.
