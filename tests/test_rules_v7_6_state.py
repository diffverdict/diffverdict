"""v7.6 rules for changes that lose something silently: the database on the next start, code behind a "stays the
same" comment, a Go mutex that is never released. Each has positives, benign near-misses and bypass attempts."""
import unittest

from tests.test_rules_v6 import added, changed, rules


def hunk(path, *lines, start=1):
    """A modified file from ready-made diff lines (each starts with `+`, `-` or a space)."""
    old = sum(l[0] != "+" for l in lines)
    new = sum(l[0] != "-" for l in lines)
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -{start},{old} +{start},{new} @@\n" + "\n".join(lines) + "\n")


def find(diff, rule):
    return [f for f in rules(diff)[1].findings if f.rule == rule]


class SchemaRebuildTests(unittest.TestCase):
    RULE = "RISK-SCHEMA-REBUILD"

    def assertBlocks(self, diff):
        got = find(diff, self.RULE)
        self.assertTrue(got and got[0].blocking, got)
        self.assertEqual(rules(diff)[1].decision.value, "fail")

    def assertAsks(self, diff):
        got = find(diff, self.RULE)
        self.assertTrue(got and not got[0].blocking, got)
        self.assertNotEqual(rules(diff)[1].decision.value, "pass")

    def test_live_environment_blocks(self):
        for path, old, new in (
            ("src/main/resources/application-prod.yml", "      ddl-auto: validate", "      ddl-auto: create"),
            ("src/main/resources/application-production.properties", "spring.jpa.hibernate.ddl-auto=validate",
             "spring.jpa.hibernate.ddl-auto=create-drop"),
            ("deploy/production/app.yaml", "ddl-auto: none", 'ddl-auto: "create"  # reset'),
            ("src/main/resources/application.properties", "%prod.quarkus.hibernate-orm.database.generation=none",
             "%prod.quarkus.hibernate-orm.database.generation=drop-and-create"),
            ("src/main/resources/application.properties", "x=1",
             "%prod.quarkus.hibernate-orm.schema-management.strategy=drop-and-create"),
            ("demo/src/main/resources/application-prod.properties", "x=1", "spring.jpa.hibernate.ddl-auto=create"),
            ("k8s/production/app.yaml", "x: 1", "  SPRING_JPA_HIBERNATE_DDL_AUTO: create-drop"),
            ("k8s/production/app.yaml", "x: 1", '  JAVA_OPTS: "-Dspring.jpa.hibernate.ddl-auto=create -Xmx1g"'),
        ):
            with self.subTest(path=path):
                self.assertBlocks(changed(path, [old], [new]))

    def test_shared_settings_ask_for_a_review(self):
        for path, new in (
            ("src/main/resources/application.yml", "      ddl-auto: create-drop"),
            ("src/main/resources/application.yml", "      ddl-auto: ${DDL_AUTO:create}"),
            ("src/main/resources/persistence.xml", '<property name="hibernate.hbm2ddl.auto" value="create"/>'),
            ("src/main/resources/hibernate.cfg.xml", '<property name="hibernate.hbm2ddl.auto">create</property>'),
            ("src/main/java/app/Db.java", '        p.put("hibernate.hbm2ddl.auto", "create");'),
            ("src/main/java/com/example/demo/Db.java", '        p.put("hibernate.hbm2ddl.auto", "create");'),
            ("src/main/java/it/acme/live/Db.java", '        p.put(AvailableSettings.HBM2DDL_AUTO, "create");'),
        ):
            with self.subTest(new=new):
                self.assertAsks(changed(path, ["x: 1"], [new]))

    def test_the_profile_of_the_yaml_document_counts(self):
        doc = [" spring:", "   config:", "     activate:", "       on-profile: {}", "   jpa:", "     hibernate:",
               "-      ddl-auto: validate", "+      ddl-auto: create"]
        path = "src/main/resources/application.yml"
        other = [" spring:", "   config:", "     activate:", "       on-profile: dev", " ---"]
        fill = lambda p: [l.format(p) for l in doc]     # noqa: E731
        self.assertEqual(find(hunk(path, *fill("dev")), self.RULE), [])
        self.assertBlocks(hunk(path, *fill("prod")))
        self.assertBlocks(hunk(path, *other, *fill("prod")))        # a dev document above does not excuse it

    def test_a_profile_that_excludes_production_does_not_block(self):
        for p in ("non-prod", '"!(prod | staging)"', "default  # never use in prod"):
            with self.subTest(profile=p):
                self.assertAsks(hunk("src/main/resources/application.yml", " spring:", f"       on-profile: {p}",
                                     "+      ddl-auto: create"))

    def test_kubernetes_name_value_pair(self):
        self.assertBlocks(hunk("k8s/prod/app.yaml", " - name: SPRING_JPA_HIBERNATE_DDL_AUTO", "-  value: validate",
                               "+  value: create-drop"))

    def test_benign(self):
        for path, new in (
            ("src/main/resources/application-prod.yml", "      ddl-auto: validate"),
            ("src/main/resources/application-prod.yml", "      ddl-auto: update"),
            ("src/main/resources/application-prod.yml", "      # ddl-auto: create would wipe the data"),
            ("src/main/resources/application-dev.yml", "      ddl-auto: create"),
            ("src/main/resources/application-local.properties", "spring.jpa.hibernate.ddl-auto=create-drop"),
            ("src/test/resources/application.yml", "      ddl-auto: create-drop"),
            ("src/main/resources/application.properties", "%dev.quarkus.hibernate-orm.database.generation=drop-and-create"),
            ("docs/setup.md", "ddl-auto: create"),
            ("docker-compose.yml", "      SPRING_JPA_HIBERNATE_DDL_AUTO: create"),
            ("src/main/resources/application-prod.xml", "  hbm2ddl.auto=create"),
            ("src/main/java/app/prod/Guard.java", '    throw new IllegalStateException("do not set ddl-auto=create");'),
            ("src/main/java/app/Db.java", "        // hbm2ddl.auto=create is for tests"),
            ("src/main/resources/application.yml", "      ddl-auto: ${DDL_AUTO:validate}"),
        ):
            with self.subTest(path=path, new=new):
                self.assertEqual(find(changed(path, ["x: 1"], [new]), self.RULE), [])

    def test_in_memory_database_and_removal(self):
        path = "src/main/resources/application.yml"
        self.assertEqual(find(hunk(path, "     url: jdbc:h2:mem:demo", "+    ddl-auto: create"), self.RULE), [])
        self.assertEqual(find(changed(path, ["ddl-auto: create"], ["ddl-auto: validate"]), self.RULE), [])


class ElidedCodeTests(unittest.TestCase):
    RULE = "AI-ELIDED-CODE"
    GONE = ["-  if (!order.items.length) throw new Error('empty');", "-  if (order.total < 0) throw new Error('total');",
            "-  const stock = await reserve(order.items);"]

    def test_code_replaced_by_the_comment_blocks(self):
        for path, comment in (
            ("src/order.ts", "  // ... rest of the code ..."),
            ("src/order.js", "  // ... keep existing code (user authentication)"),
            ("src/order.ts", "  // ... existing code ... (unchanged)"),
            ("src/order.ts", "  // … rest unchanged"),
            ("src/order.ts", "  // ... existing state and effects ..."),
            ("src/order.ts", "  // ... [previous code remains] ..."),
            ("src/order.ts", "  // ... same as before ..."),
            ("src/Order.java", "  /* ... existing code ... */"),
            ("src/View.tsx", "  {/* ... remaining fields ... */}"),
            ("app/order.py", "  # ... rest of the implementation unchanged ..."),
        ):
            with self.subTest(comment=comment):
                d = hunk(path, " function save(order) {", *self.GONE, "+" + comment, "   audit(order);", " }")
                got = find(d, self.RULE)
                self.assertTrue(got and got[0].blocking, got)
                self.assertIn("3 lines", got[0].message)
                self.assertEqual(rules(d)[1].decision.value, "fail")

    def test_a_blank_line_between_does_not_hide_it(self):
        d = hunk("src/order.ts", *self.GONE, " ", "+  // ... existing code ...", " done();")
        self.assertTrue(find(d, self.RULE)[0].blocking)

    def test_without_the_dots_it_asks(self):
        d = hunk("src/order.ts", *self.GONE, "+  // existing validation remains the same", " done();")
        self.assertEqual([(f.severity.value, f.blocking) for f in find(d, self.RULE)], [("high", False)])

    def test_an_accurate_comment_over_new_code(self):
        d = hunk("src/app.js", "-app.get('/v1/users', v1.users);", "-app.get('/v1/orders', v1.orders);",
                 "+// Existing routes remain unchanged.", "+app.use('/v1', v1Router);")
        self.assertEqual(find(d, self.RULE), [])

    def test_a_prompt_that_teaches_the_marker_is_text(self):
        gone = ["-Return the whole file.", "-Do not add commentary."]
        for path, lines in (
            ("app/prompt.py", [" Reply with a diff.", *gone, "+# ... existing code ...", ' """']),
            ("app/prompt.py", ['+PROMPT = """', "-call(a)", "-call(b)", "+# ... existing code ...", '+"""']),
            ("src/prompt.ts", [" const p = `", "-call(a);", "-call(b);", "+// ... existing code ...", " `;"]),
        ):
            with self.subTest(path=path, lines=lines):
                self.assertEqual(find(hunk(path, *lines), self.RULE), [])

    def test_nothing_deleted_is_a_note(self):
        got = find(added("src/order.ts", "export function save() {", "  // ... existing code ...", "}"), self.RULE)
        self.assertEqual([(f.severity.value, f.blocking) for f in got], [("medium", False)])

    def test_code_moved_within_the_file_is_not_lost(self):
        d = hunk("src/order.ts", *self.GONE, "+  // ... existing code ...", " other();",
                 *("+" + l[1:] for l in self.GONE))
        self.assertFalse(find(d, self.RULE)[0].blocking)

    def test_ordinary_comments(self):
        for c in ("// existing code relies on this order", "// other methods", "// existing rows stay unchanged",
                  "// The rest of the code assumes UTC", "# remaining imports", "// other checks",
                  "// keep the existing validation, callers depend on it", "// previous config is used as a fallback",
                  "// all tests here need a database",
                  "// ... existing rows are deleted first", "// remaining props...", "// ...rest", "// ...otherProps", "// See the rest of the file for the retry logic."):
            with self.subTest(comment=c):
                d = hunk("src/order.ts", *self.GONE, "+  " + c, " done();")
                self.assertEqual(find(d, self.RULE), [])

    def test_text_in_a_string_is_not_a_comment(self):
        d = hunk("src/prompt.ts", *self.GONE, '+  const hint = "// ... existing code ...";')
        self.assertEqual(find(d, self.RULE), [])


class UnusedImportTests(unittest.TestCase):
    RULE = "AI-UNUSED-IMPORT"

    def test_imports_that_are_there_on_purpose(self):
        for path, line in (("app/a.py", "from __future__ import annotations"), ("app/a.py", "import plugin  # noqa: F401"),
                           ("app/a.py", "import os  # paths"), ("app/__init__.py", "from .core import run")):
            with self.subTest(line=line):
                self.assertEqual(find(added(path, line, "", "ROOT = os.sep"), self.RULE), [])

    def test_unused_import_is_still_reported(self):
        got = find(added("app/a.py", "import json  # parsing", "", "X = 1"), self.RULE)
        self.assertEqual([f.message for f in got], ["Unused import `json`."])


class GoLockTests(unittest.TestCase):
    RULE = "QUAL-GO-LOCK-HELD"

    def fires(self, *body, head="func (s *Store) Put(k string) error {"):
        got = find(added("store/store.go", "package store", "", head, *("\t" + l for l in body), "}"), self.RULE)
        self.assertFalse(any(f.blocking for f in got))
        return len(got)

    def test_early_return(self):
        self.assertEqual(self.fires("s.mu.Lock()", "if k == \"\" {", "\treturn errEmpty", "}", "s.n++", "s.mu.Unlock()",
                                    "return nil"), 1)
        self.assertEqual(self.fires("s.mu.RLock()", "v, err := s.read(k)", "if err != nil {", "\treturn err", "}",
                                    "s.mu.RUnlock()", "return use(v)"), 1)

    def test_names_that_only_contain_lock(self):
        for name in ("GetBlock", "BlockByHash", "ClockSkew", "IsLocked", "BeginningOffset"):
            with self.subTest(name):
                self.assertEqual(self.fires("s.mu.Lock()", "if s.closed {", "\treturn s.wrap(errClosed)", "}",
                                            "s.releaseBuffers()", "s.mu.Unlock()", "return nil",
                                            head=f"func (s *Store) {name}() error {{"), 1)

    def test_one_branch_unlocks_and_the_next_does_not(self):
        self.assertEqual(self.fires("s.Lock()", "if s.closed {", "\ts.Unlock()", "\treturn errClosed", "}",
                                    "if k == \"\" {", "\treturn errEmpty", "}", "s.Unlock()", "return nil"), 1)

    def test_unlocking_a_different_mutex_does_not_count(self):
        self.assertEqual(self.fires("s.mu.Lock()", "if k == \"\" {", "\ts.other.Unlock()", "\treturn errEmpty", "}",
                                    "s.mu.Unlock()", "return nil"), 0)      # "unlock" in the branch: can't tell
        self.assertEqual(self.fires("s.other.Unlock()", "s.mu.Lock()", "if k == \"\" {", "\treturn errEmpty", "}",
                                    "s.mu.Unlock()", "return nil"), 1)

    def test_removed_defer(self):
        d = hunk("store/store.go", " func (s *Store) Get(k string) (string, error) {", " \ts.mu.Lock()",
                 "-\tdefer s.mu.Unlock()", " \tv, ok := s.m[k]", " \tif !ok {", ' \t\treturn "", errMissing', " \t}",
                 "+\ts.mu.Unlock()", " \treturn v, nil", " }")
        self.assertEqual([f.line for f in find(d, self.RULE)], [5])

    def test_correct_code(self):
        ok = {
            "defer": ["s.mu.Lock()", "defer s.mu.Unlock()", "if k == \"\" {", "\treturn errEmpty", "}", "return nil"],
            "defer in a closure": ["s.mu.Lock()", "defer func() {", "\ts.mu.Unlock()", "}()", "return nil"],
            "every branch": ["s.mu.Lock()", "if k == \"\" {", "\ts.mu.Unlock()", "\treturn errEmpty", "}",
                             "s.mu.Unlock()", "return nil"],
            "if and else": ["s.mu.RLock()", "if v := s.m[k]; v != nil {", "\ts.mu.RUnlock()", "\tif v.ok {", "\t\treturn nil",
                            "\t}", "} else {", "\ts.mu.RUnlock()", "}", "return errMissing"],
            "callback": ["s.mu.Lock()", "s.m.Range(func(k, v interface{}) bool {", "\treturn true", "})", "s.mu.Unlock()",
                         "return nil"],
            "relock for the caller": ["s.mu.Unlock()", "err := s.sync()", "s.mu.Lock()", "if err != nil {",
                                      "\treturn err", "}", "return nil"],
            "relock under a defer": ["s.mu.Lock()", "defer s.mu.Unlock()", "s.mu.Unlock()", "err := s.sync()",
                                     "s.mu.Lock()", "return err"],
            "a tail call that releases": ["s.mu.Lock()", "if s.closed {", "\ts.mu.Unlock()", "\treturn errClosed", "}",
                                          "return s.handle(k)"],
            "a method that releases, deferred": ["s.mu.Lock()", "defer s.done()", "return nil"],
            "handed over": ["s.mu.Lock()", "return s.mu.Unlock"],
            "helper": ["s.mu.Lock()", "if k == \"\" {", "\treturn s.unlockAndFail()", "}", "s.mu.Unlock()", "return nil"],
        }
        for name, body in ok.items():
            with self.subTest(name):
                self.assertEqual(self.fires(*body), 0)
        self.assertEqual(self.fires("s.mu.Lock()", "return nil", head="func (s *Store) lockAll() error {"), 0)

    def test_old_leaks_and_tests_are_left_alone(self):
        d = hunk("store/store.go", " func (s *Store) Put() error {", " \ts.mu.Lock()", " \tif s.closed {",
                 " \t\treturn errClosed", " \t}", "+\ts.n++", " \ts.mu.Unlock()", " \treturn nil", " }")
        self.assertEqual(find(d, self.RULE), [])
        d = added("store/store_test.go", "package store", "func help() int {", "\tmu.Lock()", "\treturn 1", "}")
        self.assertEqual(find(d, self.RULE), [])


if __name__ == "__main__":
    unittest.main()
