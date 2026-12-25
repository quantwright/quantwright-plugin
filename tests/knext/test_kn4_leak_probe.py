# SPDX-License-Identifier: MIT
"""leak-test's truncation probe in code. `qwk leak-probe` re-runs the user's own runner on
bars cut at its entries and lists the trades that change. It catches a planted one-bar peek, passes the same rule
without it, logs nothing, and never says "no leak"."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

from quantwright import cli, sim

RUNNER = '''
import csv, sys
bars, out, peek = sys.argv[1], sys.argv[2], sys.argv[3] == "peek"
rows = list(csv.DictReader(open(bars)))
c = [float(r["close"]) for r in rows]
d = [r["session_date"] for r in rows]
trades, i = [], 2
while i < len(c):
    # enter long when the close rose; the leaky copy also "knows" the next close rises
    up = c[i] > c[i - 1]
    if peek:
        up = i + 1 < len(c) and c[i + 1] > c[i]
    if up:
        j = min(i + 3, len(c) - 1)  # hold 3 bars; a trade still open when the bars end exits on the last bar
        trades.append((d[i], d[j], c[i], c[j]))
        i = j + 1
    else:
        i += 1
w = csv.writer(open(out, "w", newline=""))
w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"])
for e, x, p, q in trades:
    w.writerow([e, x, "long", 1, p, q])
'''


@pytest.fixture
def lab(tmp_path):
    m = sim.market(20261125, 300, 0.0)
    lines = ["session_date,open,high,low,close,volume"] + [
        f"{str(m['session_date'][k])},{m['open'][k]},{m['high'][k]},{m['low'][k]},{m['close'][k]},{m['volume'][k]}"
        for k in range(300)]
    (tmp_path / "bars.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "bt.py").write_text(RUNNER, encoding="utf-8")
    return tmp_path


def probe(lab: Path, *args) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    os.chdir(lab)
    try:
        code = cli.main(["leak-probe", *args], cli.Deps(out=out, err=err))
    finally:
        os.chdir(old)
    return code, out.getvalue(), err.getvalue()


def test_a_planted_one_bar_peek_is_caught(lab):
    code, out, _ = probe(lab, "--bars", "bars.csv", "--", sys.executable, "bt.py", "{bars}", "{trades}", "peek")
    assert code == 1, out
    assert "trade(s) up to the cut differ from the run on all the bars" in out
    assert "long entry 2015-" in out and "00:00" not in out and "only with the later bars" in out
    assert "a fixed version is a new version and counts as a try" in out
    assert not (lab / "research").exists()  # nothing logged


def test_the_same_rule_without_the_peek_shows_no_difference_and_says_what_it_did_not_check(lab):
    code, out, _ = probe(lab, "--bars", "bars.csv", "--cuts", "5", "--", sys.executable, "bt.py", "{bars}", "{trades}",
                         "clean")
    assert code == 0, out
    assert "No difference at these 5 cut(s)." in out and "does not show the code has no look-ahead elsewhere" in out
    assert "leak-free" not in out.lower() and "no look-ahead." not in out.lower()
    assert "Nothing was logged: a leak check is not a version." in out


def test_no_placeholders_is_a_short_refusal_and_nothing_runs(lab):
    code, out, err = probe(lab, "--bars", "bars.csv", "--", sys.executable, "bt.py", "bars.csv", "t.csv", "clean")
    assert code == 2 and out == "" and err.strip() == cli_needs()
    assert not (lab / "t.csv").exists()


def test_a_runner_that_fails_is_not_checked(lab):
    code, out, _ = probe(lab, "--bars", "bars.csv", "--", sys.executable, "-c", "import sys; sys.exit(4)", "{bars}",
                         "{trades}")
    assert code == 2 and out.startswith("Not checked: on all the bars, the runner exited with code 4.")


def cli_needs() -> str:
    from quantwright import leakprobe
    return leakprobe.NEEDS


def test_check_names_the_probe_with_its_command():
    t = " ".join((Path(__file__).resolve().parents[2] / "skills" / "check" / "SKILL.md").read_text().split())
    assert "qwk leak-probe --bars <bars file> -- <runner command with {bars} and {trades}>" in t


def test_trades_left_out_of_the_comparison_are_said(lab):
    text = RUNNER.replace("for e, x, p, q in trades:\n", "for k, (e, x, p, q) in enumerate(trades):\n    if k % 3 == 2:\n        x = '2001-01-01'\n")
    assert text != RUNNER
    (lab / "bt.py").write_text(text, encoding="utf-8")
    code, out, _ = probe(lab, "--bars", "bars.csv", "--cuts", "5", "--", sys.executable, "bt.py", "{bars}", "{trades}", "clean")
    assert code == 0, out
    assert "Not compared, from the run on all the bars: " in out and "trade(s) left out: an exit before its entry (first in trade 3)." in out
    assert "Not compared, from the runs on fewer bars: " in out
    _, clean, _ = probe(lab, "--bars", "bars.csv", "--cuts", "5", "--", sys.executable, "-c", RUNNER, "{bars}", "{trades}", "clean")
    assert "Not compared" not in clean and "No difference" in clean
