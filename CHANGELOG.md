# Changelog

Accuracy numbers for every engine version are in [benchmark/REPORT.md](benchmark/REPORT.md).
DiffVerdict was called MergeGuard up to and including 7.2.0.

## 7.7.0 (2026-12-25)

Reviews for Java, Kotlin and Python, for changes that break callers of a public API, and for migrations on tables that
hold rows. No accuracy gain is claimed: on 36 blind pull requests the engine gets 11 right, the same as 7.6.0.

- **Changes that break a public API.** Three rules for Go, JavaScript / TypeScript, C# and Java. `RISK-API-BREAK`: an
  exported or documented name is removed or its signature changes. `RISK-API-FIELD`: a JSON field that clients read is
  renamed or removed, or a request field becomes required. `RISK-API-ROUTE`: an HTTP route is removed or changes its
  method. They ask for a review when there is evidence that others depend on the name, comment otherwise, and never
  block. List your own library paths in `public_api` under `[pillars.risk]`. When the title or description says that the
  change is breaking, they only note it. Moves, renamed parameters, optional parameters and kept aliases stay quiet.
  Decision 0018.
- **Changes that look additive and still break something.** `RISK-ENUM-SHIFT`: a value inserted in the middle of a Go
  `iota` list or a TypeScript enum. `RISK-GO-OMITEMPTY`: a number or flag that disappears from a response when it is
  zero. `RISK-JS-EXPORTS-CLOSED`: a first `exports` map that hides every other file of a package. `RISK-JS-DEP-TO-DEV`:
  a package the code loads moves to `devDependencies`. `RISK-JAVA-CONFIG-KEY`: a renamed `@ConfigurationProperties`
  setting that Spring would ignore.
- **State shared by requests that run at the same time.** `QUAL-JS-REQUEST-GLOBAL`: request data kept in a variable of
  the module. `QUAL-GO-MAP-RACE`: a map that HTTP handlers write without a lock.
- **`AI-STUB` no longer reports input hints.** The word "placeholder" counted anywhere, so every
  `<input placeholder="…">` was reported as unfinished code. Now it counts only in a comment that calls the code itself a
  placeholder. On 10,377 public pull requests the rule goes from 1,128 findings to 29, and no verdict changes.
- **`IN` lists of bound placeholders are not an injection.** `",".join("?" * len(ids))` puts only markers into the SQL
  string; `SEC-SQLI` blocked it.
- **Java, Kotlin and Python reviews.** 24 new rules. Java: swallowed interrupts and exceptions, lost causes and stack
  traces, `equals` without `hashCode`, Spring annotations that have no effect, swapped `assertEquals` arguments, edited
  Flyway migrations, removed Spring routes, `@param` tags for parameters that don't exist. Python: shared default
  arguments, removing from a collection while looping over it, dropped asyncio tasks, coroutines never awaited, blocking
  calls in async code, `requests` without a timeout, a missing `f` prefix, checks inside `pytest.raises` that never run,
  Django data migrations without a reverse or on live models, docstrings that name missing parameters.
- **Migrations on tables that hold rows** (SQL, Alembic, Rails). `RISK-DB-REQUIRED-COLUMN`: a NOT NULL column without a
  default asks for a review, because the migration fails on the first existing row. `RISK-DB-RENAME`: a rename breaks the
  version that is still running. `RISK-DB-LOCK`: a PostgreSQL index or constraint that blocks writes while it is built.
- **`QUAL-CS-DBCONTEXT-PARALLEL`:** one EF Core context used by several queries at the same time asks for a review.
- **`AI-FAKE-SUCCESS`:** a stub that returns success under a comment such as "TODO: call the provider" asks for a review.
- **Three likely defects in one pull request ask for a review,** although each alone is a comment. Set
  `review_on_likely_defects` under `[gates]`; 0 turns it off. Decision 0019.
- **How it was measured.** On two new blind sets (36 pull requests, `benchmark/build_holdout5.py` and
  `build_holdout5b.py`) the engine gets 11 right with these rules and 11 without them, and none of them fired there.
  Most have not fired on a real pull request yet either: see `benchmark/REPORT.md`.

## 7.6.0 (2026-12-24)

The engine now has rules for C# and JavaScript / TypeScript / React, and reports a third fewer findings at medium or
above on 10,377 public pull requests. On a new blind set of 20 cases the engine before the last three rules got 8
right, against 7 for 7.5.0. That is too few cases to call an improvement: see `benchmark/REPORT.md`.

- **C# and JavaScript / TypeScript / React reviews.** 51 new rules in language packs (`diffverdict/langs/`), under the
  quality, testing, risk and documentation pillars. C#: tasks nobody awaits, `async void`, sync-over-async, empty
  catch-alls, `throw ex`, undisposed resources, EF Core migrations that drop data, removed routes, shifted enum values,
  tests without assertions, XML comments that disagree with the signature. JavaScript: effects without cleanup or
  dependencies, mutated state, conditional hooks, responses used without checking `ok`, a forgotten `.only`,
  assertions that are never awaited, `package.json` contract changes. None of them blocks on its own.
- **Three rules for changes that lose something without saying so.** `RISK-SCHEMA-REBUILD`: a Hibernate, Spring or
  Quarkus setting that recreates the database at every start. It blocks in a production profile, asks for a review in
  shared settings, and ignores dev, local and test profiles. `AI-ELIDED-CODE`: code replaced by an assistant's
  `// ... existing code ...`. It blocks when the lines it stands for were deleted. `QUAL-GO-LOCK-HELD`: a Go function that
  returns with a mutex still locked. It asks for a review.
- **A third fewer findings on real pull requests** (medium or above, 10,377 public PRs). `QUAL-NESTING` counts
  control-flow blocks instead of indentation, long functions end where they end, a commented-out block is one finding,
  and more assertion styles are recognised (.NET, Go, Testing Library).
- **`diffverdict review` in a terminal reviews what you have now:** the branch's commits, uncommitted edits and new
  files, against the base branch. The report says what it covered. `--uncommitted`, `--worktree`, `--base BRANCH`
  choose something else, and `--brief` shows only what decides the verdict.
- **`diffverdict rules` and `diffverdict explain RULE`:** what every rule matches, why, how to fix it and how to tune
  it. Findings show their fix, SARIF carries the help text, and a misspelt rule id in the configuration is reported.
- **`--format agent`** for coding agents: what they can fix, what needs a person, and in a local review what was fixed,
  is left or is new since the last run.
- **Inline ignores**, `diffverdict: ignore RULE -- reason`, count in the author's local review only. CI follows them
  only when the base branch's configuration sets `[gates] inline_ignores = true` (decision 0016).
- **The optional AI review sees the code around the change** (`--llm`, off by default): the rest of each edited function,
  callers of what changed, definitions the new lines use, existing tests, and the review rules in the base branch's
  `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md`. It is found with `git grep` in the local checkout, without an index
  or a service, and limited to `max_context_chars` (40,000; 0 sends the diff only). Credentials are redacted from
  everything that is sent. Whether it finds more real problems is not measured yet (decision 0015).
- The AI review looks at correctness, callers, tests and misleading words first. Its default model is
  `claude-opus-5-6`, which needs 30-day data retention; with zero data retention set `model = "claude-opus-5-5"`.
  When the model is unavailable, switching it on no longer raises the score.
- **Fewer false blocks in browser code.** Navigating (`location.hash = "/x"`, `location.href = …`) no longer counts as
  reading user input, so it doesn't turn every `innerHTML` or `window.open(` in the file into a blocking finding.
  Reading the address still does.
- **Fewer false blocks from the documentation and AI-hygiene pillars.** "Draft" in a title marks work in progress
  only as a prefix, in brackets, after a final dash, or in capitals at the start, not as an ordinary word ("fade the
  draft"). A bare markdown fence in a source file no longer blocks when it is inside a multi-line string, heredoc or
  block comment; where that can't be told it asks for a review (in test code: a medium note). Chat phrases, a new
  file that starts or ends with a fence, and any fence in JavaScript, TypeScript or Go code still block.
- A changed comment or a triple-quoted string can no longer hide the code after it from the rules.
- SQL in tagged templates that bind their values (Prisma `$queryRaw`, `sql`) is no longer blocked as injection. Raw
  parts inside them (`sql.raw(...)`) still are.
- New `TEST-SKIP-CONDITION` (low): an existing Go test is now skipped under a condition.
- `AI-UNUSED-IMPORT` no longer reports `from __future__` imports, imports marked `noqa`, or a package's `__init__.py`.
- `DOC-NO-WHY` is now informational: it fired on 47% of recent PRs without telling troubled ones from clean ones.
- **An empty or broken diff is no longer a PASS.** Input without a diff exits with 3 and says why (`--allow-empty`
  keeps the old behaviour). **This can turn a pipeline red** that pipes `git diff` for a change without files.
- Errors are one line with exit code 3, the configuration is found from subfolders, `doctor` accepts every rule mode,
  and `init` without a CI suggests git hooks.
- **Backtest corrections.** PR mode left recent PRs out of the score only if nothing had gone wrong yet, which made
  precision look too high (top-200, v7.5: 30.7% published, 5.4% corrected). Both kinds are now left out. New metrics:
  `risk_ratio`, size-adjusted risk ratios for the gate, each rule and each reviewer concern, and `on_topic_recall`.
- **New blind holdout for the review pillars** (20 PRs in C#, JS/TS, Java and Go, `benchmark/build_holdout4.py`): v7.5
  got 7 right and v7.6 8. No good PR was blocked, but none of the 6 that must not merge was either.
  `benchmark/REPORT.md` lists the misses.

## 7.5.0 (2026-12-21)

There is no 7.4.0: the version follows the engine's measurement name in `benchmark/REPORT.md` (v7.5).

- **Terraform-aware engine (v7.5).** Measured on 546 PRs from 15 leading Terraform module repositories
  (`benchmark/terraform-repos.txt`): FAILs on that set went from 16 (all false blocks) to 1.
  - **Fewer false blocks.** An unquoted HCL value (`password = var.password`, `token = optional(string)`) is an
    expression, not a secret; values that echo their key (`client_secret = "client_secret"`), settings
    (`http_tokens = "required"`) and ARNs are not credentials; mostly-demo values (`"UberSecretPassword"`) and
    credentials in `examples/` configurations are reported at medium instead of failing.
  - **0.0.0.0/0 in context.** Default routes, route destinations and egress rules (`egress {}`,
    `type = "egress"`, `direction = "EGRESS"`, YAML `egress:`) no longer count as open ingress; an inbound rule
    is still caught even when an egress rule follows it. `map_public_ip_on_launch` / `associate_public_ip_address`
    ask for a review instead of failing.
  - **New: RISK-TF-ADDRESS** (high): a resource renamed, or `count` swapped for `for_each`, without a `moved` (or
    `import`) block, so Terraform would destroy and recreate it. **New: RISK-TF-INTERFACE** (medium): a module
    `variable` or `output` removed in a PR that doesn't declare a breaking change (`feat!:`).
  - `SEC-INFRA-WEAKENED` also catches IMDSv1 (`http_tokens = "optional"`). Version-only edits no longer count as
    sensitive-area changes, and a module source that changes host is no longer mistaken for a version bump.
  - `.tfvars`, `.hcl` (Terragrunt, Packer), `.tofu` and `*.tf.example` are read as Terraform; `.terraform.lock.hcl`
    as a lockfile; `*.tftest.hcl` as tests.
- IaC exposure findings (`SEC-PUBLIC-EXPOSURE`, `SEC-OPEN-INGRESS`, `SEC-INFRA-WEAKENED`) in test code are low,
  like the other test-relaxed rules: test fixtures and `*.tftest.hcl` are not deployed.
- A markdown code fence inside a YAML or JSON file (e.g. a `README.yaml`) is no longer reported as pasted chat
  (AI-CHAT-LEAK); in code files it still is.

## 7.3.1

Fixes for `diffverdict init` and step-by-step guides; the engine's decisions are unchanged.

- **`diffverdict init --hooks` works without CI.** In a repository with no CI config and no recognisable
  remote it now installs the git hooks alone, instead of asking for a `--platform`.
- **Gitea / Forgejo: the action by full URL.** `init --platform gitea` writes
  `uses: https://github.com/diffverdict/action@v7`, because Forgejo resolves short action names against its
  own mirror, where the action isn't.
- **Integration guides.** A step-by-step README for every integration in [integrations/](integrations/README.md),
  [docs/how-it-works.md](docs/how-it-works.md) with diagrams and an example report, and the claude.ai skill
  as a download on each release.

## 7.3.0: first public release

The first release published in the [diffverdict](https://github.com/diffverdict) organization,
under the Apache License 2.0.

- **Integrations:** GitHub Action ([`diffverdict/action@v7`](https://github.com/diffverdict/action)),
  GitLab CI, Bitbucket Pipelines, Azure Pipelines, Jenkins, CircleCI, Gitea / Forgejo Actions,
  pre-commit and git hooks, reviewdog, Claude Code plugin, MCP server and a claude.ai skill.
- **`diffverdict init` and `diffverdict doctor`:** set up the integration for your CI in one command,
  and check it locally or inside a CI job.
- **Dependency checks:** new install scripts, git/URL sources, `--extra-index-url`, typosquats, and
  opt-in OSV.dev malware and vulnerability lookups (`--osv`).
- **Verdict actions:** approve low-risk PASS changes, request CODEOWNERS on REVIEW, label PRs
  (`--approve`, `--request-reviewers`, `--labels`; all opt-in, never change the decision).
- **Rule modes and observe mode:** `monitor`, `comment` and `block` per rule; `[gates] mode = "observe"`
  to roll the gate out without blocking anyone.
- **AI provenance:** reports record which coding agents a change declares (trailers, PR text, bot authors).
- **22 more languages treated as code**, and a fix for a regex that could stall on minified bundles.
- **DiffVerdict Cloud client:** `DIFFVERDICT_SERVER` + `DIFFVERDICT_API_KEY` send reviews to the hosted
  service ([docs/platform.md](docs/platform.md)).
