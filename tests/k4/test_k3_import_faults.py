# SPDX-License-Identifier: MIT
"""Imports of a user's own files that went wrong once, one section each."""
from __future__ import annotations

import numpy as np

import k4_fixtures as fx
from quantwright.data import contract, verify


def _daily(n=200, base=5000.0):
    days = np.busday_offset(np.datetime64("2024-01-02"), np.arange(n), roll="forward")
    c = base + np.cumsum(np.tile([1.0, -1.0, 2.0, -2.0], n // 4 + 1)[:n])
    return {"session_date": days, "open": c - 0.25, "high": c + 1.0, "low": c - 1.0, "close": c, "volume": np.full(n, 10.0)}


def _verify(a, folder, **kw):
    kw.setdefault("bar", "1d")
    kw.setdefault("symbol", "ES")
    fx.sidecar(folder, **kw)
    return verify.verify_bars(a, contract.read_sidecar(folder / "dataset.toml"))


# ---- a back-adjusted futures series is never stored as 'unadjusted' ----

def test_B44_a_source_that_says_back_adjusted_is_refused(tmp_path):
    r, _ = _verify(_daily(), tmp_path, source="vendor ES back-adjusted continuous")
    assert not r.ok and "adjusted" in " ".join(r.refusals) and "DATA-CONTRACT" in " ".join(r.refusals)


def test_B44_a_continuous_ticker_symbol_is_refused(tmp_path):
    for sym in ("ES.c.0", "ES1!"):
        r, _ = _verify(_daily(), tmp_path, symbol=sym)
        assert not r.ok, sym


def test_B44_a_long_bare_root_futures_file_with_no_roll_table_is_refused(tmp_path):
    """200 trading days of 'ES' is a stitched series: it needs continuous = true and its roll table (unadjusted)."""
    r, _ = _verify(_daily(200), tmp_path)
    assert not r.ok and "continuous" in " ".join(r.refusals)


def test_B44_one_contract_and_a_short_file_are_not_refused(tmp_path):
    r, _ = _verify(_daily(200), tmp_path, symbol="ESZ4")
    assert r.ok, r.refusals
    r, _ = _verify(_daily(40), tmp_path)
    assert r.ok, r.refusals


# ---- a missing stretch is reported; a partial import is marked partial; the refusal reasons say what happened ----

import io
import runpy

from quantwright import cli
from quantwright.data import convert


def _with_gap(n=60, drop=slice(20, 32)):
    a = _daily(n)
    keep = np.ones(n, dtype=bool)
    keep[drop] = False
    return {k: v[keep] for k, v in a.items()}


def test_B47_a_missing_stretch_is_reported_and_the_dataset_is_partial(tmp_path):
    r, _ = _verify(_with_gap(), tmp_path, symbol="SIMSTOCK", venue="XNYS")
    assert r.ok
    assert r.derived["coverage"] == "partial"
    assert any("gap" in w and "2024-01-" in w for w in r.warnings), r.warnings


def test_B47_a_full_series_is_complete_and_says_nothing_about_gaps(tmp_path):
    r, _ = _verify(_daily(60), tmp_path, symbol="SIMSTOCK", venue="XNYS")
    assert r.derived["coverage"] == "complete" and not any("gap" in w for w in r.warnings)


def test_B47_describe_says_partial_for_a_dataset_with_a_gap(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    fx.write_bars(_with_gap(), folder, fmt="parquet")
    fx.sidecar(folder, bar="1d", symbol="SIMSTOCK", venue="XNYS")
    m = convert.add(recipe="contract", out_dir=folder, home=tmp_path / "home")
    assert m["coverage"] == "partial"
    out = io.StringIO()
    cli.main(["data", "describe", m["ds_id"]], cli.Deps(home=tmp_path / "home", out=out, err=out))
    assert "coverage: partial" in out.getvalue()


def test_B47_a_stray_jump_after_a_gap_is_blamed_on_the_gap_not_on_a_missing_roll(tmp_path):
    a = _with_gap()
    i = 20  # the first bar after the missing stretch
    for k in ("open", "high", "low", "close"):
        a[k][i:] += 100.0
    fx.sidecar(tmp_path, bar="1d", symbol="ES", venue="CME_GLOBEX", continuous=True)
    rt = {"at_ns": np.array([int(a["session_date"][2].astype("datetime64[D]").astype(np.int64)) * 86400 * 10**9]),
          "gap": np.array([0.0])}
    r, _ = verify.verify_bars(a, contract.read_sidecar(tmp_path / "dataset.toml"), rt)
    text = " ".join(r.refusals)
    assert "gap in the data" in text and "(a missing roll, or a bad tick)" not in text


def test_B47_a_roll_outside_the_bars_names_what_the_bars_cover(tmp_path):
    a = _daily(60, base=5000.0)
    fx.sidecar(tmp_path, bar="1d", symbol="ESZ4", venue="CME_GLOBEX", continuous=True)
    far = int(np.datetime64("2030-01-02").astype("datetime64[D]").astype(np.int64)) * 86400 * 10**9
    r, _ = verify.verify_bars(a, contract.read_sidecar(tmp_path / "dataset.toml"), {"at_ns": np.array([far]), "gap": np.array([5.0])})
    assert any("2024-01-02" in x and "outside the bars" in x and "file may be partial" in x for x in r.refusals), r.refusals


# ---- a folder import never merges files whose price scales differ by about 100x ----

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "d29"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k4b"))


def test_B43_a_folder_group_with_one_file_in_cents_is_refused_before_merging(tmp_path):
    import recipe_fixtures as F
    from quantwright.data import convert
    a = F.es_bars(seed=11)
    n = len(a["ts"])

    def csv(path, lo, hi, scale):
        lines = ["datetime,open,high,low,close,volume"]
        for i in range(lo, hi):
            w = F.wall(int(a["ts"][i]), "America/Chicago")
            lines.append(f"{w:%Y-%m-%d %H:%M:%S}," + ",".join(F.px(a[k][i] * scale) for k in ("open", "high", "low", "close"))
                         + f",{int(a['volume'][i])}")
        path.write_text("\n".join(lines) + "\n")
    d = tmp_path / "f"
    d.mkdir()
    csv(d / "AAPL_a.csv", 0, 3000, 1)
    csv(d / "AAPL_b.csv", 3000, n, 100)  # the same instrument, but this file's prices are in cents (no price band for a stock to catch it)
    m = convert.add(recipe="auto", out_dir=d, home=tmp_path / "h", answers={"venue": "CME_GLOBEX", "tz": "America/Chicago"})
    g = m["groups"][0]
    assert g["status"] == "refused" and "price scale" in g["reason"] and "AAPL_b.csv" in g["reason"], g
    assert not g.get("late")  # refused at the merge, not by a later check


# ---- a broker zone the bars contradict is warned about, even where the venue has no session rules ----

WALLS = fx.globex_minutes("2024-03-03", "2024-03-15", step_min=5)


def test_B45_a_futures_file_on_an_unlisted_venue_with_a_wrong_zone_is_warned(tmp_path):
    good = fx.bars_from_wall(WALLS)
    a = dict(good, ts=fx.wall_read_as(WALLS, "UTC"))  # Eastern wall times read as UTC
    r, _ = _verify(a, tmp_path, bar="5m", symbol="ES", venue="BROKER_FEED", original_tz="UTC")
    assert r.ok  # a warning, never a refusal: the venue's hours are not ours to enforce
    assert any("America/New_York" in w and "UTC" in w for w in r.warnings), r.warnings


def test_B45_a_right_zone_on_an_unlisted_venue_is_not_warned(tmp_path):
    good = fx.bars_from_wall(WALLS)
    r, _ = _verify(good, tmp_path, bar="5m", symbol="ES", venue="BROKER_FEED", original_tz="America/New_York")
    assert not any("fit" in w for w in r.warnings), r.warnings


def test_B45_bars_on_a_local_saturday_contradict_the_declared_zone(tmp_path):
    ts, t0 = [], int(np.datetime64("2024-03-04T08:00").astype("datetime64[s]").astype(np.int64))
    for day in range(5):  # Mon to Fri 08:00-16:30 UTC, then read in Auckland they run into Saturday
        for m in range(0, 510, 30):
            ts.append((t0 + day * 86400 + m * 60) * 10**9)
    n = len(ts)
    c = 100.0 + np.cumsum(np.tile([0.5, -0.5], n // 2 + 1)[:n])
    a = {"ts": np.array(ts, dtype=np.int64), "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": np.full(n, 10.0)}
    r, _ = _verify(a, tmp_path, bar="30m", symbol="SIMSTOCK", venue="XLON", original_tz="Pacific/Auckland")
    assert any("Saturday" in w for w in r.warnings), r.warnings


# ---- the shipped converter template runs, and the fields it needs are documented ----

def _template_with(tmp_path, **decl):
    src = (Path(__file__).resolve().parents[2] / "data-adapter" / "converter_template.py").read_text(encoding="utf-8")
    for k, v in decl.items():
        src = src.replace(f'"{k}": ""', f'"{k}": {v!r}')
    p = tmp_path / "conv.py"
    p.write_text(src, encoding="utf-8")
    return p


def test_B46_the_shipped_template_converts_a_csv_through_qwk(tmp_path):
    raw = tmp_path / "raw.csv"
    lines = ["timestamp,open,high,low,close,volume"]
    t0 = np.datetime64("2024-03-04T14:30:00")
    px = 100.0
    for i in range(40):
        ts = str(t0 + np.timedelta64(i * 5, "m")).replace("T", " ")
        lines.append(f"{ts},{px},{px + 0.5},{px - 0.5},{px + 0.25},10")
        px += 0.25
    lines.append(lines[-1])  # a duplicate row the template must log as dropped
    raw.write_text("\n".join(lines) + "\n")
    conv = _template_with(tmp_path, symbol="SIMSTOCK", source="a test file", venue="XNYS", bar="5m",
                          original_tz="UTC", price_units="dollars", retrieved_at="2030-01-01T00:00:00Z")
    m = convert.add(converter=conv, input_file=raw, home=tmp_path / "h")
    assert m["rows"] == 40 and m["report"]["ok"]
    assert any(d["op"] == "dedupe" and d["rows"] == 1 for d in m["drop_log"])


def test_B46_the_note_documents_rows_in_header_rows_and_the_drop_log():
    note = (Path(__file__).resolve().parents[2] / "data-adapter" / "NOTE.md").read_text(encoding="utf-8")
    for needed in ("rows_in", "header_rows", "drops.jsonl", "dataset.toml"):
        assert needed in note, needed


# ---- under a sandbox the home folder is read-only; the kit falls back to a writable project folder ----

import os
import stat

import pytest

from quantwright import util
from quantwright.lab import common


@pytest.fixture
def readonly_home(tmp_path, monkeypatch):
    home = tmp_path / "ro-home"
    home.mkdir()
    home.chmod(stat.S_IRUSR | stat.S_IXUSR)
    proj = tmp_path / "project"
    proj.mkdir()
    monkeypatch.delenv("QWK_HOME", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(proj)
    monkeypatch.setattr(util.qwk_home, "_said", False, raising=False)
    yield home, proj
    home.chmod(stat.S_IRWXU)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a read-only home that root can still write")
def test_B55_an_unwritable_home_falls_back_to_a_project_folder_and_says_so(readonly_home, capsys):
    home, proj = readonly_home
    got = util.qwk_home()
    assert got == util._made_here(proj / ".qwk") and os.access(proj, os.W_OK)
    err = capsys.readouterr().err
    assert str(home / ".qwk") in err and "QWK_HOME" in err and err.count("\n") == 1  # one line, names the fix
    assert common.qwk_home() == got


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a read-only home that root can still write")
def test_B55_the_first_import_works_in_the_sandbox(readonly_home):
    _, proj = readonly_home
    folder = proj / "in"
    folder.mkdir()
    fx.write_bars(_daily(40), folder)
    fx.sidecar(folder, bar="1d", symbol="SIMSTOCK", venue="XNYS")
    m = convert.add(recipe="contract", out_dir=folder)
    assert m["created"] and (util._made_here(proj / ".qwk") / "datasets").is_dir()


def test_B55_a_set_QWK_HOME_is_never_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "mine"))
    assert util.qwk_home() == tmp_path / "mine"


def test_B55_a_writable_home_is_used_as_before(tmp_path, monkeypatch):
    monkeypatch.delenv("QWK_HOME", raising=False)
    for name in ("HOME", "USERPROFILE"):  # Windows takes the second
        monkeypatch.setenv(name, str(tmp_path))
    assert util.qwk_home() == tmp_path / ".qwk"


# ---- the Databento help agrees with itself about who holds the Databento key ----

def test_B56_data_help_says_the_user_holds_their_databento_key(capsys):
    cli.main(["data", "--help"], cli.Deps(out=io.StringIO(), err=io.StringIO()))
    text = " ".join(capsys.readouterr().out.split())
    assert "QuantWright holds the key" not in text
    assert "your own Databento key" in text and "never sent to QuantWright" in text
    assert "holds only the key to the sealed years" in text


# ---- the source of a file can be given on import and is stored instead of 'Unknown licence' ----

def _own_file(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    fx.write_bars(_daily(40), folder)
    fx.sidecar(folder, bar="1d", symbol="SIMSTOCK", venue="XNYS")
    return folder


def test_B57_a_licence_flag_is_stored_and_shown(tmp_path):
    out = io.StringIO()
    code = cli.main(["data", "add", str(_own_file(tmp_path)), "--recipe", "contract", "--licence", "kibot"],
                    cli.Deps(home=tmp_path / "h", out=out, err=out))
    assert code == 0, out.getvalue()
    ds = [p.name for p in (tmp_path / "h" / "datasets").iterdir()][0]
    out = io.StringIO()
    cli.main(["data", "describe", ds], cli.Deps(home=tmp_path / "h", out=out, err=out))
    assert "licence row: Kibot" in out.getvalue() and "given with --licence" in out.getvalue()


def test_B57_an_unknown_licence_id_is_refused_with_the_list(tmp_path):
    out = io.StringIO()
    code = cli.main(["data", "add", str(_own_file(tmp_path)), "--recipe", "contract", "--licence", "nonesuch"],
                    cli.Deps(home=tmp_path / "h", out=out, err=out))
    assert code == 2 and "kibot" in out.getvalue() and "Nothing was added" in out.getvalue()


def test_B57_without_the_flag_the_import_asks_where_the_file_came_from(tmp_path):
    out = io.StringIO()
    code = cli.main(["data", "add", str(_own_file(tmp_path)), "--recipe", "contract"],
                    cli.Deps(home=tmp_path / "h", out=out, err=out))
    text = out.getvalue()
    assert code == 0 and "licence: unknown" in text and "--licence" in text and "Where did this file come from" in text


# ---- two refusals that used to mislead (made-up files: tests/k4/fixtures/make_joined_exports.py) ----

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _add_file(tmp_path, name, *answers):
    out = io.StringIO()
    argv = ["data", "add", str(FIXTURES / name), "--recipe", "auto"]
    for a in answers:
        argv += ["--answer", a]
    code = cli.main(argv, cli.Deps(home=tmp_path / "h", out=out, err=out))
    return code, " ".join(out.getvalue().split())


def test_B47_the_two_files_are_what_their_script_writes():
    make = runpy.run_path(str(FIXTURES / "make_joined_exports.py"))["FILES"]
    assert {p.name for p in FIXTURES.glob("*.csv")} == set(make)
    for name, text in make.items():
        assert (FIXTURES / name).read_text(encoding="utf-8") == text(), f"{name}: run tests/k4/fixtures/make_joined_exports.py"


def test_B47_usdjpy_two_exports_pasted_names_the_repeated_header_not_the_date():
    code, text = _add_file(Path("/nonexistent-home-unused"), "USDJPY_M15_mt5.csv", "venue=FX")
    assert code == 2
    assert "Line 14 repeats the header row. This looks like two exports joined together. Nothing was added." in text
    assert "keep one copy of the overlapping bars" in text
    assert "isn't in a shape" not in text


def test_B47_es_merged_two_clocks_names_the_clock_switch_not_a_dst_week(tmp_path):
    for tz in ("America/Chicago", "America/New_York"):
        code, text = _add_file(tmp_path, "ES_5min_2023_merged.csv", f"tz={tz}")
        assert code == 2
        assert "The session open shifts from 17:00 to 18:00 on 2023-10-15" in text, text
        assert "No single time zone fits the whole file. Nothing was added. Split it at 2023-10-15" in text
        assert "gap-week" not in text and "DST" not in text
        assert text.count("Nothing was added") == 1


def test_B47_a_file_on_one_clock_is_not_called_two_clocks(tmp_path):
    good = fx.bars_from_wall(WALLS)
    r, _ = _verify(dict(good, ts=fx.wall_read_as(WALLS, "UTC")), tmp_path, bar="5m", original_tz="UTC")
    assert not r.ok and not any("two exports" in x for x in r.refusals)
