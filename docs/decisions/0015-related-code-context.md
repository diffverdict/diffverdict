# 0015: The LLM review sees code around the change, found by text search in git

**Status:** Accepted

## Context

The LLM Review pillar saw only the diff. It could not check whether a caller still works or what a called
function returns, so it had to guess or stay silent, and the verification call had the same blind spot. Tools
that index the repository answer these questions, but an index needs a service, a parser per language and a
place to store private code. We are standard-library only (0001) and the gate must give the same answer twice.

Published ablations disagree on how much context helps. The enclosing function and the definitions the change
uses help a little; context added in bulk often makes reviews worse.

## Decision

- `diffverdict/related.py` collects excerpts with `git grep`, `git ls-tree` and `git cat-file` plus a regex
  outline per language: callers of changed functions, the rest of edited functions, definitions the new lines
  use, existing tests. No index, no network, no execution of repository code.
- **Precision before recall.** A name that several symbols share is used only when an import, the owning type or
  the package ties it to the changed file. Common names are skipped.
- **Small.** At most `max_context_chars` (40,000; 0 turns it off) and at most twice the size of the diff, but
  12,000 for small changes. Whole excerpts, contracts first; lines the diff shows are not repeated.
- **Read from git objects** at the reviewed commit, or from the index for `--staged`. Only a review of
  uncommitted work reads files on disk: tracked regular files, and none whose path contains a symlink.
- **Maintainers' review rules come from the base revision**, for the reason in 0006. The prompt says that they
  can't change its instructions.
- **Untrusted and redacted.** Excerpts sit in their own `<related_code>` block, which their text can't close.
  Credentials are blanked in everything that is sent, the diff included.
- Findings must still point at a changed line. A broken caller is reported at the line that breaks it.
- An unavailable or silent model has weight 0. Before, its score of 100 raised the average, so switching the
  reviewer on could loosen a verdict, against 0002.
- The rubric starts with correctness, callers, tests and misleading words, in line with the pillars. Access
  control and input handling stay, last.

## Consequences

- More tokens per review: up to about 10,000 more input tokens, twice when there are findings to verify.
- A time limit (45 seconds) protects against huge repositories. When it is hit, the context is partial and can
  differ between runs; the metrics say `context_partial`.
- Calls through interfaces, dependency injection, reflection or strings are not found, and the prompt says so.
- Reviews without a checkout (piped diff, web UI, DiffVerdict Cloud) are unchanged: diff only.
- Whether the context improves the model's findings is **not measured yet**; it needs an API key and a budget.
  The comparison to run: diff only, this context, and random excerpts of the same size.
