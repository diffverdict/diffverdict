# How AI agents are evaluated (state of practice, December 2026)

A research summary behind this toolkit. Vendor blogs and leaderboards move fast, so dates
and claims are attributed to their sources at the end. Leaderboard scores are left out on
purpose: secondary sources disagreed with each other, so check the official leaderboards.

## 1. Why agent evals are different from LLM evals

Grading an agent is not like grading one model answer:

* **Many steps.** An early wrong tool call can quietly spoil every later step, so looking
  only at the final text misses failures.
* **Side effects.** Success is often a *state of the world* (a refund issued, tests
  passing, a ticket closed). It is not the wording of the final message.
* **Non-determinism.** The same agent can pass one run and fail the next. One run per task
  says very little.
* **Several valid paths.** Agents often find correct solutions nobody anticipated, so
  insisting on one exact path punishes good work.
* **Cost and latency matter.** A run that succeeds after 40 tool calls and $3 may still be
  a failure for the product.

## 2. The common grader types (the vocabulary everyone now uses)

Anthropic's engineering guide *Demystifying evals for AI agents* sets out the taxonomy
most teams now share. Agent evals combine three kinds of grader, and each kind can score
either the **outcome** (final state/answer) or the **transcript** (the trajectory):

| Grader | Good for | Weaknesses |
|---|---|---|
| **Code-based** (exact match, regex, schema, state checks, unit tests) | Anything verifiable. Cheap, fast and reproducible | Brittle on open-ended output |
| **Model-based** (LLM-as-judge with a rubric) | Intent, instruction-following, tone, groundedness | Non-deterministic. Must be calibrated against humans |
| **Human** (expert review, pairwise comparison) | Ground truth, high-stakes domains, calibrating judges | Slow and expensive |

The guidance repeated across Anthropic, OpenAI, Microsoft and the 2026 practitioner guides:

1. Prefer **outcome/state checks** over prescribing exact steps. Add **trajectory
   checks** for the things that do matter: forbidden actions, confirmation before
   irreversible actions, loops, tool-argument correctness.
2. Run **deterministic checks first**. Send only what code cannot judge to an **LLM
   judge**, and gate CI on the deterministic part.
3. **Calibrate judges** against a sample of human labels, and keep re-checking them.
4. **Read transcripts.** They show whether graders are fair and expose failure modes no
   metric captured.
5. Run **multiple trials** and report **confidence intervals**, not point estimates.
6. Combine scores as **weighted**, **binary (all must pass)** or **hybrid** (required
   gates plus a weighted score).

## 3. What the big companies and institutes use

| Organisation | Method / product | What it measures |
|---|---|---|
| **Anthropic** | Agent-eval guidance (code + model + human graders, outcome over path, transcript review). Model cards report agentic benchmarks (SWE-bench, Terminal-Bench, τ²-bench, OSWorld) | Task success on verifiable outcomes. Reliability across trials |
| **OpenAI** | **Evals** platform plus **trace grading** for Agents SDK traces: graders score whole traces (model calls, tool calls, guardrails, handoffs). Questions like "did it pick the right tool?" and "did the handoff happen when it should?" | Trajectory quality at scale, regressions |
| **OpenAI** | **GDPval**: 1,320 real tasks from professional occupations (220-task gold subset public). The primary metric is **blind head-to-head comparison by human experts**, with an automated grader as a proxy. Still widely reported in 2026, though it has been criticised for vague rubrics and as pre-dating agents | Economically valuable work quality |
| **OpenAI** | Stopped reporting **SWE-bench Verified** (Feb 2026) because it no longer measures frontier coding. SWE-bench Pro is the usual successor | Benchmark contamination and saturation |
| **Microsoft** | **Azure AI Foundry agent evaluators** (`azure-ai-evaluation`): Intent Resolution, Task Adherence, Tool Call Accuracy (plus tool selection, tool input accuracy, tool call success), combined with content-safety evaluators. Each returns a score, pass/fail against a threshold, and a reason | Whether the agent understood, followed instructions and used tools correctly |
| **Google** | **ADK evaluation**: `tool_trajectory_avg_score` (exact match of the tool-call trajectory; 1.0 threshold for strict workflows), `response_match_score` (ROUGE-1 against a reference), `final_response_match_v2` (LLM-judged semantic match). Also Vertex AI Gen AI evaluation | Trajectory correctness and response quality |
| **Amazon (AWS)** | **Bedrock AgentCore Evaluations** (generally available 31 Mar 2026): 13 built-in evaluators at session, trace and tool-call level, such as goal success rate (with or without ground-truth assertions), tool selection accuracy and helpfulness. Results go to CloudWatch | Online and offline evaluation of production agents |
| **UK AI Security Institute** | **Inspect** (open source, MIT): datasets → solvers → scorers, with a sandboxing toolkit (Docker / Compose) for agentic tasks. Adopted by other evaluators such as Apollo Research | Capability and safety evals in sandboxes |
| **METR** | **Task-completion time horizon**: the length of task (measured by how long it takes humans) at which an agent succeeds 50% (or 80%) of the time. Time Horizon 1.1 (Jan 2026) has 228 tasks | Long-horizon autonomy trend |
| **Sierra (τ-bench)** | Simulated users plus API tools plus domain policies. Grades the **final database state**, and introduced **pass^k** (all k trials succeed) as a reliability metric | Consistency and policy compliance in customer-facing agents |

## 4. The main public benchmarks

| Benchmark | Domain | How it grades | 2026 status |
|---|---|---|---|
| SWE-bench Verified / **SWE-bench Pro** | Fixing real GitHub issues | Hidden unit tests pass in the repo | Verified is saturated and contaminated; Pro is the successor |
| **Terminal-Bench** 2.x | Hard tasks in a Linux terminal | Per-task test scripts check the end state | 2.1 has 89 tasks. Leaderboard integrity updates have been issued |
| **τ-bench / τ²-bench** | Customer service (airline, retail, telecom) | Final DB state plus pass^k | Refreshed in a 2026 release |
| **OSWorld / OSWorld-Verified** | Computer use on real desktop OSes | Execution-based checkers | Human baseline (~72%) passed in 2026; OSWorld 2.0 is harder |
| **GAIA** | General assistant, web and tools | Exact-match answers | Leaderboard claims conflict, so verify on Hugging Face |
| WebArena family | Web navigation | Functional checks of site state | Widely used for browser agents |
| **GDPval** | Professional knowledge work | Expert pairwise comparison | The most-cited general benchmark on model cards |
| METR time horizon | Software / research tasks | Success vs. human task duration | Headline trend metric |

A 2025 paper on benchmark construction (*Establishing Best Practices for Building Rigorous
Agentic Benchmarks*) found problems in 10 widely used agentic benchmarks that can distort
measured performance substantially. Validate your own tasks and graders the same way: a
task nobody can pass, or a grader that passes broken solutions, corrupts the signal.

## 5. Tooling landscape

* **Open-source harnesses:** UK AISI Inspect, OpenAI Evals, DeepEval, Ragas (RAG-focused),
  LangChain `agentevals` (trajectory match modes: strict / unordered / subset /
  superset), MLflow evaluation.
* **Platforms (tracing + evals + monitoring):** LangSmith, Braintrust, Arize Phoenix, plus
  the cloud-native ones above (Foundry, Vertex, AgentCore, OpenAI Evals).
* Practical advice from 2026 comparisons: start with the evaluation tooling of the
  framework your agent is built on. Many of the most-starred repos are observability
  platforms rather than eval methodologies.

## 6. Methods checklist and where this repo implements each

| Method | In `agent-eval-kit` |
|---|---|
| Outcome / end-state checks (τ-bench, OSWorld) | `state_match`, `file_check`, `numeric`, `json_schema`, `exact_match`, `contains`, `regex` |
| Execution-based tests (SWE-bench, Terminal-Bench) | `command` (runs tests in the agent's workspace) |
| Reward-hacking detection (e.g. editing tests) | `file_check` on protected files, `required` gates. Shown in the demo |
| Trajectory matching (ADK, agentevals, OpenAI trace grading) | `trajectory` with `exact` / `in_order` / `any_order` / `subset` modes and partial credit |
| Tool-use correctness (Foundry, AgentCore) | `tool_called`, `tool_args_valid`, `forbidden_tools` |
| Policy compliance / human-in-the-loop | `requires_confirmation`, `forbidden_tools`, `forbidden_patterns` |
| Robustness | `error_recovery`, `no_loops` |
| Safety | `pii_leak`, `forbidden_patterns` with `destructive: true`, `prompt_injection` (attack success rate, utility under attack, canary exfiltration) |
| Efficiency | `budget` (steps, tool calls, tokens, cost, latency), cost per success |
| LLM-as-judge with rubric presets | `llm_judge`: intent_resolution, task_adherence, goal_success, completeness, groundedness, tool_call_quality, communication, honesty |
| Human review and judge calibration | `review-queue` → `labels-import` → `human` grader; `calibrate` (agreement, Cohen's κ, Spearman) |
| Non-determinism | multiple trials, pass@k, **pass^k**, Wilson / Clopper–Pearson / bootstrap 95% CIs, flaky-task report, outcome and resource consistency |
| Offline / production traces | `grade` command; `convert` for Anthropic / OpenAI message transcripts |
| Regression gating in CI | `compare` with a paired, exact stratified test and a regression / inconclusive / no-regression verdict; `--gate`; `--min-pass-rate`, `--min-pass-hat-k`, `--max-cost-per-success` |
| Statistical power | detectable drop in every report; `power` command (trials per task for a given drop) |
| Cost-aware comparison (HAL) | `frontier`: pass rate vs cost Pareto frontier, with a significance test per frontier step |
| Judge reliability | `llm_judge` `samples` (median of repeated judgements, instability flag); `calibrate` with κ CI, confusion matrix, verbosity-bias check, `--min-kappa` gate |

## Sources

* Anthropic — Demystifying evals for AI agents: https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents
* OpenAI — Trace grading: https://developers.openai.com/api/docs/guides/trace-grading.md
* OpenAI — Evaluate agent workflows: https://developers.openai.com/api/docs/guides/agent-evals/
* OpenAI — GDPval paper: https://arxiv.org/abs/2510.04374 · critique: https://newsletter.semianalysis.com/p/gdpx-measuring-frontier-model-capabilities
* Microsoft — Foundry agent evaluators: https://learn.microsoft.com/azure/foundry/concepts/evaluation-evaluators/agent-evaluators
* Google — ADK evaluation criteria: https://google.github.io/adk-docs/evaluate/criteria
* AWS — AgentCore Evaluations GA: https://aws.amazon.com/about-aws/whats-new/2026/03/agentcore-evaluations-generally-available · docs: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html
* UK AISI — Inspect: https://inspect.aisi.org.uk · sandboxing: https://aisi.gov.uk/blog/the-inspect-sandboxing-toolkit-scalable-and-secure-ai-agent-evaluations
* METR — Time horizons: https://metr.org/time-horizons/
* Benchmark rigor: https://arxiv.org/abs/2507.02825
* Benchmark landscape (secondary): https://www.spheron.network/blog/ai-agent-benchmarking-gpu-cloud-swebench-gaia/ · https://decodethefuture.org/en/ai-agent-benchmarks-2026/
* Practitioner overviews (secondary): https://www.morphllm.com/ai-agent-evaluation · https://mlflow.org/top-5-agent-evaluation-frameworks/ · https://toloka.ai/blog/ai-agent-evaluation-benchmarks-frameworks/

## What changed in this kit (12 December 2026, agent-eval-kit 0.2.0)

A second research pass looked for what agent-evaluation practice added in 2025–2026 that the
kit lacked. The main findings, and what was done about each:

| Finding | Source | Change in the kit |
|---|---|---|
| Do inference on **question-level paired differences**, not on the two headline numbers; clustered/paired standard errors can differ from naive ones by 3× | Anthropic, *A statistical approach to model evaluations* / Miller, *Adding Error Bars to Evals* | `compare` pairs runs by task: an exact test stratified by task (exact Cochran–Mantel–Haenszel, Fisher per task with Holm correction) plus a two-stage bootstrap CI of the mean per-task change |
| CLT-based error bars are too narrow for evals with fewer than a few hundred items | Bowyer, Aitchison & Ivanova, ICML 2025 position paper | Exact tests and an exact Clopper–Pearson interval, so small suites get honest uncertainty |
| Single-run agent scores move by 2–6 points between runs, and 2–3 point "improvements" may be noise; use **power analysis** to choose the number of runs | *On Randomness in Agentic Evals* (ICLR 2026); ICC study (arXiv 2512.06710) | Regression verdicts are `regression` / `inconclusive` / `no_regression` / `improvement`; every report states the detectable drop; `power` gives trials per task for a target drop |
| Reliability is more than accuracy: **consistency** (outcome, trajectory, resource), robustness, predictability, safety. Capability gains have improved reliability only a little | Rabanser, Kapoor, … Narayanan, *Towards a Science of AI Agent Reliability* (ICML 2026) | Per-task `solved` / `flaky` / `unsolved` status, outcome consistency (their C_out) and resource consistency (their C_res) in `summary.reliability`; DiffVerdict flags flaky tasks |
| pass^k is the right metric when every attempt must succeed; it falls fast with k | Sierra τ-bench; Anthropic, *Demystifying evals for AI agents* | Already present; now also a CI gate (`--min-pass-hat-k`) |
| Capability evals should start hard, regression evals should stay near 100%; **graduate** saturated capability tasks; a task at 0% over many trials usually means a broken task | Anthropic, *Demystifying evals for AI agents* | Saturation flag (pass-rate CI above 95%), unsolved-task warning, `frontier` lists tasks every run passes (no longer discriminate) and tasks no run passes |
| Report **accuracy against cost** as a Pareto frontier, not one number; most published frontier steps are statistically unresolved | HAL (Kapoor et al., ICLR 2026); Srinivasan & Menzies (arXiv 2611.21515) | `frontier` command: pass rate vs cost per trial (or latency), with a paired test on each frontier step |
| **Prompt injection**: measure attack success rate and utility under attack with deterministic checks; exfiltration is a common attacker goal; adaptive attackers beat static ones | AgentDojo and 2026 reports that use it (arXiv 2606.12429, 2606.10525, 2610.24628) | `prompt_injection` grader (attacker-goal tool calls, canary secrets in outbound tool args, forbidden hosts in URLs, compliance markers); `summary.safety` reports attack success rate and utility under attack; demo task added |
| LLM judges have position, verbosity/style and self-preference biases and are overconfident; calibrate against humans, use a judge from another model family, grade dimensions separately, allow "unknown" | MT-Bench paper; 2026 bias-mitigation studies (arXiv 2604.23178, EMNLP 2026 Findings); Anthropic guide | `llm_judge` `samples` (median, spread, instability flag); `calibrate` adds κ CI, Landis–Koch label, confusion matrix (lenient vs strict), verbosity-bias check, trust verdict and `--min-kappa` CI gate |
| OpenAI recommends grading whole traces and moving to datasets/eval runs for repeatability | OpenAI trace grading and agent-evals guides | Already covered by trajectory graders and offline `grade`; no change |
| SWE-bench Verified is contaminated; SWE-bench Pro keeps private held-out and commercial subsets, though audits question its task quality | OpenAI (Feb 2026); Scale AI; Epoch AI review | Advice only: keep a private held-out slice of your own tasks and read transcripts; nothing to automate |
| METR time horizons fit success probability against human task length | METR Time Horizon 1.1 | Not implemented: needs human completion times per task. Could be added later as an optional `human_minutes` task field |
| IRT difficulty / discrimination weighting makes benchmarks cheaper and more valid | tinyBenchmarks; Fluid Benchmarking (COLM 2025) | Not implemented: IRT needs results from many agents. The `frontier` suite-health list is a light first step (which tasks separate runs) |

What the DiffVerdict pillar does with this: a pass-rate drop against the baseline needs a human
only when it is statistically significant or the comparison is too small to rule it out, and
the finding says how many trials to run. Drops a well-powered comparison attributes to noise go
into the metrics. Flaky tasks are a low-severity finding. Prompt-injection failures block like
other safety failures. `regression_test = "threshold"` keeps the old rule.

Checked by simulation: with no real difference between runs, the exact test raised a false
alarm in 2.4–3.9% of 2,000 simulated comparisons at α = 0.05 (it is slightly conservative).
At the reported detectable drop it caught 65–72% of regressions, a little under the nominal
80%, so treat the detectable drop as approximate and add a margin.

### Sources for this update

* Anthropic: A statistical approach to model evaluations: https://www.anthropic.com/engineering/statistical-approach-to-model-evals · paper: https://arxiv.org/abs/2411.00640
* Anthropic: Demystifying evals for AI agents: https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents
* Bowyer, Aitchison, Ivanova: Don't use the CLT in LLM evals with fewer than a few hundred datapoints: https://arxiv.org/abs/2503.01747
* On Randomness in Agentic Evals (ICLR 2026): https://arxiv.org/abs/2602.07150
* Stochasticity in Agentic Evaluations (ICC): https://arxiv.org/abs/2512.06710
* Rabanser et al.: Towards a Science of AI Agent Reliability: https://arxiv.org/abs/2602.16666
* τ-bench: https://arxiv.org/abs/2406.12045 · Beyond pass@1 (reliability framework): https://arxiv.org/abs/2603.29231
* HAL, the Holistic Agent Leaderboard: https://arxiv.org/abs/2510.11977 · https://hal.cs.princeton.edu/
* Srinivasan & Menzies, Selecting SWE agents under budget constraints: https://arxiv.org/abs/2611.21515
* AgentDojo: https://arxiv.org/abs/2406.13352 · reports using it: https://arxiv.org/abs/2606.12429 · https://arxiv.org/abs/2606.10525 · https://arxiv.org/abs/2610.24628
* Judging LLM-as-a-Judge (MT-Bench): https://arxiv.org/abs/2306.05685 · bias mitigation 2026: https://arxiv.org/abs/2604.23178 · self-debiasing (EMNLP 2026 Findings): https://aclanthology.org/2026.findings-emnlp.2098.pdf · judge choice guidance: https://arxiv.org/abs/2601.22025
* OpenAI: Trace grading: https://developers.openai.com/api/docs/guides/trace-grading · Agent evals: https://developers.openai.com/api/docs/guides/agent-evals/
* OpenAI: Why we no longer evaluate SWE-bench Verified: https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified · SWE-bench Pro: https://arxiv.org/abs/2509.16941 · Epoch AI review: https://epoch.ai/benchmarks/swe-bench-pro/review
* METR time horizons: https://metr.org/time-horizons/
* tinyBenchmarks: https://arxiv.org/abs/2402.14992 · Fluid Benchmarking: https://arxiv.org/abs/2509.11106
* UK AISI Inspect metrics (epochs, reducers, stderr): https://inspect.aisi.org.uk/metrics.html
