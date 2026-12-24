# 0017: Rules for one language live in a language pack

**Status:** Accepted

## Context

Until v7.5 the quality, testing, risk and documentation pillars held one set of patterns for every language. Most
were written with Python in mind, so C# and React changes got general remarks (length, nesting) and none of the
things a reviewer of those languages looks for: a task nobody awaits, an effect without cleanup, a forgotten `.only`.
Adding them to the pillars would have mixed eight languages in every regex.

## Decision

- One module per language family in `diffverdict/langs/`, holding `LangRule` rows and their check functions. Each rule
  names the pillar it scores under, so weights, rule modes, decay and reporters work unchanged, and there is no
  "C# pillar".
- Rules read whole hunks with their context lines, comments removed and string contents blanked. Moved lines are skipped.
- A pack rule never blocks by itself. Its severity is medium or low unless the mistake switches a check off or loses
  data (`TEST-JS-ONLY`, `RISK-CS-EF-DROP`: high, which asks for a review).
- A pack rule must explain itself with a concrete fix, and is read on real pull requests before it is merged.
- If a pack rule and a general rule describe the same line, only one reports it.

## Consequences

- Another language is another module plus one line in `langs._rules()`.
- The rules are precise but rare: most of what they look for has been fixed before a pull request is merged, which is
  the only state the replay can see. Judge them by reading hits, not by how often they fire.
