"""The rule catalogue: every rule id the engine can report, with what it matches, why, and how to fix it.

One source for `diffverdict rules`, `diffverdict explain`, the `fix:` line of findings that carry none, SARIF
help text and the check that `[rules]` and `[[suppress]]` name rules that exist. The texts live in `rules.md`,
so they read well on their own and their bad examples are prose to every scanner, this one included. Language
packs are read from their own tables, so a new pack rule shows up here without an entry.
"""
from __future__ import annotations

import argparse
import difflib
import fnmatch
import json
import os
import re
import sys
import textwrap
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from .models import Severity

SOURCE = Path(__file__).with_name("rules.md")
DOCS_URL = "https://github.com/diffverdict/diffverdict/blob/main/diffverdict/rules.md"
EXTERNAL = "EXT-"                     # findings merged from other scanners (sarif_in.py): EXT-<tool>-<rule>
PREFIX = {"SEC": "security", "RISK": "risk", "QUAL": "quality", "TEST": "testing", "DOC": "documentation",
          "AI": "ai_hygiene", "AGENT-EVAL": "agent_eval", "LLM": "llm_review"}


@dataclass(frozen=True)
class Entry:
    id: str
    pillar: str
    title: str
    severity: str
    matches: str = ""
    why: str = ""
    fix: str = ""
    bad: str = ""
    good: str = ""
    tune: str = ""
    human: bool = False               # a coding agent can't settle it: rotate, approve, decide
    langs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "pillar": self.pillar, "title": self.title, "severity": self.severity,
                "matches": self.matches, "why": self.why, "fix": self.fix, "bad": self.bad, "good": self.good,
                "tune": self.tune, "needs_human": self.human, "languages": list(self.langs)}


def _pillar(rule: str) -> str:
    return next((p for pre, p in PREFIX.items() if rule.startswith(pre + "-")), "quality")


def _parse(text: str) -> dict[str, Entry]:
    out = {}
    for block in re.split(r"^### ", text, flags=re.M)[1:]:
        head, *lines = block.splitlines()
        f: dict[str, list[str]] = {}
        for line in lines:
            m = re.match(r"- ([A-Z][a-z]+): (.*)$", line)
            if m:
                f.setdefault(m.group(1).lower(), []).append(m.group(2))
        got = {k: "\n".join(v) for k, v in f.items()}
        rid = head.strip()
        out[rid] = Entry(rid, _pillar(rid), got.get("title", rid), got.get("severity", ""), got.get("matches", ""),
                         got.get("why", ""), got.get("fix", ""), got.get("bad", ""), got.get("good", ""),
                         got.get("tune", ""), got.get("who") == "human")
    return out


def _generated() -> dict[str, Entry]:
    """Rules that describe themselves in code: the language packs, and the LLM reviewer's categories."""
    from . import langs
    from .pillars import llm_review
    out: dict[str, Entry] = {}
    for r in langs._rules():
        where = {"tests": "test files", "any": "production and test files"}.get(r.where, "production files")
        names = tuple(sorted(r.langs))
        if r.id in out:                                  # one id, several languages or patterns
            names = tuple(sorted({*out[r.id].langs, *names}))
        first = out.get(r.id)
        out[r.id] = Entry(r.id, r.pillar, first.title if first else r.message, r.severity.value,
                          f"new lines of {', '.join(names)} code, in {where}.",
                          fix=(first.fix if first else "") or r.suggestion, langs=names)
    for cat in _llm_categories(llm_review):
        rid = f"LLM-{cat.upper()}"
        out[rid] = Entry(rid, "llm_review", f"Model: {cat.replace('-', ' ')}", "as the model judged it",
                         "with `--llm`: a finding the model filed under this category.",
                         fix="Read the explanation in the finding and decide whether it applies.")
    return out


def _llm_categories(module: Any) -> list[str]:
    """The categories of the reviewer's output schema, wherever the schema keeps them."""
    found: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            cat = x.get("category")
            if isinstance(cat, dict) and isinstance(cat.get("enum"), list):
                found.extend(str(c) for c in cat["enum"])
            for v in x.values():
                walk(v)
    for value in list(vars(module).values()):
        walk(value if isinstance(value, dict) else None)
    return found


@lru_cache(maxsize=1)
def catalogue() -> dict[str, Entry]:
    """Rule id -> entry. An entry in rules.md wins over what the code says about itself."""
    try:
        written = _parse(SOURCE.read_text(encoding="utf-8"))
    except OSError:                                      # a copy without its data file still reviews
        written = {}
    return {**_generated(), **written}


def get(rule: str) -> Entry | None:
    book = catalogue()
    if rule in book:
        return book[rule]
    if rule.startswith("LLM-"):                          # a command backend may invent a category
        return book.get("LLM-OTHER")
    return None


def fix_for(rule: str) -> str | None:
    e = get(rule)
    return (e.fix or None) if e else None


def needs_human(rule: str) -> bool:
    e = get(rule)
    return bool(e and e.human)


def is_known(rule: str) -> bool:
    return rule.startswith(EXTERNAL) or get(rule) is not None


def closest(rule: str) -> str | None:
    book = catalogue()
    if rule.upper() in book:
        return rule.upper()
    near = difflib.get_close_matches(rule.upper(), book, n=1, cutoff=0.75)
    return near[0] if near else None


RETIRED = frozenset({"RISK-NO-CONTEXT"})     # rules that older configurations may still name


def unknown_problem(rule: str, patterns: bool = False) -> str | None:
    """Why `rule` can't have any effect, or None when it can. `patterns`: `QUAL-*` counts if it matches a rule."""
    if rule in RETIRED or is_known(rule) or patterns and (rule.startswith(("EXT", "*", "?", "[")) or fnmatch.filter(catalogue(), rule)):
        return None
    near = closest(rule)
    return f"{rule!r}, which is not a rule, so it has no effect" + \
        (f"; did you mean {near}?" if near else " (`diffverdict rules` lists them)")


# -- checking a configuration -----------------------------------------------------------------
def config_problems(config: dict[str, Any], tracked: Iterable[str] = ()) -> list[str]:
    """What `[rules]` and `[[suppress]]` say that can't have any effect. A misspelt id used to do nothing,
    silently, so the reader believed a rule was off (or blocking) when it wasn't."""
    from .engine import RULE_MODES, RULE_SEVERITIES
    from .path_rules import CALLER_RULES, pair_problems
    out = pair_problems(config.get("together"), tracked)

    rules = config.get("rules")
    for rule, value in (rules if isinstance(rules, dict) else {}).items():
        if str(value) not in RULE_SEVERITIES | set(RULE_MODES):
            out.append(f"rules.{rule} = {value!r} is not a mode or severity (off, monitor, comment, block, "
                       f"{', '.join(s.value for s in Severity)})")
        if re.search(r"[*?\[]", rule):
            out.append(f"[rules] takes exact rule ids, so {rule!r} has no effect; [[suppress]] accepts patterns")
        elif problem := unknown_problem(rule):
            out.append(f"[rules] names {problem}")
        elif rule in CALLER_RULES:
            out.append(f"[rules] can't change {rule}: it comes from `--allowed-paths`, not from this file")
    for s in config.get("suppress") or []:
        rule = str(s.get("rule") or "") if isinstance(s, dict) else ""
        if not rule:
            out.append("a [[suppress]] entry has no `rule`, so it has no effect")
        elif problem := unknown_problem(rule, patterns=True):
            out.append(f"[[suppress]] names {problem}")
    return out


# -- `diffverdict rules` and `diffverdict explain` --------------------------------------------
def _wrap(text: str, indent: str = "  ") -> str:
    return textwrap.fill(text, 96, initial_indent=indent, subsequent_indent=indent, break_long_words=False,
                         break_on_hyphens=False)


def _code(text: str) -> str:
    return "\n".join("      " + line for line in text.splitlines())


def explain(e: Entry, setting: str = "") -> str:
    from .reporters import TITLES
    out = [f"{e.id}: {e.title}",
           f"  Pillar: {TITLES.get(e.pillar, e.pillar)}   Severity: {e.severity}"
           + (f"   Languages: {', '.join(e.langs)}" if e.langs else "")]
    for head, body in (("What it matches", e.matches), ("Why it matters", e.why), ("How to fix it", e.fix)):
        if body:
            out += ["", head, _wrap(body[:1].upper() + body[1:])]
    if e.bad or e.good:
        out += ["", "Example"]
        out += ["    bad:", _code(e.bad)] if e.bad else []
        out += ["    good:", _code(e.good)] if e.good else []
    if e.human:
        out += ["", _wrap("A person has to settle this one: a coding agent should stop and ask.", "")]
    out += ["", "How to tune it (diffverdict.toml)"]
    out.append(f"    diffverdict ignore {e.id} --path 'legacy/*' --reason \"...\"     # writes the [[suppress]] below")
    if e.tune:
        out.append(_wrap(e.tune[:1].upper() + e.tune[1:]))
    out += ["    [rules]", f'    "{e.id}" = "off"        # or monitor (record only), comment (advice only), block,',
            "    " + " " * len(f'"{e.id}" = "off"') + "        # or a severity: info, low, medium, high, critical",
            "", "    [[suppress]]               # only for some files, with a reason and an end date",
            f'    rule = "{e.id}"', '    path = "legacy/*"', '    reason = "..."', '    expires = "2027-06-30"']
    if setting:
        out += ["", f"This repository sets it to {setting!r}."]
    return "\n".join(out)


def _short(e: Entry) -> str:
    return e.severity.split(";")[0].split(",")[0].split(" above")[0].split(" from")[0]


def cmd_rules(a: argparse.Namespace) -> int:
    from .reporters import TITLES
    entries = [e for e in catalogue().values() if not a.pillar or e.pillar == a.pillar]
    if a.format == "json":
        print(json.dumps([e.to_dict() for e in entries], indent=2, ensure_ascii=False))
        return 0
    width = max((len(e.id) for e in entries), default=0)
    for pillar in dict.fromkeys(PREFIX.values()):
        mine = [e for e in entries if e.pillar == pillar]
        if not mine:
            continue
        print(f"{TITLES.get(pillar, pillar)} ({len(mine)})")
        for e in mine:
            print(f"  {e.id:<{width}}  {_short(e):<20}  {e.title}")
        print()
    print(f"{len(entries)} rules. `diffverdict explain RULE` says what one matches, why, and how to fix and tune it.")
    return 0


def cmd_explain(a: argparse.Namespace) -> int:
    from .config import load_config
    rule = a.rule.strip()
    if rule.upper().startswith(EXTERNAL):
        print(f"{rule}: a finding from another scanner, merged with --sarif. Its own documentation explains it; "
              "[rules] and [[suppress]] work on it like on any rule.")
        return 0
    e = get(rule.upper())
    if not e:
        near = closest(rule)
        print(f"diffverdict: there is no rule {rule!r}" + (f"; did you mean {near}?" if near else "")
              + " (`diffverdict rules` lists them all)", file=sys.stderr)
        return 3
    if a.format == "json":
        print(json.dumps(e.to_dict(), indent=2, ensure_ascii=False))
        return 0
    rules = load_config(a.config, search_dir=".").get("rules") or {}
    print(explain(e, str(rules.get(e.id) or "")))
    return 0


def cmd_ignore(a: argparse.Namespace) -> int:
    """Append a `[[suppress]]` waiver to the repository's diffverdict.toml."""
    import datetime

    from . import gitutil
    from .config import CONFIG_NAMES, ConfigError, find_config, parse_config
    rule = a.rule.strip()
    rule = rule if rule.startswith(EXTERNAL) else rule.upper()
    if problem := unknown_problem(rule, patterns=True):
        raise ConfigError(f"nothing was changed: {problem}")
    if not a.reason.strip():
        raise ConfigError("nothing was changed: --reason must say why the finding is fine")
    if a.expires:
        try:
            past = datetime.date.fromisoformat(a.expires) < datetime.date.today()
        except ValueError:
            raise ConfigError(f"nothing was changed: --expires {a.expires!r} is not a date like 2027-06-30") from None
        if past:
            raise ConfigError(f"nothing was changed: --expires {a.expires} is in the past")
    root = gitutil.toplevel(".")
    path = a.path.replace(os.sep, "/").removeprefix("./")
    known = gitutil.tracked_files(root) + gitutil.untracked_files(root)
    if not any(fnmatch.fnmatch(p, path) for p in known):
        raise ConfigError(f"nothing was changed: no file of this repository matches --path {path!r} (paths start at the top "
                          "of the repository; use dir/* for a folder)")
    target = find_config(root) or os.path.join(root, CONFIG_NAMES[0])
    old = ""
    if os.path.exists(target):
        with open(target, encoding="utf-8", newline="") as fh:
            old = fh.read()
    q = lambda text: json.dumps(text, ensure_ascii=False)               # noqa: E731 - a TOML string has the same escapes
    lines = ["[[suppress]]", f"rule = {q(rule)}", f"path = {q(path)}", f"reason = {q(a.reason.strip())}"]
    lines += [f"expires = {q(a.expires)}"] if a.expires else []
    new = old + ("" if not old or old.endswith("\n") else "\n") + ("\n" if old else "") + "\n".join(lines) + "\n"
    parse_config(old, target)
    try:
        parse_config(new, target)
    except ConfigError:
        raise ConfigError(f"nothing was changed: {target} already has `suppress` written as a list; add the entry there") from None
    with open(target, "w", encoding="utf-8", newline="") as fh:
        fh.write(new)
    print(f"Added to {os.path.relpath(target)}:\n\n" + "\n".join("  " + x for x in lines) + "\n\n"
          "`diffverdict review` uses it now. CI and the checks for coding agents use it once it is merged, so a pull request "
          "that is blocked by this finding needs the settings merged first.")
    return 0


def add_parsers(sub: argparse._SubParsersAction) -> None:
    r = sub.add_parser("rules", help="list every rule with its severity")
    r.add_argument("--pillar", choices=list(dict.fromkeys(PREFIX.values())), help="only the rules of one pillar")
    r.add_argument("--format", choices=["text", "json"], default="text")
    r.set_defaults(func=cmd_rules)

    i = sub.add_parser("ignore", help="waive a rule for some files, with a reason (writes diffverdict.toml)")
    i.add_argument("rule", metavar="RULE", help="a rule id; QUAL-* covers all that match")
    i.add_argument("--path", required=True, help="file or pattern from the top of the repository, e.g. 'legacy/*'")
    i.add_argument("--reason", required=True, help="why the finding is fine here")
    i.add_argument("--expires", metavar="YYYY-MM-DD", help="when it stops applying")
    i.set_defaults(func=cmd_ignore)

    e = sub.add_parser("explain", help="what a rule matches, why it matters, how to fix and tune it")
    e.add_argument("rule", metavar="RULE", help="a rule id, e.g. QUAL-SWALLOW")
    e.add_argument("--format", choices=["text", "json"], default="text")
    e.add_argument("--config", help="path to diffverdict.toml (default: found in the repository)")
    e.set_defaults(func=cmd_explain)
