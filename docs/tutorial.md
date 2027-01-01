# Tutorial: add DiffVerdict to your workflow

This guide takes you from nothing to a working pull request gate, one small step at a time. Every
integration has the same shape: **what you need**, **the steps**, **how to check it worked**.

You don't need to read it all. Do [Part 1](#part-1-install-and-try-it-5-minutes) once, then jump to
the integration you use in [Part 2](#part-2-connect-your-tools).

**What DiffVerdict does, in one sentence:** for every pull request it reads the diff, the title and the
description, and gives one of three answers:

| Verdict | Meaning | What happens |
|---|---|---|
| ✅ **PASS** | Safe to merge as far as DiffVerdict can tell | Green check |
| 🟠 **REVIEW** | A person should look before merging | Warning (orange or yellow where the CI has it) |
| ⛔ **FAIL** | Something must be fixed first, e.g. an SQL injection or a leaked secret | Red check; the merge is blocked once the check is required |

Every finding says what is wrong, where, and how to fix it.

---

## Part 1: Install and try it (5 minutes)

**You need:** Python 3.11 or newer (`python3 --version`), git, and a repository with a branch to look at.

**Step 1. Install DiffVerdict.**

```bash
uv tool install diffverdict        # with uv: https://docs.astral.sh/uv/
pipx install diffverdict           # or with pipx
```

This gives you a `diffverdict` command. It has no dependencies. In a virtual environment `pip install diffverdict` works too.
Only want to try it? Put `uvx` in front: `uvx diffverdict review`.

**Step 2. Go to your repository and see what it would have said.**

```bash
cd path/to/your-repo
diffverdict backtest --path .
```

This replays your last changes, on your machine, and answers in plain words: how many would have passed, been sent to review or been
stopped, and which of them were fixed or reverted later. It takes a few seconds to a minute.

**Step 3. Review what you have now.**

```bash
diffverdict review
```

With no options it reviews everything that isn't on your main branch yet: your commits, your uncommitted
changes and your new files. The `Scope` line of the report says exactly what was compared. Use
`--base develop` for another main branch, or `--uncommitted` for only the work you haven't committed.
In a script or a coding agent's shell use `diffverdict review --worktree`: the short form waits a moment for a diff there.
You get a report like this one:

```text
DiffVerdict review  v7.10.0
Decision : FAIL   Score: 86.2/100   Risk: LOW   (pass ≥ 75, review ≥ 55)
Changes  : 1 files, +3 −0   ·  defect risk 1% (low)
Scope    : origin/main...working tree, 1 file (1 untracked)

  Security                 ███████████░░░░░░░░░  55.0  w=0.30  1 security finding(s), 1 critical.
  ...

  • [FAIL] 1 blocking finding(s): SQL built by string interpolation (SQL injection)

Findings (3)
  🔴 critical SEC-SQLI                   app/db.py:2 [BLOCKING]
      SQL built by string interpolation (SQL injection)
      > (the line of app/db.py that builds the query)
      fix: Use parameterised queries / bound parameters.
```

(Here, line 2 of `app/db.py` glued user input into an SQL string. The real report quotes that line.)

**How to read it:**

1. **Decision** is the verdict.
2. The **bullets** say *why*, e.g. which finding blocked it.
3. **Findings** lists each problem with its file and line, quotes the line and says how to fix it.
   `[BLOCKING]` ones cause a FAIL.
4. After the first run, **Last run** says what changed since: how many findings are fixed, left and new.

**Useful next to it:**

| Command | What it does |
|---|---|
| `diffverdict review --brief` | Only the verdict, the reasons and the findings that decide |
| `diffverdict ignore QUAL-SWALLOW --path "legacy/*" --reason "..."` | Waives a rule for some files; writes `diffverdict.toml` |
| `diffverdict explain QUAL-SWALLOW` | What a rule matches, why it matters, an example, and how to tune it |
| `diffverdict rules` | Every rule, by pillar |
| `diffverdict review --worktree --format agent` | The same review for a coding agent: what to fix, and what only a person can decide |

That's DiffVerdict working on your machine. Next, make it run on every pull request.

---

## Part 2: Connect your tools

The quickest way, for any CI, is to let DiffVerdict set itself up. In your repository:

```bash
diffverdict init
```

It finds your CI, writes the file it needs, and prints a short numbered list of what's left for you
to do. Each step is also explained below, per tool.

- `init` only **creates** files. If your CI config already exists (for example `.gitlab-ci.yml`), it
  doesn't touch it. It prints the lines to paste instead.
- Not sure what it will do? Run `diffverdict init --dry-run` first: it shows everything and writes nothing.
- If it can't tell which CI you use, name it: `diffverdict init --platform gitlab`.

**Pick your tool:**

| I use… | Go to |
|---|---|
| GitHub | [GitHub Actions](#github-actions) |
| GitLab | [GitLab CI](#gitlab-ci) |
| Bitbucket Cloud | [Bitbucket Pipelines](#bitbucket-pipelines) |
| Azure DevOps | [Azure Pipelines](#azure-pipelines) |
| Jenkins | [Jenkins](#jenkins) |
| CircleCI | [CircleCI](#circleci) |
| Gitea or Forgejo | [Gitea / Forgejo](#gitea--forgejo) |
| Nothing yet, I want checks on my machine | [Git hooks](#git-hooks-on-your-machine) |
| Claude Code | [Claude Code](#claude-code) |
| Claude Desktop, Cursor, VS Code or another MCP client | [MCP clients](#claude-desktop-cursor-and-other-mcp-clients) |
| claude.ai | [claude.ai](#claudeai) |
| A DiffVerdict Cloud account | [DiffVerdict Cloud](#diffverdict-cloud) (on top of one of the above) |
| Something else | [Any other CI](#any-other-ci) |

---

### GitHub Actions

**Time:** 5 minutes. **You need:** admin rights on the repository, to make the check required.

1. In your repository, run:
   ```bash
   diffverdict init
   ```
   It writes `.github/workflows/diffverdict.yml`.
2. Commit that file on a new branch and push it:
   ```bash
   git checkout -b add-diffverdict
   git add .github/workflows/diffverdict.yml
   git commit -m "Add DiffVerdict pull request gate"
   git push -u origin add-diffverdict
   ```
3. Open a pull request for that branch on GitHub. DiffVerdict reviews this PR first.
4. Make the check required, so a FAIL really blocks the merge:
   **Settings → Rules → Rulesets → New ruleset → New branch ruleset**. Target your main branch, tick
   **Require status checks to pass**, add the check named **diffverdict**, then save.
   (Older repositories: **Settings → Branches → Branch protection rule**, same option.)

**Check it worked:** the pull request from step 3 shows a **diffverdict** check, and one comment from
DiffVerdict with the verdict and a table of findings. Push another commit and the same comment updates
instead of a new one appearing.

**What you'll see on later PRs:**

- the PR comment, kept up to date;
- findings shown right on the changed lines under **Files changed**;
- a summary on the workflow run page.

**Good to know:**

- PRs from forks get the check and the annotations but no comment, because GitHub gives forks a read-only
  token. That's expected. Don't switch the workflow to `pull_request_target` to "fix" it: that lets fork
  code run with write access.
- To also fail the check on REVIEW, change `fail-on: fail` to `fail-on: review` in the workflow file.

---

### GitLab CI

**Time:** 5 minutes. **You need:** Maintainer role on the project.

1. In your repository, run:
   ```bash
   diffverdict init
   ```
   - **If you had no `.gitlab-ci.yml`**, it writes one.
   - **If you already have one**, it prints two lines to add to it:
     ```yaml
     include:
       - remote: https://raw.githubusercontent.com/diffverdict/diffverdict/v7.10.0/integrations/gitlab/diffverdict.gitlab-ci.yml
     ```
     If your file already has an `include:` list, add the `- remote: …` line to it. If it has a
     `stages:` list, make sure `test` is in it.
2. Commit, push to a new branch, and open a merge request.
3. Make FAIL block the merge: **Settings → Merge requests → Merge checks → Pipelines must succeed**, then
   **Save changes**.
4. Optional, to get a comment on the merge request:
   1. **Settings → Access tokens → Add new token**. Role **Reporter**, scope **api**. Create it and copy the token.
   2. **Settings → CI/CD → Variables → Add variable**. Key `DIFFVERDICT_GITLAB_TOKEN`, paste the token
      as the value, tick **Mask variable**, and *untick* **Protect variable** (otherwise merge requests
      from normal branches can't read it).

**Check it worked:** the merge request's pipeline has a **diffverdict** job. FAIL makes it red, REVIEW
orange ("passed with warnings"). Findings also appear in the merge request's **Code Quality** widget.

---

### Bitbucket Pipelines

**Time:** 10 minutes. **You need:** admin rights on the repository.

1. In your repository, run:
   ```bash
   diffverdict init
   ```
   - **If you had no `bitbucket-pipelines.yml`**, it writes one.
   - **If you already have one**, it prints a `definitions:` block and a `pull-requests:` block. Paste
     both into your file, merging them with sections you already have.
2. Turn on Pipelines if it's off: **Repository settings → Pipelines → Settings → Enable Pipelines**.
3. Commit, push to a new branch, and open a pull request.
4. Require a green build before merging: in **Repository settings**, open the merge checks for your main
   branch and require **at least 1 successful build**.
5. Optional, to get a comment on the pull request:
   1. **Repository settings → Access tokens → Create access token** with **Pull requests: Write**. Copy it.
   2. **Repository settings → Pipelines → Repository variables**: name `DIFFVERDICT_BITBUCKET_TOKEN`,
      paste the token, tick **Secured**, then **Add**.

**Check it worked:** the pull request shows a build. Open it and you'll see a **DiffVerdict** step.
The PR also gets a **DiffVerdict** Code Insights report with notes on the changed lines (this part needs
no token). The step's report is in the **Tests** tab.

---

### Azure Pipelines

**Time:** 10 minutes. **You need:** permission to create pipelines and edit branch policies.

1. In your repository, run:
   ```bash
   diffverdict init
   ```
   It writes `.azure-pipelines/diffverdict.yml`, a small pipeline of its own. Your existing pipelines
   stay as they are.
2. Commit and push that file to your main branch (or merge it there).
3. Create the pipeline: **Pipelines → New pipeline → (where your code is) → (your repository) →
   Existing Azure Pipelines YAML file**. Pick `/.azure-pipelines/diffverdict.yml`, then **Save**.
4. Run it on every pull request: **Repos → Branches →** the **⋯** menu next to your main branch **→
   Branch policies → Build validation → +**. Choose the pipeline from step 3, set it to **Required**, and **Save**.
5. Allow it to comment (Azure Repos): **Project settings → Repositories →** (your repository) **→
   Security**. Select **"(project name) Build Service"**, then set **Contribute to pull requests** to **Allow**.
   - *Code on GitHub instead?* Add a secret pipeline variable `DIFFVERDICT_GITHUB_TOKEN` with a GitHub
     token that can write pull request comments.

**Check it worked:** open a pull request. The build runs. FAIL fails it, and REVIEW finishes as
**succeeded with issues** (orange). One comment thread appears on the PR, and it marks itself
**resolved** once the PR passes.

---

### Jenkins

**Time:** 15 minutes. **You need:** Jenkins admin rights (once), and a Multibranch Pipeline job for
your repository.

1. **Add the DiffVerdict library (once per Jenkins):** **Manage Jenkins → System → Global Pipeline
   Libraries → Add**.
   - Name: `diffverdict`
   - Default version: `v7.10.0`
   - Retrieval method: **Modern SCM → Git**, project repository `https://github.com/diffverdict/diffverdict.git`
   - Library Path: `integrations/jenkins/`
   - **Save.**
2. In your repository, run:
   ```bash
   diffverdict init
   ```
   - **If you had no `Jenkinsfile`**, it writes one.
   - **If you already have one**, it prints a `stage('DiffVerdict') { … }` block. Add it inside your
     `stages { }`, and put `@Library('diffverdict') _` on the first line of the file.
3. Commit, push to a new branch, and open a pull request. Your Multibranch Pipeline job builds it.
4. Optional, to get a comment on the pull request:
   1. **Manage Jenkins → Credentials →** (a store) **→ Add Credentials**. Kind **Secret text**, the
      value is a token from your Git host. Note the **ID** you give it.
   2. In the stage, change `diffverdict(failOn: 'fail')` to
      `diffverdict(failOn: 'fail', tokenCredentialsId: '<the ID from step 1>')`.

**Check it worked:** the pull request build has a **DiffVerdict** stage. FAIL fails the build, and
REVIEW marks it **unstable** (yellow). The report is saved as a build artifact (`diffverdict.md`), and
the findings show under **Tests**.

---

### CircleCI

**Time:** 10 minutes. **You need:** admin rights on the CircleCI project.

1. In your repository, run:
   ```bash
   diffverdict init
   ```
   - **If you had no `.circleci/config.yml`**, it writes one with a `diffverdict` job.
   - **If you already have one**, it prints a job and a workflow entry. Add the job under `jobs:` and
     the entry under `workflows:`.
   It uses your repository's default branch (e.g. `main`) as the branch pull requests merge into.
2. Commit, push to a new branch, and open a pull request.
3. **Project Settings → Advanced →** turn on **Only build pull requests**.
4. Recommended: **Project Settings → Environment Variables → Add Environment Variable** with a token
   from your Git host:
   - GitHub: `DIFFVERDICT_GITHUB_TOKEN`
   - GitLab: `DIFFVERDICT_GITLAB_TOKEN`
   - Bitbucket: `DIFFVERDICT_BITBUCKET_TOKEN`

   With it, DiffVerdict reads the PR's real target branch, title and description, and posts a comment.
5. On your Git host, make the **diffverdict** check required (as in step 4 of [GitHub Actions](#github-actions)).

**Check it worked:** the pull request shows a **diffverdict** job. Its **Tests** tab has the result and
**Artifacts** has the full report.

---

### Gitea / Forgejo

**Time:** 5 minutes. **You need:** Actions enabled on your instance, and admin rights on the repository.

1. In your repository, run:
   ```bash
   diffverdict init --platform gitea
   ```
   It writes `.gitea/workflows/diffverdict.yml`, or `.forgejo/workflows/…` if you use that folder.
   The file uses the action by full URL (`uses: https://github.com/diffverdict/action@v7`), which works
   on Gitea and Forgejo alike. If your runner has no `ubuntu-latest` label, change `runs-on` to one it
   has; its image needs `python3` (3.11+) and `git`.
2. Enable Actions for the repository: **Settings → Repository → Actions**.
3. Commit, push to a new branch, and open a pull request.
4. In the branch protection rule for your main branch, make **diffverdict** a required status check.

**Check it worked:** the pull request shows the check and one DiffVerdict comment.

---

### Git hooks (on your machine)

Catch problems before you even push. This works alongside any CI above, or on its own.

**Time:** 1 minute.

1. In your repository, run:
   ```bash
   diffverdict init --hooks
   ```
   This installs two hooks: one checks your **staged changes on every commit**, the other checks
   **everything you push**.

**Check it worked:** make a commit. You'll see DiffVerdict's report if it finds something. Only a
**FAIL** stops the commit or push; a REVIEW just prints the report.

**Good to know:**

- Skip the check once: `DIFFVERDICT_HOOK_DISABLE=1 git commit …`
- Already use [pre-commit](https://pre-commit.com)? Then `init --hooks` prints the lines for your
  `.pre-commit-config.yaml` instead:
  ```yaml
  repos:
    - repo: https://github.com/diffverdict/diffverdict
      rev: v7.10.0
      hooks:
        - id: diffverdict
        - id: diffverdict-push
  ```
  then run `pre-commit install && pre-commit install --hook-type pre-push`.
- Existing hooks of yours are never overwritten; `init` tells you what to add to them instead.

---

### Claude Code

Claude checks its own work before it pushes, and fixes what DiffVerdict finds.

**Time:** 2 minutes. **You need:** Claude Code, and Python 3.11+ on the machine.

1. In Claude Code, type:
   ```
   /plugin marketplace add diffverdict/diffverdict
   ```
2. Then:
   ```
   /plugin install diffverdict@diffverdict
   ```
3. Restart Claude Code if it asks you to.

**Check it worked:** on a branch with changes, type `/diffverdict:review`. Claude runs DiffVerdict,
explains the findings, fixes them and runs it again until it passes.

**What you get from then on:**

- **`/diffverdict:review [base-branch]`**: review and fix on request. Claude also uses it by itself when
  you ask it to check a branch before a PR.
- **A push gate.** When Claude runs `git push`, `gh pr create` or `glab mr create`:
  - on **FAIL** the command is blocked and Claude gets the findings to fix;
  - on **REVIEW** you're asked whether to go ahead;
  - on **PASS** nothing happens.
- **Tools** `review_diff` and `review_git` that Claude can call any time.

To turn the push gate off for a session, set `DIFFVERDICT_HOOK_DISABLE=1`. To compare against another
branch, set `DIFFVERDICT_BASE=origin/develop`.

---

### Another coding agent, without a plugin

Any agent that can run a command can use the same loop. Put this in its instructions file (`AGENTS.md`,
`.cursorrules` or similar):

```text
Before you say a change is done, run: diffverdict review --worktree --format agent
Fix what it lists under "agent can fix" and run it again. Stop after three runs without progress.
Report what it lists under "a person must decide" instead of working around it.
```

From the second run on, the output says which findings are fixed, left and new, and warns when a run looks better
only because tests were removed or findings were silenced. That memory is one small file in your `.git` folder;
it never changes the verdict.

---

### Claude Desktop, Cursor and other MCP clients

Ask your assistant "is this branch safe to merge?" and it runs DiffVerdict.

**Time:** 3 minutes. **You need:** DiffVerdict installed ([Part 1](#part-1-install-and-try-it-5-minutes)).

1. Find where the `diffverdict` command lives:
   ```bash
   which diffverdict
   ```
   (Windows: `where diffverdict`.) Copy the path it prints.
2. Open your client's MCP settings:
   - **Claude Desktop:** **Settings → Developer → Edit Config** opens `claude_desktop_config.json`.
   - **Cursor, VS Code, Windsurf…:** their MCP settings take the same three fields: command, args, env.
3. Add DiffVerdict, using the path from step 1:
   ```json
   {
     "mcpServers": {
       "diffverdict": {
         "command": "/path/from/step/1/diffverdict",
         "args": ["mcp"]
       }
     }
   }
   ```
   If the file already has `"mcpServers"`, add only the `"diffverdict": { … }` part inside it.
4. Restart the app.

**Check it worked:** ask *"Use DiffVerdict to review my branch in /path/to/repo"*. The assistant calls
`review_git` and shows the verdict.

---

### claude.ai

Paste or upload a diff in a chat and ask whether it's safe to merge.

**Time:** 3 minutes. **You need:** a claude.ai plan with code execution.

1. Download [`diffverdict-skill.zip`](https://github.com/diffverdict/diffverdict/releases/latest/download/diffverdict-skill.zip)
   from the latest release. (Or build it yourself: `git clone https://github.com/diffverdict/diffverdict.git`,
   `cd diffverdict`, `make skill`; it lands in `dist/`.)
2. In claude.ai, open **Settings → Capabilities**. Make sure code execution is on, then upload the zip
   under **Skills**. Details: [integrations/claude-ai-skill](../integrations/claude-ai-skill/README.md).

**Check it worked:** in a new chat, paste the output of `git diff main...my-branch` and ask *"Is this
safe to merge?"*. Claude runs DiffVerdict in its sandbox and replies with the verdict and findings.

---

### DiffVerdict Cloud

With a DiffVerdict Cloud account, every review is recorded and you manage **one central
policy** per project that a pull request can't loosen. It works on top of any CI integration above.

**Time:** 5 minutes, after your CI integration works.

1. Sign in to the dashboard and create a project (or use the default one).
2. **Integrate → API keys → Create key.** Give it a name (e.g. "GitHub Actions"), limit it to your
   project, keep the **review:write** scope ticked, and click **Create key**. Copy the key. It starts
   with `dvk_` and is shown only once.
3. Add two settings to your CI, as secrets or variables. Where each CI keeps them is listed in its section above.

   | Name | Value |
   |---|---|
   | `DIFFVERDICT_SERVER` | your DiffVerdict Cloud URL, e.g. `https://diffverdict.example.com` |
   | `DIFFVERDICT_API_KEY` | the `dvk_…` key (as a **secret**) |
   | `DIFFVERDICT_PROJECT` | optional: the project's short name, if the key isn't limited to one project |

4. **GitHub Actions and Azure Pipelines** need the variables passed to the step. Let `init` do it:
   ```bash
   diffverdict init --hosted --force
   ```
   `--force` rewrites the file `init` made earlier. GitLab, Bitbucket and CircleCI pass variables to the
   job automatically. **Jenkins**: wrap the `diffverdict(…)` call in
   `withCredentials([string(credentialsId: 'dv-api-key', variable: 'DIFFVERDICT_API_KEY')]) { … }` and
   set `DIFFVERDICT_SERVER` under `environment { }`.

**Check it worked:** open a pull request. The CI log has a line `DiffVerdict: recorded as … · <link>`,
and the review shows up in the dashboard.

---

### Any other CI

Buildkite, TeamCity, Drone, Woodpecker, Travis…: anything that can run a command and read its exit code.

1. Install DiffVerdict in the job: `pip install "git+https://github.com/diffverdict/diffverdict.git@v7.10.0"`.
2. Make sure the job has the full git history (no shallow clone), including your main branch.
3. Run:
   ```bash
   diffverdict ci --platform jenkins --base origin/main --junit diffverdict.xml --markdown diffverdict.md
   ```
4. The exit code tells the CI what to do:

   | Exit code | Meaning |
   |---|---|
   | `0` | PASS (or REVIEW, with the default `--fail-on fail`) |
   | `1` | FAIL: fail the build |
   | `2` | REVIEW, only with `--fail-on review` |
   | `3` | DiffVerdict couldn't run: read the message, or run `diffverdict doctor` |

   `diffverdict.xml` is a JUnit report most CIs can show, and `diffverdict.md` is the full report.

---

## Part 3: After setup

### Check your setup any time

```bash
diffverdict doctor
```

```text
DiffVerdict 7.10.0 doctor
  [ok  ] Python 3.12
  [ok  ] git repository /home/me/shop
  [ok  ] no diffverdict.toml: using the built-in defaults
  [warn] no base branch found for local reviews
         -> git fetch origin, or set DIFFVERDICT_BASE=origin/<branch>
  [ok  ] CI runs DiffVerdict: GitHub Actions

0 problem(s), 1 warning(s)
```

Every warning or problem comes with an arrow (`->`) and the fix. You can also add `diffverdict doctor` as
a step in a CI job that misbehaves: it checks the clone, the pull request details and the tokens there.

### Common problems

| You see | Do this |
|---|---|
| `commit … is not in the clone; fetch full history` | Your CI clones only the last commit. GitHub: `fetch-depth: 0` on `actions/checkout`. GitLab: variable `GIT_DEPTH: "0"`. Azure: `fetchDepth: 0`. Bitbucket: `clone: depth: full`. (`init` sets this for you.) |
| `event 'push' has no pull_request` | The workflow runs on pushes. DiffVerdict needs `on: pull_request`. |
| The check is red, but the PR can still be merged | Make the check **required** (step 4 of [GitHub](#github-actions), or the matching step for your CI). |
| No comment on the PR | Add the token from your CI's "Optional, to get a comment" step. The verdict and the red/green check work without it. |
| `DIFFVERDICT_SERVER is set but DIFFVERDICT_API_KEY is not` | Add the API key secret ([DiffVerdict Cloud](#diffverdict-cloud), step 3). |
| `nothing was reviewed: standard input is empty` | The command that should have written the diff failed or found nothing. To review your working tree, use `diffverdict review --worktree`. |
| A finding is wrong for your code | See [tune the gate](#tune-the-gate), just below. |

### Tune the gate

Add a `diffverdict.toml` to the root of your repository. You only write what you want to change. A
fully commented example with every setting is
[diffverdict.toml](https://github.com/diffverdict/diffverdict/blob/main/diffverdict.toml).

```toml
# Turn a rule off, or change how serious it is
[rules]
"QUAL-TODO" = "off"
"RISK-SENSITIVE" = "medium"

# Waive one rule in one place, with a reason and an end date
[[suppress]]
rule = "QUAL-LONG-FUNC"
path = "legacy/*"
reason = "scheduled for deletion in Q3"
expires = "2027-06-30"

# Don't look at these files at all
[ignore]
paths = ["vendor/*", "*.generated.ts"]   # * also matches across folders
```

Each finding's rule ID (like `SEC-SQLI` or `QUAL-LONG-FUNC`) is printed next to it in the report;
`diffverdict explain RULE` shows what it means and how to tune it. Run `diffverdict doctor` after editing: it
catches typos such as a misspelt section name or rule ID.

**Accept one finding on one line.** Put the rule and the reason in a comment, on the line or just above it:

```python
print(total)  # diffverdict: ignore QUAL-DEBUG -- this command prints its result
```

This works for `diffverdict review` on your machine only. The report still lists what was ignored, and says so
when a comment has no effect. CI and the hooks don't honour these comments, because the author of a change writes
them; to allow them in CI, set `inline_ignores = true` under `[gates]` on your main branch. Secrets, risk
findings (`RISK-*`) and anything that would fail the change can't be ignored this way.

**Your change applies after you merge it.** In CI, DiffVerdict uses `diffverdict.toml` as it is on the
branch the pull request goes into, not the copy inside the pull request. That way a PR can't switch off
the rules that are judging it. A PR that edits the file gets a note saying so. To try a change before
merging, run `diffverdict review` on your machine: locally your working copy is used.

**REVIEW or FAIL?** By default only **FAIL** turns a check red; **REVIEW** is a warning that asks a
person to look (orange on GitLab and Azure, yellow "unstable" on Jenkins). To make REVIEW block too:

| Where | Change |
|---|---|
| GitHub | `fail-on: review` in `.github/workflows/diffverdict.yml` |
| Bitbucket | repository variable `DIFFVERDICT_FAIL_ON` = `review` |
| Azure | `--fail-on fail` → `--fail-on review` in `.azure-pipelines/diffverdict.yml` (`failOn: review` with the template) |
| Jenkins | `diffverdict(failOn: 'review')` |
| CircleCI, any other CI, command line | `--fail-on fail` → `--fail-on review` |

On GitLab, REVIEW always shows as an orange warning; ask a person to sign off on those merge requests.

### Want more detail?

[integrations.md](integrations.md) is the full reference for every integration: all options and
outputs, required permissions, agent evals, SARIF, reviewdog and the HTTP API.
