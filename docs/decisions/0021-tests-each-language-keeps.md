# 0021: Tests count where each language keeps them

**Status:** Accepted

## Context

"This change has no tests" was decided by file names that fit Python, JavaScript, Go, Java and C#. Rust keeps unit tests
in the source file itself, googletest uses `foo_test.cc`, PHP's own tests are `.phpt`, shell projects use Bats. Pull
requests with good tests were sent to a review for having none. The same blind spot hid the opposite: a deleted Bats file
or 30 removed googletest cases went unmentioned.

`#` was read as a comment in every language, so Swift's `#expect(...)` and Objective-C's `#import` were reported as
commented-out code: 808 of 1,045 such findings on 10,377 public pull requests.

## Decision

- `context.is_test` knows the places where C, C++, Rust, Kotlin Multiplatform, Flutter, Cypress, PHP and Bats keep tests.
- A changed Rust source file that gains a `#[test]` **and** an assertion has brought its own tests. An empty test doesn't
  count, and removing one is reported like any other removed test.
- Scripts in a test folder count as tests in languages we have no name for (Tcl, `.test`, files without an extension).
  Data, pages, build files and anything under `fixtures/`, `resources/` or `testdata/` don't, except `.test` files, which Composer keeps there.
- `#` starts a comment only in languages where it does.
- `tests/test_languages.py` holds one row per language and check, with the rows we get wrong today listed as known gaps.

## Consequences

- **The gate is looser on purpose** for changes that have tests we could not see. On the 10,377 pull requests, 109 go from
  REVIEW to PASS and 6 from FAIL to REVIEW. 9 go from PASS to REVIEW, all because removed tests are now seen.
- This moves a check from wrong to right; it does not show that DiffVerdict finds more defects.
- Whether an added test exercises the change is still not known. That needs a coverage report.
