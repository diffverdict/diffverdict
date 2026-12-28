#!/usr/bin/env python3
"""Compare two `diffverdict backtest` reports PR by PR, so a rule change shows its real-history cost.

    python3 scripts/backtest_diff.py benchmark/backtest/public-v6.json /tmp/public-new.json
    python3 scripts/backtest_diff.py OLD.json NEW.json --all        # list every flip, not just the worst 25
    python3 scripts/backtest_diff.py OLD.json NEW.json --no-titles  # for private reports: ids only

To compare two configurations of one engine in a single run, use `diffverdict backtest --compare-config`.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from diffverdict.backtest_compare import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
