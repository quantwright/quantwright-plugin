# SPDX-License-Identifier: MIT
"""The count band for the status line and the plan-versus-done line.

"N 23 (20 counted · 3 logged) · hidden years: unopened · TradingView: 3 of 10 left today (our count) · server:
147 runs left today · room left: <typed limits>". "counted" is the server's count from the cached header;
"logged" is what this machine logged. Parts with nothing behind them are left out, never guessed.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from . import graph
from .common import TV_CAPS, find_lab, parse_iso, plugin_data, read_json, read_lab, utcnow
from .common import SERVER_STATE
from ..util import shown


def tv_count_today(env: dict | None = None, now: dt.datetime | None = None) -> int:
    day = (now or utcnow()).date().isoformat()
    return int((read_json(plugin_data(env) / "tv-budget" / f"{day}.json", {}) or {}).get("count", 0))


def tv_cap(cfg: dict) -> int | None:
    return TV_CAPS.get(str(cfg.get("tv_plan", "")).strip().lower())


def _hidden_years(rs: dict) -> str:
    ho = rs.get("hold_out") or rs.get("holdout")
    if isinstance(ho, dict):
        ho = ho.get("state") or ho.get("status")
    return str(ho) if ho else "none set"


def band(lab: Path, env: dict | None = None, now: dt.datetime | None = None) -> str:
    lab = Path(lab)
    now = now or utcnow()
    cfg = read_lab(lab)
    st = read_json(lab / SERVER_STATE, {}) or {}
    rs = st.get("research_state") or {}
    x = graph.server_n(lab)
    y = graph.tries(lab)
    parts = [f"N {(x or 0) + y} ({x} counted · {y} logged)" if x is not None else  # never "0 counted" unread
             f"N {y} (server count not read here · {y} logged)"]
    from ..records import changed_by_hand
    broken = changed_by_hand(lab)
    if broken:
        parts.append(broken)
    hidden = _hidden_years(rs)
    if hidden == "none set":  # not from the server: the lab's own record
        from .. import hiddenyears
        hidden = hiddenyears.band_text(lab) or hidden
    parts.append(f"hidden years: {hidden}")
    if cfg.get("tv_server"):
        used, cap = tv_count_today(env, now), tv_cap(cfg)
        parts.append(f"TradingView: {max(cap - used, 0)} of {cap} left today (our count)" if cap else
                     f"TradingView: {used} used today (our count; plan not entered)")
    if isinstance(rs.get("runs_left_today"), int):
        parts.append(f"server: {rs['runs_left_today']} runs left today")
    if cfg.get("typed_limits"):
        parts.append(f"room left: {cfg['typed_limits']}")
    line = " · ".join(parts)
    updated = st.get("updated_at")
    if updated and now - parse_iso(updated) > dt.timedelta(hours=24):
        line += f" · server counts as of {parse_iso(updated).date().isoformat()}"
    return line


def plan_vs_done(planned: int, ran: int) -> str:
    """"Planned 20 versions, ran 23: 3 more than planned."."""
    if ran > planned:
        return f"Planned {planned} versions, ran {ran}: {ran - planned} more than planned."
    if ran < planned:
        return f"Planned {planned} versions, ran {ran}: {planned - ran} fewer than planned."
    return f"Planned {planned} versions, ran {ran}: as planned."


# ---- installing the band ----
def status_line() -> dict:
    """The status line is not started from the agent's shell, so after the plugin install alone it finds no `qwk` on PATH:
    then it gets the full path of the plugin's own `scripts/qwk`. It runs without the user's PYTHONPATH
    (a POSIX shell only), so qwk loads the kit's own modules."""
    import os
    import shlex
    from ..kitroot import KIT_ROOT
    from .hookrun import find
    own = KIT_ROOT / "scripts" / "qwk"
    found = find("qwk", os.environ.get("PATH"))
    installed = found and Path(found).resolve() != own.resolve()
    qwk = "qwk" if installed or not own.is_file() else shlex.quote(own.as_posix())
    return {"type": "command", "command": ("PYTHONPATH= " if os.name == "posix" else "") + qwk + " lab band"}


CODEX_STEPS = ("Codex (0.171 or later): its status line comes from an MCP provider. Run `codex mcp add quantwright-band -- "
               "qwk lab band mcp`, turn on Custom status line in /experimental, restart Codex, then pick "
               "QuantWright in /statusline. Older Codex has no custom status line.")


def install(lab: Path) -> tuple[int, str]:
    """Writes `statusLine` into the lab's `.claude/settings.json` only where none is set, keeping every other entry.
    Exit 0 written or left alone, 1 nothing written (not a lab, or a settings file that isn't a JSON object)."""
    from .guard import GuardError, _dump, _load_settings, _settings_path
    lab = Path(lab).resolve()
    if not (lab / ".quant" / "lab.toml").is_file():
        from .guard import NO_LAB
        return 1, NO_LAB
    path = _settings_path(lab)
    try:
        doc = _load_settings(path) or {}
    except GuardError as e:
        return e.code, e.text
    if "statusLine" in doc:
        return 0, (f"Left alone: .claude/settings.json already has a statusLine ({json.dumps(doc['statusLine'])}); it was "
                   f"not changed. To show the band there, run `qwk lab band` from it.\n{CODEX_STEPS}")
    doc["statusLine"] = status_line()
    try:
        _dump(path, doc)
    except OSError as e:
        return 1, f"Can't write to {shown(path)}: {e.strerror or e}. Nothing was written."
    return 0, f"Wrote statusLine to .claude/settings.json: Claude Code shows the band under the prompt.\n{CODEX_STEPS}"


# ---- the band as a Codex status line provider (MCP over stdio; Codex 0.171+) ----
URI = "ui://quantwright/band"
TOOL = {"name": "band", "title": "QuantWright", "description": "The lab's count band in the Codex footer.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}}}


def provider_reply(method: str, params: dict) -> dict:
    """One answer of the provider. The footer is a plain string (every Codex that has custom status lines renders
    it); outside a lab the tree is null, which clears the footer."""
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}, "resources": {}}, "serverInfo": {"name": "quantwright-band", "version": "1"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        return {"content": [{"type": "text", "text": f"The QuantWright band is the resource {URI}."}]}
    if method == "resources/list":
        return {"resources": [{"name": "band", "uri": URI, "mimeType": "application/json"}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("unknown resource")
        state = (params.get("_meta") or {}).get("com.openai/codex-statusline-state") or {}
        cwd = ((state.get("thread") or {}).get("workspace") or {}).get("cwd")
        lab = find_lab(cwd) if cwd else None
        tree = band(lab) if lab else None
        return {"contents": [{"uri": URI, "mimeType": "application/json", "text": json.dumps(tree, ensure_ascii=False)}]}
    raise KeyError(method)


def serve(stdin, stdout) -> int:
    """Newline-delimited JSON-RPC over stdio, as Codex's status line providers speak it."""
    for line in stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        if not isinstance(req, dict) or "id" not in req:
            continue
        reply = {"jsonrpc": "2.0", "id": req["id"]}
        try:
            reply["result"] = provider_reply(str(req.get("method")), req.get("params") or {})
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except Exception as e:  # a band that can't be read clears nothing else: Codex shows the error in the footer
            reply["error"] = {"code": -32602, "message": type(e).__name__}
        stdout.write(json.dumps(reply) + "\n")
        stdout.flush()
    return 0
