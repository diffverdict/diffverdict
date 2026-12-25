"""Migrations on tables that already hold rows: plain SQL, Alembic (Python) and Rails (Ruby).

A migration that works on the author's empty database can fail or lock on the real one. Whether a table is
large is not in the diff, so what fails on any row is high, what breaks the version still
running is medium and what only hurts a large table is low. A table
that the same pull request creates is empty, and is left alone.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import lru_cache

from .. import context as ctx
from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

SQL, PY, RB = frozenset({"sql"}), frozenset({"python"}), frozenset({"ruby"})
ALL = SQL | PY | RB

_NAME = r"((?:[\"`\[]?[\w$]+[\"`\]]?\.)?[\"`\[]?[\w$]+[\"`\]]?)"
_CREATE_TABLE = re.compile(r"(?i)\bcreate\s+(?:temp(?:orary)?\s+|unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?" + _NAME
                           + r"|\bcreate_table\s*\(?\s*[:\"'](\w+)|\bCreateTable\s*\(\s*(?:name:\s*)?\"(\w+)")
_ALTER = re.compile(r"(?i)^\s*alter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?" + _NAME)
_INDEX = re.compile(r"(?i)^\s*create\s+(?:unique\s+)?index\s+(?!concurrently)[^;]*?\bon\s+(?:only\s+)?" + _NAME)
# syntax that only PostgreSQL has; the lock and scan advice below is specific to it
_POSTGRES = re.compile(r"(?i)::\s*[a-z]|\b(timestamptz|jsonb|bigserial|serial|plpgsql|gen_random_uuid|uuid_generate_v4|"
                       r"concurrently|tsvector|row\s+level\s+security)\b|\busing\s+\"?(btree|gin|gist|brin)\b|\"public\"\.|"
                       r"\bpublic\.\w|\btimestamp\(3\)|\bcreate\s+(policy|extension)\b|statement-breakpoint")
_OTHER_DB = re.compile(r"(?i)`|\bengine\s*=|\bauto_?increment\b|\bidentity\s*\(|\[\w+\]\.\[|^\s*go\s*$|\bpragma\b",
                       re.M)
_DOWN_FILE = re.compile(r"(?i)([._/-]down\b|rollback|revert)")
_DOWN_MARK = re.compile(r"(?i)^\s*--\s*(?:\+goose\s+down|\+migrate\s+down|migrate:down|(?:down|rollback)\s*(?:migration)?\s*:?\s*$)")
_SQL_TOKEN = re.compile(r"'(?:[^']|'')*'|--.*|/\*.*?\*/|/\*.*")


def _plain(name: str) -> str:
    return re.sub(r"[\"`\[\]]", "", name).split(".")[-1].lower()


@dataclass
class Statement:
    lines: list[CodeLine]

    @property
    def text(self) -> str:
        return " ".join(l.text.strip() for l in self.lines)

    @property
    def new(self) -> bool:
        return all(l.kind == "+" and not l.moved for l in self.lines)


def created_tables(view: FileView) -> set[str]:
    """Tables this pull request creates, in any of its migrations."""
    got = view.pr.__dict__.get("_created_tables")
    if got is None:
        got = set()
        for f in view.pr.files:
            if ctx.is_migration(f.path) or f.path.endswith(".sql"):
                for m in _CREATE_TABLE.finditer("\n".join(l.text for l in f.added)):
                    got.add(_plain(next(g for g in m.groups() if g)))
        view.pr.__dict__["_created_tables"] = got
    return got


def _applies(view: FileView) -> bool:
    return ctx.is_migration(view.file.path) and not _DOWN_FILE.search(view.file.path)


def _uncommented(h: list[CodeLine]) -> list[CodeLine]:
    """The lines without SQL comments: `-- AlterTable` above a statement is not a part of it."""
    out, inside = [], False
    for l in h:
        t = l.text
        if inside:
            inside = "*/" not in t
            t = "" if inside else t.split("*/", 1)[1]
        def keep(m: re.Match) -> str:
            nonlocal inside
            if m.group().startswith("'"):
                return m.group()
            inside = inside or m.group().startswith("/*") and not m.group().endswith("*/")
            return " "
        out.append(replace(l, text=_SQL_TOKEN.sub(keep, t)))
    return out


def statements(view: FileView) -> Iterator[Statement]:
    """SQL statements of the forward migration, split at `;` or at the marker Drizzle writes between them."""
    for h in view.new_hunks:
        cur: list[CodeLine] = []
        quoted = False                      # inside a $$ function body $$, where `;` ends nothing for us
        for l in _uncommented(h):
            if _DOWN_MARK.match(l.raw):
                break
            if l.text.count("$$") % 2:
                quoted = not quoted
            if l.text.strip():
                cur.append(l)
            if not quoted and (l.bare.rstrip().endswith(";") or "statement-breakpoint" in l.raw):
                if cur:
                    yield Statement(cur)
                cur = []
        if cur:
            yield Statement(cur)


def _clauses(text: str) -> list[str]:
    """`ADD COLUMN a int, ADD COLUMN b text` as its parts: commas inside brackets or strings don't split."""
    out, depth, start = [], 0, 0
    blank = re.sub(r"'[^']*'", lambda m: "'" + " " * (len(m.group()) - 2) + "'", text)
    for i, ch in enumerate(blank):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(text[start:i])
            start = i + 1
    return [*out, text[start:]]


@lru_cache(maxsize=256)
def _is_postgres(text: str) -> bool:
    return bool(_POSTGRES.search(text)) and not _OTHER_DB.search(text)


def _postgres(view: FileView) -> bool:
    return _is_postgres("\n".join(l.text for l in view.file.added))


def _alters(view: FileView) -> Iterator[tuple[Statement, str, str]]:
    """(statement, table, one clause) for every new ALTER TABLE on a table that already exists."""
    if not _applies(view) or view.lang != "sql":
        return
    made = created_tables(view)
    for s in statements(view):
        m = _ALTER.match(s.text)
        if m and s.new and _plain(m.group(1)) not in made:
            for c in _clauses(s.text[m.end():]):
                yield s, _plain(m.group(1)), c


ADD_COLUMN = re.compile(r"(?i)^\s*add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?(?!constraint|primary|foreign|unique|"
                        r"index|key|check|fulltext|spatial|partition)[\"`\[]?(\w+)[\"`\]]?\s+\w")
FILLS = re.compile(r"(?i)\bdefault\b|\bgenerated\b|\bserial\b|\bbigserial\b|\bidentity\b|\bauto_?increment\b|\btimestamp\b"
                   r"\s*$|\browversion\b|\bas\s*\(")
ALEMBIC_CALL = re.compile(r"\bop\.(\w+)\s*\(")


def _calls(view: FileView, pattern: re.Pattern) -> Iterator[tuple[CodeLine, str, str]]:
    """(line, name, arguments) of new calls in the forward part of an Alembic or Rails migration."""
    for h in view.new_hunks:
        down = False
        for i, l in enumerate(h):
            d = re.match(r"\s*def\s+(?:self\.)?(\w+)", l.text)
            if d:
                down = d.group(1) in {"downgrade", "down"}
            m = pattern.search(l.bare)
            if down or not m or l.kind != "+" or l.moved:
                continue
            text, depth = "", 0
            for x in h[i:i + 15]:
                part = x.text[m.start():] if x is l else x.text
                bare = x.bare[m.start():] if x is l else x.bare
                text += " " + part.strip()
                depth += bare.count("(") - bare.count(")")
                if depth <= 0 and not bare.rstrip().endswith(","):
                    break
            yield l, m.group(1), text


def _literals(args: str) -> list[str]:
    """The leading arguments that are plain names, "" for one that is a variable or a call: what a variable
    holds is not in the call, so nothing is said about it."""
    inside = args[args.index("(") + 1:] if "(" in args else args.split(None, 1)[-1]
    parts = [re.fullmatch(r"(?:\w+\s*=\s*)?[:\"']?(\w+)[\"']?\)?", p.strip()) for p in _clauses(inside)]
    quoted = [bool(re.match(r"(?:\w+\s*=\s*)?[:\"']", p.strip())) for p in _clauses(inside)]
    return [m.group(1) if m and q else "" for m, q in zip(parts, quoted)]


def _temporary(view: FileView, old: str, new: str = "") -> bool:
    """A name this migration introduced itself, or a scratch name: no running version asks for it."""
    if re.search(r"(?i)(^|_)(new|old|tmp|temp|backup|bak|uuid)(_|$)", f"{old} {new}".replace(" ", "_")):
        return True
    added = re.compile(rf"(?i)\badd(?:_column\b.*|\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?)[\"'`:]?{re.escape(old)}\b"
                       rf"|Column\(\s*[\"']{re.escape(old)}[\"']")
    return any(added.search(l.text) for h in view.new_hunks for l in h if l.kind == "+")


def required_column(view: FileView) -> Iterator[Hit]:
    """ADD COLUMN ... NOT NULL without a default: every existing row would break the rule, so the database refuses.
    MySQL fills in an empty value instead of refusing, so its syntax is skipped."""
    if not _applies(view):
        return
    made = created_tables(view)
    if view.lang == "sql":
        if _OTHER_DB.search("\n".join(l.text for l in view.file.added if "`" in l.text)):
            return
        for s, table, c in _alters(view):
            m = ADD_COLUMN.match(c)
            if m and re.search(r"(?i)(?<!\bis )\bnot\s+null\b", re.sub(r"\s+", " ", c)) and not FILLS.search(c) and not _emptied(view, table):
                at = next((l for l in s.lines if re.search(rf"\b{re.escape(m.group(1))}\b", l.text)), s.lines[0])
                yield _required(at, table, m.group(1))
    elif view.lang == "python":
        for l, name, args in _calls(view, ALEMBIC_CALL):
            table = (_literals(args) or [""])[0].lower()
            col = re.search(r"Column\(\s*[\"'](\w+)", args)
            if (name == "add_column" and col and table and table not in made and not _emptied(view, table) and re.search(r"nullable\s*=\s*False", args)
                    and not re.search(r"server_default|Identity\(|Computed\(", args)):
                yield _required(l, table, col.group(1))
    else:
        for l, name, args in _calls(view, re.compile(r"\b(add_column|add_reference|add_belongs_to)\b")):
            names = _literals(args)
            if (len(names) > 1 and all(names[:2]) and names[0].lower() not in made and re.search(r"null(?::|\"?\s*=>)\s*false", args)
                    and not re.search(r"\bdefault\b", args)):
                yield _required(l, names[0], names[1])


def _emptied(view: FileView, table: str) -> bool:
    gone = re.compile(rf"(?i)\b(?:truncate\s+(?:table\s+)?|delete\s+from\s+)[\w.\"]*\b{re.escape(table)}\b")
    return any(gone.search(l.text) for h in view.new_hunks for l in h)


def _required(line: CodeLine, table: str, column: str) -> Hit:
    return Hit(line, f"Adds the required column `{column}` to `{table}` without a default: the migration fails as soon "
                     "as the table has one row.")


def renamed(view: FileView) -> Iterator[Hit]:
    if not _applies(view):
        return
    made = created_tables(view)
    if view.lang == "sql":
        for s, table, c in _alters(view):
            m = re.match(r"(?i)^\s*rename\s+(?:column\s+)?(?!to\b|constraint\b|index\b|key\b)" + _NAME + r"\s+to\s+"
                         + _NAME, c)
            t = re.match(r"(?i)^\s*rename\s+to\s+" + _NAME, c)
            if m and not _temporary(view, _plain(m.group(1)), _plain(m.group(2))):
                yield _renamed(s.lines[0], f"{table}.{_plain(m.group(1))}")
            elif t and not _temporary(view, table, _plain(t.group(1))):
                yield _renamed(s.lines[0], table)
        return
    calls = ALEMBIC_CALL if view.lang == "python" else re.compile(r"\b(rename_column|rename_table)\b")
    for l, name, args in _calls(view, calls):
        column = name == "rename_column" or name == "alter_column" and "new_column_name" in args
        names = _literals(args)[:2] if column else _literals(args)[:1]
        if (column or name == "rename_table") and names and all(names) and names[0].lower() not in made \
                and not _temporary(view, names[-1]):
            yield _renamed(l, ".".join(names))


def _renamed(line: CodeLine, what: str) -> Hit:
    return Hit(line, f"Renames `{what}`: between this migration and the last restarted server, the running version "
                     "still asks for the old name and fails.")


def locks_writes(view: FileView) -> Iterator[Hit]:
    """PostgreSQL blocks every write to the table while it builds an index or checks a new constraint."""
    if not _applies(view) or any(re.search(r"(?i)(#|--).*\block", l.raw) for h in view.new_hunks for l in h):
        return                              # the author writes about the lock: it was thought through
    made = created_tables(view)
    if view.lang == "python":
        for l, name, args in _calls(view, ALEMBIC_CALL):
            names = _literals(args)
            pg = any(re.search(r"dialects\.postgresql|postgresql_", x.text) for h in view.new_hunks for x in h)
            if name == "create_index" and pg and len(names) > 1 and names[1] and names[1].lower() not in made \
                    and "postgresql_concurrently" not in args:
                yield _index(l, names[1])
        return
    if view.lang != "sql" or not _postgres(view):
        return
    for s in statements(view):
        m = _INDEX.match(s.text)
        if m and s.new and _plain(m.group(1)) not in made:
            yield _index(s.lines[0], _plain(m.group(1)))
    # after VALIDATE CONSTRAINT on a check, SET NOT NULL skips its own scan
    validated = any(re.search(r"(?i)\bvalidate\s+constraint\b", l.text) for h in view.new_hunks for l in h)
    for s, table, c in _alters(view):
        if (re.match(r"(?i)^\s*add\s+constraint\s+\S+\s+(foreign\s+key|check)\b", c)
                and not re.search(r"(?i)\bnot\s+valid\b", s.text)):
            yield Hit(s.lines[0], f"Checks every row of `{table}` for the new constraint and blocks writes meanwhile; "
                                  "one row that breaks it stops the migration.")
        elif not validated and re.match(r"(?i)^\s*alter\s+(?:column\s+)?" + _NAME + r"\s+set\s+not\s+null", c):
            yield Hit(s.lines[0], f"`SET NOT NULL` reads all of `{table}` and blocks it meanwhile; one row with a NULL "
                                  "stops the migration.")


def _index(line: CodeLine, table: str) -> Hit:
    return Hit(line, f"Blocks every write to `{table}` until the index is built.")


RULES = [
    LangRule("RISK-DB-REQUIRED-COLUMN", "risk", ALL, Severity.HIGH,
             "Required column added without a default: the migration fails on a table with rows.",
             "Give it a default, or add it as nullable, fill the existing rows, then make it NOT NULL.",
             check=required_column, where="any", limit=3),
    LangRule("RISK-DB-RENAME", "risk", ALL, Severity.MEDIUM,
             "Column or table renamed: the version still running fails on the old name.",
             "Add the new name, write to both, move the readers, and drop the old name in a later release. If the app "
             "is stopped during the deploy, say so in the PR.", check=renamed, where="any", limit=3),
    LangRule("RISK-DB-LOCK", "risk", SQL | PY, Severity.LOW,
             "Blocks writes to an existing table while it runs.",
             "Harmless on a small table. On a large one use CREATE INDEX CONCURRENTLY (outside a transaction), or add "
             "the constraint as NOT VALID and VALIDATE it afterwards.",
             check=locks_writes, where="any", confidence="low", limit=3),
]
