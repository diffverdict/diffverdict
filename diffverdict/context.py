"""File classification helpers: what kind of file is this, and how much should it matter?"""
from __future__ import annotations

import os
import re
from functools import lru_cache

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
    ".phpt": "php", ".bats": "shell",      # test formats of PHP itself and of shell scripts
    ".zsh": "shell", ".fish": "shell", ".ksh": "shell",
    # v7.5: the rest of the Terraform / OpenTofu family (variable files, Terragrunt, native tests, Packer)
    ".tfvars": "terraform", ".tofu": "terraform", ".hcl": "terraform",
    # v7.10: languages of the January 2027 backtest that were not read at all (decision 0035). Not `.v` (V, Verilog and Coq
    # share it) and not `.m` or `.scm`
    ".gjs": "javascript", ".gts": "typescript", ".astro": "astro", ".rake": "ruby", ".gemspec": "ruby", ".sbt": "scala",
    ".nf": "groovy", ".pyx": "cython", ".pxd": "cython", ".bzl": "starlark", ".star": "starlark", ".d": "d", ".odin": "odin",
    ".gleam": "gleam", ".elm": "elm", ".f90": "fortran", ".f95": "fortran", ".f03": "fortran", ".f08": "fortran",
    ".pas": "pascal", ".lpr": "pascal", ".dpr": "pascal", ".el": "elisp", ".vim": "vim", ".tcl": "tcl", ".rkt": "racket",
    ".nix": "nix", ".mdx": "markdown", ".heex": "html", ".leex": "html", ".eex": "html", ".ejs": "html", ".hbs": "html",
    ".scss": "css", ".sass": "css", ".less": "css",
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
              "crystal", "gdscript",
              # v7.10. Not Nix, Starlark and Vim: packages, build rules and editor files. Their comments are read, but on
              # Neovim and grpc-java asking for unit tests there was wrong each time
              "astro", "cython", "d", "odin", "gleam", "elm", "fortran", "pascal", "elisp", "tcl", "racket"}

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


# v7.8: where other languages keep their tests (decision 0021). Googletest's foo_test.cc and foo_unittest.cc, FooTest.cpp,
# Rust's tests.rs and foo_tests.rs, Kotlin Multiplatform's src/jvmTest/kotlin/, Flutter's integration_test/, Cypress,
# PHP's .phpt and Bats
MORE_TESTS = re.compile(r"(?:(?:^|[_./-])(?:browser_?|unit_?)?tests?|(?<=[a-z0-9])Tests?|_gtest)\.(?:cc|cpp|cxx|c|h|hpp|mm|rs)$|"
                        r"(?:^|/)[a-z]\w*Test(?:Debug|Release)?/(?:kotlin|java|resources)/|\.cy\.[jt]sx?$|"
                        r"(?:^|/)(?:e2e|integration_test|unittests?|cypress)/|\.(?:phpt|bats)$")
# a file in a test folder that is a test script in a language we have no name for: Tcl (Redis), Composer's .test,
# nvm's scripts without an extension. Not the data, pages and build files next to them.
TEST_SCRIPT = re.compile(r"\.(?:tcl|test|exp|tst)$")
TEST_DATA_DIR = re.compile(r"(?i)(^|/)(resources|fixtures?|testdata|data|assets|snapshots?|expected|goldens?)/")
NOT_A_SCRIPT = re.compile(r"(?i)^(?:makefile|dockerfile|build|readme|license|notice|owners|codeowners|authors|changelog|"
                          r"procfile|gemfile|rakefile|vagrantfile|jenkinsfile|cname|version)$|^\.")


def is_test_code(path: str) -> bool:
    """A test file that holds tests, not a fixture, a page or a build file next to them."""
    if not is_test(path):
        return False
    base = os.path.basename(path)
    if is_code(path) or path.endswith(".test"):     # Composer keeps its installer tests in Fixtures/installer/*.test
        return True
    if TEST_DATA_DIR.search(path):
        return False
    return TEST_SCRIPT.search(base) is not None or \
        "." not in base and NOT_A_SCRIPT.search(base) is None and re.search(r"(^|/)tests?/", path) is not None


@lru_cache(maxsize=8192)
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
        or re.search(r"(^|[-_.])(tests?|spec)\.(php|sh|bash|js|mjs|cjs|gjs|gts|ts|py|rb|pl|ps1|lua)$", base) is not None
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
        or MORE_TESTS.search(path) is not None
        # v7.10: foo_test.gleam, magit-tests.el, test_foo.vim is known already, FooTest.elm, TestFoo.pas, foo_test.odin
        or re.search(r"[-_]tests?\.(gleam|el|odin|d|vim|f90|rkt|tcl|bzl|pyx|pas|elm)$", base) is not None
        or re.search(r"^(?:Test[A-Z_]\w*|test_\w+|(?:\w*[a-z0-9_])?Tests?)\.(?:pas|elm)$", os.path.basename(path)) is not None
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
        # v7.10: Pigeon, build_runner, mockito, drift, jnigen; Sourcery's GeneratedMocks.swift
        or re.search(r"\.(g|gen|freezed|mocks|gr)\.(dart|kt|java|swift)$|(^|/)generated(?:mocks?|assets|strings|\w*tests)\.swift$", p) is not None
        or p.endswith((".min.js", ".min.css", ".pb.go", "_pb2.py", ".snap", ".map"))
        or DOTNET_GENERATED.search(p) is not None
    )


def is_bundle(path: str) -> bool:
    """Minified or installed code. Narrower than `is_generated`: people also write code under build/ and dist/."""
    p = path.lower()
    return p.endswith((".min.js", ".min.mjs", ".min.cjs", ".min.css")) or "/node_modules/" in f"/{p}"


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


# v7.8: a folder of migrations, or a file named as one. "migration" anywhere in the path also matched a module that
# lists migrations and test results that mention them.
MIGRATION_DIR = re.compile(r"(^|/)(?:[\w.]*[_.-])?(?:migrations?|migrate)(?:[_.-][\w.]*)?/|(^|/)alembic/versions/|"
                           r"(^|/)\w+migrations/")
MIGRATION_FOLDER = re.compile(r"(^|/)(?:migrations?|migrate)/")
MIGRATION_FILE = re.compile(r"^(?:\d[\d_]{2,}|v\d[\d_.]*__).*migrat|migration\.(?:cs|java|kt|php|rb)$")


def is_migration(path: str) -> bool:
    p = path.lower()
    if is_test(path) or is_docs(path) or p.endswith("/strings.xml"):       # v7.10: nothing is deployed with these
        return False
    folder = MIGRATION_FOLDER.search(p)
    if folder and not re.search(r"\d{2}", p[folder.end():]) and not p.endswith(".sql") \
            and not re.search(r"(^|/)(db|database|sql|schemas?|prisma|drizzle|alembic|persistence|storage)/", p):
        return False                    # `feature/migration/qrcode/`, `cli/commands/migrate/run.ts`: code about moving something
    if DOTNET_GENERATED.search(p):      # EF writes a .Designer.cs and a snapshot next to every migration
        return False
    if not (is_code(path) or p.endswith((".sql", ".sqm", ".xml", ".yml", ".yaml"))):
        return False                    # a migration guide, a JSON file of results
    return MIGRATION_DIR.search(p) is not None or MIGRATION_FILE.search(os.path.basename(p)) is not None \
        or p.endswith(".sql") and "migration" in p


# v7.10: where projects write their tests as data or text that a runner reads: ruff's `mdtest/*.md`, Argo CD's
# `health_test.yaml`, a snapshot or an expected output next to the tests. A new or changed one is a test of the change.
TEST_CASES = re.compile(r"(^|/)mdtest/.*\.md$|(^|/)(?!ab_)[\w.-]+_tests?\.(?:ya?ml|toml)$|"
                        r"\.(?:snap|approved\.\w+|verified\.\w+|ambr)$|(^|/)__snapshots__/(?!.*\.(?:png|jpe?g|webp)$)|"
                        r"(?:^|/)(?:tests?|testdata|test-data|specs?|testing|fixtures?|snapshots?|expected|goldens?|corpus|corpora)/"
                        r".*\.(?:snap|stderr|stdout|out|expected|exp|golden|approved|output|err|ref|reference|txtar|test|t|slt|mlir|ll)$|"
                        r"(^|/)tests?/.*/(?:_?expected|output|input)[\w-]*\.\w+$")


def is_test_case(path: str) -> bool:
    """A test written as data or text, which `is_test_code` does not know."""
    return TEST_CASES.search(path) is not None and not path.startswith((".github/", ".circleci/", ".gitlab/"))


# a file that only its name says may be one (`migrations.go`, `org_migration.py`), and what a schema change looks like
MAYBE_MIGRATION = re.compile(r"(^|[_.-])migrations?\.\w+$|migrations\.(?:php|cs|java|kt|swift|scala)$")
SCHEMA_CHANGE = re.compile(r"(?i)\b(?:create|alter|drop|rename|truncate)\s+(?:unique\s+|virtual\s+|temp(?:orary)?\s+)?"
                           r"(?:table|index|column|view)\b|\b(?:add|drop|rename|alter|remove|modify)_?(?:column|table|index)"
                           r"\b|\bcreate_?table\b|\bAutoMigrate\(|\bMigrator\(\)")


def changes_schema(f) -> bool:
    """`is_migration`, or a changed file that is named like one and holds a schema change."""
    if is_migration(f.path):
        return True
    return is_code(f.path) and not is_test(f.path) and (MAYBE_MIGRATION.search(os.path.basename(f.path).lower()) is not None
                                                        or MIGRATION_FOLDER.search(f.path.lower()) is not None) \
        and any(SCHEMA_CHANGE.search(l.text) for l in f.added + f.removed)


SENSITIVE_PATTERNS = [
    (re.compile(r"(^|/)(auth|authn|authz|login|session|oauth|sso|jwt|permissions?|rbac|acl)s?([/_.]|$)", re.I),
     "authentication / authorization"),
    (re.compile(r"(^|/)(payments?|billing|checkout|invoice|wallet|stripe|ledger)([/_.]|$)", re.I),
     "payments / money movement"),
    (re.compile(r"(^|/)(crypto|encryption|secrets?|keys?|vault|kms)([/_.]|$)", re.I),
     "cryptography / secrets handling"),
    (re.compile(r"(^|/)(security|sanitiz|csrf|cors)", re.I), "security controls"),
]


# v7.8: a page, picture or text about security is not a security control
PAGE = re.compile(r"\.(html?|css|scss|less|svg|png|jpe?g|gif|webp|ico|txt|mdx?|rst|adoc|json|po|xlf|resx)$", re.I)


def sensitive_area(path: str) -> str | None:
    for rx, label in SENSITIVE_PATTERNS:
        if rx.search(path) and not (label == "security controls" and PAGE.search(path)):
            return label
    return None


# v7.10: what lies in a sensitive folder without deciding anything there: lock files and package lists (RISK-DEPS has those),
# translations, styles, mail layouts, workflows (RISK-CI), editor queries for the Ledger language, other people's code
NOT_A_CONTROL = re.compile(r"(?i)\.(css|scss|sass|less|svg|png|jpe?g|gif|webp|ico|mdx?|rst|adoc|po|xlf|resx|strings|arb|hbs|mjml|liquid|"
                           r"scm|csproj|fsproj|vbproj|props|targets|lock)$|(^|/)(strings\.xml|packages?\.json|build\.gradle(\.kts)?|"
                           r"CMakeLists\.txt|BUILD(\.bazel)?|[\w-]*\.Dockerfile|Dockerfile(\.[\w-]+)?)$")
# words with a second meaning, and what the changed file must mention for the first: an editor session, a key on a keyboard
AMBIGUOUS = [(re.compile(r"(^|/)sessions?([/_.]|$)", re.I), re.compile(r"(?i)auth|token|cookie|log_?in|log_?out|sign_?in|password|jwt|csrf|expir|credential|identity|http_?only|same_?site|\bsecure\b")),
             (re.compile(r"(^|/)keys?([/_.]|$)", re.I), re.compile(r"(?i)secret|crypt|private|public_?key|\bsign|cipher|hmac|\bhash|api_?key|rotat|token|credential"))]


def touches_sensitive_area(f) -> str | None:
    """`sensitive_area` for a changed file: what it holds counts as well as where it is."""
    area = sensitive_area(f.path)
    if not area or is_generated(f.path) or is_lockfile(f.path) or is_ci(f.path) or NOT_A_CONTROL.search(f.path):
        return None
    for word, meaning in AMBIGUOUS:
        rest = word.sub("/", f.path)
        if word.search(f.path) and not sensitive_area(rest):
            return area if meaning.search(rest) or any(meaning.search(h) for h in f.hunks) or not f.hunks else None
    return area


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
                 "powershell", "elixir", "perl", "r", "julia", "nim", "crystal", "gdscript", "cython", "starlark", "tcl", "nix"}
_SLASH_COMMENT = {"javascript", "typescript", "go", "java", "kotlin", "rust", "csharp", "c", "cpp",
                  "swift", "php", "terraform", "objc", "dart", "scala", "groovy", "zig", "solidity", "vue",
                  "svelte", "fsharp", "astro", "d", "odin", "gleam", "pascal"}
# v7.2: other line-comment markers, and block comments outside the C family (start, end)
_OTHER_LINE_COMMENT = {"lua": ("--",), "haskell": ("--",), "erlang": ("%",), "clojure": (";",),
                       "elm": ("--",), "fortran": ("!",), "elisp": (";",), "racket": (";",)}
_BLOCK_COMMENT = {"lua": ("--[[", "]]"), "haskell": ("{-", "-}"), "powershell": ("<#", "#>"),
                  "ocaml": ("(*", "*)"), "fsharp": ("(*", "*)"), "vue": ("<!--", "-->"),
                  "svelte": ("<!--", "-->"), "astro": ("<!--", "-->"), "elm": ("{-", "-}"), "d": ("/+", "+/"),
                  "pascal": ("{", "}"), "racket": ("#|", "|#"), "julia": ("#=", "=#")}


def hash_comments(lang: str) -> bool:
    """Whether `#` starts a comment. Elsewhere it is code: Swift's `#expect(...)`, C's `#import`, C#'s `#if`."""
    return lang in _HASH_COMMENT or lang in ("php", "other")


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


_DOCSTRINGS = {"python", "cython", "starlark"}
_ELIXIR_DOC = re.compile(r'@(?:module|type|short)?doc\s+(?:~[sS])?("""|\'\'\'|")')


def code_only(lines: list[str], lang: str) -> list[str]:
    """Return the lines with comments and docstrings blanked out (same length as input)."""
    out: list[str] = []
    in_doc: str | None = None
    in_value: str | None = None       # v7.6: inside `query = """`: its closing quotes do not open a docstring
    above = ""
    for t in lines:
        s = t.strip()
        if lang == "vim" and s.startswith('"'):     # the same sign opens a string, so only a whole line is surely a comment
            out.append("")
            continue
        if lang in _DOCSTRINGS:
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
        if lang == "elixir":            # v7.10: @doc and @moduledoc hold Markdown
            if in_doc:
                out.append("")
                in_doc = None if s.startswith(in_doc) else in_doc
                continue
            if doc := _ELIXIR_DOC.match(s):
                out.append("")
                in_doc = doc.group(1) if len(doc.group(1)) == 3 and s.count(doc.group(1)) == 1 else None
                continue
        block = _BLOCK_COMMENT.get(lang)
        if block and (in_doc == block[1] or (not in_doc and s.startswith(block[0]))):
            # code after the closing mark is code, as with `*/` below
            head, closed, t = s.partition(block[1]) if in_doc else s[len(block[0]):].partition(block[1])
            in_doc, s = None if closed else block[1], t.strip()
            if not s:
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


def added_lines(files) -> set[str]:
    """Normalised text of non-trivial added lines anywhere in the PR."""
    return {n for f in files for l in f.added if len(n := _norm(l.text)) >= 6}


def is_moved(text: str, moved: set[str]) -> bool:
    n = _norm(text)
    return len(n) >= 6 and n in moved


def new_line_count(f, moved: set[str]) -> int:
    """Added lines in a file that are genuinely new (not moved from elsewhere in the PR)."""
    return sum(1 for l in f.added if not is_moved(l.text, moved))
