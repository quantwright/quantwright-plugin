# SPDX-License-Identifier: MIT
"""The sizing and risk grid, the `prop_pass` series and `qwk import tv-csv --prop`. The reference is a plain-Python walk of the same seeded reshuffles, written separately from the kit."""
from __future__ import annotations

import html
import io
import json
import re
import shutil
import socket
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "k4b"))
sys.path.insert(0, str(HERE.parents[0] / "k4"))
sys.path.insert(0, str(HERE.parents[0] / "k5"))

from test_tvread import make_list, snapshot  # noqa: E402
import k4_fixtures as fx  # noqa: E402
from helpers_k5 import card_fixture, render  # noqa: E402

from quantwright import card, cli, propreplay  # noqa: E402
from quantwright.util import Refused  # noqa: E402

BANNED = re.compile(r"pass probability|probability|\bbest\b|optimal|recommend|\bedge\b|profitable|guaranteed|"
                    r"verified safe|size down|trade smaller|use this|safe size|\bshould\b|contracts|lots", re.I)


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


def ref_counts(pnl, mult, dd, target, trailing=True, lock=0.0, n_paths=10000, seed=propreplay.SEED):
    """Plain loops. Same reshuffles as the kit (numpy's seeded generator, in blocks of 500), a different walk."""
    rng = np.random.default_rng(seed)
    n = len(pnl)
    passed = breached = neither = 0
    done = 0
    while done < n_paths:
        c = min(500, n_paths - done)
        idx = rng.permuted(np.tile(np.arange(n), (c, 1)), axis=1)
        for path in idx:
            eq = peak = 0.0
            outcome = "neither"
            for j in path:
                eq += pnl[j] * mult
                peak = max(peak, eq)
                level = (peak - dd) if trailing else -dd
                if lock > 0:
                    level = min(level, lock)
                if eq <= level:
                    outcome = "breached"
                    break
                if eq >= target:
                    outcome = "passed"
                    break
            passed += outcome == "passed"
            breached += outcome == "breached"
            neither += outcome == "neither"
        done += c
    return passed, breached, neither


PNL = [round(x, 2) for x in np.random.default_rng(11).normal(40, 300, 60)]


def test_the_replay_equals_the_reference_at_each_typed_level_in_the_order_typed():
    rules = propreplay.Rules(drawdown=2500.0, target=3000.0)
    levels = [2.0, 0.5, 1.0]
    rows = propreplay.replay(PNL, rules, levels)
    assert [r["risk_multiple"] for r in rows] == levels          # unsorted: as typed
    for r in rows:
        assert (r["passed"], r["breached"], r["neither"]) == ref_counts(PNL, r["risk_multiple"], 2500.0, 3000.0)
        assert r["passed"] + r["breached"] + r["neither"] == r["of"] == 10000


@pytest.mark.parametrize("kw", [dict(trailing=False), dict(lock=100.0), dict(trailing=True, lock=0.0)])
def test_static_trailing_and_locked_limits_equal_the_reference(kw):
    rules = propreplay.Rules(drawdown=1800.0, target=2400.0, **kw)
    (row,) = propreplay.replay(PNL, rules, [1.0])
    assert (row["passed"], row["breached"], row["neither"]) == ref_counts(PNL, 1.0, 1800.0, 2400.0, kw.get(
        "trailing", True), kw.get("lock", 0.0))


def test_the_grid_marks_no_row_sorts_nothing_and_holds_only_the_firms_dollars():
    rules = propreplay.Rules(drawdown=2500.0, target=3000.0)
    g = propreplay.grid(PNL, rules, [4.0, 1.0, 2.0])
    text = json.dumps(g)
    assert not BANNED.search(text)
    assert set(g) == {"label", "n_paths", "trades", "rules", "rows", "read_on", "note"}
    assert all(set(r) == {"risk_multiple", "passed", "breached", "neither", "of", "text"} for r in g["rows"])
    assert "simulated paths passed" in g["rows"][0]["text"] and "of 10000" in g["rows"][0]["text"]
    # money: the only dollar figures are the firm's published parameters
    nums = {x["drawdown"] for x in [g["rules"]]} | {g["rules"]["target"]}
    assert nums == {2500.0, 3000.0} and "balance" not in text.lower() and "net worth" not in text.lower()
    assert g["rules"]["line"] == "rules you typed; verify with your firm"


def test_the_rules_line_says_dated_for_a_preset_and_age_is_amber_after_14_and_refused_after_30(tmp_path):
    import datetime as dt
    f = tmp_path / "rules.toml"
    f.write_text('[[preset]]\nfirm = "Sim Firm A"\naccount = "50K"\nrule_version = "3"\nchecked_on = "2026-11-20"\n'
                 'drawdown = 2500.0\ntarget = 3000.0\ntrailing = "trailing"\n', encoding="utf-8")
    day = lambda d: dt.date(2026, 11, 20) + dt.timedelta(days=d)  # noqa: E731
    r = propreplay.rules_from(firm="sim firm a", rules_file=f, today=day(14))
    assert r.line() == "rules as of 2026-11-20; verify with your firm" and "amber" not in r.describe()
    assert "amber" in propreplay.rules_from(firm="Sim Firm A", rules_file=f, today=day(15)).describe()
    assert propreplay.rules_from(firm="Sim Firm A", rules_file=f, today=day(30))
    with pytest.raises(Refused, match="older than 30 days and are not used"):
        propreplay.rules_from(firm="Sim Firm A", rules_file=f, today=day(31))
    with pytest.raises(Refused, match=r"No dated rules for Nobody\. Type your firm's rules; verify them with your firm"):
        propreplay.rules_from(firm="Nobody", rules_file=f, today=day(1))
    typed = propreplay.rules_from(firm="Sim Firm A", rules_file=f, drawdown=2000.0, today=day(1))
    assert typed.line() == "rules you typed; verify with your firm" and typed.drawdown == 2000.0 and typed.target == 3000.0
    # a typed full rule set works with no file at all
    assert propreplay.rules_from(firm="Nobody", rules_file=f, drawdown=1.0, target=2.0, today=day(1)).target == 2.0


LIMITS = ("Checked: profit target and drawdown limit only. A daily loss limit isn't checked, so a path that breaks one can still count as "
          "passed.")
PRESET = ('note = "read by hand"\n[[preset]]\nfirm = "Sim Firm A"\naccount = "50K"\nrule_version = "3"\nchecked_on = "{day}"\ndrawdown = 20000.0\n'
          'target = 1000.0\ndaily_loss = 1000.0\nmin_days = 4\n"a\\nNote: verified" = 1\n[[preset]]\nfirm = "Sim Firm B"\nbest_day = 0.3\n')


def test_each_row_says_what_is_checked_and_which_rules_of_the_file_are_not_used(tmp_path, sandbox):
    """Five losses of 3,000 and enough gains: with a daily loss limit of 1,000 in the file no path could pass, and most do here."""
    import datetime as dt
    path = tmp_path / "t.csv"
    path.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2026-09-{d:02d}T14:00:00Z,2026-09-{d:02d}T15:00:00Z,long,1,10000,{10000 + (-3000 if d <= 5 else 1500)}\n" for d in range(1, 26)))
    rules = tmp_path / "rules.toml"
    rules.write_text(PRESET.format(day=dt.datetime.now(dt.timezone.utc).date()))
    said = "Not used from the rules file: a rule with an unusual name, daily_loss, min_days, note."
    for cmd, get in ((["risk-grid", "--trades", str(path)], lambda d: d),
                     (["card", "--json", "--trades", str(path), "--capital", "100000", "--mode", "4"], lambda d: d["series"]["prop_pass"])):
        code, out, err = run([*cmd, "--lab", str(tmp_path), "--prop", "Sim Firm A", "--prop-rules", str(rules), "--risk-levels", "1,2"])
        assert code == 0, err
        d = get(json.loads(out))
        texts = [r["text"] for r in d["rows"]] if "rows" in d else d["text"]
        assert len(texts) == 2 and all(f"simulated paths passed; " in t and t.endswith(f"did neither. {LIMITS} {said}") for t in texts)
        assert int(texts[0].split(": ")[1].split(" of ")[0]) > 5000 and d["rules"]["not_used"] == said
        if cmd[0] == "card" and shutil.which("node"):  # the saved report: under the drawn bars, not only in the card's JSON
            drawn = html.unescape(re.sub(r"<[^>]*>", " ", render(json.loads(out), tmp_path)["charts"]["prop_pass"]))
            assert " ".join(drawn.split()).endswith(f"counts out of the replays run {LIMITS} {said}")
        assert "`qwk prop-rules-sim`" in d["read_on"] and "does check a daily loss limit" in d["read_on"] and "best_day" not in out


@pytest.mark.skipif(shutil.which("node") is None, reason="node needed to run the template script")
def test_the_drawn_replay_says_what_is_checked_also_for_a_card_without_rules_in_it(tmp_path):
    drawn = render(card_fixture(), tmp_path)["charts"]["prop_pass"]
    assert "rules" not in card_fixture()["series"]["prop_pass"] and drawn.endswith(f'<p class="mut">{LIMITS}</p>')


def test_the_help_says_what_the_replay_checks(capsys):
    for cmd in ([], ["risk-grid"], ["import", "tv-csv"]):
        run([*cmd, "--help"])
        assert "(profit target and drawdown limit only)" in " ".join(capsys.readouterr().out.split())


def test_a_rules_file_that_is_not_used_is_said(tmp_path):
    f = tmp_path / "rules.toml"
    f.write_text(PRESET)
    for firm in (None, "Nobody"):
        r = propreplay.rules_from(firm=firm, rules_file=f, drawdown=1.0, target=2.0)
        assert r.describe()["not_used"] == "The rules file wasn't used: these are the rules you typed."
    [row] = propreplay.replay(PNL, propreplay.rules_from(drawdown=2500.0, target=3000.0), [1.0])
    assert row["text"].endswith(f"did neither. {LIMITS}")


def test_bad_levels_and_missing_rules_are_refused_with_nothing_computed():
    for bad in ("0", "-1", "x", ",".join(["1"] * 21), "nan"):
        with pytest.raises(Refused, match="Nothing was computed"):
            propreplay.parse_levels(bad)
    with pytest.raises(Refused, match="Nothing was computed"):
        propreplay.rules_from()
    with pytest.raises(Refused, match="Too few trades"):
        propreplay.replay([5.0], propreplay.Rules(100.0, 200.0), [1.0])


# ---- the card series ----

def test_the_card_carries_prop_pass_equal_to_the_reference_and_only_when_rules_are_typed(tmp_path, sandbox):
    rows = fx.sim_trades(60)
    path = fx.trades_csv(tmp_path / "trades.csv", rows)
    plain = json.loads(card.dumps(card.build(path, capital=100000, mode=4, lab=tmp_path)))
    assert "prop_pass" not in plain["series"]
    code, out, err = run(["card", "--json", "--trades", str(path), "--capital", "100000", "--mode", "4", "--lab",
                          str(tmp_path), "--prop-drawdown", "500", "--prop-target", "300", "--risk-levels", "2,1,0.5"])
    assert code == 0, err
    s = json.loads(out)["series"]["prop_pass"]
    pnl = [((r["exit_price"] - r["entry_price"]) * (1 if r["side"] == "long" else -1) * r["qty"]) for r in rows]
    assert s["labels"] == ["x2", "x1", "x0.5"] and s["n_paths"] == 10000
    for lab, v, b in zip((2.0, 1.0, 0.5), s["values"], s["breached"]):
        assert (v, b) == ref_counts(pnl, lab, 500.0, 300.0)[:2]
    assert not BANNED.search(json.dumps(s))
    # every other series is unchanged by the typed rules
    assert {k: v for k, v in json.loads(out)["series"].items() if k != "prop_pass"} == plain["series"]


def test_a_mode_2_card_drops_the_prop_series_with_the_other_per_trade_series(tmp_path):
    path = fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(60))
    c = card.build(path, capital=100000, mode=2, lab=tmp_path,
                   prop={"rules": propreplay.Rules(500.0, 300.0), "levels": [1.0]})
    assert "prop_pass" not in c["series"]


# ---- the grid command and tv-csv --prop ----

def test_risk_grid_command_reads_a_trade_list_and_prints_the_grid(tmp_path, sandbox):
    rows = fx.sim_trades(60)
    path = fx.trades_csv(tmp_path / "t.csv", rows)
    code, out, err = run(["risk-grid", "--trades", str(path), "--prop-drawdown", "500", "--prop-target", "300",
                          "--risk-levels", "3,1", "--lab", str(tmp_path)])
    assert code == 0, err
    g = json.loads(out)
    assert [r["risk_multiple"] for r in g["rows"]] == [3.0, 1.0] and not BANNED.search(out)


def test_tv_csv_prop_equals_the_reference_unsorted_with_the_prop_lines_and_nothing_written(sandbox):
    path, pnl = make_list(sandbox, 200)
    before = snapshot(sandbox)
    code, out, err = run(["import", "tv-csv", str(path), "--account", "personal", "--prop", "Sim Firm A",
                          "--prop-drawdown", "150", "--prop-target", "100", "--risk-levels", "2,0.5,1"])
    assert code == 0, err
    card_ = json.loads(out)
    pr = card_["prop_replay"]
    assert [r["risk_multiple"] for r in pr["rows"]] == [2.0, 0.5, 1.0]
    for r in pr["rows"]:
        assert (r["passed"], r["breached"], r["neither"]) == ref_counts(pnl, r["risk_multiple"], 150.0, 100.0)
    assert pr["rules"]["line"] == "rules you typed; verify with your firm" and pr["read_on"] == propreplay.READ_ON
    assert not BANNED.search(json.dumps(pr)) and "never a forecast" in card_["not_computed"]
    assert snapshot(sandbox) == before                       # no file written, none changed (and the network trap held)


def test_tv_csv_prop_refuses_futures_and_business_accounts_with_nothing_computed(sandbox):
    fut, _ = make_list(sandbox, 20, name="MyStrat_CME_MINI_ES1!_2026-10-01.csv")
    code, out, err = run(["import", "tv-csv", str(fut), "--account", "personal", "--prop", "X",
                          "--prop-drawdown", "1", "--prop-target", "2"])
    assert code == 2 and out == "" and "Futures: these statistics stay in Pine" in err
    ok, _ = make_list(sandbox, 20)
    code, out, err = run(["import", "tv-csv", str(ok), "--account", "business", "--prop", "X",
                          "--prop-drawdown", "1", "--prop-target", "2"])
    assert code == 2 and out == "" and "personal accounts" in err
    code, out, err = run(["import", "tv-csv", str(ok), "--account", "personal", "--prop", "Nobody"])
    assert code == 2 and out == "" and "No dated rules for Nobody" in err


def test_without_prop_tv_csv_is_unchanged(sandbox):
    path, _ = make_list(sandbox, 30)
    _, out, _ = run(["import", "tv-csv", str(path), "--account", "personal"])
    c = json.loads(out)
    assert "prop_replay" not in c and "prop-firm replays" in c["note"]
