# DiffVerdict

A pull request review gate: it reads a diff and answers **PASS**, **REVIEW** (a person should look) or **FAIL**, with a reason and a fix for
every finding. It looks at security, risk, code quality, tests, documentation and AI-written code. It runs on your machine or in
your CI, needs no account and no AI, and has no dependencies.

```bash
uvx diffverdict review               # everything you have that isn't on the main branch yet
uvx diffverdict backtest --path .    # what it would have said about your recent history, offline
```

Keep it with `uv tool install diffverdict` or `pipx install diffverdict`. Python 3.11 or newer. Then, in the repository you want to check:

```bash
diffverdict init      # detects your CI, writes the pipeline file, lists what's left to do
diffverdict doctor    # checks the setup, with a fix for each problem
```

- [Tutorial](https://github.com/diffverdict/diffverdict/blob/main/docs/tutorial.md)
- [Set-up guides](https://github.com/diffverdict/diffverdict/blob/main/integrations/README.md): GitHub, GitLab, Bitbucket, Azure, Jenkins, CircleCI, Gitea,
  git hooks, Claude Code and MCP
- [How a verdict is reached](https://github.com/diffverdict/diffverdict/blob/main/docs/how-it-works.md)
- [Accuracy, measured](https://github.com/diffverdict/diffverdict/blob/main/benchmark/REPORT.md)
- [Changelog](https://github.com/diffverdict/diffverdict/blob/main/CHANGELOG.md)
