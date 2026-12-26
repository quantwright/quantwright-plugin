# SPDX-License-Identifier: MIT
"""Fixtures for the lab and hook tests: a real lab folder made from the shipped templates, and hook calls."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "templates" / "lab"


def make_lab(path: Path, tv_server: str | None = "tradingview", tv_plan: str = "", extra: str = "") -> Path:
    """A lab as init leaves it: .quant/lab.toml from the shipped template, LAB.md, and .mcp.json."""
    (path / ".quant").mkdir(parents=True, exist_ok=True)
    text = (TEMPLATES / "lab.toml.template").read_text(encoding="utf-8")
    text = text.replace('kit_version = ""', 'kit_version = "0.1.3"')
    if tv_plan:
        text = text.replace('tv_plan = ""', f'tv_plan = "{tv_plan}"')
    if extra:
        text = text.replace("[files]", extra + "\n[files]")
    (path / ".quant" / "lab.toml").write_text(text, encoding="utf-8")
    (path / ".quant" / "LAB.md").write_text((TEMPLATES / "LAB.md").read_text(encoding="utf-8"), encoding="utf-8")
    if tv_server:
        (path / ".mcp.json").write_text(json.dumps({"mcpServers": {
            tv_server: {"command": "npx", "args": ["tradingview-mcp"]},
            "quantwright": {"type": "http", "url": "https://quantwright.com/api/mcp"}}}), encoding="utf-8")
    return path


def env_for(tmp: Path) -> dict:
    return {"CLAUDE_PLUGIN_DATA": str(tmp / "plugin-data"), "QWK_HOME": str(tmp / "qwk-home"),
            "CLAUDE_PROJECT_DIR": ""}


def call(tool: str, lab: Path, tool_input: dict | None = None, session: str = "s1", **kw) -> str:
    ev = {"session_id": session, "cwd": str(lab), "tool_name": tool, "tool_input": tool_input or {}}
    ev.update(kw)
    return json.dumps(ev)


def snapshot(folder: Path) -> dict[str, str]:
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def decision(out: str) -> str | None:
    if not out.strip():
        return None
    return (json.loads(out).get("hookSpecificOutput") or {}).get("permissionDecision")


def reason(out: str) -> str:
    return (json.loads(out).get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")


def context(out: str) -> str:
    return (json.loads(out).get("hookSpecificOutput") or {}).get("additionalContext", "") if out.strip() else ""


PINE = '//@version=6\nstrategy("x")\nplot(close)\n'
TV = "mcp__tradingview__run_pine_backtest"
QW = "mcp__plugin_quantwright_quantwright__"
os.environ.setdefault("QW_TESTS", "1")


def vendor_file(env: dict) -> Path:
    """A raw file of a vendor whose licence isn't read as letting rows into an AI conversation, as `qwk data add` leaves it."""
    home, text = Path(env["QWK_HOME"]), "vendor rows"
    raw = home / "raw" / hashlib.sha256(text.encode()).hexdigest()
    version = home / "datasets" / "db" / "v1"
    for d in (raw.parent, version):
        d.mkdir(parents=True, exist_ok=True)
    raw.write_text(text)
    (version / "manifest.json").write_text(json.dumps({"licence_row": "databento", "recipe_run": {"raw_sha256": raw.name}}))
    return raw
