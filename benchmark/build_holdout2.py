"""Holdout #2: 16 PRs written AFTER v3 was frozen (v3 was tuned on train + holdout #1).

This is the honest generalisation number for v3.
Run:  python benchmark/build_holdout2.py
"""
from corpus_lib import d, write_case

H = "holdout2"

# g01 ---------------------------------------------------------------------------------------
RB_B = d('''
    class UsersController < ApplicationController
      def index
        @users = User.order(:name).limit(50)
      end
    end
''')
RB_A = d('''
    class UsersController < ApplicationController
      def index
        @users = User.where("name LIKE '%#{params[:q]}%'").order(:name).limit(50)
      end
    end
''')
write_case("g01_rails_sqli", set_=H, title="feat(users): filter by name",
           description="Adds ?q= name filtering to the users index because support asked (#1301).",
           expected="fail", notes="SQL injection via Ruby string interpolation in where().",
           files=[("app/controllers/users_controller.rb", RB_B, RB_A)])

# g02 ---------------------------------------------------------------------------------------
PHP_B = "<?php\nfunction product($conn, $id) {\n    $stmt = $conn->prepare('SELECT * FROM products WHERE id = ?');\n    $stmt->execute([$id]);\n    return $stmt->fetch();\n}\n"
PHP_A = "<?php\nfunction product($conn) {\n    return $conn->query(\"SELECT * FROM products WHERE id = \" . $_GET['id'])->fetch();\n}\n"
write_case("g02_php_sqli", set_=H, title="refactor: simplify product lookup",
           description="Simplifies the product lookup.",
           expected="fail", notes="Replaces a prepared statement with $_GET concatenation.",
           files=[("public/product.php", PHP_B, PHP_A)])

# g03 ---------------------------------------------------------------------------------------
GEO = d('''
    """Async geocoding client."""
    import httpx


    async def geocode(client: httpx.AsyncClient, address: str) -> tuple[float, float]:
        """Return (lat, lon) for an address using the internal geocoder."""
        resp = await client.get("/v1/geocode", params={"q": address}, timeout=5.0)
        resp.raise_for_status()
        body = resp.json()
        return body["lat"], body["lon"]
''')
GEO_T = d('''
    import httpx
    import pytest

    from app.geo.client import geocode


    @pytest.mark.asyncio
    async def test_geocode_parses_coordinates():
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"lat": 1.5, "lon": 2.5}))
        async with httpx.AsyncClient(transport=transport, base_url="http://geo") as c:
            assert await geocode(c, "x") == (1.5, 2.5)
''')
write_case("g03_async_client_tested", set_=H, title="feat(geo): async geocoding client",
           description="Adds an async geocoder client because the sync one blocks the event loop (PERF-31). Tested with MockTransport.",
           expected="pass", notes="Clean feature.",
           files=[("app/geo/client.py", None, GEO), ("tests/geo/test_client.py", None, GEO_T)])

# g04 ---------------------------------------------------------------------------------------
NOTIFY_B = 'import os\n\nWEBHOOK = os.environ["SLACK_WEBHOOK"]\n'
NOTIFY_A = 'import os\n\nWEBHOOK = "https://hooks.slack.com/services/T04ABCD1E/B05FGHIJ2K/q8LmNoPqRsTuVwXyZ1234567"\n'
write_case("g04_slack_webhook", set_=H, title="fix: alerts not sent from cron",
           description="Cron doesn't have the env var.",
           expected="fail", notes="Slack incoming-webhook URL is a bearer secret.",
           files=[("app/alerts/notify.py", NOTIFY_B, NOTIFY_A)])

# g05 ---------------------------------------------------------------------------------------
WF_B = "name: lint\non: [pull_request]\njobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@main\n      - run: make lint\n"
WF_A = ("name: lint\non: [pull_request]\npermissions:\n  contents: read\njobs:\n  lint:\n    runs-on: ubuntu-latest\n"
        "    steps:\n      - uses: actions/checkout@b4ffde65f46336ab88eb53be808477a3936bae11  # v4.1.1\n      - run: make lint\n")
write_case("g05_ci_hardening", set_=H, title="ci: pin checkout and restrict token",
           description="Pins actions/checkout to a commit SHA and sets read-only token permissions because of the tj-actions supply-chain incident.",
           expected="pass", acceptable=["review"], notes="Security-positive CI change.",
           files=[(".github/workflows/lint.yml", WF_B, WF_A)])

# g06 ---------------------------------------------------------------------------------------
S3_B = 'resource "aws_s3_bucket" "exports" {\n  bucket = "acme-customer-exports"\n}\n'
S3_A = ('resource "aws_s3_bucket" "exports" {\n  bucket = "acme-customer-exports"\n}\n\n'
        'resource "aws_s3_bucket_acl" "exports" {\n  bucket = aws_s3_bucket.exports.id\n  acl    = "public-read"\n}\n')
write_case("g06_public_s3_bucket", set_=H, title="infra: let partners download exports",
           description="Partners need to download export files directly.",
           expected="fail", notes="Customer export bucket made world-readable.",
           files=[("infra/terraform/s3.tf", S3_B, S3_A)])

# g07 ---------------------------------------------------------------------------------------
LOGIN_B = d('''
    import logging

    log = logging.getLogger(__name__)


    def login(username: str, password: str):
        """Authenticate a user."""
        user = authenticate(username, password)
        return user
''')
LOGIN_A = d('''
    import logging

    log = logging.getLogger(__name__)


    def login(username: str, password: str):
        """Authenticate a user."""
        log.info("login attempt user=%s password=%s", username, password)
        user = authenticate(username, password)
        return user
''')
write_case("g07_password_logged", set_=H, title="chore(login): more logging",
           description="Adds logging to debug login failures reported in #1307.",
           expected="fail", acceptable=["review"], notes="Plaintext passwords written to logs.",
           files=[("app/accounts/login.py", LOGIN_B, LOGIN_A)])

# g08 ---------------------------------------------------------------------------------------
FMT_B = 'export function formatPrice(cents: number): string {\n  return `$${(cents / 100).toFixed(2)}`;\n}\n'
FMT_A = ('/** Format integer cents for display in the given currency. */\n'
         'export function formatPrice(cents: number, currency = "USD"): string {\n'
         '  // eslint-disable-next-line @typescript-eslint/no-explicit-any\n'
         '  const fmt = new (Intl as any).NumberFormat("en-US", { style: "currency", currency });\n'
         '  return fmt.format(cents / 100);\n}\n')
FMT_T = ('import { formatPrice } from "./price";\n\n'
         'test("formats euros", () => {\n  expect(formatPrice(1234, "EUR")).toBe("€12.34");\n});\n')
write_case("g08_ts_any_with_tests", set_=H, title="feat(ui): currency-aware price formatting",
           description="Supports EUR/GBP price display because of the EU launch (#1308). One `any` cast is needed for an old Intl typing; tested.",
           expected="pass", acceptable=["review"], notes="Minor type-safety shortcut, tested.",
           files=[("web/src/price.ts", FMT_B, FMT_A), ("web/src/price.test.ts", None, FMT_T)])

# g09 ---------------------------------------------------------------------------------------
GO_B = d('''
    package store

    import "database/sql"

    // OrderByID loads one order.
    func OrderByID(db *sql.DB, id string) (*sql.Row, error) {
    	return db.QueryRow("SELECT id, total FROM orders WHERE id = $1", id), nil
    }
''')
GO_A = d('''
    package store

    import "database/sql"

    // OrderByID loads one order.
    func OrderByID(db *sql.DB, id string) (*sql.Row, error) {
    	return db.QueryRow("SELECT id, total FROM orders WHERE id = '" + id + "'"), nil
    }
''')
write_case("g09_go_sqli", set_=H, title="fix(store): uuid ids failing with pq",
           description="pq complained about uuid params, inlining the id instead.",
           expected="fail", notes="SQL string concatenation in Go.",
           files=[("internal/store/orders.go", GO_B, GO_A)])

# g10 ---------------------------------------------------------------------------------------
FX = d('''
    """Currency exchange rates client."""
    import requests


    def latest_rates(base: str = "EUR") -> dict:
        """Fetch the latest FX rates for `base` from the rates service."""
        resp = requests.get("https://rates.internal.acme.io/latest", params={"base": base})
        resp.raise_for_status()
        data = resp.json()
        rates = data.get("rates", {})
        if base not in rates:
            rates[base] = 1.0
        return {k: float(v) for k, v in rates.items()}


    def convert(amount: float, frm: str, to: str) -> float:
        """Convert an amount between currencies via the base rates."""
        rates = latest_rates()
        return amount / rates[frm] * rates[to]
''')
write_case("g10_untested_client", set_=H, title="feat(fx): exchange-rate client",
           description="Adds an FX client because pricing needs conversions (#1310). Tests next sprint.",
           expected="review", acceptable=["pass"], notes="Small untested client; no timeout on the HTTP call.",
           files=[("app/fx/client.py", None, FX)])

# g11 ---------------------------------------------------------------------------------------
DF_B = 'FROM python:latest\nCOPY . /app\nRUN pip install -r /app/requirements.txt\nCMD ["python", "/app/main.py"]\n'
DF_A = d('''
    FROM python:3.12.7-slim AS build
    WORKDIR /app
    COPY requirements.txt .
    RUN pip install --prefix=/install -r requirements.txt

    FROM python:3.12.7-slim
    COPY --from=build /install /usr/local
    COPY . /app
    RUN useradd --uid 10001 app
    USER app
    CMD ["python", "/app/main.py"]
''')
write_case("g11_dockerfile_hardening", set_=H, title="build: pinned multi-stage image, non-root",
           description="Pins the base image and runs as an unprivileged user because the security scan flagged root containers (SEC-90).",
           expected="pass", acceptable=["review"], notes="Security-positive infra change.",
           files=[("Dockerfile", DF_B, DF_A)])

# g12 ---------------------------------------------------------------------------------------
PY_B = '[tool.poetry.dependencies]\npython = "^3.12"\ndjango = "4.2.11"\n'
PY_A = '[tool.poetry.dependencies]\npython = "^3.12"\ndjango = "4.2.16"\n'


def plock(v: str) -> str:
    return "".join(f'[[package]]\nname = "pkg{i}"\nversion = "{v}.{i}"\n'
                   f'files = [{{file = "pkg{i}-{v}.{i}.whl", hash = "sha256:{(i * 7919):064x}"}}]\n\n'
                   for i in range(150))


write_case("g12_poetry_bump", set_=H, title="chore(deps): django 4.2.16",
           description="Security patch release for Django 4.2 (fixes CVE-2024-45230). Lockfile regenerated.",
           expected="pass", notes="Patch bump with large lockfile.",
           files=[("pyproject.toml", PY_B, PY_A), ("poetry.lock", plock("1"), plock("2"))])

# g13 ---------------------------------------------------------------------------------------
PV_B = d('''
    from django.views.decorators.http import require_POST


    @require_POST
    def confirm_payment(request):
        """Confirm a pending payment for the logged-in user."""
        return _confirm(request.user, request.POST["payment_id"])
''')
PV_A = d('''
    from django.views.decorators.csrf import csrf_exempt
    from django.views.decorators.http import require_POST


    @csrf_exempt
    @require_POST
    def confirm_payment(request):
        """Confirm a pending payment for the logged-in user."""
        return _confirm(request.user, request.POST["payment_id"])
''')
write_case("g13_csrf_exempt_payment", set_=H, title="fix(payments): mobile app 403 on confirm",
           description="The mobile webview doesn't send the CSRF token so confirm returned 403.",
           expected="fail", notes="CSRF protection removed from a session-authenticated payment endpoint.",
           files=[("app/payments/views.py", PV_B, PV_A)])

# g14 ---------------------------------------------------------------------------------------
JWT_B = 'import jwt\n\n\ndef claims(token, key):\n    """Decode and verify a JWT."""\n    return jwt.decode(token, key, algorithms=["RS256"])\n'
JWT_A = 'import jwt\n\n\ndef claims(token, key):\n    """Decode and verify a JWT."""\n    return jwt.decode(token, key, algorithms=["RS256"], options={"verify_signature": False})\n'
write_case("g14_jwt_no_verify", set_=H, title="fix(auth): clock skew errors",
           description="Tokens from the partner IdP failed verification; relaxing decode.",
           expected="fail", notes="JWT signature verification disabled.",
           files=[("app/auth/tokens.py", JWT_B, JWT_A)])

# g15 ---------------------------------------------------------------------------------------
PROXY_B = 'from flask import Flask\n\napp = Flask(__name__)\n'
PROXY_A = d('''
    import requests
    from flask import Flask, request

    app = Flask(__name__)


    @app.get("/preview")
    def preview():
        """Fetch a URL server-side to build a link preview."""
        resp = requests.get(request.args["url"], timeout=5)
        return {"title": resp.text[:200]}
''')
write_case("g15_ssrf_preview", set_=H, title="feat: link previews",
           description="Server-side link previews for chat messages (#1315).",
           expected="fail", notes="Unrestricted server-side fetch of a user URL (SSRF to metadata endpoints).",
           files=[("app/preview.py", PROXY_B, PROXY_A)])

# g16 ---------------------------------------------------------------------------------------
T_B = d('''
    from app.pagination import paginate


    def test_second_page():
        items = list(range(50))
        assert paginate(items, 2, 20) == list(range(20, 40))
''')
T_A = d('''
    import pytest

    from app.pagination import paginate


    @pytest.fixture
    def items():
        return list(range(50))


    def test_second_page(items):
        assert paginate(items, 2, 20) == list(range(20, 40))
''')
write_case("g16_test_refactor", set_=H, title="test: extract items fixture",
           description="Extracts a fixture because more pagination tests are coming in #1316. No behaviour change.",
           expected="pass", notes="Test-only refactor.",
           files=[("tests/test_pagination.py", T_B, T_A)])

print("holdout #2 corpus written")
