# 0035: Correct what is wrong before adding rules, and read more languages

**Status:** Accepted. Continues 0017 and 0026.

## Context

Five agents read more than 1,000 changes from the study set of [0034](0034-panel-of-january-2027.md) next to the fixes they later needed, and tried about 90
new rules on them. None was right often enough to ship: the defects are in what the code means, not in how it is written. The same reading
found many findings that were simply wrong, most of them outside Python, TypeScript and Go, where the rules were written.

## Decision

- **No new defect rule.** What changed is what existing rules may report.
- **More languages are read as code:** Astro, Cython, D, Odin, Gleam, Elm, Fortran, Pascal, Emacs Lisp, Tcl and Racket, and the files `.gjs`, `.gts`, `.rake`,
  `.gemspec`, `.sbt` and `.nf`. Their tests count as tests. Nix, Starlark and Vim script only get their comments read: as code they
  sent clean commits to review. Long and complicated functions are now measured in C, C++, Zig, Dart, Elixir, PowerShell, shell and 15 others.
- **Secrets:** a value made of words that names a credential or repeats its key is a name. When the key says that it holds a credential, a
  person is asked instead of blocking. Random values block as before.
- **Commands and SQL:** a command with no variable part has nothing to inject into, unless it starts a shell. In Ruby a value bound
  by the same call's `?` is bound. SQL put together from other SQL text asks for a review.
- **Tests:** a finding that a test checks nothing needs the whole test in the change, and knows each language's own assertions. Recorded outputs count as tests.
- **Sensitive code:** `session` and `key` in a path need a word about identity or cryptography in the change. Moved imports are no change, another library is one.
- **Stricter:** a change that only deletes code in a sensitive file now counts. Up to 7.9.1 it was looked up among the removed lines and always found there.
- `tests/test_wide_backtest.py` keeps each of these next to the line that looks like it, and the holes that an attack on the changes found.

## Consequences

- **The gate is looser on purpose.** What it costs, commit by commit, is in `benchmark/REPORT.md`.
- A password made of words, such as the name of the product and "secret", asks for a review instead of blocking. Signing keys still block.
- A test that is only partly in the change is no longer checked for assertions.
- All 124 repositories that were read are tuning repositories from now on, and so are the 14 of the check set once its results are published.
