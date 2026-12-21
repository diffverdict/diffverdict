# 0013: IaC example configurations are reviewed, never blocked

**Status:** Accepted

## Context

Terraform module repositories ship `examples/` (and, at the top level, `patterns/`) folders that users copy and
that CI applies in throwaway accounts. The Terraform backtest (15 module repositories, 546 PRs,
`benchmark/backtest/terraform-v7_4.json`) failed 16 PRs on v7.4, none for a real problem. Six of them failed on
example content: demo passwords (`"UberSecretPassword"`), `deletion_protection = false` and public subnets in
an example that exists to show exactly those settings. A blocked example PR teaches a module maintainer to
switch the gate off.

## Decision

- `context.is_example(path)` is true under `examples?/` or `samples?/` anywhere, or `patterns/` at the top
  level, unless the path also names a live environment (`prod`, `production`, `live`, `staging`).
- In Terraform, YAML and JSON files under an example path, security findings are capped at **high and
  non-blocking** (REVIEW at most), secrets at **medium**, `SEC-INFRA-WEAKENED` at **low**; RISK-INFRA is low,
  RISK-SENSITIVE and the RISK-TF-* rules don't apply.
- Known credential formats with their own rules (AWS keys, private keys, provider tokens) are untouched: a real
  key in an example still fails.

## Consequences

- An example that opens SSH to the world (terraform-aws-vpc#1261) goes to REVIEW instead of FAIL. A human still
  sees it; it does not stop the merge.
- A team that deploys straight from a folder called `examples/` must rename it or block the rules explicitly
  (`[rules] SEC-OPEN-INGRESS = "block"`). Reversing this needs a new record.
