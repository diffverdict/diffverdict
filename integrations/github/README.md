# DiffVerdict for GitHub Actions

Gate every pull request with a required **diffverdict** check, one PR comment that stays up to date,
and findings on the changed lines. The action is [`diffverdict/action`](https://github.com/diffverdict/action);
it fetches the pinned engine release from this repository at run time, so there is nothing to vendor.

<p align="center"><img src="../../docs/images/flow-github.svg" alt="Open a PR, the action runs, DiffVerdict reviews, results on the PR" width="100%"></p>

**Time:** 5 minutes. **You need:** admin rights on the repository (to make the check required).
**No account needed.**

## Set it up

### 1. Add the workflow

Create `.github/workflows/diffverdict.yml` in the repository you want to gate:

```yaml
name: diffverdict
on:
  pull_request:   # not pull_request_target: that would run fork code with a write token
    types: [opened, synchronize, reopened, edited]   # edited: a new title or description is reviewed too
  merge_group:    # only if you use a merge queue: lets this check report there

permissions:
  contents: read
  pull-requests: write    # the PR comment

jobs:
  diffverdict:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
        with:
          fetch-depth: 0  # DiffVerdict diffs base...head, so it needs the history
      - uses: diffverdict/action@v7
        with:
          fail-on: fail   # fail | review | never
```

Or let DiffVerdict write it: `uv tool install diffverdict` (or `pipx install diffverdict`), then
`diffverdict init` in your repository.

### 2. Open a pull request

Commit the file on a new branch and open a pull request. DiffVerdict reviews that PR first.

```bash
git checkout -b add-diffverdict
git add .github/workflows/diffverdict.yml
git commit -m "Add DiffVerdict pull request gate"
git push -u origin add-diffverdict
```

### 3. Make the check required

Without this a red check is only advice. **Settings → Rules → Rulesets → New ruleset → New branch ruleset**:
target your default branch, tick **Require status checks to pass**, add **diffverdict**, and save.
(Classic branch protection works too: **Settings → Branches → Add rule → Require status checks**.)

## Check it worked

On the pull request from step 2 you see:

* a **diffverdict** check: green on PASS, green with a warning on REVIEW, red on FAIL;
* one comment from DiffVerdict with the verdict, the pillar scores and the findings. Later pushes edit
  the same comment instead of adding new ones;
* findings on the changed lines under **Files changed**, and a summary on the workflow run page.

<p align="center"><img src="../../docs/images/example-report.png" alt="Example DiffVerdict PR comment" width="85%"></p>

## Options

Set them under `with:`. The full list is in the [action's README](https://github.com/diffverdict/action#inputs).

| Input | Default | What it does |
|---|---|---|
| `fail-on` | `fail` | `fail`: red only on FAIL. `review`: red on REVIEW too. `never`: report only |
| `comment` / `annotations` | `true` | The PR comment / the inline annotations |
| `config` | | A `diffverdict.toml` that isn't at the repository root (read from the **base** branch) |
| `sarif` | `false` | Upload to code scanning (add `security-events: write` to `permissions`) |
| `labels` | `false` | Label PRs `diffverdict/<decision>`, `diffverdict/risk-<level>`, `diffverdict/size-<size>` |
| `request-reviewers` | `false` | On REVIEW, request the CODEOWNERS of the changed files |
| `approve` | `false` | Approve low-risk PASS PRs from members (needs *Allow GitHub Actions to create and approve pull requests*) |
| `llm` | `false` | Add the Claude review pillar (needs `ANTHROPIC_API_KEY` in `env`) |

Outputs: `decision` (`pass` / `review` / `fail`) and `score`, e.g. `${{ steps.gate.outputs.decision }}`
when the step has `id: gate`.

**Roll it out gently:** set `fail-on: never` (or `[gates] mode = "observe"` in `diffverdict.toml`) for the
first weeks. Every PR gets the verdict and comment but nothing is blocked; switch to `fail` when you trust it.

**Pin a version:** `@v7` follows the latest 7.x release. Use `@v7.10.0`, or a commit SHA, to freeze it.

## Troubleshooting

| Symptom | Fix |
|---|---|
| No comment on PRs from forks | Expected: GitHub gives forks a read-only token. The check and annotations still work. Don't switch to `pull_request_target`. |
| `fatal: bad revision` / "base not found" | `fetch-depth: 0` is missing from the checkout step. |
| Red check doesn't block the merge | The check isn't required yet (step 3). |
| Comment step fails with 403 | `permissions:` needs `pull-requests: write`. Organization policies can also force read-only tokens: **Settings → Actions → General → Workflow permissions**. |
| A rule fires on fine code | Turn it off or down in `diffverdict.toml` (`"SEC-XYZ" = "off"` under `[rules]`), and please [open an issue](https://github.com/diffverdict/diffverdict/issues/new/choose). |

Run `diffverdict doctor` locally (or as a step in the job) for a checklist with a fix for each problem.

## DiffVerdict Cloud (optional)

To apply one central policy across repositories and keep the review history, add `DIFFVERDICT_SERVER`
(variable) and `DIFFVERDICT_API_KEY` (secret) and pass them as `env` to the step; `diffverdict init --hosted`
writes it. See [docs/platform.md](../../docs/platform.md).

More: [docs/integrations.md#github-actions](../../docs/integrations.md#github-actions) ·
[how DiffVerdict decides](../../docs/how-it-works.md)
