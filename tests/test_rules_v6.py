"""v6 rules: security coverage from the 2026 research pass, moved-code suppression, confidence gates,
control-removal detection and diffusion/intent risk signals. Each rule has a positive and a benign case."""
import unittest

from diffverdict.engine import ReviewEngine
from diffverdict.models import Finding, Severity


def added(path, *lines, status="added"):
    head = "new file mode 100644\n--- /dev/null\n" if status == "added" else f"--- a/{path}\n"
    body = "\n".join("+" + l for l in lines)
    return f"diff --git a/{path} b/{path}\n{head}+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{body}\n"


def changed(path, removed, add):
    body = "\n".join(["-" + l for l in removed] + ["+" + l for l in add])
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,{len(removed)} +1,{len(add)} @@\n{body}\n")


ENGINE = ReviewEngine()


def rules(diff, title="feat: change", desc="Adds the change because the issue asked for it."):
    rep = ENGINE.review_diff(diff, title=title, description=desc)
    return {f.rule for f in rep.findings}, rep


class SecurityV6(unittest.TestCase):
    def check(self, rule, pos, neg=None):
        got, _ = rules(pos)
        self.assertIn(rule, got, f"{rule} should fire")
        if neg is not None:
            got, _ = rules(neg)
            self.assertNotIn(rule, got, f"{rule} should not fire on the benign case")

    def test_gha_script_injection(self):
        wf = added(".github/workflows/triage.yml", "on: issues", "jobs:", "  t:", "    runs-on: ubuntu-latest",
                   "    steps:", "      - run: |", '          echo "${{ github.event.issue.title }}"')
        got, rep = rules(wf)
        self.assertIn("SEC-GHA-SCRIPT-INJECTION", got)
        self.assertEqual(rep.decision.value, "fail")          # issues trigger = privileged
        safe = added(".github/workflows/triage.yml", "on: issues", "jobs:", "  t:", "    steps:",
                     "      - env:", "          TITLE: ${{ github.event.issue.title }}", '        run: echo "$TITLE"')
        self.assertNotIn("SEC-GHA-SCRIPT-INJECTION", rules(safe)[0])

    def test_gha_unpinned(self):
        self.check("SEC-GHA-UNPINNED",
                   added(".github/workflows/ci.yml", "jobs:", "  b:", "    steps:", "      - uses: tj-actions/changed-files@v45"),
                   added(".github/workflows/ci.yml", "jobs:", "  b:", "    steps:", "      - uses: actions/checkout@v4",
                         "      - uses: tj-actions/changed-files@0123456789abcdef0123456789abcdef01234567"))

    def test_crypto(self):
        self.check("SEC-CRYPTO-ECB", added("src/Enc.java", 'Cipher c = Cipher.getInstance("AES");'),
                   added("src/Enc.java", 'Cipher c = Cipher.getInstance("AES/GCM/NoPadding");'))
        self.check("SEC-CRYPTO-STATIC-IV", added("app/enc.py", 'iv = b"0000000000000000"'),
                   added("app/enc.py", "iv = os.urandom(16)"))
        self.check("SEC-CRYPTO-HARDCODED-KEY",
                   added("src/K.java", 'SecretKeySpec k = new SecretKeySpec("Zx9!qLm2#Vb7pRt4".getBytes(), "AES");'))

    def test_random_multilang(self):
        self.check("SEC-RANDOM", added("internal/auth/token.go", "token := fmt.Sprint(rand.Intn(1000000))"),
                   added("internal/auth/token.go", "token := make([]byte, 32); crand.Read(token)"))
        self.check("SEC-RANDOM", added("app/Reset.php", "$reset_code = mt_rand(100000, 999999);"))

    def test_path_traversal_needs_user_input(self):
        self.check("SEC-PATH-TRAVERSAL",
                   added("app/files.py", "def download():", "    name = request.args['f']",
                         "    return send_file('/data/' + name)"),
                   added("app/files.py", "def download():", "    name = secure_filename(request.args['f'])",
                         "    return send_file(os.path.join('/data', name))"))
        self.assertNotIn("SEC-PATH-TRAVERSAL", rules(added("app/cfg.py", "with open(CONFIG_PATH) as fh:",
                                                           "    data = fh.read()"))[0])

    def test_web_rules(self):
        self.check("SEC-MASS-ASSIGNMENT", added("src/users.js", "await User.create(req.body)"),
                   added("src/users.js", "await User.create({ name: req.body.name })"))
        self.check("SEC-PROTO-POLLUTION", added("src/cfg.js", "_.merge(settings, req.body)"))
        self.check("SEC-OPEN-REDIRECT", added("app/views.py", "return redirect(request.args.get('next'))"),
                   added("app/views.py", "return redirect(url_for('home'))"))
        self.check("SEC-NOSQLI", added("src/login.js", "const u = await Users.findOne(req.body)"))
        self.check("SEC-REDOS", added("src/search.js", "const rx = new RegExp(req.query.q)"))
        self.check("SEC-CORS-CREDS", added("src/server.js", "app.use(cors({ origin: true, credentials: true }))"),
                   added("src/server.js", "app.use(cors({ origin: ['https://app.example.com'], credentials: true }))"))
        self.check("SEC-COOKIE-FLAGS", added("src/session.js", "cookie: { httpOnly: false, secure: true }"))

    def test_deserialization_beyond_python(self):
        self.check("SEC-DESER", added("src/Load.java", "ObjectInputStream in = new ObjectInputStream(sock.getInputStream());"))
        self.check("SEC-DESER", added("app/load.rb", "obj = Marshal.load(data)"))
        self.check("SEC-DESER", added("src/load.php", "$o = unserialize($blob);"))

    def test_sql_dollar_interpolation(self):
        self.check("SEC-SQLI", added("app/src/main/Dao.kt", 'db.rawQuery("SELECT * FROM users WHERE id = $id", null)'),
                   added("app/src/main/Dao.kt", 'db.rawQuery("SELECT * FROM users WHERE id = ?", arrayOf(id))'))

    def test_php_sinks(self):
        self.check("SEC-FILE-INCLUSION", added("index.php", "include($_GET['page']);"))
        self.check("SEC-PHP-LOOSE-COMPARE", added("auth.php", "if (md5($pw) == $row['hash']) {"),
                   added("auth.php", "if (hash_equals($row['hash'], md5($pw))) {"))

    def test_iam_wildcards(self):
        pol = added("infra/policy.json", "{", '  "Effect": "Allow",', '  "Action": "*",', '  "Resource": "*"', "}")
        got, rep = rules(pol)
        self.assertIn("SEC-IAM-WILDCARD", got)
        self.assertEqual(rep.decision.value, "fail")
        scoped = added("infra/policy.json", "{", '  "Effect": "Allow",', '  "Action": "s3:GetObject",',
                       '  "Resource": "arn:aws:s3:::b/*"', "}")
        self.assertNotIn("SEC-IAM-WILDCARD", rules(scoped)[0])
        self.check("SEC-IAM-PUBLIC-PRINCIPAL",
                   added("infra/bucket.json", '{ "Effect": "Allow", "Principal": "*", "Action": "s3:GetObject" }'))

    def test_kubernetes(self):
        self.check("SEC-K8S-ESCALATION", added("k8s/deploy.yaml", "securityContext:", "  allowPrivilegeEscalation: true"),
                   added("k8s/deploy.yaml", "securityContext:", "  allowPrivilegeEscalation: false"))
        self.check("SEC-DOCKER-SOCKET", added("k8s/ci.yaml", "hostPath:", "  path: /var/run/docker.sock"))

    def test_android(self):
        man = added("app/src/main/AndroidManifest.xml", "<application android:usesCleartextTraffic=\"true\">",
                    '<provider android:name=".Files" android:exported="true" android:authorities="x"/>', "</application>")
        got, _ = rules(man)
        self.assertIn("SEC-ANDROID-CLEARTEXT", got)
        self.assertIn("SEC-ANDROID-EXPORTED", got)
        self.check("SEC-WEBVIEW", added("app/src/main/Web.kt", 'webView.addJavascriptInterface(Bridge(), "app")'))
        self.check("SEC-TLS-OFF", added("app/src/main/Client.kt",
                                        "override fun onReceivedSslError(v: WebView, h: SslErrorHandler, e: SslError) {",
                                        "    handler.proceed()", "}"))

    def test_ios(self):
        self.check("SEC-IOS-ATS", added("App/Info.plist", "<key>NSAllowsArbitraryLoads</key>", "<true/>"),
                   added("App/Info.plist", "<key>NSAllowsArbitraryLoads</key>", "<false/>"))
        self.check("SEC-IOS-INSECURE-STORAGE", added("App/Session.swift",
                                                     'UserDefaults.standard.set(token, forKey: "authToken")'))

    def test_xxe_java_is_low_confidence_review(self):
        got, rep = rules(added("src/Parse.java", "DocumentBuilderFactory f = DocumentBuilderFactory.newInstance();"))
        self.assertIn("SEC-XXE", got)
        self.assertNotEqual(rep.decision.value, "fail")


class NoiseControl(unittest.TestCase):
    def test_moved_code_is_not_flagged(self):
        line = "    subprocess.run(cmd, shell=True)"
        diff = changed("app/old.py", ["def run(cmd):", line], []) + \
            added("app/new.py", "def run(cmd):", line)
        got, _ = rules(diff, title="refactor: move run helper", desc="Moves run() to new.py so it can be reused.")
        self.assertNotIn("SEC-CMDI", got)
        self.assertIn("SEC-CMDI", rules(added("app/new.py", "def run(cmd):", line))[0])

    def test_moved_code_not_counted_as_untested(self):
        body = [f"    value_{i} = compute_value({i}) + offset" for i in range(30)]
        diff = changed("app/a.py", ["def f(offset):"] + body, []) + added("app/b.py", "def f(offset):", *body)
        self.assertNotIn("TEST-MISSING", rules(diff)[0])

    def test_low_confidence_critical_asks_for_review(self):
        rep = ReviewEngine().review_diff(added("README.md", "hi"), title="docs: x", description="Docs update because.")
        rep.pillars[0].findings.append(Finding("security", "X", Severity.CRITICAL, "heuristic", confidence="low"))
        eng = ReviewEngine()
        orig = eng.pillars[0].analyze

        def analyze(pr):
            r = orig(pr)
            r.findings.append(Finding("security", "SEC-X", Severity.CRITICAL, "heuristic thing", blocking=True,
                                      confidence="low"))
            return r
        eng.pillars[0].analyze = analyze
        rep = eng.review_diff(added("app/x.py", "x = 1"), title="feat: x", description="Adds x because we need it.")
        self.assertEqual(rep.decision.value, "review")


class RiskV6(unittest.TestCase):
    def test_control_removed(self):
        diff = changed("app/views.py",
                       ["def invoice(request, id):", "    inv = Invoice.get(id)",
                        "    if inv.owner_id != request.user.id:", "        raise PermissionDenied()", "    return inv"],
                       ["def invoice(request, id):", "    inv = Invoice.get(id)", "    return inv"])
        got, rep = rules(diff, title="Simplify invoice view", desc="Cleanup of the view code to make it shorter.")
        self.assertIn("RISK-CONTROL-REMOVED", got)
        self.assertNotEqual(rep.decision.value, "pass")

    def test_control_moved_is_fine(self):
        check = ["    if not user.has_perm('edit'):", "        raise PermissionDenied()"]
        diff = changed("app/views.py", ["def edit(user):"] + check + ["    save()"], ["def edit(user):", "    guard(user)",
                                                                                  "    save()"]) + \
            added("app/guards.py", "def guard(user):", *check)
        self.assertNotIn("RISK-CONTROL-REMOVED", rules(diff)[0])

    def test_scattered_change(self):
        diffs = "".join(added(f"pkg{i}/mod{i}/file{i}.py", *[f"v{j} = {j}" for j in range(40)]) for i in range(6))
        self.assertIn("RISK-SCATTER", rules(diffs)[0])

    def test_reland_and_revert(self):
        d = added("app/x.py", *[f"value_{i} = compute({i})" for i in range(30)])
        self.assertIn("RISK-RELAND", rules(d, title="Reland: new cache layer")[0])
        got, _ = rules(d, title='Revert "new cache layer"', desc="This reverts commit abcdef1 because it broke prod.")
        self.assertNotIn("TEST-MISSING", got)


if __name__ == "__main__":
    unittest.main()


class Performance(unittest.TestCase):
    def test_huge_single_line_data_file_is_fast(self):
        import time
        blob = "[" + ",".join('{"name": "tower %d", "where": "x", "select": "y"}' % i for i in range(4000)) + "]"
        diff = added("assets/data.json", blob) + added("app/q.py", "x = 1")
        t = time.time()
        ENGINE.review_diff(diff, title="feat: data", description="Adds the data file because we need it.")
        self.assertLess(time.time() - t, 2.0)


def sev_of(rule, diff):
    _, rep = rules(diff)
    return sorted({f.severity.value for f in rep.findings if f.rule == rule})


class BacktestFalsePositivesV61(unittest.TestCase):
    """False positives found by replaying real PR history (v6.1). Each benign case keeps a dangerous twin."""

    def test_bound_parameters_are_not_interpolation(self):
        ok = added("web/api/auth.php", "<?php",
                   """$id = q("SELECT user_id FROM identities WHERE provider = 'google' AND subject = ?", [$subject]);""")
        bad = added("web/api/auth.php", "<?php", """$pdo->exec("DELETE FROM sessions WHERE user_id = $uid");""")
        self.assertEqual(sev_of("SEC-SQLI", ok), [])
        self.assertEqual(sev_of("SEC-SQLI", bad), ["critical"])

    def test_constants_and_casts_spliced_into_sql(self):
        diff = added("web/x.php", "<?php",
                     "q('UPDATE alerts SET expires_at = DATE_ADD(NOW(), INTERVAL ' . ALERT_TTL_HOURS . ' HOUR) WHERE id = ?', [$a]);",
                     """$r = $db->query("SELECT * FROM users WHERE id = " . (int)$id);""")
        self.assertEqual(sev_of("SEC-SQLI", diff), [])

    def test_dynamic_identifier_is_review_not_block(self):
        diff = added("web/me.php", "<?php", """q("UPDATE users SET {$column} = ? WHERE id = ?", [$v, $id]);""")
        self.assertEqual(sev_of("SEC-SQLI", diff), ["high"])

    def test_generated_placeholder_list(self):
        ok = added("app/q.php", "<?php", "$in = implode(',', array_fill(0, count($m), '?'));",
                   """$s = $pdo->prepare("SELECT MIN(t) FROM metric WHERE name IN ({$in})");""")
        bad = added("app/q.php", "<?php", "$in = implode(',', $names);",
                    """$s = $pdo->prepare("SELECT MIN(t) FROM metric WHERE name IN ({$in})");""")
        self.assertEqual(sev_of("SEC-SQLI", ok), [])
        self.assertEqual(sev_of("SEC-SQLI", bad), ["critical"])

    def test_english_where_in_is_not_sql(self):
        diff = added("web/index.php", "<?php $sub = 'Know where bitcoin is in its cycle'; $t = 'p'; "
                                      "require __DIR__ . '/partials/brand.php'; ?>")
        self.assertEqual(sev_of("SEC-SQLI", diff), [])

    def test_script_style_test_files(self):
        diff = added("tools/emailauth-test.php", "<?php", """$db->exec("UPDATE users SET name = 'x' WHERE id = $uid");""")
        self.assertEqual(sev_of("SEC-SQLI", diff), ["low"])

    def test_cli_argument_is_not_path_traversal(self):
        cli = added("tools/make_icon.py", "import sys", 'open(sys.argv[1], "wb").write(png)')
        web = added("app/views.py", "from flask import request", "def get():",
                    "    return open(request.args['name']).read()")
        literal = added("web/boot.php", "<?php", "$raw = (string)file_get_contents('php://input', false, null, 0, 9);",
                        "$q = $_GET['q'];")
        self.assertEqual(sev_of("SEC-PATH-TRAVERSAL", cli), [])
        self.assertEqual(sev_of("SEC-PATH-TRAVERSAL", web), ["critical"])
        self.assertEqual(sev_of("SEC-PATH-TRAVERSAL", literal), [])

    def test_static_multiline_innerhtml(self):
        static = added("web/ads.js", "w.innerHTML =", "  '<div class=\"card\">' +", "  '<h2>Please allow ads</h2>' +",
                       "  '</div>';")
        escaped = added("web/mix.js", "els.innerHTML = `<b>${esc(a.name)}</b>`;")
        dynamic = added("web/app.js", "out.innerHTML = `<div class=\"err\">${msg}</div>`;")
        self.assertEqual(sev_of("SEC-XSS", static), [])
        self.assertEqual(sev_of("SEC-XSS", escaped), ["low"])
        self.assertTrue(sev_of("SEC-XSS", dynamic))

    def test_navigating_is_not_reading_the_address(self):
        """`location.hash = "/x"` sends the user somewhere; only reading the address is user input."""
        sink = "out.innerHTML = `<b>${msg}</b>`;"
        for write in ('location.hash = "/overview";', 'window.location.href = "/login";', "location.search='';",
                      'if (done) location.hash = "#" + page;'):
            with self.subTest(write=write):     # still reported for a person to look at, no longer "reachable"
                self.assertEqual(sev_of("SEC-XSS", added("web/app.js", write, "", "", "", "", sink)), ["high"])
        for read in ("const msg = location.hash.slice(1);", "const msg = decodeURIComponent(location.search);",
                     "const msg = window.location.href;", "let msg; msg = location.hash.slice(1);",
                     "const show = msg => { cur = msg; }; show(location.hash)"):
            with self.subTest(read=read):
                self.assertEqual(sev_of("SEC-XSS", added("web/app.js", read, "", "", "", "", sink)), ["critical"])
        for read in ('if (location.hash === "#a") go();', 'if (location.hash=="#a") go();',
                     "location.href = location.hash.slice(1);", 'location.hash += "x";', "show(location.hash)"):
            with self.subTest(read=read):       # read, so a sink next to it blocks; further down it asks (decision 0033)
                self.assertEqual(sev_of("SEC-XSS", added("web/app.js", read, sink)), ["critical"])
                self.assertEqual(sev_of("SEC-XSS", added("web/app.js", read, "", "", "", "", sink)), ["high"])
        self.assertEqual(sev_of("SEC-XSS", added("web/app.js", "out.innerHTML = location.hash;")), ["critical"])

    def test_password_hash_is_not_a_secret(self):
        diff = added("web/private/account.php", "<?php",
                     "const DUMMY_PASSWORD_HASH = '$2y$12$yJlr8/yG57P5mg88b0SEpOL5QF084V3nVJv3SpQ/eS2X.rRIqz6Kq';")
        self.assertNotIn("critical", sev_of("SEC-SECRET-GENERIC", diff) + sev_of("SEC-SECRET-ASSIGN", diff))
