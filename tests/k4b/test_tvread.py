# SPDX-License-Identifier: MIT
"""The local TradingView export reader, and "same rule, two
platforms". Every TradingView-shaped file here is written by the test into a temporary folder from
seeded random numbers: no TradingView data is committed.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import math
import os
import re
import shutil
import socket
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli, tvread
from quantwright.data import convert, peek
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
OLD = ("Trade #", "Type", "Date/Time", "Signal", "Price USD", "Contracts", "Profit USD")
NEW = ("Trade #", "Type", "Date and time", "Signal", "Price USD", "Position size (qty)", "Net P&L USD")


def make_list(folder: Path, n: int, cols=NEW, seed: int = 7, name: str = "MyStrat_NASDAQ_AAPL_2026-10-01.csv"):
    """2 rows per trade, exit first, newest first: the List of trades shape. Returns (path, pnl in trade order)."""
    rng = np.random.default_rng(seed)
    t0 = dt.datetime(2025, 1, 2, 10, 0)
    rows, pnl = [], []
    for k in range(n):
        side = "long" if rng.random() < 0.6 else "short"
        e = t0 + dt.timedelta(hours=3 * k)
        x = e + dt.timedelta(minutes=int(rng.integers(5, 120)))
        ep = round(100 + rng.normal(0, 2), 2)
        xp = round(ep + rng.normal(0, 1), 2)
        qty = int(rng.integers(1, 20))
        p = round((xp - ep) * qty * (1 if side == "long" else -1), 2)
        pnl.append(p)
        rows.append((k + 1, f"Exit {side}", x, f"{side} exit", xp, qty, p))
        rows.append((k + 1, f"Entry {side}", e, side, ep, qty, p))
    rows.reverse()
    lines = [",".join(cols)]
    rows = [r for pair in zip(rows[1::2], rows[0::2]) for r in pair]  # each trade's exit row first
    for r in rows:
        lines.append(f"{r[0]},{r[1]},{r[2]:%Y-%m-%d %H:%M},{r[3]},{r[4]:.2f},{r[5]},{r[6]:.2f}")
    path = folder / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, pnl


def snapshot(*dirs: Path) -> dict:
    out = {}
    for d in dirs:
        if d.exists():
            for p in d.rglob("*"):
                if p.is_file():
                    out[str(p)] = p.stat().st_mtime_ns
    return out


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setenv("QWK_HOME", str(home / ".qwk"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(work)

    def no_net(*a, **k):
        raise AssertionError("a network connection was attempted")
    monkeypatch.setattr(socket.socket, "connect", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    return tmp_path


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def reference(pnl: list[float], n_tries: int | None) -> dict:
    """An independent reference: plain numpy, not the kit's stats module."""
    x = np.asarray(pnl)
    sr = x.mean() / x.std(ddof=1)
    eq = np.concatenate([[0.0], np.cumsum(x)])
    return {"trades": len(x), "net": x.sum(), "win_rate": (x > 0).mean(),
            "profit_factor": x[x > 0].sum() / -x[x < 0].sum(), "max_drawdown": (eq - np.maximum.accumulate(eq)).min(),
            "sharpe_per_trade": sr}


@pytest.mark.parametrize("cols", [OLD, NEW])
def test_statistics_equal_the_reference_on_both_column_variants_and_all_1000_trades_are_used(sandbox, cols):
    path, pnl = make_list(sandbox, 1000, cols)
    before = snapshot(sandbox)
    code, out, _ = run(["import", "tv-csv", str(path), "--account", "personal", "--tries-declared", "12"])
    assert code == 0
    card = json.loads(out)
    ref = reference(pnl, 12)
    for k, v in ref.items():
        assert math.isclose(card[k], v, rel_tol=1e-9, abs_tol=1e-9), k
    assert card["label"] == tvread.LABEL and card["saved"] is False and card["mode"] == 1
    assert card["dsr"] is not None and card["tries"]["typed"] == 12
    assert snapshot(sandbox) == before  # read in place: no new or changed file anywhere under the sandbox


def test_the_luck_figures_say_that_they_take_the_trades_as_listed(sandbox):
    """A script that reads the future gets a dsr near 1: right for the trades as listed, and no proof."""
    path, _ = make_list(sandbox, 60)
    said = ("These figures take the trades as listed. They can't show whether the script looks into the future or repaints, so a high figure is "
            "no proof. If you have the script, `qwk lint <file>` looks for known look-ahead patterns in it.")
    prop = ["--prop", "Sim Firm A", "--prop-drawdown", "500", "--prop-target", "300", "--risk-levels", "1"]
    for more in ([], ["--tries-declared", "12"], prop):
        code, out, err = run(["import", "tv-csv", str(path), "--account", "personal", *more])
        assert code == 0, err
        card = json.loads(out)
        assert card["psr"] is not None and card["psr_dsr_note"] == said
        assert out.index('"psr"') < out.index('"psr_dsr_note"') < out.index('"tries"')  # beside the figures, not at the end
    few, _ = make_list(sandbox, 1, name="Few_NASDAQ_AAPL_2026-10-01.csv")
    card = json.loads(run(["import", "tv-csv", str(few), "--account", "personal"])[1])
    assert card["psr"] is None and card["dsr"] is None and "psr_dsr_note" not in card


def test_lint_reads_a_pine_script_as_the_note_says(sandbox, capfd):
    pine = sandbox / "peek.pine"
    pine.write_text('//@version=6\nstrategy("peek")\nd = request.security(syminfo.tickerid, "D", close, lookahead = barmerge.lookahead_on)\n'
                    'if d > close\n    strategy.entry("L", strategy.long)\n')
    code, out, err = run(["lint", str(pine)])
    assert code == 1 and "line 3" in out + err + "".join(capfd.readouterr())


def test_the_card_carries_no_trade_row(sandbox):
    path, _ = make_list(sandbox, 50)
    _, out, err = run(["import", "tv-csv", str(path), "--account", "personal"])
    text = path.read_text(encoding="utf-8")
    stamps = set(re.findall(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text))
    prices = {c for line in text.splitlines()[1:] for c in line.split(",")[4:5]}
    assert stamps and not any(s in out + err for s in stamps)
    assert not any(re.search(rf"(?<![\d.]){re.escape(p)}(?!\d)", out + err) for p in prices)


def test_futures_business_and_unknown_account_are_refused(sandbox):
    fut, _ = make_list(sandbox, 20, name="MyStrat_CME_MINI_ES1!_2026-10-01.csv")
    code, _, err = run(["import", "tv-csv", str(fut), "--account", "personal"])
    assert code == 2 and tvread.CME_TEXT in err
    other, _ = make_list(sandbox, 20, name="list.csv")
    code, _, err = run(["import", "tv-csv", str(other), "--account", "personal", "--symbol", "EUREX:FDAX1!"])
    assert code == 2 and tvread.CME_TEXT in err
    code, _, err = run(["import", "tv-csv", str(other), "--account", "personal"])
    assert code == 2 and "--symbol" in err
    ok, _ = make_list(sandbox, 20)
    code, _, err = run(["import", "tv-csv", str(ok), "--account", "business"])
    assert code == 2 and tvread.BUSINESS_TEXT in err
    code, _, err = run(["import", "tv-csv", str(ok)])
    assert code == 2 and "--account personal" in err
    (sandbox / "work" / ".quant").mkdir()
    (sandbox / "work" / ".quant" / "lab.toml").write_text('tradingview_account = "personal"\n')
    assert run(["import", "tv-csv", str(ok)])[0] == 0


def _files(*names):
    return [(None, f"RSI_{n}_2026-12-20.csv") for n in names]


def _typed(*symbols):
    return [(s, "list.csv") for s in symbols]


@pytest.mark.parametrize("symbol,name", [
    *_typed("ES", "ES1!", "ESH7", "ESH27", "ESH2027", "GCG2027", "NQZ2026", "FDAXH2027", "esh2027", "NSE:NIFTYZ2026"),
    # a two-digit year, on a root known by name: Eurex, ICE, Euronext, NSE, HKEX, SGX, OSE, ASX and the rest of CME
    *_typed("FDAXH27", "FGBLH27", "FESXZ26", "BRNG27", "KCH27", "SBH27", "FCEF27", "EBMH27", "NIFTYZ26", "BANKNIFTYZ26", "HSIF27", "CNF27",
            "NK225H27", "NK225MH27", "JGBLH27", "APH27", "ZCH27", "ZSH27", "6JH27", "ZTH27", "VXF27", "FDAX", "FOO:CLZ26"),
    *_files("NSE_NIFTYZ2026", "NSE_NIFTYZ26", "NSE_NIFTY1!", "HKEX_HSIF27", "BMFBOVESPA_WINZ6", "MOEX_BRF27", "BMFBOVESPA_WING27", "EUREX_FDAX", "NYMEX_CL",
            "CME_MINI_ES", "COMEX_MINI_MGC", "CME_MINI_DL_ES", "NYSE_CLZ26", "NYSE_CLZ2026", "NYSE_ES1!"),
    # the contract form on each exchange that lists indices and shares too
    *_typed("NSE:NIFTY1!", "NSE:NIFTYZ6", "BSE:SENSEXZ26", "HKEX:HSIF7", "SGX:TWNF27", "KRX:K2IH27", "MOEX:RIH7", "BMFBOVESPA:INDG27", "EURONEXT:FCEF27"),
    ("AAPL", "RSI_NSE_NIFTYZ2026_2026-12-20.csv"), ("AAPL", "RSI_NSE_NIFTYZ26_2026-12-20.csv"), ("NYSE:CL", "RSI_NYMEX_CL_2026-12-20.csv"),
    ("CME_MINI:ES", "list.csv"), ("NYMEX:CLZ2026-NYMEX:CLF2027", "list.csv")])
def test_a_futures_contract_is_refused_however_it_is_written(symbol, name):
    with pytest.raises(Refused) as e:
        tvread._refuse_futures(Path(name), symbol)
    assert e.value.text.startswith(tvread.CME_TEXT)


@pytest.mark.parametrize("symbol,name", [
    *_typed("AAPL", "F", "X", "Z", "GOOG", "BRK.B", "NYSE:F", "EURUSD", "FX:USDJPY", "BTCUSDT", "BINANCE:1000PEPEUSDT", "7203", "TSE:2026"),
    # a stock whose ticker is also a future's root, or the name of a futures exchange
    *_typed("NYSE:ES", "NYSE:CL", "NYSE: CL", "NASDAQ:ZS", "NYSE:ICE", "NASDAQ:CME", "ZS", "ZM", "KC", "SB", "CC", "HE", "BTC", "ETH"),
    *_files("NYSE_CL", "NYSE_ES", "NYSE_SI", "NYSE_DL_CL", "NASDAQ_AAPL", "NYSE_F", "NYSE_ICE", "NASDAQ_CME", "BATS_CL", "BINANCE_BTCUSDT"),
    ("CL", "RSI_NYSE_CL_2026-12-20.csv"),
    # stock tickers that read like a contract with a one-digit year (Porsche, Henkel, Sixt), and index CFDs with a number in the name
    *_typed("XETR:PAH3", "PAH3", "HEN3", "XETR:SIX2", "ESX50", "CN50", "CH20", "HK33", "SPN35", "EUSTX50", "STOXX50", "US30"),
    # an exchange that lists stocks and futures
    *_files("NSE_RELIANCE", "NSE_SIL", "NSE_DL_TCS", "NSE_TCS", "HKEX_700", "SGX_D05", "SGX_BN4", "MOEX_SBER", "BMFBOVESPA_PETR4", "BMFBOVESPA_ABEV3", "KRX_005930"),
    # a strategy's name is not the symbol
    (None, "Breakout H2026_NYSE_F_2026-12-20.csv"), (None, "EMA_Z2026_NASDAQ_GOOG_2026-12-20.csv"),
    (None, "MA_CrossZ2026_NASDAQ_AAPL_2026-12-20.csv"), (None, "CME_gap_BINANCE_BTCUSDT_2026-12-20.csv")])
def test_what_is_no_futures_contract_stays_readable(symbol, name):
    assert tvread._refuse_futures(Path(name), symbol) == (symbol or name.split("_")[-2], None)


@pytest.mark.parametrize("symbol,name", [
    *_typed("NSE:NIFTY", "BSE:SENSEX", "HKEX:HSI", "SGX:TWN", "KRX:K2I", "MOEX:RI", "BMFBOVESPA:IND", "EURONEXT:FCE", "nse:nifty"),
    *_files("NSE_NIFTY", "NSE_DL_NIFTY", "BSE_SENSEX", "HKEX_HSI", "SGX_TWN", "KRX_K2I", "MOEX_RI", "BMFBOVESPA_IND", "EURONEXT_FCE"),
    ("NIFTY", "RSI_NSE_NIFTY_2026-12-20.csv")])
def test_a_bare_name_on_an_exchange_outside_the_us_is_the_index_or_share_and_says_so(symbol, name):
    sym, note = tvread._refuse_futures(Path(name), symbol)
    assert sym == (symbol or name.split("_")[-2])
    assert "index or share" in note and "not as a futures contract" in note and sym.split(":")[-1].upper() in note


def test_the_answer_carries_that_note_and_only_then(sandbox):
    nifty, pnl = make_list(sandbox, 20, name="MyStrat_NSE_NIFTY_2026-10-01.csv")
    code, out, _ = run(["import", "tv-csv", str(nifty), "--account", "personal"])
    card = json.loads(out)
    assert code == 0 and "not as a futures contract" in card["read_as"] and math.isclose(card["net"], sum(pnl), abs_tol=1e-9)
    aapl, _ = make_list(sandbox, 20)
    assert "read_as" not in json.loads(run(["import", "tv-csv", str(aapl), "--account", "personal"])[1])


def test_a_bare_ticker_that_is_also_a_futures_root_says_how_to_name_the_stock():
    with pytest.raises(Refused) as e:
        tvread._refuse_futures(Path("list.csv"), "CL")
    assert "--symbol NYSE:CL" in e.value.text
    with pytest.raises(Refused) as e:
        tvread._refuse_futures(Path("list.csv"), "CLZ2026")
    assert e.value.text == tvread.CME_TEXT


def test_not_a_tradingview_export_points_to_data_add(sandbox):
    p = sandbox / "bars.csv"
    p.write_text("ts,open,high,low,close,volume\n1,1,1,1,1,1\n")
    code, _, err = run(["import", "tv-csv", str(p), "--account", "personal", "--symbol", "AAPL"])
    assert code == 2 and "doesn't look like a TradingView export" in err and "qwk data add" in err


def test_chart_export_is_held(sandbox):
    code, _, err = run(["import", "tv-chart", "x.csv"])
    assert code == 2 and tvread.CHART_HELD in err


def test_a_planted_build_that_keeps_a_copy_is_caught(sandbox, monkeypatch):
    """Must-fail: a reader that keeps a copy under ~/.qwk changes the sandbox, so the in-place check fails."""
    path, _ = make_list(sandbox, 30)
    real = tvread.read_list

    def keeps_copy(p):
        dest = Path(os.environ["QWK_HOME"]) / "raw"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest / "copy.csv")
        return real(p)
    monkeypatch.setattr(tvread, "read_list", keeps_copy)
    before = snapshot(sandbox)
    assert run(["import", "tv-csv", str(path), "--account", "personal"])[0] == 0
    assert snapshot(sandbox) != before


def test_data_add_hands_both_tradingview_variants_to_the_reader(sandbox):
    for cols in (OLD, NEW):
        path, _ = make_list(sandbox, 5, cols)
        assert peek.fingerprint(path) == "tradingview_trades"
        with pytest.raises(Refused, match="qwk import tv-csv"):
            convert.add(converter=sandbox / "conv.py", input_file=path, home=sandbox / "h")
        assert not (sandbox / "h").exists()


def test_help_and_docs_carry_the_safe_wording_and_no_banned_claim(sandbox, capsys):
    run(["import", "tv-csv", "--help"])
    flat = " ".join(capsys.readouterr().out.split())
    assert " ".join(tvread.SAFE_WORDING.split()) in flat
    banned = re.compile(r"200-trade cap|no MCP call|zero MCP calls|removes the limit", re.I)
    for f in [ROOT / "quantwright" / "tvread.py", ROOT / "quantwright" / "cli.py"]:
        assert not banned.search(f.read_text(encoding="utf-8")), f


def _own_trades(folder: Path, tv_path: Path) -> Path:
    """Your own backtest of the same rule, from the TradingView list: 1 trade dropped, 1 added, 1 exit 30 min later."""
    rows = tvread.read_list(tv_path)
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price"]
    for k, t in enumerate(rows):
        if k == 3:
            continue
        x = dt.datetime.strptime(t["exit_time"], "%Y-%m-%d %H:%M") + dt.timedelta(minutes=30 if k == 5 else 0)
        e = t["entry_time"].replace(" ", "T") + ":00"
        lines.append(f"{e},{x:%Y-%m-%dT%H:%M:%S},{t['side']},{t['qty']},{t['entry_price']},{t['exit_price']}")
    lines.append("2030-01-01T10:00:00,2030-01-01T11:00:00,long,1,100,101")
    p = folder / "mine.csv"
    p.write_text("\n".join(lines) + "\n")
    return p


def test_same_rule_two_platforms_counts_the_planted_differences(sandbox):
    tv, _ = make_list(sandbox, 20)
    mine = _own_trades(sandbox, tv)
    code, out, _ = run(["import", "tv-csv", str(tv), "--account", "personal", "--compare", str(mine)])
    pb = json.loads(out)["platform_backtest"]
    assert code == 0 and pb["label"].startswith("platform backtest")
    assert (pb["matched"], pb["only_on_tradingview"], pb["only_in_yours"]) == (19, 1, 1)
    assert (pb["exits_later_in_yours"], pb["exits_earlier_in_yours"]) == (1, 0)
    assert "2025-" not in out  # counts only, never a row of either list


# ---- TradingView's export header of December 2026 ----
# The fixture has the header of a real export byte for byte (BOM, `Trade number`, `Date and time`, `Size (qty)`,
# `Net PnL USD`) and made-up rows in its formats (exit row first, dates without a time). No TradingView data in it.
F9 = ROOT / "tests" / "k4b" / "fixtures" / "f9-tv-list-of-trades-header-2026-12-18.csv"
LEG_EXPORT = Path(os.environ.get("QW_TV_EXPORT", ""))  # the real export; it is in no repository


def test_f9_the_december_2026_header_is_read_with_its_pnl_and_size(sandbox):
    trips = tvread.read_list(F9)
    assert [t["pnl"] for t in trips] == [-271.61, 365.61, -105.47]
    assert [t["qty"] for t in trips] == [100.0, 95.0, 90.0]  # `Size (qty)`, not a silent 1.0
    assert [t["side"] for t in trips] == ["long"] * 3
    code, out, err = run(["import", "tv-csv", str(F9), "--account", "personal", "--symbol", "SPY"])
    assert code == 0, err
    assert json.loads(out)["trades"] == 3 and json.loads(out)["net"] == pytest.approx(-11.47)


@pytest.mark.skipif(not LEG_EXPORT.is_file(), reason="QW_TV_EXPORT doesn't name the real export")
def test_f9_the_legs_own_export_is_read(sandbox):
    """A real export (header plus 6 rows), checked against a plain csv read of the same file."""
    import csv as _csv
    rows = list(_csv.reader(LEG_EXPORT.read_text(encoding="utf-8-sig").splitlines()))
    h = rows[0]
    exits = [r for r in rows[1:] if r[h.index("Type")].startswith("Exit")]
    want = sorted((r[h.index("Date and time")], float(r[h.index("Net PnL USD")]), float(r[h.index("Size (qty)")]))
                  for r in exits)
    got = sorted((t["exit_time"], t["pnl"], t["qty"]) for t in tvread.read_list(LEG_EXPORT))
    assert got == want and len(got) == 3


@pytest.mark.parametrize("drop,named", [("Net PnL USD", "Net P&L"), ("Signal", "Signal"), ("Type", "Type"),
                                        ("Date and time", "Date/Time"), ("Trade number", "Trade #")])
def test_f9_the_refusal_names_the_column_that_is_missing_and_no_data_add(sandbox, drop, named):
    rows = [r.split(",") for r in F9.read_text(encoding="utf-8-sig").splitlines()]
    i = rows[0].index(drop)
    p = sandbox / "cut.csv"
    p.write_text("\n".join(",".join(r[:i] + r[i + 1:]) for r in rows) + "\n", encoding="utf-8")
    with pytest.raises(Refused) as e:
        tvread.read_list(p)
    assert f"no {named}" in e.value.text and "qwk data add" not in e.value.text


def test_f9_the_old_header_still_reads_and_data_add_routes_the_new_one(sandbox):
    for cols in (OLD, NEW):
        path, pnl = make_list(sandbox, 5, cols)
        assert [t["pnl"] for t in sorted(tvread.read_list(path), key=lambda t: t["entry_time"])] == pnl
    assert peek.fingerprint(F9) == "tradingview_trades"


# The real export's formats, column by column (read from a 6-row export): USD amounts at most 2 decimals with
# no trailing zero (110.2, 239.7), percentages always 2 decimals (1.60, -0.40), sizes and bars whole numbers.
_USD = r"-?\d+(\.\d?[1-9])?"
F9_FORMATS = {"Trade number": r"\d+", "Type": r"(Entry|Exit) (long|short)", "Date and time": r"\d{4}-\d{2}-\d{2}",
              "Signal": r"Long|Short|Close entry\(s\) order (Long|Short)", "Price USD": _USD, "Size (qty)": r"\d+",
              "Size (value)": _USD, "Net PnL USD": _USD, "Return %": r"-?\d+\.\d{2}", "Commission USD": _USD,
              "Favorable excursion USD": _USD, "Favorable excursion %": r"-?\d+\.\d{2}",
              "Adverse excursion USD": _USD, "Adverse excursion %": r"-?\d+\.\d{2}", "Cumulative PnL USD": _USD,
              "Cumulative PnL %": r"-?\d+\.\d{2}", "Duration (bars)": r"\d+"}


def _format_misses(path: Path) -> list[str]:
    import csv as _csv
    raw = path.read_bytes()
    rows = list(_csv.reader(raw.decode("utf-8-sig").splitlines()))
    misses = [] if raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw and raw.endswith(b"\n") else ["bytes"]
    assert rows[0] == list(F9_FORMATS)
    for n, r in enumerate(rows[1:], 2):
        misses += [f"line {n} {c}: {v}" for c, v in zip(rows[0], r) if not re.fullmatch(F9_FORMATS[c], v)]
        exit_first = r[1].startswith("Exit") if n % 2 == 0 else r[1].startswith("Entry")
        misses += [] if exit_first else [f"line {n}: exit row first, then entry"]
    return misses


def test_f9_fixture_rows_have_the_real_exports_formats():
    assert _format_misses(F9) == []


@pytest.mark.skipif(not LEG_EXPORT.is_file(), reason="QW_TV_EXPORT doesn't name the real export")
def test_f9_the_format_rules_are_the_real_exports():
    assert _format_misses(LEG_EXPORT) == []
