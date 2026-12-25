# SPDX-License-Identifier: MIT
"""Every command line the skills and the README document runs, as written, in a temp lab.

`tests/k5/test_skl.py` checks that each `qwk` path and flag a skill names exists. This runs them. Every backticked span
in `skills/*/SKILL.md` and `README.md` that starts with `qwk`, `python3`, `PYTHONPATH=` or `jq` is taken, its
placeholders are replaced from SUBST (one explicit table), and it is run in one temp lab, in document order, except
that `qwk record` lines run first, because other lines read the run they log (the record -> card chain). `qwk` runs
in-process with the network shut except for 127.0.0.1, where tests/codex/stub_qw_server.py stands in for our server;
the rest run as subprocesses, with this interpreter as `python3`. `$(qwk path X)` is expanded as the shell would.
It all runs twice: as Claude Code (CLAUDE_PLUGIN_ROOT set) and as Codex (unset: Codex sets it for hooks only).

The lab is what init and the earlier steps of a skill leave: `qwk lab init-file`, the learn cases copied with their
markets built (skills/learn step 1), and two logged versions for `qwk validate`. Every input file is synthetic.

A line passes when it exits 0, or 1 where that command's 1 means "problems found" (FINDINGS); never on a usage error or
a refusal. A span that is only a command's name (its path, maybe with bare flags: `qwk record`, `qwk card --json`) is
run too. It passes when it runs alone, when a full documented line of that command (with those flags) runs, or when
qwk's parser stops it for its required arguments, which is what a name lacks. Spans that cannot run as written are in
NOT_RUN (not a line to run) or KNOWN_DEFECTS (a line that fails as written, to fix in the docs or in qwk), each with
its reason.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = sorted((ROOT / "skills").glob("*/SKILL.md")) + [ROOT / "README.md"]
SPAN = re.compile(r"`([^`\n]+)`")
RUN_HEADS = ("qwk", "python3", "jq")
# Other programs' own command lines (installs, versions, the hosts, git): not the kit's to run in a test. The set is
# pinned in test_other_programs_lines_are_the_known_ones, so a new one is seen.
OTHER_PROGRAMS = {"claude", "codex", "uv", "pipx", "git"}

RUN_ID = "@run"  # replaced by the run id the first documented `qwk record` line logs
DATASET_ID = "@dataset"  # replaced by the id the setup's `qwk data add` gives

# Each placeholder the docs use, and what this test types for it. A dict value is keyed by the command path ("" for the
# rest), where one placeholder means different things in different commands.
SUBST: dict[str, str | dict[str, str]] = {
    "<amount>": "10000",
    "<start>": "100000",  # qwk statement --balance (prop-rules-sim step 2)
    "<pct>": "5",  # qwk statement --daily/--max/--target: a percent of the balance
    "<trades.csv>": "trades.csv",
    "<daily bars>": "bars.csv",
    "<statement>": "statement.csv",
    "<fills.csv>": "fills.csv",
    "<signals.csv>": "signals.csv",
    "<strategy.py>": "strategy.py",
    "<file.json>": "firm-rules.json",
    "<path>": "converter.py",
    "<file>": {"qwk statement": "statement.csv", "qwk weights enb": "returns.json", "qwk weights calc": "returns.json",
               "qwk weights hrp": "returns.json", "qwk weights lw": "returns.json",
               "qwk data peek": "SPY.csv", "qwk data add": "SPY.csv", "qwk data-audit": "bars.csv",
               "qwk session-align": "bars-5m.csv", "qwk lint": "strategy.py",
               "qwk import tv-csv": "MA_Cross_BATS_SPY_2024-01-05.csv",
               "qwk artifact check": "out.html", "qwk run": "run-trades.csv"},
    "<run>": RUN_ID,
    "<idea>": "ma-cross",
    "<version>": "v1",
    "<n>": "3",
    "<k>": "2",
    "<tries per rule>": "3",
    "<tries a>": "3",
    "<tries b>": "2",
    "<tries c>": "4",
    "<sets tried>": "5",
    "<their objective>": "equal-risk",
    "<the user's one-line description>": "buy when the fast average crosses the slow one",
    "<why, in the user's words>": "starting the backtests",
    "<the user's words>": "it never held up after costs",
    "<the user's note>": "check the roll dates",
    "<stage>": "testing",
    "<days>": "30",
    "<date>": {"": "2027-03-31", "qwk data add": "2023-07-01"},  # data add --seal: a day inside the file
    "<word>": "costs",
    "<case>": "SIM-ZERO",
    "<guess>": "flat",
    "<confidence>": "60",
    "<letter>": "A",
    "<personal or business>": "personal",
    "<bars file>": {"": "bars.csv", "qwk session-align": "bars-5m.csv"},
    "<money>": "3000",
    "<symbol>": "SPY",
    "<bar size>": "1d",
    "<first date>": {"": "2015-01-01", "qwk record": "2022-01-03"},  # record: the dates bars.csv holds
    "<last date>": {"": "2020-12-31", "qwk record": "2023-12-29"},
    "<members.csv>": "members.csv",
    "<last week's statement>": "statement-last.csv",
    "<zone>": "America/New_York",
    "<spec>": "spec.md",
    "<dataset>": DATASET_ID,
    "<their copy>": "bars.csv",
    "<runner command with {bars} and {trades}>": "python3 runner.py {bars} {trades}",
    "<name>": {"qwk data add": "yahoo", "qwk lab codex-hook install": "tradingview", "qwk learn commit": "HOLDOUT",
               "qwk learn reveal": "HOLDOUT"},
}

# Exit 1 is "problems found" for these (their skills say so: a lint finding, a flagged artifact, a changed log, a data
# problem, a setup step not done); anywhere else it fails.
FINDINGS = {"qwk data universe", "qwk lint", "qwk artifact check", "qwk graph verify", "qwk data-audit", "qwk doctor"}

# Spans that are not a line to run.
NOT_RUN = {
    "qwk rule-freeze": "named only; a freeze needs our server's freeze_strategy, which the stub does not serve",
    "qwk fills court": "named only; it needs a rule frozen on our server first",
    "qwk court send": "named only; it needs a rule frozen on our server first",
}

# Lines that fail as written. Each is a defect in the docs or in qwk, kept here until it is fixed; the test fails
# when one starts to pass, so the entry leaves with the fix. 
KNOWN_DEFECTS: dict[str, str] = {
}


# ---------- extraction ----------

def spans() -> list[tuple[str, str]]:
    """(doc, span) for every runnable span, in document order."""
    out = []
    for p in DOCS:
        doc = p.parent.name if p.name == "SKILL.md" else p.name
        for s in SPAN.findall(p.read_text(encoding="utf-8")):
            head = s.split()[0]
            if head in RUN_HEADS or head.startswith("PYTHONPATH="):
                out.append((doc, s))
    return out


def other_program_spans() -> set[str]:
    return {s for p in DOCS for s in SPAN.findall(p.read_text(encoding="utf-8")) if s.split()[0] in OTHER_PROGRAMS}


def command_path(words: list[str]) -> list[str]:
    """The subcommand words at the start of a qwk argv (`card`, `lab idea`, ...)."""
    from quantwright import cli as qwk_cli
    from quantwright.lab import cli as lab_cli
    p = lab_cli._parser() if words[:1] and words[0] in ("lab", "graph", "learn") else qwk_cli._parser()
    path = []
    for w in words:
        sp = next((a for a in p._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sp is None or w not in sp.choices:
            break
        path.append(w)
        p = sp.choices[w]
    return path


def is_name(span: str) -> bool:
    """`qwk record`, `qwk card --json`: the command's path and at most bare flags, nothing typed for it."""
    if not span.startswith("qwk") or re.search(r"[<>'\"=]|\.\.\.", span):
        return False
    words = span.split()[1:]
    return all(w.startswith("-") for w in words[len(command_path(words)):])


def key(span: str) -> str:
    """The span's command path, `qwk data add`: the key into SUBST, FINDINGS and the name rule."""
    if not span.startswith("qwk"):
        return span.split()[0]
    return " ".join(["qwk"] + command_path(span.split()[1:]))


def substitute(span: str, run_id: str | None) -> str:
    k = key(span)
    out = span
    for ph, v in SUBST.items():
        if ph in out:
            if isinstance(v, dict):
                assert k in v or "" in v, f"{span}: SUBST[{ph!r}] has no value for `{k}`"
                v = v.get(k, v.get(""))
            out = out.replace(ph, v)
    if RUN_ID in out:
        assert run_id, f"{span}: no documented `qwk record` line logged a run"
        out = out.replace(RUN_ID, run_id)
    if DATASET_ID in out:
        rows = run_qwk(["data", "ls"])[1]
        out = out.replace(DATASET_ID, re.search(r"\bds_\w+", rows).group(0))
    left = re.findall(r"<[^>\s][^>]*>", out)
    assert not left, f"{span}: placeholder {left} is not in SUBST"
    return out


# ---------- the lab ----------

def write_fixtures(lab: Path) -> None:
    """Synthetic files only: every price is made here."""
    import numpy as np
    rng = np.random.default_rng(7)
    days = [d for d in np.arange(np.datetime64("2022-01-03"), np.datetime64("2024-01-01")) if np.is_busday(d)]
    close = 100 + np.cumsum(rng.normal(0.02, 1.0, len(days)))
    opn = np.concatenate([[100.0], close[:-1]])
    daily = [(str(d), o, max(o, c) + 0.5, min(o, c) - 0.5, c) for d, o, c in zip(days, opn, close)]
    (lab / "bars.csv").write_text("session_date,open,high,low,close,volume\n" + "".join(
        f"{d},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},1000\n" for d, o, h, lo, c in daily))
    (lab / "SPY.csv").write_text("Date,Open,High,Low,Close,Adj Close,Volume\n" + "".join(
        f"{d},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},{c:.2f},1000\n" for d, o, h, lo, c in daily))
    # 5-minute bars in the XNYS session (14:30-21:00 UTC in winter), `ts` in UTC nanoseconds
    five = [np.datetime64(f"2023-01-{d:02d}T14:30") + np.timedelta64(5 * i, "m") for d in (9, 10, 11, 12, 13)
            for i in range(78)]
    (lab / "bars-5m.csv").write_text("ts,open,high,low,close,volume\n" + "".join(
        f"{int(t.astype('datetime64[ns]').astype(np.int64))},100,100.5,99.5,100.25,10\n" for t in five))
    tr = ["entry_ts,exit_ts,side,qty,entry_price,exit_price"]
    for i in range(5, len(days) - 5, 7):
        tr.append(f"{days[i]}T16:00:00,{days[i + 3]}T16:00:00,{'long' if i % 2 else 'short'},10,"
                  f"{close[i]:.2f},{close[i + 3]:.2f}")
    (lab / "trades.csv").write_text("\n".join([tr[0] + ",risk"] + [r + ",20" for r in tr[1:]]) + "\n")
    (lab / "strategy.py").write_text("def signal(bars):\n"
                                     "    fast = bars['close'].rolling(10).mean()\n"
                                     "    slow = bars['close'].rolling(30).mean()\n"
                                     "    return (fast > slow).astype(int)\n")
    (lab / "runner.py").write_text(  # reads {bars}, writes {trades} (leak-probe), prints its figures (qwk run); no peek
        "import csv, sys\n"
        "rows = list(csv.DictReader(open(sys.argv[1])))\n"
        "c, d = [float(r['close']) for r in rows], [r['session_date'] for r in rows]\n"
        "w = csv.writer(open(sys.argv[2], 'w', newline=''))\n"
        "w.writerow(['entry_ts', 'exit_ts', 'side', 'qty', 'entry_price', 'exit_price'])\n"
        "i, n, net = 2, 0, 0.0\n"
        "while i < len(c):\n"
        "    if c[i] > c[i - 1]:\n"
        "        j = min(i + 3, len(c) - 1)\n"
        "        w.writerow([d[i], d[j], 'long', 1, c[i], c[j]])\n"
        "        n, net, i = n + 1, net + c[j] / c[i] - 1, j + 1\n"
        "    else:\n"
        "        i += 1\n"
        "print(f'net={net!r} hold={c[-1] / c[0] - 1!r} trades={n}')\n")
    fills = ["time,symbol,side,qty,fill_price,intended_price,commission"]
    for i in range(24):
        side, want = ("buy", 5000 + i) if i % 2 == 0 else ("sell", 5005 + i)
        fills.append(f"2023-03-{1 + i // 2:02d} 10:{i:02d}:00,MES,{side},1,"
                     f"{want + (0.25 if side == 'buy' else -0.25):.2f},{want:.2f},0.62")
    (lab / "fills.csv").write_text("\n".join(fills) + "\n")
    (lab / "statement.csv").write_text("Time,Symbol,Side,Quantity,Price,Commission\n"
                                       "2026-11-12 09:31:00,MNQ,Buy,2,18000.00,1.00\n"
                                       "2026-11-12 09:45:00,MNQ,Sell,2,18010.00,1.00\n"
                                       "2026-11-13 10:00:00,MNQ,Sell,1,18100.00,0.5\n"
                                       "2026-11-13 10:30:00,MNQ,Buy,1,18090.00,0.5\n")
    (lab / "MA_Cross_BATS_SPY_2024-01-05.csv").write_text(  # the name TradingView gives an export
        "Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n"
        "1,Entry Long,L,2023-01-03 10:00,100,1,0\n1,Exit Long,X,2023-01-05 10:00,102,1,2\n"
        "2,Entry Long,L,2023-01-09 10:00,101,1,0\n2,Exit Long,X,2023-01-11 10:00,100,1,-1\n")
    (lab / "statement-last.csv").write_text((lab / "statement.csv").read_text().replace("2026-11-1", "2026-11-0"))
    (lab / "signals.csv").write_text("session_date\n" + (lab / "bars.csv").read_text().splitlines()[5].split(",")[0] + "\n")
    (lab / "members.csv").write_text("symbol,start,end\nSPY,2000-01-01,\nGONE,2000-01-01,2020-06-30\n")
    (lab / "spec.md").write_text("Buy when the 10-day average is above the 30-day average.\n")
    (lab / "returns.json").write_text(json.dumps(
        {r: {str(d): round(float(x), 6) for d, x in zip(days[:60], rng.normal(0, 0.01, 60))}
         for r in ("rule-a", "rule-b")}))
    # skills/prop-rules-sim shows the file's shape; its example is the file
    example = re.search(r"```json\n(.*?)```", (ROOT / "skills/prop-rules-sim/SKILL.md").read_text(), re.S).group(1)
    (lab / "firm-rules.json").write_text(json.dumps(json.loads(example)))
    # the converter the data skill has the agent write, from converter_template.py, for SPY.csv
    (lab / "converter.py").write_text(CONVERTER)


CONVERTER = '''import csv, json, sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

DECLARED = {"symbol": "SPY", "source": "a synthetic test file", "venue": "XNYS", "bar": "1d",
            "original_tz": "America/New_York", "price_units": "dollars", "retrieved_at": "2024-01-02T00:00:00Z",
            "stamp": "open", "adjustment": "none", "header_rows": 1}


def convert(raw, out):
    with raw.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    out.mkdir(parents=True, exist_ok=True)
    cols = {"session_date": pa.array([r["Date"] for r in rows]).cast(pa.date32())}
    for k in ("Open", "High", "Low", "Close", "Volume"):
        cols[k.lower()] = pa.array([float(r[k]) for r in rows])
    pq.write_table(pa.table(cols), out / "bars.parquet")
    (out / "drops.jsonl").write_text("")
    side = {"contract": "qw-data-1", "kind": "bars", **DECLARED, "data": "bars.parquet", "drops": "drops.jsonl"}
    (out / "dataset.toml").write_text("".join(f"{k} = {json.dumps(v)}\\n" for k, v in side.items()))


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
'''


class _Tty(io.StringIO):
    """The user's own terminal, answering no: `qwk settings debrief-count on` is documented as typed there."""

    def isatty(self):
        return True


def run_qwk(argv: list[str]) -> tuple[int, str, str]:
    from quantwright import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        try:
            rc = cli.main(argv, cli.Deps(out=out, err=err, stdin=_Tty("n\n")))
        except Exception as e:  # noqa: BLE001 (a crash is a result here, shown with its line)
            print(f"{e.__class__.__name__}: {e}", file=err)
            rc = 99
    return rc, out.getvalue(), err.getvalue()


def expand_qwk_path(line: str) -> str:
    """`$(qwk path X)`, as the shell would: qwk's own answer, or a failure naming X."""
    def one(m):
        rc, out, err = run_qwk(["path", m.group(1)])
        assert rc == 0, f"`qwk path {m.group(1)}` exited {rc}: {err.strip()}"
        return out.strip()
    return re.sub(r"\$\(qwk path ([^)\s]+)\)", one, line)


def run_line(line: str, lab: Path) -> tuple[int, str, str]:
    """Run one substituted line in `lab`: `qwk` in-process, the rest as a subprocess. Handles one `> file`."""
    words = shlex.split(expand_qwk_path(line))
    redirect = None
    if ">" in words:
        i = words.index(">")
        words, redirect = words[:i], words[i + 1]
    if words[0] == "qwk":
        rc, out, err = run_qwk(words[1:])
    else:
        env = dict(os.environ)
        while "=" in words[0]:
            k, _, v = words.pop(0).partition("=")
            env[k] = v
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [env.get("PYTHONPATH"), str(ROOT)]))
        if words[0] == "python3":
            words[0] = sys.executable
        r = subprocess.run(words, cwd=lab, env=env, capture_output=True, text=True, timeout=120)
        rc, out, err = r.returncode, r.stdout, r.stderr
    if redirect:
        (lab / redirect).write_text(out, encoding="utf-8")
    return rc, out, err


def setup_lab(lab: Path) -> None:
    """What init and a skill's earlier steps leave in the lab before the documented lines run."""
    write_fixtures(lab)
    lines = (lab / "trades.csv").read_text().splitlines()
    (lab / "trades-v0.csv").write_text("\n".join(lines[:1] + lines[2:]) + "\n")  # another version, other trades
    for line in ("qwk lab init-file",  # skills/init
                 "qwk data add SPY.csv --recipe auto",
                 # `check` runs over the versions logged: one here, the documented record line logs another
                 "qwk record --label v0 --study ma-cross --trades trades-v0.csv --capital 10000"):
        rc, _, err = run_line(line, lab)
        assert rc == 0, (line, err)
    toml = lab / ".quant" / "lab.toml"  # the user's runner, set as lab.toml's comments say (`qwk run` alone runs it)
    toml.write_text(toml.read_text(encoding="utf-8").replace("\n[files]", "\nrunner = \"python3 runner.py bars.csv "
                    "run-trades.csv\"\nrunner_stdout = 'net=(?P<net>\\S+) hold=(?P<hold>\\S+) trades=(?P<trades>\\d+)'"
                    "\n[files]", 1), encoding="utf-8")
    shutil.copytree(ROOT / "learn" / "lab", lab / "lab")  # init copies the cases (skills/learn)
    for case in json.loads((ROOT / "learn/lab/cases.json").read_text())["cases"]:  # skills/learn step 1
        rc, _, err = run_line(case["build"], lab)
        assert rc == 0, (case["build"], err)


@contextlib.contextmanager
def lab_env(lab: Path, home: Path, server: str | None = None, host: str = "codex"):
    """The lab as cwd, a temp HOME, and no network but 127.0.0.1 (the stub server, when one is given). `host`: Claude Code
    sets CLAUDE_PLUGIN_ROOT for a plugin; Codex sets it for hooks only, so in a skill's lines it is unset."""
    from quantwright import courtintake, errata
    mp = pytest.MonkeyPatch()
    real_open = urllib.request.urlopen

    def local_only(req, *a, **k):
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        if not url.startswith("http://127.0.0.1:"):
            raise OSError(f"no network in tests ({url})")
        return real_open(req, *a, **k)

    def offline(*a, **k):
        raise OSError("no network in tests")

    try:
        mp.setattr(urllib.request, "urlopen", local_only)
        mp.setattr(errata, "fetch_online", offline)
        mp.setattr(courtintake, "_default_opener", offline)
        mp.delenv("QUANTWRIGHT_API_KEY", raising=False)
        if server:
            mp.setenv("QW_SERVER_URL", server)
        else:
            mp.delenv("QW_SERVER_URL", raising=False)
        mp.setenv("HOME", str(home))
        mp.setenv("QWK_HOME", str(home / ".qwk"))
        if host == "claude":
            mp.setenv("CLAUDE_PLUGIN_ROOT", str(ROOT))
        else:
            mp.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
        mp.chdir(lab)
        yield
    finally:
        mp.undo()


@pytest.fixture(scope="module", params=["claude", "codex"])
def results(tmp_path_factory, request):
    """Every documented span run once, in one lab, as each host runs it: {span: (line run, rc, out, err)}."""
    lab, home = tmp_path_factory.mktemp("lab"), tmp_path_factory.mktemp("home")
    stub_dir = tmp_path_factory.mktemp("stub")
    port_file, calls = stub_dir / "stub.port", stub_dir / "stub.calls"
    stub = subprocess.Popen([sys.executable, str(ROOT / "tests/codex/stub_qw_server.py"), str(port_file), str(calls)])
    try:
        for _ in range(200):
            if port_file.exists() and port_file.read_text().strip():
                break
            time.sleep(0.05)
        with lab_env(lab, home, f"http://127.0.0.1:{port_file.read_text().strip()}", request.param):
            setup_lab(lab)
            todo = [s for s in dict.fromkeys(s for _, s in spans()) if s not in NOT_RUN]
            # record lines first, `qwk run` lines last (a card line's `latest` is the version its skill just recorded), a bundle is read after it is made;
            # document order otherwise
            todo.sort(key=lambda s: (key(s) != "qwk record") + (key(s) == "qwk run") + 2 * (key(s) == "qwk verify"))
            res, run_id = {}, None
            for s in todo:
                line = s if is_name(s) else substitute(s, run_id)
                rc, out, err = run_line(line, lab)
                res[s] = (line, rc, out, err)
                if run_id is None and key(s) == "qwk record" and rc == 0 and not is_name(s):
                    run_id = out.split(":")[0].strip()
        yield res
    finally:
        stub.terminate()
        stub.wait(10)


def passed(span: str, rc: int) -> bool:
    return rc == 0 or (rc == 1 and key(span) in FINDINGS)


SPANS = list(dict.fromkeys(s for _, s in spans()))


@pytest.mark.parametrize("span", SPANS)
def test_every_documented_command_line_runs(results, span):
    if span in NOT_RUN:
        return
    line, rc, out, err = results[span]
    if span in KNOWN_DEFECTS:
        assert not passed(span, rc), f"`{span}` runs now: take it out of KNOWN_DEFECTS"
        return
    if passed(span, rc) or out.startswith("data, code and record agree"):  # qwk verify: 2 when the licence kept the
        return                                                             # card's series out of the bundle
    if is_name(span):
        words = span.split()
        full = [s for s, (_, r, _, _) in results.items() if s != span and s not in KNOWN_DEFECTS
                and (key(s) + " ").startswith(key(span) + " ") and all(w in s.split() for w in words)
                and passed(s, r)]
        stopped_for_inputs = rc == 2 and "the following arguments are required" in err
        assert full or stopped_for_inputs, (f"`{span}` names a command with no full documented line that runs, "
                                            f"and alone it exits {rc}: {err.strip()}")
        return
    assert False, f"`{span}` ran as `{line}` and exited {rc}:\n{(err.strip() or out.strip())[-2000:]}"


def test_the_allowlists_hold_only_documented_spans():
    """An entry whose text left the docs leaves the list too."""
    assert set(NOT_RUN) <= set(SPANS) and set(KNOWN_DEFECTS) <= set(SPANS)


def test_other_programs_lines_are_the_known_ones():
    """Other programs' lines are not run here; this pins the set, so a new one is a choice, not an accident."""
    assert other_program_spans() == {
        "claude --plugin-dir <that folder>", "claude -p",
        "codex plugin add quantwright@quantwright", "codex plugin marketplace add quantwright/quantwright-plugin",
        "uv", "uv tool install quantwright", 'uv tool install "quantwright[data]"', 'uv tool install "quantwright[methods]"'}


def doc_line(skill: str, prefix: str) -> str:
    found = [s for d, s in spans() if d == skill and s.startswith(prefix) and not is_name(s)]
    assert len(found) == 1, (skill, prefix, found)
    return found[0]


def test_the_run_line_then_its_card_line_makes_a_card(tmp_path):
    """idea's `qwk run --study <idea> --trades <trades.csv> -- python3 <strategy.py>` line, then its
    `qwk card --json latest ...` line on that version, make a card."""
    lab = tmp_path / "lab"
    lab.mkdir()
    with lab_env(lab, tmp_path / "home"):
        setup_lab(lab)
        shutil.copy(lab / "trades.csv", lab / "made.csv")
        toml = lab / ".quant" / "lab.toml"
        toml.write_text(re.sub(r"(?m)^runner_stdout = .*$", 'runner_results = "results.json"', toml.read_text()))
        (lab / "strategy.py").write_text(  # idea's contract: a trade list and results.json, from the user's own script
            "import json, shutil\nshutil.copy('made.csv', 'trades.csv')\n"
            "json.dump({'start': '2022-01-03', 'end': '2023-12-29', 'net': 0.1, 'hold': 0.05, 'trades': 73, 'tries': 1}, "
            "open('results.json', 'w'))\n")
        rc, out, err = run_line(substitute(doc_line("idea", "qwk run --study"), None), lab)
        assert rc == 0 and "net +10.0% vs holding +5.0%" in out, (out, err)
        rc, out, err = run_line(substitute(doc_line("idea", "qwk card --json latest"), None), lab)
        assert rc == 0, err
        card = json.loads(out)
        assert card["title"].startswith("qwk run ") and card["metrics"]["trades"] > 0, card


def test_three_versions_that_write_the_same_trades_file_are_all_kept(tmp_path):
    """What a user's script does: every version writes its own trades to the same trades.csv. idea says that qwk "keeps its
    trades", and check's lines compare the versions, so all of them must still be readable afterwards."""
    lab = tmp_path / "lab"
    lab.mkdir()
    with lab_env(lab, tmp_path / "home"):
        setup_lab(lab)
        toml = lab / ".quant" / "lab.toml"
        toml.write_text(re.sub(r"(?m)^runner_stdout = .*$", 'runner_results = "results.json"', toml.read_text()))
        head, *rows = (lab / "trades.csv").read_text().splitlines()
        for i in range(3):
            (lab / "strategy.py").write_text(
                f"import json\nopen('trades.csv', 'w').write({chr(10).join([head] + rows[i:]) + chr(10)!r})\n"
                "json.dump({'start': '2022-01-03', 'end': '2023-12-29', 'net': 0.1, 'hold': 0.05, "
                f"'trades': {len(rows) - i}, 'tries': 1}}, open('results.json', 'w'))\n")
            rc, out, err = run_line(substitute(doc_line("idea", "qwk run --study"), None), lab)
            assert rc == 0, (out, err)
        rc, out, err = run_line(substitute(doc_line("check", "qwk snooping grid"), None), lab)
        assert rc == 0, err
        assert "checks on 4 versions" in out, out  # these three and the lab's own v0
