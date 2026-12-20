"""Build dist/diffverdict-skill.zip: a Claude skill (claude.ai, Claude Desktop, API) bundling DiffVerdict.

    python3 integrations/claude-ai-skill/build.py

Layout inside the zip:  diffverdict/SKILL.md, diffverdict/diffverdict/<package>
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SKIP_DIRS = {"__pycache__", "static"}   # the web UI is not needed inside a skill


def build(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    pkg = ROOT / "diffverdict"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(HERE / "SKILL.md", "diffverdict/SKILL.md")
        for f in sorted(pkg.rglob("*")):
            rel = f.relative_to(pkg)
            if f.is_dir() or SKIP_DIRS & set(rel.parts) or f.suffix == ".pyc":
                continue
            z.write(f, f"diffverdict/diffverdict/{rel.as_posix()}")
    return out


if __name__ == "__main__":
    path = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "diffverdict-skill.zip")
    print(f"wrote {path}")
