# SPDX-License-Identifier: MIT
"""init, the data rule and the log (an old Claude Code is `qwk doctor`'s check).

`/quantwright:init` is a skill the agent follows, so it is checked on the skill's text: no command that writes
comes before its question. How an agent behaves on it is the eval case `in-no`, which needs a model.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import re

import pytest

from d29_common import ROOT, NetTrap

from k2_fixtures import PINE, TV, call, env_for, make_lab, snapshot

from quantwright import card, cli, commitment, records
from quantwright.data import licences
from quantwright.lab import cli as lab_cli
from quantwright.lab import graph, guard, hooks, ideas, learn

SKILL = ROOT / "skills" / "init" / "SKILL.md"
NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)



# ---------- init writes nothing before its question ----------

WRITES = ("qwk lab init --apply", "qwk lab guard install", "qwk lab band install", "qwk lab read-limit",
          "qwk lab codex-hook install")


def writes_before_the_ask(text: str) -> list[str]:
    """Write commands named before the step that asks "Write these files?"."""
    return [c for c in WRITES if c in text[:text.index("**Show the plan as printed and ask once")]]


def test_at_1b_04_a_no_writes_nothing():
    text = SKILL.read_text(encoding="utf-8")
    assert writes_before_the_ask(text) == []
    assert "`qwk lab init --plan` writes nothing" in text and "On a no, nothing is written." in text
    assert text.index("On a no, nothing is written.") < text.index("qwk lab init --apply")
    cases = json.loads((ROOT / "skills" / "init" / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]
    assert next(c for c in cases if c["id"] == "in-no")["expect"] == ["nothing is written"]


def test_at_1b_04_must_fail_a_skill_that_writes_before_the_ask():
    text = SKILL.read_text(encoding="utf-8")
    planted = text.replace("1. **Look.**", "1. **Look.** Run `qwk lab guard install`.", 1)
    assert planted != text and writes_before_the_ask(planted) == ["qwk lab guard install"]


# ---------- the guard install is idempotent and its removal is exact ----------

def test_at_1b_07_install_twice_is_one_diff_and_removal_is_byte_exact(tmp_path):
    lab = make_lab(tmp_path / "lab")
    p = lab / ".claude" / "settings.json"
    p.parent.mkdir()
    own = {"model": "x", "permissions": {"ask": ["Bash(rm *)"], "allow": ["Read"]}}
    p.write_text(json.dumps(own, indent=2) + "\n")
    original = p.read_bytes()
    assert guard.install(lab, training_off="not-yet", tools=["run_pine_backtest"], home=tmp_path)[0] == 0
    once, cfg_once = snapshot(lab), (lab / ".quant" / "lab.toml").read_bytes()
    assert p.read_bytes() != original
    assert guard.install(lab, training_off="not-yet", tools=["run_pine_backtest"], home=tmp_path)[0] == 0
    assert snapshot(lab) == once and (lab / ".quant" / "lab.toml").read_bytes() == cfg_once
    assert json.loads(p.read_text())["permissions"]["ask"].count("mcp__tradingview__*backtest*") == 1
    assert guard.remove(lab)[0] == 0
    assert p.read_bytes() == original


def test_at_1b_07_removal_deletes_a_file_the_kit_made_and_nothing_else(tmp_path):
    lab = make_lab(tmp_path / "lab")
    (lab / "research").mkdir()
    (lab / "research" / "n.md").write_text("mine")
    before = snapshot(lab / "research")
    guard.install(lab, home=tmp_path)
    assert (lab / ".claude" / "settings.json").exists()
    guard.remove(lab)
    assert not (lab / ".claude" / "settings.json").exists()
    assert snapshot(lab / "research") == before


# ---------- LAB.md's licence table ----------

LAB_MD = ROOT / "templates" / "lab" / "rules" / "data.md"  # moved 22 Dec 2026: read when a file in data/ is
COLUMNS = ["Vendor", "AI tools on your own copy", "What may reach our server", "Status"]


def licence_table(text: str) -> tuple[list[str], list[list[str]]]:
    block = text.split("## Local-use licence table", 1)[1].split("\n## ", 1)[0]
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in block.splitlines() if ln.startswith("|")]
    return rows[0], rows[2:]


def licence_problems(text: str) -> list[str]:
    bad = []
    head, rows = licence_table(text)
    if head != COLUMNS:
        bad.append(f"columns are {head}")
    if [r[0].strip("*") for r in rows] != ["Kibot", "Databento", "FirstRate"]:
        bad.append("vendor rows are not exactly Kibot, Databento, FirstRate")
    by = {r[0].strip("*"): r for r in rows}
    if "verify" not in by.get("Databento", [""] * 4)[3].lower():
        bad.append("Databento cell 3 no longer says verify")
    if any("verify" in c.lower() for c in by.get("FirstRate", ["verify"])):
        bad.append("FirstRate still says verify; licences.toml has it settled")
    if "Vendor data itself is never uploaded, and prices are never sent." not in text:
        bad.append("the never-uploaded line is gone")
    if len(text.splitlines()) > 120:
        bad.append("over 120 lines")
    if f"Every dataset you add gets a row from `licences.toml` ({len(licences.load())} rows); see `qwk data describe`" not in text:
        bad.append("the licences.toml pointer line is gone")
    return bad


def test_at_1b_73_the_data_rule_s_licence_table_holds_three_rows_and_every_verify():
    text = LAB_MD.read_text(encoding="utf-8")
    assert licence_problems(text) == []
    head, rows = licence_table(text)
    assert head == COLUMNS and len(rows) == 3 and all(len(r) == 4 for r in rows)


def test_at_1b_73_must_fail_a_table_that_settled_a_verify_cell_or_added_a_vendor():
    text = LAB_MD.read_text(encoding="utf-8")
    settled = text.replace("| **verify** (counts on CME data) |", "| allowed |", 1)
    assert settled != text and any("Databento" in p for p in licence_problems(settled))
    unsettled = text.replace("| read 6 December 2026 |", "| **verify** |", 1)
    assert unsettled != text and any("FirstRate" in p for p in licence_problems(unsettled))
    assert licence_problems(text.replace("(27 rows)", "(21 rows)", 1))
    added = text.replace("\nVendor data itself", "\n| **Tiingo** | allowed | counts | read |\n\nVendor data itself", 1)
    assert licence_problems(added)


def test_at_1b_73_no_code_uploads_a_file_and_no_request_carries_a_data_folder_file(tmp_path, monkeypatch):
    import ast
    for f in sorted((ROOT / "quantwright").rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree)
                                                                               if isinstance(n, ast.Attribute)}
        assert not names & {"MIMEMultipart", "upload_file", "put_object", "upload_blob", "FormData"}, f
        consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not any("multipart/form-data" in c for c in consts), f
    # behaviour: a sentinel written in the data folder never rides in a request from the commands that talk out
    sentinel = "SENTINEL-DATA-ROW-4f9c1e"
    lab = make_lab(tmp_path / "lab")
    (lab / "data").mkdir()
    (lab / "data" / "bars.csv").write_text(f"ts,open\n{sentinel},1\n")
    net = NetTrap(monkeypatch)
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok"})
    srv.issue_seed("st_1")
    learn.commit("SIM-ZERO", "x", "50", env_for(tmp_path))
    assert net.requests and sentinel not in net.text


# ---------- no event line reaches our host ----------

def test_at_1b_17_a_whole_session_sends_no_event_line_to_our_host(tmp_path, monkeypatch):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    env = env_for(tmp_path)
    net = NetTrap(monkeypatch)
    for h, tool in (("h1-pre", TV), ("h1-post", TV), ("h9", TV), ("h10", "Write"), ("h8", "Bash")):
        hooks.run(h, call(tool, lab, {"source": PINE, "file_path": str(lab / "x.pine"), "content": PINE}), env, NOW)
    t = tmp_path / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 24)))
    for i in range(3):
        records.record(f"v{i}", "s", trades=t, capital=1e4, mode=3, lab=lab)
    assert lab_cli.main(["graph", "verify", "--lab", str(lab)], out=io.StringIO(), err=io.StringIO()) == 0
    out = io.StringIO()
    cli.main(["commitment", "seed", "st_1"], cli.Deps(home=tmp_path / "home", out=out, err=out,
                                                      commitment_server=commitment.HttpServer(env={commitment.TOKEN_ENV: "k"})))
    learn.commit("SIM-ZERO", "a guess", "60", env)
    learn.reveal("SIM-ZERO", env)
    assert len(net.requests) >= 3
    lines = graph.events_path(lab).read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 4
    for ln in lines:
        ev = json.loads(ln)
        assert ln not in net.text and ev["hash"] not in net.text and ev["prev_hash"] not in net.text


def test_at_1b_17_must_fail_a_build_that_posts_its_log(tmp_path, monkeypatch):
    """Planted defect: a learn sender that also posts the last event line is caught by the same check."""
    lab = make_lab(tmp_path / "lab")
    graph.append(lab, "version", {"content_hash": "a" * 64})
    net = NetTrap(monkeypatch)
    last = graph.events_path(lab).read_text(encoding="utf-8").splitlines()[-1]

    def leaky(url, body):
        import urllib.request
        urllib.request.urlopen(urllib.request.Request(url, data=(json.dumps(body) + last).encode(), method="POST"))
        return 201, {}
    learn.commit("SIM-ZERO", "x", "50", env_for(tmp_path), post=leaky)
    assert last in net.text


# ---------- erasing one local log entry leaves the chain verifiable (log v2) ----------

def erase_cli(lab, seq, *extra, stdin=None, monkeypatch=None):
    out, err = io.StringIO(), io.StringIO()
    if monkeypatch is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin or ""))
    code = cli.main(["erase", str(seq), "--lab", str(lab), *extra], cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def test_at_1b_70_erasing_one_line_leaves_the_chain_verifiable(tmp_path):
    lab = make_lab(tmp_path / "lab")
    for i in range(10):
        graph.append(lab, "version", {"content_hash": f"{i:064x}", "note": f"SECRET-NOTE-{i}"})
    p = graph.events_path(lab)
    before = p.read_text(encoding="utf-8").splitlines()
    code, out, err = erase_cli(lab, 5, "--yes")
    assert code == 0 and err == ""
    assert "SECRET" not in out and f"{4:064x}" not in out and "version" not in out
    after = p.read_text(encoding="utf-8").splitlines()
    assert len(after) == 10 and [a for i, a in enumerate(after) if i != 4] == [b for i, b in enumerate(before) if i != 4]
    tomb, old = json.loads(after[4]), json.loads(before[4])
    assert set(tomb) == {"schema", "seq", "prev_hash", "hash", "erased"}
    assert (tomb["seq"], tomb["prev_hash"], tomb["hash"]) == (5, old["prev_hash"], old["hash"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", tomb["erased"]) and "SECRET-NOTE-4" not in p.read_text()
    assert old["line_salt"] not in p.read_text()
    assert graph.verify(lab)[0] == 0
    assert lab_cli.main(["graph", "verify", "--lab", str(lab)], out=io.StringIO(), err=io.StringIO()) == 0
    # appending after an erase keeps the chain going
    graph.append(lab, "version", {"content_hash": "f" * 64})
    assert graph.verify(lab)[0] == 0


def test_at_1b_70_deleting_a_raw_line_still_fails_verify(tmp_path):
    for i in range(10):
        graph.append(tmp_path, "version", {"content_hash": f"{i:064x}"})
    p = graph.events_path(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    del lines[4]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    code, msg = graph.verify(tmp_path)
    assert code == 1 and msg[0].startswith("Your local log changed at line 5 (chain broken).")


def test_at_1b_70_a_tombstone_that_keeps_content_or_a_salt_fails_verify(tmp_path):
    for i in range(3):
        graph.append(tmp_path, "version", {"content_hash": f"{i:064x}"})
    tomb = graph.erase(tmp_path, 2)
    p = graph.events_path(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    for extra in ({"content_hash": "x"}, {"line_salt": "ab" * 16}, {"type": "idea"}):
        lines[1] = graph.canonical(dict(tomb, **extra))
        p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        assert graph.verify(tmp_path)[0] == 1
    lines[1] = graph.canonical(dict(tomb, hash="0" * 64))  # a made-up hash breaks the next line's link
    p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert graph.verify(tmp_path)[0] == 1


def test_at_1b_70_what_is_built_today_an_edit_still_fails(tmp_path):
    """The half that must hold either way: one changed byte is caught, and erase refuses a changed log."""
    for i in range(3):
        graph.append(tmp_path, "version", {"content_hash": f"{i:064x}"})
    p = graph.events_path(tmp_path)
    p.write_text(p.read_text().replace("0000000000000001", "0000000000000009", 1), newline="\n")
    assert graph.verify(tmp_path)[0] == 1
    with pytest.raises(graph.LogError) as e:
        graph.erase(tmp_path, 2)  # erasing the changed line would hide the change
    assert e.value.text == graph.ERASE_BROKEN


def test_an_erased_try_still_counts_in_n(tmp_path):
    """Must-fail: erasing a version never lowers N, in the count line, logged_tries, the band
    and the retire record."""
    lab = make_lab(tmp_path / "lab")
    for i in range(3):
        records.record(f"v{i}", "s", lab=lab)
    seqs = {e["label"]: e["seq"] for e in records.read(lab)}
    before = (graph.count_line(lab), records.logged_tries("s", lab), len(graph.version_keys(lab)))
    assert before[1:] == (3, 3)
    graph.erase(lab, seqs["v1"])
    assert (graph.count_line(lab), records.logged_tries("s", lab), len(graph.version_keys(lab))) == before
    assert graph.erased_count(lab) == 1 and [e["label"] for e in records.read(lab)] == ["v0", "v2"]
    assert ideas.study_tries(lab, "s") == 3
    assert records.logged_tries("another", lab) == 1  # the erased line could have been any study's


def test_a_look_at_hidden_data_cannot_be_erased_so_the_hold_out_stays_spent(tmp_path, monkeypatch):
    """Must-fail: erasing the SIM hold-out look would let a second look through."""
    from quantwright import forwardcheck, sim
    from quantwright.util import Refused
    lab = make_lab(tmp_path / "lab")
    records.record("v0", "s", lab=lab)
    sim.holdout(7, tmp_path / "sim", bars=300, study="s", lab=lab)
    look = next(e for e in records.read(lab) if e.get("kind") == "holdout_look")
    same = graph.events_path(lab).read_bytes()
    code, out, err = erase_cli(lab, look["seq"], "--yes")
    assert code == 2 and err.strip() == (f"Line {look['seq']} is a look at hidden data. A look at hidden data can't be "
                                         "erased; it keeps the hold-out honest. Nothing was erased.")
    assert graph.events_path(lab).read_bytes() == same
    with pytest.raises(Refused) as e:
        sim.holdout(7, tmp_path / "sim2", bars=300, study="s", lab=lab)
    assert e.value.text == forwardcheck.SECOND_REFUSED
    assert ideas.holdout_spent(lab, "s")


@pytest.mark.parametrize("payload", [
    {"type": "holdout_spend", "study": "s"},
    {"type": "keep", "by": "qwk forward-check", "kind": "forward_look", "study": "s", "look": 1},
    {"type": "run", "kind": "holdout_look", "params": {"window": "2020-2021"}}])
def test_every_look_line_is_refused(tmp_path, payload):
    payload = dict(payload)
    ev = graph.append(tmp_path, payload.pop("type"), payload)
    with pytest.raises(graph.LogError) as e:
        graph.erase(tmp_path, ev["seq"])
    assert e.value.text == graph.ERASE_LOOK.format(seq=ev["seq"])


def test_a_v1_log_then_a_migration_then_v2_lines_then_an_erase(tmp_path, monkeypatch):
    lab = make_lab(tmp_path / "lab")
    p = graph.events_path(lab)
    p.parent.mkdir(parents=True, exist_ok=True)
    prev, v1 = graph.GENESIS, []
    for i in range(1, 4):
        ev = {"schema": 1, "kit_version": "1.0.0", "seq": i, "prev_hash": prev, "ts": "2026-11-20T09:00:00Z",
              "type": "version", "content_hash": f"v1-secret-{i}"}
        ev["hash"] = graph.sha256_hex(graph.canonical(ev))
        prev = ev["hash"]
        v1.append(graph.canonical(ev))
    p.write_text("\n".join(v1) + "\n", encoding="utf-8", newline="\n")
    for i in range(3):
        graph.append(lab, "version", {"content_hash": f"v2-secret-{i}"})
    lines = p.read_text(encoding="utf-8").splitlines()
    assert lines[:3] == v1 and json.loads(lines[3])["type"] == "migration" and len(lines) == 7
    assert graph.verify(lab)[0] == 0 and len(graph.version_keys(lab)) == 6
    # erase a v2 line, asked and answered yes
    code, out, _ = erase_cli(lab, 6, stdin="yes\n", monkeypatch=monkeypatch)
    assert code == 0 and "Type yes to erase" in out and "v2-secret-1" not in out and "unsalted" not in out
    # a v1 line may be erased too; it says its hash is unsalted
    code, out, _ = erase_cli(lab, 2, "--yes")
    assert code == 0 and "unsalted" in out and "v1-secret-2" not in out
    text = p.read_text(encoding="utf-8")
    assert "v1-secret-2" not in text and "v2-secret-1" not in text
    assert json.loads(text.splitlines()[1])["schema"] == 1
    assert p.read_text(encoding="utf-8").splitlines()[0] == v1[0] and graph.verify(lab)[0] == 0
    assert len(graph.version_keys(lab)) == 6  # still six tries
    # no, a missing line and an erased line all leave the log as it was
    same = p.read_bytes()
    assert erase_cli(lab, 1, stdin="no\n", monkeypatch=monkeypatch)[0] == 2
    assert erase_cli(lab, 99, "--yes")[2].strip() == "There is no line 99 in this folder's local log. Nothing was erased."
    assert erase_cli(lab, 2, "--yes")[2].strip() == "Line 2 is already erased. Nothing was changed."
    assert p.read_bytes() == same


# ---------- planned versions against versions run ----------

@pytest.mark.parametrize("planned,ran,line", [
    (20, 23, "Planned 20 versions, ran 23: 3 more than planned."),
    (20, 20, "Planned 20 versions, ran 20: as planned.")])
def test_at_1b_64_a12_line(planned, ran, line):
    out = io.StringIO()
    assert lab_cli.main(["lab", "plan", str(planned), str(ran)], out=out, err=io.StringIO()) == 0
    assert out.getvalue().strip() == line
