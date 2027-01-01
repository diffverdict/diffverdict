# DiffVerdict as git hooks (pre-commit and pre-push)

Catch problems on your own machine before they reach a pull request: a **pre-commit** hook reviews the
staged changes, a **pre-push** hook reviews every commit being pushed. Only FAIL stops the commit or
push; REVIEW prints the report and lets it through. Everything runs locally. Works on its own or next to
any CI integration.

<p align="center"><img src="../../docs/images/flow-git-hooks.svg" alt="git commit and git push run DiffVerdict locally" width="100%"></p>

**Time:** 2 minutes. **You need:** Python 3.11+ and git. **No account needed.**

## Option A: plain git hooks

```bash
uv tool install diffverdict        # or: pipx install diffverdict, or in a virtual environment: pip install diffverdict
cd your-repository
diffverdict init --hooks
```

This installs `.git/hooks/pre-commit` and `.git/hooks/pre-push`. Hooks you already have are never
overwritten; `init` prints the line to add to them instead.

If that DiffVerdict is removed later, the hooks use the `diffverdict` command on your PATH. Without one they print
`NOT CHECKED` and let the commit through. `diffverdict doctor` tells you, and `diffverdict init --hooks --force` repairs it. `uvx`
runs from a cache that can be cleaned, so install DiffVerdict before adding hooks.

## Option B: the pre-commit framework

If the repository uses [pre-commit](https://pre-commit.com), add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/diffverdict/diffverdict
    rev: v7.11.0
    hooks:
      - id: diffverdict            # every commit: the staged changes
      - id: diffverdict-push       # every push: all commits being pushed
```

then:

```bash
pre-commit install
pre-commit install --hook-type pre-push
```

pre-commit builds its own environment for the hook, so nothing else needs installing. To block on
REVIEW too, add `args: [--fail-on, review]` under a hook.

## Check it worked

Stage something DiffVerdict blocks on, for example a reply pasted from a chat assistant into source code:

```bash
printf 'Sure! Here is the updated code:\n\nprint("hi")\n' > app.py
git add app.py && git commit -m "Add app"
```

The commit is stopped with **FAIL**, the finding (*Chat-assistant text pasted into source*) and its fix.
Delete the first line and the commit goes through.

## Everyday use

* Skip the check once: `DIFFVERDICT_HOOK_DISABLE=1 git commit …` (or `git commit --no-verify`).
* The hooks print the short report. For everything you have now, uncommitted work included: `diffverdict review`.
* Ask what a finding means: `diffverdict explain RULE`.
* Tune the rules in `diffverdict.toml` at the repository root ([reference](../../diffverdict.toml)).

## Remove

Plain hooks: delete `.git/hooks/pre-commit` and `.git/hooks/pre-push` (or the DiffVerdict line in them).
pre-commit: remove the entries from `.pre-commit-config.yaml` and run `pre-commit install` again.

More: [docs/integrations.md#pre-commit-and-git-hooks](../../docs/integrations.md#pre-commit-and-git-hooks) ·
[how DiffVerdict decides](../../docs/how-it-works.md)
