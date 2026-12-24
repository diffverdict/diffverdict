"""File classification helpers: what kind of file is this, and how much should it matter?"""
from __future__ import annotations

import os
import re

LANG_BY_EXT = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript", ".cjs": "javascript", ".go": "go", ".java": "java", ".kt": "kotlin",
    ".rb": "ruby", ".php": "php", ".rs": "rust", ".cs": "csharp", ".c": "c", ".h": "c",
    ".cpp": "cpp", ".swift": "swift", ".sh": "shell", ".bash": "shell", ".sql": "sql",
    ".tf": "terraform", ".yml": "yaml", ".yaml": "yaml", ".json": "json", ".toml": "toml",
    ".md": "markdown", ".rst": "markdown", ".txt": "text", ".html": "html", ".css": "css",
    ".kts": "kotlin", ".xml": "xml", ".plist": "plist", ".cshtml": "html", ".erb": "html", ".blade.php": "php",
    # v7.2: the languages of the top-800 repositories. In the top-200 conversation backtest a quarter of
    # PRs (832 of 3,387) changed only files in languages missing above, so the testing, quality and
    # risk pillars never looked at them (Dart, Lua, Vue, Scala, PowerShell, C++ .cc/.hpp first).
    ".cc": "cpp", ".cxx": "cpp", ".c++": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp", ".ipp": "cpp",
    ".cu": "cpp", ".cuh": "cpp", ".ino": "cpp", ".mm": "objc",   # not .m: Objective-C and MATLAB share it
    ".dart": "dart", ".scala": "scala", ".sc": "scala", ".groovy": "groovy", ".zig": "zig", ".sol": "solidity",
    ".vue": "vue", ".svelte": "svelte",
    ".lua": "lua", ".hs": "haskell", ".ps1": "powershell", ".psm1": "powershell",
    ".ex": "elixir", ".exs": "elixir", ".erl": "erlang", ".hrl": "erlang", ".clj": "clojure", ".cljs": "clojure",
    ".cljc": "clojure", ".ml": "ocaml", ".mli": "ocaml", ".fs": "fsharp", ".fsx": "fsharp",
    ".pl": "perl", ".pm": "perl", ".t": "perl", ".r": "r", ".jl": "julia", ".nim": "nim", ".cr": "crystal", ".gd": "gdscript",
    ".zsh": "shell", ".fish": "shell", ".ksh": "shell",
    # v7.5: the rest of the Terraform / OpenTofu family (variable files, Terragrunt, native tests, Packer)
    ".tfvars": "terraform", ".tofu": "terraform", ".hcl": "terraform",
    # .NET project files: not code, but the C# pack reads their target frameworks
    ".csproj": "msbuild", ".fsproj": "msbuild", ".vbproj": "msbuild", ".props": "msbuild", ".targets": "msbuild",
}
# v7.5: templates committed next to real Terraform (`build_github.tf.example`, `terraform.tfvars.example`)
TF_TEMPLATE = re.compile(r"\.(tf|tfvars|tofu)\.(example|sample|template|tpl|dist)$", re.I)

CODE_LANGS = {"python", "javascript", "typescript", "go", "java", "kotlin", "ruby", "php",
              "rust", "csharp", "c", "cpp", "swift", "shell",
              # v7.2
              "objc", "dart", "scala", "groovy", "zig", "solidity", "vue", "svelte", "lua", "haskell",
              "powershell", "elixir", "erlang", "clojure", "ocaml", "fsharp", "perl", "r", "julia", "nim",
              "crystal", "gdscript"}

LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
             "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock", "uv.lock",
             ".terraform.lock.hcl",     # v7.5: provider checksums written by `terraform init`
             "packages.lock.json"}      # NuGet

MANIFESTS = {"package.json", "requirements.txt", "pyproject.toml", "Pipfile", "Cargo.toml",
             "go.mod", "composer.json", "Gemfile", "pom.xml", "build.gradle", "build.gradle.kts",
             "Directory.Packages.props", "packages.config"}


def language(path: str) -> str:
    base = os.path.basename(path)
    if base == "Dockerfile" or base.startswith("Dockerfile."):
        return "dockerfile"
    if TF_TEMPLATE.search(base):
        return "terraform"
    return LANG_BY_EXT.get(os.path.splitext(path)[1].lower(), "other")


def is_test(path: str) -> bool:
    p = path.lower()
    base = os.path.basename(p)
    return (
        "/tests/" in f"/{p}" or "/test/" in f"/{p}" or "/__tests__/" in f"/{p}"
        or "/spec/" in f"/{p}"
        or "/androidtest/" in f"/{p}" or "/uitests/" in f"/{p}" or "/testing/" in f"/{p}"
        # v7: test assets and manual test apps (React's top-level fixtures/ was blocked for innerHTML)
        or "/fixtures/" in f"/{p}" or "/__fixtures__/" in f"/{p}" or "/__mocks__/" in f"/{p}"
        or base.startswith("test_") or base.endswith(("_test.py", "_test.go", "_spec.rb", "_test.rb"))
        or re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", base) is not None
        # v6: JVM / Swift / PHP / .NET conventions (FooTest.kt, FooTests.swift, FooTest.php, FooTests.cs)
        or re.search(r"(^|[a-z0-9_])(Test|Tests|Spec|IT)\.(java|kt|kts|swift|php|cs|scala)$",
                     os.path.basename(path)) is not None
        or re.search(r"(^|/)tests?/", p) is not None
        # v6.1: script-style test files (emailauth-test.php, smoke_test.sh, test.sh, run-tests.js)
        or re.search(r"(^|[-_.])(tests?|spec)\.(php|sh|bash|js|mjs|cjs|ts|py|rb|pl|ps1|lua)$", base) is not None
        or re.search(r"(^|/)\w*(Tests|UITests)/", path) is not None     # Xcode test targets
        # .NET test projects are named after what they test: Foo.Tests/, Foo.Bar.UnitTests/,
        # Foo.IntegrationTests.Shared/ (helpers in them read as untested production code)
        or re.search(r"(^|/)([\w\-]+\.)+\w*(Tests?|Specs)(\.[\w.]+)?/", path) is not None
        # v7.2: conventions of the languages added in v7.2 (foo_test.dart, foo_spec.lua, FooSuite.scala,
        # foo_test.exs, FooSpec.hs, foo_test.clj, Foo.Tests.ps1, Perl/Test::Nginx t/*.t)
        or re.search(r"_(test|spec)\.(dart|lua|exs|clj|cljs|cljc|jl|nim|cr|zig|ml|r)$", base) is not None
        or re.search(r"(Spec|Suite|Test|Tests)\.(scala|hs|groovy|dart|mm)$", os.path.basename(path)) is not None
        or base.endswith(".tests.ps1") or re.search(r"(^|/)t/.*\.t$", p) is not None
        # v7.5: Terraform / OpenTofu native tests (`terraform test`)
        or base.endswith((".tftest.hcl", ".tofutest.hcl"))
    )


# v7.5: sample configurations that a module ships for its users to copy (terraform-aws-modules'
# examples/, aws-ia's patterns/). The Terraform backtest found most false blocks there: demo passwords
# ("UberSecretPassword"), public subnets and open ingress that the example exists to show.
EXAMPLE_DIR = re.compile(r"(^|/)(examples?|samples?)/|^patterns/", re.I)
LIVE_ENV = re.compile(r"(?i)(^|/)(prod|production|live|staging)([/_.\-]|$)")


def is_example(path: str) -> bool:
    """A sample configuration (not deployed by the change itself). Only used for IaC files. A path that also
    names a live environment (`examples/prod-like/`, `infra/samples/prod.tf`) is not treated as one."""
    return EXAMPLE_DIR.search(path) is not None and LIVE_ENV.search(path) is None


def is_docs(path: str) -> bool:
    p = path.lower()
    return language(path) == "markdown" or p.startswith("docs/") or "/docs/" in p \
        or os.path.basename(p) in {"license", "authors", "changelog", "contributing"}


def is_lockfile(path: str) -> bool:
    return os.path.basename(path) in LOCKFILES


def is_manifest(path: str) -> bool:
    return os.path.basename(path) in MANIFESTS


# Written by the .NET tooling: WinForms / resx / EF `*.Designer.cs`, source generator output, the EF model
# snapshot, Verify's approved snapshots and what a committed obj/ directory holds. A hand-written
# Properties/AssemblyInfo.cs is not one.
DOTNET_GENERATED = re.compile(r"\.(designer|g|g\.i|generated)\.(cs|vb)$|modelsnapshot\.cs$|\.verified\.\w+$|"
                              r"(^|/)obj/(debug|release|x64|x86)/|\.assembly(info|attributes)\.cs$")


def is_generated(path: str) -> bool:
    p = path.lower()
    return (
        is_lockfile(path)
        or any(seg in f"/{p}" for seg in ("/vendor/", "/node_modules/", "/dist/", "/build/",
                                          "/__snapshots__/", "/generated/", "/.next/"))
        or p.endswith((".min.js", ".min.css", ".pb.go", "_pb2.py", ".snap", ".map"))
        or DOTNET_GENERATED.search(p) is not None
    )


def is_code(path: str) -> bool:
    return language(path) in CODE_LANGS


def is_ci(path: str) -> bool:
    p = path.lower()
    return p.startswith(".github/workflows/") or p in {".gitlab-ci.yml", "jenkinsfile",
                                                       ".circleci/config.yml", "azure-pipelines.yml"}


def is_infra(path: str) -> bool:
    p = path.lower()
    return (language(path) in {"terraform", "dockerfile"} or p.startswith(("k8s/", "helm/", "deploy/",
            "infra/", "terraform/", "charts/")) or "docker-compose" in p)


def is_migration(path: str) -> bool:
    p = path.lower()
    if DOTNET_GENERATED.search(p):      # EF writes a .Designer.cs and a snapshot next to every migration
        return False
    return "migration" in p or "/migrate/" in p or re.search(r"(^|/)alembic/versions/", p) is not None


SENSITIVE_PATTERNS = [
    (re.compile(r"(^|/)(auth|authn|authz|login|session|oauth|sso|jwt|permissions?|rbac|acl)s?([/_.]|$)", re.I),
     "authentication / authorization"),
    (re.compile(r"(^|/)(payments?|billing|checkout|invoice|wallet|stripe|ledger)([/_.]|$)", re.I),
     "payments / money movement"),
    (re.compile(r"(^|/)(crypto|encryption|secrets?|keys?|vault|kms)([/_.]|$)", re.I),
     "cryptography / secrets handling"),
    (re.compile(r"(^|/)(security|sanitiz|csrf|cors)", re.I), "security controls"),
]


def sensitive_area(path: str) -> str | None:
    for rx, label in SENSITIVE_PATTERNS:
        if rx.search(path):
            return label
    return None


def test_counterpart_names(path: str) -> set[str]:
    """Plausible basenames of a test file that would cover `path`."""
    base = os.path.basename(path)
    stem, ext = os.path.splitext(base)
    dotnet = set()
    if ext == ".cs":    # partial classes and code-behind (Foo.Parsing.cs, Foo.axaml.cs) are tested as Foo
        dotnet = {f"{s}{kind}.cs" for s in {stem, stem.split(".")[0]}
                  for kind in ("Test", "Tests", "UnitTests", "IntegrationTests", "Specs")}
    return dotnet | {
        f"test_{stem}{ext}", f"{stem}_test{ext}", f"{stem}.test{ext}", f"{stem}.spec{ext}",
        f"{stem}_spec{ext}", f"{stem}Test{ext}", f"{stem}Tests{ext}", f"test_{stem}.py",
    }


# ---------------------------------------------------------------------------------------------
# v2: comment / docstring masking, so "we never call eval()" in a docstring is not a finding.
_HASH_COMMENT = {"python", "ruby", "shell", "yaml", "toml", "terraform", "dockerfile",
                 "powershell", "elixir", "perl", "r", "julia", "nim", "crystal", "gdscript"}
_SLASH_COMMENT = {"javascript", "typescript", "go", "java", "kotlin", "rust", "csharp", "c", "cpp",
                  "swift", "php", "terraform", "objc", "dart", "scala", "groovy", "zig", "solidity", "vue",
                  "svelte", "fsharp"}
# v7.2: other line-comment markers, and block comments outside the C family (start, end)
_OTHER_LINE_COMMENT = {"lua": ("--",), "haskell": ("--",), "erlang": ("%",), "clojure": (";",)}
_BLOCK_COMMENT = {"lua": ("--[[", "]]"), "haskell": ("{-", "-}"), "powershell": ("<#", "#>"),
                  "ocaml": ("(*", "*)"), "fsharp": ("(*", "*)"), "vue": ("<!--", "-->"),
                  "svelte": ("<!--", "-->"), "julia": ("#=", "=#")}


def _strip_inline_comment(text: str, markers: tuple[str, ...]) -> str:
    if not any(m in text for m in markers):
        return text
    quote = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        else:
            for m in markers:
                if text.startswith(m, i):
                    return text[:i]
        i += 1
    return text


# a triple quote after one of these is a value (`cur.execute(`, `query =`), not a docstring
_VALUE_FOLLOWS = re.compile(r"(?:[(,=\[{+%\\]|\b(?:return|yield|in|and|or|not))\s*$")


def code_only(lines: list[str], lang: str) -> list[str]:
    """Return the lines with comments and docstrings blanked out (same length as input)."""
    out: list[str] = []
    in_doc: str | None = None
    in_value: str | None = None       # v7.6: inside `query = """`: its closing quotes do not open a docstring
    above = ""
    for t in lines:
        s = t.strip()
        if lang == "python":
            if in_doc:
                out.append("")
                if in_doc in s:
                    in_doc = None
                continue
            if in_value:
                out.append(t)
                if in_value in s:
                    in_value, above = None, s
                continue
            for q in ('"""', "'''"):
                if s.startswith((q, "r" + q, "f" + q)) and not _VALUE_FOLLOWS.search(above):
                    if s.count(q) == 1:
                        in_doc = q
                    t = ""
                    break
                if s.count(q) % 2 and not s.startswith("#"):
                    in_value = q
                    break
            above = t if t.strip() else above
            if in_value:
                out.append(t)
                continue
        block = _BLOCK_COMMENT.get(lang)
        if block and (in_doc == block[1] or (not in_doc and s.startswith(block[0]))):
            rest = s if in_doc else s[len(block[0]):]
            in_doc = None if block[1] in rest else block[1]
            out.append("")
            continue
        if lang in _SLASH_COMMENT:
            # v7.6: code after the closing `*/` is code: `/* note */ run(x)` used to be blanked whole
            while in_doc or s.startswith("/*"):
                head, closed, rest = s.partition("*/") if in_doc else s[2:].partition("*/")
                in_doc = None if closed else "*/"
                t, s = rest, rest.strip()
                if not closed:
                    break
            if in_doc or not s or s.startswith("*"):
                out.append("")
                continue
        markers: tuple[str, ...] = ()
        if lang in _HASH_COMMENT:
            markers += ("#",)
        if lang in _SLASH_COMMENT:
            markers += ("//",)
        markers += _OTHER_LINE_COMMENT.get(lang, ())
        out.append(_strip_inline_comment(t, markers) if markers else t)
    return out


_PYTHON_CODE = re.compile(r"^\s*(?:@\w|(?:async\s+)?def\s|class\s+\w+.*:|import\s|from\s+\S+\s+import\b|return\b|raise\b|"
                          r"(?:if|for|while|with|try|else|elif|except)\b.*:\s*$|(?:await\s+)?[\w.]+\(|"
                          r"[\w.\[\]\"', ]+\s*(?::\s*[\w.\[\], |]+)?[-+*/|&]?=[^=]|[)\]}])")


def _python_code(lines: list[str]) -> list[str]:
    """`code_only` for a hunk that may begin in the middle of a docstring.

    The first triple quote, alone on its line, closes that docstring when the lines above it are prose. When some
    of them look like code, both readings are possible, and a line is blanked only if both say it is text: a
    wrong guess here would hide code from every rule."""
    plain = code_only(lines, "python")
    for i, t in enumerate(lines):
        s = t.strip()
        if '"""' in s or "'''" in s:
            before = [x for x in lines[:i] if x.strip()]
            last = before[-1].rstrip() if before else ""
            if s not in ('"""', "'''") or last.endswith(":") or _VALUE_FOLLOWS.search(last):
                return plain
            closing = [""] * (i + 1) + code_only(lines[i + 1:], "python")
            if any(_PYTHON_CODE.match(x) for x in before):
                return [p or c for p, c in zip(plain, closing)]
            return closing
    return plain


def changed_code(f, side: str = "+") -> list[str]:
    """`code_only` for a file's added (`+`) or removed (`-`) lines, read hunk by hunk with their context.

    Reading the added lines alone loses track of comments: a new `/**` whose closing line is unchanged blanked
    every added line after it, so a rule could be silenced by one comment."""
    lines, lang = (f.added if side == "+" else f.removed), language(f.path)
    by_number: dict[int, str] = {}
    for h in f.hunks:
        rows = h.split("\n")
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", rows[0])
        if not m:
            continue
        mine = [r for r in rows[1:] if r[:1] in (side, " ", "")]
        text = [r[1:] for r in mine]
        start = int(m.group(2 if side == "+" else 1))
        for i, t in enumerate(_python_code(text) if lang == "python" and start > 1 else code_only(text, lang)):
            if mine[i][:1] == side:
                by_number[start + i] = t
    # hunk text is cut when it is very long, and hand-built changes have none: those lines are read on their own
    alone = code_only([l.text for l in lines], lang) if any(l.number not in by_number for l in lines) else []
    return [by_number[l.number] if l.number in by_number else alone[i] for i, l in enumerate(lines)]


def shannon_entropy(s: str) -> float:
    import math
    if not s:
        return 0.0
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


# ---------------------------------------------------------------------------------------------
# v6: moved-code detection. A line deleted somewhere in the PR and added elsewhere (file move,
# function extracted, block re-indented) is not new code: code rules, size and test-coverage
# checks skip it. This is the biggest false-positive source on refactors.
def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def moved_lines(files) -> set[str]:
    """Normalised text of non-trivial removed lines anywhere in the PR."""
    return {n for f in files for l in f.removed if len(n := _norm(l.text)) >= 6}


def is_moved(text: str, moved: set[str]) -> bool:
    n = _norm(text)
    return len(n) >= 6 and n in moved


def new_line_count(f, moved: set[str]) -> int:
    """Added lines in a file that are genuinely new (not moved from elsewhere in the PR)."""
    return sum(1 for l in f.added if not is_moved(l.text, moved))
