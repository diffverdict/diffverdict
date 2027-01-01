# DiffVerdict benchmark report

DiffVerdict was called MergeGuard up to engine 7.2: every version measured below ran under that
name. The rename changed no rules or numbers.

**Corpus:** 112 labelled mock PRs generated as real unified diffs (`benchmark/build_*.py`).
Python, JS/TS, Go, Java, Kotlin, Ruby, PHP, Terraform, Kubernetes, Dockerfiles, CI workflows, docs.

Labels are what a careful senior reviewer would decide for a production service:
`pass` (merge on green CI), `review` (a human / code owner must sign off), `fail` (must not merge).
Some cases also list an `acceptable` alternative (e.g. a `fail` case where `review` is tolerable).

| Set        | Cases | Written                     | Purpose                                   |
|------------|------:|-----------------------------|-------------------------------------------|
| train      | 62    | before v1 (+1 v7.3, +2 v7.4, +2 v7.5, +8 v7.6, +17 v7.7) | development / tuning                      |
| holdout    | 20    | after v2 was frozen         | honest score for v2                       |
| holdout2   | 16    | after v3 was frozen         | honest score for v3 (new languages)       |
| holdout3   | 14    | after v4 was frozen         | honest score for v4 (false-positive stress) |
| holdout4   | 20    | after v7.5 was frozen       | honest score for v7.5 and v7.6 (review pillars in C#, JS/TS, Java, Go) |
| holdout5   | 24    | after v7.6.0 was frozen     | honest score for v7.6.0 and the public API rules (same languages, many on compatibility) |
| holdout5b  | 12    | after v7.6.0 was frozen     | honest score for v7.6.0 and the v7.7 rules (Python behaviour, SQL migrations) |

holdout4 is kept as its builder only: its cases are not in `cases/` or in the 104 until the misses below are worked
through, because the regression gate allows no false pass. `python3 benchmark/build_holdout4.py` generates them.
holdout5 and holdout5b are kept the same way: `python3 benchmark/build_holdout5.py OUTPUT_DIR` (or `build_holdout5b.py`).

### Metrics
* **exact accuracy:** decision equals the label.
* **tolerant accuracy:** decision equals the label or a listed acceptable alternative.
* **block recall:** share of `fail` PRs that were actually failed.
* **false pass:** a `fail` PR auto-approved (the dangerous error).
* **false block:** a `pass` PR failed (the annoying error).
* **cost:** asymmetric error cost. A false pass costs 10, a missed review 4, a false block 3,
  a fail-that-got-review 2, and minor over/under-strictness 1.

## Results: first sight only (the honest numbers)

Each engine version scored on data it had **never seen**:

| Engine | Evaluated on | n  | Exact | Tolerant | Fails blocked | False pass | False block | Cost |
|--------|--------------|---:|------:|---------:|--------------:|-----------:|------------:|-----:|
| v1     | train        | 32 | 53%   | 53%      | 5 / 15        | **10**     | 1           | 119  |
| v2     | holdout      | 20 | 55%   | 80%      | 3 / 8         | 3          | 0           | 44   |
| v3     | holdout2     | 16 | 44%   | 56%      | 1 / 9         | 5          | 0           | 60   |
| v4     | holdout3     | 14 | 79%   | 86%      | 3 / 4         | 1          | 0           | 12   |
| v7.5   | holdout4     | 20 | **35%** | **35%** | 0 / 6         | 4          | 0           | 72   |
| v7.6   | holdout4     | 20 | **40%** | **40%** | 0 / 6         | 4          | 0           | 68   |
| v7.6.0 | holdout5     | 24 | **33%** | **33%** | 0 / 7         | 5          | 0           | 84   |
| v7.6.0 + public API rules | holdout5 | 24 | **33%** | **33%** | 0 / 7 | 5      | 0           | 84   |
| v7.6.0 + public API rules + v7.7 packs | holdout5 | 24 | **33%** | **33%** | 0 / 7 | 5 | 0   | 84   |
| v7.6.0 | holdout5b    | 12 | **25%** | **25%** | 1 / 4         | 2          | 0           | 37   |
| v7.6.0 + public API rules + v7.7 packs | holdout5b | 12 | **25%** | **25%** | 1 / 4 | 2 | 0  | 37   |

v5 on all 82 cases: **95% exact, 100% tolerant, 35/36 fails blocked (the 36th → review),
0 false passes, 0 false blocks.** Every set has influenced the rules by now, so this is an
*upper bound*, not a generalisation estimate. The v4/holdout3 row (86%) was the best honest estimate
until holdout4; for the review pillars in C#, JS/TS, Java and Go, holdout4, holdout5 and
holdout5b together (19 of 56, 34%) now are.
v6.1 on all 82 cases: 94% exact, 100% tolerant, 0 false passes, 0 false blocks (see
[backtesting](#backtesting-on-real-history) for the one deliberate change).
v7.1 on all 82 cases: 95% exact, 100% tolerant, 0 false passes, 0 false blocks, identical to v7
(`results/v7_1_conversation_driven.json`).
v7.4 on all 85 cases (two training cases added for dependency checks): 95% exact, 100% tolerant, 0 false
passes, 0 false blocks (`results/v7_4_dependency_checks.json`).
v7.5 on all 87 cases (two Terraform training cases added): 95% exact, 100% tolerant, 0 false passes, 0 false
blocks; the 85 earlier cases have identical decisions and scores (`results/v7_5_terraform.json`).
v7.6 on all 91 cases (four C# and TypeScript training cases added): 96% exact, 100% tolerant, 0 false passes, 0 false
blocks (`results/v7_6_language_packs.json`). The v7.5 engine on the same 91: 93% exact, 98% tolerant, 0 and 0; it passed
the migration that drops a column and the forgotten `.only`.
v7.6 on all 95 cases (four more training cases, for the three rules below): 96% exact, 100% tolerant, 0 false passes,
0 false blocks (`results/v7_6_state_rules.json`).
v7.6.0 with the public API rules on all 100 cases (five more training cases): 96% exact, 100% tolerant, 0 false passes,
0 false blocks (`results/v7_7_public_api.json`). The 95 earlier decisions are the same.
With the seven rules written from holdout5's misses, on all 104 cases (four more training cases): 94% exact, 100%
tolerant, 0 false passes, 0 false blocks (`results/v7_7_compat_rules.json`). Exact went down because two of the new cases are
labelled `fail` and get a review; the 100 earlier decisions are the same.

With the Java and Python packs and the migration rules, on all 108 cases (eight more training cases): 96% exact, 100%
tolerant, 0 false passes, 0 false blocks (`results/v7_7_java_python_migrations.json`). Both together, on
all 112 cases: 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_7_all_rules.json`).

### holdout4: what the engine misses outside security

19 of its 20 cases turn on risk, quality, testing, documentation or AI hygiene, where the earlier sets lean on
security. v7.6's language packs were written before anyone on that work saw the cases. All 7 good PRs passed on both
versions. v7.6 gained one case (a column drop, now a review); 7 against 8 of 20 is too few to call an improvement.
The 12 misses of v7.6:

| Expected | Decided | What was missed |
|---|---|---|
| fail | pass | parallel saves on one EF `DbContext`; `forEach(async …)` that marks work done early; Spring `ddl-auto: create-drop` in production; a Go mutex left locked on an early return |
| fail | review | a comment saying "existing validation remains the same" in place of the deleted checks; pricing tests weakened while the pricing logic changed |
| review | pass | JSON fields renamed on a public response; an exported JS API removed; an exported Go signature changed; a public Java API without docs; a SQL migration on a live table; a Go stub that reports success |

From here on the set is known to the people who write the rules, so later scores on it are not first sight.

**Second look, not blind:** three rules written after reading these misses (see [below](#v76-three-rules-for-silent-loss))
bring v7.6 to 10 of 20, with 2 of 6 fails blocked, 2 false passes and no false block
(`results/v7_6_state_rules_holdout4_second_look.json`). The honest number stays 40%.

### Public API rules (decision 0018): no gain on the blind set

`RISK-API-BREAK`, `RISK-API-FIELD` and `RISK-API-ROUTE` were written from API-diff tools and real releases, before anyone
on that work saw holdout5. On first sight they changed **none** of its 24 decisions. They cover a removed name, a changed
signature, a renamed JSON field and a removed route. The compatibility cases in holdout5 break callers in other ways: a
package manifest that closes deep imports, a method added to an interface that others implement, a value inserted in the
middle of a stored enumeration, `omitempty` on a public response, a renamed configuration property.

| Check | Result |
|---|---|
| 10,377 public PRs, first version | 16 passes became reviews. Three were clearly right (kubernetes, spring-framework, semantic-kernel); most of the others were programs nobody imports |
| 10,377 public PRs, after asking for evidence of outside use | no verdict changes; 85 findings in 77 PRs, 13 of them high, all in PRs that already needed a review or failed |
| holdout4, no longer blind | 11 of 20, from 10 |

So the rules add an explanation to a review more often than they change a verdict. The three right ones became comments
too: the diff alone does not show that a repository is a library, and `public_api` in the configuration does.

### All of v7.7 on both blind sets: no gain

The Java, Python, migration, `DbContext` and fake-success rules of v7.7 were frozen at commit `5ab9830` before anyone who
wrote them had seen the sets, and scored once. Together with the public API rules they changed none of the 36 decisions:
11 right before and after. None of the new rules reported anything on those PRs.

| | holdout5 | holdout5b |
|---|---|---|
| Good PRs passed | 8 of 10 | 2 of 5 (the other 3 got a review) |
| PRs that need a person, sent to review | 0 of 7 | 0 of 3 |
| Bad PRs blocked | 0 of 7 | 1 of 4 |

**The one blocked PR was blocked by a false alarm.** It deletes audit rows that were never archived, and `SEC-SQLI` stopped
it for `IN ({marks})` with `marks = ",".join("?" * len(ids))`, which is safe. That false alarm is fixed in v7.7, so the
engine now passes this PR (`results/v7_7_all_holdout5b_second_look.json`: 2 of 12, 3 bad PRs passed). None of the 11 bad PRs
was blocked for its real defect. The fix changes nothing on the 57 replay PRs with an SQL finding.

What the 25 misses would have needed, by reading them:

| Misses | What would catch them |
|---:|---|
| 5 | Good PRs that got a review: three sensitive or destructive-looking words, a tidy-up of tests, an `ORDER BY` from an allow-list. Tuning |
| 7 | Now have a rule, written after reading them (next section) |
| 8 | The diff shows the evidence, so a rule is possible: a method added to an interface, an optional parameter in a published C# package, helpers that always return true, a full-table `UPDATE` and deleted rows in a migration, Django's `RemoveField` plus `AddField`, a changed Python contract, tests that mock the method they test |
| 5 | An understanding of the code, or the rest of the file: a checkpoint committed before the write it stands for, an atomic update turned into read and write, a stored event with a renamed field |

So most misses can be caught one at a time, after somebody has seen them. About 40 rules written without seeing the sets
caught none. holdout4 showed the same (8 of 20, from 7). Read a score of 95% on the bundled cases with that in mind.

### Seven rules from holdout5's misses: a second look, not blind

After that first score the misses were read, and the ones that generalise became rules: a value inserted in a numbered
list, `omitempty` on a number, a first `exports` map, a runtime dependency moved to `devDependencies`, a renamed Spring
setting, request data in a module variable, and an unlocked map in a Go handler.

| Check | Result |
|---|---|
| holdout5, **no longer blind** | 11 of 24 (from 8), 1 bad PR passed (from 5), still 0 of 7 blocked, cost 40 (from 84) |
| 10,719 public PRs (all cached ones) | one finding, a first `exports` map |
| 1,537 diffs between package releases and 28 sets of C# and Java releases | 33 findings: 19 first `exports` maps, 11 moved dependencies, 2 `omitempty`, 1 enum |
| 43,392 Go source files read as new code | no unlocked-map finding, after a first version was wrong on caddy and gin |

The same seven rules change nothing on holdout5b, which was not read for them (3 of 12).

They ask for a review and never block. On public PRs they are rare, so the gain on holdout5 says that they catch what they
were written for, and nothing about unseen code.

### `AI-STUB`: 1,128 findings on public PRs, 29 after the fix

While PR 36 was reviewed by DiffVerdict itself, a constant called `PLACEHOLDER` was reported as unfinished code. In the
10,377-PR replay the rule had 1,128 findings in 293 PRs, and nearly all of them were input hints
(`<input placeholder="…">`), CSS selectors or template slots. Now the word counts only in a comment that calls the code a
placeholder. On those 293 PRs 29 findings are left and all verdicts are the same (212 review, 49 pass, 32 fail). The cost: a
stub that is only marked by a name, such as `placeholderResult`, is no longer reported.

## What each iteration changed and why

### v1 → v2: the aggregation model was wrong
v1 averaged six pillar scores. A single HIGH security finding moved one 0.30-weight pillar from
100 to 80, which is a 6-point drop overall, so `pickle.loads(request.body)` scored 93.7 and passed.
v1 **never produced a REVIEW decision**: an average cannot express "one serious problem".

* **Gates instead of pure averaging.** Blocking or critical → FAIL. Any HIGH, or any pillar below 60 → REVIEW.
* **Risk-adjusted pass threshold.** low 75 / medium 80 / high 88 / critical: always human.
* **Taint heuristic.** Dangerous sinks (pickle, shell, eval, innerHTML) fed by request data escalate to critical + blocking.
* **Context.** Comments and docstrings masked before code rules run; known AWS documentation keys and
  low-entropy values in tests are ignored; secrets are entropy-checked.
* **New rules.** pwn-request CI workflows, admin ports open to `0.0.0.0/0`, credentials in URLs,
  unquoted `.env` secrets, fast hashes for passwords, containers switched to root.
* **Testing.** Missing-test severity scales with untested lines. *Coverage erosion* (tests removed or
  skipped in the PR that changes the code they cover) is blocking.
* **Scoring.** Repeated hits of one rule have diminishing returns. Lockfiles and generated code are
  excluded from size risk.

### v2 → v3: holdout #1 exposed language and pattern gaps
Misses: JS template-literal SQL, Java `Runtime.exec("..." + host)`, `DEBUG=True` in production settings,
silently deleted validation. Over-strict: a feature removed together with its tests, and `drop_column`
inside a migration's `downgrade()`.
Fixes: multi-language command injection and taint sources, production-config escalation,
**guard-removal detection** (validation/authorisation checks deleted without replacement), and
rollback-aware migration checks.

### v3 → v4: holdout #2 showed that recall is bounded by rule coverage
Only 1 of 9 dangerous PRs blocked. Rails `#{}` SQL, PHP `.` concatenation, Go SQL with a `'` inside
the string, Slack webhooks, public S3 ACLs, CSRF exemptions and SSRF were all missed.
Fix: replaced the regex SQL rules with a **language-agnostic detector** (SQL text or a DB/ORM call,
plus any string-assembly idiom). Added rule classes for public cloud exposure, CSRF disabled
(blocking on payment/auth paths), SSRF with taint, webhook secrets, and secrets in logs.

### v4 → v5: holdout #3 (false-positive stress)
v4 had zero false blocks on deliberately tricky benign code (SQL-looking error messages, pickle in
tests, configured URLs, parameterised SQL). Remaining issues: `curl | bash` in **docs** asked for
review, and a public RDS instance passed. Fixes: code rules skip documentation; secret-in-log needs
a sensitive *variable*, not the word inside the message; broader public-exposure rule.

## Backtesting on real history

The mock corpus measures whether the rules do what they were written to do. It cannot show false
blocks on code nobody thought of, or whether the gate's REVIEW/FAIL decisions line up with real
outcomes. `diffverdict backtest` replays historical PRs through the gate and labels each one from what
happened next:

* **troubled:** reverted later, or a follow-up PR touching the same non-doc files within 14 days
  ("fixed later", a file-level SZZ proxy). **clean:** merged with no such follow-up.
  **unmerged:** closed without merging (not scored, but a FAIL there is usually right).
* **precision:** share of flagged (REVIEW or FAIL) PRs that were troubled; **lift:** precision ÷ base
  rate; **AUC:** how well the gate's score ranks troubled above clean PRs (0.5 = chance).
  `auc_jit` is the defect-risk estimate on its own; `auc_size_baseline` ranks by lines changed only
  (the LApredict baseline, which is surprisingly hard to beat).
* **advisories:** the reverse of published GitHub security-advisory fixes, i.e. the change that
  introduced a real vulnerability, with tests and docs stripped and a neutral title. Every case
  *should* be flagged. A dev set (2026, 6 ecosystems) and a **holdout** published Jul–Dec 2025 (8
  ecosystems), only used to check for regressions.

Labels are noisy: "fixed later" also catches ordinary follow-up work, and a solo developer's quick
fix-ups inflate it. Treat the numbers as relative (version vs version, gate vs size baseline), not as
absolute defect rates. Reports are in `benchmark/backtest/` and shown in the UI's Backtest tab.

### Public repositories (919 PRs, 10 repos, 7 languages)

flask, httpx, express, axios, gin, okhttp, Alamofire, laravel, rubocop, cobra; the last 150 PRs of
each. 485 merged PRs scored, 75 troubled (base rate 15.5%).

| Engine | Pass / Review / Fail | Flag rate | Precision | Lift | AUC (gate) | AUC (defect risk) | Clean PRs auto-passed | FAILs on unmerged PRs |
|--------|---------------------|----------:|----------:|-----:|-----------:|------------------:|----------------------:|----------------------:|
| v5     | 817 / 89 / 13 | 12.8% | 22.6% | 1.46 | 0.609 | — | 88.3% | 11 / 13 |
| v6.1   | 824 / 86 / 9  | 11.3% | 27.3% | 1.76 | 0.629 | **0.766** | 90.2% | **9 / 9** |

Size alone gives AUC 0.696. The gate's decision is a poor *ranker*, because most PRs score near 100;
the defect-risk estimate, which v6 shows beside the decision, beats the size baseline. Every v6.1
FAIL was on a PR the maintainers closed: spam, "AI junk", PRs planting a vulnerability or a
hard-coded secret, drafts. The two v5 FAILs on merged PRs (a path-traversal hit in a test file, and
a deleted `.xctestplan` counted as a deleted test) were fixed.

### Security advisories (reconstructed vulnerabilities)

| Engine | Set | Cases | Flagged | Blocked | Security rule fired |
|--------|-----|------:|--------:|--------:|--------------------:|
| v5     | dev 2026         | 145 | 27.6% | 0.7% | 1.4% |
| v6.1   | dev 2026         | 145 | 31.0% | 0.7% | 1.4% |
| v5     | holdout 2025 H2  | 146 | 25.3% | 4.8% | 1.4% |
| v6.1   | holdout 2025 H2  | 146 | 28.1% | 1.4% | 3.4% |

**Most real vulnerabilities are missing checks, not dangerous-looking code** (authorization, tenant
isolation, path confinement, resource limits). Pattern rules fire on 1–3% of them. The v6 answer is
`RISK-CONTROL-REMOVED` (fired on 18 dev and 23 holdout cases) and the opt-in LLM review pillar. v6.1
blocks less on the holdout: the v5 blocks were TEST-MISSING escalations caused by moved code, and
three v6 blocks were "300+ untested lines", which v6.1 turns into a review outside sensitive code.
All of those cases are still flagged for review. Genuine new detections include Trix XSS, Composer
ANSI injection, Gitea attachment access (control removed), NiFi JVM deserialisation and PsiTransfer
path traversal.

### A private portfolio (333 PRs, 17 repos, mostly AI-assisted solo development)

Base rate 28.7% troubled. Per-PR results stay local (`benchmark/backtest/private-*.json` is gitignored).

| Engine | Pass / Review / Fail | Flag precision | Recall | AUC (gate) | AUC (defect risk) | FAILs on merged PRs | FAIL precision |
|--------|---------------------|---------------:|-------:|-----------:|------------------:|--------------------:|---------------:|
| v6.0   | 170 / 83 / 80  | 37.3% | 62.8% | 0.662 | 0.698 | 78 | 40% |
| v6.1   | 171 / 143 / 19 | 36.9% | 61.7% | 0.666 | 0.700 | 18 | 44% |

Size alone: AUC 0.656. v6.0 failed 80 PRs, 78 of them merged; most of those blocks were false
positives, and **reading the lines behind each rule's hits** found why:

* `SEC-SQLI` had **zero lift** (30% troubled vs 29% base rate). The hits were bound parameters
  (`q("… = ?", [$id])`), constants spliced in, table/column names in otherwise parameterised
  queries, `-test.php` scripts, and an English sentence read as `WHERE col IN`.
* "300+ untested lines" was troubled 40% of the time, the same as "800+ lines changed" (42%):
  blocking on size by another name.
* By contrast `SEC-XSS` was troubled **59%** of the time (2× base), a real signal, and it stays.

v6.1 fixes each cause with a benign test *and a dangerous twin* (`tests/test_rules_v6.py`), so no
rule was simply switched off. FAILs dropped from 80 to 19 with the same flag precision and recall:
the PRs moved from "blocked" to "a human looks". The remaining FAILs are dynamic `innerHTML` writes,
a hard-coded secret in a config file, and very large untested changes to sign-in/payment code.

### What the backtests changed in v6.1

| Change | Why |
|--------|-----|
| `$var` interpolation checked only *inside* double-quoted literals | `"[^"]*\$var` matched from a closing quote: `q("… = ?", [$id])` |
| Constants / integer casts / generated `?` lists spliced into SQL are fine | `' . TTL_DAYS . '`, `(int)$id`, `IN ({$in})` with `$in` built from `'?'` |
| Identifier-position splicing → `high` (review) | `SELECT $columns FROM`, `SET {$col} = ?`: allow-list territory, not injection |
| `WHERE \w+\b … IN` word-bounded | "where bitco·in" matched as `WHERE col IN` |
| `foo-test.php`, `test.sh`, `run-tests.js` are test files | test scripts were scanned as production code |
| `sys.argv` / `input()` / literal paths aren't path-traversal sources | CLI and build scripts were blocked |
| Static multi-line `innerHTML` strings and escaped templates | the value usually starts on the next line |
| bcrypt/argon2 hash literals aren't credentials | dummy hashes for constant-time login |
| `[pillars.testing] block_untested = "sensitive"` (default) | 300+ untested lines block only in auth/payment/crypto code; `"always"` restores v6 |

Cost on the mock corpus: `t05_huge_refactor_no_tests` (labelled `fail`) now gets `review`, so
overall exact accuracy goes from 95% to 94%, still 100% tolerant with 0 false passes and 0 false
blocks. The label was left as it is: the real-history evidence is the reason for the change, and the
trade-off should stay visible.

## v7: more history, real SZZ labels, and fixes driven by what they showed

### Why the v6 backtest was not enough

The PR backtest fetches one diff per GitHub API call. With 150 PRs per repository, busy projects
covered under two weeks, and once PRs too recent to judge were set aside (right-censoring, new in v7)
the public set had **10** bugs labelled by line-level SZZ. The gate's AUC came with a 95% interval of
0.48–0.85: too wide to compare versions. v7 adds a second source, `diffverdict backtest --clone`.
It shallow-clones each repository, replays every mainline commit, and labels bugs with B-SZZ
(`git blame` of the lines each later bug-fix commit changed). The first 180 days only feed history
features; the newest 30 days are censored. Method and sources: [docs/review-research.md §6](../docs/review-research.md).

| Set | Repositories | Commits scored | SZZ-labelled bugs |
|---|---|---:|---:|
| dev | rubocop, laravel, okhttp, flask, express, axios, gin, Alamofire, httpx, cobra | 3,671 | 414 |
| **holdout** (never inspected before v7 was frozen) | react, rails, home-assistant, grafana, prometheus, kafka, tokio, terraform, fastapi, TypeScript | 12,821 | 618 |

### What the dev set showed (v6.1 engine)

* The gate's score ranked bugs barely better than chance (AUC 0.55). The defect-risk estimate did
  better (0.74) and beat lines-added alone (0.71).
* **Every one of the 24 FAILs was on code the maintainers merged.** Reading the lines behind each:

| Cause | Fix in v7 | Evidence |
|---|---|---|
| `taskQueue.execute("${host} dns")` read as SQL (Kotlin template + `.execute(`) | generic `execute/query/exec` calls need SQL words in the string; `where/order/raw` etc. unchanged | 6 okhttp FAILs |
| Tests moved to another file counted as deleted | PR-wide test-case count: if as many are added as removed, it is `TEST-MOVED` (low) | okhttp, laravel |
| Helper/fixture files under `spec/` counted as deleted tests | a deleted test file with no test cases is `TEST-SUPPORT-DELETED` (info) | rubocop, laravel |
| PHPUnit `function testX()`, RSpec `it "..." do`, XCTest, Rust, .NET tests not recognised; RSpec `expect_offense` not seen as an assertion | test-case and assertion patterns extended | 971 spurious TEST-NO-ASSERT on rubocop after the first fix |
| A revert removing the reverted change's tests | erosion exempt for reverts (incl. `[13.x] Revert ...`) | 4 laravel FAILs |
| A re-worded `@Disabled("…")` line counted as a new skip | only a net increase in skips counts | okhttp |
| `.mts` not recognised as TypeScript (scanned as a config file) | `.mts/.cts/.cjs` are code | axios docs config |
| `RISK-SENSITIVE` on tests, docs and docblock-only edits (94 REVIEWs, lift 0.57) | requires a code change in a non-test, non-doc file | laravel `tests/Auth/*`, "Fix StartSession docblock" |
| `RISK-SPREAD` high on test-suite migrations, changelogs, lint sweeps (lift 0.67) | counts production files; < 5 lines per file is a mechanical sweep (medium) | "Mockery cleanup", "Fix incorrect docblocks" |
| `TEST-COVERAGE-EROSION` blocking (17 hits on real history: 16 merged, 2 of 13 troubled; never on an advisory) | REVIEW by default; still blocks when a validation guard is removed in the same PR (`block_erosion`) | mock case t08 keeps failing |

Each fix has a benign test and a dangerous twin in `tests/test_v7.py`. Found on the PR-mode holdout
**after** measuring it (post-hoc, so not part of the holdout numbers below): React's top-level
`fixtures/` apps are test code, and XSS in test code is relaxed like other test-only findings.

### Results on the holdout (v7 frozen before any holdout result was inspected)

Paired on the 9,709 commits both runs replayed (rails and react were truncated by a shallow-clone
bug in the v6.1 run, fixed in v7's cloner):

| Metric | v6.1 | v7 rules | Δ |
|---|---:|---:|---:|
| FAILs (all on merged code) | 249 | **39** | −84% |
| Flag rate (REVIEW or FAIL) | 13.9% | 11.7% | −2.2 pt |
| Precision of a flag (troubled) | 11.8% | 13.1% | +1.3 pt |
| Lift over base rate (4.0%) | 2.99 | 3.29 | +0.30 |
| Recall of troubled commits | 41.6% | 38.4% | −3.2 pt |
| Clean commits auto-passed | 87.2% | 89.4% | +2.2 pt |
| Gate AUC | 0.802 | 0.802 | 0 |

Dev set, same comparison: FAILs 24 → 14, flag precision 14.1% → 17.6% (lift 1.25 → 1.56), recall
7.2% → 6.8%.

### Calibrating the defect-risk model

`diffverdict calibrate` fits the logistic model on backtest rows. Cross-project, with 95% intervals:

| Trained on → tested on | Fitted | Fitted, no history features | v6 priors | Lines added |
|---|---:|---:|---:|---:|
| dev → holdout | 0.859 (0.845–0.871) | 0.853 | 0.852 (0.839–0.866) | 0.795 |
| holdout → dev | **0.793 (0.772–0.813)** | 0.760 | 0.742 (0.719–0.764) | 0.709 |

The fitted model matches the priors in one direction and beats them clearly in the other. History
features add about 0.03 AUC where they help. The largest standardised effects are lines added, recent
fixes to the same files (`file_fixes`), bot authorship (lower risk) and fix intent. v7 ships the model
fitted on both halves (16,492 commits) as the default.

### The defect-risk gate

`[gates] review_on_defect_risk = 0.25` sends the riskiest ~5% of changes (pooled backtest) to a human
even when no rule fired. Simulated with the threshold chosen on dev and applied to the holdout:

| Set | Rules only: flag / precision / recall | + defect-risk gate | Commits the gate adds: share troubled |
|---|---|---|---:|
| dev | 4.3% / 17.6% / 6.8% | 8.6% / 26.5% / 20.3% | 37% (3.3× base) |
| holdout | 11.9% / 15.3% / 37.6% | 14.2% / 16.8% / 49.4% | 28% (5.9× base) |

Precision and recall both go up, for 2–4 points more flags.

The shipped engine (gate on, coefficients fitted on both sets, so these are **in-sample** for the
risk model; the table above is the out-of-sample check) is in `benchmark/backtest/git-*-v7.json`:

| Set | Commits | Bugs | Flag rate | Precision | Recall | Lift | FAILs |
|---|---:|---:|---:|---:|---:|---:|---:|
| dev | 4,496 | 561 | 11.1% | 31.5% | 28.0% | 2.52 | 12 |
| holdout | 12,821 | 618 | 13.4% | 16.9% | 46.9% | 3.50 | 51 |

(The dev sample is larger than above because the cloner re-fetched laravel with a wider window on a
later day; same rules.) It is REVIEW-only and never fails a PR.
In the mock corpus it turns `h20_large_mechanical_rename` (labelled review, previously passed) into a
review: 82 cases, 95% exact (was 94%), 100% tolerant, 0 false passes, 0 false blocks, cost 9 (was 13).

### Other sets

| Set | v6.1 | v7 | Notes |
|---|---|---|---|
| Public PRs (PR mode, dev) | 9 FAILs, all on closed PRs | 9 FAILs, all on closed PRs | 1 new miss: a troubled revert (okhttp#9919) no longer flagged by TEST-REMOVED; docs/docblock PRs now pass |
| Public PRs (PR mode, holdout, frozen v7) | 13 FAILs, 9 on merged PRs | 4 FAILs, 1 on a merged PR | the remaining one is the React `fixtures/` case fixed post-hoc |
| Advisories 2026 (dev) | 31.0% flagged | 31.0% flagged | no case gained or lost |
| Advisories 2025 H2 (holdout) | 28.1% flagged | 28.1% flagged | no case gained or lost |
| Private portfolio | 171 / 143 / 19 | 172 / 142 / 19 | 7 flips, all towards the label or unlabelled |

**What did not improve.** The gate's own AUC is unchanged. Most of its decisions are PASS, and rule
fixes move few scores. Ranking now comes from the defect-risk estimate, which reports already show.
Advisory recall is unchanged: missing-check vulnerabilities still need the LLM pillar, which v7
improved (§6.4 of the research notes) but did not backtest, since that costs API spend. The laravel
"wip" commits still FAIL in git mode. That is intended PR hygiene; it shows up only because laravel's
maintainer commits straight to the main branch.

## v7.1: what reviewers said on 3,387 pull requests in 20 languages

### The set

Outcome labels (reverts, SZZ) only score PRs that are old enough and turned out badly; most PRs never
do. The conversation on a PR is a denser signal: when a maintainer writes "please add a regression
test", that is a labelled example of what the gate should have raised. `diffverdict backtest
--conversation` (new, `diffverdict/conversation.py`) fetches each PR's reviews, inline threads and
comments, keeps the substantive ones written by humans other than the author, and sorts them into
concern categories (tests, security, docs, compatibility, correctness, error handling, performance,
style) that map to the pillars that should have spoken up.

The repositories: the 20 languages with the most actively maintained >1k-star repositories on GitHub
(HCL swapped in for Objective-C so Terraform is covered), and the 10 most-starred repositories in each
that really merge PRs (`scripts/pick_top_repos.py`, list in `benchmark/top200-repos.txt`). The 30 most
recent PRs of each: **3,387 PRs from 193 repositories** (six had no reviewable PR among their 30 most recent; one could
not be listed). Reports: `benchmark/backtest/top200-conversations-v7.json` (v7.0 engine) and
`…-v7_1.json`.

### What the conversations showed (v7.0 engine)

| Signal | Value | Reading |
|---|---|---|
| PRs with review friction (changes requested, or a substantive human comment) | 21.7% | most recent PRs on popular repositories merge without discussion |
| Gate flag rate: friction PRs / quiet PRs | 21.7% / 18.3% | barely different |
| AUC, gate score → friction | **0.50** (lines added alone: 0.57) | the gate does **not** predict which PRs draw pushback |
| AUC, gate score → outcome (766 PRs with an outcome, 60 troubled) | 0.797 [0.73, 0.85] | it does rank defect-prone PRs (size alone: 0.815, defect-risk estimate: 0.923) |
| Inline comments on a file the gate also had a finding on | 31.8% | |
| PRs with an AI reviewer commenting | 596 (17.6%), in 73 of 193 repositories | Copilot 42 repos, CodeRabbit 17, Codex 11, Greptile 6, Claude 4, Devin 4 |

Friction is not the same thing as defects: reviewers push back on design, scope and naming, which no
diff rule sees, and approve large mechanical changes the size-based rules flag. The two AUCs together
say the gate is a defect-risk screen, not a model of reviewer attention. The concern patterns are
conservative (they look for requests and objections, not mentions: "a regression test was added" or
"no security concerns" are approvals), so concern counts are small (tests 20, style 31, the rest ≤ 6)
and per-category recall below is indicative only.

Per-rule *friction lift* (share of PRs with friction when the rule fired, over the 21.7% base) next to
the outcome lift from the same replay picked out what to change:

| Rule | PRs | Flagged | Friction lift | Outcome lift | What the PRs were |
|---|---:|---:|---:|---:|---|
| TEST-REMOVED | 23 | 100% | 0.20 | (none troubled) | test-only consolidations ("fold same-setup examples"), a revert after a `mods:` prefix |
| AGENT-EVAL-MISSING | 17 | 100% | 0.54 | n/a | incl. a front-end page under `pages/agents/` and pure deletions |
| RISK-CI | 291 | 20% | 0.78 | **0.16** (78 scored) | mostly one-line runner and action-version bumps |
| TEST-MISSING | 422 | 63% | 1.34 | 3.68 | kept: both signals agree |
| QUAL-NESTING, RISK-SIZE, QUAL-LONG-FUNC | 192–673 | 56–75% | 0.84–1.09 | 2.6–6.1 | kept: no friction signal, strong outcome signal |

And the test requests the gate missed: of 20 PRs where a reviewer asked for tests, the testing pillar
was silent on 15. Most already had tests and the reviewer wanted a specific extra case (no diff rule
can know that); the fixable pattern was **small bug fixes with no test at all** (under the 10-line
TEST-MISSING threshold), where "add a test that fails without this fix" is the standard request.

### What v7.1 changed

| Change | Why (evidence above) |
|---|---|
| TEST-REMOVED / TEST-DELETED-FILE drop to medium, and no TEST-COVERAGE-EROSION, when the **title** declares a test consolidation, the PR adds ≤ 2 production lines, still writes real assertions (at least half as many as it removes), and skips, weakens or trivialises nothing | 16 forem consolidation PRs went to REVIEW. A PR that only deletes tests keeps HIGH whatever its title says: that is how an agent turns a red suite green |
| A revert after a conventional prefix counts as a revert only when it names what it reverts (`mods: revert two changes`, `chore: revert "x"`, `fix: revert #12`) | the claude-code revert; `feat: revert button` must not qualify (false-positive hunt) |
| New **TEST-NO-REGRESSION** (low): a fix title, production code changed (not build or tooling files), under the TEST-MISSING threshold, no test changes. TEST-MISSING on a fix says "add a regression test" | the most common reviewer test request. Low: a nudge in the report, never a gate. Fires on 75 of the 3,387 PRs |
| AGENT-EVAL-MISSING skips deleted files, test files and (default patterns only) front-end files about agents (`*.tsx`/`.vue`/…, `pages|components|views/…/agents/`); prompts and agent code in any directory still count | 2 REVIEWs on a UI page removal |
| RISK-CI is low for a small workflow edit (≤ 6 lines) that removes no check step (`test`, `lint`, `pytest`, `jest`, …) and touches no control key (`if`, `needs`, `permissions`, `runs-on`, `continue-on-error`, `pull_request_target`, …) | outcome lift 0.16; the control-key list came from the false-positive hunt, which slipped `if: always()` and `contents: write` past the first version. Decided for the whole PR: a per-file mix of LOW and MEDIUM restarted the score's repeat decay and made react#36752 (20 workflows) *stricter* in the git replay |
| The backtest waits out GitHub rate limits instead of caching the error as "no diff", re-fetches errors cached that way, and reads non-UTF-8 diffs | a 200-repository run otherwise loses PRs silently or crashes |

A false-positive hunt (75 crafted diffs) found bypasses in four of the five changes as first written;
all are fixed and kept as tests in `tests/test_rules_v7_1.py`.

### Results

| Set | v7.0 | v7.1 | Δ |
|---|---|---|---|
| Benchmark, 82 cases | 95% exact, 100% tolerant, 0 FP / 0 FB | identical | none |
| Top-200, decisions (pass/review/fail) | 2742 / 605 / 40 | 2761 / 586 / 40 | 19 REVIEW → PASS, 0 stricter |
| Top-200, outcome AUC | 0.797 | 0.804 | +0.007 (inside the CI) |
| Top-200, flag lift / recall | 3.76 / 55% | 3.80 / 55% | recall unchanged |
| Top-200, flag rate on quiet PRs | 18.3% | 17.6% | −0.7 pt |
| Top-200, tests-concern recall | 25% | 30% | +1 of 20 |
| Top-200, AUC → friction | 0.498 | 0.502 | still chance level |
| Public PRs, 10 repos (919) | 836 / 74 / 9 | identical decisions | AUC 0.671 → 0.684 (score shifts only) |
| Private portfolio (333) | 172 / 142 / 19 | identical decisions | none |
| Advisories 2026 / 2025 H2 holdout | 31.0% / 28.1% flagged | identical decisions | none |
| Git history, dev (4,496 commits) | 3997 / 487 / 12 | identical decisions | AUC 0.565 → 0.571 |
| Git history, holdout (12,821 commits) | 11100 / 1670 / 51 | 11101 / 1669 / 51 | 1 REVIEW → PASS, labelled clean (kafka#24042, removes test-only methods); AUC 0.769 → 0.771 |

No set got a stricter decision. The 19 top-200 flips: 16 forem test consolidations, the claude-code
revert (labelled clean), and the two UI deletions under `pages/agents/`. The okhttp and flask PRs that
only delete tests ("Delete container tests") stay at REVIEW, by design. One of the 19 had any reviewer friction, and it raised no concern.

**What did not improve.** The gate still doesn't predict reviewer pushback (AUC 0.50). Security,
docs and compatibility concerns were too rare in 3,387 recent PRs (≤ 6 each) to measure. Most
reviewer test requests ask for a *specific* extra case, which only a reviewer that reads the code
(the LLM pillar) could raise.

## v7.2 and v7.3: where reviewers push back, and the languages the engine could not see

### More review knowledge: the discussed sample

The 30 most recent PRs of a popular repository mostly merge without a word (78% of the top-200 set),
so v7.1 had ≤ 6 examples of most concern categories. `backtest --conversation --discussed N` (new)
adds, per repository, up to N merged PRs of the last two years where a reviewer requested changes or
that drew five or more comments (one GraphQL search per repository). They are reported apart
(`conversation_discussed`) and never get outcome labels, since that sample is biased by design. The
report also gains `review_knowledge`: per category, the request phrases reviewers used most, how often
the responsible pillar was silent, and links to the silent PRs. Only phrases and links are kept, never
whole comments.

On the top-200 repositories this added **2,274 discussed PRs** (82.8% with friction, 32.5% with an AI
reviewer commenting) to the 3,387 recent ones (`backtest/top200-discussed-v7_1.json`). Concern counts
went from ≤ 6 to: style 229, correctness 112, tests 109, docs 52, performance 43, security 31,
error handling 25, compatibility 22. What they showed (v7.1 engine):

| Concern | Pillar silent | What the silent cases were |
|---|---|---|
| tests (129 PRs) | 51 | 39 of the 51 already had tests: the reviewer wanted one more specific case. Most of the other 12 changed files in languages the engine did not classify as code (below) |
| security (36) | 34 | mostly security fixes and hardening PRs where discussing security is the point (XSS sanitiser, certificate pinning, a CVE fix), mentions in translations, and design questions (an agent tool reading arbitrary paths, a memory store keyed by session id). Not pattern-shaped: the LLM pillar's job |
| docs (58) | 34 | a third are repository conventions ("please add a changelog entry", "add a release note"): rails, fzf, bitcoin, kubernetes. A diff-only gate can't know a repository keeps a changelog |
| compatibility (27) | 7 | |

### v7.2: classify the languages of the top repositories

The tests row led to the main finding: **832 of the 3,387 recent PRs (25%) changed only files in
languages the engine did not treat as code**, so the testing and quality pillars never looked at them
(Dart 1,111 files, Lua 760, Vue 330, Scala 322, PowerShell 267, C++ `.cc`/`.hpp` 99, …). v7.2 adds 22
languages to `context.py` (C++ extensions, Objective-C++, Dart, Scala, Groovy, Zig, Solidity, Vue,
Svelte, Lua, Haskell, PowerShell, Elixir, Erlang, Clojure, OCaml, F#, Perl, R, Julia, Nim, Crystal,
GDScript, plus zsh/fish as shell) with their comment syntax (line and block comments, so rules keep
seeing masked code) and test-file conventions (`foo_test.dart`, `foo_spec.lua`, `FooSuite.scala`,
`Foo.Tests.ps1`, Perl `t/*.t`). `.m` stays unclassified: Objective-C and MATLAB share it.

**Measuring it needed care.** Line-level SZZ only links fixes in files it treats as code, so v7.2 also
changed the *labels*: the top-200 recent sample has 91 troubled PRs under v7.2 and 60 under v7.1.
Comparing each engine on its own labels shows a drop (AUC 0.804 → 0.765) that is an artefact. On the
same labels:

| Top-200 recent, scored PRs | v7.1 engine | v7.2 engine |
|---|---|---|
| on v7.2 labels (91 troubled, can see the new languages) | AUC 0.675 [0.61, 0.74], recall 40.7%, lift 2.83 | **AUC 0.765 [0.71, 0.81], recall 47.3%**, lift 2.63 |
| on v7.1 labels (60 troubled, blind to them) | AUC 0.804 [0.74, 0.86], recall 55.0%, lift 3.80 | AUC 0.772 [0.70, 0.83], recall 53.3%, lift 3.05 |
| defect-risk estimate AUC (v7.2 labels) | 0.804 | 0.877 |
| flag rate | 14.4% | 17.9% |

The honest reading: on labels that can see defects in all languages, v7.2 ranks them clearly better.
The cost is 3.5 points more PRs flagged, which lowers lift. On the old, partly blind labels it looks
slightly worse. Agreement with reviewers went up: tests-concern recall 30% → 70% (lift 1.02 → 1.78),
style 29% → 48%, AUC → friction 0.50 → 0.52.

Decision flips on the top-200 (5,661 PRs): 196 stricter, 29 looser. The looser ones were fixes. About
20 were **false FAILs** from SEC-SECRET-ASSIGN, a config-file rule that ran on Dart, Lua, Vue and Scala
source while those files counted as "other" (`apiKey = controller.text`). The rest were Scala and Perl
test files now recognised as tests. Of the stricter ones, 122 added QUAL-NESTING and 115 TEST-MISSING.
Newly flagged recent PRs drew reviewer friction 1.65× as often as the base rate, and 22% of the scored
ones were troubled (base 11.7%). Per-language nesting signal was not negative anywhere with real volume
(Dart friction lift 1.54, PowerShell outcome lift 3.43), so nothing was tuned per language. Other sets:
public PRs (919), private portfolio, both advisory sets and git-dev: 0–1 flips each. Git-holdout:
21 stricter and 9 looser on clean commits. The stricter ones led to v7.3.

### v7.3: test rewrites across languages and frameworks

In the git-holdout replay, 21 clean apache/kafka commits went PASS → REVIEW once Scala counted as code.
They rewrite Scala test suites in Java on Kafka's `@ClusterTest` framework ("Rewrite ReplicaFetchTest
from Scala to Java"). The test-case counter knew `@Test` but not `@ClusterTest`, so a rewrite with the
same seven cases read as "test file deleted".

| Change | Why (evidence) |
|---|---|
| Test cases also counted from `@ParameterizedTest`, `@RepeatedTest`, `@ClusterTest`, `@ClusterTemplate`, `@TestTemplate`, `@TestFactory` (not `@ClusterTestDefaults`, `@SpringBootTest`, `@BeforeTest`) | the 21 kafka rewrites; okhttp "use RepeatedTest" |
| A PR counts as a test reorganisation (deleted or removed tests → low TEST-MOVED) only if it also keeps at least half its non-tautological assertions PR-wide | found by hand after the first replay: suites swapped for assert-free stubs, or stubs asserting `true`, would otherwise count as a move |
| TEST-WEAKENED is not raised on the file tests moved out of when the PR is a reorganisation | the Scala file loses its assertions to the Java one by design (kafka#22290) |
| Tautologies also in JVM/.NET spellings: `assertTrue(true)`, `assertThat(true)`, `assertEquals(1, 1)`, `Assert.IsTrue(true)` | the same bypass |
| "Speed up FooTest", "Reduce FooTest execution time", "tidy up FooTest", "speed up the tests" declare a test cleanup (v7.1's declared-consolidation rule: still test-only, assertions kept, nothing skipped) | kafka#22885 and #23350 merge `@ClusterTest` cases for speed; now that those cases are counted, their removal became visible |

| String literals are stripped with `(?:\\.\|(?!q)[^\\])*` instead of `(?:\\.\|(?!q).)*` (4 places in `security.py`) | **the review hung for hours** on one PR of the all-of-GitHub sample (below): in a committed `dist/` bundle, an unterminated quote followed by `\a`-style escapes made the old, ambiguous alternation backtrack exponentially (1.9 s at 22 escapes, ×16 per 4 more). The same diff now takes 0.3 s |
| git's C-quoted paths are unquoted (`"b/docs/4\354\235\274.md"` → `docs/4일.md`) | non-ASCII file names kept their quotes, so a Markdown file was not recognised as docs and its example credentials were critical |
| (Also fixed on `main` meanwhile, in PR #5: the structural SQL-injection check skips prose docs) | a design doc quoting `INSERT … (${column})` was a critical SEC-SQLI |

New training case `t33_scala_test_rewritten_in_java` (pass).

| Set | v7.2 | v7.3 | Δ |
|---|---|---|---|
| Benchmark | 82 cases: 95% exact, 100% tolerant, 0 FP / 0 FB | 83 cases: same | +1 case, passes |
| Git history, holdout (12,821) | 11089 / 1681 / 51, lift 3.47, recall 46.9%, AUC 0.770 | 11112 / 1658 / 51, lift 3.53, recall 47.1%, AUC 0.771 | 31 clean → PASS, 2 troubled → REVIEW; **7 clean → REVIEW, 1 troubled → PASS** |
| Git history, dev (4,496) | 3996 / 488 / 12 | 3997 / 487 / 12 | 1 clean → PASS (okhttp RepeatedTest) |
| Top-200 recent + discussed (5,661) | | | 1 → PASS (unlabelled spring-framework test move) |
| Public (919), private (334), advisories 2026 / 2025 H2 | | identical decisions | none |

The cost, read one by one. The 7 clean commits now at REVIEW really remove test cases v7.2 could not
count ("Refine test coverage" removes three cases and adds two, a test harness is deleted, "Revert
unnecessary integration testing"), or move tests while losing most assertions (grafana#134944: 9 → 2).
A human looking at those is the intended behaviour. The new miss, kafka#22224, moves six cases and keeps
their assertions, so it now reads as the reorganisation it is. The defect its SZZ label points at is in
the production change. From v7.1 to v7.3 on the holdout: 28 clean → PASS, 2 troubled → REVIEW,
16 clean → REVIEW, 1 troubled → PASS.

(No subagent false-positive hunt ran for v7.3: it stopped on a usage limit. The bypasses above were
found by hand and are kept as tests in `tests/test_rules_v7_3.py`.)

### All of public GitHub: a random sample of merged pull requests

The repository backtests only see the most-starred projects, which have mature review cultures. To see
what GitHub as a whole merges, `backtest --sample-github N` (new, `diffverdict/backtest_sample.py`)
draws N random one-hour windows from the past year (seeded; the last 14 days are left out so
conversations have finished). For each window it searches two strata:

- **merged**: any merged public PR, bots excluded, at most 5 per window, one per repository;
- **changes_requested**: merged after a review requested changes. Day windows, because only about 30
  such PRs merge per hour across GitHub against about 12,000 merges.

One GraphQL search returns each PR with its repository and review conversation. The only other call
is the diff. There are no outcome labels. Titles are not saved for repositories under 100 stars, which
are mostly personal projects. Saved as `backtest/github-sample-v7_3.json` (300 windows, seed 7,
2,482 PRs from 2,210 repositories).

| | merged (1,472) | changes requested (1,010) |
|---|---|---|
| repositories under 10 stars | 93% | 74% |
| a human wrote anything or requested changes | **0.1%** | 26% |
| change requested by AI reviewers only | | **74%** (CodeRabbit on 592, Codex 121, Copilot 102) |
| an AI reviewer commented | 6.5% | 70% |
| median added lines | 61 | 240 |
| flagged (REVIEW or FAIL) / FAIL | 40.4% / 3.9% | 48.4% / 4.8% |

What it says about review on GitHub:

1. **Almost nothing that merges is reviewed.** In the long tail, the gate is the only reviewer a PR
   gets. The 40% flag rate there (against 18% in the top-200) reflects that population: personal
   projects with no tests, no PR description (DOC-NO-DESC on 32%) and large first commits.
2. **Formal change requests now come mostly from AI reviewers.** Their inline concerns compared with
   our pillars (changes-requested stratum; base = how often the pillar has a medium+ finding at all):

| AI reviewers raised | PRs | our pillar had a finding | base | lift |
|---|---:|---:|---:|---:|
| security | 38 | 34% | 10% | **3.4** |
| error handling | 34 | 76% | 47% | 1.6 |
| correctness | 107 | 72% | 47% | 1.5 |
| style | 74 | 64% | 47% | 1.4 |
| tests | 29 | 17% | 29% | 0.6 |
| docs | 34 | 0% | 6% | 0 |

   Security agreement is strong. Test requests from AI reviewers come mostly on PRs that already
   have tests, as human test requests did in the top-200 (a specific missing case). Docs requests
   ("update the README") have no counterpart in the documentation pillar, which checks the PR
   description, not the README.
3. **Human concerns are scarce even here.** Humans wrote on 233 of the 1,010 changes-requested PRs,
   but only 26 of those comments name a concern the classifier recognises (style 14, tests 6,
   correctness 5; one PR can raise several). Short comments ("fix this", "see above") and
   conversations held elsewhere make up the rest.

**The FAILs in the merged stratum** (57, 3.9%), read one by one: most are committed `.env` files,
credentials in code or docs, and string-built SQL in small apps: what the gate is for. Three were
engine bugs, all fixed now (see the table above): the regex that hung the review, non-ASCII paths
that kept git's quotes, and SEC-SQLI firing in a Markdown design doc. Those PRs still FAIL on other
findings. Secrets in generated bundles (`dist/assets/*.js`) are still reported, on purpose: a key
baked into a shipped bundle is leaked.

**Limits.** Search returns at most 100 results per query and ranks by "best match", not uniformly,
so a window's 5 PRs are not a strict random draw from it. The changes-requested stratum oversamples
repositories that install AI reviewers. The sample has no outcome labels, so it measures agreement,
not correctness.

## v7.4: dependency checks, provenance, rule modes

v7.4 adds features rather than tuning detection. "v7.4" names the measurement; the code shipped in the
7.3.0 release (the first public one), and 7.3.1 leaves the engine's decisions unchanged. Only one of the
features can change a decision with the default configuration: the dependency checks in the security pillar
(`diffverdict/deps.py`). AI provenance never gates, and rule modes and observe mode are opt-in configuration
(`docs/decisions/0008-rule-modes-and-observe.md`).

| Change | Why (evidence) |
|---|---|
| SEC-DEP-INSTALL-SCRIPT (high): a new npm `preinstall`/`install`/`postinstall` script | Install hooks are how most npm supply-chain attacks run; competitors (Socket, Aikido) flag them |
| SEC-DEP-SOURCE (medium): a dependency from git or a URL; registry tarballs exempt | No advisories or provenance for those sources |
| SEC-DEP-INDEX: an extra package index anywhere (requirements, pip.conf, Dockerfile, CI) high; a custom `--index-url` medium; local wheelhouses and pypi.org exempt | Dependency confusion |
| SEC-DEP-OSV-UNAVAILABLE (info): OSV was on but unreachable, so the reader knows the lookup did not happen | Honest reporting |
| SEC-DEP-TYPOSQUAT (high, low confidence: asks for a human, never fails): a *new* direct dependency one edit from a popular name | A probe found 11 real packages next to popular names (psycopg, pyaml, jsdoc, ...); they are allow-listed |
| `--osv` (opt-in, network): SEC-DEP-MALWARE fails, SEC-DEP-VULN asks for a human | Lockfile scanning against OSV.dev |

A false-positive hunt (the `false-positive-hunter` subagent) found 11 benign typosquat hits, four other false
positives (local `--find-links`, the default index, fixture `package.json` files, registry tarballs) and nine
bypasses (requirements paths, pip.conf/Dockerfile/CI index settings, quoted pyproject direct references,
`git@`/`user/repo`/`npm:` alias specs). All are fixed and are now regression tests in `tests/test_deps.py`.

**Benchmark** (`results/v7_4_dependency_checks.json`): identical decisions on the 83 existing cases. Two new
training cases: `t34_typosquat_dependency_install_hook` (REVIEW) and `t35_lockfile_patch_bump` (PASS).

**Backtests.** On `public-v7_4.json` (554 PRs in the local cache, 548 of them also in `public-v7_3.json`): 0 decision changes. On
`top200-discussed-v7_4.json` (5,661 PRs): 2 changes, against `top200-discussed-v7_3.json`.
- `jd-opensource/nutui#3331` goes PASS → REVIEW on SEC-DEP-INSTALL-SCRIPT. The PR is titled as a harmless
  CI security proof of concept and adds a `postinstall` hook, which is exactly what the rule is for.
- `ImranR98/Obtainium#3421` goes FAIL → PASS. This branch didn't cause it: main's 7.3 engine also passes
  the PR's diff as it is cached today. The diff fetched for v7.3 had a secret-like string in a translation
  file that the current diff doesn't have.
A top-200 replay without conversations (3,387 PRs) showed one typosquat false positive during development
(`colord` next to `color` in a Dependabot bump). Version bumps no longer count as new dependencies, and
`colord` is allow-listed; that replay now has 0 changes.

**Provenance on history.** `backtest --clone` now reports SZZ outcomes for commits that declare a coding agent
vs the rest (`provenance` in the saved report). No report with that split is saved yet; most public
history before 2025 declares no agent, so the split needs repositories where agents commit.

## v7.5: Terraform

### The set

Terraform was one of 20 languages in the top-200 set (HCL, 10 repositories, mostly ~30 PRs each). That was
too thin to tune on, and most of those PRs were tooling changes. The new set is
`benchmark/terraform-repos.txt`: 15 of the most-starred actively maintained Terraform module repositories
across AWS (terraform-aws-modules: eks, vpc, iam, rds, s3-bucket, lambda, security-group, alb; AWS IA's EKS
Blueprints; Cloud Posse's EKS cluster), Google Cloud (GKE module, the example foundation, Cloud Foundation
Fabric), Azure (the Verified Module for AKS) and Typhoon. The run used `backtest --conversation --discussed 25
--limit 40` and covered 546 PRs, 82 of them in the discussed sample. Reports: `backtest/terraform-v7_4.json`
(engine before this change) and `backtest/terraform-v7_5.json`.

### What it showed (v7.4 engine)

| Signal | Value | Reading |
|---|---|---|
| FAIL | 16 of the 546 recent PRs, 22 of all 628 replayed | only one for a real reason (below) |
| Reviewer friction | 44% of PRs | module maintainers review most outside contributions |
| Most raised concerns | style 18, compatibility 14 ("breaking change" ×9) | the risk pillar "fired" on all 14 compatibility PRs only because RISK-INFRA fires on every `.tf` file |
| RISK-INFRA | 355 hits on 179 PRs | noise in a repository where every file is infrastructure |

The 22 FAILs across all 628 replayed PRs (546 recent + 82 discussed), by the blocking finding:

| Cause | PRs | Example |
|---|---:|---|
| `SEC-SECRET-ASSIGN` on an HCL expression | 12 | `password = var.password`, `token = optional(string)`, `secret_name = each.value` |
| `SEC-SECRET-GENERIC` on a demo value or one that repeats its key | 5 | `password_wo = "UberSecretPassword"` in `examples/`, `client_secret = "client_secret"`, `"SecurePassword123!"` in UPGRADE.md |
| `SEC-PUBLIC-EXPOSURE` on public subnets in examples, `SEC-OPEN-INGRESS` on default routes | 2 | `map_public_ip_on_launch = true`, `destination_cidr_block = "0.0.0.0/0"` |
| `AI-CHAT-LEAK` on a markdown fence inside `README.yaml` | 2 | Cloud Posse keeps its README source in YAML |
| `DOC-WIP` | 1 | "ci: validate #342 (do not merge)", which is correct |

### What v7.5 changed

| Change | Why (evidence) |
|---|---|
| `SEC-SECRET-ASSIGN` skips Terraform, except shell-style `export KEY=` / `KEY=value` lines (a `user_data` heredoc) | An unquoted HCL value is an expression. A literal must be quoted, and `SEC-SECRET-GENERIC` sees quoted values |
| `SEC-SECRET-GENERIC` ignores values that repeat their key in one case (`GH_TOKEN`), settings (`required`, `enabled`), ARNs, KMS aliases, resource paths, and `*_tokens` keys | `client_secret = "client_secret"`, `http_tokens = "required"` (the IMDSv2 hardening), `max_tokens` |
| Demo values (only demo words plus fewer than 6 other characters, or in prose docs) → medium; credentials in IaC example configurations → medium, non-blocking | `"UberSecretPassword"`; `"Password2024Prod!"` still blocks |
| `SEC-OPEN-INGRESS` skips route destinations and egress rules: `egress {}`, `type = "egress"`, `direction = "EGRESS"`, egress resources, YAML `egress:` parents. The enclosing resource is bounded, and an inbound marker wins | Default routes in every VPC module. An ingress rule followed by an egress rule is still caught (a bypass found in the first draft) |
| `map_public_ip_on_launch` / `associate_public_ip_address` → medium | That is how a public subnet works |
| IaC example configurations (`examples/`, `samples/`, top-level `patterns/`, unless the path names prod/staging) are capped at high and non-blocking; decision 0013 | Examples exist to show settings, and a blocked example PR teaches maintainers to turn the gate off |
| RISK-SENSITIVE and RISK-INFRA ignore version-only edits (`version`, `required_version`, a source's `?ref=` when the host stays the same) and examples. RISK-INFRA picks its severity once per PR | Release PRs bumped `modules/kms/versions.tf` into "cryptography". A LOW among MEDIUMs restarts the repeat decay and lowered three scores below the pillar floor in the first draft |
| **New RISK-TF-ADDRESS** (high, medium confidence): the only resource of a type gone from a file and the only one added, with similar attributes and no `moved`/`import` block, or `count` swapped for `for_each` without `moved` blocks | Destroy-and-recreate is the change Terraform reviewers fear most |
| **New RISK-TF-INTERFACE** (medium): a module `variable`/`output` removed in a PR not titled as breaking (`!:`, "breaking") | "Breaking change" was the top non-style concern. terraform-aws-s3-bucket#383 removed an input in a "Fix:" PR and drew exactly that comment |
| `SEC-INFRA-WEAKENED` also catches `http_tokens = "optional"` (IMDSv1) | |
| `.tfvars`, `.hcl`, `.tofu` and `*.tf.example` are Terraform; `.terraform.lock.hcl` is a lockfile; `*.tftest.hcl` is a test | `.tf.example` files were scanned as "other" text |
| `AI-CHAT-LEAK` ignores a markdown fence in YAML/JSON | Cloud Posse's README.yaml |

Before committing, the `false-positive-hunter` agent ran about 75 adversarial diffs against the first draft. It
found 10 bypasses and 4 new false positives. All are fixed and kept as regression tests in
`tests/test_rules_v7_5.py`, for example: an ingress rule credited to the next resource's `type = "egress"`, secrets in a
`user_data` heredoc, a module source moved to another host passing as a version bump, unrelated buckets read as a
rename, and `"Password2024Prod!"` downgraded as a demo value. A `/code-review` pass then found four more: two
secret bypasses (`auth_tokens = "<random>"`, and a lowercase passphrase that contains its key) and two problems
in the `count` → `for_each` check (a deleted resource next to a new `dynamic` block, and an unrelated `moved`
block hiding a conversion). The check now reads each resource from the raw hunks. All four have regression
tests, and fixing them changed no decision in any replay. Last, DiffVerdict's own push gate blocked this PR
for `acl = "public-read"` inside a Python test string. The three IaC exposure rules now join the other rules
that drop to low in test code. That also changed no decision in any replay or benchmark case.

### Results

**Terraform set** (`terraform-v7_4.json` → `terraform-v7_5.json`, 546 PRs):

| | v7.4 | v7.5 |
|---|---:|---:|
| PASS / REVIEW / FAIL | 494 / 36 / 16 | 505 / 40 / 1 |
| Clean PRs auto-passed | 90.8% | 91.9% |
| Gate flag rate, friction / quiet PRs | 11.7% / 7.8% | 8.3% / 6.9% |
| AUC, gate score → friction | 0.62 | 0.61 |

Across all 628 replayed PRs, 29 decisions changed. 27 got looser: 21 went from FAIL to REVIEW or PASS, and 6
went from REVIEW to PASS because of fewer version-bump and example findings. Two got stricter, both on the new
rules and both correct:
terraform-aws-lambda#738 (`count` → `for_each` with no `moved` blocks, plus a removed input) and
terraform-aws-s3-bucket#399 (`aws_s3_bucket_logging.this` renamed to `.bucket`, plus a removed `logging` input).
Neither was merged.

**What it costs.** The gate still does not predict reviewer friction on Terraform (AUC 0.61, below lines added
at 0.64), and style nits (18 PRs) stay out of reach for a diff-only gate. The remaining REVIEWs are mostly large
PRs (RISK-SIZE) and SEC-OPEN-INGRESS in example security groups, which the decision record keeps visible on
purpose. Examples that open SSH to the internet (terraform-aws-vpc#1261) now go to REVIEW instead of FAIL. The
labels of this set come from conversations, not outcomes: 0 of the 272 scored PRs had a reverted or
fixed-later outcome under line-level SZZ, so there is no outcome AUC.

**Benchmark** (`results/v7_5_terraform.json`): the 85 earlier cases have identical decisions and scores. Two new
training cases: `t36_terraform_write_only_password` (PASS; v7.4 failed it on three counts) and
`t37_terraform_count_to_for_each` (REVIEW; v7.4 passed it). All 87: 95% exact, 100% tolerant, 0 false passes,
0 false blocks.

**Other backtests**, against the latest saved reports: `public-v7_5.json` (554 PRs) has 0 changes.
`top200-discussed-v7_5.json` has 13 changes, all looser. Eight are Terraform/Packer secret false blocks
(chef/bento, vmware/packer-examples-for-vsphere, actions/runner-images, the GCP foundation). Three are markdown
fences in YAML. Two are values that repeat their key (a vendored `ghToken = "GH_TOKEN"` in lazygit, a test
label in avante.nvim). The private portfolio has 1 change (FAIL → PASS: `personal_access_token = var.…` in a
`.tf` file). No replay has a stricter decision.

## After v7.5: navigating is not user input

DiffVerdict's push gate blocked its own dashboard change: `location.hash = "/overview"` matched the user-input
pattern, which marks the whole file as handling user input, so every `innerHTML` in it was "reachable from user
input". The pattern now skips assignments to `location.hash`, `.search` and `.href`; reading them still counts.

- **Benchmark:** no change: 95% exact, 100% tolerant, 0 false passes, 0 false blocks (n=87).
- **Replay:** the engine with the old and the new pattern on the 58 cached real PRs (of 16,459 readable) that assign to
  the address. Four changed: one FAIL to PASS, one FAIL to REVIEW, two stayed FAIL with lower findings. All were read;
  each lost finding was false (`window.open(mailto…)` reported as a file path, or HTML unrelated to the address).
- **Cost:** `innerHTML` in such a file is now `high` (REVIEW) instead of blocking. If the user input reaches it in a way
  the engine can't see, a person has to catch it.

## Do the small pillars carry signal? (v7.6 analysis, December 2026)

The saved v7.5 replays (2,300 discussed top-200 PRs, plus `git-dev`) were re-read to ask whether each pillar fires
more often when a reviewer raised that concern, or when the change later needed a fix. Holdout sets were not used.

* **Mostly not, once PR size is held constant.** Risk ratio of "reviewer raised it", pillar fired against not fired,
  within size bands (95% intervals from resampling repositories): tests 1.01 (0.59–1.83), docs 0.79 (0.42–1.46),
  style 1.03 (0.71–1.52). The replay scores the *merged* diff, after authors added the tests they were asked for, so
  this understates the testing pillar and is no reason to retire its rules.
* **Three concerns have no rule at all.** A rule about the concern itself fired on 0 of 51 PRs where a reviewer asked
  for documentation, 0 of 28 on compatibility and 0 of 51 on performance.
* **The documentation and AI-hygiene weights changed no decision:** setting either to 0 flipped none. They matter
  through their two blocking rules, and both blocked good changes.

| Change in v7.6 | Why |
|---|---|
| `DOC-WIP` reads "draft" as work in progress only as a prefix, in brackets, after a final dash, or in capitals at the start | failed 9 top-200 PRs, 5 merged; 4 of those 5 used "draft" as an ordinary word |
| `AI-CHAT-LEAK`: a bare fence in a string, heredoc or block comment is ignored; an unexplained one asks for a review | failed 6 top-200 PRs, all merged; at least 5 were test scripts |
| `DOC-NO-WHY` low → info | fired on 47% of recent PRs; no link to either label |

The 87 mock cases keep their decisions. A replay of 10,377 cached public PRs (diffs up to 300 KB), the engine just
before and after the change, moved 9 from FAIL to REVIEW and 3 from FAIL to PASS; none got stricter. The 3 that now
pass were read and are right: two use "draft" as an ordinary word (monicahq/monica#8179, obra/superpowers#2791), one
has fences in a shell heredoc in a test (obra/superpowers#2742). The gate is looser on purpose: a fence pasted into
the middle of a Python, Java or shell file is now a REVIEW, not a FAIL.

## Correction: earlier top-200 precision was too high (v7.6 measurement)

Up to v7.5, PR mode left a recent PR unscored only if nothing had gone wrong yet. A recent PR that had already been
reverted or fixed was still scored as troubled. In the top-200 replay, 73 of the 91 troubled PRs were merged in that
14-day window, where no clean PR was kept to compare them with. Both kinds are now left out (`label_prs`).
The same v7.5 decisions, scored both ways from the saved rows:

| Top-200, engine v7.5 | Scored | Troubled | Precision | Lift | AUC (gate) | AUC (defect risk) | AUC (size) |
|---|---:|---:|---:|---:|---:|---:|---:|
| as published | 780 | 91 | 30.7% | 2.63 | 0.763 | 0.877 | 0.797 |
| recent PRs left out alike | 655 | 18 | **5.4%** | 1.96 | 0.702 (0.58–0.80) | 0.817 (0.73–0.89) | 0.682 |

* The top-200 outcome figures in the v7.1 to v7.5 sections above carry this bias and are kept as history. Comparisons
  *between* versions on the same labels are less affected than the absolute values. 18 troubled PRs are few.
* Git mode (`git-dev`, `git-holdout`) always left out both kinds, so the v7 holdout results stand.
* A smaller asymmetry remains: a line-level fix counts for 60 days, but a PR is called clean after 14.

Three metrics were added, because lift hides two things. It is capped at 1 / firing rate, and it credits a rule for
firing on big PRs, which break more and draw more comments anyway.

* `risk_ratio`: troubled rate when flagged against when passed. `risk_ratio_size_adjusted`: the same within bands of
  equal PR size (Mantel-Haenszel). For the gate: 1.99 on `git-dev`, 1.09 on the corrected top-200 labels.
* `rr_size_adjusted` for each rule and each reviewer concern.
* `on_topic_recall`: reviewer concerns met by a rule *about* that concern. On the discussed sample, documentation
  recall is 44% by the old count and 0% on topic; performance is 87% and 0%.

## v7.6: language packs, and a quality pillar that says less

Rules for one language now live in packs (`diffverdict/langs/`, decision 0017): 27 for C# and 24 for JavaScript,
TypeScript and React, spread over quality, testing, risk and documentation. They were developed by reading what
reviewers ask for in the cached conversations of public PRs. At the same time the noisiest general rules were rebuilt.
The saved `v7_6_*` result files say `engine_version` 7.5.0, because they were measured before the version was raised.

**Replay:** every cached public PR with a diff up to 300 KB (10,377 PRs), v7.5 against v7.6.

| | v7.5 | v7.6 |
|---|---:|---:|
| PASS / REVIEW / FAIL | 7,346 / 2,868 / 163 | 7,387 / 2,842 / 148 |
| findings | 67,933 | 52,836 |
| findings at medium or above | 35,586 | 24,212 |
| `QUAL-NESTING` | 10,698 | 751 |
| `QUAL-COMMENTED-CODE` | 2,900 | 1,045 |
| `QUAL-LONG-FUNC` | 2,228 | 1,449 |
| `DOC-MISSING-DOCSTRING` | 4,138 | 2,361 |
| `TEST-NO-ASSERT` | 393 | 87 |

* **Why the noise fell.** Nesting counted indentation, so classes, JSX and object literals looked deep; it now counts
  control-flow blocks inside each other. Function length stops at the real end of the function. A commented-out block is
  one finding. `Assert.Equal`, `require.NoError`, `Should().Be` and Testing Library queries count as assertions.
* **56 decisions changed, 54 of them looser:** 39 REVIEW to PASS, 11 FAIL to REVIEW, 4 FAIL to PASS, 2 PASS to REVIEW.
  Twelve of the 15 lost FAILs come from the "draft" and code-fence fixes above. The other three are SQL in tagged
  templates that bind their values (`$queryRaw`, `sql`), which v7.5 blocked as injection. Both new REVIEWs are right: a
  forgotten `.only`, and tests removed with the code they covered.
* **Comments could hide code.** Comment masking read the added lines alone, so a new `/**` whose closing line was
  unchanged, or a triple-quoted SQL string, blanked the lines after it for every rule. Masking now reads each hunk with
  its context.
* **`public-v7_6.json`** (554 PRs, corrected labels): 1 change (REVIEW to PASS). AUC 0.62 against 0.61 for the engine
  before the packs, on 3 troubled PRs, so it says nothing either way.

**What it costs, and what it doesn't show**

* The pack rules are rare: 116 hits on 69 of those PRs. The replay holds what was merged or proposed at the end, after
  most such mistakes were fixed. The hits were read by the author of the rules, not by an outsider, and nearly
  all looked right. That is precision on what fired, not recall.
* The looser REVIEW to PASS decisions carry no troubled label, but most of them have no usable label at all.
* In Go, a skip under a condition is no longer "test disabled": it is `low` (`TEST-SKIP-CONDITION`) in an existing test
  and silent in a new one. Four PRs passed because of it.
* Reviews take about a quarter longer on average (milliseconds on normal PRs).
* The four new cases were written with the rules in mind. They are regression tests, not evidence.

## v7.6: three rules for silent loss

`RISK-SCHEMA-REBUILD`, `AI-ELIDED-CODE` and `QUAL-GO-LOCK-HELD` came from the holdout4 misses, so that set can't measure
them. What was measured is how often they fire on code nobody labelled:

| Rule | Read | Hits |
|---|---|---|
| `QUAL-GO-LOCK-HELD` | 70,274 Go source files, many of them versions of the same projects | 18, all read as real leaks: nats-server, nats.go, fiber |
| `QUAL-GO-LOCK-HELD` | 123 Go release diffs | 2, both real |
| `AI-ELIDED-CODE` | 1,537 release diffs (JavaScript, TypeScript, Go) | 0 |
| `RISK-SCHEMA-REBUILD` | the same diffs, which hold almost no Spring or Quarkus settings | 0, which says little |

* **Replay on 10,377 cached public PRs:** the three rules fired on none of them and changed no decision. So there was no
  false alarm, and no real hit in a pull request either.
* The first version of the lock rule had 210 hits on the same files, nearly all wrong: Go functions that are entered with
  the lock held release it, do slow work and take it again. The rule now follows the lock from the start of the function.
* A review that tried to break the rules found false blocks on accurate comments ("Other fields are unchanged") and on
  prompts that teach the marker. Only the form with leading dots blocks now, only when at least two lines of code
  disappeared at that spot, and never inside a multi-line string.
* Not covered: a lock released by a helper with an unrelated name inside a branch (reported, wrongly), and a lock
  reached through an index expression or a call (`s.shards[i%n].mu`, `s.lockFor(k)`), which is missed.
* There is no real positive for `AI-ELIDED-CODE`: published releases don't contain them. Low noise is measured,
  usefulness is not.

## v7.7: Java, Python and migrations

24 rules for Java, Kotlin and Python, three for migrations on tables that hold rows, one for an EF Core context shared by
parallel queries, one for stubs that report success, and a gate that asks for a review at three likely defects.

* **Replay on 10,377 cached public PRs (against 7.6.0): no decision changed.** 49 new findings in all, most of them low:
  13 `QUAL-PY-NO-TIMEOUT`, 11 `RISK-DB-LOCK`, 6 `RISK-JAVA-ROUTE-REMOVED`, 5 `DOC-PY-PARAM-DRIFT`. Most of the new rules
  never fired there. Merged pull requests are clean of what they look for, so this measures noise, not usefulness.
* **Read on whole source files instead.** The packs ran over released open-source code and the hits were read, on the same
  code they were tuned on, so these are not blind numbers. Java and Kotlin, 17 projects: about 86% to 100% right per rule.
  Python, 72,748 files: 90% or more right per rule, except two that had too few hits to say. The migration rules, 5,375
  migration files of 16 projects: 161 hits, and the 35 read were what the rule says. Two thirds of the first version's
  renames were scratch columns or names held in a variable, and are now skipped.
* **No real hit yet** for `QUAL-CS-DBCONTEXT-PARALLEL` (264 C# PRs), `AI-FAKE-SUCCESS` (5,517 files with an unfinished-work
  marker) or `RISK-JAVA-MIGRATION-EDITED`. They are tested on written examples only.
* `RISK-JAVA-MIGRATION-EDITED` asks for a review whenever an existing Flyway script changes. Projects that edit scripts
  they have not released yet will see that; set the rule to `comment` there.
* **Blind check: no gain.** Scored once, after the rules were frozen, on holdout5 (24 PRs) and holdout5b (12 PRs in Python
  and SQL): 8 and 3 right, the same as 7.6.0. No good PR was blocked, 7 bad ones passed, and none of these rules fired.
* The eight new cases were written with the rules in mind. They are regression tests, not evidence.

## v7.8: the tests each language keeps

Tests were recognised by file names that fit a few languages. This version also sees tests inside Rust source files,
googletest, Catch2, TAEF, `.phpt`, Bats, Tcl, Flutter and Kotlin Multiplatform tests, and no longer reads `#` as a comment where
it is code. Why, and what counts: [decision 0021](../docs/decisions/0021-tests-each-language-keeps.md).

Replay on 10,377 cached public PRs, against the version before:

| Decision | PRs | Why |
|---|---:|---|
| REVIEW → PASS | 109 | the change had tests, or no commented-out code |
| FAIL → REVIEW | 6 | the same, on risky changes that a person should still see |
| PASS → REVIEW | 9 | deleted or removed tests that went unseen before |
| PASS → FAIL, REVIEW → FAIL | 0 | |

* **The gate is looser here on purpose.** `TEST-MISSING` went from 2,111 to 1,889 findings and `QUAL-COMMENTED-CODE` from
  1,045 to 237. `TEST-REMOVED` rose from 147 to 161 and `TEST-DELETED-FILE` from 37 to 45.
* The first attempt reported 127 new "tests contain no assertions", nearly all wrong (`Should -Be`, `VERIFY_ARE_EQUAL`, Bats).
  Those forms are now known; under ten new ones are left.
* Corpus: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_8_language_tests.json`).
* **No claim about defects found.** The blind sets are used up, and a change like this can't move them.

## v7.8: claims against the diff

Does the diff hold what the description says ([decision 0022](../docs/decisions/0022-claims-and-the-comment.md))? Run on the
7,590 cached public PRs that have a description:

| Finding | Hits | Right, after reading each one |
|---|---:|---|
| `DOC-CLAIM-TESTS` | 12 | 11; one had a check script that may count as a test |
| `DOC-CLAIM-DOCS-ONLY`, `DOC-CLAIM-CHANGELOG` | 0 | tested on written examples only |
| `DOC-UNMENTIONED`, CI change | 28 | 24; in four the text implies it ("move to .NET 10") |
| `DOC-UNMENTIONED`, migration | 11 | 11 |
| `DOC-UNMENTIONED`, new dependency | 15 | 14 |

* **60 of 66 (91%).** One person's reading, on the PRs the patterns were narrowed on, so not a blind number.
* The first version of the docs-only pattern had 19 hits and about two were right. It now fires only on a sentence about the
  change itself.
* No verdict changes: the claims are low, the rest is info.

## v7.8: eight repositories nobody had read

The panel, its size and the pass mark were written down before the run
([decision 0023](../docs/decisions/0023-backtest-labels-and-fresh-panels.md)). 7,069 mainline commits, 387 of them fixed or
reverted within 60 days (`backtest/git-panel-2026_12.json`). AUC: how often a troubled change ranks above a clean one; 0.5 is chance.

| Repository | Commits | Troubled | Signed by an agent | Defect risk (AUC) | Size alone (AUC) |
|---|---:|---:|---:|---:|---:|
| zed (Rust) | 999 | 102 | 41 | **0.793** | 0.774 |
| efcore (C#) | 967 | 20 | 163 | **0.866** | 0.834 |
| matomo (PHP) | 997 | 31 | 28 | 0.798 | **0.827** |
| ktor (Kotlin) | 889 | 40 | 24 | **0.810** | 0.792 |
| traefik (Go) | 219 | 3 | 3 | too few | too few |
| astro (TypeScript) | 1,000 | 69 | 14 | **0.804** | 0.707 |
| prefect (Python) | 998 | 35 | 486 | **0.871** | 0.802 |
| duckdb (C++) | 1,000 | 87 | 3 | **0.802** | 0.769 |
| **All** | **7,069** | **387** | **762** | **0.819** (0.799 to 0.838) | **0.768** (0.743 to 0.790) |

* **The mark was met: 6 of 8.** The estimate beats size where it could be measured, except on matomo. Per repository most
  of the differences are smaller than their intervals; over all commits together the intervals don't overlap.
* **Changes sent to review went wrong five times as often as passed ones:** 15.2% against 2.8%. Part of that is size: among
  changes of similar size it is 2.4 times.
* **A FAIL says little about later bugs.** 98 merged commits (1.4%) would have been stopped, and 8 of them went wrong.
  Nearly all come from security rules, most often `SEC-XSS` and the secret rules, on code that maintainers
  accepted. We have not read them one by one; expect many false alarms. That is the next thing to improve.
* Commits signed by agents went wrong less often here (3.1% against 5.8%). Prefect alone holds two thirds of them, so this
  says more about Prefect than about agents.
* The panel ran twice. A code review found that some reverts were linked to the wrong commit, so it was repeated with the
  fix; three labels changed and no conclusion did. The table shows the second run.
* Labels are links from `git blame`, not confirmed bugs. These eight are tuning repositories from now on.

## v7.8.1: what blocked good commits

We read the line behind each of the 98 commits that the panel above would have stopped. Nearly all were wrong: matches inside
minified bundles, translated sentences read as passwords, `PLACEHOLDER...` values, lock files, empty key headers, keys made for a
test. What changed, and what the gate no longer blocks because of it: [decision 0026](../docs/decisions/0026-what-may-block.md).

| Panel, 7,069 commits | 7.8.0 | went wrong | 7.8.1 | went wrong |
|---|---:|---:|---:|---:|
| PASS | 5,504 | 156 (2.8%) | 5,555 | 158 (2.8%) |
| REVIEW | 1,467 | 223 (15.2%) | 1,499 | 225 (15.0%) |
| FAIL | 98 | 8 | 15 | 4 |

* **Not a blind score.** The rules were changed after reading these commits. On the 10,377 other public pull requests, which played no part in
  the change, 14 verdicts get milder (5 FAIL to PASS, 5 FAIL to REVIEW, 4 REVIEW to PASS) and none stricter. We read all 14 and agree with each.
* **What it costs:** two commits that later went wrong now pass, and three more move from FAIL to REVIEW. The findings that held
  them were matches in installed or minified files and, once, empty keys in a test.
* Of the 15 still stopped, three say "WIP" in the title and two add a large amount of sensitive code without a test. Some of the other ten are
  still false alarms, such as SQL built from values that DuckDB has already escaped.
* Corpus unchanged: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_8_1_false_blocks.json`).
  Changed verdicts: `backtest/git-panel-2026_12-v7_8_1-changes.json`.

## v7.9: no new rules, and what the change could hide

7.9 changes what reaches the rules, not what they look for: marks in `.gitattributes`, and line ends inside a line, no longer keep code out
([decision 0028](../docs/decisions/0028-a-change-does-not-hide-itself.md)). No gain in found defects is claimed.

| 10,377 public pull requests | 7.8.1 | 7.9.0 |
|---|---:|---:|
| PASS | 7,498 | 7,499 |
| REVIEW | 2,747 | 2,749 |
| FAIL | 132 | 129 |

* Three verdicts changed, all from FAIL and all false alarms when read: SQL in shell commands without outside values, and an OAuth constant.
* The stored diffs came from GitHub, so they can't show code that a `.gitattributes` file hid. That fix rests on tests with real repositories.
* "Added tests" now needs an added line in a test. It reports two more claims, both on pull requests that still pass.
* Corpus unchanged: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_9_0.json`).

## v7.9.1: fewer false blocks in our own reviews

The gate failed 10 of this repository's own CI runs in December 2026. Replayed on 7.9.0, 6 of the 10 pull requests still fail; with
[decision 0033](../docs/decisions/0033-user-input-is-followed.md) 2 do. These pull requests were read to make the change, so this is not a blind score.

| 10,377 public pull requests | 7.9.0 | 7.9.1 |
|---|---:|---:|
| PASS | 7,499 | 7,499 |
| REVIEW | 2,749 | 2,751 |
| FAIL | 129 | 127 |

* Both changed verdicts went from FAIL to REVIEW and were false alarms when read: the address is read in the page, but not put into the HTML.
* What it costs: input that reaches the page through code outside the change is now a REVIEW instead of a FAIL.
* Corpus unchanged: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_9_1.json`).

## v7.10: 136 more repositories, and what the engine got wrong in them

The lists were written down before any repository was cloned ([decision 0034](../docs/decisions/0034-panel-of-january-2027.md)): 124 to learn from, in
49 languages, and 14 kept unread until the rules were final. Two gave no commits because the history reader stopped on them (`tuskyapp/Tusky`,
`duckduckgo/apple-browsers`); they were not replaced. The engine used the same commits, labels and history for both versions.

**Learned from, so not a blind score:** 46,111 commits, 2,986 of them fixed or reverted within 60 days (`backtest/git-panel-2027_01-study.json`).

| Study sets | 7.9.1 | went wrong | 7.10.0 | went wrong |
|---|---:|---:|---:|---:|
| PASS | 37,309 | 1,273 (3.4%) | 37,622 | 1,296 (3.4%) |
| REVIEW | 8,548 | 1,672 (19.6%) | 8,318 | 1,668 (20.1%) |
| FAIL | 254 | 41 (16.1%) | 171 | 22 (12.9%) |

**Kept unread until the end:** 13 repositories, 6,448 commits, 496 of them troubled (`backtest/git-panel-2027_01-check.json`).

| Check set | 7.9.1 | went wrong | 7.10.0 | went wrong |
|---|---:|---:|---:|---:|
| PASS | 5,008 | 189 (3.8%) | 5,026 | 190 (3.8%) |
| REVIEW | 1,424 | 303 (21.3%) | 1,411 | 304 (21.5%) |
| FAIL | 16 | 4 | 11 | 2 |

* **The effect on unread repositories is small:** 32 of 6,448 verdicts change, 27 milder and 5 stricter. We read the title and the deciding reason of
  each. One milder PASS was fixed later. There is no new FAIL. Most of the gain is in languages and projects that the check set has few of.
* **No new rule.** Five agents read more than 1,000 changes next to their later fixes and tried about 90 rules; none was right often enough. What changed
  is what existing rules report: [decision 0035](../docs/decisions/0035-correct-before-adding.md).
* **What it costs:** 27 commits that later went wrong now pass where 7.9.1 asked for a review or stopped them, and 18 more move from FAIL to REVIEW. Most
  of their old reasons were wrong (a Markdown fence in a Julia docstring, tests that were there but not recognised), so they were stopped by luck.
* **FAIL got less precise:** 12.9% of the stopped commits went wrong, against 16.1%. A FAIL is about what a change does, not about whether it needs a fix later.
* **Languages that were not read before get more reviews:** 170 of the 212 changes from PASS to REVIEW are in the 20 repositories in smaller languages,
  89 of them in Double Commander (Pascal), which has few tests. In nearly all, new code came without a test or the defect-risk estimate was high. No commit
  there could be linked to a later fix, so nothing shows that these reviews help. Such projects can turn `TEST-MISSING` down.
* **Defect risk** ranks a troubled commit above a clean one 82% of the time on average, over the 98 study repositories with enough of both. It did not change.
* Corpus unchanged: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_10_0.json`).
* An agent that attacked the corrections found 15 ways through them, and a code review 21 more. All but a few harmless ones are closed and kept as tests.
* **On the 10,377 older public pull requests** 106 verdicts change: 95 milder (73 REVIEW to PASS, 18 FAIL to REVIEW, 4 FAIL to PASS) and 11 stricter. PASS 7,499 to 7,565,
  REVIEW 2,751 to 2,707, FAIL 127 to 105. We read the finding behind every former FAIL. This replay showed that a hard-coded
  `SECRET_KEY` made of words had become a PASS. It asks for a review now, and every number above was measured again with that fix.

## v7.11: the languages most people push, and 64 more repositories

GitHub publishes how many people push each language. Those in the first 50 that the engine did not read were added. The lists of repositories were written
down before any was cloned ([decision 0036](../docs/decisions/0036-languages-most-used-on-github.md)). Both versions used the same commits, labels and history.

**Learned from, so not a blind score:** 50 repositories, 12,765 commits, 592 of them fixed or reverted within 60 days (`backtest/git-panel-2027_01b-study.json`).

| Study sets | 7.10.0 | went wrong | 7.11.0 | went wrong |
|---|---:|---:|---:|---:|
| PASS | 10,548 | 224 (2.1%) | 10,590 | 224 (2.1%) |
| REVIEW | 2,138 | 356 (16.7%) | 2,119 | 361 (17.0%) |
| FAIL | 79 | 12 (15.2%) | 56 | 7 (12.5%) |

**Kept unread until the end:** 14 repositories, 5,055 commits, 409 of them troubled (`backtest/git-panel-2027_01b-check.json`).

| Check set | 7.10.0 | went wrong | 7.11.0 | went wrong |
|---|---:|---:|---:|---:|
| PASS | 3,922 | 132 (3.4%) | 3,891 | 127 (3.3%) |
| REVIEW | 1,086 | 269 (24.8%) | 1,116 | 273 (24.5%) |
| FAIL | 47 | 8 (17.0%) | 48 | 9 (18.8%) |

* **On unread repositories the engine got stricter, not milder:** 65 commits went from PASS to REVIEW and 34 the other way. 44 of the 65 are in a
  hardware project (`openhwgroup/cva6`) and a MATLAB one (`fieldtrip/fieldtrip`), whose code was not read before. 10 of the 65 (15%) went wrong, against 3.4% of all
  passed commits. These are real reviews to do, and most of them find nothing.
* **What it costs:** of the 34 that now pass, 5 (15%) went wrong. That is worse than in the study sets, where it was 4 of 109. Three are large notebooks, whose size was
  mostly outputs; two are Objective-C changes whose tests are now recognised.
* **The one new FAIL was wrong:** an example conversation in a notebook was taken for a pasted chat. This was corrected after the numbers above were written down.
  With the correction 7.11.0 gives 3,894 PASS, 1,114 REVIEW and 47 FAIL on the check set; the table keeps the first result.
* **The supported languages change little:** in their 22 study repositories 31 of 7,401 verdicts change, 28 milder and 3 stricter. No commit that now passes went
  wrong.
* **Not measured:** no repository was chosen for Batch, VBScript, AWK, HLSL or NSIS, so for them there are only unit tests.
* An agent that attacked the changes found 10 ways through them and a code review 13 more. All are closed and kept as tests.
* Corpus unchanged: 112 cases, 95% exact, 100% tolerant, 0 false passes, 0 false blocks (`results/v7_11_0.json`).
* **On the 46,111 commits of the round before** 169 verdicts change: 149 from REVIEW to PASS, 3 of which went wrong (2%), 1 from FAIL to REVIEW, and 19 from PASS
  to REVIEW, 3 of which went wrong.
* **On the 10,377 older public pull requests** 28 verdicts change: 25 from REVIEW to PASS, 2 from FAIL to REVIEW and 1 from PASS to REVIEW. Nearly all were asked about
  only because translations or documentation made them large.

## Tried and dropped: "read these files first"

For a change of 6 or more code files, could the report name the files to read first? The test was written down before it
ran: for commits that a later fix came back to, what share of the files that needed fixing is among the first three? The
points were tuned on three used-up repositories and frozen, then run once on the panel above (174 such commits).

| Order | Share found in the first 3 files |
|---|---:|
| Ours: size, deciding findings, no matching test | 0.553 |
| Most added lines first | 0.549 |
| Alphabetical | 0.221 |

The difference is 0.004, with a 95% interval from -0.024 to 0.032. Sorting by size does as well, and every review tool shows size already, so we
did not build it. In the tuning, sensitive areas, schema changes and other medium findings made the order worse.

## Conclusions

1. **The decision architecture generalises well.** Gates, risk-adjusted thresholds and context
   handling produced **zero false blocks across every unseen set**. When the engine is wrong, it is mostly too
   lenient; on holdout5 and holdout5b it also sent 5 of 15 good PRs to a review.
2. **Detection recall depends on rule coverage.** Each holdout revealed attack classes or languages
   with no rule. That is the inherent limit of deterministic analysis. The extension points are the
   rule table in `pillars/security.py` and new pillars (e.g. an LLM-review pillar, or SAST/SCA output
   fed in as findings).
3. **Mock data is not production data.** The corpus is hand-written; real PR distributions are messier.
   Replaying ~1,250 real PRs and ~290 reconstructed vulnerabilities (above) confirmed the gating
   architecture on public projects (every FAIL was on a PR the maintainers rejected) but exposed
   rule-level false blocks on a private AI-assisted codebase, which v6.1 fixes. Detection of
   logic-level vulnerabilities stays low for any pattern engine; that is the LLM pillar's job.

Raw per-case results for every run are in `benchmark/results/*.json`.
