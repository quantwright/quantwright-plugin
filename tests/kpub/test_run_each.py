# SPDX-License-Identifier: MIT
"""`qwk run --each`: many settings in one call are the same versions, figures and count as one run each."""
import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ka"))
import ka_fixtures as ka  # noqa: E402
from quantwright import records, runner
from quantwright.lab import figures
from quantwright.util import Refused

RULE = '''import csv, json, sys
fast, slow = int(sys.argv[1]), int(sys.argv[2])
if fast >= slow: print("fast must be under slow"); sys.exit(3)
csv.writer(open("t.csv", "w", newline="")).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"),
    ("2020-01-02", "2020-01-09", "long", 1, 100, 100 + slow - fast)])
json.dump({"net": (slow - 2 * fast) / 100, "hold": 0.05, "trades": 1, "start": "2020-01-01", "end": "2020-12-31"}, open("results.json", "w"))
'''


@pytest.fixture
def lab(tmp_path, monkeypatch):
    (tmp_path / "rule.py").write_text(RULE)
    (tmp_path / ".quant").mkdir()
    (tmp_path / ".quant" / "lab.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def each(texts, *words, study="s", trades="t.csv", **kw):
    out = io.StringIO()
    rc = runner.run_each([sys.executable, "rule.py", *(words or ("{fast}", "{slow}"))], runner.read_each(texts), study=study, trades=trades, out=out, **kw)
    return rc, out.getvalue()


@pytest.mark.parametrize("trades", ["t.csv", None])
def test_every_combination_is_the_version_a_single_run_logs(lab, trades):
    rc, out = each(["fast=5,10", "slow=20,50"], trades=trades)
    assert rc == 0 and records.logged_tries("s", lab) == 4
    assert "4 settings run, 4 of them new · 4 tries so far in study 's'" in out
    assert "best net +40.0% at fast=5 slow=50 (one step beside it: +30.0%, +10.0%) · median net +20.0% · 0 of 4 lost money" in out
    got = [e["params"]["each"] for e in records.read(lab)]
    assert got == [{"fast": f, "slow": s} for f in ("5", "10") for s in ("20", "50")]
    one = io.StringIO()  # one of them alone: the same version, no new try
    assert runner.run([sys.executable, "rule.py", "10", "20"], study="s", trades=trades, out=one) == 0
    assert "not a new try" in one.getvalue() and records.logged_tries("s", lab) == 4
    assert each(["fast=5,10", "slow=20,50"], trades=trades)[1].count("logged before") == 4 and records.logged_tries("s", lab) == 4


def test_each_version_keeps_its_own_trades(lab):
    each(["fast=5,10", "slow=20,50"])
    kept = {open(e["result"]["trades"]["path"]).read().strip().rsplit(",", 1)[1] for e in records.read(lab)}
    assert kept == {"115", "145", "110", "140"}


def test_a_label_takes_the_setting_too(lab):
    each(["fast=5,10"], "{fast}", "50", label="entry {fast} of 50")
    assert [e["label"] for e in records.read(lab)] == ["entry 5 of 50: fast=5", "entry 10 of 50: fast=10"]


def test_a_setting_that_stops_is_not_counted_and_the_others_go_on(lab):
    rc, out = each(["fast=20,5", "slow=20,50"])
    assert rc == 1 and records.logged_tries("s", lab) == 3
    assert re.search(r"fast=20 slow=20 +stopped with code 3, not logged: fast must be under slow", out) and "3 settings run, 3 of them new, 1 stopped" in out


def test_when_the_first_three_stop_the_rest_is_not_started(lab):
    rc, out = each(["fast=90", "slow=10,20,30,40,50"])
    assert rc == 1 and out.count("stopped with code") == 3 and "the other 2 weren't started" in out and records.logged_tries("s", lab) == 0


@pytest.mark.parametrize("texts,words,said", [
    (["fast"], (), "--each takes a name and its values"), (["fast=1,,2"], (), "--each takes a name and its values"),
    (["fast=1,1"], (), "a value is there twice"), (["fast=1", "fast=2"], (), "the name is there twice"),
    (["fast=1,2"], ("5", "20"), "The command has no {fast}"),
    (["fast=" + ",".join(map(str, range(30))), "slow=" + ",".join(map(str, range(30)))], (), "That is 900 settings")])
def test_what_cannot_run_is_refused_before_anything_ran(lab, texts, words, said):
    with pytest.raises(Refused) as e:
        each(texts, *words)
    assert said in e.value.text and "Nothing was run." in e.value.text and not (lab / "results.json").exists()


def test_the_users_cap_is_named_before_the_first_run(lab):
    runner.set_cap("s", 3, lab)
    assert each(["fast=5,10", "slow=20,50"])[1].splitlines()[0].endswith("each new one counts as a try. Your search cap is 3, with 0 used")


def test_the_step_beside_the_best_goes_by_the_size_of_numbers_and_by_the_order_of_words():
    nets = {f"fast={v}": x for v, x in (("5", .5), ("10", .4), ("40", .1))}
    assert runner._neighbours({"fast": ["5", "40", "10"]}, {"fast": "5"}, nets) == [.4]
    assert runner._neighbours({"exit": ["stop", "close", "atr"]}, {"exit": "close"}, {"exit=stop": .1, "exit=atr": .2}) == [.1, .2]


def test_each_setting_can_have_its_own_files(lab):
    (lab / "rule.py").write_text(RULE.replace('"t.csv"', 'f"t_{fast}.csv"'))
    for n in (5, 10):
        (lab / f"p_{n}.txt").write_text(str(n))
    rc, out = each(["fast=5,10"], "{fast}", "50", trades="t_{fast}.csv", code=["p_{fast}.txt"])
    assert rc == 0 and "was not written" not in out
    assert [open(e["result"]["trades"]["path"]).read().strip().rsplit(",", 1)[1] for e in records.read(lab)] == ["145", "140"]
    with pytest.raises(Refused) as e:
        each(["fast=5,10,15"], "{fast}", "50", code=["p_{fast}.txt"], study="other")
    assert "No code file at p_15.txt. Nothing was run" in e.value.text and records.logged_tries("other", lab) == 0


def test_a_broken_off_grid_says_what_counts_and_goes_on_later(lab, monkeypatch):
    real, n = runner.run, []

    def twice(*a, **kw):
        n.append(1)
        if len(n) == 3:
            raise KeyboardInterrupt
        return real(*a, **kw)
    monkeypatch.setattr(runner, "run", twice)
    rc, out = each(["fast=5,10", "slow=20,50"])
    assert rc == 130 and "broken off after 2 of 4 settings · 2 tries so far in study 's'" in out
    monkeypatch.undo()
    monkeypatch.chdir(lab)
    assert each(["fast=5,10", "slow=20,50"])[1].count("logged before") == 2 and records.logged_tries("s", lab) == 4


def test_a_best_under_holding_is_named_so_and_a_runs_own_tries_are_shown(lab):
    (lab / "rule.py").write_text(RULE.replace('"hold": 0.05', '"hold": 0.9, "tries": 7'))
    out = each(["fast=5,10"], "{fast}", "50")[1]
    assert "best net +40.0% at fast=5, still under holding" in out and out.count("7 settings tried in this run") == 2 and records.logged_tries("s", lab) == 14


@pytest.mark.parametrize("in_a_lab", [True, False])
def test_the_first_look_at_the_hidden_years_ends_the_grid_and_only_that_one(lab, tmp_path, monkeypatch, in_a_lab):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "home"))
    ka.write(lab / "bars.csv", ka.daily_bars())
    code, said = ka.cli_run(["data", "add", "bars.csv", "--recipe", "auto", "--answer", "symbol=AAA", "--seal", "2020-06-01", "--study", "s"], tmp_path / "home")
    assert code == 0, said
    if not in_a_lab:
        shutil.rmtree(lab / ".quant")
        shutil.rmtree(lab / "research", ignore_errors=True)
    rc, out = each(["fast=5,10,15"], "{fast}", "50")
    assert rc == 1 and "this run read the hidden years (from 2020-06-01): look 1" in out
    assert "fast=5 opened the hidden years, so the other 2 settings weren't started" in out and records.logged_tries("s", lab) == 1
    rc, out = each(["fast=5,10,15"], "{fast}", "50")  # the same command again goes on, and every look is said and kept
    assert rc == 0 and "weren't started" not in out and "look 3" in out and records.logged_tries("s", lab) == 3


@pytest.mark.parametrize("command,settings", [
    ("qwk run --study s \\\n  --each fast=1,2,3 \\\n  --each slow=4,5 -- python3 r.py {fast} {slow}", 6),
    ("qwk run --study s `\r\n  --each fast=1,2,3 -- python3 r.py {fast}", 3),
    ("qwk run --study s --each fast='1, 2, 3' -- python3 r.py {fast}", 3), ('qwk run --study s --each "fast=1, 2, 3" -- python3 r.py {fast}', 3),
    ("qwk run --study s --each fast=$(seq -s, 1 50) -- python3 r.py {fast}", None),
    ("qwk run --study s --each=fast=$(seq 1 50 | paste -sd,) -- python3 r.py {fast}", None),
    ("qwk run --study s -- python3 r.py $X", 1)])
def test_the_cap_hook_reads_how_many_settings_a_command_runs(command, settings):
    assert runner.runs_via_qwk(command) == [("s", settings)]


@pytest.mark.skipif(sys.platform == "win32", reason="no `| head` there")
def test_a_reader_that_stops_early_gets_no_error(lab):
    kit = str(Path(runner.__file__).resolve().parents[1])
    r = subprocess.run(f'{sys.executable} -m quantwright run --each fast=1,2,3,4,5,6,7,8 --study s --trades t.csv -- {sys.executable} rule.py {{fast}} 50 | head -2',
                       shell=True, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": kit}, cwd=lab)
    assert "Traceback" not in r.stderr and "its output was closed, so it stopped there" in r.stderr
    assert 1 <= records.logged_tries("s", lab) < 8


def test_the_figures_check_knows_a_run_on_own_files(lab):
    each(["fast=5"], "{fast}", "50")
    [run] = records.read(lab)
    held = figures.record(lab)
    assert run["figures"] == {"net": 0.4, "hold": 0.05, "trades": 1}

    def check(text):
        return figures.check(text.replace("RUN", run["run_id"]), held)
    assert check("Net return 40% [observed: RUN], buy and hold 5.0% [observed: RUN], trades 1 [observed: RUN]") == ([], [], [])
    blocked, unchecked, notes = check("Net return 45% [observed: RUN]")  # the card's own figure may differ from the script's: said, never stopped
    assert blocked == unchecked == [] and "Net return 45% isn't what run" in notes[0] and "(0.4)" in notes[0]
    for part in ("2024: return 3.0%", "January, trades 2", "After doubled costs: return 4.0%", "Net 512", "return 1.2%"):
        assert check(f"{part} [derived: RUN]")[0] == []
    assert check("Holding 5 [derived: RUN] days on average")[1] == ["Holding 5"]
    assert check("Sharpe 1.2 [observed: RUN]") == ([], ["Sharpe 1.2"], [])                       # not a figure this run gave
    assert check("On the long side, trades 7 [observed: RUN]") == ([], ["trades 7"], [])    # it gave none by side
    assert runner.run([sys.executable, "rule.py", "5", "50"], study="s", trades="t.csv", capital=9_000, out=io.StringIO()) == 0
    assert records.read(lab)[-1]["figures"] == run["figures"]  # logged again with the account size: the figures stay


@pytest.mark.skipif(sys.platform == "win32", reason="no `| head` there")
def test_a_scripts_output_is_read_to_its_end(lab):
    (lab / "long.py").write_text("print('net 1%', flush=True)\nfor i in range(20000): print('line', i, flush=True)\n" + RULE.replace("sys.argv[1]", "5").replace("sys.argv[2]", "50"))
    kit = str(Path(runner.__file__).resolve().parents[1])
    r = subprocess.run(f"{sys.executable} -m quantwright run --study s --trades t.csv -- {sys.executable} long.py | head -1",
                       shell=True, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": kit}, cwd=lab)
    assert r.stdout == "net 1%\n" and "Traceback" not in r.stderr and "line 9" not in r.stderr
    assert "version 1 of study 's'" in r.stderr and "net +40.0%" in r.stderr
    assert records.logged_tries("s", lab) == 1


@pytest.mark.parametrize("said", ["97.5", "97.6"])
def test_a_half_may_be_rounded_either_way(said):
    held = {"r": {"net": [0.9755]}}
    assert figures.check(f"net {said}% [observed: r]", held)[0] == []
    assert figures.check("net 97.7% [observed: r]", held)[0] and figures.check("net 97.4% [observed: r]", held)[0]
