# integrations/: notes for coding agents

The root `AGENTS.md` still applies; these rules are on top. Overview: `README.md` in this folder;
user docs: `docs/integrations.md`.

1. Templates stay thin: they install or fetch DiffVerdict and call `diffverdict ci`. Platform logic
   (detection, PR metadata, comments, annotations) belongs in `diffverdict/ci.py`, with tests in
   `tests/test_ci_platforms.py` against a fake API server, never real network calls.
2. Exit codes are the contract: 0 pass, 1 fail, 2 review. Map REVIEW to the platform's "unstable" or
   orange state where it has one.
3. Never echo tokens, and never interpolate PR titles, descriptions or branch names into shell
   commands: they are attacker-controlled.
4. `claude-code/` is what end users get from the plugin (`.claude-plugin/plugin.json`). It is not the
   contributor setup in `.claude/`; keep the two apart.
5. Keep every template, its example in `examples/`, the README integrations table and
   `docs/integrations.md` in step. Use the `add-ci-platform` skill for new platforms.
6. `diffverdict init` (`diffverdict/onboarding.py`) generates the files users actually start from. A
   change to a template's behaviour (flags, clone depth, exit codes, install) must also land in the
   matching generator there, and a new platform needs a generator, `doctor` coverage and tests in
   `tests/test_onboarding.py`.
7. Templates pin `v<package version>` (`diffverdict/diffverdict@v<major>` for the Action). Bump the pins
   with the version; `PinnedVersionTests` fails otherwise. With no source configured, templates must
   still run: they fall back to pip-installing their pinned release.
