# SPDX-License-Identifier: MIT
"""Reading the lockbox's state. This module only reads: the kit never writes an admin policy.

The lockbox is a separate step the user runs on their own computer with `sudo` (the script lives in the
kit repository's `lockbox/` folder, outside the plugin). `qwk lab lock` prints how to run it; `qwk lab
unlock` prints the command that removes it. Neither writes anything.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

LABEL = ("Installed as an admin policy: your assistant can't change it without your administrator password. "
         "An administrator can still edit or remove it; it isn't applied on WSL, in cloud sessions or in other "
         "tools.")
WSL = "Lockbox: not locked on WSL (the folder is user-writable)."
CLOUD = "Lockbox: not locked in a cloud session."
NOT_INSTALLED = "Lockbox not installed ({reason}). Your guards are the normal ones (best effort)."
SCRIPT = "lockbox/quantwright-lockbox.py"


def managed_dir(platform: str | None = None) -> Path:
    platform = platform or sys.platform
    if platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if platform.startswith("win"):
        return Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
    return Path("/etc/claude-code")


def claude_policy_path(platform: str | None = None) -> Path:
    return managed_dir(platform) / "managed-settings.d" / "quantwright.json"


def codex_policy_path(platform: str | None = None) -> Path:
    platform = platform or sys.platform
    if platform.startswith("win"):
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "OpenAI" / "Codex" / "requirements.toml"
    return Path("/etc/codex/requirements.toml")


def is_wsl(proc_version: Path = Path("/proc/version")) -> bool:
    try:
        return "microsoft" in proc_version.read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def status(path: Path | None = None, wsl: bool | None = None, cloud: bool | None = None) -> str | None:
    """The guard line's lockbox part, or None when no lockbox file is there (H8 then shows the normal line).

    Only the exact label, never a stronger word, and only for a file that
    is owned by root and writable by no one else. A user-owned file is reported as not installed.
    """
    path = path or claude_policy_path()
    wsl = is_wsl() if wsl is None else wsl
    cloud = (os.environ.get("CLAUDE_CODE_REMOTE") == "true") if cloud is None else cloud
    if wsl:
        return WSL if path.exists() else None
    if cloud:
        return CLOUD
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    except OSError as e:
        return NOT_INSTALLED.format(reason=f"can't read the policy file: {e.strerror}")
    if hasattr(os, "getuid"):
        if st.st_uid != 0:
            return NOT_INSTALLED.format(reason="the policy file isn't owned by root")
        if st.st_mode & 0o022:
            return NOT_INSTALLED.format(reason="the policy file can be changed without the administrator password")
    return LABEL


def lock_text() -> str:
    return ("The lockbox is a separate step you run yourself, on your own computer only (an employer- or "
            "MDM-managed machine may override it, and it isn't your call there). It is not part of the plugin, "
            f"and the kit never runs it. Get `{SCRIPT}` from the kit's repository, read it, then run:\n"
            f"  sudo python3 {Path(SCRIPT).name} install --kit <path to the kit> --tv-server <name>\n"
            "It shows the file before it writes anything. To take it away later: qwk lab unlock")


def unlock_text(platform: str | None = None) -> str:
    c, x = claude_policy_path(platform), codex_policy_path(platform)
    pre = "sudo " if not (platform or sys.platform).startswith("win") else ""
    how = ("Run this yourself (it asks for your administrator password):" if pre else
           "Run this yourself in an administrator terminal:")
    return (f"{how}\n  {pre}python3 {Path(SCRIPT).name} remove\n"
            f"It removes {c} and, only if the lockbox wrote it, {x}.")
