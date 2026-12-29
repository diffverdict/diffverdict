# 0028: A change can't hide itself, or choose the settings an agent is judged by

**Status:** Accepted. Extends 0006 to the checks that judge a coding agent.

## Context

On 29 December 2026 one line in a pull request, `*.py -diff` in `.gitattributes`, turned a REVIEW into PASS 100 in CI: git
printed "Binary files differ" instead of the code. Carriage returns or form feeds inside a line did the same, because the parser
counted them as line ends. Locally, the Claude Code hook and the MCP server read `diffverdict.toml` from the working tree. Decision 0006
allowed that because "the person running the gate owns the code", which isn't so when an agent wrote both.

## Decision

1. **Marks in `.gitattributes` count only if the commit the change starts from has them.** Other files that git calls binary are
   read as text when they are marked that way or are source code, unless their content really is binary (`gitutil.git_diff`).
2. **A line ends at a line feed.** Carriage returns and the Unicode line separators inside it split the code, not the diff.
3. **The Claude Code hook and `review_git` read the settings from the merge base,** like CI, and say so when the file on disk
   differs. `diffverdict review` in a terminal, and the git hooks, still read the working tree.
4. **When the hook can't check, it asks.** It used to print an error and let the push through.
5. **CI judges the pull request's own commits by merged settings:** the source branch's commit in GitLab merged results
   pipelines, and in a GitHub stack the settings of the branch the whole stack is built on.
6. **A merge queue run passes without a review** and says so. Each pull request was reviewed before it could enter, as long as the
   check is also required on the branch.

## Consequences

- Someone who tunes `diffverdict.toml` on a branch sees no effect in the hook or over MCP until it is merged; `diffverdict review` shows it.
- A pull request that adds the marks for real generated files gets them reviewed once.
- `.git/info/attributes` can't be told apart from a commit's marks, so when it exists no marks count.
- An agent that runs `git push` from a script still avoids the hook. The required check in CI is the real gate.
