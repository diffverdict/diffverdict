"""Risk pillar: how dangerous is it to merge this change, independent of how well it is written?

Looks at blast radius (size, spread), sensitive surfaces (auth, payments, crypto), operational
surfaces (migrations, CI, infrastructure, dependencies) and reversibility.
"""
from __future__ import annotations

import re

from .. import context as ctx
from .. import langs, path_rules
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

DESTRUCTIVE_SQL = re.compile(r"(?i)\b(drop\s+(table|column|database)|truncate\s+table?|"
                             r"alter\s+table\s+\S+\s+drop\s+(?!(?:index|constraint|foreign|check|default)\b)|remove_column|drop_table|op\.drop_(table|column))")


# v7.10: TypeScript and Knex spell it `export async function down(`, `async down(queryRunner`, `exports.down = `
_FN = r"\s*(?:(?:export|public|private|protected|static|async|override|final)\s+)*(?:def\s+(?:self\.)?|function\s+|fun\s+|func\s+|exports\.)?"
DOWN = re.compile(r"(?!.*;\s*$)" + _FN + r"(?:downgrade|down|rollback|safeDown)\b\s*(?:\(|$|[=:](?!\s*(?i:true|false|none|null|bool\w*|\d|['\"])))")
UP = re.compile(_FN + r"(?:up|upgrade|change|safeUp)\b\s*(?:\(|=|$|:)|\s*(?:def|(?:export\s+)?(?:async\s+)?function|public\s+function)\s+\w+")
# substrings on purpose: `pytest`, `jest`, `eslint`, `npm run typecheck` are all check steps
CI_CHECK = re.compile(r"(?i)test|lint|check|scan|audit|verify|codeql|diffverdict|semgrep|coverage|security|"
                      r"sast|trivy|gitleaks|jest|vitest|clippy|vet\b")
# workflow keys that change when, where or with what rights a job runs: never a "small" edit
CI_CONTROL = re.compile(r"(?i)^\s*-?\s*(if|needs|continue-on-error|permissions|runs-on|environment|branches|"
                        r"branches-ignore|secrets|persist-credentials|contents|id-token|pull-requests|on)\s*:|"
                        r"pull_request_target|workflow_run|always\(\)")
GUARD = re.compile(r"^\s*(raise\s+(ValueError|PermissionError|PermissionDenied|ValidationError|Forbidden|"
                   r"Unauthorized|HTTPException|BadRequest)\w*|throw\s+new\s+\w*(Validation|Argument|Permission|"
                   r"Forbidden|Unauthorized|Security|IllegalArgument)\w*|abort\(\s*4\d\d|return\s+.*\b(400|401|403)\b|"
                   r"assert_authorized|check_permission|require_(auth|login|role)|@login_required|@requires_auth)")


# v6: language-agnostic vocabulary of *security controls*. Learned from the advisory backtest:
# most real vulnerabilities are a missing check (authorization, path confinement, size limits,
# escaping, signature verification), so the diff signal is "a control went away", not "a sink appeared".
CONTROL = re.compile(
    r"(?i)(\bauthori[sz]e|\bpermission|\bhas_?perm|\bhas_?role|\bis_?(admin|staff|superuser|owner|allowed|authenticated)\b"
    r"|@PreAuthorize|@Secured|@RolesAllowed|\bGate::|->authorize\(|\bcan\?|\.can\(|\bcheck_?(access|owner|perm)"
    r"|\bensure_?(owner|access|admin)|\b(tenant|org(anization)?|owner|user)_?id\s*(==|!=|===|!==)"
    r"|\bfilepath\.(Clean|Rel)\b|\bpath\.(normalize|resolve)\(|\brealpath\(|\bos\.path\.(abspath|realpath|commonpath)"
    r"|\bsafe_?join\b|\bsecure_filename\b|['\"`]\.\.[/\\]{0,2}['\"`]|\bstarts_?with\(\s*\w*(root|base|dir|prefix)"
    r"|\bescape\w*\(|\bsanitiz|\bhtmlspecialchars|\bhtmlentities|\bDOMPurify|\bbleach\.|\bquote(_ident|_literal)?\("
    r"|\bmax_?(size|length|len|bytes|depth|count|items|body)\b|\bMaxBytesReader|(?<!clippy::)\b(too[ _](large|many|long|deep))"
    r"|\bverify\w*\(|\bvalidat\w*\(|(?:verif|valid|check|compar)\w*\W.{0,40}\bsignature\b|\bsignature\b.{0,40}(?:verif|valid|mismatch)|\bsignature\w*\s*(?:[!=]==?|is\s+not\b)|[!=]==?\s*[\w.]{0,40}signature\b"
    r"|\b(?:contains|includes|index_?of|index|has_?prefix|starts_?with|match|test|find)\w*\([^)]{0,80}?['\"`/][^'\"`]{0,40}\.\.[^'\"`]{0,40}['\"`/]|['\"][^'\"]{0,40}\.\.[^'\"]{0,40}['\"]\s+in\b"
    r"|\bhmac\b|\bcompare_digest|\btimingSafeEqual|\bconstant_?time"
    r"|\bcsrf|\bnonce\b|\bexpir(y|es|ed|ation)\b|\bdeny\b|\bforbidden\b|\bunauthori[sz]ed\b|\breject\w*\((?!\s*(?:e|ex|err|error|reason|\w*(?:Err|Error|Reason))\b)"
    r"|\[\s*['\"]--['\"]|,\s*['\"]--['\"]\s*,)")


# v7.10: bringing a name into the file checks nothing: `import { x } from '../emoji/html'`, `use crate::auth::Session;`
IMPORTS = re.compile(r"^\s*(?:import\b(?!\s*\()|from\s+\S+\s+import\b|(?:pub\s+)?use\s+[\w\\]|using\s+\w[\w.= ]*;|#\s*include\b|"
                     r"export\s+(?:\*|\{[^}]*\}|type\s+\{[^}]*\})\s+from\b|\}?\s*from\s+['\"]|(?:const|let|var)\s.*=\s*require\(|require_relative\b|"
                     r"package\s|namespace\s)")

# v7.10: a path built from the file's own place (`path.resolve(__dirname, '../public')`) keeps nobody out
FIXED_PATH = re.compile(r"""\bpath\.(?:resolve|normalize)\(\s*(?:(?:__dirname|__filename|dirname|import\.meta\.\w+|process\.cwd\(\)|"""
                        r"""'[^']*'|"[^"]*")\s*(?:,\s*|(?=\))))+\)""")


LOGS = re.compile(r"^\s*(?:console\.\w+|print(?:ln|f)?!?|(?:self\.|this\.)?_?log(?:ger|ging)?\.\w+|Log\.\w+|fmt\.Print\w*|puts|dbg!)\s*\(.*\)\s*;?\s*$", re.I)


def _is_control(code: str) -> bool:
    """Whether a line, without its comments, checks or limits something."""
    return IMPORTS.search(code) is None and CONTROL.search(FIXED_PATH.sub("", code)) is not None


# v7.5: a line that only pins a version (`version = "~> 6.0"`, `required_version`, `?ref=v1.2.3`, a
# metadata.yaml `version:`). Release PRs in Terraform module repos bump these in every module, which put
# modules/auth/versions.tf and modules/kms/versions.tf under RISK-SENSITIVE.
VERSION_PIN = re.compile(r"""(?i)^\s*-?\s*["']?(version|required_version|ref|tag|rev)["']?\s*[:=]|"""
                         r"""^\s*source\s*=\s*"[^"]*\?ref=[^"]*"\s*$|^\s*[}\]{\[]*\s*$""")
# v7.6: Hibernate / JPA rebuilding the schema when the application starts. `create` and `create-drop` empty the
# database, so they belong in test and local profiles only.
_DDL_KEY = (r"(ddl[-_]?auto|hbm2ddl[._]auto|schema-generation\.database\.action|"
            r"hibernate-orm\.(?:database\.generation|schema-management\.strategy))")
_DDL_VALUE = r"(create-drop|create|drop-and-create)"
DDL_REBUILD = re.compile(rf"""(?i){_DDL_KEY}["']?\s*(?:[:=>]|value\s*[=:])\s*["']?(?:\$\{{[^}}:]*:-?)?{_DDL_VALUE}"""
                         r"""(?=["'\s}<;,)#\]]|$)""")
# in code only a key/value pair counts: `put("hibernate.hbm2ddl.auto", "create")`, not a message about it
DDL_REBUILD_CODE = re.compile(rf"""(?i){_DDL_KEY}["']?\s*,\s*["']{_DDL_VALUE}["']""")
DDL_FILE = re.compile(r"(?i)\.(ya?ml|properties|xml|java|kt|groovy|env)$|(^|/)\.env[.\w-]*$|(^|/)Dockerfile[.\w-]*$")
LOCAL_COMPOSE = re.compile(r"(?i)(^|/)(docker-)?compose(\.override)?\.ya?ml$")
_THROWAWAY = r"(dev|develop|development|local|test|tests|testing|it|e2e|ci|h2|demo|sample|example)"
_LIVE = r"(prod|production|live|staging)"
DDL_THROWAWAY_FILE = re.compile(rf"(?i)[-_.]{_THROWAWAY}(\.\w+)?$")
DDL_THROWAWAY_DIR = re.compile(rf"(?i)(^|/){_THROWAWAY}/")
DDL_LIVE_FILE = re.compile(rf"(?i)[-_.]{_LIVE}(\.\w+)?$")
NOT_LIVE = re.compile(rf"(?i)\b(non|not|no)[-_ ]?{_LIVE}\b|!")
SPRING_PROFILE = re.compile(r"(?i)^\s*(?:spring\.config\.activate\.)?(?:on-profile|(?:spring\.)?profiles)\s*[:=]\s*(\S.*)$")
IN_MEMORY_DB = re.compile(r"(?i)jdbc:(h2:mem|hsqldb:mem|derby:memory)")
TF_BLOCK = re.compile(r'^\s*(resource|variable|output)\s+"([^"]+)"(?:\s+"([^"]+)")?')
TF_BREAKING_TITLE = re.compile(r"(?i)^\s*\w+(\([^)]*\))?!:|\bbreaking\b")


def _version_only(f) -> bool:
    """Every changed line of the file only pins a version (or is a lone bracket)."""
    lines = [l.text for l in f.added + f.removed if l.text.strip() and not l.text.strip().startswith(("#", "//"))]
    if not lines or not all(VERSION_PIN.search(t) for t in lines):
        return False
    # a module source may change its ?ref=, not its host or repository
    repo = lambda ls: sorted(re.sub(r"\?ref=[^\"]*", "", t).strip() for t in ls if re.match(r"\s*source\s*=", t))
    return repo(l.text for l in f.added) == repo(l.text for l in f.removed)


def _count_to_for_each(hunks: list[str]) -> list[str | None]:
    """v7.5: resources whose `count` is replaced by `for_each` in place (same resource, header kept), read from
    the raw hunks with their context. A deleted resource or a `for_each` inside a `dynamic` block is not one.
    Returns the addresses, or None when the resource header lies outside the hunk."""
    found: list[str | None] = []
    for h in hunks:
        addr: str | None = None
        deleted = False
        dyn_indent = None
        counts: set = set()
        eaches: set = set()
        for raw in h.splitlines()[1:]:
            sign, t = raw[:1], raw[1:]
            m = re.match(r'\s*resource\s+"([^"]+)"\s+"([^"]+)"', t)
            if m:
                addr, deleted, dyn_indent = f"{m.group(1)}.{m.group(2)}", sign == "-", None
                continue
            if sign == "-" or deleted:
                if sign == "-" and re.match(r"\s*count\s*=", t):
                    if not deleted:
                        counts.add(addr)
                continue
            ind = len(t) - len(t.lstrip())
            if dyn_indent is not None and t.strip() == "}" and ind <= dyn_indent:
                dyn_indent = None
            elif re.match(r'\s*dynamic\s+"', t):
                dyn_indent = ind
            elif sign == "+" and dyn_indent is None and re.match(r"\s*for_each\s*=", t):
                eaches.add(addr)
        found += [a for a in counts if a in eaches]
    return found


def _code_changed(f, moved: set[str], kept: set[str] = frozenset()) -> bool:
    """Does the file change code, not just comments, docblocks, whitespace or moved lines?

    `moved` is what the PR removes and `kept` what it adds: up to v7.10 removed lines were looked up among the removed
    ones, so a PR that only deleted an access check changed nothing."""
    if not ctx.is_code(f.path) and ctx.language(f.path) not in {"yaml", "json", "toml", "xml", "terraform"}:
        return True     # unknown formats: assume it matters
    added = [t for t, l in zip(ctx.changed_code(f), f.added)
             if t.strip() and not ctx.is_moved(l.text, moved)]
    removed = [t for t, l in zip(ctx.changed_code(f, "-"), f.removed)
               if t.strip() and not ctx.is_moved(l.text, kept)]
    if not added and all(LOGS.search(t) or IMPORTS.search(t) or not re.search(r"\w", t) for t in removed):
        return False            # only logging and unused imports are gone
    if added and removed and all(IMPORTS.search(t) for t in added + removed):
        return _imported(added) != _imported(removed)       # the same names from another folder or package
    return bool(added or removed)


def _imported(lines: list[str]) -> list[str]:
    """The names that import lines bring in and where from. Within the project only the last part of a path counts:
    `./session` and `../auth/session` are the same, `jsonwebtoken` and `./stubs/jsonwebtoken` are not."""
    names: list[str] = []
    for t in lines:
        source = re.search(r"(?:\bfrom\s+|\brequire\(\s*)['\"]?([^'\";\s)]+)", t)
        if not source:
            names.append(t.strip())     # Java, C#, PHP, Rust: the whole path is the name
            continue
        where = re.sub(r"\.(?:[cm]?[jt]sx?|vue|svelte|astro|json|dart)$", "", source.group(1))
        names.append("./" + re.split(r"[/.]", where.rstrip("/."))[-1] if re.match(r"[.~]|@/", where) else where)
        m = re.match(r"\s*import\s+(?:type\s+)?(.+?)\s+from\s|\s*from\s+\S+\s+import\s+(.+)|.*?(\w+)\W*$", t)
        names += re.findall(r"\w+", next((g for g in m.groups() if g), "")) if m else [t]
    return sorted(names)


def _churn(f) -> int:
    return len(ctx.read_lines(f)) + len(ctx.read_lines(f, "-"))


class RiskPillar(Pillar):
    name = "risk"
    title = "Risk & Blast Radius"
    default_weight = 0.20

    def analyze(self, pr: PullRequest) -> PillarResult:
        c = self.config
        F = []
        files = [f for f in pr.files]
        # v2: generated files and lockfiles don't add review burden; tests count half
        reviewed = [f for f in files if not ctx.is_generated(f.path)]
        moved = ctx.moved_lines(files)

        def size(some) -> int:
            n = round(sum(_churn(f) * (0.5 if ctx.is_test(f.path) else 1.0) for f in some))
            # v6: a moved line appears once as removed and once as added; reviewing a move is cheap
            return max(0, n - round(1.5 * sum(1 for f in some for l in ctx.read_lines(f) if ctx.is_moved(l.text, moved))))
        churn = size(reviewed)
        generated_churn = sum(f.churn for f in files if ctx.is_generated(f.path))

        size_med, size_high = c.get("size_medium", 400), c.get("size_high", 1000)
        # v7.11: of 91 very large commits that only their documentation or translations made large, 1 needed a fix later
        if churn > size_med and (rest := size([f for f in reviewed if not ctx.is_reading(f.path)])) <= size_med:
            F.append(self.finding("RISK-SIZE", Severity.LOW, f"Large change ({churn} lines), mostly documentation or "
                                  f"translations: {rest} lines are anything else."))
        elif churn > size_high:
            F.append(self.finding("RISK-SIZE", Severity.HIGH,
                                  f"Very large change ({churn} lines). Large PRs hide defects; split it.",
                                  suggestion="Split into reviewable PRs under ~400 lines."))
        elif churn > size_med:
            F.append(self.finding("RISK-SIZE", Severity.MEDIUM, f"Large change ({churn} lines)."))
        elif churn > c.get("size_low", 200):
            # v6: review effectiveness drops past ~200-400 lines (SmartBear/Cisco); size is the strongest
            # single defect predictor in JIT research, so it should move the score a little earlier
            F.append(self.finding("RISK-SIZE", Severity.LOW, f"Moderately large change ({churn} lines).",
                                  suggestion="Fine if it is about one thing. If it holds two topics, split them."))

        # v7: spread is about *production* code. In the git backtest (3,671 commits, B-SZZ labels) a high
        # RISK-SPREAD was troubled less often than the base rate (lift 0.67): the hits were test-suite
        # migrations, changelogs, docblock fixes and lint sweeps touching 40+ files with 2-4 lines each.
        nfiles = len(reviewed)
        prod = [f for f in reviewed if ctx.is_code(f.path) and not ctx.is_test(f.path) and not ctx.is_docs(f.path)]
        prod_churn = sum(ctx.new_line_count(f, moved) + len(ctx.read_lines(f, "-")) for f in prod)
        mechanical = bool(prod) and prod_churn / len(prod) < c.get("mechanical_lines_per_file", 5)
        if len(prod) > c.get("files_high", 40) and not mechanical:
            F.append(self.finding("RISK-SPREAD", Severity.HIGH, f"Touches {len(prod)} production files."))
        elif nfiles > c.get("files_medium", 15):
            what = ("a few lines in each of " if mechanical else "") + f"{nfiles} files" + \
                (f" ({len(prod)} production)" if len(prod) != nfiles else "")
            F.append(self.finding("RISK-SPREAD", Severity.MEDIUM, f"Touches {what}."))

        # v7: only a change to sensitive *code* needs a security reviewer: not its tests, docs, or
        # comment/docblock-only edits (94 REVIEWs at lift 0.57 in the git backtest, mostly those)
        areas: dict[str, str] = {}
        kept = ctx.added_lines(files)
        for f in files:
            a = ctx.touches_sensitive_area(f)
            if not a or a in areas or ctx.is_test(f.path) or ctx.is_docs(f.path) or not _code_changed(f, moved, kept):
                continue
            if ctx.is_infra(f.path) and (ctx.is_example(f.path) or _version_only(f)):
                continue    # v7.5: a sample configuration, or a version bump inside a sensitive-sounding module
            areas[a] = f.path
        for area, path in areas.items():
            F.append(self.finding("RISK-SENSITIVE", Severity.HIGH,
                                  f"Modifies a sensitive area: {area}.", file=path,
                                  suggestion="Require a code owner / security reviewer."))

        ci_small = all(f.churn <= c.get("ci_small_lines", 6) and not any(CI_CHECK.search(l.text) for l in f.removed)
                       and not any(CI_CONTROL.search(l.text) for l in f.added + f.removed)
                       for f in pr.files if ctx.is_ci(f.path))
        infra_light = lambda f: ctx.is_example(f.path) or _version_only(f)     # noqa: E731
        all_infra_light = all(infra_light(f) for f in pr.files
                              if ctx.is_infra(f.path) and not ctx.is_ci(f.path) and not ctx.is_generated(f.path))
        for f in files:
            if ctx.changes_schema(f):
                F.append(self.finding("RISK-MIGRATION", Severity.MEDIUM, "Database migration included.",
                                      file=f.path, suggestion="Confirm it is backward compatible and reversible."))
                in_down = False
                for ln in f.added:
                    # v3: a drop inside downgrade()/down() is the expected rollback, not data loss on deploy
                    if ctx.is_code(f.path) and DOWN.match(ln.text):      # not the `rollback:` of a changelog in YAML
                        in_down = True
                    elif UP.match(ln.text):
                        in_down = False
                    if not in_down and DESTRUCTIVE_SQL.search(ln.text):
                        F.append(self.finding("RISK-DESTRUCTIVE-MIGRATION", Severity.HIGH,
                                              "Destructive schema change (data loss on deploy).",
                                              file=f.path, line=ln.number, evidence=ln.text.strip()[:160],
                                              suggestion="Use expand/contract: deprecate first, drop later."))
                        break
            if ctx.is_ci(f.path):
                # v7.1: medium on every workflow edit had outcome lift 0.16 over 78 scored PRs in the top-200
                # replay (runner and version bumps). A small edit that removes no check step is low;
                # dangerous workflow content has its own SEC-GHA-* rules.
                # decided for the whole PR: mixing LOW and MEDIUM hits of one rule restarts the repeat
                # decay in score_findings and can score a PR *lower* than all-MEDIUM (react#36752)
                small = ci_small
                F.append(self.finding("RISK-CI", Severity.LOW if small else Severity.MEDIUM,
                                      "Small CI/CD pipeline edit." if small else "CI/CD pipeline modified.",
                                      file=f.path))
            elif ctx.is_infra(f.path) and not ctx.is_generated(f.path):
                # v7.5: sample configurations and version pins are not what gets deployed by this change.
                # Decided for the whole PR like RISK-CI: when real definitions change too, the light files
                # add nothing (a LOW among MEDIUMs would restart the repeat decay and lower the score)
                if not infra_light(f):
                    F.append(self.finding("RISK-INFRA", Severity.MEDIUM, "Infrastructure definition modified.",
                                          file=f.path))
                elif all_infra_light:
                    F.append(self.finding("RISK-INFRA", Severity.LOW,
                                          "Infrastructure example or version pin modified.", file=f.path))
            if ctx.is_manifest(f.path):
                F.append(self.finding("RISK-DEPS", Severity.LOW, "Dependency manifest changed.", file=f.path,
                                      suggestion="Check licences and advisories for new packages."))

        # v3: guard clauses (validation / authorization checks) removed without replacement
        removed_guards = added_guards = 0
        guard_file = None
        for f in files:
            if not ctx.is_code(f.path) or ctx.is_test(f.path) or f.status == "deleted":
                continue
            r = sum(1 for l in f.removed if GUARD.search(l.text))
            a = sum(1 for l in f.added if GUARD.search(l.text))
            if r > a and guard_file is None:
                guard_file = f.path
            removed_guards += r
            added_guards += a
        if removed_guards - added_guards >= 1:
            n = removed_guards - added_guards
            F.append(self.finding("RISK-GUARD-REMOVED", Severity.HIGH,
                                  f"{n} validation/authorization guard(s) removed without replacement.",
                                  file=guard_file,
                                  suggestion="Confirm the check moved elsewhere, or add a test proving it's unnecessary."))

        F.extend(self._schema_rebuild(files))
        F.extend(self._terraform(pr))
        F.extend(self._controls_removed(files))
        F.extend(self._diffusion(reviewed, moved))
        F.extend(self._intent(pr))

        deleted = [f for f in files if f.status == "deleted"]
        if len(deleted) > 5:
            F.append(self.finding("RISK-DELETIONS", Severity.MEDIUM, f"Deletes {len(deleted)} files."))

        tops = {f.path.split("/")[0] for f in files if "/" in f.path}
        if len(tops) > 4:
            F.append(self.finding("RISK-MIXED", Severity.LOW,
                                  f"Spans {len(tops)} top-level areas ({', '.join(sorted(tops))}); "
                                  "possibly mixed concerns."))

        F.extend(langs.findings(self, pr))
        F.extend(self._paths(pr))
        res = self.result(F, "", churn=churn, files=nfiles, sensitive_areas=list(areas),
                          generated_churn=generated_churn)
        res.metrics["risk_level"] = risk_level(res.score)
        res.summary = f"Risk level {res.metrics['risk_level'].upper()} ({churn} lines over {nfiles} files)."
        return res


    def _schema_rebuild(self, files):
        """v7.6: a setting that drops and recreates the database each time the application starts."""
        out = []
        for f in files:
            if not DDL_FILE.search(f.path) or ctx.is_test(f.path) or ctx.is_docs(f.path) or f.status == "deleted":
                continue
            code_file = ctx.is_code(f.path) and not f.path.lower().endswith((".yml", ".yaml", ".xml"))
            # below src/main/ a directory is a package (`com.example.demo`, `it.acme`), not an environment
            where = f.path.partition("src/main/")[0] if "src/main/" in f.path else f.path
            live_file = not code_file and bool(DDL_LIVE_FILE.search(f.path) or ctx.LIVE_ENV.search(where))
            if not live_file and (DDL_THROWAWAY_FILE.search(f.path) or DDL_THROWAWAY_DIR.search(where)
                                  or ctx.is_example(where) or LOCAL_COMPOSE.search(f.path)):
                continue
            view = langs.FileView(f, ctx.language(f.path), False, None)
            for hunk in view.new_hunks:
                for i, l in enumerate(hunk):
                    text = l.text if code_file else l.raw
                    if l.kind != "+" or text.lstrip().startswith(("#", "!", "<!--")) \
                            or (f.path.lower().endswith(".xml") and "<" not in text):
                        continue
                    if i and re.match(r"\s*value:", text):                 # Kubernetes `name:` / `value:` pair
                        text = hunk[i - 1].raw.rstrip() + " " + text.strip()
                    m = (DDL_REBUILD_CODE if code_file else DDL_REBUILD).search(text)
                    if not m:
                        continue
                    profile = _profile_at(hunk, i)
                    named_live = re.search(rf"(?i)\b{_LIVE}\b", profile) and not NOT_LIVE.search(profile)
                    if (not named_live and re.search(rf"(?i)(?<!!)\b{_THROWAWAY}\b", profile)) \
                            or any(IN_MEMORY_DB.search(x.raw) for x in hunk):
                        continue
                    live = bool(live_file or named_live)
                    out.append(self.finding(
                        "RISK-SCHEMA-REBUILD", Severity.CRITICAL if live else Severity.HIGH,
                        f"`{m.group(1)}` = `{m.group(2)}` drops and recreates the tables every time the application "
                        f"starts{', and this is a live environment' if live else ''}: all data is lost.",
                        file=f.path, line=l.number, evidence=l.raw.strip()[:160], blocking=live,
                        suggestion="Use `validate` or `none` and change the schema with migrations (Flyway, "
                                   "Liquibase). Keep `create` for test and local profiles."))
        return out

    def _controls_removed(self, files):
        """v6: security-control lines deleted without an equivalent added anywhere in the PR."""
        prod = [f for f in files if ctx.is_code(f.path) and not ctx.is_test(f.path)
                and not ctx.is_generated(f.path) and f.status != "deleted"]
        src_add = sum(len(ctx.read_lines(f)) for f in prod)
        src_del = sum(len(ctx.read_lines(f, "-")) for f in prod)
        if not prod or src_del > 4 * max(src_add, 1) + 20:   # mostly a deletion / feature removal
            return []
        def norm(t):
            return re.sub(r"\s+", "", t)
        added = {norm(l.text) for f in prod for l in f.added}
        removed, first = 0, None
        for f in prod:
            masked = ctx.changed_code(f, "-")
            for l, m in zip(f.removed, masked):
                if _is_control(m) and norm(l.text) not in added:
                    removed += 1
                    first = first or (f, l)
        added_ctrl = sum(1 for f in prod for t in ctx.changed_code(f)
                         if _is_control(t))
        net = removed - added_ctrl
        if net < 1 or first is None:
            return []
        f, l = first
        sensitive = bool(ctx.sensitive_area(f.path))
        sev = Severity.HIGH if net >= 2 or sensitive else Severity.MEDIUM
        return [self.finding("RISK-CONTROL-REMOVED", sev,
                             f"{net} security-control line(s) removed (authorization, validation, path confinement, "
                             "escaping or limits), and the added lines hold fewer such checks.",
                             file=f.path, line=l.number, evidence=l.text.strip()[:160],
                             suggestion="Confirm the check moved elsewhere or is no longer needed; add a test.")]


    def _diffusion(self, reviewed, moved):
        """v6 (Kamei et al. JIT features): a change spread evenly over many files is hard to review.

        H = -sum(p_i * log2 p_i) / log2(NF), p_i = share of the new churn in file i (moved lines excluded).
        """
        import math
        churns = [(f.path, ctx.new_line_count(f, moved) + len(ctx.read_lines(f, "-"))) for f in reviewed
                  if not ctx.is_test(f.path) and not ctx.is_docs(f.path)]
        churns = [(p, c) for p, c in churns if c > 0]
        total = sum(c for _, c in churns)
        nf = len(churns)
        if nf < 5 or total < 150:
            return []
        h = -sum(c / total * math.log2(c / total) for _, c in churns) / math.log2(nf)
        nd = len({p.rsplit("/", 1)[0] if "/" in p else "." for p, _ in churns})
        if h > 0.85 and nd >= 3:
            return [self.finding("RISK-SCATTER", Severity.MEDIUM,
                                 f"Change spread evenly across {nf} files in {nd} directories (entropy {h:.2f}); "
                                 "scattered changes are more defect-prone and hard to review.",
                                 suggestion="Split by component, or point reviewers at the core change.",
                                 confidence="medium")]
        return []

    def _terraform(self, pr):
        """v7.5: what Terraform module reviewers push back on and a diff can show. A resource renamed without a
        `moved` block is destroyed and recreated on the next apply (a database, a cluster); a removed input
        or output breaks every caller of the module. "Breaking change" was the most frequent concern in
        the Terraform backtest after style nits."""
        out = []
        rem: dict[tuple, tuple] = {}     # (dir, kind, type, name) -> (path, attribute keys of the block)
        add: dict[tuple, tuple] = {}
        moved_from: set[str] = set()
        moved_to: set[str] = set()       # `moved { to = }` and `import { to = }` both keep the resource
        moved_indexed: set[str] = set()  # `from = x.y[0]`: an instance moved from a count index
        count_to_each: list[tuple] = []  # (path, address or None when the header is outside the hunk)
        for f in pr.files:
            if ctx.language(f.path) != "terraform" or ctx.is_test(f.path) or ctx.is_example(f.path) \
                    or ctx.is_generated(f.path) or "wrappers/" in f.path or not f.path.endswith((".tf", ".tofu")):
                continue
            d = f.path.rsplit("/", 1)[0] if "/" in f.path else ""
            for lines, into in ((f.removed, rem), (f.added, add)):
                for i, l in enumerate(lines):
                    m = TF_BLOCK.match(l.text)
                    if m:
                        keys = set()
                        for x in lines[i + 1:]:
                            if TF_BLOCK.match(x.text) or x.text.startswith("}"):
                                break
                            k = re.match(r"\s*(\w+)\s*=", x.text)
                            if k:
                                keys.add(k.group(1))
                        into[(d,) + m.groups()] = (f.path, keys)
            for l in f.added:
                mf = re.match(r"\s*(from|to)\s*=\s*([\w.\[\]\"\-]+)", l.text)
                if mf:
                    base = re.sub(r"\[.*", "", mf.group(2))
                    (moved_from if mf.group(1) == "from" else moved_to).add(base)
                    if mf.group(1) == "from" and "[" in mf.group(2):
                        moved_indexed.add(base)
            count_to_each += [(f.path, a) for a in _count_to_for_each(f.hunks)]
        declared = bool(TF_BREAKING_TITLE.search(pr.title))
        gone = {k: v for k, v in rem.items() if k not in add}
        new = {k: v for k, v in add.items() if k not in rem}
        for (d, kind, typ, name), (path, keys) in sorted(gone.items()):
            if kind != "resource" or f"{typ}.{name}" in moved_from:
                continue
            # a rename: the only resource of this type gone from the file, the only one added to it, with
            # (nearly) the same attributes. Retiring one bucket and adding another elsewhere is not a rename.
            olds = [k for k, v in gone.items() if k[1:3] == ("resource", typ) and v[0] == path]
            news = [(k, v) for k, v in new.items() if k[1:3] == ("resource", typ) and v[0] == path]
            if len(olds) != 1 or len(news) != 1:
                continue
            (_, _, _, twin), (_, nkeys) = news[0]
            similar = (not keys and not nkeys) or (keys and nkeys and len(keys & nkeys) / len(keys | nkeys) >= 0.5)
            if similar and f"{typ}.{twin}" not in moved_to:
                out.append(self.finding(
                    "RISK-TF-ADDRESS", Severity.MEDIUM if declared else Severity.HIGH,
                    f"`{typ}.{name}` is renamed to `{typ}.{twin}` without a `moved` block: Terraform will destroy "
                    "and recreate it.", file=path, confidence="medium",
                    suggestion=f"Add `moved {{ from = {typ}.{name}  to = {typ}.{twin} }}`."))
                break
        # each conversion needs indexed `moved` blocks for its own resource; when the resource header is outside
        # the diff its address is unknown, and any indexed `moved` block is taken as covering it
        uncovered = [(path, a) for path, a in count_to_each
                     if not (a in moved_indexed if a else moved_indexed)]
        if uncovered and not out:
            path, a = uncovered[0]
            out.append(self.finding(
                "RISK-TF-ADDRESS", Severity.MEDIUM if declared else Severity.HIGH,
                f"`count` replaced by `for_each`{f' on `{a}`' if a else ''} without `moved` blocks: every instance "
                "changes address (index → key) and is destroyed and recreated.", file=path, confidence="medium",
                suggestion='Add a `moved { from = x.y[0]  to = x.y["key"] }` block per instance.'))
        if not declared:
            names = sorted({(kind, typ) for (d, kind, typ, name) in gone if kind in {"variable", "output"}
                            and not any(k[0] == d and k[1] == kind and k[2] == typ for k in add)})
            if names:
                what = ", ".join(f"{k} `{t}`" for k, t in names[:4]) + (" ..." if len(names) > 4 else "")
                out.append(self.finding(
                    "RISK-TF-INTERFACE", Severity.MEDIUM,
                    f"Removes module {what}: callers that set or read it will fail to plan.",
                    file=next(v[0] for k, v in gone.items() if (k[1], k[2]) == names[0]),
                    suggestion="Keep it (deprecated) for a release, or mark the PR as a breaking change (`feat!:`)."))
        return out

    def _paths(self, pr):
        """v7.8: what a person wrote down as paths (path_rules.py): pairs that change together, and the limits of a task."""
        out = []
        for pair, hits in path_rules.missing_partners(pr.extras.get("together"), pr):
            review = pair.get("mode") == "review"
            names, expect = ", ".join(hits[:3]), " or ".join(pair["expect"][:3])
            note = " ".join(pair.get("message", "").split()).rstrip(".")
            out.append(self.finding(
                "RISK-TOGETHER", Severity.HIGH if review else Severity.LOW,
                f"{names}{f' and {len(hits) - 3} more' if len(hits) > 3 else ''} changed, but nothing in {expect} did."
                + (f" {note}." if note else ""), file=hits[0], mode="enforce" if review else "advisory",
                suggestion=f"Update {expect} as well, or say in the PR why it stays as it is. The pair is a [[together]] "
                           "entry of the configuration."))
        if away := pr.extras.get("outside"):
            out.append(self.finding(
                "RISK-OUT-OF-SCOPE", Severity.HIGH,
                f"{len(away)} changed file{'s are' if len(away) > 1 else ' is'} outside the paths allowed for this task: "
                + ", ".join(away[:10]) + (f" and {len(away) - 10} more" if len(away) > 10 else "") + "."))
        return out

    def _intent(self, pr):
        """v6: re-landing a reverted change deserves a look at what was fixed in between."""
        if re.match(r"(?i)^\s*(\[?\w+\]?\s*:?\s*)?(reland|re-land|reapply|re-apply|roll forward)\b", pr.title):
            return [self.finding("RISK-RELAND", Severity.MEDIUM,
                                 "Re-applies a previously reverted change; confirm the root cause is fixed.",
                                 suggestion="Link the revert and describe what changed since.")]
        return []


def is_revert(pr) -> bool:
    return bool(re.match(r"(?i)^\s*revert\b", pr.title) or re.search(r"This reverts commit [0-9a-f]{7,40}",
                                                                       pr.description))


def risk_level(score: float) -> str:
    if score >= 85:
        return "low"
    if score >= 65:
        return "medium"
    if score >= 40:
        return "high"
    return "critical"


def _profile_at(hunk, i: int) -> str:
    """The Spring or Quarkus profile that line `i` belongs to, as far as the hunk shows it: a `%dev.` prefix, or
    `on-profile:` in the same `---` document."""
    m = re.match(r"\s*%([\w,-]+)\.", hunk[i].raw)
    if m:
        return m.group(1)
    lo = next((n for n in range(i, -1, -1) if re.match(r"(#?---)\s*$", hunk[n].raw)), -1)
    hi = next((n for n in range(i, len(hunk)) if re.match(r"(#?---)\s*$", hunk[n].raw)), len(hunk))
    return next((m.group(1) for l in hunk[lo + 1:hi] if (m := SPRING_PROFILE.match(re.sub(r"\s#.*", "", l.raw)))), "")
