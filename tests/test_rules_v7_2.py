"""v7.2 language coverage, from the top-200 conversation backtest: a quarter of the PRs (832 of 3,387)
changed only files in languages the engine did not treat as code, so no testing or quality rule looked
at them. Each change has the case it targets and a near-miss that must keep the old behaviour."""
import unittest

from diffverdict import context as ctx
from tests.test_rules_v6 import added, rules

LUA = [f"local function handler_{i}(conf, ctx)\n  local v = conf.value_{i}\n  return v + {i}\nend" for i in range(5)]


def lua_lines(n=5):
    return "\n".join(LUA[:n]).splitlines()


class Classification(unittest.TestCase):
    def test_new_languages_are_code(self):
        for path, lang in [("lib/src/widget.dart", "dart"), ("apisix/plugins/brotli.lua", "lua"),
                           ("src/util.cc", "cpp"), ("include/foo.hpp", "cpp"), ("core/Foo.scala", "scala"),
                           ("Public/Get-Thing.ps1", "powershell"), ("lib/app/web.ex", "elixir"),
                           ("src/Main.hs", "haskell"), ("web/App.vue", "vue"), ("shell/key-bindings.fish", "shell")]:
            self.assertEqual(ctx.language(path), lang, path)
            self.assertTrue(ctx.is_code(path), path)

    def test_ambiguous_and_data_files_stay_out(self):
        # manifests, resources and build scripts are not production code. v7.11 tells Objective-C and MATLAB, which share
        # `.m`, apart by what the file holds (tests/test_top_languages.py)
        for path in ("Module.psd1", "Strings.resx", "build.gradle", "packer.pkr.hcl", "app.arb"):
            self.assertFalse(ctx.is_code(path), path)

    def test_test_conventions(self):
        for path in ("test/widget_test.dart", "spec/brotli_spec.lua", "src/test/scala/FooSuite.scala",
                     "t/plugin/brotli.t", "tests/Get-Thing.Tests.ps1", "test/app/web_test.exs", "test/MainSpec.hs"):
            self.assertTrue(ctx.is_test(path), path)
        for path in ("lib/src/latest_widget.dart", "apisix/plugins/tester.lua", "core/Suite.scala.bak"):
            self.assertFalse(ctx.is_test(path), path)


class CommentMasking(unittest.TestCase):
    def test_line_and_block_comments(self):
        self.assertEqual(ctx.code_only(["local x = 1 -- os.execute(cmd)", "--[[", "os.execute(cmd)", "]]", "y()"],
                                       "lua"), ["local x = 1 ", "", "", "", "y()"])
        self.assertEqual(ctx.code_only(["<#", "Invoke-Expression $x", "#>", "$y = 1 # note"], "powershell"),
                         ["", "", "", "$y = 1 "])
        self.assertEqual(ctx.code_only(["{- eval -}", "main = run -- eval"], "haskell"), ["", "main = run "])

    def test_vue_keeps_c_style_and_html_blocks_apart(self):
        # a /* */ block must not be closed by --> and vice versa
        self.assertEqual(ctx.code_only(["<!-- a", "b -->", "/* c", "d --> e */", "const z = 1"], "vue"),
                         ["", "", "", "", "const z = 1"])

    def test_strings_are_not_comments(self):
        self.assertEqual(ctx.code_only(['local s = "a -- b"'], "lua"), ['local s = "a -- b"'])


class TestingSeesNewLanguages(unittest.TestCase):
    def test_untested_lua_plugin_needs_tests(self):
        got, _ = rules(added("apisix/plugins/brotli.lua", *lua_lines()), title="feat: brotli plugin")
        self.assertIn("TEST-MISSING", got)

    def test_lua_plugin_with_a_spec_is_tested(self):
        spec = added("spec/brotli_spec.lua", 'describe("brotli", function()',
                     '  it("compresses", function() assert.are.equal(1, handler_1({value_1=0})) end)', "end)")
        got, _ = rules(added("apisix/plugins/brotli.lua", *lua_lines()) + spec, title="feat: brotli plugin")
        self.assertNotIn("TEST-MISSING", got)

    def test_perl_t_files_count_as_tests(self):
        t = added("t/plugin/brotli.t", "use t::APISIX 'no_plan';", "run_tests;", "__DATA__",
                  "=== TEST 1: compress", "--- request", "GET /t", "--- response_body", "ok")
        got, _ = rules(added("apisix/plugins/brotli.lua", *lua_lines()) + t, title="feat: brotli plugin")
        self.assertNotIn("TEST-MISSING", got)

    def test_small_dart_fix_gets_the_regression_nudge(self):
        diff = added("lib/src/parser.dart", "  if (input.isEmpty) {", "    return const [];", "  }",
                     status="modified")
        got, rep = rules(diff, title="fix: crash on empty input", desc="Fixes #12: empty input crashed the parser.")
        self.assertIn("TEST-NO-REGRESSION", got)
        self.assertEqual(rep.decision.value, "pass")

    def test_docs_and_resources_still_need_no_tests(self):
        diff = added("lib/l10n/app_en.arb", *[f'  "key{i}": "Text {i}",' for i in range(20)])
        got, _ = rules(diff, title="i18n: add strings")
        self.assertNotIn("TEST-MISSING", got)


if __name__ == "__main__":
    unittest.main()
