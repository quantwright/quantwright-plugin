# SPDX-License-Identifier: MIT
"""`qwk snooping erase` and `qwk snooping pbo`."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path

import numpy as np
import pytest

from quantwright import cardrows, cli, snooping, stats, vectors

ROOT = Path(__file__).resolve().parents[2]
ERASE = sorted((ROOT / "vectors" / "erase").glob("*.json"))


def _cli(args):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(args, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def _trades_from_returns(p: Path, rets, price: float = 100.0) -> Path:
    days = np.busday_offset(np.datetime64("2025-01-02"), np.arange(len(rets)), roll="forward")
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl,symbol"]
    for d, r in zip(days, rets):
        lines.append(f"{d}T15:00:00,{d}T16:00:00,long,1,{price},{price * (1 + r)!r},{price * r!r},SIMSTOCK")
    p.write_text("\n".join(lines) + "\n")
    return p


def _vec(name):
    return json.loads((ROOT / "vectors" / "erase" / f"{name}.json").read_text())



def test_erase_on_a_planted_edge_gives_the_vectors_break_even_cost(tmp_path):
    v = _vec("planted-sharpe")
    t = _trades_from_returns(tmp_path / "t.csv", v["input"]["returns"])
    code, out, _ = _cli(["snooping", "erase", "--trades", str(t), "--json"])
    assert code == 0
    row = json.loads(out)["row"]
    want = v["expected"]
    assert abs(row["break_even_cost_bp"] - want["breakEvenCostBp"]) <= 1e-9 * max(1.0, abs(want["breakEvenCostBp"]))
    assert (row["tries"], row["trades_to_remove"]) == (want["tries"], want["tradesToRemove"])
    assert want["tries"] > 100  # a planted edge: luck needs many tries


@pytest.mark.parametrize("p", ERASE, ids=lambda p: p.name)
def test_the_kits_erase_row_equals_the_apps_on_the_shared_vectors(p):
    v = json.loads(p.read_text())
    assert vectors._close(vectors.compute(v["statistic"], v["input"]), v["expected"], 1e-9)


def test_tries_is_the_cards_root_one_number_not_an_inverse_minbtl():
    """The smallest N whose deflated Sharpe (Lo variance) is at or below 0.8, the card's function."""
    r = _vec("planted-sharpe")["input"]["returns"]
    n = cardrows.tries_to_luck(r)
    assert cardrows.deflated_sharpe_at(r, n) <= 0.8 < cardrows.deflated_sharpe_at(r, n - 1)
    s = stats.per_trade_summary(r, n)
    assert s["dsr"] == pytest.approx(cardrows.deflated_sharpe_at(r, n), abs=1e-12)  # the card's DSR at that N


def test_the_text_says_e2_to_e4(tmp_path):
    v = _vec("planted-sharpe")
    n = len(v["input"]["returns"])
    t = _trades_from_returns(tmp_path / "t.csv", v["input"]["returns"])
    code, out, _ = _cli(["snooping", "erase", "--trades", str(t)])
    assert code == 0
    assert cardrows.DIRECTION in out  # word for word
    assert cardrows.DIRECTION == ("This counts tries as if each were unrelated to the others; close variants of one rule "
                                  "count for less, so with similar versions it would take more tries than this. The "
                                  "figure leans towards calling the result luck. 'Luck' here means a deflated Sharpe at "
                                  "or below 0.8, our luck line.")
    be = v["expected"]["breakEvenCostBp"]
    assert (f"an extra {be:.1f} bp of notional per round trip, on top of the costs already in your trades" in out)
    assert "The bar is per trade" in out and "Returns are on each trade's notional." in out
    k = v["expected"]["tradesToRemove"]
    assert (f"removing the best {k} of {n} trades brings it to the bar; the remaining trades are kept as they were "
            "(no path effects re-simulated)") in out
    assert snooping.INFO not in out and "information only" not in out.lower()


def test_the_information_only_label_is_one_line_to_put_back(tmp_path, monkeypatch):
    t = _trades_from_returns(tmp_path / "t.csv", _vec("planted-sharpe")["input"]["returns"])
    monkeypatch.setattr(snooping, "ERASE_LABEL", snooping.INFO)
    code, out, _ = _cli(["snooping", "erase", "--trades", str(t), "--json"])
    assert json.loads(out)["information_only"] is True
    code, out, _ = _cli(["snooping", "erase", "--trades", str(t)])
    assert out.splitlines()[0].endswith(snooping.INFO)


def test_returns_are_on_notional_not_on_the_account(tmp_path):
    """The same returns at another price and size give the same row."""
    r = _vec("planted-expectancy")["input"]["returns"]
    a = json.loads(_cli(["snooping", "erase", "--trades", str(_trades_from_returns(tmp_path / "a.csv", r)), "--json",
                         "--measure", "expectancy"])[1])["row"]
    b = json.loads(_cli(["snooping", "erase", "--trades", str(_trades_from_returns(tmp_path / "b.csv", r, 4321.5)),
                         "--json", "--measure", "expectancy"])[1])["row"]
    assert a["tries"] == b["tries"] and math.isclose(a["break_even_cost_bp"], b["break_even_cost_bp"], rel_tol=1e-9)


def test_too_few_trades_and_already_below(tmp_path):
    code, out, _ = _cli(["snooping", "erase", "--trades", str(_trades_from_returns(tmp_path / "a.csv", [0.01] * 3 + [-0.01] * 5))])
    assert code == 0 and cardrows.TOO_FEW_TRADES_TEXT in out
    r = [float(x) for x in np.random.default_rng(9).normal(-0.002, 0.01, 50)]
    code, out, _ = _cli(["snooping", "erase", "--trades", str(_trades_from_returns(tmp_path / "b.csv", r))])
    assert code == 0 and cardrows.ALREADY_BELOW_TEXT in out


# ---------- snooping pbo ----------

def test_pbo_matches_the_shipped_pbo_vector(tmp_path):
    v = json.loads((ROOT / "vectors" / "pbo.json").read_text())
    m = v["input"]["matrix"]
    p = tmp_path / "g.csv"
    p.write_text(",".join(f"v{j}" for j in range(len(m[0]))) + "\n" + "\n".join(",".join(repr(x) for x in r) for r in m) + "\n")
    code, out, _ = _cli(["snooping", "pbo", "--matrix", str(p), "--partitions", str(v["input"]["partitions"]), "--json"])
    assert code == 0
    got = json.loads(out)
    assert abs(got["pbo"] - v["expected"]["pbo"]) <= 1e-9 and got["labels"][0] == "v0"
    code, out, _ = _cli(["snooping", "pbo", "--matrix", str(p)])
    assert code == 0 and out.startswith(f"Probability of backtest overfitting (CSCV, 16 partitions, {len(m[0])} versions "
                                        f"over {len(m)} periods): {v['expected']['pbo']:.0%}.")


def test_pbo_says_why_a_grid_too_short_has_no_figure(tmp_path):
    p = tmp_path / "g.csv"
    p.write_text("a,b\n" + "\n".join(f"{i * 0.001},{-i * 0.001}" for i in range(10)) + "\n")
    code, out, _ = _cli(["snooping", "pbo", "--matrix", str(p)])
    assert code == 0 and "needs at least 11 versions" in out and "2 versions over 10" in out
