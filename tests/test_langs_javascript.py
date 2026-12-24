"""JavaScript / TypeScript rules (diffverdict/langs/javascript.py) and what the testing and documentation
pillars make of JavaScript files. Every rule has the defect and the closest thing that is fine."""
import re
import time
import unittest

from diffverdict import langs
from diffverdict.diff_parser import parse_diff
from diffverdict.engine import ReviewEngine
from diffverdict.langs import javascript
from diffverdict.models import PullRequest
from diffverdict.pillars.testing import SKIP, TEST_DEF, _skips


def new_file(path, code):
    lines = code.strip("\n").split("\n")
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines))


def edit(path, body):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -10,20 +10,20 @@\n" + body.strip("\n") + "\n"


def review(*diffs, title="feat: x"):
    return ReviewEngine().review_diff("".join(diffs), title=title, description="Because issue #1 needs it to work.")


def lines_of(rule, *diffs):
    return [f.line for f in review(*diffs).findings if f.rule == rule]


class Base(unittest.TestCase):
    path = "src/view.tsx"

    def hits(self, rule, code, path=None):
        return lines_of(rule, new_file(path or self.path, code))

    def fires(self, rule, code, path=None, n=1):
        self.assertEqual(len(self.hits(rule, code, path)), n, code)

    def quiet(self, rule, code, path=None):
        self.assertEqual(self.hits(rule, code, path), [], code)


class MaskTests(unittest.TestCase):
    def test_blanks_text_and_keeps_offsets(self):
        src = "a(\"x)\"); // b(\nc(/[)/]/g); `t ${f(`)`)} (`; /* (\n( */ d(1 / 2 / e)"
        out = javascript.mask(src)
        self.assertEqual(len(out), len(src))
        self.assertEqual(out.count("("), 3)
        self.assertEqual(out.count("("), out.count(")"))

    def test_a_hunk_that_starts_inside_a_comment(self):
        self.assertEqual(javascript.mask("old( text */ run()").strip(), "run()")

    def test_jsx_is_not_a_regex(self):
        self.assertIn("run()", javascript.mask("<p>a</p>{run()}<b/>"))

    def test_long_hostile_lines_stay_fast(self):
        start = time.time()
        for unit in ("[", "/[", "(", "`${", "catch (", "expect(", "useState<", "a.map((", "/** @param ", "test.skip(a, "):
            for path in ("src/a.tsx", "src/a.test.tsx"):
                body = "\n".join((unit * 2000)[:1400] for _ in range(8))
                f = parse_diff(new_file(path, body))[0]
                v = langs.FileView(f, "typescript", "test" in path, PullRequest(files=[f]), set())
                for r in javascript.RULES:
                    list(r.hits(v))
                SKIP.search(body.split("\n")[0]), TEST_DEF.search(body.split("\n")[0])
        self.assertLess(time.time() - start, 20)


class AsyncTests(Base):
    rule = "QUAL-JS-ASYNC-CALLBACK"

    def test_for_each_gates_when_something_runs_after_it(self):
        loop = "async function sync(xs) {\n  xs.forEach(async (x) => {\n    await save(x);\n  });\n%s}\n"
        for after, severity in (("  await markDone();\n", "high"), ("", "medium")):
            got = [f.severity.value for f in review(new_file("src/sync.ts", loop % after)).findings if f.rule == self.rule]
            self.assertEqual(got, [severity])

    def test_callbacks_nobody_waits_for(self):
        self.fires(self.rule, "items.forEach(async (i) => { await save(i); });")
        self.fires(self.rule, "const ok = items.filter(async i => await allowed(i));")
        self.fires(self.rule, "async function run() {\n  await items.map(async i => save(i));\n}")
        self.fires(self.rule, "items.map(async (i) => {\n  await save(i);\n});")
        self.fires(self.rule, "const p = new Promise(async (resolve) => { resolve(await load()); });")
        self.fires(self.rule, "useEffect(async () => { await load(); }, []);")

    def test_waited_for(self):
        self.quiet(self.rule, "await Promise.all(items.map(async i => save(i)));")
        self.quiet(self.rule, "const jobs = items.map(async i => save(i));\nawait Promise.all(jobs);")
        self.quiet(self.rule, "return Promise.all(\n  items.map(async i => save(i)),\n);")
        self.quiet(self.rule, "items.forEach((i) => { log(i); });")
        self.quiet(self.rule, "new Promise(async (resolve, reject) => { try { resolve(await a()); } catch (e) { reject(e); } });")
        self.quiet(self.rule, "useEffect(() => { void load(); }, []);")
        self.quiet(self.rule, 'const s = "x.forEach(async";')


class ErrorTests(Base):
    def test_lost_cause(self):
        rule = "QUAL-JS-LOST-CAUSE"
        self.fires(rule, "try { run(); } catch (err) {\n  throw new Error('failed');\n}")
        self.quiet(rule, "try { run(); } catch (err) {\n  throw new Error('failed', { cause: err });\n}")
        self.quiet(rule, "try { run(); } catch (err) {\n  throw new Error(`failed: ${err.message}`);\n}")
        self.quiet(rule, "try { run(); } catch (err) {\n  log(err);\n  throw new Error('failed');\n}")
        self.quiet(rule, "try { new URL(x); } catch {\n  throw new Error('not a URL');\n}")

    def test_fetch_without_status_check(self):
        rule = "QUAL-JS-FETCH-OK"
        bad = "async function load() {\n  const res = await fetch('/api/a');\n  const data = await res.json();\n  show(data);\n}"
        self.fires(rule, bad)
        self.quiet(rule, bad.replace("  const data", "  if (!res.ok) throw new Error('x');\n  const data"))
        self.quiet(rule, bad.replace("  const data", "  assertOk(res);\n  const data"))
        self.quiet(rule, bad.replace("  show(data)", "  if (data.error) return;\n  show(data)"))

    def test_loading_flag(self):
        rule = "QUAL-JS-LOADING-STUCK"
        bad = "const save = async () => {\n  setSaving(true);\n  await api.save(x);\n  setSaving(false);\n};"
        self.fires(rule, bad)
        self.quiet(rule, "const save = async () => {\n  setSaving(true);\n  try { await api.save(x); } finally { setSaving(false); }\n};")
        self.quiet(rule, "const save = () => {\n  setSaving(true);\n  run();\n  setSaving(false);\n};")
        self.quiet(rule, bad.replace("await api", "const { error } = await api"))

    def test_storage_parse(self):
        rule = "QUAL-JS-STORAGE-PARSE"
        self.fires(rule, "function load() {\n  return JSON.parse(localStorage.getItem('a') || '[]');\n}")
        self.quiet(rule, "function load() {\n  try { return JSON.parse(localStorage.getItem('a') || '[]'); } catch { return []; }\n}")

    def test_localhost(self):
        rule = "QUAL-JS-LOCALHOST"
        self.fires(rule, "const res = await fetch('http://localhost:4000/api/a');")
        self.fires(rule, "const API_BASE_URL = 'http://localhost:4000';")
        self.quiet(rule, "const API_URL = process.env.API_URL || 'http://localhost:4000';")
        self.quiet(rule, "const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:4000';")
        self.quiet(rule, "const API_URL = 'http://localhost:4000';", "scripts/seed.ts")
        self.quiet(rule, "if (url.startsWith('http://localhost:4000')) return;")

    def test_utc_today(self):
        rule = "QUAL-JS-UTC-TODAY"
        self.fires(rule, "const today = new Date().toISOString().split('T')[0];")
        self.fires(rule, "const today = new Date().toISOString().slice(0, 10);")
        self.quiet(rule, "const today = new Date().toISOString();")
        self.quiet(rule, "const day = new Date(row.at).toISOString().slice(0, 10);")
        self.quiet(rule, "const today = new Date().toISOString().slice(0, 10);", "server/report.ts")


def component(body):
    return ("export function View({ id }) {\n  const [items, setItems] = useState([]);\n" + body + "\n  return <p>{id}</p>;\n}")


class ReactTests(Base):
    def test_effect_cleanup(self):
        rule = "QUAL-JS-EFFECT-CLEANUP"
        self.fires(rule, component("  useEffect(() => {\n    window.addEventListener('resize', onResize);\n  }, []);"))
        self.fires(rule, component("  useEffect(() => {\n    if (!id) return\n    setInterval(poll, 1000)\n  }, [id]);"))
        self.quiet(rule, component("  useEffect(() => {\n    window.addEventListener('resize', f);\n"
                                   "    return () => window.removeEventListener('resize', f);\n  }, []);"))
        self.quiet(rule, component("  useEffect(() => {\n    const img = new Image();\n    img.addEventListener('load', f);\n  }, []);"))
        self.quiet(rule, component("  useEffect(() => {\n    window.addEventListener('load', f, { once: true });\n  }, []);"))

    def test_a_cut_effect_is_not_judged(self):
        d = edit("src/view.tsx", " function A() {\n+  useEffect(() => {\n+    window.addEventListener('resize', f);\n")
        self.assertEqual(lines_of("QUAL-JS-EFFECT-CLEANUP", d), [])

    def test_effect_without_dependencies(self):
        rule = "QUAL-JS-EFFECT-NO-DEPS"
        self.fires(rule, component("  useEffect(() => {\n    setItems(load(id));\n  });"))
        self.quiet(rule, component("  useEffect(() => {\n    setItems(load(id));\n  }, [id]);"))
        self.quiet(rule, component("  useEffect(() => {\n    ref.current = id;\n  });"))
        self.quiet(rule, component("  useEffect(() => {\n    if (items.length === 0) setItems(load(id));\n  });"))

    def test_effect_race(self):
        rule = "QUAL-JS-EFFECT-RACE"
        bad = "  useEffect(() => {\n    getItems(id).then(setItems);\n  }, [id]);"
        self.fires(rule, component(bad))
        self.fires(rule, component("  useEffect(() => {\n    const run = async () => {\n      const r = await get(`/a/${id}`);\n"
                                   "      setItems(r);\n    };\n    run();\n  }, [id]);"))
        self.quiet(rule, component(bad.replace("[id]", "[]")))
        self.quiet(rule, component("  useEffect(() => {\n    let ignore = false;\n    getItems(id).then(r => { if (!ignore) setItems(r); });\n"
                                   "    return () => { ignore = true; };\n  }, [id]);"))
        self.quiet(rule, component("  useEffect(() => {\n    getAll().then(setItems);\n  }, [refresh]);"))

    def test_state_mutation(self):
        rule = "QUAL-JS-STATE-MUTATION"
        self.fires(rule, component("  const add = (x) => { items.push(x); setItems(items); };"))
        self.fires(rule, component("  const sorted = items.sort(byName);"))
        self.fires(rule, component("  const f = () => { items[0] = 1; };"))
        self.quiet(rule, component("  const sorted = [...items].sort(byName);"))
        self.quiet(rule, component("  const f = () => { const items = []; items.push(1); };"))
        self.quiet(rule, component("  const f = (items) => { items.push(1); };"))
        self.quiet(rule, component("  const same = items[0] === 1 || items.length == 2;"))
        self.quiet(rule, "function a() {\n  const [items, setItems] = useState([]);\n}\nfunction b() {\n  items.push(1);\n}")

    def test_stale_state(self):
        rule = "QUAL-JS-STALE-STATE"
        self.fires(rule, component("  const f = () => { setInterval(() => setItems([...items, 1]), 1000); };"))
        self.fires(rule, component("  const del = async (x) => {\n    await api.del(x);\n    setItems(items.filter(i => i !== x));\n  };"))
        self.quiet(rule, component("  const del = async (x) => {\n    await api.del(x);\n    setItems(p => p.filter(i => i !== x));\n  };"))
        self.quiet(rule, component("  const load = async () => { await get(); };\n  const add = () => setItems([...items, 1]);"))
        # the handler has its own scope: the await belongs to another function
        self.quiet(rule, "function V() {\n  const [f, setF] = useState({});\n  const s = async () => { await go(); };\n"
                         "  return <input onChange={(e) => setF({ ...f, a: e.target.value })} />;\n}")

    def test_conditional_hook(self):
        rule = "QUAL-JS-CONDITIONAL-HOOK"
        self.fires(rule, "function V({ a }) {\n  if (!a) return null;\n  const [x, setX] = useState(0);\n  return x;\n}")
        self.fires(rule, "function V({ a }) {\n  if (!a) {\n    return null;\n  }\n  useEffect(() => { run(); }, []);\n  return a;\n}")
        self.fires(rule, "function V({ a }) {\n  if (a) {\n    useEffect(() => { run(); }, []);\n  }\n  return a;\n}")
        self.quiet(rule, "function V({ a }) {\n  const [x, setX] = useState(0);\n  if (!a) return null;\n  return x;\n}")
        self.quiet(rule, "function V({ a }) {\n  const f = () => { if (!a) return null; };\n  const r = useRef(f);\n  return r;\n}")
        self.quiet(rule, "function V({ a }) {\n  const b = a.filter((x) => {\n    if (x) {\n      return true;\n    }\n    return false;\n  });\n"
                         "  const r = useRef(b);\n  return r;\n}")

    def test_list_key(self):
        rule = "QUAL-JS-LIST-KEY"
        self.fires(rule, "const a = rows.map((r) => <li>{r.name}</li>);")
        self.fires(rule, "const a = rows.map((r) => (\n  <>\n    <b key={r.id}>{r.name}</b>\n  </>\n));")
        self.fires(rule, "const a = rows.map((r) => <li key={Math.random()}>{r.name}</li>);")
        self.fires(rule, component("  const del = (x) => setItems(items.filter(i => i !== x));\n"
                                   "  const l = items.map((it, i) => <li key={i}>{it}</li>);"))
        self.quiet(rule, "const a = rows.map((r) => <li onClick={() => go(r)} key={r.id}>{r.name}</li>);")
        self.quiet(rule, "const a = rows.map((r) => <Row {...r} />);")
        self.quiet(rule, "const a = [1, 2, 3].map((_, i) => <Skeleton key={i} />);")
        self.quiet(rule, "el.innerHTML = rows.map(r => `<li>${r.name}</li>`).join('');", "src/list.js")


class TestFileRules(Base):
    path = "src/view.test.tsx"

    def test_only(self):
        rule = "TEST-JS-ONLY"
        self.fires(rule, "it.only('adds', () => { expect(add(1, 1)).toBe(2); });")
        self.fires(rule, "fdescribe('math', () => {});")
        self.quiet(rule, "it('adds', () => { expect(add(1, 1)).toBe(2); });")
        self.quiet(rule, "fit(model, data);")
        self.quiet(rule, "it('x', () => { expect(schema.only('a')).toBe(1); });")
        self.assertEqual(review(new_file(self.path, "it.only('a', () => { expect(1).toBe(x); });")).decision.value, "review")

    def test_unawaited(self):
        rule = "TEST-JS-UNAWAITED"
        self.fires(rule, "it('a', async () => {\n  expect(run()).rejects.toThrow();\n});")
        self.fires(rule, "it('a', async () => {\n  waitFor(() => expect(x).toBe(1));\n});")
        self.fires(rule, "it('a', () => {\n  screen.findByText('x');\n});")
        self.fires(rule, "it('a', () => {\n  load().then((r) => {\n    expect(r).toBe(1);\n  });\n});")
        self.quiet(rule, "it('a', async () => {\n  await expect(run()).rejects.toThrow();\n});")
        self.quiet(rule, "it('a', () => {\n  return expect(run()).rejects.toThrow();\n});")
        self.quiet(rule, "it('a', async () => {\n  await waitFor(() => expect(x).toBe(1));\n});")
        self.quiet(rule, "it('a', async () => {\n  const p = screen.findByText('x');\n  go();\n  await p;\n});")
        self.quiet(rule, "it('a', () => {\n  return load().then((r) => {\n    expect(r).toBe(1);\n  });\n});")
        self.quiet(rule, "it('a', async () => {\n  await Promise.all([\n    expect(run()).rejects.toThrow(),\n  ]);\n});")

    def test_always_passes(self):
        rule = "TEST-JS-ALWAYS-PASSES"
        self.fires(rule, "it('a', () => {\n  expect(run());\n});")
        self.fires(rule, "it('a', () => {\n  expect(screen.queryByText('x')).toBeDefined();\n});")
        self.fires(rule, "it('a', () => {});")
        self.fires(rule, "it('a', async () => {\n  try {\n    await run();\n  } catch (e) {\n    expect(e.name).toBe('X');\n  }\n});")
        self.quiet(rule, "it('a', () => {\n  expect(run())\n    .toBe(1);\n});")
        self.quiet(rule, "it('a', () => {\n  expect(screen.getByText('x')).toBeDefined();\n});")
        self.quiet(rule, "it('a', async () => {\n  expect.assertions(1);\n  try {\n    await run();\n  } catch (e) {\n    expect(e.name).toBe('X');\n  }\n});")
        self.quiet(rule, "it('a', async () => {\n  try {\n    await run();\n    throw new Error('no');\n  } catch (e) {\n    expect(e.name).toBe('X');\n  }\n});")
        self.quiet(rule, "it('a', () => {\n  run(() => {});\n  expect(x).toBe(1);\n});")

    def test_conditional_expect(self):
        rule = "TEST-JS-CONDITIONAL-EXPECT"
        self.fires(rule, "it('a', () => {\n  const r = run();\n  if (!r.success) {\n    expect(r.error).toBe('x');\n  }\n});")
        self.quiet(rule, "it('a', () => {\n  const r = run();\n  expect(r.success).toBe(false);\n  if (!r.success) {\n    expect(r.error).toBe('x');\n  }\n});")
        self.quiet(rule, "it('a', () => {\n  for (const r of rows) {\n    if (r.on) {\n      expect(r.x).toBe(1);\n    }\n  }\n});")
        self.quiet(rule, "it('a', () => {\n  if (process.platform === 'win32') {\n    expect(x).toBe(1);\n  }\n});")

    def test_sleep(self):
        rule = "TEST-JS-SLEEP"
        self.fires(rule, "it('a', async () => {\n  run();\n  await new Promise((r) => setTimeout(r, 100));\n  expect(spy).toHaveBeenCalledWith(1);\n});")
        self.fires(rule, "test('a', async ({ page }) => {\n  await page.waitForTimeout(500);\n  await expect(x).toBeVisible();\n});")
        self.quiet(rule, "it('a', async () => {\n  run();\n  await new Promise((r) => setTimeout(r, 100));\n  expect(spy).not.toHaveBeenCalled();\n});")
        self.quiet(rule, "it('a', async () => {\n  while (!done) {\n    await new Promise((r) => setTimeout(r, 100));\n  }\n  expect(x).toBe(1);\n});")
        self.quiet(rule, "it('a', async () => {\n  await new Promise((r) => setTimeout(r, 0));\n  expect(x).toBe(1);\n});")

    def test_mocks_the_subject(self):
        rule = "TEST-JS-MOCKS-SUBJECT"
        self.fires(rule, "vi.mock('./view', () => ({ render: vi.fn() }));")
        self.quiet(rule, "vi.mock('./api', () => ({ load: vi.fn() }));")
        self.quiet(rule, "vi.mock('./view', async (importOriginal) => ({ ...(await importOriginal()), a: 1 }));")
        self.quiet(rule, "jest.mock('view');")

    def test_source_text(self):
        rule = "TEST-JS-SOURCE-TEXT"
        self.fires(rule, "const src = readFileSync('src/view.tsx', 'utf8');\nit('a', () => {\n  expect(src).toContain('useMemo');\n});")
        self.quiet(rule, "const out = readFileSync(join(tmpDir, 'view.js'), 'utf8');\nit('a', () => {\n  expect(out).toContain('x');\n});")
        self.quiet(rule, "const src = readFileSync('fonts/list.json', 'utf8');\nit('a', () => {\n  expect(src).toContain('x');\n});")

    def test_not_applied_to_production_code(self):
        self.quiet("TEST-JS-SLEEP", "it('a', async () => {\n  await page.waitForTimeout(500);\n});", "src/run.ts")


class RiskAndDocTests(Base):
    def test_package_contract(self):
        rule = "RISK-JS-PACKAGE-CONTRACT"
        self.assertEqual(len(lines_of(rule, edit("package.json", ' {\n   "engines": {\n-    "node": ">=18"\n+    "node": ">=22"\n   },\n'))), 1)
        self.assertEqual(len(lines_of(rule, edit("package.json", '   "peerDependencies": {\n-    "react": ">=17"\n   },\n'))), 1)
        self.assertEqual(lines_of(rule, edit("package.json", '   "dependencies": {\n-    "react": "17"\n+    "react": "18"\n   },\n')), [])
        self.assertEqual(lines_of(rule, edit("package.json", '   "private": true,\n   "engines": {\n-    "node": ">=18"\n+    "node": ">=22"\n   },\n')), [])
        # only a comma was added
        self.assertEqual(lines_of(rule, edit("package.json", '   "bin": {\n-    "a": "./a.js"\n+    "a": "./a.js",\n+    "b": "./b.js"\n   },\n')), [])

    def test_the_same_package_change_is_reported_once(self):
        body = '   "peerDependencies": {\n-    "react": ">=17"\n+    "react": ">=18"\n   },\n'
        self.assertEqual(len(lines_of("RISK-JS-PACKAGE-CONTRACT", edit("a/package.json", body), edit("b/package.json", body))), 1)

    def test_param_drift(self):
        rule = "DOC-JS-PARAM-DRIFT"
        self.fires(rule, "/**\n * Adds.\n * @param {number} left the first\n */\nexport function add(a, b) {\n  return a + b;\n}")
        self.quiet(rule, "/**\n * Adds.\n * @param {number} a the first\n * @param {number} [b] the second\n */\nexport function add(a, b = 1) {\n  return a + b;\n}")
        self.quiet(rule, "/** @param {object} options */\nexport function add({ a, b }) {\n  return a + b;\n}")

    def test_env_example(self):
        rule = "DOC-JS-ENV-EXAMPLE"
        example = new_file(".env.example", "PORT=3000")
        code = new_file("src/mail.ts", "const key = process.env.MAIL_KEY;")
        self.assertEqual(len(lines_of(rule, example, code)), 1)
        self.assertEqual(lines_of(rule, code), [])
        self.assertEqual(lines_of(rule, new_file(".env.example", "MAIL_KEY="), code), [])
        self.assertEqual(lines_of(rule, example, new_file("src/mail.ts", "const key = process.env.MAIL_KEY || 'x';")), [])

    def test_missing_jsdoc_only_where_the_file_has_it(self):
        rule = "DOC-MISSING-DOCSTRING"
        plain = "export function View() {\n  return null;\n}"
        self.quiet(rule, plain)
        documented = "/** Adds. */\nexport function add(a, b) {\n  return a + b;\n}\n\nexport function sub(a, b) {\n  return a - b;\n}"
        self.assertEqual(self.hits(rule, documented), [6])
        # the documentation line is unchanged context
        self.assertEqual(lines_of(rule, edit("src/a.ts", " /** Adds. */\n-export function add(a) {\n+export function add(a, b) {\n   return a;\n }\n")), [])


class TestingPillarOnJavaScript(unittest.TestCase):
    body = "\n".join(f"  plugin{i}(),"for i in range(30))

    def rules(self, *diffs):
        return {f.rule for f in review(*diffs).findings if f.pillar == "testing"}

    def test_files_without_behaviour_need_no_test(self):
        types = "\n".join(f"export interface A{i} {{\n  name: string;\n  run(a: number): void;\n}}" for i in range(10))
        for path, code in (("vite.config.ts", self.body), ("src/env.d.ts", types), ("src/types.ts", types),
                           ("src/Button.stories.tsx", self.body), (".eslintrc.cjs", self.body),
                           ("qt/app_de.ts", "\n".join(["<message>", "<source>a</source>"] * 10))):
            self.assertNotIn("TEST-MISSING", self.rules(new_file(path, code)), path)

    def test_files_with_behaviour_still_do(self):
        code = "\n".join(f"export function f{i}() {{ return {i}; }}" for i in range(15))
        blob = 'const LOGO = "' + "A" * 9000 + '";\n'
        for path, text in (("src/types.ts", code), ("src/config.ts", code), ("src/next.ts", code), ("src/logo.ts", blob + code),
                           ("src/i18n/index.ts", code)):
            self.assertIn("TEST-MISSING", self.rules(new_file(path, text)), path)

    def test_the_matching_test_file_may_have_another_extension(self):
        code = "\n".join(f"export function f{i}() {{ return {i}; }}" for i in range(15))
        test = new_file("src/date-utils.spec.tsx", "it('a', () => { expect(f1()).toBe(1); });")
        self.assertNotIn("TEST-UNCOVERED-FILE", self.rules(new_file("src/dateUtils.ts", code), test))
        self.assertIn("TEST-UNCOVERED-FILE", self.rules(new_file("src/money.ts", code), test))

    def test_skips(self):
        for t in ('[Fact(Skip = "slow (CI)")]', "    [Ignore]", '[Test, Ignore("flaky")]', "[TestMethod, Ignore]", "[Explicit]",
                  "it.skip('a', () => {", "test.skip(true, 'broken')", "it.skip(name, async () => {", "describe.skip.each([1])(",
                  "test.fixme('a', async () => {", "test.skip()"):
            self.assertTrue(_skips(t, "a.cs" if "[" in t[:5] else "a.ts"), t)
        for t in ("[Fact]", '[Theory(DisplayName = "x")]', "Action.Run(a, Ignore, b)", "var a = new[] { Ignore };",
                  "test.skip(browserName === 'webkit', 'not supported')", "test.skip(shouldSkip('a.png'), 'exists');"):
            self.assertFalse(_skips(t, "a.cs") or _skips(t, "a.ts"), t)

    def test_assertions_of_other_test_libraries(self):
        cs = "[Fact]\npublic void Adds()\n{\n    %s\n}"
        for line in ("Assert.Equal(2, Add(1, 1));", "CollectionAssert.AreEqual(a, b);", "result.Should().Be(2);", "mock.Verify(m => m.Go());"):
            self.assertNotIn("TEST-NO-ASSERT", self.rules(new_file("tests/AddTests.cs", cs % line)), line)
        self.assertIn("TEST-NO-ASSERT", self.rules(new_file("tests/AddTests.cs", cs % "Add(1, 1);")))
        self.assertIn("TEST-NO-ASSERT", self.rules(new_file("tests/AddTests.cs", cs.replace("Adds", "ShouldAdd") % "Add(1, 1);")))

    def test_a_renamed_test_is_not_a_test_without_assertions(self):
        d = edit("src/a.test.ts", "-it('ads', () => {\n+it('adds', () => {\n   expect(add(1, 1)).toBe(2);\n });\n")
        self.assertNotIn("TEST-NO-ASSERT", self.rules(d))
        d = edit("src/a.test.ts", "-it('ads', () => {\n-  expect(add(1, 1)).toBe(2);\n+it('adds', () => {\n+  add(1, 1);\n });\n")
        self.assertIn("TEST-NO-ASSERT", self.rules(d))

    def test_what_counts_as_a_test_case(self):
        for t in ('[Fact(Skip = "x")]', '[Test, Category("a")]', "it.each([1, 2])('a', (n) => {", "it.only('a', () => {", "  it(",
                  "Deno.test('a', () => {", "[RetryableTestMethod(5)]", "[SkippableFact]", "it.for([1])('a', (n) => {"):
            self.assertTrue(TEST_DEF.search(t), t)
        for t in ("[TestFixture]", "submit(", "it.next()", "test.describe('a', () => {"):
            self.assertFalse(TEST_DEF.search(t), t)


class CatalogueTests(unittest.TestCase):
    def test_every_rule_explains_itself(self):
        for r in javascript.RULES:
            self.assertRegex(r.id, r"^(QUAL|TEST|RISK|DOC)-JS-[A-Z-]+$")
            self.assertGreater(len(r.suggestion), 15, r.id)
            self.assertFalse(re.search("[\u2013\u2014]", r.message + r.suggestion), r.id)

    def test_minified_files_are_not_read(self):
        self.assertEqual(lines_of("QUAL-JS-ASYNC-CALLBACK", new_file("src/a.js", "x.forEach(async a => 1);\n" + "a;" * 900)), [])


if __name__ == "__main__":
    unittest.main()
