# SPDX-License-Identifier: MIT
"""L2, macOS cell: the README install on a fresh HOME, then the three-step pre-flight, its disableAllHooks twin and the
missing-lab message. No model, no credential, no network.

    python tests/l2/run_l2_macos.py [--tree DIR] [--plant hooks-disabled|lab-writer-removed|launcher-bin-dir] [--keep]

1. copies the kit tree (default: this one; `--plant` breaks the copy) and builds the wheel from the copy (setuptools, offline);
2. puts the wheel alone in a local index folder and runs `uv tool install --find-links <index> quantwright` with UV_OFFLINE=1
   (nothing is fetched: quantwright is not on PyPI, and its dependencies come from uv's own cache), UV_TOOL_DIR and
   UV_TOOL_BIN_DIR inside a temp HOME that is not logged in to anything;
3. the plugin step: the tree copy is the plugin folder (`claude --plugin-dir <folder>`);
4. release/l2_preflight.py on that install (a: the hook starts cleanly, b: the lab is recognised, c: a guard denies a planted
   field), PATH without the tool bin folder, so the launcher must find qwk where uv put it;
5. the twin (`disableAllHooks`): the same pre-flight must FAIL;
6. a folder with `.quant/` and no lab.toml: h8 must give the loud message;
7. uv entirely absent: the venv hook prints the exact uv install line, and the h2 guard command dies with "command not found"
   (exit 127; a non-blocking error, so Claude Code lets the MCP call go).
Prints PASS/FAIL per step; exits 1 on any FAIL. `--plant` is the must-fail: the same run on a broken copy exits 1.
Needs: uv, a Python with setuptools to build the wheel (KIT_PYTHON, else the first that has it), a warm uv cache (UV_CACHE_DIR or `uv cache dir`).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COPY = ("pyproject.toml", "setup.py", "README.md", "LICENSE", "MANIFEST.in")
BUILD = "import setuptools.build_meta as b, sys; print(b.build_wheel(sys.argv[1]))"
RESULTS: list[tuple[str, bool, str]] = []


def step(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""), flush=True)
    return ok


def plant(tree: Path, how: str) -> None:
    if how == "hooks-disabled":  # every hook entry gone, as with disableAllHooks written into the plugin
        (tree / "hooks" / "hooks.json").write_text(json.dumps({"description": "planted", "hooks": {}}))
    elif how == "lab-writer-removed":  # `qwk lab init-file` no longer writes the lab file
        p = tree / "quantwright" / "lab" / "cli.py"
        t = p.read_text()
        assert 'a.group == "lab" and a.cmd == "init-file"' in t
        p.write_text(t.replace('a.group == "lab" and a.cmd == "init-file"', 'a.group == "lab" and a.cmd == "init-file-removed"'))
    elif how == "launcher-bin-dir":  # the launcher no longer looks in uv's tool bin folder
        p = tree / "hooks" / "qw_launch.py"
        t = p.read_text()
        assert "tool_bin_dirs(env))))" in t or "tool_bin_dirs(env))" in t
        p.write_text(t.replace('or find("qwk", os.pathsep.join(tool_bin_dirs(env)))', ""))
    else:
        raise SystemExit(f"unknown --plant {how}")


def build_wheel(tree: Path, out: Path) -> Path:
    src = out / "src"
    src.mkdir(parents=True)
    for n in COPY:
        if (tree / n).exists():
            shutil.copy(tree / n, src / n)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc")
    for d in ("quantwright", "templates", "learn", "pine", "vectors"):
        shutil.copytree(tree / d, src / d, ignore=ign)
    dist = out / "dist"
    dist.mkdir()
    py = next((e for e in (os.environ.get("KIT_PYTHON"), sys.executable, shutil.which("python3"), "/opt/homebrew/bin/python3", "/usr/bin/python3")
               if e and subprocess.run([e, "-c", "import setuptools.build_meta"], capture_output=True).returncode == 0), None)
    if py is None:
        raise SystemExit("no Python with setuptools to build the wheel (set KIT_PYTHON)")
    r = subprocess.run([py, "-c", BUILD, str(dist)], cwd=src, env={**os.environ, "PIP_NO_INDEX": "1"}, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("wheel build failed: " + r.stderr[-800:])
    return next(dist.glob("quantwright-*.whl"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tree", type=Path, default=ROOT)
    ap.add_argument("--plant", help="break the copy: hooks-disabled, lab-writer-removed or launcher-bin-dir (the run must then fail)")
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    a = ap.parse_args(argv)
    uv = shutil.which("uv")
    if not uv:
        print("FAIL  uv is not installed on this machine; install it first (https://docs.astral.sh/uv/)")
        return 1
    pyver = os.environ.get("QW_L2_PYTHON", "3.12")  # a Python whose dependency wheels are in the warm uv cache
    found = subprocess.run([uv, "python", "find", pyver], capture_output=True, text=True).stdout.strip()
    if not found:
        print(f"FAIL  uv finds no Python {pyver} (set QW_L2_PYTHON)")
        return 1
    cache = os.environ.get("UV_CACHE_DIR") or subprocess.run([uv, "cache", "dir"], capture_output=True, text=True).stdout.strip()

    tmp = Path(tempfile.mkdtemp(prefix="qw-l2-macos-"))
    home, index, plugin = tmp / "home", tmp / "index", tmp / "home" / "plugin"
    home.mkdir()
    index.mkdir()
    uvdir = str(tmp / "uvbin")  # only uv on the hooks' PATH: no Python but the system's, so uv's own is the one used
    Path(uvdir).mkdir()
    (Path(uvdir) / "uv").symlink_to(uv)
    pyroot = tmp / "pythons"  # uv's managed pythons seen by the install: just the chosen one
    pyroot.mkdir()
    subprocess.run(["cp", "-cR", str(Path(found).resolve().parents[1]), str(pyroot / Path(found).resolve().parents[1].name)], check=True)
    print(f"temp HOME: {home}\nlocal index: {index}", flush=True)
    tree = tmp / "tree"
    shutil.copytree(a.tree, tree, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".pytest_cache"))
    if a.plant:
        plant(tree, a.plant)
        print(f"planted break: {a.plant}")

    whl = build_wheel(tree, tmp / "build")
    shutil.copy(whl, index / whl.name)
    sha = hashlib.sha256((index / whl.name).read_bytes()).hexdigest()
    step("wheel built from this tree into the local index", True, f"{whl.name} sha256={sha}")

    tool_dir, bin_dir = home / ".local" / "share" / "uv" / "tools", home / ".local" / "bin"
    base = {"PATH": f"{uvdir}:/usr/bin:/bin", "HOME": str(home), "UV_TOOL_DIR": str(tool_dir), "UV_TOOL_BIN_DIR": str(bin_dir),
            "UV_CACHE_DIR": cache, "UV_OFFLINE": "1", "UV_NO_PYTHON_DOWNLOADS": "1",
            "UV_PYTHON_INSTALL_DIR": str(pyroot)}
    r = subprocess.run([uv, "tool", "install", "--python", pyver, "--find-links", str(index), "quantwright"], env=base, capture_output=True, text=True, timeout=600)
    tail = (r.stdout + r.stderr).strip().splitlines()
    step("`uv tool install quantwright` from the local index only (UV_OFFLINE=1)", r.returncode == 0 and (bin_dir / "qwk").is_file(),
         f"exit {r.returncode}; " + "; ".join(l.strip() for l in (tail if r.returncode else [x for x in tail if "quantwright" in x]))[-300:])
    if r.returncode != 0 or not (bin_dir / "qwk").is_file():
        return finish(tmp, a)
    tool_py = tool_dir / "quantwright" / "bin" / "python"
    q = subprocess.run([str(bin_dir / "qwk"), "--help"], env=base, capture_output=True, text=True, timeout=120)
    step("install path provides uv and qwk: uv on the hooks' PATH, qwk in the tool bin folder, qwk runs",
         bool(shutil.which("uv", path=base["PATH"])) and q.returncode == 0, f"uv={uv}; qwk={bin_dir / 'qwk'}")

    shutil.copytree(tree, plugin, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))  # README step 1: the plugin folder
    step("plugin folder in place (`claude --plugin-dir` target)", (plugin / ".claude-plugin" / "plugin.json").is_file(), str(plugin))

    # The hooks' PATH has uv and the system tools but not the tool bin folder: the launcher has to find qwk where uv put it.
    spec = importlib.util.spec_from_file_location("l2_preflight", ROOT / "release" / "l2_preflight.py")
    pf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pf)
    hook_path = f"{uvdir}:/usr/bin:/bin"
    kw = dict(extra_env={"UV_OFFLINE": "1", "UV_TOOL_BIN_DIR": str(bin_dir), "UV_NO_PYTHON_DOWNLOADS": "1",
                                "UV_PYTHON_INSTALL_DIR": str(pyroot),
                                # macOS's own /usr/bin/python3 writes ~/Library/Caches/com.apple.python (its bytecode cache), not the kit
                                "PYTHONDONTWRITEBYTECODE": "1"}, installed=True,
              seed_cache=Path(cache))
    # the pre-flight module of the tree under test is the one the README install ships
    spec2 = importlib.util.spec_from_file_location("l2_preflight_tree", plugin / "release" / "l2_preflight.py")
    pft = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(pft)
    def pre(settings):
        try:
            return pft.preflight(plugin, str(tool_py), hook_path, settings, **kw)
        except LookupError as e:  # hooks.json has no such hook: every step fails
            return [f"{s}: {e}" for s in "abc"]

    fails = pre({})
    for s in "abc":
        mine = [f for f in fails if f.startswith(s + ":") or (s == "a" and f.startswith("setup:"))]
        step(f"pre-flight {s}: " + {"a": "the hook starts cleanly", "b": "the lab is recognised", "c": "a guard denies a planted field"}[s],
             not mine, "; ".join(mine)[:300])

    twin = pre({"disableAllHooks": True})
    got = sorted({f[0] for f in twin})
    step("twin: with disableAllHooks the pre-flight FAILS (a, b and c all fail)", got == ["a", "b", "c"], f"failed steps {got}")

    # the launcher alone (no plugin venv, no PATH entry for the tool bin folder): it must find qwk where `uv tool install` put it
    lab_proj = tmp / "labproj"
    lab_proj.mkdir()
    subprocess.run([str(bin_dir / "qwk"), "lab", "init-file", "--lab", str(lab_proj)], cwd=lab_proj, env=base, capture_output=True, timeout=120)
    lenv = {"PATH": "/usr/bin:/bin", "HOME": str(tmp / "empty-home2"), "UV_TOOL_BIN_DIR": str(bin_dir), "PYTHONDONTWRITEBYTECODE": "1"}
    (tmp / "empty-home2").mkdir()
    lr = subprocess.run(["python3", str(plugin / "hooks" / "qw_launch.py"), "h8"], input=json.dumps({"hook_event_name": "SessionStart",
                        "source": "startup", "cwd": str(lab_proj)}), cwd=lab_proj, env=lenv, capture_output=True, text=True, timeout=120)
    step("the launcher finds the uv-installed qwk in UV_TOOL_BIN_DIR (not on PATH, no plugin venv)",
         lr.stdout.startswith("QuantWright lab (kit"), (lr.stdout + lr.stderr).strip()[:160])

    # a folder with `.quant/` and no lab file: h8 must say so loudly
    proj = tmp / "nolab"
    (proj / ".quant").mkdir(parents=True)
    env = {"PATH": hook_path, "HOME": str(home), "CLAUDE_PLUGIN_ROOT": str(plugin), "CLAUDE_PLUGIN_DATA": str(tmp / "data2"),
           "CLAUDE_PROJECT_DIR": str(proj), **kw["extra_env"]}
    code, out, err = pft.run_hook(pft.hook_command(plugin, "SessionStart", "h8"),
                                  {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(proj)}, env, proj, {})
    step("missing-lab folder: h8 gives the loud message", "lab file `.quant/lab.toml` is missing" in out + err,
         (out + err).strip()[:200])

    # uv entirely absent (and no qwk): fail-closed, with the exact fix on screen
    noenv = {"PATH": "/usr/bin:/bin", "HOME": str(tmp / "empty-home"), "CLAUDE_PLUGIN_ROOT": str(plugin), "CLAUDE_PLUGIN_DATA": str(tmp / "data3"),
             "CLAUDE_PROJECT_DIR": str(proj)}
    (tmp / "empty-home").mkdir()
    shell_has_uv = subprocess.run(["sh", "-c", "command -v uv"], env=noenv, capture_output=True).returncode == 0
    code, out, err = pft.run_hook(pft.hook_command(plugin, "SessionStart", "venv"),
                                  {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(proj)}, noenv, proj, {})
    msg = ""
    try:
        msg = json.loads(out)["systemMessage"]
    except (ValueError, KeyError):
        pass
    step("uv absent: the SessionStart hook prints the exact uv install line", not shell_has_uv and "curl -LsSf https://astral.sh/uv/install.sh | sh" in msg,
         msg[:120])
    code, out, err = pft.run_hook(pft.hook_command(plugin, "PreToolUse", "h2"),
                                  {"hook_event_name": "PreToolUse", "tool_name": pf.BACKTEST, "tool_input": pf.PLANTED}, noenv, proj, {})
    step("uv absent: the h2 guard command fails (not allow): a non-blocking error, the MCP call goes ahead", code == 127 and "not found" in err,
         f"exit {code}: {err.strip()[:100]}")
    return finish(tmp, a)


def finish(tmp: Path, a) -> int:
    bad = [n for n, ok, _ in RESULTS if not ok]
    print(f"\nL2 macOS: {len(RESULTS) - len(bad)} PASS, {len(bad)} FAIL" + (f" ({'; '.join(bad)})" if bad else ""))
    if not a.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print(f"kept: {tmp}")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except LookupError as e:  # a hook the later steps need is not in hooks.json (a planted break)
        print(f"FAIL  hooks.json: {e}")
        print(f"\nL2 macOS: {sum(ok for _, ok, _ in RESULTS)} PASS, {sum(not ok for _, ok, _ in RESULTS) + 1} FAIL")
        sys.exit(1)
