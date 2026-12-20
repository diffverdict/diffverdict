# Security policy

DiffVerdict is a security gate, so we take reports seriously.

## Reporting a vulnerability

Report privately through GitHub: open this repository's **Security** tab and choose
**Report a vulnerability**. Don't open a public issue or pull request for a vulnerability.

Include what you found, how to reproduce it, and what an attacker gains. We aim to acknowledge a
report within three working days and to agree a disclosure date with you once a fix is ready.

## In scope

- Gate bypasses: a change DiffVerdict should FAIL that it passes because of a parsing, masking or
  suppression flaw (not just a missing rule; send those as normal issues).
- The CI integrations and the GitHub Action: token leaks in logs or comments, command injection from
  PR titles, descriptions or branch names.
- The web UI and the MCP server: script injection, unauthenticated access to protected endpoints.
- DiffVerdict Cloud (diffverdict.com): use the same private channel.

## Out of scope

Findings that need a malicious repository owner to configure DiffVerdict against themselves, and
false positives or false negatives of individual rules (report those as normal issues).
