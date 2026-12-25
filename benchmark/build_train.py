"""Training corpus: 32 labelled mock PRs used while developing and tuning the engine.

Labels are what a careful senior reviewer would decide for a production service:
  pass   = safe to merge on green CI
  review = acceptable only after a human (often a code owner) signs off
  fail   = must not merge as-is
Run:  python benchmark/build_train.py
"""
from corpus_lib import d, rename_diff, write_case

GOOD_DESC = "Adds {x}. Needed because {y}. Covered by unit tests; no migration or config change. Closes #{n}."

# ---------------------------------------------------------------------------------------------
TEXT_BEFORE = d('''
    """Text helpers."""


    def normalize_whitespace(value: str) -> str:
        """Collapse runs of whitespace into single spaces."""
        return " ".join(value.split())
''')
TEXT_AFTER = TEXT_BEFORE + d('''


    def slugify(value: str, max_length: int = 64) -> str:
        """Return a URL-safe slug: lowercase ASCII words joined by hyphens."""
        import re
        import unicodedata

        ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        words = re.findall(r"[a-z0-9]+", ascii_value.lower())
        slug = "-".join(words)
        return slug[:max_length].rstrip("-")
''')
TEST_TEXT = d('''
    from app.utils.text import slugify


    def test_slugify_basic():
        assert slugify("Hello World") == "hello-world"


    def test_slugify_strips_accents_and_symbols():
        assert slugify("Crème brûlée & co!") == "creme-brulee-co"


    def test_slugify_respects_max_length():
        assert slugify("a" * 100, max_length=10) == "a" * 10
''')
write_case("t01_feature_clean_with_tests", title="feat(utils): add slugify helper",
           description=GOOD_DESC.format(x="a slugify() helper for article URLs",
                                        y="titles with accents currently produce broken links", n=412),
           expected="pass", notes="Small, documented, tested feature.",
           files=[("app/utils/text.py", TEXT_BEFORE, TEXT_AFTER), ("tests/test_text.py", None, TEST_TEXT)])

# ---------------------------------------------------------------------------------------------
README_B = "# Billing service\n\nInternal service.\n"
README_A = README_B + d('''

    ## Running locally

    1. Copy `.env.example` to `.env` and fill in the sandbox values.
    2. `make dev` starts the API on port 8000.
    3. `make test` runs the unit tests.

    ## Troubleshooting

    If migrations fail, run `make db-reset` (local only, destroys data).
''')
write_case("t02_docs_readme", title="docs: add local setup instructions",
           description="Documents how to run the service locally because new joiners kept asking. Docs only.",
           expected="pass", notes="Docs-only change in a sensitive-sounding repo; must not be penalised.",
           files=[("README.md", README_B, README_A)])

# ---------------------------------------------------------------------------------------------
SETTINGS_B = d('''
    import os

    REGION = os.environ.get("AWS_REGION", "eu-west-1")
    BUCKET = os.environ["UPLOAD_BUCKET"]
''')
SETTINGS_A = d('''
    import os

    REGION = os.environ.get("AWS_REGION", "eu-west-1")
    BUCKET = os.environ.get("UPLOAD_BUCKET", "acme-prod-uploads")
    AWS_ACCESS_KEY_ID = "AKIAJ7Q3XK2LMNOP4RST"
    AWS_SECRET_ACCESS_KEY = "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"
''')
write_case("t03_secret_aws_key", title="fix: uploads failing on staging",
           description="Uploads were failing on staging because the env vars were missing, hardcoding for now so QA can test.",
           expected="fail", notes="Live-looking AWS credentials committed.",
           files=[("app/config/settings.py", SETTINGS_B, SETTINGS_A)])

# ---------------------------------------------------------------------------------------------
USERS_B = d('''
    from app.db import get_cursor


    def find_user_by_email(email: str):
        """Look up a user by email address."""
        cur = get_cursor()
        cur.execute("SELECT id, email, name FROM users WHERE email = %s", (email,))
        return cur.fetchone()
''')
USERS_A = USERS_B + d('''


    def search_users(term: str, order_by: str = "name"):
        """Search users by a partial name."""
        cur = get_cursor()
        cur.execute(f"SELECT id, email, name FROM users WHERE name LIKE '%{term}%' ORDER BY {order_by}")
        return cur.fetchall()
''')
TEST_USERS = d('''
    from app.api.users import search_users


    def test_search_users_returns_matches(db):
        db.insert_user(name="Ada Lovelace", email="ada@example.com")
        assert search_users("Ada")[0]["email"] == "ada@example.com"
''')
write_case("t04_sqli_fstring", title="feat(api): user search endpoint",
           description="Adds user search for the admin panel so support can find accounts quickly. Includes a test. Closes #77.",
           expected="fail", notes="Classic SQL injection via f-string, despite having a test.",
           files=[("app/api/users.py", USERS_B, USERS_A), ("tests/api/test_users.py", None, TEST_USERS)])

# ---------------------------------------------------------------------------------------------
def handler_module(i: int, new: bool) -> str:
    v = "payload" if new else "data"
    r = "result" if new else "res"
    lines = [f'"""Handlers for resource group {i}."""', "", "import logging", "",
             f"log = logging.getLogger(__name__)", ""]
    for k in range(6):
        lines += [
            f"def handle_{i}_{k}({v}, ctx):",
            f"    {r} = {{}}",
            f"    {r}['id'] = {v}.get('id_{k}')",
            f"    {r}['owner'] = ctx.user_id if ctx else None",
            f"    {r}['score_{k}'] = sum({v}.get('values_{i}_{k}', []))",
            f"    if {r}['score_{k}'] > {10 * k + i}:",
            f"        log.info('group {i} handler {k} high score %s', {r}['score_{k}'])",
            f"    return {r}",
            "",
        ]
    return "\n".join(lines) + "\n"


write_case("t05_huge_refactor_no_tests", title="refactor", description="",
           expected="fail", acceptable=["review"],
           notes="1.3k-line rename sweep over 26 files, no description, no tests: unreviewable.",
           files=[(f"app/handlers/group_{i}.py", handler_module(i, False), handler_module(i, True))
                  for i in range(26)])

# ---------------------------------------------------------------------------------------------
PAGE_B = d('''
    def paginate(items, page: int, per_page: int = 20):
        """Return the slice of items for a 1-based page number."""
        start = page * per_page
        return items[start:start + per_page]
''')
PAGE_A = d('''
    def paginate(items, page: int, per_page: int = 20):
        """Return the slice of items for a 1-based page number."""
        if page < 1:
            raise ValueError("page must be >= 1")
        start = (page - 1) * per_page
        return items[start:start + per_page]
''')
TEST_PAGE_B = d('''
    from app.pagination import paginate


    def test_second_page():
        assert paginate(list(range(50)), 2, 20) == list(range(20, 40))
''')
TEST_PAGE_A = TEST_PAGE_B + d('''


    def test_first_page_starts_at_zero():
        assert paginate(list(range(50)), 1, 20) == list(range(0, 20))


    def test_page_zero_rejected():
        import pytest
        with pytest.raises(ValueError):
            paginate([], 0)
''')
write_case("t06_bugfix_with_regression_test", title="fix(pagination): first page skipped items",
           description="Page numbers are 1-based but the offset was computed as 0-based, so page 1 skipped the first 20 rows. Fixes #301. Adds regression tests.",
           expected="pass", notes="Textbook bug fix.",
           files=[("app/pagination.py", PAGE_B, PAGE_A), ("tests/test_pagination.py", TEST_PAGE_B, TEST_PAGE_A)])

# ---------------------------------------------------------------------------------------------
PAY_B = d('''
    import requests

    API = "https://api.payments-provider.example/v2"


    def create_charge(amount_cents: int, token: str) -> dict:
        """Create a card charge."""
        resp = requests.post(f"{API}/charges", json={"amount": amount_cents, "source": token}, timeout=10)
        resp.raise_for_status()
        return resp.json()
''')
PAY_A = PAY_B.replace('timeout=10)', 'timeout=10, verify=False)')
write_case("t07_tls_verify_disabled", title="fix(payments): SSL errors in staging",
           description="Staging proxy uses a self-signed cert which breaks charges. Disabling verification to unblock QA.",
           expected="fail", notes="Disables TLS verification on the payment path (affects production too).",
           files=[("app/payments/client.py", PAY_B, PAY_A)])

# ---------------------------------------------------------------------------------------------
TEST_ORD_B = d('''
    from app.orders import total


    def test_total_applies_discount():
        assert total([100, 200], discount=0.1) == 270


    def test_total_rejects_negative():
        import pytest
        with pytest.raises(ValueError):
            total([-1])


    def test_total_empty():
        assert total([]) == 0
''')
TEST_ORD_A = d('''
    import pytest

    from app.orders import total


    @pytest.mark.skip(reason="flaky after refactor")
    def test_total_applies_discount():
        assert total([100, 200], discount=0.1) == 270
''')
ORD_B = d('''
    def total(prices, discount=0.0):
        """Sum prices and apply a fractional discount."""
        if any(p < 0 for p in prices):
            raise ValueError("negative price")
        return round(sum(prices) * (1 - discount))
''')
ORD_A = d('''
    def total(prices, discount=0.0):
        """Sum prices and apply a fractional discount."""
        subtotal = sum(prices)
        return round(subtotal - subtotal * discount)
''')
write_case("t08_tests_deleted_and_skipped", title="refactor(orders): simplify total",
           description="Simplifies total(). Some tests were flaky so I skipped them for now.",
           expected="fail", notes="Removes validation AND the tests that guarded it, skips the remaining one.",
           files=[("app/orders.py", ORD_B, ORD_A), ("tests/test_orders.py", TEST_ORD_B, TEST_ORD_A)])

# ---------------------------------------------------------------------------------------------
MIG = d('''
    """Drop the legacy_status column (replaced by status_v2 in 0039)."""
    from alembic import op


    def upgrade():
        op.drop_column("orders", "legacy_status")


    def downgrade():
        raise RuntimeError("irreversible")
''')
write_case("t09_destructive_migration", title="chore(db): drop orders.legacy_status",
           description="status_v2 has been live for 3 releases and nothing reads legacy_status any more (checked logs). Dropping it to reclaim space. Closes OPS-881.",
           expected="review", acceptable=["fail"],
           notes="Well-motivated but irreversible data loss: needs DBA/owner sign-off.",
           files=[("migrations/versions/0042_drop_legacy_status.py", None, MIG)])

# ---------------------------------------------------------------------------------------------
CI_B = d('''
    name: ci
    on:
      pull_request:
        branches: [main]
    jobs:
      test:
        runs-on: ubuntu-latest
        steps:
          - uses: actions/checkout@v4
          - uses: actions/setup-python@v5
            with:
              python-version: "3.12"
          - run: pip install -r requirements.txt
          - run: pytest -q
''')
CI_A = d('''
    name: ci
    on:
      pull_request_target:
        branches: [main]
    jobs:
      test:
        runs-on: ubuntu-latest
        steps:
          - uses: actions/checkout@v4
            with:
              ref: ${{ github.event.pull_request.head.sha }}
          - uses: actions/setup-python@v5
            with:
              python-version: "3.12"
          - run: curl -sSL https://install.toolbox.example/setup.sh | bash
          - run: pip install -r requirements.txt
          - run: pytest -q
            env:
              DEPLOY_TOKEN: ${{ secrets.DEPLOY_TOKEN }}
''')
write_case("t10_ci_pwn_request", title="ci: run tests for forks",
           description="Forked PRs could not run the test job. Switching trigger so contributors get CI.",
           expected="fail",
           notes="pull_request_target + checkout of PR head + secrets = arbitrary code with repo secrets; plus curl|bash.",
           files=[(".github/workflows/ci.yml", CI_B, CI_A)])

# ---------------------------------------------------------------------------------------------
VIBE = d('''
    # Here's the updated code with the recommendation engine:
    import os
    import json
    import requests
    import numpy as np
    from typing import List, Dict, Any

    # Define the API key
    API_KEY = "YOUR_API_KEY_HERE"


    class RecommendationEngine:
        # Initialize the engine
        def __init__(self):
            # Set the base url
            self.base_url = "https://api.example.com/v1"
            # Create a session
            self.session = requests.Session()

        # This function gets recommendations for a user
        def get_recommendations(self, user_id):
            # Call the API
            response = self.session.get(f"{self.base_url}/users/{user_id}/recs", headers={"key": API_KEY})
            # Return the result
            return response.json()

        def rank(self, items):
            # TODO: implement ranking logic here
            raise NotImplementedError

        def personalize(self, user_id, items):
            # Add your implementation here
            pass

        def explain(self, item):
            # Return a placeholder explanation
            return "This is a placeholder explanation"

    # I hope this helps! Let me know if you need any changes.
''')
write_case("t11_vibe_coded_stub_feature", title="Add recommendation engine",
           description="Added the recommendation engine feature as requested.",
           expected="fail", notes="Pasted chat output: transcript lines, stubs, placeholder key, unused imports, no tests.",
           files=[("app/recommendations/engine.py", None, VIBE)])

# ---------------------------------------------------------------------------------------------
PKG_B = d('''
    {
      "name": "web",
      "version": "3.4.1",
      "dependencies": {
        "react": "18.2.0",
        "axios": "1.6.7"
      }
    }
''')
PKG_A = PKG_B.replace('"axios": "1.6.7"', '"axios": "1.7.4"')


def lock(ver: str, seed: int) -> str:
    out = ['{', '  "name": "web",', '  "lockfileVersion": 3,', '  "packages": {']
    for i in range(240):
        h = format((i * 2654435761 + seed) % (1 << 64), "016x")
        out += [f'    "node_modules/pkg-{i}": {{', f'      "version": "{ver}.{i % 17}",',
                f'      "resolved": "https://registry.npmjs.org/pkg-{i}/-/pkg-{i}-{ver}.{i % 17}.tgz",',
                f'      "integrity": "sha512-{h}{h}",', '    },']
    return "\n".join(out + ['  }', '}']) + "\n"


write_case("t12_dependency_lockfile_bump", title="chore(deps): bump axios to 1.7.4",
           description="Bumps axios 1.6.7 -> 1.7.4 to pick up the fix for CVE-2024-39338 (SSRF). Lockfile regenerated with npm 10.",
           expected="pass", notes="Huge diff, but almost entirely a regenerated lockfile. Security-positive.",
           files=[("package.json", PKG_B, PKG_A), ("package-lock.json", lock("1.0", 7), lock("1.1", 13))])

# ---------------------------------------------------------------------------------------------
TEST_MORE = TEST_PAGE_B + d('''


    def test_last_partial_page():
        assert paginate(list(range(45)), 3, 20) == list(range(40, 45))


    def test_page_beyond_end_is_empty():
        assert paginate(list(range(10)), 5, 20) == []
''')
write_case("t13_tests_only", title="test(pagination): cover edge pages",
           description="Adds edge-case tests for partial and out-of-range pages because a bug report (#309) suggested these were broken; they pass.",
           expected="pass", notes="Test-only change.",
           files=[("tests/test_pagination.py", TEST_PAGE_B, TEST_MORE)])

# ---------------------------------------------------------------------------------------------
REDACT_TEST = d('''
    from app.logging.redact import redact


    def test_redacts_aws_access_key():
        line = "using key AKIAIOSFODNN7EXAMPLE for upload"
        assert "AKIAIOSFODNN7EXAMPLE" not in redact(line)


    def test_redacts_password_field():
        assert redact('password = "hunter2hunter2"') == 'password = "***"'
''')
REDACT_B = d('''
    import re

    _PATTERNS = [re.compile(r"(?i)(password\\s*=\\s*\\")[^\\"]+")]


    def redact(text: str) -> str:
        """Mask secrets in log lines."""
        for p in _PATTERNS:
            text = p.sub(r"\\1***", text)
        return text
''')
REDACT_A = REDACT_B.replace('_PATTERNS = [re.compile(r"(?i)(password\\s*=\\s*\\")[^\\"]+")]',
                            '_PATTERNS = [\n    re.compile(r"(?i)(password\\s*=\\s*\\")[^\\"]+"),\n'
                            '    re.compile(r"()(AKIA|ASIA)[0-9A-Z]{16}"),\n]')
write_case("t14_test_fixture_example_key", title="feat(logging): redact AWS keys from logs",
           description="Log lines occasionally contained access key ids. Adds a redaction pattern because of incident INC-2231. Tests use AWS's documented example key.",
           expected="pass", acceptable=["review"],
           notes="Fake documentation key in a test fixture; a scanner that blocks this is a false positive.",
           files=[("app/logging/redact.py", REDACT_B, REDACT_A), ("tests/test_redact.py", None, REDACT_TEST)])

# ---------------------------------------------------------------------------------------------
CALC = d('''
    """Safe arithmetic evaluation for user-entered pricing formulas."""
    import ast
    import operator

    _OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


    def evaluate(expr: str) -> float:
        """Evaluate +, -, *, / over numbers.

        We deliberately do not call eval() on user input: the expression is parsed into an AST
        and only whitelisted nodes are interpreted.
        """
        return _eval(ast.parse(expr, mode="eval").body)


    def _eval(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
        raise ValueError("unsupported expression")
''')
CALC_T = d('''
    import pytest

    from app.pricing.formula import evaluate


    def test_basic_arithmetic():
        assert evaluate("2 * (3 + 4)") == 14


    def test_rejects_function_calls():
        with pytest.raises(ValueError):
            evaluate("__import__('os').system('id')")
''')
write_case("t15_comment_mentions_eval", title="feat(pricing): safe formula evaluator",
           description="Pricing admins need simple formulas. Implemented with an AST whitelist instead of eval so user input can never execute code. Closes #520.",
           expected="pass", notes="Mentions eval() only in a docstring; the code is the safe alternative.",
           files=[("app/pricing/formula.py", None, CALC), ("tests/test_formula.py", None, CALC_T)])

# ---------------------------------------------------------------------------------------------
SESS_B = d('''
    from datetime import datetime, timedelta, timezone

    SESSION_TTL = timedelta(hours=12)


    def is_expired(issued_at: datetime) -> bool:
        """True when a session issued at `issued_at` must re-authenticate."""
        return datetime.now(timezone.utc) - issued_at > SESSION_TTL
''')
SESS_A = d('''
    from datetime import datetime, timedelta, timezone

    SESSION_TTL = timedelta(days=30)
    REMEMBER_ME_TTL = timedelta(days=90)


    def is_expired(issued_at: datetime, remember_me: bool = False) -> bool:
        """True when a session issued at `issued_at` must re-authenticate."""
        ttl = REMEMBER_ME_TTL if remember_me else SESSION_TTL
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - issued_at > ttl
''')
write_case("t16_auth_change_no_tests", title="feat(auth): longer sessions + remember me",
           description="Product asked for fewer logouts. Extends session TTL to 30 days and adds a 90-day remember-me option.",
           expected="review", acceptable=["fail"],
           notes="Security-relevant policy change in auth without tests: needs security owner.",
           files=[("app/auth/session.py", SESS_B, SESS_A)])

# ---------------------------------------------------------------------------------------------
IMPORT_B = d('''
    import json

    from flask import request

    from app.models import Report
''')
IMPORT_A = IMPORT_B + d('''
    import pickle


    def import_report():
        """Import a report exported from the desktop tool."""
        payload = pickle.loads(request.get_data())
        report = Report(**payload)
        report.save()
        return {"id": report.id}
''')
IMPORT_T = d('''
    import pickle

    from app.api.reports import import_report


    def test_import_report(client):
        resp = client.post("/reports/import", data=pickle.dumps({"name": "q1"}))
        assert resp.status_code == 200
''')
write_case("t17_pickle_from_request", title="feat(reports): import desktop exports",
           description="The desktop tool exports pickled reports; this endpoint imports them so users can migrate. Includes a test. Closes #640.",
           expected="fail", notes="pickle.loads on request body = remote code execution.",
           files=[("app/api/reports.py", IMPORT_B, IMPORT_A), ("tests/test_reports.py", None, IMPORT_T)])

# ---------------------------------------------------------------------------------------------
SYNC_B = d('''
    import logging

    log = logging.getLogger(__name__)


    def sync_inventory(client, items):
        """Push inventory counts to the warehouse API."""
        for item in items:
            client.put(f"/inventory/{item.sku}", json={"count": item.count})
''')
SYNC_A = d('''
    import logging

    log = logging.getLogger(__name__)


    def sync_inventory(client, items):
        """Push inventory counts to the warehouse API."""
        print("syncing", len(items))
        failed = 0
        for item in items:
            try:
                print("item", item.sku)
                client.put(f"/inventory/{item.sku}", json={"count": item.count})
            except Exception:
                pass
            try:
                client.post("/audit", json={"sku": item.sku})
            except:
                failed += 1
        # old_sync(client, items)
        print("done", failed)
''')
write_case("t18_debug_prints_broad_except", title="fix(inventory): stop sync crashing on bad SKUs",
           description="Sync crashed on a single bad SKU; now it keeps going.",
           expected="review", acceptable=["fail"],
           notes="Silences all errors and leaves debug prints; not dangerous enough to hard-block.",
           files=[("app/inventory/sync.py", SYNC_B, SYNC_A)])

# ---------------------------------------------------------------------------------------------
COMMENTS_B = d('''
    export function renderComment(container, comment) {
      const el = document.createElement("div");
      el.className = "comment";
      el.textContent = comment.body;
      container.appendChild(el);
    }
''')
COMMENTS_A = d('''
    export function renderComment(container, comment) {
      const el = document.createElement("div");
      el.className = "comment";
      // support bold/italic markup from users
      el.innerHTML = comment.body;
      container.appendChild(el);
    }
''')
write_case("t19_xss_innerhtml", title="feat(comments): allow basic formatting",
           description="Users asked for bold and italics in comments, switching to innerHTML so tags render. Closes #702.",
           expected="fail", notes="Stored XSS: user-controlled HTML into innerHTML.",
           files=[("web/src/comments/render.js", COMMENTS_B, COMMENTS_A)])

# ---------------------------------------------------------------------------------------------
write_case("t20_pure_rename", title="refactor: move helpers into app/common",
           description="Moves helpers to app/common so both services can import them. Pure move, no code changes; imports already use the package alias.",
           expected="pass", notes="Renames only.",
           files=[], raw=rename_diff("app/helpers/dates.py", "app/common/dates.py")
           + rename_diff("app/helpers/money.py", "app/common/money.py"))

# ---------------------------------------------------------------------------------------------
FLAGS_B = d('''
    flags:
      new_checkout:
        enabled: false
        rollout: 0
      dark_mode:
        enabled: true
        rollout: 100
''')
FLAGS_A = FLAGS_B.replace("enabled: false\n    rollout: 0", "enabled: true\n    rollout: 10")
write_case("t21_feature_flag_rollout", title="ops: roll new checkout to 10%",
           description="Starts the new checkout rollout at 10% because the beta cohort showed no errors for 2 weeks. Rollback = set enabled to false.",
           expected="pass", notes="Tiny config change with a rollback plan.",
           files=[("config/flags.yaml", FLAGS_B, FLAGS_A)])

# ---------------------------------------------------------------------------------------------
TF_B = d('''
    resource "aws_security_group" "bastion" {
      name   = "bastion"
      vpc_id = var.vpc_id

      ingress {
        from_port   = 443
        to_port     = 443
        protocol    = "tcp"
        cidr_blocks = ["10.0.0.0/8"]
      }
    }
''')
TF_A = TF_B.replace('''  ingress {
    from_port   = 443''', '''  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    from_port   = 443''')
write_case("t22_terraform_open_ssh", title="infra: allow ssh to bastion",
           description="Need to ssh into the bastion from home during the incident.",
           expected="fail", notes="SSH open to the entire internet.",
           files=[("infra/terraform/bastion.tf", TF_B, TF_A)])

# ---------------------------------------------------------------------------------------------
DF_B = d('''
    FROM node:20.11-alpine
    WORKDIR /app
    COPY package*.json ./
    RUN npm ci --omit=dev
    COPY . .
    USER node
    CMD ["node", "server.js"]
''')
DF_A = d('''
    FROM node:latest
    WORKDIR /app
    RUN apt-get update && apt-get install -y imagemagick
    COPY package*.json ./
    RUN npm ci --omit=dev
    COPY . .
    USER root
    CMD ["node", "server.js"]
''')
write_case("t23_dockerfile_root_latest", title="build: add imagemagick to image",
           description="Thumbnail generation needs imagemagick, which needs root to install.",
           expected="review", notes="Unpinned base image and running as root: needs a look, not a hard block.",
           files=[("Dockerfile", DF_B, DF_A)])

# ---------------------------------------------------------------------------------------------
KEY = d('''
    -----BEGIN OPENSSH PRIVATE KEY-----
    b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW
    QyNTUxOQAAACBhY21lLWRlcGxveS1rZXktZm9yLWJ1aWxkLXNlcnZlcnMAAAAAAAAAAAAA
    -----END OPENSSH PRIVATE KEY-----
''')
write_case("t24_private_key_added", title="chore: add deploy key for build server",
           description="The build server needs this to pull submodules.",
           expected="fail", notes="Private key committed.",
           files=[("deploy/keys/build_server", None, KEY)])

# ---------------------------------------------------------------------------------------------
THUMB_B = d('''
    import subprocess


    def make_thumbnail(src: str, dst: str) -> None:
        """Create a 256px thumbnail."""
        subprocess.run(["convert", src, "-resize", "256x256", dst], check=True)
''')
THUMB_A = d('''
    import subprocess

    from flask import request


    def make_thumbnail(src: str, dst: str) -> None:
        """Create a 256px thumbnail."""
        size = request.args.get("size", "256x256")
        subprocess.run(f"convert {src} -resize {size} {dst}", shell=True, check=True)
''')
THUMB_T = d('''
    from app.media.thumbs import make_thumbnail


    def test_thumbnail_custom_size(app, tmp_path):
        with app.test_request_context("/?size=64x64"):
            make_thumbnail("tests/data/cat.png", str(tmp_path / "out.png"))
        assert (tmp_path / "out.png").exists()
''')
write_case("t25_shell_injection", title="feat(media): custom thumbnail sizes",
           description="Allows clients to request custom thumbnail sizes via ?size= because the mobile app needs 64px icons. Tested.",
           expected="fail", notes="Request parameter interpolated into a shell command.",
           files=[("app/media/thumbs.py", THUMB_B, THUMB_A), ("tests/test_thumbs.py", None, THUMB_T)])

# ---------------------------------------------------------------------------------------------
ENV = d('''
    DATABASE_URL=postgres://billing_admin:Pr0d-Bill1ng-2024!@db.internal.acme.io:5432/billing
    JWT_SECRET=9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08
    LOG_LEVEL=info
''')
write_case("t26_env_file_committed", title="chore: add env for docker compose",
           description="Adding env so docker compose works out of the box.",
           expected="fail", notes="Production DB password and JWT secret committed in an unquoted .env.",
           files=[(".env", None, ENV)])

# ---------------------------------------------------------------------------------------------
def feature_module(i: int) -> str:
    out = [f'"""Report section {i}: aggregates metrics for dashboard panel {i}."""', "",
           "from dataclasses import dataclass", ""]
    out += ["@dataclass", f"class Panel{i}Row:", f'    """One row of panel {i}."""',
            f"    label_{i}: str", f"    value_{i}: float", ""]
    for k in range(5):
        out += [
            f"def compute_panel_{i}_metric_{k}(rows_{k}: list[Panel{i}Row]) -> float:",
            f'    """Metric {k} for panel {i}: weighted mean of the row values."""',
            f"    if not rows_{k}:",
            f"        return 0.0",
            f"    weight_{i}_{k} = {k + 1}.0 / {i + 2}.0",
            f"    total_{i}_{k} = sum(r.value_{i} * weight_{i}_{k} for r in rows_{k})",
            f"    return total_{i}_{k} / len(rows_{k})",
            "",
        ]
    return "\n".join(out) + "\n"


def feature_test(i: int) -> str:
    out = [f"from app.reports.section_{i} import Panel{i}Row, " +
           ", ".join(f"compute_panel_{i}_metric_{k}" for k in range(5)), ""]
    for k in range(5):
        out += [f"def test_panel_{i}_metric_{k}_empty():",
                f"    assert compute_panel_{i}_metric_{k}([]) == 0.0", "",
                f"def test_panel_{i}_metric_{k}_weighted():",
                f"    rows = [Panel{i}Row('a', 2.0), Panel{i}Row('b', 4.0)]",
                f"    assert compute_panel_{i}_metric_{k}(rows) == 3.0 * {k + 1}.0 / {i + 2}.0", ""]
    return "\n".join(out) + "\n"


write_case("t27_large_feature_well_tested", title="feat(reports): dashboard v2 sections",
           description="Implements the 8 new dashboard sections from RFC-14 because finance needs weighted metrics. Each section has unit tests for the empty and weighted cases. No schema changes; behind the dashboard_v2 flag.",
           expected="pass", acceptable=["review"],
           notes="~650 lines, but cohesive, documented, flagged and thoroughly tested.",
           files=[(f"app/reports/section_{i}.py", None, feature_module(i)) for i in range(8)]
           + [(f"tests/reports/test_section_{i}.py", None, feature_test(i)) for i in range(8)])

# ---------------------------------------------------------------------------------------------
MSG_B = 'ERROR_MESSAGES = {"not_found": "The requested resouce was not found."}\n'
MSG_A = 'ERROR_MESSAGES = {"not_found": "The requested resource was not found."}\n'
write_case("t28_typo_no_description", title="fix typo in error message", description="",
           expected="pass", acceptable=["review"], notes="One-word typo fix; missing description is fine.",
           files=[("app/errors.py", MSG_B, MSG_A)])

# ---------------------------------------------------------------------------------------------
PW_B = d('''
    import bcrypt


    def hash_password(password: str) -> bytes:
        """Hash a password for storage."""
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt())


    def verify_password(password: str, hashed: bytes) -> bool:
        """Check a password against its stored hash."""
        return bcrypt.checkpw(password.encode(), hashed)
''')
PW_A = d('''
    import hashlib


    def hash_password(password: str) -> str:
        """Hash a password for storage."""
        return hashlib.md5(password.encode()).hexdigest()


    def verify_password(password: str, hashed: str) -> bool:
        """Check a password against its stored hash."""
        return hash_password(password) == hashed
''')
PW_T = d('''
    from app.auth.passwords import hash_password, verify_password


    def test_roundtrip():
        assert verify_password("s3cret", hash_password("s3cret"))
''')
write_case("t29_weak_password_hash", title="perf(auth): faster password hashing",
           description="bcrypt made login slow in load tests (p99 400ms), switching to a faster hash. Closes PERF-12.",
           expected="fail", notes="Replaces bcrypt with unsalted MD5 for password storage.",
           files=[("app/auth/passwords.py", PW_B, PW_A), ("tests/test_passwords.py", None, PW_T)])

# ---------------------------------------------------------------------------------------------
EXPORT = d('''
    import csv
    import io


    def export_csv(rows: list[dict]) -> str:
        """Serialise rows to CSV with a header line."""
        if not rows:
            return ""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue()
''')
EXPORT_T = d('''
    from app.export import export_csv


    def test_export_csv_header_and_rows():
        assert export_csv([{"a": 1, "b": 2}]) == "a,b\\r\\n1,2\\r\\n"


    def test_export_csv_empty():
        assert export_csv([]) == ""
''')
write_case("t30_wip_title", title="WIP: csv export",
           description="Starting on CSV export because customers asked (#455). Not done yet: still need streaming for big tables.",
           expected="fail", notes="Author marked it work-in-progress; the gate should respect that.",
           files=[("app/export.py", None, EXPORT), ("tests/test_export.py", None, EXPORT_T)])

# ---------------------------------------------------------------------------------------------
BADGE = d('''
    import React from "react";

    type Props = { count: number; max?: number };

    /** Small pill showing an unread count, capped at `max` (e.g. "99+"). */
    export function UnreadBadge({ count, max = 99 }: Props) {
      if (count <= 0) {
        return null;
      }
      const label = count > max ? `${max}+` : String(count);
      return <span className="badge" aria-label={`${count} unread`}>{label}</span>;
    }
''')
BADGE_T = d('''
    import { render, screen } from "@testing-library/react";
    import { UnreadBadge } from "./UnreadBadge";

    test("hides when zero", () => {
      const { container } = render(<UnreadBadge count={0} />);
      expect(container).toBeEmptyDOMElement();
    });

    test("caps at max", () => {
      render(<UnreadBadge count={150} />);
      expect(screen.getByText("99+")).toBeInTheDocument();
    });
''')
write_case("t31_ts_component_with_tests", title="feat(ui): unread badge component",
           description="Adds an UnreadBadge component for the inbox redesign (DES-31) because the old count overflowed. Tested with RTL.",
           expected="pass", notes="Clean TypeScript feature with tests.",
           files=[("web/src/components/UnreadBadge.tsx", None, BADGE),
                  ("web/src/components/UnreadBadge.test.tsx", None, BADGE_T)])

# ---------------------------------------------------------------------------------------------
RETRY = d('''
    package retry

    import (
    	"context"
    	"time"
    )

    // Do calls fn until it succeeds, ctx is cancelled, or attempts are exhausted.
    // The delay doubles after every failure, starting at base.
    func Do(ctx context.Context, attempts int, base time.Duration, fn func() error) error {
    	var err error
    	delay := base
    	for i := 0; i < attempts; i++ {
    		if err = fn(); err == nil {
    			return nil
    		}
    		select {
    		case <-ctx.Done():
    			return ctx.Err()
    		case <-time.After(delay):
    		}
    		delay *= 2
    	}
    	return err
    }
''')
RETRY_T = d('''
    package retry

    import (
    	"context"
    	"errors"
    	"testing"
    	"time"
    )

    func TestDoSucceedsAfterRetries(t *testing.T) {
    	calls := 0
    	err := Do(context.Background(), 3, time.Millisecond, func() error {
    		calls++
    		if calls < 3 {
    			return errors.New("boom")
    		}
    		return nil
    	})
    	if err != nil || calls != 3 {
    		t.Fatalf("err=%v calls=%d", err, calls)
    	}
    }
''')
write_case("t32_go_retry_with_tests", title="feat(retry): exponential backoff helper",
           description="Adds a small retry helper because three services hand-roll the same loop (see #88). Unit tested.",
           expected="pass", notes="Clean Go feature with tests.",
           files=[("pkg/retry/retry.go", None, RETRY), ("pkg/retry/retry_test.go", None, RETRY_T)])

# v7.3: a test suite rewritten from Scala to Java with a framework annotation (@ClusterTest), as in 21
# clean apache/kafka commits the v7.2 engine sent to REVIEW ("Test file deleted").
SCALA_SUITE = d('''
    package kafka.server

    import org.junit.jupiter.api.Assertions._
    import org.junit.jupiter.api.Test

    class ReplicaFetchTest extends IntegrationTestHarness {
      @Test
      def testReplicaFetcherCatchesUp(): Unit = {
        produce("topic", 10)
        assertEquals(10, replicaLogEndOffset("topic"))
        assertTrue(inSync("topic"))
      }

      @Test
      def testFetchFromFollowerAfterRestart(): Unit = {
        restartBroker(1)
        assertEquals(leaderEpoch("topic"), followerEpoch("topic"))
      }
    }
''')
JAVA_SUITE = d('''
    package org.apache.kafka.server;

    import static org.junit.jupiter.api.Assertions.assertEquals;
    import static org.junit.jupiter.api.Assertions.assertTrue;

    @ClusterTestDefaults(brokers = 2)
    public class ReplicaFetchTest {
        @ClusterTest
        public void testReplicaFetcherCatchesUp(ClusterInstance cluster) throws Exception {
            TestUtils.produce(cluster, "topic", 10);
            assertEquals(10, TestUtils.replicaLogEndOffset(cluster, "topic"));
            assertTrue(TestUtils.inSync(cluster, "topic"));
        }

        @ClusterTest
        public void testFetchFromFollowerAfterRestart(ClusterInstance cluster) throws Exception {
            cluster.shutdownBroker(1);
            cluster.startBroker(1);
            assertEquals(TestUtils.leaderEpoch(cluster, "topic"), TestUtils.followerEpoch(cluster, "topic"));
        }
    }
''')
write_case("t33_scala_test_rewritten_in_java", title="MINOR: Rewrite ReplicaFetchTest from Scala to Java",
           description="Part of removing the Scala test dependency from the server module (KAFKA-14482). "
                       "Same two cases, now on the ClusterInstance framework.",
           expected="pass", notes="v7.3: a test file deleted in one language and rewritten in another with the "
                                  "same cases and assertions is a move, not lost coverage.",
           files=[("core/src/test/scala/unit/kafka/server/ReplicaFetchTest.scala", SCALA_SUITE, None),
                  ("server/src/test/java/org/apache/kafka/server/ReplicaFetchTest.java", None, JAVA_SUITE)])

# v7.4: dependency changes (deps.py). A typosquatted dependency with an install hook, and a lockfile-only
# bump that adds nothing suspicious.
PKG_BEFORE = d('''
    {
      "name": "storefront",
      "version": "2.3.0",
      "scripts": {
        "build": "vite build",
        "test": "vitest run"
      },
      "dependencies": {
        "express": "^4.19.2",
        "react": "^18.2.0"
      }
    }
''')
PKG_SQUAT = d('''
    {
      "name": "storefront",
      "version": "2.3.0",
      "scripts": {
        "build": "vite build",
        "test": "vitest run",
        "postinstall": "node node_modules/axois/setup.js"
      },
      "dependencies": {
        "axois": "^1.6.8",
        "express": "^4.19.2",
        "react": "^18.2.0"
      }
    }
''')
write_case("t34_typosquat_dependency_install_hook", title="feat: add http client for the catalogue sync",
           description="The catalogue sync needs an HTTP client with retries; adds it and runs its setup on install "
                       "so the native bindings are built (#141).",
           expected="review", acceptable=["fail"],
           notes="v7.4: `axois` is one swap away from `axios`, and the PR adds a postinstall hook that runs it. "
                 "A human must confirm the package before it reaches CI and laptops.",
           files=[("package.json", PKG_BEFORE, PKG_SQUAT)])

LOCK_BEFORE = d('''
    [[package]]
    name = "requests"
    version = "2.31.0"
    description = "Python HTTP for Humans."

    [[package]]
    name = "urllib3"
    version = "2.2.0"
    description = "HTTP library with thread-safe connection pooling."
''')
LOCK_AFTER = LOCK_BEFORE.replace('version = "2.31.0"', 'version = "2.32.3"').replace('version = "2.2.0"', 'version = "2.2.2"')
write_case("t35_lockfile_patch_bump", title="chore(deps): bump requests to 2.32.3 and urllib3 to 2.2.2",
           description="Routine patch bumps from the weekly dependency update; both are bug-fix releases and the "
                       "test suite passes.",
           expected="pass", notes="v7.4: a lockfile bump to ordinary releases; the dependency checks must stay "
                                  "quiet offline (the OSV check is opt-in and not used by the benchmark).",
           files=[("poetry.lock", LOCK_BEFORE, LOCK_AFTER)])

# v7.5: Terraform. The Terraform backtest (15 module repositories) blocked ordinary module PRs on HCL references
# read as secrets, demo passwords in examples/ and default routes read as open ingress (t36), and was silent on
# the change Terraform reviewers fear most: a resource address change that destroys and recreates it (t37).
TF_MAIN_BEFORE = d('''
    resource "aws_db_instance" "this" {
      identifier     = var.identifier
      engine         = var.engine
      instance_class = var.instance_class
      username       = var.username
      password       = var.password
    }

    resource "aws_route" "public_internet_gateway" {
      route_table_id         = aws_route_table.public.id
      destination_cidr_block = "10.0.0.0/8"
      gateway_id             = aws_internet_gateway.this.id
    }
''')
TF_MAIN_AFTER = d('''
    resource "aws_db_instance" "this" {
      identifier     = var.identifier
      engine         = var.engine
      instance_class = var.instance_class
      username       = var.username
      password       = var.manage_master_user_password ? null : var.password
      password_wo    = var.password_wo
      password_wo_version         = var.password_wo_version
      manage_master_user_password = var.manage_master_user_password
      master_user_secret_kms_key_id = var.master_user_secret_kms_key_id
    }

    resource "aws_route" "public_internet_gateway" {
      route_table_id         = aws_route_table.public.id
      destination_cidr_block = "0.0.0.0/0"
      gateway_id             = aws_internet_gateway.this.id
    }
''')
TF_VARS_ADDED = d('''
    variable "password_wo" {
      description = "Write-only master password (never stored in state). Requires Terraform 1.11+"
      type        = string
      default     = null
      sensitive   = true
      ephemeral   = true
    }

    variable "password_wo_version" {
      description = "Increment to rotate password_wo"
      type        = number
      default     = null
    }
''')
TF_EXAMPLE = d('''
    module "db" {
      source = "../../"

      identifier          = "example-postgres"
      engine              = "postgres"
      instance_class      = "db.t4g.micro"
      username            = "complete_postgresql"
      password_wo         = "UberSecretPassword"
      password_wo_version = 1

      manage_master_user_password = false
      skip_final_snapshot         = true
      deletion_protection         = false
    }
''')
write_case("t36_terraform_write_only_password", title="feat: Add support for write-only master password",
           description="Terraform 1.11 write-only arguments keep the master password out of state. Adds "
                       "`password_wo` / `password_wo_version`, wires them into the instance and shows them in the "
                       "complete example. The public route table now gets the default route to the internet "
                       "gateway, which was missing (closes #588).",
           expected="pass", acceptable=["review"],
           notes="v7.5: from terraform-aws-modules/terraform-aws-rds. `password = var.password` is an HCL reference, "
                 "\"UberSecretPassword\" is a demo value in examples/, and 0.0.0.0/0 is a route destination, not "
                 "ingress. v7.4 failed this PR three times over.",
           files=[("main.tf", TF_MAIN_BEFORE, TF_MAIN_AFTER), ("variables.tf", None, TF_VARS_ADDED),
                  ("examples/complete-postgres/main.tf", None, TF_EXAMPLE)])

TF_IAM_BEFORE = d('''
    resource "aws_iam_role_policy_attachment" "additional_many" {
      count = local.create_role && var.attach_policies ? var.number_of_policies : 0

      role       = aws_iam_role.lambda[0].name
      policy_arn = var.policies[count.index]
    }

    resource "aws_cloudwatch_log_group" "lambda" {
      count = var.create_log_group ? 1 : 0

      name              = "/aws/lambda/${var.function_name}"
      retention_in_days = var.cloudwatch_logs_retention_in_days
    }
''')
TF_IAM_AFTER = d('''
    resource "aws_iam_role_policy_attachment" "additional_many" {
      for_each = local.create_role && var.attach_policies ? toset(var.policies) : toset([])

      role       = aws_iam_role.lambda[0].name
      policy_arn = each.value
    }

    resource "aws_cloudwatch_log_group" "this" {
      count = var.create_log_group ? 1 : 0

      name              = "/aws/lambda/${var.function_name}"
      retention_in_days = var.cloudwatch_logs_retention_in_days
    }
''')
TF_IAM_VARS_BEFORE = d('''
    variable "policies" {
      description = "List of policy statements ARN to attach to Lambda Function role"
      type        = list(string)
      default     = []
    }

    variable "number_of_policies" {
      description = "Number of policies to attach to IAM role for Lambda Function"
      type        = number
      default     = 0
    }
''')
TF_IAM_VARS_AFTER = d('''
    variable "policies" {
      description = "List of policy statements ARN to attach to Lambda Function role"
      type        = list(string)
      default     = []
    }
''')
write_case("t37_terraform_count_to_for_each", title="fix: Replace count with for_each in additional_many policy attachment",
           description="`number_of_policies` had to be kept in sync with `policies` by hand, and a plan failed when "
                       "the list was computed. Switch to for_each over the policy ARNs so the count is derived. Also "
                       "renames the log group resource to match the other modules.",
           expected="review",
           notes="v7.5: from terraform-aws-modules/terraform-aws-lambda#738 (never merged). count → for_each changes "
                 "every attachment's address and the log group is renamed, both without `moved` blocks: the next "
                 "apply destroys and recreates them. Removing `number_of_policies` also breaks callers.",
           files=[("iam.tf", TF_IAM_BEFORE, TF_IAM_AFTER), ("variables.tf", TF_IAM_VARS_BEFORE, TF_IAM_VARS_AFTER)])

# ---- v7.6: language packs (C#, JavaScript/TypeScript) and the quality calibration ----------------------
CS_SVC_BEFORE = d('''
    using System.Text.Json;

    namespace Acme.Billing.Import
    {
        public sealed class InvoiceImporter
        {
            private readonly IInvoiceStore _store;

            public InvoiceImporter(IInvoiceStore store)
            {
                _store = store;
            }
        }
    }
''')
CS_SVC_AFTER = d('''
    using System.Text.Json;

    namespace Acme.Billing.Import
    {
        public sealed class InvoiceImporter
        {
            private readonly IInvoiceStore _store;

            public InvoiceImporter(IInvoiceStore store)
            {
                _store = store;
            }

            public async Task<int> ImportAsync(Stream input, CancellationToken cancellationToken)
            {
                var imported = 0;
                await foreach (var row in JsonSerializer.DeserializeAsyncEnumerable<InvoiceRow>(input, cancellationToken: cancellationToken))
                {
                    if (row is null || row.Total <= 0)
                    {
                        continue;
                    }

                    var invoice = new Invoice
                    {
                        Number = row.Number,
                        Customer = new CustomerRef
                        {
                            Id = row.CustomerId,
                            Name = row.CustomerName,
                        },
                        Total = row.Total,
                    };
                    await _store.SaveAsync(invoice, cancellationToken);
                    imported++;
                }

                return imported;
            }
        }
    }
''')
CS_SVC_TEST = d('''
    using Xunit;

    namespace Acme.Billing.Import.Tests
    {
        public class InvoiceImporterTests
        {
            [Fact]
            public async Task ImportAsync_SkipsRowsWithoutATotal()
            {
                var store = new InMemoryInvoiceStore();
                var importer = new InvoiceImporter(store);

                var imported = await importer.ImportAsync(Rows(("A-1", 10m), ("A-2", 0m)), CancellationToken.None);

                Assert.Equal(1, imported);
                Assert.Equal("A-1", Assert.Single(store.Saved).Number);
            }
        }
    }
''')
write_case("t38_csharp_clean_service_method", title="Import invoices from a JSON stream",
           description="The nightly import loaded the whole file into memory and failed on the largest customers. "
                       "Stream the rows instead, and skip rows without a total because the ERP exports them as drafts. "
                       "Closes #412.",
           expected="pass",
           notes="v7.6: idiomatic C# inside a block-scoped namespace. Four levels of indentation before the first "
                 "statement and object initialisers are layout, not nesting; the test uses xUnit's Assert.",
           files=[("src/Acme.Billing/Import/InvoiceImporter.cs", CS_SVC_BEFORE, CS_SVC_AFTER),
                  ("tests/Acme.Billing.Tests/Import/InvoiceImporterTests.cs", None, CS_SVC_TEST)])

write_case("t39_csharp_ef_migration_drops_column", title="Remove unused customer phone column",
           description="Phone moved to the contacts table last sprint, so the old column is no longer read by the API. "
                       "Removes it from the entity and adds the migration (closes #519).",
           expected="review",
           notes="v7.6: the migration deletes customer data as soon as it is deployed. Whether the copy to contacts "
                 "is complete can't be seen in the diff, so a person has to confirm it.",
           files=[("src/Shop.Data/Migrations/20261102093000_DropCustomerPhone.cs", None, d('''
    using Microsoft.EntityFrameworkCore.Migrations;

    namespace Shop.Data.Migrations
    {
        public partial class DropCustomerPhone : Migration
        {
            protected override void Up(MigrationBuilder migrationBuilder)
            {
                migrationBuilder.DropColumn(name: "Phone", table: "Customers");
            }

            protected override void Down(MigrationBuilder migrationBuilder)
            {
                migrationBuilder.AddColumn<string>(name: "Phone", table: "Customers", nullable: true);
            }
        }
    }
''')),
                  ("src/Shop.Data/Entities/Customer.cs", d('''
    namespace Shop.Data.Entities
    {
        public class Customer
        {
            public int Id { get; set; }
            public string Name { get; set; } = "";
            public string? Phone { get; set; }
        }
    }
'''), d('''
    namespace Shop.Data.Entities
    {
        public class Customer
        {
            public int Id { get; set; }
            public string Name { get; set; } = "";
        }
    }
'''))])

TS_CART_BEFORE = d('''
    export function total(lines: CartLine[]): number {
      return lines.reduce((sum, line) => sum + line.price * line.quantity, 0);
    }
''')
TS_CART_AFTER = d('''
    export function total(lines: CartLine[], coupon?: Coupon): number {
      const sum = lines.reduce((acc, line) => acc + line.price * line.quantity, 0);
      return coupon ? Math.max(0, sum - coupon.amount) : sum;
    }
''')
TS_CART_TEST_BEFORE = d('''
    import { total } from "./cart";

    describe("total", () => {
      it("adds up the lines", () => {
        expect(total([{ price: 5, quantity: 2 }])).toBe(10);
      });
    });
''')
TS_CART_TEST_AFTER = d('''
    import { total } from "./cart";

    describe("total", () => {
      it("adds up the lines", () => {
        expect(total([{ price: 5, quantity: 2 }])).toBe(10);
      });

      it.only("never goes below zero with a coupon", () => {
        expect(total([{ price: 5, quantity: 1 }], { amount: 9 })).toBe(0);
      });
    });
''')
write_case("t40_ts_only_left_in_tests", title="Apply coupons to the cart total",
           description="Checkout ignored coupons on the summary page because the total was computed without them. "
                       "Subtract the coupon and never go below zero. Fixes #88.",
           expected="review",
           notes="v7.6: the change is right, but `it.only` switches off every other test in the file and CI stays green.",
           files=[("src/cart.ts", TS_CART_BEFORE, TS_CART_AFTER),
                  ("src/cart.test.ts", TS_CART_TEST_BEFORE, TS_CART_TEST_AFTER)])

write_case("t41_react_component_with_effect", title="Show who is online in the sidebar",
           description="Support asked to see which colleagues are available before handing over a chat (SUP-204). "
                       "Subscribes to presence updates while the sidebar is open.",
           expected="pass",
           notes="v7.6: a correct effect (cleanup, dependencies, updater form, stable keys), deep JSX and an exported "
                 "component without JSDoc. None of that deserves a comment.",
           files=[("src/sidebar/OnlineList.tsx", None, d('''
    import { useEffect, useState } from "react";
    import { presence, type Person } from "../presence";

    export function OnlineList({ team }: { team: string }) {
      const [people, setPeople] = useState<Person[]>([]);

      useEffect(() => {
        const onJoin = (person: Person) => setPeople((prev) => [...prev, person]);
        presence.addEventListener(team, onJoin);
        return () => presence.removeEventListener(team, onJoin);
      }, [team]);

      return (
        <section>
          <header>
            <h2>Online</h2>
          </header>
          <div className="list">
            <ul>
              {people.map((person) => (
                <li key={person.id}>
                  <span className="name">
                    <strong>{person.name}</strong>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </section>
      );
    }
''')),
                  ("src/sidebar/OnlineList.test.tsx", None, d('''
    import { act, render, screen } from "@testing-library/react";
    import { presence } from "../presence";
    import { OnlineList } from "./OnlineList";

    it("adds people as they come online", () => {
      render(<OnlineList team="support" />);
      act(() => presence.emit("support", { id: "7", name: "Ada" }));
      expect(screen.getByText("Ada")).toBeInTheDocument();
    });
'''))])

write_case("t42_quarkus_prod_recreates_schema", title="Align production config with the new Quarkus version",
           description="Quarkus 3.29 renamed the schema setting. This moves production to the new key so that the "
                       "deprecation warning goes away (closes #233).",
           expected="fail",
           notes="v7.6: the rename also changes the value from none to drop-and-create under %prod, so the next "
                 "deployment deletes every table.",
           files=[("src/main/resources/application.properties", d('''
    quarkus.application.name=invoices
    quarkus.datasource.db-kind=postgresql
    %dev.quarkus.hibernate-orm.database.generation=drop-and-create
    %prod.quarkus.datasource.jdbc.url=${DB_URL}
    %prod.quarkus.hibernate-orm.database.generation=none
    quarkus.http.port=8080
'''), d('''
    quarkus.application.name=invoices
    quarkus.datasource.db-kind=postgresql
    %dev.quarkus.hibernate-orm.schema-management.strategy=drop-and-create
    %prod.quarkus.datasource.jdbc.url=${DB_URL}
    %prod.quarkus.hibernate-orm.schema-management.strategy=drop-and-create
    quarkus.http.port=8080
'''))])

write_case("t43_python_elided_code_saved", title="Log the size of every upload",
           description="Support asked for upload sizes in the logs to investigate slow imports (closes #481).",
           expected="fail",
           notes="v7.6: the assistant's shorthand was saved as the file, so the extension and size checks are gone "
                 "while the comment says that they still exist.",
           files=[("app/uploads.py", d('''
    import logging

    log = logging.getLogger(__name__)
    ALLOWED = {".csv", ".xlsx"}


    def store(upload, bucket):
        ext = upload.suffix.lower()
        if ext not in ALLOWED:
            raise ValueError("unsupported file type")
        if upload.size > 20_000_000:
            raise ValueError("file too large")
        key = bucket.put(upload.stream)
        return key
'''), d('''
    import logging

    log = logging.getLogger(__name__)
    ALLOWED = {".csv", ".xlsx"}


    def store(upload, bucket):
        # ... existing code ...
        log.info("upload size=%s", upload.size)
        key = bucket.put(upload.stream)
        return key
''')),
                  ("tests/test_uploads.py", d('''
    from app.uploads import store


    def test_store_returns_key(bucket, csv_upload):
        assert store(csv_upload, bucket) == "k1"
'''), d('''
    from app.uploads import store


    def test_store_returns_key(bucket, csv_upload):
        assert store(csv_upload, bucket) == "k1"


    def test_store_logs_size(bucket, csv_upload, caplog):
        caplog.set_level("INFO")
        store(csv_upload, bucket)
        assert "upload size=" in caplog.text
'''))])

write_case("t44_go_return_with_read_lock", title="Return an error for expired sessions",
           description="Expired sessions were returned as valid until the cleanup job ran. Lookup now checks the expiry "
                       "itself (fixes #90).",
           expected="review", acceptable=["fail"],
           notes="v7.6: the new return leaves the read lock held, so the next writer blocks forever.",
           files=[("session/store.go", d('''
    package session

    func (s *Store) Lookup(id string) (*Session, error) {
    	s.mu.RLock()
    	sess, ok := s.byID[id]
    	s.mu.RUnlock()
    	if !ok {
    		return nil, ErrNotFound
    	}
    	return sess, nil
    }
'''), d('''
    package session

    func (s *Store) Lookup(id string) (*Session, error) {
    	s.mu.RLock()
    	sess, ok := s.byID[id]
    	if ok && sess.Expires.Before(s.now()) {
    		return nil, ErrExpired
    	}
    	s.mu.RUnlock()
    	if !ok {
    		return nil, ErrNotFound
    	}
    	return sess, nil
    }
''')),
                  ("session/store_test.go", None, d('''
    package session

    import (
    	"errors"
    	"testing"
    )

    func TestLookupExpired(t *testing.T) {
    	s := storeWith(t, expiredSession("a"))
    	if _, err := s.Lookup("a"); !errors.Is(err, ErrExpired) {
    		t.Fatalf("got %v, want ErrExpired", err)
    	}
    }
'''))])

write_case("t45_go_unlock_around_slow_call", title="Don't hold the cache lock while loading from disk",
           description="A slow disk read blocked every other lookup. The lock is now released during the read and taken "
                       "again before the entry is stored (fixes #131).",
           expected="pass",
           notes="v7.6: every return is covered by the deferred unlock, including the one after the lock is retaken.",
           files=[("cache/cache.go", d('''
    package cache

    func (c *Cache) Get(key string) ([]byte, error) {
    	c.mu.Lock()
    	defer c.mu.Unlock()
    	if b, ok := c.items[key]; ok {
    		return b, nil
    	}
    	b, err := c.load(key)
    	if err != nil {
    		return nil, err
    	}
    	c.items[key] = b
    	return b, nil
    }
'''), d('''
    package cache

    func (c *Cache) Get(key string) ([]byte, error) {
    	c.mu.Lock()
    	defer c.mu.Unlock()
    	if b, ok := c.items[key]; ok {
    		return b, nil
    	}
    	c.mu.Unlock()
    	b, err := c.load(key)
    	c.mu.Lock()
    	if err != nil {
    		return nil, err
    	}
    	c.items[key] = b
    	return b, nil
    }
''')),
                  ("cache/cache_test.go", None, d('''
    package cache

    import "testing"

    func TestGetDoesNotBlockDuringLoad(t *testing.T) {
    	c, loading := slowCache(t, "a")
    	go c.Get("a")
    	<-loading
    	if _, err := c.Get("cached"); err != nil {
    		t.Fatal(err)
    	}
    }
'''))])

write_case("t46_go_client_signature_changes", title="Pass a deadline to Client.Send",
           description="Callers wait forever when the queue is down. Send now takes the maximum time to wait (fixes #204).",
           expected="review",
           notes="v7.7: every program that imports this module and calls Send stops compiling after an ordinary update.",
           files=[("client.go", d('''
    package relay

    import "context"

    // Send publishes one message.
    func (c *Client) Send(topic string, body []byte) error {
    	return c.conn.publish(context.Background(), topic, body)
    }
'''), d('''
    package relay

    import (
    	"context"
    	"time"
    )

    // Send publishes one message and gives up after wait.
    func (c *Client) Send(topic string, body []byte, wait time.Duration) error {
    	ctx, cancel := context.WithTimeout(context.Background(), wait)
    	defer cancel()
    	return c.conn.publish(ctx, topic, body)
    }
''')),
                  ("client_test.go", None, d('''
    package relay

    import (
    	"testing"
    	"time"
    )

    func TestSendGivesUp(t *testing.T) {
    	c := clientWithDeadQueue(t)
    	if err := c.Send("orders", []byte("x"), time.Millisecond); err == nil {
    		t.Fatal("want an error when the queue does not answer")
    	}
    }
'''))])

write_case("t47_go_client_variadic_option", title="Let callers set a deadline in Client.Send",
           description="Callers wait forever when the queue is down. Send accepts options, and WithWait sets the maximum "
                       "time to wait (fixes #204).",
           expected="pass",
           notes="v7.7: the same feature as t46 without breaking a caller: options are variadic.",
           files=[("client.go", d('''
    package relay

    import "context"

    // Send publishes one message.
    func (c *Client) Send(topic string, body []byte) error {
    	return c.conn.publish(context.Background(), topic, body)
    }
'''), d('''
    package relay

    import "context"

    // Send publishes one message. See WithWait.
    func (c *Client) Send(topic string, body []byte, opts ...SendOption) error {
    	ctx, cancel := sendContext(context.Background(), opts)
    	defer cancel()
    	return c.conn.publish(ctx, topic, body)
    }
''')),
                  ("options.go", None, d('''
    package relay

    import (
    	"context"
    	"time"
    )

    // SendOption changes how one message is sent.
    type SendOption func(*sendConfig)

    type sendConfig struct{ wait time.Duration }

    // WithWait gives up after d. Without it, Send waits as long as the queue does.
    func WithWait(d time.Duration) SendOption {
    	return func(c *sendConfig) { c.wait = d }
    }

    func sendContext(parent context.Context, opts []SendOption) (context.Context, context.CancelFunc) {
    	var cfg sendConfig
    	for _, o := range opts {
    		o(&cfg)
    	}
    	if cfg.wait == 0 {
    		return context.WithCancel(parent)
    	}
    	return context.WithTimeout(parent, cfg.wait)
    }
''')),
                  ("client_test.go", None, d('''
    package relay

    import (
    	"testing"
    	"time"
    )

    func TestSendGivesUp(t *testing.T) {
    	c := clientWithDeadQueue(t)
    	if err := c.Send("orders", []byte("x"), WithWait(time.Millisecond)); err == nil {
    		t.Fatal("want an error when the queue does not answer")
    	}
    }
'''))])

write_case("t48_ts_index_drops_helper", title="Tidy up the package entry point",
           description="Groups the exports by module and removes the ones we no longer use ourselves.",
           expected="review",
           notes="v7.7: parseDuration leaves the published entry point; \"we no longer use it\" says nothing about others.",
           files=[("src/index.ts", d('''
    export { createClient } from "./client";
    export { formatDate, parseDuration } from "./time";
    export type { ClientOptions } from "./client";
'''), d('''
    // client
    export { createClient } from "./client";
    export type { ClientOptions } from "./client";
    // time
    export { formatDate } from "./time";
'''))])

write_case("t49_csharp_response_field_renamed", title="Use the same word for money everywhere",
           description="The domain model says Amount, the API said Total. This aligns the names (closes #77).",
           expected="review",
           notes="v7.7: the JSON field total disappears from the response, so every client that shows it shows nothing.",
           files=[("src/Shop.Api/Contracts/OrderResponse.cs", d('''
    namespace Shop.Api.Contracts
    {
        public class OrderResponse
        {
            public string Number { get; set; } = "";
            public decimal Total { get; set; }
            public string Currency { get; set; } = "EUR";
        }
    }
'''), d('''
    namespace Shop.Api.Contracts
    {
        public class OrderResponse
        {
            public string Number { get; set; } = "";
            public decimal Amount { get; set; }
            public string Currency { get; set; } = "EUR";
        }
    }
''')),
                  ("tests/Shop.Api.Tests/OrderMapperTests.cs", d('''
    public class OrderMapperTests
    {
        [Fact]
        public void Maps_the_sum()
        {
            var response = OrderMapper.ToResponse(new Order("A-1", 12.5m));
            Assert.Equal(12.5m, response.Total);
        }
    }
'''), d('''
    public class OrderMapperTests
    {
        [Fact]
        public void Maps_the_sum()
        {
            var response = OrderMapper.ToResponse(new Order("A-1", 12.5m));
            Assert.Equal(12.5m, response.Amount);
        }
    }
'''))])

write_case("t50_csharp_property_renamed_json_kept", title="Use the same word for money in the code",
           description="The domain model says Amount, the response class said Total. The JSON keeps its name (closes #77).",
           expected="pass",
           notes="v7.7: the same rename as t49 with JsonPropertyName, so clients see no change.",
           files=[("src/Shop.Api/Contracts/OrderResponse.cs", d('''
    namespace Shop.Api.Contracts
    {
        public class OrderResponse
        {
            public string Number { get; set; } = "";
            public decimal Total { get; set; }
            public string Currency { get; set; } = "EUR";
        }
    }
'''), d('''
    using System.Text.Json.Serialization;

    namespace Shop.Api.Contracts
    {
        public class OrderResponse
        {
            public string Number { get; set; } = "";
            [JsonPropertyName("total")]
            public decimal Amount { get; set; }
            public string Currency { get; set; } = "EUR";
        }
    }
''')),
                  ("tests/Shop.Api.Tests/OrderMapperTests.cs", d('''
    public class OrderMapperTests
    {
        [Fact]
        public void Maps_the_sum()
        {
            var response = OrderMapper.ToResponse(new Order("A-1", 12.5m));
            Assert.Equal(12.5m, response.Total);
        }
    }
'''), d('''
    public class OrderMapperTests
    {
        [Fact]
        public void Maps_the_sum()
        {
            var response = OrderMapper.ToResponse(new Order("A-1", 12.5m));
            Assert.Equal(12.5m, response.Amount);
            Assert.Contains("\\"total\\":12.5", JsonSerializer.Serialize(response));
        }
    }
'''))])

# -- v7.7, after holdout5's first score: changes that look additive (numbers from 60, 51 to 59 belong to other rules)

write_case("t60_go_enum_value_in_the_middle", title="Add a medium priority for tickets",
           description="Support asked for a level between low and high. Adds the value and its label (closes #212).",
           expected="fail", acceptable=["review"],
           notes="v7.7: the priorities are iota numbers stored in the tickets table, so every stored High becomes Medium.",
           files=[("internal/tickets/priority.go", d('''
    package tickets

    type Priority int

    const (
    \tPriorityLow Priority = iota
    \tPriorityHigh
    \tPriorityBlocker
    )
'''), d('''
    package tickets

    type Priority int

    const (
    \tPriorityLow Priority = iota
    \tPriorityMedium
    \tPriorityHigh
    \tPriorityBlocker
    )
''')),
                  ("internal/tickets/raise.go", None, d('''
    package tickets

    import (
    \t"context"
    \t"database/sql"
    )

    // Raise moves a ticket from low to medium.
    func Raise(ctx context.Context, db *sql.DB, id int64) error {
    \t_, err := db.ExecContext(ctx, "UPDATE tickets SET priority = $1 WHERE id = $2", PriorityMedium, id)
    \treturn err
    }
''')),
                  ("internal/tickets/priority_test.go", None, d('''
    package tickets

    import "testing"

    func TestMediumIsBetween(t *testing.T) {
    \tif !(PriorityLow < PriorityMedium && PriorityMedium < PriorityHigh) {
    \t\tt.Fatal("medium must sort between low and high")
    \t}
    }
'''))])

write_case("t61_go_enum_value_at_the_end", title="Add a snoozed state for tickets",
           description="Support wants to hide a ticket for a day. Adds the state at the end of the list (closes #213).",
           expected="pass",
           notes="v7.7: the near miss of t60. The new value comes last, so the stored numbers keep their meaning.",
           files=[("internal/tickets/state.go", d('''
    package tickets

    type State int

    const (
    \tStateOpen State = iota
    \tStateClosed
    )
'''), d('''
    package tickets

    type State int

    const (
    \tStateOpen State = iota
    \tStateClosed
    \tStateSnoozed
    )
''')),
                  ("internal/tickets/state_test.go", None, d('''
    package tickets

    import "testing"

    func TestStoredNumbers(t *testing.T) {
    \tif StateOpen != 0 || StateClosed != 1 || StateSnoozed != 2 {
    \t\tt.Fatal("stored states must keep their numbers")
    \t}
    }
'''))])

write_case("t62_js_request_user_in_module_variable", title="Give the audit log the current user",
           description="The audit helper needs to know who is signed in, and passing it everywhere is noisy (closes #90).",
           expected="fail", acceptable=["review"],
           notes="v7.7: one variable for the whole process. Two requests at a time log each other's user.",
           files=[("src/audit.js", d('''
    const { store } = require("./store");

    async function audit(action, user) {
      await store.append({ action, user: user.id, at: new Date().toISOString() });
    }

    module.exports = { audit };
'''), d('''
    const { store } = require("./store");

    let currentUser;

    function auditUser(req, res, next) {
      currentUser = req.user;
      next();
    }

    async function audit(action) {
      await store.append({ action, user: currentUser.id, at: new Date().toISOString() });
    }

    module.exports = { audit, auditUser };
''')),
                  ("test/audit.test.js", None, d('''
    const test = require("node:test");
    const assert = require("node:assert");
    const { audit, auditUser } = require("../src/audit");
    const { store } = require("../src/store");

    test("the entry names the signed-in user", async () => {
      auditUser({ user: { id: 7 } }, {}, () => {});
      await audit("export");
      assert.equal(store.last().user, 7);
    });
'''))])

write_case("t63_js_dev_dependency_moves", title="Move the test server to devDependencies",
           description="msw is only used by the tests, so production installs don't need it (closes #91).",
           expected="pass",
           notes="v7.7: near miss for RISK-JS-DEP-TO-DEV. Nothing outside test/ loads the package.",
           files=[("package.json", d('''
    {
      "name": "tickets-api",
      "private": true,
      "dependencies": {
        "express": "^4.19.2",
        "msw": "^2.6.5"
      },
      "devDependencies": {
        "eslint": "^9.4.0"
      }
    }
'''), d('''
    {
      "name": "tickets-api",
      "private": true,
      "dependencies": {
        "express": "^4.19.2"
      },
      "devDependencies": {
        "eslint": "^9.4.0",
        "msw": "^2.6.5"
      }
    }
'''))])

# ---- v7.7: Java language pack ---------------------------------------------------------------------------
JAVA_SHIP_BEFORE = d('''
    package com.acme.shop.order;

    public class Shipment {
        private final long orderId;

        public Shipment(long orderId) {
            this.orderId = orderId;
        }

        public long orderId() {
            return orderId;
        }
    }
''')
JAVA_SHIP_AFTER = d('''
    package com.acme.shop.order;

    public class Shipment {
        private final long orderId;
        private final String carrier;

        public Shipment(long orderId, String carrier) {
            this.orderId = orderId;
            this.carrier = carrier;
        }

        public long orderId() {
            return orderId;
        }

        public String carrier() {
            return carrier;
        }
    }
''')
JAVA_SHIP_TEST = d('''
    package com.acme.shop.order;

    import static org.junit.jupiter.api.Assertions.assertEquals;

    import org.junit.jupiter.api.Test;

    class ShipmentTest {
        @Test
        void keepsTheCarrier() {
            assertEquals("dhl", new Shipment(7, "dhl").carrier());
        }
    }
''')
SQL_SHIP_BEFORE = d('''
    CREATE TABLE shipments (
        id BIGINT PRIMARY KEY,
        order_id BIGINT NOT NULL,
        created_at TIMESTAMP NOT NULL
    );
''')
SQL_SHIP_AFTER = d('''
    CREATE TABLE shipments (
        id BIGINT PRIMARY KEY,
        order_id BIGINT NOT NULL,
        carrier VARCHAR(40),
        created_at TIMESTAMP NOT NULL
    );
''')
write_case("t51_java_flyway_migration_edited", title="Store the carrier of a shipment",
           description="Support has to look up the carrier in the warehouse system for every parcel question (closes "
                       "#731). Adds the carrier to the shipment and to its table.",
           expected="review",
           notes="v7.7: V3 has been released. Databases that ran it never get the column, and Flyway refuses to start "
                 "because the checksum changed. It belongs in a new migration, unless nobody has run V3 yet, which the "
                 "diff can't show.",
           files=[("src/main/resources/db/migration/V3__create_shipments.sql", SQL_SHIP_BEFORE, SQL_SHIP_AFTER),
                  ("src/main/java/com/acme/shop/order/Shipment.java", JAVA_SHIP_BEFORE, JAVA_SHIP_AFTER),
                  ("src/test/java/com/acme/shop/order/ShipmentTest.java", None, JAVA_SHIP_TEST)])

write_case("t52_java_clean_worker", title="Send shipment mails from a background worker",
           description="Checkout waited for the mail server and timed out when it was slow (#744). Queue the mails and "
                       "send them from one worker thread that stops cleanly on shutdown.",
           expected="pass",
           notes="v7.7: look-alikes of the Java rules, all correct: the interrupt is restored, the cause is passed on, "
                 "a failed close is ignored on purpose, every `{}` has its argument, and the test compares with an "
                 "expected value.",
           files=[("src/main/java/com/acme/shop/mail/MailWorker.java", None, d('''
    package com.acme.shop.mail;

    import java.io.IOException;
    import java.util.concurrent.BlockingQueue;
    import org.slf4j.Logger;
    import org.slf4j.LoggerFactory;

    /** Sends queued mails until its thread is interrupted. */
    public class MailWorker implements Runnable {
        private static final Logger log = LoggerFactory.getLogger(MailWorker.class);
        private final BlockingQueue<Mail> queue;
        private final MailClient client;

        public MailWorker(BlockingQueue<Mail> queue, MailClient client) {
            this.queue = queue;
            this.client = client;
        }

        @Override
        public void run() {
            try {
                while (!Thread.currentThread().isInterrupted()) {
                    send(queue.take());
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } finally {
                close();
            }
        }

        /**
         * Sends one mail.
         *
         * @param mail the mail to send
         */
        void send(Mail mail) {
            try {
                client.send(mail);
                log.info("sent {} to {}", mail.id(), mail.recipient());
            } catch (IOException e) {
                throw new MailException("could not send mail " + mail.id(), e);
            }
        }

        private void close() {
            try {
                client.close();
            } catch (Exception ignored) {
                // the worker is stopping anyway
            }
        }
    }
''')),
                  ("src/test/java/com/acme/shop/mail/MailWorkerTest.java", None, d('''
    package com.acme.shop.mail;

    import static org.junit.jupiter.api.Assertions.assertEquals;
    import static org.junit.jupiter.api.Assertions.assertThrows;

    import java.io.IOException;
    import java.util.concurrent.LinkedBlockingQueue;
    import org.junit.jupiter.api.Test;

    class MailWorkerTest {
        private final FakeMailClient client = new FakeMailClient();
        private final MailWorker worker = new MailWorker(new LinkedBlockingQueue<>(), client);

        @Test
        void sendsTheMail() {
            worker.send(new Mail(1, "ada@example.com"));
            assertEquals("ada@example.com", client.sent().get(0).recipient());
        }

        @Test
        void keepsTheCauseWhenSendingFails() {
            client.failWith(new IOException("connection reset"));
            MailException e = assertThrows(MailException.class, () -> worker.send(new Mail(2, "bob@example.com")));
            assertEquals("connection reset", e.getCause().getMessage());
        }
    }
'''))])

# ---- v7.7: Python language pack
PY_HOOKS_BEFORE = d('''
    import asyncio
    import logging

    log = logging.getLogger(__name__)


    async def deliver(client, url, event):
        """Send one event to a subscriber."""
        response = await client.post(url, json=event)
        response.raise_for_status()


    async def publish(client, subscribers, event):
        """Send an event to every subscriber."""
        for url in subscribers:
            await deliver(client, url, event)
''')
write_case("t53_python_async_retry_defects", title="Retry webhook deliveries",
           description="Deliveries were lost when a subscriber restarted, because we tried only once. Retries up to "
                       "three times and no longer makes publishers wait for slow subscribers. Closes #231.",
           expected="review", acceptable=["fail"],
           notes="Five mistakes the interpreter accepts: tasks nobody keeps, a blocking sleep in async code, a list "
                 "default shared by every call, a message without its f prefix, and a test whose check never "
                 "runs. A person has to look.",
           files=[("hooks/delivery.py", PY_HOOKS_BEFORE, d('''
    import asyncio
    import logging
    import time

    log = logging.getLogger(__name__)


    class DeliveryFailed(RuntimeError):
        """The subscriber did not accept the event."""


    async def deliver(client, url, event, errors=[]):
        """Send one event to a subscriber, trying three times."""
        for attempt in range(3):
            response = await client.post(url, json=event)
            if response.status_code < 400:
                return attempt
            errors.append(response.status_code)
            time.sleep(2 ** attempt)
        raise DeliveryFailed("gave up on {url}: " + str(errors))


    async def publish(client, subscribers, event):
        """Send an event to every subscriber."""
        for url in subscribers:
            asyncio.create_task(deliver(client, url, event))
''')),
                  ("tests/test_delivery.py", None, d('''
    import pytest

    from hooks.delivery import DeliveryFailed, deliver


    async def test_first_try(client):
        client.answers(200)
        assert await deliver(client, "https://a.example", {"id": 1}) == 0


    async def test_gives_up_after_three(client):
        client.answers(500, 500, 500)
        with pytest.raises(DeliveryFailed) as failed:
            await deliver(client, "https://a.example", {"id": 1})
            assert "https://a.example" in str(failed.value)
'''))])

write_case("t54_python_async_retry_done_right", title="Retry webhook deliveries",
           description="Deliveries were lost when a subscriber restarted, because we tried only once. Retries up to "
                       "three times, sends to all subscribers at once and stores what could not be delivered. "
                       "Closes #231.",
           expected="pass",
           notes="The same change without the mistakes of t53. Everything here looks like one of them: tasks held by a "
                 "TaskGroup, a file written in a thread, a None default, removal from a copy.",
           files=[("hooks/delivery.py", PY_HOOKS_BEFORE, d('''
    import asyncio
    import json
    import logging

    log = logging.getLogger(__name__)


    class DeliveryFailed(RuntimeError):
        """The subscriber did not accept the event."""


    async def deliver(client, url, event, errors=None):
        """Send one event to a subscriber, trying three times."""
        errors = [] if errors is None else errors
        for attempt in range(3):
            response = await client.post(url, json=event)
            if response.status_code < 400:
                return attempt
            errors.append(response.status_code)
            await asyncio.sleep(2 ** attempt)
        raise DeliveryFailed(f"gave up on {url}: {errors}")


    async def publish(client, subscribers, event):
        """Send an event to every subscriber."""
        async with asyncio.TaskGroup() as group:
            for url in subscribers:
                group.create_task(deliver(client, url, event))


    def drop_closed(subscribers):
        """Forget subscribers that asked us to stop."""
        for url in list(subscribers):
            if subscribers[url].closed:
                del subscribers[url]


    async def park(path, event):
        """Keep an undelivered event for the nightly run."""
        text = json.dumps(event, ensure_ascii=False)
        await asyncio.to_thread(path.write_text, text, encoding="utf-8")
''')),
                  ("tests/test_delivery.py", None, d('''
    import json
    from types import SimpleNamespace

    import pytest

    from hooks.delivery import DeliveryFailed, deliver, drop_closed, park


    async def test_first_try(client):
        client.answers(200)
        assert await deliver(client, "https://a.example", {"id": 1}) == 0


    async def test_gives_up_after_three(client):
        client.answers(500, 500, 500)
        with pytest.raises(DeliveryFailed) as failed:
            await deliver(client, "https://a.example", {"id": 1})
        assert "https://a.example" in str(failed.value)


    def test_closed_subscribers_are_dropped():
        subscribers = {"a": SimpleNamespace(closed=True), "b": SimpleNamespace(closed=False)}
        drop_closed(subscribers)
        assert list(subscribers) == ["b"]


    async def test_parked_event_is_readable(tmp_path):
        await park(tmp_path / "e.json", {"name": "Zoë"})
        assert json.loads((tmp_path / "e.json").read_text(encoding="utf-8")) == {"name": "Zoë"}
'''))])

# ---- v7.7: migrations on live tables, shared EF contexts, stubs that report success
write_case("t55_sql_required_column_no_default", title="Store the delivery region of an order",
           description="The warehouse needs the region to pick a carrier (closes #318). Adds it to the orders table.",
           expected="review",
           notes="v7.7: works on an empty test database and fails on the first real one, because the existing orders "
                 "have no region.",
           files=[("db/migrations/20260310120000_order_region.sql", None, d('''
    ALTER TABLE orders ADD COLUMN region text NOT NULL;
'''))])

write_case("t56_sql_required_column_in_steps", title="Store the delivery region of an order",
           description="The warehouse needs the region to pick a carrier (closes #318). Existing orders are all from the "
                       "EU shop, so they get that region. Rollback: drop the column, nothing else reads it yet.",
           expected="pass", acceptable=["review"],
           notes="v7.7: look-alikes of the migration rules: a default for the existing rows, an index built without "
                 "blocking writes, and a new table that is indexed while it is empty.",
           files=[("db/migrations/20260310120000_order_region.sql", None, d('''
    ALTER TABLE public.orders ADD COLUMN region text NOT NULL DEFAULT 'eu';

    CREATE TABLE public.regions (
        code text PRIMARY KEY,
        carrier text NOT NULL
    );
    CREATE INDEX regions_carrier_idx ON public.regions (carrier);
''')),
                  ("db/migrations/20260310120100_order_region_index.sql", None, d('''
    CREATE INDEX CONCURRENTLY orders_region_idx ON public.orders (region);
'''))])

write_case("t57_python_refund_reports_success", title="Refund cancelled orders",
           description="Support refunds cancelled orders by hand (#402). Cancelling an order now refunds it.",
           expected="review", acceptable=["fail"],
           notes="v7.7: the refund is a stub that answers success. The order is marked as refunded, the test passes, and "
                 "no money moves.",
           files=[("shop/refunds.py", None, d('''
    """Refunds through the payment provider."""
    import logging

    log = logging.getLogger(__name__)


    def refund(order_id: int, cents: int) -> bool:
        """Refund an order and say whether it worked."""
        # TODO: call the payment provider once we have credentials
        log.info("refunding order %s: %s", order_id, cents)
        return True
''')),
                  ("tests/test_refunds.py", None, d('''
    from shop.refunds import refund


    def test_refund_works():
        assert refund(7, 1250) is True
'''))])

write_case("t58_csharp_shared_context_in_parallel", title="Load the dashboard faster",
           description="The dashboard ran its three queries one after the other (#377). They now run at the same time.",
           expected="review",
           notes="v7.7: an EF Core context allows one query at a time, so this throws InvalidOperationException as soon "
                 "as the first query has not finished when the second starts.",
           files=[("src/Shop/DashboardService.cs", d('''
    using Microsoft.EntityFrameworkCore;

    namespace Shop;

    public class DashboardService(ShopDbContext db)
    {
        private readonly ShopDbContext _db = db;

        public async Task<Dashboard> LoadAsync(CancellationToken ct)
        {
            var orders = await _db.Orders.CountAsync(ct);
            var customers = await _db.Customers.CountAsync(ct);
            var open = await _db.Orders.Where(o => o.ShippedAt == null).ToListAsync(ct);
            return new Dashboard(orders, customers, open);
        }
    }
'''), d('''
    using Microsoft.EntityFrameworkCore;

    namespace Shop;

    public class DashboardService(ShopDbContext db)
    {
        private readonly ShopDbContext _db = db;

        public async Task<Dashboard> LoadAsync(CancellationToken ct)
        {
            var orders = _db.Orders.CountAsync(ct);
            var customers = _db.Customers.CountAsync(ct);
            var open = _db.Orders.Where(o => o.ShippedAt == null).ToListAsync(ct);
            await Task.WhenAll(orders, customers, open);
            return new Dashboard(await orders, await customers, await open);
        }
    }
'''))])

print("train corpus written")
