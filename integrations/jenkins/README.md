# DiffVerdict for Jenkins

A shared-library step, `diffverdict()`, for Multibranch Pipelines. FAIL fails the build, REVIEW marks it
**unstable** (yellow), the result shows under **Tests**, the full report is archived, and (with a token)
one comment on the pull request stays up to date. Works with PRs on GitHub, GitLab, Bitbucket and Gitea.

<p align="center"><img src="../../docs/images/flow-jenkins.svg" alt="Open a PR, the diffverdict step runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 15 minutes. **You need:** Jenkins admin rights (once), a **Multibranch Pipeline** job for your
repository, and a Unix agent with `git` and Python 3.11+. **No account needed.**

## Set it up

### 1. Add the library (once per Jenkins)

**Manage Jenkins → System → Global Pipeline Libraries → Add**:

| Field | Value |
|---|---|
| Name | `diffverdict` |
| Default version | `v7.11.0` |
| Retrieval method | **Modern SCM → Git** |
| Project repository | `https://github.com/diffverdict/diffverdict.git` |
| Library Path | `integrations/jenkins/` |

**Save.** (No credentials are needed: the repository is public.)

### 2. Add the stage to your Jenkinsfile

If you have no `Jenkinsfile`, this is the whole file:

```groovy
@Library('diffverdict') _

pipeline {
  agent any
  stages {
    stage('DiffVerdict') {
      when { changeRequest() }
      steps { diffverdict(failOn: 'fail') }
    }
  }
}
```

If you have one, put `@Library('diffverdict') _` on its first line and add the `stage('DiffVerdict')`
block inside your `stages { }`. (`diffverdict init` writes the file, or prints the stage to paste.)

### 3. Open a pull request

Commit, push to a new branch and open a pull request. The Multibranch Pipeline job builds it (scan the
repository if it doesn't appear: **Scan Multibranch Pipeline Now**).

### 4. Make FAIL block the merge

Jenkins reports the build status to your Git host; make that status check required there (GitHub:
**Settings → Rules**, GitLab: **Pipelines must succeed**, Bitbucket: **merge checks**).

### 5. Optional: the PR comment

1. **Manage Jenkins → Credentials →** a store **→ Add Credentials**: kind **Secret text**, the value is a
   token from your Git host that can comment on pull requests. Note the **ID**.
2. In the stage: `diffverdict(failOn: 'fail', tokenCredentialsId: '<that ID>')`.

DiffVerdict picks the right API from the PR's URL (`CHANGE_URL`).

## Check it worked

The pull request build has a **DiffVerdict** stage. FAIL fails the build, REVIEW makes it **unstable**,
PASS passes. The result is under **Tests**, `diffverdict.md` is archived with the build, and with the token
one comment appears on the PR. The step also returns the decision (`'pass'`, `'review'`, `'fail'` or
`'skipped'` outside PR builds), so later stages can use it:

```groovy
script { def verdict = diffverdict(failOn: 'never'); echo "DiffVerdict: ${verdict}" }
```

## Options

All optional, passed as `diffverdict(key: value, …)`:

| Option | Default | What it does |
|---|---|---|
| `failOn` | `'fail'` | `'review'`: REVIEW fails the build too. `'never'`: report only |
| `tokenCredentialsId` | | "Secret text" credential for the PR comment |
| `args` | | Extra flags, e.g. `'--config ci/diffverdict.toml'` |
| `base` | | Base revision for non-PR builds, e.g. `'origin/main'` |
| `source` / `path` | | Install from a pip spec / use a vendored copy (agents without internet) |
| `junit` | `true` | Publish the JUnit report |
| `warningsNg` | `false` | Also record SARIF with the Warnings Next Generation plugin |
| `python` | `'python3'` | The Python 3.11+ interpreter |

Tune the rules in a `diffverdict.toml` at the repository root ([reference](../../diffverdict.toml)).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `No such DSL method 'diffverdict'` | The library isn't configured (step 1), or `@Library('diffverdict') _` is missing from the first line. |
| Stage skipped | `when { changeRequest() }`: it only runs for PR builds. Use a Multibranch Pipeline with PR discovery. |
| "base not found" | Shallow clone: in the job's branch source, **Advanced clone behaviours** → untick **Shallow clone**. |
| `python3: not found` or too old | Install Python 3.11+ on the agent, or pass `python: '/path/to/python3.12'`. |
| Windows agent | Not supported by the step: run it on a Unix agent. |

## DiffVerdict Cloud (optional)

Wrap the call in `withCredentials([string(credentialsId: 'dv-api-key', variable: 'DIFFVERDICT_API_KEY')]) { … }`
and set `DIFFVERDICT_SERVER` under `environment { }`. See [docs/platform.md](../../docs/platform.md).

More: [the step](vars/diffverdict.groovy) · [examples/Jenkinsfile](../../examples/Jenkinsfile) ·
[docs/integrations.md#jenkins](../../docs/integrations.md#jenkins) · [how DiffVerdict decides](../../docs/how-it-works.md)
