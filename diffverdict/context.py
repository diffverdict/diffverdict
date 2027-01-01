"""File classification helpers: what kind of file is this, and how much should it matter?"""
from __future__ import annotations

import os
import re
from contextvars import ContextVar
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
    # v7.11: the languages most used on GitHub that were still missing (decision 0036). `.m`, `.v` and `.l` are shared with
    # other languages: `shared_extension` reads what the file holds
    ".ipynb": "python", ".m": "objc", ".v": "verilog", ".sv": "verilog", ".svh": "verilog", ".vh": "verilog",
    ".s": "assembly", ".asm": "assembly", ".nasm": "assembly",
    ".glsl": "glsl", ".vert": "glsl", ".frag": "glsl", ".geom": "glsl", ".comp": "glsl", ".tesc": "glsl", ".tese": "glsl",
    ".wgsl": "glsl", ".metal": "glsl", ".hlsl": "hlsl", ".hlsli": "hlsl", ".fx": "hlsl", ".fxh": "hlsl", ".cginc": "hlsl",
    ".usf": "hlsl", ".ush": "hlsl", ".shader": "hlsl",
    ".qml": "qml", ".bat": "batch", ".cmd": "batch", ".vbs": "vbscript", ".awk": "awk",
    ".mk": "makefile", ".mak": "makefile", ".cmake": "cmake", ".m4": "m4", ".nsi": "nsis", ".nsh": "nsis",
    ".jinja": "jinja", ".jinja2": "jinja", ".j2": "jinja", ".twig": "jinja", ".liquid": "liquid", ".mako": "mako", ".tpl": "smarty",
    ".tex": "tex", ".sty": "tex", ".ltx": "tex", ".dtx": "tex", ".bib": "tex",
    ".pro": "qmake", ".pri": "qmake", ".bb": "bitbake", ".bbclass": "bitbake", ".bbappend": "bitbake",
    ".y": "yacc", ".yy": "yacc", ".l": "yacc", ".feature": "gherkin", ".xsl": "xml", ".xslt": "xml",
    ".pgsql": "sql", ".plsql": "sql", ".pls": "sql", ".pkb": "sql", ".pks": "sql", ".tsql": "sql",
}
BY_NAME = {"makefile": "makefile", "gnumakefile": "makefile", "makefile.am": "makefile", "makefile.in": "makefile",
           "cmakelists.txt": "cmake", "meson.build": "meson", "meson_options.txt": "meson", "meson.options": "meson",
           "configure.ac": "m4", "configure.in": "m4"}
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
              "astro", "cython", "d", "odin", "gleam", "elm", "fortran", "pascal", "elisp", "tcl", "racket",
              # v7.11
              "verilog", "matlab", "assembly", "glsl", "hlsl", "qml", "batch", "vbscript", "awk"}
# v7.11: code that is rarely tested by unit tests in the same change, so their absence says nothing about it: of 46 commits in
# MATLAB and Verilog that were asked for tests, 3 needed a fix later. Its size, its functions and where it lies count as for other code
NO_UNIT_TESTS = {"verilog", "matlab", "assembly", "glsl", "hlsl", "qml", "batch", "vbscript", "awk"}

LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
             "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock", "uv.lock",
             ".terraform.lock.hcl",     # v7.5: provider checksums written by `terraform init`
             "packages.lock.json"}      # NuGet

MANIFESTS = {"package.json", "requirements.txt", "pyproject.toml", "Pipfile", "Cargo.toml",
             "go.mod", "composer.json", "Gemfile", "pom.xml", "build.gradle", "build.gradle.kts",
             "Directory.Packages.props", "packages.config"}


# what the files of the review at hand are written in, where the extension does not say (path to language)
_SHARED: ContextVar[dict[str, str]] = ContextVar("shared_extensions", default={})
_OBJC = re.compile(r"^\s*(?:#\s*(?:import|include|define|if|ifdef|ifndef|pragma|endif)\b|@(?:interface|implementation|end|property|"
                   r"import|class|protocol|synthesize|selector|autoreleasepool|try|catch)\b|[-+]\s*\(|//|/\*|\*\s|[}\]].*;?\s*$)|"
                   r"\{\s*$|@\"|\[\w+ \w+|->|\bnil\b|\bself\.|\b\w+ \*\w+")
_MATLAB = re.compile(r"^\s*(?:%|function\b(?!\s*\()|end\s*;?\s*(?:%.*)?$|elseif\b|(?:if|for|while|switch)\s+[^({]*[^{]$|"
                     r"(?:parfor|otherwise|classdef|methods|properties|persistent|global)\b|\[[\w,~ ]+\]\s*=)|\.\.\.\s*(?:%.*)?$|"
                     r"\.[*/^']|~=|\bfprintf\(|\bnumel\(|\bisempty\(|\{:\}|\(:,|,:\)")
_WOLFRAM = re.compile(r"^\s*\(\*|:=|\[\[|\w\[[^\]]*_")
_VERILOG = re.compile(r"\b(?:module|endmodule|assign|always\w*|wire|reg|logic|input|output|inout|posedge|negedge|parameter|localparam|"
                      r"genvar|generate|begin|endcase|endfunction)\b|\d+'[bhdo]|<=|^\s*`\w")
_COQ = re.compile(r"^\s*(?:Theorem|Lemma|Proof|Qed|Defined|Definition|Fixpoint|Inductive|Require|From|Section|End|Ltac|Notation|Hint|"
                  r"Variable|Hypothesis|Instance|Global|Local|Corollary|Import|Export|Record|Class)\b|\(\*|\bintros\b|\brewrite\b|"
                  r"\bdestruct\b|\bforall\b|\.\s*$")
_VLANG = re.compile(r"^\s*(?:pub\s+)?(?:fn|struct|enum|const|import|module\s+\w+\s*$|mut)\b(?!.*;)|:=|\bor\s*\{")


def shared_extension(f) -> str | None:
    """The language of a file whose extension several languages use, from the lines that the diff shows."""
    ext = os.path.splitext(f.path)[1]
    if ext.lower() not in (".m", ".v"):
        return None
    text = [l.text for l in f.added + f.removed if l.text.strip()] + \
        [t[1:] for h in f.hunks for t in h.split("\n")[1:] if t[:1] == " " and t.strip()]
    text = [t[:200] for t in text[:2000]]
    count = lambda rx: sum(1 for t in text if rx.search(t))  # noqa: E731
    if ext.lower() == ".m":
        rest, objc = {"matlab": count(_MATLAB), "other": count(_WOLFRAM) if not count(_OBJC) else 0}, count(_OBJC)
        best = max(rest, key=rest.get)
        return best if rest[best] > objc else "objc"
    rest, verilog = max(count(_COQ), count(_VLANG)), count(_VERILOG)
    return "other" if rest > verilog else "verilog"


def read_shared_extensions(files) -> None:
    """Remember the languages of this review's files for `language`, which sees only a path."""
    _SHARED.set({p: lang for f in files if (lang := shared_extension(f)) for p in (f.path, f.old_path) if p})


def language(path: str) -> str:
    base = os.path.basename(path)
    if path in (shared := _SHARED.get()):
        return shared[path]
    if base.lower() in BY_NAME:
        return BY_NAME[base.lower()]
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
TEST_SCRIPT = re.compile(r"\.(?:tcl|test|exp|tst|feature)$")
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
        or re.search(r"(?:^|/)(?:spec|test)[-_]data/", p) is not None       # v7.11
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
        # v7.11: FooTests.m, testFoo.m, alu_tb.sv, tb/ and dv/ (hardware test benches), Gherkin
        or re.search(r"^(?:test[A-Z_]\w*|(?:\w*[a-z0-9_])?(?:Tests?|_tests?))\.m$", os.path.basename(path)) is not None
        or re.search(r"(?:^|/)(?:tb_\w+|\w+_tb|testbench\w*)\.(?:v|sv|svh|vh)$|(?:^|/)(?:tb|testbench(?:es)?|dv)/.*\.(?:v|sv|svh|vh)$", p) is not None
        or p.endswith(".feature")
        # Jasmine's Specs/ folder (not React Native's `specs/NativeFoo.ts`). Not every `fooSpec.js`: `openApiSpec.js` and
        # `abTest.js` are production code
        or re.search(r"(?:^|/)Specs/.*\.[cm]?[jt]sx?$", path) is not None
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


# v7.11: text that people read, and its translations. Not the text that an agent works by: that is its program
_PROSE = re.compile(r"(?i)\.(?:mdx?|rst|adoc|asciidoc)$|(^|/)docs?/.*\.txt$")
_TRANSLATION = re.compile(r"(?i)\.lproj/.*\.(?:strings|stringsdict)$|\.xcstrings$|(^|/)values-(?:b\+)?[a-z]{2,3}(?:[-+]r?[a-z0-9]+)*/[\w-]+\.xml$|"
                          r"\.(?:po|pot|mo|xlf|xliff|arb)$|(^|/)(?:locales?|_locales|i18n|l10n|langs?|translations?)/.*\.(?:json|ya?ml|properties|resx)$")
_AGENT_TEXT = re.compile(r"(?i)(^|/)(?:agents|claude|gemini|copilot-instructions|skill|[\w-]*prompts?)\.mdx?$|"
                         r"(^|/)(?:\.claude|\.cursor|\.codex|\.agents?|\.github|prompts?|skills|agents|mdtest)/")


def is_reading(path: str) -> bool:
    """Documentation or a translation: long ones hide no defect."""
    return (_PROSE.search(path) is not None or _TRANSLATION.search(path) is not None) and not _AGENT_TEXT.search(path) and not is_test(path)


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


def asks_for_tests(path: str) -> bool:
    """Code whose change should come with a unit test. Not notebooks, hardware descriptions, shaders, assembly or batch files."""
    return language(path) in CODE_LANGS - NO_UNIT_TESTS and not path.lower().endswith(".ipynb")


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
                 "powershell", "elixir", "perl", "r", "julia", "nim", "crystal", "gdscript", "cython", "starlark", "tcl", "nix",
                 "makefile", "cmake", "meson", "m4", "qmake", "bitbake", "awk", "gherkin"}
_SLASH_COMMENT = {"javascript", "typescript", "go", "java", "kotlin", "rust", "csharp", "c", "cpp",
                  "swift", "php", "terraform", "objc", "dart", "scala", "groovy", "zig", "solidity", "vue",
                  "svelte", "fsharp", "astro", "d", "odin", "gleam", "pascal",
                  "verilog", "glsl", "hlsl", "qml", "yacc"}
# v7.2: other line-comment markers, and block comments outside the C family (start, end)
_OTHER_LINE_COMMENT = {"lua": ("--",), "haskell": ("--",), "erlang": ("%",), "clojure": (";",),
                       "elm": ("--",), "fortran": ("!",), "elisp": (";",), "racket": (";",),
                       "sql": ("--",), "matlab": ("%",), "assembly": (";", "//"), "nsis": (";", "#"), "vbscript": ("'",)}
# v7.11: a comment that takes the whole line. The same sign inside a line is something else, or only may be a comment
_WHOLE_LINE_COMMENT = {"vim": re.compile(r'"'), "batch": re.compile(r"(?i)@?\s*rem(?:\s|$)|::"), "assembly": re.compile(r"[#@*](?!\s*(?:include|define|if|else|endif)\w*\b)"),
                       "m4": re.compile(r"dnl\b"), "tex": re.compile(r"%"), "mako": re.compile(r"##"), "vbscript": re.compile(r"(?i)rem\s")}
_BLOCK_COMMENT = {"lua": ("--[[", "]]"), "haskell": ("{-", "-}"), "powershell": ("<#", "#>"),
                  "ocaml": ("(*", "*)"), "fsharp": ("(*", "*)"), "vue": ("<!--", "-->"),
                  "svelte": ("<!--", "-->"), "astro": ("<!--", "-->"), "elm": ("{-", "-}"), "d": ("/+", "+/"),
                  "pascal": ("{", "}"), "racket": ("#|", "|#"), "julia": ("#=", "=#"),
                  "sql": ("/*", "*/"), "assembly": ("/*", "*/"), "nsis": ("/*", "*/"), "matlab": ("%{", "%}"), "cmake": ("#[[", "]]"),
                  "jinja": ("{#", "#}"), "smarty": ("{*", "*}"), "liquid": ("{% comment %}", "{% endcomment %}"), "mako": ("<%doc>", "</%doc>")}


def hash_comments(lang: str) -> bool:
    """Whether `#` starts a comment. Elsewhere it is code: Swift's `#expect(...)`, C's `#import`, C#'s `#if`."""
    return lang in _HASH_COMMENT or lang in ("php", "other")


# where `#` starts a comment only after a space: `${TAG#v}` and `$#` are code
_SPACED_HASH = {"shell", "makefile", "m4", "bitbake", "cmake"}


def _strip_inline_comment(text: str, markers: tuple[str, ...], spaced: bool = False) -> str:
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
                if text.startswith(m, i) and not (spaced and i and text[i - 1] not in " \t;"):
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
        if not in_doc and lang in _WHOLE_LINE_COMMENT and _WHOLE_LINE_COMMENT[lang].match(s) and not (lang == "matlab" and s == "%{"):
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
        if block and (in_doc == block[1] or (not in_doc and s.startswith(block[0])
                                                     and (lang != "matlab" or s == "%{"))):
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
        out.append(_strip_inline_comment(t, markers, lang in _SPACED_HASH) if markers else t)
    return out


_PYTHON_CODE = re.compile(r"^\s*(?:@\w|(?:async\s+)?def\s|class\s+\w+.*:|import\s|from\s+\S+\s+import\b|return\b|raise\b|"
                          r"(?:if|for|while|with|try|else|elif|except)\b.*:\s*$|(?:await\s+)?[\w.]+\(|"
                          r"[\w.\[\]\"',][\w.\[\]\"', ]*(?::[\w.\[\], |]+)?[-+*/|&]?=[^=]|[)\]}])")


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
    return sum(1 for l in read_lines(f) if not is_moved(l.text, moved))


def read_lines(f, side: str = "+") -> list:
    """The changed lines somebody has to read: of a notebook only its code, not its outputs and metadata."""
    lines = f.added if side == "+" else f.removed
    if not f.path.lower().endswith(".ipynb"):
        return lines
    return [l for l in lines if l.text.strip() and not l.text.lstrip().startswith("#")]
