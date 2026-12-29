#!/usr/bin/env python3
"""Claude Code hook of the DiffVerdict plugin: reviews the branch before Claude pushes it or opens a pull request,
and, if asked to, when Claude says it is done. The logic is in diffverdict/agent_hook.py, shared with other agents.

Works as a plugin hook (CLAUDE_PLUGIN_ROOT is set) or copied anywhere inside a DiffVerdict checkout.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or str(Path(__file__).resolve().parents[3])
sys.path.insert(0, ROOT)

from diffverdict.agent_hook import main, pr_text, triggered  # noqa: E402, F401

if __name__ == "__main__":
    sys.exit(main("claude"))
