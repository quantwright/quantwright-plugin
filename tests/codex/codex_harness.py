# SPDX-License-Identifier: MIT
"""Shared pieces for the Codex tests that run the real `codex` binary with no model call: its app-server in a temp
HOME and CODEX_HOME (never the user's ~/.codex), outbound network held to loopback where macOS's sandbox-exec exists,
the scripted provider and the stub QuantWright server on 127.0.0.1, and a `qwk` that runs this checkout."""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CODEX = shutil.which("codex")
SANDBOX_EXEC = shutil.which("sandbox-exec")
LOOPBACK_ONLY = ('(version 1)(allow default)(deny network-outbound)'
                 '(allow network-outbound (remote ip "localhost:*"))(allow network-outbound (remote unix-socket))')


def codex_version() -> tuple[int, int, int] | None:
    if not CODEX:
        return None
    out = subprocess.run([CODEX, "--version"], capture_output=True, text=True, timeout=30).stdout
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(x) for x in m.groups()) if m else None


def needs(version: tuple[int, int, int], what: str):
    """A skip mark for a check that needs Codex `version` or later, with the reason."""
    import pytest
    have = codex_version()
    want = ".".join(map(str, version))
    return pytest.mark.skipif(have is None or have < version,
                              reason=f"needs Codex {want} or later for {what}; installed: "
                                     f"{'none' if have is None else '.'.join(map(str, have))}")


def is_loopback(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


def homes(tmp: Path) -> tuple[Path, Path]:
    home, ch = tmp / "home", tmp / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    ch.mkdir(parents=True, exist_ok=True)
    return home, ch


def codex_env(home: Path, ch: Path, extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI", "CODEX"))}
    env.update({"HOME": str(home), "CODEX_HOME": str(ch)})
    env.update(extra or {})
    return env


def start_local(cmd: list[str], port_file: Path) -> tuple[subprocess.Popen, str]:
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(p.kill)  # a failure before the test's own clean-up leaves nothing running
    for _ in range(200):
        if port_file.exists() and port_file.read_text():
            return p, port_file.read_text()
        time.sleep(0.05)
    p.kill()
    raise RuntimeError(f"{cmd[1]} did not start")


def stub_qw(tmp: Path) -> tuple[subprocess.Popen, str, Path]:
    """The stub QuantWright server on 127.0.0.1: (process, url, call log)."""
    d = tmp / "qwstub"
    d.mkdir(exist_ok=True)
    p, port = start_local([sys.executable, str(HERE / "stub_qw_server.py"), str(d / "port"), str(d / "calls.jsonl")],
                          d / "port")
    return p, f"http://127.0.0.1:{port}/mcp", d / "calls.jsonl"


def scripted_provider(tmp: Path, script: list) -> tuple[subprocess.Popen, str, Path]:
    d = tmp / "provider"
    d.mkdir(exist_ok=True)
    (d / "script.json").write_text(json.dumps(script), encoding="utf-8")
    p, port = start_local([sys.executable, str(HERE / "scripted_provider.py"), str(d)], d / "port")
    return p, port, d


def toml_str(s) -> str:
    """`s` as a TOML basic string. A Windows path has backslashes, which a bare "..." reads as escapes (Codex
    refused the config, "missing escaped value"); JSON's string escapes are TOML's."""
    return json.dumps(str(s), ensure_ascii=False)


def provider_config(port: str, model: str = "gpt-5.5") -> str:
    return (f'model = "{model}"\nmodel_provider = "scripted"\nsandbox_mode = "danger-full-access"\n'
            f'[model_providers.scripted]\nname = "scripted"\nbase_url = "http://127.0.0.1:{port}/v1"\n'
            'wire_api = "responses"\nrequest_max_retries = 0\nstream_max_retries = 0\n')


def qwk_shim(tmp: Path, body: str | None = None, py_body: str | None = None) -> Path:
    """A folder holding `qwk`: this checkout's CLI (or `body`, a shell script), first on PATH for the hooks. On
    Windows a qwk.cmd running this checkout's CLI, or `py_body`, the Python twin of `body` (tests/k2/hostcmd.py)."""
    d = tmp / "bin"
    d.mkdir(exist_ok=True)
    if os.name != "posix" and (body is None or py_body is not None):
        sys.path.insert(0, str(ROOT / "tests" / "k2"))
        from hostcmd import REAL_QWK_PY, fake_qwk
        fake_qwk(d, "", py_body or REAL_QWK_PY)
        return d
    shim = d / "qwk"
    shim.write_text(body or (f'#!/bin/sh\nPYTHONPATH="{ROOT}" exec "{sys.executable}" -c '
                             '"import sys; from quantwright.cli import main; sys.exit(main())" "$@"\n'),
                    encoding="utf-8")
    shim.chmod(0o755)
    return d


class AppServer:
    """Codex's app-server over stdio (no model call unless a provider is configured, and then only the scripted one)."""

    def __init__(self, home: Path, ch: Path, cwd: Path, extra_env: dict | None = None):
        cmd = [CODEX, "app-server"]
        if SANDBOX_EXEC:
            cmd = [SANDBOX_EXEC, "-p", LOOPBACK_ONLY] + cmd
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, cwd=str(cwd), env=codex_env(home, ch, extra_env))
        self.n, self.pending, self.notes = 0, {}, []
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.req("initialize", {"clientInfo": {"name": "qw-test", "version": "0"}})
            self._send({"jsonrpc": "2.0", "method": "initialized"})
        except BaseException:  # a server that can't start is stopped, not left running
            self.close()
            raise

    def _send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def _read(self):
        for line in self.p.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                q = self.pending.get(msg["id"])
                if q:
                    q.put(msg)
            elif "id" in msg and "method" in msg:  # an approval request: accept, as a person at the screen would
                m = msg["method"]
                res = {"decision": "accept"} if "/" in m else {"decision": "approved"}
                if m == "mcpServer/elicitation/request":
                    res = {"action": "accept", "content": {}}
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": res})
            else:
                self.notes.append(msg)

    def req(self, method: str, params: dict, timeout: float = 90):
        self.n += 1
        q = queue.Queue()
        self.pending[self.n] = q
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        msg = q.get(timeout=timeout)
        assert "error" not in msg, msg
        return msg["result"]

    def wait(self, method: str, after: int = 0, timeout: float = 120):
        t0 = time.time()
        while time.time() - t0 < timeout:
            for m in self.notes[after:]:
                if m.get("method") == method:
                    return m
            time.sleep(0.1)
        raise AssertionError(f"no {method} within {timeout}s")

    def hooks(self, cwd: Path) -> list[dict]:
        return [h for e in self.req("hooks/list", {"cwds": [str(cwd)]})["data"] for h in e["hooks"]]

    def trust_folder(self, cwd: Path):
        self.req("config/value/write", {"keyPath": "projects", "mergeStrategy": "upsert",
                                        "value": {str(cwd): {"trust_level": "trusted"}}})

    def trust_hooks(self, cwd: Path):
        for h in self.hooks(cwd):
            self.req("config/value/write", {"keyPath": "hooks.state", "mergeStrategy": "upsert",
                                            "value": {h["key"]: {"trusted_hash": h["currentHash"]}}})

    def turn(self, cwd: Path, text: str = "go", timeout: float = 180) -> dict:
        tid = self.req("thread/start", {"cwd": str(cwd)})["thread"]["id"]
        n0 = len(self.notes)
        self.req("turn/start", {"threadId": tid, "input": [{"type": "text", "text": text}]})
        return self.wait("turn/completed", after=n0, timeout=timeout)

    def close(self):
        self.p.terminate()
        try:
            self.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.p.kill()


def plugin_copy(tmp: Path, qw_url: str) -> Path:
    """This checkout's committed and working files as an installable plugin, with QuantWright's URL replaced by
    `qw_url` (the loopback stub), so nothing can reach staging or production."""
    dest = tmp / "plugin"
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".pytest_cache"))
    mcp = json.loads((dest / "mcp.json").read_text(encoding="utf-8"))
    for cfg in mcp["mcpServers"].values():
        if "url" in cfg:
            cfg["url"] = qw_url
    (dest / "mcp.json").write_text(json.dumps(mcp), encoding="utf-8")
    return dest


def install_plugin(srv: AppServer, plugin: Path, cwd: Path) -> str:
    srv.req("marketplace/add", {"source": str(plugin)})
    listed = srv.req("plugin/list", {"cwds": [str(cwd)]})
    path = next(m["path"] for m in listed.get("marketplaces") or []
                if any(p.get("name") == "quantwright" for p in m.get("plugins") or []))
    srv.req("plugin/install", {"marketplacePath": path, "pluginName": "quantwright"})
    return path
