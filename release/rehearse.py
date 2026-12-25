# SPDX-License-Identifier: MIT
"""Rehearse a kit release on this computer: everything a release does up to the upload, from a clean clone of one commit.

    python release/rehearse.py COMMIT --previous <the wheel users have now> [--public] [--tests PATH ...] [--python 3.13]

One line per step with its time; the first failure stops it (exit 1). --public rehearses the tree that would become public
(release/check_public_tree.py) in a repository of its own with one commit, as after publishing; the private repository
can't pass without it. --tests runs only those tests from the wheel (all of them otherwise, which takes long). Everything happens in a temporary folder with its own HOME;
packages come from PyPI or uv's cache. It uploads nothing and signs nothing. Needs git and uv.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTPATHS = ["tests", "lens/tests", "pine/tests", "futures/tests"]
NOT_PROVEN = """What this rehearsal can't prove:
  - that GitHub stops and waits for the approval, and that the pypi environment has a required reviewer;
  - PyPI's trusted publishing, the signature, and that the project name is ours;
  - Windows and Linux, and any Python but the one above;
  - installing and updating the plugin inside Claude Code and Codex, and from the public address."""

# A made-up market and a moving-average rule with its costs, in plain Python, so the expected figures don't come from the kit.
BACKTEST = '''import csv, datetime as dt, json, math
day, bars = dt.date(2020, 1, 1), []
for i in range(400):
    day += dt.timedelta(days=3 if day.weekday() == 4 else 1)
    bars.append((day.isoformat(), 100 + 10 * math.sin(i / 15) + i * 0.02))
close, trades, entry = [c for _, c in bars], [], None
for i in range(30, len(bars) - 1):
    up = sum(close[i - 9:i + 1]) / 10 > sum(close[i - 29:i + 1]) / 30
    if up and entry is None:
        entry = i + 1
    elif not up and entry is not None:
        trades.append((entry, i + 1)); entry = None
COST = 0.05
with open("bars.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["session_date", "open", "high", "low", "close", "volume"])
    w.writerows([d, c, c, c, c, 1000] for d, c in bars)
with open("trades.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol"])
    w.writerows([bars[a][0] + "T20:00:00", bars[b][0] + "T20:00:00", "long", 100, close[a] + COST, close[b] - COST, "SIM"] for a, b in trades)
net = sum(100 * (close[b] - close[a] - 2 * COST) for a, b in trades) / 100000
json.dump({"net": net, "hold": close[-1] / close[0] - 1, "trades": len(trades), "start": bars[0][0], "end": bars[-1][0]}, open("results.json", "w"))
'''


class Failed(Exception):
    pass


class Rehearsal:
    def __init__(self, a: argparse.Namespace, tmp: Path):
        self.a, self.tmp, self.tree, self.dist = a, tmp, tmp / "clone", tmp / "dist"
        self.labs: list[Path] = []
        self.card_args: dict[Path, list[str]] = {}
        self.previous = a.previous.resolve()
        cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True).stdout.strip()
        keep = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}
        self.env = {**keep, "HOME": str(tmp / "home"), "USERPROFILE": str(tmp / "home"), "UV_CACHE_DIR": cache,
                    "UV_TOOL_DIR": str(tmp / "tools"), "UV_TOOL_BIN_DIR": str(tmp / "bin"), "UV_NO_PROGRESS": "1",
                    "UV_PYTHON_DOWNLOADS": "never", "GIT_CONFIG_GLOBAL": os.devnull}
        (tmp / "home").mkdir()

    def run(self, *cmd: object, cwd: Path | None = None) -> str:
        r = subprocess.run([str(c) for c in cmd], cwd=cwd or self.tmp, env=self.env, capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            raise Failed(f"{' '.join(str(c) for c in cmd[:4])} ... exit {r.returncode}\n{(r.stdout + r.stderr).strip()[-6000:]}")
        return r.stdout.strip()

    def git(self, *args: object) -> str:
        return self.run("git", "-C", self.tree, "-c", "user.name=QuantWright", "-c", "user.email=support@quantwright.com", *args)

    @property
    def wheel(self) -> Path:
        return next(self.dist.glob("*.whl"))

    # ---- the steps, in order; each returns what it saw

    def clone(self) -> str:
        """clean clone of the commit"""
        self.run("git", "clone", "-q", "--no-checkout", ROOT, self.tree)
        self.git("checkout", "-q", "--detach", self.a.commit)
        return self.git("rev-parse", "HEAD")

    def public(self) -> str:
        """the public tree, as a repository with one commit"""
        out = self.tmp / "public"
        said = subprocess.run([sys.executable, str(self.tree / "release/check_public_tree.py"), "--private", "--export", str(out)],
                              capture_output=True, text=True, env=self.env, cwd=self.tree)
        private, self.tree = self.tree, out
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "QuantWright kit")
        kits = {self.run(sys.executable, "release/kitid.py", cwd=t) for t in (private, out)}
        if len(kits) != 1:
            raise Failed(f"the public tree isn't the same kit: {kits}")
        found = "" if said.returncode == 0 else " (the leave-out check refuses it as it is: run it to see why)"
        return f"{len(self.git('ls-files').splitlines())} files{found}"

    def build(self) -> str:
        """sdist, and the wheel from it, with the pinned build tool"""
        self.run("uv", "lock", "--check", cwd=self.tree)
        self.run("uv", "build", "-q", "-p", self.a.python, "--build-constraints", "release/build-constraints.txt", "--require-hashes",
                 "--no-create-gitignore", "--out-dir", self.dist, cwd=self.tree)
        return "".join(f"\n      {sha(p)}  {p.name}" for p in sorted(self.dist.iterdir()))

    def contents(self) -> str:
        """the wheel holds every runtime file and nothing else; no left-out file in it or in the source package (release/check_wheel.py)"""
        said = self.run(sys.executable, "release/check_wheel.py", self.dist, cwd=self.tree)
        names = zipfile.ZipFile(self.wheel).namelist()
        extra = [n for n in names if not n.startswith(("quantwright/", "quantwright-")) or "/tests/" in n or "SCOPE" in n]
        if extra:
            raise Failed(f"the wheel also holds {extra[:5]}")
        return f"{said} {len(names)} files"

    def tests(self) -> str:
        """the kit's tests from the wheel, in a fresh environment with the locked packages"""
        lock, venv = self.tmp / "dev-lock.txt", self.tmp / "venv"
        self.run("uv", "export", "-q", "--frozen", "--extra", "dev", "--no-emit-project", "-o", lock, cwd=self.tree)
        self.run("uv", "venv", "-q", "-p", self.a.python, venv)
        self.run("uv", "pip", "install", "-q", "-p", venv, "--require-hashes", "-r", lock)
        self.run("uv", "pip", "install", "-q", "-p", venv, "--no-deps", self.wheel)
        self.env["PYTEST_ADDOPTS"] = "--tb=no --disable-warnings"  # a failure's output then names every test that failed
        said = self.run(sys.executable, "release/run_tests_from_wheel.py", "--wheel", self.wheel, "--venv", venv, *self.a.tests, cwd=self.tree)
        return "; ".join(x for x in said.splitlines() if " passed" in x and " in " in x)

    def install(self) -> str:
        """uv tool install of the new wheel"""
        return self._install(self.wheel)

    def backtest(self) -> str:
        """one small backtest, its figures against plain Python"""
        return self._backtest(self.tmp / "lab-new")

    def uninstall(self) -> str:
        """uv tool uninstall; the user's own files stay"""
        before = self.files()
        self.run("uv", "tool", "uninstall", "-q", "quantwright")
        if list((self.tmp / "bin").iterdir()) or (self.tmp / "tools" / "quantwright").exists():
            raise Failed("qwk is still there")
        if self.files() != before:
            raise Failed("uninstalling changed the user's files")
        return f"{len(before)} files of the user's unchanged"

    def start_from_previous(self) -> str:
        """the previous wheel, as users have it now, and a backtest with it"""
        said = self._install(self.previous)
        self._backtest(self.tmp / "lab-previous")
        return said

    def update(self) -> str:
        """update from the previous wheel to the new one; the backtests made with either still open"""
        self._keeps_work(self.wheel)
        old, new = version(self.previous), version(self.wheel)
        return f"{old} to {new}" + (" (the same number: `uv tool upgrade` would not see it, so raise the version)" if old == new else "")

    def roll_back(self) -> str:
        """back to the previous wheel; the backtests made with either still open"""
        self._keeps_work(self.previous)
        return f"to {version(self.previous)}"

    # ---- helpers

    def qwk(self, *args: str, lab: Path | None = None) -> str:
        return self.run(self.tmp / "bin" / ("qwk.exe" if os.name == "nt" else "qwk"), *args, cwd=lab)

    def _backtest(self, lab: Path) -> str:
        lab.mkdir()
        self.labs.append(lab)
        (lab / "bt.py").write_text(BACKTEST, encoding="utf-8")
        self.qwk("lab", "init-file", "--lab", ".", lab=lab)
        toml = lab / ".quant" / "lab.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace("# runner_results = ", "runner_results = ", 1), encoding="utf-8")
        self.run(sys.executable, "bt.py", cwd=lab)  # writes the bars, which qwk reads before the run
        facts = ["--bars", "bars.csv", "--capital", "100000"]
        with_run = "--bars" in self.qwk("run", "--help")  # an older wheel wants them with the card
        said = self.qwk("run", "--study", "rehearsal", "--trades", "trades.csv", *(facts if with_run else []), "--",
                        sys.executable, "bt.py", lab=lab)
        if not with_run:
            self.card_args[lab] = facts
        self.card(lab)
        [line] = [x for x in said.splitlines() if x.startswith("qwk run: ")]
        return line.removeprefix("qwk run: ")

    def _install(self, wheel: Path) -> str:
        self.run("uv", "tool", "install", "-q", "--force", "-p", self.a.python, wheel)
        site = next((self.tmp / "tools" / "quantwright").rglob("quantwright-*.dist-info")).parent
        with zipfile.ZipFile(wheel) as z:
            wrong = [n for n in z.namelist() if n.startswith("quantwright/") and (site / n).read_bytes() != z.read(n)]
        if wrong:
            raise Failed(f"the installed files aren't the wheel's: {wrong[:5]}")
        return f"{self.qwk('--version')}, every file as in {wheel.name} {sha(wheel)[:12]}"

    def card(self, lab: Path) -> None:
        want = json.loads((lab / "results.json").read_text(encoding="utf-8"))
        m = json.loads(self.qwk("card", "--json", "latest", "--study", "rehearsal", *self.card_args.get(lab, []), lab=lab))["metrics"]
        got = {"net": m["strategy_return"], "hold": m["buy_hold_return"], "trades": m["trades"]}
        if lab in self.card_args and got["hold"] is None:  # an older wheel's card can leave holding out
            del got["hold"]
        if want["trades"] < 3 or any(abs(got[k] - want[k]) > 1e-9 for k in got):
            raise Failed(f"the card says {got}, plain Python says {want}")

    def files(self) -> dict[str, str]:
        return {str(p): sha(p) for d in (*self.labs, self.tmp / "home") for p in d.rglob("*") if p.is_file()}

    def _keeps_work(self, wheel: Path) -> None:
        self._install(wheel)
        for lab in self.labs:
            self.qwk("graph", "verify", "--lab", ".", lab=lab)
            self.card(lab)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def version(wheel: Path) -> str:
    return wheel.name.split("-")[1]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("commit")
    ap.add_argument("--previous", type=Path, required=True)
    ap.add_argument("--public", action="store_true")
    ap.add_argument("--tests", nargs="+", default=TESTPATHS)
    ap.add_argument("--python", default="3.13")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    a = ap.parse_args(argv)
    tmp = Path(tempfile.mkdtemp(prefix="qw-rehearse-")).resolve()
    r = Rehearsal(a, tmp)
    steps = [r.clone, *([r.public] if a.public else []), r.build, r.contents, r.tests, r.install, r.backtest, r.uninstall,
             r.start_from_previous, r.update, r.roll_back, r.uninstall]
    print(f"rehearsal of {a.commit}, Python {a.python}, {sys.platform}")
    try:
        for i, step in enumerate(steps, 1):
            start = time.monotonic()
            try:
                said, ok = step(), True
            except (Failed, OSError, ValueError, KeyError, StopIteration) as e:
                said, ok = f"{type(e).__name__}: {e}", False
            print(f"{i:2} {'ok  ' if ok else 'FAIL'} {time.monotonic() - start:6.1f} s  {step.__doc__}: {said}", flush=True)
            if not ok:
                print(f"stopped at step {i}; nothing after it ran")
                return 1
        print("files of this rehearsal: " + ", ".join(f"{p.name} {sha(p)}" for p in sorted(r.dist.iterdir())))
        print(NOT_PROVEN)
        return 0
    finally:
        if a.keep:
            print(f"kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
