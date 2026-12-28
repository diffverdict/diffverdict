# 0024: The user's coverage report shows which changed lines no test ran

**Status:** Accepted

## Context

`TEST-MISSING` asks whether tests changed. It can't see that a new test never enters the new error branch. The project's CI
often knows this already, in a coverage report that nobody opens during a review.

## Decision

- `--coverage FILE` reads LCOV, Cobertura XML, JaCoCo XML and coverage.py JSON, recognised by content. We never run tests.
- `TEST-UNCOVERED-LINES` is advice: it changes neither score nor verdict. `[pillars.testing] min_patch_coverage` (off by default) asks for a
  review below a share, from 10 runnable changed lines, and never fails a change by itself.
- **Coverage never makes the gate looser.** A line that ran was not necessarily checked, and the change's own tests wrote the
  report, so a full score doesn't silence `TEST-MISSING`.
- What can't be matched for certain is "no data", never 0% or 100%: two files that fit equally well, a file that is not in the
  report, or one whose checkout differs from the reviewed commit (GitHub tests a trial merge by default).
- The report is untrusted: 64 MB at most, no XML entities, and its paths are compared with the repository's, never opened.
- A report that can't be used is a visible warning. With a minimum set, it is also a review: "no answer" isn't a pass.

## Consequences

- Checked with real reports from coverage.py, c8 and JaCoCo, in a repository with three packages, and with container and Windows paths.
  Coverlet for .NET writes Cobertura too, but no real report from it was tried.
- How often the advice is useful has not been measured.
- A report left over from an older run can't be recognised. We print when it was made if the file says so.
