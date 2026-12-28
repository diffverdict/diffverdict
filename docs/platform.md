# DiffVerdict Cloud

DiffVerdict Cloud is the hosted service at [diffverdict.com](https://diffverdict.com), built on the
open-source engine in this repository. It is open:
[create a free account](https://diffverdict.com/app#/signup) to get an API key. The engine, CLI and every
CI integration stay free and work without it; Cloud adds what a team needs once several repositories share one gate:

* **Central policy per project** that a pull request can't loosen (a PR can't edit its own
  `diffverdict.toml` to pass), with waivers that expire.
* **Review history and analytics**: decisions over time, top rules, AI-assisted vs human-written
  changes (from the coding agents a change declares in its commit trailers or PR text).
* **Notifications**: signed webhooks and Slack alerts on FAIL or REVIEW.
* **Badges, share links, an audit log, SSO (OpenID Connect) and TOTP MFA**, and an authenticated
  MCP endpoint for coding agents.

Slack alerts, the audit log and SSO aren't part of the free plan.

## Connecting a CI integration

Every integration in [integrations.md](integrations.md) switches to Cloud when these are set as
secret CI variables:

| Variable | Value |
|---|---|
| `DIFFVERDICT_SERVER` | `https://diffverdict.com` |
| `DIFFVERDICT_API_KEY` | an API key from your organization's settings (`dvk_…`) |
| `DIFFVERDICT_PROJECT` | optional: the project whose policy applies (default: the repository name) |

`diffverdict ci` and `diffverdict review` then send the diff to the service, which applies the project's
policy, records the review and returns the verdict; exit codes are unchanged. `diffverdict init --hosted`
writes the setup for you. CI images without DiffVerdict can fetch the client from the service:

```bash
curl -sSfo diffverdict.pyz "$DIFFVERDICT_SERVER/download/diffverdict.pyz"
python3 diffverdict.pyz ci
```

The REST API reference is at `/docs` on the service.
