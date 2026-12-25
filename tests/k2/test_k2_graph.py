# SPDX-License-Identifier: MIT
"""The research graph core: what is logged, counted, migrated and left out, and the empty and disk-full states."""
from __future__ import annotations

import errno
import json

import pytest

import quantwright
from quantwright import records
from quantwright.lab import graph, hooks
from quantwright.lab.common import canonical, sha256_hex

from k2_fixtures import make_lab


def test_1000_events_verify_and_one_changed_byte_names_its_line(tmp_path):
    for i in range(1000):
        graph.append(tmp_path, "version", {"content_hash": f"{i:064x}"})
    assert graph.verify(tmp_path)[0] == 0
    p = graph.events_path(tmp_path)
    lines = p.read_bytes().split(b"\n")
    i = lines[499].index(b'"content_hash":"') + len(b'"content_hash":"')
    lines[499] = lines[499][:i] + (b"f" if lines[499][i:i + 1] != b"f" else b"e") + lines[499][i + 1:]
    p.write_bytes(b"\n".join(lines))
    code, msg = graph.verify(tmp_path)
    assert code == 1
    assert msg[0].startswith("Your local log changed at line 500 (hash mismatch). Server count unaffected; your "
                             "local count is shown as 'changed since ")


def test_a_whitespace_byte_is_caught_too(tmp_path):
    graph.append(tmp_path, "version", {"content_hash": "a"})
    p = graph.events_path(tmp_path)
    p.write_text(p.read_text().replace('{"', '{ "', 1), newline="\n")
    assert graph.verify(tmp_path)[0] == 1


def test_every_event_carries_the_schema_fields_and_a_newer_line_is_read_with_a_warning(tmp_path):
    ev = graph.append(tmp_path, "version", {"content_hash": "a"})
    for k in ("schema", "kit_version", "seq", "prev_hash", "ts", "type", "hash"):
        assert k in ev
    assert ev["schema"] == graph.SCHEMA == 2 and len(ev["line_salt"]) == 32
    newer = {"schema": 3, "kit_version": "9.0.0", "seq": 2, "prev_hash": ev["hash"], "ts": ev["ts"],
             "type": "version", "content_hash": "b", "a_field_from_the_future": {"x": 1}, "line_salt": "ab" * 16}
    newer["hash"] = sha256_hex(newer["line_salt"] + canonical({k: v for k, v in newer.items()
                                                               if k not in ("hash", "line_salt")}))
    with open(graph.events_path(tmp_path), "a", newline="\n") as f:
        f.write(canonical(newer) + "\n")
    code, msg = graph.verify(tmp_path)
    assert code == 0 and any("made by a newer kit" in m for m in msg)
    assert len(graph.version_keys(tmp_path)) == 2


def test_count_line_x_is_the_server_header_and_y_the_graph_versions(tmp_path):
    """One count source: record() and the hooks both write the graph, read once."""
    lab = make_lab(tmp_path)
    for i in range(3):
        quantwright.record(f"v{i}", "s", lab=lab)
    quantwright.record("v0", "s", lab=lab)  # the same version again is one version
    graph.append(lab, "version", {"route": "edit", "content_hash": "c" * 64})  # edited, not run: not a try
    st = lab / ".quant" / "state" / "server.json"
    st.parent.mkdir(parents=True)
    st.write_text(json.dumps({"research_state": {"n": 20}}))
    assert graph.count_line(lab) == "N tries: 20 counted on our servers (all time), 3 logged on your machine"
    assert not (lab / ".quant" / "records.jsonl").exists()  # one log, not two
    assert records.logged_tries("s", lab) == 3


def test_a_v1_log_plus_a_migration_verifies_and_old_lines_are_byte_identical(tmp_path):
    """A schema 1 log, then the migration to salted lines; the v1 lines verify as v1."""
    write_v1_log(tmp_path, 5)
    before = graph.events_path(tmp_path).read_bytes()
    graph.migrate(tmp_path, 2, "test")
    after = graph.events_path(tmp_path).read_bytes()
    assert after.startswith(before)
    assert graph.verify(tmp_path)[0] == 0
    mig = graph.read(tmp_path)[-1]
    assert mig["type"] == "migration" and (mig["from_schema"], mig["to_schema"], mig["schema"]) == (1, 2, 2)


def test_a_v1_log_gets_one_migration_line_before_its_first_salted_line(tmp_path):
    """The normal path: the first append to a v1 log migrates it, once."""
    write_v1_log(tmp_path, 3)
    before = graph.events_path(tmp_path).read_bytes()
    graph.append(tmp_path, "version", {"content_hash": "new"})
    graph.append(tmp_path, "version", {"content_hash": "newer"})
    assert graph.events_path(tmp_path).read_bytes().startswith(before)
    assert [(e["type"], e["schema"]) for e in graph.read(tmp_path)] == [("version", 1)] * 3 + [
        ("migration", 2), ("version", 2), ("version", 2)]
    assert graph.verify(tmp_path)[0] == 0 and len(graph.version_keys(tmp_path)) == 5


def write_v1_log(lab, n):
    """n schema 1 lines, written as kit 1.x wrote them (no salt; hash over the canonical JSON)."""
    p = graph.events_path(lab)
    p.parent.mkdir(parents=True, exist_ok=True)
    prev, out = graph.GENESIS, []
    for i in range(1, n + 1):
        ev = {"schema": 1, "kit_version": "1.0.0", "seq": i, "prev_hash": prev, "ts": "2026-11-20T09:00:00Z",
              "type": "version", "content_hash": f"v1-{i}"}
        ev["hash"] = sha256_hex(canonical(ev))
        prev = ev["hash"]
        out.append(canonical(ev))
    p.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def test_kept_tradingview_notes_are_counted_never_shown(tmp_path, monkeypatch):
    """Out of every reader, the count line and the digest; only their number."""
    lab = make_lab(tmp_path)
    graph.append(lab, "keep", {"source": "tradingview", "note": "SECRET-TV-NOTE"})
    graph.append(lab, "version", {"content_hash": "a"})
    assert all("SECRET" not in json.dumps(e) for e in graph.read(lab))
    assert len(graph.version_keys(lab)) == 1
    assert "SECRET" not in graph.count_line(lab)
    code, out, _ = hooks.run("h8", json.dumps({"cwd": str(lab), "source": "startup"}),
                             {"CLAUDE_PLUGIN_DATA": str(tmp_path / "pd")})
    assert "1 kept TradingView note (not shown)" in out and "SECRET" not in out


def test_empty_folder_says_so(tmp_path):
    assert graph.count_line(tmp_path) == graph.EMPTY_TEXT == "No tries logged in this folder yet."
    assert graph.verify(tmp_path) == (0, [graph.EMPTY_TEXT])


def test_disk_full_gives_the_text(tmp_path, monkeypatch):
    real_open = open

    def full(path, mode="r", *a, **k):
        if "a" in mode and str(path).endswith("events.jsonl"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, mode, *a, **k)

    monkeypatch.setattr("builtins.open", full)
    with pytest.raises(graph.LogError) as e:
        graph.append(tmp_path, "version", {"content_hash": "a"})
    assert e.value.text == graph.DISK_FULL


def test_ingest_failure_is_appended_next_time_and_the_digest_says_so(tmp_path):
    lab = make_lab(tmp_path)
    graph.note_ingest_failure(lab, "ValueError")
    assert graph.missed_ingests(lab) == 0  # nothing written to the log by the failing hook
    graph.flush_ingest_failures(lab)
    assert graph.missed_ingests(lab) == 1
    assert graph.verify(lab)[0] == 0


# ---- a shortened log can't be told from one never written ----

SHORTENED = "a shortened or rewritten log can't be told from one never written (self-reported, not a server count)."


def test_kit7_a_log_cut_at_the_end_is_not_called_intact(tmp_path):
    for i in range(10):
        graph.append(tmp_path, "version", {"content_hash": f"{i:064x}"})
    p = graph.events_path(tmp_path)
    p.write_bytes(b"\n".join(p.read_bytes().split(b"\n")[:8]) + b"\n")  # the last two lines dropped
    code, msg = graph.verify(tmp_path)
    assert code == 0 and "intact" not in msg[0]
    assert msg[0] == "No edit found in the 8 lines here; " + SHORTENED


def test_kit7_records_does_not_claim_a_removed_line_is_caught():
    assert "removed" not in records.verify_chain.__doc__


def test_kit3_qwk_verify_names_both_counts(tmp_path):
    import io
    from quantwright import cli
    lab = make_lab(tmp_path)
    quantwright.record("v1", "s", lab=lab)
    graph.append(lab, "version", {"route": "edit", "content_hash": "c" * 64})
    out = io.StringIO()
    assert cli.main(["verify", str(lab)], cli.Deps(out=out, err=io.StringIO())) == 0
    assert out.getvalue() == ("No edit found in the 2 lines here (1 of them written by qwk record); " + SHORTENED + "\n")
