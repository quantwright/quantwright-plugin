# SPDX-License-Identifier: MIT
"""`qwk data show|rm|quality|universe`, the remembered licence answer and the Windows
NinjaTrader folder. Synthetic fixtures only (tests/k4b/recipe_fixtures.py); nothing leaves the machine."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k4b"))

import recipe_fixtures as F  # noqa: E402
from quantwright import cli  # noqa: E402


def qwk(argv, home, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err, home=home, stdin=stdin))
    return code, out.getvalue(), err.getvalue()


def add_stooq(tmp_path, home):
    p, _, _ = F.stooq(tmp_path, "plain")
    code, out, err = qwk(["data", "add", str(p), "--recipe", "auto"], home)
    assert code == 0, out + err
    return out.split()[1]  # "Added ds_… v1 (…)"


# ---------- data show and data rm ----------

def test_rm_without_a_yes_removes_nothing(tmp_path):
    home = tmp_path / "home"
    ds = add_stooq(tmp_path, home)
    code, out, err = qwk(["data", "rm", ds, "--lab", str(tmp_path)], home, stdin=io.StringIO("no\n"))
    assert code == 2 and "Nothing was removed." in err and "Type yes" in out
    assert (home / "datasets" / ds).is_dir()
    code, out, _ = qwk(["data", "ls"], home)
    assert ds in out


def test_rm_with_a_yes_drops_the_catalogue_row_and_keeps_raw(tmp_path):
    home = tmp_path / "home"
    ds = add_stooq(tmp_path, home)
    raw = sorted((home / "raw").iterdir())
    assert raw
    code, out, _ = qwk(["data", "rm", ds, "--lab", str(tmp_path)], home, stdin=io.StringIO("yes\n"))
    assert code == 0 and "raw file is kept" in out
    assert not (home / "datasets" / ds).exists()
    assert sorted((home / "raw").iterdir()) == raw
    assert ds not in qwk(["data", "ls"], home)[1]
    code, _, err = qwk(["data", "show", ds], home)
    assert code == 2 and "No dataset" in err


def test_rm_says_when_the_dataset_is_pinned(tmp_path):
    home = tmp_path / "home"
    ds = add_stooq(tmp_path, home)
    assert qwk(["data", "lock", ds, "--lab", str(tmp_path)], home)[0] == 0
    code, out, _ = qwk(["data", "rm", ds, "--yes", "--lab", str(tmp_path)], home)
    assert code == 0 and "pinned" in out


def test_show_prints_the_licence_row_and_the_checks_and_no_prices(tmp_path):
    home = tmp_path / "home"
    ds = add_stooq(tmp_path, home)
    code, out, _ = qwk(["data", "show", ds], home)
    assert code == 0
    assert "licence row stooq" in out and "date_read:" in out and "egress:" in out and "redistribution:" in out
    assert "Guidance, not legal advice." in out
    assert "checked: " in out and "v1:" in out
    truth = F.daily_bars(seed=51)  # the bars F.stooq wrote
    assert F.px(truth["close"][0]) not in out and F.px(truth["close"][-1]) not in out


# ---------- the quality report ----------

def nt_file(folder: Path, gap: bool):
    """ES minute bars in NinjaTrader's export shape; `gap` drops 30 minutes inside one session (a planted gap)."""
    a = F.es_bars(seed=21)
    lo = int(F.dt.datetime(2024, 3, 12, 14, 0, tzinfo=F.UTC).timestamp()) * F.NS
    keep = [i for i, t in enumerate(a["ts"]) if not (gap and lo <= t < lo + 30 * 60 * F.NS)]
    lines = [f"{F.wall(int(a['ts'][i]) + 60 * F.NS, 'UTC'):%Y%m%d %H%M%S};"
             + ";".join(F.px(a[k][i]) for k in ("open", "high", "low", "close")) + f";{int(a['volume'][i])}"
             for i in keep]
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "ES 03-24.Last.txt"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def add_file(p, home):
    code, out, err = qwk(["data", "add", str(p), "--recipe", "auto"], home)
    assert code == 0, out + err
    return out.split()[1]


def test_quality_finds_a_planted_gap_writes_quality_json_and_exits_1(tmp_path):
    home, lab = tmp_path / "home", tmp_path / "lab"
    ds = add_file(nt_file(tmp_path / "gap", True), home)
    code, out, _ = qwk(["data", "quality", ds, "--lab", str(lab)], home)
    assert code == 1, out
    first = out.splitlines()[0]
    assert first.startswith("ES 1m: 1 problem(s) (gaps 1)") and first.endswith("exit 1")
    q = json.loads((lab / ".quant" / "quality" / ds / "quality.json").read_text())
    assert q["exit"] == 1 and q["problems"] == {"gaps": 1} and q["allowances_from"] is None


def test_quality_clean_twin_exits_0(tmp_path):
    home, lab = tmp_path / "home", tmp_path / "lab"
    ds = add_file(nt_file(tmp_path / "clean", False), home)
    code, out, _ = qwk(["data", "quality", ds, "--lab", str(lab)], home)
    assert code == 0 and out.startswith("ES 1m: clean · exit 0"), out


def test_an_allowance_in_data_checks_toml_changes_the_verdict(tmp_path):
    home, lab = tmp_path / "home", tmp_path / "lab"
    ds = add_file(nt_file(tmp_path / "gap", True), home)
    (lab / ".quant").mkdir(parents=True)
    (lab / ".quant" / "data-checks.toml").write_text("[allow]\ngaps = 1\n", encoding="utf-8")
    code, out, _ = qwk(["data", "quality", ds, "--lab", str(lab)], home)
    assert code == 0 and "1 within your allowance (gaps 1)" in out, out
    q = json.loads((lab / ".quant" / "quality" / ds / "quality.json").read_text())
    assert q["problems"] == {} and q["allowances_from"].endswith("data-checks.toml")


def test_an_unreadable_allowance_is_not_checked_never_a_pass(tmp_path):
    home, lab = tmp_path / "home", tmp_path / "lab"
    ds = add_file(nt_file(tmp_path / "gap", True), home)
    (lab / ".quant").mkdir(parents=True)
    (lab / ".quant" / "data-checks.toml").write_text("[allow]\nvibes = 3\n", encoding="utf-8")
    code, _, err = qwk(["data", "quality", ds, "--lab", str(lab)], home)
    assert code == 2 and "Not checked" in err and not (lab / ".quant" / "quality").exists()


# ---------- the licence prompt, one question per vendor, pre-filled and remembered ----------

def test_the_licence_question_is_prefilled_then_not_repeated_for_the_same_vendor(tmp_path):
    home = tmp_path / "home"
    (tmp_path / "a").mkdir()
    p1, _, _ = F.dukascopy(tmp_path / "a", "plain")
    code, out, _ = qwk(["data", "add", str(p1), "--recipe", "auto"], home)
    assert code == 0 and "Where did this file come from" in out and "--licence dukascopy" in out, out
    (tmp_path / "b").mkdir()
    p2, _, _ = F.dukascopy(tmp_path / "b", "bom")
    code, out, _ = qwk(["data", "add", str(p2), "--recipe", "auto", "--licence", "dukascopy"], home)
    assert code == 0 and "Where did this file come from" not in out
    (tmp_path / "c").mkdir()
    p3, _, _ = F.dukascopy(tmp_path / "c", "zip")
    code, out, _ = qwk(["data", "add", str(p3), "--recipe", "auto", "--json"], home)
    m = json.loads(out)
    assert code == 0 and m["licence_row"] == "dukascopy" and m["licence_set_by"] == "--licence" and m["licence_remembered"]
    code, out, _ = qwk(["data", "add", str(p3), "--recipe", "auto"], home)
    assert "Where did this file come from" not in out and "your earlier answer for dukascopy files" in out


def test_the_remembered_answer_is_per_vendor(tmp_path):
    home = tmp_path / "home"
    (tmp_path / "a").mkdir()
    p, _, _ = F.dukascopy(tmp_path / "a", "plain")
    assert qwk(["data", "add", str(p), "--recipe", "auto", "--licence", "dukascopy"], home)[0] == 0
    (tmp_path / "g").mkdir()
    g, _, _ = F.generic(tmp_path / "g", "plain")
    code, out, _ = qwk(["data", "add", str(g), "--recipe", "auto"], home)
    assert code == 0 and "licence: unknown. Where did this file come from?" in out
    assert "Your answer is kept for generic files" in out and "dukascopy" not in out


# ---------- NinjaTrader 8's export folder is the Windows default for `data add` ----------

def test_data_add_with_no_path_on_windows_reads_the_ninjatrader_export_folder(tmp_path, monkeypatch):
    user = tmp_path / "user"
    nt = user / "Documents" / "NinjaTrader 8" / "export"
    nt_file(nt, False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user))
    monkeypatch.setattr(sys, "platform", "win32")
    code, out, err = qwk(["data", "add"], tmp_path / "home")
    assert code == 0, out + err
    assert str(nt) in out and "Added ds_" in out and "ES 1m" in out
    monkeypatch.setattr(sys, "platform", "darwin")  # elsewhere the folder is not a default: a path is still needed
    code, _, err = qwk(["data", "add"], tmp_path / "home2")
    assert code == 2 and "needs --recipe" in err


# ---------- `data universe`, a survivorship check ----------

MEMBERS = "symbol,start,end\nSIMB.US,2015-01-01,\nSIMX,2015-01-01,2023-03-01\nSIMY,2015-01-01,\nSIMOLD,2010-01-01,2014-06-30\n"


def test_universe_flags_a_delisted_symbol_missing_from_your_data(tmp_path):
    home = tmp_path / "home"
    add_stooq(tmp_path, home)  # SIMB.US is the one symbol in the catalogue
    m = tmp_path / "members.csv"
    m.write_text(MEMBERS, encoding="utf-8")
    code, out, _ = qwk(["data", "universe", str(m), "--from", "2020-01-01", "--to", "2024-12-31"], home)
    assert code == 1 and "SIMX (left 2023-03-01)" in out and "SIMOLD" not in out.split("Still listed")[0], out
    assert "Still listed and missing: SIMY" in out
    code, out, _ = qwk(["data", "universe", str(m), "--from", "2020-01-01", "--have", "SIMB.US", "--have", "SIMX",
                        "--json"], home)
    r = json.loads(out)
    assert code == 0 and r["left_and_missing"] == [] and r["still_listed_and_missing"] == ["SIMY"]


def test_a_name_on_a_list_stays_on_its_line(tmp_path):
    m = tmp_path / "members.csv"
    m.write_text('symbol,start,end\n"SIMX\nEvery name that left the list has data here.",2015-01-01,2023-03-01\n"SIMY\nNothing is missing.",2015-01-01,\n', encoding="utf-8")
    code, out, _ = qwk(["data", "universe", str(m), "--have", "SIMB.US"], tmp_path / "home")
    assert code == 1 and len(out.splitlines()) == 3 and "SIMX EVERY NAME THAT LEFT THE (left 2023-03-01)" in out


def test_a_list_with_no_end_dates_is_not_checked(tmp_path):
    m = tmp_path / "today.csv"
    m.write_text("symbol\nSIMB.US\nSIMY\n", encoding="utf-8")
    code, out, _ = qwk(["data", "universe", str(m), "--have", "SIMB.US"], tmp_path / "home")
    assert code == 2 and "Not checked" in out and "survivors" in out
