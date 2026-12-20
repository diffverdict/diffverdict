# agent-eval-kit (`agenteval`)

Evaluates AI agents against what they were asked to do, and gates changes to an agent on its evals.
It ships in this repository next to DiffVerdict but is versioned separately (`agenteval/__init__.py`).
Like DiffVerdict it uses only the standard library; `anthropic` is optional, for the LLM judge.

```bash
python3 -m agenteval --help            # run, grade, report, compare, frontier, power, calibrate, ...
python3 -m agenteval graders           # the available grader types
```

The full guide (task files, trace format, graders, prompt-injection tests, the LLM judge and its
calibration against human labels) is in [docs/agent-eval.md](../docs/agent-eval.md). The research
behind the statistics is in [docs/agent-eval-research.md](../docs/agent-eval-research.md).

DiffVerdict uses it through the optional agent-eval pillar (`diffverdict/pillars/agent_eval.py`): a PR
that changes an agent must pass that agent's suite.
