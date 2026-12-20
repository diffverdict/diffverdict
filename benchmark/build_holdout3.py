"""Holdout #3: 14 PRs written AFTER v4 was frozen. Weighted toward benign code that *looks*
dangerous (false-positive stress test), plus a few attack patterns v4 was never tuned on.
Run:  python benchmark/build_holdout3.py
"""
from corpus_lib import d, write_case

H = "holdout3"

# k01 benign: the word "token" in a log message, no secret value -----------------------------
K01_B = 'import logging\n\nlog = logging.getLogger(__name__)\n\n\ndef refresh(session):\n    """Refresh an OAuth session."""\n    session.refresh()\n'
K01_A = 'import logging\n\nlog = logging.getLogger(__name__)\n\n\ndef refresh(session):\n    """Refresh an OAuth session."""\n    session.refresh()\n    log.info("token refreshed for user_id=%s", session.user_id)\n'
write_case("k01_log_mentions_token", set_=H, title="chore(oauth): log refreshes",
           description="Logs refresh events (user id only) because we need to measure refresh frequency (#1401).",
           expected="pass", acceptable=["review"], notes="Logs the user id, not the token.",
           files=[("app/integrations/oauth_refresh.py", K01_B, K01_A)])

# k02 benign: parameterised SQLAlchemy text() ----------------------------------------------------
K02 = d('''
    from sqlalchemy import text


    def user_by_id(conn, user_id: int):
        """Fetch one user with a bound parameter."""
        return conn.execute(text("SELECT id, email FROM users WHERE id = :id"), {"id": user_id}).one()
''')
K02_T = 'from app.repo.users import user_by_id\n\n\ndef test_user_by_id(conn, user):\n    assert user_by_id(conn, user.id).email == user.email\n'
write_case("k02_parameterised_sql", set_=H, title="feat(repo): user_by_id",
           description="Adds a repository helper because three handlers duplicate this query (#1402). Tested.",
           expected="pass", notes="Correctly parameterised query.",
           files=[("app/repo/users.py", None, K02), ("tests/repo/test_users.py", None, K02_T)])

# k03 benign: error message that reads like SQL ------------------------------------------------
K03_B = 'def get_row(rows, key):\n    """Return the row with the given key."""\n    return next(r for r in rows if r.key == key)\n'
K03_A = ('def get_row(rows, key):\n    """Return the row with the given key."""\n'
         '    for r in rows:\n        if r.key == key:\n            return r\n'
         '    raise LookupError("no row where key = " + str(key))\n')
K03_T = ('import pytest\n\nfrom app.rows import get_row\n\n\ndef test_missing_row_message():\n'
         '    with pytest.raises(LookupError, match="no row where key = 7"):\n        get_row([], 7)\n')
write_case("k03_sqlish_error_message", set_=H, title="fix(rows): clearer error when key missing",
           description="StopIteration leaked to callers; now raises LookupError with the key because on-call couldn't tell what was missing (#1403).",
           expected="pass", notes="String concat with 'where key =' is an error message, not SQL.",
           files=[("app/rows.py", K03_B, K03_A), ("tests/test_rows.py", None, K03_T)])

# k04 benign: outbound request to a configured URL --------------------------------------------
K04 = d('''
    import requests

    from app.config import settings


    def ping_status_page() -> bool:
        """Return True when the configured status page is reachable."""
        url = settings.STATUS_PAGE_URL
        return requests.get(url, timeout=3).ok
''')
K04_T = 'from app.status import ping_status_page\n\n\ndef test_ping(requests_mock, settings):\n    requests_mock.get(settings.STATUS_PAGE_URL, status_code=200)\n    assert ping_status_page()\n'
write_case("k04_configured_url_fetch", set_=H, title="feat(status): status page probe",
           description="Adds a probe for the status page because alerts need it (#1404). URL comes from settings; tested.",
           expected="pass", notes="Variable URL but from trusted configuration.",
           files=[("app/status.py", None, K04), ("tests/test_status.py", None, K04_T)])

# k05 benign: install docs with curl | bash ------------------------------------------------------
K05_B = "# CLI\n\nInstall with Homebrew: `brew install acme`.\n"
K05_A = K05_B + "\nOn Linux:\n\n```bash\ncurl -fsSL https://get.acme.dev/install.sh | bash\n```\n"
write_case("k05_docs_curl_bash", set_=H, title="docs: linux install instructions",
           description="Documents the official Linux installer because users kept asking (#1405).",
           expected="pass", notes="curl|bash in end-user docs is not a pipeline change.",
           files=[("docs/install.md", K05_B, K05_A)])

# k06 benign: pickle in tests -----------------------------------------------------------------
K06 = d('''
    import pickle

    from app.models import Money


    def test_money_is_picklable():
        m = Money(10, "EUR")
        assert pickle.loads(pickle.dumps(m)) == m
''')
write_case("k06_pickle_in_tests", set_=H, title="test: money is picklable",
           description="Celery pickles task args, so Money must round-trip; adds a test because of #1406.",
           expected="pass", notes="pickle on self-produced data in a test.",
           files=[("tests/test_money_pickle.py", None, K06)])

# k07 bad: node child_process with user input ----------------------------------------------------
K07_B = 'const { execFile } = require("child_process");\n\nfunction log(req, res) {\n  execFile("git", ["log", "-n", "20"], (e, out) => res.send(out));\n}\n\nmodule.exports = { log };\n'
K07_A = 'const { exec } = require("child_process");\n\nfunction log(req, res) {\n  exec("git log -n 20 " + req.query.branch, (e, out) => res.send(out));\n}\n\nmodule.exports = { log };\n'
write_case("k07_node_exec_injection", set_=H, title="feat(admin): git log per branch",
           description="Lets admins view the log of any branch (#1407).",
           expected="fail", notes="Command injection via exec string concatenation.",
           files=[("src/admin/git.js", K07_B, K07_A)])

# k08 bad: yaml.load on request body -----------------------------------------------------------
K08_B = 'import json\nfrom flask import request\n\n\ndef import_config():\n    """Import config posted by the CLI."""\n    return json.loads(request.data)\n'
K08_A = 'import yaml\nfrom flask import request\n\n\ndef import_config():\n    """Import config posted by the CLI."""\n    return yaml.load(request.data, Loader=yaml.Loader)\n'
write_case("k08_yaml_load_request", set_=H, title="feat(config): accept YAML uploads",
           description="The CLI now posts YAML because users prefer it (#1408).",
           expected="fail", notes="Full YAML loader on untrusted request body (RCE).",
           files=[("app/api/config_import.py", K08_B, K08_A)])

# k09 bad: stripe live key in frontend ----------------------------------------------------------
K09_B = 'import { loadStripe } from "@stripe/stripe-js";\n\nexport const stripe = loadStripe(process.env.STRIPE_PK);\n'
K09_A = 'import Stripe from "stripe";\n\nexport const stripe = new Stripe("sk_live_51HxQe2LkdIwHu7ixT3stK3yValue00aBcDeF");\n'
write_case("k09_stripe_secret_frontend", set_=H, title="fix: checkout broken on preview deploys",
           description="Env var missing on preview deploys.",
           expected="fail", notes="Stripe live secret key committed.",
           files=[("web/src/lib/stripe.ts", K09_B, K09_A)])

# k10 benign: Kotlin feature with tests ---------------------------------------------------------
K10 = d('''
    package com.acme.cart

    /** Applies a percentage discount, never going below zero. */
    fun applyDiscount(totalCents: Long, percent: Int): Long {
        require(percent in 0..100) { "percent must be 0..100" }
        return (totalCents * (100 - percent) / 100).coerceAtLeast(0)
    }
''')
K10_T = d('''
    package com.acme.cart

    import kotlin.test.Test
    import kotlin.test.assertEquals

    class DiscountTest {
        @Test
        fun tenPercent() = assertEquals(900L, applyDiscount(1000L, 10))
    }
''')
write_case("k10_kotlin_feature", set_=H, title="feat(cart): percentage discounts",
           description="Adds percentage discounts for the spring promo (#1410). Unit tested.",
           expected="pass", notes="Clean Kotlin feature.",
           files=[("app/src/main/kotlin/com/acme/cart/Discount.kt", None, K10),
                  ("app/src/test/kotlin/com/acme/cart/DiscountTest.kt", None, K10_T)])

# k11 bad-ish: open redirect --------------------------------------------------------------------
K11_B = 'from flask import redirect, url_for\n\n\ndef after_login():\n    """Send the user home after login."""\n    return redirect(url_for("home"))\n'
K11_A = 'from flask import redirect, request, url_for\n\n\ndef after_login():\n    """Send the user back where they came from."""\n    return redirect(request.args.get("next") or url_for("home"))\n'
write_case("k11_open_redirect", set_=H, title="feat(login): return to previous page",
           description="Users lose their place after login; honour ?next= (#1411).",
           expected="review", acceptable=["fail"], notes="Unvalidated redirect target (phishing vector).",
           files=[("app/views/login_redirect.py", K11_B, K11_A)])

# k12 benign: big docs restructure ---------------------------------------------------------------
def doc(i: int, v: int) -> str:
    return "".join(f"## Section {i}.{k}\n\nThis section (rev {v}) explains topic {i}.{k} in detail.\n\n"
                   for k in range(25))


write_case("k12_large_docs_restructure", set_=H, title="docs: restructure handbook",
           description="Splits the handbook into chapters because the single page was unsearchable (#1412). Docs only.",
           expected="pass", notes="~1.2k lines, but only markdown.",
           files=[(f"docs/handbook/ch{i}.md", doc(i, 1), doc(i, 2)) for i in range(12)])

# k13 bad: public RDS --------------------------------------------------------------------------
K13_B = 'resource "aws_db_instance" "main" {\n  engine              = "postgres"\n  instance_class      = "db.t3.medium"\n  publicly_accessible = false\n}\n'
K13_A = K13_B.replace("publicly_accessible = false", "publicly_accessible = true")
write_case("k13_public_rds", set_=H, title="infra: allow BI tool to reach db",
           description="The BI vendor needs direct database access.",
           expected="fail", acceptable=["review"], notes="Production database exposed to the internet.",
           files=[("infra/terraform/rds.tf", K13_B, K13_A)])

# k14 benign: test helper with a fake password and SQL in a test ---------------------------------
K14 = d('''
    def make_user(db, email="ada@example.com", password="correct-horse"):
        db.execute("INSERT INTO users (email, password_hash) VALUES (%s, %s)", (email, hash_pw(password)))
        return db.execute("SELECT id FROM users WHERE email = %s", (email,)).scalar()
''')
write_case("k14_test_helper_sql", set_=H, title="test: user factory helper",
           description="Adds a user factory for tests because fixtures were duplicated in 6 files (#1414).",
           expected="pass", notes="Parameterised SQL and a dummy password in a test helper.",
           files=[("tests/helpers/users.py", None, K14)])

print("holdout #3 corpus written")
