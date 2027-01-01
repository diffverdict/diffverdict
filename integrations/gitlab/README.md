# DiffVerdict for GitLab CI

Gate every merge request: a **diffverdict** job that fails the pipeline on FAIL, shows REVIEW as an orange
"passed with warnings", feeds the merge request's **Code Quality** widget and (with a token) posts one MR
note that stays up to date. Works on gitlab.com and self-managed GitLab.

<p align="center"><img src="../../docs/images/flow-gitlab.svg" alt="Open an MR, the diffverdict job runs, DiffVerdict reviews, results on the MR" width="100%"></p>

**Time:** 5 minutes. **You need:** the Maintainer role on the project. **No account needed.**

## Set it up

### 1. Include the template

Add this to your `.gitlab-ci.yml` (create the file if you have none):

```yaml
stages: [test]        # if your file already has stages:, just make sure `test` is in it

include:
  - remote: https://raw.githubusercontent.com/diffverdict/diffverdict/v7.10.0/integrations/gitlab/diffverdict.gitlab-ci.yml
```

If the file already has an `include:` list, add only the `- remote: …` line to it. That's all the
configuration: the job uses `python:3.12`, installs DiffVerdict v7.10.0 from GitHub and runs only in merge
request pipelines. (`diffverdict init` in your repository writes or prints exactly this.)

> **Runners without internet access** (self-managed, locked down): copy this repository to
> `tools/diffverdict` in your project (or a submodule) and use
> `- local: tools/diffverdict/integrations/gitlab/diffverdict.gitlab-ci.yml` instead. The job then uses the
> copy and downloads nothing. Or set `DIFFVERDICT_SOURCE` to a pip spec on your internal mirror.

### 2. Open a merge request

Commit, push to a new branch and open a merge request. The pipeline gets a **diffverdict** job.

### 3. Make FAIL block the merge

**Settings → Merge requests → Merge checks → Pipelines must succeed** → **Save changes**.

### 4. Optional: the MR note

Without a token the job still gates and fills the Code Quality widget; it just doesn't comment.

1. **Settings → Access tokens → Add new token**: role **Reporter**, scope **api**. Copy the token.
2. **Settings → CI/CD → Variables → Add variable**: key `DIFFVERDICT_GITLAB_TOKEN`, the token as value,
   tick **Mask variable**, and *untick* **Protect variable** (merge requests from ordinary branches can't
   read protected variables).

## Check it worked

* The merge request pipeline has a **diffverdict** job: red on FAIL, orange ("passed with warnings") on
  REVIEW, green on PASS.
* The **Code Quality** widget on the merge request lists the findings.
* With the token: one note from DiffVerdict, edited on later pushes.
* The job keeps `diffverdict.md` (the full report) and `gl-code-quality-report.json` as artifacts.

## Options

Set them as CI/CD variables (project settings or the top-level `variables:` of your `.gitlab-ci.yml`):

| Variable | Default | What it does |
|---|---|---|
| `DIFFVERDICT_FAIL_ON` | `review` | `fail`: only FAIL fails the job. `review`: REVIEW makes it orange. `never`: report only |
| `DIFFVERDICT_ARGS` | | Extra flags, e.g. `--config ci/diffverdict.toml` |
| `DIFFVERDICT_SOURCE` | | Install from this pip spec instead (an internal mirror, another tag) |
| `DIFFVERDICT_PATH` | `tools/diffverdict` | Use a vendored copy here if it exists |
| `DIFFVERDICT_AGENT_SUITE`, `DIFFVERDICT_AGENT_CMD` | | Gate changes to an AI agent on its eval suite ([agent-eval-kit](../../docs/agent-eval.md)) |

Tune the rules themselves in a `diffverdict.toml` at the repository root
([reference](../../diffverdict.toml)). It is read from the target branch, so a merge request can't loosen
the rules that judge it.

**Roll it out gently:** `DIFFVERDICT_FAIL_ON=never` for the first weeks, then `fail`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| No diffverdict job | It only runs in merge request pipelines (`merge_request_event`). Check that `test` is in your `stages:`. |
| `Remote file could not be fetched` | Your GitLab can't reach raw.githubusercontent.com: use the vendored `local:` include above. |
| `CI_MERGE_REQUEST_DIFF_BASE_SHA is not set` | The job ran in a branch pipeline. Keep the template's `rules:`; don't override them. |
| No MR note, log says *no API token* | Add `DIFFVERDICT_GITLAB_TOKEN`, unprotected (step 4). |
| Note fails with 403 | The token needs role Reporter or higher and scope `api`. |

`diffverdict doctor` run inside the job (or locally) checks all of this and prints the fix.

## DiffVerdict Cloud (optional)

Add `DIFFVERDICT_SERVER` and `DIFFVERDICT_API_KEY` (masked) as CI/CD variables. GitLab passes them to the
job automatically, so nothing else changes. See [docs/platform.md](../../docs/platform.md).

More: [the template](diffverdict.gitlab-ci.yml) · [docs/integrations.md#gitlab-ci](../../docs/integrations.md#gitlab-ci) ·
[how DiffVerdict decides](../../docs/how-it-works.md)
