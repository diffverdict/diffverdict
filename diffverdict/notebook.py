"""Jupyter notebooks: read the code cells of a changed `.ipynb` as Python (decision 0036).

A notebook is JSON, with one string per line of code between prose, outputs and pictures. Each string of a code cell
becomes the line of Python it stands for, under the same line number. Everything else becomes a comment, so the code
rules pass over it while the search for credentials, which reads comments too, still sees it."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace

from . import context as ctx
from .diff_parser import MAX_LINE
from .models import FileChange, Line

_STRING = re.compile(r'^\s*("(?:[^"\\]|\\.)*"),?\s*$')
_KEY = re.compile(r'^(\s*)"(cell_type|source|outputs|execution_count|text|data|metadata|traceback)":\s*(.*)$')
_PICTURE = re.compile(r'^\s*"(?:image/\w[\w.+-]*|application/pdf|video/\w+|audio/\w+)":\s*"|^\s*"[A-Za-z0-9+/=\\n]{200,}"?,?$')
# where the strings of a cell's source stand: four levels deep, written with 1, 2 or 4 spaces a level. Output is deeper
_SOURCE_DEPTH = {4, 8, 16}


def is_notebook(path: str) -> bool:
    return path.lower().endswith(".ipynb")


def _string(text: str) -> str | None:
    m = _STRING.match(text)
    if m:
        whole = m.group(1)
    elif len(text) >= MAX_LINE and text.lstrip().startswith('"'):      # the parser cut the line, and the closing quote with it
        whole = re.sub(r"\\(?:u[0-9a-fA-F]{0,3})?$", "", text.strip()) + '"'
    else:
        return None
    try:
        return re.sub(r"\n$", "", json.loads(whole, strict=False))
    except ValueError:
        return text.strip()


def _inline_list(text: str) -> list[str] | None:
    try:
        got = json.loads(text.rstrip().rstrip(","), strict=False)
    except ValueError:
        return None
    return got if isinstance(got, list) and all(isinstance(t, str) for t in got) else None


def _hidden(text: str) -> str:
    if _PICTURE.match(text):
        return ""
    # a cell or a whole notebook on one line: what can't be taken apart stays as it is, in sight of every rule
    return text if re.search(r'"source":\s*(?:"|\[\s*")', text) else "# " + text.strip()


def _one_line(code: str) -> str:
    """A cell that is one string with line breaks in it. The comments go last, where they hide no code."""
    lines = re.split(r"\r\n|[\r\n]", code)
    plain = [t.strip() for t in ctx.code_only(lines, "python") if t.strip()]
    return "; ".join(plain) + ("  # " + " ".join(lines) if len(plain) < len(lines) else "")


def _unit(rows: list[str]) -> int:
    """How many spaces a level of the JSON is indented by, as far as the diff shows a key of a cell. 0: not known."""
    return next((len(k.group(1)) // 3 for t in rows if (k := _KEY.match(t)) and k.group(2) in ("cell_type", "source", "outputs")
                 and len(k.group(1)) in (3, 6, 12)), 0)


def _code(body: list[str]) -> list[str]:
    """The lines of one cell. A quote that one cell opens, or another language's, must not reach the next cell."""
    out = [_one_line(t) if re.search(r"[\r\n]", t) else t for t in body]
    first = next((t.strip() for t in body if t.strip()), "")
    foreign = first.startswith("%%") and not re.match(r"%%(?:time|timeit|capture|prun)\b", first)
    for q in ('"""', "'''"):
        if foreign or sum(t.count(q) for t in out) % 2:
            out = [t.replace(q, " ".join(q)) for t in out]
    return out


def _looks_like_code(lines: list[str]) -> bool:
    return any(ctx._PYTHON_CODE.match(t[:500]) or t.lstrip()[:1] in "%!" for t in lines if t.strip())


def _read(rows: list[str]) -> list[str]:
    """Consecutive lines of a notebook as Python lines and comments."""
    out = [_hidden(t) for t in rows]
    unit = _unit(rows)
    depths = {4 * unit} if unit else _SOURCE_DEPTH
    kind: str | None = None             # the type of the cell we are in, when its line is in sight
    i = 0
    while i < len(rows):
        key = _KEY.match(rows[i])
        if key and key.group(2) == "cell_type":
            kind = "code" if '"code"' in key.group(3) else "text"
        elif key and key.group(2) in ("outputs", "execution_count") and len(key.group(1)) in (3, 6, 12):
            kind = "code"
        elif unit and rows[i].rstrip() == " " * 2 * unit + "{":
            kind = None                 # the next cell
        source = key is not None and key.group(2) == "source"
        inline = _inline_list(key.group(3)) if source else None
        if inline is not None:                              # the whole cell in a list on this line
            if inline:
                text = (kind or _kind_below(rows, i + 1, unit)) == "text"
                out[i] = "# " + rows[i].strip() if text else _code(["".join(inline)])[0]
            i += 1
            continue
        if source and key.group(3).startswith('"'):         # the whole cell in one string
            if (kind or _kind_below(rows, i + 1, unit)) == "text":
                out[i] = "# " + rows[i].strip()
            elif (code := _string(key.group(3))) is not None:
                out[i] = _code([code])[0]
            i += 1
            continue
        depth = len(rows[i]) - len(rows[i].lstrip())
        if source and key.group(3).strip() == "[" or key is None and depth in depths and _string(rows[i]) is not None:
            start = j = i + 1 if source else i
            body: list[str] = []
            while j < len(rows) and (code := _string(rows[j])) is not None:
                body.append(code)
                j += 1
            cell = kind or _kind_below(rows, j, unit)
            if cell == "code" or cell is None and _looks_like_code(body):
                out[start:j] = _code(body)
            i = max(j, i + 1)
            continue
        i += 1
    return out


def _kind_below(rows: list[str], i: int, unit: int) -> str | None:
    """Colab writes a cell's type and outputs after its source or before it: look on to the end of the cell."""
    for t in rows[i:i + 40]:
        if unit and t.rstrip().rstrip(",") == " " * 2 * unit + "}":
            return None
        key = _KEY.match(t)
        if key and key.group(2) == "cell_type":
            return "code" if '"code"' in key.group(3) else "text"
        if key and key.group(2) in ("outputs", "execution_count"):
            return "code"
    return None


def _side(f: FileChange, side: str) -> dict[int, str]:
    """Line number to text, for every line of the new (`+`) or old (`-`) file that the diff shows."""
    seen: dict[int, str] = {}
    for h in f.hunks:
        rows = h.split("\n")
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", rows[0])
        if not m:
            continue
        n = int(m.group(2 if side == "+" else 1))
        for r in rows[1:]:
            if r[:1] in (side, " ", ""):
                seen[n] = r[1:]
                n += 1
    seen.update({l.number: l.text for l in (f.added if side == "+" else f.removed)})
    return seen


def _decoded(f: FileChange, side: str) -> dict[int, str]:
    seen = _side(f, side)
    out: dict[int, str] = {}
    run: list[int] = []
    for n in sorted(seen) + [None]:
        if run and (n is None or n != run[-1] + 1):
            out.update(zip(run, _read([seen[k] for k in run])))
            run = []
        if n is not None:
            run.append(n)
    return out


def as_python(f: FileChange) -> FileChange:
    """The same change with its code cells as Python. Line numbers stay those of the `.ipynb` file."""
    if f.is_binary:
        return f
    new, old = _decoded(f, "+"), _decoded(f, "-")
    # a line that the parser took apart at a line separator inside it: its pieces share a number, and stay as they are
    for side, lines in ((new, f.added), (old, f.removed)):
        for n in [n for n, k in Counter(l.number for l in lines).items() if k > 1]:
            side.pop(n, None)
    hunks = []
    for h in f.hunks:
        rows = h.split("\n")
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", rows[0])
        if not m:
            hunks.append(h)
            continue
        a, b = int(m.group(1)), int(m.group(2))
        body = [rows[0]]
        for r in rows[1:]:
            if r[:1] == "-":
                body.append("-" + old.get(a, r[1:]))
                a += 1
            elif r[:1] == "\\":
                body.append(r)
            else:
                body.append((r[:1] or " ") + new.get(b, r[1:]))
                b += 1
                a += r[:1] != "+"
        hunks.append("\n".join(body))
    return replace(f, hunks=hunks, added=[Line(l.number, new.get(l.number, l.text)) for l in f.added],
                   removed=[Line(l.number, old.get(l.number, l.text)) for l in f.removed])
