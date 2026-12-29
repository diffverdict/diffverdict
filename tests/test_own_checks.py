"""The false alarms that failed DiffVerdict's review of its own pull requests, December 2026 (decision 0033).
Each one sits next to the dangerous code that looks like it and must still block."""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from diffverdict import js_flow  # noqa: E402
from diffverdict.pillars.security import TAINT_SOURCE  # noqa: E402
import test_false_blocks  # noqa: E402

READ = "const q = new URLSearchParams(location.search).get('q');"
FAR = ("", "", "", "", "")      # further than the three lines in which any read counts


class OwnCheckTests(unittest.TestCase):
    level, check = test_false_blocks.FalseBlockTests.level, test_false_blocks.FalseBlockTests.check

    # -- HTML built in a page that also reads its address --------------------------------------
    def test_a_value_without_user_input_asks(self):
        self.check("SEC-XSS", "high",
                   ("web/a.js", READ, *FAR, "try { await load(); } catch (e) { box.innerHTML = errBox(e); }"),
                   ("web/a.js", READ, *FAR, "list.innerHTML = TABS.map(t => `<b>${t.name}</b>`).join('');"),
                   ("web/a.html", "<script>", READ, *FAR, "main.insertAdjacentHTML('beforeend', row(item));"),
                   ("web/a.js", READ, *FAR, "main.innerHTML = head('Results') + `<i>${esc(q)}</i>`;"),
                   ("web/a.js", "function errBox(e) {", "  const link = location.hash.startsWith('#/b') ? '' : LINK;",
                    "  return `<b>${esc(e)}${link}</b>`;", "}", *FAR, "box.innerHTML = errBox(e);"),
                   # `q` in one function isn't the `q` of another
                   ("web/a.js", "function route() {", "  " + READ, "}", *FAR, "function draw(rows) {",
                    "  const q = rows[0];", *FAR, "  box.innerHTML = q.html;", "}"))

    def test_user_input_is_followed_to_the_page(self):
        for flow in (("box.innerHTML = q;",),
                     ("box.innerHTML = `<b>${q}</b>`;",),
                     ("box.innerHTML = `<b>${on ? `<i>${q}</i>` : ''}</b>`;",),
                     ("box.innerHTML = esc(title) + q;",),
                     ("const label = 'Results for ' + q;", *FAR, "box.innerHTML = label;"),
                     ("let label;", "label = q;", *FAR, "box.insertAdjacentHTML('beforeend', label);"),
                     ("state.query = q;", *FAR, "box.innerHTML = state.query;"),
                     ("const {name, page} = parse(q);", *FAR, "box.innerHTML = name;"),
                     ("function show(msg) {", *FAR, "  box.innerHTML = msg;", "}", *FAR, "show(q);"),
                     ("const show = msg => {", *FAR, "  box.innerHTML = msg;", "};", *FAR, "show(q);"),
                     ("q.split(',').forEach(part => {", *FAR, "  box.innerHTML = part;", "});"),
                     ("q.split(',')", "  .map(trim)", "  .forEach(function (part) {", *FAR, "  box.innerHTML = part;", "});"),
                     ("for (const part of q.split(',')) {", *FAR, "  box.innerHTML = part;", "}"),
                     ("function draw() {", *FAR, "  box.innerHTML = q;", "}"),
                     ("function label() {", "  return 'Results for ' + q;", "}", *FAR, "box.innerHTML = label();"),
                     ("const label = () => `<b>${q}</b>`;", *FAR, "box.innerHTML = `${label()}`;"),
                     ("const rows = [];", "rows.push(q);", *FAR, "box.innerHTML = [...rows].join('');"),
                     ("const [name, setName] = useState('');", "useEffect(() => setName(q));", *FAR,
                      "return <div dangerouslySetInnerHTML={{__html: name}} />;"),
                     ("class Page {", "  private name: string = q;", *FAR, "  draw() {", "    box.innerHTML = this.name;", "  }", "}"),
                     ("export default {", "  data() {", "    return {name: q};", "  },", *FAR, "  show() {",
                      "    box.innerHTML = this.name;", "  }", "}"),
                     ("class Page {", "  show(msg) {", *FAR, "    box.innerHTML = msg;", "  }", "  run() {", "    this.show(q);",
                      "  }", "}"),
                     ("const name = isDemo()", "  ? 'demo'", "  : q;", *FAR, "box.innerHTML = name;"),
                     ("const name = escapeRegExp(q);", *FAR, "box.innerHTML = name;"),
                     ("let name = '';", "name ||= q;", *FAR, "box.innerHTML = name;"),
                     ("const all: Record<string, string> = parse(q);", *FAR, "box.innerHTML = all.name;"),
                     ("export const name = q;", *FAR, "function draw() {", *FAR, "  box.innerHTML = name;", "}"),
                     ("document.write(q);",),
                     ("return <div dangerouslySetInnerHTML={{__html: q}} />;",)):
            self.check("SEC-XSS", "block", ("web/a.js", READ, *FAR, *flow))
        self.check("SEC-XSS", "block", ("web/a.html", "<script>", "  " + READ, *FAR, "  box.innerHTML = q;", "</script>"))

    def test_an_unclosed_or_long_line_does_not_stall(self):
        for text in ("x = `${", "a=>", "f(", "esc(", "{", "a,b=", "function f(a) {f(", "(", "const {"):
            for size in (js_flow.LONGEST, 20 * js_flow.LONGEST):
                start = time.perf_counter()
                js_flow.reads_user_input("q", [(text * size)[:size], "q = 1"], 1, TAINT_SOURCE)
                self.assertLess(time.perf_counter() - start, 5, (text, size))
        start = time.perf_counter()
        self.assertTrue(js_flow.reads_user_input("q", [("a=>" * 100)] * 5000, 1, TAINT_SOURCE))
        self.assertLess(time.perf_counter() - start, 20)

    # -- examples in tests ---------------------------------------------------------------------
    def test_examples_in_a_test_string(self):
        said, none = "Certainly" + "! Here you go", "algorithms: ['no" + "ne']"
        self.check("AI-CHAT-LEAK", "high", ("tests/test_a.py", f'answer = "{said}"'))
        self.check("AI-CHAT-LEAK", "block", ("tests/test_a.py", f"# {said}"), ("tests/test_a.py", said),
                   ("app/a.py", f'answer = "{said}"'))
        self.check("SEC-JWT-NONE", "high", ("tests/test_a.py", f'code = "jwt.verify(t, k, {{{none}}})"'))
        self.check("SEC-JWT-NONE", "block", ("tests/a.test.js", f"jwt.verify(t, k, {{{none}}})"),
                   ("tests/test_a.py", 'jwt.decode(t, options={"verify_sig' + 'nature": False})'),
                   ("src/a.js", f'code = "jwt.verify(t, k, {{{none}}})"'))

    # -- code that is shown, not run -----------------------------------------------------------
    def test_sql_shown_on_a_page_or_in_an_image(self):
        sql = 'db.execute("SELECT * FROM users WHERE id = " + uid)'
        self.check("SEC-SQLI", "none", ("a/banner.svg", f'<text x="1">- {sql}</text>'),
                   ("a/index.html", f"<pre><code>{sql}</code></pre>"))
        self.check("SEC-SQLI", "block", ("a/k.html", f"<pre onclick='{sql}'>run</pre>"),
                   ("a/k.html", f"s = '<pre>'; {sql}; e = '</pre>';"), ("a/k.html", f"<code>{{{sql}}}</code>"))
        self.check("SEC-SQLI", "block", ("a/index.html", f"<script>{sql}</script>"), ("a/index.html", sql),
                   ("a/index.html", f"<code>x</code><script>{sql}</script>"), ("a/index.html", f"<code><%= {sql} %></code>"),
                   ("a/index.html", f"<code>{{{{ {sql} }}}}</code>"), ("a/run.php", f"<code>{sql}</code>"))


if __name__ == "__main__":
    unittest.main()
