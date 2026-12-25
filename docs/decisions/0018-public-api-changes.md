# 0018: Breaking a public API asks for a review, unless the author says so

**Status:** Accepted

## Context

Reviewers often object to a removed function, a changed signature or a renamed JSON field, and up to v7.6 the engine
had no rule for it outside Terraform and a few C# cases. Tools such as apidiff, api-extractor and japicmp compare two
complete builds. DiffVerdict only has the diff, so it can't know who uses a name.

## Decision

- `diffverdict/langs/api.py` compares the declarations, JSON fields and HTTP routes before and after the change over the
  whole pull request. What a caller can't notice stays quiet: a move, a renamed parameter, an optional parameter, a kept
  overload or alias.
- Severity follows the evidence that others depend on the name. High (asks for a review): a package entry file in
  JavaScript, the root package or an `sdk` directory of a Go module, a Java member with `@since`, a C# project that
  lists its API in `PublicAPI.*.txt`, a path the team lists under `public_api`, a field of a response or request type,
  a route. Otherwise medium, which is a comment and does not change the verdict.
- Being visible is not evidence. The first version also asked for a review on Go's `pkg/` and on every documented
  public member in C# and Java. On 10,377 public pull requests that turned 16 passes into reviews, and most of them were
  programs that nobody imports (six were lazygit). With the rule above, none of the 16 changes its verdict.
- A JSON field is medium when the page that reads it changes in the same pull request, in a Next.js `app/api` route, and
  in a type that the program sends to somebody else (a `client` directory).
- It never blocks. Breaking an API can be the right thing to do.
- When the title or description says that the change is breaking (`feat!:`, "BREAKING CHANGE"), the finding is info: it
  is noted and costs nothing. "No breaking changes" does not count as saying so.
- One finding per pull request and language for declarations, so a large cleanup does not flood the report.

## Consequences

- A library in Go's `pkg/`, in C# or in Java without those signs only gets a comment until the team sets `public_api`
  under `[pillars.risk]`. Real breaks in kubernetes, spring-framework and semantic-kernel were in that group.
- A break outside the visible lines is missed: a response object longer than the hunk, a member of a TypeScript class,
  a package moved to `internal/`, a changed C# constructor or namespace.
- Turn it off for a program that nobody imports: `"RISK-API-BREAK" = "off"` under `[rules]`.
