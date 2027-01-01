# DiffVerdict for Bitbucket Pipelines

Gate every pull request on Bitbucket Cloud: a **DiffVerdict** step that fails the build on FAIL, a
**Code Insights** report with a note on each changed line that has a finding, the result in the
**Tests** tab and (with a token) one PR comment that stays up to date.

<p align="center"><img src="../../docs/images/flow-bitbucket.svg" alt="Open a PR, the DiffVerdict step runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 10 minutes. **You need:** admin rights on the repository. **No account needed.**

## Set it up

### 1. Add the step

Bitbucket can't include YAML from another repository, so the step is copied into your
`bitbucket-pipelines.yml`. If you have no such file yet, this is the whole file:

```yaml
definitions:
  steps:
    - step: &diffverdict
        name: DiffVerdict
        image: python:3.12
        clone:
          depth: full     # DiffVerdict diffs base...head, so it needs the history
        script:
          - python3 -m pip install --quiet --disable-pip-version-check "${DIFFVERDICT_SOURCE:-git+https://github.com/diffverdict/diffverdict.git@v7.11.0}"
          - git fetch --no-tags origin "+refs/heads/$BITBUCKET_PR_DESTINATION_BRANCH:refs/remotes/origin/$BITBUCKET_PR_DESTINATION_BRANCH"
          - diffverdict ci --platform bitbucket --fail-on "${DIFFVERDICT_FAIL_ON:-fail}" --markdown diffverdict.md --junit test-results/diffverdict-junit.xml
        artifacts:
          - diffverdict.md
          - test-results/**

pipelines:
  pull-requests:
    '**':
      - step: *diffverdict
```

If you already have a `bitbucket-pipelines.yml`, merge the `definitions: steps:` entry into yours and add
`- step: *diffverdict` under `pipelines: pull-requests:`. `diffverdict init` in your repository writes the
file, or prints the two blocks to paste when the file exists. A fuller version with agent evals and a
vendored copy is [bitbucket-pipelines.yml](bitbucket-pipelines.yml) in this folder.

### 2. Turn on Pipelines

**Repository settings → Pipelines → Settings → Enable Pipelines** (skip if it's already on).

### 3. Open a pull request

Commit, push to a new branch and open a pull request. The build runs the **DiffVerdict** step.

### 4. Make FAIL block the merge

**Repository settings → Merge checks** (Branch restrictions on older UIs) for your main branch: require a
**minimum of 1 successful build**. On Premium, also tick **No failed Code Insights reports**.

### 5. Optional: the PR comment

The Code Insights report needs no token. For the comment (and the PR's real title and description,
which Pipelines doesn't provide):

1. **Repository settings → Access tokens → Create access token** with **Pull requests: Write**. Copy it.
2. **Repository settings → Pipelines → Repository variables**: name `DIFFVERDICT_BITBUCKET_TOKEN`, paste
   the token, tick **Secured**, **Add**. (An Atlassian API token works too:
   also set `DIFFVERDICT_BITBUCKET_USER` to the account's email address. App passwords stopped working in July 2026.)

## Check it worked

* The pull request shows a build with a **DiffVerdict** step: failed on FAIL, passed on REVIEW and PASS
  (REVIEW leaves a warning in the log).
* A **DiffVerdict** Code Insights report on the PR, with annotations on the changed lines.
* The step's **Tests** tab shows the result; `diffverdict.md` is kept as an artifact.
* With the token: one comment from DiffVerdict, edited on later pushes.

## Options

Repository variables:

| Variable | Default | What it does |
|---|---|---|
| `DIFFVERDICT_FAIL_ON` | `fail` | `review` fails the build on REVIEW too; `never` reports only |
| `DIFFVERDICT_SOURCE` | | Install from this pip spec instead (an internal mirror, another tag) |
| `DIFFVERDICT_BITBUCKET_TOKEN` | | The PR comment, and the PR's title and description |

Tune the rules in a `diffverdict.toml` at the repository root ([reference](../../diffverdict.toml)); it
is read from the target branch, so a pull request can't loosen it.

## Troubleshooting

| Symptom | Fix |
|---|---|
| No build on the PR | Pipelines is off (step 2), or the step isn't under `pipelines: pull-requests:`. |
| "base not found" | `clone: depth: full` is missing, or the `git fetch` line was dropped. |
| No comment, log says *no API token* | Add `DIFFVERDICT_BITBUCKET_TOKEN` as a secured variable (step 5). |
| Comment fails with 401/403 | The token needs **Pull requests: Write**; an Atlassian API token also needs `DIFFVERDICT_BITBUCKET_USER`, the account's email address. |
| The PR can still be merged on FAIL | Add the merge check (step 4). |

## DiffVerdict Cloud (optional)

Add `DIFFVERDICT_SERVER` and `DIFFVERDICT_API_KEY` (secured) as repository variables; Pipelines passes them
to the step. See [docs/platform.md](../../docs/platform.md).

More: [docs/integrations.md#bitbucket-pipelines](../../docs/integrations.md#bitbucket-pipelines) ·
[how DiffVerdict decides](../../docs/how-it-works.md)
