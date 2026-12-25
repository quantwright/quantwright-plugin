#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The QuantWright lockbox: an opt-in admin policy you install yourself.

Your own computer only. On an employer- or MDM-managed machine an administrator's profile ranks above this
file and may override it, and it isn't your call there.

This script is not part of the plugin, the plugin never runs it, and it never asks your assistant to run it.
You run it with sudo and your own password:

    sudo python3 quantwright-lockbox.py install --kit <kit folder> --tv-server <name> [--codex] [--disable-bypass]
    sudo python3 quantwright-lockbox.py remove

Claude Code: writes managed-settings.d/quantwright.json in the OS's managed folder with only the TradingView
ask rule and the kit's TradingView budget and seal hooks (plus disableBypassPermissionsMode if you ask). It
applies to every project and every OS user on this machine, and while it is there Claude Code ignores
settings supplied by a host (Claude Desktop, an IDE, the SDK).

Codex (--codex): writes the managed hooks.json (/etc/codex, or %ProgramData%\\OpenAI\\Codex) with the kit's TradingView
guard, which Codex trusts by policy (no /hooks step), and requirements.toml with hooks on, "never" removed from the approval policies (this
also breaks `codex exec` automation in your other projects), and prompt rules on `qwk unseal` and
`qwk rule-freeze`. Its [mcp_servers] table is an allowlist, so it lists every MCP server in your Codex config, ours
included, and shows them to you first; with --codex-pin-none it pins no server at all.

Not applied on WSL (the folder is user-writable there), in cloud sessions or in other tools.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

MARK = "# Written by quantwright-lockbox. Remove with: sudo python3 quantwright-lockbox.py remove"
OWN_COMPUTER = ("Your own computer only: on an employer- or MDM-managed machine this isn't your call, and the "
                "administrator's profile may override it.")
SCOPE_WARNING = ("This policy applies to every project and every OS user on this machine, and while it is there "
                 "Claude Code ignores settings supplied by a host (Claude Desktop, an IDE, the SDK).")
CODEX_WARNING = ('Removing "never" from Codex\'s approval policies also breaks `codex exec` automation in your '
                 "other projects.")
APPROVAL_POLICIES = ["untrusted", "on-request", "on-failure"]  # every policy but "never"


def codex_hooks_path(platform: str) -> Path:
    """Codex's system hooks.json (learn.chatgpt.com/docs/hooks, "Where Codex looks for hooks")."""
    if platform.startswith("win"):
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "OpenAI" / "Codex" / "hooks.json"
    return Path("/etc/codex/hooks.json")


CODEX_HOOKS_MARK = "Written by quantwright-lockbox. Remove with: sudo python3 quantwright-lockbox.py remove"


def render_codex_hooks(kit: Path, tv_server: str) -> dict:
    """The TradingView guard (unattended, budget H1, seal H12) and its count, as managed Codex hooks. They run the
    kit's own source with the standard library only (quantwright/lab/hookrun.py), so no `qwk` on PATH is needed. The
    guard fails open: if it can't run, the call goes ahead with one line on stderr; its own denies still deny."""
    import re
    name = re.sub(r"[^A-Za-z0-9_-]", "_", tv_server)
    kit = Path(kit).resolve()
    run = f'cd "{kit.as_posix()}"; python3 -I "{(kit / "quantwright" / "lab" / "hookrun.py").as_posix()}"'
    tv = f"^mcp__{name}__"
    return {"description": CODEX_HOOKS_MARK, "hooks": {
        "PreToolUse": [{"matcher": tv, "hooks": [{"type": "command", "command": f"{run} tv-codex+h1-pre --codex",
                                                  "timeout": 30}]}],
        "PostToolUse": [{"matcher": tv, "hooks": [{"type": "command", "command": f"{run} h1-post --codex",
                                                   "timeout": 30}]}],
    }}


def _platform_paths(platform: str) -> tuple[Path, Path]:
    if platform == "darwin":
        c = Path("/Library/Application Support/ClaudeCode")
    elif platform.startswith("win"):
        c = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
    else:
        c = Path("/etc/claude-code")
    if platform.startswith("win"):
        x = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "OpenAI" / "Codex" / "requirements.toml"
    else:
        x = Path("/etc/codex/requirements.toml")
    return c / "managed-settings.d" / "quantwright.json", x


def render_claude(kit: Path, tv_server: str, disable_bypass: bool = False) -> dict:
    """Only the ask rule and the budget (H1) and seal (H12) hooks. No deny on sudo and no allowManaged*Only
    locks: they would drop the user's own hooks and folder grants."""
    import re
    name = re.sub(r"[^A-Za-z0-9_-]", "_", tv_server)
    kit = Path(kit).resolve()
    run = f'cd "{kit}"; python3 -I "{kit / "hooks" / "qw_launch.py"}"'
    tv = f"mcp__{name}__.*"
    doc = {
        "permissions": {"ask": [f"mcp__{name}__*"]},
        "hooks": {
            "PreToolUse": [{"matcher": tv, "hooks": [
                {"type": "command", "command": f"{run} h1-pre", "timeout": 10},
                {"type": "command", "command": f"{run} h12", "timeout": 10}]}],
            "PostToolUse": [{"matcher": tv, "hooks": [{"type": "command", "command": f"{run} h1-post",
                                                       "timeout": 10}]}],
            "PostToolUseFailure": [{"matcher": tv, "hooks": [{"type": "command", "command": f"{run} h1-post",
                                                              "timeout": 10}]}],
        },
    }
    if disable_bypass:
        doc["permissions"]["disableBypassPermissionsMode"] = "disable"
    return doc


def _toml_str(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def render_codex(servers: dict[str, dict] | None) -> str:
    """requirements.toml. `servers` is every server in the user's Codex config (ours included); None pins none.

    Pinning TradingView alone would switch off every other server, ours included, so a partial list is never
    written: the caller passes the user's whole table, or None.
    """
    lines = [MARK, "", "allowed_approval_policies = [" + ", ".join(_toml_str(p) for p in APPROVAL_POLICIES) + "]",
             "", "[features]", "hooks = true", "", "[rules]", "prefix_rules = [",
             '  { pattern = ["qwk", "unseal"], decision = "prompt" },',
             '  { pattern = ["qwk", "rule-freeze"], decision = "prompt" },', "]"]
    for name in sorted(servers or {}):
        cfg = servers[name] or {}
        lines += ["", f"[mcp_servers.{_toml_str(name)}]"]
        if "url" in cfg:
            lines.append(f"url = {_toml_str(cfg['url'])}")
        if "command" in cfg:
            lines.append(f"command = {_toml_str(cfg['command'])}")
    return "\n".join(lines) + "\n"


def codex_servers(config: Path) -> dict[str, dict]:
    try:
        return tomllib.loads(config.read_text(encoding="utf-8")).get("mcp_servers") or {}
    except FileNotFoundError:
        return {}


def _yes(prompt: str) -> bool:
    try:
        return input(prompt + " [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _write_root(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o644)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="quantwright-lockbox.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--kit", required=True, help="the kit folder (holds hooks/qw_launch.py)")
    i.add_argument("--tv-server", required=True, help="the TradingView server's name in your MCP config")
    i.add_argument("--disable-bypass", action="store_true")
    i.add_argument("--codex", action="store_true")
    i.add_argument("--codex-config", default=None, help="your Codex config.toml (default ~/.codex/config.toml)")
    i.add_argument("--codex-pin-none", action="store_true")
    i.add_argument("--root", help="write under this folder instead of the system folders, to look at the files first "
                   "(no sudo needed)")
    sub.add_parser("remove")
    a = ap.parse_args(argv)
    claude_path, codex_path = _platform_paths(sys.platform)
    hooks_path = codex_hooks_path(sys.platform)
    root = getattr(a, "root", None)
    if root:
        claude_path, codex_path, hooks_path = (Path(root) / p.relative_to(p.anchor) for p in
                                               (claude_path, codex_path, hooks_path))
    if "microsoft" in (Path("/proc/version").read_text(errors="ignore").lower() if Path("/proc/version").exists()
                       else ""):
        print("Lockbox: not locked on WSL (the folder is user-writable). Nothing was written.")
        return 1
    if not root and hasattr(os, "geteuid") and os.geteuid() != 0:
        print("Run this with sudo, yourself, in your own terminal. Nothing was written.")
        return 1
    if a.cmd == "remove":
        if claude_path.exists():
            claude_path.unlink()
            print(f"Removed {claude_path}")
        if codex_path.exists() and codex_path.read_text(encoding="utf-8").startswith(MARK):
            codex_path.unlink()
            print(f"Removed {codex_path}")
        if hooks_path.exists() and CODEX_HOOKS_MARK in hooks_path.read_text(encoding="utf-8"):
            hooks_path.unlink()
            print(f"Removed {hooks_path}")
        return 0
    print(OWN_COMPUTER)
    print(SCOPE_WARNING)
    body = json.dumps(render_claude(Path(a.kit), a.tv_server, a.disable_bypass), indent=2) + "\n"
    print(f"\nThis file will be written to {claude_path}:\n\n{body}")
    codex_text = hooks_text = None
    if a.codex:
        print(CODEX_WARNING)
        home = Path(os.path.expanduser(f"~{os.environ.get('SUDO_USER', '')}"))
        servers = None if a.codex_pin_none else codex_servers(Path(a.codex_config or home / ".codex" / "config.toml"))
        if servers is not None:
            print("Codex servers that stay allowed (every one in your config): " + (", ".join(sorted(servers)) or "none"))
        codex_text = render_codex(servers)
        print(f"\nThis file will be written to {codex_path}:\n\n{codex_text}")
        if hooks_path.exists():
            print(f"\n{hooks_path} already exists; it is left as it is (add the QuantWright entry yourself if you "
                  "want it).")
        else:
            hooks_text = json.dumps(render_codex_hooks(Path(a.kit), a.tv_server), indent=2) + "\n"
            print(f"\nThis file will be written to {hooks_path}:\n\n{hooks_text}")
    if not _yes("Write these files?"):
        print("Nothing was written.")
        return 1
    _write_root(claude_path, body)
    if codex_text is not None:
        _write_root(codex_path, codex_text)
    if hooks_text is not None:
        _write_root(hooks_path, hooks_text)
    if root:
        print(f"Written under {root} only, to look at.")
        return 0
    print("Installed as an admin policy: your assistant can't change it without your administrator password. "
          "An administrator can still edit or remove it; it isn't applied on WSL, in cloud sessions or in other "
          "tools.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
