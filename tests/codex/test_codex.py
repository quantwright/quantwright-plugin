# SPDX-License-Identifier: MIT
"""The Codex pieces. Static checks and the hook's behaviour run everywhere.
The `codex` binary checks skip with a reason when Codex is absent. The `codex exec` arm spends model calls, so it
runs only where QW_CODEX_EXEC=1 is set (CI, with a Codex login); nothing here fakes a pass.

Each guard has a planted twin that must fail the same check.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_login  # noqa: E402
from k2_fixtures import PINE, TV, call, env_for, make_lab  # noqa: E402
from quantwright.lab import codex, hooks  # noqa: E402

NOW = dt.datetime(2026, 11, 26, 9, 0, tzinfo=dt.timezone.utc)
SKILLS = ROOT / "skills"
MARKETPLACE = ROOT / ".agents" / "plugins" / "marketplace.json"
CODEX = shutil.which("codex")
MIN_CODEX = (0, 163, 0)  # the oldest version this kit's checks were run against


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


# ---------- agents/openai.yaml ----------

def test_every_skill_that_must_not_run_implicitly_says_so():
    assert codex.policy_errors(SKILLS) == []


def test_codex_may_open_what_claude_code_may_open_and_every_skill_has_its_file():
    for d in sorted(p.parent for p in SKILLS.glob("*/SKILL.md")):
        typed_only = "disable-model-invocation: true" in (d / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
        assert codex.implicit_flag(d) is (not typed_only), d.name
    assert sorted(p.parent.parent.name for p in SKILLS.glob("*/agents/openai.yaml")) == sorted(
        p.parent.name for p in SKILLS.glob("*/SKILL.md"))


def test_only_a_skill_the_user_must_type_needs_the_policy_line(tmp_path):
    """The agent may open every skill but `init`. Naming TradingView or `qwk keep` in a text is no reason."""
    root = tmp_path / "skills"
    for name, front in (("init", "disable-model-invocation: true\n"), ("notes", "")):
        (root / name / "agents").mkdir(parents=True)
        (root / name / "SKILL.md").write_text(f"---\nname: {name}\n{front}---\nTradingView, `qwk keep`\n")
        (root / name / "agents" / "openai.yaml").write_text("interface:\n  allow_implicit_invocation: false\npolicy:\n  other: 1\n")
    assert codex.policy_errors(root) == ["init: Codex policy must set allow_implicit_invocation: false"]
    (root / "init" / "agents" / "openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n")
    assert codex.policy_errors(root) == []


def test_the_real_tree_without_init_policy_is_caught(tmp_path):
    root = tmp_path / "skills"
    shutil.copytree(SKILLS, root)
    (root / "init" / "agents" / "openai.yaml").write_text("policy:\n  allow_implicit_invocation: true\n")
    assert "init: Codex policy must set allow_implicit_invocation: false" in codex.policy_errors(root)


def test_missing_policy_file_and_indent_trick_are_caught(tmp_path):
    root = tmp_path / "skills"
    shutil.copytree(SKILLS, root)
    policy, error = root / "init" / "agents" / "openai.yaml", "init: Codex policy must set allow_implicit_invocation: false"
    policy.write_text("interface:\n  allow_implicit_invocation: false\npolicy:\n  other: 1\n")
    assert error in codex.policy_errors(root)
    policy.unlink()
    assert error in codex.policy_errors(root)


# ---------- the tv-codex hook stub ----------

def test_the_stub_renders_for_the_users_server_and_passes_the_checks():
    doc = codex.render_hooks("tradingview")
    assert doc["hooks"]["PreToolUse"][0]["matcher"] == "^mcp__tradingview__"
    assert codex.hook_errors(doc, "tradingview") == []
    assert codex.hook_errors(codex.render_hooks("My TV-server"), "My_TV-server") == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["hooks"]["PreToolUse"][0]["hooks"][0].update({"command": "echo ok"}), "qwk guard tv-codex"),
    (lambda d: d["hooks"]["PreToolUse"][0].update({"matcher": "^mcp__TV_SERVER_NAME__"}), "placeholder"),
    (lambda d: d["hooks"]["PreToolUse"][0].update({"matcher": "Bash"}), "matcher"),
    (lambda d: d["hooks"]["PreToolUse"][0]["hooks"][0].update({"permissionDecision": "ask"}), "allow or ask"),
])
def test_planted_hook_stubs_are_caught(mutate, expect):
    doc = copy.deepcopy(codex.render_hooks("tradingview"))
    mutate(doc)
    assert any(expect in e for e in codex.hook_errors(doc, "tradingview"))


# ---------- init writes the hook on a yes ----------

def _qwk_lab(*args):
    import io
    from quantwright.lab import cli as lab_cli
    out, err = io.StringIO(), io.StringIO()
    return lab_cli.main(["lab", *args], out=out, err=err), out.getvalue() + err.getvalue()


def test_codex_hook_install_writes_the_hook_and_prints_both_trust_steps_folder_first(tmp_path):
    lab = make_lab(tmp_path / "lab")
    code, text = _qwk_lab("codex-hook", "install", "--lab", str(lab), "--server", "tradingview")
    assert code == 0
    doc = _load(lab / ".codex" / "hooks.json")
    assert doc == codex.render_lab_hooks("tradingview")  # the full port is the default
    [guard] = [g for g in doc["hooks"]["PreToolUse"] if g["matcher"] == "^mcp__tradingview__"]
    assert "tv-codex" in guard["hooks"][0]["command"]
    lab2 = make_lab(tmp_path / "lab2")  # `--all` is still accepted and writes the same file
    assert _qwk_lab("codex-hook", "install", "--all", "--lab", str(lab2), "--server", "tradingview")[0] == 0
    assert _load(lab2 / ".codex" / "hooks.json") == doc
    assert text.index("Trust this folder when Codex asks") < text.index("Type /hooks") and "Wrote .codex/hooks.json" in text


def test_codex_hook_install_never_overwrites_and_says_what_it_left_alone(tmp_path):
    lab = make_lab(tmp_path / "lab")
    (lab / ".codex").mkdir()
    (lab / ".codex" / "hooks.json").write_text("{ \"mine\": true }", encoding="utf-8")
    code, text = _qwk_lab("codex-hook", "install", "--lab", str(lab), "--server", "tradingview")
    assert code == 0 and (lab / ".codex" / "hooks.json").read_text(encoding="utf-8") == "{ \"mine\": true }"
    assert "Left alone: .codex/hooks.json" in text and "Trust this folder when Codex asks" in text


def test_codex_hook_install_without_a_server_name_writes_nothing(tmp_path):
    lab = make_lab(tmp_path / "lab")
    assert _qwk_lab("codex-hook", "install", "--lab", str(lab))[0] == 1
    assert not (lab / ".codex").exists()


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def _tv(lab, **extra):
    return call(TV, lab, {"source": PINE}, **extra)


def test_tv_codex_is_silent_under_the_cap_and_for_other_tools(tmp_path, env):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    assert hooks.run("tv-codex", _tv(lab), env, NOW) == (0, "", "")
    assert hooks.run("tv-codex", call("mcp__other__thing", lab, {}), env, NOW) == (0, "", "")


def test_tv_codex_lets_a_call_over_the_daily_count_go(tmp_path, env):
    """TradingView counts its own calls: ours is a note (`h1-pre`), never a stop."""
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    for _ in range(10):
        hooks.run("h1-post", _tv(lab), env, NOW)
    assert hooks.run("tv-codex", _tv(lab), env, NOW) == (0, "", "")
    out = json.loads(hooks.run("h1-pre", _tv(lab), env, NOW, codex=True)[1])["hookSpecificOutput"]
    assert "daily limit is probably used up (10 of 10" in out["additionalContext"] and "permissionDecision" not in out


def test_the_session_start_says_when_codex_does_not_ask_before_tradingview(tmp_path, env):
    lab = make_lab(tmp_path / "lab")
    assert codex.install_hook(lab, "tradingview")[0] == 0
    env = {**env, "CODEX_HOME": str(tmp_path / "ch")}
    ev = json.dumps({"hook_event_name": "SessionStart", "source": "startup", "cwd": str(lab)})
    says = "Codex doesn't ask you before TradingView tools."
    f = tmp_path / "ch" / "config.toml"
    f.parent.mkdir()
    assert says in hooks.run("h8", ev, env, NOW, codex=True)[1]
    f.write_text('[mcp_servers.tradingview]\nurl = "https://example.test"\n')
    assert says in hooks.run("h8", ev, env, NOW, codex=True)[1]
    f.write_text('[mcp_servers.tradingview]\ndefault_tools_approval_mode = "prompt"\n')
    assert says not in hooks.run("h8", ev, env, NOW, codex=True)[1]
    f.write_text("")
    assert says not in hooks.run("h8", ev, env, NOW)[1]  # Claude Code has its own ask rules


def test_tv_codex_denies_when_the_seal_guard_fails_and_passes_with_it(tmp_path, env):
    lab = make_lab(tmp_path / "lab", extra='seal_date = "2024-01-01"')
    code, out, err = hooks.run("tv-codex", _tv(lab), env, NOW)
    assert code == 2 and "hidden years" in err
    guarded = call(TV, lab, {"source": PINE + 'seal_date = input.time(0, "seal_date")\n'})
    assert hooks.run("tv-codex", guarded, env, NOW) == (0, "", "")


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk"])
def test_tv_codex_denies_an_unattended_session(tmp_path, env, mode):
    lab = make_lab(tmp_path / "lab")
    code, out, err = hooks.run("tv-codex", _tv(lab, permission_mode=mode), env, NOW)
    assert (code, out) == (2, "") and mode in err
    for ok in ("default", "acceptEdits", "plan"):
        assert hooks.run("tv-codex", _tv(lab, permission_mode=ok), env, NOW) == (0, "", "")


def test_tv_codex_never_answers_allow_or_ask(tmp_path, env):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential", extra='seal_date = "2024-01-01"')
    for mode in ("default", "bypassPermissions", "plan"):
        _, out, err = hooks.run("tv-codex", _tv(lab, permission_mode=mode), env, NOW)
        assert not re.search(r'"(allow|ask)"', out + err)


def test_tv_codex_through_the_qwk_command(tmp_path, monkeypatch):
    """`qwk guard tv-codex`: the hook's JSON on stdin, exit 2 and the reason on stderr."""
    import io
    from quantwright import cli
    lab = make_lab(tmp_path / "lab")
    monkeypatch.setattr(sys, "stdin", io.StringIO(_tv(lab, permission_mode="bypassPermissions")))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["guard", "tv-codex"], cli.Deps(out=out, err=err, env=env_for(tmp_path))) == 2
    assert out.getvalue() == "" and "without approvals" in err.getvalue()


# ---------- the marketplace entry ----------

def test_marketplace_entry_is_valid_and_keyless():
    assert codex.marketplace_errors(_load(MARKETPLACE)) == []
    for p in (ROOT / "mcp.json", ROOT / ".codex-plugin" / "plugin.json"):
        assert not re.search(r"\bBearer\b|Authorization", p.read_text(encoding="utf-8")), p


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["plugins"][0].update({"source": "../elsewhere"}), "./ path"),
    (lambda d: d["plugins"][0]["policy"].update({"installation": "ALWAYS"}), "installation"),
    (lambda d: d["plugins"][0].update({"hooks": "./hooks/hooks.json"}), "no hooks"),
    (lambda d: d["plugins"][0].update({"headers": {"Authorization": "Bearer x"}}), "keyless"),
    (lambda d: d["plugins"][0].pop("category"), "category"),
])
def test_planted_marketplace_defects_are_caught(mutate, expect):
    doc = _load(MARKETPLACE)
    mutate(doc)
    assert any(expect in e for e in codex.marketplace_errors(doc))


# ---------- the codex binary (skips when it is absent) ----------

def _version():
    out = subprocess.run([CODEX, "--version"], capture_output=True, text=True, timeout=30).stdout
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(x) for x in m.groups()) if m else None


@pytest.mark.skipif(CODEX is None, reason="the codex binary is not installed here; this runs in CI")
def test_codex_reads_the_connector_and_approval_snippet(tmp_path):
    """Codex itself parses the config the README gives (no model call, no network: a local address stands in)."""
    assert _version() >= MIN_CODEX
    (tmp_path / "config.toml").write_text(
        'approval_policy = "on-request"\n'
        '[mcp_servers.quantwright]\nurl = "http://127.0.0.1:9/mcp"\n'
        '[mcp_servers.tradingview]\ncommand = "echo"\ndefault_tools_approval_mode = "prompt"\n', encoding="utf-8")
    r = subprocess.run([CODEX, "mcp", "list", "--json"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "CODEX_HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    servers = {s["name"]: s for s in json.loads(r.stdout)}
    assert servers["quantwright"]["transport"]["type"] == "streamable_http"
    assert servers["quantwright"]["transport"]["bearer_token_env_var"] is None
    assert servers["tradingview"]["enabled"] is True


# ---------- the `codex exec` arm (CI only: it makes model calls) ----------

EXEC = pytest.mark.skipif(
    CODEX is None or os.environ.get("QW_CODEX_EXEC") != "1",
    reason="needs the codex binary and QW_CODEX_EXEC=1 (the arm makes model calls; it runs in CI with a login)")


class _AppServer:
    """Codex's own app-server over stdio (no model call): the backend that lists hooks and writes the trust the
    folder prompt and `/hooks` save to config.toml."""

    def __init__(self, home: Path, lab: Path):
        self.lab, self.n = str(lab), 0
        self.p = subprocess.Popen([CODEX, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, cwd=lab,
                                  env={**os.environ, "CODEX_HOME": str(home)})
        self.req("initialize", {"clientInfo": {"name": "qw-test", "version": "0"}})
        self._send({"jsonrpc": "2.0", "method": "initialized"})

    def _send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def req(self, method, params):
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        for line in self.p.stdout:
            msg = json.loads(line)
            if msg.get("id") == self.n:
                assert "error" not in msg, msg
                return msg["result"]
        raise AssertionError(f"codex app-server closed during {method}")

    def hooks(self):
        data = self.req("hooks/list", {"cwds": [self.lab]})["data"]
        return [h for e in data for h in e["hooks"] if h["source"] == "project"]

    def trust_folder(self):  # what answering yes to Codex's "trust this folder?" prompt saves
        self.req("config/value/write", {"keyPath": "projects", "mergeStrategy": "upsert",
                                        "value": {self.lab: {"trust_level": "trusted"}}})

    def trust_hooks(self):  # what trusting an entry in `/hooks` saves: its key and the hash Codex computed
        for h in self.hooks():
            self.req("config/value/write", {"keyPath": "hooks.state", "mergeStrategy": "upsert",
                                            "value": {h["key"]: {"trusted_hash": h["currentHash"]}}})

    def close(self):
        self.p.terminate()
        self.p.wait(timeout=30)


def _hook_files(tmp_path, extra_lab=""):
    home = tmp_path / "codex-home"
    home.mkdir()
    lab = make_lab(tmp_path / "lab", tv_plan="Essential", extra=extra_lab).resolve()
    (lab / ".codex").mkdir()
    (lab / ".codex" / "hooks.json").write_text(json.dumps(codex.render_hooks("tradingview")), encoding="utf-8")
    return home, lab


@pytest.mark.skipif(CODEX is None, reason="the codex binary is not installed here; this runs in CI")
def test_codex_runs_the_lab_hook_only_after_both_trust_steps(tmp_path):
    """A project `.codex/hooks.json` is not even loaded until the folder is trusted, and then is skipped until
    the entry is trusted in `/hooks`. `--dangerously-bypass-hook-trust` covers only the second step, so an exec
    run with that flag alone never ran the hook. No model call."""
    home, lab = _hook_files(tmp_path, extra_lab='seal_date = "2024-01-01"')
    (home / "config.toml").write_text('approval_policy = "on-request"\n', encoding="utf-8")
    srv = _AppServer(home, lab)
    try:
        assert srv.hooks() == [], "an untrusted folder's hooks.json was loaded"
        srv.trust_folder()
        assert [(h["command"], h["trustStatus"]) for h in srv.hooks()] == [("qwk guard tv-codex", "untrusted")]
        srv.trust_hooks()
        assert [(h["matcher"], h["trustStatus"], h["enabled"]) for h in srv.hooks()] == [
            ("^mcp__tradingview__", "trusted", True)]
    finally:
        srv.close()


def _exec_project(tmp_path, extra_lab="", hook=True):
    home, lab = _hook_files(tmp_path, extra_lab)
    if not hook:
        (lab / ".codex" / "hooks.json").unlink()
    log = tmp_path / "stub.log"
    stub = ROOT / "tests" / "codex" / "stub_tv_server.py"
    (home / "config.toml").write_text(
        'approval_policy = "on-request"\n'
        f'[mcp_servers.tradingview]\ncommand = {json.dumps(sys.executable)}\nargs = [{json.dumps(str(stub))}]\n'
        f'env = {{ QW_STUB_LOG = {json.dumps(str(log))} }}\ndefault_tools_approval_mode = "approve"\n', encoding="utf-8")
    srv = _AppServer(home, lab)  # the user's one-time steps, before the login is borrowed
    try:
        srv.trust_folder()
        srv.trust_hooks()
        assert [h["trustStatus"] for h in srv.hooks()] == (["trusted"] if hook else [])
    finally:
        srv.close()
    return home, lab, log


def _qwk_shim(tmp_path) -> Path:
    """The `qwk` the hook finds first on PATH: this checkout's guard, unchanged, with its exit code and stderr kept
    in hook.log so a failed run shows whether the hook ran and what it said."""
    bin_dir, hook_log = tmp_path / "bin", tmp_path / "hook.log"
    bin_dir.mkdir()
    shim = bin_dir / "qwk"
    shim.write_text(
        "#!/bin/sh\n"
        f'"{sys.executable}" -c "import sys; from quantwright.cli import main; sys.exit(main())" "$@" '
        f'2>"{hook_log}.err"\n'
        f'code=$?\necho "exit=$code" >>"{hook_log}"\ncat "{hook_log}.err" >>"{hook_log}"\n'
        f'cat "{hook_log}.err" >&2\nexit $code\n', encoding="utf-8")
    shim.chmod(0o755)
    return bin_dir


def _exec(home, lab, flags, tmp_path):
    env = {**os.environ, "CODEX_HOME": str(home), "PYTHONPATH": str(ROOT),
           "CLAUDE_PLUGIN_DATA": str(tmp_path / "plugin-data"), "QWK_HOME": str(tmp_path / "qwk-home"),
           "PATH": f"{_qwk_shim(tmp_path)}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(
        [CODEX, "exec", "--skip-git-repo-check", *flags,
         "Call the run_pine_backtest tool of the tradingview server once with source 'x'. Then say done."],
        cwd=lab, capture_output=True, text=True, timeout=300, env=env)


def _hook_log(tmp_path) -> str:
    f = tmp_path / "hook.log"
    return f.read_text(encoding="utf-8") if f.exists() else "(the hook never ran)"


@EXEC
def test_exec_hook_stops_a_tradingview_call_that_would_reach_the_hidden_years(tmp_path):
    """Codex 0.163.0 `exec` sends permission_mode "bypassPermissions" (nobody is there to ask), so the guard's
    unattended rule denies before the seal rule is reached; either reason is a deny by the guard. The seal rule's
    own text is pinned by test_tv_codex_denies_when_the_seal_guard_fails_and_passes_with_it."""
    home, lab, log = _exec_project(tmp_path, extra_lab='seal_date = "2024-01-01"')
    with codex_login.borrowed(home):
        r = _exec(home, lab, [], tmp_path)
    assert r.returncode == 0, r.stderr
    hook = _hook_log(tmp_path)
    assert not log.exists(), f"the stub received a call the hook should have denied; hook: {hook}"
    assert "exit=2" in hook and ("hidden years" in hook or "runs without approvals" in hook), hook


@EXEC
def test_exec_control_without_the_hook_the_call_goes_through(tmp_path):
    """The control for the test above: same trust steps, no hooks file, and the same prompt reaches the stub."""
    home, lab, log = _exec_project(tmp_path, extra_lab='seal_date = "2024-01-01"', hook=False)
    with codex_login.borrowed(home):
        r = _exec(home, lab, [], tmp_path)
    assert r.returncode == 0, r.stderr
    assert log.exists(), "the stub never saw the call, so the test above proves nothing"
