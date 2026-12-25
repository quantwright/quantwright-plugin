# SPDX-License-Identifier: MIT
"""Plumbing the three lab cases share: reading a case, loading its market, and the faded steps' blanks.

Synthetic, not real prices. Nothing here is a learning step; the steps are in each case's worked.py.

Run a step file with the kit on PYTHONPATH, for example `PYTHONPATH=<kit folder> python3 lab/SIM-ZERO/worked.py`.
If that python3 lacks numpy or pyarrow, this module starts the file again with qwk's own Python (the venv the
kit sets up, found the way hooks/qwk finds it).
"""
from __future__ import annotations

import glob
import json
import os
import sys
from pathlib import Path

NEEDS = ("This step needs numpy, pyarrow and the kit (quantwright) on PYTHONPATH. Run it as "
         "PYTHONPATH=<kit folder> python3 {file}; README.md beside cases.json has the line. Nothing was counted.")


def _qwk_python() -> str | None:
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    found = [os.path.join(data, "venv", "bin", "python")] if data else []
    found += sorted(glob.glob(os.path.expanduser("~/.claude/plugins/data/quantwright*/venv/bin/python")))
    return next((p for p in found if os.access(p, os.X_OK)), None)


try:
    import numpy as np
    import pyarrow.parquet as pq
    from quantwright.sim import HOLDOUT_SHARE, LABEL
except ImportError:
    py = _qwk_python()
    if py and not os.environ.get("QWK_LAB_REEXEC") and os.path.realpath(py) != os.path.realpath(sys.executable):
        os.execve(py, [py, *sys.argv], {**os.environ, "QWK_LAB_REEXEC": "1"})
    sys.exit(NEEDS.format(file=sys.argv[0] if sys.argv and sys.argv[0] else "<step file>"))

HERE = Path(__file__).resolve().parent


def lab_doc() -> dict:
    return json.loads((HERE / "cases.json").read_text(encoding="utf-8"))


def case(case_id: str) -> dict:
    return next(c for c in lab_doc()["cases"] if c["id"] == case_id)


def cut(c: dict) -> int:
    """Where the visible bars end and the hold-out begins (qwk sim's own split)."""
    return int(round(c["sim"]["bars"] * (1 - HOLDOUT_SHARE)))


def load(c: dict, market: Path) -> tuple[np.ndarray, bool]:
    """The case's closes: the visible bars, then the hold-out if you have taken your one look.

    Returns (closes, has_holdout). Refuses a market built with another seed, edge or length than the case's.
    """
    meta_path = market / "SIM.json"
    if not meta_path.exists():
        sys.exit(f"No market at {market}. Build it first: {c['build']}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    want = c["sim"]
    if (meta.get("seed"), meta.get("bars"), float(meta.get("edge", 0))) != (want["seed"], want["bars"], float(want["edge"])):
        sys.exit(f"The market at {market} was built with seed {meta.get('seed')}, edge {meta.get('edge')} and "
                 f"{meta.get('bars')} bars, not this case's. Build it again: {c['build']}")
    close = pq.read_table(market / "bars.parquet").column("close").to_numpy()
    hold = market / "holdout.parquet"
    if hold.exists():
        close = np.concatenate([close, pq.read_table(hold).column("close").to_numpy()])
    return close, hold.exists()


def todo(hint: str):
    """A blank in a faded step: it stops the run and says what to write."""
    sys.exit(f"TODO(human): {hint} Write it in, then run the file again.")

