# SPDX-License-Identifier: MIT
"""`qwk tries-declared` logs the tries the user made anywhere as a
`tries_declared` field on a `register` event, tier typed. Append-only; the number used only ever goes up; a typed
number below the logged count is shown, not used; nothing is sent anywhere. Synthetic trades only."""
from __future__ import annotations

import io
import urllib.request
from pathlib import Path

import pytest

from quantwright import card, cli, records
from quantwright.lab import graph

INVALID = "tries_declared must be a whole number from 1 to 1,000,000. Nothing was changed."


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a request was made")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def _trades(tmp: Path) -> Path:
    t = tmp / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 25)))
    return t


def _log(tmp: Path) -> Path:
    return tmp / "research" / "graph" / "events.jsonl"


def test_a_declaration_is_a_typed_register_event_on_the_chain(tmp_path):
    code, out, _ = run(["tries-declared", "12", "--study", "orb", "--lab", str(tmp_path)])
    assert code == 0 and "you typed 12 tries for study orb" in out and "N used: 12" in out
    ev = graph.read(tmp_path)[-1]
    assert ev["type"] == "register" and ev["tries_declared"] == 12 and ev["tier"] == "typed" and ev["study"] == "orb"
    assert graph.verify(tmp_path)[0] == 0
    assert records.logged_tries("orb", tmp_path) == 0  # a declaration is not a logged version
    assert graph.version_keys(tmp_path) == set()


def test_a_lower_declaration_never_lowers_n_and_is_appended(tmp_path):
    # must-fail: a build that lets a lower declaration lower N
    run(["tries-declared", "10", "--study", "orb", "--lab", str(tmp_path)])
    before = _log(tmp_path).read_bytes()
    code, out, _ = run(["tries-declared", "4", "--study", "orb", "--lab", str(tmp_path)])
    assert code == 0
    assert "You typed 10 before, so 10 stays: a lower number never lowers your tries." in out
    assert "N used: 10" in out
    assert records.declared_tries("orb", tmp_path) == 10
    assert _log(tmp_path).read_bytes().startswith(before)  # append-only: the earlier line is unchanged
    assert len(graph.read(tmp_path)) == 2 and graph.verify(tmp_path)[0] == 0
    run(["tries-declared", "15", "--study", "orb", "--lab", str(tmp_path)])
    assert records.declared_tries("orb", tmp_path) == 15


@pytest.mark.parametrize("n", ["0", "-3", "2.5", "x"])
def test_an_invalid_number_changes_nothing(tmp_path, n):
    code, out, err = run(["tries-declared", n, "--lab", str(tmp_path)])
    assert code == 2 and err.strip() == INVALID and out == ""
    assert not _log(tmp_path).exists()


def test_the_card_uses_the_larger_of_typed_and_logged(tmp_path):
    # must-fail: a build using min(typed, counted)
    t = _trades(tmp_path)
    for i in range(3):
        records.record(f"v{i}", "orb", lab=tmp_path)
    records.declare_tries(20, "orb", tmp_path)
    c = card.build(t, capital=1e4, study="orb", lab=tmp_path)
    assert c["tries"]["n"] == 20 and c["tries"]["label"] == "typed" and c["tries"]["logged"] == 3
    assert c["tries"]["text"] == "20 typed by you (3 logged in this study on your machine)"
    dsr20 = c["metrics"]["dsr"]
    assert dsr20 is not None
    assert card.build(t, capital=1e4, study="orb", lab=tmp_path, tries_declared=20)["metrics"]["dsr"] == dsr20


def test_a_typed_number_below_the_logged_count_is_shown_not_used(tmp_path):
    t = _trades(tmp_path)
    for i in range(12):
        records.record(f"v{i}", "orb", lab=tmp_path)
    records.declare_tries(5, "orb", tmp_path)
    c = card.build(t, capital=1e4, study="orb", lab=tmp_path)
    assert c["tries"]["n"] == 12 and c["tries"]["typed"] == 5 and c["tries"]["label"] == "logged"
    assert c["tries"]["text"] == "You typed 5; 12 logged in this study on your machine; 12 used."
    assert records.logged_tries("orb", tmp_path) == 12  # never lowers the log's count


def test_the_card_flag_and_the_log_combine_upward_only(tmp_path):
    t = _trades(tmp_path)
    records.declare_tries(30, "orb", tmp_path)
    assert card.build(t, capital=1e4, study="orb", lab=tmp_path, tries_declared=8)["tries"]["n"] == 30
    assert card.build(t, capital=1e4, study="other", lab=tmp_path)["tries"]["n"] is None  # per study


def test_the_typed_number_stays_out_of_the_count_line(tmp_path):
    records.record("v1", "orb", lab=tmp_path)
    records.declare_tries(40, "orb", tmp_path)
    assert graph.count_line(tmp_path).endswith("1 logged on your machine")
