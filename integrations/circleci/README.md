# DiffVerdict for CircleCI

A **diffverdict** job on every pull request build: it fails on FAIL, puts the result in the **Tests** tab,
stores the full report as an artifact and (with a forge token) comments on the pull request. Works with
projects on GitHub, GitLab and Bitbucket.

<p align="center"><img src="../../docs/images/flow-circleci.svg" alt="Open a PR, the diffverdict job runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 10 minutes. **You need:** admin rights on the CircleCI project. **No account needed.**

## Set it up

### 1. Add the job

If you have no `.circleci/config.yml`, this is the whole file (replace `main` if your default branch is
named differently):

```yaml
version: 2.1

jobs:
  diffverdict:
    docker:
      - image: cimg/python:3.12
    steps:
      - checkout
      - run:
          name: DiffVerdict
          command: |
            python3 -m pip install --quiet --disable-pip-version-check "${DIFFVERDICT_SOURCE:-git+https://github.com/diffverdict/diffverdict.git@v7.11.0}"
            git fetch --no-tags origin "+refs/heads/main:refs/remotes/origin/main" || true
            mkdir -p diffverdict-report/junit
            diffverdict ci --platform circleci --base-branch main --fail-on fail \
              --markdown diffverdict-report/diffverdict.md --junit diffverdict-report/junit/diffverdict.xml
      - store_test_results:
          path: diffverdict-report/junit
      - store_artifacts:
          path: diffverdict-report

workflows:
  pr:
    jobs:
      - diffverdict:
          filters: { branches: { ignore: main } }
```

With an existing config, add the job under `jobs:` and the entry under `workflows:`.
`diffverdict init` writes this (with your default branch filled in), or prints the parts to paste.

### 2. Build pull requests only

**Project Settings → Advanced →** turn on **Only build pull requests**, so the job runs for PRs rather
than every branch push.

### 3. Add a forge token (recommended)

CircleCI doesn't tell jobs which branch a PR targets, nor its title and description. With a token,
DiffVerdict reads them from your Git host and posts one PR comment. **Project Settings → Environment
Variables → Add Environment Variable** (or an organization **context**):

| Git host | Variable | Token needs |
|---|---|---|
| GitHub | `DIFFVERDICT_GITHUB_TOKEN` | pull requests: read and write |
| GitLab | `DIFFVERDICT_GITLAB_TOKEN` | scope `api`, role Reporter |
| Bitbucket | `DIFFVERDICT_BITBUCKET_TOKEN` | Pull requests: Write |

Without it, the job compares against `--base-branch` and uses the head commit's message.

### 4. Open a pull request, then make the check required

Commit, push a branch and open a pull request: the **diffverdict** job runs. Then require that status
check in your Git host's branch rules so a FAIL blocks the merge.

## Check it worked

The pull request shows a **ci/circleci: diffverdict** check, red on FAIL. The job's **Tests** tab has
the result and **Artifacts** has `diffverdict.md`. With a token: one comment on the PR, edited on later
pushes.

## Options

* `--fail-on review` fails the job on REVIEW too; `--fail-on never` reports only.
* `--config ci/diffverdict.toml`: a config elsewhere. By default `diffverdict.toml` at the repository root,
  read from the base branch ([reference](../../diffverdict.toml)).
* `DIFFVERDICT_SOURCE`: install from another pip spec.

**The orb.** [orb.yml](orb.yml) in this folder wraps the same job as `diffverdict/review` with
parameters (`base-branch`, `fail-on`, `source`, …). It isn't in CircleCI's public registry: publish it under
your own namespace (`circleci orb publish integrations/circleci/orb.yml <namespace>/diffverdict@7.11.0`) or
paste it inline under `orbs:`. The plain job above needs neither.

## Troubleshooting

| Symptom | Fix |
|---|---|
| The job reviews the wrong base | Set `--base-branch` to the branch PRs target, or add a forge token (step 3). |
| "base not found" | The `git fetch` line for the base branch is missing. |
| No comment | Add the forge token for your Git host (step 3). |
| Job runs on every push | Turn on **Only build pull requests** (step 2). |

## DiffVerdict Cloud (optional)

Add `DIFFVERDICT_SERVER` and `DIFFVERDICT_API_KEY` as project environment variables or in a context;
CircleCI passes them to the job. See [docs/platform.md](../../docs/platform.md).

More: [docs/integrations.md#circleci](../../docs/integrations.md#circleci) · [how DiffVerdict decides](../../docs/how-it-works.md)
