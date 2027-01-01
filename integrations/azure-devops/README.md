# DiffVerdict for Azure Pipelines

Gate every pull request in Azure DevOps: a required build that fails on FAIL and finishes
**succeeded with issues** (orange) on REVIEW, findings as build issues linked to file and line, a Tests
tab entry and one PR comment thread that resolves itself once the PR passes. Works with Azure Repos and
with GitHub repositories built in Azure Pipelines.

<p align="center"><img src="../../docs/images/flow-azure.svg" alt="Open a PR, the pipeline runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 10 minutes. **You need:** permission to create pipelines and edit branch policies.
**No account needed.**

## Set it up

### 1. Add the pipeline file

Create `.azure-pipelines/diffverdict.yml`, a small pipeline of its own (your other pipelines stay as they
are):

```yaml
trigger: none
pr:
  branches:
    include: ["*"]

pool:
  vmImage: ubuntu-latest

steps:
  - checkout: self
    fetchDepth: 0         # DiffVerdict diffs base...head, so it needs the history
  - task: UsePythonVersion@0
    inputs:
      versionSpec: "3.12"
  - bash: |
      set -eu
      case "${DIFFVERDICT_GITHUB_TOKEN:-}" in '$('*) unset DIFFVERDICT_GITHUB_TOKEN ;; esac
      python -m pip install --quiet --disable-pip-version-check "${DIFFVERDICT_SOURCE:-git+https://github.com/diffverdict/diffverdict.git@v7.11.0}"
      python -m diffverdict ci --platform azure --fail-on fail \
        --markdown "$AGENT_TEMPDIRECTORY/diffverdict.md" --junit "$AGENT_TEMPDIRECTORY/diffverdict-junit.xml"
    name: diffverdict
    displayName: DiffVerdict
    condition: and(succeeded(), eq(variables['Build.Reason'], 'PullRequest'))
    env:
      SYSTEM_ACCESSTOKEN: $(System.AccessToken)              # the PR thread on Azure Repos
      DIFFVERDICT_GITHUB_TOKEN: $(DIFFVERDICT_GITHUB_TOKEN)  # GitHub repositories only (secret variable)
  - task: PublishTestResults@2
    condition: and(succeededOrFailed(), eq(variables['Build.Reason'], 'PullRequest'))
    inputs:
      testResultsFormat: JUnit
      testResultsFiles: $(Agent.TempDirectory)/diffverdict-junit.xml
      testRunTitle: DiffVerdict
```

`diffverdict init` in your repository writes exactly this file. Push it to your main branch.

### 2. Create the pipeline

**Pipelines → New pipeline →** where your code is **→** your repository **→ Existing Azure Pipelines YAML
file**, pick `/.azure-pipelines/diffverdict.yml`, then **Save** (no need to run it now).

### 3. Run it on every pull request (Azure Repos)

**Repos → Branches →** the **⋯** next to your main branch **→ Branch policies → Build validation → +**.
Choose the pipeline from step 2, set **Policy requirement** to **Required**, **Save**.

*GitHub repository?* The `pr:` trigger in the file starts the build; make the check required in GitHub's
branch rules instead.

### 4. Let it comment

* **Azure Repos:** **Project settings → Repositories →** your repository **→ Security**, select
  **"<project name> Build Service (<organization>)"** and set **Contribute to pull requests** to **Allow**.
* **GitHub repository:** add a secret pipeline variable `DIFFVERDICT_GITHUB_TOKEN` (**Edit → Variables →
  New variable → Keep this value secret**) with a GitHub token that can write PR comments.

## Check it worked

Open a pull request. The build runs: FAIL fails it, REVIEW ends **succeeded with issues**, PASS succeeds.
One DiffVerdict comment thread appears on the PR and is marked **resolved** once the PR passes. Findings
are listed as errors and warnings on the build summary, and DiffVerdict appears in the **Tests** tab.

## Options

* `--fail-on review` (in the `diffverdict ci` line) fails the build on REVIEW too; `--fail-on never`
  reports only.
* `--config ci/diffverdict.toml` uses a config file elsewhere; by default `diffverdict.toml` at the
  repository root, read from the target branch ([reference](../../diffverdict.toml)).
* Pipeline variable `DIFFVERDICT_SOURCE`: install from another pip spec (an internal mirror).
* Later steps can read `$(diffverdict.decision)` and `$(diffverdict.score)`.

**Step template instead of a pipeline.** To add DiffVerdict as steps inside an existing pipeline, use
[diffverdict.yml](diffverdict.yml) in this folder from a vendored copy (`tools/diffverdict`); full
example: [examples/azure-pipelines.yml](../../examples/azure-pipelines.yml). Parameters: `failOn`,
`comment`, `args`, `diffverdictSource`, `diffverdictPath`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| The build doesn't start on PRs (Azure Repos) | Build validation policy is missing (step 3); `pr:` triggers don't apply to Azure Repos. |
| Comment fails with 403 / TF401027 | The Build Service identity lacks **Contribute to pull requests** (step 4). |
| "base not found" | `fetchDepth: 0` is missing from the checkout step. |
| `python: command not found` / old Python | Keep the `UsePythonVersion@0` task; self-hosted agents need Python 3.11+. |
| Agents without internet access | Vendor the repository under `tools/diffverdict` and use the step template, or set `DIFFVERDICT_SOURCE` to an internal feed. |

## DiffVerdict Cloud (optional)

Add `DIFFVERDICT_SERVER` and a secret `DIFFVERDICT_API_KEY` as pipeline variables and map them into the
bash step's `env:` (secret variables are not passed automatically); `diffverdict init --hosted` writes that.
See [docs/platform.md](../../docs/platform.md).

More: [docs/integrations.md#azure-pipelines](../../docs/integrations.md#azure-pipelines) ·
[how DiffVerdict decides](../../docs/how-it-works.md)
