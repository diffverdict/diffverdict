# 0033: HTML sinks block when user input can be followed into them

**Status:** Accepted. Continues 0026.

## Context

10 of the 133 CI runs between 14 and 29 December 2026 failed, every time in DiffVerdict's review of its own pull request and never in
the tests. On 7.9.0, 6 of those 10 pull requests would still fail. Most of the blocking lines were `innerHTML = errBox(e)` and the like: a single
`location.hash` anywhere in a page made every HTML sink in it "reachable from user input". The others were examples: chat phrases
and `algorithms: ['none']` in the strings of tests, and SQL drawn in a banner.

## Decision

- **`SEC-XSS` blocks when the input reaches the value.** `js_flow.py` follows names through the added lines: assignments, loops,
  callbacks, returned values and calls of functions in the change. A read within three lines above still counts without a link. Otherwise the finding is `high`, so a person
  still looks. Where the reader can't tell two names apart it connects them, and minified or very large input counts as reached.
- **In a test's string,** a chat phrase or a switched-off JWT check asks for a review. The same text in a comment or as code still blocks.
- **SQL inside `<code>`, `<pre>`, `<text>` and similar elements** of an HTML or SVG file is shown, not run, unless the line has template syntax.
- `diffverdict.toml` waives `AI-CHAT-LEAK` for `ai_hygiene.py`, which has to contain the phrases.

## Consequences

- **The gate is looser on purpose.** Input that takes a way we don't follow, such as a component's properties or a function that isn't in the change, now
  asks for a review where it used to block. Only SQL that is shown can now pass without a finding.
- `SEC-DESER` still blocks on a read anywhere in the file.
- On 10,377 public pull requests two verdicts changed, both from FAIL to REVIEW, and both were false alarms when read.
