# SPDX-License-Identifier: MIT
"""The freeze-stamped export and `qwk verify-export`. Local only."""
from __future__ import annotations

import io
import re

import pytest

from quantwright import cli, freeze

FORMATS = freeze.FORMATS
BRANDS = ("quantwright", "http", "www.", ".com", "score")
# one default (fast = 10) as each format writes it, and its edited form
FAST = {"pine": ('input.int(10, "fast")', 'input.int(11, "fast")'), "ninjascript": ("Fast = 10;", "Fast = 11;"),
        "mql5": ("input int Fast = 10;", "input int Fast = 11;"), "lean": ("FAST = 10", "FAST = 11")}
LONG = {"pine": "ta.sma(close, fast) > ta.sma(close, slow)", "ninjascript": "fastMa[0] > slowMa[0]",
        "mql5": "f[0] > s[0]", "lean": "self.fast_ma.current.value > self.slow_ma.current.value"}
SHORT = {"pine": "ta.sma(close, fast) < ta.sma(close, slow)", "ninjascript": "fastMa[0] < slowMa[0]",
         "mql5": "f[0] < s[0]", "lean": "self.fast_ma.current.value < self.slow_ma.current.value"}


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


@pytest.fixture
def lab(tmp_path):
    (tmp_path / ".quant").mkdir()
    return tmp_path


def frozen(lab, **params):
    return freeze.freeze_rule("ma_cross", params, 3, lab)


def export(lab, rec, fmt, name=None):
    p = lab / (name or f"rule{freeze.EXT[fmt]}")
    code, _, _ = run(["pine", "render", "--frozen", rec["freeze_id"], "--to", fmt, "--out", str(p), "--lab", str(lab)])
    assert code == 0
    return p


def header(text: str) -> str:
    return text.partition("\n\n")[0]


def test_pine_export_carries_the_stamp_and_verifies_and_names_the_parameter_hash(lab):
    rec = frozen(lab)
    p = export(lab, rec, "pine")
    text = p.read_text()
    h = header(text)
    assert rec["freeze_id"] in h and rec["structure_hash"] in h and rec["parameter_hash"] in h and rec["frozen_at"] in h
    assert not any(b in h.lower() for b in BRANDS)  # no brand, URL or score in the header
    assert freeze.PROP_LINE in text
    assert run(["verify-export", str(p), "--lab", str(lab)]) == (0, f"matches freeze {rec['freeze_id']}\n", "")
    p.write_text(text.replace(*FAST["pine"]))
    code, out, _ = run(["verify-export", str(p), "--lab", str(lab)])
    assert (code, out) == (1, f"This file differs from freeze {rec['freeze_id']} (parameter hash).\n")


@pytest.mark.parametrize("fmt", FORMATS)
def test_each_format_carries_the_stamp_and_verifies_and_one_edit_is_named(lab, fmt):
    rec = frozen(lab, fast=5, slow=20)
    p = export(lab, rec, fmt)
    text = p.read_text()
    h = header(text)
    assert all(x in h for x in (rec["freeze_id"], rec["structure_hash"], rec["parameter_hash"], rec["frozen_at"]))
    assert not any(b in h.lower() for b in BRANDS)
    assert freeze.PROP_LINE in text
    assert (freeze.ORDERS_LINE in text) == (fmt in freeze.EA_FORMATS)  # the EA header line, where orders are placed
    code, out, _ = run(["verify-export", str(p), "--lab", str(lab)])
    assert (code, out) == (0, f"matches freeze {rec['freeze_id']}\n")
    old, new = FAST[fmt][0].replace("10", "5"), FAST[fmt][1].replace("11", "6")
    assert old in text
    p.write_text(text.replace(old, new))
    code, out, _ = run(["verify-export", str(p), "--lab", str(lab)])
    assert (code, out) == (1, f"This file differs from freeze {rec['freeze_id']} (parameter hash).\n")


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_changed_rule_body_is_named_as_the_structure_hash(lab, fmt):
    rec = frozen(lab)
    p = export(lab, rec, fmt)
    p.write_text(p.read_text().replace(LONG[fmt], SHORT[fmt]))
    code, out, _ = run(["verify-export", str(p), "--lab", str(lab)])
    assert (code, out) == (1, f"This file differs from freeze {rec['freeze_id']} (structure hash).\n")


def test_an_edited_stamp_is_named_against_the_labs_record(lab):
    rec = frozen(lab)
    p = export(lab, rec, "pine")
    other = frozen(lab, fast=3, slow=9)
    # the file of the first freeze with the second freeze's parameter stamp and defaults: it matches the second only
    q = lab / "swapped.pine"
    q.write_text(p.read_text().replace(rec["parameter_hash"], other["parameter_hash"]))
    code, out, _ = run(["verify-export", str(q), "--lab", str(lab)])
    assert code == 1 and "(parameter hash)" in out
    s = lab / "struct.pine"
    s.write_text(p.read_text().replace(rec["structure_hash"], "0" * 64))
    assert run(["verify-export", str(s), "--lab", str(lab)])[1].endswith("(structure hash).\n")


def test_a_file_with_no_stamp_is_not_compared(lab):
    p = lab / "plain.pine"
    p.write_text("//@version=6\nstrategy('x')\n")
    code, out, err = run(["verify-export", str(p), "--lab", str(lab)])
    assert (code, out) == (2, "") and "Nothing was compared." in err


def test_a_stamp_the_lab_has_no_record_of_still_checks_against_its_own_code(lab, tmp_path_factory):
    rec = frozen(lab)
    p = export(lab, rec, "pine")
    elsewhere = tmp_path_factory.mktemp("other")
    (elsewhere / ".quant").mkdir()
    code, out, _ = run(["verify-export", str(p), "--lab", str(elsewhere)])
    assert code == 0 and out.startswith(f"matches freeze {rec['freeze_id']} (") and "no record" in out
    p.write_text(p.read_text().replace(*FAST["pine"]))
    assert run(["verify-export", str(p), "--lab", str(elsewhere)])[1].endswith("(parameter hash).\n")


def test_render_prints_the_prop_line_with_the_code_it_writes_to_the_screen(lab):
    rec = frozen(lab)
    code, out, _ = run(["pine", "render", "--frozen", rec["freeze_id"], "--lab", str(lab)])
    assert code == 0 and out.count(freeze.PROP_LINE) == 2  # in the code's header and under it
    assert re.search(r"^// freeze fz-[0-9a-f]{12}$", out, re.M)


def test_no_frozen_rule_says_so(lab):
    code, out, err = run(["pine", "render", "--frozen", "fz-000000000000", "--lab", str(lab)])
    assert (code, out, err) == (2, "", freeze.NO_FREEZE + "\n")


@pytest.mark.parametrize("bad", [{"fast": 30, "slow": 10}, {"fast": 2.5}, {"nope": 1}, {"qty": 0}, {"r_pct": 0}])
def test_a_rule_that_cannot_be_frozen_is_refused_and_nothing_is_logged(lab, bad):
    with pytest.raises(freeze.Refused):
        freeze.freeze_rule("ma_cross", bad, 3, lab)
    assert freeze.records(lab) == []


def test_exports_hold_no_webhook_or_broker_connection(lab):
    rec = frozen(lab)
    for fmt in FORMATS:
        low = export(lab, rec, fmt).read_text().lower()
        assert not any(w in low for w in ("webhook", "alert(", "alertcondition", "http", "api_key", "apikey"))


def test_the_ninjatrader_file_names_what_it_uses_and_holds_past_the_session(lab):
    """MarketPosition lives in NinjaTrader.Cbi, and NinjaTrader closes every trade at the session's end unless told not to."""
    text = export(lab, frozen(lab), "ninjascript").read_text()
    assert "MarketPosition." in text and "using NinjaTrader.Cbi;" in text.partition("namespace")[0]
    assert "IsExitOnSessionCloseStrategy = false;" in text
