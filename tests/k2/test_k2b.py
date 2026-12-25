# SPDX-License-Identifier: MIT
"""The reveal hook, the typed
`retire`, `idea` and `cadence` events that count nothing, and the SessionStart venv.

Every guard has a must-fail case: a planted twin that drops the behaviour fails the same check. No test makes
a network call: the learn sender is a stub, and uv is a fake that only creates the files uv would.
"""
from __future__ import annotations

import os
import io
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from quantwright import records
from quantwright.lab import band, graph, hooks, ideas, learn, plugin_venv
from quantwright.lab import cli as lab_cli
from quantwright.lab.hooks import Result

from k2_fixtures import ROOT, call, context, decision, env_for, make_lab, reason, snapshot

NOW = hooks.utcnow()


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


@pytest.fixture
def lab(tmp_path):
    return make_lab(tmp_path / "lab")


class Server:
    """A stub of /api/learn: a reveal answers only for a token whose commit came first."""

    def __init__(self, up=True):
        self.up, self.calls, self.commits = up, [], {}

    def __call__(self, url, body):
        self.calls.append((url, body))
        if not self.up:
            raise OSError("unreachable")
        if url.endswith("/commit"):
            self.commits[(body["case"], body["token"])] = True
            return 201, {"ok": True}
        if (body["case"], body["token"]) not in self.commits:
            return 409, {"error": "commit first"}
        return 200, {"case": body["case"], "answer": "stub key"}


# ---------- the reveal hook ----------

def bash(cmd, cwd="/tmp"):
    return json.dumps({"session_id": "s1", "cwd": cwd, "tool_name": "Bash", "tool_input": {"command": cmd}})


REVEALS = ["qwk learn reveal SIM-PLANTED",
           "uv run qwk learn reveal SIM-PLANTED",
           'sh "/plugins/quantwright/hooks/qwk" learn reveal \'SIM-PLANTED\'',
           "python3 -m quantwright.cli learn reveal SIM-PLANTED",
           "cd lab && qwk learn reveal SIM-PLANTED | tee out.txt",
           "qwk learn commit SIM-PLANTED up 70 && qwk learn reveal SIM-PLANTED"]


def notes_before_commit(handler, env) -> bool:
    for cmd in REVEALS[:5]:
        code, out, err = handler(json.loads(bash(cmd)), env, NOW)
        if code or decision(out) or "No guess for" not in out:
            return False
    return True


def test_reveal_before_a_commit_gets_a_note_with_the_spec_text(env):
    out = hooks.run("learn-reveal", bash(REVEALS[0]), env, NOW)[1]
    assert context(out) == learn.NO_GUESS.format(id="SIM-PLANTED")
    assert hooks.run("learn-reveal", bash(REVEALS[5]), env, NOW)[1] == ""  # the same command commits a guess first


def test_reveal_hook_must_speak_and_a_planted_pass_fails(env):
    assert notes_before_commit(hooks.learn_reveal, env)
    assert not notes_before_commit(lambda raw, env, now: Result(), env)


def test_reveal_passes_after_a_commit_and_only_for_that_case(env):
    assert learn.commit("SIM-PLANTED", "an edge", "70", env, post=Server())[0] == 0
    for cmd in REVEALS[:5]:
        assert hooks.run("learn-reveal", bash(cmd), env, NOW) == (0, "", "")
    other = hooks.run("learn-reveal", bash("qwk learn reveal SIM-ZERO"), env, NOW)[1]
    assert context(other) == learn.NO_GUESS.format(id="SIM-ZERO")


def test_reveal_hook_decides_nothing_on_any_other_call(env):
    others = ["ls", "qwk learn commit SIM-ZERO up 70", "qwk learn reveal", "qwk lab band",
              'grep -rn "learn reveal SIM-ZERO" skills/', "echo learn reveal SIM-ZERO", "qwk sim --seed 1101",
              "qwk learn reveal MISSION-1"]
    for cmd in others:
        assert hooks.run("learn-reveal", bash(cmd), env, NOW) == (0, "", ""), cmd
    for tool in ("Read", "Write", "mcp__quantwright__run_backtest"):
        raw = json.dumps({"tool_name": tool, "tool_input": {"command": REVEALS[0], "file_path": "x"}})
        assert hooks.run("learn-reveal", raw, env, NOW) == (0, "", "")


def test_the_reveal_hook_is_registered_on_bash_and_fails_open():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    [g] = [g for g in doc["hooks"]["PreToolUse"] if any("learn-reveal" in h["command"] for h in g["hooks"])]
    assert g["matcher"] == "^(Bash|PowerShell)$" and g["hooks"][0].get("onFailure") == "continue"
    code, out, err = hooks.run("learn-reveal", "{not json", {}, NOW)
    assert code == 0 and out == "" and err.startswith("QuantWright hook learn-reveal:")


# ---------- qwk learn commit / reveal ----------

def test_reveal_before_commit_sends_nothing(env):
    srv = Server()
    assert learn.reveal("SIM-ZERO", env, post=srv) == (1, learn.REVEAL_FIRST)
    assert srv.calls == []


def test_commit_then_reveal_returns_the_key_and_sends_no_key_or_account(env):
    srv = Server()
    code, text = learn.commit("SIM-ZERO", "luck", "80%", env, post=srv)
    assert code == 0 and "committed" in text
    code, text = learn.reveal("SIM-ZERO", env, post=srv)
    assert code == 0 and "stub key" in text and "luck" in text
    assert [u.rsplit("/", 1)[1] for u, _ in srv.calls] == ["commit", "reveal"]
    assert set(srv.calls[0][1]) == {"case", "token", "guess", "confidence"}
    assert set(srv.calls[1][1]) == {"case", "token"}


def test_the_token_is_random_and_at_least_128_bits(tmp_path):
    toks = []
    for i in range(2):
        e = {"QWK_HOME": str(tmp_path / f"h{i}")}
        learn.commit("SIM-ZERO", "same guess", "50", e, post=Server())
        toks.append(json.loads(learn.store_path(e).read_text())["SIM-ZERO"]["token"])
    assert toks[0] != toks[1]
    assert all(len(t) * 6 >= 128 for t in toks)
    src = (ROOT / "quantwright" / "lab" / "learn.py").read_text()
    assert '"token": secrets.token_urlsafe(32)' in src  # made here from randomness alone
    assert not re.search(r"keyring|QUANTWRIGHT_API_KEY|Authorization|secrets_helper", src)  # keyless


def test_server_unreachable_keeps_the_guess_and_says_so(env):
    down = Server(up=False)
    code, text = learn.commit("SIM-REPLICATE", "it holds", "60", env, post=down)
    assert code == 0 and "saved on your machine" in text
    assert learn.has_commit("SIM-REPLICATE", env)
    assert learn.reveal("SIM-REPLICATE", env, post=down) == (2, learn.UNREACHABLE)
    up = Server()
    code, text = learn.reveal("SIM-REPLICATE", env, post=up)  # the saved commit goes first, then the reveal
    assert code == 0 and [u.rsplit("/", 1)[1] for u, _ in up.calls] == ["commit", "reveal"]


def test_unknown_case_and_bad_input_are_refused(env):
    assert learn.reveal("SIM-NOPE", env, post=Server()) == (1, "There's no lab case called SIM-NOPE. Nothing was revealed.")
    assert learn.commit("SIM-NOPE", "x", "50", env, post=Server())[0] == 1
    assert learn.commit("SIM-ZERO", "x", "150", env, post=Server()) == (1, learn.BAD_CONFIDENCE)
    assert learn.commit("SIM-ZERO", " ", "50", env, post=Server()) == (1, learn.BAD_GUESS)
    assert not learn.store_path(env).exists()


def test_one_guess_per_case(env):
    learn.commit("SIM-ZERO", "luck", "80", env, post=Server())
    code, text = learn.commit("SIM-ZERO", "an edge", "90", env, post=Server())
    assert code == 1 and "one guess" in text
    assert json.loads(learn.store_path(env).read_text())["SIM-ZERO"]["guess"] == "luck"


def test_qwk_learn_is_reached_through_the_qwk_command(tmp_path, monkeypatch):
    from quantwright import cli
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(learn, "_post", lambda url, body: (_ for _ in ()).throw(AssertionError("network")))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["learn", "reveal", "SIM-ZERO"], deps=cli.Deps(out=out, err=err)) == 1
    assert err.getvalue().strip() == learn.REVEAL_FIRST


# ---------- typed events that count nothing ----------

def counts(lab, env, keys_fn=graph.version_keys):
    """Everything the kit counts tries from: the version keys, the count line, the band and H1's try number."""
    raw = call("mcp__tradingview__run_pine_backtest", lab, {"source": "//x"})
    h1 = reason(hooks.run("h1-pre", raw, env, NOW)[1])
    return (sorted(keys_fn(lab)), graph.count_line(lab), band.band(lab), re.search(r"try \d+", h1).group(0))


def write_pipeline(lab):
    ideas.idea(lab, "ma-cross", note="a moving average cross on daily bars")
    ideas.idea(lab, "ma-cross", "testing", "first runs look worth a look")
    ideas.cadence(lab, "ma-cross", 30)
    ideas.idea(lab, "breakout", "held-out")
    ideas.retire(lab, "ma-cross", "it stopped working after the spread widened")


def test_ideas_retirements_and_cadence_count_nothing(lab, env):
    records.record("v1", "ma-cross", lab=lab)
    records.record("v2", "ma-cross", lab=lab)
    before = counts(lab, env)
    write_pipeline(lab)
    assert counts(lab, env) == before
    types = [e["type"] for e in graph.read(lab)]
    assert types[-5:] == ["idea", "idea", "cadence", "idea", "retire"]
    assert graph.verify(lab)[0] == 0


def test_a_planted_count_that_reads_every_event_fails(lab, env):
    records.record("v1", "ma-cross", lab=lab)
    planted = lambda lab: {str(e["seq"]) for e in graph.read(lab)}  # counts every line as a try
    before = counts(lab, env, planted)
    write_pipeline(lab)
    assert counts(lab, env, planted)[0] != before[0]


def test_the_retirement_record_reads_its_facts_from_the_log(lab):
    for label in ("v1", "v2", "v2"):
        records.record(label, "ma-cross", lab=lab)
    ev = ideas.retire(lab, "ma-cross", "I lost interest")
    assert (ev["tries_logged"], ev["hold_out"], ev["reason"]) == (2, "not recorded", "I lost interest")
    records.record("look", "ma-cross", lab=lab, kind="holdout_look")
    assert ideas.retire(lab, "ma-cross", "done")["hold_out"] == "spent"
    assert ideas.retire(lab, "never-run", "no time")["tries_logged"] is None  # not recorded, never 0


@pytest.mark.parametrize("fn", [
    lambda lab: ideas.retire(lab, "x", "net profit and max drawdown from the strategy tester were poor"),
    lambda lab: ideas.retire(lab, "x", "1 2 3 4\n5 6 7 8\n9 10 11 12"),
    lambda lab: ideas.idea(lab, "x", "retired"),
    lambda lab: ideas.idea(lab, "x", "shipped"),
    lambda lab: ideas.idea(lab, "x", note="TradingView said so"),
    lambda lab: ideas.cadence(lab, "x", 0),
    lambda lab: ideas.cadence(lab, "x", 7, "next week"),
    lambda lab: ideas.retire(lab, "", "why"),
])
def test_refusals_log_nothing(lab, fn):
    before = snapshot(lab)
    with pytest.raises(ideas.Refused):
        fn(lab)
    assert snapshot(lab) == before


def test_the_commands_print_the_record_and_refuse_with_exit_1(lab):
    out, err = io.StringIO(), io.StringIO()
    assert lab_cli.main(["lab", "retire", "old-idea", "--reason", "I lost interest", "--lab", str(lab)], out, err) == 0
    assert re.match(r"Retired old-idea on \d{4}-\d\d-\d\d\. Your record keeps the reason\. Tries logged: not "
                    r"recorded\. Hold-out: not recorded\.", out.getvalue())
    assert lab_cli.main(["lab", "idea", "x", "--state", "retired", "--lab", str(lab)], out, err) == 1
    assert "qwk lab retire" in err.getvalue()
    assert lab_cli.main(["lab", "cadence", "x", "--every", "30", "--from", "2026-11-01", "--lab", str(lab)],
                        out, err) == 0
    assert graph.read(lab)[-1]["from"] == "2026-11-01"


def _skill_commands(name):
    text = (ROOT / "skills" / name / "SKILL.md").read_text()
    return [c for c in re.findall(r"`(qwk [^`]+)`", text)]


def test_the_state_skill_writes_events_with_commands_that_parse():
    cmds = _skill_commands("state")
    lab_cmds = [c for c in cmds if c.startswith("qwk lab ") and len(c.split()) > 3]  # not bare name mentions
    assert lab_cmds
    for c in lab_cmds:
        c = c.replace("<stage>", "testing").replace("<days>", "30")
        c = re.sub(r'"<[^>]*>"', '"words"', c)
        c = re.sub(r"<[^>]*>", "name", c)
        a = lab_cli._parser().parse_args(shlex.split(c)[1:])
        assert a.cmd in ("retire", "idea", "cadence"), c


# ---------- the SessionStart venv ----------

class FakeUV:
    """Stands in for uv: records each call and creates only what uv would (the venv's python)."""

    def __init__(self, uv: str, fail: str | None = None):
        self.uv, self.fail, self.calls = uv, fail, []

    def __call__(self, args, **kw):
        if args[0] != self.uv:
            return subprocess.run(args, **kw)
        self.calls.append((list(args), kw))
        if args[1] == self.fail or (self.fail == "pip" and args[1:3] == ["pip", "install"]):
            return subprocess.CompletedProcess(args, 1, "", "error: no matching distribution\n")
        if args[1] == "venv":
            py = Path(args[-1]) / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text("#!/bin/sh\nexit 0\n")
            py.chmod(0o755)
        return subprocess.CompletedProcess(args, 0, "", "")

    def steps(self):
        return [a[1] if a[1] == "venv" else "install" for a, _ in self.calls]


@pytest.fixture
def box(tmp_path):
    """A clean profile: a home, a lab the user works in, a plugin root and its data folder, and uv on PATH."""
    home, data, bindir = tmp_path / "home", tmp_path / "home/.claude/plugins/data/quantwright-qw", tmp_path / "bin"
    root = tmp_path / "home/.claude/plugins/cache/qw/quantwright/0.1.0"
    for d in (home, bindir, root):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "pyproject.toml", root / "pyproject.toml")
    (bindir / "uv").write_text("#!/bin/sh\nexit 1\n")
    (bindir / "uv").chmod(0o755)
    lab = make_lab(tmp_path / "work" / "lab")
    env = {"CLAUDE_PLUGIN_DATA": str(data), "HOME": str(home), "PATH": f"{bindir}:/usr/bin:/bin"}
    return {"tmp": tmp_path, "home": home, "data": data, "root": root, "lab": lab, "env": env,
            "uv": FakeUV(str(bindir / "uv"))}


def outside_data(box) -> dict:
    snap = snapshot(box["tmp"])
    rel = box["data"].relative_to(box["tmp"]).as_posix() + "/"
    return {k: v for k, v in snap.items() if not k.startswith(rel)}


def session(box, ensure=plugin_venv.ensure, root=None):
    return ensure(box["env"], root or box["root"], box["uv"])


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_first_session_builds_under_plugin_data_and_nowhere_else(box):
    before = outside_data(box)
    code, out, err = session(box)
    assert (code, out, err) == (0, plugin_venv.BUILT, "")
    assert box["uv"].steps() == ["venv", "install"]
    assert outside_data(box) == before
    assert plugin_venv.venv_python(box["data"] / "venv").is_file()
    for args, kw in box["uv"].calls:
        assert kw["cwd"] == str(box["data"])
        assert Path(kw["env"]["UV_CACHE_DIR"]).is_relative_to(box["data"])
    assert box["uv"].calls[0][0][-1] == str(box["data"] / "venv")


def builds_without_downloading_python(box, ensure=plugin_venv.ensure) -> bool:
    session(box, ensure)
    venv_calls = [a for a, _ in box["uv"].calls if a[1] == "venv"]
    return bool(venv_calls) and all("--no-python-downloads" in a for a in venv_calls)


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_uv_never_downloads_a_python(box):
    """Only PyPI hosts are declared, so uv must not fetch a Python."""
    assert builds_without_downloading_python(box)


def test_a_planted_build_that_may_download_python_fails(box):
    def planted(env, root, run):
        def strip(args, **kw):
            return run([a for a in args if a != "--no-python-downloads"], **kw)
        return plugin_venv.ensure(env, root, strip)
    assert not builds_without_downloading_python(box, planted)


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_no_python_311_says_what_to_install_in_one_line(box):
    box["uv"].fail = "venv"
    code, out, err = session(box)
    assert (code, err) == (0, "") and out == plugin_venv.NO_PYTHON
    assert "Python 3.11 or newer" in out and "python.org/downloads" in out and "\n" not in out
    assert not (box["data"] / "venv" / plugin_venv.MARKER).exists()


def test_nowhere_else_check_catches_a_planted_build_in_the_users_folder(box):
    def planted(env, root, run):
        code, out, err = plugin_venv.ensure(env, root, run)
        (box["lab"] / ".venv").mkdir()
        (box["lab"] / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
        return code, out, err
    before = outside_data(box)
    session(box, planted)
    assert outside_data(box) != before


def second_session_is_quiet(box, ensure=plugin_venv.ensure) -> bool:
    session(box, ensure)
    n = len(box["uv"].calls)
    return session(box, ensure) == (0, "", "") and len(box["uv"].calls) == n


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_a_second_session_reuses_it_and_says_nothing(box):
    assert second_session_is_quiet(box)


def test_a_planted_hook_that_always_reinstalls_fails(box):
    def planted(env, root, run):
        shutil.rmtree(Path(env["CLAUDE_PLUGIN_DATA"]) / "venv", ignore_errors=True)
        return plugin_venv.ensure(env, root, run)
    assert not second_session_is_quiet(box, planted)


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_a_plugin_upgrade_keeps_the_venv(box):
    session(box)
    py = plugin_venv.venv_python(box["data"] / "venv")
    inode = py.stat().st_ino
    new_root = box["root"].parent / "0.2.0"
    new_root.mkdir()
    shutil.copy(box["root"] / "pyproject.toml", new_root / "pyproject.toml")
    n = len(box["uv"].calls)
    assert session(box, root=new_root) == (0, "", "") and len(box["uv"].calls) == n  # same packages: nothing
    old = (new_root / "pyproject.toml").read_text()
    new = old.replace('  "numpy>=', '  "tzdata",\n  "numpy>=', 1)
    assert new != old
    (new_root / "pyproject.toml").write_text(new)
    assert session(box, root=new_root) == (0, plugin_venv.UPDATED, "")
    assert box["uv"].steps()[n:] == ["install"] and py.stat().st_ino == inode


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_a_broken_interpreter_is_rebuilt(box):
    session(box)
    py = plugin_venv.venv_python(box["data"] / "venv")
    py.write_text("#!/bin/sh\nexit 1\n")
    n = len(box["uv"].calls)
    assert session(box)[1] == plugin_venv.BUILT and box["uv"].steps()[n:] == ["venv", "install"]


def test_no_plugin_data_does_nothing_and_no_uv_says_one_line(box):
    box["env"].pop("CLAUDE_PLUGIN_DATA")
    before = snapshot(box["tmp"])
    assert session(box) == (0, "", "") and box["uv"].calls == []
    box["env"]["CLAUDE_PLUGIN_DATA"] = str(box["data"])
    box["env"]["PATH"] = "/nonexistent"
    assert session(box) == (0, plugin_venv.NO_UV, "") and box["uv"].calls == []
    assert snapshot(box["tmp"]) == before


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_a_failed_install_fails_open_and_is_tried_again_after_the_back_off(box):
    box["uv"].fail = "pip"
    code, out, err = session(box)
    assert code == 0 and out.startswith("Couldn't set up qwk's Python environment (uv pip install: error: no matching")
    assert not (box["data"] / "venv" / plugin_venv.MARKER).exists()
    box["uv"].fail = None
    n = len(box["uv"].calls)
    assert session(box)[1].startswith("Skipping qwk's Python environment setup") and len(box["uv"].calls) == n  # backs off
    note = box["data"] / plugin_venv.BUILD
    note.write_text(note.read_text().replace('"at": ', '"at": 0, "was": '))  # an hour or more later
    assert session(box)[1] == plugin_venv.UPDATED and box["uv"].steps()[n:] == ["install"]


def test_the_hook_acts_only_on_session_start(box, monkeypatch):
    seen = []
    monkeypatch.setattr(plugin_venv, "ensure", lambda env: seen.append(env) or (0, "", ""))
    hooks.run("venv", json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash"}), box["env"], NOW)
    assert seen == []
    hooks.run("venv", json.dumps({"hook_event_name": "SessionStart", "source": "startup"}), box["env"], NOW)
    assert len(seen) == 1
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    [g] = [g for g in doc["hooks"]["SessionStart"] if any(h["command"].endswith(" venv") for h in g["hooks"])]
    assert "startup" in g["matcher"] and "onFailure" not in g["hooks"][0]


# ---- learn's home is util's one resolver; a failed second write is not a traceback ----

def test_learn_home_uses_the_b55_fallback_where_home_cant_be_written(tmp_path, monkeypatch):
    import os as _os
    from quantwright import util
    home = tmp_path / "home"
    home.mkdir()
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.delenv("QWK_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(util, "_writable_or_creatable", lambda p: not p.is_relative_to(home))  # a sandbox: ~/.qwk can't be made
    monkeypatch.chdir(proj)
    assert learn.store_path({}) == util.qwk_home() / "learn" / "commits.json" == util._made_here(proj / ".qwk") / "learn" / "commits.json"
    assert learn.store_path({"QWK_HOME": str(tmp_path / "q")}) == tmp_path / "q" / "learn" / "commits.json"
    assert _os.environ.get("QWK_HOME") is None


def test_learn_commit_says_the_server_has_it_when_the_second_write_fails(tmp_path, monkeypatch):
    env = {"QWK_HOME": str(tmp_path / "q")}
    real, calls = learn.write_json, []

    def flaky(path, doc):
        calls.append(path)
        if len(calls) > 1:
            raise PermissionError(1, "Operation not permitted", str(path))
        return real(path, doc)
    monkeypatch.setattr(learn, "write_json", flaky)
    code, text = learn.commit("SIM-PLANTED", "an edge", "70", env, post=lambda u, b: (200, {}))
    assert code == 0 and "committed" in text and "our server has it" in text
    assert "Traceback" not in text


def test_qwk_learn_help_names_the_three_worked_cases():
    """LRN-ii F-NEW-1: the worked cases were reachable only through the user-started learn skill."""
    import contextlib
    import io as _io
    from quantwright.lab import cli as lab_cli
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert lab_cli.main(["learn", "--help"]) == 0
    text = buf.getvalue()
    for case in ("SIM-PLANTED", "SIM-ZERO", "SIM-REPLICATE"):
        assert case in text, case
    assert "/quantwright:learn" in text and "qwk learn decide" in text
    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
    assert all(c in readme for c in ("SIM-PLANTED", "SIM-ZERO", "SIM-REPLICATE"))
