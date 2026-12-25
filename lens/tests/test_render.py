"""The reference assembly on our own fixture strategies."""
import hashlib
import json
import re
from pathlib import Path

import pytest

from lens_ref import render as R
import build_expected

LENS = Path(__file__).resolve().parents[1]
INDEX = json.loads((LENS / "fixtures/expected/index.json").read_text(encoding="utf-8"))
OK = [c for c in INDEX["cases"] if c["status"] == "ok"]
BANNED_BLOCK = ["QuantWright", "http://", "https://", "www.", "score", "Honesty", "alert(", "alertcondition(", "webhook",
                "connect to your broker"]
VERDICT = ["pass", "fail", "robust", "edge found", "good", "bad"]


def _pasted(case):
    p = LENS / case["input"]
    return p.read_bytes().decode("utf-8")


def test_twenty_ok_fixtures():
    assert len(OK) == 20


def test_expected_outputs_are_current():
    """The committed expected files equal a fresh render byte for byte (template drift is caught here)."""
    files = build_expected.build()
    for name, data in files.items():
        assert (LENS / "fixtures/expected" / name).read_bytes() == data, name


@pytest.mark.parametrize("case", OK, ids=lambda c: c["name"])
def test_ok_output_contract(case):
    out = (LENS / case["output"]).read_bytes().decode("utf-8")
    pasted = _pasted(case) if not case["input"].startswith("fixtures/expected") else None
    if pasted is not None:
        assert out.startswith(pasted), "the user's text must be a byte-for-byte prefix"
        assert case["code_hash"] == hashlib.sha256(pasted.replace("\r\n", "\n").encode()).hexdigest()
        assert case["code_hash"] != hashlib.sha256(out.encode()).hexdigest()
        block = out[len(pasted):]
    assert "// SPDX-License-Identifier: MIT" in block
    assert "seal_date = input.time(" in block
    assert "tries_declared = input.int(" in block
    opts = case["options"]
    assert ("unverified on TradingView" in block) == (not opts.get("lens_verified"))
    for word in BANNED_BLOCK:
        assert word.lower() not in block.lower(), word
    assert "Bar Magnifier" not in block
    # The pinning call with every argument, and the contract read
    assert re.search(r"ticker\.modify\(syminfo\.tickerid, session = session\.(regular|extended), adjustment = "
                     r"adjustment\.\w+, backadjustment = backadjustment\.(on|off), settlement_as_close = "
                     r"settlement_as_close\.(on|off)\)", block)
    assert "syminfo.current_contract" in block
    assert "data: back-adjusted " in block
    if opts.get("preset") and opts["preset"]["checked_on"] >= "2026-10-26":
        assert "checked_on " + opts["preset"]["checked_on"] in block
        assert "rules as of " + opts["preset"]["checked_on"] + "; verify with your firm" in block


_INPUT_CALL = re.compile(r"\binput\.(time|int|float|bool|string)\(")
_LITERAL = re.compile(r'-?\d+(\.\d+)?|true|false|"[^"]*"')


@pytest.mark.parametrize("case", OK, ids=lambda c: c["name"])
def test_input_defvals_are_literals(case):
    """TradingView wants a const defval: no rendered input.*() in the Lens block starts with a function call."""
    out = (LENS / case["output"]).read_bytes().decode("utf-8")
    block = out[len(_pasted(case)):]
    calls = list(_INPUT_CALL.finditer(block))
    assert calls
    for m in calls:
        args = R._call_args(block, m.end() - 1)
        defval = re.match(r'\s*("[^"]*"|[^,]*)', args).group(1).strip()
        assert _LITERAL.fullmatch(defval), (m.group(0), defval)


def test_table_also_drawn_while_the_market_is_open():
    """A strategy doesn't run on the unfinished bar, so the last finished one draws the table too; long texts are wrapped."""
    text = R.template_text()
    assert "\nif barstate.islast or barstate.islastconfirmedhistory\n" in text
    assert "table.cell(lens_t, 1, row, lens_wrap(b)," in text


def test_a_chart_that_starts_after_the_seal_says_so():
    block = R.block_for("//@version=6\nstrategy(\"x\")\ngoLong = close > open\nif goLong\n    strategy.entry(\"L\", strategy.long)\n",
                        {"today": "2026-12-03"})
    assert "    if lens_nbars == 0\n        row := lens_cell(row, \"no bars\"," in block
    fired = [ln for ln in block.split("\n") if ln.startswith("    if ") and "lens_fire_" in ln]
    assert fired and all("lens_nbars > 0 and " in ln for ln in fired)  # no bars is not "never true"


def test_no_loop_reads_a_trimmed_trade():
    """TradingView answers na for a trade before first_index, so every loop over closed trades starts there."""
    loops = [ln.strip() for ln in R.template_text().split("\n") if ln.strip().startswith("for ") and "closed" in ln]
    assert len(loops) == 3 and all(" = strategy.closedtrades.first_index to " in ln or " = kept_from to " in ln for ln in loops)


def test_table_has_no_verdict_words():
    text = R.template_text()
    cells = re.findall(r'lens_cell\(row, ("[^"]*")', text) + re.findall(r'"([^"]*)"', text)
    joined = " ".join(cells).lower()
    for w in VERDICT:
        assert not re.search(r"\b" + w, joined), w


@pytest.mark.parametrize("name,msg", [
    ("r01_indicator", R.MSG_NOT_STRATEGY), ("r02_v4", R.MSG_NO_VERSION), ("r03_no_version", R.MSG_NO_VERSION),
    ("r04_wrapped", R.MSG_WRAPPED.format(v="1")), ("r05_empty", R.MSG_NO_VERSION)])
def test_refusals_leave_script_unchanged(name, msg):
    case = next(c for c in INDEX["cases"] if c["name"] == name)
    assert case["status"] == "refused" and case["message"] == msg
    src = (LENS / case["input"]).read_bytes() if not case["input"].startswith("fixtures/expected") else \
        (LENS / case["input"].replace("r04_wrapped", "s01_sma_cross")).read_bytes()
    assert (LENS / case["output"]).read_bytes() == src


def test_s01_sizes_below_full_equity():
    """At 100% of equity, filled at the next open with commission, TradingView's v6 default
    margin_long = 100 showed "Margin calls 7" on SP:SPX 1D. So the size is 95%; margin_long = 0 is rejected."""
    src = (LENS / "fixtures/strategies/s01_sma_cross.pine").read_text(encoding="utf-8")
    assert "default_qty_type = strategy.percent_of_equity" in src
    qty = float(re.search(r"default_qty_value = ([\d.]+)", src)[1])
    assert qty < 100
    assert "margin_long" not in src and "margin_short" not in src


def test_other_author_notice_only_where_named():
    for c in OK:
        named = c["name"] == "s12_tv_header"
        assert (c["notice"] == R.MSG_OTHER_AUTHOR) == named, c["name"]


def test_preset_ages():
    p = {"firm": "Sim Firm A", "account": "50K", "rule_version": "3", "trailing": "eod", "drawdown": 2000.0}
    src = (LENS / "fixtures/strategies/s01_sma_cross.pine").read_text()
    def block(days_old):
        import datetime as dt
        checked = (dt.date(2026, 11, 25) - dt.timedelta(days=days_old)).isoformat()
        return R.block_for(src, {"today": "2026-11-25", "preset": dict(p, checked_on=checked)})
    assert "lens_pre_amber = false" in block(14)
    assert "lens_pre_amber = true" in block(15)
    assert "lens_pre_amber = true" in block(30)
    b31 = block(31)
    assert R.MSG_PRESET_OLD in b31 and "prop_use_preset = input.bool(false" in b31
    nb = R.block_for(src, {"today": "2026-11-25", "prop_firm": "Sim Firm Z"})
    assert R.MSG_PRESET_MISSING.format(firm="Sim Firm Z") in nb


def test_scan_ignores_comments_and_strings():
    f = R.scan((LENS / "fixtures/strategies/s16_strings.pine").read_text())
    assert f["conditions"] == [{"name": "goLong", "kind": "entry"}]


def test_planted_template_drift_fails(tmp_path, monkeypatch):
    """Must-fail: one changed Lens line makes the fresh render differ from the expected files."""
    drifted = R.template_text().replace("lens_bar = 0.8", "lens_bar = 0.7", 1)
    t = tmp_path / "lens-block.pine"
    t.write_text(drifted, encoding="utf-8")
    monkeypatch.setattr(R, "TEMPLATE_PATH", t)
    files = build_expected.build()
    differing = [n for n, d in files.items() if (LENS / "fixtures/expected" / n).read_bytes() != d]
    assert "s01_sma_cross.out.pine" in differing
