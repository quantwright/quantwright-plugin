# SPDX-License-Identifier: MIT
"""The `qwk keep` fallback and the secrets helper."""
from __future__ import annotations

import io
import json

import pytest

import k4_fixtures as fx
from quantwright import cli, keep, secrets_helper
from quantwright.util import Refused


def test_a_typed_note_is_kept(tmp_path):
    out = keep.keep({"note": "Try the rule on 2019 only next week.", "tags": ["idea"]}, tmp_path)
    assert "Kept your note" in out
    row = json.loads((tmp_path / ".quant" / "notes.jsonl").read_text())
    assert row["source"] == "your note" and row["note"].startswith("Try the rule")


@pytest.mark.parametrize("fields,word", [
    ({"note": "x", "rows": [1, 2]}, "isn't a field"),
    ({"note": "Net Profit 1234.5 USD, Profit Factor 1.8"}, "TradingView"),
    ({"note": "Trade # 1 Entry Long 4500.25"}, "TradingView"),
    ({"note": "2024-01-02 4500 4510 4490 4505\n2024-01-03 4505 4520 4500 4515\n2024-01-04 4515 4530 4510 4525"}, "pasted table"),
    ({"note": ""}, "type the note"),
    ({"note": "ok", "tags": ["a b c"]}, "tags"),
])
def test_at_1b_172_keep_refuses_outside_the_schema_and_tradingview_rows(tmp_path, fields, word):
    with pytest.raises(Refused, match=word):
        keep.keep(fields, tmp_path)
    assert not (tmp_path / ".quant" / "notes.jsonl").exists()


def test_keep_cli(tmp_path):
    out = io.StringIO()
    code = cli.main(["keep", "--json", json.dumps({"note": "hi", "source": "tradingview"}), "--lab", str(tmp_path)],
                    cli.Deps(out=out, err=out))
    assert code == 2 and "isn't a field" in out.getvalue()


def test_secrets_env_then_keychain_and_never_shown():
    kr = fx.FakeKeyring()
    assert secrets_helper.get_key("databento", env={}, kr=kr) is None
    kr.set_password("quantwright", "databento", "db-from-keychain-0000000000")
    k = secrets_helper.get_key("databento", env={}, kr=kr)
    assert k.reveal() == "db-from-keychain-0000000000"
    assert "db-from" not in repr(k) and "db-from" not in str(k) and "db-from" not in f"{k}"
    k2 = secrets_helper.get_key("databento", env={"DATABENTO_API_KEY": "db-env-1111111111111111"}, kr=kr)
    assert k2.reveal() == "db-env-1111111111111111"
    assert secrets_helper.redact("err db-env-1111111111111111 x", k2) == "err *** x"


@pytest.mark.parametrize("src,hit", [
    ('API_KEY = "abcd1234efgh5678ijkl"', True),
    ('key = "db-ABCDEFGHIJKLMNOPQRSTUV"', True),
    ('url = "https://x.example/v1?apikey=ABCDEFGHIJKLMNOPQRST"', True),
    ('headers = {"Authorization": "Bearer abcdefghijklmnopqrstu"}', True),
    ('key = os.environ["QWK_KEY_KIBOT"]', False),
    ('symbol = "ES"', False),
])
def test_literal_key_detection(src, hit):
    assert bool(secrets_helper.literal_key_hits(src)) is hit


# A pass/fail rule in the user's own words is always kept. The refusal is for
# TradingView output (a metric with its value, trade rows) and pasted tables, not for a metric's name in a rule.
@pytest.mark.parametrize("note", [
    "pass if it makes money after costs over the hidden years and its worst drawdown stays under 25%; otherwise it fails",
    "pass if the maximum drawdown stays under 25% and the profit factor is above 1.5; otherwise it fails",
    "Pass if net profit after costs is positive, profit factor > 1.3 and max drawdown below 20%.",
])
def test_a_users_own_pass_fail_rule_is_kept(tmp_path, note):
    assert "Kept your note" in keep.keep({"note": note, "study": "spy-sma50-long", "tags": ["pass-fail"]}, tmp_path)
    assert json.loads((tmp_path / ".quant" / "notes.jsonl").read_text())["note"] == note


@pytest.mark.parametrize("note", ["Profit Factor: 1.8", "Max Drawdown 12.5%", "Net Profit 1234.5 USD"])
def test_a_metric_with_its_value_is_still_refused(tmp_path, note):
    with pytest.raises(Refused, match="TradingView"):
        keep.keep({"note": note}, tmp_path)
