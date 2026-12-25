# SPDX-License-Identifier: MIT
"""The kit's Codex setup tells the user to turn on Codex's per-tool
approval for TradingView's tools. `qwk lab codex-hook install` prints the config.toml lines, whether it writes the hook
file or leaves it alone, and docs/codex-onboarding.md carries the same lines."""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))

from k2_fixtures import make_lab  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402

POLICY = 'approval_policy = "on-request"'
PROMPT = 'default_tools_approval_mode = "prompt"'


def _install(lab: Path, server: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), "--server", server], out=out, err=err)
    return code, out.getvalue() + err.getvalue()


@pytest.mark.parametrize("server", ["tradingview", "tv_desktop"])
def test_codex_hook_install_prints_the_approval_lines_for_the_users_tradingview_server(tmp_path, server):
    lab = make_lab(tmp_path / "lab")
    for attempt in ("Wrote", "Left alone"):  # first run writes the hook file, the second leaves it alone
        code, text = _install(lab, server)
        assert code == 0 and attempt in text, text
        assert POLICY in text and PROMPT in text, text
        table = text.index(f"[mcp_servers.{server}]")
        assert table < text.index(PROMPT), text  # the prompt line belongs to the TradingView server's own table


def test_codex_onboarding_doc_gives_the_same_lines():
    doc = (ROOT / "docs" / "codex-onboarding.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```toml\n(.*?)```", doc, re.S)
    assert any(POLICY in b and PROMPT in b and "[mcp_servers." in b for b in blocks), blocks
