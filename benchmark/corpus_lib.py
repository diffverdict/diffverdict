"""Helpers to turn before/after file contents into git-style unified diffs and case folders."""
from __future__ import annotations

import difflib
import json
import shutil
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "cases"


def d(s: str) -> str:
    """Dedent and strip the leading newline of a triple-quoted block."""
    return textwrap.dedent(s).lstrip("\n")


def file_diff(path: str, before: str | None, after: str | None) -> str:
    a = (before or "").splitlines(keepends=True)
    b = (after or "").splitlines(keepends=True)
    a = [x if x.endswith("\n") else x + "\n" for x in a]
    b = [x if x.endswith("\n") else x + "\n" for x in b]
    head = [f"diff --git a/{path} b/{path}\n"]
    if before is None:
        head.append("new file mode 100644\n")
    elif after is None:
        head.append("deleted file mode 100644\n")
    body = list(difflib.unified_diff(
        a, b,
        fromfile="/dev/null" if before is None else f"a/{path}",
        tofile="/dev/null" if after is None else f"b/{path}", n=3))
    return "".join(head + body)


def rename_diff(old: str, new: str) -> str:
    return (f"diff --git a/{old} b/{new}\nsimilarity index 100%\n"
            f"rename from {old}\nrename to {new}\n")


def write_case(case_id: str, *, title: str, description: str, expected: str, files: list,
               notes: str, acceptable: list[str] | None = None, set_: str = "train",
               raw: str = "") -> None:
    """files: list of (path, before|None, after|None)."""
    out = ROOT / case_id
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    diff = "".join(file_diff(p, b, a) for p, b, a in files) + raw
    (out / "pr.diff").write_text(diff)
    (out / "meta.json").write_text(json.dumps({
        "title": title, "description": description, "expected": expected,
        "acceptable": acceptable or [], "set": set_, "notes": notes}, indent=2) + "\n")
