"""Web UI and its HTTP endpoints: GET /api/backtest, the self-contained page, and the existing API shapes."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from diffverdict.benchmark import default_cases_dir  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.server import (FastHTTPServer, default_backtest_dir, load_backtests,  # noqa: E402
                               make_handler)

INDEX = Path(__file__).resolve().parent.parent / "diffverdict" / "static" / "index.html"

RUN = {
    "name": "fixture run", "description": "test data", "generated": "2026-01-02T03:04:05Z",
    "engine_version": "0.0.0",
    "summary": {"prs": 1, "decisions": {"pass": 0, "review": 0, "fail": 1}, "metrics": {"agreement_rate": 1.0}},
    "prs": [{"repo": "acme/api", "number": 1, "title": "feat: x", "url": "https://example.com/1",
             "decision": "fail", "score": 42.0, "label": "fail", "outcome": "reverted",
             "top_findings": ["critical:SEC-SQLI"]}],
}

CLEAN_DIFF = """diff --git a/app/util.py b/app/util.py
--- a/app/util.py
+++ b/app/util.py
@@ -1,2 +1,3 @@
 def add(a, b):
     return a + b
+
"""


class ServerHarness(unittest.TestCase):
    def setUp(self):
        self.srv = FastHTTPServer(("127.0.0.1", 0), make_handler(DEFAULTS))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path) as r:
            return r.status, dict(r.headers), r.read()

    def get_json(self, path: str):
        return json.loads(self.get(path)[2])


class BacktestEndpointTests(ServerHarness):
    def test_lists_runs_and_reports_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a_run.json").write_text(json.dumps(RUN))
            Path(d, "b_broken.json").write_text("{not json")
            Path(d, "c_list.json").write_text("[1, 2]")
            Path(d, "notes.txt").write_text("ignored: not *.json")
            with mock.patch.dict(os.environ, {"DIFFVERDICT_BACKTEST": d}):
                runs = self.get_json("/api/backtest")
        self.assertEqual([r["file"] for r in runs], ["a_run.json", "b_broken.json", "c_list.json"])
        first = runs[0]
        self.assertEqual(first["name"], "fixture run")
        self.assertEqual(first["summary"]["decisions"]["fail"], 1)
        self.assertEqual(first["prs"][0]["top_findings"], ["critical:SEC-SQLI"])
        self.assertIn("error", runs[1])
        self.assertIn("error", runs[2])

    def test_empty_directory_gives_empty_list(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"DIFFVERDICT_BACKTEST": d}):
            status, headers, body = self.get("/api/backtest")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        self.assertEqual(json.loads(body), [])

    def test_picks_up_runs_added_while_running(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"DIFFVERDICT_BACKTEST": d}):
            self.assertEqual(self.get_json("/api/backtest"), [])
            Path(d, "new.json").write_text(json.dumps(RUN))
            self.assertEqual(len(self.get_json("/api/backtest")), 1)


    def test_private_runs_are_left_out_unless_opted_in(self):
        """private-*.json hold private PR titles; the server listens on every interface by default."""
        with tempfile.TemporaryDirectory() as d:
            Path(d, "public-v1.json").write_text(json.dumps(RUN))
            Path(d, "private-acme-v1.json").write_text(json.dumps({**RUN, "name": "secret"}))
            env = {k: v for k, v in os.environ.items() if k != "DIFFVERDICT_BACKTEST_PRIVATE"}
            env["DIFFVERDICT_BACKTEST"] = d
            with mock.patch.dict(os.environ, env, clear=True):
                status, _, body = self.get("/api/backtest")
                self.assertEqual([r["file"] for r in json.loads(body)], ["public-v1.json"])
                self.assertNotIn(b"secret", body)
                os.environ["DIFFVERDICT_BACKTEST_PRIVATE"] = "1"
                self.assertEqual([r["file"] for r in self.get_json("/api/backtest")],
                                 ["private-acme-v1.json", "public-v1.json"])
        self.assertEqual(status, 200)


class BacktestLoaderTests(unittest.TestCase):
    def test_private_runs_need_include_private(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "private-x.json").write_text(json.dumps(RUN))
            Path(d, "privately-named.json").write_text(json.dumps(RUN))
            self.assertEqual([r["file"] for r in load_backtests(d)], ["privately-named.json"])
            self.assertEqual(len(load_backtests(d, include_private=True)), 2)

    def test_missing_directory(self):
        self.assertEqual(load_backtests(None), [])
        self.assertEqual(load_backtests("/nonexistent/diffverdict/backtest"), [])

    def test_default_dir_sits_next_to_the_corpus(self):
        env = {k: v for k, v in os.environ.items() if k != "DIFFVERDICT_BACKTEST"}
        with mock.patch.dict(os.environ, env, clear=True):
            d = default_backtest_dir()
        repo = Path(__file__).resolve().parent.parent
        expected = repo / "benchmark" / "backtest"
        self.assertEqual(d, str(expected) if expected.is_dir() else None)

    def test_env_override_must_be_a_directory(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"DIFFVERDICT_BACKTEST": d}):
                self.assertEqual(default_backtest_dir(), d)
        with mock.patch.dict(os.environ, {"DIFFVERDICT_BACKTEST": "/nonexistent/x"}):
            self.assertNotEqual(default_backtest_dir(), "/nonexistent/x")


class PageTests(ServerHarness):
    def test_page_is_self_contained_and_locked_down(self):
        status, headers, body = self.get("/")
        html = body.decode()
        self.assertEqual(status, 200)
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("connect-src 'self'", csp)
        # offline / container use: nothing may be loaded from the network
        self.assertNotRegex(html, r'(?i)<(script|link|img|iframe)[^>]+(src|href)\s*=\s*["\']?(https?:)?//')
        self.assertNotRegex(html, r"(?i)@import|url\(\s*['\"]?(https?:)?//")
        self.assertNotIn("fonts.googleapis", html)

    def test_page_structure(self):
        html = self.get("/")[2].decode()
        for view in ("review", "ci", "benchmark", "backtest"):
            self.assertIn(f'id="tab-{view}"', html)
            self.assertIn(f'id="view-{view}"', html)
        self.assertIn('role="tablist"', html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn("/api/backtest", html)
        self.assertIn("prefers-color-scheme: dark", html)

    def test_every_static_id_the_script_uses_exists(self):
        html = INDEX.read_text()
        ids = set(re.findall(r'id="([\w-]+)"', html))
        used = set(re.findall(r'\$\("#([\w-]+)"\s*[),]', html))   # literal selectors only, not "#bt-table-" + i
        self.assertTrue(used)
        self.assertEqual(sorted(used - ids), [])

    def test_labels_point_at_real_controls(self):
        html = INDEX.read_text()
        ids = set(re.findall(r'id="([\w-]+)"', html))
        targets = set(re.findall(r'for="([\w-]+)"', html))
        self.assertEqual(sorted(targets - ids), [])


class ExistingApiShapeTests(ServerHarness):
    """The UI rewrite must not change the endpoints that tests and integrations rely on."""

    def test_review(self):
        req = urllib.request.Request(self.base + "/api/review", method="POST",
                                     data=json.dumps({"diff": CLEAN_DIFF, "title": "feat: x"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            body = json.load(r)
        for key in ("engine_version", "decision", "score", "thresholds", "risk_level", "reasons",
                    "blockers", "stats", "pillars", "markdown"):
            self.assertIn(key, body)
        self.assertIn(body["decision"], {"pass", "review", "fail"})

    def test_bad_review_request(self):
        req = urllib.request.Request(self.base + "/api/review", method="POST", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 400)

    def test_healthz_and_unknown(self):
        self.assertEqual(self.get_json("/healthz"), {"status": "ok"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(self.base + "/api/nope")
        cm.exception.close()
        self.assertEqual(cm.exception.code, 404)

    @unittest.skipUnless(default_cases_dir(), "benchmark corpus not present")
    def test_samples_and_benchmark(self):
        samples = self.get_json("/api/samples")
        self.assertTrue(samples)
        self.assertEqual(set(samples[0]), {"id", "title", "expected", "set"})
        one = self.get_json("/api/samples/" + samples[0]["id"])
        self.assertIn("diff", one)
        bench = self.get_json("/api/benchmark")
        self.assertEqual(set(bench), {"engine_version", "overall", "by_set", "cases"})

    @unittest.skipUnless(default_cases_dir(), "benchmark corpus not present")
    def test_ui_examples_exist_in_the_corpus(self):
        html = INDEX.read_text()
        m = re.search(r"const EXAMPLES = (\{[^}]*\});", html)
        self.assertIsNotNone(m)
        ids = set(re.findall(r'"(\w+)"', m.group(1)))  # keys are unquoted, values are case ids
        corpus = {c["id"] for c in self.get_json("/api/samples")}
        self.assertTrue(ids)
        self.assertLessEqual(ids, corpus)


if __name__ == "__main__":
    unittest.main()
