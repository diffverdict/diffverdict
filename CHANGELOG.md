# Changelog

Accuracy numbers for every engine version are in [benchmark/REPORT.md](benchmark/REPORT.md).
DiffVerdict was called MergeGuard up to and including 7.2.0.

## 7.11.0 (2027-01-01)

**The most used languages on GitHub, read as code.** GitHub counts how many people push each language; the ones in the first 50 that DiffVerdict did not
read are added. Checked on 64 more public repositories. Some verdicts get milder: read the last two points.

- **Jupyter notebooks** are reviewed by their code. Text, outputs and pictures no longer count as code or as size. Credentials are still looked for everywhere
  in the file, outputs included.
- **New languages:** Objective-C and MATLAB (`.m` is told apart by what the file holds), Verilog and SystemVerilog, Assembly, GLSL, HLSL, QML, Batch,
  VBScript, AWK, Makefile, CMake, M4, NSIS, BitBake, qmake, Yacc, TeX, Gherkin, and templates in Jinja, Twig, Liquid, Mako and Smarty.
- **Unit tests are not asked for** in hardware descriptions, MATLAB, Assembly, shaders, QML, Batch, VBScript and AWK.
- **Size counts what has to be reviewed.** A change that is large only because of documentation or translations no longer asks for a review.
- **Removing a feature together with its tests** is no longer held against the change when its title names what goes.
- **Fewer false alarms about credentials:** blanks to fill in, package names, names of secrets and sample hosts. Keys are looked for more
  thoroughly, also when a line holds two.
- **SQL:** text made only of constants is not an injection. Dynamic SQL inside a stored procedure, and dropping an index or table whose name Kotlin code fills
  in, ask for a review instead of blocking.
- **Example conversations in notebooks** are not reported as pasted chat text that blocks.
- **The history backtest** no longer stops on commit messages that hold control characters.
- **What gets stricter:** changes in the new languages count for defect risk, so some projects get more reviews: in one hardware project 31 of 396.
- **What it costs:** on the 12,765 changes learned from, 109 verdicts turned to PASS and 4 of them needed a fix later. On 5,055 changes in repositories kept
  unread, it was 34 and 5. Decision 0036 and the report have the numbers.

## 7.10.0 (2027-01-01)

**Fewer wrong findings, more languages.** Learned from 46,000 changes in 123 more public repositories. Some verdicts get milder: read the last point.

- **More languages read as code:** Astro, Cython, D, Odin, Gleam, Elm, Fortran, Pascal, Emacs Lisp, Tcl and Racket, and the files `.gjs`, `.gts`, `.rake`,
  `.gemspec`, `.sbt` and `.nf`. Comments are also read right in Nix, Starlark and Vim script.
- **Tests in more languages are recognised,** and so are their assertions: R, Julia, Lua, Nim, Racket, Odin, Zig, D, PHPStan, MockK, ScalaTest. Recorded outputs and
  test cases kept as data count as tests. "This test checks nothing" needs the whole test in the change.
- **Long and complicated functions** are measured in C, C++, Zig, Dart, Elixir, PowerShell, shell and 15 more languages.
- **Names are no longer taken for secrets:** constants such as `PasswordPreloginFromSdk`, encrypted SOPS values, paths, alphabets. A password made of words
  asks for a review instead of blocking. Random values block as before.
- **Fewer false alarms** about SQL and commands in Ruby and PowerShell, commands without a variable part, debug output, commented code, `any` in TypeScript
  tests, migrations that are not database migrations, `session` and `key` folders about something else, and titles that mention "do not merge".
- **Stricter in one place:** a change that only deletes code in a sensitive file, such as an access check, now asks for a review. Before, it did not count.
- **A comment line with thousands of spaces** could stall a review. It no longer does.
- **What it costs:** on those changes 525 verdicts turned to PASS and 27 of them (5%) needed a fix later, little more than the 3.4% of all passed
  changes. 212 turned from PASS to REVIEW, most in languages that were not read before.Decision 0035 and the report have the numbers.

## 7.9.1 (2026-12-29)

- **Fewer false alarms that block.** HTML written into a page (`innerHTML` and the like) blocked whenever the file read its address
  anywhere. It now blocks when that input can be followed into the value or is read just above it, and asks for a review otherwise.
  Chat phrases and switched-off JWT checks inside a test's strings, and SQL shown on a page or in an SVG, no longer block. Decision 0033.

## 7.9.0 (2026-12-29)

**A change can't switch off its own review, and the answer says what it asks for.** Update if you use the CI gate: before this version one line in a
pull request's `.gitattributes` could keep its code out of the review.

- **A pull request can't hide its own code.** Marking files as binary in `.gitattributes`, or putting carriage returns or form feeds
  inside a line, kept code out of the review, in CI too. Such marks now count only once they are merged. Decision 0028.
- **A coding agent is judged by merged settings.** The Claude Code push check and the MCP tool `review_git` read `diffverdict.toml`
  from the commit the branch started from, as CI does. When the push check can't run, it asks instead of staying silent.
- **CI reviews the right change** in GitLab merged results pipelines, GitLab pipelines of forks and GitHub stacked pull requests.
- **GitHub merge queues work.** Add `merge_group:` below `on:` in workflows made earlier.
- **Over MCP, text that isn't a diff is refused** instead of passed, and `review_diff` takes `allowed_paths`.
- A table where a list belongs in `diffverdict.toml`, or the reverse, such as `ignore = [...]`, is explained instead of crashing.
- **The verdict says what it asks for:** something to fix, a decision for a person, or nothing to fix but a close look. In a test on 7,786
  public pull requests, no finding decided about 1 in 4 REVIEWs, yet the comment listed things to fix. Agents are no longer sent to fix what can't
  change the verdict. No verdict changes.
- **A shorter pull request comment.** Each reason is given once, in plain words, and rule names link to their description. It says how many findings
  were waived, and links to the hosted review when there is one.
- **`diffverdict ignore RULE --path PATTERN --reason "..."`** writes a waiver to `diffverdict.toml`. Every report with a deciding finding says
  how to look up and tune its rule.
- **`[actions] comment_on = "problems"`** posts no comment while everything passes.
- **One false alarm less:** Markdown backticks next to `#{` in Python, JavaScript, TypeScript and Go strings are no longer reported as a
  Ruby shell command.
- **Install it from PyPI:** `uvx diffverdict review` runs it without installing anything; `uv tool install diffverdict` or
  `pipx install diffverdict` keeps it. There is a `--version`.
- **The first command shows something.** On a clean checkout `diffverdict review` names two commands that do. `backtest --path .` works on
  repositories younger than 60 days, and answers in plain words; `--stats` adds the statistics.
- **Git hooks survive.** When the DiffVerdict they were installed with is gone, they use the installed command, or say `NOT CHECKED`
  and let the commit through. `doctor` tests the hooks instead of only finding them. Decision 0030.
- **pre-commit shows the report of a REVIEW,** which it used to hide.
- **More false alarms gone:** a code fence in a comment that starts above the change (JavaScript, TypeScript), AVA and tape
  assertions, OAuth `urn:ietf:params:...` constants, fixed SQL in a shell command such as `sqlite3 "$DB" "UPDATE ..."`, and our own action by tag.
  On 10,377 public pull requests 3 fewer are blocked, and all 3 were wrong.
- **The GitHub Action** says so when the runner's Python is older than 3.11.
- The templates use `actions/checkout@v5`, and the action uses `codeql-action@v4`. Bitbucket's guide no longer offers app
  passwords, which stopped working in July 2026.
- **Coding agents get one answer everywhere.** The MCP tool `review_git` and the push hook now report what `diffverdict review` reports: the
  same defect risk, provenance and scope. MCP answers in the `agent` format by default, and `review_git` says what changed since the last run.
- **Codex and GitHub Copilot:** `diffverdict hook --agent codex|copilot` reviews before the agent pushes. Written from their
  documentation, not yet run in a live session.
- **Claude Code:** the push gate also covers PowerShell and GitHub's MCP tools, and with `DIFFVERDICT_HOOK_ON_STOP=1` Claude is sent back once,
  when it says it is done, for findings it can fix.
- **"Added tests" is checked against added lines:** tests that were only removed no longer count. Two claims in one sentence are both checked.

## 7.8.1 (2026-12-28)

**Fewer good changes are blocked.** A backtest on eight projects showed that nearly all of the 98 merged commits it would have
stopped were false alarms. 15 are left. The gate is looser here on purpose; decision 0026 lists what no longer blocks.

- **Minified and installed files** (`*.min.js`, `node_modules/`) no longer block on a code pattern. Secrets in them still do.
- **Private keys:** an empty key is not reported, and one in test code or a Markdown page asks for a review. Any other key blocks.
- **Not credentials:** `PLACEHOLDER...` values, `$DB_PASSWORD`, `urn:k8s:secret:...`, translated messages, and package names in lock
  files. `app:app@localhost` is a medium finding.
- **SQL:** `$name` inside a C#, Java, Go or Python string is a bound parameter, and an index name in a schema statement asks for a review.
- **Comments people write too,** such as "feel free to adjust", ask for a review instead of blocking.

## 7.8.0 (2026-12-28)

Shows which changed lines no test ran, checks what a description claims, keeps a coding agent inside the paths you allow, and
recognises the tests of more languages. No gain in found defects is claimed: the blind sets are used up, and a new one is needed for that.

- **A review compares what a pull request would show.** `review --git main..HEAD` used the two tips, so work that others
  merged into `main` looked as if your branch had removed it. It now starts where the branch began, and says so when that
  makes a difference.
- **The push gates look at what is pushed.** The Claude Code hook reviewed the last commit, so
  `git add -A && git commit && git push` in one command passed unseen: it now reviews the working tree, and follows
  `git push origin other-branch`, `git switch` and `cd`. The git pre-push hook reads the refs git gives it, and a first push
  to an empty remote reviews every file instead of "nothing to review".
- **`diffverdict review` no longer waits forever** in an agent's shell that leaves standard input open: it reviews the
  working tree, or says what it waits for and stops after 30 seconds.
- **On GitHub and Gitea, a corrected title or description counts.** It is read again on a re-run, and new workflows also
  run on `edited`. **Workflows made earlier need this line** below `pull_request:` to run on an edit:
  `types: [opened, synchronize, reopened, edited]`.
- **Removed tests are for a person to confirm.** The advice said that an explanation in the pull request clears the
  finding. It never did. The gate is unchanged.
- **Fewer false alarms on ordinary code:** a number in a SQLite `PRAGMA`, an emptied `innerHTML` followed by more code on
  the line, `exec(` inside a regular expression, pages about security, files with "migration" somewhere in their path, and
  what `main()` prints. On 10,377 public pull requests 2 verdicts change, both from REVIEW to PASS.
- **Tests are recognised where each language keeps them:** `#[test]` inside a Rust source file, googletest, Catch2, `.phpt`,
  Bats, Tcl, Flutter, Kotlin Multiplatform, Cypress. Removed C++, Rails, Kotest, ScalaTest, Flutter and Bats tests are reported.
  On 10,377 public pull requests 115 verdicts get milder and 9 stricter. Decision 0021.
- **`#` is a comment only where the language says so,** so Swift's `#expect` is no longer "commented-out code".
- **The description is checked against the diff.** "Added tests" without a test, "docs only" with changed code and "updates
  the changelog" without an entry are reported, and so are a migration, a CI change or a new dependency that the text never
  names. Comments only: no verdict changes. Decision 0022.
- **The pull request comment leads with the answer:** the verdict, the findings that decide with their file and fix, then
  why. Scores and the full list are folded.
- **"Since the last push"** in the comment: how many findings are no longer reported, still there and new.
- **Files that were not reviewed are named** in every format: ignored, binary, generated, or cut at very long lines.
- **Changed lines that no test ran.** `--coverage FILE` (or the action's `coverage` input) reads the report your tests already
  make: LCOV, Cobertura, JaCoCo or coverage.py JSON. It is advice; `[pillars.testing] min_patch_coverage` turns a low share into a review.
  Decision 0024.
- **"If this changes, that must change too."** `[[together]]` in `diffverdict.toml` pairs a schema with its migrations, or an API with
  its docs, and says so when only one half changed.
- **Limits for a coding agent.** `diffverdict review --allowed-paths 'src/billing/**'`, or `allowed_paths` in the MCP tool, asks for a review
  when anything else was edited. Decision 0025.
- **Try it on your own history:** `diffverdict backtest --path .` replays the repository's own changes, offline and on any
  host, and starts with the answer: how many it would have passed, sent to review and stopped, and how many of those were
  fixed or reverted soon after. `--compare-config new.toml` lists every verdict that other settings would change.
- **Fairer backtests.** Every commit gets the same 60 days to go wrong (`--follow-up-days`; `--censor-days` still works),
  and squash reverts and backport merges are linked. `calibrate` no longer diverges, and says "keep the model that ships" when a new
  fit is no better. A repository that can't be read is an error, not an empty report. Decision 0023.
- **A missing description is one finding,** not two. `RISK-NO-CONTEXT` is gone; `DOC-NO-DESC` and `DOC-SHORT-DESC` stay.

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
