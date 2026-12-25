# SPDX-License-Identifier: MIT
"""What makes a run a repeat, and what init and the debrief may write.

When qwk read no results (no contract, a results file this run did not write, nothing matched, results on
stderr, a silent run), the run is never called a repeat: it gets a fresh key and counts as a new version.
Also: "same figures"; edits are not runs; `qwk debrief --json` reads only; init never overwrites a .new or a
lab.toml the user changed and keeps CRLF and comments; the .gitignore block gets missing lines; counts and new/repeat
come from the log; one version key for the debrief and the try count."""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_kn1_run import NOW, PY, facts, lab_with_runner, qwk  # noqa: E402
from quantwright import debrief, records, runner  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402
from quantwright.lab import graph  # noqa: E402

ROOT = HERE.parents[1]

LOGS_TO_STDERR = ("import logging\nlogging.basicConfig(level=logging.INFO)\nfrom strategy import FAST\n"
                  "logging.info('net=%.2f%% trades=%d', FAST / 10, 30 + FAST)\n")


def test_results_on_stderr_are_never_a_repeat(tmp_path):
    lab = lab_with_runner(tmp_path, extra="")
    (lab / "bt.py").write_text(LOGS_TO_STDERR, encoding="utf-8")
    lines = []
    for fast in (10, 20, 50):
        (lab / "strategy.py").write_text(f"FAST = {fast}\n", encoding="utf-8")
        lines.append(facts(qwk(lab, "run", "--", PY, "bt.py")[1]))
    assert [l.split(" of study")[0] for l in lines] == ["qwk run: version 1", "qwk run: version 2", "qwk run: version 3"]
    assert not any("same command" in l for l in lines)


def test_a_results_file_this_run_skipped_is_never_a_repeat(tmp_path):
    lab = lab_with_runner(tmp_path)  # runner_results = "results.json"
    (lab / "bt.py").write_text("from strategy import FAST\n", encoding="utf-8")  # silent, writes no results
    lines = []
    for fast in (10, 20, 20):  # even the same setting again: nothing shows it was the same run
        (lab / "strategy.py").write_text(f"FAST = {fast}\n", encoding="utf-8")
        lines.append(facts(qwk(lab, "run", "--", PY, "bt.py")[1]))
    assert all(l.endswith("results not read: results.json not found") for l in lines)
    assert [l.split(" of study")[0] for l in lines] == ["qwk run: version 1", "qwk run: version 2", "qwk run: version 3"]


# ---------- what a repeat compared ----------

def test_a_repeat_says_same_figures_and_the_template_asks_for_full_precision_or_trades(tmp_path):
    lab = lab_with_runner(tmp_path)
    qwk(lab, "run", "--", PY, "bt.py", "10")
    assert "same command and same figures as logged run run-" in facts(qwk(lab, "run", "--", PY, "bt.py", "10")[1])
    tpl = (ROOT / "templates" / "lab" / "lab.toml.template").read_text(encoding="utf-8")
    assert "full precision" in tpl and "qwk run --trades <file>" in tpl


ROUNDED = ("from strategy import FAST\nimport sys\nprint(f'net={0.0123 + FAST * 1e-6:.1%} hold=0.4% trades=31')\n"
           "open(sys.argv[1], 'w').write('entry_ts,exit_ts,side,qty,entry_price,exit_price\\n'\n"
           "    f'2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,{100 + FAST / 100}\\n')\n")


def test_rounded_figures_with_a_trade_list_still_count_a_changed_setting(tmp_path):
    lab = lab_with_runner(tmp_path, extra="runner_stdout = 'net=(?P<net>\\S+) hold=(?P<hold>\\S+) trades=(?P<trades>\\d+)'")
    (lab / "bt.py").write_text(ROUNDED, encoding="utf-8")
    for fast in (10, 20):
        (lab / "strategy.py").write_text(f"FAST = {fast}\n", encoding="utf-8")
        out = facts(qwk(lab, "run", "--trades", "t.csv", "--", PY, "bt.py", "t.csv")[1])
    assert out.startswith("qwk run: version 2 of study 'default'")


# ---------- SHOULD 2, 3, 7: the debrief ----------

def test_edits_are_not_runs_in_the_debrief(tmp_path):
    lab = lab_with_runner(tmp_path)
    for i in range(3):  # what the H10 hook logs on a save: "edited, not run"
        graph.append(lab, "version", {"route": "edit", "path": "bt.py", "content_hash": str(i), "note": "edited, not run"})
    a = debrief.build(lab, NOW)["since_away"]
    assert (a["runs"], a["versions"]) == (0, 0)


def test_debrief_json_reads_only_so_asking_twice_keeps_the_due_list(tmp_path):
    lab = lab_with_runner(tmp_path)
    graph.append(lab, "cadence", {"by": "qwk lab cadence", "study": "rsi2", "every_days": 30, "from": "2026-12-01"})
    first = debrief.build(lab, NOW)
    assert first["due"] == [{"study": "rsi2", "due": "2026-12-01", "every_days": 30}]
    assert debrief.build(lab, NOW + dt.timedelta(minutes=1))["due"] == first["due"]
    assert not (lab / debrief.STATE).exists()
    debrief.record(lab, NOW)
    assert debrief.build(lab, NOW + dt.timedelta(minutes=1))["due"] == []


def test_debrief_and_the_try_count_share_one_version_key(tmp_path, monkeypatch):
    lab = lab_with_runner(tmp_path)
    for label in ("a", "b", "c"):
        graph.append(lab, "version", {"by": "qwk record", "kind": "version", "study": "s", "label": label})
    monkeypatch.setattr(records, "version_key", lambda e: ("one",))
    assert debrief.build(lab, NOW)["since_away"]["versions"] == 1 == records.logged_tries("s", lab)


# ---------- SHOULD 4, 5: init ----------

def init(folder, *args):
    out = io.StringIO()
    code = lab_cli.main(["lab", "init", *args, "--lab", str(folder)], out=out, err=out)
    return code, out.getvalue()


def test_an_existing_new_file_is_never_overwritten(tmp_path):
    init(tmp_path, "--apply")
    (tmp_path / ".quant" / "LAB.md").write_text("my own LAB\n", encoding="utf-8")
    (tmp_path / ".quant" / "LAB.md.new").write_text("my own notes\n", encoding="utf-8")
    assert "leave alone .quant/LAB.md (you edited it, and LAB.md.new is already there" in init(tmp_path, "--plan")[1]
    code, text = init(tmp_path, "--apply")
    assert code == 0 and (tmp_path / ".quant" / "LAB.md.new").read_text() == "my own notes\n"
    assert "Left alone: .quant/LAB.md (yours) and .quant/LAB.md.new (already there" in text


# The lab.toml rule is in test_kn_g4.py.


def test_apply_adds_missing_kit_lines_inside_the_gitignore_block_only(tmp_path):
    old_block = (ROOT / "templates" / "lab" / "gitignore-block.txt").read_text().replace(".quant/state/\n", "")
    (tmp_path / ".gitignore").write_text("node_modules/\n" + old_block + "my-notes/\n", encoding="utf-8")
    assert "add lines to .gitignore (add inside the QuantWright block: .quant/state/)" in init(tmp_path, "--plan")[1]
    assert init(tmp_path, "--apply")[0] == 0
    lines = (tmp_path / ".gitignore").read_text().splitlines()
    assert lines[0] == "node_modules/" and lines[-1] == "my-notes/"
    assert lines.index(".quant/state/") < lines.index("# quantwright:end") and lines.count(".quant/state/") == 1


# ---------- counts from the log ----------

def test_the_run_count_is_read_from_the_log_not_a_stored_counter(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / ".quant" / "state").mkdir(parents=True, exist_ok=True)
    (lab / runner.TURN_FILE).write_text(json.dumps({"runs": 99, "since": "2026-01-01T00:00:00Z"}))
    out = facts(qwk(lab, "run", "--", PY, "bt.py", "10")[1])
    assert "· 1 version logged by qwk run since 2026-01-01 00:00 UTC ·" in out


def test_a_repeat_is_a_repeat_even_when_another_run_logs_meanwhile(tmp_path, monkeypatch):
    lab = lab_with_runner(tmp_path)
    qwk(lab, "run", "--", PY, "bt.py", "10")
    real = records.record_hit

    def racing(*a, **k):
        got = real(*a, **k)
        graph.append(lab, "version", {"by": "qwk record", "kind": "version", "study": "default", "label": "other"})
        return got
    monkeypatch.setattr(records, "record_hit", racing)
    assert "same command and same figures as logged run" in facts(qwk(lab, "run", "--", PY, "bt.py", "10")[1])
