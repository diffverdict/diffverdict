# DiffVerdict for Gitea and Forgejo

Gitea and Forgejo Actions run GitHub-style workflows, so they use the same action as GitHub:
[`diffverdict/action`](https://github.com/diffverdict/action). DiffVerdict notices where it runs and posts
the PR comment through the Gitea API. Works on self-hosted Gitea and Forgejo, and on Codeberg.

<p align="center"><img src="../../docs/images/flow-gitea.svg" alt="Open a PR, the action runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 5 minutes. **You need:** Actions enabled on the instance with a runner, and admin rights on the
repository. **No account needed.**

## Set it up

### 1. Add the workflow

Create `.gitea/workflows/diffverdict.yml` (or `.forgejo/workflows/diffverdict.yml` on Forgejo):

```yaml
name: diffverdict
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]   # edited: a new title or description is reviewed too

permissions:
  contents: read
  pull-requests: write    # the PR comment

jobs:
  diffverdict:
    runs-on: ubuntu-latest   # a label your runner has; its image needs python3 (3.11+) and git
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0  # DiffVerdict diffs base...head, so it needs the history
      - uses: https://github.com/diffverdict/action@v7
        with:
          fail-on: fail   # fail | review | never
```

Use the **full URL** in `uses:`. Forgejo looks up short names like `diffverdict/action` on its own action
mirror, which doesn't carry it; the full URL works on Gitea and Forgejo alike. (`diffverdict init --platform gitea`
writes this file.) The action fetches the engine from github.com at run time, so the runner needs
access to it. Runners without internet access: skip the action and run the CLI from a vendored copy
instead, `PYTHONPATH=tools/diffverdict python3 -P -m diffverdict ci --platform github` (it detects Gitea and Forgejo by itself).

### 2. Enable Actions for the repository

**Settings → Repository → Enable Repository Actions** (Gitea) or **Settings → Units → Actions** (Forgejo),
and make sure a runner is registered for the instance, organization or repository.

### 3. Open a pull request

Commit, push to a new branch and open a pull request. The **diffverdict** job runs.

### 4. Make FAIL block the merge

**Settings → Branches →** the protection rule for your main branch **→ Enable status check**, add
**diffverdict**, save.

## Check it worked

The pull request shows the **diffverdict** status, red on FAIL, and one comment from DiffVerdict that is
edited on later pushes. Annotations appear in the job log.

## Options

The same inputs as on GitHub; see the [action's README](https://github.com/diffverdict/action#inputs).
Leave `sarif` off: uploading to code scanning is GitHub-only. The token defaults to the job's
`GITHUB_TOKEN`; set `DIFFVERDICT_GITEA_TOKEN` to comment as another user.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `unable to clone https://data.forgejo.org/diffverdict/action` (or similar) | Use the full URL in `uses:` (step 1). |
| Job waits forever ("no matching runner") | `runs-on` must match a label of one of your runners. |
| `python3: not found` | The runner image has no Python: pick an image with `python3` 3.11+ and `git` (for example `node:20-bookworm` or `catthehacker/ubuntu:act-latest`). |
| No comment | `permissions:` needs `pull-requests: write`, or set `DIFFVERDICT_GITEA_TOKEN`. |

## DiffVerdict Cloud (optional)

Add `DIFFVERDICT_SERVER` (variable) and `DIFFVERDICT_API_KEY` (secret) and pass them as `env:` to the step.
See [docs/platform.md](../../docs/platform.md).

More: [docs/integrations.md#gitea--forgejo](../../docs/integrations.md#gitea--forgejo) ·
[GitHub guide](../github/README.md) · [how DiffVerdict decides](../../docs/how-it-works.md)
