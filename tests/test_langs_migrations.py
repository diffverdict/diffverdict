"""Migrations on live tables, stubs that report success, a shared EF Core context, and the gate that adds up
likely defects."""
import os
import sys
import time
import unittest

from diffverdict.config import load_config
from diffverdict.engine import ReviewEngine
from diffverdict.langs import stubs

sys.path.insert(0, os.path.dirname(__file__))
from test_langs_csharp import findings, new_file  # noqa: E402

SQL = "db/migrations/0042_change.up.sql"
PY = "alembic/versions/42_change.py"
RB = "db/migrate/20260101_change.rb"


class Base(unittest.TestCase):
    RULE = PATH = ""

    def rules(self, code, path=""):
        return [f.rule for f in findings(new_file(code, path or self.PATH))]

    def fires(self, code, path=""):
        self.assertIn(self.RULE, self.rules(code, path), code)

    def quiet(self, code, path=""):
        self.assertNotIn(self.RULE, self.rules(code, path), code)


def alembic(up: str, down: str = "pass") -> str:
    return f"from alembic import op\nimport sqlalchemy as sa\n\ndef upgrade():\n    {up}\n\ndef downgrade():\n    {down}"


class RequiredColumn(Base):
    RULE, PATH = "RISK-DB-REQUIRED-COLUMN", SQL

    def test_sql(self):
        self.fires("ALTER TABLE orders ADD COLUMN region text NOT NULL;")
        self.fires('ALTER TABLE "orders"\n  ADD COLUMN "note" text,\n  ADD COLUMN "region" numeric(10, 2) NOT NULL;')

    def test_comments_are_not_part_of_a_statement(self):
        self.fires("-- AlterTable\nALTER TABLE orders ADD COLUMN region text NOT NULL; -- no default yet")
        self.fires("/* the region,\n   default later */\nALTER TABLE orders ADD COLUMN region text NOT NULL;")
        self.fires("-- Rollback: drop the column\nALTER TABLE orders ADD COLUMN region text NOT NULL;")
        self.fires("-- Down time: none\nALTER TABLE orders ADD COLUMN region text NOT NULL;")
        self.quiet("-- Down\nALTER TABLE orders ADD COLUMN region text NOT NULL;")
        self.quiet("ALTER TABLE orders ADD COLUMN region text NOT NULL DEFAULT '--';")

    def test_sql_that_works(self):
        for code in ("ALTER TABLE orders ADD COLUMN region text NOT NULL DEFAULT 'eu';",
                     "ALTER TABLE orders ADD COLUMN region text;",
                     "ALTER TABLE orders ADD COLUMN a int CHECK (a IS NOT NULL OR b IS NOT NULL);",
                     "ALTER TABLE orders ADD COLUMN n bigserial NOT NULL;",
                     "ALTER TABLE orders ADD COLUMN a text, ALTER COLUMN b SET NOT NULL;",
                     "ALTER TABLE orders ADD CONSTRAINT region_set CHECK (region IS NOT NULL);",
                     "ALTER TABLE `orders` ADD COLUMN `region` varchar(9) NOT NULL;",             # MySQL fills in ''
                     "CREATE TABLE orders (id int);\nALTER TABLE orders ADD COLUMN region text NOT NULL;",
                     "TRUNCATE orders;\nALTER TABLE orders ADD COLUMN region text NOT NULL;",
                     "-- +goose Down\nALTER TABLE orders ADD COLUMN region text NOT NULL;"):
            self.quiet(code)
        self.quiet("ALTER TABLE orders ADD COLUMN region text NOT NULL;", "db/migrations/0042_change.down.sql")
        self.quiet("ALTER TABLE orders ADD COLUMN region text NOT NULL;", "docs/example.sql")

    def test_alembic(self):
        add = 'op.add_column("orders", sa.Column("region", sa.String(), nullable=False{}))'
        self.fires(alembic(add.format("")), PY)
        self.fires(alembic(add.format("").replace('"', "'")), PY)
        self.quiet(alembic(add.format(', server_default="eu"')), PY)
        self.quiet(alembic("pass", add.format("")), PY)
        self.quiet(alembic(add.format("").replace('"orders"', "TABLE")), PY)

    def test_rails(self):
        code = "class Change < ActiveRecord::Migration[7.1]\n  def change\n    {}\n  end\nend"
        self.fires(code.format("add_column :orders, :region, :string, null: false"), RB)
        self.quiet(code.format('add_column :orders, :region, :string, null: false, default: "eu"'), RB)
        self.quiet(code.format("create_table :orders do |t|\n    end\n    add_column :orders, :region, :string, null: false"),
                   RB)


class Rename(Base):
    RULE, PATH = "RISK-DB-RENAME", SQL

    def test_fires(self):
        self.fires("ALTER TABLE orders RENAME COLUMN total TO amount;")
        self.fires("ALTER TABLE orders RENAME TO purchases;")
        self.fires(alembic('op.alter_column("orders", "total", new_column_name="amount")'), PY)
        self.fires(alembic("op.alter_column('orders', 'total', new_column_name='amount')"), PY)
        self.fires("def change\n  rename_column :orders, :total, :amount\nend", RB)

    def test_scratch_names_and_other_renames(self):
        for code in ("ALTER TABLE orders ADD COLUMN total2 int;\nALTER TABLE orders RENAME COLUMN total2 TO total;",
                     "ALTER TABLE orders_new RENAME TO orders;",
                     "ALTER TABLE orders RENAME CONSTRAINT a TO b;",
                     "ALTER INDEX orders_idx RENAME TO orders_user_idx;"):
            self.quiet(code)
        self.quiet(alembic('op.alter_column("orders", "total", nullable=True)'), PY)
        self.quiet(alembic("op.rename_table(old, new)"), PY)


class Lock(Base):
    RULE, PATH = "RISK-DB-LOCK", SQL

    def test_fires_on_postgres(self):
        self.fires("CREATE INDEX orders_user ON public.orders (user_id);")
        self.fires("ALTER TABLE public.orders ADD CONSTRAINT fk FOREIGN KEY (user_id) REFERENCES users(id);")
        self.fires("ALTER TABLE public.orders ALTER COLUMN user_id SET NOT NULL;")
        self.fires(alembic('op.create_index("i", "orders", ["user_id"], postgresql_using="btree")'), PY)

    def test_quiet(self):
        for code in ("CREATE INDEX CONCURRENTLY orders_user ON public.orders (user_id);",
                     "CREATE INDEX orders_user ON orders (user_id);",                       # which database?
                     "CREATE TABLE public.orders (id int);\nCREATE INDEX i ON public.orders (id);",
                     "ALTER TABLE public.orders ADD CONSTRAINT c CHECK (n > 0) NOT VALID;",
                     "ALTER TABLE public.orders VALIDATE CONSTRAINT c;\nALTER TABLE public.orders ALTER COLUMN n SET NOT NULL;",
                     "-- small table, the lock is held for milliseconds\nCREATE INDEX i ON public.orders (id);"):
            self.quiet(code)

    def test_long_statement_is_read_quickly(self):
        start = time.time()
        self.rules("ALTER TABLE a ADD COLUMN " + "x y, ADD COLUMN " * 4000 + "z int;")
        self.assertLess(time.time() - start, 5)


class SharedContext(Base):
    RULE, PATH = "QUAL-CS-DBCONTEXT-PARALLEL", "src/Orders.cs"

    def method(self, body):
        return "public class A {\n    public async Task Run(int id)\n    {\n" + body + "\n    }\n}"

    def test_fires(self):
        for body in ("var a = _db.Orders.ToListAsync();\nvar b = _db.Users\n.CountAsync();\nawait Task.WhenAll(a, b);",
                     "await Task.WhenAll(_db.A.LoadAsync(), _db.B.LoadAsync());",
                     "await Task.WhenAll(ids.Select(async i =>\n{\nvar o = await _context.Orders.FindAsync(i);\n"
                     "await _context.SaveChangesAsync();\n}));"):
            self.fires(self.method(body))

    def test_quiet(self):
        for body in ("var a = await _db.Orders.ToListAsync();\nvar b = await _db.Users.CountAsync();\n"
                     "await Task.WhenAll(Send(a), Send(b));",
                     "await Task.WhenAll(ids.Select(async i =>\n{\nawait using var db = await _factory.CreateDbContextAsync();\n"
                     "await db.Orders.ExecuteDeleteAsync();\n}));",
                     "var a = _db.Orders.CountAsync();\nvar n = await a;\nvar b = _db.Users.CountAsync();\n"
                     "var k = await b;\nawait Task.WhenAll(SendA(), SendB());",
                     "var a = _db.Orders.ToListAsync();\nvar b = _http.GetStringAsync(url);\nawait Task.WhenAll(a, b);",
                     "var rows = await _db.Orders.ToListAsync();\n"
                     "await Task.WhenAll(rows.Select(async r => await _mail.SendAsync(r)));"):
            self.quiet(self.method(body))


class FakeSuccess(Base):
    RULE, PATH = "AI-FAKE-SUCCESS", "app/mail.py"

    def test_fires(self):
        self.fires('def send_mail(to):\n    """Send."""\n    # TODO: implement sending\n    print("to", to)\n    return True')
        self.fires("export async function charge(id: string) {\n  // In a real implementation this would call Stripe\n"
                   "  console.log(id);\n  return { success: true, id };\n}", "src/pay.ts")
        self.fires("public Task<bool> SaveAsync(Order o)\n{\n    // Placeholder\n    return Task.FromResult(true);\n}",
                   "src/Pay.cs")

    def test_quiet(self):
        for code in ("def is_ready():\n    # TODO: implement the real check\n    return True",
                     "def send(to):\n    # TODO: add retries\n    client.send(to)\n    return True",
                     "def send(to):\n    # Everything was sent\n    return True",
                     "def send(to):\n    # TODO: implement\n    raise NotImplementedError"):
            self.quiet(code)
        self.quiet("export async function pay(id: string) {\n  const r = await client.pay(id);\n  if (dryRun) {\n"
                   "    // simulate the call\n    return true;\n  }\n  return r.ok;\n}", "src/pay.ts")
        self.quiet("def send_mail(to):\n    # TODO: implement sending\n    return True", "tests/fakes/mail.py")

    def test_long_lines_are_read_quickly(self):
        start = time.time()
        for line in ("return " + "f(" * 20000, "return a" + ".a" * 20000, "return {" + " " * 20000 + "x"):
            stubs.SUCCESS.match(line)
        self.assertLess(time.time() - start, 2)


class SeveralDefects(unittest.TestCase):
    TWO = ("import asyncio\nimport time\n\n\nasync def push(event, seen=[]):\n    seen.append(event)\n    time.sleep(2)\n")
    THREE = TWO + "    asyncio.create_task(store(event))\n"

    def reasons(self, code, **gates):
        cfg = load_config()
        cfg["gates"].update(gates)
        d = new_file(code, "hooks/push.py")
        r = ReviewEngine(cfg).review_diff(d, title="Push events", description="Events were lost.")
        return [x for x in r.reasons if "likely defects" in x]

    def test_three_ask_for_a_review_and_two_do_not(self):
        self.assertTrue(self.reasons(self.THREE))
        self.assertFalse(self.reasons(self.TWO))

    def test_zero_turns_it_off(self):
        self.assertFalse(self.reasons(self.THREE, review_on_likely_defects=0))


if __name__ == "__main__":
    unittest.main()
