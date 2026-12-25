"""Changes that look additive and break stored rows, installed packages, clients or parallel requests."""
import unittest

from tests.test_rules_v6 import added, changed, rules
from tests.test_rules_v7_6_state import hunk

DESC = "Adds the change because the issue asked for it."


def sev(diff, rule, title="feat: change", desc=DESC):
    return [f.severity.value for f in rules(diff, title=title, desc=desc)[1].findings if f.rule == rule]


class EnumShift(unittest.TestCase):
    RULE = "RISK-ENUM-SHIFT"
    HEAD = [" const (", " \tLow Level = iota"]

    def test_inserted_in_the_middle(self):
        d = hunk("tasks/level.go", *self.HEAD, "+\tNormal", " \tHigh", " )")
        self.assertEqual(sev(d, self.RULE), ["medium"])
        saved = hunk("tasks/store.go", '+\t_, err := s.db.Exec("UPDATE tasks SET level = $1 WHERE id = $2", Normal, id)')
        self.assertEqual(sev(d + saved, self.RULE), ["high"])
        d = hunk("src/level.ts", " export enum Level {", "   Low,", "+  Normal,", "   High,", " }")
        self.assertEqual(sev(d, self.RULE), ["medium"])

    def test_numbers_stay(self):
        for path, lines in (
            ("a.go", [*self.HEAD, " \tHigh", "+\tUrgent", " )"]),                              # at the end
            ("a.go", [*self.HEAD, "+\tNormal", "-\tMedium", " \tHigh", " )"]),                  # renamed
            ("a.go", [*self.HEAD, "+\tNormal", " \tnumLevels", " )"]),                          # a count, meant to move
            ("a.go", [" const (", " \tLow = 1", "+\tNormal = 3", " \tHigh = 2", " )"]),
            ("a.go", [" const (", " \tRead Perm = 1 << iota", "+\tList", " \tWrite", " )"]),    # flags: another idiom
            ("a.ts", [" enum Level {", "   Low = 'low',", "+  Normal = 'normal',", "   High = 'high',", " }"]),
            ("a.ts", [" enum Level {", "   Low = 1,", "+  Normal = 3,", "   High = 2,", " }"]),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(sev(hunk(path, *lines), self.RULE), [])
        self.assertEqual(sev(added("a.go", "const (", "\tLow Level = iota", "\tHigh", ")"), self.RULE), [])


class OmitEmpty(unittest.TestCase):
    RULE = "RISK-GO-OMITEMPTY"

    def field(self, old, new, type_="OrderResponse", path="api/order.go"):
        return hunk(path, f" type {type_} struct {{", f"-\t{old}", f"+\t{new}", " }")

    def test_a_number_disappears(self):
        d = self.field('Paid int `json:"paid"`', 'Paid int `json:"paid,omitempty"`')
        self.assertEqual(sev(d, self.RULE), ["high"])
        d = self.field('Paid int `json:"paid"`', 'Paid int `json:"paid,omitempty"`', type_="Folder")
        self.assertEqual(sev(d, self.RULE), ["medium"])         # may describe what another server sends
        d = self.field('Note string `json:"note"`', 'Note string `json:"note,omitempty"`')
        self.assertEqual(sev(d, self.RULE), ["medium"])

    def test_nothing_changes_for_clients(self):
        for old, new, type_ in (
            ('Paid int `json:"paid"`', 'Paid int64 `json:"paid"`', "OrderResponse"),
            ('Paid int `json:"paid,omitempty"`', 'Paid int64 `json:"paid,omitempty"`', "OrderResponse"),
            ('Paid *int `json:"paid"`', 'Paid *int `json:"paid,omitempty"`', "OrderResponse"),
            ('Paid int `json:"paid"`', 'Paid int `json:"paid,omitempty"`', "OrderRequest"),
            ('Name string `json:"name"`', 'Extra int `json:"extra,omitempty"`', "OrderResponse"),       # a new field
        ):
            with self.subTest(new=new, type_=type_):
                self.assertEqual(sev(self.field(old, new, type_), self.RULE), [])


class Package(unittest.TestCase):
    HEAD = [" {", '   "name": "dates",']

    def test_a_first_exports_map(self):
        exports = ['+  "exports": {', '+    ".": "./dist/index.js"', "+  },"]
        tail = ['   "files": ["dist"]', " }"]
        rule = "RISK-JS-EXPORTS-CLOSED"
        self.assertEqual(sev(hunk("package.json", *self.HEAD, *exports, *tail), rule), ["high"])
        self.assertEqual(sev(hunk("package.json", *self.HEAD, *exports, *tail), rule, title="feat!: close it"), ["info"])
        for lines in (
            [*self.HEAD, '   "private": true,', *exports, *tail],
            [*self.HEAD, '-  "version": "1.4.0",', '+  "version": "2.0.0",', *exports, *tail],
            [*self.HEAD, *exports[:2], '+    ,"./*": "./*"', exports[2], *tail],
            [*self.HEAD, '   "exports": {', '     ".": "./dist/index.js",', '+    "./tz": "./dist/tz.js"', "   },", *tail],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(sev(hunk("package.json", *lines), rule), [])

    def test_a_runtime_dependency_becomes_a_dev_one(self):
        def move(name, *more):
            return hunk("package.json", *self.HEAD, *more, '   "dependencies": {', f'-    "{name}": "^2.0.0",', '     "ms": "^2.1.0"',
                        "   },", '   "devDependencies": {', f'+    "{name}": "^2.0.0",', '     "eslint": "^9.0.0"', "   }", " }")
        rule = "RISK-JS-DEP-TO-DEV"
        self.assertEqual(sev(move("toml"), rule), ["medium"])
        self.assertEqual(sev(move("toml", '   "bin": {', '     "dates": "cli.js"', "   },"), rule), ["high"])
        code = changed("src/read.js", ["const x = 1;"], ['const toml = require("toml");'])
        self.assertEqual(sev(move("toml") + code, rule), ["high"])
        for name in ("@types/node", "typescript", "vitest", "eslint-plugin-react"):
            self.assertEqual(sev(move(name), rule), [], name)
        test = changed("test/read.test.js", ["const x = 1;"], ['const toml = require("toml");'])
        self.assertEqual(sev(move("toml") + test, rule), ["medium"])


class ConfigKey(unittest.TestCase):
    RULE = "RISK-JAVA-CONFIG-KEY"
    PATH = "src/main/java/mail/MailProperties.java"
    HEAD = [' @ConfigurationProperties(prefix = "mail")', " public class MailProperties {"]

    def test_a_renamed_key(self):
        d = hunk(self.PATH, *self.HEAD, "-    private int maxRetry = 3;", "+    private int attempts = 3;", " }")
        self.assertEqual(sev(d, self.RULE), ["high"])
        found = [f for f in rules(d)[1].findings if f.rule == self.RULE]
        self.assertIn("`mail.max-retry`", found[0].message)
        here = changed("src/main/resources/application.yml", ["mail.max-retry: 5"], ["mail.attempts: 5"])
        self.assertEqual(sev(d + here, self.RULE), ["medium"])

    def test_the_old_key_still_works(self):
        for lines in (
            ["-    private int retries = 3;", "+    private long retries = 3;"],
            ["+    private int attempts = 3;"],
            ["-    private int retries = 3;", "+    private int attempts = 3;", "+    @Deprecated",
             "+    public void setRetries(int n) { this.attempts = n; }"],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(sev(hunk(self.PATH, *self.HEAD, *lines, " }"), self.RULE), [])
        plain = hunk("src/main/java/mail/Mail.java", " public class Mail {", "-    private int a;", "+    private int b;", " }")
        self.assertEqual(sev(plain, self.RULE), [])


class SharedByRequests(unittest.TestCase):
    def test_request_data_in_a_module_variable(self):
        rule = "QUAL-JS-REQUEST-GLOBAL"
        head = ["let user;", "export function auth(req, res, next) {"]
        for body in (["  user = req.user;"], ["  const { user: u } = req;", "  user = u;"],
                     ["  req.account = account;", "  user = account;"]):
            with self.subTest(body=body):
                self.assertEqual(sev(added("src/auth.js", *head, *body, "  next();", "}"), rule), ["high"])
        for lines in (
            ["export function auth(req, res, next) {", "  let user;", "  user = req.user;", "  next();", "}"],
            ["let hits = 0;", "app.use((req, res, next) => {", "  hits = hits + 1;", "  next();", "});"],
            ["let cache;", "app.get('/rates', async (req, res) => {", "  cache = await loadRates();", "  res.json(cache);", "});"],
            ["let config;", "export function setup(options) {", "  config = options;", "}"],
            [*head, "  const user = req.user;", "  next();", "}"],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(sev(added("src/auth.js", *lines), rule), [])

    def test_a_map_written_by_handlers(self):
        rule = "QUAL-GO-MAP-RACE"
        head = ["package web", "type Server struct {", "\tseen map[string]int"]
        serve = ["func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {", "\ts.count(r.URL.Path)", "}"]
        count = ["func (s *Server) count(p string) {", "\ts.seen[p]++", "}"]
        self.assertEqual(sev(added("web/server.go", *head, "}", *count, *serve), rule), ["high"])
        for name, lines in (
            ("locked", [*head, "\tmu sync.Mutex", "}", count[0], "\ts.mu.Lock()", "\tdefer s.mu.Unlock()", *count[1:], *serve]),
            ("read only", [*head, "}", "func (s *Server) count(p string) int {", "\treturn s.seen[p]", "}", *serve]),
            ("start-up", [*head, "}", "func (s *Server) registerPath(p string) {", "\ts.seen[p] = 0", "}", *serve]),
            ("no handler", [*head, "}", *count]),
            ("another type", [*head, "}", "type Tally struct {", "\tseen map[string]int", "}",
                              "func (t *Tally) add(p string) {", "\tt.seen[p]++", "}", *serve]),
        ):
            with self.subTest(name=name):
                self.assertEqual(sev(added("web/server.go", *lines), rule), [])


if __name__ == "__main__":
    unittest.main()
