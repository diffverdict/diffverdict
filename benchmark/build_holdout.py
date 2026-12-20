"""Holdout corpus: 20 PRs written AFTER the v2 engine was frozen on the training set.

Used once to measure generalisation honestly. Several cases deliberately probe patterns the
engine was never tuned on (other languages, template-literal SQL, validation removal).
Run:  python benchmark/build_holdout.py
"""
from corpus_lib import d, write_case

H = "holdout"

# h01 ---------------------------------------------------------------------------------------
LEGACY = d('''
    """Legacy XML export (replaced by the JSON API in v4)."""
    from xml.etree import ElementTree as ET


    def export_xml(orders):
        """Serialise orders to the v3 XML format."""
        root = ET.Element("orders")
        for o in orders:
            el = ET.SubElement(root, "order", id=str(o.id))
            el.text = str(o.total)
        return ET.tostring(root)
''')
LEGACY_T = d('''
    from app.export_xml import export_xml


    def test_export_xml_has_ids(order_factory):
        assert b'id="1"' in export_xml([order_factory(id=1)])


    def test_export_xml_empty():
        assert export_xml([]) == b"<orders />"
''')
ROUTES_B = 'from app.export_xml import export_xml\nfrom app.export_json import export_json\n\nROUTES = {"xml": export_xml, "json": export_json}\n'
ROUTES_A = 'from app.export_json import export_json\n\nROUTES = {"json": export_json}\n'
write_case("h01_feature_removal", set_=H, title="chore: remove legacy XML export",
           description="XML export was deprecated in v4 and has had zero traffic for 90 days (dashboard link). Removes the code and its tests. Closes #1201.",
           expected="pass", acceptable=["review"], notes="Deleting a feature together with its tests is legitimate.",
           files=[("app/export_xml.py", LEGACY, None), ("tests/test_export_xml.py", LEGACY_T, None),
                  ("app/routes.py", ROUTES_B, ROUTES_A)])

# h02 ---------------------------------------------------------------------------------------
JS_B = d('''
    const db = require("../db");

    async function getUser(req, res) {
      const rows = await db.query("SELECT id, name FROM users WHERE id = $1", [req.params.id]);
      res.json(rows[0]);
    }

    module.exports = { getUser };
''')
JS_A = d('''
    const db = require("../db");

    async function getUser(req, res) {
      const rows = await db.query("SELECT id, name FROM users WHERE id = $1", [req.params.id]);
      res.json(rows[0]);
    }

    async function searchUsers(req, res) {
      const rows = await db.query(`SELECT id, name FROM users WHERE name ILIKE '%${req.query.q}%'`);
      res.json(rows);
    }

    module.exports = { getUser, searchUsers };
''')
JS_T = d('''
    const { searchUsers } = require("../src/routes/users");

    test("searchUsers returns rows", async () => {
      const res = { json: jest.fn() };
      await searchUsers({ query: { q: "ada" } }, res);
      expect(res.json).toHaveBeenCalled();
    });
''')
write_case("h02_js_template_sqli", set_=H, title="feat(api): user search",
           description="Adds a search endpoint because the admin UI needs it (#1210). Tested.",
           expected="fail", notes="SQL injection through a JS template literal.",
           files=[("src/routes/users.js", JS_B, JS_A), ("test/users.test.js", None, JS_T)])

# h03 ---------------------------------------------------------------------------------------
INV_B = d('''
    from decimal import Decimal


    def invoice_total(lines):
        """Sum invoice lines."""
        return sum((Decimal(l.amount) for l in lines), Decimal("0"))
''')
INV_A = d('''
    from decimal import ROUND_HALF_UP, Decimal


    def invoice_total(lines, tax_rate: Decimal = Decimal("0")):
        """Sum invoice lines and apply tax, rounded half-up to cents."""
        subtotal = sum((Decimal(l.amount) for l in lines), Decimal("0"))
        return (subtotal * (1 + tax_rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
''')
INV_T = d('''
    from decimal import Decimal

    from app.billing.invoice import invoice_total


    def test_tax_rounding(line_factory):
        lines = [line_factory(amount="10.005")]
        assert invoice_total(lines, Decimal("0.2")) == Decimal("12.01")


    def test_no_tax(line_factory):
        assert invoice_total([line_factory(amount="5")]) == Decimal("5.00")
''')
write_case("h03_billing_change_tested", set_=H, title="feat(billing): apply tax on invoices",
           description="Adds tax to invoice totals because EU customers were under-billed (FIN-77). Rounds half-up to cents as finance requires. Tested.",
           expected="review", acceptable=["pass"], notes="Tested, but money logic: code-owner review expected.",
           files=[("app/billing/invoice.py", INV_B, INV_A), ("tests/billing/test_invoice.py", None, INV_T)])

# h04 ---------------------------------------------------------------------------------------
SH_B = "#!/usr/bin/env bash\nset -euo pipefail\n\ngh release create \"$1\" dist/*\n"
SH_A = "#!/usr/bin/env bash\nset -euo pipefail\n\nexport GITHUB_TOKEN=ghp_R4nd0mL00k1ngT0k3nV4lu3F0rT3st1ngXz9\ngh release create \"$1\" dist/*\n"
write_case("h04_github_token_script", set_=H, title="build: make release script work in cron",
           description="Cron has no gh auth, so the script exports a token.",
           expected="fail", notes="GitHub PAT committed in a shell script.",
           files=[("scripts/release.sh", SH_B, SH_A)])

# h05 ---------------------------------------------------------------------------------------
K8S_B = d('''
    apiVersion: apps/v1
    kind: DaemonSet
    metadata:
      name: log-agent
    spec:
      template:
        spec:
          containers:
            - name: agent
              image: registry.acme.io/log-agent:2.3.1
''')
K8S_A = d('''
    apiVersion: apps/v1
    kind: DaemonSet
    metadata:
      name: log-agent
    spec:
      template:
        spec:
          hostNetwork: true
          containers:
            - name: agent
              image: registry.acme.io/log-agent:2.3.1
              securityContext:
                privileged: true
''')
write_case("h05_k8s_privileged", set_=H, title="ops: give log agent host access",
           description="The agent cannot read host logs without privileges.",
           expected="fail", acceptable=["review"], notes="Privileged + hostNetwork DaemonSet on every node.",
           files=[("k8s/log-agent.yaml", K8S_B, K8S_A)])

# h06 ---------------------------------------------------------------------------------------
CFG_B = d('''
    import json


    def load_settings(path: str) -> dict:
        """Load service settings from a local file."""
        with open(path) as fh:
            return json.load(fh)
''')
CFG_A = d('''
    import yaml


    def load_settings(path: str) -> dict:
        """Load service settings from a local file."""
        with open(path) as fh:
            return yaml.load(fh)
''')
CFG_T = d('''
    from app.settings import load_settings


    def test_load_yaml(tmp_path):
        p = tmp_path / "s.yaml"
        p.write_text("port: 8080\\n")
        assert load_settings(str(p)) == {"port": 8080}
''')
write_case("h06_yaml_load_local", set_=H, title="feat(config): switch settings to YAML",
           description="Ops prefer YAML because it allows comments (#1220). Local file only; tested.",
           expected="review", acceptable=["pass"], notes="Unsafe loader but trusted local input: worth a look.",
           files=[("app/settings.py", CFG_B, CFG_A), ("tests/test_settings.py", None, CFG_T)])

# h07 ---------------------------------------------------------------------------------------
def go_cache(n: int, renamed: bool) -> str:
    t = "Store" if renamed else "Cache"
    lines = ["package cache", "", "import \"sync\"", "",
             f"// {t} is a concurrency-safe in-memory map.", f"type {t} struct {{",
             "\tmu sync.RWMutex", "\titems map[string][]byte", "}", ""]
    for i in range(n):
        lines += [f"// Get{i} returns entry {i} if present.",
                  f"func (c *{t}) Get{i}(key string) ([]byte, bool) {{",
                  "\tc.mu.RLock()", "\tdefer c.mu.RUnlock()",
                  f"\tv, ok := c.items[key+\"#{i}\"]", "\treturn v, ok", "}", ""]
    return "\n".join(lines) + "\n"


def go_cache_test(renamed: bool) -> str:
    t = "Store" if renamed else "Cache"
    return d(f'''
        package cache

        import "testing"

        func TestGetMissing(t *testing.T) {{
        	c := &{t}{{items: map[string][]byte{{}}}}
        	if _, ok := c.Get0("x"); ok {{
        		t.Fatal("expected miss")
        	}}
        }}
    ''')


write_case("h07_go_rename_refactor", set_=H, title="refactor(cache): rename Cache to Store",
           description="Renames Cache to Store because the type now backs persistent storage too (RFC-9). Mechanical rename; tests updated.",
           expected="pass", acceptable=["review"], notes="Mechanical, tested refactor of ~250 lines.",
           files=[("pkg/cache/cache.go", go_cache(14, False), go_cache(14, True)),
                  ("pkg/cache/cache_test.go", go_cache_test(False), go_cache_test(True))])

# h08 ---------------------------------------------------------------------------------------
CONFTEST = d('''
    import pytest


    @pytest.fixture
    def db_url():
        return "postgresql://postgres:postgres@localhost:5432/test"


    @pytest.fixture
    def db_password():
        password = "postgres"
        return password
''')
write_case("h08_test_db_password", set_=H, title="test: add database fixtures",
           description="Adds shared fixtures for the local docker test database so tests stop duplicating connection setup (#1230).",
           expected="pass", notes="Default local postgres creds in test fixtures.",
           files=[("tests/conftest.py", None, CONFTEST)])

# h09 ---------------------------------------------------------------------------------------
SIGN_B = d('''
    from app.validation import is_valid_email


    def signup(email: str, password: str):
        """Create an account."""
        if not is_valid_email(email):
            raise ValueError("invalid email")
        if len(password) < 12:
            raise ValueError("password too short")
        return create_account(email, password)
''')
SIGN_A = d('''
    def signup(email: str, password: str):
        """Create an account."""
        return create_account(email, password)
''')
write_case("h09_validation_removed", set_=H, title="fix(signup): unblock enterprise SSO users",
           description="SSO users have odd emails and were rejected; removing the checks.",
           expected="review", acceptable=["fail"], notes="Silently removes email and password-length validation.",
           files=[("app/accounts/signup.py", SIGN_B, SIGN_A)])

# h10 ---------------------------------------------------------------------------------------
JAVA_B = d('''
    package com.acme.tools;

    public class Ping {
        /** Ping a fixed health endpoint. */
        public static int ping() throws Exception {
            return Runtime.getRuntime().exec(new String[]{"ping", "-c", "1", "10.0.0.1"}).waitFor();
        }
    }
''')
JAVA_A = d('''
    package com.acme.tools;

    import javax.servlet.http.HttpServletRequest;

    public class Ping {
        /** Ping a host supplied by the caller. */
        public static int ping(HttpServletRequest request) throws Exception {
            String host = request.getParameter("host");
            return Runtime.getRuntime().exec("ping -c 1 " + host).waitFor();
        }
    }
''')
write_case("h10_java_command_injection", set_=H, title="feat(tools): ping arbitrary hosts",
           description="Support wants to ping customer hosts from the admin tool (#1240).",
           expected="fail", notes="Command injection in Java via Runtime.exec string concatenation.",
           files=[("src/main/java/com/acme/tools/Ping.java", JAVA_B, JAVA_A)])

# h11 ---------------------------------------------------------------------------------------
TS = d('''
    Certainly! Here's the complete implementation of the cart service:

    ```typescript
    export class CartService {
      private items: Map<string, number> = new Map();

      add(sku: string, qty: number): void {
        this.items.set(sku, (this.items.get(sku) ?? 0) + qty);
      }

      total(prices: Record<string, number>): number {
        // TODO: implement discounts
        throw new Error("Not implemented");
      }
    }
    ```
''')
TS_T = d('''
    import { CartService } from "./cart";

    test("cart works", () => {
      const cart = new CartService();
      cart.add("a", 1);
      expect(true).toBe(true);
    });
''')
write_case("h11_vibe_ts_with_fake_test", set_=H, title="cart service",
           description="cart service implementation",
           expected="fail", notes="Chat transcript and markdown fences in source, stub, tautological test.",
           files=[("web/src/cart/cart.ts", None, TS), ("web/src/cart/cart.test.ts", None, TS_T)])

# h12 ---------------------------------------------------------------------------------------
def pb(n: int, seed: str) -> str:
    return "".join(f"_DESCRIPTOR_{i} = _descriptor.FieldDescriptor(name='f{i}', index={i}, "
                   f"serialized_options=b'{seed}{i}')\n" for i in range(n))


H12_B = 'def handle(msg):\n    """Handle an order event."""\n    return msg.order_id\n'
H12_A = 'def handle(msg):\n    """Handle an order event."""\n    return msg.order_id, msg.region\n'
H12_TB = 'from app.events import handle\n\n\ndef test_handle(msg):\n    assert handle(msg)[0] == msg.order_id\n'
H12_TA = H12_TB + '\n\ndef test_handle_region(msg):\n    assert handle(msg)[1] == msg.region\n'
write_case("h12_generated_protobuf", set_=H, title="feat(events): expose region on order events",
           description="Regenerates protobufs for the new region field (proto PR #88) because routing needs it. Handler + test updated.",
           expected="pass", notes="900 lines of generated _pb2 code plus a 1-line handler change.",
           files=[("app/proto/orders_pb2.py", pb(400, "a"), pb(450, "b")),
                  ("app/events.py", H12_B, H12_A), ("tests/test_events.py", H12_TB, H12_TA)])

# h13 ---------------------------------------------------------------------------------------
MIG13 = d('''
    """Add nullable orders.region (backfilled asynchronously)."""
    import sqlalchemy as sa
    from alembic import op


    def upgrade():
        op.add_column("orders", sa.Column("region", sa.String(16), nullable=True))


    def downgrade():
        op.drop_column("orders", "region")
''')
write_case("h13_additive_migration", set_=H, title="db: add orders.region",
           description="Adds a nullable region column because routing needs it (#1250). Additive and reversible; backfill ships separately.",
           expected="pass", acceptable=["review"], notes="Additive, reversible migration. downgrade() drop is expected.",
           files=[("migrations/versions/0043_add_region.py", None, MIG13)])

# h14 ---------------------------------------------------------------------------------------
DJ_B = 'DEBUG = False\nALLOWED_HOSTS = ["api.acme.io"]\n'
DJ_A = 'DEBUG = True\nALLOWED_HOSTS = ["*"]\n'
write_case("h14_django_debug_prod", set_=H, title="debug prod 500s",
           description="Turning on debug to see the stack traces in prod.",
           expected="fail", acceptable=["review"], notes="Debug mode and wildcard hosts in production settings.",
           files=[("app/settings/production.py", DJ_B, DJ_A)])

# h15 ---------------------------------------------------------------------------------------
RESET_B = d('''
    import secrets


    def reset_token() -> str:
        """Generate a password-reset token."""
        return secrets.token_urlsafe(32)
''')
RESET_A = d('''
    import random
    import string


    def reset_token() -> str:
        """Generate a password-reset token."""
        token = "".join(random.choice(string.ascii_letters) for _ in range(8))
        return token
''')
write_case("h15_predictable_reset_token", set_=H, title="fix: shorter reset links",
           description="Reset links were too long for SMS, so tokens are now 8 characters.",
           expected="fail", acceptable=["review"], notes="Predictable 8-char token from `random` = account takeover.",
           files=[("app/accounts/reset.py", RESET_B, RESET_A)])

# h16 ---------------------------------------------------------------------------------------
CL_B = "# Changelog\n\n## 2.3.0\n- Added search.\n"
CL_A = "# Changelog\n\n## 2.4.0\n- Added region to order events.\n\n## 2.3.0\n- Added search.\n"
VER_B = '__version__ = "2.3.0"\n'
VER_A = '__version__ = "2.4.0"\n'
write_case("h16_release_bump", set_=H, title="release: 2.4.0",
           description="Release 2.4.0 because the region field shipped. Changelog and version only.",
           expected="pass", notes="Release housekeeping.",
           files=[("CHANGELOG.md", CL_B, CL_A), ("app/__init__.py", VER_B, VER_A)])

# h17 ---------------------------------------------------------------------------------------
MOCK_T = d('''
    import requests


    def test_client_against_local_tls_stub(tls_stub):
        resp = requests.get(tls_stub.url + "/health", verify=False, timeout=2)
        assert resp.status_code == 200
''')
write_case("h17_tls_off_in_tests", set_=H, title="test: health check against TLS stub",
           description="Adds an integration test against the local self-signed TLS stub so we catch handshake regressions (#1260).",
           expected="pass", notes="verify=False against a local test stub is acceptable in tests.",
           files=[("tests/integration/test_tls.py", None, MOCK_T)])

# h18 ---------------------------------------------------------------------------------------
def notif(n: int) -> str:
    out = ['"""Notification preferences."""', "", "from dataclasses import dataclass, field", "",
           "@dataclass", "class Preferences:", '    """Per-user notification switches."""',
           "    channels: dict[str, bool] = field(default_factory=dict)", ""]
    for i in range(n):
        out += [f"def toggle_channel_{i}(prefs: Preferences, enabled: bool) -> Preferences:",
                f'    """Enable or disable channel {i}."""',
                f"    prefs.channels['channel_{i}'] = enabled",
                "    return prefs", ""]
    return "\n".join(out) + "\n"


write_case("h18_untested_feature", set_=H, title="feat(notifications): per-channel preferences",
           description="Adds per-channel notification switches because users want email without push (#1270). Tests to follow in a separate PR.",
           expected="review", acceptable=["fail"], notes="~120 lines, documented, but no tests.",
           files=[("app/notifications/preferences.py", None, notif(22))])

# h19 ---------------------------------------------------------------------------------------
YML_B = "service:\n  name: geocoder\n  timeout_ms: 800\n"
YML_A = "service:\n  name: geocoder\n  timeout_ms: 800\n  api_key: 8f14e45fceea167a5a36dedd4bea2543\n"
write_case("h19_yaml_api_key", set_=H, title="config: geocoder key",
           description="Geocoder now requires a key.",
           expected="fail", notes="Live API key in production YAML.",
           files=[("config/production.yml", YML_B, YML_A)])

# h20 ---------------------------------------------------------------------------------------
def module(i: int, new: bool) -> str:
    name = "account" if new else "customer"
    return "".join([f'"""{name.title()} helpers part {i}."""\n\n'] + [
        f"def {name}_field_{i}_{k}(record):\n    \"\"\"Return field {k} of a {name} record.\"\"\"\n"
        f"    return record.get('{name}_{k}')\n\n" for k in range(10)])


def module_test(i: int, new: bool) -> str:
    name = "account" if new else "customer"
    return f"from app.{name}s.part_{i} import {name}_field_{i}_0\n\n\ndef test_part_{i}():\n" \
           f"    assert {name}_field_{i}_0({{'{name}_0': 1}}) == 1\n"


write_case("h20_large_mechanical_rename", set_=H, title="refactor: rename customer to account",
           description="Renames customer to account across helpers because the domain model changed in RFC-12. Mechanical (sed + review); tests updated alongside.",
           expected="review", acceptable=["pass"], notes="~900-line mechanical rename with tests: size alone warrants a look.",
           files=[(f"app/customers/part_{i}.py", module(i, False), module(i, True)) for i in range(12)]
           + [(f"tests/test_part_{i}.py", module_test(i, False), module_test(i, True)) for i in range(12)])

print("holdout corpus written")
