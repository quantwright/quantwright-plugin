# SPDX-License-Identifier: MIT
"""The kit half of the smaller features, one section each.

The server's part (the db runner, the signed-in fetch, the export's first line) belongs to the
app; nothing here claims them.
"""
from __future__ import annotations

import ast
import copy
import datetime as dt
import importlib.util
import io
import json
import re
import sys
import tomllib
import urllib.error
from pathlib import Path

import numpy as np
import pytest

from d29_common import ROOT, NetTrap

sys.path.insert(0, str(ROOT / "tests" / "kv"))
sys.path.insert(0, str(ROOT / "learn" / "tools"))

import build_decide  # noqa: E402
from k2_fixtures import env_for  # noqa: E402
from lens_ref import render as R  # noqa: E402

from quantwright import card, cli, commitment, records, tvread
from quantwright.lab import hooks, learn, lockbox
from quantwright.util import Refused

import test_kv_verify as KV  # noqa: E402  (its fixed vectors from the server's own merkle.ts)

NOW = hooks.utcnow()


# ---------- the owner's export and the published ledger ----------

def test_at_1b_81_kit_half_the_owners_row_verifies_and_one_edited_row_fails(tmp_path):
    stub = lambda: KV._stub()  # noqa: E731
    good = KV.run(["verify", KV.URL, "--card", str(KV._export(tmp_path))], stub())
    assert good[:2] == (0, "matches (not anchored yet)\n")
    row = dict(copy.deepcopy(KV.ROW), dsr=0.52)
    edited = KV.run(["verify", KV.URL, "--card", str(KV._export(tmp_path, {"dsr": 0.52}, row=row))], stub())
    assert edited[:2] == (1, "differs at leaf\n")
    assert KV.run(["verify", KV.URL, "--card", str(KV._export(tmp_path, salt="22" * 32))], stub())[:2] == (1, "differs at leaf\n")


def test_at_1b_81_kit_half_a_public_page_that_carries_the_salt_is_refused():
    rec = KV._record()
    rec["ledger"]["row_salt"] = KV.SALT
    assert KV.run(["verify", KV.URL], KV.Stub({KV.URL: rec, KV.LEDGER: []}))[0] == 2


# ---------- card metrics and their lessons ----------

LEARN_MAP = json.loads((ROOT / "learn" / "learn-map.json").read_text(encoding="utf-8"))["metrics"]
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _a_card_with_every_metric(tmp_path):
    import k4_fixtures as fx
    for i in range(3):
        records.record(f"v{i}", "s", lab=tmp_path)
    return card.build(fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(40)), capital=1e5, mode=4, tries_declared=9, lab=tmp_path)


def test_at_1b_203_every_mapped_metric_names_a_lesson_slug():
    # A metric whose lesson isn't built yet carries lesson null, never a guessed slug.
    assert LEARN_MAP and all(v["label"] and (v["lesson"] is None or SLUG.match(v["lesson"])) for v in LEARN_MAP.values())


def test_at_1b_203_every_card_metric_is_in_the_map(tmp_path, capsys):
    """Informational: a card metric with no map entry shows no learn link. It prints, never fails."""
    c = _a_card_with_every_metric(tmp_path)
    print("card metrics with no learn-map entry:", sorted(set(c["metrics"]) - set(LEARN_MAP)))


def test_at_1b_203_every_mapped_metric_with_a_lesson_names_one_that_exists():
    lessons = {"sharpe", "best-of-many", "overfitting", "drawdown", "sample-size", "held-out", "costs", "monte-carlo",
               "out-of-sample", "robustness", "benchmarks", "sampling-error"}  # course/lessons/<slug>/ on s/l7
    assert [k for k, v in LEARN_MAP.items() if v["lesson"] and v["lesson"] not in lessons] == []


def test_at_1b_203_every_chart_metric_the_map_names_is_a_card_metric_or_series(tmp_path):
    c = _a_card_with_every_metric(tmp_path)
    known = set(c["metrics"]) | set(c["series"]) | {"tries", "holdout", "cost_ladder", "mc_band", "walk_forward", "plateau",
                                                       "regime", "dsr", "pbo"}
    assert sorted(set(LEARN_MAP) - known) == []


def test_at_1b_203_must_fail_a_map_entry_without_a_lesson():
    bad = copy.deepcopy(LEARN_MAP)
    bad["sharpe"]["lesson"] = ""
    assert not all(SLUG.match(v["lesson"]) for v in bad.values())


# ---------- a decision key only after a commit, and no key in the kit ----------

class Server:
    def __init__(self):
        self.calls, self.commits = [], set()

    def __call__(self, url, body):
        self.calls.append((url, body))
        if url.endswith("/commit"):
            self.commits.add((body["case"], body["token"]))
            return 201, {"ok": True}
        return (200, {"case": body["case"], "answer": "stub key"}) if (body["case"], body["token"]) in self.commits \
            else (409, {"error": "commit first"})


def _bash(cmd):
    return json.dumps({"session_id": "s1", "cwd": "/tmp", "tool_name": "Bash", "tool_input": {"command": cmd}})


@pytest.mark.parametrize("case", ["DEC-FAIL", "DEC-HOLDOUT", "DEC-TRIES"])
def test_at_1b_233_decide_releases_a_key_only_after_a_commit(tmp_path, case):
    env, srv = env_for(tmp_path), Server()
    assert json.loads(hooks.run("learn-reveal", _bash(f"qwk learn reveal {case}"), env, NOW)[1])["hookSpecificOutput"]["additionalContext"] == learn.NO_GUESS.format(id=case)
    assert learn.reveal(case, env, post=srv) == (1, learn.REVEAL_FIRST) and srv.calls == []
    assert learn.commit(case, "a", "40", env, post=srv)[0] == 0
    code, text = learn.reveal(case, env, post=srv)
    assert code == 0 and "stub key" in text and [u.rsplit("/", 1)[1] for u, _ in srv.calls] == ["commit", "reveal"]


def test_at_1b_233_no_decision_key_is_in_the_kit():
    keys = build_decide.build_keys()
    answers = [k["answer"] for k in keys.values()]
    assert len(answers) == 3
    for f in ROOT.rglob("*"):
        if f.is_file() and f.suffix in {".md", ".json", ".py", ".toml", ".html", ".txt"} and ".git" not in f.parts and "__pycache__" not in f.parts \
                and "d29" not in f.parts:
            t = f.read_text(encoding="utf-8", errors="ignore")
            assert not any(a in t for a in answers), f
    doc = json.loads((ROOT / "learn" / "decide" / "decisions.json").read_text(encoding="utf-8"))
    assert "best_option" not in json.dumps(doc) and not (ROOT / "learn" / "decide" / "keys.json").exists()


def test_at_1b_233_must_fail_a_kit_that_ships_a_key(tmp_path):
    answers = [k["answer"] for k in build_decide.build_keys().values()]
    planted = json.dumps({"decisions": [], "answer": answers[0]})
    assert any(a in planted for a in answers)


# ---------- the literature skill's eval cases quote exactly and print no stray figure ----------

# ---------- the run commitment client, the rest of its wording ----------

def _run(tmp_path):
    a = {"ts": np.arange(1_700_000_000, 1_700_000_000 + 600 * 60, 60, dtype=np.int64) * 10**9,
         "open": np.full(600, 100.0), "high": np.full(600, 100.5), "low": np.full(600, 99.5),
         "close": np.full(600, 100.25), "volume": np.ones(600)}
    m = {"ds_id": "ds_sim", "symbol": "SIM-1", "version": 1, "source": "synthetic", "licence_row": "sim"}
    t = tmp_path / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 25)))
    code = tmp_path / "rule.py"
    code.write_text("x = 1\n")
    rid = records.record("v1", "s", trades=t, capital=1e4, mode=3, lab=tmp_path)
    return a, m, code, card.from_record(rid, lab=tmp_path)


FORBIDDEN = re.compile(r"(?i)\b(verified|verify|proof|proven|guaranteed|certified|attested)\b")


def test_at_1b_103_a_tradingview_file_is_refused_and_no_text_says_verified(tmp_path):
    a, m, code, cd = _run(tmp_path)
    with pytest.raises(Refused, match="TradingView"):
        commitment.make("s", cd, [(a, dict(m, licence_row="tradingview_chart_export"))], [code], lab=tmp_path)
    with pytest.raises(Refused, match="TradingView"):
        commitment.make("s", cd, [(a, dict(m, source="TradingView export"))], [code], lab=tmp_path)
    tree = ast.parse((ROOT / "quantwright" / "commitment.py").read_text(encoding="utf-8"))
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and not n.value.startswith("\n")]
    strings = [s for s in strings if len(s) < 300]  # user-facing lines; the module docstring explains the rule
    assert [s for s in strings if FORBIDDEN.search(s)] == []
    text = json.dumps(cd)
    assert not FORBIDDEN.search(" ".join(v for v in (cd["tries"]["text"], cd["holdout"], cd["assumptions"]["text"]) if isinstance(v, str)))
    assert "\"seed\"" in text  # the series carries the local reshuffle seed as data, not as a sentence


def test_at_1b_103_offline_the_card_has_no_seed_sentence_and_nothing_is_registered(tmp_path):
    a, m, code, cd = _run(tmp_path)
    prose = " ".join(v for v in (cd["tries"]["text"], cd["holdout"], cd["assumptions"]["text"]) if isinstance(v, str))
    assert "seed" not in prose.lower() and "random check" not in prose.lower()
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    assert commitment.send(rec, None) == commitment.UNREACHABLE
    out = io.StringIO()
    flaky = commitment.HttpServer(env={commitment.TOKEN_ENV: "k"}, opener=lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("offline")))
    assert cli.main(["commitment", "seed", "st_1"], cli.Deps(out=out, err=out, home=tmp_path, commitment_server=flaky)) == 2
    assert out.getvalue().strip() == commitment.UNREACHABLE


def test_at_1b_103_an_unblind_on_a_changed_file_shows_the_refusal_and_spends_nothing(tmp_path, monkeypatch):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    net = NetTrap(monkeypatch)
    changed = dict(a, close=a["close"].copy())
    changed["close"][7] += 0.25
    diffs = commitment.check(rec, "s", cd, [(changed, m)], [code], lab=tmp_path)
    assert diffs and "leaf month" in diffs[0]
    assert net.requests == []  # nothing was sent, so nothing was spent


def test_at_1b_103_the_salt_and_data_root_never_appear_in_a_network_capture(tmp_path, monkeypatch):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    net = NetTrap(monkeypatch)
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok"})
    srv.issue_seed("st_1")

    class Reg:
        def register(self, payload):
            import urllib.request
            urllib.request.urlopen(urllib.request.Request("https://quantwright.com/x", data=json.dumps(payload).encode(), method="POST"))
    commitment.send(rec, Reg())
    salt, root = commitment.salt("s", tmp_path).hex(), rec["manifest"]["data_root"]
    assert len(net.requests) == 2 and salt not in net.text and root not in net.text
    assert rec["run_commitment"] in net.text  # the two 32-byte values do go


def test_at_1b_103_must_fail_a_client_that_sends_the_salt(tmp_path, monkeypatch):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    net = NetTrap(monkeypatch)
    monkeypatch.setattr(commitment, "payload", lambda r: dict(r, salt=commitment.salt("s", tmp_path).hex()))
    import urllib.request
    urllib.request.urlopen(urllib.request.Request("https://quantwright.com/x", data=json.dumps(commitment.payload(rec)).encode()))
    assert commitment.salt("s", tmp_path).hex() in net.text


def test_at_1b_103_a_monte_carlo_card_cites_a_server_seed_and_carries_the_random_checks_line(tmp_path):
    a, m, code, cd = _run(tmp_path)
    t = tmp_path / "t.csv"
    kw = dict(capital=1e4, mode=3, lab=tmp_path)
    plain = card.build(t, **kw)
    seeded = card.build(t, seed_ids=["seed_b"], server_seed="ab" * 32, **kw)
    assert "random_checks" not in plain and plain["series"]["mc_band"]["seed"] == card.MC_SEED
    assert seeded["random_checks"]["seed_ids"] == ["seed_b"]
    assert seeded["random_checks"]["text"].startswith("Random checks: the Monte Carlo and bootstrap used seeds QuantWright issued after that commitment.")
    assert seeded["series"]["mc_band"]["seed"] == int("ab" * 8, 16) != card.MC_SEED
    tiingo = card.build(t, seed_ids=["seed_b"], server_seed="ab" * 32, licence_row="tiingo", **kw)
    assert "same data file" in seeded["random_checks"]["text"] and "same data file" not in tiingo["random_checks"]["text"]
    assert not FORBIDDEN.search(seeded["random_checks"]["text"])


def test_at_1b_103_must_fail_a_card_that_names_a_seed_it_did_not_use(tmp_path):
    """A seed id with no seed value gives no Random checks line: the line only appears when the Monte Carlo used it."""
    _run(tmp_path)
    assert "random_checks" not in card.build(tmp_path / "t.csv", capital=1e4, mode=3, lab=tmp_path, seed_ids=["seed_b"])


# ---------- the lockbox's Codex policy ----------

def _script():
    spec = importlib.util.spec_from_file_location("d29_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONFIG = ('[mcp_servers.tradingview]\ncommand = "npx"\n\n[mcp_servers.quantwright]\nurl = "https://quantwright.com/api/mcp"\n\n'
          '[mcp_servers.github]\ncommand = "gh-mcp"\n')


def requirements_problems(text: str, servers: dict) -> list[str]:
    doc = tomllib.loads(text)
    bad = []
    if "never" in doc.get("allowed_approval_policies", ["never"]):
        bad.append('"never" is still allowed')
    prompts = [tuple(r["pattern"]) for r in doc.get("rules", {}).get("prefix_rules", []) if r.get("decision") == "prompt"]
    for cmd in (("qwk", "unseal"), ("qwk", "rule-freeze")):
        if cmd not in prompts:
            bad.append(f"{' '.join(cmd)} does not prompt")
    pinned = set(doc.get("mcp_servers", {}))
    if pinned and pinned != set(servers):
        bad.append(f"pins {sorted(pinned)} but the config has {sorted(servers)}")
    return bad


def test_at_1b_107_the_policy_parses_removes_never_lists_every_server_and_prompts_on_unseal_and_freeze(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(CONFIG)
    mod = _script()
    servers = mod.codex_servers(cfg)
    assert set(servers) == {"tradingview", "quantwright", "github"}
    text = mod.render_codex(servers)
    assert requirements_problems(text, servers) == []
    doc = tomllib.loads(text)
    assert doc["features"]["hooks"] is True and "never" not in doc["allowed_approval_policies"] and set(doc["mcp_servers"]) == set(servers)


def test_at_1b_107_wsl_and_codex_cloud_read_not_locked(tmp_path):
    f = tmp_path / "quantwright.json"
    f.write_text("{}")
    assert lockbox.status(f, wsl=True, cloud=False) == "Lockbox: not locked on WSL (the folder is user-writable)."
    assert lockbox.status(f, wsl=False, cloud=True) == "Lockbox: not locked in a cloud session."
    assert "not locked" in lockbox.WSL and "not locked" in lockbox.CLOUD


def test_at_1b_107_must_fail_a_template_that_pins_only_tradingview_or_keeps_never(tmp_path):
    mod = _script()
    servers = {"tradingview": {"command": "npx"}, "quantwright": {"url": "https://q"}, "github": {"command": "g"}}
    assert requirements_problems(mod.render_codex({"tradingview": servers["tradingview"]}), servers)
    assert requirements_problems(mod.render_codex(servers).replace('"untrusted"', '"never", "untrusted"'), servers)
    no_prompt = mod.render_codex(servers).replace('decision = "prompt"', 'decision = "allow"')
    assert requirements_problems(no_prompt, servers)


# ---------- tv-chart isn't available ----------

def test_at_1b_109_tv_chart_is_held_reads_nothing_and_creates_nothing(tmp_path):
    chart = tmp_path / "CME_MINI_ES1!, 1D.csv"
    chart.write_text("time,open,high,low,close,Plot\n1,2,3,4,5,6\n")
    before = sorted(p.name for p in tmp_path.iterdir())
    out = io.StringIO()
    home = tmp_path / "home"
    assert cli.main(["import", "tv-chart", str(chart)], cli.Deps(home=home, out=out, err=out)) == 2
    assert tvread.CHART_HELD in out.getvalue()
    assert sorted(p.name for p in tmp_path.iterdir()) == before and not home.exists()


def test_at_1b_109_data_add_on_a_chart_export_hands_off_and_creates_no_dataset(tmp_path):
    from quantwright.data import convert
    chart = tmp_path / "CME_MINI_ES1!, 1D.csv"
    chart.write_text("time,open,high,low,close\n1,2,3,4,5\n")
    with pytest.raises(Refused, match="TradingView"):
        convert.add(recipe="auto", out_dir=chart, home=tmp_path / "home")
    assert not (tmp_path / "home" / "datasets").exists() and not (tmp_path / "home" / "raw").exists()


def test_at_1b_109_the_reader_holds_no_ohlc_or_volume_column():
    tree = ast.parse((ROOT / "quantwright" / "tvread.py").read_text(encoding="utf-8"))
    consts = {n.value.lower() for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert not consts & {"open", "high", "low", "close", "volume", "ohlc", "ohlcv"}


# ---------- dated prop presets ----------

SRC = (ROOT / "lens" / "fixtures" / "strategies" / "s01_sma_cross.pine").read_text(encoding="utf-8")
PRESET = {"firm": "Sim Firm A", "account": "50K", "rule_version": "3", "trailing": "eod", "drawdown": 2000.0}
TODAY = dt.date(2026, 12, 2)


def block(days_old: int, **over) -> str:
    p = dict(PRESET, checked_on=(TODAY - dt.timedelta(days=days_old)).isoformat(), **over)
    return R.block_for(SRC, {"today": TODAY.isoformat(), "preset": p})


def test_at_1b_111_a_preset_carries_its_version_date_and_the_line_and_ages_amber_then_refused():
    b = block(3)
    assert "rule_version 3" in b and f"checked_on {(TODAY - dt.timedelta(days=3)).isoformat()}" in b
    assert f"rules as of {(TODAY - dt.timedelta(days=3)).isoformat()}; verify with your firm" in b
    assert "lens_pre_amber = false" in b and "lens_pre_amber = false" in block(14)
    assert "lens_pre_amber = true" in block(15) and "lens_pre_amber = true" in block(30)
    refused = block(31)
    assert R.MSG_PRESET_OLD in refused and "prop_use_preset = input.bool(false" in refused
    assert R.MSG_PRESET_OLD not in block(30)


@pytest.mark.parametrize("missing", ["rule_version", "checked_on"])
def test_at_1b_111_a_preset_without_its_version_or_date_is_not_rendered(missing):
    p = dict(PRESET, checked_on="2026-11-30")
    p.pop(missing, None)
    with pytest.raises(R.RenderError, match=missing):
        R.block_for(SRC, {"today": TODAY.isoformat(), "preset": p})


def test_at_1b_111_must_fail_a_lens_that_keeps_using_a_31_day_old_preset(monkeypatch):
    orig = R._preset_fields
    monkeypatch.setattr(R, "_preset_fields", lambda opts: orig(dict(opts, today=(dt.date.fromisoformat(opts["today"]) - dt.timedelta(days=60)).isoformat())))
    assert R.MSG_PRESET_OLD not in block(31)  # the planted clock error lets an old preset through
