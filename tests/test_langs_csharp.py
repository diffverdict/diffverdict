"""The C# language pack, and the generic quality rules as they read C# (and other 4-space or tabbed code)."""
import unittest

from diffverdict import context as ctx
from diffverdict.engine import ReviewEngine


def new_file(code: str, path: str) -> str:
    lines = code.strip("\n").split("\n")
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines))


def change(body: str, path: str) -> str:
    """A hunk written with its own +/-/space markers."""
    lines = body.strip("\n").split("\n")
    old = sum(not l.startswith("+") for l in lines)
    new = sum(not l.startswith("-") for l in lines)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -10,{old} +10,{new} @@\n" + "\n".join(lines) + "\n"


def findings(diff: str):
    return ReviewEngine().review_diff(diff, title="feat: x", description="Because #1 needs it.").findings


class Base(unittest.TestCase):
    def rules(self, code, path="src/Shop/OrderService.cs", diff=new_file):
        return [f.rule for f in findings(diff(code, path))]

    def fires(self, rule, code, **kw):
        self.assertIn(rule, self.rules(code, **kw))

    def quiet(self, rule, code, **kw):
        self.assertNotIn(rule, self.rules(code, **kw))


def in_method(body: str, head: str = "public async Task RunAsync(CancellationToken ct)") -> str:
    return "public class A\n{\n    " + head + "\n    {\n" + \
        "\n".join("        " + l for l in body.strip("\n").split("\n")) + "\n    }\n}"


T = "tests/Shop.Tests/OrderServiceTests.cs"


class ExceptionRules(Base):
    def test_empty_catch_all(self):
        for body in ("try { Go(ct); } catch { }", "try\n{\n    Go(ct);\n}\ncatch\n{\n}",
                     "try\n{\n    Go(ct);\n}\ncatch (Exception)\n{\n}", "try { Go(ct); }\ncatch (Exception ex) { }"):
            self.fires("QUAL-CS-EMPTY-CATCH", in_method(body))

    def test_empty_catch_of_an_expected_type_or_with_a_reason(self):
        for body in ("try { Go(ct); } catch (OperationCanceledException) { }",
                     "try\n{\n    Go(ct);\n}\ncatch\n{\n    // best effort: the file may be locked\n}",
                     "try { Go(ct); } catch (Exception ex) when (ex is IOException) { }",
                     "try\n{\n    Go(ct);\n}\ncatch (Exception ex)\n{\n    _logger.LogError(ex, \"x\");\n}"):
            self.quiet("QUAL-CS-EMPTY-CATCH", in_method(body))

    def test_swallowed_into_a_value(self):
        code = "try\n{\n    return Load(ct);\n}\ncatch%s\n{\n    %s\n}"
        self.fires("QUAL-CS-SWALLOW", in_method(code % ("", "return [];")))
        self.fires("QUAL-CS-SWALLOW", in_method(code % (" (Exception)", "return null;")))
        self.quiet("QUAL-CS-SWALLOW", in_method(code % (" (JsonException)", "return null;")))
        self.quiet("QUAL-CS-SWALLOW", in_method(code % ("", "Log.Warn(\"no\");\n    return null;")))
        self.quiet("QUAL-CS-SWALLOW", in_method(code % ("", "return false;"), "private bool TryLoad(CancellationToken ct)"))

    def test_the_swallowed_message_shows_the_value(self):
        diff = new_file(in_method('try { return Load(ct); }\ncatch { return "none"; }'), "src/A.cs")
        self.assertIn('return "none";', next(f.message for f in findings(diff) if f.rule == "QUAL-CS-SWALLOW"))

    def test_throw_ex(self):
        self.fires("QUAL-CS-THROW-EX", in_method("try { Go(ct); }\ncatch (Exception ex)\n{\n    Clean();\n    throw ex;\n}"))
        self.quiet("QUAL-CS-THROW-EX", in_method("try { Go(ct); }\ncatch (Exception ex)\n{\n    Clean();\n    throw;\n}"))
        self.quiet("QUAL-CS-THROW-EX", in_method("var ex = Build(ct);\nthrow ex;"))
        self.quiet("QUAL-CS-THROW-EX", in_method("try { Go(ct); }\ncatch (Exception ex)\n{\n    ex = Unwrap(ex);\n"
                                                 "    throw ex;\n}"))

    def test_logging_only_the_message(self):
        code = "try { Go(ct); }\ncatch (Exception ex)\n{\n    %s\n}"
        self.fires("QUAL-CS-LOG-EXCEPTION", in_method(code % 'Logger.LogError($"failed: {ex.Message}");'))
        self.quiet("QUAL-CS-LOG-EXCEPTION", in_method(code % 'Logger.LogError($"failed: {ex.Message}", ex);'))
        self.quiet("QUAL-CS-LOG-EXCEPTION", in_method(code % '_logger.LogError(ex, "failed: {M}", ex.Message);'))


class AsyncRules(Base):
    def test_async_void(self):
        self.fires("QUAL-CS-ASYNC-VOID", in_method("await Go();", "private async void Refresh()"))
        for head in ("private async void Save_Click(object sender, RoutedEventArgs e)", "protected override async void OnStart()",
                     "private async Task Refresh()", "private async void Refresh(object? sender, EventArgs e)"):
            self.quiet("QUAL-CS-ASYNC-VOID", in_method("await Go();", head))

    def test_blocking_in_async_code(self):
        self.fires("QUAL-CS-SYNC-OVER-ASYNC", in_method("await Go(ct);\nvar x = LoadAsync(ct).Result;"))
        self.fires("QUAL-CS-SYNC-OVER-ASYNC", in_method("await Go(ct);\nLoadAsync(ct).GetAwaiter().GetResult();"))
        self.quiet("QUAL-CS-SYNC-OVER-ASYNC", in_method("var x = (await LoadAsync(ct)).Result;"))
        self.quiet("QUAL-CS-SYNC-OVER-ASYNC", in_method("var x = await Task.Run(() => response.Result, ct);"))
        self.quiet("QUAL-CS-SYNC-OVER-ASYNC", in_method("LoadAsync().GetAwaiter().GetResult();", "public void Main()"))

    def test_not_awaited(self):
        self.fires("QUAL-CS-NOT-AWAITED", in_method("await Go(ct);\n_mail.SendAsync(order);"))
        for body in ("await Go(ct);\n_ = _mail.SendAsync(order);", "await Task.WhenAll(\n    SendAsync(a),\n    SendAsync(b));",
                     "var t =\n    SendAsync(order);\nawait t;", "return await SendAsync(order);"):
            self.quiet("QUAL-CS-NOT-AWAITED", in_method(body))

    def test_token(self):
        self.fires("QUAL-CS-TOKEN-DROPPED", in_method("await _db.SaveChangesAsync();"))
        self.fires("QUAL-CS-TOKEN-DROPPED", in_method("await A(ct);\nawait _db.SaveChangesAsync(CancellationToken.None);"))
        self.quiet("QUAL-CS-TOKEN-DROPPED", in_method("await _db.SaveChangesAsync(ct);"))
        self.quiet("QUAL-CS-TOKEN-DROPPED", in_method("await _db.SaveChangesAsync();", "public async Task RunAsync()"))
        self.quiet("QUAL-CS-TOKEN-DROPPED",
                   in_method("await Go();", "public override async Task RunAsync(CancellationToken ct)"))

    def test_task_returned_out_of_a_using(self):
        body = "using var stream = File.OpenRead(p);\nreturn stream.ReadAsync(buffer);"
        self.fires("QUAL-CS-DISPOSED-EARLY", in_method(body, "public ValueTask<int> Read(string p)"))
        self.quiet("QUAL-CS-DISPOSED-EARLY",
                   in_method(body.replace("return ", "return await "), "public async Task<int> Read(string p)"))
        self.quiet("QUAL-CS-DISPOSED-EARLY",
                   in_method("using var scope = Begin();\nreturn _store.ReadAsync(p);", "public Task<int> Read(string p)"))


class ResourceRules(Base):
    def test_http_client_per_call(self):
        self.fires("QUAL-CS-HTTPCLIENT", in_method("using (var client = new HttpClient())\n{\n}"))
        self.quiet("QUAL-CS-HTTPCLIENT", "class A\n{\n    static readonly HttpClient C = new HttpClient();\n}")
        self.quiet("QUAL-CS-HTTPCLIENT", in_method("using var client = new HttpClient(handler, false);"))
        self.quiet("QUAL-CS-HTTPCLIENT", in_method("using var client = new HttpClient();"), path="samples/Get/Program.cs")

    def test_handle_never_disposed(self):
        self.fires("QUAL-CS-NOT-DISPOSED", in_method("var s = File.OpenRead(p);\nvar n = s.Length;"))
        for body in ("using var s = File.OpenRead(p);\nvar n = s.Length;", "var s = File.OpenRead(p);\nreturn s;",
                     "var s = File.OpenRead(p);\nParse(s);", "var s = File.OpenRead(p);\ns.Dispose();",
                     "var s = File.OpenRead(p);\n_stream = s;"):
            self.quiet("QUAL-CS-NOT-DISPOSED", in_method(body))

    def test_structured_logging(self):
        self.fires("QUAL-CS-LOG-TEMPLATE", in_method('_logger.LogInformation($"Loaded {count}");'))
        self.fires("QUAL-CS-LOG-TEMPLATE", in_method('_logger.LogError(ex, $"Loaded {count}");'))
        self.quiet("QUAL-CS-LOG-TEMPLATE", in_method('_logger.LogInformation("Loaded {Count}", count);'))
        self.quiet("QUAL-CS-LOG-TEMPLATE", in_method('Logger.LogError($"Loaded {count}");'))     # not an ILogger

    def test_lock_target(self):
        for t in ("this", "typeof(A)", '"key"'):
            self.fires("QUAL-CS-LOCK-TARGET", in_method(f"lock ({t})\n{{\n}}"))
        self.quiet("QUAL-CS-LOCK-TARGET", in_method("lock (_gate)\n{\n}\nlock (this._gate)\n{\n}"))

    def test_local_time(self):
        for body in ("order.UpdatedAt = DateTime.Now;", "if (DateTime.Now - _last < Limit) return;"):
            self.fires("QUAL-CS-LOCAL-TIME", in_method(body))
        for body in ("order.UpdatedAt = DateTime.UtcNow;", "title.Text = DateTime.Now.ToString(f);",
                     "_clock = clock ?? (() => DateTime.Now);"):
            self.quiet("QUAL-CS-LOCAL-TIME", in_method(body))


MIGRATION = """
public partial class Tidy : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.%s(
            name: "Email",
            table: "Users");
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        %s
    }
}
"""


class RiskRules(Base):
    MIG = "src/Data/Migrations/20260101120000_Tidy.cs"

    def test_enum_member_inserted_or_removed(self):
        self.fires("RISK-CS-ENUM-SHIFT", " public enum State\n {\n     New,\n+    Held,\n     Paid,\n }", diff=change)
        self.fires("RISK-CS-ENUM-SHIFT", " public enum State\n {\n     New,\n-    Held,\n     Paid\n }", diff=change)

    def test_enum_changes_that_keep_the_numbers(self):
        for body in (" public enum State\n {\n     New,\n     Paid,\n+    Held,\n }",
                     " public enum State\n {\n     New = 0,\n+    Held = 2,\n     Paid = 1,\n }",
                     " public enum State\n {\n     New,\n-    Held,\n+    OnHold,\n     Paid,\n }",
                     " public enum State\n {\n-    New,\n+    New = 1,\n     Paid = 2,\n }"):
            self.quiet("RISK-CS-ENUM-SHIFT", body, diff=change)

    def test_ef_migration_that_drops_data(self):
        diff = new_file(MIGRATION % ("DropColumn", "migrationBuilder.AddColumn<string>(name: \"Email\", table: \"Users\");"),
                        self.MIG)
        hits = [f for f in findings(diff) if f.rule == "RISK-CS-EF-DROP"]
        self.assertEqual([(f.line, f.severity.value) for f in hits], [(5, "high")])
        self.assertIn("`Users.Email`", hits[0].message)

    def test_ef_drop_in_down_is_the_rollback(self):
        code = MIGRATION % ("AddColumn<string>", 'migrationBuilder.DropColumn(name: "Email", table: "Users");')
        self.quiet("RISK-CS-EF-DROP", code, path=self.MIG)

    def test_ef_empty_down(self):
        self.fires("RISK-CS-EF-NO-DOWN", MIGRATION % ("CreateIndex", ""), path=self.MIG)
        self.quiet("RISK-CS-EF-NO-DOWN", MIGRATION % ("CreateIndex", "migrationBuilder.DropIndex(\"x\");"), path=self.MIG)
        self.quiet("RISK-CS-EF-NO-DOWN", MIGRATION % ("CreateIndex", "throw new NotSupportedException();"), path=self.MIG)

    def test_route_removed(self):
        path = "src/Api/OrdersController.cs"
        self.fires("RISK-CS-ROUTE-REMOVED", '-    [HttpGet("orders/{id}")]\n+    [HttpGet("order/{id}")]\n     public X Get()',
                   path=path, diff=change)
        self.quiet("RISK-CS-ROUTE-REMOVED", '-    [HttpGet("orders/{id}")]\n+    [HttpGet("orders/{orderId:int}", Name = "o")]\n'
                   '     public X Get()', path=path, diff=change)

    def test_target_framework(self):
        def tfm(old, new):
            f = [f for f in findings(change(f"-    <TargetFrameworks>{old}</TargetFrameworks>\n"
                                            f"+    <TargetFrameworks>{new}</TargetFrameworks>", "src/Lib/Lib.csproj"))
                 if f.rule == "RISK-CS-TARGET"]
            return f[0].severity.value if f else None
        self.assertEqual(tfm("netstandard2.0;net8.0", "net8.0"), "medium")
        self.assertEqual(tfm("net8.0", "net10.0"), "low")
        self.assertIsNone(tfm("net8.0", "net8.0;net10.0"))


def test_case(body, attr="[Fact]", head="public async Task Works()"):
    return f"public class OrderServiceTests\n{{\n    {attr}\n" + in_method(body, head).split("{\n", 1)[1]


class TestingRules(Base):
    def test_no_assertion(self):
        self.fires("TEST-CS-NO-ASSERT", test_case("var s = new Service();\nawait s.Run();"), path=T)
        for body in ("await s.Run();\nAssert.Equal(1, s.Count);", "await s.Run();\ns.Count.Should().Be(1);",
                     "await s.Run();\nmock.Verify(x => x.Save());", "await VerifyCodeFix(source);"):
            self.quiet("TEST-CS-NO-ASSERT", test_case(body), path=T)
        self.quiet("TEST-CS-NO-ASSERT", test_case("await s.Run();", head="public async Task Run_DoesNotThrow()"), path=T)

    def test_async_void_test(self):
        self.fires("TEST-CS-ASYNC-VOID", test_case("Assert.True(await X());", head="public async void Works()"), path=T)
        self.quiet("TEST-CS-ASYNC-VOID", test_case("Assert.True(await X());"), path=T)

    def test_fixed_wait(self):
        self.fires("TEST-CS-SLEEP", test_case("Thread.Sleep(500);\nAssert.True(done);"), path=T)
        self.fires("TEST-CS-SLEEP", test_case("await Task.Delay(500);\nAssert.True(done);"), path=T)
        self.quiet("TEST-CS-SLEEP", test_case("while (!done)\n{\n    await Task.Delay(50);\n}\nAssert.True(done);"), path=T)
        self.quiet("TEST-CS-SLEEP", test_case("await Task.WhenAny(t, Task.Delay(5000));\nAssert.True(done);"), path=T)

    def test_skipped(self):
        for attr in ('[Fact(Skip = "flaky")]', '[Test, Ignore("flaky")]', "[Ignore]", "[Explicit]"):
            self.fires("TEST-SKIPPED", test_case("Assert.True(x);", attr), path=T)
        for attr in ("[Fact]", '[Fact(DisplayName = "Skip = later")]', "[Theory]"):
            self.quiet("TEST-SKIPPED", test_case("Assert.True(x);", attr), path=T)

    def test_self_comparison(self):
        self.fires("TEST-CS-SELF-COMPARE", test_case("Assert.Equal(order.Total, order.Total);"), path=T)
        self.quiet("TEST-CS-SELF-COMPARE", test_case("Assert.Equal(expected, order.Total);"), path=T)
        self.quiet("TEST-CS-SELF-COMPARE", test_case("Assert.Equal(a, a);", head="public void Equals_is_reflexive()"), path=T)


class DocumentationRules(Base):
    DOC = "    /// <summary>Sends.</summary>\n"

    def test_comment_below_the_attribute(self):
        head = "public class A\n{\n"
        self.fires("DOC-CS-MISPLACED-DOC", head + "    [Obsolete]\n" + self.DOC + "    public int X { get; }\n}")
        self.quiet("DOC-CS-MISPLACED-DOC", head + self.DOC + "    [Obsolete]\n    public int X { get; }\n}")

    def test_param_that_does_not_exist(self):
        doc = '    /// <param name="order">x</param>\n'
        self.fires("DOC-CS-PARAM-MISMATCH", "class A\n{\n" + doc + "    public void Send(Order item)\n    {\n    }\n}")
        self.quiet("DOC-CS-PARAM-MISMATCH", "class A\n{\n" + doc + "    public void Send(\n        Order order)\n    {\n    }\n}")

    def test_two_summaries_in_a_row(self):
        self.fires("DOC-CS-ORPHAN-SUMMARY", "class A\n{\n" + self.DOC + self.DOC + "    public void Send()\n    {\n    }\n}")
        self.quiet("DOC-CS-ORPHAN-SUMMARY", "class A\n{\n" + self.DOC + "    public void Send()\n    {\n    }\n}")

    def test_undocumented_only_where_the_neighbours_are_documented(self):
        doc = "".join(self.DOC + f"    public void M{i}()\n    {{\n    }}\n" for i in range(3))
        bare = "    public void Extra()\n    {\n    }\n"
        self.fires("DOC-CS-PUBLIC-API", "class A\n{\n" + doc + bare + "}")
        self.quiet("DOC-CS-PUBLIC-API", "class A\n{\n" + bare * 3 + "}")
        self.quiet("DOC-CS-PUBLIC-API", "class A\n{\n" + doc + "    public A(int x)\n    {\n    }\n}")


class GenericQuality(Base):
    ALLMAN = """
namespace Shop
{
    public class A
    {
        public void Run()
        {
            if (a)
            {
                foreach (var x in xs)
                {
                    Call(
                        new Thing
                        {
                            Name = x,
                        });
                }
            }
        }
    }
}
"""
    DEEP = "if (a)\n{\n    foreach (var x in xs)\n    {\n        while (b)\n        {\n            if (c)\n            {\n" \
           "                Go();\n            }\n        }\n    }\n}"

    def test_layers_of_types_and_literals_are_not_nesting(self):
        self.quiet("QUAL-NESTING", self.ALLMAN)
        self.quiet("QUAL-NESTING", self.ALLMAN.replace("    ", "\t"))

    def test_nested_control_flow_in_spaces_tabs_and_two_spaces(self):
        for code in (self.DEEP, self.DEEP.replace("    ", "\t"), self.DEEP.replace("    ", "  ")):
            self.fires("QUAL-NESTING", in_method(code))
        self.quiet("QUAL-NESTING", in_method(self.DEEP.replace("if (c)", "using (c)")))

    def test_switch_and_its_case_are_one_level(self):
        self.quiet("QUAL-NESTING", in_method("if (a)\n{\n    switch (b)\n    {\n        case 1:\n            if (c)\n"
                                             "            {\n                Go();\n            }\n            break;\n    }\n}"))

    def test_python_markup_and_guard_clauses(self):
        deep = "def f():\n    for a in b:\n        if a:\n            for c in a:\n                if c:\n%s"
        self.fires("QUAL-NESTING", deep % "                    go()", path="src/a.py")
        jsx = "function A() {\n  return (\n" + "".join("  " * i + "<div>\n" for i in range(2, 14)) + "  );\n}"
        self.quiet("QUAL-NESTING", jsx, path="src/a.tsx")
        self.quiet("QUAL-NESTING", in_method(self.DEEP.replace("if (c)\n            {\n                Go();\n            }",
                                                              "if (c) continue;")))

    def test_only_new_nesting_counts(self):
        body = "\n".join(" " + l for l in in_method(self.DEEP).split("\n"))
        self.quiet("QUAL-NESTING", body.replace("                 Go();", "                 Go();\n+                Log();"),
                   diff=change)

    def test_a_property_or_class_is_not_a_function(self):
        props = "\n".join(f"    public string Name{i} {{ get; set; }}" for i in range(80))
        self.quiet("QUAL-LONG-FUNC", "public class Dto\n{\n" + props + "\n}")

    def test_a_function_ends_where_it_ends(self):
        short = "def f():\n    return 1\n\n\n"
        self.quiet("QUAL-LONG-FUNC", short + "\n".join(f"X{i} = {i}" for i in range(80)), path="src/a.py")
        self.fires("QUAL-LONG-FUNC", "def f():\n" + "\n".join(f"    x{i} = {i}" for i in range(80)), path="src/a.py")

    def test_a_one_line_function_ends_on_its_line(self):
        lines = "\n".join(f"X{i} = {i}" for i in range(80))
        self.quiet("QUAL-LONG-FUNC", "def first(): return 1\n" + lines,
                   path="src/a.py")
        self.quiet("QUAL-LONG-FUNC", "const twice = (x: number) => 2 * x\n" + lines.replace("X", "const X"), path="src/a.ts")

    def test_a_long_function_keeps_its_nested_ones_and_is_reported_once(self):
        inner = "    const b = () => {\n" + "\n".join(f"        x{i} = {i};" for i in range(65)) + "\n    }\n"
        self.assertEqual(self.rules("export function A() {\n" + inner + "}", path="src/a.ts").count("QUAL-LONG-FUNC"), 1)
        small = "    const b = () => {\n        go();\n    }\n" + "\n".join(f"    x{i} = {i};" for i in range(58))
        self.fires("QUAL-LONG-FUNC", "export function A() {\n" + small + "\n}", path="src/a.ts")

    def test_long_functions_are_found_in_each_language(self):
        body = "\n".join(f"    x{i} = g({i});" for i in range(70))
        for path, head in (("a.cs", "internal static async Task<int> Go(int a)"), ("a.go", "func (s *S) Go() {"),
                           ("a.ts", "export async function go() {"), ("a.rs", "pub(crate) fn go() {"),
                           ("a.java", "boolean go() throws IOException {"), ("a.kt", "override fun go() {")):
            brace = "\n{\n" if path == "a.cs" else "\n"
            self.fires("QUAL-LONG-FUNC", head + brace + body + "\n}", path="src/" + path)

    def test_suppressions(self):
        for line in ("#pragma warning disable CS8602", "#nullable disable", '[SuppressMessage("Design", "CA1031")]'):
            self.fires("QUAL-SUPPRESS", f"class A\n{{\n{line}\n}}")
        for line in ("#pragma warning restore CS8602", "#pragma warning disable CA2100 // the SQL comes from EF Core",
                     '[SuppressMessage("Design", "CA1031", Justification = "boundary")]'):
            self.quiet("QUAL-SUPPRESS", f"class A\n{{\n{line}\n}}")

    def test_commented_out_block_is_one_finding(self):
        code = in_method("// var x = Load(ct);\n// if (x != null)\n// {\n//     x.Run();\n// }\nGo(ct);")
        self.assertEqual(self.rules(code).count("QUAL-COMMENTED-CODE"), 1)
        self.quiet("QUAL-COMMENTED-CODE", in_method("// if the order is paid, ship it (see #12)\nGo(ct);"))


class Classification(unittest.TestCase):
    def test_dotnet_test_projects(self):
        for p in ("src/Shop.Tests/Builders/OrderBuilder.cs", "test/x.cs", "a/Foo.Bar.UnitTests/Usings.cs",
                  "Foo.IntegrationTests.Shared/Host.cs", "Foo.Test/A.cs"):
            self.assertTrue(ctx.is_test(p), p)
        for p in ("src/Shop/Order.cs", "src/Foo.TestFramework.Core/Host.cs", "src/Foo.Latest/A.cs", "src/Foo.Testing/A.cs"):
            self.assertFalse(ctx.is_test(p), p)

    def test_generated(self):
        for p in ("Forms/Main.Designer.cs", "obj/Debug/net8.0/A.AssemblyInfo.cs", "x/Regex.g.cs",
                  "Migrations/AppDbContextModelSnapshot.cs", "snapshots/A.verified.cs"):
            self.assertTrue(ctx.is_generated(p), p)
            self.assertFalse(ctx.is_migration(p), p)
        for p in ("src/Designer.cs", "Properties/AssemblyInfo.cs", "Migrations/20260101120000_Tidy.cs"):
            self.assertFalse(ctx.is_generated(p), p)

    def test_counterparts_of_partial_classes(self):
        self.assertIn("ParserTests.cs", ctx.test_counterpart_names("src/Parser.Numbers.cs"))
        self.assertIn("ParserUnitTests.cs", ctx.test_counterpart_names("src/Parser.cs"))


if __name__ == "__main__":
    unittest.main()
