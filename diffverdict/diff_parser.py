"""Parse unified diffs (git or plain `diff -u`) into FileChange objects.

Hunk line counts from the `@@ -a,b +c,d @@` header are honoured, so content lines
that happen to start with `---` or `+++` are never mistaken for file headers.
"""
from __future__ import annotations

import re

from .models import FileChange, Line

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_GIT_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")
# v7.3: git C-quotes paths with non-ASCII bytes, quotes or control characters ("b/docs/\354\235\274.md").
# Unparsed, the quotes stayed in the path, so a Markdown file was not classified as docs (all-of-GitHub sample).
_GIT_HEADER_QUOTED = re.compile(r'^diff --git ("(?:[^"\\]|\\.)*"|a/\S+) ("(?:[^"\\]|\\.)*"|b/\S+)$')
_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}

# v6: lines longer than this are data blobs or minified bundles (a 134 KB one-line JSON file made a
# regex backtrack for minutes in the backtest). Analysing the first few KB keeps the engine linear.
MAX_LINE = 4000
# These end a line for Python or JavaScript but not for git: `# note\r eval(x)` is one line of a diff and two of code
_LINE_END = re.compile("[\\r\u2028\u2029]")
MAX_HUNK = 60_000       # raw hunk text kept for the LLM reviewer (it has its own size budget)


def _unquote(p: str) -> str:
    """Undo git's C-style path quoting (octal escapes are UTF-8 bytes); other paths pass unchanged."""
    if len(p) < 2 or p[0] != '"' or p[-1] != '"':
        return p
    out, body, i = bytearray(), p[1:-1], 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            octal = re.match(r"[0-7]{3}", body[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8) & 0xFF)
                i += 4
                continue
            out.append(_C_ESCAPES.get(body[i + 1], ord(body[i + 1]) if ord(body[i + 1]) < 128 else 63))
            i += 2
            continue
        out += c.encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def _strip_prefix(p: str) -> str | None:
    p = _unquote(p.split("\t")[0].strip())
    if p == "/dev/null":
        return None
    if p.startswith(("a/", "b/")):
        return p[2:]
    return p


def parse_diff(text: str) -> list[FileChange]:
    files: list[FileChange] = []
    cur: FileChange | None = None
    old_left = new_left = 0
    old_no = new_no = 0
    # not splitlines(): it also splits at form feeds and the like, and then the counts in the hunk header run out
    # before the hunk does, which hides its last lines
    lines = [ln.removesuffix("\r") for ln in text.split("\n")]
    if lines and not lines[-1]:
        lines.pop()
    i = 0

    def start(path: str, old: str | None = None) -> FileChange:
        fc = FileChange(path=path, old_path=old)
        files.append(fc)
        return fc

    while i < len(lines):
        ln = lines[i]

        # inside a hunk: consume exactly the advertised number of lines
        if cur is not None and (old_left > 0 or new_left > 0):
            if cur.hunks and len(cur.hunks[-1]) < MAX_HUNK:
                cur.hunks[-1] += "\n" + ln[:MAX_LINE + 1]
            if ln.startswith("+"):
                cur.added += [Line(new_no, part[:MAX_LINE]) for part in _LINE_END.split(ln[1:])]
                new_no += 1
                new_left -= 1
            elif ln.startswith("-"):
                cur.removed += [Line(old_no, part[:MAX_LINE]) for part in _LINE_END.split(ln[1:])]
                old_no += 1
                old_left -= 1
            elif ln.startswith("\\"):
                pass  # "\ No newline at end of file"
            else:  # context (may be an empty line from stripped trailing whitespace)
                old_no += 1
                new_no += 1
                old_left -= 1
                new_left -= 1
            i += 1
            continue

        m = _GIT_HEADER_QUOTED.match(ln) if '"' in ln and ln.startswith("diff --git ") else None
        if m:
            cur = start(_strip_prefix(m.group(2)) or "unknown", _strip_prefix(m.group(1)))
            cur.status = "modified"
            i += 1
            continue
        m = _GIT_HEADER.match(ln)
        if m:
            cur = start(m.group(2), m.group(1))
            cur.status = "modified"
            i += 1
            continue

        if ln.startswith("new file mode") and cur:
            cur.status = "added"
        elif ln.startswith("deleted file mode") and cur:
            cur.status = "deleted"
        elif ln.startswith("rename from ") and cur:
            cur.old_path = _unquote(ln[len("rename from "):])
            cur.status = "renamed"
        elif ln.startswith("rename to ") and cur:
            cur.path = _unquote(ln[len("rename to "):])
            cur.status = "renamed"
        elif ln.startswith("Binary files") and cur:
            cur.is_binary = True
        elif ln.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old = _strip_prefix(ln[4:])
            new = _strip_prefix(lines[i + 1][4:])
            if cur is None or (cur.added or cur.removed):
                # plain `diff -u` output without a `diff --git` line
                cur = start(new or old or "unknown", old)
            if old is None:
                cur.status = "added"
                cur.path = new or cur.path
            elif new is None:
                cur.status = "deleted"
                cur.path = old
            else:
                cur.path = new
                cur.old_path = old
                if old != new and cur.status == "modified":
                    cur.status = "renamed"
            i += 2
            continue
        else:
            h = _HUNK.match(ln)
            if h and cur is not None:
                old_no = int(h.group(1))
                old_left = int(h.group(2)) if h.group(2) is not None else 1
                new_no = int(h.group(3))
                new_left = int(h.group(4)) if h.group(4) is not None else 1
                cur.hunks.append(ln)
        i += 1

    for f in files:
        if f.old_path == f.path:
            f.old_path = None if f.status != "renamed" else f.old_path
    return files
