"""agenteval: grade what an AI agent did against what it was asked to do.

The toolkit follows the pattern most labs and platforms converged on in 2025-2026:

* a **task** pairs the request given to the agent with the checks that define success;
* a **trace** records what the agent actually did (tool calls, messages, final output,
  final environment state, cost);
* **graders** score the trace: deterministic code checks on the outcome, checks on the
  trajectory, efficiency budgets, safety/policy rules, rubric-based LLM judges and human
  labels;
* results are aggregated over several **trials** per task (pass@k, pass^k, confidence
  intervals) because agents are non-deterministic;
* runs are compared with paired, per-task statistics (``agenteval.compare``) so a regression is
  only called when it is distinguishable from noise, and the kit says how many trials that takes.
"""

__version__ = "0.2.0"

from .models import GradeResult, Task, Trace, TrialResult  # noqa: F401
