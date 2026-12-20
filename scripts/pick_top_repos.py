"""Pick the repositories for a broad PR-conversation backtest: the top N languages on GitHub, then the
top K repositories per language that actually merge pull requests.

Languages are ranked by how many repositories with >1,000 stars, pushed in the last six months, use
them as their main language (GitHub search counts). Repositories are the most-starred in each
language, minus lists, tutorials and books, and minus repositories that don't work through PRs
(fewer than 150 merged, or none in the last ~10 weeks). Needs `gh auth login`; uses ~100 search and
~40 GraphQL calls for the default 20 × 10 (`--langs 40 --per-lang 20`: ~120 search, ~120 GraphQL).

    python3 scripts/pick_top_repos.py --force HCL --skip Objective-C > repos.txt   # benchmark/top200-repos.txt
    python3 scripts/pick_top_repos.py --langs 40 --per-lang 20 --force HCL --skip Objective-C \
        --skip "Jupyter Notebook" --skip MDX > repos.txt                            # benchmark/top800-repos.txt
    python3 -m diffverdict backtest --repos-file repos.txt --limit 30 --conversation --save top.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time

CANDIDATES = ["Python", "JavaScript", "TypeScript", "Java", "Go", "Rust", "C++", "C", "C#", "PHP", "Ruby",
              "Kotlin", "Swift", "Dart", "Shell", "HCL", "Scala", "Elixir", "Lua", "PowerShell", "Haskell",
              "Clojure", "Objective-C", "R", "Julia", "Zig", "Perl", "Vue", "Svelte", "Erlang", "OCaml", "F#",
              "Nix", "Groovy", "Dockerfile", "Solidity", "Jupyter Notebook", "MATLAB", "Fortran", "Assembly",
              "Verilog", "SystemVerilog", "CMake", "Makefile", "Nim", "Crystal", "V", "Gleam", "Elm", "Racket",
              "Common Lisp", "Emacs Lisp", "Vim Script", "Starlark", "Jsonnet", "Astro", "MDX", "Mojo", "Odin",
              "D", "Pascal", "Ada", "Apex", "Smalltalk", "Tcl", "CoffeeScript", "Cuda", "GDScript", "Objective-C++",
              "Visual Basic .NET", "WebAssembly", "Bicep", "Open Policy Agent"]
NOT_CODE = re.compile(r"(?i)awesome|interview|tutorial|roadmap|cheat.?sheet|book|course|learn|leetcode|"
                      r"algorithms?$|examples?$|resources|guide|free-|public-apis|primer|-list|dotfiles|hello")


def gh(*args: str) -> str:
    p = subprocess.run(["gh", *args], capture_output=True, text=True)
    if p.returncode:
        print(p.stderr.strip()[:200], file=sys.stderr)
    return p.stdout


def rank_languages(since: str) -> list[tuple[str, int]]:
    out = []
    for lang in CANDIDATES:
        q = f'language:"{lang}" stars:>1000 pushed:>{since} archived:false'
        n = gh("api", "-X", "GET", "search/repositories", "-f", f"q={q}", "-f", "per_page=1", "--jq", ".total_count")
        out.append((lang, int(n.strip() or 0)))
        time.sleep(2.2)                                       # search API: 30 requests a minute
    return sorted(out, key=lambda kv: -kv[1])


def top_repos(lang: str, k: int, pushed: str, merged_since: str, min_merged: int = 150) -> list[str]:
    q = f'language:"{lang}" stars:>500 pushed:>{pushed} archived:false fork:false'
    items = json.loads(gh("api", "-X", "GET", "search/repositories", "-f", f"q={q}", "-f", "sort=stars",
                          "-f", "per_page=100") or "{}").get("items", [])
    cands = [i for i in items if not NOT_CODE.search(i["name"]) and not NOT_CODE.search(i.get("description") or "")]
    picked: list[str] = []
    for start in range(0, len(cands), 15):
        chunk = cands[start:start + 15]
        parts = []
        for j, c in enumerate(chunk):
            owner, name = c["full_name"].split("/")
            parts.append(f'r{j}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ nameWithOwner '
                         'm: pullRequests(states: MERGED) { totalCount } '
                         'l: pullRequests(states: MERGED, last: 1, orderBy: {field: UPDATED_AT, direction: ASC}) '
                         '{ nodes { mergedAt } } }')
        data = (json.loads(gh("api", "graphql", "-f", "query={ " + " ".join(parts) + " }") or "{}").get("data") or {})
        for j in range(len(chunk)):
            d = data.get(f"r{j}")
            if not d:
                continue
            last = ((d["l"]["nodes"] or [{}])[0].get("mergedAt") or "")
            if d["m"]["totalCount"] >= min_merged and last >= merged_since:
                picked.append(d["nameWithOwner"])
            if len(picked) == k:
                return picked
    return picked


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--langs", type=int, default=20)
    ap.add_argument("--per-lang", type=int, default=10)
    ap.add_argument("--force", action="append", default=[], help="always include this language (repeatable)")
    ap.add_argument("--skip", action="append", default=[], help="leave this language out (repeatable)")
    a = ap.parse_args()
    today = dt.date.today()
    ranked = [lang for lang, _ in rank_languages((today - dt.timedelta(days=183)).isoformat())]
    langs = [x for x in ranked if x not in a.force and x not in a.skip][:a.langs - len(a.force)] + a.force
    for lang in langs:
        print(f"# {lang}")
        for r in top_repos(lang, a.per_lang, (today - dt.timedelta(days=42)).isoformat(),
                           (today - dt.timedelta(days=73)).isoformat()):
            print(r)
        sys.stdout.flush()
        time.sleep(2.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
