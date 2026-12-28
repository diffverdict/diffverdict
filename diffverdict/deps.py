"""Dependency changes: what a pull request adds to manifests and lockfiles, and what's wrong with it.

Code rules can't see a malicious package: the change is one line in a lockfile. This module reads the added
lines of manifests and lockfiles (npm, PyPI, Go, crates.io, RubyGems, Packagist) and checks them:

* offline, always (deterministic): npm install scripts added to package.json, dependencies fetched from git
  or a URL instead of a registry, a pip `--extra-index-url` (dependency confusion), and new direct
  dependencies one typo away from a popular package (low confidence: a human confirms);
* online, opt-in (`[pillars.security] osv = true`): every added name@version against OSV.dev. A `MAL-`
  advisory (known malicious package) fails the PR; a known vulnerability asks for a human.

Only what the diff adds is checked, so a lockfile bump is judged on its new versions. The OSV endpoint comes
from `DIFFVERDICT_OSV_URL` (operator-controlled), never from a config a project can edit, so a policy can't
point the server at an internal address.
"""
from __future__ import annotations

import functools
import http.client
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .models import FileChange, Finding, Severity

OSV_URL = "https://api.osv.dev"
OSV_BATCH = 1000          # OSV's querybatch limit
OSV_DETAILS = 40          # advisories fetched in full per review; the rest are named by id
MAX_DEPS = 3000           # a regenerated lockfile can add thousands; beyond this only the first are queried


@dataclass(frozen=True)
class Dep:
    ecosystem: str        # OSV ecosystem name
    name: str
    version: str          # exact version, "" when the line only gives a range
    file: str
    line: int
    direct: bool          # from a manifest the team edits (typosquat checks apply), not a lockfile
    spec: str = ""


def _base(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _is_requirements(path: str) -> bool:
    """requirements*.txt / constraints*.txt, pip-tools inputs (*.in), and any .txt/.in under requirements/."""
    p, b = "/" + path.lower(), _base(path).lower()
    if not b.endswith((".txt", ".in")):
        return False
    return b.startswith(("requirements", "constraints", "reqs")) or "/requirements/" in p


# -- parsers ----------------------------------------------------------------------------------
NPM_NAME = r"(?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*"
PKG_JSON_DEP = re.compile(rf'^\s*"({NPM_NAME})"\s*:\s*"([^"]*)"\s*,?\s*$')
PKG_JSON_META = frozenset({"name", "version", "description", "main", "module", "browser", "types", "typings",
                           "license", "author", "homepage", "private", "type", "packagemanager", "node", "npm",
                           "yarn", "pnpm", "bun", "deno", "registry", "access", "tag", "source", "exports",
                           "funding", "sideeffects", "unpkg", "jsdelivr", "default", "import", "require",
                           "repository", "bugs", "url", "email", "directory", "bin", "man", "files",
                           "workspaces", "publishconfig", "config", "docs", "website"})
NPM_VERSIONISH = re.compile(r"^(?:[~^<>=]*\s*v?\d[\w.+-]*(?:\s*(?:\|\||-|\s)\s*[~^<>=]*\s*v?\d[\w.+-]*)*|\*|x|latest|"
                            r"next|beta|canary)$")
NPM_REMOTE = re.compile(r"^(?:git(?:\+[a-z]+)?://|git\+|git@|ssh://|github:|gitlab:|bitbucket:|gist:|https?://|"
                        r"[A-Za-z0-9][\w-]*/[\w.-]+#|[A-Za-z0-9][\w-]*/[\w-]+(?:\.git)?$)", re.I)
# tarballs served by the registries themselves are registry content, not a side door
NPM_REGISTRY_URL = re.compile(r"^https://registry\.(?:npmjs\.org|yarnpkg\.com)/", re.I)
NPM_ALIAS = re.compile(r"^npm:((?:@[^@/\s]+/)?[^@\s]+)@")
NPM_LOCAL = re.compile(r"^(?:file:|link:|workspace:|portal:|patch:|npm:)")
NPM_INSTALL_SCRIPT = re.compile(r'^\s*"(preinstall|install|postinstall)"\s*:\s*"([^"]+)"')
REQ_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(===?|>=|~=|<=|>|<|!=)?\s*([\w.!+*-]*)")
REQ_REMOTE = re.compile(r"^\s*(?:-e\s+)?(?:[A-Za-z0-9._-]+\s*(?:\[[^\]]*\])?\s*@\s*)?(git\+\S+|https?://\S+)")
REQ_INDEX = re.compile(r"^\s*(--extra-index-url|--index-url|-i|--trusted-host|-f|--find-links)[\s=]+(\S+)")
DEFAULT_INDEX = re.compile(r"^https://pypi\.(?:org|python\.org)/simple/?$", re.I)
# an extra index set anywhere else: pip.conf, PIP_EXTRA_INDEX_URL in a Dockerfile or CI job, uv/poetry config
EXTRA_INDEX_ANYWHERE = re.compile(r"(?i)(?:--extra-index-url|\bextra[-_]index[-_]url|PIP_EXTRA_INDEX_URL)"
                                  r"[\s\"']*[=:\s]\s*[\"']?(https?://[^\s\"']+)")
PEP508_QUOTED = re.compile(r'^\s*"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:(==)\s*([\w.!+-]+))?[^"]*"\s*,?\s*$')
GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([a-z0-9.-]+\.[a-z]{2,}/\S+)\s+(v\d\S*)")
GEM_SPEC = re.compile(r"^ {4}([A-Za-z0-9_.-]+) \(([\w.]+)(?:-[\w-]+)?\)$")
TOML_NAME = re.compile(r'^name\s*=\s*"([^"]+)"')
TOML_VERSION = re.compile(r'^version\s*=\s*"([^"]+)"')
JSON_KEY_OPEN = re.compile(r'^\s*"([^"]+)"\s*:\s*\{\s*$')
JSON_VERSION = re.compile(r'^\s*"version"\s*:\s*"=*v?([^"]+)"')
JSON_NAME = re.compile(r'^\s*"name"\s*:\s*"([^"]+)"')
YARN_HEADER = re.compile(r'^"?((?:@[^@/\s"]+/)?[^@\s",]+)@[^\n]*:\s*$')
YARN_VERSION = re.compile(r'^\s+version:?\s+"?([^"\s]+)"?\s*$')
PNPM_ENTRY = re.compile(r"^\s+'?/?((?:@[^@/\s']+/)?[^@/\s']+)[@/](\d[^:()\s'/]*)(?:\([^)]*\))*'?:\s*$")


def _pairs(added: list[tuple[int, str]], name_rx: re.Pattern[str], version_rx: re.Pattern[str],
           window: int = 8) -> list[tuple[str, str, int]]:
    """(name, version, line) for a name line followed closely by a version line (TOML and JSON lockfiles)."""
    out, pending = [], None
    for num, text in added:
        m = name_rx.match(text.strip() if name_rx is TOML_NAME else text)
        if m:
            pending = (m.group(1), num)
            continue
        v = version_rx.match(text.strip() if version_rx is TOML_VERSION else text)
        if v and pending and 0 < num - pending[1] <= window:
            out.append((pending[0], v.group(1), pending[1]))
            pending = None
    return out


def parse(f: FileChange) -> list[Dep]:
    """Dependencies added (or bumped) by one file's diff."""
    base = _base(f.path)
    added = [(ln.number, ln.text) for ln in f.added]
    out: list[Dep] = []

    def dep(eco: str, name: str, version: str, line: int, direct: bool, spec: str = "") -> None:
        out.append(Dep(eco, name, version, f.path, line, direct, spec))

    if base == "package.json":
        for num, text in added:
            m = PKG_JSON_DEP.match(text)
            if not m or m.group(1).lower() in PKG_JSON_META:
                continue
            name, spec = m.group(1), m.group(2).strip()
            if NPM_VERSIONISH.match(spec):
                exact = spec.lstrip("v") if re.fullmatch(r"v?\d+\.\d+\.\d+[\w.+-]*", spec) else ""
                dep("npm", name, exact, num, True, spec)
            elif NPM_ALIAS.match(spec):                       # "x": "npm:real-name@^1": the real name matters
                dep("npm", NPM_ALIAS.match(spec).group(1), "", num, True, spec)
            elif NPM_REMOTE.match(spec) and not NPM_LOCAL.match(spec) and not NPM_REGISTRY_URL.match(spec) \
                    and not re.search(r"\.(?:m?js|cjs|ts|json|sh|py|html)$", spec):
                dep("npm", name, "", num, True, spec)
    elif base == "package-lock.json" or base == "npm-shrinkwrap.json":
        lock = [(n, t) for n, t in added]
        for name, version, num in _pairs(lock, re.compile(r'^\s*"(?:[^"]*/)?node_modules/((?:@[^/"]+/)?[^/"]+)"\s*:\s*\{'),
                                         JSON_VERSION):
            dep("npm", name, version, num, False)
    elif base == "yarn.lock":
        for name, version, num in _pairs(added, YARN_HEADER, YARN_VERSION, window=4):
            dep("npm", name, version, num, False)
    elif base == "pnpm-lock.yaml":
        for num, text in added:
            m = PNPM_ENTRY.match(text)
            if m:
                dep("npm", m.group(1), m.group(2), num, False)
    elif _is_requirements(f.path):
        for num, text in added:
            line = text.split(" #", 1)[0].strip()
            if not line or line.startswith("#"):
                continue
            if REQ_INDEX.match(line) or REQ_REMOTE.match(line):
                dep("PyPI", "", "", num, True, line)
                continue
            if line.startswith("-"):
                continue
            m = REQ_PIN.match(line)
            if m:
                dep("PyPI", m.group(1), m.group(3) if m.group(2) in ("==", "===") and "*" not in m.group(3) else "",
                    num, True, line)
    elif base == "pyproject.toml":
        for num, text in added:
            m = PEP508_QUOTED.match(text)
            spec = text.strip().rstrip(",").strip().strip('"')
            if m and not re.match(r"^\s*\"(?:python|setuptools|wheel|hatchling|poetry-core|flit_core)\b", text):
                dep("PyPI", m.group(1), m.group(3) or "", num, True, spec)
            elif REQ_REMOTE.match(spec) and "@" in spec:
                dep("PyPI", "", "", num, True, spec)
    elif base in ("poetry.lock", "uv.lock", "Cargo.lock"):
        eco = "crates.io" if base == "Cargo.lock" else "PyPI"
        for name, version, num in _pairs(added, TOML_NAME, TOML_VERSION, window=3):
            dep(eco, name, version, num, False)
    elif base == "Pipfile.lock":
        for name, version, num in _pairs(added, JSON_KEY_OPEN, JSON_VERSION, window=12):
            if name not in ("default", "develop", "_meta", "hashes", "requires", "sources"):
                dep("PyPI", name, version, num, False)
    elif base == "composer.lock":
        for name, version, num in _pairs(added, JSON_NAME, JSON_VERSION, window=4):
            if "/" in name:
                dep("Packagist", name, version, num, False)
    elif base == "go.mod":
        for num, text in added:
            m = GO_REQUIRE.match(text)
            if m and not text.lstrip().startswith(("module", "go ", "replace", "exclude", "retract")):
                dep("Go", m.group(1), m.group(2), num, True)
    elif base == "Gemfile.lock":
        for num, text in added:
            m = GEM_SPEC.match(text)
            if m:
                dep("RubyGems", m.group(1), m.group(2), num, False)
    return out


def parse_all(files: list[FileChange]) -> list[Dep]:
    out: list[Dep] = []
    for f in files:
        if f.is_binary or f.status == "deleted":
            continue
        out += parse(f)
    return out


# -- offline checks ---------------------------------------------------------------------------
POPULAR: dict[str, frozenset[str]] = {
    "npm": frozenset("""
        react react-dom preact next vue nuxt angular svelte express koa fastify hapi lodash lodash-es underscore
        axios request got node-fetch cross-fetch superagent moment dayjs date-fns luxon chalk colors color colord commander
        yargs minimist inquirer debug dotenv uuid nanoid classnames clsx prop-types redux react-redux zustand mobx
        webpack rollup vite esbuild parcel babel-core typescript eslint prettier jest mocha chai sinon vitest cypress
        playwright puppeteer jquery bootstrap tailwindcss postcss autoprefixer sass less styled-components emotion
        graphql apollo-server mongoose sequelize typeorm prisma knex mysql mysql2 pg sqlite3 redis ioredis socket.io
        ws body-parser cookie-parser cors helmet morgan passport jsonwebtoken bcrypt bcryptjs crypto-js bluebird
        async rxjs immer immutable ramda semver glob rimraf mkdirp fs-extra chokidar nodemon concurrently cross-env
        husky lint-staged tslint zod yup joi ajv marked highlight.js three d3 chart.js electron react-router
        react-router-dom formik react-hook-form swr tslib core-js regenerator-runtime handlebars ejs pug nunjucks
        winston pino bunyan log4js shelljs execa open ora boxen figlet cheerio jsdom sharp jimp multer busboy
        aws-sdk firebase stripe twilio nodemailer discord.js telegraf openai anthropic langchain
        """.split()),
    "PyPI": frozenset("""
        requests urllib3 httpx aiohttp flask django fastapi starlette uvicorn gunicorn celery redis sqlalchemy
        alembic psycopg2 psycopg2-binary pymysql pymongo numpy scipy scapy pandas polars matplotlib seaborn plotly
        scikit-learn tensorflow torch torchx keras transformers datasets dataset tokenizers openai anthropic langchain pydantic
        attrs click typer rich tqdm colorama pyyaml toml tomli jinja2 markupsafe werkzeug itsdangerous boto3
        botocore boto s3transfer pytest pytest-cov coverage tox nox black isort flake8 pylint mypy ruff
        setuptools wheel pip virtualenv cryptography pyjwt bcrypt paramiko pillow opencv-python beautifulsoup4
        lxml selenium playwright scrapy python-dateutil pytz arrow pendulum simplejson ujson orjson protobuf
        grpcio six certifi idna charset-normalizer chardet packaging pyparsing docutils sphinx mkdocs
        python-dotenv jsonschema marshmallow networkx sympy numba xgboost lightgbm statsmodels nltk spacy
        gensim pyspark dask ray kafka-python pika websockets twisted tornado gevent eventlet greenlet
        """.split()),
}


# real, legitimately used packages that sit one edit from a popular name (found by probing; extend as needed)
NEIGHBOURS: dict[str, frozenset[str]] = {
    "npm": frozenset("preact reactn jsdoc mkdirs boxes colour colord tslint ws".split()),
    "PyPI": frozenset("psycopg psycopg3 pyaml polar jinja flake9 scapy boto dataset torchx".split()),
}


def _norm(eco: str, name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower()) if eco == "PyPI" else name.lower()


def _one_edit_apart(a: str, b: str) -> bool:
    """Damerau-Levenshtein distance exactly 1 (one insert, delete, substitution or adjacent swap)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    i = 0
    while i < len(short) and short[i] == long_[i]:
        i += 1
    return short[i:] == long_[i + 1:]


@functools.lru_cache(maxsize=None)
def _popular(eco: str) -> tuple[frozenset[str], tuple[tuple[str, str], ...]]:
    """(normalized names that are fine, (popular name, normalized) pairs to compare with). Built once per ecosystem:
    normalizing the list again for every added package made a 5 MB requirements.txt take minutes."""
    popular = POPULAR.get(eco) or frozenset()
    return (frozenset(_norm(eco, p) for p in popular | NEIGHBOURS.get(eco, frozenset())),
            tuple((p, _norm(eco, p)) for p in sorted(popular) if len(p) >= 5))


def typosquat_of(eco: str, name: str) -> str | None:
    if not POPULAR.get(eco) or name.startswith("@"):
        return None
    n = _norm(eco, name)
    known, candidates = _popular(eco)
    if len(n) < 5 or n in known:
        return None
    return next((p for p, norm in candidates if _one_edit_apart(n, norm)), None)


def _previous(files: list[FileChange]) -> dict[str, set[str]]:
    """Per file, the dependency names and npm script keys its removed lines had: a line that comes back with a
    new version (a bump) is not a new dependency, and an edited install script is not a new one."""
    out: dict[str, set[str]] = {}
    for f in files:
        old = FileChange(path=f.path, added=f.removed)
        names = {_norm(d.ecosystem, d.name) for d in parse(old) if d.name}
        names |= {"script:" + m.group(1) for ln in f.removed if (m := NPM_INSTALL_SCRIPT.match(ln.text))}
        out[f.path] = names
    return out


def _index_finding(flag: str, url: str, file: str, line: int, evidence: str) -> Finding | None:
    if flag == "--trusted-host":
        return Finding(
            "security", "SEC-DEP-INDEX", Severity.MEDIUM,
            f"Adds `--trusted-host {url}`: pip stops checking that host's TLS certificate, so anyone on the network "
            "path can serve your packages.", file=file, line=line, evidence=evidence[:160],
            suggestion="Fix the host's certificate (or point pip at your CA with `--cert`) instead of trusting it.",
            confidence="medium")
    extra = flag.lower().lstrip("-").replace("_", "-") in ("extra-index-url", "f", "find-links",
                                                              "pip-extra-index-url")
    if not re.match(r"^https?://", url, re.I) or (not extra and DEFAULT_INDEX.match(url)):
        return None              # a local wheelhouse, or pypi.org itself
    return Finding(
        "security", "SEC-DEP-INDEX", Severity.HIGH if extra else Severity.MEDIUM,
        ("Adds an extra package index: pip takes the highest version from any index, so anyone who publishes one "
         "of your internal package names on PyPI wins (dependency confusion)." if extra else
         f"Changes where pip installs from (`{flag}`)."), file=file, line=line, evidence=evidence[:160],
        suggestion="Use one index that proxies PyPI (`--index-url`), or pin internal packages by hash.",
        confidence="medium")


def offline_findings(deps: list[Dep], files: list[FileChange]) -> list[Finding]:
    from . import context as ctx
    out: list[Finding] = []
    before = _previous(files)
    for f in files:
        if f.status == "deleted" or f.is_binary or ctx.is_test(f.path) or ctx.is_docs(f.path):
            continue
        if _base(f.path) == "package.json":
            for ln in f.added:
                m = NPM_INSTALL_SCRIPT.match(ln.text)
                if m and "script:" + m.group(1) not in before.get(f.path, set()):
                    out.append(Finding(
                        "security", "SEC-DEP-INSTALL-SCRIPT", Severity.HIGH,
                        f"Adds an npm `{m.group(1)}` script: it runs on every `npm install` of this package, in CI "
                        "and on every developer machine, and is how most npm supply-chain attacks execute.",
                        file=f.path, line=ln.number, evidence=ln.text.strip()[:160],
                        suggestion="Prefer an explicit build step people run on purpose; if the hook is needed, say "
                                   "why in the PR so a reviewer can confirm it.", confidence="medium"))
        elif not _is_requirements(f.path):
            for ln in f.added:                              # extra index set outside a requirements file
                if ln.text.lstrip().startswith(("#", "//", ";", "REM ", "rem ")):
                    continue                                # a commented-out line installs nothing
                m = EXTRA_INDEX_ANYWHERE.search(ln.text)
                if m:
                    fd = _index_finding("extra-index-url", m.group(1), f.path, ln.number, ln.text.strip())
                    if fd:
                        out.append(fd)
    for d in deps:
        spec = d.spec.strip()
        if ctx.is_test(d.file):
            continue
        if d.ecosystem == "PyPI" and REQ_INDEX.match(spec):
            m = REQ_INDEX.match(spec)
            fd = _index_finding(m.group(1), m.group(2), d.file, d.line, spec)
            if fd:
                out.append(fd)
        elif (d.ecosystem == "npm" and NPM_REMOTE.match(spec)) or (d.ecosystem == "PyPI" and REQ_REMOTE.match(spec)):
            what = d.name or "a package"
            out.append(Finding(
                "security", "SEC-DEP-SOURCE", Severity.MEDIUM,
                f"Installs {what} from a git repository or URL instead of the registry: no advisories, no "
                "provenance, and the content can change under the same reference.", file=d.file, line=d.line,
                evidence=spec[:160], suggestion="Depend on a published release; if you must use git, pin a full "
                                                "commit SHA.", confidence="medium"))
        if d.direct and d.name and _norm(d.ecosystem, d.name) not in before.get(d.file, set()):
            near = typosquat_of(d.ecosystem, d.name)
            if near:
                out.append(Finding(
                    "security", "SEC-DEP-TYPOSQUAT", Severity.HIGH,
                    f"New dependency `{d.name}` is one typo away from the popular `{near}`; typosquatted packages "
                    "steal credentials at install time.", file=d.file, line=d.line, evidence=d.spec[:160] or d.name,
                    suggestion=f"Check that `{d.name}` is the package you meant (not `{near}`) before merging.",
                    confidence="low"))
    return out


# -- OSV.dev (opt-in) -------------------------------------------------------------------------
CACHE_MAX = 20000
_cache: dict[tuple[str, str, str], list[str]] = {}
_details: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _post(url: str, body: Any, timeout: float) -> Any:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "diffverdict"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def _get(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "diffverdict"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def osv_lookup(deps: list[Dep], timeout: float = 10.0) -> dict[tuple[str, str, str], list[str]]:
    """{(ecosystem, name, version): [advisory ids]} for deps with an exact version. Raises OSError on failure."""
    base = (os.environ.get("DIFFVERDICT_OSV_URL") or OSV_URL).rstrip("/")
    keys = sorted({(d.ecosystem, d.name, d.version) for d in deps if d.name and d.version})[:MAX_DEPS]
    with _lock:
        if len(_cache) > CACHE_MAX:                 # long-running servers: keep memory bounded, refresh advisories
            _cache.clear()
            _details.clear()
        todo = [k for k in keys if k not in _cache]
    for i in range(0, len(todo), OSV_BATCH):
        chunk = todo[i:i + OSV_BATCH]
        try:
            res = _post(f"{base}/v1/querybatch", {"queries": [
                {"package": {"ecosystem": e, "name": n}, "version": v} for e, n, v in chunk]}, timeout)
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise OSError(f"OSV query failed: {getattr(e, 'reason', e)}") from None
        results = res.get("results") or []
        with _lock:
            for k, r in zip(chunk, results):
                _cache[k] = sorted({v.get("id", "") for v in (r or {}).get("vulns") or [] if v.get("id")})
    with _lock:
        return {k: _cache.get(k, []) for k in keys}


def _advisory(vid: str, timeout: float) -> dict[str, Any]:
    with _lock:
        if vid in _details:
            return _details[vid]
    base = (os.environ.get("DIFFVERDICT_OSV_URL") or OSV_URL).rstrip("/")
    try:
        d = _get(f"{base}/v1/vulns/{urllib.parse.quote(vid, safe='')}", timeout)
    except (OSError, http.client.HTTPException, ValueError):
        d = {}
    with _lock:
        _details[vid] = d
    return d


def osv_findings(deps: list[Dep], timeout: float = 10.0) -> list[Finding]:
    try:
        hits = osv_lookup(deps, timeout)
    except OSError as e:
        return [Finding("security", "SEC-DEP-OSV-UNAVAILABLE", Severity.INFO,
                        f"Dependency advisories were not checked: {e}.",
                        suggestion="Re-run when api.osv.dev is reachable, or set DIFFVERDICT_OSV_URL to a mirror.")]
    out: list[Finding] = []
    fetched = 0
    seen: set[tuple[str, str, str]] = set()
    for d in deps:
        key = (d.ecosystem, d.name, d.version)
        ids = hits.get(key) or []
        if not ids or key in seen:
            continue
        seen.add(key)
        mal = [i for i in ids if i.startswith("MAL-")]
        if mal:
            out.append(Finding(
                "security", "SEC-DEP-MALWARE", Severity.CRITICAL,
                f"Adds {d.name}@{d.version}, a known malicious package ({', '.join(mal[:3])}).", file=d.file,
                line=d.line, blocking=True, evidence=f"{d.ecosystem}:{d.name}@{d.version}",
                suggestion="Remove it, rotate every secret the build or a developer machine could reach, and "
                           "find out how it was added."))
            continue
        notes = []
        for vid in ids[:3]:
            adv = _advisory(vid, timeout) if fetched < OSV_DETAILS else {}
            fetched += 1
            sev = str((adv.get("database_specific") or {}).get("severity") or "").lower()
            summary = str(adv.get("summary") or "").strip()
            notes.append(vid + (f" ({sev})" if sev else "") + (f": {summary[:90]}" if summary else ""))
        more = f" and {len(ids) - 3} more" if len(ids) > 3 else ""
        out.append(Finding(
            "security", "SEC-DEP-VULN", Severity.HIGH,
            f"Adds {d.name}@{d.version}, which has known vulnerabilities: {'; '.join(notes)}{more}.",
            file=d.file, line=d.line, evidence=f"{d.ecosystem}:{d.name}@{d.version}",
            suggestion="Move to a fixed version (see the advisory), or record in the PR why the vulnerable code "
                       "isn't reachable."))
    return out


def findings(files: list[FileChange], config: dict[str, Any]) -> list[Finding]:
    deps = parse_all(files)
    out = offline_findings(deps, files)
    if config.get("osv"):
        out += osv_findings(deps, float(config.get("osv_timeout", 10)))
    return out
