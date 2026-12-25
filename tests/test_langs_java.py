"""The Java and Kotlin language pack. Every rule has cases it must report and close look-alikes it must not."""
import os
import sys
import time
import unittest

from diffverdict.langs import _rules, java

sys.path.insert(0, os.path.dirname(__file__))
from test_langs_csharp import change, findings, new_file  # noqa: E402

T = "src/test/java/shop/OrderServiceTest.java"
KT = "src/main/kotlin/shop/OrderService.kt"


class Base(unittest.TestCase):
    RULE = ""
    PATH = "src/main/java/shop/OrderService.java"

    def rules(self, code, path=None, diff=new_file):
        return [f.rule for f in findings(diff(code, path or self.PATH))]

    def fires(self, code, **kw):
        self.assertIn(self.RULE, self.rules(code, **kw), code)

    def quiet(self, code, **kw):
        self.assertNotIn(self.RULE, self.rules(code, **kw), code)


def method(body: str, head: str = "public void run()", above: str = "") -> str:
    lines = [f"    {above}"] * bool(above) + [f"    {head} {{"] + ["        " + l for l in body.strip("\n").split("\n")]
    return "package shop;\n\npublic class OrderService {\n" + "\n".join(lines) + "\n    }\n}"


def catch(clause: str, body: str, tried: str = "load(path);") -> str:
    return method(f"try {{\n    {tried}\n}} catch ({clause}) {{\n    {body}\n}}\nnext();")


class EmptyCatch(Base):
    RULE = "QUAL-JAVA-EMPTY-CATCH"

    def test_fires(self):
        for code in (catch("Exception e", ""), catch("final Throwable t", ""), catch("IOException | RuntimeException e", ""),
                     method("try { load(); } catch (Exception e) {}")):
            self.fires(code)
        self.fires("class A {\n    fun run() {\n        try { load() } catch (e: Exception) { }\n    }\n}", path=KT)

    def test_a_decision_is_left_alone(self):
        for code in (catch("NumberFormatException e", ""), catch("Exception ignored", ""),
                     catch("Exception e", "// the cache is optional"), catch("Exception e", "log.warn(\"x\", e);"),
                     catch("Exception e", "", tried="in.close();")):
            self.quiet(code)
        self.quiet("class A {\n    fun run() {\n        try { load() } catch (_: Exception) { }\n    }\n}", path=KT)
        self.quiet(catch("Exception e", ""), path=T)


class Interrupt(Base):
    RULE = "QUAL-JAVA-INTERRUPT"

    def test_fires(self):
        for body in ("", 'log.warn("interrupted", e);', 'log.warn(\n        "interrupted {}",\n        name);',
                     "e.printStackTrace();"):
            self.fires(catch("InterruptedException e", body, tried="Thread.sleep(100);"))
        self.fires(catch("InterruptedException | ExecutionException e", 'log.error("x", e);', tried="f.get();"))

    def test_handled(self):
        for body in ("Thread.currentThread().interrupt();", "throw new IllegalStateException(e);", "return;",
                     "running = false;", 'log.info("stop");\n    break;', "// only woken up early"):
            self.quiet(catch("InterruptedException e", body, tried="Thread.sleep(100);"))
        self.quiet(catch("IOException e", 'log.warn("x", e);'))


class LostCause(Base):
    RULE = "QUAL-JAVA-LOST-CAUSE"

    def test_fires(self):
        self.fires(catch("IOException e", 'throw new StoreException("read failed");'))
        self.fires(catch("Exception e", 'throw new StoreException("read failed: " + e.getMessage());'))
        self.fires("class A {\n    fun run() {\n        try { load() } catch (e: IOException) {\n"
                   '            throw StoreException("failed: ${e.message}")\n        }\n    }\n}', path=KT)

    def test_kept_logged_or_meant_for_the_caller(self):
        for clause, body in (("IOException e", 'throw new StoreException("read failed", e);'),
                             ("IOException e", 'log.error("read failed", e);\n    throw new StoreException("x");'),
                             ("Exception e", 'throw new BadRequestException("date must be yyyy-MM-dd");'),
                             ("NumberFormatException e", 'throw new StoreException("not a number");'),
                             ("IOException e", '// the path is secret\n    throw new StoreException("x");')):
            self.quiet(catch(clause, body))


class LogException(Base):
    RULE = "QUAL-JAVA-LOG-EXCEPTION"

    def test_fires(self):
        self.fires(catch("Exception e", 'log.error("failed: {}", e.getMessage());'))
        self.fires(catch("IOException e", "e.printStackTrace();"))

    def test_quiet(self):
        for body in ('log.error("failed: {}", e.getMessage(), e);', 'log.warn("optional: {}", e.getMessage());',
                     'System.err.println("bad input");\n    e.printStackTrace();\n    System.exit(2);'):
            self.quiet(catch("Exception e", body))
        self.quiet(catch("ConfigException e", 'log.error("bad config: {}", e.getMessage());'))
        self.quiet(catch("IOException e", "e.printStackTrace();"), path=T)


class LogArgs(Base):
    RULE = "QUAL-JAVA-LOG-ARGS"

    def test_fires(self):
        self.fires(method('log.info("[{}] closing, state {}", state);'))
        self.fires(method('LOGGER.error(\n    "no table {}, skip {}",\n    event.table(a, b));'))
        self.fires(method('log.warn("no template {}");'))

    def test_quiet(self):
        for call in ('log.info("[{}] closing, state {}", topic, state);', 'log.error("failed for {}", id, e);',
                     'log.info("{} {}", new Object[]{a, b});', 'log.info("{} {}", args);', 'log.info("done");',
                     'log.info("{} " + suffix);', 'log.info("{} {}", () -> a, () -> b);', 'report.info("{} {}", a);'):
            self.quiet(method(call))


class EqualsHashCode(Base):
    RULE = "QUAL-JAVA-EQUALS-HASHCODE"
    EQ = "@Override\npublic boolean equals(Object o) {\n    return o instanceof Key k && k.id == id;\n}"

    def test_fires(self):
        self.fires("public class Key {\n" + self.EQ + "\n}")
        self.fires("class Key(val id: Int) {\n    override fun equals(other: Any?) = other is Key && other.id == id\n}", path=KT)

    def test_quiet(self):
        self.quiet("public class Key {\n" + self.EQ + "\n@Override public int hashCode() { return id; }\n}")
        self.quiet("public class Key extends Base {\n" + self.EQ + "\n}")
        self.quiet("public record Key(int id) {\n" + self.EQ + "\n}")

    def test_an_edited_file_does_not_show_the_whole_class(self):
        self.quiet(" public class Key {\n" + "\n".join("+" + l for l in self.EQ.split("\n")) + "\n }", diff=change)


class SpringProxy(Base):
    RULE = "QUAL-JAVA-SPRING-PROXY"
    CLASS = ("package shop;\nimport org.springframework.stereotype.Service;\n@Service\npublic class Orders {\n"
             "    public void importAll(List<Row> rows) {\n        %s\n    }\n\n    @Transactional\n"
             "    public void saveAll(List<Row> rows) {\n        repo.saveAll(rows);\n    }\n}")

    def test_private_method(self):
        self.fires(method("repo.save(x);", "private void save(Order x)", "@Transactional"))
        self.fires(method("mail.send(x);", "private void send(Order x)", '@Async("mail")'))
        self.quiet(method("repo.save(x);", "public void save(Order x)", "@Transactional"))
        self.quiet(method("repo.save(x);", "private void save(Order x)", "@Nullable"))

    def test_an_old_annotation_is_not_reported_again(self):
        self.quiet(" @Transactional\n private void save(Order x) {\n+    audit(x);\n     repo.save(x);\n }", diff=change)

    def test_call_on_the_same_object(self):
        self.fires(self.CLASS % "saveAll(rows);")
        self.fires(self.CLASS % "this.saveAll(rows);")
        self.quiet(self.CLASS % "repo.saveAll(rows);")

    def test_the_caller_already_has_a_transaction(self):
        self.quiet((self.CLASS % "saveAll(rows);").replace("    public void importAll", "    @Transactional\n"
                                                           "    public void importAll"))
        self.quiet((self.CLASS % "saveAll(rows);").replace("@Service\n", "@Service\n@Transactional\n"))

    def test_other_frameworks_weave_the_class(self):
        self.quiet((self.CLASS % "saveAll(rows);").replace("import org", "import io.micronaut.cache.X;\nimport org"))


def test_class(body: str, name: str = "savesTheQueue", imports: str = "import org.junit.jupiter.api.Test;") -> str:
    return (f"package shop;\n{imports}\n\nclass OrderServiceTest {{\n    @Test\n    void {name}() {{\n" +
            "\n".join("        " + l for l in body.split("\n")) + "\n    }\n}")


class CannotFail(Base):
    RULE = "TEST-JAVA-CANNOT-FAIL"
    PATH = T

    def test_same_value_twice(self):
        self.fires(test_class("assertEquals(queue.getName(), queue.getName());"))
        self.fires(test_class("assertThat(feature.key).isEqualTo(feature.key);"))
        self.quiet(test_class("assertEquals(queue.getName(), saved.getName());"))
        self.quiet(test_class("assertSame(service.mcp(), service.mcp());"))
        self.quiet(test_class("assertEquals(form, form);"))
        self.quiet(test_class("assertEquals(a.key(), a.key());", name="keyIsStable"))

    def test_nothing_after_assert_that(self):
        self.fires(test_class("assertThat(result.isSuccess());"))
        for line in ("assertThat(result.isSuccess()).isTrue();", "assertThat(total, is(3));",
                     "assertThat(result)\n    .isNotNull();"):
            self.quiet(test_class(line))

    def test_the_failure_is_caught(self):
        code = "try {\n    open(null);\n    fail(\"must reject\");\n} catch (%s) {\n    %s\n}"
        self.fires(test_class(code % ("Throwable t", 'log.info("expected", t);')))
        self.quiet(test_class(code % ("Exception e", "")))
        self.quiet(test_class(code % ("Throwable t", "assertTrue(t instanceof IOException);")))
        self.quiet(test_class(code % ("Throwable t", "failure = t;")))
        self.quiet(test_class("try {\n    assertEquals(1, x.size());\n    return;\n} catch (AssertionError e) {\n}"))


class Swapped(Base):
    RULE = "TEST-JAVA-SWAPPED"
    PATH = T

    def test_fires_once_per_file(self):
        code = test_class('assertEquals(list.size(), 2);\nassertEquals(order.getName(), "x");')
        self.assertEqual(self.rules(code).count(self.RULE), 1)

    def test_quiet(self):
        for line in ("assertEquals(2, list.size());", "assertEquals(expectedSize, 2);", "assertEquals(2, 3);",
                     "assertEquals(a.size(), b.size());", "assertEquals(MAX, 2);"):
            self.quiet(test_class(line))
        self.quiet(test_class("assertEquals(list.size(), 2);", imports="import org.testng.annotations.Test;"))


class MigrationEdited(Base):
    RULE = "RISK-JAVA-MIGRATION-EDITED"
    PATH = "src/main/resources/db/migration/V3__create_orders.sql"
    EDIT = " CREATE TABLE orders (\n   id BIGINT PRIMARY KEY,\n+  status VARCHAR(20),\n   total NUMERIC\n );"

    def test_an_edited_one(self):
        self.fires(self.EDIT, diff=change)
        two = change(self.EDIT, "db/h2/V3__a.sql") + change(self.EDIT, "db/mysql/V3__a.sql")
        hits = [f for f in findings(two) if f.rule == self.RULE]
        self.assertEqual(len(hits), 1)
        self.assertIn("(and 1 more)", hits[0].message)

    def test_a_new_or_repeatable_one(self):
        self.quiet("ALTER TABLE orders ADD status VARCHAR(20);", path="db/migration/V4__add_status.sql")
        self.quiet(self.EDIT, diff=change, path="db/migration/R__order_view.sql")
        self.quiet(self.EDIT, diff=change, path="src/test/resources/db/V3__create_orders.sql")

    def test_renamed(self):
        diff = "diff --git a/{0} b/{1}\nsimilarity index 100%\nrename from {0}\nrename to {1}\n"
        rules = lambda a, b: [f.rule for f in findings(diff.format(a, b))]      # noqa: E731
        self.assertIn(self.RULE, rules("db/V3__a.sql", "db/V4__a.sql"))
        self.assertNotIn(self.RULE, rules("db/h2/V3__a.sql", "db/V3__a.sql"))


class RouteRemoved(Base):
    RULE = "RISK-JAVA-ROUTE-REMOVED"
    PATH = "src/main/java/shop/OrderController.java"

    def test_fires(self):
        self.fires('-@RequestMapping("/orders")\n+@RequestMapping("/api/orders")\n public class OrderController {', diff=change)
        self.fires('-    @GetMapping(value = "/{id}/lines", produces = "text/csv")\n-    public String lines() {\n-    }',
                   diff=change)

    def test_same_url_for_the_client(self):
        for body in ('-    @GetMapping("/{id}")\n+    @GetMapping("/{orderId}")',
                     '-    @GetMapping("/orders")\n+    @GetMapping(value = {"/orders", "/v2/orders"})',
                     '-    @RequestMapping(value = "/x", method = RequestMethod.GET)\n+    @GetMapping("/x")',
                     '-    @GetMapping("/orders/{id}")\n+@RequestMapping("/orders")\n+    @GetMapping("/{id}")',
                     '-    @GetMapping(value = "/x", produces = "text/csv")\n+    @GetMapping("/x")'):
            self.quiet(body, diff=change)

    def test_a_client_is_not_an_endpoint(self):
        self.quiet('-    @PostMapping("/stock")\n+    @PostMapping("/v2/stock")', diff=change,
                   path="src/main/java/shop/StockClient.java")


class ParamMismatch(Base):
    RULE = "DOC-JAVA-PARAM-MISMATCH"

    def test_fires(self):
        self.fires("     /**\n      * Loads a user.\n      * @param id the user id\n      */\n     @Nullable\n"
                   "-    public User load(long id) {\n+    public User load(String email) {", diff=change)
        self.fires("/**\n * @param path the file\n */\nfun share(context: Context, uri: Uri) {\n}", path=KT)

    def test_quiet(self):
        doc = "/**\n * @param <T> the type\n * @param id the user id\n */\n"
        self.quiet("class A {\n" + doc + "public <T> T load(\n        @Name(\"id\") final long id,\n        Class<T> type) {\n}\n}")
        self.quiet("/**\n * @param T the type\n * @param id the id\n */\nfun <T> load(id: Long): T {\n}", path=KT)
        self.quiet("/**\n * @param id the id\n */\npublic record User(long id, String email) {\n}")

    def test_an_old_mistake_is_not_reported(self):
        self.quiet("     /**\n      * @param id the user id\n      */\n     public User load(String email) {\n"
                   "+        audit(email);\n         return find(email);", diff=change)


class Reading(Base):
    RULE = "QUAL-JAVA-EMPTY-CATCH"

    def test_text_blocks_are_data(self):
        self.quiet(method('String sample = """\n    try { x(); } catch (Exception e) { }\n    """;'))
        self.fires(method('String sample = """\n    {{{ \n    """;\ntry { x(); } catch (Exception e) { }'))

    def test_comments_strings_and_moved_code_are_skipped(self):
        self.quiet(method('// try { x(); } catch (Exception e) { }\nlog("catch (Exception e) { }");'))

    def test_long_lines_do_not_stall(self):
        for part in ("@A(", "a.b", "foo ", "x(", "assertEquals(a.b", '"\\" ', "@param ", "catch (A | ", "List<A, "):
            code = "import org.junit.Test;\nclass A {\n" + part * 4000 + "\n@GetMapping(" + part * 4000 + "\n}"
            for path in (self.PATH, T, KT):
                start = time.time()
                self.rules(code, path=path)
                self.assertLess(time.time() - start, 5, (part, path))

    def test_registered_with_a_fix(self):
        ids = {r.id for r in _rules()}
        for r in java.RULES:
            self.assertIn(r.id, ids)
            self.assertTrue(r.suggestion, r.id)


if __name__ == "__main__":
    unittest.main()
