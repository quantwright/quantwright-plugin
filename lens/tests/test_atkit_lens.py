"""Acceptance tests on the Lens.

No Pine runner exists in this kit, so the Pine half of each test is checked on the template's
text and on the reference's rendered block, and the half that needs Pine to run is a skipped finding. Each check
is a function over text, so a planted twin can be handed to the same function and must fail.
"""
import re
from pathlib import Path

import pytest

from lens_ref import render as R
from lens_ref import stats as S

LENS = Path(__file__).resolve().parents[1]
TEMPLATE = (LENS / "template/lens-block.pine").read_text(encoding="utf-8")
STRAT = (LENS / "fixtures/strategies/s01_sma_cross.pine").read_text(encoding="utf-8")
VERDICT = re.compile(r"\b(pass|fail|robust|edge found|good|bad)\b", re.I)


def _row(text: str, label: str) -> str:
    m = re.search(r'row := lens_cell\(row, "' + re.escape(label) + r'",.*', text)
    return m.group(0) if m else ""


# ---- the chart-type warning and amber "commission 0" ----

def chart_type_errors(text: str) -> list[str]:
    row = _row(text, "chart type")
    ctype = re.search(r"string ctype = .*", text)
    errs = []
    if not ctype or "chart.is_heikinashi" not in ctype.group(0) or "Heikin Ashi (non-standard" not in ctype.group(0):
        errs.append("no Heikin Ashi chart-type warning")
    if "chart.is_standard ? cw : ca" not in row:
        errs.append("a non-standard chart type is not amber")
    return errs


def commission_errors(text: str) -> list[str]:
    row = _row(text, "commission")
    errs = []
    if 'comm == 0 ? "commission 0"' not in row:
        errs.append("no 'commission 0' text")
    if not re.search(r"comm == 0 \? ca : cw\)\s*$", row):
        errs.append("commission 0 is not amber")
    return errs


def test_at_1b_22_a_heikin_ashi_chart_shows_the_warning_and_amber():
    assert chart_type_errors(TEMPLATE) == []
    assert "color ca = color.orange" in TEMPLATE
    block = R.block_for(STRAT, {"today": "2026-12-03"})
    assert chart_type_errors(block) == []  # the block that is pasted carries it too


def test_at_1b_22_commission_zero_shows_amber_commission_0():
    assert commission_errors(TEMPLATE) == []
    # the reference reads the same fact from the planted run: no commission paid
    bars = [{"time": 1_700_000_000_000 + i * 86_400_000, "close": 100.0, "high": 100.0, "low": 100.0,
             "equity": 10000.0, "position_size": 0.0} for i in range(5)]
    out = S.lens_stats({"initial_capital": 10000.0, "pointvalue": 1.0, "bars": bars, "trades": [], "settings": {}})
    assert out["commission_zero"] is True


def test_at_1b_22_must_fail_a_template_with_no_warning_and_a_white_commission_zero():
    no_ha = TEMPLATE.replace("chart.is_heikinashi ? ", "false ? ")
    assert chart_type_errors(no_ha) != []
    white = TEMPLATE.replace('comm == 0 ? ca : cw)', 'cw)')
    assert commission_errors(white) == ["commission 0 is not amber"]


# ---- no order at or after the seal, on an Essential-shaped run (no date_to) ----

def seal_guard_errors(text: str) -> list[str]:
    errs = []
    if "seal_date = input.time(" not in text:
        errs.append("no seal_date input")
    if not re.search(r"lens_guard = lens_seal_on and nz\(lens_next_open, nz\(time_close, time\)\) >= seal_date", text):
        errs.append("the guard does not look at the next bar's open")
    body = text.split("if lens_guard", 1)[1].split("lens_in_window", 1)[0] if "if lens_guard" in text else ""
    if "strategy.cancel_all()" not in body:
        errs.append("pending orders are not cancelled at the seal")
    if "strategy.close_all(" not in body:
        errs.append("an open position is not closed at the seal")
    if re.search(r"\bdate_to\b|strategy\.risk\.", text.split("// ── Maths", 1)[0]):
        errs.append("the guard depends on date_to or a risk halt that Essential does not have")
    return errs


def test_at_1b_23_the_seal_guard_cancels_and_closes_from_seal_date_with_no_date_to():
    assert seal_guard_errors(TEMPLATE) == []
    block = R.block_for(STRAT, {"today": "2026-12-03", "seal_from": "2024-01-01"})
    assert 'seal_date = input.time(1704067200000, ' in block
    assert seal_guard_errors(block) == []


def test_at_1b_23_must_fail_a_guard_that_only_cancels_and_one_that_waits_for_date_to():
    no_close = TEMPLATE.replace("strategy.close_all(comment = \"seal\", immediately = true)", "na")
    assert "an open position is not closed at the seal" in seal_guard_errors(no_close)
    late = TEMPLATE.replace("nz(lens_next_open, nz(time_close, time)) >= seal_date", "time > seal_date")
    assert "the guard does not look at the next bar's open" in seal_guard_errors(late)


@pytest.mark.skip(reason="waits D9")
def test_at_1b_23_run_the_guard_on_an_essential_stub_and_count_orders_after_the_seal():
    raise AssertionError("needs a Pine runner")


# ---- the header and the table's words ----

def header_errors(block: str, verified: bool) -> list[str]:
    first = block.split("\n", 4)[:4]
    has = any("unverified on TradingView" in ln for ln in first)
    return [] if has == (not verified) else ["header 'unverified on TradingView' does not follow lens_verified"]


def verdict_errors(text: str) -> list[str]:
    cells = re.findall(r'"([^"\n]*)"', text)
    return sorted({m.group(0).lower() for c in cells for m in [VERDICT.search(c)] if m})


def test_at_1b_24_the_header_carries_unverified_until_lens_verified_exists():
    unverified = R.block_for(STRAT, {"today": "2026-12-03"})
    assert header_errors(unverified, verified=False) == []
    assert "unverified on TradingView" in unverified.split("\n", 4)[3]
    verified = R.block_for(STRAT, {"today": "2026-12-03", "lens_verified": True})
    assert "unverified on TradingView" not in verified
    assert header_errors(verified, verified=True) == []


def test_at_1b_24_the_table_holds_no_verdict_word_in_the_template_or_a_rendered_block():
    assert verdict_errors(TEMPLATE) == []
    assert verdict_errors(R.block_for(STRAT, {"today": "2026-12-03"})) == []


def test_at_1b_24_must_fail_a_header_with_the_label_dropped_and_a_cell_that_says_robust():
    block = R.block_for(STRAT, {"today": "2026-12-03"}).replace("unverified on TradingView", "verified")
    assert header_errors(block, verified=False) != []
    planted = TEMPLATE.replace('"too few trades to tell"', '"robust edge found"', 1)
    assert "robust" in verdict_errors(planted)


# ---- the fixtures folder ----

BANNED = ["tv_trades", "trades-", "engine_trades", "generated.cpp", "data/"]


def banned_hits(root: Path) -> list[str]:
    hits = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            t = p.read_text(encoding="utf-8", errors="ignore") + p.as_posix()
            hits += [f"{p.name}: {b}" for b in BANNED if b in t.replace(root.as_posix(), "")]
    return hits


def test_at_1b_25_no_pineforge_tape_or_engine_file_name_is_in_the_fixtures():
    assert banned_hits(LENS / "fixtures") == []
    assert banned_hits(LENS / "fixtures") == [] and not any(
        "tradingview" in p.name.lower() for p in (LENS / "fixtures").rglob("*") if p.is_file())


def test_at_1b_25_must_fail_a_fixtures_folder_with_an_engine_trades_file(tmp_path):
    (tmp_path / "engine_trades.csv").write_text("a,b\n")
    assert banned_hits(tmp_path) == ["engine_trades.csv: engine_trades"]


def corpus_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("strategy.pine")]


def corpus_errors(root: Path) -> list[str]:
    """Own strategies are fine. Any file from the pinned corpus (validation/*/strategy.pine) ships with LICENSE,
    NOTICE and SOURCE beside the fixtures."""
    if not corpus_files(root):
        return []
    return [f"corpus file shipped without {n}" for n in ("LICENSE", "NOTICE", "SOURCE") if not (root / n).is_file()]


def test_at_1b_25_the_fixtures_are_our_own_or_corpus_files_that_ship_with_licence_notice_and_source():
    own = list((LENS / "fixtures/strategies").glob("*.pine"))
    assert own and corpus_errors(LENS / "fixtures") == []


def test_at_1b_25_no_test_compares_with_tradingview_tapes():
    for p in LENS.joinpath("tests").glob("*.py"):
        if p.name != Path(__file__).name:
            t = p.read_text(encoding="utf-8")
            assert not re.search(r"tv_trades|engine_trades|trades-\d", t), p.name


def test_at_1b_25_must_fail_a_corpus_file_with_no_licence(tmp_path):
    (tmp_path / "validation" / "x").mkdir(parents=True)
    (tmp_path / "validation" / "x" / "strategy.pine").write_text("//@version=6\n")
    assert corpus_errors(tmp_path) == ["corpus file shipped without LICENSE", "corpus file shipped without NOTICE",
                                       "corpus file shipped without SOURCE"]


def notice_names_pineforge(root: Path) -> list[str]:
    return [p.name for p in root.glob("*.md") if "pineforge" in p.read_text(encoding="utf-8").lower()]


def test_at_1b_249_with_no_corpus_file_shipped_no_notice_names_pineforge():
    shipped = [p for p in (LENS / "fixtures").rglob("*") if p.is_file() and "pineforge" in p.as_posix().lower()]
    assert corpus_files(LENS / "fixtures") == [] and shipped == []
    assert notice_names_pineforge(LENS.parent) == []


def test_at_1b_249_must_fail_a_notice_that_names_pineforge_with_nothing_shipped(tmp_path):
    (tmp_path / "THIRD-PARTY-NOTICES.md").write_text("Fixtures from PineForge.\n")
    assert notice_names_pineforge(tmp_path) == ["THIRD-PARTY-NOTICES.md"]


# ---- fix 6, the reference half ----

def fix6_errors(text: str) -> list[str]:
    errs = []
    if "ours: bar returns, risk-free 0" not in _row(text, "Sharpe") or "TradingView's: monthly returns" not in _row(text, "Sharpe"):
        errs.append("the Sharpe basis is not stated")
    if not _row(text, "slippage") or not _row(text, "commission"):
        errs.append("the costs are not stated")
    errs += commission_errors(text)
    errs += [f"verdict word {w}" for w in verdict_errors(text)]
    if "buy and hold, same window" not in text:
        errs.append("no buy-and-hold row")
    return errs


def test_at_1b_83_fix_6_states_the_sharpe_basis_and_the_costs_and_has_no_verdict_word():
    assert fix6_errors(TEMPLATE) == []


def test_at_1b_83_the_reference_returns_cagr_exposure_and_buy_and_hold_on_a_known_run():
    bars = [{"time": 1_700_000_000_000 + i * 86_400_000, "close": 100.0 + i, "high": 100.0 + i, "low": 100.0 + i,
             "equity": 10000.0 + 10 * i, "position_size": 1.0 if i % 2 else 0.0} for i in range(366)]
    out = S.lens_stats({"initial_capital": 10000.0, "pointvalue": 1.0, "bars": bars, "trades": [], "settings": {}})
    assert out["cagr"] == pytest.approx((13650 / 10000) ** (1 / (365 / 365.25)) - 1, abs=1e-12)
    assert out["exposure"] == pytest.approx(183 / 366, abs=1e-12)
    assert out["bh_dd_pct"] == 0.0 and out["commission_zero"] is True


def test_at_1b_83_must_fail_a_lens_that_drops_the_basis_or_prints_a_verdict():
    assert "the Sharpe basis is not stated" in fix6_errors(TEMPLATE.replace("ours: bar returns, risk-free 0", "ours"))
    assert "verdict word good" in fix6_errors(TEMPLATE.replace('"too few trades to tell"', '"good"', 1))


@pytest.mark.skip(reason="waits D9")
def test_at_1b_83_pine_and_python_agree_to_1e_9_on_30_sim_fixtures():
    raise AssertionError("needs PineTS")
