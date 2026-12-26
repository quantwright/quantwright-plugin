# SPDX-License-Identifier: MIT
"""record(), the card JSON with mode flags, costs, combined N, sim and the leak fixture."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path

import numpy as np
import pytest

import k4_fixtures as fx
import quantwright
from quantwright import card, cardrows, cli, records, sim, stats
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "templates/artifact/fixtures/card-sim.json").read_text())


def _cli(args, tmp_path):
    out = io.StringIO()
    code = cli.main(args, cli.Deps(home=tmp_path / "home", out=out, err=out))
    return code, out.getvalue()


@pytest.fixture
def trades(tmp_path):
    return fx.trades_csv(tmp_path / "trades.csv", fx.sim_trades())


# ---- stats ----

def test_normal_cdf_error_against_erf_is_the_a_s_bound():
    xs = np.linspace(-6, 6, 100)
    errs = [abs(stats.normal_cdf(x) - 0.5 * math.erfc(-x / math.sqrt(2))) for x in xs]
    print(f"normal_cdf max error against erf: {max(errs):.2e}")  # reported separately
    assert max(errs) < 1.5e-7


def test_at_1b_127_combined_n():
    assert stats.combined_n([10, 25, 40], 1) == 75
    assert stats.combined_n([10, 25, 40], 2) == 76
    with pytest.raises(ValueError):
        stats.combined_n([10, 25], 0)


def test_combine_n_cli_reads_cards(tmp_path):
    c = tmp_path / "c.json"
    c.write_text(json.dumps({"tries": {"n": 40}}))
    code, out = _cli(["combine", "n", "10", "25", str(c), "--weight-sets", "2"], tmp_path)
    assert code == 0 and out.startswith("N = 76")
    c.write_text(json.dumps({"tries": {"n": None}}))
    code, out = _cli(["combine", "n", "10", str(c), "--weight-sets", "1"], tmp_path)
    assert code == 2 and "not logged" in out


def test_pbo_is_low_for_a_dominant_variant_and_middling_for_noise():
    rng = np.random.default_rng(0)
    noise = rng.standard_normal((400, 12)) * 0.01  # KA 3: under 11 versions there is no figure, as in the app
    dom = noise.copy()
    dom[:, 0] += 0.01
    assert stats.pbo_cscv(dom) == 0.0
    assert 0.2 < stats.pbo_cscv(noise) < 0.8
    assert stats.pbo_cscv(noise[:, :6]) is None


# ---- record() and the count ----

def test_record_counts_and_the_chain_catches_an_edit(tmp_path):
    for i in range(50):
        quantwright.record(f"v{i}", "s", lab=tmp_path)
    quantwright.record("v0", "s", lab=tmp_path)  # the same version again is not a new try
    assert records.logged_tries("s", tmp_path) == 50
    assert records.verify_chain(tmp_path) == []
    p = tmp_path / "research" / "graph" / "events.jsonl"  # the lab's one log
    lines = p.read_text().splitlines()
    lines[3] = lines[3].replace('"v3"', '"v3x"')
    p.write_text("\n".join(lines) + "\n")
    assert records.verify_chain(tmp_path) != []
    code, _ = _cli(["verify", str(tmp_path / ".quant")], tmp_path)
    assert code == 1


def test_ml_callback_from_the_skill_logs_one_version_per_trial(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("tc", ROOT / "recipes/ml/trial_counter.py")
    tc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tc)
    rec = lambda label: quantwright.record(label, "ml", lab=tmp_path)  # noqa: E731
    cb = tc.optuna_callback("idea", record=rec)
    for i in range(50):
        cb(None, type("T", (), {"params": {"depth": i}, "values": [0.1]}))
    search = type("S", (), {"cv_results_": {"params": [{"c": i} for i in range(24)], "mean_test_score": [0.5] * 24}})
    tc.log_search_cv("grid", search, record=rec)
    assert records.logged_tries("ml", tmp_path) == 74


def test_unwritable_log_refuses(tmp_path):
    (tmp_path / "research").write_text("not a folder")
    with pytest.raises(Refused, match="Couldn't log this run"):
        quantwright.record("v1", lab=tmp_path)


# ---- the card ----

def _ref_metrics(rows, capital, mult=1.0):
    """A hand-written reference (plain Python loops)."""
    pnl = [((r["exit_price"] - r["entry_price"]) * (1 if r["side"] == "long" else -1) * r["qty"] * mult) for r in rows]
    exit_days = [r["exit_ts"][:10] for r in rows]
    d0, d1 = np.datetime64(rows[0]["entry_ts"][:10]), np.datetime64(max(exit_days))
    days = [str(d) for d in np.arange(d0, d1 + np.timedelta64(1, "D")) if np.is_busday(d)]
    eq, cur, rets, prev = [], capital, [], capital
    for d in days:
        cur += sum(p for p, e in zip(pnl, exit_days) if e == d)
        rets.append(cur / prev - 1)
        prev = cur
        eq.append(cur)
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
    peak, mdd = capital, 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return {"sharpe": m / sd * math.sqrt(252), "max_dd": mdd, "strategy_return": eq[-1] / capital - 1,
            "trades": len(rows), "pnl": pnl}


def test_card_metrics_equal_a_reference_and_k5_shape(tmp_path, trades):
    rows = fx.sim_trades()
    c = card.build(trades, capital=100000, mode=4, lab=tmp_path)
    ref = _ref_metrics(rows, 100000)
    for k in ("sharpe", "max_dd", "strategy_return"):
        assert abs(c["metrics"][k] - ref[k]) <= 1e-9, k
    assert c["metrics"]["trades"] == ref["trades"]
    # the shape the report template reads (card-sim.json)
    for k in FIXTURE:
        if k != "rule_sheet":
            assert k in c, k
    assert set(FIXTURE["metrics"]) <= set(c["metrics"])
    assert {"label", "n", "text"} <= set(c["tries"])
    assert set(c["series"]) <= set(FIXTURE["series"])
    for name, s in c["series"].items():
        for unit in ("x_unit", "y_unit", "left_unit"):
            if unit in FIXTURE["series"][name]:
                assert unit in s, (name, unit)
    assert c["data"]["source"] == card.SYNTHETIC and c["record_url"] is None


def test_at_1b_175_unlogged_card_shows_no_dsr_or_pbo(tmp_path, trades):
    c = card.build(trades, capital=100000, lab=tmp_path)
    assert c["tries"]["label"] == "not logged" and c["tries"]["n"] is None
    assert c["metrics"]["dsr"] is None and c["metrics"]["pbo"] is None
    c = card.build(trades, capital=100000, lab=tmp_path, tries_declared=12)
    assert c["tries"]["label"] == "typed" and c["tries"]["n"] == 12 and c["metrics"]["dsr"] is not None


def test_dsr_uses_n_and_matches_the_formula(tmp_path, trades):
    for i in range(7):
        quantwright.record(f"v{i}", lab=tmp_path)
    c = card.build(trades, capital=100000, lab=tmp_path)
    assert c["tries"] == {"label": "logged", "n": 7, "logged": 7, "typed": None, "text": "7 logged in this study on your machine"}
    pnl = np.array(_ref_metrics(fx.sim_trades(), 100000)["pnl"]) / 100000
    s = stats.per_trade_summary(list(pnl), 7)
    assert abs(c["metrics"]["dsr"] - s["dsr"]) <= 1e-9
    i = c["series"]["dsr_vs_n"]["x"].index(7)
    assert abs(c["series"]["dsr_vs_n"]["y"][i] - s["dsr"]) <= 1e-9


def test_the_card_says_what_the_luck_figures_mean(tmp_path, trades):
    cd = json.loads(_cli(["card", "--json", "--trades", str(trades), "--capital", "10000", "--tries-declared", "12"], tmp_path)[1])
    dsr, psr = cd["metrics"]["dsr"], cd["metrics"]["psr"]
    def share(x):
        return "Under 1%" if x < 0.01 else "Over 99%" if x > 0.99 else f"{x * 100:.0f}%"
    end = "over as many trades. That is not how likely the rule is to have an edge or to make money."
    assert cd["luck"]["dsr"] == (f"{share(dsr)} of rules with a true Sharpe as high as luck alone gives the top one of 12 tries "
                                 f"would look worse than this, {end}")
    assert cd["luck"]["psr"] == f"{share(psr)} of rules with no edge would look worse than this by luck alone, {end}"
    assert any(cd["luck"]["dsr"] in line for line in cd["report"]) == ("cannot_judge" not in cd)
    alone = json.loads(_cli(["card", "--json", "--trades", str(trades), "--capital", "10000"], tmp_path)[1])  # no tries logged: no Deflated Sharpe, so no sentence
    assert alone["metrics"]["dsr"] is None and "dsr" not in alone["luck"]


@pytest.mark.parametrize("share,says", [(0.004, "Under 1% of"), (0.406, "41% of"), (0.996, "Over 99% of")])
def test_a_luck_figure_never_reads_as_certain(share, says):
    assert cardrows.luck_words(share, 40).startswith(says)
    assert "luck alone gives the top one of 40 tries" in cardrows.luck_words(share, 40) and "no edge" in cardrows.luck_words(share, 1)


def test_variants_pbo_and_plateau_from_recorded_runs(tmp_path):
    for i, (f, sl) in enumerate([(5, 40), (10, 40), (5, 50), (10, 50)]):
        t = fx.trades_csv(tmp_path / f"t{i}.csv", fx.sim_trades(seed=10 + i))
        quantwright.record(f"ma {f}/{sl}", params={"fast": f, "slow": sl}, trades=t, capital=100000, lab=tmp_path)
    c = card.from_record("latest", lab=tmp_path)
    assert len(c["series"]["variants"]["labels"]) == 4
    assert c["metrics"]["pbo"] is None and "needs at least 11 versions" in c["pbo_note"]  # KA 3
    assert c["series"]["plateau"]["cols"] == ["5", "10"] and c["series"]["plateau"]["rows"] == ["40", "50"]
    assert c["run_id"].startswith("run-")


def test_card_latest_with_study_is_that_studys_latest_run(tmp_path):
    """`qwk card --json latest --study <idea>` (the idea skill's line): a later run in another study is not picked;
    a study with no run is a plain refusal; without --study, latest stays the lab's latest."""
    ta = fx.trades_csv(tmp_path / "a.csv", fx.sim_trades(seed=1))
    tb = fx.trades_csv(tmp_path / "b.csv", fx.sim_trades(seed=2))
    a = quantwright.record("a1", "A", trades=ta, capital=1e5, lab=tmp_path)
    b = quantwright.record("b1", "B", trades=tb, capital=1e5, lab=tmp_path)
    code, out = _cli(["card", "--json", "latest", "--study", "A", "--lab", str(tmp_path)], tmp_path)
    assert code == 0 and json.loads(out)["run_id"] == a
    code, out = _cli(["card", "--json", "latest", "--lab", str(tmp_path)], tmp_path)
    assert code == 0 and json.loads(out)["run_id"] == b
    code, out = _cli(["card", "--json", "latest", "--study", "C", "--lab", str(tmp_path)], tmp_path)
    assert code != 0 and "No run in study C" in out
    with pytest.raises(Refused, match="No run in study C"):
        records.find("latest", tmp_path, study="C")


def test_card_latest_passes_over_a_newer_try_without_trades_and_says_so(tmp_path):
    """A tuning callback logs its tries after the last run; `latest` answered "has no trade list here" about one of them."""
    t = fx.trades_csv(tmp_path / "a.csv", fx.sim_trades(seed=1))
    rid = quantwright.record("a1", "A", trades=t, capital=1e5, lab=tmp_path)
    assert not [x for x in card.from_record("latest", lab=tmp_path)["report"] if "newest version" in x]
    for i in range(2):
        quantwright.record(f"A: optuna trial {i}", "A", lab=tmp_path)
    code, out = _cli(["card", "--json", "latest", "--study", "A", "--lab", str(tmp_path)], tmp_path)
    c = json.loads(out)
    assert code == 0 and c["run_id"] == rid
    assert c["report"][-1] == f"This card is {rid} (a1), the newest version with a trade list; 2 newer tries have none."
    assert c["tries"]["n"] == 3
    quantwright.record("only a try", "B", lab=tmp_path)
    with pytest.raises(Refused, match="has no trade list here"):
        card.from_record("latest", lab=tmp_path, study="B")


def test_record_then_card_refuses_a_changed_trade_file(tmp_path, trades):
    rid = quantwright.record("v1", trades=trades, capital=1e5, lab=tmp_path)
    trades.write_text(trades.read_text().replace("long", "short", 1))
    assert card.from_record(rid, lab=tmp_path)["run_id"] == rid  # KA 3: the lab keeps its own copy
    kept = Path(records.find(rid, tmp_path)["result"]["trades"]["path"])
    kept.write_text(kept.read_text().replace("long", "short", 1))
    with pytest.raises(Refused, match="changed since it was recorded"):
        card.from_record(rid, lab=tmp_path)


# ---- costs ----

def _futures_trades(tmp_path):
    rows = fx.sim_trades(n=20, symbol="ESH4", mult_px=50)  # ES-shaped prices around 5000
    for r in rows:
        r["entry_price"] = round(r["entry_price"] * 4) / 4
        r["exit_price"] = round(r["exit_price"] * 4) / 4
    return rows, fx.trades_csv(tmp_path / "es.csv", rows)


def test_at_1b_71_futures_costs_equal_a_reference(tmp_path):
    rows, path = _futures_trades(tmp_path)
    costs = tmp_path / "costs.toml"
    costs.write_text('commission = { value = 2.5, unit = "per_contract" }\n'
                     'slippage = { value = 1, unit = "ticks", tick_size = 0.25 }\n'
                     'spread = { value = 0.5, unit = "ticks", tick_size = 0.25 }\n')
    c = card.build(path, capital=1e6, costs_path=costs, lab=tmp_path)
    per_side = lambda q: 2.5 * q + 1 * 0.25 * q * 50 + 0.5 * 0.25 * q * 50  # noqa: E731
    net = [p - 2 * per_side(r["qty"]) for p, r in zip(_ref_metrics(rows, 1e6, 50)["pnl"], rows)]
    tr = card.read_trades(path)
    got = card.net_pnl(tr, card.load_costs(costs), None, 50.0)
    assert np.max(np.abs(got - np.array(net))) <= 1e-9
    assert c["assumptions"]["text"].startswith("Checked at your stated costs: commission 2.5 per contract per side")
    assert c["multiplier"] == {"value": 50.0, "source": "qwk's contract-spec table"} and c["futures"]
    assert c["series"]["cost_ladder"]["labels"] == ["x0", "x1", "x1.5", "x2"]
    assert c["cost_flags"] == []


def test_stock_bp_costs_and_next_bar_open(tmp_path):
    days = np.busday_offset(np.datetime64("2024-01-02"), np.arange(30), roll="forward")
    bars = {"session_date": days, "open": np.arange(30) + 100.0, "high": np.arange(30) + 101.5,
            "low": np.arange(30) + 99.0, "close": np.arange(30) + 100.5, "volume": np.full(30, 1e5)}
    fx.write_bars(bars, tmp_path, "parquet", "daily")
    rows = [{"entry_ts": f"{days[i]}", "exit_ts": f"{days[i + 3]}", "side": "long", "qty": 100, "entry_price": 1,
             "exit_price": 1, "symbol": "SIMSTOCK"} for i in range(0, 24, 4)]
    path = fx.trades_csv(tmp_path / "st.csv", rows)
    costs = tmp_path / "costs.toml"
    costs.write_text('commission = { value = 0, unit = "bp_notional" }\nslippage = { value = 5, unit = "bp_notional" }\n'
                     'fill = "next_bar_open"\n')
    tr = card.read_trades(path)
    got = card.net_pnl(tr, card.load_costs(costs), card.read_bars(tmp_path / "daily.parquet"), 1.0)
    ref = []
    for i in range(0, 24, 4):
        ep, xp = 100.0 + i + 1, 100.0 + i + 4  # the next bar's open after the signal bar
        ref.append((xp - ep) * 100 - 5e-4 * ep * 100 - 5e-4 * xp * 100)
    assert np.max(np.abs(got - np.array(ref))) <= 1e-9
    c = card.build(path, capital=1e5, bars_path=tmp_path / "daily.parquet", costs_path=costs, lab=tmp_path,
                   start=str(days[0]), end=str(days[-1]))  # KA 2: buy-and-hold needs the tested dates
    assert "zero_commission" in c["cost_flags"] and "the next bar's open" in c["assumptions"]["text"]
    assert c["metrics"]["buy_hold_return"] is not None


@pytest.mark.parametrize("toml,word", [
    ('slippage = { value = -1, unit = "bp_notional" }', "slippage.value: can't be negative"),
    ('commission = { value = 1, unit = "per_lot" }', "commission.unit: unknown unit"),
    ('slippage = { value = 1, unit = "ticks" }', "slippage.tick_size: a ticks value needs tick_size"),
])
def test_at_1b_72_invalid_cost_models_exit_2(tmp_path, trades, toml, word):
    (tmp_path / "costs.toml").write_text(toml + "\n")
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--costs",
                      str(tmp_path / "costs.toml"), "--lab", str(tmp_path)], tmp_path)
    assert code == 2 and out.startswith("Not checked: costs.toml " + word)


def test_at_1b_72_no_model_and_costs_included(tmp_path, trades):
    c = card.build(trades, capital=1e5, lab=tmp_path)
    assert c["assumptions"]["text"].startswith("Fills and costs are your own; not checked.")
    (tmp_path / "costs.toml").write_text("costs_included = true\n")
    c = card.build(trades, capital=1e5, costs_path=tmp_path / "costs.toml", lab=tmp_path)
    assert c["assumptions"]["text"].startswith("Fills and costs are your own; not checked.")


# ---- modes ----

def test_at_1b_177_mode_2_card_has_no_price_curve_trade_or_date_series(tmp_path, trades):
    c = card.build(trades, capital=1e5, lab=tmp_path, tries_declared=3)
    c["mode"] = 2
    c = card.apply_mode(c)
    assert set(c["series"]) <= card.MODE2_KEEP
    assert not {"equity", "drawdown", "mc_band", "spc", "outcome_calendar", "regime_year"} & set(c["series"])


def test_at_1b_189_tradingview_trade_list_is_mode_1(tmp_path):
    tv = tmp_path / "List of trades.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n1,Entry Long,L,2024-01-02 10:00,1,1,0\n")
    c = card.build(tv, capital=1e5, lab=tmp_path)
    assert c["mode"] == 1 and c["dataset_from_tradingview_export"] and c["metrics"] is None and c["series"] == {}


def test_card_text_never_says_verified_odds_or_chance(tmp_path, trades):
    for i in range(3):
        quantwright.record(f"v{i}", lab=tmp_path)
    text = card.dumps(card.build(trades, capital=1e5, mode=4, lab=tmp_path)).lower()
    for w in ("verified", " odds", "chance"):
        assert w not in text


def test_card_cli_prints_ascii_json_with_no_script_tag(tmp_path, trades):
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--title", "a </script> b",
                      "--lab", str(tmp_path)], tmp_path)
    assert code == 0 and "</script" not in out and json.loads(out)["title"] == "a </script> b"


# ---- sim and the leak fixture ----

def test_sim_is_seeded_and_always_labelled(tmp_path):
    a1, a2 = sim.market(1102), sim.market(1102)
    assert all(np.array_equal(a1[k], a2[k]) for k in a1)
    code, out = _cli(["sim", "--seed", "1102", "--edge", "0", "--out", str(tmp_path / "s")], tmp_path)
    assert code == 0 and "synthetic, not market data" in out
    assert "synthetic, not market data" in (tmp_path / "s" / "dataset.toml").read_text()
    m = __import__("quantwright.data.convert", fromlist=["add"]).add(recipe="contract", out_dir=tmp_path / "s",
                                                                    home=tmp_path / "home")
    assert m["created"] and m["licence_row"] == "sim"


def test_sim_holdout_second_look_is_refused(tmp_path):
    # The second request for the same hidden bars warns and refuses; nothing is rewritten or logged.
    t1 = sim.holdout(5, tmp_path / "h", lab=tmp_path)
    assert "your one look" in t1 and "synthetic, not market data" in t1
    before = (tmp_path / "h" / "holdout.parquet").stat().st_mtime_ns
    n = len(__import__("quantwright.records", fromlist=["read"]).read(tmp_path))
    with pytest.raises(Refused, match="already looked"):
        sim.holdout(5, tmp_path / "h", lab=tmp_path)
    assert (tmp_path / "h" / "holdout.parquet").stat().st_mtime_ns == before
    assert len(__import__("quantwright.records", fromlist=["read"]).read(tmp_path)) == n
    assert "your one look" in sim.holdout(6, tmp_path / "h6", lab=tmp_path)  # another seed is other hidden bars


def test_leak_fixture_is_caught_and_the_clean_rule_passes(tmp_path):
    code, out = _cli(["sim", "--leak", "--check"], tmp_path)
    assert code == 0 and "caught" in out and "Clean rule: passes" in out


def test_leak_check_fails_when_the_check_cannot_see_the_future():
    close = sim.market(9, 300)["close"]
    assert sim.truncation_check(sim.leaky_rule, close)
    assert not sim.truncation_check(sim.clean_rule, close)


def test_sim_card_holdout_status_follows_the_looks(tmp_path, trades):
    assert card.build(trades, capital=1e5, mode=4, lab=tmp_path)["holdout"] == "self-sealed, not looked at"
    sim.holdout(7, tmp_path / "h", lab=tmp_path)
    assert card.build(trades, capital=1e5, mode=4, lab=tmp_path)["holdout"] == "self-sealed, looked at once"
    with pytest.raises(Refused):  # a second look is refused, so the card stays at one look
        sim.holdout(7, tmp_path / "h", lab=tmp_path)
    assert card.build(trades, capital=1e5, mode=4, lab=tmp_path)["holdout"] == "self-sealed, looked at once"
    # a lab logged by an older kit may hold a second look; the card still says so
    records.record("hold-out look 2 on SIM-7", "default", params={"seed": 7}, lab=tmp_path, kind="holdout_look", mode=4)
    assert "no longer a hold-out" in card.build(trades, capital=1e5, mode=4, lab=tmp_path)["holdout"]
    assert card.build(trades, capital=1e5, mode=3, lab=tmp_path)["holdout"] == "no hold-out set"


def test_rule_sheet_shows_the_users_own_words(tmp_path, trades):
    rule = tmp_path / "rule.py"
    rule.write_text("def signal(x): return x > 0\n")
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--rule-file", str(rule),
                      "--decision-text", "Review after 40 more trades.", "--size-typed", "1 contract",
                      "--review-date", "2027-01-15", "--lab", str(tmp_path)], tmp_path)
    rs = json.loads(out)["rule_sheet"]
    assert set(rs) == set(FIXTURE["rule_sheet"])
    assert rs["size_typed"] == "1 contract (typed by you)" and rs["decision_text"] == "Review after 40 more trades."
    assert len(rs["rule_hash"]) == 8 and "not a verdict" in rs["band_text"]
