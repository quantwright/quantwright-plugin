# SPDX-License-Identifier: MIT
"""The deterministic recipes: every known shape, three messy variants each, all synthetic.

Format, time zone, bar size, stamp convention and units must come out right (the stored data_root equals the truth's),
or the import exits 2 with at most three questions, asked only about what the data can't confirm. Must-fail: a build
that silently picks a zone the data can't settle, and a build that asks a fourth question.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli
from quantwright.data import catalog, convert, recipes
from quantwright.statement.rules import detect_shape
from quantwright.util import Refused

import recipe_fixtures as F  # noqa: E402  (tests/k4b is on sys.path through conftest's ROOT and pytest's rootdir)

ROOT = Path(__file__).resolve().parents[2]
STMT = ROOT / "vectors" / "statement" / "fixtures"
CASES = [(shape, v) for shape, (_, vs, _) in F.SHAPES.items() for v in vs]


def run(argv, home):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err, home=home))
    return code, out.getvalue(), err.getvalue()


def truth_root(a: dict, symbol: str) -> str:
    keep = {k: v for k, v in a.items()}
    return catalog.data_root(keep, symbol)[0]


@pytest.mark.parametrize("shape,variant", CASES)
def test_every_recipe_fixture_reaches_the_truth(tmp_path, shape, variant):
    maker, _, answers = F.SHAPES[shape]
    path, truth, symbol = maker(tmp_path, variant)
    m = convert.add(recipe="auto", out_dir=path, home=tmp_path / "home", answers=answers)
    assert m["symbol"] == symbol
    assert m["data_root"] == truth_root(truth, symbol), (shape, variant, m["recipe_run"]["decided"])
    assert m["recipe_run"]["name"] in recipes.RECIPES
    assert m["made_by"].startswith("recipe ")


def test_the_recipe_rebuilds_from_raw_to_the_same_root(tmp_path):
    path, _, _ = F.mt5_bars(tmp_path, "zip")
    m = convert.add(recipe="auto", out_dir=path, home=tmp_path / "home")
    ok, text = convert.rebuild(m["ds_id"], m["version"], home=tmp_path / "home")
    assert ok, text


def test_licence_rows_set_by_recipes(tmp_path):
    p, _, _ = F.stooq(tmp_path, "plain")
    assert convert.add(recipe="auto", out_dir=p, home=tmp_path / "h")["licence_row"] == "stooq"
    p, _, _ = F.generic(tmp_path, "plain")
    assert convert.add(recipe="auto", out_dir=p, home=tmp_path / "h")["licence_row"] == "unknown"


def test_zone_the_data_cannot_settle_is_a_question_never_a_guess(tmp_path):
    """Midday-only stock bars fit XNYS hours under several clocks: qwk asks, and nothing is added."""
    a = F.stock_bars(lo=(11, 0), hi=(14, 0))
    lines = ["datetime,open,high,low,close,volume"]
    for i, t in enumerate(a["ts"]):
        w = F.wall(int(t), "America/New_York")
        lines.append(f"{w:%Y-%m-%d %H:%M:%S}," + ",".join(F.px(a[k][i]) for k in ("open", "high", "low", "close")) + ",5")
    p = tmp_path / "SIMQ_mid.csv"
    p.write_text("\n".join(lines) + "\n")
    code, out, _ = run(["data", "add", str(p), "--recipe", "auto", "--answer", "venue=XNYS"], tmp_path / "home")
    assert code == 2
    doc = json.loads(out)
    assert [q["key"] for q in doc["questions"]] == ["tz"]
    assert "America/New_York" in doc["questions"][0]["choices"]
    assert not (tmp_path / "home" / "datasets").exists()
    code, out, _ = run(["data", "add", str(p), "--recipe", "auto", "--answer", "venue=XNYS", "--answer",
                        "tz=America/New_York"], tmp_path / "home")
    assert code == 0, out
    assert (tmp_path / "home" / "datasets").exists()


def test_a_planted_build_that_picks_the_best_fit_silently_fails(tmp_path, monkeypatch):
    """Must-fail: a settler that keeps only the best-scoring zone adds a dataset the data can't vouch for."""
    real = recipes.settle_zone

    def greedy(*a, **k):
        r = real(*a, **k)
        r["distinct"] = r["distinct"][:1]
        return r
    monkeypatch.setattr(recipes, "settle_zone", greedy)
    with pytest.raises(AssertionError):
        test_zone_the_data_cannot_settle_is_a_question_never_a_guess(tmp_path)


def questions_ok(questions: list[dict]) -> list[str]:
    bad = []
    if len(questions) > recipes.MAX_QUESTIONS:
        bad.append(f"{len(questions)} questions (at most {recipes.MAX_QUESTIONS})")
    for q in questions:
        if q["key"] not in ("symbol", "venue", "tz", "date_order", "stamp"):
            bad.append(f"a question about {q['key']}, which the data can confirm")
    return bad


def test_nothing_known_still_asks_at_most_three_questions(tmp_path):
    p = tmp_path / "bars.csv"
    p.write_text("datetime,open,high,low,close,volume\n" +
                 "".join(f"2024-03-05 10:{i:02d}:00,1.5,1.6,1.4,1.5,3\n" for i in range(40)))
    with pytest.raises(recipes.Questions) as e:
        convert.add(recipe="auto", out_dir=p, home=tmp_path / "h")
    assert questions_ok(e.value.questions) == []
    assert {q["key"] for q in e.value.questions} == {"symbol", "venue"}


def test_a_fourth_question_or_one_the_data_answers_is_caught():
    """Must-fail on the checker itself: four questions, or a question about bar size, are refused."""
    four = [{"key": k} for k in ("symbol", "venue", "tz", "date_order")]
    assert questions_ok(four) != []
    assert questions_ok([{"key": "bar"}]) != []


def test_ambiguous_day_order_is_one_question(tmp_path):
    p = tmp_path / "ES_amb.csv"
    p.write_text("date,time,open,high,low,close,volume\n" + "".join(
        f"0{d}/0{d}/2024,10:00:00,5000,5000.25,4999.75,5000,1\n" for d in range(1, 9)))
    with pytest.raises(recipes.Questions) as e:
        convert.add(recipe="auto", out_dir=p, home=tmp_path / "h")
    assert [q["key"] for q in e.value.questions] == ["date_order"]


# ---- shapes that are never a recipe: routed, or a converter's job ----

@pytest.mark.parametrize("rel", sorted(p.relative_to(STMT).as_posix() for p in STMT.rglob("*")
                                       if p.is_file() and "ATTRIBUTION" not in p.name and "planted" not in p.parts))
def test_broker_statements_are_routed_to_qwk_statement(tmp_path, rel):
    if rel.endswith("synthetic-trades.csv") or rel.endswith("flex_no_trades.xml"):
        pytest.skip("a plain trade CSV or an empty Flex file is not a known statement shape")
    with pytest.raises(Refused, match="qwk statement"):
        convert.add(recipe="auto", out_dir=STMT / rel, home=tmp_path / "h")
    assert not (tmp_path / "h").exists()


@pytest.mark.parametrize("k", [0, 1, 2])
def test_tradingview_lists_are_routed_to_the_reader(tmp_path, k):
    with pytest.raises(Refused, match="qwk import tv-csv"):
        convert.add(recipe="auto", out_dir=F.tradingview_list(tmp_path, k), home=tmp_path / "h")


def test_dbn_magic_routes_to_databento_and_dbg_does_not():
    """The formats.json fingerprint is DBN's own magic, 44 42 4e (it read 44 42 47, "DBG", before)."""
    assert (detect_shape(b"DBN\x01" + b"\x00" * 60) or {}).get("id") == "databento_csv"
    assert (detect_shape(b"DBG\x01" + b"\x00" * 60) or {}).get("id") != "databento_csv"


def test_fixture_count_meets_the_bar():
    routed = 3 + 6 + len([p for p in STMT.rglob("*") if p.is_file() and "ATTRIBUTION" not in p.name
                          and "planted" not in p.parts])
    assert len(CASES) + routed >= 45
    assert len(F.SHAPES) + 2 + 5 + 2 >= 15  # 8 recipe shapes; 2 TradingView; 5 statement shapes; Kibot, FirstRate
    assert np.all([len(vs) == 3 for _, vs, _ in F.SHAPES.values()])


# ---- the vendor and platform recipes (about 15 real ones; a redirect is never counted as one) ----

VCASES = [(name, v) for name, (_, vs, _) in F.VENDORS.items() for v in vs]


@pytest.mark.parametrize("name,variant", VCASES)
def test_vendor_recipes_reach_the_truth(tmp_path, name, variant):
    maker, _, answers = F.VENDORS[name]
    path, truth, symbol = maker(tmp_path, variant)
    # alphavantage's header is any file's: chosen by name. The rest are found by their own header (auto).
    m = convert.add(recipe=name if name == "alphavantage" else "auto", out_dir=path, home=tmp_path / "home",
                    answers=answers)
    assert m["recipe_run"]["name"] == name
    assert m["symbol"] == symbol
    assert m["data_root"] == truth_root(truth, symbol), (name, variant, m["recipe_run"]["decided"])


def test_licence_rows_of_vendor_recipes(tmp_path):
    rows = {}
    for name in ("alpaca", "polygon", "tiingo", "dukascopy"):
        folder = tmp_path / name
        folder.mkdir()
        p, _, _ = F.VENDORS[name][0](folder, "plain")
        rows[name] = convert.add(recipe="auto", out_dir=p, home=tmp_path / "h")["licence_row"]
    assert rows == {"alpaca": "alpaca", "polygon": "massive", "tiingo": "tiingo_own", "dukascopy": "unknown"}


def test_there_are_at_least_fifteen_real_recipes_and_no_redirect_is_one():
    assert len(recipes.RECIPES) >= 15
    assert not set(recipes.RECIPES) & set(recipes.ROUTED)
    for r in recipes.RECIPES:  # every recipe has a fixture here or above
        assert r in F.SHAPES or r in F.VENDORS or r in ("excel", "generic", "kibot", "firstrate")  # the last two: tests/ka/test_ka9_vendor_files.py


def test_binance_is_not_a_recipe():
    """Binance spot data is PROHIBITED by the data-licensing audit: no recipe, and no word of support."""
    assert not any("binance" in r for r in recipes.RECIPES)
    assert "binance" not in (recipes.__doc__ or "").lower()


def test_vendor_header_beats_the_yahoo_fingerprint(tmp_path):
    """Must-fail: Tiingo's columns also fit Yahoo's. Checked after formats.json, it would be read as Yahoo."""
    p, _, _ = F.tiingo(tmp_path, "plain")
    assert (detect_shape(p.read_bytes()) or {}).get("id") == "yahoo"
    assert recipes.detect(p) == "tiingo"


def test_a_planted_vendor_check_after_the_shape_check_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "VENDOR_HEADERS", {})
    with pytest.raises(AssertionError):
        test_vendor_header_beats_the_yahoo_fingerprint(tmp_path)


def test_alphavantage_zone_is_what_the_data_shows_not_what_the_format_says(tmp_path):
    """Must-fail: AV bars on a Chicago clock must not be filed as US Eastern on the format's say-so."""
    a = F.stock_bars(seed=94)
    lines = ["timestamp,open,high,low,close,volume"]
    for i, t in enumerate(a["ts"]):
        w = F.wall(int(t), "America/Chicago")
        lines.append(f"{w:%Y-%m-%d %H:%M:%S}," + ",".join(F.px(a[k][i]) for k in ("open", "high", "low", "close")) + f",{int(a['volume'][i])}")
    p = tmp_path / "SIMV_chicago.csv"
    p.write_text("\n".join(lines) + "\n")
    m = convert.add(recipe="alphavantage", out_dir=p, home=tmp_path / "h")
    assert m["recipe_run"]["decided"]["tz"] == "America/Chicago"
    assert m["data_root"] == truth_root(a, "SIMV")
