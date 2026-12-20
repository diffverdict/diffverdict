# 0007: The verdict may drive actions, but never changes

**Status:** Accepted

## Context

Competitors in 2026 (Claude Approvals, Cursor's approval agent, CodeRabbit, gitStream, Mergify) approve
low-risk pull requests and route risky ones to the right people. A gate that only comments leaves that work
to a human, so "reviewer time saved" stays a dashboard estimate. Approving is also the most dangerous thing
DiffVerdict could do: a wrong approval merges code nobody read.

## Decision

`diffverdict ci` gets opt-in actions (`[actions]` in `diffverdict.toml`, or `--approve`,
`--request-reviewers`, `--labels`), planned in `diffverdict/actions.py`:

- **Approve** only a PASS, at or below `approve_max_risk` (default `low`), touching no path in
  `never_approve_paths` (CI files, CODEOWNERS, the gate's own config), and, where the forge reports it
  (GitHub), from an owner, member or collaborator. A run that doesn't qualify withdraws DiffVerdict's own
  earlier approval, so an approval never outlives the commit it was given for.
- **Request reviewers** on REVIEW: the CODEOWNERS of the changed files plus `[actions.route]` owners.
- **Label** decision, risk and size under the `diffverdict/` prefix; other labels are untouched.

Actions read the configuration and CODEOWNERS from the base branch (decision 0006), so a pull request can't
switch on its own approval or pick its own reviewers. They never alter the decision or the exit code, and a
failed API call is a warning. Observe mode (`[gates] mode = "observe"`) labels but never approves or routes.

## Consequences

- An approval satisfies branch protection only if the repository counts the bot's review; on GitHub the
  repository must also allow Actions to approve pull requests. That stays the owner's choice.
- Approval works on GitHub, Gitea/Forgejo, GitLab and Bitbucket; reviewer requests on GitHub, Gitea and
  GitLab; labels on GitHub and GitLab. Other forges get a warning, not a silent no-op.
- `approve_max_risk` above `low` is allowed but documented as a deliberate loosening, in the spirit of 0002.
