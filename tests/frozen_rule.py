# SPDX-License-Identifier: MIT
"""A freeze as `qwk rule-freeze` logs it, for the tests of the weeks after it."""
from __future__ import annotations

from quantwright import freeze

UNIT = {"unit_mode": "R", "unit_ret": None, "n_bt": 40}  # what the freeze measured its backtest in
BARS = "session_date,open,high,low,close,volume\n2029-01-01,1,1,1,1,1\n2029-01-02,1,1,1,1,1\n"


def frozen(lab, freeze_id: str | None = None, params: dict | None = None, mode: int = 3, **more) -> dict:
    (lab / ".quant").mkdir(exist_ok=True)
    return freeze.freeze_rule("ma_cross", params, mode, lab, freeze_id=freeze_id, server={**UNIT, **more})


def lab_args(lab, freeze_id: str = "f-1") -> list[str]:
    """--freeze-id, --bars and --lab of a lab holding that freeze."""
    frozen(lab, freeze_id)
    (lab / "bars.csv").write_text(BARS)
    return ["--freeze-id", freeze_id, "--bars", str(lab / "bars.csv"), "--lab", str(lab)]
