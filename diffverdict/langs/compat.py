"""Changes that look additive and still break what is already out there: stored rows, installed packages, clients that
rely on a field, configuration that nobody edits, requests that run at the same time."""
from __future__ import annotations

import os
import re
from collections.abc import Iterator

from .. import context as ctx
from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule
from .api import JS, WIRE_PATH, WIRE_TYPE, _sides, declared

# -- a value inserted in a numbered list -------------------------------------------------------------------
GO_IOTA = re.compile(r"^\t(\w+)(?:\s+(\w+))?\s*=\s*iota\b(?!\s*[<*])(.*)$")
GO_NEXT = re.compile(r"^\t([A-Za-z]\w*)\s*$")
ENUM_HEAD = re.compile(r"\benum\s+(\w+)")            # TypeScript; C# has its own RISK-CS-ENUM-SHIFT
ENUM_NAME = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?([A-Za-z]\w*)\s*(,)?\s*$")
# the last entry is often a count or a limit that is meant to move
COUNTER = re.compile(r"(?i)^_|(^|_)(num|count|max|last|end|len|total|sentinel|limit)|"
                     r"(count|max|last|end|sentinel|total)$")
STORES = re.compile(r"(?i)\b(sql|gorm|bson|db|database|entity|dbcontext|dbset|jsonb?|serde|"
                    r"marshal|serializ\w*|protobuf|redis|"
                    r"exec(?:ute)?(?:context)?|queryrow|insert\s+into|update\s+\w+\s+set|migrationbuilder)\b|`json:")


def _numbered_names(lines: list[CodeLine], lang: str) -> Iterator[tuple[str, list[CodeLine]]]:
    """(type, entries in order) for every list whose numbers follow from the position."""
    inside, name, out = False, "", []
    for l in lines:
        t = l.text
        if not t.strip():
            continue
        if lang == "go":
            if m := GO_IOTA.match(t):
                if inside and out:
                    yield name, out
                inside, name, out = True, m.group(2) or "", [l]
            elif inside and GO_NEXT.match(t):
                out.append(l)
            elif inside:
                yield name, out
                inside, out = False, []
        elif m := ENUM_HEAD.search(t):
            inside, name, out = True, m.group(1), []
        elif inside and (ENUM_NAME.match(t) or t.strip() == "{" or t.strip().startswith("[")):
            if ENUM_NAME.match(t):
                out.append(l)
        elif inside:                    # `Paid = 3` or `}`
            yield name, (out if t.strip().startswith("}") else [])
            inside, out = False, []
    if inside:
        yield name, out


def enum_shift(view: FileView) -> Iterator[Hit]:
    """A new entry above existing ones gives each of those the next number."""
    for before, after in _sides(view):
        old = {l.text.split()[0].rstrip(",") for _, xs in _numbered_names(before, view.lang) for l in xs}
        for name, xs in _numbered_names(after, view.lang):
            new = [i for i, l in enumerate(xs) if l.kind == "+" and l.text.split()[0].rstrip(",") not in old]
            if not new:
                continue
            word = lambda l: l.text.split()[0].rstrip(",")      # noqa: E731
            later = [word(l) for l in xs[new[0] + 1:] if l.kind == " " and not COUNTER.search(word(l))]
            if not later or not name or any(l.kind == "-" and _is_entry(l) for l in before):
                continue
            at = xs[new[0]]
            names = ", ".join(f"`{x}`" for x in later[:3]) + (f" and {len(later) - 3} more" if len(later) > 3 else "")
            stored = _is_stored(view, name, [word(l) for l in xs])
            yield Hit(at, f"`{word(at)}` is inserted above {names}, so their numbers move up. " + (
                          f"Values of `{name}` that are already stored now mean something else." if stored else
                          f"If values of `{name}` are stored or sent as numbers, the old ones now mean something else."),
                      Severity.HIGH if stored else Severity.MEDIUM)


def _is_entry(l: CodeLine) -> bool:
    return bool(GO_NEXT.match(l.text) or GO_IOTA.match(l.text) or ENUM_NAME.match(l.text))


def _is_stored(view: FileView, name: str, entries: list[str]) -> bool:
    """The pull request itself shows the type or a value next to a database or a serializer."""
    use = re.compile(rf"\b({'|'.join(map(re.escape, [name, *entries]))})\b")
    for f in view.pr.files:
        if ctx.is_test(f.path) or not ctx.is_code(f.path):
            continue
        for raw in f.hunks:
            lines = raw.split("\n")
            for i, l in enumerate(lines):
                if use.search(l) and STORES.search("\n".join(lines[max(0, i - 3):i + 1])):
                    return True
    return False


# -- a field that is no longer always sent -----------------------------------------------------------------
GO_FIELD = re.compile(r"""^\t+([A-Z]\w*)\s+(\S+)\s+`[^`]*\bjson:"([^",]+)((?:,\w+)*)""")


SENDS = re.compile(r"json\.NewEncoder\(|json\.Marshal\(|\.JSON\(")


def sometimes_missing(view: FileView) -> Iterator[Hit]:
    """`omitempty` on a number or a flag: 0 and false disappear from the response."""
    folder, name = os.path.split(view.file.path)
    if not (WIRE_PATH.search(folder) or WIRE_TYPE.search(os.path.splitext(name)[0])):
        return
    for before, after in _sides(view):
        had = {(m.group(1), m.group(3)): m.group(4) for l in before if (m := GO_FIELD.match(l.text))}
        owner, found = "", []
        for l in after:
            if m := re.match(r"^type\s+(\w+)", l.text):
                owner = m.group(1)
            m = GO_FIELD.match(l.text)
            if not m or l.kind != "+" or not re.match(r"(u?int\d*|float\d+|bool|string)$", m.group(2)) or \
                    re.search(r"(Request|Req|Input|Params|Options|Query|Filter|Config)$", owner):
                continue
            if "omitempty" in m.group(4) and "omitempty" not in had.get((m.group(1), m.group(3)), "omitempty"):
                found.append((l, m.group(3)))
        if found and owner[:1].isupper():
            names = ", ".join(f"`{n}`" for _, n in found[:3])
            plain = any(re.search(r"\s(u?int\d*|float\d+|bool)\s", l.text) for l, _ in found)
            # a type in an `api` package may as well describe what another server sends
            ours = WIRE_TYPE.search(owner) or any(SENDS.search(h) for f in view.pr.files if not ctx.is_test(f.path)
                                                  for h in f.hunks)
            yield Hit(found[0][0], f"The JSON of {owner} leaves out {names} when the value is zero, false or empty. "
                                   "Clients that read it get nothing.",
                      Severity.INFO if declared(view.pr) else Severity.HIGH if plain and ours else Severity.MEDIUM)


# -- package.json ------------------------------------------------------------------------------------------
KEY = re.compile(r'^(\s+)"([^"]+)"\s*:\s*(.*)$')
BUILD_ONLY = re.compile(r"^(@types/|eslint|prettier|typescript$|ts-node|tsx$|tsup|vite|vitest|jest|mocha|chai|webpack|"
                        r"rollup|esbuild|babel|@babel/|husky|lint-staged|nodemon|concurrently|rimraf|sass|postcss|"
                        r"autoprefixer|tailwind|@tailwindcss/|@storybook/|storybook|@testing-library/|playwright|"
                        r"@playwright/|cypress|turbo|nx$|@nx/|@changesets/|semantic-release|lerna|@vitejs/|@eslint/|"
                        r"@typescript-eslint/|@swc/|@rollup/|terser|prisma$|drizzle-kit|dotenv-cli|cross-env|npm-run-all|"
                        r"sinon|nyc|c8$|ts-jest|supertest|patch-package|flow-bin$|pegjs$)|"
                        r"(plugin|loader|preset|-cli|-config|-types)\b")


def _manifest(view: FileView) -> list[tuple[str, str, CodeLine]] | None:
    """(top-level key, line key, line) for each line of a changed package.json."""
    if os.path.basename(view.file.path) != "package.json" or view.file.status == "added":
        return None
    out = []
    for h in view.hunks:
        keys = [m for l in h if (m := KEY.match(l.raw))]
        indent = min((len(m.group(1)) for m in keys), default=2)
        if keys and indent > 2 and not any(m.group(3).startswith("{") for m in keys if len(m.group(1)) == indent):
            indent = 2                  # the hunk shows only the inside of a block
        top = ""
        for l in h:
            m = KEY.match(l.raw)
            if m and len(m.group(1)) == indent:
                top = m.group(2)
            out.append((top, m.group(2) if m else "", l))
    return out


def closed_package(view: FileView) -> Iterator[Hit]:
    """A first `exports` map: every path that is not in it stops resolving."""
    rows = _manifest(view)
    if not rows or any(re.search(r'"private"\s*:\s*true', l.raw) for _, _, l in rows):
        return
    block = [(key, l) for top, key, l in rows if top == "exports"]
    if not block or any(l.kind != "+" for _, l in block if l.raw.strip() not in ("},", "}", "")):
        return
    if any("*" in l.raw for _, l in block) or not any(l.kind != "+" for _, _, l in rows):
        return
    # a monorepo does it in every package: once is enough
    earlier = [f for f in view.pr.files[:view.pr.files.index(view.file)] if os.path.basename(f.path) == "package.json"]
    if _major(rows) or any('"exports"' in l.text for f in earlier for l in f.added):
        return
    yield Hit(block[0][1], "A first `exports` map hides every file that is not listed: "
                           "`import \"package/dist/file\"` stops working for projects that use it.", Severity.INFO if declared(view.pr) else None)


def _major(rows: list[tuple[str, str, CodeLine]]) -> bool:
    v = {l.kind: m.group(1) for top, key, l in rows if key == "version" and (m := re.search(r':\s*"(\d+)\.', l.raw))}
    return "+" in v and v.get("-", v["+"]) != v["+"]


def runtime_to_dev(view: FileView) -> Iterator[Hit]:
    """Moved from `dependencies` to `devDependencies`: an installed package or a production image no longer has it."""
    rows = _manifest(view)
    if not rows:
        return
    gone = {key for top, key, l in rows if top == "dependencies" and l.kind == "-" and key}
    runtime = ("dependencies", "peerDependencies", "optionalDependencies")
    kept = {key for top, key, l in rows if top in runtime and l.kind != "-"}
    for top, key, l in rows:
        if top == "devDependencies" and l.kind == "+" and key in gone - kept and not BUILD_ONLY.search(key):
            used = re.compile(rf"""^(?!\s*import\s+type\b).*(?:from|require\(|import\(|import)\s*"""
                              rf"""["']{re.escape(key)}(?:/[^"']*)?["']""")
            seen = any(used.search(t[1:]) for f in view.pr.files if not ctx.is_test(f.path) and ctx.is_code(f.path)
                       for h in f.hunks for t in h.split("\n") if t[:1] in (" ", "+"))
            yield Hit(l, f"`{key}` moves to devDependencies: an install without them (`npm install <package>`, "
                         "`npm ci --omit=dev`) fails as soon as the code loads it. CI does not notice, because it "
                         "installs both.",
                      Severity.HIGH if seen or any(t == "bin" for t, _, _ in rows) else Severity.MEDIUM)


# -- configuration keys ------------------------------------------------------------------------------------
PROPERTIES = re.compile(r"@ConfigurationProperties\b(?:\(\s*(?:(?:prefix|value)\s*=\s*)?\"([^\"]*)\")?")
SETTER_FIELD = re.compile(r"^\s*private\s+(?!static\b|final\s+static\b)[\w.<>, \[\]]+?\s+(\w+)\s*(?:=[^=].*)?;")


def config_key_gone(view: FileView) -> Iterator[Hit]:
    """A renamed field of a `@ConfigurationProperties` class: Spring ignores the old key without a word."""
    prefix = next((m for h in view.hunks for l in h if (m := PROPERTIES.search(l.raw))), None)
    if not prefix:
        return
    old: dict[str, None] = {}
    new: set[str] = set()
    for before, after in _sides(view):
        old |= {m.group(1): None for l in before if (m := SETTER_FIELD.match(l.text))}
        new |= {m.group(1) for l in after if (m := SETTER_FIELD.match(l.text))}
        text = "\n".join(l.text for l in after)
        new |= {m[:1].lower() + m[1:] for m in re.findall(r"\bvoid\s+set([A-Z]\w*)\(", text)}      # an alias
    gone = [n for n in old if n not in new]
    if gone:
        start = prefix.group(1) + "." if prefix.group(1) else ""
        keys = ", ".join(f"`{start}{re.sub(r'(?<!^)(?=[A-Z])', '-', n).lower()}`" for n in gone[:3])
        settings = any(re.search(r"(^|/)application[\w-]*\.(ya?ml|properties)$", f.path) for f in view.pr.files)
        yield Hit(None, f"The setting {keys} is gone. Spring ignores a key it doesn't know, so an installation that still "
                        "sets it silently gets the default.",
                  Severity.INFO if declared(view.pr) else Severity.MEDIUM if settings else Severity.HIGH)


# -- state shared between requests -------------------------------------------------------------------------
MODULE_LET = re.compile(r"^(?:export\s+)?(?:let|var)\s+(\w+)\b")
HANDLER = re.compile(r"\(\s*(req|request|ctx|context|c)\b[^)]*?(?:,\s*(?:res|response|reply|next)\b[^)]*)\)")


def request_in_module(view: FileView) -> Iterator[Hit]:
    """`let current;` at the top of the file, set from the request: the next request overwrites it."""
    lines = [l for h in view.new_hunks for l in h]
    tops = {m.group(1) for l in lines if (m := MODULE_LET.match(l.text))}
    if not tops:
        return
    req, from_req, other = "", set(), set()
    for l in lines:
        if m := HANDLER.search(l.text):
            req, from_req, other = m.group(1), {m.group(1)}, set()
            continue
        if l.text[:1].strip() and not l.text.startswith((")", "]")):      # back at the top level
            req = ""
        if not req:
            continue
        uses = re.compile(rf"(?<![\w.$])({'|'.join(map(re.escape, from_req))})\b(?!\s*:)")
        if m := re.match(r"\s*(?:const|let|var)\s+(\{[^}]*\}|\w+)[^=]*=(?!=)(.*)", l.text):
            (from_req if uses.search(m.group(2)) else other).update(re.findall(r"\w+", m.group(1)))
            continue
        m = re.match(r"\s*(\w+)\s*=(?!=)\s*(.*)", l.text)
        if not m or m.group(1) not in tops or l.kind != "+":
            continue
        # a plain local whose declaration the diff doesn't show, passed on to the request as well
        local = re.match(r"([a-z]\w*);?\s*$", m.group(2))
        hidden = local and local.group(1) not in other | tops | {"true", "false", "null", "undefined"} and \
            any(re.search(rf"\b{req}\.\w+\s*=\s*{local.group(1)}\b", x.text) for x in lines)
        if uses.search(m.group(2)) or hidden:
            yield Hit(l, f"`{m.group(1)}` belongs to the whole process, and here it is set from one request. The next "
                         "request overwrites it while this one is still waiting for something.")
            return


GO_HTTP = re.compile(r"\bhttp\.ResponseWriter\b.*\*http\.Request\b|\*gin\.Context\b|\becho\.Context\b|\*fiber\.Ctx\b")
GO_MAP_FIELD = re.compile(r"^\t(\w+)\s+map\[")
GO_RECV = re.compile(r"^func\s+\(\s*(\w+)\s+\*?(\w+)(?:\[[^\]]*\])?\s*\)")


START_UP = re.compile(r"^func\s+\([^)]*\)\s*(?i:new|init|register|setup|load|add(route|handler))")


def map_race(view: FileView) -> Iterator[Hit]:
    """A map in an HTTP handler's struct, written while serving: Go stops the process on a concurrent write."""
    lines = [l for h in view.new_hunks for l in h]
    if not any(GO_HTTP.search(l.text) for l in lines) or \
            any(re.search(r"\bsync\.|\batomic\.|singleflight|\b(?:R?Lock|Do)\(\)", l.text) for l in lines):
        return
    owner, maps = "", set()
    for l in lines:
        if m := re.match(r"^type\s+(\w+)\s+struct\s*\{", l.text):
            owner = m.group(1)
        elif l.text.startswith("}"):
            owner = ""
        elif owner and (m := GO_MAP_FIELD.match(l.text)):
            maps.add((owner, m.group(1)))
    serves = {m.group(2) for l in lines if (m := GO_RECV.match(l.text)) and GO_HTTP.search(l.text)}
    called, inside = set(), False       # methods that a handler calls on its own receiver
    for l in lines:
        if l.text.startswith("func"):
            inside = bool(GO_HTTP.search(l.text))
        elif inside:
            called |= set(re.findall(r"\b\w+\.(\w+)\(", l.text))
    recv: re.Match | None = None
    for l in lines:
        if l.text.startswith("func"):
            # only a method that runs per request: a map filled once at start-up is fine
            m = GO_RECV.match(l.text)
            name = re.match(r"\s*(\w+)", l.text[m.end():]) if m else None
            per_request = name and (GO_HTTP.search(l.text) or "context.Context" in l.text or name.group(1) in called)
            recv = m if per_request and not START_UP.match(l.text) else None
        if not recv or recv.group(2) not in serves:
            continue
        for own, name in maps:
            at = rf"{recv.group(1)}\.{name}"
            if own == recv.group(2) and l.kind == "+" and \
                    re.match(rf"\s*(?:{at}\[[^=]*\]\s*(?:=(?!=)|\+\+|[+-]=)|delete\({at},)", l.text):
                yield Hit(l, f"`{own}.{name}` is a map that requests write at the same time, and nothing locks it: Go "
                             "stops the whole process with \"concurrent map writes\".")
                return


RULES = [
    LangRule("RISK-ENUM-SHIFT", "risk", frozenset({"go", "typescript"}), Severity.MEDIUM,
             "A value is inserted in the middle of a numbered list.",
             "Add the new entry at the end, or give every entry an explicit number.", check=enum_shift),
    LangRule("RISK-GO-OMITEMPTY", "risk", frozenset({"go"}), Severity.HIGH, "A JSON field is no longer always sent.",
             "Keep the field in the response, or use a pointer when \"missing\" and \"zero\" mean different things.",
             check=sometimes_missing),
    LangRule("RISK-JS-EXPORTS-CLOSED", "risk", frozenset({"json"}), Severity.HIGH, "The package hides its files.",
             "List the paths that others import (or `\"./dist/*\": \"./dist/*\"`), or release it as a major version.",
             check=closed_package, where="any"),
    LangRule("RISK-JS-DEP-TO-DEV", "risk", frozenset({"json"}), Severity.MEDIUM,
             "A runtime dependency moves to devDependencies.",
             "Keep it in `dependencies`, or load it only when it is there.", check=runtime_to_dev, where="any"),
    LangRule("RISK-JAVA-CONFIG-KEY", "risk", frozenset({"java"}), Severity.HIGH,
             "A configuration key is renamed or removed.",
             "Keep the old setter with `@DeprecatedConfigurationProperty(replacement = \"…\")` for a release.",
             check=config_key_gone),
    LangRule("QUAL-JS-REQUEST-GLOBAL", "quality", JS, Severity.HIGH,
             "Request data in a variable that all requests share.",
             "Keep it on the request object, pass it as an argument, or use `AsyncLocalStorage`.", check=request_in_module),
    LangRule("QUAL-GO-MAP-RACE", "quality", frozenset({"go"}), Severity.HIGH,
             "Unlocked map written by concurrent requests.",
             "Guard the map with a `sync.RWMutex`, or use `sync.Map`.", check=map_race),
]
