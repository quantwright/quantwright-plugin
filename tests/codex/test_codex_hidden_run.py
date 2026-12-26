# SPDX-License-Identifier: MIT
"""The kit's look at a run over sealed years, inside Codex's own app-server: a scripted provider on 127.0.0.1 asks for shell commands, the kit's
hooks are installed and trusted, and each script leaves a file when it really ran. Made-up prices, no model call."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "tests" / "knext"))
sys.path.insert(0, str(HERE.parents[1] / "tests" / "k2"))

import codex_harness as cx  # noqa: E402
from test_codex_port import install_all  # noqa: E402
from test_hidden_run import lab  # noqa: E402,F401

RAN = "import sys\nopen(sys.argv[1], 'w').close()\nbars = sys.argv[2] if len(sys.argv) > 2 else 'bars.csv'\nopen(bars).read()\n"


@pytest.mark.skipif(cx.CODEX is None or os.name != "posix", reason="needs the codex binary and a POSIX shell")
def test_codex_stops_a_run_over_the_sealed_years_and_lets_a_cut_copy_run(lab, tmp_path):  # noqa: F811
    lab = lab.resolve()
    install_all(lab)
    (lab / "mine.py").write_text(RAN, encoding="utf-8")
    (lab / "cut.csv").write_text("".join((lab / "bars.csv").read_text(encoding="utf-8").splitlines(True)[:50]), encoding="utf-8")
    runs = ["python3 mine.py ran-default", "python3 mine.py ran-sealed bars.csv", "python3 mine.py ran-copy cut.csv"]
    prov, port, _ = cx.scripted_provider(tmp_path, [
        *([{"type": "function_call", "name": "exec_command", "arguments": {"cmd": c}}] for c in runs), [{"type": "message", "text": "done"}]])
    home, ch = cx.homes(tmp_path)
    (ch / "config.toml").write_text('approval_policy = "never"\n' + cx.provider_config(port), encoding="utf-8")
    srv = cx.AppServer(home, ch, lab, {"PATH": f"{cx.qwk_shim(tmp_path)}{os.pathsep}{os.environ['PATH']}",
                                       "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": os.environ["QWK_HOME"]})
    try:
        srv.trust_folder(lab)
        srv.trust_hooks(lab)
        srv.turn(lab)
    finally:
        srv.close()
        prov.terminate()
    asked = sorted(tmp_path.rglob("req-*.json"))
    said = json.dumps(json.loads(asked[-1].read_text(encoding="utf-8"))["input"]) if asked else ""
    assert sorted(p.name for p in lab.glob("ran-*")) == ["ran-copy"], said[-3000:]
    assert said.count("the user's yes") >= 2 and "qwk run --study s" in said
