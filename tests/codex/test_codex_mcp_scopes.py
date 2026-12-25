# SPDX-License-Identifier: MIT
"""Our sign-in refuses the metadata scopes Codex asks for by default, so every [mcp_servers.quantwright]
entry the kit prints or documents names the scopes Codex should request (a local test showed this key narrows Codex
0.163.0's request).

The scopes live in the connector's own entry (the block the user writes, and the plugin's
mcp.json, which Codex 0.163.0 reads: seen in a model-free run against a loopback OAuth stub), so the sign-in is the plain `codex mcp login quantwright`, then `codex mcp list` to see it took. The
`--scopes` login is only the recovery after `codex mcp add`, which rewrites the block without its scopes line."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from quantwright.lab import codex

ROOT = Path(__file__).resolve().parents[2]
SCOPES = ["openid", "profile", "email", "offline_access"]
SCOPES_LINE = 'scopes = ["openid","profile","email","offline_access"]'
PLAIN = "`codex mcp login quantwright`"
LIST = "`codex mcp list` shows OAuth for quantwright"
WARN = "Don't run `codex mcp add quantwright` afterwards: it replaces the block and drops the scopes line."
RECOVER = "Already ran `codex mcp add`? Run `codex mcp login quantwright --scopes openid,profile,email,offline_access`."


def _printed() -> str:
    return codex.config_text("tradingview")


def _doc() -> str:
    return (ROOT / "docs" / "codex-onboarding.md").read_text(encoding="utf-8")


def _flat(t: str) -> str:
    return " ".join(t.split())


def _quantwright_table(text: str) -> dict:
    block = text[text.index("[mcp_servers.quantwright]"):]
    table = []
    for l in (l.strip() for l in block.splitlines()[1:]):
        if not re.match(r"^[a-z_]+ = ", l):
            break
        table.append(l)
    return tomllib.loads("\n".join(table))


def test_the_printed_config_lines_carry_the_scopes():
    t = _quantwright_table(_printed())
    assert t == {"url": "https://quantwright.com/api/mcp", "scopes": SCOPES}


def test_the_onboarding_doc_carries_the_same_scopes():
    blocks = [b for b in re.findall(r"```toml\n(.*?)```", _doc(), re.S) if "[mcp_servers.quantwright]" in b]
    assert blocks and all(tomllib.loads(b)["mcp_servers"]["quantwright"]["scopes"] == SCOPES for b in blocks)


def test_the_plugins_codex_connector_carries_the_scopes():
    """Codex reads `scopes` from a plugin's mcp.json (0.163.0, proven model-free), so the plugin's own sign-in is plain."""
    entry = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["quantwright"]
    assert entry == {"type": "http", "url": "https://quantwright.com/api/mcp", "scopes": SCOPES}


def test_a_block_with_scopes_is_followed_by_the_plain_login_then_the_list_check():
    for name, text in (("printed", _printed()), ("doc", _doc())):
        t = _flat(text)
        block = t.index(SCOPES_LINE)
        login = t.index(PLAIN, block)
        assert block < login < t.index(LIST, login) < t.index(WARN, login) < t.index(RECOVER, login), name
        assert "if it still says Not logged in, run the login again" in t, name


def test_the_plugin_route_is_the_plain_login_then_the_list_check():
    t = _flat(_doc())
    plugin = t[t.index("QuantWright's connector from the plugin"):t.index("## The settings Codex needs from you")]
    assert PLAIN in plugin and LIST in plugin and "--scopes" not in plugin
    printed = _flat(_printed())
    plugin = printed[printed.index("QuantWright's connector comes with the plugin"):printed.index("Without the plugin")]
    assert PLAIN in plugin and LIST in plugin and "--scopes" not in plugin


def test_the_scoped_login_is_only_the_recovery_line_and_add_is_no_route():
    for name, text in (("printed", _printed()), ("doc", _doc())):
        t = _flat(text)
        assert t.count("--scopes") == t.count(RECOVER) == 1, name
        assert len(re.findall(r"codex mcp add quantwright(?![-\w])", t)) == t.count(WARN) == 1, name
        assert "Clerk" not in t and "invalid_scope" not in t, name


def test_no_unscoped_login_without_a_scopes_block():
    """Every kit text that gives a QuantWright login also gives the scopes block it relies on; no other file names one."""
    hits = []
    for p in ROOT.rglob("*"):
        if (p.is_file() and p.suffix in {".md", ".py", ".json", ".toml", ".txt"} and ".git" not in p.parts
                and "tests" not in p.parts and "release" not in p.parts and "egg-info" not in str(p)):
            if "codex mcp login quantwright" in p.read_text(encoding="utf-8", errors="ignore"):
                hits.append(p.relative_to(ROOT).as_posix())
    assert sorted(hits) == ["docs/codex-onboarding.md", "quantwright/lab/codex.py"], hits
    for text in (_printed(), _doc()):
        assert SCOPES_LINE in text
