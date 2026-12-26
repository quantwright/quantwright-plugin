# SPDX-License-Identifier: MIT
"""Fixtures for the court client: synthetic daily bars, a trade list on them, a commitment record, and a stub of our server that
holds the API's mode-3 freeze_strategy contract (lib/api/tools/freeze_strategy.ts freezeByCommitment) and the weekly
intake (lib/courtWeeks.ts), computing the state with the shared kernel. Synthetic data only; no network."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import numpy as np

from quantwright import courtintake

N_BARS = 800
START = "2023-01-02"
MODE3_KEYS = {"study_id", "run_commitment", "symbol", "timeframe", "code_sha256", "trades_sha256", "unit_mode", "stats",
              "unpriced_trades", "n_eff", "run_args", "data_source", "adjustment", "cost_model", "engine",
              "decision_text"}
STAT_KEYS = ("n_bt", "b_bt", "m_bt", "s2_bt", "q_bt", "r_bt", "beta_bt", "s2z_bt")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
RUN_COMMITMENT = "c" * 64
CODE_HASH = "d" * 64


def days():
    return np.busday_offset(np.datetime64(START), np.arange(N_BARS), roll="forward")


def close():
    i = np.arange(N_BARS)
    return np.round(100 + 10 * np.sin(2 * np.pi * i / 37) + 3 * np.sin(2 * np.pi * i / 11) + 0.02 * i, 4)


def write_bars(path: Path) -> Path:
    c = close()
    o = np.concatenate([[c[0]], c[:-1]])
    lines = ["session_date,open,high,low,close,volume"]
    for d, oo, cc in zip(days(), o, c):
        lines.append(f"{d},{oo},{max(oo, cc) + 0.5},{min(oo, cc) - 0.5},{cc},1000")
    path.write_text("\n".join(lines) + "\n")
    return path


def write_trades(path: Path, sessions: int = 20, every: int = 5, risk: bool = True) -> Path:
    """Long trades entered every `every` sessions, each held `sessions` sessions, at the bars' closes."""
    d, c = days(), close()
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol" + (",risk" if risk else "")]
    for e in range(0, N_BARS - sessions - 1, every):
        x = e + sessions
        lines.append(f"{d[e]}T15:00:00,{d[x]}T15:00:00,long,1,{c[e]},{c[x]},SIMSTOCK" + (",1.0" if risk else ""))
    path.write_text("\n".join(lines) + "\n")
    return path


def write_commitment(lab: Path, run: str = "run1") -> str:
    p = lab / ".quant" / "commitments" / f"{run}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"run_commitment": RUN_COMMITMENT, "data_commitment": "e" * 64, "code_hash": CODE_HASH}))
    return run


def freeze_args(lab: Path, *, sessions: int = 20, trades: Path | None = None) -> list[str]:
    run = write_commitment(lab)
    t = trades or write_trades(lab / "trades.csv", sessions)
    return ["--study", "chat_s1", "--commitment", run, "--trades", str(t), "--bars", str(write_bars(lab / "bars.csv")),
            "--symbol", "SIMSTOCK", "--timeframe", "1d"]


class Server:
    """Our server, stubbed: freeze_strategy (mode 3) checks what the API checks, writes a freeze row and answers
    "frozen"; court_week keeps a week as lib/courtWeeks.ts does; court_state is the shared kernel on what arrived."""

    def __init__(self, refuse: dict | None = None, now: str = "2029-03-01T00:00:00Z"):
        self.calls, self.freezes, self.weeks, self.refuse, self.now = [], {}, {}, refuse, now

    def freeze_strategy(self, args: dict) -> dict:
        self.calls.append(("freeze_strategy", args))
        assert set(args) <= MODE3_KEYS, set(args) - MODE3_KEYS
        for k in ("run_commitment", "code_sha256", "trades_sha256"):
            assert HEX64.match(args[k]), k
        assert set(args["engine"]) == {"kind", "version", "code_sha256"} and args["engine"]["kind"] == "kit"
        assert isinstance(args["engine"]["version"], str) and HEX64.match(args["engine"]["code_sha256"])
        assert args["unit_mode"] in ("R", "SU")
        s = args["stats"]
        assert all(isinstance(s[k], (int, float)) for k in STAT_KEYS)
        assert isinstance(s["n_bt"], int) and isinstance(s["b_bt"], int) and s["r_bt"] > 0
        assert isinstance(s.get("block_weeks", 1), int) and 1 <= s.get("block_weeks", 1) <= 26
        assert s.get("block_basis") in (None, "max_hold", "p95_hold", "no holds given")
        if self.refuse:
            return self.refuse
        fid = str(uuid.UUID(int=len(self.freezes) + 1))
        c = courtintake.court.claim(s["m_bt"], s["s2_bt"], s["n_bt"], args.get("n_eff", 1))
        self.freezes[fid] = {"row": {**{k: s[k] for k in STAT_KEYS}, "c": c, "n_eff": args.get("n_eff", 1),
                                     "n_cap": s["r_bt"] * 504, "block_weeks": s.get("block_weeks", 1)},
                             "first_at": "2029-01-01T09:00:00Z"}
        return {"status": "frozen", "freeze_id": fid, "study_id": args["study_id"], "run_id": None, "mode": 3,
                "frozen_at": "2029-01-01", "fingerprint": args["trades_sha256"][:12], "state": "too_early",
                "state_text": "Too early to say. Likely decided within 391 more trades.", "message": "Frozen 2029-01-01."}

    def court_week(self, body: dict) -> dict:
        self.calls.append(("court_week", body))
        courtintake.check_body(body)
        if body["freeze_id"] not in self.freezes:
            return {"ok": False, "error": "No freeze of yours has that id. Nothing was kept.", "reason": "not_found"}
        self.weeks.setdefault(body["freeze_id"], []).append(
            {**body, "late": courtintake.is_late(body["iso_week"], self.now)})
        return {"ok": True}

    def court_state(self, freeze_id: str) -> dict:
        f = self.freezes[freeze_id]
        return courtintake.intake_state(f["row"], self.weeks.get(freeze_id, []), f["first_at"], self.now)
