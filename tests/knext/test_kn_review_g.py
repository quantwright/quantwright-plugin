# SPDX-License-Identifier: MIT
"""What counts as a new version, and what a run prints.

- A setting changed in a file the command does not name is a new version (the run's output is in the key).
- A failed turn-count write never loses the version; 4 parallel runs log 4 versions.
- Any Agent SDK entrypoint (sdk-*) is unattended, so the search cap is a note there.
- Results path from the run's folder, Windows quotes, the leak probe's baseline copy,
"since <time>", the card report after the mode rules, `qwk run` without `--`."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "codex"))

from test_kn1_run import NOW, PY, facts, lab_with_runner, qwk  # noqa: E402
from test_kn5_search_cap import RUN, capped  # noqa: E402
from test_kn4_leak_probe import RUNNER as LEAK_RUNNER  # noqa: E402
from k2_fixtures import call, env_for  # noqa: E402
from quantwright import card as card_mod  # noqa: E402
from quantwright import leakprobe, runner, sim  # noqa: E402
from quantwright.lab import hooks  # noqa: E402

ROOT = HERE.parents[1]
REPEAT = re.compile(r"same command and same figures as logged run run-[0-9a-f]{12}: not a new try")

BT_IMPORTS = ("import json\nfrom strategy import FAST\n"
              "json.dump({'net': FAST / 1000, 'hold': 0.0, 'trades': 5}, open('results.json', 'w'))\n")


def versions(lab) -> int:
    return sum(1 for l in (lab / "research" / "graph" / "events.jsonl").read_text().splitlines()
               if json.loads(l).get("type") == "version")


# ---------- MUST 1 ----------

def test_a_setting_changed_in_an_imported_module_is_a_new_version(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / "bt.py").write_text(BT_IMPORTS, encoding="utf-8")
    (lab / "strategy.py").write_text("FAST = 10\n", encoding="utf-8")
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py")
    assert facts(out).startswith("qwk run: version 1 of study 'default'")
    (lab / "strategy.py").write_text("FAST = 20\n", encoding="utf-8")  # bt.py, the named file, is unchanged
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py")
    assert facts(out).startswith("qwk run: version 2 of study 'default'") and "net +2.0%" in facts(out)
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py")
    assert REPEAT.search(facts(out)) and "(2 versions logged" in facts(out)
    assert "code and data" not in facts(out)  # never claimed: not every file the run read is known


def test_python_dash_m_names_no_file_and_still_counts_a_changed_setting(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / "pkg").mkdir()
    (lab / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (lab / "pkg" / "bt.py").write_text(BT_IMPORTS.replace("from strategy", "from pkg.strategy"), encoding="utf-8")
    (lab / "pkg" / "strategy.py").write_text("FAST = 10\n", encoding="utf-8")
    qwk(lab, "run", "--", PY, "-m", "pkg.bt")
    (lab / "pkg" / "strategy.py").write_text("FAST = 30\n", encoding="utf-8")
    _, out, _ = qwk(lab, "run", "--", PY, "-m", "pkg.bt")
    assert facts(out).startswith("qwk run: version 2 of study 'default'")


@pytest.mark.skipif(not shutil.which("make"), reason="make is not installed here")
def test_make_bt_still_counts_a_changed_setting(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / "bt.py").write_text(BT_IMPORTS, encoding="utf-8")
    (lab / "strategy.py").write_text("FAST = 10\n", encoding="utf-8")
    (lab / "Makefile").write_text(f"bt:\n\t{PY} bt.py\n", encoding="utf-8")
    qwk(lab, "run", "--", "make", "-s", "bt")
    (lab / "strategy.py").write_text("FAST = 40\n", encoding="utf-8")
    _, out, _ = qwk(lab, "run", "--", "make", "-s", "bt")
    assert facts(out).startswith("qwk run: version 2 of study 'default'")


def test_with_no_results_contract_the_output_itself_names_the_version(tmp_path):
    lab = lab_with_runner(tmp_path, extra="")
    (lab / "strategy.py").write_text("FAST = 10\n", encoding="utf-8")
    bt = "from strategy import FAST\nprint('net', FAST)\n"
    (lab / "bt.py").write_text(bt, encoding="utf-8")
    qwk(lab, "run", "--", PY, "bt.py")
    (lab / "strategy.py").write_text("FAST = 11\n", encoding="utf-8")
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py")
    assert facts(out).startswith("qwk run: version 2 of study 'default'")


def test_the_run_note_no_longer_claims_same_code_and_data():
    assert "same code and data" not in hooks.RUN_NOTE.lower()
    assert hooks.RUN_NOTE.endswith("A run with the same command and the same figures as a logged one is not a new try.")


# ---------- MUST 2 ----------

def test_a_failed_turn_count_write_never_loses_the_version(tmp_path, monkeypatch):
    lab = lab_with_runner(tmp_path)

    def boom(*a, **k):
        raise FileNotFoundError("turn.json.tmp")
    monkeypatch.setattr(runner, "write_json", boom)
    code, out, _ = qwk(lab, "run", "--", PY, "bt.py", "10")
    assert code == 0 and versions(lab) == 1
    assert facts(out).startswith("qwk run: version 1 of study 'default'")   # the count is read from the log


def test_four_parallel_runs_log_four_versions(tmp_path):
    lab = lab_with_runner(tmp_path, extra="")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    procs = [subprocess.Popen([sys.executable, "-m", "quantwright", "run", "--", PY, "bt.py", str(i)], cwd=lab, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(4)]
    done = [p.communicate(timeout=120) + (p.returncode,) for p in procs]
    assert [d[2] for d in done] == [0, 0, 0, 0] and not any("Traceback" in d[1] for d in done)
    assert versions(lab) == 4


# ---------- MUST 3 ----------

@pytest.mark.parametrize("entry", ["sdk-ts", "sdk-py", "sdk-cli"])
def test_an_agent_sdk_session_gets_the_cap_as_a_note(tmp_path, entry):
    lab = capped(tmp_path)
    env = {**env_for(tmp_path), "CLAUDE_CODE_ENTRYPOINT": entry}
    out = json.loads(hooks.run("search-cap", call("Bash", lab, {"command": RUN}), env, NOW)[1])
    assert "permissionDecision" not in out["hookSpecificOutput"]
    assert out["hookSpecificOutput"]["additionalContext"].startswith("Search cap reached")


def test_an_attended_claude_code_session_still_asks(tmp_path):
    lab = capped(tmp_path)
    env = {**env_for(tmp_path), "CLAUDE_CODE_ENTRYPOINT": "cli"}
    out = json.loads(hooks.run("search-cap", call("Bash", lab, {"command": RUN}), env, NOW)[1])
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"


# ---------- SHOULD 4, 5, 7, 11 ----------

def test_the_results_file_is_read_from_the_folder_the_run_runs_in(tmp_path):
    lab = lab_with_runner(tmp_path)
    sub = lab / "studies" / "a"
    sub.mkdir(parents=True)
    shutil.copy(lab / "bt.py", sub / "bt.py")
    _, out, _ = qwk(sub, "run", "--", PY, "bt.py", "10")
    assert facts(out).endswith("net -1.2% vs holding +0.4% \u00b7 31 trades")
    assert not (lab / "results.json").exists()


def test_a_quoted_windows_runner_path_loses_its_quotes():
    assert runner.split_command('"C:\\My Tools\\python.exe" ".\\bt one.py" 10', windows=True) == [
        "C:\\My Tools\\python.exe", ".\\bt one.py", "10"]
    assert runner.split_command("python 'bt one.py'", windows=False) == ["python", "bt one.py"]


def test_the_run_count_says_since_when_and_keeps_counting_without_hooks(tmp_path):
    lab = lab_with_runner(tmp_path)
    for i in range(3):
        _, out, _ = qwk(lab, "run", "--", PY, "bt.py", str(i))
    assert re.search(r"\u00b7 3 versions logged by qwk run since \d\d:\d\d UTC \u00b7", facts(out))
    since = json.loads((lab / runner.TURN_FILE).read_text())["since"]
    assert runner._since(since, NOW.replace(year=2030)).startswith(since[:10] + " ")  # another day shows the date


def test_qwk_run_without_the_dashes_is_one_instruction(tmp_path):
    lab = lab_with_runner(tmp_path)
    code, out, err = qwk(lab, "run", "python", "bt.py")
    assert code == 2 and out == ""
    assert err.strip() == "qwk run needs `--` before the runner's command: `qwk run -- python bt.py`. Nothing was run."


# ---------- the leak probe ----------

def test_the_probe_never_runs_on_the_users_file_and_leaves_it_byte_identical(tmp_path):
    m = sim.market(20261125, 120, 0.0)
    bars = tmp_path / "bars.csv"
    bars.write_text("\n".join(["session_date,open,high,low,close,volume"] + [
        f"{m['session_date'][k]},{m['open'][k]},{m['high'][k]},{m['low'][k]},{m['close'][k]},{m['volume'][k]}"
        for k in range(120)]) + "\n", encoding="utf-8")
    before = hashlib.sha256(bars.read_bytes()).hexdigest()
    (tmp_path / "r.py").write_text("import sys\nopen(sys.argv[4], 'a').write(sys.argv[1] + '\\n')\n" + LEAK_RUNNER,
                                   encoding="utf-8")
    log = tmp_path / "paths.log"
    code, text = leakprobe.probe(str(bars), [PY, str(tmp_path / "r.py"), "{bars}", "{trades}", "clean", str(log)],
                                 cuts=3)
    assert code == 0, text
    seen = log.read_text().split()
    assert len(seen) == 4 and str(bars) not in seen  # the full run reads a rewritten copy, like each cut
    assert hashlib.sha256(bars.read_bytes()).hexdigest() == before


# ---------- the card's report after the mode rules ----------

def test_a_mode_rule_that_drops_the_figures_drops_the_trades_line(tmp_path, monkeypatch):
    t = tmp_path / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n"
                 "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\n", encoding="utf-8")
    real = card_mod.apply_mode

    def drops_figures(c):
        c = real(c)
        c["metrics"] = None
        return c
    monkeypatch.setattr(card_mod, "apply_mode", drops_figures)
    c = card_mod.build(t, capital=10000, lab=tmp_path)
    assert c["metrics"] is None
    assert [l.split(":", 1)[0] for l in c["report"]] == ["Tries", "Costs", "Hold-out"]
