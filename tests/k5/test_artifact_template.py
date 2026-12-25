# SPDX-License-Identifier: MIT
import json
import re
import shutil

import pytest

from helpers_k5 import ROOT, TEMPLATE, card_fixture, mutated, render

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node needed to run the template script")


def test_renders_every_slot_from_the_card_with_no_network(tmp_path):
    card = card_fixture()
    r = render(card, tmp_path)
    s = r["slots"]
    assert s["metrics.sharpe"] == "0.83"
    assert s["metrics.max_dd"] == "-8.7%"
    assert s["metrics.trades"] == "142"
    assert s["metrics.exposure"] == "62%"
    assert s["metrics.buy_hold_return"] == "10.1%"
    assert s["title"] == card["title"]
    drawn = {c["id"] for c in r["out"]["charts"] if c["drawn"]}
    assert len(drawn) == 14  # equity, drawdown, 10 decision charts (no control chart, no e-value path), 2 regime charts
    for cid in drawn:
        svg = r["charts"][cid]
        assert svg.startswith("<svg") and 'role="img"' in svg and "aria-label" in svg


def test_template_has_no_network_and_no_typed_figure():
    html = TEMPLATE.read_text()
    assert not re.search(r"https?://|<script[^>]+src=|@import|<link[^>]+href", html)
    body = re.sub(r"<(style|script)[\s\S]*?</\1>|<!--[\s\S]*?-->", "", html)
    text = re.sub(r"<[^>]+>", " ", body)
    assert not re.search(r"\d", text.replace("One-page view", "")), "a digit sits in static template text"


def test_slots_equal_the_card_not_typed_text(tmp_path):
    card = mutated(card_fixture(), lambda c: c["metrics"].update(sharpe=1.234))
    assert render(card, tmp_path)["slots"]["metrics.sharpe"] == "1.23"


def test_mode1_is_refused_and_draws_nothing(tmp_path):
    card = mutated(card_fixture(), lambda c: c.update(mode=1))
    r = render(card, tmp_path)
    assert r["out"]["refused"] == "mode 1" and not any(r["charts"].values())
    assert "on hold" in r["notice"]


def test_tradingview_export_dataset_is_mode1(tmp_path):
    card = mutated(card_fixture(), lambda c: c.update(mode=3, dataset_from_tradingview_export=True))
    assert render(card, tmp_path)["out"]["refused"] == "mode 1"


def test_mode2_is_text_only(tmp_path):
    r = render(mutated(card_fixture(), lambda c: c.update(mode=2)), tmp_path)
    assert not any(r["charts"].values()) and r["slots"]["metrics.sharpe"] == "0.83"


def test_chart_without_units_is_not_drawn(tmp_path):
    card = mutated(card_fixture(), lambda c: c["series"]["equity"].pop("y_unit"))
    r = render(card, tmp_path)
    assert r["charts"]["equity"].startswith("<figcaption>Not drawn")


def test_full_sample_tercile_is_refused(tmp_path):
    card = mutated(card_fixture(), lambda c: c["series"]["regime_vol"].update(window="full-sample"))
    assert "Not drawn" in render(card, tmp_path)["charts"]["regime_vol"]


def test_not_logged_tries_show_no_dsr_or_pbo(tmp_path):
    card = mutated(card_fixture(), lambda c: c["tries"].update(label="not logged"))
    r = render(card, tmp_path)
    assert r["slots"]["metrics.dsr"].startswith("not shown")
    assert r["slots"]["metrics.pbo"].startswith("not shown")
    assert "Not drawn" in r["charts"]["dsr_vs_n"]


def test_local_card_has_no_record_link(tmp_path):
    card = mutated(card_fixture(), lambda c: c.update(record_url="https://example.invalid/r/1"))
    assert "no record link" in render(card, tmp_path)["slots"]["record_url"]


def test_shakeup_needs_five_tries(tmp_path):
    card = mutated(card_fixture(), lambda c: c["series"]["shakeup"].update(items=c["series"]["shakeup"]["items"][:3]))
    assert "not enough tries" in render(card, tmp_path)["charts"]["shakeup"]


def test_sim_output_has_no_dollar_sign(tmp_path):
    r = render(card_fixture(), tmp_path)
    assert "$" not in json.dumps(r["charts"]) and "$" not in json.dumps(r["slots"])


def test_long_equity_uses_log_axis(tmp_path):
    def long(c):
        n = 800
        c["series"]["equity"].update(t=[str(i) for i in range(n)], v=[100 + i * 0.01 for i in range(n)])
    assert "log scale" in render(mutated(card_fixture(), long), tmp_path)["charts"]["equity"]


def test_the_monte_carlo_band_stays_inside_its_axes(tmp_path):
    band = {"x_unit": "Trade number", "y_unit": "Equity (% of account)", "x": [0, 1, 2], "p5": [0, -4.5, 3], "p50": [0, 6, 15], "p95": [0, 19.5, 18]}
    drawn = render(mutated(card_fixture(), lambda c: c["series"].update(mc_band=band)), tmp_path)["charts"]["mc_band"]
    ys = [float(p.split(",")[1]) for p in re.search(r'class="bandfill" points="([^"]*)"', drawn)[1].split()]
    top, bottom = map(float, re.search(r'class="ax" d="M[\d.]+ ([\d.]+)V([\d.]+)H', drawn).groups())
    assert (min(ys), max(ys)) == pytest.approx((top, bottom)) and ">-4.50<" in drawn and ">19.5<" in drawn


def test_must_fail_the_old_control_chart_and_e_value_path_are_not_drawn(tmp_path):
    """in-sample 3-sigma limits drawn as a control chart read as a test, and the sign-test e-value path was
    not the court's method. A card that still carries either series draws neither."""
    card = card_fixture()
    card["series"]["spc"] = {"x_unit": "Week", "y_unit": "Return per week (% of account)", "values": [0.1, -0.2, 0.3],
                             "center": 0.1, "ucl": 1.0, "lcl": -0.8}
    card["series"]["evalue_path"] = {"x_unit": "Trade number", "y_unit": "E-value", "t": [1, 2, 3], "e": [1, 1.2, 0.9]}
    r = render(card, tmp_path)
    assert not {"spc", "evalue_path"} & {c["id"] for c in r["out"]["charts"] if c["drawn"]}
