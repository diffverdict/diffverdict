---
name: diffverdict
description: Review a pull request diff with DiffVerdict, a pillar-based PR gate that decides PASS, REVIEW (needs a human) or FAIL and explains every finding. Use when the user shares a git diff, patch or pull request and asks whether it is safe to merge, to review it, or to run DiffVerdict.
---

# DiffVerdict

DiffVerdict is bundled in this skill's folder (the folder that holds this SKILL.md) as the
`diffverdict` Python package. It needs only Python 3.11+, no packages to install.

## Run it

1. Save the diff the user gave you to a file, e.g. `pr.diff`. If they uploaded a `.diff`/`.patch`,
   use that file. If they only described a change, ask for the `git diff` output.
2. Run, with `SKILL_DIR` set to this skill's folder:

   ```bash
   PYTHONPATH="$SKILL_DIR" python3 -P -m diffverdict review --diff pr.diff \
     --title "<PR title>" --description "<PR description>" --format markdown --no-fail
   ```

   Use `--format json` when you need to process the findings yourself.
3. Show the user the decision, score and findings, then explain the most important ones in plain
   words with a concrete fix for each. Lead with blocking and critical findings.

## Notes

- The title and description feed the documentation pillar. If the user didn't give them, say the
  documentation findings reflect that.
- REVIEW is not a failure: it means a person should sign off (e.g. changes to auth or payments).
- Secrets in the report are redacted. A committed secret must be rotated even after removal.
