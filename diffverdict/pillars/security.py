"""Security pillar: secrets, injection, unsafe deserialization, weakened transport, infra exposure.

v2 adds context on top of plain pattern matching:
  * code rules run on comment/docstring-masked text (secrets still run on raw text);
  * dangerous sinks escalate to CRITICAL + blocking when fed by user input (light taint heuristic);
  * secrets are entropy-checked, known documentation keys are recognised, test fixtures relaxed;
  * new rules for pwn-request CI workflows, admin ports open to the internet, URL credentials,
    unquoted secrets in env/config files and fast hashes used for passwords.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .. import context as ctx
from .. import deps
from ..js_flow import QUOTED, first_statement, reads_user_input, statement_after
from ..models import FileChange, Finding, PillarResult, PullRequest, Severity
from ..notebook import is_notebook
from . import security_config as cfgchecks
from .base import Pillar


@dataclass(frozen=True)
class Rule:
    id: str
    pattern: re.Pattern
    severity: Severity
    message: str
    suggestion: str = ""
    langs: frozenset[str] | None = None    # None = any file
    blocking: bool = False
    kind: str = "code"                      # code (masked text) | secret (raw text)
    taint_escalates: bool = False           # user input reaching this sink => critical + blocking


def R(id, rx, sev, msg, sug="", langs=None, blocking=False, kind="code", taint=False, flags=0):
    return Rule(id, re.compile(rx, flags), sev, msg, sug,
                frozenset(langs) if langs else None, blocking, kind, taint)


PY = {"python"}
JS = {"javascript", "typescript"}
CONFIG_LANGS = {"yaml", "toml", "json", "shell", "other", "text", "terraform", "dockerfile", "xml", "plist", "nix", "starlark",
                # v7.11: these were "other" before they had a name
                "makefile", "cmake", "meson", "m4", "nsis", "jinja", "liquid", "mako", "smarty", "tex", "qmake", "bitbake", "yacc", "gherkin",
                "assembly", "glsl", "hlsl", "qml", "batch", "vbscript", "awk", "verilog", "matlab"}
TEMPLATE = re.compile(r"\.(?:hbs|ejs|eex|heex|leex)$")       # often a configuration file with blanks in it
JVM = {"java", "kotlin"}
CODE = {"python", "javascript", "typescript", "go", "java", "kotlin", "ruby", "php", "rust", "csharp", "c",
        "cpp", "swift", "shell"}

# Where untrusted data usually enters a request handler.
TAINT_SOURCE = re.compile(
    r"\brequest\.(args|form|values|json|data|files|get_data|get_json|body|GET|POST|query_params|params)"
    r"|\breq\.(body|query|params|headers)|\bsys\.argv|\binput\(|\bevent\[['\"](body|queryStringParameters)"
    # v7.6: `location.hash = "/x"` navigates; only reading the address is user input
    r"|\blocation\.(hash|search|href)\b(?!\s*=(?!=))|\bparams\[|\.args\.get\(|\bctx\.(query|request\.body)"
    r"|\bcomment\.body\b|\buser(_input|Input)\b|\.innerText\b|\bmessage\.(text|content)\b"
    # v3: Java servlets, PHP superglobals, Go net/http, Rails params
    r"|\.getParameter\(|\.getHeader\(|\$_(GET|POST|REQUEST|COOKIE)\b|\.FormValue\(|\.URL\.Query\(\)"
    r"|\bparams\[:|\.PostForm\b")

PASSWORD_HASH = re.compile(r"^\$(2[abxy]?\$\d\d\$[./A-Za-z0-9]{53}|argon2(id|i|d)\$|scrypt\$|[156]\$[./A-Za-z0-9]{1,16}\$|pbkdf2(-\w+)?\$\d+\$)")
CLI_SOURCE = re.compile(r"\bsys\.argv\b(\[\d+\])?|\binput\(")

KNOWN_EXAMPLE_SECRETS = {"AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                         "ASIAIOSFODNN7EXAMPLE"}
PLACEHOLDER_VALUE = re.compile(r"(?i)^(\$\{.*\}|\{\{.*\}\}|<.*>|x+|\*+|changeme|example\w*|dummy\w*|"
                               r"test\w*|fake\w*|placeholder|your[-_].*|redacted|none|null|\.\.\.|pass(word)?|secret|pwd|user|"
                               r"(?-i:PLACEHOLDER.*|your[A-Z][A-Za-z]*)|\w+[-_]your[-_](?:api[-_])?(?:key|token|secret|password)(?:[-_]here)?)$")
# variable names that hold a *reference* to a secret, not the secret itself
REFERENCE_NAME = re.compile(r"(?i)(_|^)(name|id|arn|path|file|url|uri|field|label|env|var|header|prefix|"
                            r"length|len|type|key_id|hint|placeholder|regex|pattern|endpoint|expiry|expires|ttl|count|limit|"
                            # v7.10
                            r"identifier|format|charset|alphabet|class|scheme|policy|mac|duration|interval|disabled|enabled|version)$")
# v7.11: a provider's prefix with nothing behind it but a blank to fill in, as in a `.env.example`
BLANK_TOKEN = re.compile(r"(?i)^['\"]?(?:sk|pk|rk|ghp|glpat|xox[bp]|api)[-_](?:ant[-_]|proj[-_]|live[-_]|test[-_]|api\d\d[-_]){0,3}"
                         r"(?:\.{3,}|…|[x*]{4,}|<[^>]*>|your[-_]\w[\w-]*|(?:api[-_])?key[-_]here|replace[-_]?me)['\"]?$")
# `f"postgres://{user}:{password}@db"`: the blanks of a string that the program fills in
FILLED_LATER = re.compile(r"^\{[A-Za-z_][\w.]*\}$")
# the name of an Android or Java package
PACKAGE_NAME = re.compile(r"^(?:com|org|net|io|dev|android|androidx)(?:\.[a-z][a-z0-9_]{0,40}){2,}$")
# a workflow step that is told which secrets to fetch gives their names, separated by commas
SECRET_NAMES = re.compile(r"^(?:[A-Za-z]{2,}(?:[-_][A-Za-z]{2,}){1,8})(?:,(?:[A-Za-z]{2,}(?:[-_][A-Za-z]{2,}){1,8}))*$")
CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


# v7.10: a name or a sentence, not something random: "TwoFactorUserVerificationToken", "pm-27060-password-prelogin-from-sdk"
WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
RANDOM_CAPITALS = re.compile(r"[^AEIOUY]{5}")
CREDENTIAL_WORDS = {"password", "passwd", "pwd", "secret", "secrets", "token", "tokens", "apikey", "api", "credential", "credentials"}
KEY_SUFFIX = {"prod", "production", "dev", "development", "staging", "live", "test", "base", "value", "default", "v"}
ENCRYPTED = re.compile(r"^ENC\[AES256_GCM,")       # SOPS: the value is encrypted, that is the point of the file


def _is_alphabet(value: str) -> bool:
    """Most characters follow the one before: a list of the characters that a password may have."""
    return len(value) >= 20 and sum(ord(b) - ord(a) == 1 for a, b in zip(value, value[1:])) * 10 >= len(value) * 6


def _words(text: str) -> list[str]:
    return [w.lower() for w in WORDS.findall(text)]


def _is_wording(value: str) -> bool:
    """Whether the value is made of words, as an identifier, a key or a path is. A random string breaks into short
    pieces without vowels. One short abbreviation (sdk, jwt) is fine."""
    words = _words(value)
    long = [w for w in words if len(w) >= 3]
    return re.fullmatch(r"[\w.:/%{},-]+", value) is not None and len(long) >= 2 and \
        sum(map(len, words)) >= 4 * len(words) and sum(len(w) for w in long if not re.search("[aeiouy]", w)) * 5 <= sum(map(len, words)) and \
        sum(c.isdigit() for c in value) * 4 <= len(value) and not re.search(r"\d[A-Za-z]+\d", value)


def _wording_verdict(name: str, value: str) -> str:
    """`drop`: the text repeats its key, as the value of a constant that names something does. `ask`: it is made of words."""
    if not _is_wording(value):
        return ""
    key, words = _words(name), _words(value)
    about = CREDENTIAL_WORDS & set(words)
    own = set(words) - CREDENTIAL_WORDS
    echoes = len(own & set(key)) * 2 >= max(len(own), 1)
    if not about and not echoes:
        return ""
    return "drop" if echoes and not _holds(name) else "ask"


def _holds(name: str) -> bool:
    """Whether the key says that its value is the credential: `db_password`, `JWT_SECRET_PROD`, `secret_key_base`."""
    key = _words(name)
    while len(key) > 1 and key[-1] in KEY_SUFFIX:
        key = key[:-1]
    return bool(key) and (key[-1] in CREDENTIAL_WORDS or key[-2:] in (["api", "key"], ["secret", "key"], ["private", "key"]))


def _is_reference_name(name: str) -> bool:
    """`token_id` and `tokenCredentialsId` name a secret, they don't hold one. camelCase is split at its
    case boundaries first; an all-lowercase run-on name (`apisecretid`) has none, so it is still reported."""
    return bool(REFERENCE_NAME.search(CAMEL_BOUNDARY.sub("_", name)))


# v4 SQL detection: SQL text or a DB call, plus any string-assembly idiom on the same line
# v6: bounded gaps ({0,300}) instead of .* / .+? so a long line can't backtrack quadratically
# v7.6: "Select a module from the sidebar" is a label: no SQL has an article and then a noun after SELECT
SQL_TEXT = re.compile(r"""(?i)['"`]\s*(select\s(?!\s*(?:an?|the|your|one|any)\s+(?!from\b|as\b)\w+\s+from\s+(?:the|your|this|a)\b).{0,300}?\sfrom\b|insert\s+into\b|update\s+\w+\s+set\b|"""
                      r"""delete\s+from\b|[^'"`]{0,300}\bwhere\s+[\w.`]+\b\s*(=|like|ilike|in)\b)""")
SQL_CALL = re.compile(r"""(?i)\.(query|queryrow|queryrowcontext|querycontext|exec|execute|executemany|raw|rawquery|execsql|"""
                      r"""where|having|order|find_by_sql|select_all|extra)\s*\(\s*[fF]?['"`]""")
# v7: `.execute(` / `.query(` / `.exec(` are also task queues, shells and HTTP clients (okhttp's
# `taskQueue.execute("${host} dns")` was blocked as SQL injection in the git backtest). For these generic
# names the string itself must contain SQL vocabulary; SQL-fragment methods (where/order/raw...) need not.
GENERIC_SQL_CALL = re.compile(r"""(?i)\.(query|exec|execute)\s*\(\s*[fF]?['"`]""")
SQL_WORDS = re.compile(r"""(?i)\b(select|insert|update|delete|from|where|values|into|join|set|order\s+by|"""
                       r"""group\s+by|limit|create|drop|alter|truncate|table|union|call|pragma|returning|vacuum|grant|revoke|explain|describe|reindex)\b""")
SQL_INTERP = re.compile(r"""['"`]\s*(\+|\.(?!\w)|\|\|)\s*[\w$(]|[\w)\]]\s*(\+|\.(?=\s*['"]))\s*['"`]|\$\{|#\{|"""
                        r"""\bf['"].*\{\w|['"]\s*%(?![YmdHMSjWwfGVuseIpFT][-%:'"\s/])\s*[\w(]|\.format\(|Sprintf\(""")
# v6.1: "$var" / "{$var}" interpolation is checked *inside* double-quoted literals (PHP, Ruby, Kotlin,
# shell). The old `"[^"]*\$var` form also matched from a closing quote, e.g. q("... = ?", [$id]).
DQ_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
# v7.3: a quoted literal. The body is `\\.` or a character that is neither the quote nor a backslash: with
# `(?!\1).` a backslash matched both branches, and an unterminated literal on a minified line backtracked
# exponentially (a 53 KB dist/ line with 1,045 backslashes stalled the review for hours).
STR_LITERAL = re.compile(r"""(['"`])(?:\\.|(?!\1)[^\\])*\1""")
DQ_INTERP = re.compile(r"\$\{?[A-Za-z_]\w*|\{\$")
# interpolation idioms other than concatenation / "$var" (those are listed by _interpolated_parts)
OTHER_INTERP = re.compile(r"""\$\{|#\{|\bf['"].*\{\w|['"]\s*%(?![YmdHMSjWwfGVuseIpFT][-%:'"\s/])\s*[\w(]|\.format\(|Sprintf\(""")
# placeholders of a parameterised statement: ?, :name, $1, %s / %(name)s
BOUND_PARAM = re.compile(r"""['"`][^'"`]*(\?|:[a-z_]\w*|\$\d|%s|%\([a-z_]+\)s)[^'"`]*['"`]""", re.I)
# a value concatenated into SQL that is a constant or a cast, not data: ' . TTL_DAYS . ' / (int)$x / intval($x)
SAFE_PART = re.compile(r"^(\(int\)\s*\$?\w+|intval\(.*\)|int\(.*\)|[A-Z][A-Z0-9_]{2,}|\d+|self::[A-Z_]+|static::[A-Z_]+)$")
# v7.6: tagged templates bind every ${value} (Prisma, postgres.js, Drizzle, Slonik). `$queryRawUnsafe(` and a tag
# called as a function (`sql(`...`)`) do not, and neither does a template with something concatenated to it.
BOUND_TEMPLATE = re.compile(r"(?:\$(?:queryRaw|executeRaw)|\bPrisma\.sql|\bsql)(?:<[^`()]{0,200}>)?`(?:\\.|[^`\\])*(?:`(?!\s*\+)|$)")
RAW_IN_TEMPLATE = re.compile(r"\b(?:raw|unsafe|unsafeRaw|rawUnsafe|unprepared)\s*\(", re.I)     # `${sql.raw(x)}` is pasted as is
# rules that are expected (or harmless) inside test code: downgraded to LOW there
TEST_RELAXED = {"SEC-TLS-OFF", "SEC-DEBUG", "SEC-EVAL", "SEC-DESER", "SEC-CMDI", "SEC-WEAK-HASH", "SEC-RANDOM",
                "SEC-CORS-ANY", "SEC-SQLI", "SEC-PATH-TRAVERSAL", "SEC-REDOS", "SEC-OPEN-REDIRECT", "SEC-SSTI",
                "SEC-NOSQLI", "SEC-MASS-ASSIGNMENT", "SEC-PROTO-POLLUTION", "SEC-CRYPTO-ECB", "SEC-CRYPTO-STATIC-IV",
                "SEC-CRYPTO-WEAK-CIPHER", "SEC-COOKIE-FLAGS", "SEC-XXE", "SEC-JWT-WEAK", "SEC-SSRF", "SEC-ZIP-SLIP",
                "SEC-WEBVIEW", "SEC-PHP-LOOSE-COMPARE",
                "SEC-XSS",   # v7: test code and fixture apps do not ship to users (React fixtures/ was blocked)
                # v7.5: IaC under test (`*.tftest.hcl`, fixtures, Terraform snippets in a rule's unit tests) is not
                # deployed; DiffVerdict's own push gate blocked `acl = "public-read"` inside a Python test string
                "SEC-PUBLIC-EXPOSURE", "SEC-OPEN-INGRESS", "SEC-INFRA-WEAKENED", "SEC-PRIVILEGED"}
# a backtick is no syntax in Python and delimits a string in the others, so it never runs a command
# v7.10: the languages where backticks run something; elsewhere they quote a name in a comment or a string
BACKTICK_COMMAND = {"ruby", "crystal", "perl", "php", "shell", "julia", "groovy"}
# a Ruby command in backticks starts an expression; after a word it is Markdown in a heredoc, in quotes it is text
RUBY_COMMAND = re.compile(r"""^(?:[^"']|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')*(?:^|[=(,{|&?:\[;!]|(?<=[\w)\]"'=])\s?[+<>]|\b[A-Za-z_]\w*(?:\.|::)\w+[!?]?|\b(?:return|puts|print|p|if|unless|and|or|not|do|then|else|elsif|when|while|until|yield|raise|in))\s*$""")
# a command without a single variable part has nothing to inject into: `execSync('git rev-parse HEAD', {...})`
_FIXED = r"""(?:'[^'\\]*'|"[^"\\$#]*"|`[^`$\\]*`)"""
_SHELL = r"""["'`](?:[\w./-]*/)?(?:(?:ba|z|da|k|fi)?sh|cmd(?:\.exe)?|powershell|pwsh)["'`]"""
# either every argument is fixed, or the program is and it is not a shell that runs the next argument
STARTS_COMMAND = re.compile(r"\b(?:exec\w*|system|popen|proc_open|passthru|shell_exec|spawn\w*|Command|ProcessBuilder)\s*\(")
FIXED_COMMAND = re.compile(rf"""^[^'"`(]*\(\s*(?:{_FIXED}(?:\s*,\s*{_FIXED})*\s*\)|(?!{_SHELL}){_FIXED}\s*,)""")
PATH_SANITIZER = re.compile(r"basename|secure_filename|realpath|getCanonicalPath|filepath\.(Clean|Base)|normpath|"
                            r"is_relative_to|HasPrefix|startsWith\(|startswith\(|safe_?join|path\.resolve")
ADMIN_PORTS = {"22", "23", "3389", "3306", "5432", "6379", "27017", "9200", "5601", "11211", "2375"}

# v7.5: Terraform and other IaC. The Terraform backtest (15 module repositories, 546 PRs) sent 16 PRs to FAIL,
# none for a real problem: HCL references read as secrets, demo passwords in examples/, default routes and
# egress rules read as open ingress, and public subnets read as public exposure.
# v7.10: naming the PR head in an API call or a status check runs nothing from it
CHECKS_OUT = re.compile(r"\buses:\s*\S+\.ya?ml\b|actions/checkout|\bref:\s*\$\{\{|\bgit\s+(?:-C\s+\S+\s+)?(?:fetch|checkout|clone|pull|worktree|merge)\b|\bgh\s+(?:pr\s+checkout|repo\s+clone)\b|"
                        # the head as an archive or as a package
                        r"\b(?:curl|wget)\b.*(?:tarball|zipball|archive|refs/pull|head[._](?:sha|ref))|"
                        r"\b(?:npm|pnpm|yarn|bun|pip3?|uv|pipx|gem|cargo|go)\s+(?:install|add|i|get)\b.*(?:head[._](?:sha|ref|repo)|refs/pull)")
OWN_BRANCHES = re.compile(r"head\.repo\.full_name\s*==\s*(?:github\.repository|github\.event\.pull_request\.base\.repo\.full_name)\b")
IAC_LANGS = {"terraform", "yaml", "json"}
# 0.0.0.0/0 as a route destination or in an egress rule is the default route or outbound access, not ingress
EGRESS_KEY = re.compile(r"(?i)\b(destination(_ipv[46])?_cidr_blocks?|destination_(address_)?prefix(es)?|"
                        r"dest(ination)?_(ip_)?ranges?|dest_range|next_hop\w*|\w*egress\w*|\w*outbound\w*)\b")
# an egress-only block or resource (HCL), an egress parent key (YAML), and whole-line attributes of a rule
EGRESS_BLOCK_HCL = re.compile(r"""(?i)^\s*(dynamic\s+)?["']?(\w*egress\w*|\w*outbound\w*|routes?|route_table\w*)["']?"""
                              r"""\s*[=:]?\s*[\[{]""")
EGRESS_RESOURCE = re.compile(r"""resource\s+"(aws_route|aws_vpc_security_group_egress_rule|aws_default_route_table|"""
                             r'''aws_ec2_transit_gateway_route|google_compute_route|azurerm_route)\w*"''')
EGRESS_PARENT_YAML = re.compile(r"""(?i)^\s*-?\s*["']?(\w*egress\w*|\w*outbound\w*)["']?\s*:""")
EGRESS_ATTR = re.compile(r"""(?i)^\s*["']?(type|direction|egress)["']?\s*[=:]\s*["']?(egress|outbound|true)["']?\s*,?\s*$""")
INBOUND_ATTR = re.compile(r"""(?i)^\s*["']?(type|direction|egress)["']?\s*[=:]\s*["']?(ingress|inbound|false)["']?\s*,?\s*$""")
SHELL_ASSIGN = re.compile(r"^\s*(export\s+\w+\s*=|[A-Z][A-Z0-9_]*=\S)")
RESOURCE_HEAD = re.compile(r'''^\s*(resource|module|data)\s+"''')
# the instance-level public IP switches: how public subnets work, not a leak (review, don't block)
PUBLIC_IP = re.compile(r"(?i)map_public_ip_on_launch|associate_public_ip_address")
# a demo credential: the value echoes a word like "password" or "example" ("UberSecretPassword",
# "SecurePassword123!" in UPGRADE.md, client_secret = "client_secret")
DEMO_VALUE = re.compile(r"(?i)pass(word|wd|w0rd)|p@ss|secret|changeme|change_me|example|sample|dummy|placeholder|"
                        r"my[-_]?(token|key)")
# values of credential-named keys that are settings or references, not credentials: `http_tokens = "required"`
# (IMDSv2), `secret_string = "arn:aws:secretsmanager:..."`, a KMS alias, a GCP/Azure resource path
# v7.11: the documented way to build images for other processors: it registers QEMU with the kernel and exits
BINFMT = re.compile(r"\bdocker\s+run(?:\s+--?[a-z][\w-]{0,40}(?:=[\w.-]+)?){1,8}\s+(?:tonistiigi/binfmt|multiarch/qemu-user-static|docker/binfmt)(?:[:@][\w.:-]+)?(?:\s+[\w.,:-]+){0,8}\s*$")
# a name or value that a procedure quotes: QUOTENAME(@db), REPLACE(@name, '''', '''''')
SQL_QUOTED = re.compile(r"(?i)\b(?:quotename|quote_ident|quote_literal)\s*\([^()]*\)|\breplace\s*\([^()']*,\s*N?''''\s*,\s*N?''''''\s*\)")
KEY_SEARCH = re.compile(r"""(?i)\b(?:includes|contains|starts_?with|has_?prefix|index_?of|strpos|str_contains|str_starts_with)\s*\(\s*(?:\$?\w+\s*,\s*)?[brf]{0,2}['"`]$""")
SAMPLE_HOST = re.compile(r"(?i)@(?:localhost|127\.0\.0\.1|host\.docker\.internal|db|database|postgres(?:ql)?|mysql|mariadb|redis|mongo(?:db)?|rabbitmq)(?![\w.-])")
NOT_A_CREDENTIAL = re.compile(r"(?i)^(required|optional|enabled|disabled|true|false|none|auto|default)$|"
                              # v7.10: what a package manager reads: `"css-tokenizer": "npm:^4.0.3"`
                              r"^(?:npm|workspace|catalog|link|portal|patch|file):|^(?:[\^~]|[<>]=?)\s?v?\d|"
                              r"^(arn:aws[\w-]*:|alias/|projects/|/subscriptions/|organizations/|urn:ietf:params:)")

# v7.8.1: more values that point at a secret: `$DB_PASSWORD` in a script, Traefik's `urn:k8s:secret:name:key`
SECRET_REFERENCE = re.compile(r"^(?:\${1,2}[A-Z][A-Z0-9]*_[A-Z0-9_]+|urn:k8s:secret:[\w.:/-]+|(?:import\.meta|process\.env|this|self|props|params|config|options|opts|env)(?:\.[A-Za-z_]\w*)+)$")
# v7.10: a file that holds the key, or an address to ask for one (without a query, which can carry the key itself)
POINTS_AT = re.compile(r"^@?[\w.$/{}-]+/[\w.-]+\.(?:json|ya?ml|pem|key|crt|txt|md|[jt]s|env)$|^https?://[\w.-]+(?:/[\w.-]{1,20}){0,4}/?$")
# a value that a script works out when it runs, or a blank to fill in (AI-PLACEHOLDER-CONFIG reports those)
COMPUTED_VALUE = re.compile(r"^env[.:][A-Z][A-Z0-9_]+$|^(?i:replace|insert|put|enter)_(?i:with_|me|this|your)")
DOLLAR_VARIABLE = re.compile(r"^@?\$[A-Za-z_]+$")
DOLLAR_LANGS = {"shell", "php", "perl", "powershell", "nix"}
# `PLUGIN_SECRETS_DIR=/opt/app/secrets`, `TOKENSERVER__EMAIL_DOMAIN=api.example.com`: where it is, not what it is
PLACE_NAME = re.compile(r"(?i)_(?:dir|directory|path|file|folder|domain|host|hostname|url|uri|endpoint|issuer)\s*[=:]")
LOCAL_HOST = re.compile(r"@(?:localhost|127\.0\.0\.1|[a-z][a-z0-9_-]*)(?![\w.-])", re.I)
# a key such as TokenAuth in lang/de.json holds a label
TRANSLATION = re.compile(r"(?i)(?:^|/)(?:lang|langs|locales?|i18n|l10n|translations?)/(?:.*/)?[\w.@-]+\.(?:json|ya?ml|php|js|ts)$")
# languages where `"$name"` is plain text: in SQL it is a bound parameter ($name in SQLite and DuckDB)
NO_DOLLAR_INTERP = {"csharp", "java", "go", "c", "cpp", "rust", "python"}
# a value put into the statement: `... a='"$A"'`, `... id='$(clean "$id")'`
SHELL_SPLICED = re.compile(r"""(?<=\S)["']\$\{?\w|(?i:\b(?:select|insert|update|delete)\b)[^\n]*(?:\$\(|`)""")
SHELL_ARGUMENT = re.compile(r"""(?<=\s)"\$(?:\w+|\{\w+\})"(?=\s)""")
# v7.10: `#{topics.select(1).to_sql}`, `#{STARTS_AT_SQL}`, `${quoteSqlId(table)}`: text that was SQL or an escaped name already
SQL_MADE = re.compile(r"(?i:\.to_sql|(?:^|_|\.)sql|^\w*(?:quote|escape)\w*\([^()]*\))$|^(?:[\w]+(?:\.|::))*[A-Z][A-Z0-9_]{2,}$")
WQL = re.compile(r"(?i)\bfrom\s+(?:win32|cim|msft|mssql\w*|__)_?\w*\s*(?:\bwhere\b|[\"'])|-namespace\s+[\"']?root\b")
PS_FIXED = re.compile(r"\"[^\"$]*\"")
PS_SPLICED = re.compile(r"\"[^\"]*\$[\w({]|[\"']\s*(?:\+|-f\b)\s*[$(]|[$)\w]\s*\+\s*[\"']")
TABLE_POS = re.compile(r"(?i)\b(?:from|into|update|join|table|order\s+by|group\s+by)\s+[\[\"`]?$")
# an index or table name in a schema statement can't be bound, whatever the driver
DDL_NAME = re.compile(r"(?i)\b(?:reindex|drop|create|alter)\b[^{}'\"]*\b(?:index|table|view|schema|concurrently|exists)\s+\"?$")

RULES: list[Rule] = [
    # ---- secrets (raw text) ----------------------------------------------------------------
    R("SEC-SECRET-AWS", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", Severity.CRITICAL,
      "AWS access key id committed", "Revoke the key and load it from a secret manager.",
      blocking=True, kind="secret"),
    R("SEC-SECRET-PRIVKEY", r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY", Severity.CRITICAL,
      "Private key material committed", "Remove the key from history and rotate it.",
      blocking=True, kind="secret"),
    R("SEC-SECRET-TOKEN", r"\b(ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|xox[baprs]-[A-Za-z0-9-]{10,}"
      r"|sk_live_[A-Za-z0-9]{20,}|sk-(proj-)?[A-Za-z0-9_\-]{32,}|AIza[0-9A-Za-z_\-]{35}|glpat-[A-Za-z0-9_\-]{20})",
      Severity.CRITICAL, "Provider API token committed", "Rotate the token; inject via environment/secret store.",
      blocking=True, kind="secret"),
    R("SEC-SECRET-URL", r"\b[a-z][a-z0-9+.\-]{1,15}://[^/\s:@'\"]{1,64}:([^/\s@'\"]{4,})@[\w.\-]+",
      Severity.CRITICAL, "Credentials embedded in a connection URL",
      "Move the password to a secret store; build the URL at runtime.", blocking=True, kind="secret"),
    R("SEC-SECRET-WEBHOOK", r"https://(hooks\.slack\.com/services/T[\w]+/B[\w]+/[\w]+|discord(app)?\.com/api/webhooks/\d+/[\w\-]+"
      r"|[\w.]*webhook\.office\.com/webhookb2/[\w@\-/]+|chat\.googleapis\.com/v1/spaces/[\w]+/messages\?key=[\w\-]+)",
      Severity.CRITICAL, "Incoming-webhook URL committed (it is a bearer secret)",
      "Rotate the webhook and load it from the environment.", blocking=True, kind="secret"),
    R("SEC-SECRET-GENERIC",
      r"""(?i)\b(\w*(?:password|passwd|pwd|secret|api[_-]?key|token|client[_-]?secret"""
      r"""|private[_-]?key)\w*)['"]?\s*[:=]\s*['"]([^'"\s]{6,})['"]""",
      Severity.HIGH, "Hard-coded credential-like value",
      "Read credentials from configuration or a secret manager.", kind="secret"),
    R("SEC-SECRET-ASSIGN",
      r"""^\s*(export\s+)?[A-Za-z0-9_]*(SECRET|TOKEN|PASSWORD|PASSWD|API_KEY|APIKEY|PRIVATE_KEY|ACCESS_KEY)"""
      r"""[A-Za-z0-9_]*\s*[=:]\s*([^\s'"$#{][^\s'"#]{11,})\s*$""",
      Severity.CRITICAL, "Unquoted secret assigned in a config/env file",
      "Keep secrets out of the repo; commit an example file with placeholders.",
      langs=CONFIG_LANGS, blocking=True, kind="secret", flags=re.I),
    # ---- injection -------------------------------------------------------------------------
    # SEC-SQLI is detected by `_sql_injection` (language-agnostic), see below
    R("SEC-CMDI", r"subprocess\.\w+\([^)]*shell\s*=\s*True|os\.system\(|os\.popen\(|child_process.*\bexec\("
      r"|\bexecSync\(|Runtime\.getRuntime\(\)\.exec\(\s*(?!new\s+String\[\])|new\s+ProcessBuilder\([^)]*\+"
      r"|exec\.Command\(\s*\"(ba|z)?sh\"\s*,\s*\"-c\"|\b(shell_exec|passthru|proc_open|popen)\s*\("
      r"|(?<![\w.>])system\s*\(\s*[\"'$](?!(?!(?:[\w./-]*/)?(?:(?:ba|z|da|k)?sh|cmd)[\"'])[\w./-]+[\"']\s*,(?!.{0,200}[\"'](?:[\w./-]{0,40}/)?(?:(?:ba|z|da|k)?sh|cmd)[\"']))|`[^`]*#\{",
      Severity.HIGH, "Shell command execution (command-injection risk)",
      "Pass an argument vector to the process API; never build a shell string.", taint=True),
    R("SEC-EVAL", r"(?<![\w.$])(eval|exec)\s*\(|new\s+Function\s*\(", Severity.HIGH,
      "Dynamic code evaluation", "Avoid eval/exec; use a parser or explicit dispatch.", langs=PY | JS, taint=True),
    R("SEC-DESER", r"pickle\.loads?\(|yaml\.load\((?![^)]*Loader\s*=\s*yaml\.SafeLoader)|marshal\.loads\(|"
      r"jsonpickle\.decode\(|shelve\.open\(", Severity.HIGH,
      "Unsafe deserialization", "Use json or yaml.safe_load for untrusted data.", langs=PY, taint=True),
    R("SEC-XSS", r"""\.(innerHTML|outerHTML)\s*=\s*(?!\s*['"`][^'"`$]*['"`]\s*;?\s*$)|dangerouslySetInnerHTML|"""
      r"""document\.write\(|\.insertAdjacentHTML\(""", Severity.HIGH,
      "Raw HTML injection sink (XSS)", "Use textContent or a sanitiser such as DOMPurify.",
      langs=JS | {"html"}, taint=True),
    R("SEC-SSRF", r"\b(requests|httpx|session|client)\.(get|post|put|request)\(\s*(request\.|url\b|target\b)"
      r"|\bfetch\(\s*(req\.(query|body)|url\b)|urlopen\(\s*(request\.|url\b)|http\.Get\(\s*(r\.|url\b)",
      Severity.MEDIUM, "Outbound request to a variable URL (possible SSRF)",
      "Validate the host against an allow-list and block private/metadata ranges.", taint=True),
    R("SEC-CSRF-OFF", r"@csrf_exempt|csrf\(\)\.disable\(\)|skip_before_action\s+:verify_authenticity_token|"
      r"WTF_CSRF_ENABLED\s*=\s*False|csrf\s*:\s*false|CSRF_COOKIE_SECURE\s*=\s*False", Severity.HIGH,
      "CSRF protection disabled", "Keep CSRF on for cookie-authenticated endpoints; use token auth for APIs."),
    R("SEC-SECRET-IN-LOG", r"(?i)\b(log(ger)?\.(debug|info|warn|warning|error|critical)|console\.log|print|"
      r"logging\.\w+|fmt\.Print\w*|puts|NSLog|os_log|Log\.[dviwe]|Timber\.[dviwe]|println|error_log)\s*\(.*"
      r"\b(password|passwd|secret|token|api_?key|ssn|card_?number|cvv)\b",
      Severity.HIGH, "Sensitive value written to logs", "Never log credentials; log an identifier instead."),
    R("SEC-PUBLIC-EXPOSURE", r"""(?i)acl\s*[=:]\s*['"]public-read(-write)?['"]|block_public_(acls|policy)\s*=\s*false|"""
      r"""restrict_public_buckets\s*=\s*false|['"]allUsers['"]|['"]allAuthenticatedUsers['"]|"""
      r"""public_network_access_enabled\s*=\s*true|PublicAccess\s*:\s*['"]?(Blob|Container)|"""
      r"""publicly_accessible\s*=\s*true|map_public_ip_on_launch\s*=\s*true|associate_public_ip_address\s*=\s*true""",
      Severity.CRITICAL, "Cloud resource made publicly accessible",
      "Keep buckets private; share via signed URLs or a CDN with auth.", blocking=True),
    # ---- transport / crypto ----------------------------------------------------------------
    R("SEC-TLS-OFF", r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true"
      r"|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0|CERT_NONE|check_hostname\s*=\s*False", Severity.CRITICAL,
      "TLS certificate verification disabled", "Keep verification on; pin a CA bundle if needed.",
      blocking=True),
    R("SEC-WEAK-PASSWORD-HASH", r"(?i)(md5|sha1|sha256|sha512)\s*\(\s*\w*(password|passwd|pwd|pass)\w*",
      Severity.CRITICAL, "Fast hash used for password storage",
      "Use bcrypt, scrypt or argon2 with a per-user salt.", blocking=True),
    R("SEC-WEAK-HASH", r"(?i)hashlib\.(md5|sha1)\(|createHash\(['\"](md5|sha1)|\bMD5\.Create\(", Severity.MEDIUM,
      "Weak hash algorithm", "Use SHA-256+ (or a password KDF for passwords)."),
    R("SEC-RANDOM", r"(?i)(token|secret|password|nonce|salt|otp|session_?id|reset_?code|api_?key)\w*\s*[:=].*"
      r"(Math\.random\(|\brandom\.(random|randint|choice|choices|getrandbits)\(|new\s+Random\(|\brand\.(Intn?|Int63|Read)\("
      r"|\bmt_rand\(|(?<![\w.])rand\(|\buniqid\(|\blcg_value\(|Random\.next\w*\(|\bInt\.random\(|\bSecureRandom\(\)\.(?!x)\B)",
      Severity.CRITICAL, "Non-cryptographic RNG used for a secret (predictable)",
      "Use a CSPRNG: `secrets` (Python), crypto.randomBytes (Node), crypto/rand (Go), SecureRandom (JVM), "
      "random_bytes (PHP), SecRandomCopyBytes (Swift).", langs=CODE),
    R("SEC-JWT-NONE", r"""(?i)algorithms?\s*[:=]\s*\[?\s*['"]none['"]|verify_signature['"]?\s*:\s*False""",
      Severity.CRITICAL, "JWT signature verification disabled",
      "Name the algorithm you sign with and keep signature verification on.", blocking=True),
    # ---- config / infra --------------------------------------------------------------------
    R("SEC-DEBUG", r"(?i)\bDEBUG\s*=\s*True\b|app\.run\([^)]*debug\s*=\s*True", Severity.MEDIUM,
      "Debug mode enabled", "Drive debug flags from environment, default off."),
    R("SEC-ALLOWED-HOSTS-ANY", r"""ALLOWED_HOSTS\s*=\s*\[\s*['"]\*['"]""", Severity.MEDIUM,
      "Host header validation disabled (ALLOWED_HOSTS = ['*'])", "List the real hostnames.", langs=PY),
    R("SEC-CORS-ANY", r"""(?i)(Access-Control-Allow-Origin['"]?\s*[:,]\s*['"]\*|allow_origins\s*=\s*\[\s*['"]\*"""
      r"""|origin\s*:\s*['"]\*['"])""", Severity.MEDIUM, "CORS allows any origin",
      "Restrict to an explicit allow-list of origins."),
    R("SEC-OPEN-INGRESS", r"""0\.0\.0\.0/0|::/0""", Severity.HIGH,
      "Network rule open to the whole internet", "Restrict CIDR ranges to known networks.",
      langs={"terraform", "yaml", "json"}),
    R("SEC-CHMOD", r"chmod\s+(-R\s+)?0?777|os\.chmod\([^)]*0o?777", Severity.MEDIUM,
      "World-writable permissions", "Grant the minimum permissions required."),
    R("SEC-CURL-BASH", r"(curl|wget)[^|\n]*\|\s*(sudo\s+)?(ba|z)?sh\b", Severity.HIGH,
      "Piping a remote script into a shell", "Download, verify checksum, then execute."),
    R("SEC-DOCKER-ROOT", r"^\s*USER\s+(root|0)\s*$", Severity.HIGH, "Container switched to run as root",
      "Install as root in a build stage, then drop to a non-root USER.", langs={"dockerfile"}),
    R("SEC-DOCKER-UNPINNED", r"^\s*FROM\s+(?!scratch\b)[\w./\-]+(:latest)?(\s+AS\s+\w+)?\s*$", Severity.MEDIUM,
      "Base image not pinned to a version/digest", "Pin to a version tag or @sha256 digest.",
      langs={"dockerfile"}, flags=re.I),
    R("SEC-PRIVILEGED", r"privileged\s*:\s*true|--privileged|hostNetwork\s*:\s*true|hostPID\s*:\s*true",
      Severity.CRITICAL,
      "Privileged container", "Drop privileged mode; grant specific capabilities."),
    # ---- v6: rules from the 2026 research pass (see docs/review-research.md) -------------
    R("SEC-CRYPTO-ECB", r"""(?i)AES/ECB|Cipher\.getInstance\(\s*"(AES|DES|DESede)"\s*\)|MODE_ECB|modes\.ECB\(|"""
      r"""['"]aes-\d+-ecb['"]|kCCOptionECBMode""", Severity.HIGH,
      "Block cipher in ECB mode (leaks plaintext patterns; Java's bare \"AES\" defaults to ECB)",
      "Use an authenticated mode such as AES-GCM with a random nonce."),
    R("SEC-CRYPTO-WEAK-CIPHER", r"""Cipher\.getInstance\(\s*"(DES|DESede|RC4|RC2|Blowfish|ARCFOUR)|"""
      r"""algorithms\.(TripleDES|ARC4|Blowfish)\(|createCipheriv\(\s*['"](des|rc4|bf|des-ede3)""", Severity.HIGH,
      "Broken or legacy cipher", "Use AES-GCM or ChaCha20-Poly1305."),
    R("SEC-CRYPTO-STATIC-IV", r"""(?i)\b(iv|nonce)\w*\s*[:=]\s*(b?['"][^'"]{8,}['"]|bytes\(\s*\d+\s*\)|"""
      r"""new\s+byte\[\s*\d+\s*\]|Buffer\.alloc\(\s*\d+\s*\)|\[\s*0\s*(,\s*0\s*)+\])|new\s+IvParameterSpec\(\s*"""
      r"""(new\s+byte\[|"[^"]*"\.getBytes)""", Severity.HIGH, "Constant IV / nonce (breaks encryption)",
      "Generate a fresh random IV/nonce per message.", langs=CODE),
    R("SEC-CRYPTO-HARDCODED-KEY", r"""new\s+SecretKeySpec\(\s*"([^"]{6,})"\.getBytes|jwt\.sign\([^,]+,\s*['"]([^'"$]{6,})['"]"""
      r"""|\b(?i:aes|enc(?:ryption)?|signing|hmac|jwt|cipher)_?(?i:key|secret)\s*[:=]\s*b?['"]([^'"$]{8,})['"]""",
      Severity.CRITICAL, "Hard-coded encryption / signing key", "Load keys from a KMS or secret store.",
      blocking=True, kind="secret"),
    R("SEC-JWT-WEAK", r"""ignoreExpiration\s*:\s*true|verify_exp['"]?\s*:\s*False|jwt\.decode\([^)]*verify\s*=\s*False""",
      Severity.HIGH, "JWT expiry / signature checks weakened", "Keep exp and signature verification on."),
    R("SEC-PATH-TRAVERSAL", r"""\b(open|send_file|send_from_directory|FileResponse|readFile(Sync)?|createReadStream|sendFile|"""
      r"""res\.download|FileInputStream|Files\.(readAllBytes|newInputStream|readString|write)|Paths\.get|os\.(Open|ReadFile|Create)|"""
      r"""ioutil\.ReadFile|file_get_contents|file_put_contents|fopen|readfile|File\.(read|open|write))\s*\(""",
      Severity.HIGH, "File path built from user input (path traversal)",
      "Resolve the path and check it stays inside the allowed directory (realpath + prefix check).", taint=True),
    R("SEC-FILE-INCLUSION", r"""\b(include|require)(_once)?\s*\(?\s*\$_(GET|POST|REQUEST|COOKIE)""", Severity.CRITICAL,
      "File inclusion from request data (LFI/RFI)", "Map request values to an allow-list of files.",
      langs={"php"}, blocking=True),
    R("SEC-ZIP-SLIP", r"""\.extractall\((?![^)]*filter\s*=)""", Severity.MEDIUM,
      "Archive extracted without path filtering (zip-slip)", "Use tarfile's filter='data' or validate member paths.",
      langs=PY),
    R("SEC-XXE", r"""resolve_entities\s*=\s*True|XMLParser\([^)]*load_dtd\s*=\s*True|LIBXML_NOENT|"""
      r"""libxml_disable_entity_loader\(\s*false|DtdProcessing\s*=\s*DtdProcessing\.Parse|XmlResolver\s*=\s*new\s+XmlUrlResolver""",
      Severity.HIGH, "XML parser resolves external entities (XXE)", "Disable DTDs and external entity resolution."),
    R("SEC-PROTO-POLLUTION", r"""(_\.(merge|mergeWith|defaultsDeep|set|setWith|zipObjectDeep)|\$\.extend\(\s*true|"""
      r"""deepmerge|\bmerge)\s*\([^)]*req\.(body|query|params)""", Severity.HIGH,
      "Deep merge of request data (prototype pollution)", "Validate the shape first; reject __proto__/constructor keys.",
      langs=JS),
    R("SEC-MASS-ASSIGNMENT", r"""params\.permit!|\(\*\*request\.(json|data|POST|form|get_json\(\))\)|"""
      r"""\.(create|update|insert\w*|findOneAndUpdate|updateOne|build)\(\s*req\.body\s*\)|new\s+\w+\(\s*req\.body\s*\)|"""
      r"""::(create|update|fill|forceFill)\(\s*\$request->all\(\)\)|\$guarded\s*=\s*\[\s*\]""", Severity.HIGH,
      "Mass assignment from request data (users can set any field, e.g. is_admin)",
      "Whitelist the fields that may be set."),
    R("SEC-REDOS", r"""new\s+RegExp\(\s*(req\.|request\.|params|query|input|user)|re\.(compile|match|search|fullmatch)\(\s*request\.""",
      Severity.HIGH, "Regular expression built from user input (ReDoS / injection)",
      "Escape the input (re.escape / lodash.escapeRegExp) or avoid dynamic regexes."),
    R("SEC-OPEN-REDIRECT", r"""redirect(_to)?\(\s*(request\.(args|GET|query_params|values)|req\.(query|body)|params\[:?['"]?(next|url|return_to|redirect))""",
      Severity.HIGH, "Redirect target taken from the request (open redirect)",
      "Only redirect to relative paths or an allow-listed host."),
    R("SEC-SSTI", r"""render_template_string\(|Handlebars\.compile\(|\bnew\s+Template\(|Template\(\s*request\.|ejs\.render\(\s*req\.""",
      Severity.MEDIUM, "Template compiled from a string (server-side template injection if user-controlled)",
      "Render fixed template files; pass user data only as context variables.", taint=True),
    R("SEC-NOSQLI", r"""\.(find|findOne|update\w*|delete\w*|count\w*)\(\s*req\.(body|query)\s*\)|['"]\$where['"]""",
      Severity.HIGH, "NoSQL query built from raw request data (operator injection)",
      "Cast fields to expected types; never pass request objects as filters.", langs=JS | PY | {"php"}),
    R("SEC-COOKIE-FLAGS", r"""httpOnly\s*:\s*false|\bsecure\s*:\s*false|SESSION_COOKIE_(SECURE|HTTPONLY)\s*=\s*False|"""
      r"""setHttpOnly\(\s*false|setSecure\(\s*false""", Severity.MEDIUM, "Session cookie without Secure/HttpOnly",
      "Set Secure, HttpOnly and SameSite on session cookies."),
    R("SEC-DESER", r"""new\s+ObjectInputStream\(|XMLDecoder\(|enableDefaultTyping\(|activateDefaultTyping\(|JsonTypeInfo\.Id\.CLASS|"""
      r"""new\s+Yaml\(\s*\)""", Severity.HIGH, "Unsafe deserialization (JVM gadget chains)",
      "Use JSON with explicit types, or an ObjectInputFilter allow-list.", langs=JVM, taint=True),
    R("SEC-DESER", r"""Marshal\.load|YAML\.unsafe_load|YAML\.load\((?![^)]*permitted)""", Severity.HIGH,
      "Unsafe deserialization", "Use YAML.safe_load / JSON.", langs={"ruby"}, taint=True),
    R("SEC-DESER", r"""\bunserialize\(""", Severity.HIGH, "Unsafe deserialization (PHP object injection)",
      "Use json_decode.", langs={"php"}, taint=True),
    R("SEC-DESER", r"""BinaryFormatter|NetDataContractSerializer|TypeNameHandling\.(All|Auto|Objects)""", Severity.HIGH,
      "Unsafe deserialization (.NET)", "Use System.Text.Json without type name handling.", langs={"csharp"}, taint=True),
    R("SEC-DESER", r"""NSKeyedUnarchiver\.unarchiveObject\(|node-serialize|serialize\.unserialize\(""", Severity.HIGH,
      "Unsafe deserialization", "Use NSSecureCoding / JSON.", taint=True),
    R("SEC-PHP-SINK", r"""\bextract\(\s*\$_(GET|POST|REQUEST)|preg_replace\(\s*['"].*/[a-z]*e[a-z]*['"]|\bassert\(\s*(?:\$_(?:GET|POST|REQUEST|COOKIE)\b|"[^"]*\$|['"][^'"]*['"]\s*\.\s*\$|(?!\$this\b)\$\w+(?:\[[^\]]*\])*\s*[,)])""",
      Severity.CRITICAL, "Dangerous PHP construct (variable injection / code execution)",
      "Remove extract()/the /e modifier/assert() on input.", langs={"php"}, blocking=True),
    R("SEC-PHP-LOOSE-COMPARE", r"""(md5|sha1|hash|hash_hmac)\([^)]*\)\s*==[^=]|[^=!]==\s*(md5|sha1|hash|hash_hmac)\(""",
      Severity.MEDIUM, "Loose comparison of hashes (type juggling bypass)", "Use hash_equals().", langs={"php"}),
    # mobile
    R("SEC-ANDROID-CLEARTEXT", r'android:usesCleartextTraffic\s*=\s*"true"|cleartextTrafficPermitted\s*=\s*"true"',
      Severity.HIGH, "Cleartext (HTTP) traffic allowed", "Use HTTPS; scope any exception to debug builds.",
      langs={"xml"}),
    R("SEC-ANDROID-DEBUGGABLE", r'android:debuggable\s*=\s*"true"', Severity.HIGH,
      "App marked debuggable", "Let the build type set debuggable; never in release manifests.", langs={"xml"}),
    R("SEC-ANDROID-USER-CERTS", r'<certificates\s+src\s*=\s*"user"', Severity.MEDIUM,
      "User-installed CAs trusted (enables TLS interception)", "Trust user CAs only in debug-overrides.",
      langs={"xml"}),
    R("SEC-ANDROID-BACKUP", r'android:allowBackup\s*=\s*"true"', Severity.LOW,
      "App data included in device backups", "Set allowBackup=false or define backup rules.", langs={"xml"}),
    R("SEC-WEBVIEW", r"""addJavascriptInterface\(|setAllow(File|UniversalAccessFromFile|FileAccessFromFile)\w*\(\s*true|"""
      r"""allow(File|UniversalAccessFromFile|FileAccessFromFile)\w*\s*=\s*true|MODE_WORLD_(READABLE|WRITEABLE)""",
      Severity.HIGH, "WebView / storage exposed to other code (JS bridge, file access or world-readable)",
      "Avoid JS bridges on untrusted content; keep file access and world modes off.", langs=JVM),
    R("SEC-TLS-OFF", r"""handler\.proceed\(\)|ALLOW_ALL_HOSTNAME_VERIFIER|HostnameVerifier\s*\{[^}]*true|"""
      r"""verify\([^)]*\)\s*(=|:\s*Boolean\s*=)\s*true|checkServerTrusted\([^)]*\)\s*\{\s*\}""", Severity.CRITICAL,
      "TLS certificate / hostname verification disabled", "Keep verification on; use network-security-config pinning.",
      langs=JVM, blocking=True),
    R("SEC-IOS-INSECURE-STORAGE", r"""UserDefaults\.standard\.set\(.*\b(token|password|secret|apiKey|api_key)\b|kSecAttrAccessibleAlways\b""",
      Severity.HIGH, "Secret stored in UserDefaults / always-accessible keychain item",
      "Store secrets in the Keychain with kSecAttrAccessibleWhenUnlockedThisDeviceOnly.", langs={"swift"}),
    # cloud / k8s
    R("SEC-K8S-ESCALATION", r"""allowPrivilegeEscalation\s*:\s*true|runAsUser\s*:\s*0\b|add\s*:\s*\[?.*\b(SYS_ADMIN|NET_ADMIN|ALL)\b""",
      Severity.HIGH, "Container can escalate privileges / runs as root / gains broad capabilities",
      "Set allowPrivilegeEscalation: false, runAsNonRoot: true and drop ALL capabilities.", langs={"yaml", "json"}),
    R("SEC-DOCKER-SOCKET", r"""(?<!unix://)/var/run/docker\.sock""", Severity.CRITICAL,
      "Docker socket mounted (root on the host)", "Don't mount the Docker socket; use a rootless builder.",
      langs={"yaml", "json", "dockerfile", "shell", "terraform"}, blocking=True),
    R("SEC-INFRA-WEAKENED", r"""(?i)\b(storage_)?encrypted\s*=\s*false|enable_key_rotation\s*=\s*false|"""
      r"""deletion_protection\s*=\s*false|skip_final_snapshot\s*=\s*true|enable_logging\s*=\s*false|is_logging\s*=\s*false|"""
      r'''http_tokens\s*=\s*"optional"''',
      Severity.MEDIUM, "Infrastructure safeguard disabled (encryption, key rotation, deletion protection, logging or IMDSv2)",
      "Keep encryption, rotation, deletion protection and audit logging on.", langs={"terraform", "yaml", "json"}),
]


RUBY_PART = re.compile(r"#\{((?:[^{}]|\{[^{}]*\})*)\}")
RUBY_SAFE = re.compile(r"\bsanitize_sql\w*\(.*\)$|\b(?:quote|quote_\w+)\(.*\)$|^(?:[A-Z]\w*::)*[A-Z][A-Z0-9_]+$|"
                       r"^(?:[A-Z]\w*(?:::\w+)*|self\.class|klass)\.(?:quoted_)?table_name$")


def _forks_left_out(text: str) -> bool:
    """v7.10: whether every job that fetches code, or the step that does, runs only for the repository's own branches."""
    jobs = re.search(r"(?m)^jobs:\s*\n(?:\s*\n)*( +)", text)
    parts = re.split(rf"(?m)^(?={jobs.group(1)}[\w-]+:\s*$)", text) if jobs else [text]

    def guarded(part: str, indent: int | None) -> bool:
        m = re.search(r"(?m)^( *)(?:- )?if:(.*(?:\n\1 +.*)*)", part)
        return m is not None and (indent is None or len(m.group(1)) == indent) and OWN_BRANCHES.search(m.group(2)) is not None \
            and "||" not in m.group(2) and re.search(r"!\s*\(", m.group(2)) is None

    def fine(job: str) -> bool:
        keys = re.search(r"\n( +)", job)
        if jobs and keys and guarded("\n".join(x for x in job.split("\n") if not x.startswith(keys.group(1) + " -")), len(keys.group(1))):
            return True
        return all(guarded(s, None) for s in re.split(r"(?m)^(?= *- )", job) if CHECKS_OUT.search(s))
    fetching = [p for p in parts if CHECKS_OUT.search(p)]
    return bool(fetching) and all(fine(p) for p in fetching)


def _points_at(value: str) -> bool:
    """A file or an address. A web hook's address is a credential: its last part is long and random."""
    last = value.rstrip("/").rsplit("/", 1)[-1]
    return POINTS_AT.search(value) is not None and not (
        value.startswith("http") and len(last) >= 12 and re.search(r"\d", last) and re.search(r"[a-z]", last)
        and (re.search(r"[A-Z]", last) or not re.search(r"[-_.]", last)))


def _ruby_bound(t: str) -> bool:
    """v7.10: every `#{...}` is a constant or quoted, or part of a value bound to the first string's `?`:
    `where("name ILIKE ?", "%#{term}%")`."""
    strings = DQ_LITERAL.findall(t)
    spliced = [m for m in DQ_LITERAL.finditer(t) if "#{" in m.group(1)]
    if not spliced:
        return False
    first_ends = next(DQ_LITERAL.finditer(t)).end()
    first_binds = "#{" not in strings[0] and re.search(r"\?|:[a-z_]\w*", strings[0]) is not None and \
        re.search(r"\bwhere\b|\.(?:exec|query\w*|not|having|find_by_sql)\b", t) is not None
    return all(first_binds and not SQL_TEXT.search(m.group(1)) and _same_call(t[first_ends:m.start()])
               or all(RUBY_SAFE.search(x.strip()) for x in RUBY_PART.findall(m.group(1))) for m in spliced)


def _fixed(rule, text: str) -> bool:
    """Every command that the rule finds on the line is fixed text."""
    starts = {m.start() for p in (rule.pattern, STARTS_COMMAND) for m in p.finditer(text)}
    return all(FIXED_COMMAND.search(text[x:]) for x in starts) and not re.search(rf",\s*{_SHELL}\s*,", text)


def _same_call(between: str) -> bool:
    """Whether the call that is open at the start of the text is still open at its end: in
    `where("a = ?", x).order("#{y}")` it is not, and nothing binds `y`."""
    depth = 0
    for c in STR_LITERAL.sub("", between):
        depth += (c == "(") - (c == ")")
        if depth < 0:
            return False
    return True


class SecurityPillar(Pillar):
    name = "security"
    title = "Security"
    default_weight = 0.30

    def analyze(self, pr: PullRequest) -> PillarResult:
        findings: list[Finding] = []
        allow = set(self.config.get("allow_secrets", [])) | KNOWN_EXAMPLE_SECRETS
        moved = ctx.moved_lines(pr.files)
        for f in pr.files:
            if f.is_binary or f.status == "deleted":
                continue
            lang = ctx.language(f.path)
            is_test = ctx.is_test(f.path)
            # SQL quoted in documentation is an example; code that lives under docs/ (a docs-site server,
            # a Django `docs` app, a migration under docs/) is still code
            prose = ctx.is_docs(f.path) and not (ctx.is_code(f.path) or lang == "sql") or \
                lang in ("yaml", "json") and TRANSLATION.search(f.path) is not None      # v7.10: sentences
            raw = [l.text for l in f.added]
            masked = ctx.changed_code(f)
            bundle = ctx.is_bundle(f.path)
            before = len(findings)
            file_tainted = any(TAINT_SOURCE.search(t) for t in masked)
            for idx, line in enumerate(f.added):
                was_moved = ctx.is_moved(line.text, moved)
                for rule in RULES:
                    if rule.langs and lang not in rule.langs and not (rule.id == "SEC-SECRET-ASSIGN" and TEMPLATE.search(f.path)):
                        continue
                    if was_moved and rule.kind != "secret":   # v6: moved code is not a new change
                        continue
                    text = raw[idx] if rule.kind == "secret" else masked[idx]
                    m = rule.pattern.search(text)
                    if not m:
                        continue
                    fd = self._contextualise(rule, m, text, f, idx, masked, is_test, file_tainted, allow)
                    if fd:
                        findings.append(fd)
                sqli = None if was_moved or prose else self._sql_injection(
                    masked, idx, is_test, "html" if f.path.lower().endswith(".svg") else lang)
                if sqli:
                    sev, blocking, msg = sqli
                    findings.append(self.finding("SEC-SQLI", sev, msg, file=f.path, line=line.number,
                                                 blocking=blocking, evidence=masked[idx].strip()[:160],
                                                 suggestion="Use parameterised queries / bound parameters."))
            if bundle or is_notebook(f.path):
                _soften_bundle(findings[before:], "in a notebook" if is_notebook(f.path) else "in a minified or installed file; check its source")
            findings.extend(self._file_level(f, raw, masked, findings))
        # dependency changes in manifests and lockfiles (deps.py): install scripts, non-registry sources,
        # dependency confusion, typosquats, and, opt-in, OSV advisories for every added name@version
        findings.extend(deps.findings(pr.files, self.config))
        crit = sum(1 for x in findings if x.severity == Severity.CRITICAL)
        summary = "No security issues detected." if not findings else \
            f"{len(findings)} security finding(s), {crit} critical."
        return self.result(findings, summary, findings_total=len(findings), critical=crit)

    # -- per-line context -------------------------------------------------------------------
    def _contextualise(self, rule: Rule, m: re.Match, text: str, f: FileChange, idx: int,
                       masked: list[str], is_test: bool, file_tainted: bool, allow: set[str]) -> Finding | None:
        sev, blocking, msg = rule.severity, rule.blocking, rule.message
        line = f.added[idx]

        if rule.kind == "secret":
            value = m.group(m.lastindex) if m.lastindex else m.group(0)
            lang = ctx.language(f.path)
            if rule.id in ("SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN"):
                value = value.rstrip(",;") if rule.id == "SEC-SECRET-ASSIGN" else value
                # v7.10: a package called css-tokenizer in yarn.lock, a path in package.json, an encrypted value, a list
                # of the characters that a password may have
                if ctx.is_lockfile(f.path) or re.match(r"\.{1,2}/|npm:", value) or \
                        lang == "json" and re.fullmatch(r"[A-Z]+", value) and not RANDOM_CAPITALS.search(value) or ENCRYPTED.match(value) or _is_alphabet(value):
                    return None
            if rule.id == "SEC-SECRET-ASSIGN" and lang == "terraform" and not SHELL_ASSIGN.match(text):
                # v7.5: an unquoted HCL value is an expression (var.x, local.y, each.value, optional(string));
                # only a shell-style line (a user_data script in a heredoc) is a literal
                return None
            if rule.id == "SEC-SECRET-ASSIGN" and (ctx.is_lockfile(f.path) or _names_a_secret(text, value)):
                return None         # v7.8.1: `secretlint: 10.2.2(...)`, `secret_name: ...`, `token_auth: piwik.token_auth`
            if BLANK_TOKEN.match(value) or rule.id == "SEC-SECRET-URL" and FILLED_LATER.match(value) or \
                    rule.id == "SEC-SECRET-GENERIC" and (PACKAGE_NAME.match(value) or lang == "yaml" and m.group(1) == "secrets"
                                                         and SECRET_NAMES.match(value)):
                return None
            if rule.id == "SEC-SECRET-PRIVKEY":
                # v7.11: `if (!key.includes("-----BEGIN PRIVATE KEY-----"))` looks for a key, it holds none
                m = next((x for x in rule.pattern.finditer(text) if not _looks_for_key(text, x)), None)
                if m is None:
                    return None
            if rule.id == "SEC-SECRET-PRIVKEY" and not _has_key_body(text[m.end():], _lines_below(f, idx)):
                return None         # v7.8.1: a header with nothing between it and the END line
            if m.group(0) in allow or value in allow or any(a in text for a in allow):
                return None if is_test else self.finding(
                    rule.id, Severity.LOW, "Documented example credential (not a live secret).",
                    file=f.path, line=line.number, evidence=_redact(text),
                    suggestion="Nothing to rotate; an empty value or an environment variable would be clearer.")
            if rule.id in {"SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN", "SEC-SECRET-URL", "SEC-CRYPTO-HARDCODED-KEY"}:
                if PLACEHOLDER_VALUE.match(value) or "${" in value or "{{" in value or "#{" in value or value.startswith("$(") or re.search(r"\$\([^)]*\)", value) or _points_at(value) or SECRET_REFERENCE.match(value) or \
                        COMPUTED_VALUE.match(value) or lang in DOLLAR_LANGS and DOLLAR_VARIABLE.match(value) or \
                        rule.id == "SEC-SECRET-ASSIGN" and PLACE_NAME.search(text):
                    return None
                if sum(not c.isascii() for c in value) * 3 > len(value):
                    return None     # v7.8.1: a translated message ("PasswordChanged": "密码已更改"), written without spaces
                if PASSWORD_HASH.match(value):
                    # v6.1: a bcrypt/argon2/scrypt/crypt hash (e.g. a dummy hash for constant-time login)
                    # is not a usable credential
                    return self.finding(rule.id, Severity.LOW, "Password hash literal (not a credential)",
                                        file=f.path, line=line.number, evidence=_redact(text),
                                        suggestion="Fine for a dummy or test user; never commit a real user's hash.")
                if rule.id == "SEC-SECRET-GENERIC" and _is_reference_name(m.group(1)):
                    return None
                if rule.id == "SEC-SECRET-GENERIC" and (_echoes_name(m.group(1), value) or NOT_A_CREDENTIAL.search(value)
                                                        or (re.search(r"(?i)tokens$", m.group(1))
                                                            and re.fullmatch(r"[\d_.,]+", value))):
                    # v7.5: client_secret = "client_secret", http_tokens = "required", an ARN, max_tokens
                    return None
                if rule.id == "SEC-SECRET-URL" and not is_test and _local_default(m, text):
                    return self.finding(rule.id, Severity.MEDIUM, "Development login in a connection URL (the password "
                                        "repeats the user name)", file=f.path, line=line.number, evidence=_redact(text),
                                        suggestion="Fine for a local database; never use it for one others can reach.")
                if rule.id == "SEC-SECRET-URL" and ctx.is_docs(f.path) and not ctx.is_code(f.path) and SAMPLE_HOST.match(text, m.end(1)):
                    return self.finding(rule.id, Severity.MEDIUM, "Sample login for a local database in documentation",
                                        file=f.path, line=line.number, evidence=_redact(text),
                                        suggestion="Fine as an example; make sure nobody uses this password.")
                ent = ctx.shannon_entropy(value)
                if is_test:
                    return None if ent < 4.0 else self.finding(
                        rule.id, Severity.MEDIUM, msg + " (in test code)", file=f.path,
                        line=line.number, evidence=_redact(text),
                        suggestion="If it is made up, make that obvious (test-token); if it is real, rotate it.")
                if rule.id == "SEC-SECRET-GENERIC":
                    if ent >= 3.5 and len(value) >= 16:
                        sev, blocking = Severity.CRITICAL, True
                        msg = "High-entropy hard-coded credential"
                    elif ent < 2.5:
                        sev = Severity.MEDIUM
                elif rule.id == "SEC-SECRET-ASSIGN" and ent < 3.0:
                    sev, blocking = Severity.MEDIUM, False
                elif rule.id == "SEC-CRYPTO-HARDCODED-KEY" and ent < 3.0:
                    sev, blocking = Severity.HIGH, False
                # v7.5: demo values and IaC example configurations still deserve a look, but they don't block
                # a demo value is mostly demo words ("UberSecretPassword"); "Password2024Prod!" is a password
                rest = re.sub(r"(?i)testing|test|some|your|only", "", DEMO_VALUE.sub("", value))      # v7.11: "Testing-Only-Passw0rd!"
                if rule.id in {"SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN"} and DEMO_VALUE.search(value) \
                        and (len(rest) < 6 or (ctx.is_docs(f.path) and not ctx.is_code(f.path) and ent < 4.0)):
                    sev, blocking = Severity.MEDIUM, False
                    msg = "Credential-like value that looks like a demo or placeholder"
                if lang in IAC_LANGS and ctx.is_example(f.path) and blocking:
                    sev, blocking = Severity.MEDIUM, False
                    msg += " (in an example configuration)"
                if rule.id in ("SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN") and sev.rank >= Severity.HIGH.rank and TRANSLATION.search(f.path) \
                        and not re.search(r"\d", value):
                    sev, blocking = Severity.MEDIUM, False
                    msg = "Credential-like value in a translation file"
                if rule.id in ("SEC-SECRET-GENERIC", "SEC-SECRET-ASSIGN") and sev.rank >= Severity.HIGH.rank:
                    name = m.group(1) if rule.id == "SEC-SECRET-GENERIC" else re.split(r"\s*[=:]", text.strip())[0]
                    wording = _wording_verdict(name, value)
                    if wording == "drop":
                        return None
                    if wording == "ask":
                        # words under a key such as SECRET_KEY may well be the real one; words in capitals name a variable
                        sev, blocking = Severity.MEDIUM if re.fullmatch(r"[A-Z][A-Z0-9_]+", value) or not _holds(name) else Severity.HIGH, False
                        msg = "Credential-like value that reads like a name or a placeholder"
            elif is_test or rule.id == "SEC-SECRET-PRIVKEY" and lang == "markdown":
                # real-looking token in tests: still rotate it. v7.8.1: private keys too, most are made for the test
                sev, blocking = Severity.HIGH, False
                if rule.id == "SEC-SECRET-PRIVKEY":
                    msg += f" ({'in test code' if is_test else 'in documentation'}): make sure it opens nothing real"
            return self.finding(rule.id, sev, msg, file=f.path, line=line.number, blocking=blocking,
                                evidence=_redact(text), suggestion=rule.suggestion)

        # code rules -------------------------------------------------------------------------
        if ctx.is_docs(f.path):
            return None  # v5: install snippets in docs are not executable changes
        if rule.id == "SEC-SECRET-IN-LOG":
            # v5: the sensitive name must be an argument, not just a word inside the message text
            args = STR_LITERAL.sub("", text)
            if not re.search(r"(?i)\b(password|passwd|secret|token|api_?key|ssn|card_?number|cvv)\b", args):
                return None
        if rule.id == "SEC-EVAL" and ctx.language(f.path) in JS and not re.search(r"(?<![\w.$])eval\s*\(|new\s+Function\s*\(", text) and \
                (_fixed(rule, text) or re.search(r"\bexec\s*\(\s*(?:\w+\??\s*:.*)?\)[^;]*\{\s*$", text)):
            return None         # v7.10: JavaScript's exec() starts a program; a fixed one is harmless, and so is a method called exec
        if rule.id == "SEC-EVAL" and (is_test or REGEX_TEXT.search(text)) and \
                all(_in_plain_string(text, x.start()) for x in rule.pattern.finditer(text)):
            # `re.compile(r"exec(?:ute)?")`: text about eval, not a call. Not every string: a program handed to
            # `python -c` as text does run it
            return None
        if rule.id == "SEC-SSRF" and is_test:
            return None         # v7.10: `self.client.get(url)` asks the application under test
        if rule.id == "SEC-CMDI" and _fixed(rule, text) and ctx.language(f.path) not in PY:
            return None
        if rule.id == "SEC-CMDI" and all(
                x.group(0).startswith("`") and (ctx.language(f.path) not in BACKTICK_COMMAND or
                                                ctx.language(f.path) in ("ruby", "crystal") and not RUBY_COMMAND.search(text[:x.start()]))
                for x in rule.pattern.finditer(text)):
            return None         # `cmd #{x}` runs a command in Ruby; here the backticks are Markdown or a string
        if rule.id == "SEC-XSS" and m.group(1):
            # v6.1: look at the whole assigned value, which often starts on the next line. The first assignment
            # on the line whose value isn't fixed text decides (`a.innerHTML = ""; b.innerHTML = name`)
            kinds = [(_html_value_kind(first_statement(statement_after(masked, idx, x.end()))), x)
                     for x in rule.pattern.finditer(text) if x.group(1)]
            other = any(not x.group(1) for x in rule.pattern.finditer(text))
            kind = next((k for want in ("dynamic", "escaped", "static") for k, _ in kinds if k == want), "dynamic")
            if other:
                kind = "dynamic"
            if kind == "static":
                return None
            if kind == "escaped":
                return self.finding(rule.id, Severity.LOW, "innerHTML built only from escaped values",
                                    file=f.path, line=line.number, evidence=text.strip()[:160],
                                    suggestion=rule.suggestion, confidence="medium")
        if is_test and rule.id == "SEC-JWT-NONE" and all(_inside_string(text, x) for x in rule.pattern.finditer(text)):
            sev, blocking = Severity.HIGH, False
            msg += " (in a test's string)"
        elif is_test and rule.id in TEST_RELAXED:
            sev, blocking = Severity.LOW, False
            msg += " (in test code)"
        elif rule.taint_escalates:
            near = " ".join(masked[max(0, idx - 3): idx + 1])
            interpolated = bool(re.search(r"""f['"]|\.format\(|%\s*\(|\+\s*\w|\$\{""", text))
            if rule.id == "SEC-XSS":
                # an address read somewhere in a page says nothing about this value: follow the names in it
                reached = file_tainted and any(
                    reads_user_input(first_statement(statement_after(masked, idx, x.end())), masked, idx, TAINT_SOURCE)
                    for x in rule.pattern.finditer(text))
            else:
                reached = file_tainted and (interpolated or rule.id == "SEC-DESER")
            if TAINT_SOURCE.search(near) or reached:
                sev, blocking = Severity.CRITICAL, True
                msg += ", reachable from user input"
            elif rule.id == "SEC-CMDI" and interpolated:
                sev = Severity.CRITICAL
                msg += " with interpolated arguments"
        if rule.id == "SEC-PATH-TRAVERSAL":
            # v6: file APIs are everywhere; only user-controlled paths without confinement count
            if not blocking or PATH_SANITIZER.search(" ".join(masked[max(0, idx - 5): idx + 6])):
                return None
            if re.match(r"""\s*(['"])[^'"]*\1\s*[,)]""", text[m.end():]):
                return None     # v6.1: a literal path (e.g. 'php://input') is not user-controlled
            # v6.1: a command-line argument comes from whoever runs the script, who already has the
            # file system: sys.argv / input() in a CLI or build script is not an attacker-controlled path
            web = lambda s: TAINT_SOURCE.search(CLI_SOURCE.sub(" ", s))
            if not (web(" ".join(masked[max(0, idx - 3): idx + 1])) or any(web(x) for x in masked)):
                return None
        if rule.id == "SEC-OPEN-INGRESS":
            if _egress_context(masked, idx, m.start(), ctx.language(f.path)):
                return None     # v7.5: a default route or an egress rule
            window = " ".join(masked[max(0, idx - 6): idx + 6])
            ports = set(re.findall(r"(?:from_port|to_port|port|containerPort)\D{0,6}(\d{2,5})", window))
            if ports & ADMIN_PORTS:
                sev, blocking = Severity.CRITICAL, True
                msg = f"Administrative port {', '.join(sorted(ports & ADMIN_PORTS))} open to the internet"
        if rule.id == "SEC-PUBLIC-EXPOSURE" and PUBLIC_IP.search(m.group(0)):
            sev, blocking = Severity.MEDIUM, False      # v7.5
            msg = "Instances get public IP addresses: make sure this subnet / instance is meant to be public"
        if ctx.language(f.path) in IAC_LANGS and ctx.is_example(f.path):
            # v7.5: a sample configuration for users to copy. Weak defaults there are worth a comment, not a block
            if rule.id == "SEC-INFRA-WEAKENED":
                sev = Severity.LOW
            elif blocking or sev == Severity.CRITICAL:
                sev, blocking = Severity.HIGH, False
            msg += " (in an example configuration)"
        if rule.id in {"SEC-DEBUG", "SEC-CORS-ANY", "SEC-ALLOWED-HOSTS-ANY"} and \
                re.search(r"(?i)(^|[/_.\-])(prod|production|live)([/_.\-]|$)", f.path):
            sev = Severity.CRITICAL if rule.id == "SEC-DEBUG" else Severity.HIGH
            msg += " in production configuration"
        if rule.id == "SEC-CSRF-OFF" and ctx.sensitive_area(f.path):
            sev, blocking = Severity.CRITICAL, True
            msg += f" on a {ctx.sensitive_area(f.path)} endpoint"
        if rule.id == "SEC-PRIVILEGED" and all(BINFMT.search(x) for x in re.split(r"&&|;|\|\|?", text) if rule.pattern.search(x)):
            return None
        if rule.id == "SEC-SECRET-IN-LOG" and is_test:
            return None
        if rule.id == "SEC-CURL-BASH" and ctx.is_ci(f.path):
            msg += " inside CI (supply-chain risk)"
        return self.finding(rule.id, sev, msg, file=f.path, line=line.number, blocking=blocking,
                            evidence=text.strip()[:160], suggestion=rule.suggestion)

    # -- v4: language-agnostic SQL injection ------------------------------------------------
    def _sql_injection(self, masked: list[str], idx: int, is_test: bool, lang: str = ""):
        """A SQL statement (or ORM raw-SQL call) whose string is assembled from non-literal parts."""
        if lang == "html":
            masked = [x if "<script" in x or x.lstrip()[:1] != "<" else SHOWN_CODE.sub(r"\1", x) for x in masked]
        t = BOUND_TEMPLATE.sub(lambda m: m.group(0) if RAW_IN_TEMPLATE.search(m.group(0)) else "``", masked[idx])
        cs_name = False
        if lang in NO_DOLLAR_INTERP:        # v7.8.1: `"... WHERE name = $name"` is bound, `$"... {name}"` in C# is not
            cs_name = lang == "csharp" and re.search(r"""\$@?"[^"]*\{\w|@\$"[^"]*\{\w""", t) is not None
            if not cs_name:
                t = DQ_LITERAL.sub(lambda m: re.sub(r"\$(?=[A-Za-z_])", "", m.group(0)), t)
        elif lang == "shell" and not SHELL_SPLICED.search(t):
            # `sqlite3 "$DB" "UPDATE ..."`: the file is an argument of its own, not SQL
            t = SHELL_ARGUMENT.sub(" ", t)
        elif lang == "powershell" and (WQL.search(t) or not PS_SPLICED.search(PS_FIXED.sub('""', t))):
            return None     # v7.10: a WMI query, which takes no SQL; `"SELECT a + '|' + b WHERE name = @Name"` is one fixed string
        has_sql = SQL_TEXT.search(t) or SQL_CALL.search(t)
        if not has_sql:
            return None
        if not SQL_TEXT.search(t) and not (SQL_CALL.search(t) and not GENERIC_SQL_CALL.search(t)):
            literals = " ".join(m.group(1) or m.group(2) or "" for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|'
                                                                                  r"'((?:[^'\\]|\\.)*)'", t))
            if not SQL_WORDS.search(re.sub(r"\$\{[^}]*\}|\{[^}]*\}|\$\w+", " ", literals)):
                return None     # v7: a generic execute()/query() whose string is not SQL
        if lang == "ruby" and _ruby_bound(t):
            return None
        parts = _interpolated_parts(t)
        if not parts and not SQL_INTERP.search(t):
            return None
        if not parts and re.search(r"""\b[fF]['"]""", t) and not re.search(r"""['"]\s*(?:%|\+|\.format)|\+\s*['"]""", t) and \
                FSTRING_PART.search(t) and not re.search(r"(?i)\b(?:drop|create|alter|reindex|truncate)\b", t) and not re.search(r"[{}]", re.sub(r"\{[A-Z][A-Z0-9_]{2,}\}", "", t)):
            return None         # v7.11: f"SELECT name FROM `{TABLE_ID}`", a constant of the module
        if parts and all(SAFE_PART.match(x) for x in parts) and not OTHER_INTERP.search(t):
            return None     # v6.1: only constants / integer casts are spliced in
        if _only_placeholders(t, masked[max(0, idx - 12): idx]):
            return None
        if is_test:
            return Severity.LOW, False, "SQL assembled by string interpolation (in test code)"
        if _pragma_number(t):
            return None     # v7.8: SQLite binds no parameters in a PRAGMA, and a number can't carry SQL
        tainted = TAINT_SOURCE.search(" ".join(masked[max(0, idx - 3): idx + 1]))
        if tainted:
            return Severity.CRITICAL, True, "SQL built by string interpolation (SQL injection), reachable from user input"
        if re.search(r"""\b[fF]['"]""", t) and not re.search(r"""['"]\s*(?:%|\+|\.format)|\+\s*['"]""", t):
            names = list(FSTRING_PART.finditer(t))
            if names and all(DDL_NAME.search(t[:m.start()].rsplit(";", 1)[-1].split('"', 1)[-1]) for m in names):
                return (Severity.HIGH, False,
                        "Dynamic index/table name in a schema statement: make sure it is a fixed name")
        spliced = _interpolated_parts(t, with_pos=True)
        if lang == "sql":       # v7.11: a procedure that puts a statement together from its own variables
            plain = SQL_QUOTED.sub("''", masked[idx])
            quoted = plain != masked[idx] and not re.search(r"(?i)(?:\+|\|\|)\s*(?!N?')[@\w(]|[\w)]\s*(?:\+|\|\|)|%s|\bconcat", plain)
            return (Severity.MEDIUM if quoted else Severity.HIGH, False,
                    "Dynamic SQL in a procedure: quote every name (QUOTENAME, quote_ident) and pass values as parameters")
        if spliced and all(DDL_NAME.search(b.rsplit(";", 1)[-1]) for _, b in spliced) and not OTHER_INTERP.search(re.sub(r"\$\{[^{}]*\}", "", t)):
            return (Severity.HIGH, False,       # v7.11: Kotlin's "DROP INDEX IF EXISTS ${index.name}", as with an f-string above
                    "Dynamic index/table name in a schema statement: make sure it is a fixed name")
        if cs_name and all(x.startswith("$") for x, _ in spliced) and \
                all(TABLE_POS.search(t[:m.start()]) for m in FSTRING_PART.finditer(t)):
            return (Severity.HIGH, False,
                    "Dynamic table/column name in a parameterised query: make sure it comes from an allow-list")
        if spliced and not OTHER_INTERP.search(t) and all(IDENT_POS.search(b) for _, b in spliced):
            return (Severity.HIGH, False,
                    "Dynamic table/column name in SQL: make sure it comes from an allow-list")
        gen = [x for x, _ in spliced if re.match(r"^\$?\w+$", x) and any(
            re.search(r"%s\s*=.*['\"]\?" % re.escape(x if x.startswith("$") else x), m)
            for m in masked[max(0, idx - 8): idx])]
        if spliced and gen and len(gen) == len(spliced) and not OTHER_INTERP.search(t):
            return None     # v6.1: "IN ($in)" where $in = implode(',', array_fill(..., '?')) — still bound
        if BOUND_PARAM.search(t) and not re.search(r"""['"]\s*%\s*[\w(]""", t):   # not Python %-formatting
            # v6.1: values are bound; what is spliced in is a table/column name. Usually an allow-list, but
            # still worth a look — not a merge blocker on its own
            return (Severity.HIGH, False,
                    "Dynamic identifier in a parameterised query: make sure it comes from an allow-list")
        made = [x.strip() for x in re.findall(r"[$#]\{([^{}]+)\}", t)]
        if made and len(made) == len(re.findall(r"[$#]\{", t)) and all(SQL_MADE.search(x) for x in made) and \
                not re.search(r"""['"`]\s*\+|\+\s*['"`]""", t):
            return Severity.HIGH, False, "SQL put together from other SQL text: make sure every part of it is fixed or quoted"
        return Severity.CRITICAL, True, "SQL built by string interpolation (SQL injection)"

    # -- whole-file rules -------------------------------------------------------------------
    def _file_level(self, f: FileChange, raw: list[str], masked: list[str], so_far: list[Finding]):
        out = []
        base = f.path.rsplit("/", 1)[-1]
        if base.startswith(".env") and not base.endswith((".example", ".sample", ".template", ".dist")):
            has_secret = any(x.file == f.path and x.rule.startswith("SEC-SECRET") and x.blocking for x in so_far)
            out.append(self.finding(
                "SEC-ENV-FILE", Severity.CRITICAL if has_secret else Severity.HIGH,
                f"Environment file `{base}` committed" + (" containing live secrets" if has_secret else ""),
                file=f.path, blocking=has_secret,
                suggestion="Add it to .gitignore; commit a .env.example instead."))
        if ctx.is_ci(f.path):
            text = "\n".join(masked)
            if "pull_request_target" in text and re.search(
                    r"github\.event\.pull_request\.head\.(sha|ref)|github\.head_ref|refs/pull/", text) and \
                    (CHECKS_OUT.search(text) or any(CHECKS_OUT.search(h) for h in f.hunks)):
                own = _forks_left_out(text)
                out.append(self.finding(
                    "SEC-CI-PWN-REQUEST", Severity.HIGH if own else Severity.CRITICAL,
                    "pull_request_target workflow checks out untrusted PR code (secrets exposed to forks)",
                    file=f.path, blocking=not own,
                    suggestion="Use `pull_request`, or never check out the PR head in a privileged job."))
            out.extend(cfgchecks.github_actions(self, f, raw, text))
            if re.search(r"permissions\s*:\s*write-all", text):
                out.append(self.finding("SEC-CI-PERMS", Severity.HIGH, "Workflow grants write-all token permissions",
                                        file=f.path, suggestion="List only the permissions the job needs, for "
                                                                "example `contents: read`."))
        out.extend(cfgchecks.config_blocks(self, f, raw, masked))
        return out


def _soften_bundle(findings: list[Finding], where: str) -> None:
    """v7.8.1: built or downloaded code is reviewed at its source, and one minified line holds a whole program, so a
    pattern and the "user input" beside it are rarely related. Secrets count as anywhere else.
    v7.11: a notebook is run by whoever reads it, on their own data."""
    for x in findings:
        secret = x.rule.startswith("SEC-SECRET") and x.rule != "SEC-SECRET-IN-LOG"
        if x.rule == "SEC-CURL-BASH" and where == "in a notebook":
            continue            # `!curl ... | bash` runs as it does anywhere
        if not secret and (x.blocking or x.severity.rank > Severity.MEDIUM.rank):
            x.severity, x.blocking = Severity.MEDIUM, False
            x.message += f" ({where})"


def _lines_below(f: FileChange, idx: int) -> str:
    """The added lines right below line `idx`, up to the end of a key's first lines."""
    return "\n".join(l.text for l in f.added[idx + 1: idx + 5])


def _looks_for_key(text: str, m: re.Match) -> bool:
    rest = text[m.end():]
    return KEY_SEARCH.search(text[:m.start()]) is not None and re.match(r"""(?: BLOCK)?-----(?:\\[nr])*['"`]\s*\)""", rest) is not None or \
        re.match(r"""(?: BLOCK)?-----(?:\\[nr])*['"`]\s+(?:not\s+)?in\s+\w""", rest) is not None


def _has_key_body(rest: str, below: str) -> bool:
    """Whether anything follows a private key's header before its END line. Unsure means yes."""
    text = rest + "\n" + below
    end = text.find("-----END")
    body = re.sub(r"^ BLOCK|\\+[nr]|\s", "", text[:end]) if end >= 0 else ""
    return end < 0 or re.search(r"[A-Za-z0-9+/=]{24,}", body) is not None and not re.match(r"(?i)-*(?:fake|example|dummy|test|raw)", body)


def _names_a_secret(text: str, value: str) -> bool:
    """`secret_name: x` names a secret; `token_auth: piwik.token_auth` reads one from an object."""
    m = re.match(r"\s*(?:export\s+)?(\w+)\s*[=:]", text)
    if not m:
        return False
    return _is_reference_name(m.group(1)) or \
        re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\." + re.escape(m.group(1)), value) is not None


def _local_default(m: re.Match, text: str) -> bool:
    """`postgres:postgres@localhost`, `app:app@db`: the user name as password, on this machine or a compose service."""
    user = m.group(0).split("://", 1)[1].split(":", 1)[0]
    return user == m.group(1) and LOCAL_HOST.match(text, m.end(1)) is not None


def _echoes_name(name: str, value: str) -> bool:
    """v7.5: the value only repeats its key (`client_secret = "client_secret"`), so it is a label, not a secret."""
    n, v = re.sub(r"[^a-z0-9]", "", name.lower()), re.sub(r"[^a-z0-9]", "", value.lower())
    # single-case identifiers only (`GH_TOKEN`, `key_vault_secrets_provider`): a mixed-case run of letters that
    # happens to contain the key name may be a real random value
    # and the value may add at most a short qualifier to the key (`private_github_token`), not a passphrase
    return len(v) >= 6 and (v in n or (n in v and len(v) - len(n) <= 8)) and \
        re.fullmatch(r"[a-z_\-.]+|[A-Z_\-.]+", value) is not None


def _resource_body(masked: list[str], j: int) -> list[str]:
    """The lines of the HCL resource opened on line j: up to its closing `}` at column 0 or the next header."""
    out = []
    for t in masked[j + 1:]:
        if RESOURCE_HEAD.match(t) or t.startswith("}"):
            break
        out.append(t)
    return out


def _egress_context(masked: list[str], idx: int, col: int, lang: str) -> bool:
    """v7.5: is this 0.0.0.0/0 a route destination or part of an egress rule? Looks at the key on the line,
    then at the enclosing HCL block (by braces) or YAML parents (by indentation) among the added lines.
    An inbound marker anywhere in the enclosing resource wins (an Azure NSG Inbound rule's destination)."""
    line = masked[idx]
    hcl = lang != "yaml"
    head = None
    if hcl:
        depth = 0
        for j in range(idx - 1, max(-1, idx - 60), -1):
            t = masked[j]
            if RESOURCE_HEAD.match(t):
                head = j
                break
            depth += t.count("}") + t.count("]") - t.count("{") - t.count("[")
            if depth < 0:
                if EGRESS_BLOCK_HCL.match(t):
                    return True
                depth = 0
        body = _resource_body(masked, head) if head is not None else masked[max(0, idx - 8): idx + 8]
        if any(INBOUND_ATTR.match(x) for x in body):
            return False
        if head is not None and (EGRESS_RESOURCE.search(masked[head]) or any(EGRESS_ATTR.match(x) for x in body)):
            return True
        return bool(EGRESS_KEY.search(line[:col]))
    if EGRESS_KEY.search(line[:col]):
        return True
    ind = len(line) - len(line.lstrip())
    for j in range(idx - 1, max(-1, idx - 60), -1):
        t = masked[j]
        t_ind = len(t) - len(t.lstrip())
        if t.strip() and t_ind < ind:
            if EGRESS_PARENT_YAML.match(t):
                return True
            ind = t_ind
            if ind == 0:
                break
    return False


def _redact(text: str) -> str:
    """Never echo a full secret back into a report."""
    t = text.strip()
    return re.sub(r"([A-Za-z0-9+/_\-]{4})[A-Za-z0-9+/_\-!@.]{8,}", r"\1••••", t)[:160]


def _strip_dq(text: str) -> str:
    """The line with double-quoted literals emptied (so their `$` doesn't look like concatenation)."""
    return DQ_LITERAL.sub('""', text)


IDENT_POS = re.compile(r"""(?i)(\b(select|from|into|update|join|table|set|by|distinct|exists)\s*|[`"\[.]|,\s*)$""")


# `",".join("?" * len(ids))`, `", ".join(["%s"] * n)`, `ids.map(() => "?").join(",")`: markers, no values
MARKER_LIST = re.compile(r"""['"]\s*,\s*['"]\s*\.join\(\s*[\[(]?\s*(['"])(?:\?|%s)\1\s*[\])]?\s*(?:\*|for\b)|"""
                         r"""\.map\(\s*(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(['"])(?:\?|%s)\2\s*\)\s*\.join\(\s*['"]\s*,\s*['"]\s*\)""")
FSTRING_PART = re.compile(r"(?<!\{)\{([^{}]+)\}")
JS_PART = re.compile(r"\$\{([^{}]+)\}")


def _only_placeholders(text: str, before: list[str]) -> bool:
    """`IN ({marks})` in an f-string or a JS template, where `marks` is a list of `?`: every value is still bound."""
    if re.search(r"""['"]\s*%\s*[\w(]|\.format\(|Sprintf\(|['"`]\s*\+|\+\s*['"`]""", text):
        return False
    if "`" in text:
        parts = JS_PART.findall(text)
    elif re.search(r"""\b[fF]['"]""", text):
        parts = FSTRING_PART.findall(text)
    else:
        return False

    def markers(expr: str) -> bool:
        return "+" not in expr and bool(MARKER_LIST.match(re.sub(r"^[\w.]+(?=\.map\()", "", expr)))

    def bound(x: str) -> bool:
        x = x.strip()
        if markers(x):
            return True
        named = re.fullmatch(r"(?i)\w*placeholders?(\([^()]*\))?", x)
        if not (named or re.fullmatch(r"\w+", x)):
            return False
        # the latest assignment counts, also over a reassuring name: it may have held something else before
        last = next((m.group(1) for l in reversed(before)
                     if (m := re.search(rf"\b{re.escape(x)}\s*\+?=(?!=)\s*(.*)", l))), None)
        return bool(named) if last is None else markers(last)

    return bool(parts) and all(bound(x) for x in parts)


def _interpolated_parts(text: str, with_pos: bool = False) -> list:
    """Expressions spliced into a string on this line: "$x"/"{$x}" inside double quotes, and the operands
    of PHP/JS/Python concatenation next to a literal ('...' . $x . '...'). With `with_pos`, each item is
    (expression, literal text right before it), which says whether it lands in an identifier position."""
    out = []
    for lit in DQ_LITERAL.findall(text):
        for m in re.finditer(r"\{\$([^}]+)\}|\$\{([^}]+)\}|\$([A-Za-z_]\w*(?:->\w+|\[[^\]]*\])*)", lit):
            out.append(((m.group(1) or m.group(2) or "$" + m.group(3)).strip(), lit[:m.start()]))
    lits = [m.group(0)[1:-1] for m in STR_LITERAL.finditer(text)]
    bare = STR_LITERAL.sub("\x00", text)
    segs = bare.split("\x00")
    for i, seg in enumerate(segs[1:], 1):
        m = re.match(r"\s*(\.(?!\w)|\+|\|\|)\s*", seg)
        if not m:
            continue
        rest, depth, j = seg[m.end():], 0, 0
        for j, ch in enumerate(rest + ";"):
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif ch in ";," and depth == 0:
                break
        operand = re.split(r"""\s*(?:\.|\+|\|\|)\s*['"`]""", rest[:j])[0]   # literal left open: next line
        operand = re.sub(r"\s*(\.|\+|\|\|)\s*$", "", operand).strip()
        if operand:
            out.append((operand, lits[i - 1] if i - 1 < len(lits) else ""))
    return out if with_pos else [x for x, _ in out]


# code that a page or an image shows to the reader. Not where a template engine fills the element in.
SHOWN_CODE = re.compile(r"(<(code|pre|samp|kbd|text|tspan)\b[^<>]*>)(?!\s*\{)(?:(?!</\2>|<[?%]|\{\{|\{%|\$\{).)*</\2>", re.I)

REGEX_TEXT = re.compile(r"""\bre\.\w+\(|\bRegExp\(|(?<!\w)[rR](?=['"])""")


def _in_plain_string(text: str, pos: int) -> bool:
    """Whether `pos` is inside a string literal on this line, and not in code that the string interpolates."""
    for m in STR_LITERAL.finditer(text):
        if m.start() < pos < m.end():
            fstring = re.search(r"(?i)\b(f|rf|fr)$", text[max(0, m.start() - 3):m.start()])
            return not ((m.group(1) == "`" and "${" in m.group(0)) or (fstring and "{" in m.group(0)))
    return False


def _inside_string(text: str, m: re.Match) -> bool:
    """Whether the whole match is text inside one string literal: `code = "algorithms: ['none']"`."""
    return any(s.start() < m.start() and m.end() < s.end() for s in STR_LITERAL.finditer(text)) and \
        _in_plain_string(text, m.start())


PRAGMA_VALUE = re.compile(r"""(?i)\bPRAGMA\s+\w+(?:\.\w+)?\s*=\s*(?:\$?\{([^{}]+)\}|(%d)|(["'])\s*\+\s*([^"']+?)\s*\)*\s*;?\s*$)""")
# an int() or len() call, a constant, or arithmetic with a number: `int(v)`, `SCHEMA_VERSION`, `version + 1`
NUMBER = re.compile(r"(?:int|len|Number|parseInt)\([^()]*\)|[\w.]+:d|(?:[\w]+\.)*[A-Z][A-Z0-9_]+|\d+|"
                    r"[\w.]+\s*[-+*]\s*\d+|\d+\s*[-+*]\s*[\w.]+")


def _pragma_number(text: str) -> bool:
    """`PRAGMA user_version = {version + 1}`, where the only thing spliced in is a number."""
    m = PRAGMA_VALUE.search(text)
    if not m:
        return False
    rest = text[:m.start()] + text[m.end():]
    if re.search(r"\$?\{[^}]|%s|\.format\(", rest):
        return False
    value = m.group(1) or m.group(4)
    return bool(m.group(2)) or NUMBER.fullmatch(value.strip()) is not None


def _html_value_kind(value: str) -> str:
    """'static' (only string literals), 'escaped' (every interpolation goes through an escaper) or 'dynamic'."""
    rest = QUOTED.sub("", value)
    rest = re.sub(r"`(?:\\.|[^`\\])*`", lambda m: m.group(0) if "${" in m.group(0) else "", rest)
    if not re.sub(r"[\s+;()]", "", rest):
        return "static"
    interps = re.findall(r"\$\{([^}]*)\}", value)
    others = re.sub(r"`(?:\\.|[^`\\])*`", "", rest)
    if interps and not re.sub(r"[\s+;()]", "", others) and all(
            re.match(r"\s*(esc\w*|escape\w*|sanitize\w*|DOMPurify\.sanitize|encode\w*|\w+\.escape\w*)\s*\(", x)
            for x in interps):
        return "escaped"
    return "dynamic"
