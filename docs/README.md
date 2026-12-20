# DiffVerdict documentation

Start with the top-level [README](../README.md) for what DiffVerdict is, how it scores a pull request
and how to run it. The documents here go deeper.

| Document | Read it when |
|---|---|
| [how-it-works.md](how-it-works.md) | You want to know how a diff becomes PASS / REVIEW / FAIL, with diagrams and an example report |
| [../integrations/](../integrations/README.md) | **Set it up:** one step-by-step guide per CI, forge and AI assistant |
| [tutorial.md](tutorial.md) | **Start here:** step-by-step setup for every CI, git hooks, Claude Code, MCP clients, claude.ai and DiffVerdict Cloud |
| [integrations.md](integrations.md) | Reference: every option of every integration. You want DiffVerdict in a CI system, a forge, pre-commit, reviewdog, Claude Code or an MCP client |
| [platform.md](platform.md) | You run or develop the hosted multi-tenant platform (DiffVerdict Cloud) |
| [agent-eval.md](agent-eval.md) | You gate changes to an AI agent on its evals with agent-eval-kit |
| [review-research.md](review-research.md) | You want the research behind the review pillars and gates |
| [agent-eval-research.md](agent-eval-research.md) | You want the research behind agent-eval-kit's statistics and graders |
| [decisions/](decisions/README.md) | You want to know *why* something is the way it is before changing it |
| [../benchmark/REPORT.md](../benchmark/REPORT.md) | You want the measured accuracy, per engine version |

Contributors (people and coding agents) should also read [CONTRIBUTING.md](../CONTRIBUTING.md) and
[AGENTS.md](../AGENTS.md).
