"""Dependency checks (deps.py): parsing added dependencies from manifests and lockfiles, the offline rules
(install scripts, non-registry sources, dependency confusion, typosquats) with benign near-misses, and the
opt-in OSV lookup against a local fake of api.osv.dev."""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from diffverdict import deps
from diffverdict.config import DEFAULTS, _merge
from diffverdict.diff_parser import parse_diff
from diffverdict.engine import ReviewEngine
from diffverdict.models import Decision

DESC = "Adds the dependency because the importer needs it; see the linked issue for the reasoning."


def added(path: str, *lines: str, new: bool = False) -> str:
    head = f"diff --git a/{path} b/{path}\n" + ("new file mode 100644\n--- /dev/null\n" if new else f"--- a/{path}\n")
    return head + f"+++ b/{path}\n@@ -1,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines)


def parsed(diff: str) -> list[deps.Dep]:
    return deps.parse_all(parse_diff(diff))


def rules(diff: str, **cfg) -> list[str]:
    return sorted(f.rule for f in deps.findings(parse_diff(diff), cfg))


class ParseTests(unittest.TestCase):
    def test_package_json(self):
        got = parsed(added("package.json", '    "name": "shop",', '    "version": "1.0.0",',
                           '    "lodash": "4.17.21",', '    "react": "^18.2.0",', '    "build": "tsc -p .",',
                           '    "node": ">=18",', '    "mylib": "file:../mylib",', '    "x": "github:acme/x#v1"'))
        self.assertEqual([(d.name, d.version) for d in got],
                         [("lodash", "4.17.21"), ("react", ""), ("x", "")])

    def test_lockfiles(self):
        cases = {
            "package-lock.json": ['    "node_modules/@babel/core": {', '      "version": "7.24.0",',
                                  '      "resolved": "https://registry.npmjs.org/x"', '    },'],
            "yarn.lock": ['"lodash@^4.17.20", lodash@^4.17.21:', '  version "4.17.21"', '  resolved "x"'],
            "pnpm-lock.yaml": ["  lodash@4.17.21:", "  '@types/node@20.11.0':"],
            "poetry.lock": ["[[package]]", 'name = "requests"', 'version = "2.31.0"'],
            "Cargo.lock": ["[[package]]", 'name = "serde"', 'version = "1.0.197"'],
            "Pipfile.lock": ['        "urllib3": {', '            "hashes": [],', '            "version": "==2.2.1"'],
            "composer.lock": ['            "name": "monolog/monolog",', '            "version": "v3.5.0",'],
            "go.mod": ["require github.com/gin-gonic/gin v1.9.1", "\tgolang.org/x/net v0.22.0 // indirect"],
            "Gemfile.lock": ["    rails (7.1.3)", "    nokogiri (1.16.2-x86_64-linux)"],
            "requirements.txt": ["Django==4.2.11", "requests>=2", "# a comment"],
        }
        want = {
            "package-lock.json": [("npm", "@babel/core", "7.24.0")],
            "yarn.lock": [("npm", "lodash", "4.17.21")],
            "pnpm-lock.yaml": [("npm", "lodash", "4.17.21"), ("npm", "@types/node", "20.11.0")],
            "poetry.lock": [("PyPI", "requests", "2.31.0")],
            "Cargo.lock": [("crates.io", "serde", "1.0.197")],
            "Pipfile.lock": [("PyPI", "urllib3", "2.2.1")],
            "composer.lock": [("Packagist", "monolog/monolog", "3.5.0")],
            "go.mod": [("Go", "github.com/gin-gonic/gin", "v1.9.1"), ("Go", "golang.org/x/net", "v0.22.0")],
            "Gemfile.lock": [("RubyGems", "rails", "7.1.3"), ("RubyGems", "nokogiri", "1.16.2")],
            "requirements.txt": [("PyPI", "Django", "4.2.11"), ("PyPI", "requests", "")],
        }
        for path, lines in cases.items():
            got = [(d.ecosystem, d.name, d.version) for d in parsed(added(path, *lines))]
            self.assertEqual(got, want[path], path)

    def test_removed_lines_and_other_files_are_ignored(self):
        diff = ("diff --git a/requirements.txt b/requirements.txt\n--- a/requirements.txt\n+++ b/requirements.txt\n"
                "@@ -1,1 +1,0 @@\n-Django==1.0\n")
        self.assertEqual(parsed(diff), [])
        self.assertEqual(parsed(added("src/app.py", 'lodash = "4.17.21"')), [])


class OfflineRuleTests(unittest.TestCase):
    def test_install_script(self):
        self.assertEqual(rules(added("package.json", '    "postinstall": "node scripts/setup.js"')),
                         ["SEC-DEP-INSTALL-SCRIPT"])
        self.assertEqual(rules(added("package.json", '    "prepare": "husky install"')), [])     # near-miss

    def test_non_registry_sources(self):
        for diff in (added("package.json", '    "left-pad": "git+https://github.com/x/left-pad.git"'),
                     added("package.json", '    "left-pad": "https://example.com/left-pad.tgz"'),
                     added("requirements.txt", "git+https://github.com/acme/tool@main#egg=tool"),
                     added("requirements.txt", "tool @ https://example.com/tool-1.0.tar.gz")):
            self.assertEqual(rules(diff), ["SEC-DEP-SOURCE"], diff)
        for diff in (added("package.json", '    "mylib": "workspace:*"'),           # monorepo, not remote
                     added("package.json", '    "homepage": "https://example.com"'),
                     added("package.json", '    "repository": "github:acme/shop"')):
            self.assertEqual(rules(diff), [], diff)

    def test_extra_index_url_is_dependency_confusion(self):
        f = deps.findings(parse_diff(added("requirements.txt", "--extra-index-url https://pypi.acme.dev/simple")), {})
        self.assertEqual([(x.rule, x.severity.value) for x in f], [("SEC-DEP-INDEX", "high")])
        self.assertEqual(rules(added("requirements.txt", "--index-url https://proxy.acme.dev/simple")),
                         ["SEC-DEP-INDEX"])

    def test_typosquats(self):
        for path, line in (("package.json", '    "expresss": "^4.18.0"'), ("package.json", '    "lodahs": "4.17.21"'),
                           ("requirements.txt", "reqeusts==2.31.0"), ("pyproject.toml", '    "numpyy>=1.26",')):
            f = deps.findings(parse_diff(added(path, line)), {})
            self.assertEqual([(x.rule, x.confidence) for x in f], [("SEC-DEP-TYPOSQUAT", "low")], line)
        # near-misses: the popular package itself, legitimate neighbours, scoped names, short names, lockfiles
        for path, line in (("package.json", '    "express": "^4.18.0"'), ("package.json", '    "preact": "10.0.0"'),
                           ("requirements.txt", "scapy==2.5.0"), ("requirements.txt", "python_dateutil==2.9.0"),
                           ("package.json", '    "@acme/lodahs": "1.0.0"'), ("package.json", '    "ws": "8.0.0"'),
                           ("poetry.lock", 'name = "reqeusts"')):
            self.assertEqual(rules(added(path, line)), [], line)

    def test_bumps_of_existing_dependencies_are_not_new(self):
        diff = ("diff --git a/package.json b/package.json\n--- a/package.json\n+++ b/package.json\n"
                "@@ -1,2 +1,2 @@\n-    \"expresss\": \"^4.18.0\",\n-    \"postinstall\": \"node a.js\"\n"
                "+    \"expresss\": \"^4.19.0\",\n+    \"postinstall\": \"node b.js\"\n")
        self.assertEqual(rules(diff), [])

    def test_probe_false_positives_stay_quiet(self):
        # from a false-positive hunt: real neighbours of popular names, local wheelhouses, the default index,
        # registry tarballs, fixtures, and script paths that look like user/repo
        for path, line in (("requirements.txt", "psycopg==3.1"), ("requirements.txt", "pyaml==23.0"),
                           ("package.json", '    "jsdoc": "^4.0.2"'), ("package.json", '    "colour": "^0.7.1"'),
                           ("requirements-dev.txt", "--find-links=./wheelhouse"),
                           ("requirements.txt", "--index-url https://pypi.org/simple"),
                           ("package.json", '    "e-lib": "https://registry.npmjs.org/e-lib/-/e-lib-1.0.0.tgz"'),
                           ("tests/fixtures/pkg/package.json", '    "postinstall": "node setup.js"'),
                           ("package.json", '    "start": "dist/server.js"'),
                           (".github/workflows/ci.yml",
                            "# staging: pip install --extra-index-url https://test.pypi.org/simple app")):
            self.assertEqual(rules(added(path, line)), [], (path, line))

    def test_probe_bypasses_are_caught(self):
        cases = [("requirements/prod.txt", "--extra-index-url https://evil.example/simple", "SEC-DEP-INDEX"),
                 ("requirements.in", "reqeusts==2.31.0", "SEC-DEP-TYPOSQUAT"),
                 ("pyproject.toml", '    "evil @ git+https://github.com/attacker/evil.git",', "SEC-DEP-SOURCE"),
                 ("package.json", '    "evil": "git@github.com:attacker/evil.git"', "SEC-DEP-SOURCE"),
                 ("package.json", '    "evil": "attacker/evil"', "SEC-DEP-SOURCE"),
                 ("package.json", '    "chalk": "npm:chlak@^5.0.0"', "SEC-DEP-TYPOSQUAT"),
                 ("Dockerfile", "ENV PIP_EXTRA_INDEX_URL=https://pypi.acme.dev/simple", "SEC-DEP-INDEX"),
                 ("pip.conf", "extra-index-url = https://pypi.acme.dev/simple", "SEC-DEP-INDEX"),
                 (".github/workflows/ci.yml", "      - run: pip install --extra-index-url https://x.dev/simple app",
                  "SEC-DEP-INDEX"),
                 ("requirements.txt", "--trusted-host pypi.acme.dev", "SEC-DEP-INDEX")]
        for path, line, rule in cases:
            self.assertIn(rule, rules(added(path, line)), (path, line))

    def test_new_install_script_needs_a_human(self):
        diff = added("package.json", '    "postinstall": "node scripts/setup.js"')
        r = ReviewEngine().review_diff(diff, title="feat: native bindings", description=DESC)
        self.assertEqual(r.decision, Decision.REVIEW)

    def test_one_edit_apart(self):
        self.assertTrue(deps._one_edit_apart("lodash", "lodahs"))      # adjacent swap
        self.assertTrue(deps._one_edit_apart("react", "reactt"))
        self.assertFalse(deps._one_edit_apart("redis", "redux"))
        self.assertFalse(deps._one_edit_apart("react", "react"))

    def test_typosquat_asks_for_a_human_but_never_fails(self):
        diff = added("requirements.txt", "reqeusts==2.31.0")
        r = ReviewEngine().review_diff(diff, title="chore: add http client", description=DESC)
        self.assertEqual(r.decision, Decision.REVIEW)


class FakeOSV:
    def __init__(self, vulns: dict[tuple[str, str, str], list[str]]):
        self.vulns, self.queries = vulns, []
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["queries"]
                api.queries.append(q)
                self._send({"results": [{"vulns": [{"id": i} for i in api.vulns.get(
                    (x["package"]["ecosystem"], x["package"]["name"], x["version"]), [])]} for x in q]})

            def do_GET(self):
                vid = self.path.rsplit("/", 1)[-1]
                self._send({"id": vid, "summary": f"Summary of {vid}", "database_specific": {"severity": "HIGH"}})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class OSVTests(unittest.TestCase):
    def setUp(self):
        deps._cache.clear()
        deps._details.clear()
        self.osv = FakeOSV({("npm", "evil-pkg", "1.0.0"): ["MAL-2025-1234"],
                            ("PyPI", "Django", "3.2.0"): ["GHSA-aaaa-bbbb-cccc", "PYSEC-2022-1"]})
        self.env = mock.patch.dict(os.environ, {"DIFFVERDICT_OSV_URL": self.osv.url})
        self.env.start()
        self.cfg = _merge(DEFAULTS, {"pillars": {"security": {"osv": True}}})

    def tearDown(self):
        self.env.stop()
        self.osv.close()

    def test_malware_fails_the_pr(self):
        diff = added("package-lock.json", '    "node_modules/evil-pkg": {', '      "version": "1.0.0",')
        r = ReviewEngine(self.cfg).review_diff(diff, title="chore: bump deps", description=DESC)
        self.assertEqual(r.decision, Decision.FAIL)
        mal = [f for f in r.findings if f.rule == "SEC-DEP-MALWARE"]
        self.assertTrue(mal and mal[0].blocking and "MAL-2025-1234" in mal[0].message)

    def test_known_vulnerability_asks_for_a_human(self):
        diff = added("requirements.txt", "Django==3.2.0")
        r = ReviewEngine(self.cfg).review_diff(diff, title="chore: pin django", description=DESC)
        self.assertEqual(r.decision, Decision.REVIEW)
        f = next(f for f in r.findings if f.rule == "SEC-DEP-VULN")
        self.assertIn("GHSA-aaaa-bbbb-cccc (high): Summary of GHSA-aaaa-bbbb-cccc", f.message)

    def test_clean_versions_pass_and_results_are_cached(self):
        diff = added("requirements.txt", "Django==4.2.11")
        self.assertEqual(rules(diff, osv=True), [])
        self.assertEqual(rules(diff, osv=True), [])
        self.assertEqual(len(self.osv.queries), 1)

    def test_osv_is_off_by_default(self):
        self.assertEqual(rules(added("requirements.txt", "Django==3.2.0")), [])
        self.assertEqual(self.osv.queries, [])

    def test_broken_connection_is_reported_not_fatal(self):
        import http.client
        for exc in (ConnectionResetError("reset"), http.client.IncompleteRead(b"")):
            deps._cache.clear()
            with mock.patch.object(deps, "_post", side_effect=exc):
                f = deps.findings(parse_diff(added("requirements.txt", "Flask==3.0.1")), {"osv": True})
            self.assertEqual([x.rule for x in f], ["SEC-DEP-OSV-UNAVAILABLE"], exc)

    def test_unreachable_osv_is_reported_not_fatal(self):
        with mock.patch.dict(os.environ, {"DIFFVERDICT_OSV_URL": "http://127.0.0.1:9"}):
            f = deps.findings(parse_diff(added("requirements.txt", "Flask==3.0.0")), {"osv": True, "osv_timeout": 2})
        self.assertEqual([(x.rule, x.severity.value) for x in f], [("SEC-DEP-OSV-UNAVAILABLE", "info")])


if __name__ == "__main__":
    unittest.main()
