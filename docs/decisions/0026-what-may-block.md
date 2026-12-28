# 0026: Minified files, test keys and values that are no credentials don't block

**Status:** Accepted

## Context

In the December 2026 panel (decision 0023) the gate would have stopped 98 of 7,069 merged commits, and 8 of those went
wrong later. Reading the line behind each one showed that nearly all were wrong: 37 were matches inside one-line minified
bundles or `node_modules/`, the others mostly translated sentences read as passwords, `PLACEHOLDER...` values, lock files,
private key headers with nothing in them, and throwaway keys in tests.

## Decision

- In minified and installed files (`*.min.js`, `node_modules/`) code rules report at most a medium finding. Secrets still block
  there. `dist/`, `build/` and `vendor/` are not included: people write code in folders with those names.
- A private key in test code or on a Markdown page asks for a review instead of blocking, like every other token in tests. A header
  with no key after it is not reported. A key anywhere else blocks.
- A value that points at a secret (`$DB_PASSWORD`, `urn:k8s:secret:...`), says it is a placeholder, or is mostly non-Latin
  text is not a credential. A label in a translation file blocks only if it contains a digit.
- A password that repeats the user name, on localhost or a host without a dot, is a development login: medium.
- An index or table name in a schema statement, and "feel free to adjust" in a comment, ask for a review.
- `tests/test_false_blocks.py` keeps each of these next to the dangerous line that looks like it.

## Consequences

- **The gate is looser on purpose.** What it no longer blocks: a real key committed under a test folder (review), an injection
  written straight into a minified file (medium), `admin:admin` on a host without a dot (medium).
- The panel repositories were read to make this change, so their new numbers are not a blind score.
