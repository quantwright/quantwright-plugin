# SPDX-License-Identifier: MIT
"""A card's fingerprint (commitment.result_hash) does not depend on the folder it was run from. An earlier version put a
cwd-relative costs path into `before_costs` / `qwk_took_no_costs` (and so into the card's `report`), which the hash
covers. The card now names the checked file relative to the lab folder (`.quant/costs.toml`), so the same record gives
the same card, and the same hash, from any folder. The tear sheet only shows the card's own values."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k4"))
import k4_fixtures as fx  # noqa: E402

import quantwright  # noqa: E402
from quantwright import card, commitment  # noqa: E402

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("pnl", [False, True])
def test_the_same_card_from_two_folders_has_the_same_fingerprint(tmp_path, monkeypatch, pnl):
    lab = tmp_path / "lab"
    lab.mkdir()
    rows = fx.sim_trades()
    if pnl:
        for r in rows:
            r["pnl"] = round((r["exit_price"] - r["entry_price"]) * r["qty"] * (1 if r["side"] == "long" else -1), 6)
    t = fx.trades_csv(lab / "t.csv", rows)
    rid = quantwright.record("v1", trades=t, capital=1e5, mode=4, lab=lab)
    cards = []
    for where in (lab, tmp_path / "elsewhere" / "deeper"):
        where.mkdir(parents=True, exist_ok=True)
        monkeypatch.chdir(where)
        cards.append(card.from_record(rid, lab=lab, now=NOW))
    key = "qwk_took_no_costs" if pnl else "before_costs"
    assert cards[0][key] == cards[1][key] and "none at .quant/costs.toml" in cards[0][key]
    assert commitment.result_hash(cards[0]) == commitment.result_hash(cards[1])


# ---------- a --costs path typed by hand ----------

def _bars():
    import numpy as np
    a = {"ts": np.arange(1_700_000_000, 1_700_000_000 + 600 * 60, 60, dtype=np.int64) * 10**9,
         "open": np.full(600, 100.0), "high": np.full(600, 100.5), "low": np.full(600, 99.5),
         "close": np.full(600, 100.25), "volume": np.ones(600)}
    return a, {"ds_id": "ds_sim", "symbol": "SIM-1", "version": 1, "source": "synthetic", "licence_row": "sim"}


@pytest.mark.parametrize("where", ["lab", "home", "elsewhere"])
def test_a_hand_typed_costs_path_gives_the_same_fingerprint_from_two_folders(tmp_path, monkeypatch, where):
    """inputs.costs was os.path.relpath(--costs), relative to where the command ran, and the card's result_hash covers
    it. A costs file in the lab is stored relative to the lab folder; one outside it by its absolute resolved path, with
    the home folder as `~` (a shared card names no user)."""
    import os
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):  # Windows takes the second
        monkeypatch.setenv(name, str(home))
    lab = tmp_path / "lab"
    lab.mkdir()
    costs = {"lab": lab / "my-costs.toml", "home": home / "shared" / "costs.toml",
             "elsewhere": tmp_path / "shared" / "costs.toml"}[where]
    costs.parent.mkdir(parents=True, exist_ok=True)
    costs.write_text('commission = { value = 1, unit = "bp_notional" }\n', encoding="utf-8")
    t = fx.trades_csv(lab / "t.csv", fx.sim_trades())
    rid = quantwright.record("v1", trades=t, capital=1e5, mode=4, lab=lab)
    code = lab / "rule.py"
    code.write_text("x = 1\n", encoding="utf-8")
    a, m = _bars()
    first, second = lab, tmp_path / "elsewhere" / "deeper"
    second.mkdir(parents=True)

    monkeypatch.chdir(first)
    typed = os.path.relpath(costs)  # as the user types it from here
    c1 = card.from_record(rid, lab=lab, now=NOW, costs_path=Path(typed))
    rec = commitment.make("default", c1, [(a, m)], [code], lab=lab, costs=Path(typed))

    monkeypatch.chdir(second)
    typed2 = os.path.relpath(costs)
    assert typed2 != typed
    c2 = card.from_record(rid, lab=lab, now=NOW, costs_path=Path(typed2))
    want = {"lab": "my-costs.toml", "home": "~/shared/costs.toml", "elsewhere": costs.resolve().as_posix()}[where]
    assert c1["inputs"]["costs"] == c2["inputs"]["costs"] == want
    assert commitment.result_hash(c1) == commitment.result_hash(c2) == rec["result_hash"]
    assert commitment.check(rec, "default", c2, [(a, m)], [code], lab=lab, costs=Path(typed2)) == []
    assert card.costs_input_path(c2["inputs"]["costs"], lab).resolve() == costs.resolve()  # the recompute finds it
