# SPDX-License-Identifier: MIT
"""`qwk statement --json` equals /check's parse and statement maths on the same file.

The expected values in vectors/statement/expected.json were written by /check's own TypeScript
(tests/k4b/make_statement_vectors.ts), not by this port, with one exception: the app no longer reads IBKR Flex, so the
trades of those files (`read`) are this port's own, and /check's code worked out everything after them. Fixtures are
/check's: tilt-check's two Tradovate files (MIT, see ATTRIBUTION-tilt-check.txt) and invented ones. No TradingView-shaped file
is committed; the refusal test writes one in a temporary folder.
"""
from __future__ import annotations

import io
import json
import math
from pathlib import Path

import pytest

from quantwright import cli
from quantwright.statement import KitError, UNREADABLE_TEXT, read
from quantwright.statement import debrief as D
from quantwright.statement.check import analyse
from quantwright.statement.js import clean

ROOT = Path(__file__).resolve().parents[2]
V = ROOT / "vectors" / "statement"
EXPECTED = json.loads((V / "expected.json").read_text(encoding="utf-8"))
STATED = [{}, {"balance": 50000, "daily": 5, "max": 10, "target": 8}, {"balance": 10000, "daily": 1, "max": 2, "target": 1}]
RULES = {"maxTradesPerDay": 2, "noEntryBefore": "09:45", "noEntryAfter": "15:00", "maxLots": 2}


def diffs(got, want, at="$") -> list[str]:
    if isinstance(want, bool) or want is None or isinstance(want, str):
        return [] if got == want and type(got) is type(want) else [f"{at}: {got!r} != {want!r}"]
    if isinstance(want, (int, float)):
        if isinstance(got, bool) or not isinstance(got, (int, float)):
            return [f"{at}: {got!r} != {want!r}"]
        return [] if math.isclose(got, want, rel_tol=1e-12, abs_tol=1e-9) else [f"{at}: {got!r} != {want!r}"]
    if isinstance(want, list):
        if not isinstance(got, list) or len(got) != len(want):
            return [f"{at}: length {len(got) if isinstance(got, list) else got!r} != {len(want)}"]
        return [d for i, (g, w) in enumerate(zip(got, want)) for d in diffs(g, w, f"{at}[{i}]")]
    if not isinstance(got, dict) or set(got) != set(want):
        return [f"{at}: keys {sorted(got) if isinstance(got, dict) else got!r} != {sorted(want)}"]
    return [d for k in want for d in diffs(got[k], want[k], f"{at}.{k}")]


def _file(key: str) -> tuple[Path, int | None]:
    rel, _, off = key.partition("@")
    return V / "fixtures" / rel, (int(off) if off else None)


def ours(key: str) -> dict:
    path, off = _file(key)
    try:
        r = read(path.read_bytes(), off)
    except KitError as e:
        return {"error": e.text}
    s = r["statement"]
    return {"read": clean(r), "check": [analyse(s, st) for st in STATED], "week": D.week_of(s, RULES)}


@pytest.mark.parametrize("key", sorted(EXPECTED["files"]))
def test_each_fixture_equals_check(key):
    assert diffs(ours(key), EXPECTED["files"][key]) == []


def test_every_fixture_has_a_vector_and_the_set_is_not_trivial():
    on_disk = {p.relative_to(V / "fixtures").as_posix() for p in (V / "fixtures").rglob("*") if p.is_file()
               and not p.name.startswith("ATTRIBUTION")}
    assert on_disk == {k.partition("@")[0] for k in EXPECTED["files"]}
    formats = {v["read"]["format"] for v in EXPECTED["files"].values() if "read" in v}
    assert {"ninjatrader", "tradovate", "ibkr_flex", "mt4", "mt5", None} <= formats
    assert any("error" in v for v in EXPECTED["files"].values())
    assert any(v["check"][1]["luck"] for v in EXPECTED["files"].values() if "check" in v)


def test_week_change_and_band_equal_check():
    st = {}
    for rel in EXPECTED["pool_order"]:
        st[rel] = read((V / "fixtures" / rel).read_bytes())["statement"]
    pool = [x for rel in EXPECTED["pool_order"] for x in D.trade_nets(st[rel])]
    for k, want in EXPECTED["pairs"].items():
        b, a = k.split("|")
        now, before = D.week_of(st[b], RULES), D.week_of(st[a], {**RULES, "maxLots": 3})
        wk, wd, n, apart = D.week_nets(st[b]), D.worst_day_of(st[b]), len(st[b]["trades"]), D.week_nets_apart(st[b])
        got = {"change": D.change_of(now, before), "drawn": D.band_line(wk, wd, pool, trades=n, apart=apart),
               "typed": D.band_line(wk, wd, pool, max_loss=100, daily_loss=50, trades=n, apart=apart),
               "none": D.band_line(wk, wd, pool[:5], trades=n, apart=apart)}
        assert diffs(got, want, k) == []


def test_a_planted_parser_defect_is_caught_by_the_vectors(monkeypatch):
    """Must-fail: a reader that keeps commission unsigned (a plausible slip) no longer equals /check."""
    from quantwright.statement import fills
    real = fills.to_statement

    def unsigned(*a, **kw):
        s = real(*a, **kw)
        for t in s["trades"]:
            t["commission"] = abs(t["commission"])
        return s
    monkeypatch.setattr(fills, "to_statement", unsigned)
    from quantwright.statement import ibkr_flex, ninjatrader, tradovate
    for m in (ibkr_flex, ninjatrader, tradovate):
        monkeypatch.setattr(m, "to_statement", unsigned)
    key = "check-parsers/ninjatrader/nt_english_us.csv"
    assert diffs(ours(key), EXPECTED["files"][key]) != []


def test_a_planted_reshuffle_defect_is_caught(monkeypatch):
    """Must-fail: resetting the order each run (instead of carrying it, as /check does) changes the luck tally."""
    from quantwright.statement import check as C
    real = C.reshuffle

    def reset(nets, days, start, limits, seed=C.SEED, runs=C.RESHUFFLES):
        out = {"runs": runs, "target": 0, "limit": 0, "neither": 0}
        rand = __import__("quantwright.statement.js", fromlist=["x"]).mulberry32(seed)
        for _ in range(runs):
            order = list(nets)
            for i in range(len(order) - 1, 0, -1):
                j = int(rand() * (i + 1))
                order[i], order[j] = order[j], order[i]
            o = C.walk(order, days, start, limits)
            out["target" if o == "target" else "neither" if o == "neither" else "limit"] += 1
        return out
    monkeypatch.setattr(C, "reshuffle", reset)
    bad = [k for k, v in EXPECTED["files"].items() if "check" in v and v["check"][1]["luck"]
           and diffs(ours(k), v) != []]
    assert bad, "a reset-per-run reshuffle should differ from /check on at least one fixture"
    monkeypatch.setattr(C, "reshuffle", real)


def _tv_list(tmp_path) -> Path:
    p = tmp_path / "list.csv"
    p.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n"
                 "1,Exit long,Close,2026-10-01 10:00,101,1,1\n1,Entry long,Buy,2026-10-01 09:30,100,1,0\n",
                 encoding="utf-8")
    return p


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def test_cli_json_is_the_same_numbers(tmp_path):
    key = "check-parsers/tradovate/synthetic_performance_commission.csv"
    code, out, _ = run(["statement", str(V / "fixtures" / key), "--json", "--balance", "50000", "--daily", "5",
                        "--max", "10", "--target", "8", "--rules", json.dumps(RULES)])
    assert code == 0
    doc = json.loads(out)
    want = EXPECTED["files"][key]
    assert doc["schema"] == "qw-statement-1"
    assert diffs(doc["read"], want["read"]) == []
    assert diffs(doc["check"], {k: v for k, v in want["check"][1].items() if k != "statement"}) == []
    assert diffs(doc["week"], want["week"]) == []
    assert doc["change"] is None and doc["band"]["kind"] == "none"


def test_cli_refuses_a_tradingview_list_and_never_quotes_it(tmp_path):
    code, out, err = run(["statement", str(_tv_list(tmp_path)), "--json"])
    assert code == 2
    assert json.loads(out) == {"schema": "qw-statement-1", "error": UNREADABLE_TEXT}
    assert "Entry long" not in out + err


def test_cli_typed_limits_and_previous_week():
    a = V / "fixtures" / "check-parsers/ninjatrader/nt_english_us.csv"
    b = V / "fixtures" / "check-parsers/tradovate/tilt_performance.csv"
    code, out, _ = run(["statement", str(b), "--json", "--previous", str(a), "--max-loss", "100", "--rules",
                        json.dumps({"maxLots": 2})])
    doc = json.loads(out)
    assert code == 0 and doc["band"]["kind"] == "typed" and doc["change"]["trades"] == doc["week"]["trades"] - 4


def test_cli_bad_limit_is_refused_with_checks_words(tmp_path):
    f = V / "fixtures" / "check-parsers/tradovate/tilt_performance.csv"
    code, out, _ = run(["statement", str(f), "--json", "--balance", "1000", "--daily", "150"])
    assert code == 2
    assert json.loads(out)["error"] == "The daily loss limit is a % of the starting balance: a number above 0, up to 100."
