"""Code around a change, read from the local git checkout, for the LLM reviewer.

A diff shows that a function's signature changed; it does not show who calls it. A reviewer that sees only
the diff has to guess, and guesses are where AI review gets its false alarms. This module finds, for the
changed files:

  1. the rest of the function each hunk sits in;
  2. callers of functions that changed or were removed (changed contracts first);
  3. definitions of what the added lines call or import, when they live in the repository;
  4. the tests that cover a changed file but are not part of the change;
  5. the maintainers' review rules (AGENTS.md, CLAUDE.md, CONTRIBUTING.md), from the *base* revision,
     because the author of the pull request controls the head (docs/decisions/0006).

It is a text search, not an index or a type checker: `git grep` plus a regex outline per language. That keeps
it standard-library only, offline and deterministic (the same commits give the same context). When a name is
ambiguous it is left out: wrong context misleads a reviewer more than missing context does.

Safety: files are read from git objects, never through symlinks or from outside the repository. Generated,
vendored, lock and key files are skipped, credentials are redacted, and every read has a time and size limit.
See docs/decisions/0015.
"""
from __future__ import annotations

import bisect
import os
import re
import stat
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import context as ctx
from . import gitutil
from .config import is_ignored
from .models import FileChange, PullRequest

WORKTREE = ":worktree"          # head markers: files on disk, or the staged files
INDEX = ":index"

DEFAULT_BUDGET = 40_000
MAX_BLOB = 400_000              # bytes; larger files are data or bundles
MAX_FILES = 60                  # changed files looked at, largest change first
MAX_SYMBOLS = 25                # changed symbols whose callers are searched
MAX_NAMES = 60                  # names whose definitions are searched
MAX_CALLERS = 5                 # call sites shown per symbol; the rest are listed by location
MAX_SITE_FILES = 40             # files read to find the callers of one symbol
MAX_SECONDS = 45.0              # stop reading after this long (huge repositories); the result is then partial
MAX_READS = 300                 # files read per review
KIND_SHARE = {"enclosing": 0.4, "caller": 0.55, "definition": 0.4, "test": 0.25}
FILE_SHARE = 0.35
GUIDANCE_SHARE = 0.15

SECRET_FILE = re.compile(r"(?i)(^|/)(\.env[^/]*|[^/]*\.(pem|key|p12|pfx|jks|keystore|kdbx|ppk)|"
                         r"id_(rsa|dsa|ecdsa|ed25519)[^/]*|\.netrc|\.npmrc|\.pypirc|\.htpasswd|credentials[^/]*)$")
THIRD_PARTY = re.compile(r"(?i)(^|/)(third[_-]?party|external|deps|site-packages|\.venv|venv|bower_components|"
                         r"target|bin|obj|testdata|fixtures|__fixtures__|migrations)/|\.(designer|g|generated)\.\w+$")

FAMILY = {"python": "py", "javascript": "js", "typescript": "js", "csharp": "cs", "java": "jvm", "kotlin": "jvm",
          "go": "go", "ruby": "rb", "php": "php", "rust": "rs"}
FAMILY_EXT = {"py": (".py",), "js": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), "cs": (".cs",),
              "jvm": (".java", ".kt", ".kts"), "go": (".go",), "rb": (".rb",), "php": (".php",), "rs": (".rs",)}

# Names every code base and standard library uses: a text search can't tell whose `get` it is.
COMMON = frozenset("""
    add all any append apply args assert assertEqual assertTrue assertFalse assertIn begin bind bool build call
    catch check clear clone close code config connect contains context copy count create data date debug decode
    default delete describe destroy dict dispose done each emit empty encode end equals error exec execute exists
    exit expect export extend fail filter final find first flush fmt forEach format free from func function get
    getattr group handle handler has hasattr hash head id if import in index info init insert instance int invoke
    is isinstance items it item iter join key keys kwargs last len length less list load lock log main make map
    match max merge message min mock name new next none null object ok on open option options parse path patch
    ping poll pop post print process push put query raise range read ready reduce ref register reject release
    remove render repeat replace replaceAll request require reset resolve response result return reverse round run
    save search select self send set setattr setUp tearDown setup shift show size sleep slice some sort sorted
    split splice start state status stop str string strip sub sum super swap switch take tap test text then this
    throw time to toString top trim true try tuple type types undefined unlock unwrap update use using utils
    val validate value values var verify version view wait warn while with wrap write yield zip String Object List
    Map Set Array Date Error Exception Promise Number Boolean Integer Long Double Optional Result Option Vec Task
    includes startsWith endsWith indexOf toUpperCase toLowerCase toFixed flatMap fromEntries entries hashCode charAt
    ToString GetHashCode Equals assertEquals assertNotEquals assertThat assertRaises toBe toEqual File Blob Class
    Some None Ok Err Console Math Guid DateTime Exception ValueError TypeError KeyError RuntimeError OSError
    """.split())
KEYWORDS = frozenset("""if for while switch catch return function new await throw else case in yield using lock when
    typeof sizeof nameof match foreach elseif do try with and or not lambda print assert del echo isset unset list
    array fn func def class import from as is delete void instanceof super this self base""".split())

NAME = r"[A-Za-z_$][\w$]*"
CONST = re.compile(r"^(?:export[ \t]+)?(?:(?:pub[ \t]+)?(?:const|static|final|val|let|var)[ \t]+)?"
                   r"([A-Z][A-Z0-9_]{2,})[ \t]*(?::[^=\n]{1,80})?=(?!=)", re.M)
_DECL = {
    "py": [(re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(\w+)", re.M), "function"),
           (re.compile(r"^[ \t]*class[ \t]+(\w+)", re.M), "class")],
    "js": [(re.compile(rf"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?function[ \t]*\*?[ \t]*({NAME})",
                       re.M), "function"),
           (re.compile(rf"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:declare[ \t]+)?(?:abstract[ \t]+)?"
                       rf"(?:const[ \t]+)?(?:class|interface|enum|type|namespace)[ \t]+({NAME})(?=[ \t]*[<{{=]|"
                       rf"[ \t]+(?:extends|implements)|[ \t]*$)", re.M), "class"),
           (re.compile(rf"^[ \t]*(?:{NAME}\.){{1,4}}({NAME})[ \t]*=[ \t]*(?:async[ \t]+)?(?:function\b|"
                       rf"\([^()\n]{{0,200}}\)[ \t]*=>)", re.M), "function"),
           (re.compile(rf"^[ \t]+({NAME})[ \t]*:[ \t]*(?:async[ \t]+)?function\b", re.M), "function"),
           (re.compile(rf"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+({NAME})[ \t]*(?::[^=\n]{{1,120}})?="
                       rf"[ \t]*(?:async[ \t]*)?(?:function\b|\([^;\n]{{0,300}}(?:=>|$)|{NAME}[ \t]*=>|"
                       rf"(?:React\.)?(?:useCallback|memo|forwardRef)\()", re.M), "function")],
    "go": [(re.compile(r"^func[ \t]+(?:\([^)\n]*\)[ \t]*)?(\w+)", re.M), "function"),
           (re.compile(r"^type[ \t]+(\w+)", re.M), "class")],
    "rs": [(re.compile(r"^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?(?:(?:const|async|unsafe|default)[ \t]+){0,3}"
                       r"(?:extern[ \t]+\S+[ \t]+)?fn[ \t]+(\w+)", re.M), "function"),
           (re.compile(r"^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?(?:struct|enum|trait|type|union)[ \t]+(\w+)", re.M),
            "class"),
           (re.compile(r"^[ \t]*(?:unsafe[ \t]+)?impl\b(?:<[^>\n]*>)?[ \t]+(?:[^\n{]{1,120}[ \t]for[ \t]+)?(\w+)",
                       re.M), "scope")],
    "rb": [(re.compile(r"^[ \t]*def[ \t]+(?:self\.)?(\w+)", re.M), "function"),
           (re.compile(r"^[ \t]*class[ \t]+(?:\w+::)*(\w+)", re.M), "class"),
           (re.compile(r"^[ \t]*module[ \t]+(?:\w+::)*(\w+)", re.M), "scope")],
    "php": [(re.compile(r"^[ \t]*(?:(?:public|private|protected|static|final|abstract)[ \t]+){0,4}"
                        r"function[ \t]+&?(\w+)", re.M | re.I), "function"),
            (re.compile(r"^[ \t]*(?:(?:final|abstract|readonly)[ \t]+){0,3}(?:class|interface|trait|enum)[ \t]+(\w+)",
                        re.M | re.I), "class")],
}
_TYPE_DECL = re.compile(r"^[ \t]*(?:[\w@]+[ \t]+){0,6}?(?:class|interface|struct|record|enum|object)[ \t]+"
                        r"(?:struct[ \t]+|class[ \t]+)?([A-Z]\w*)", re.M)
_DECL["cs"] = [(_TYPE_DECL, "class")]
_DECL["jvm"] = [(_TYPE_DECL, "class"),
                (re.compile(r"^[ \t]*(?:[\w@]+[ \t]+){0,6}?fun[ \t]+(?:<[^>\n]*>[ \t]*)?(?:[\w<>?]+\.)?(\w+)", re.M),
                 "function")]
_METHOD_NAME = re.compile(rf"({NAME})[ \t]*(?:<[^<>()\n]{{0,80}}>)?[ \t]*\(")
_METHOD_PREFIX = re.compile(r"^[\w \t.<>\[\],?@:*#]*$")
_ATTRS = re.compile(r"^[ \t]*(?:\[[^\]\n]*\][ \t]*|@\w+(?:\([^)\n]*\))?[ \t]+)*")
_JS_MODIFIERS = frozenset("public private protected static async readonly override abstract get set".split())

_STR = r"""\"(?:\\.|[^\"\\\n])*\"?|'(?:\\.|[^'\\\n])*'?"""
_C = r"//[^\n]*|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)"
_TRIPLE = r'"""(?:\\.|[^\\"]|"(?!""))*(?:"""|\Z)'
_LITERALS = {
    "py": re.compile(rf"{_TRIPLE}|'''(?:\\.|[^\\']|'(?!''))*(?:'''|\Z)|{_STR}|#[^\n]*", re.S),
    "js": re.compile(rf"{_C}|{_STR}|`(?:\\.|[^`\\])*`?", re.S),
    "go": re.compile(rf"{_C}|\"(?:\\.|[^\"\\\n])*\"?|'(?:\\.|[^'\\\n])*'|`[^`]*`?", re.S),
    "cs": re.compile(rf"{_C}|{_TRIPLE}|\$?@\$?\"(?:\"\"|[^\"])*\"?|{_STR}", re.S),
    "jvm": re.compile(rf"{_C}|{_TRIPLE}|{_STR}", re.S),
    "php": re.compile(rf"{_C}|#(?!\[)[^\n]*|{_STR}", re.S),
    "rb": re.compile(rf"^=begin\b(?:(?!^=end)[^\n]*\n)*|{_STR}|#(?!\{{)[^\n]*", re.S | re.M),
    "rs": re.compile(rf"{_C}|r#\"(?:[^\"]|\"(?!#))*(?:\"#|\Z)|\"(?:\\.|[^\"\\])*\"?|'(?:\\[^\n']{{1,10}}|[^'\\\n])'", re.S),
}
_NOT_NL = re.compile(r"[^\n]")


@dataclass
class Checkout:
    """Where the change can be read: the repository root, the commit it starts from and what it leads to."""
    root: str
    base: str                       # commit id, "" when unknown
    head: str                       # commit id, WORKTREE or INDEX
    ignore: list[str] = field(default_factory=list)


@dataclass
class Symbol:
    name: str
    kind: str                       # function | class | const | scope (a Rust impl block)
    start: int                      # 1-based, decorators included
    end: int
    line: int                       # line of the declaration itself
    signature: str
    parent: "Symbol | None" = None
    owner: str = ""                 # the class, impl block or Go receiver type it belongs to


@dataclass
class Snippet:
    kind: str                       # enclosing | caller | definition | test
    path: str
    lines: list[int]
    why: str
    order: tuple
    header: list[int] = field(default_factory=list)     # the class line around a method, shown for orientation

    @property
    def where(self) -> str:
        return f"{self.path}:{self.lines[0]}-{self.lines[-1]}"


@dataclass
class Related:
    text: str = ""                  # for the <related_code> block
    guidance: str = ""              # for the <repo_guidance> block
    files: list[str] = field(default_factory=list)
    snippets: list[tuple[str, str, str]] = field(default_factory=list)      # (kind, "path:a-b", why)
    partial: bool = False           # the time limit was reached

    @property
    def chars(self) -> int:
        return len(self.text) + len(self.guidance)


# -- where to read ------------------------------------------------------------------------------------

def _commit(root: str, rev: str) -> str:
    try:
        rev = gitutil._check_rev(rev) + "^{commit}"
        return gitutil.run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", rev], root).strip()
    except gitutil.GitError:
        return ""


def checkout(repo: str, base: str, head: str = "HEAD", config: dict[str, Any] | None = None,
             merge_base: bool = False) -> Checkout | None:
    """Pin the revisions to commit ids. None when this is not a checkout or a revision is missing."""
    try:
        root = gitutil.toplevel(repo)
    except gitutil.GitError:
        return None
    to = head if head in (WORKTREE, INDEX) else _commit(root, head)
    if not to:
        return None
    start = _commit(root, base) if base else ""
    if start and merge_base:
        tip = "HEAD" if to in (WORKTREE, INDEX) else to
        start = gitutil.run_git(["merge-base", "--end-of-options", start, tip], root, check=False).strip()
    return Checkout(root, start, to, list((config or {}).get("ignore", {}).get("paths", [])))


def from_range(repo: str, rng: str, config: dict[str, Any] | None = None) -> Checkout | None:
    """The checkout behind a `git diff` range: A..B, A...B, or a single revision (compared with the files on disk)."""
    m = re.match(r"^(.*?)(\.{2,3})(.*)$", rng)
    if not m:
        return checkout(repo, rng, WORKTREE, config)
    return checkout(repo, m.group(1) or "HEAD", m.group(3) or "HEAD", config, merge_base=m.group(2) == "...")


class Tree:
    """The text files of one revision (a commit, the index, or the tracked files on disk)."""

    def __init__(self, co: Checkout, rev: str, deadline: float):
        self.co, self.rev, self.deadline = co, rev, deadline
        self.late = False
        self.blobs: dict[str, str] = {}
        self.reads = 0
        self._text: dict[str, str | None] = {}
        self._outline: dict[str, "Outline | None"] = {}
        if rev in (WORKTREE, INDEX):
            raw = self._git(["ls-files", "-s", "-z", "--full-name"], max_bytes=40_000_000)
        else:
            raw = self._git(["ls-tree", "-r", "-z", "--full-tree", "--end-of-options", rev],
                            max_bytes=40_000_000)
        for rec in raw.split(b"\0")[:-1]:
            meta, _, path = rec.partition(b"\t")
            parts = meta.split()
            if len(parts) != 3 or not parts[0].startswith(b"100"):      # no symlinks (120000), no submodules (160000)
                continue
            if rev in (WORKTREE, INDEX) and parts[2] != b"0":           # unmerged
                continue
            sha = parts[1] if rev in (WORKTREE, INDEX) else parts[2]
            self.blobs[path.decode("utf-8", "replace")] = sha.decode("ascii", "replace")

    def _git(self, args: list[str], max_bytes: int = 8_000_000) -> bytes:
        left = self.deadline - time.monotonic()
        if left <= 0:
            self.late = True
            return b""
        return gitutil.read_git(args, self.co.root, timeout=min(20.0, left), max_bytes=max_bytes)

    def text(self, path: str) -> str | None:
        if path not in self._text:
            self._text[path] = self._read(path)
        return self._text[path]

    def _read(self, path: str) -> str | None:
        if path not in self.blobs or self.reads >= MAX_READS or SECRET_FILE.search(path):
            return None
        self.reads += 1
        if self.rev == WORKTREE:
            data = _read_regular(self.co.root, path)
        else:
            data = self._git(["cat-file", "blob", self.blobs[path]], max_bytes=MAX_BLOB + 1)
        if not data or len(data) > MAX_BLOB or b"\0" in data[:8000]:
            return None
        return data.decode("utf-8", "replace").replace("\r\n", "\n")

    def expired(self) -> bool:
        self.late = self.late or time.monotonic() > self.deadline
        return self.late

    def outline(self, path: str) -> "Outline | None":
        if path not in self._outline:
            fam = FAMILY.get(ctx.language(path))
            text = self.text(path) if fam and not self.expired() else None
            self._outline[path] = Outline(text, fam) if text is not None and fam else None
        return self._outline[path]

    def usable(self, path: str) -> bool:
        return (path in self.blobs and ctx.language(path) in FAMILY and not ctx.is_generated(path)
                and not THIRD_PARTY.search(path) and not SECRET_FILE.search(path)
                and not is_ignored(path, {"ignore": {"paths": self.co.ignore}}))

    def grep(self, words: Iterable[str], fam: str, whole_word: bool = True, names_only: bool = False
             ) -> list[tuple[str, int, str]]:
        """(path, line number, line) of every line with one of the literal `words`, in path order."""
        words = sorted(set(words))
        if not words:
            return []
        args = ["-c", "grep.fallbackToNoIndex=false", "grep", "-I", "-F", "-z", "--full-name", "--no-color",
                "--no-textconv", "--no-recurse-submodules"]
        args += ["-w"] if whole_word else []
        args += ["-l"] if names_only else ["-n"]
        args += ["--cached"] if self.rev == INDEX else []
        for w in words:
            args += ["-e", w]
        prefix = ""
        if self.rev not in (WORKTREE, INDEX):
            args += [self.rev]                      # a full commit id from rev-parse, never outside input
            prefix = self.rev + ":"
        raw = self._git([*args, "--", *(f"*{e}" for e in FAMILY_EXT[fam])])
        out = []
        if names_only:
            return [(p.decode("utf-8", "replace").removeprefix(prefix), 0, "") for p in raw.split(b"\0")[:-1]]
        for rec in raw.split(b"\n")[:-1]:
            parts = rec.split(b"\0", 2)
            if len(parts) == 3 and parts[1].isdigit():
                out.append((parts[0].decode("utf-8", "replace").removeprefix(prefix), int(parts[1]),
                            parts[2].decode("utf-8", "replace")[:1000]))
        return out


def _read_regular(root: str, path: str) -> bytes:
    """A tracked file on disk; nothing if any part of its path is a symlink or it isn't a regular file."""
    root = os.path.realpath(root)
    full = os.path.join(root, *path.split("/"))
    if os.path.realpath(full) != full:
        return b""
    try:
        fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as fh:
            return fh.read(MAX_BLOB + 1) if stat.S_ISREG(os.fstat(fh.fileno()).st_mode) else b""
    except OSError:
        return b""


# -- outline ------------------------------------------------------------------------------------------

def mask(text: str, fam: str) -> str:
    """The text with comments and string contents blanked, same length and line breaks."""
    return _LITERALS[fam].sub(lambda m: _NOT_NL.sub(" ", m.group(0)), text)


class Outline:
    """Functions, types and constants of one file, found with regexes over masked text."""

    def __init__(self, text: str, fam: str):
        self.fam, self.text = fam, text
        self.lines = text.split("\n")
        self.masked = mask(text, fam)
        self.masked_lines = self.masked.split("\n")
        self._offsets = [0]
        for ln in self.masked_lines:
            self._offsets.append(self._offsets[-1] + len(ln) + 1)
        self._inside: set[int] = set()              # lines that start inside a string
        if fam == "py":
            for m in _LITERALS[fam].finditer(text):
                if "\n" in m.group(0):
                    self._inside.update(range(self._line_at(m.start()) + 1, self._line_at(m.end() - 1) + 1))
        self.symbols = self._find()
        self.imports = self._import_lines()

    def _line_at(self, pos: int) -> int:
        return bisect.bisect_right(self._offsets, pos)

    def _import_lines(self) -> set[int]:
        out, inside = set(), False
        for no, ln in enumerate(self.lines, 1):
            opened = len(ln) <= 1000 and IMPORT.search(ln) is not None
            if opened or inside:
                out.add(no)
            # multi-line imports: `from x import (`, Go's `import (`, `use a::{`
            inside = (opened and ln.rstrip().endswith(("(", "{", ","))) or \
                     (inside and not re.match(r"\s*[)}]", ln) and len(out) < 2000)
        return out

    def _find(self) -> list[Symbol]:
        found: dict[int, tuple[int, str, str]] = {}         # line -> (name end, name, kind)
        for rx, kind in _DECL[self.fam]:
            for m in rx.finditer(self.masked):
                found.setdefault(self._line_at(m.start(1)), (m.end(1), m.group(1), kind))
        for m in CONST.finditer(self.masked):
            found.setdefault(self._line_at(m.start(1)), (m.end(1), m.group(1), "const"))
        if self.fam in ("cs", "jvm", "js"):
            for i, ln in enumerate(self.masked_lines, 1):
                if i not in found and "(" in ln and len(ln) <= 400:
                    hit = self._method(ln, i)
                    if hit:
                        found[i] = hit
        out: list[Symbol] = []
        stack: list[Symbol] = []
        for line in sorted(found):
            pos, name, kind = found[line]
            end, header_end = self._extent(line, pos, kind)
            start = line
            while start > 1 and re.match(r"\s*(@\w|\[[A-Z]|#\[)", self.masked_lines[start - 2]):
                start -= 1
            head = self.text[self._offsets[start - 1]:header_end]
            sym = Symbol(name, kind, start, end, line, re.sub(r"\s+", " ", head).strip().rstrip("{:; "))
            while stack and stack[-1].end < end:
                stack.pop()
            sym.parent = stack[-1] if stack else None
            if self.fam == "go":
                recv = re.match(r"func[ \t]*\([^)\n]*?(\w+)(?:\[[^\]\n]*\])?[ \t]*\)", self.masked_lines[line - 1])
                sym.owner = recv.group(1) if recv else ""
            elif sym.parent and sym.parent.kind in ("class", "scope"):
                sym.owner = sym.parent.name
            stack.append(sym)
            out.append(sym)
        return out

    def _method(self, ln: str, no: int) -> tuple[int, str, str] | None:
        """A C#/Java/JS method declared without a keyword (`Type Name(...) {`). Calls look alike: check both sides."""
        skip = _ATTRS.match(ln)
        at = skip.end() if skip else 0
        m = _METHOD_NAME.search(ln, at)
        if not m or m.group(1) in KEYWORDS:
            return None
        before = ln[at:m.start(1)]
        words = re.findall(r"\w+", before)
        if self.fam == "js":
            if not (ln[:1].isspace() and set(words) <= _JS_MODIFIERS and re.match(r"^[\s\w*#]*$", before)):
                return None
        elif not words or words[-1] == "new" or before.rstrip()[-1:] in ".:," or not _METHOD_PREFIX.match(before) \
                or KEYWORDS & (set(words) - {"new"}):
            return None
        close = self._balance(self._offsets[no - 1] + m.end() - 1, 6000)
        if close is None:
            return None
        after = self.masked[close:close + 200].lstrip()
        ok = after.startswith(("{", ":") if self.fam == "js" else ("{", ";", "=>", "where", "throws", ":"))
        return (self._offsets[no - 1] + m.end(1), m.group(1), "function") if ok else None

    def _balance(self, pos: int, limit: int) -> int | None:
        """The offset just after the bracket that closes the one at `pos`."""
        depth = 0
        for m in re.compile(r"[()\[\]{}]").finditer(self.masked, pos, min(len(self.masked), pos + limit)):
            depth += 1 if m.group(0) in "([{" else -1
            if depth == 0:
                return m.end()
        return None

    def _extent(self, line: int, pos: int, kind: str) -> tuple[int, int]:
        """(last line, offset where the signature ends) of the declaration on `line`; `pos` is just after its name."""
        if self.fam in ("py", "rb") and kind != "const":
            return self._extent_indent(line, pos)
        # a constant and a Go type without a body end with their line
        flat = kind == "const" or (kind == "class" and self.fam == "go")
        stop = re.compile(r"[(\[{;]|=>|\n" if flat else r"[(\[{;]|=>|=(?!=)")
        i, n, arrow = pos, min(len(self.masked), pos + 20_000), False
        while i < n:
            m = stop.search(self.masked, i, n)
            if not m:
                break
            tok, at = m.group(0), m.start()
            if tok == "\n":
                return self._line_at(at), at
            if tok == "{":
                close = self._balance(at, len(self.masked)) or len(self.masked)
                if kind == "const":
                    return self._line_at(close - 1), close
                if not arrow and self.fam == "js" and re.match(r"[ \t]*(\[\])?[ \t]*(\{|=>|\|)", self.masked[close:close + 40]):
                    i = close                               # `(): {a: number} {`: an object type, the body follows
                    continue
                return self._line_at(close - 1), at
            if tok == ";":
                return self._line_at(at), at
            if tok in "([":
                close = self._balance(at, 20_000)
                if close is None:
                    break
                if arrow and tok == "(":                    # `=> ( ... )`
                    return self._line_at(close - 1), at
                i = close
                if self.fam == "go" and kind == "function" or arrow or self.fam == "jvm":
                    # Go/Kotlin declarations and arrow bodies end with the line when nothing opens a block on it
                    eol = self.masked.find("\n", i)
                    rest = self.masked[i:eol if eol >= 0 else len(self.masked)]
                    if not re.search(r"[{(\[=;]", rest) and not re.match(r"\s*(\{|throws|where|=|:)",
                                                                        self.masked[eol:eol + 200] if eol >= 0 else ""):
                        return self._line_at(i - 1), i
                continue
            if tok == "=>" or (tok == "=" and (self.fam == "jvm" or (self.fam == "js" and kind == "class"))):
                arrow = True
                body = re.compile(r"\S").search(self.masked, m.end())
                if body and body.group(0) not in "({[":
                    first = self._line_at(body.start())
                    return self._statement_end(first, line), m.start()
            i = m.end()
        return line, self._offsets[line] - 1

    def _statement_end(self, first: int, decl: int) -> int:
        """An expression body: up to `;`, or until the indentation returns to the declaration's."""
        base = _indent(self.masked_lines[decl - 1])
        for no in range(first, min(first + 80, len(self.masked_lines) + 1)):
            if self.masked_lines[no - 1].rstrip().endswith(";"):
                return no
            nxt = self.masked_lines[no] if no < len(self.masked_lines) else ""
            if not nxt.strip() or _indent(nxt) <= base:
                return no
        return first

    def _extent_indent(self, line: int, pos: int) -> tuple[int, int]:
        header, sig = line, self._offsets[line] - 1
        if self.fam == "py":
            m = re.compile(r"[(\[:]").search(self.masked, pos)
            while m and m.group(0) != ":":
                close = self._balance(m.start(), 20_000)
                m = re.compile(r"[(\[:]").search(self.masked, close) if close else None
            if m:
                header, sig = self._line_at(m.start()), m.start()
        base, last = _indent(self.masked_lines[line - 1]), header
        for no in range(header + 1, len(self.masked_lines) + 1):
            masked = self.masked_lines[no - 1]
            if no in self._inside:
                last = no                                                   # a string opened in the body goes on
            elif not masked.strip():
                # a line of a string or comment belongs to the body if it is indented (docstrings, notes)
                if self.lines[no - 1].strip() and _indent(self.lines[no - 1]) > base:
                    last = no
            elif _indent(masked) <= base:
                if self.fam == "rb" and re.match(r"\s*end\b", masked):
                    return no, sig
                if self.fam == "py" and re.match(r"\s*[)\]}]", masked):     # closing bracket of a dedented literal
                    last = no
                    continue
                break
            else:
                last = no
        return last, sig

    def at(self, line: int, kinds: tuple[str, ...] = ("function",)) -> Symbol | None:
        """The innermost symbol of these kinds that contains the line."""
        best = None
        for s in self.symbols:
            if s.start > line:
                break
            if s.kind in kinds and s.end >= line:
                best = s
        return best


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _unit(s: Symbol) -> Symbol:
    """A nested helper is reached through the function around it, so climb to that one."""
    while s.parent and s.parent.kind == "function":
        s = s.parent
    return s


# -- what changed -------------------------------------------------------------------------------------

@dataclass
class Changed:
    name: str
    path: str
    kind: str
    container: str
    how: str                        # removed | signature | body
    fam: str
    churn: int = 0


def _signatures(o: Outline | None) -> dict[tuple[str, str], set[str]]:
    """Every declaration of a file by (owner, name); overloads share a name."""
    out: dict[tuple[str, str], set[str]] = defaultdict(set)
    for s in o.symbols if o else ():
        out[(s.owner, s.name)].add(s.signature)
    return out


CONSTRUCTORS = {"__init__", "__new__", "constructor", "__construct", "initialize"}


def changed_symbols(files: list[FileChange], new: Tree, old: Tree | None) -> list[Changed]:
    out: dict[tuple[str, str, str], Changed] = {}
    for f in files:
        fam = FAMILY.get(ctx.language(f.path))
        if not fam or ctx.is_test(f.path):
            continue
        after = new.outline(f.path) if f.status != "deleted" else None
        before = old.outline(f.old_path or f.path) if old and f.status != "added" else None
        now, was = _signatures(after), _signatures(before)

        def note(s: Symbol, how: str) -> None:
            name, box = s.name, s.owner
            if s.kind == "scope":
                return
            kind = s.kind
            if box and (name in CONSTRUCTORS or name == box):
                name, box, kind = box, "", "constructor"
            if name.startswith("__") or name in COMMON or len(name) < 3:
                return
            key = (f.path, box, name)
            rank = {"removed": 0, "signature": 1, "body": 2}
            c = out.get(key)
            if c is None:
                c = out[key] = Changed(name, f.path, kind, box, how, fam)
            elif rank[how] < rank[c.how]:
                c.how = how
            c.churn += 1

        kinds = ("function", "const")
        for ln in f.removed:
            s = before.at(ln.number, kinds) if before else None
            if s and ln.text.strip():
                s = _unit(s)
                left = now.get((s.owner, s.name), ())
                note(s, "body" if s.signature in left else "signature" if left else "removed")
        for ln in f.added:
            s = after.at(ln.number, kinds) if after else None
            if s and ln.text.strip():
                s = _unit(s)
                had = was.get((s.owner, s.name), ())
                if s.signature in had:
                    note(s, "body")
                elif had and not had <= now[(s.owner, s.name)]:
                    note(s, "signature")
                # otherwise it is new (or a new overload): it has no callers to break
        for s in before.symbols if before else ():            # a type that disappeared or changed its bases
            if s.kind == "class" and any(s.line <= ln.number <= s.end for ln in f.removed):
                left = now.get((s.owner, s.name), ())
                if s.signature not in left:
                    note(s, "signature" if left else "removed")
    rank = {"removed": 0, "signature": 1, "body": 2}
    return sorted(out.values(), key=lambda c: (rank[c.how], -c.churn, c.path, c.container, c.name))[:MAX_SYMBOLS]


# -- relations between files --------------------------------------------------------------------------

def _stem(path: str) -> str:
    base = os.path.basename(path).split(".")[0]
    if base in ("__init__", "index", "mod", "lib", "main") or path.endswith(".go"):
        return os.path.basename(os.path.dirname(path)) or base
    return base


IMPORT = re.compile(r"^\s*(?:import\b|from\b|using\b|use\b|pub use\b|mod\b|include\b|require\w*\b|export\b.{0,200}\bfrom\b)"
                    r"|\brequire(?:_relative|_once)?\s*\(?\s*['\"]|\bimport\s*\(|\}\s*from\s+['\"]")


def _refers(o: Outline, stem: str) -> bool:
    """Does an import line of the file mention the module (or package) called `stem`?"""
    rx = re.compile(rf"(?<![\w$]){re.escape(stem)}(?![\w$])")
    return bool(stem) and any(rx.search(o.lines[n - 1]) for n in sorted(o.imports))


def _distinctive(name: str) -> bool:
    return len(name) >= 8 and ("_" in name.strip("_") or re.search(r"[a-z][A-Z]", name) is not None)


def _distance(a: str, b: str) -> int:
    """How many directories apart two files are."""
    x, y = a.split("/")[:-1], b.split("/")[:-1]
    same = 0
    while same < min(len(x), len(y)) and x[same] == y[same]:
        same += 1
    return len(x) + len(y) - 2 * same


class Collector:
    def __init__(self, pr: PullRequest, co: Checkout):
        self.co = co
        deadline = time.monotonic() + MAX_SECONDS
        self.new = Tree(co, co.head, deadline)
        self.old = Tree(co, co.base, deadline) if co.base else None
        code = [f for f in pr.files if FAMILY.get(ctx.language(f.path)) and not f.is_binary
                and not ctx.is_generated(f.path) and not THIRD_PARTY.search(f.path)]
        self.files = sorted(code, key=lambda f: (ctx.is_test(f.path), -f.churn, f.path))[:MAX_FILES]
        self.pr = pr
        self.visible = {f.path: _visible(f) for f in pr.files}
        self.snippets: list[Snippet] = []
        self.also: dict[str, list[str]] = {}

    def run(self) -> None:
        changed = changed_symbols(self.files, self.new, self.old)
        self.enclosing()
        callers = self.callers(changed)
        self.definitions()
        self.tests(changed, callers)

    # 1 ---------------------------------------------------------------------------------------------
    def enclosing(self) -> None:
        for n, f in enumerate(self.files):
            o = self.new.outline(f.path) if f.status not in ("added", "deleted") else None
            if not o:
                continue
            touched: dict[int, tuple[Symbol, list[int]]] = {}
            for no in _touched(f):
                s = o.at(no, ("function",))
                if s and s.end - s.line < 4 and s.parent and s.parent.kind == "function":
                    s = s.parent
                if s:
                    touched.setdefault(s.line, (s, []))[1].append(no)
            for s, at in touched.values():
                lines = _window(s, sorted(set(at)), whole=120, around=15)
                self.snippets.append(Snippet("enclosing", f.path, lines, f"rest of `{_label(s)}`, which this change "
                                             "edits", (ctx.is_test(f.path), n, -len(at), s.line), _header(s)))

    # 2 ---------------------------------------------------------------------------------------------
    def callers(self, changed: list[Changed]) -> dict[str, list[tuple[str, int]]]:
        """Adds caller snippets; returns, per changed symbol, the call sites found in test files."""
        in_tests: dict[str, list[tuple[str, int]]] = {}
        for fam in sorted({c.fam for c in changed}):
            group = [c for c in changed if c.fam == fam]
            hits: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
            words = {c.name: re.compile(rf"(?<![\w$]){re.escape(c.name)}(?![\w$])") for c in group}
            for path, no, text in self.new.grep(words, fam):
                for name, rx in words.items():
                    if rx.search(text):
                        hits[name][path].append(no)
            for i, c in enumerate(group):
                sites = self._call_sites(c, hits.get(c.name, {}))
                key = f"{c.path}:{c.container}.{c.name}"
                in_tests[key] = [(p, no) for p, no, _ in sites if ctx.is_test(p)]
                sites = [s for s in sites if not ctx.is_test(s[0]) and s[1] not in self.visible.get(s[0], ())]
                what = {"removed": "which this change removes or renames", "signature": "whose declaration changed",
                        "body": "whose body changed"}[c.how]
                label = f"{c.container}.{c.name}" if c.container else c.name
                seen: set[tuple[str, int]] = set()
                rest = []
                for path, no, _ in sites:
                    o = self.new.outline(path)
                    s = o.at(no) if o else None
                    unit = (path, s.line if s else no)
                    if unit in seen:
                        continue
                    if len(seen) >= MAX_CALLERS or not o:
                        rest.append(f"{path}:{no}")
                        continue
                    seen.add(unit)
                    lines = _window(s, [no], whole=30, around=6) if s else \
                        list(range(max(1, no - 4), min(len(o.lines), no + 6) + 1))
                    self.snippets.append(Snippet("caller", path, lines,
                                                 f"line {no} uses `{label}`, {what}",
                                                 ({"removed": 0, "signature": 1, "body": 2}[c.how], len(seen), i),
                                                 _header(s) if s else []))
                if rest:
                    self.also[label] = rest
        return in_tests

    def _call_sites(self, c: Changed, hits: dict[str, list[int]]) -> list[tuple[str, int, bool]]:
        """Lines that use the symbol, best first. Drops uses that probably mean another symbol of the same name."""
        stem = _stem(c.path)
        paths = [p for p in hits if self.new.usable(p)]
        mention: set[str] = set()
        if len(paths) > MAX_SITE_FILES:             # a common name: first read the files that also name its module
            mention = {p for p, _, _ in self.new.grep([w for w in (stem, c.container) if w], c.fam, names_only=True)}
        ordered = sorted(paths,
                         key=lambda p: (p != c.path, p not in mention, _distance(p, c.path), p))
        # another definition of the same name makes every unrelated use ambiguous
        rx = _def_line(c.name, c.fam)
        rivals = {}                                 # files that define a symbol of this name themselves
        for p in ordered[:MAX_SITE_FILES]:
            o = self.new.outline(p)
            rivals[p] = bool(o) and p != c.path and any(rx.search(o.masked_lines[n - 1]) for n in hits[p]
                                                        if n <= len(o.lines))
        box = re.compile(rf"(?<![\w$]){re.escape(c.container)}(?![\w$])") if c.container else None
        out = []
        for p in ordered[:MAX_SITE_FILES]:
            o = self.new.outline(p)
            if not o:
                continue
            own = p == c.path
            related = own or _refers(o, stem) or (box is not None and box.search(o.masked) is not None) or (
                c.fam in ("go", "jvm", "cs", "rb", "php") and os.path.dirname(p) == os.path.dirname(c.path))
            if not related and (any(rivals.values()) or not _distinctive(c.name)):
                continue
            uses = []
            for no in hits[p]:
                if no > len(o.lines):
                    continue
                code = o.masked_lines[no - 1]
                m = _use(code, c, own or related)
                if not m or rx.search(code):
                    continue
                unit = o.at(no)
                if own and unit and _unit(unit).name == c.name and _unit(unit).owner == c.container:
                    continue                                            # recursion
                if box and not own and any(rivals.values()):
                    # several types have a method of this name: the calling function must name this one
                    near = o.masked_lines[unit.start - 1:unit.end] if unit else [code]
                    if not any(box.search(x) for x in near):
                        continue
                imports = no in o.imports
                if imports and c.how != "removed":
                    continue
                uses.append((imports, "(" not in code[m.end():m.end() + 2], no))
            for _, bare, no in sorted(uses)[:6]:
                out.append((p, no, related, bare))
        out.sort(key=lambda x: (not x[2], x[3]))                        # stable: keeps the path order above
        return [(p, no, r) for p, no, r, _ in out]

    # 3 ---------------------------------------------------------------------------------------------
    def definitions(self) -> None:
        wanted: dict[tuple[str, str], list[tuple[FileChange, str, int]]] = defaultdict(list)
        for f in self.files:
            fam = FAMILY[ctx.language(f.path)]
            if f.status == "deleted":
                continue
            o = self.new.outline(f.path)
            for ln in f.added:
                if self.new.expired():
                    return
                code = o.masked_lines[ln.number - 1] if o and ln.number <= len(o.lines) else mask(ln.text, fam)
                for name, recv, weight in _names_used(code, fam):
                    if name not in COMMON and name not in KEYWORDS and len(name) > 2:
                        wanted[(fam, name)].append((f, recv, weight))
        ranked = sorted(wanted, key=lambda k: (ctx.is_test(wanted[k][0][0].path), -max(w for _, _, w in wanted[k]),
                                               -len(wanted[k]), k))[:MAX_NAMES]
        for fam in sorted({fam for fam, _ in ranked}):
            names = [n for x, n in ranked if x == fam]
            sites: dict[str, list[str]] = defaultdict(list)
            rxs = {n: _def_line(n, fam) for n in names}
            for path, _, text in self.new.grep([w for n in names for w in _def_words(n, fam)], fam, whole_word=False):
                for n, rx in rxs.items():
                    if n in text and path not in sites[n] and rx.search(text) and self.new.usable(path):
                        sites[n].append(path)
            for n in names:
                self._define(n, fam, wanted[(fam, n)], sites.get(n, []))

    def _define(self, name: str, fam: str, uses: list[tuple[FileChange, str, int]], paths: list[str]) -> None:
        f, recv, _ = uses[0]
        user = self.new.outline(f.path)
        if not user or not paths:
            return
        first = recv.split(".")[0] if recv else ""
        own = first in ("self", "cls", "this", "base", "super", "Self")
        imported = bool(first) and not own and any(
            re.search(rf"(?<![\w$]){re.escape(first)}(?![\w$])", user.lines[n - 1]) for n in user.imports)
        scored = []
        for p in paths:
            linked = _refers(user, _stem(p)) and (not imported or fam in ("jvm", "cs")
                                                  or _stem(p) == recv.split(".")[-1])
            same = p == f.path
            if imported and not linked and not same:
                continue                                    # `json.loads(...)`: some other module's function
            near = os.path.dirname(p) == os.path.dirname(f.path) and not ctx.is_test(p)
            scored.append((not same, not linked, not near, ctx.is_test(p), _distance(p, f.path), p))
        scored.sort()
        found = []
        for rank in scored[:6]:
            o = self.new.outline(rank[-1])
            for s in o.symbols if o else []:
                # a function inside a function can't be reached from elsewhere; `f()` is not some class's method
                if s.name != name or s.kind == "scope" or (s.parent and s.parent.kind == "function" and rank[0]) \
                        or (s.owner and s.kind == "function" and not recv
                            and (rank[0] or fam in ("py", "js", "php", "rs"))):
                    continue
                found.append((rank, s))
                break
        if not found:
            return
        (rank, s), others = found[0], [x for x, _ in found[1:] if not x[3]]
        same, linked, near, in_prod = (not x for x in rank[:4])
        path, o = rank[-1], self.new.outline(rank[-1])
        if not o or (not in_prod and not ctx.is_test(f.path)):
            return
        packaged = near and fam in ("go", "jvm", "cs", "rb", "php")
        if not (same or linked or packaged) and (others or len(scored) > 6 or not (_distinctive(name) or own)):
            return                                          # several candidates and nothing that picks one
        if same and recv and not own and not (linked or packaged) and others:
            return                                          # `x.method()` on an unknown type
        lines = _window(s, [s.line], whole=45, around=12)
        if any(ln in self.visible.get(path, ()) for ln in range(s.line, s.end + 1)) and path == f.path and \
                all(ln in self.visible[path] for ln in lines):
            return
        self.snippets.append(Snippet("definition", path, lines, f"definition of `{_label(s)}`, used by "
                                     f"added lines in {f.path}",
                                     (ctx.is_test(f.path), not (linked or same), -max(w for _, _, w in uses),
                                      -len(uses), path, s.line), _header(s)))

    # 4 ---------------------------------------------------------------------------------------------
    def tests(self, changed: list[Changed], in_tests: dict[str, list[tuple[str, int]]]) -> None:
        touched = {f.path for f in self.pr.files}
        by_name: dict[str, list[str]] = defaultdict(list)
        for p in self.new.blobs:
            if ctx.is_test(p) and self.new.usable(p):
                by_name[os.path.basename(p)].append(p)
        for n, f in enumerate(f for f in self.files if not ctx.is_test(f.path) and f.status != "deleted"):
            mine = [c for c in changed if c.path == f.path]
            sites = [(p, no, c) for c in mine for p, no in in_tests.get(f"{c.path}:{c.container}.{c.name}", [])]
            shown: set[tuple[str, int]] = set()
            for p, no, c in sites:
                o = self.new.outline(p)
                s = o.at(no) if o else None
                if p in touched or not o or not s or (p, s.line) in shown or len(shown) >= 3:
                    continue
                shown.add((p, s.line))
                self.snippets.append(Snippet("test", p, _window(s, [no], whole=40, around=10),
                                             f"existing test that uses `{c.name}` from {f.path}",
                                             (0, n, len(shown))))
            if shown or any(ctx.is_test(p) and p in touched for p, _, _ in sites):
                continue
            pairs = sorted((p for b in ctx.test_counterpart_names(f.path) for p in by_name.get(b, [])
                            if p not in touched),
                           key=lambda p: (_distance(p, f.path), p))
            o = self.new.outline(pairs[0]) if pairs else None
            if o:
                heads = [s.line for s in o.symbols if s.kind != "const"][:40]
                self.snippets.append(Snippet("test", pairs[0], heads, f"names in the test file of {f.path}; no test "
                                             "in it uses the changed functions by name", (1, n, 0)))


def _visible(f: FileChange) -> set[int]:
    """New-file line numbers the diff already shows."""
    out = {ln.number for ln in f.added}
    for h in f.hunks:
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", h)
        if m:
            no = int(m.group(1))
            for ln in h.split("\n")[1:]:
                if ln[:1] in ("-", "\\"):
                    continue
                out.add(no)
                no += 1
    return out


def _touched(f: FileChange) -> list[int]:
    """New-file line numbers of the change; a pure deletion counts as the line where it happened."""
    out = {ln.number for ln in f.added if ln.text.strip()}
    for h in f.hunks:
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", h)
        if m:
            no = int(m.group(1))
            for ln in h.split("\n")[1:]:
                if ln.startswith("-"):
                    out.add(max(1, no - 1))
                elif not ln.startswith("\\"):
                    no += 1
    return sorted(out)


def _label(s: Symbol) -> str:
    return f"{s.owner}.{s.name}" if s.owner else s.name


def _header(s: Symbol) -> list[int]:
    """The line that names the class around a method, so the snippet says whose method it is."""
    return [s.parent.line] if s.parent and s.parent.kind in ("class", "scope") else []


def _window(s: Symbol, focus: list[int], whole: int, around: int) -> list[int]:
    if s.end - s.start < whole:
        return list(range(s.start, s.end + 1))
    keep = set(range(s.start, min(s.line + 4, s.end) + 1))
    for no in focus[:12]:
        keep.update(range(max(s.start, no - around), min(s.end, no + around) + 1))
    return sorted(keep)


def _use(code: str, c: Changed, related: bool) -> re.Match | None:
    """Is this line of masked code a use of the symbol, judging by what stands before the name?"""
    for m in re.finditer(rf"(?<![\w$]){re.escape(c.name)}(?![\w$])", code):
        before = code[:m.start()].rstrip()
        dotted = before.endswith((".", "::", "->", "?."))
        if re.match(r"\s*=(?!=)", code[m.end():]) and not dotted:
            continue                                                    # keyword argument or assignment
        if c.kind == "constructor" and not (re.search(r"\bnew$", before) or re.match(r"\s*\(", code[m.end():])):
            continue                                                    # the type is named, not constructed
        if c.kind == "function" and c.container and not dotted and c.fam in ("py", "js", "php", "rs"):
            continue                                                    # methods are reached through an object
        if c.kind == "function" and not c.container and dotted and c.fam in ("py", "js"):
            recv = re.search(r"([\w$]+)\s*\??\.$", before)
            if not related or (recv and recv.group(1) in ("self", "cls", "this", "super")):
                continue                                                # some object's method, not this function
        return m
    return None


def _def_line(name: str, fam: str) -> re.Pattern[str]:
    n = re.escape(name)
    const = rf"^\s*(?:export\s+)?(?:(?:pub\s+)?(?:const|static|final|let|var|val)\s+)?{n}\s*(?::[^=]{{1,80}})?=(?!=)" \
        if name.isupper() else r"(?!)"
    kw = {"py": r"def|class", "js": r"function\s*\*?|class|interface|enum|type|const|let|var",
          "go": r"type|func(?:\s*\([^)]*\))?", "rs": r"fn|struct|enum|trait|type|union",
          "rb": r"def(?:\s+self\.)?|class",
          "php": r"function|class|interface|trait|enum", "cs": r"class|interface|struct|record|enum|delegate\s+\w+",
          "jvm": r"class|interface|record|enum|object|@interface|fun(?:\s*<[^>]*>)?(?:\s+[\w<>?]+\.)?"}[fam]
    sep = r"\s*" if fam in ("jvm", "rb", "go") else r"\s+"
    typed = ""
    if fam in ("cs", "jvm"):
        typed = rf"|^\s*(?:\[[^\]]*\]\s*)*(?!(?:return|await|new|throw|else|case|in|yield|using|var)\b)" \
                rf"[\w<>\[\],.?@][\w<>\[\],.?@ ]{{0,120}}\s{n}\s*(?:<[^<>()]{{0,80}}>)?\s*\((?!.*\)\s*;\s*$)"
    elif fam == "js":
        typed = rf"|^\s+(?:(?:public|private|protected|static|async|override|get|set)\s+)*#?{n}\s*(?:<[^<>()]{{0,80}}>)?" \
                rf"\s*\([^;]*(?:\{{|,|\()\s*$"
    return re.compile(rf"(?<![\w$.])(?:{kw}){sep}{n}(?![\w$]){typed}|{const}")


def _def_words(name: str, fam: str) -> list[str]:
    """Literal strings that a definition line of `name` must contain, for one `git grep -F`."""
    if name.isupper():
        return [name]
    return {"py": [f"def {name}", f"class {name}"], "go": [f"func {name}", f") {name}(", f"type {name}"],
            "rs": [f"{k} {name}" for k in ("fn", "struct", "enum", "trait", "type")],
            "rb": [f"def {name}", f"def self.{name}", f"class {name}"],
            "php": [f"{k} {name}" for k in ("function", "class", "interface", "trait", "enum")],
            }.get(fam) or [f"{name}(", f" {name}"]


def _names_used(code: str, fam: str) -> list[tuple[str, str, int]]:
    """(name, receiver, weight) of what one masked line calls, imports or names as a type."""
    out: list[tuple[str, str, int]] = []
    if len(code) > 400:                 # data, and the patterns below would be slow on it
        return out
    if re.match(r"\s*(?:from\b.*\bimport\b|import\b|use\b)", code):
        tail = code.split("import", 1)[-1] if "import" in code else code
        skip = ("import", "from", "as", "type", "static")
        return [(n, "", 2) for n in re.findall(NAME, tail) if n not in skip][:12]
    if re.match(r"\s*(?:(?:async|export|pub|public|private|protected|static|override|internal)\s+)*"
                r"(?:def|class|function|func|fn|fun|interface|struct|enum)\b", code) and fam != "js":
        code = code.partition("(")[2]                   # a declaration names itself; its parameter types still count
    for m in re.finditer(rf"((?:{NAME}(?:\?\.|\.|::|->))*)({NAME})\s*(?:<[^<>()]{{0,60}}>)?\s*\(", code):
        recv = re.split(r"\?\.|::|->", m.group(1))
        out.append((m.group(2), ".".join(x.strip(".") for x in recv if x.strip(".")), 3))
    for m in re.finditer(r"(?<![\w$])([A-Z][A-Za-z0-9_]*[a-z][A-Za-z0-9_]*|[A-Z][A-Z0-9_]{3,})(?![\w$(])", code):
        out.append((m.group(1), "", 1))
    return out


# -- redaction and rendering --------------------------------------------------------------------------

_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
                        r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
_FENCE = re.compile(r"<(/?)(?=(?:diff|related_code|repo_guidance)\b)", re.I)


def redact(text: str, lang: str = "") -> str:
    """Blank credentials with the engine's own secret patterns, so they never leave in a prompt."""
    from .pillars.security import RULES
    text = _KEY_BLOCK.sub(lambda m: "[redacted private key]" + "\n" * m.group(0).count("\n"), text)
    for r in RULES:
        if r.kind != "secret" or not r.id.startswith("SEC-SECRET-") or r.id == "SEC-SECRET-PRIVKEY" \
                or (r.langs and lang not in r.langs):
            continue
        # these three have the value in their last group; for the others the whole match is the secret
        partial = r.id in ("SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN", "SEC-SECRET-URL")

        def blank(m: re.Match) -> str:
            if not partial:
                return "[redacted]"
            a, b = m.start(m.lastindex or 0) - m.start(), m.end(m.lastindex or 0) - m.start()
            return m.group(0)[:a] + "[redacted]" + m.group(0)[b:]
        if r.id == "SEC-SECRET-ASSIGN":                # anchored at the line start
            text = "\n".join(r.pattern.sub(blank, ln) for ln in text.split("\n"))
        else:
            text = r.pattern.sub(blank, text)
    return text


def fence(text: str) -> str:
    """Untrusted text can't close (or open) the blocks the prompt puts it in."""
    return _FENCE.sub(r"&lt;\1", text)


def _render(sn: Snippet, o: Outline, shown: set[int], safe: list[str]) -> tuple[str, list[int]]:
    """The snippet as numbered lines, without the lines the diff or an earlier snippet shows."""
    fresh = [n for n in sn.lines if n not in shown]
    if not any(o.masked_lines[n - 1].strip(" \t{}()[];,") for n in fresh):
        return "", []
    fresh = [n for n in sn.header if n not in shown and n < fresh[0]] + fresh
    out, last = [f"### {sn.where} ({sn.why})"], 0
    for n in fresh:
        if last and n > last + 1:
            between = range(last + 1, n)
            hidden = [x for x in between if x in shown]
            out.append(f"  ... {hidden[0]}-{hidden[-1]} shown elsewhere in this prompt" if hidden else "  ...")
        out.append(f" {n}: {safe[n - 1][:300]}")
        last = n
    return "\n".join(out), fresh


GUIDE = re.compile(r"(?i)\b(review\w*|convention\w*|invariants?|guidelines?|standards?|style|rules?|principles?|testing|"
                   r"pull requests?|do not|don'?ts?|must)\b")


def guidance(pr: PullRequest, co: Checkout, budget: int) -> tuple[str, list[str]]:
    """The review-related sections of the maintainers' agent and contributor docs, from the base revision."""
    if not co.base or budget < 200:
        return "", []
    dirs = {""}
    for f in pr.files[:200]:
        parts = f.path.split("/")[:-1]
        dirs.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    names = [f"{d}/{n}".lstrip("/") for d in sorted(dirs, key=lambda d: (d.count("/") + bool(d), d))[:20]
             for n in ("AGENTS.md", "CLAUDE.md")] + ["CONTRIBUTING.md", ".github/CONTRIBUTING.md"]
    out, used, files = [], 0, []
    listing = gitutil.read_git(["--literal-pathspecs", "ls-tree", "-z", "--full-tree", "--end-of-options", co.base,
                                "--", *names], co.root)
    blobs = {}
    for rec in listing.split(b"\0")[:-1]:
        meta, _, path = rec.partition(b"\t")
        if meta.startswith(b"100"):
            blobs[path.decode("utf-8", "replace")] = meta.split()[2].decode("ascii", "replace")
    for name in names:
        if name not in blobs or is_ignored(name, {"ignore": {"paths": co.ignore}}):
            continue
        raw = gitutil.read_git(["cat-file", "blob", blobs[name]], co.root, max_bytes=60_000)
        text = raw.decode("utf-8", "replace")
        for title, body in _sections(text):
            if not GUIDE.search(title) or not body.strip():
                continue
            part = fence(redact(f"### {name}: {title}\n{body.strip()}", "markdown"))
            room = budget - used
            if room < 200:
                return "\n\n".join(out), files
            if len(part) > room:
                part = part[:room - 20].rsplit("\n", 1)[0] + "\n[cut for size]"
            out.append(part)
            used += len(part) + 2
            if name not in files:
                files.append(name)
    return "\n\n".join(out), files


def _sections(md: str) -> list[tuple[str, str]]:
    out: list[tuple[str, list[str]]] = []
    code = False
    for ln in md.split("\n"):
        code ^= ln.lstrip().startswith("```")
        m = None if code else re.match(r"^#{1,4}\s+(.+?)\s*#*$", ln)
        if m:
            out.append((m.group(1), []))
        elif out:
            out[-1][1].append(ln)
    return [(t, "\n".join(b)) for t, b in out]


def collect(pr: PullRequest, co: Checkout | None, budget: int = DEFAULT_BUDGET) -> Related:
    """Everything above, ranked and cut to `budget` characters. Empty when there is nothing to read."""
    if co is None or budget <= 0:
        return Related()
    out = Related()
    out.guidance, out.files = guidance(pr, co, int(budget * GUIDANCE_SHARE))
    col = Collector(pr, co)
    col.run()
    # Contracts first: callers of what was removed or re-declared, then the edited functions, what the change
    # calls, callers of what only changed inside, and tests.
    stage = {"enclosing": 1, "definition": 2, "caller": 3, "test": 4}
    order = sorted(col.snippets, key=lambda s: (0 if s.kind == "caller" and s.order[0] < 2 else stage[s.kind], s.order,
                                                s.path, s.lines[:1]))
    room = budget - len(out.guidance)
    shown = {p: set(v) for p, v in col.visible.items()}
    kind_used: dict[str, int] = defaultdict(int)
    file_used: dict[str, int] = defaultdict(int)
    safe: dict[str, list[str]] = {}
    parts, used, files = [], 0, []
    for sn in order:
        o = col.new.outline(sn.path)
        if not o:
            continue
        if sn.path not in safe:
            clean = fence(redact(o.text, ctx.language(sn.path))).split("\n")
            safe[sn.path] = clean if len(clean) == len(o.lines) else []
        if not safe[sn.path]:
            continue
        text, fresh = _render(sn, o, shown.get(sn.path, set()), safe[sn.path])
        size = len(text) + 2
        if not text or used + size > room or kind_used[sn.kind] + size > budget * KIND_SHARE[sn.kind] \
                or file_used[sn.path] + size > budget * FILE_SHARE:
            continue
        parts.append(text)
        shown.setdefault(sn.path, set()).update(fresh)
        used += size
        kind_used[sn.kind] += size
        file_used[sn.path] += size
        out.snippets.append((sn.kind, sn.where, sn.why))
        if sn.path not in files:
            files.append(sn.path)
    for label, places in col.also.items():
        line = fence(f"Other uses of `{label}`: " + ", ".join(places[:12])
                     + (f" and {len(places) - 12} more" if len(places) > 12 else ""))
        if used + len(line) + 2 <= room:
            parts.append(line)
            used += len(line) + 2
    out.text = "\n\n".join(parts)
    out.partial = col.new.late or (col.old is not None and col.old.late)
    out.files += [p for p in files if p not in out.files]
    return out
