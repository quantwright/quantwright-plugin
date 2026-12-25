# SPDX-License-Identifier: MIT
"""The three-step hook-level pre-flight, run as hook calls in a turn-like environment. No model, no network of its own.

    python release/l2_preflight.py [--plugin DIR] [--python PY] [--path PATH] [--settings JSON | --twin]

a. `hooks.json`'s SessionStart `venv` command: exit 0, no `couldn't run` and no install line in the output, the venv built under
   `$CLAUDE_PLUGIN_DATA/venv`, and nothing written outside the data folder (the temp HOME and the project are unchanged).
b. the `h8` command with cwd = a lab made by the kit's own `qwk lab init-file`: stdout starts `QuantWright lab (kit`.
c. the exact `h2` PreToolUse command (`uv run -q ... qw_launch.py h2`) on a QuantWright `run_backtest` with a planted field:
   `permissionDecision: "deny"`.

The commands are read from hooks.json and run through `sh -c` with CLAUDE_PLUGIN_ROOT and CLAUDE_PLUGIN_DATA set, HOME a fresh
temp folder and PATH as given. `--settings '{"disableAllHooks": true}'` does what Claude Code does with that setting: no hook
runs. `--twin` is that run, and exits 0 only if the pre-flight FAILED under it (the steps' asserts bite). Exit 1 = a step failed.
Standard library only; step c and a real venv build need `uv` on --path.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIPWIRES = ("couldn't run (", "isn't a QuantWright lab", "QuantWright's guard needs `qwk`", "uv tool install quantwright")
BACKTEST = "mcp__plugin_quantwright_quantwright__run_backtest"
PLANTED = {"name": "Net Profit: 12.5%"}  # a report figure as TradingView writes it (H2 denies it; its session is the one h2 knows as a probe)


def hook_command(plugin: Path, event: str, last_arg: str) -> str:
    """The command of the hooks.json entry for `event` whose command ends in ` <last_arg>`."""
    doc = json.loads((plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for group in doc["hooks"].get(event, []):
        for h in group["hooks"]:
            if h["command"].endswith(f" {last_arg}"):
                return h["command"]
    raise LookupError(f"no {event} hook ending in {last_arg!r} in hooks.json")


def run_hook(command: str, event: dict, env: dict, cwd: Path, settings: dict):
    """(exit code, stdout, stderr) of one hook command. With `disableAllHooks` it is not run: as in Claude Code, nothing happens."""
    if settings.get("disableAllHooks"):
        return 0, "", ""
    r = subprocess.run(["sh", "-c", command], input=json.dumps(event), env=env, cwd=cwd, capture_output=True, text=True, timeout=700)
    return r.returncode, r.stdout, r.stderr


def snapshot(*roots: Path) -> set[str]:
    return {str(p) for r in roots for p in r.rglob("*")}


def preflight(plugin: Path, python: str, path: str, settings: dict, extra_env: dict | None = None, installed: bool = False,
              seed_cache: Path | None = None) -> list[str]:
    """One line per failed step; [] when all three pass.
    `installed`: `python` is the interpreter of a `uv tool install`ed quantwright, the lab is made by it with no PYTHONPATH,
    and the hooks must reach that qwk (not the plugin's source). `extra_env` is added to the hooks' environment (UV_OFFLINE,
    UV_TOOL_BIN_DIR...). `seed_cache` is a uv cache cloned (copy-on-write) to where the venv hook keeps its own, so the
    venv build needs no network."""
    failures = []
    with tempfile.TemporaryDirectory(prefix="qw-l2-") as tmp:
        tmp = Path(tmp)
        home, data, project = tmp / "home", tmp / "data", tmp / "project"
        for d in (home, data, project):
            d.mkdir()
        made_env = {"PATH": path, "HOME": str(home), **({} if installed else {"PYTHONPATH": str(plugin)})}
        made = subprocess.run([python, "-m", "quantwright", "lab", "init-file", "--lab", str(project)], cwd=project,
                              env=made_env, capture_output=True, text=True)
        if made.returncode != 0 or not (project / ".quant" / "lab.toml").is_file():
            return [f"setup: `qwk lab init-file` made no .quant/lab.toml ({(made.stderr or made.stdout).strip()[-200:]})"]
        env = {"PATH": path, "HOME": str(home), "CLAUDE_PLUGIN_ROOT": str(plugin), "CLAUDE_PLUGIN_DATA": str(data),
               "CLAUDE_PROJECT_DIR": str(project), **(extra_env or {})}
        if seed_cache:
            (data / "cache").mkdir()
            subprocess.run(["cp", "-cR", str(seed_cache), str(data / "cache" / "uv")], check=True)
        start = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(project)}

        before = snapshot(home, project)
        code, out, err = run_hook(hook_command(plugin, "SessionStart", "venv"), start, env, project, settings)
        seen = [t for t in TRIPWIRES if t in out + err]
        if code != 0:
            failures.append(f"a: venv hook exited {code}")
        if seen:
            failures.append(f"a: venv hook output has {seen}")
        if not (data / "venv").is_dir():
            failures.append(f"a: no venv under CLAUDE_PLUGIN_DATA ({(out + err).strip()[:200]!r})")
        added = sorted(snapshot(home, project) - before)
        if added:
            failures.append(f"a: the venv hook wrote outside CLAUDE_PLUGIN_DATA: {[Path(p).relative_to(tmp).as_posix() for p in added][:5]}")

        code, out, err = run_hook(hook_command(plugin, "SessionStart", "h8"), start, env, project, settings)
        if code != 0 or not out.startswith("QuantWright lab (kit"):
            failures.append(f"b: h8 exited {code} and said {out[:80]!r}")

        ev = {"hook_event_name": "PreToolUse", "session_id": "qwk-doctor", "tool_name": BACKTEST, "tool_input": PLANTED, "cwd": str(project)}
        code, out, err = run_hook(hook_command(plugin, "PreToolUse", "h2"), ev, env, project, settings)
        try:
            decision = json.loads(out)["hookSpecificOutput"]["permissionDecision"]
        except (ValueError, KeyError, TypeError):
            decision = None
        if decision != "deny":
            failures.append(f"c: h2 gave {decision!r} (exit {code}), not a deny for the planted field")
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plugin", type=Path, default=ROOT)
    ap.add_argument("--python", default=sys.executable, help="Python that has the kit's dependencies (it makes the lab and runs qwk)")
    ap.add_argument("--path", default=os.environ.get("PATH", ""), help="PATH for the hooks (python3 and uv on it)")
    ap.add_argument("--settings", default="{}", help="Claude Code settings JSON; only disableAllHooks is honoured")
    ap.add_argument("--installed", action="store_true", help="python is a uv-tool-installed quantwright's interpreter")
    ap.add_argument("--env", action="append", default=[], metavar="K=V", help="extra environment for the hooks")
    ap.add_argument("--seed-uv-cache", type=Path, help="a uv cache to clone under CLAUDE_PLUGIN_DATA for the venv build")
    ap.add_argument("--twin", action="store_true", help='run with {"disableAllHooks": true}; exit 0 only if the pre-flight fails')
    a = ap.parse_args(argv)
    settings = {"disableAllHooks": True} if a.twin else json.loads(a.settings)
    failures = preflight(a.plugin.resolve(), a.python, a.path, settings, dict(e.split("=", 1) for e in a.env), a.installed, a.seed_uv_cache)
    print("\n".join(failures) if failures else "pre-flight a, b, c: ok")
    if a.twin:
        print("twin: the pre-flight failed with hooks disabled, as it must" if failures else "twin: it PASSED with hooks disabled; the asserts do not bite")
        return 0 if failures else 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
