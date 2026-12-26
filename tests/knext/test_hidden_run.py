# SPDX-License-Identifier: MIT
"""Hidden years on the user's own file open on the user's yes: a run over that file with no earlier end in sight is sent to `qwk run`, which logs the look,
and there the person is asked first."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_kn1_run import NOW, PY, lab_with_runner, qwk  # noqa: E402
from k2_fixtures import call, decision, env_for  # noqa: E402
from quantwright.lab import hooks  # noqa: E402

SEAL = "2020-06-01"
RULE = '''import csv, json, sys
rows = [r for r in csv.reader(open(sys.argv[1]))][1:]
rows = [r for r in rows if len(sys.argv) < 3 or r[0] <= sys.argv[2]]
json.dump({"start": rows[0][0], "end": rows[-1][0], "net": 0.01, "trades": 1}, open("results.json", "w"))
'''


@pytest.fixture
def lab(tmp_path, monkeypatch):
    lab = lab_with_runner(tmp_path)
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "qwk"))
    with open(lab / "bars.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
        day, k = dt.date(2020, 1, 1), 0
        while day < dt.date(2020, 12, 31):
            if day.weekday() < 5:
                w.writerow([day, 100 + k % 7, 110, 90, 101 + k % 5, 1000])
                k += 1
            day += dt.timedelta(days=1)
    (lab / "rule.py").write_text(RULE, encoding="utf-8")
    code, out, err = qwk(lab, "data", "add", "bars.csv", "--recipe", "auto", "--answer", "symbol=AAA", "--seal", SEAL, "--study", "s")
    assert code == 0, out + err
    assert "They open once: end every run before that date until the user has said yes" in out
    return lab


def answer(lab, tmp_path, command, tool="Bash", mode="default", codex=False, **env):
    out = hooks.run("run-note", call(tool, lab, {"command": command}, permission_mode=mode), {**env_for(tmp_path), "QWK_HOME": os.environ["QWK_HOME"], **env}, NOW, codex)[1]
    return decision(out) if out else None, out


OPENS = ["python3 rule.py bars.csv", "python3 ./rule.py ./bars.csv | tail -3", "X=1 uv run --with pandas python3.12 -u rule.py bars.csv", "ls && python rule.py bars.csv 2020-06-01",
         "python3 rule.py --bars=bars.csv", "python3 rule.py bars.csv --start 2015-01-01", "python3 rule.py bars.csv --start=2015-01-01", "python3 rule.py *.csv",
         "(cd . && python3 rule.py bars.csv)", "for e in 1 2; do python3 rule.py bars.csv; done", "python3 rule.py bars.csv --out r-2020-05-29.json", "./rule.py bars.csv 20201231",
         "timeout 60 python3 rule.py bars.csv", "timeout -k 5 2m python3 rule.py bars.csv", "sudo python3 rule.py bars.csv", "out=$(python3 rule.py bars.csv)", 'x="$(python3 rule.py bars.csv)"',
         "python3 rule.py bars.csv --start-date 2015-01-01"]
OPENS_LOGGED = ["qwk run --study s -- python3 rule.py bars.csv", "qwk run --study s -- python3 rule.py bars.csv 2020-12-31", "uv run qwk run --study s -- python3 rule.py bars.csv",
                "qwk run --study s -- timeout 60 python3 rule.py bars.csv", "timeout 60 qwk run --study s -- python3 rule.py bars.csv",
                "python -m quantwright.cli run --study s -- python3 rule.py bars.csv", "qwk run --study s --each e=2020-05-29,2020-12-31 -- python3 rule.py bars.csv {e}"]
STAYS = ["python3 rule.py bars.csv 2020-05-29", "qwk run --study s -- python3 rule.py bars.csv 2020-05-29", "python3 rule.py other.csv", "head bars.csv",
         "python3 rule.py bars.csv --end 2020-05-29 --out r-2026-12-25.json", "python3 rule.py bars.csv --end 20200529", "python3 rule.py bars.csv --start 2015-01-01 --end 2020-05-29",
         "qwk run --study s --each e=2020-04-30,2020-05-29 -- python3 rule.py bars.csv {e}",
         "qwk card --bars bars.csv --capital 10000", "qwk leak-probe --bars bars.csv -- python3 rule.py {bars}", "python3 -c 'print(1)' bars.csv", "python3 gone.py bars.csv",
         "git add rule.py bars.csv", "ruff check rule.py bars.csv", "uv run ruff check rule.py bars.csv", "cat rule.py bars.csv", "cp rule.py bars.csv data/", "wc -l rule.py bars.csv",
         "ls -la rule.py bars.csv", "echo python3 rule.py bars.csv", "python3 -m py_compile rule.py bars.csv", "qwk lint rule.py bars.csv"]


@pytest.mark.parametrize("command", OPENS)
def test_a_run_that_may_open_the_hidden_years_and_nothing_would_log_is_sent_to_qwk_run(lab, tmp_path, command):
    for how in ({}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"codex": True}):
        got, out = answer(lab, tmp_path, command, **how)
        assert got == "deny" and "study 's' (from 2020-06-01)" in out and "`qwk run --study s " in out and "the user's yes" in out


@pytest.mark.parametrize("command", OPENS_LOGGED)
def test_through_qwk_run_the_person_is_asked_and_with_nobody_to_ask_it_runs(lab, tmp_path, command):
    got, out = answer(lab, tmp_path, command)
    assert got == "ask" and "study 's' (from 2020-06-01)" in out and "opened once" in out
    for how in ({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"mode": "bypassPermissions"}, {"codex": True}):
        assert answer(lab, tmp_path, command, **how)[0] is None


@pytest.mark.parametrize("command", STAYS)
def test_a_run_that_stops_before_them_and_any_other_command_go_ahead(lab, tmp_path, command):
    for how in ({}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
        assert answer(lab, tmp_path, command, **how)[0] is None


@pytest.mark.parametrize("line,got", [
    ("END = '2020-05-29'", None), ("END = '2020-12-31'", "deny"), ("START = '2015-01-01'", "deny"), ("dates = {'start': '2015-01-01', 'end': '2020-05-29'}", None),
    ("rows = [r for r in rows if r[0] < '2020-06-01']", None), ("END = datetime.date(2020, 5, 29)", None), ("END = datetime.date(2020, 12, 31)", "deny"),
    ("START = pd.Timestamp('2015-01-01')", "deny"), ("add_argument('--start', default='2015-01-01')", "deny"), ("start: str = '2015-01-01'", "deny"),
    ("add_argument('--end-date', default='2020-05-29')", None), ("def run(start='2015-01-01', end='2020-05-29'): pass", None),
    ("rows = df[(df.date >= start) & (df.date <= pd.to_datetime('2020-05-29'))]", None), ("df = df[df.index >= '2015-01-01']", "deny"), ("calendar = pd.to_datetime('2020-05-29')", None),
    ("HIDDEN_FROM = '2020-06-01'\nrows = [r for r in rows if r.date < HIDDEN_FROM]", None),
    ("HIDDEN_FROM = '2020-06-01'\nold = df[df.date < HIDDEN_FROM]\nnew = df[df.date >= HIDDEN_FROM]", "deny"),
    ("# written on 2020-05-29", "deny"), ("a, b = '2015-01-01', '2020-12-31'", "deny")])
def test_with_no_day_in_the_command_the_script_s_own_dates_decide(lab, tmp_path, line, got):
    (lab / "own.py").write_text(RULE.replace("sys.argv[1]", '"bars.csv"') + line + "\n", encoding="utf-8")
    assert answer(lab, tmp_path, "python3 own.py")[0] == got
    assert answer(lab, tmp_path, "python3 own.py 2020-05-29")[0] is None


FALLS_BACK = ['bars = sys.argv[1] if len(sys.argv) > 1 else "bars.csv"', 'p.add_argument("--bars", default="bars.csv")', 'BARS = "bars.csv"\npath = sys.argv[1] if sys.argv[1:] else BARS',
              'BARS = Path("bars.csv")\nap.add_argument("bars", nargs="?", default=BARS)', 'def run(path="bars.csv"): pass', 'path = os.environ.get("BARS", "bars.csv")',
              'if sys.argv[1:]:\n    path = sys.argv[1]\nelse:\n    path = "bars.csv"', 'try:\n    path = sys.argv[1]\nexcept IndexError:  # none given\n    path = "bars.csv"']


@pytest.mark.parametrize("line", FALLS_BACK)
def test_a_copy_that_stops_before_them_runs_although_the_script_falls_back_to_the_sealed_file(lab, tmp_path, line):
    (lab / "own.py").write_text(line + "\n", encoding="utf-8")
    (lab / "dev.csv").write_text("".join((lab / "bars.csv").read_text().splitlines(True)[:50]), encoding="utf-8")
    for front in ("", "qwk run --study s --bars dev.csv -- "):
        for given in ("--bars dev.csv", "--bars=dev.csv") if "--bars" in line else ("dev.csv",):
            assert answer(lab, tmp_path, front + "python3 own.py " + given)[0] is None
        assert answer(lab, tmp_path, front + "python3 own.py")[0] == ("ask" if front else "deny")
        assert answer(lab, tmp_path, front + "python3 own.py bars.csv")[0] == ("ask" if front else "deny")


@pytest.mark.parametrize("args", ["--trades-out t.csv", "--out=t.csv", "t.csv", "--costs dev.csv", "--results-out dev.csv", "--index dev.csv"])
def test_a_file_that_isn_t_bars_doesn_t_replace_the_bars_the_script_falls_back_to(lab, tmp_path, args):
    (lab / "own.py").write_text('p.add_argument("--bars", default="bars.csv")\n', encoding="utf-8")
    (lab / "t.csv").write_text("entry_ts,exit_ts,qty\n", encoding="utf-8")
    (lab / "dev.csv").write_text("Date,Close\n2020-01-02,1\n", encoding="utf-8")
    assert answer(lab, tmp_path, "python3 own.py " + args)[0] == "deny"


def test_a_study_s_own_copy_runs_from_its_folder_with_an_end_after_the_seal(lab, tmp_path):
    (lab / "research" / "s").mkdir(parents=True, exist_ok=True)
    (lab / "research" / "s" / "own.py").write_text('p.add_argument("--bars", default="../../bars.csv")\n', encoding="utf-8")
    (lab / "research" / "s" / "bars_visible.csv").write_text("Date,Close\n2020-01-02,1\n", encoding="utf-8")
    run = "cd research/s && qwk run --study s --trades t.csv --bars bars_visible.csv -- python3 own.py"
    assert answer(lab, tmp_path, run + " --bars bars_visible.csv --end 2099-01-01 --trades-out t.csv")[0] is None
    assert answer(lab, tmp_path, run + " --end 2099-01-01 --trades-out t.csv")[0] == "ask"


@pytest.mark.parametrize("line", ['rows = read("bars.csv")', 'BARS = "bars.csv"\nrows = read(BARS)', 'files = ["dev.csv", "bars.csv"]',
                                  'rows = read("bars.csv")  # or a copy', 'BARS = "bars.csv"\na = sys.argv[1] if sys.argv[1:] else BARS\nb = read(BARS)'])
def test_another_file_in_the_command_doesn_t_hide_one_the_script_reads(lab, tmp_path, line):
    (lab / "own.py").write_text(line + "\n", encoding="utf-8")
    (lab / "dev.csv").write_text("Date,Close\n2020-01-02,1\n", encoding="utf-8")
    assert answer(lab, tmp_path, "python3 own.py dev.csv")[0] == "deny"


def test_the_copy_in_the_catalogue_and_powershell_are_seen(lab, tmp_path):
    [copy] = (Path(os.environ["QWK_HOME"]) / "datasets").rglob("bars.parquet")
    assert answer(lab, tmp_path, f"python3 rule.py '{copy.as_posix()}'")[0] == "deny"
    assert answer(lab, tmp_path, "py -3 .\\rule.py .\\bars.csv", tool="PowerShell")[0] == "deny"


def test_once_a_look_is_logged_nothing_more_is_asked(lab, tmp_path):
    code, out, err = qwk(lab, "run", "--study", "s", "--", PY, "rule.py", "bars.csv")
    assert code == 0 and "read the hidden years" in out, out + err
    for command in OPENS + OPENS_LOGGED:
        assert answer(lab, tmp_path, command)[0] is None, command
