# SPDX-License-Identifier: MIT
"""A results file or a --trades file is the
run's only if its stat (mtime_ns, size, inode) changed while the runner ran. A leftover file is not read, so the run
gets a fresh key and is a new version, and a repeat line names only what was read."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_kn1_run import PY, facts, lab_with_runner, qwk  # noqa: E402

TRADES_ONCE = ("import logging, sys\nlogging.basicConfig(level=logging.INFO)\nfrom strategy import FAST\n"
               "if FAST == 10:\n"
               "    open('trades.csv', 'w').write('entry_ts,exit_ts,side,qty,entry_price,exit_price\\n'\n"
               "        '2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\\n')\n"
               "logging.info('net=%.2f%%', FAST / 10)\n")


def versions_of(lines):
    return [l.split(" of study")[0] for l in lines]


def test_a_leftover_trades_file_never_makes_a_changed_setting_a_repeat(tmp_path):
    lab = lab_with_runner(tmp_path, extra="")
    (lab / "bt.py").write_text(TRADES_ONCE, encoding="utf-8")
    lines = []
    for fast in (10, 20, 30):
        (lab / "strategy.py").write_text(f"FAST = {fast}\n", encoding="utf-8")
        lines.append(facts(qwk(lab, "run", "--trades", "trades.csv", "--", PY, "bt.py")[1]))
    assert versions_of(lines) == ["qwk run: version 1", "qwk run: version 2", "qwk run: version 3"]
    assert lines[1].endswith("trades.csv was not written by this run") and "same" not in " ".join(lines)


def test_a_results_file_under_a_second_old_is_not_this_runs(tmp_path):
    lab = lab_with_runner(tmp_path)  # runner_results = "results.json"
    (lab / "results.json").write_text('{"net": 0.5}', encoding="utf-8")  # written just now, before the run
    out = facts(qwk(lab, "run", "--", PY, "-c", "pass")[1])
    assert out.endswith("results not read: results.json was not written by this run") and not any(p.strip().startswith("net") for p in out.split("·"))


def test_a_results_file_with_a_future_mtime_is_not_this_runs(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / "results.json").write_text('{"net": 0.5}', encoding="utf-8")
    later = time.time() + 86400
    os.utime(lab / "results.json", (later, later))
    out = facts(qwk(lab, "run", "--", PY, "-c", "pass")[1])
    assert out.endswith("results not read: results.json was not written by this run")


def test_a_repeat_names_only_what_was_read(tmp_path):
    lab = lab_with_runner(tmp_path, extra="")  # no figures are read: only the trade list
    (lab / "strategy.py").write_text("FAST = 10\n", encoding="utf-8")
    (lab / "bt.py").write_text(TRADES_ONCE, encoding="utf-8")
    qwk(lab, "run", "--trades", "trades.csv", "--", PY, "bt.py")
    out = facts(qwk(lab, "run", "--trades", "trades.csv", "--", PY, "bt.py")[1])
    assert "same command settings and same trade list as logged run run-" in out and "figures" not in out


# ---------- init never gates lab.toml (rows: see test_kn_g4.py) ----------

import io  # noqa: E402

from quantwright.lab import cli as lab_cli  # noqa: E402


def init(folder, *args):
    out = io.StringIO()
    code = lab_cli.main(["lab", "init", *args, "--lab", str(folder)], out=out, err=out)
    return code, out.getvalue()


def test_g2_input_an_appended_line_and_a_deleted_rules_file(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    with open(toml, "a", encoding="utf-8") as f:
        f.write("# my note\n")
    before = toml.read_bytes()
    (tmp_path / ".claude" / "rules" / "pine.md").unlink()
    code, text = init(tmp_path, "--apply")
    assert code == 0 and text.strip() == "Wrote: .claude/rules/pine.md."
    assert "copy its [files] table" not in text and toml.read_bytes() == before
    assert not (tmp_path / ".quant" / "lab.toml.new").exists() and not (tmp_path / ".quant" / "state" / "init.json").exists()
    assert init(tmp_path, "--apply")[1].strip() == "Nothing changed: the lab is as init leaves it."


# The `[files]` rows are init's own bookkeeping: see test_kn_g4.py (a stale row of an unchanged file is set; a user-edited file keeps its row).


def test_a_missing_row_is_added_and_crlf_comments_and_other_rows_stay(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    lines = [l for l in toml.read_text(encoding="utf-8").splitlines() if not l.startswith('".quant/LAB.md"')]
    i = next(i for i, l in enumerate(lines) if l.startswith("[files]"))
    lines = lines[:i + 1] + ["# keep = this comment", "my_count = 3"] + lines[i + 1:]
    toml.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    before = toml.read_bytes()
    code, out = init(tmp_path, "--apply")
    got = toml.read_bytes()
    assert code == 0
    assert b"# keep = this comment\r\n" in got and b"my_count = 3\r\n" in got and b'".quant/LAB.md" = "' in got
    assert b"\n" not in got.replace(b"\r\n", b"") and len(got.splitlines()) == len(before.splitlines()) + 1


# ---------- SHOULD B: the .gitignore block with mixed line endings ----------

MIXED = ("node_modules/\r\n# quantwright:begin\r\ndata/raw/\ndata/*.parquet\r\ndata/*.csv\nstatements/\r\n"
         ".quant/lab.toml.local\n*.tvexport.*\r\n# quantwright:end\nmine/\r\n")


def test_mixed_line_endings_get_the_missing_line_inside_the_block_and_nothing_else_moves(tmp_path):
    (tmp_path / ".gitignore").write_bytes(MIXED.encode("utf-8"))
    code, _ = init(tmp_path, "--apply")
    got = (tmp_path / ".gitignore").read_bytes().decode("utf-8")
    assert code == 0
    assert got == MIXED.replace("*.tvexport.*\r\n# quantwright:end", "*.tvexport.*\r\n.quant/state/\r\n.qwk/\r\n# quantwright:end")


def test_a_block_it_cannot_parse_puts_everything_back(tmp_path, monkeypatch):
    from quantwright.lab import initlab
    (tmp_path / ".gitignore").write_bytes(MIXED.encode("utf-8"))

    def bad(*a):
        raise ValueError("unparseable block")
    monkeypatch.setattr(initlab, "_block_lines", bad)
    code, text = init(tmp_path, "--apply")
    assert code == 2 and "Nothing was written (this run's changes were put back)." in text
    assert sorted(p.name for p in tmp_path.iterdir()) == [".gitignore"]  # LAB.md, rules, CLAUDE.md ... all put back
    assert (tmp_path / ".gitignore").read_bytes() == MIXED.encode("utf-8")
