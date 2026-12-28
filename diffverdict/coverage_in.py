"""Which changed lines no test ran, from the coverage report that the project's own CI already makes.

    diffverdict review --coverage coverage.xml
    diffverdict ci --coverage lcov.info --coverage web/coverage/lcov.info

Reads LCOV, Cobertura XML, JaCoCo XML and coverage.py's JSON, recognised by content. We never run tests.

The report is written by the change's own tests, so it is untrusted: its size is capped, entity declarations are
refused, and the paths in it are only compared with the paths of the repository, never opened. What can't be
matched for certain is "no data", never 0% and never 100% (docs/decisions/0024).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from typing import Any, Iterable
from xml.etree import ElementTree

from .models import FileChange

MAX_BYTES = 64 * 1024 * 1024
MAX_LINES = 200_000             # per file, in the compact form that is sent to a server
FORMATS = "LCOV, Cobertura XML, JaCoCo XML or coverage.py JSON"
# installed packages can end in the same path as a file of the repository
FOREIGN = re.compile(r"(^|/)(node_modules|site-packages|dist-packages|\.nuget|\.cargo/registry|\.m2)/")

Hits = dict[int, bool]          # executable line -> did a test run it


class CoverageError(ValueError):
    """A report that can't be used, with a message fit to show as it is."""


def _norm(path: str) -> str:
    path = path.strip().replace("\\", "/").removeprefix("file://")
    path = re.sub(r"^/(?=[A-Za-z]:/)", "", path)
    absolute = path.startswith("/")
    parts: list[str] = []
    for p in path.split("/"):
        if p == ".." and parts and parts[-1] != "..":
            parts.pop()
        elif p not in ("", "."):
            parts.append(p)
    return ("/" if absolute else "") + "/".join(parts)


def _is_absolute(path: str) -> bool:
    return path.startswith("/") or re.match(r"[A-Za-z]:/", path) is not None


def _add(files: dict[str, Hits], path: str, line: Any, ran: bool) -> None:
    try:
        n = int(line)
    except (TypeError, ValueError):
        return
    if n > 0:
        hits = files.setdefault(path, {})
        hits[n] = hits.get(n, False) or ran


def _count(value: str | None) -> int:
    try:
        return int(float(value or 0))
    except (ValueError, OverflowError):
        return 0


# -- formats ----------------------------------------------------------------------------------
def _lcov(text: str) -> tuple[dict[str, Hits], list[str], str]:
    files: dict[str, Hits] = {}
    path = ""
    for raw in text.splitlines():
        key, _, value = raw.strip().partition(":")
        if key == "SF":
            path = _norm(value)
            files.setdefault(path, {})
        elif key == "DA" and path:
            line, _, rest = value.partition(",")
            _add(files, path, line, _count(rest.split(",")[0]) > 0)
        elif key == "end_of_record":
            path = ""
    return files, [], ""


def _coverage_py(text: str) -> tuple[dict[str, Hits], list[str], str]:
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise CoverageError("is not valid JSON") from None
    entries = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(entries, dict):
        raise CoverageError(f"is JSON, but not coverage.py's report; use {FORMATS}")
    files: dict[str, Hits] = {}
    for name, entry in entries.items():
        path = _norm(name)
        files.setdefault(path, {})
        for key, ran in (("executed_lines", True), ("missing_lines", False)):
            lines = entry.get(key) if isinstance(entry, dict) else None
            for n in lines if isinstance(lines, list) else ():
                _add(files, path, n, ran)
    meta = doc.get("meta")
    return files, [], str(meta.get("timestamp") or "")[:19] if isinstance(meta, dict) else ""


def _xml(data: bytes) -> tuple[dict[str, Hits], list[str], str]:
    if b"<!ENTITY" in data or b"\0" in data:        # a plain DOCTYPE is normal here, entities never are
        raise CoverageError("declares XML entities or isn't UTF-8 text, so it was not read")
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, LookupError, ValueError) as e:
        raise CoverageError(f"is not valid XML ({e})") from None
    files: dict[str, Hits] = {}
    if root.tag == "coverage" and root.find(".//class[@filename]") is not None:                 # Cobertura
        for cls in root.iter("class"):
            path = _norm(cls.get("filename") or "")
            files.setdefault(path, {})
            for line in cls.iter("line"):
                _add(files, path, line.get("number"), _count(line.get("hits")) > 0)
        sources = [_norm(s.text) for s in root.iter("source") if s.text and s.text.strip()]
        return files, sources, _when(root.get("timestamp"))
    if root.tag == "report" and root.find(".//sourcefile") is not None:                         # JaCoCo
        for package in root.iter("package"):
            for src in package.iter("sourcefile"):
                path = _norm(f"{package.get('name') or ''}/{src.get('name') or ''}").lstrip("/")
                files.setdefault(path, {})
                for line in src.iter("line"):
                    _add(files, path, line.get("nr"), _count(line.get("ci")) > 0)
        info = root.find("sessioninfo")
        return files, [], _when(info.get("dump") if info is not None else None)
    raise CoverageError(f"is XML, but not a coverage report with files in it; use {FORMATS}")


def _when(stamp: str | None) -> str:
    n = _count(stamp)
    n = n // 1000 if n > 10 ** 11 else n            # coverage.py and JaCoCo write milliseconds, coverlet seconds
    try:
        return dt.datetime.fromtimestamp(n, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if n > 0 else ""
    except (OverflowError, OSError, ValueError):
        return ""


def parse(data: bytes) -> tuple[dict[str, Hits], list[str], str]:
    """(path in the report -> lines, source roots, when it was made)"""
    if len(data) > MAX_BYTES:
        raise CoverageError(f"is larger than {MAX_BYTES // 2 ** 20} MB, so it was not read")
    data = data.removeprefix(b"\xef\xbb\xbf")
    head = data.lstrip()[:1]
    if head == b"<":
        found = _xml(data)
    else:
        text = data.decode("utf-8", "replace")
        if head == b"{":
            found = _coverage_py(text)
        elif re.search(r"^SF:", text, re.M):
            found = _lcov(text)
        else:
            raise CoverageError("is empty" if not text.strip() else f"is in no format we know; use {FORMATS}")
    if not any(found[0].values()):
        raise CoverageError("lists no executable lines: did the tests run?")
    return found


# -- which file of the repository a path in the report means ----------------------------------
class _Paths:
    def __init__(self, known: Iterable[str]):
        self.known = set(known)
        self.by_name: dict[str, list[str]] = {}
        for p in self.known:
            self.by_name.setdefault(p.rsplit("/", 1)[-1], []).append(p)

    def ending(self, tail: str) -> str | None:
        """The only file whose path ends with `tail`; None when there are several."""
        hits = [p for p in self.by_name.get(tail.rsplit("/", 1)[-1], ()) if p == tail or p.endswith("/" + tail)]
        return hits[0] if len(hits) == 1 else None

    def container_root(self, names: Iterable[str]) -> str:
        """Where the checkout was when the tests ran (`/app`, `C:/agent/_work/1/s`): the prefix most files agree on."""
        votes: Counter[str] = Counter()
        for name in names:
            parts = name.split("/")
            for i in range(1, len(parts) - 1):
                if "/".join(parts[i:]) in self.known:
                    votes["/".join(parts[:i])] += 1
                    break
        return votes.most_common(1)[0][0] if votes else ""

    def resolve(self, name: str, sources: list[str], near: list[str], root: str) -> tuple[int, str] | None:
        """(how sure, file); 0 is surest. `near` holds the report's own folder and the ones above it, because a
        package of a monorepo writes paths relative to itself."""
        if FOREIGN.search(name):
            return None
        def exact(full: str) -> str | None:
            if _is_absolute(full):
                path = full[len(root) + 1:] if root and full.startswith(root + "/") else ""
                return path if path in self.known else None
            return next((p for folder in near if (p := f"{folder}/{full}" if folder else full) in self.known), None)

        # several source roots can hold a file of this name, and the report has already mixed their lines
        found = {p for s in sources if (p := exact(f"{s}/{name}"))} if not _is_absolute(name) else set()
        if len(found) > 1:
            return None
        if hit := next(iter(found), None) or exact(name):
            return 0, hit
        if _is_absolute(name):
            parts = name.split("/")
            for i in range(1, len(parts) - 1):          # at least a folder and a name have to agree
                if hit := self.ending("/".join(parts[i:])):
                    return 1, hit
            return None
        hit = self.ending(name)
        return (1, hit) if hit else None


def _near(report: str, repo: str) -> list[str]:
    top = os.path.realpath(repo)
    rel = os.path.relpath(os.path.dirname(os.path.realpath(report)), top).replace(os.sep, "/")
    if rel == "." or rel.startswith("..") or os.path.isabs(rel):
        return [""]
    parts = rel.split("/")
    return ["/".join(parts[:i]) for i in range(len(parts), -1, -1)]


def load(reports: list[str], files: list[FileChange], repo: str = ".", tracked: Iterable[str] = (),
         moved_on: Iterable[str] = ()) -> dict[str, Any]:
    """What the reports say about the lines this change adds, small enough to send to a server:
    {"files": {path: {"ran": [...], "missed": [...]}}, "notes": [...], "made": [...]}.

    `moved_on` are files whose checkout differs from the reviewed commit, so that their line numbers don't fit."""
    changed = {f.path: {l.number for l in f.added} for f in files if f.status != "deleted" and f.added}
    paths = _Paths({*tracked, *changed})
    skip = set(moved_on)
    merged: dict[str, Hits] = {}
    notes: list[str] = []
    made: list[str] = []
    for report in reports:
        name = os.path.basename(report)
        try:
            with open(report, "rb") as fh:
                entries, sources, when = parse(fh.read(MAX_BYTES + 1))
        except OSError as e:
            notes.append(f"{name} could not be read ({e.strerror or e})")
            continue
        except CoverageError as e:
            notes.append(f"{name} {e}")
            continue
        if when:
            made.append(f"{name} was made at {when}")
        near = _near(report, repo)
        here = os.path.realpath(repo).replace(os.sep, "/")
        absolute = [f"{s}/{n}" for n in entries for s in (sources or [""]) if _is_absolute(s) and not _is_absolute(n)]
        absolute += [n for n in entries if _is_absolute(n)]
        root = here if any(n.startswith(here + "/") for n in absolute) else paths.container_root(absolute)
        best: dict[str, tuple[int, list[str]]] = {}
        for entry in entries:
            if found := paths.resolve(entry, sources, near, root):
                sure, path = found
                if path not in best or sure < best[path][0]:
                    best[path] = (sure, [entry])
                elif sure == best[path][0]:
                    best[path][1].append(entry)
        if not best:
            notes.append(f"{name} has no file of this repository in it; its paths look like "
                         + re.sub(r"[^\w./:@+ -]", "?", next(iter(entries)))[:120])
            continue
        for path, (_, names) in best.items():
            if path in changed and len(names) == 1:             # two files that fit equally well: no data
                hits = merged.setdefault(path, {})
                for n, ran in entries[names[0]].items():
                    hits[n] = hits.get(n, False) or ran
    if stale := sorted(skip & set(merged)):
        notes.append(f"the tests ran on another version of {', '.join(stale[:3])}"
                     + (f" and {len(stale) - 3} more" if len(stale) > 3 else "") + ", so its lines can't be compared")
    out = {}
    for path, hits in merged.items():
        if path not in skip:
            out[path] = {"ran": sorted(n for n in changed[path] if hits.get(n) is True),
                         "missed": sorted(n for n in changed[path] if hits.get(n) is False)}
    return {"files": out, "notes": notes, "made": made}


def from_payload(value: Any) -> dict[str, Any]:
    """The compact form as it arrives over the network: everything of the wrong type is refused."""
    lines = lambda v: isinstance(v, list) and len(v) <= MAX_LINES and \
        all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in v)                    # noqa: E731
    texts = lambda v: isinstance(v, list) and all(isinstance(t, str) for t in v)                    # noqa: E731
    files = value.get("files") if isinstance(value, dict) else None
    if not isinstance(files, dict) or not all(
            isinstance(f, dict) and lines(f.get("ran")) and lines(f.get("missed")) for f in files.values()) or \
            not texts(value.get("notes", [])) or not texts(value.get("made", [])):
        raise CoverageError("'coverage' must be {\"files\": {path: {\"ran\": [lines], \"missed\": [lines]}}, "
                            "\"notes\": [text]}")
    return {"files": {p: {"ran": f["ran"], "missed": f["missed"]} for p, f in files.items()},
            "notes": [t[:300] for t in value.get("notes", [])[:20]], "made": [t[:100] for t in value.get("made", [])[:20]]}


def ranges(numbers: list[int]) -> str:
    """[3, 4, 5, 9] -> "3-5, 9" """
    out: list[list[int]] = []
    for n in sorted(set(numbers)):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    text = [str(a) if a == b else f"{a}-{b}" for a, b in out]
    return ", ".join(text[:8]) + (f" and {len(text) - 8} more places" if len(text) > 8 else "")
