# SPDX-License-Identifier: MIT
"""The card against figures worked out by someone else, by hand and twice in code, without reading card.py
(tests/ka/fixtures, copied unchanged but for a licence line in its two scripts; FIXTURES.md holds the definitions and the derivations)."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

import ka_fixtures as ka

FX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "combine"))
CASES = sorted(p.parent.name for p in FX.glob("*/expected.json") if p.parent.name != "10-combine")


def _card(folder: Path, want: dict, tmp_path: Path, results: str = "results-dates-only.json") -> dict:
    r = json.loads((folder / results).read_text())
    args = [folder / a if a.endswith((".csv", ".toml")) else a for a in want["card_args"]]
    return ka.card([*args, "--start", r["start"], "--end", r["end"], "--lab", tmp_path], tmp_path)


def _is(got, want: dict, what: str) -> None:
    assert got == pytest.approx(want["value"], abs=want["tolerance"] or 1e-12), what


def test_the_fixtures_are_the_ones_that_were_handed_over():
    for line in (FX / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split(None, 1)
        assert hashlib.sha256((FX / name).read_bytes()).hexdigest() == sha, name


@pytest.mark.parametrize("name", CASES)
def test_every_figure(name, tmp_path):
    want = json.loads((FX / name / "expected.json").read_text())
    f, c = want["figures"], _card(FX / name, want, tmp_path)
    m = c["metrics"]
    for k in ("max_dd", "strategy_return", "trades"):
        _is(m[k], f[k], f"{name} {k}")
    if name == "09-no-bars":
        # The fixture asks for no Sharpe here. The card shows one, with the label.
        assert f["max_dd"]["label_must_contain"] in c["drawdown_basis"] and m["buy_hold_return"] is None
        assert m["sharpe"] == pytest.approx(f["sharpe"]["old_wrong"], abs=1e-4)
        assert any(x.startswith("Sharpe and drawdown: from closed trades only") for x in c["report"])
        return
    for k in ("sharpe", "buy_hold_return"):
        _is(m[k], f[k], f"{name} {k}")
    eq = c["series"]["equity"]
    assert dict(zip(eq["t"], (v * want["capital"] / 100 for v in eq["v"]))) == pytest.approx(want["daily_equity"], abs=1e-6)
    if "open_at_end" in f:
        assert m["open_trades"] == f["open_at_end"]["value"]
    if "cost_ladder_sharpe" in f:
        for x, v in zip(c["series"]["cost_ladder"]["labels"], c["series"]["cost_ladder"]["values"]):
            _is(v, f["cost_ladder_sharpe"][x], f"{name} costs {x}")


def test_two_rules_combined_from_their_cards(tmp_path):
    import combine_example as ce
    want = json.loads((FX / "10-combine" / "expected.json").read_text())
    legs = {}
    for leg in want["legs"]:
        e = json.loads((FX / "10-combine" / leg / "expected.json").read_text())
        c = _card(FX / "10-combine" / leg, e, tmp_path)
        for k in ("sharpe", "max_dd"):
            if k in e["figures"]:
                _is(c["metrics"][k], e["figures"][k], f"{leg} {k}")
        eq = c["series"]["equity"]
        legs[leg] = dict(zip(eq["t"], np.diff([100.0, *eq["v"]]) / np.array([100.0, *eq["v"][:-1]])))
    shared, mat = ce.align(legs)
    assert len(shared) == want["shared_sessions"]
    f = want["figures"]
    _is(ce.correlation(mat)[0, 1], f["correlation"], "correlation")
    w = ce.inverse_vol_weights(mat)
    assert list(w) == pytest.approx(f["inverse_volatility_weights"]["value"], abs=1e-6)
    _is(ce.max_drawdown(ce.combine(mat, w))[0], f["combined_max_dd"], "combined drawdown")
