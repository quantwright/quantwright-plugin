# SPDX-License-Identifier: MIT
"""`qwk rule-freeze` on a trade list with trades in more than one piece: refused, and nothing is sent, logged or counted. The same rule
with one exit for each trade freezes as it did. Synthetic data only."""
from __future__ import annotations

import csv
import io
from pathlib import Path

import numpy as np
import pytest
from crtk_fixtures import Server, days, freeze_args, write_trades

from quantwright import cli, courtfreeze

# what the fixture's list sent before a list in pieces was refused
ONE_EXIT = {"b_bt": 39, "beta_bt": 2.310398680390579, "block_basis": "p95_hold", "block_weeks": 4, "m_bt": 0.3994256410256411, "n_bt": 156,
            "q_bt": 4.0, "r_bt": 0.195, "s2_bt": 299.4691768901907, "s2z_bt": 312.76108088775356}


def rows(p: Path) -> list[dict]:
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def write(p: Path, rs: list[dict]) -> Path:
    with open(p, "w", newline="") as f:
        w = csv.DictWriter(f, list(rs[0]))
        w.writeheader()
        w.writerows(rs)
    return p


def halves(r: dict, **second) -> list[dict]:
    half = {**r, "qty": "0.5", **({"risk": "0.5"} if "risk" in r else {})}
    return [half, {**half, **second}]


def frozen(tmp_path, change=None, *extra, sessions=20):
    """(exit code, output, the server, whether any file of the lab or the home changed), for the fixture's list after `change`."""
    lst = write_trades(tmp_path / "trades.csv", sessions)
    if change:
        write(lst, change(rows(lst)))
    args = freeze_args(tmp_path, trades=lst)
    srv, out, err = Server(), io.StringIO(), io.StringIO()
    before = files(tmp_path)
    code = cli.main(["rule-freeze", *args, "--lab", str(tmp_path), *extra], cli.Deps(out=out, err=err, home=tmp_path / "home", court_server=srv))
    return code, out.getvalue() + err.getvalue(), srv, files(tmp_path) != before


def files(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


D = [str(d) for d in days()]
CASES = {
    "one trade closed in two pieces": lambda rs: halves(rs[0], exit_ts=f"{D[9]}T15:00:00") + rs[1:],
    "every trade closed in two pieces": lambda rs: [h for i, r in enumerate(rs) for h in halves(r, exit_ts=f"{D[5 * i + 9]}T15:00:00")],
    "opened in two pieces at one price": lambda rs: halves(rs[0]) + rs[1:],
    "two entries on one bar at two prices": lambda rs: halves(rs[0], entry_price=str(float(rs[0]["entry_price"]) + 1)) + rs[1:],
    "two entries at two times of one daily bar": lambda rs: halves(rs[0], entry_ts=f"{D[0]}T16:00:00") + rs[1:],
    "a piece still open": lambda rs: rs[:-1] + halves(rs[-1], exit_ts="", exit_price=""),
    "a piece that can't be read": lambda rs: halves(rs[0], exit_price="") + rs[1:],
    "a piece with no entry price": lambda rs: halves(rs[0], entry_price="") + rs[1:],
    "a piece with no quantity": lambda rs: halves(rs[0], qty="") + rs[1:],
    "a piece with the symbol in small letters": lambda rs: halves(rs[0], symbol=rs[0]["symbol"].lower(), exit_ts=f"{D[9]}T15:00:00") + rs[1:],
}


@pytest.mark.parametrize("case", CASES)
def test_a_list_with_a_trade_in_pieces_is_refused_and_nothing_leaves_a_trace(tmp_path, case):
    code, text, srv, changed = frozen(tmp_path, CASES[case])
    assert code != 0 and courtfreeze.REFUSE_PIECES in text and "Frozen " not in text
    assert srv.calls == [] and not changed


def test_the_refusal_is_the_apps_sentence_and_comes_before_the_one_on_the_rule(tmp_path):
    assert courtfreeze.REFUSE_PIECES == ("Freeze refused: this run opens or closes positions in more than one piece, or enters more than once on the "
                                         "same bar, and a freeze can't count those yet. The run and its figures are fine. Nothing was frozen.")
    code, text, srv, _ = frozen(tmp_path, CASES["one trade closed in two pieces"], "--family", "ma_cross", "--params", '{"fast": 5, "slow": 20}')
    assert code != 0 and courtfreeze.REFUSE_PIECES in text and srv.calls == []


NOT_PIECES = {
    "as it is": None,
    "a long and a short on one bar": lambda rs: [rs[0], {**rs[0], "side": "short"}] + rs[1:],
    "a whole trade still open": lambda rs: rs[:-1] + [{**rs[-1], "exit_ts": "", "exit_price": ""}],
    "the next entry on the bar of an exit": lambda rs: [r for i, r in enumerate(rs) if i % 4 == 0],
}


@pytest.mark.parametrize("case", NOT_PIECES)
def test_nothing_wider_is_refused(tmp_path, case):
    code, text, srv, _ = frozen(tmp_path, NOT_PIECES[case])
    assert code == 0 and "Frozen " in text and [c[0] for c in srv.calls] == ["freeze_strategy"], text


def test_one_exit_for_each_trade_freezes_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(courtfreeze.secrets, "token_hex", lambda n: "ab" * n)
    code, _, srv, _ = frozen(tmp_path)
    assert code == 0
    got = srv.calls[0][1]["stats"]
    basis = got.pop("block_basis"), ONE_EXIT["block_basis"]
    assert basis[0] == basis[1] and got == pytest.approx({k: v for k, v in ONE_EXIT.items() if k != "block_basis"}, rel=1e-12)


def bars(*stamps):
    return {"ts": np.array([round(h * 3600) for h in stamps], dtype=np.int64) * 10**9}


def test_on_intraday_bars_the_same_bar_is_the_one_the_time_falls_in():
    def pieces(b, *hours):
        n = len(hours)
        return courtfreeze.in_pieces({"entry_ts": np.array([int(h * 3600) * 10**9 for h in hours], dtype=np.int64), "side": np.ones(n), "symbol": None,
                                      "entry_price": np.arange(n) + 1.0}, b)
    b = bars(10, 11, 12, 34)
    assert pieces(b, 10, 10.5) and pieces(b, 11.25, 11.75) and pieces(b, 34, 34.5)
    stray = bars(10, 11, 11 + 1 / 60, 12, 13, 14, 34)  # one bar a minute after another: the others are still an hour long
    assert pieces(stray, 12, 12.5) and pieces(stray, 10, 10.9) and not pieces(stray, 11, 11.5) and not pieces(stray, 20, 21)
    assert not pieces(b, 10.9, 11) and not pieces(b, 8, 9) and not pieces(b, 20, 21) and not pieces(b, 40, 41)
