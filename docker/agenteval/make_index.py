"""Write runs/index.html linking every report found under runs/."""
import html
import json
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "runs")
rows = []
for res in sorted(root.glob("*/results.json")):
    data = json.loads(res.read_text())
    o, m = data["summary"]["overall"], data["meta"]
    pk = o.get("pass^5", o.get("pass^3"))
    rows.append(
        f"<tr><td><a href='{res.parent.name}/report.html'>{html.escape(res.parent.name)}</a></td>"
        f"<td>{html.escape(str(m['agent']))}</td><td>{o['tasks']}/{o['trials']}</td>"
        f"<td>{o['trial_pass_rate'] * 100:.0f}%</td><td>{o.get('pass@5', o.get('pass@3', 0)) * 100:.0f}%</td>"
        f"<td>{'' if pk is None else f'{pk * 100:.0f}%'}</td><td>{o['mean_score']:.3f}</td>"
        f"<td><a href='{res.parent.name}/report.md'>md</a> · <a href='{res.parent.name}/results.json'>json</a></td></tr>"
    )
compare = (root / "compare.txt").read_text() if (root / "compare.txt").exists() else ""
front = (root / "frontier.txt").read_text() if (root / "frontier.txt").exists() else ""
page = f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>agent-eval-kit runs</title>
<style>body{{font:14px/1.5 -apple-system,sans-serif;max-width:1000px;margin:32px auto;padding:0 16px}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:6px 8px;border-bottom:1px solid #eee;text-align:left}}
pre{{background:#f5f5f7;padding:12px;border-radius:6px;overflow:auto}}</style></head><body>
<h1>agent-eval-kit runs</h1>
<p>Each row is one agent evaluated on the demo suite. Open a report for per-task and per-trial detail.</p>
<table><tr><th>Run</th><th>Agent</th><th>Tasks/trials</th><th>Pass rate</th><th>pass@k</th><th>pass^k</th><th>Mean score</th><th>Files</th></tr>
{''.join(rows) or '<tr><td colspan=8>No runs yet</td></tr>'}</table>
{f'<h2>Regression check</h2><pre>{html.escape(compare)}</pre>' if compare else ''}
{f'<h2>Cost vs pass rate</h2><pre>{html.escape(front)}</pre>' if front else ''}
</body></html>"""
(root / "index.html").write_text(page)
