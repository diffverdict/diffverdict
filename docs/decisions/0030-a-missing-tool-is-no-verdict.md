# 0030: A git hook whose DiffVerdict is gone lets the commit through, and says so

**Status:** Accepted

## Context

`diffverdict init --hooks` recorded the interpreter it ran with. After `uvx ... init --hooks` and `uv cache clean`, or after deleting a
virtual environment, every commit failed with "not found", while `diffverdict doctor` said "All good". People then remove the hook.

## Decision

- The hook tries the recorded copy, then the `diffverdict` command on the PATH. With neither it prints `NOT CHECKED` and the repair
  command, every time, and exits 0.
- `diffverdict doctor` starts the hook's interpreter and fails when it can't.
- `init --hooks` warns when it runs from uv's cache.

## Consequences

- Someone who deletes DiffVerdict commits without the check. They could already use `--no-verify`, and CI still decides: a local hook is
  a convenience, not the gate. CI never passes because a tool is missing.
