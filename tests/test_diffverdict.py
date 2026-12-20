"""Unit + integration tests for DiffVerdict (stdlib unittest, no dependencies).

Run:  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from diffverdict import context as ctx  # noqa: E402
from diffverdict.benchmark import default_cases_dir, evaluate, load_cases  # noqa: E402
from diffverdict.cli import main  # noqa: E402
from diffverdict.config import DEFAULTS, _merge  # noqa: E402
from diffverdict.diff_parser import parse_diff  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.models import Decision, PullRequest  # noqa: E402
from diffverdict.pillars.risk import RiskPillar  # noqa: E402
from diffverdict.pillars.security import SecurityPillar  # noqa: E402
from diffverdict.pillars.testing import TestingPillar  # noqa: E402
from diffverdict.reporters import RENDERERS  # noqa: E402


def new_file(path: str, body: str) -> str:
    lines = body.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines))


def deleted_file(path: str, body: str) -> str:
    lines = body.splitlines()
    return (f"diff --git a/{path} b/{path}\ndeleted file mode 100644\n--- a/{path}\n+++ /dev/null\n"
            f"@@ -1,{len(lines)} +0,0 @@\n" + "".join(f"-{l}\n" for l in lines))


def rules(findings) -> set[str]:
    return {f.rule for f in findings}


def sec(diff: str):
    return SecurityPillar().analyze(PullRequest(files=parse_diff(diff))).findings


class ParserTests(unittest.TestCase):
    def test_modified_file_line_numbers(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -10,3 +10,4 @@\n"
                " ctx\n-old\n+new1\n+new2\n ctx2\n")
        [f] = parse_diff(diff)
        self.assertEqual(f.status, "modified")
        self.assertEqual([(l.number, l.text) for l in f.added], [(11, "new1"), (12, "new2")])
        self.assertEqual([(l.number, l.text) for l in f.removed], [(11, "old")])

    def test_new_deleted_and_renamed(self):
        diff = new_file("n.py", "x = 1") + deleted_file("d.py", "y = 2") + \
            "diff --git a/o.py b/r.py\nsimilarity index 100%\nrename from o.py\nrename to r.py\n"
        files = {f.path: f for f in parse_diff(diff)}
        self.assertEqual(files["n.py"].status, "added")
        self.assertEqual(files["d.py"].status, "deleted")
        self.assertEqual(files["r.py"].status, "renamed")
        self.assertEqual(files["r.py"].old_path, "o.py")

    def test_content_that_looks_like_headers(self):
        # a removed SQL comment "-- x" and an added "++ y" line must stay inside the hunk
        diff = ("diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n"
                "--- old comment\n+++ new comment\n keep\n")
        [f] = parse_diff(diff)
        self.assertEqual(f.removed[0].text, "-- old comment")
        self.assertEqual(f.added[0].text, "++ new comment")

    def test_plain_diff_u_without_git_header(self):
        diff = "--- a/x.txt\t2024-01-01\n+++ b/x.txt\t2024-01-02\n@@ -1 +1 @@\n-a\n+b\n"
        [f] = parse_diff(diff)
        self.assertEqual((f.path, f.additions, f.deletions), ("x.txt", 1, 1))


class ContextTests(unittest.TestCase):
    def test_classification(self):
        self.assertTrue(ctx.is_test("tests/test_x.py"))
        self.assertTrue(ctx.is_test("web/src/a.test.tsx"))
        self.assertTrue(ctx.is_test("pkg/a_test.go"))
        self.assertFalse(ctx.is_test("app/testing_utils.py"))
        self.assertTrue(ctx.is_generated("package-lock.json"))
        self.assertTrue(ctx.is_generated("app/proto/x_pb2.py"))
        self.assertEqual(ctx.sensitive_area("app/auth/session.py"), "authentication / authorization")
        self.assertEqual(ctx.sensitive_area("app/payments/client.py"), "payments / money movement")
        self.assertIsNone(ctx.sensitive_area("app/author_bio.py"))

    def test_code_only_masks_docstrings_and_comments(self):
        src = ['def f():', '    """Never call eval() here.', '    really."""', '    x = 1  # eval(x)',
               '    return "#not-a-comment"']
        out = ctx.code_only(src, "python")
        self.assertNotIn("eval", " ".join(out))
        self.assertIn('"#not-a-comment"', out[4])


class SecurityTests(unittest.TestCase):
    def test_live_aws_key_is_blocking(self):
        f = sec(new_file("app/settings.py", 'KEY = "AKIAJ7Q3XK2LMNOP4RST"'))
        self.assertTrue(any(x.rule == "SEC-SECRET-AWS" and x.blocking for x in f))

    def test_documented_example_key_in_tests_is_ignored(self):
        self.assertEqual(sec(new_file("tests/test_redact.py", 'k = "AKIAIOSFODNN7EXAMPLE"')), [])

    def test_secret_reference_names_are_not_secrets(self):
        self.assertEqual(sec(new_file("app/cfg.py", 'secret_name = "prod-db-credentials-v2"')), [])

    def test_sql_injection_across_languages(self):
        cases = {
            "app/a.py": 'cur.execute(f"SELECT * FROM t WHERE name = \'{name}\'")',
            "src/a.js": 'db.query(`SELECT * FROM t WHERE id = ${req.params.id}`)',
            "app/a.rb": 'User.where("name = \'#{params[:q]}\'")',
            "web/a.php": '$c->query("SELECT * FROM t WHERE id = " . $_GET["id"]);',
            "pkg/a.go": 'db.QueryRow("SELECT id FROM t WHERE id = \'" + id + "\'")',
        }
        for path, line in cases.items():
            with self.subTest(path=path):
                self.assertIn("SEC-SQLI", rules(sec(new_file(path, line))))

    def test_parameterised_sql_and_sqlish_messages_are_clean(self):
        ok = ['cur.execute("SELECT * FROM t WHERE id = %s", (i,))',
              'raise LookupError("no row where key = " + str(key))']
        for line in ok:
            with self.subTest(line=line):
                self.assertNotIn("SEC-SQLI", rules(sec(new_file("app/x.py", line))))

    def test_taint_escalates_sinks(self):
        f = sec(new_file("app/api.py", "import pickle\nfrom flask import request\n"
                                       "obj = pickle.loads(request.get_data())"))
        [d] = [x for x in f if x.rule == "SEC-DESER"]
        self.assertTrue(d.blocking)
        self.assertEqual(d.severity.value, "critical")

    def test_dangerous_calls_relaxed_in_tests_and_docs(self):
        self.assertTrue(all(not x.blocking for x in sec(new_file("tests/t.py", "requests.get(u, verify=False)"))))
        self.assertEqual(sec(new_file("docs/install.md", "curl -fsSL https://x.dev/i.sh | bash")), [])

    def test_eval_in_docstring_is_not_flagged(self):
        self.assertEqual(sec(new_file("app/f.py", 'def f():\n    """We avoid eval() here."""\n    return 1')), [])

    def test_admin_port_open_to_world(self):
        tf = 'ingress {\n  from_port = 22\n  to_port = 22\n  cidr_blocks = ["0.0.0.0/0"]\n}'
        [x] = [x for x in sec(new_file("infra/sg.tf", tf)) if x.rule == "SEC-OPEN-INGRESS"]
        self.assertTrue(x.blocking)

    def test_ci_pwn_request(self):
        wf = ("on:\n  pull_request_target:\njobs:\n  t:\n    steps:\n      - uses: actions/checkout@v4\n"
              "        with:\n          ref: ${{ github.event.pull_request.head.sha }}")
        self.assertIn("SEC-CI-PWN-REQUEST", rules(sec(new_file(".github/workflows/ci.yml", wf))))

    def test_secret_in_log_needs_a_variable(self):
        self.assertIn("SEC-SECRET-IN-LOG", rules(sec(new_file("app/l.py", 'log.info("pw=%s", password)'))))
        self.assertNotIn("SEC-SECRET-IN-LOG",
                         rules(sec(new_file("app/l.py", 'log.info("token refreshed for %s", uid)'))))

    def test_evidence_is_redacted(self):
        f = sec(new_file("app/s.py", 'API_TOKEN = "q8LmNoPqRsTuVwXyZ1234567abcdEFGH"'))
        self.assertTrue(f)
        self.assertNotIn("q8LmNoPqRsTuVwXyZ1234567abcdEFGH", f[0].evidence or "")


class TestingAndRiskTests(unittest.TestCase):
    def test_missing_tests_scale_with_size(self):
        small = "\n".join(f"x{i} = {i}" for i in range(15))
        big = "\n".join(f"x{i} = {i}" for i in range(400))
        sev = lambda body: [x.severity.value for x in TestingPillar().analyze(  # noqa: E731
            PullRequest(files=parse_diff(new_file("app/m.py", body)))).findings if x.rule == "TEST-MISSING"]
        self.assertEqual(sev(small), ["medium"])
        # v6.1: 300+ untested lines block only in sensitive code by default; otherwise it is a review
        self.assertEqual(sev(big), ["high"])
        sev_at = lambda path, cfg=None: [x.severity.value for x in TestingPillar(cfg or {}).analyze(  # noqa: E731
            PullRequest(files=parse_diff(new_file(path, big)))).findings if x.rule == "TEST-MISSING"]
        self.assertEqual(sev_at("app/auth/login.py"), ["critical"])
        self.assertEqual(sev_at("app/m.py", {"block_untested": "always"}), ["critical"])
        self.assertEqual(sev_at("app/auth/login.py", {"block_untested": "never"}), ["high"])

    def test_feature_removal_is_not_erosion(self):
        diff = deleted_file("app/legacy.py", "def f():\n    return 1\n") + \
            deleted_file("tests/test_legacy.py", "def test_f():\n    assert f() == 1\n")
        r = TestingPillar().analyze(PullRequest(files=parse_diff(diff)))
        self.assertNotIn("TEST-COVERAGE-EROSION", rules(r.findings))
        self.assertNotIn("TEST-DELETED-FILE", rules(r.findings))

    def test_lockfiles_do_not_count_towards_size(self):
        lock = "\n".join(f'"pkg{i}": "1.{i}"' for i in range(3000))
        r = RiskPillar().analyze(PullRequest(files=parse_diff(new_file("package-lock.json", lock)),
                                             description="Regenerated lockfile because of a CVE fix."))
        self.assertNotIn("RISK-SIZE", rules(r.findings))

    def test_drop_in_downgrade_is_not_destructive(self):
        mig = "def upgrade():\n    op.add_column('t', c)\n\n\ndef downgrade():\n    op.drop_column('t', 'c')"
        r = RiskPillar().analyze(PullRequest(files=parse_diff(new_file("migrations/versions/1_x.py", mig))))
        self.assertNotIn("RISK-DESTRUCTIVE-MIGRATION", rules(r.findings))


class EngineTests(unittest.TestCase):
    CLEAN = new_file("app/util.py", 'def add(a, b):\n    """Add."""\n    return a + b') + \
        new_file("tests/test_util.py", "from app.util import add\n\n\ndef test_add():\n    assert add(1, 2) == 3")

    def test_clean_change_passes(self):
        r = ReviewEngine().review_diff(self.CLEAN, title="feat: add helper",
                                       description="Adds add() because we need it (#1). Tested.")
        self.assertEqual(r.decision, Decision.PASS, r.reasons)

    def test_blocking_finding_fails_despite_high_score(self):
        r = ReviewEngine().review_diff(self.CLEAN + new_file("app/k.py", 'K = "AKIAJ7Q3XK2LMNOP4RST"'),
                                       title="feat: x", description="Because reasons, closes #2.")
        self.assertEqual(r.decision, Decision.FAIL)
        self.assertGreater(r.score, 60)  # the averaged score alone would not have failed it

    def test_high_finding_requires_review(self):
        r = ReviewEngine().review_diff(self.CLEAN + new_file("Dockerfile", "FROM node:20.1\nUSER root"),
                                       title="build: x", description="Needed because of #3 for imagemagick.")
        self.assertEqual(r.decision, Decision.REVIEW)

    def test_rule_override_and_ignore(self):
        cfg = _merge(DEFAULTS, {"rules": {"SEC-DOCKER-ROOT": "off"}, "ignore": {"paths": ["vendor/*"]}})
        diff = self.CLEAN + new_file("Dockerfile", "FROM node:20.1\nUSER root") + \
            new_file("vendor/lib.py", 'K = "AKIAJ7Q3XK2LMNOP4RST"')
        r = ReviewEngine(cfg).review_diff(diff, title="build: x", description="Needed because of #3.")
        self.assertEqual(r.decision, Decision.PASS, r.reasons)

    def test_wip_title_fails(self):
        r = ReviewEngine().review_diff(self.CLEAN, title="WIP: helper", description="Because #4.")
        self.assertEqual(r.decision, Decision.FAIL)

    def test_all_renderers(self):
        r = ReviewEngine().review_diff(self.CLEAN + new_file("app/k.py", 'K = "AKIAJ7Q3XK2LMNOP4RST"'))
        for name, fn in RENDERERS.items():
            with self.subTest(fmt=name):
                out = fn(r)
                self.assertTrue(out)
                if name in {"json", "sarif"}:
                    json.loads(out)
        self.assertIn("SEC-SECRET-AWS", RENDERERS["sarif"](r))


class CliAndServerTests(unittest.TestCase):
    def _run(self, diff: str, *extra: str) -> int:
        with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as fh:
            fh.write(diff)
        try:
            with redirect_stdout(io.StringIO()):
                return main(["review", "--diff", fh.name, "--format", "json", *extra])
        finally:
            os.unlink(fh.name)

    def test_exit_codes(self):
        self.assertEqual(self._run(EngineTests.CLEAN, "--title", "feat: x", "--description",
                                   "Adds x because of #1. Tested."), 0)
        self.assertEqual(self._run(new_file("app/k.py", 'K = "AKIAJ7Q3XK2LMNOP4RST"')), 1)
        self.assertEqual(self._run(new_file("app/k.py", 'K = "AKIAJ7Q3XK2LMNOP4RST"'), "--no-fail"), 0)

    def test_http_api(self):
        from diffverdict.server import FastHTTPServer, make_handler
        srv = FastHTTPServer(("127.0.0.1", 0), make_handler(DEFAULTS))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            with urllib.request.urlopen(base + "/healthz") as r:
                self.assertEqual(json.load(r)["status"], "ok")
            req = urllib.request.Request(base + "/api/review", method="POST",
                                         data=json.dumps({"diff": EngineTests.CLEAN}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req) as r:
                body = json.load(r)
            self.assertIn(body["decision"], {"pass", "review", "fail"})
            self.assertIn("markdown", body)
            with urllib.request.urlopen(base + "/") as r:
                self.assertIn(b"DiffVerdict", r.read())
        finally:
            srv.shutdown()
            srv.server_close()


@unittest.skipUnless(default_cases_dir(), "benchmark corpus not present")
class BenchmarkRegressionTests(unittest.TestCase):
    """Guards the measured quality: a change that lets a dangerous PR through fails CI."""

    def test_no_false_passes_and_high_accuracy(self):
        res = evaluate(load_cases(default_cases_dir()), ReviewEngine())
        m = res["overall"]
        bad = [c["id"] for c in res["cases"] if not c["ok"]]
        self.assertEqual(m["false_pass"], 0, bad)
        self.assertEqual(m["false_block"], 0, bad)
        self.assertGreaterEqual(m["tolerant_accuracy"], 0.95, bad)


if __name__ == "__main__":
    unittest.main()
