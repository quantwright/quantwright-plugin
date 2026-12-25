# SPDX-License-Identifier: MIT
"""Validate --strict, the core-only manifest, the Pine LSP,
the PineForge notice."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))
sys.path.insert(0, str(ROOT / "release"))
sys.path.insert(0, str(ROOT / "pine" / "lsp"))
sys.path.insert(0, str(ROOT / "tests"))

import build_core  # noqa: E402
import qw_pine_lsp  # noqa: E402
import validate_plugin  # noqa: E402

BAD_PINE = "//@version=5\nstrategy('x')\nx = request.security(syminfo.tickerid, 'D', close, lookahead=barmerge.lookahead_on)\n"
CLEAN_PINE = "//@version=5\nstrategy('x')\nx = ta.sma(close, 5)\n"


def _copy(tmp_path: Path) -> Path:
    dst = tmp_path / "kit"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"))
    return dst


# ---- validate --strict ----
def test_strict_passes_on_the_kit():
    assert validate_plugin.errors(ROOT) == []


def test_strict_cli_exit_codes():
    ok = subprocess.run([sys.executable, str(ROOT / "release/validate_plugin.py"), "--strict"], capture_output=True, text=True)
    assert ok.returncode == 0
    assert subprocess.run([sys.executable, str(ROOT / "release/validate_plugin.py")], capture_output=True).returncode == 2


def test_strict_catches_a_long_skill_description(tmp_path):
    kit = _copy(tmp_path)
    f = kit / "skills" / "check" / "SKILL.md"
    f.write_text(f.read_text().replace("description: ", "description: " + "x" * 400 + " ", 1))
    assert any("over 300" in e for e in validate_plugin.errors(kit))


def test_strict_catches_a_missing_lsp_script(tmp_path):
    kit = _copy(tmp_path)
    (kit / "pine/lsp/qw_pine_lsp.py").unlink()
    assert any("lspServers.pine" in e for e in validate_plugin.errors(kit))


def test_ci_runs_it():
    assert "release/validate_plugin.py --strict" in (ROOT / ".github/workflows/ci.yml").read_text()


# ---- core-only manifest ----
def test_core_bundle_lists_only_core_files():
    names = set(build_core.core_files(ROOT))
    assert ".claude-plugin/plugin.json" in names
    for n in names:
        assert n.startswith("skills/") or n in (".claude-plugin/plugin.json", "LICENSE", "README.md",
                                                "THIRD-PARTY-NOTICES.md", "TRADEMARKS.md"), n
    assert not any(n.startswith(("hooks/", "quantwright/", "pine/", "lens/")) for n in names)


def test_core_manifest_has_skills_and_connector_only():
    m = json.loads((ROOT / "release/core-only-plugin.json").read_text())
    assert list(m["mcpServers"]) == ["quantwright"]
    for k in ("hooks", "lspServers", "commands", "agents", "engines"):
        assert k not in m
    assert "qwk" not in json.dumps(m)
    assert "Authorization" not in json.dumps(m)


def test_core_zip_has_no_hook_or_qwk_file(tmp_path):
    import zipfile
    dest = tmp_path / "core.zip"
    build_core.build(dest, ROOT)
    names = zipfile.ZipFile(dest).namelist()
    assert ".claude-plugin/plugin.json" in names
    assert not any(n.startswith(("hooks/", "quantwright/", "pine/")) for n in names)
    m = json.loads(zipfile.ZipFile(dest).read(".claude-plugin/plugin.json"))
    assert m["name"] == "quantwright-core"


def test_strict_catches_a_hook_in_the_core_manifest(tmp_path):
    kit = _copy(tmp_path)
    p = kit / "release/core-only-plugin.json"
    m = json.loads(p.read_text())
    m["hooks"] = "hooks/hooks.json"
    p.write_text(json.dumps(m))
    assert any("holds hooks" in e for e in validate_plugin.errors(kit))


# ---- the Pine language server ----
def _frame(msg: dict) -> bytes:
    b = json.dumps(msg).encode()
    return b"Content-Length: " + str(len(b)).encode() + b"\r\n\r\n" + b


def _session(*msgs: dict) -> list[dict]:
    out = io.BytesIO()
    qw_pine_lsp.serve(io.BytesIO(b"".join(_frame(m) for m in msgs)), out)
    data, res = out.getvalue(), []
    while data:
        head, _, rest = data.partition(b"\r\n\r\n")
        n = int(head.split(b":")[1])
        res.append(json.loads(rest[:n]))
        data = rest[n:]
    return res


def _lines_from_lint(src: str) -> list[tuple[str, int]]:
    from pine import lint
    res = lint.lint_text(src, "pine", lint.load_rules(lint.default_rules_path()))
    return [(f["id"], f["line"]) for f in res["findings"]]


def test_lsp_diagnostics_equal_qwk_lint_on_the_shared_fixtures():
    fixtures = sorted((ROOT / "pine/tests").rglob("*.pine")) + sorted((ROOT / "lens/fixtures/strategies").glob("*.pine"))
    assert fixtures
    for f in fixtures:
        src = f.read_text(encoding="utf-8")
        got = [(d["code"], d["range"]["start"]["line"] + 1) for d in qw_pine_lsp.diagnostics(src)]
        assert got == _lines_from_lint(src), f.name
    # the planted look-ahead is flagged through the real protocol
    msgs = _session({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "method": "textDocument/didOpen",
                     "params": {"textDocument": {"uri": "file:///a.pine", "text": BAD_PINE}}},
                    {"jsonrpc": "2.0", "method": "textDocument/didChange",
                     "params": {"textDocument": {"uri": "file:///a.pine"}, "contentChanges": [{"text": CLEAN_PINE}]}},
                    {"jsonrpc": "2.0", "id": 2, "method": "shutdown"}, {"jsonrpc": "2.0", "method": "exit"})
    assert msgs[0]["result"]["capabilities"]["textDocumentSync"]["openClose"] is True
    first, second = msgs[1]["params"]["diagnostics"], msgs[2]["params"]["diagnostics"]
    assert first and first[0]["code"].startswith("PINE-LA") and first[0]["range"]["start"]["line"] == 2
    assert second == []


def test_lsp_entry_points_at_the_script():
    m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    s = m["lspServers"]["pine"]
    assert s["extensionToLanguage"] == {".pine": "pine"}
    assert s["command"] == "uv"
    isolated, script = s["args"][-2:]
    assert isolated == "-I" and (ROOT / script.replace("${CLAUDE_PLUGIN_ROOT}/", "")).is_file()


def test_lsp_process_speaks_over_stdio():
    p = subprocess.run([sys.executable, "-I", str(ROOT / "pine/lsp/qw_pine_lsp.py")], capture_output=True, timeout=30,
                       input=_frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                       + _frame({"jsonrpc": "2.0", "id": 2, "method": "shutdown"}) + _frame({"jsonrpc": "2.0", "method": "exit"}))
    assert p.returncode == 0 and b"qwk-pine-lsp" in p.stdout


def test_lsp_licence_check_is_recorded_and_uses_no_third_party_data():
    note = (ROOT / "pine/lsp/LICENCE-CHECK.md").read_text()
    assert "No data from any banned third-party Pine tooling" in note and "no network call" in note
    src = (ROOT / "pine/lsp/qw_pine_lsp.py").read_text()
    assert "import requests" not in src and "urllib" not in src and "socket" not in src


# ---- the PineForge notice ----
def test_no_notice_file_names_pineforge_while_no_probe_ships():
    shipped_probes = [p for p in ROOT.rglob("*") if p.is_file() and "pineforge" in p.as_posix().lower()
                      and ".git/" not in p.as_posix() and "km1" not in p.parts]
    named = [p.name for p in ROOT.glob("*.md") if "pineforge" in p.read_text(encoding="utf-8").lower()]
    if not shipped_probes:
        assert named == []
    else:  # the other branch: probes ship, so the notice must name them
        assert "THIRD-PARTY-NOTICES.md" in named

