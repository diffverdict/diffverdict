"""The Python language pack: every rule with the defect it is for and the code that only looks like it."""
import time
import unittest

from diffverdict import langs
from diffverdict.engine import ReviewEngine
from diffverdict.langs import python as pack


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
    RULE = ""
    PATH = "shop/orders.py"

    def hits(self, code, path="", diff=new_file, rule=""):
        return [f for f in findings(diff(code, path or self.PATH)) if f.rule == (rule or self.RULE)]

    def fires(self, code, **kw):
        self.assertTrue(self.hits(code, **kw), code)

    def quiet(self, code, **kw):
        self.assertEqual([f.message for f in self.hits(code, **kw)], [], code)


class SharedDefault(Base):
    RULE = "QUAL-PY-SHARED-DEFAULT"

    def test_changed_default(self):
        for body in ("items.append(x)", "items[x] = 1", "items += [x]", "del items[x]", "if x:\n        items.update(x)"):
            got = self.hits(f"def add(x, items=[]):\n    {body}\n")
            self.assertEqual([f.severity.value for f in got], ["medium"], body)

    def test_kept_or_returned_default_is_a_nudge(self):
        for body in ("self.items = items", "self.items: list[str] = items", "return items"):
            got = self.hits(f"class A:\n    def set(\n        self,\n        items: list[str] = [],\n    ):\n        {body}\n")
            self.assertEqual([(f.severity.value, f.line) for f in got], [("low", 4)], body)

    def test_harmless_defaults(self):
        self.quiet("def total(items=[]):\n    return sum(items)\n")
        self.quiet("def add(x, items=[]):\n    items = list(items)\n    items.append(x)\n    return items\n")
        self.quiet("def add(x, items=None):\n    items = items or []\n    items.append(x)\n")
        self.quiet("def load(key, _cache={}):\n    _cache[key] = 1\n")
        self.quiet("def add(x, items=()):\n    self.items = items\n")
        self.quiet("def add(x, items=[]):\n    self.items.append(x)\n    other.items = 1\n")

    def test_the_time_the_module_was_loaded(self):
        self.fires("def report(start=datetime.now()):\n    return start\n")
        self.fires("def report(\n    a,\n    start: float = time.time(),\n):\n    return start\n")
        self.fires("class Order(Base):\n    created = Column(DateTime, default=datetime.utcnow())\n")
        self.fires("class Order(models.Model):\n    created = models.DateTimeField(default=timezone.now())\n")
        self.fires("@dataclass\nclass Order:\n    created: datetime = datetime.now(timezone.utc)\n")

    def test_passing_the_function_is_right(self):
        self.quiet("class Order(models.Model):\n    created = models.DateTimeField(default=timezone.now)\n")
        self.quiet("@dataclass\nclass Order:\n    created: datetime = field(default_factory=datetime.now)\n")
        self.quiet("class Order(Base):\n    created = Column(DateTime, default=lambda: datetime.now(UTC))\n")
        self.quiet("def report():\n    start: datetime = datetime.now()\n    return start\n")
        self.quiet("STARTED = time.time()\n")


class ChangedInLoop(Base):
    RULE = "QUAL-PY-CHANGED-IN-LOOP"

    def test_removal(self):
        self.fires("def f(files):\n    for f in files:\n        if gone(f):\n            files.remove(f)\n")
        self.fires("for key in self.cache:\n    del self.cache[key]\n")
        self.fires("for key, value in env.items():\n    if not value:\n        env.pop(key)\n")

    def test_a_copy_or_the_end_of_the_loop(self):
        self.quiet("for f in list(files):\n    files.remove(f)\n")
        self.quiet("for f in files[:]:\n    files.remove(f)\n")
        self.quiet("for f in files:\n    if f == x:\n        files.remove(f)\n        break\n")
        self.quiet("def f():\n    for f in files:\n        if f == x:\n            if f.old:\n                files.remove(f)\n"
                   "            return f\n")
        self.quiet("for node in queue:\n    queue.append(node.child)\n")
        self.quiet("for group in groups:\n    del groups[group][0]\n    other.groups.remove(group)\n")


class Asyncio(Base):
    def test_task_dropped(self):
        rule = "QUAL-PY-TASK-DROPPED"
        self.fires("async def f():\n    asyncio.create_task(send(mail))\n", rule=rule)
        self.fires("from asyncio import create_task\n\nasync def f():\n    create_task(send(mail))\n", rule=rule)
        self.quiet('def f(db):\n    create_task(db, "Write docs")\n', rule=rule)      # a to-do app's own function
        self.fires("def f(self):\n    self.loop.create_task(\n        send(mail),\n    )\n", rule=rule)
        for body in ("task = asyncio.create_task(send(mail))", "await asyncio.create_task(send(mail))",
                     "tg.create_task(send(mail))", "tasks.add(asyncio.create_task(send(mail)))",
                     "asyncio.create_task(send(mail)).add_done_callback(done)", "return asyncio.create_task(send(mail))"):
            self.quiet(f"async def f():\n    {body}\n", rule=rule)

    def test_not_awaited(self):
        rule = "QUAL-PY-NOT-AWAITED"
        cls = "class A:\n    {}async def log(self, x):\n        {}\n\n    async def run(self):\n        {}\n"
        self.fires(cls.format("", "await go(x)", "self.log(1)"), rule=rule)
        self.fires("async def log(x):\n    await go(x)\n\ndef run():\n    log(1)\n", rule=rule)
        self.quiet(cls.format("", "await go(x)", "await self.log(1)"), rule=rule)
        self.quiet(cls.format("", "await go(x)", "t = self.log(1)"), rule=rule)
        self.quiet(cls.format("", "await go(x)", "self.other.log(1)"), rule=rule)
        self.quiet(cls.format("@background\n    ", "await go(x)", "self.log(1)"), rule=rule)
        self.quiet("async def log(x):\n    await go(x)\n\nclass A:\n    def log(self): ...\n    def run(self):\n"
                   "        self.log()\n", rule=rule)
        self.quiet("def log(x):\n    go(x)\n\nasync def run():\n    log(1)\n", rule=rule)

    def test_blocking_call(self):
        rule = "QUAL-PY-BLOCKS-LOOP"
        for call in ("time.sleep(1)", "r = requests.get(url, timeout=5)", "httpx.get(url)", "subprocess.run(cmd)"):
            self.fires(f"import requests\nasync def f():\n    if x:\n        {call}\n", rule=rule)
        for call in ("await asyncio.sleep(1)", "await asyncio.to_thread(subprocess.run, cmd)", "await client.get(url)",
                     "await loop.run_in_executor(None, lambda: requests.get(url))",
                     "def work():\n            time.sleep(1)"):
            self.quiet(f"import requests\nasync def f():\n    if x:\n        {call}\n", rule=rule)
        self.quiet("def f():\n    time.sleep(1)\n", rule=rule)


class NoTimeout(Base):
    RULE = "QUAL-PY-NO-TIMEOUT"

    def test_requests_without_timeout(self):
        self.fires("import requests\n\ndef f(url):\n    return requests.get(url)\n")
        self.fires("import requests\n\ndef f(url):\n    return requests.post(\n        url,\n        json={'a': 1},\n    )\n")

    def test_with_one_or_not_the_library(self):
        self.quiet("import requests\n\ndef f(url):\n    return requests.get(\n        url,\n        timeout=5,\n    )\n")
        self.quiet("import requests\n\ndef f(url, **kw):\n    return requests.get(url, **kw)\n")
        self.quiet("import requests\n\ndef f(url):\n    return session.get(url)\n")
        self.quiet("def f(requests, key):\n    return requests.get(key)\n")
        self.quiet("def f(key):\n    return self.requests.get(key)\n")
        self.quiet(" def f(key):\n+    return requests.get(key, {})\n", diff=change)
        self.quiet("import requests\n\nrequests.get(url)\n", path="examples/fetch.py")

    def test_async_code_gets_one_finding(self):
        code = "import requests\n\nasync def f(url):\n    return requests.get(url)\n"
        self.quiet(code)
        self.fires(code, rule="QUAL-PY-BLOCKS-LOOP")


class MissingF(Base):
    RULE = "QUAL-PY-MISSING-F"

    def test_braces_next_to_the_variable(self):
        self.fires('def f(plan):\n    raise ValueError("unknown plan {plan}")\n')
        self.fires('def f(plan):\n    raise ValueError(\n        f"plan {plan} "\n        "is not {plan.kind!r}"\n    )\n')
        self.fires('def f():\n    for row in rows:\n        logger.error("bad row: {row}")\n')
        self.fires('def f():\n    try:\n        go()\n    except OSError as e:\n        print("failed: {e}")\n')

    def test_filled_in_later_or_not_a_variable(self):
        for body in ('raise ValueError(f"unknown plan {plan}")', 'raise ValueError("unknown plan {plan}".format(plan=plan))',
                     'logger.info("plan {plan}", plan=plan)', 'raise Problem("unknown {plan}", {"plan": plan})',
                     'raise ValueError("use {{plan}}")', 'raise ValueError("unknown {name}")',
                     'raise ValueError("expected plans/{plan}")', 'raise ValueError("only the {plan} placeholder")',
                     'url = "https://x/{plan}"', 'raise ValueError(f"bad {plan}" "ok")'):
            self.quiet(f"def f(plan):\n    {body}\n")


class Encoding(Base):
    RULE = "QUAL-PY-ENCODING"

    def test_unicode_in_the_machines_encoding(self):
        self.fires('def f(p):\n    with open(p, "w") as out:\n        json.dump(data, out, ensure_ascii=False)\n')
        self.fires("p.write_text(json.dumps(data, ensure_ascii=False))\n")

    def test_said_so_or_no_text_file(self):
        self.quiet('with open(p, "w", encoding="utf-8") as out:\n    json.dump(data, out, ensure_ascii=False)\n')
        self.quiet('with open(p, "wb") as out:\n    out.write(json.dumps(data, ensure_ascii=False).encode())\n')
        self.quiet('with archive.open(p, "w") as out:\n    out.write(json.dumps(data, ensure_ascii=False).encode())\n')
        self.quiet('with open(p, "w") as out:\n    json.dump(data, out)\n')
        self.quiet("def f():\n    return json.dumps(data, ensure_ascii=False)\n")


class AssertAfterRaise(Base):
    RULE = "TEST-PY-ASSERT-AFTER-RAISE"
    PATH = "tests/test_orders.py"

    def test_checks_that_never_run(self):
        got = self.hits("def test_x():\n    with pytest.raises(ValueError) as err:\n        parse('x')\n"
                        "        assert 'x' in str(err.value)\n        assert err.value.code == 3\n")
        self.assertEqual([f.line for f in got], [4])
        self.fires("class T(TestCase):\n    def test_x(self):\n        with self.assertRaises(ValueError):\n"
                   "            parse('x')\n            self.assertEqual(calls, 1)\n")

    def test_checks_that_do(self):
        for body in ("parse('x')\n    assert 'x' in str(err.value)", "assert parse('x') == 1",
                     "row = parse('x')\n        assert row.total", "assert ready == 1\n        parse('x')"):
            self.quiet(f"def test_x():\n    with pytest.raises(ValueError) as err:\n        {body}\n")
        self.quiet("def test_x():\n    with pytest.raises(AssertionError):\n        a = f()\n        assert a == 2\n")


class Migrations(Base):
    PATH = "shop/migrations/0007_fill_slugs.py"
    HEAD = "class Migration(migrations.Migration):\n    operations = [\n        %s,\n    ]\n"

    def test_no_reverse(self):
        rule = "RISK-PY-NO-REVERSE"
        for call in ("migrations.RunPython(fill)", "migrations.RunPython(\n            code=fill,\n            elidable=True,\n        )"):
            self.fires(self.HEAD % call, rule=rule)
        for call in ("migrations.RunPython(fill, unfill)", "migrations.RunPython(fill, reverse_code=unfill)",
                     "migrations.RunPython(fill, migrations.RunPython.noop)", "migrations.RunPython(*both)"):
            self.quiet(self.HEAD % call, rule=rule)

    def test_live_model(self):
        rule = "RISK-PY-LIVE-MODEL"
        use = "\ndef fill(apps, schema_editor):\n    {}for o in Order.objects.all():\n        o.save()\n"
        self.fires("from shop.models import Order\n" + use.format(""), rule=rule)
        self.quiet(use.format("Order = apps.get_model('shop', 'Order')\n    "), rule=rule)
        self.quiet("from shop.models import upload_path\nfrom django.db import models\n", rule=rule)
        self.quiet("from shop.models import Order\n" + use.format(""), rule=rule, path="shop/fill.py")


class ParamDrift(Base):
    RULE = "DOC-PY-PARAM-DRIFT"
    GOOGLE = 'def load({}):\n    """Read it.\n\n    Args:\n        {}\n\n    Returns:\n        rows: all of them\n    """\n'

    def test_entry_without_a_parameter(self):
        self.fires(self.GOOGLE.format("path", "filename: the file to read"))
        self.fires(self.GOOGLE.format("path: str", "path (str): the file\n            name: not an entry\n        mode: gone"))
        self.fires('def load(path):\n    """Read it.\n\n    :param str filename: the file\n    """\n')

    def test_entries_that_match(self):
        self.quiet(self.GOOGLE.format("path", "path: the file to read\n            note: a remark"))
        self.quiet(self.GOOGLE.format("path, **kwargs", "mode: passed on"))
        self.quiet(self.GOOGLE.format("path, *names", "path: the file\n        *names: columns"))
        self.quiet('def load(path):\n    """Read it.\n\n    :param path str: the file\n    """\n')

    def test_a_renamed_parameter_leaves_the_docstring_behind(self):
        got = self.hits('-def load(filename):\n+def load(path):\n     """Read it.\n \n     Args:\n'
                        '         filename: the file\n     """\n', diff=change)
        self.assertEqual([f.line for f in got], [10])
        self.quiet(' def load(path):\n     """Read it.\n \n     Args:\n         filename: the file\n     """\n+    go()\n',
                   diff=change)


class Reading(Base):
    """The statement reader under the rules."""
    RULE = "QUAL-PY-NO-TIMEOUT"

    def test_text_is_not_code(self):
        self.quiet('import requests\nHELP = """\nfirst call\nrequests.get(url)\n"""\n')
        self.quiet("import requests\n# requests.get(url)\nx = 'requests.get(url)'\n")

    def test_only_new_lines(self):
        self.quiet(" import requests\n requests.get(url)\n+x = 1\n", diff=change)
        self.quiet("-r = requests.get(url)\n+if x:\n+    r = requests.get(url)\n", diff=change)     # moved
        self.fires(" import requests\n+requests.get(url)\n", diff=change)

    def test_a_hunk_that_starts_inside_a_call(self):
        self.fires("     a,\n )\n+requests.get(url)\n", diff=change)
        self.fires(" call(a,\n def f(url):\n+    requests.get(url)\n", diff=change)

    def test_odd_input_stays_fast_and_does_not_raise(self):
        deep = "\n".join(" " * i + "if x:" for i in range(300))
        cases = ["x = (" * 3000, "requests.get(" * 2000, "a" * 200_000, '"' * 5001, "def f(" + "a=[], " * 3000 + "): pass",
                 "raise X(" + '"{a}" ' * 5000 + ")", "for x in " + "a." * 5000, deep,
                 'def f(a):\n    """x\n\n    :param ' + "a " * 20000 + '\n    """',
                 "import requests\nasync def f(a):\n" + '    raise X("{a}")\n    requests.get(a)\n' * 3000]
        for code in cases:
            t = time.perf_counter()
            for path in ("a.py", "tests/test_a.py", "a/migrations/0001_a.py"):
                pr = ReviewEngine().review_diff(new_file(code, path), title="feat: x", description="")
                self.assertIsNotNone(pr)
            self.assertLess(time.perf_counter() - t, 20, code[:40])


class Pack(unittest.TestCase):
    def test_registered_and_explained(self):
        for r in pack.RULES:
            self.assertIn(r, langs._rules())
            self.assertTrue(r.message and r.suggestion, r.id)
            self.assertIn(r.severity.value, ("low", "medium"), r.id)


if __name__ == "__main__":
    unittest.main()
