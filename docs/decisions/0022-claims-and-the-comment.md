# 0022: Claims are checked against the diff, and the comment leads with the answer

**Status:** Accepted

## Context

"Adds a regression test and updates the changelog" passed with 99 points when the pull request held neither. The
intent pillar measured how long a description is, not whether it is true. A published study of pull requests by coding
agents found that among those whose text and diff disagree, 45% claim changes that were never made.

The pull request comment opened with a table of six scores. The finding that decided, and how to fix it, was folded away.

## Decision

- Three claims are checked, because a file list can settle them: tests were added, only docs change, the changelog was
  updated. Each is **low** severity. Three parts are reported as **info** when the text never names them: a database
  migration, a CI change, a new dependency.
- A sentence that is negated, conditional, about later work or about another repository is not a claim. Quotes, code,
  headings, unticked boxes and HTML comments are not read. When in doubt, nothing is reported.
- We don't check "no functional changes" or that tests were run: a diff can't show either.
- Every format says which files were not reviewed (ignored, binary, generated, cut at very long lines).
- The comment shows the verdict, the findings that decide with their file and fix, and why. The rest is folded.
- What changed since the last push is kept in a hidden part of our own comment: rule ids, hashes and counts. Anyone who
  can edit the comment can edit it, so it is read as untrusted text and never reaches the verdict. It says "no longer
  reported", not "fixed", because the code may simply be gone.

## Consequences

- On 7,590 public pull requests with a description there are 12 false claims of tests and 54 unmentioned parts. All
  66 were read: 60 are right and useful (91%). No verdict changes.
- The docs-only and changelog claims never fired there in their final form. They are tested on written examples only.
- Bitbucket shows HTML comments as text, so it gets no "since the last push" line.
