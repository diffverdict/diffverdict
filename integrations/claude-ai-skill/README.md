# DiffVerdict skill for claude.ai

Paste or upload a diff in a claude.ai chat, ask *"is this safe to merge?"*, and Claude runs DiffVerdict
in its own code sandbox: you get **PASS**, **REVIEW** or **FAIL**, the findings, and a plain-language fix
for each. Nothing to host and no server: the engine is bundled inside the skill. The same zip works in
Claude Desktop and with the Claude API's skills support.

<p align="center"><img src="../../docs/images/flow-claude-ai.svg" alt="Upload the skill, paste a diff, the skill runs in the sandbox, Claude answers" width="100%"></p>

**Time:** 3 minutes. **You need:** a claude.ai plan where you can turn on code execution and upload
skills. **No DiffVerdict account needed.**

## Set it up

### 1. Download the skill

Download **[diffverdict-skill.zip](https://github.com/diffverdict/diffverdict/releases/latest/download/diffverdict-skill.zip)**
from the latest release. Don't unzip it.

<details><summary>Or build it yourself</summary>

```bash
git clone https://github.com/diffverdict/diffverdict.git
cd diffverdict
make skill          # writes dist/diffverdict-skill.zip
```

The zip holds `diffverdict/SKILL.md` (the instructions Claude follows, [here](SKILL.md)) and the
`diffverdict` Python package. Python standard library only, so nothing is installed in the sandbox.
</details>

### 2. Turn on code execution

In claude.ai: **Settings → Capabilities →** turn on **Code execution and file creation**. Skills run
there; without it the skill can't start. (On Team and Enterprise plans an owner may have to allow it first.)

### 3. Upload the skill

Same page, **Skills → Upload skill**, choose `diffverdict-skill.zip`. It appears in the list as
**diffverdict**; make sure its toggle is on.

## Use it

In a new chat, give Claude a diff and ask about it. For example, in your repository:

```bash
git diff main...my-branch > pr.diff
```

then upload `pr.diff` (or paste its contents) and ask:

> Is this safe to merge? The PR is called "Add user lookup" and adds an endpoint to find users by name.

Claude runs `diffverdict review` on it and answers with the verdict, the score per pillar and the
findings, blocking ones first, each with a fix. Giving the PR's title and description helps: the
documentation pillar judges them.

Other things to ask: *"Run DiffVerdict on this patch and fix what it finds"*, *"Why is this REVIEW and not
PASS?"*, *"Give me the findings as JSON"*.

## Check it worked

Ask *"Use the DiffVerdict skill on this diff"* with any small diff. The reply mentions **DiffVerdict**, a
decision (PASS / REVIEW / FAIL) and a score out of 100. If Claude reviews the diff by itself without
running anything, the skill isn't active: check steps 2 and 3.

## Update

Download the zip of the newer release, delete the old **diffverdict** skill in **Settings → Capabilities →
Skills**, and upload the new one.

## Troubleshooting

| Symptom | Fix |
|---|---|
| No **Skills** section in settings | Your plan or organization doesn't offer skills yet, or code execution is off. |
| Upload rejected | Upload the zip itself, not an unzipped folder; it must contain `diffverdict/SKILL.md`. |
| `SyntaxError` or `ImportError` when the skill runs | The sandbox's Python is older than 3.11, which the engine needs. |
| Claude answers without running DiffVerdict | Mention the skill by name (*"use the DiffVerdict skill"*). |

**For a whole team:** a reviewer in a chat is one-off. To gate every pull request, use one of the
[CI integrations](../README.md) instead; for coding agents, the [Claude Code plugin](../claude-code/README.md).

More: [docs/integrations.md#claudeai](../../docs/integrations.md#claudeai) · [how DiffVerdict decides](../../docs/how-it-works.md)
