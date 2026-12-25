"""`IN (?, ?, ?)` built for a list is the safe way to write it: only markers go into the string."""
import unittest

from tests.test_rules_v6 import added, rules

RUN = 'conn.execute(f"DELETE FROM events WHERE id IN ({marks})", ids)'
JS_RUN = "db.query(`SELECT a FROM events WHERE id IN (${marks})`, ids);"


def sqli(path, *lines):
    return [f.severity.value for f in rules(added(path, *lines))[1].findings if f.rule == "SEC-SQLI"]


class PlaceholderLists(unittest.TestCase):
    def test_only_markers(self):
        for path, lines in (
            ("app/a.py", ['marks = ",".join("?" * len(ids))', "with conn:", "    " + RUN]),
            ("app/a.py", ['marks = ", ".join(["%s"] * len(ids))', RUN]),
            ("app/a.py", ['marks = ",".join("?" for _ in ids)', RUN]),
            ("app/a.py", ['conn.execute(f"DELETE FROM events WHERE id IN ({\',\'.join(\'?\' * len(ids))})", ids)']),
            ("app/a.js", ["const marks = ids.map(() => '?').join(',');", JS_RUN]),
            ("app/a.py", ['conn.execute(f"SELECT a FROM events WHERE id IN ({_placeholders(ids)})", ids)']),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(sqli(path, *lines), [])

    def test_values_in_the_string(self):
        for path, lines in (
            ("app/a.py", [RUN]),                                                    # unknown where it comes from
            ("app/a.py", ['marks = ",".join(ids)', RUN]),
            ("app/a.py", ['marks = ",".join(f"\'{i}\'" for i in ids)', RUN]),
            ("app/a.py", ['marks = ",".join("?" * len(ids))', 'marks = ",".join(ids)', RUN]),
            ("app/a.py", ['marks = ",".join("?" * len(ids))', "marks += extra", RUN]),
            ("app/a.py", ['marks = ",".join("?" * len(ids))',
                          'conn.execute(f"DELETE FROM events WHERE id IN ({marks}) AND kind = \'{kind}\'", ids)']),
            ("app/a.py", ['marks = ",".join("?" * len(ids)) + extra', RUN]),
            ("app/a.py", ['placeholders = ",".join(ids)', RUN.replace("marks", "placeholders")]),
            ("app/a.js", ["const marks = ids.join(',');", JS_RUN]),
            ("app/a.js", ["const marks = ids.map(i => i).join(',');", JS_RUN]),
        ):
            with self.subTest(lines=lines):
                self.assertTrue(sqli(path, *lines))


if __name__ == "__main__":
    unittest.main()
