"""What the general checks understand in each language: one row per language and check.

Every row is a small pull request, and one finding it must or must not have. A new language gets an entry in LANGUAGES.
KNOWN_GAPS lists the rows the engine gets wrong today; a row that starts to work has to leave that list.
"""
from __future__ import annotations

import unittest

from diffverdict import context as ctx
from diffverdict.config import load_config
from diffverdict.engine import ReviewEngine

ENGINE = ReviewEngine(load_config())
DESCRIPTION = "Adds the thing because users asked for it in the last release cycle."


LANGUAGES = {
    'rust': {
        'src': 'src/app.rs',
        'test': 'tests/app_test.rs',
        'heads': [
            'pub fn run(x: i32) -> i32 {',
            'pub(crate) async fn run<T: Clone>(x: T) -> Result<(), E> {',
            '    pub fn run(&self) {',
            'fn run() {',
        ],
        'end': '}',
        'stmt': 'let v{i} = compute({i});',
        'iff': 'if a{i} > {i} {{',
        'endif': '}',
        'branch': [
            'if a{i} {{ return {i}; }}',
            '{i} => handle({i}),',
        ],
        'tok': (
            '#[test]\n'
            'fn adds() {\n'
            '    assert_eq!(add(1, 2), 3);\n'
            '}'
        ),
        'tno': (
            '#[test]\n'
            'fn adds() {\n'
            '    let _ = add(1, 2);\n'
            '}'
        ),
        'skip': (
            '#[test]\n'
            '#[ignore]\n'
            'fn adds() {\n'
            '    assert_eq!(add(1, 2), 3);\n'
            '}'
        ),
        'catch': 'let _ = save(x);',
        'debug': (
            '    dbg!(x);\n'
            '    println!("{}", x);'
        ),
        'trivial': 'assert!(true);',
        'inline': (
            '#[cfg(test)]\n'
            'mod tests {\n'
            '    use super::*;\n'
            '    #[test]\n'
            '    fn adds() {\n'
            '        assert_eq!(run(1), 3);\n'
            '    }\n'
            '}\n'
        ),
    },
    'php': {
        'src': 'src/App.php',
        'test': 'tests/AppTest.php',
        'heads': [
            'function run($x) {',
            '    public function run(int $x): int\n    {',
            '    public static function run(): void {',
            '    private function run(): void {',
        ],
        'end': '}',
        'stmt': '$v{i} = compute({i});',
        'iff': 'if ($a > {i}) {{',
        'endif': '}',
        'branch': [
            'if ($a == {i}) {{ return {i}; }}',
            'case {i}:',
        ],
        'tok': (
            'public function testAdds(): void\n'
            '{\n'
            '    $this->assertSame(3, add(1, 2));\n'
            '}'
        ),
        'tno': (
            'public function testAdds(): void\n'
            '{\n'
            '    add(1, 2);\n'
            '}'
        ),
        'skip': (
            'public function testAdds(): void\n'
            '{\n'
            "    $this->markTestSkipped('later');\n"
            '    $this->assertSame(3, add(1, 2));\n'
            '}'
        ),
        'catch': (
            'try {\n'
            '    save();\n'
            '} catch (\\Exception $e) {\n'
            '}'
        ),
        'debug': (
            '    var_dump($x);\n'
            '    dd($x);'
        ),
        'trivial': '$this->assertTrue(true);',
    },
    'ruby': {
        'src': 'app/models/app.rb',
        'test': 'spec/models/app_spec.rb',
        'heads': [
            'def run(x)',
            '  def self.run(x)',
            '  def run?',
            '  private def run(x)',
        ],
        'end': 'end',
        'stmt': 'v{i} = compute({i})',
        'iff': 'if a > {i}',
        'endif': 'end',
        'branch': [
            'return {i} if a == {i}',
            'when {i} then {i}',
        ],
        'tok': (
            "it 'adds' do\n"
            '  expect(add(1, 2)).to eq(3)\n'
            'end'
        ),
        'tno': (
            "it 'adds' do\n"
            '  add(1, 2)\n'
            'end'
        ),
        'skip': (
            "xit 'adds' do\n"
            '  expect(add(1, 2)).to eq(3)\n'
            'end'
        ),
        'catch': (
            'begin\n'
            '  save\n'
            'rescue StandardError\n'
            'end'
        ),
        'debug': (
            '    binding.pry\n'
            '    puts x.inspect'
        ),
        'trivial': 'expect(true).to eq(true)',
    },
    'swift': {
        'src': 'Sources/App/App.swift',
        'test': 'Tests/AppTests/AppTests.swift',
        'heads': [
            'func run(x: Int) -> Int {',
            '    @objc private func run() {',
            '    public init(x: Int) {',
            '    var body: some View {',
        ],
        'end': '}',
        'stmt': 'let v{i} = compute({i})',
        'iff': 'if a > {i} {{',
        'endif': '}',
        'branch': [
            'guard a != {i} else {{ return {i} }}',
            'case {i}: handle({i})',
        ],
        'tok': (
            'func testAdds() {\n'
            '    XCTAssertEqual(add(1, 2), 3)\n'
            '}'
        ),
        'tno': (
            'func testAdds() {\n'
            '    _ = add(1, 2)\n'
            '}'
        ),
        'skip': (
            'func testAdds() throws {\n'
            '    throw XCTSkip("later")\n'
            '}'
        ),
        'catch': (
            'do {\n'
            '    try save()\n'
            '} catch {\n'
            '}'
        ),
        'debug': (
            '    print(x)\n'
            '    debugPrint(x)'
        ),
        'trivial': 'XCTAssertTrue(true)',
        'tok2': (
            '@Test func adds() {\n'
            '    #expect(add(1, 2) == 3)\n'
            '}'
        ),
    },
    'kotlin': {
        'src': 'src/main/kotlin/App.kt',
        'test': 'src/test/kotlin/AppTest.kt',
        'heads': [
            'fun run(x: Int): Int {',
            '    override suspend fun run() {',
            '    private fun <T> run(x: T) {',
            'fun String.run() {',
        ],
        'end': '}',
        'stmt': 'val v{i} = compute({i})',
        'iff': 'if (a > {i}) {{',
        'endif': '}',
        'branch': [
            'if (a == {i}) return {i}',
            '{i} -> handle({i})',
        ],
        'tok': (
            '@Test\n'
            'fun adds() {\n'
            '    assertEquals(3, add(1, 2))\n'
            '}'
        ),
        'tno': (
            '@Test\n'
            'fun adds() {\n'
            '    add(1, 2)\n'
            '}'
        ),
        'skip': (
            '@Ignore\n'
            '@Test\n'
            'fun adds() {\n'
            '    assertEquals(3, add(1, 2))\n'
            '}'
        ),
        'catch': (
            'try {\n'
            '    save()\n'
            '} catch (e: Exception) {\n'
            '}'
        ),
        'debug': '    println(x)',
        'trivial': 'assertTrue(true)',
        'tok2': (
            '"adds" {\n'
            '    add(1, 2) shouldBe 3\n'
            '}'
        ),
    },
    'cpp': {
        'src': 'src/app.cpp',
        'test': 'tests/app_test.cpp',
        'heads': [
            'int run(int x) {',
            'static std::vector<int> run(const std::string& x) {',
            'void App::run(int x) const {',
            'int App::run(int x)\n{',
            'auto run(int x) -> int {',
        ],
        'end': '}',
        'stmt': 'int v{i} = compute({i});',
        'iff': 'if (a > {i}) {{',
        'endif': '}',
        'branch': [
            'if (a == {i}) return {i};',
            'case {i}: return {i};',
        ],
        'tok': (
            'TEST(App, Adds) {\n'
            '  EXPECT_EQ(add(1, 2), 3);\n'
            '}'
        ),
        'tno': (
            'TEST(App, Adds) {\n'
            '  add(1, 2);\n'
            '}'
        ),
        'skip': (
            'TEST(App, DISABLED_Adds) {\n'
            '  EXPECT_EQ(add(1, 2), 3);\n'
            '}'
        ),
        'catch': (
            'try {\n'
            '    save();\n'
            '} catch (...) {\n'
            '}'
        ),
        'debug': (
            '    printf("%d", x);\n'
            '    std::cout << x;'
        ),
        'trivial': 'EXPECT_TRUE(true);',
        'tok2': (
            'TEST_CASE("adds") {\n'
            '  REQUIRE(add(1, 2) == 3);\n'
            '}'
        ),
    },
    'dart': {
        'src': 'lib/app.dart',
        'test': 'test/app_test.dart',
        'heads': [
            'int run(int x) {',
            '  Future<void> run() async {',
            '  @override\n  Widget build(BuildContext context) {',
            '  void run({required int x}) {',
        ],
        'end': '}',
        'stmt': 'final v{i} = compute({i});',
        'iff': 'if (a > {i}) {{',
        'endif': '}',
        'branch': [
            'if (a == {i}) return {i};',
            'case {i}: return {i};',
        ],
        'tok': (
            "test('adds', () {\n"
            '  expect(add(1, 2), 3);\n'
            '});'
        ),
        'tno': (
            "test('adds', () {\n"
            '  add(1, 2);\n'
            '});'
        ),
        'skip': (
            "test('adds', () {\n"
            '  expect(add(1, 2), 3);\n'
            '}, skip: true);'
        ),
        'catch': (
            'try {\n'
            '  await save();\n'
            '} catch (_) {}'
        ),
        'debug': '    print(x);',
        'trivial': 'expect(true, true);',
        'tok2': (
            "testWidgets('adds', (tester) async {\n"
            "  expect(find.text('3'), findsOneWidget);\n"
            '});'
        ),
    },
    'scala': {
        'src': 'src/main/scala/App.scala',
        'test': 'src/test/scala/AppSpec.scala',
        'heads': [
            'def run(x: Int): Int = {',
            '  override def run(): Unit = {',
            '  private[app] def run(x: Int): Int =',
        ],
        'end': '}',
        'stmt': 'val v{i} = compute({i})',
        'iff': 'if (a > {i}) {{',
        'endif': '}',
        'branch': [
            'if (a == {i}) return {i}',
            'case {i} => handle({i})',
        ],
        'tok': (
            'test("adds") {\n'
            '  assert(add(1, 2) == 3)\n'
            '}'
        ),
        'tno': (
            'test("adds") {\n'
            '  add(1, 2)\n'
            '}'
        ),
        'skip': (
            'ignore("adds") {\n'
            '  assert(add(1, 2) == 3)\n'
            '}'
        ),
        'catch': (
            'try {\n'
            '  save()\n'
            '} catch {\n'
            '  case _: Exception =>\n'
            '}'
        ),
        'debug': '    println(x)',
        'trivial': 'assert(true)',
        'tok2': (
            'it should "add" in {\n'
            '  add(1, 2) shouldBe 3\n'
            '}'
        ),
    },
    'shell': {
        'src': 'bin/app.sh',
        'test': 'test/app.bats',
        'heads': [
            'run() {',
            'function run {',
            'function run() {',
        ],
        'end': '}',
        'stmt': 'v{i}=$(compute {i})',
        'iff': 'if [ "$a" -gt {i} ]; then',
        'endif': 'fi',
        'branch': [
            'if [ "$a" = {i} ]; then return {i}; fi',
            '{i}) handle {i} ;;',
        ],
        'tok': (
            '@test "adds" {\n'
            '  [ "$(add 1 2)" -eq 3 ]\n'
            '}'
        ),
        'skip': (
            '@test "adds" {\n'
            '  skip\n'
            '  [ 1 -eq 1 ]\n'
            '}'
        ),
        'catch': 'save || true',
        'debug': '    set -x',
        'trivial': 'true',
    },
    'python': {
        'src': 'app/app.py',
        'test': 'tests/test_app.py',
        'heads': [
            'def run(x):',
            '    async def run(self):',
        ],
        'end': None,
        'stmt': 'v{i} = compute({i})',
        'iff': 'if a > {i}:',
        'endif': None,
        'branch': [
            'if a == {i}: return {i}',
            'case {i}: return {i}',
        ],
        'tok': (
            'def test_adds():\n'
            '    assert add(1, 2) == 3'
        ),
        'tno': (
            'def test_adds():\n'
            '    add(1, 2)'
        ),
        'skip': (
            '@pytest.mark.skip\n'
            'def test_adds():\n'
            '    assert add(1, 2) == 3'
        ),
        'catch': (
            'try:\n'
            '    save()\n'
            'except Exception:\n'
            '    pass'
        ),
        'debug': '    print(x)',
        'trivial': 'assert True',
    },
    'typescript': {
        'src': 'src/app.ts',
        'test': 'src/app.test.ts',
        'heads': [
            'export function run(x: number): number {',
            '  private async run(): Promise<void> {',
        ],
        'end': '}',
        'stmt': 'const v{i} = compute({i});',
        'iff': 'if (a > {i}) {{',
        'endif': '}',
        'branch': [
            'if (a === {i}) return {i};',
            'case {i}: return {i};',
        ],
        'tok': (
            "it('adds', () => {\n"
            '  expect(add(1, 2)).toBe(3);\n'
            '});'
        ),
        'tno': (
            "it('adds', () => {\n"
            '  add(1, 2);\n'
            '});'
        ),
        'skip': (
            "it.skip('adds', () => {\n"
            '  expect(add(1, 2)).toBe(3);\n'
            '});'
        ),
        'catch': (
            'try {\n'
            '  save();\n'
            '} catch (e) {\n'
            '}'
        ),
        'debug': '    console.log(x);',
        'trivial': 'expect(true).toBe(true);',
    },
}


def new_file(path: str, text: str) -> str:
    lines = text.strip("\n").split("\n")
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))


def removal(path: str, text: str) -> str:
    lines = text.split("\n")
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -10,{len(lines) + 2} +10,2 @@\n \n"
            + "".join(f"-{line}\n" for line in lines) + " \n")


def function(spec: dict, head: str, body: list[str]) -> str:
    indent = head[:len(head) - len(head.lstrip())]
    lines = [head, *(f"{indent}    {line}" for line in body)]
    if spec["end"]:
        lines.append(indent + spec["end"])
    return "\n".join(lines) + "\n"


def rules(diff: str, title: str = "feat: change") -> set[str]:
    return {f.rule for f in ENGINE.review_diff(diff, title=title, description=DESCRIPTION).findings}


def rows(lang: str):
    """(check, diff, rules, expected): expected says whether one of the rules has to be reported."""
    s = LANGUAGES[lang]
    src, test, head = s["src"], s["test"], s["heads"][0]
    statements = [s["stmt"].format(i=i) for i in range(75)]
    for n, h in enumerate(s["heads"]):
        yield f"long function {n}", new_file(src, function(s, h, statements)), ("QUAL-LONG-FUNC",), True
        two = function(s, h, statements[:40]) + "\n" + function(s, h.replace("run", "other"), statements[35:])
        yield f"two short functions {n}", new_file(src, two), ("QUAL-LONG-FUNC",), False
    nested = ["    " * i + s["iff"].format(i=i) for i in range(5)] + ["    " * 5 + statements[1]]
    if s["endif"]:
        nested += ["    " * i + s["endif"] for i in reversed(range(5))]
    yield "nesting", new_file(src, function(s, head, nested)), ("QUAL-NESTING",), True
    for name, branch in zip(("conditions", "arms"), s["branch"]):
        body = [branch.format(i=i) for i in range(16)]
        yield f"complexity, {name}", new_file(src, function(s, head, body)), ("QUAL-COMPLEXITY",), True
    code = function(s, head, statements[:20])
    yield "test file seen", new_file(src, code) + new_file(test, s["tok"]), ("TEST-MISSING",), False
    if "inline" in s:
        yield "test in the source file", new_file(src, code + "\n" + s["inline"]), ("TEST-MISSING",), False
    for key in ("tok", "tok2"):
        if key in s:
            yield f"assertion seen, {key}", new_file(test, s[key]), ("TEST-NO-ASSERT",), False
            yield f"removed test, {key}", removal(test, s[key]), ("TEST-REMOVED",), True
    if "tno" in s:
        yield "no assertion", new_file(test, s["tno"]), ("TEST-NO-ASSERT",), True
    yield "skipped test", new_file(test, s["skip"]), ("TEST-SKIPPED",), True
    lines = s["tok"].split("\n")
    assertion = lines[-2 if s["end"] else -1].strip()
    yield "trivial assertion", new_file(test, s["tok"].replace(assertion, s["trivial"])), ("TEST-TRIVIAL",), True
    debug = [line.strip() for line in s["debug"].split("\n")]
    yield "debug output", new_file(src, function(s, head, debug)), ("QUAL-DEBUG",), True
    swallowed = function(s, head, s["catch"].split("\n"))
    yield "swallowed error", new_file(src, swallowed), ("QUAL-BROAD-EXCEPT", "QUAL-SWALLOW", "QUAL-JAVA-EMPTY-CATCH"), True


KNOWN_GAPS = {
    'rust': [
        'complexity, arms',
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'php': [
        'skipped test',
        'debug output',
        'swallowed error',
    ],
    'ruby': [
        'complexity, conditions',
        'complexity, arms',
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'swift': [
        'long function 3',
        'complexity, conditions',
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'kotlin': [
        'complexity, arms',
        'debug output',
    ],
    'cpp': [
        'long function 0',
        'long function 1',
        'long function 2',
        'long function 3',
        'long function 4',
        'complexity, conditions',
        'complexity, arms',
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'dart': [
        'long function 0',
        'long function 1',
        'long function 2',
        'long function 3',
        'complexity, conditions',
        'complexity, arms',
        'skipped test',
        'trivial assertion',
        'debug output',
    ],
    'scala': [
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'shell': [
        'long function 0',
        'complexity, conditions',
        'complexity, arms',
        'skipped test',
        'trivial assertion',
        'debug output',
        'swallowed error',
    ],
    'typescript': [
        'swallowed error',
    ],
}


class LanguageTable(unittest.TestCase):
    maxDiff = None

    def test_every_language_and_check(self):
        gaps = {(lang, check) for lang in LANGUAGES for check, diff, wanted, expected in rows(lang)
                if bool(rules(diff) & set(wanted)) != expected}
        self.assertEqual(gaps, {(lang, check) for lang, checks in KNOWN_GAPS.items() for check in checks})


class TestFiles(unittest.TestCase):
    def test_paths_that_hold_tests(self):
        for path in ("src/parser_test.cc", "base/strings_unittest.cc", "src/FooTest.cpp", "src/FooTests.cpp", "src/foo_test.c",
                     "ui/view_browsertest.cc", "src/tests.rs", "src/app/tests.rs", "src/read_file_tests.rs",
                     "shared/src/jvmTest/kotlin/Foo.kt", "integration_test/app.dart", "web/login.cy.ts", "cypress/pages/login.ts",
                     "Zend/tests/bug1.phpt", "ci/check.bats", "tests/unit/cluster.tcl", "test/fast/nvm_ls",
                     "tests/Composer/Test/Fixtures/installer/update.test"):
            self.assertTrue(ctx.is_test_code(path), path)

    def test_paths_that_do_not(self):
        for path in ("src/latest.cc", "src/contest.cpp", "src/Latest.cpp", "src/attest.rs", "src/greatest.h", "src/protest.c",
                     "src/testing.rs", "src/commonMain/kotlin/Foo.kt", "tests/data.json", "tests/Makefile", "tests/README",
                     "tests/page.html", "tests/meson.build", "src/test/resources/klib/module", "tests/fixtures/repo/HEAD",
                     "tests/fixtures/output.exp"):
            self.assertFalse(ctx.is_test_code(path), path)


class InlineRustTests(unittest.TestCase):
    CODE = "pub fn run(x: i32) -> i32 {\n" + "".join(f"    let v{i} = compute({i});\n" for i in range(20)) + "    x\n}\n"
    TESTS = "#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn adds() {\n        CHECK;\n    }\n}\n"

    def test_a_test_without_an_assertion_is_not_a_test(self):
        self.assertIn("TEST-MISSING", rules(new_file("src/app.rs", self.CODE + self.TESTS.replace("CHECK", "run(1)"))))

    def test_expect_in_the_code_is_not_an_assertion(self):
        code = self.CODE.replace("    x\n", "    load().expect(\"loads\");\n    assert!(x > 0);\n    x\n")
        diff = new_file("src/app.rs", code + self.TESTS.replace("CHECK", "run(1).expect(\"runs\")"))
        self.assertIn("TEST-MISSING", rules(diff))

    def test_moving_a_test_file_into_the_source_is_a_move(self):
        tests = self.TESTS.replace("CHECK", "assert_eq!(run(1), 1)")
        found = rules(removal("tests/app.rs", tests) + new_file("src/app.rs", self.CODE + tests))
        self.assertIn("TEST-MOVED", found)
        self.assertNotIn("TEST-REMOVED", found)

    def test_stubs_do_not_replace_tests(self):
        tests = self.TESTS.replace("CHECK", "assert_eq!(run(1), 1)")
        diff = removal("src/app.rs", tests) + new_file("src/other.rs", self.TESTS.replace("CHECK", "run(1)"))
        self.assertIn("TEST-REMOVED", rules(diff))

    def test_removing_them_is_reported(self):
        self.assertIn("TEST-REMOVED", rules(removal("src/app.rs", self.TESTS.replace("CHECK", "assert_eq!(run(1), 1)"))))

    def test_another_file_without_tests_is_still_named(self):
        diff = new_file("src/app.rs", self.CODE + self.TESTS.replace("CHECK", "assert_eq!(run(1), 1)"))
        diff += new_file("src/other.rs", self.CODE)
        self.assertNotIn("TEST-MISSING", rules(diff))
        self.assertIn("TEST-UNCOVERED-FILE", rules(diff))


class ShellTestBuiltin(unittest.TestCase):
    def test_it_is_not_a_test_case(self):
        line = 'test "$out" = "ok" || exit 1'
        self.assertNotIn("TEST-REMOVED", rules(removal("tests/smoke.sh", line)))
        self.assertNotIn("TEST-NO-ASSERT", rules(new_file("tests/smoke.sh", line)))


class RailsTests(unittest.TestCase):
    def test_a_removed_one_is_reported(self):
        text = 'test "adds" do\n  assert_equal 3, add(1, 2)\nend'
        self.assertIn("TEST-REMOVED", rules(removal("test/models/app_test.rb", text)))


class HashIsCode(unittest.TestCase):
    def commented(self, path: str, lines: list[str]) -> bool:
        return "QUAL-COMMENTED-CODE" in rules(new_file(path, "\n".join(lines)))

    def test_swift_and_c_use_it_for_code(self):
        self.assertFalse(self.commented("Tests/AppTests/AppTests.swift",
                                        [f"    #expect(add({i}, 1) == {i + 1});" for i in range(8)]))
        self.assertFalse(self.commented("src/App.mm", [f"#import \"View{i}.h\";" for i in range(8)]))

    def test_python_and_php_use_it_for_comments(self):
        for path in ("app/run.py", "src/Run.php"):
            self.assertTrue(self.commented(path, [f"# value{i} = compute({i})" for i in range(8)]), path)


class AssertionsOfOtherFrameworks(unittest.TestCase):
    def reported(self, path: str, text: str) -> bool:
        return "TEST-NO-ASSERT" in rules(new_file(path, text))

    def test_recognised(self):
        for path, text in {
            "tests/a.Tests.ps1": "It 'adds' {\n    Add 1 2 | Should -Be 3\n}",
            "tests/b.Tests.ps1": "It 'adds' {\n    Add 1 2 | Should-Be 3\n}",
            "src/TitleTest.cpp": "TEST_METHOD(Title)\n{\n    VERIFY_ARE_EQUAL(1, title());\n}",
            "src/PlanTests.cpp": "TEST_METHOD (Plan)\n{\n    Assert::AreEqual(1, plan());\n}",
            "src/name_test.cpp": "TEST(Names, Short)\n{\n    STRCMP_EQUAL(\"a\", name());\n}",
            "src/calc_test.cpp": "TEST_METHOD(Nested)\n{\n    TestDriver::Test(L\"25\", commands);\n}",
            "Zend/tests/bug.phpt": "--TEST--\nBug\n--FILE--\n<?php\nfunction test_new() {}\n--EXPECT--\n1",
        }.items():
            self.assertFalse(self.reported(path, text), path)

    def test_a_name_is_not_an_assertion(self):
        self.assertTrue(self.reported("tests/AddTests.cs", "[Fact]\npublic void ShouldAddNumbers()\n{\n    Add(1, 2);\n}"))


if __name__ == "__main__":
    unittest.main()
