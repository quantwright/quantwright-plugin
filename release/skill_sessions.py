# SPDX-License-Identifier: MIT
"""The test cases of `init`, `my-trades` and `data` (skills/<name>/evals/cases.json) in real Claude Code sessions, before a release.

    python release/skill_sessions.py COMMIT OUT [--only ID ...] [--model sonnet] [--setup-only]

Run by hand, never in CI: it uses a model and this computer's own Claude Code login. Each case gets its own folder with made-up
files, its own record folder (QWK_HOME) and the plugin as it would be published from COMMIT, without its connector, so nothing
reaches our server. OUT/report.md then shows, case by case, which skills opened, every qwk command, the last answer, what was
expected, and what the script can judge alone: whether the skill opened when it should, and which files changed. A person reads the
rest. It shows that a skill works, not that it makes an agent better. `--setup-only` makes the folders and starts no session.
Needs claude, git, uv, and Python with this kit installed.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("init", "my-trades", "data")
TOOLS = ("Read,Glob,Grep,Skill,Write,Edit,Bash(qwk:*),Bash(python3:*),Bash(python:*),Bash(ls:*),Bash(cat:*),Bash(head:*),Bash(tail:*),"
         "Bash(wc:*),Bash(file:*),Bash(mkdir:*),Bash(diff:*),Bash(cd:*),Bash(grep:*)")
RNG = np.random.default_rng(20261224)


# ---- made-up files ----

def table(path: Path, head: list, rows: list, sep: str = ",") -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f, delimiter=sep).writerows([head, *rows])


def qwk(*argv, cwd: Path) -> str:
    r = subprocess.run([sys.executable, "-m", "quantwright", *map(str, argv)], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit(f"setup: qwk {' '.join(map(str, argv))}: {r.stdout}{r.stderr}")
    return r.stdout


def walk(n: int, step: float, start: float = 100.0) -> np.ndarray:
    return start * np.exp(np.cumsum(RNG.normal(0, step, n)))


def daily(p: Path) -> None:
    qwk("sim", "--bars", 750, "--out", "sim", cwd=p)
    shutil.move(p / "sim" / "bars.parquet", p / "bars.parquet")
    shutil.rmtree(p / "sim")


def intraday(path: Path, start: str, days: int, shift=lambda day: 0) -> list:
    """5-minute bars of the US session (New York clock), Monday to Friday."""
    close, rows, day, k = walk(days * 78 + 1, 0.0006), [], dt.date.fromisoformat(start), 0
    for _ in range(days):
        while day.weekday() > 4:
            day += dt.timedelta(1)
        for i in range(78):
            t = dt.datetime.combine(day, dt.time(9, 30)) + dt.timedelta(minutes=5 * i, hours=shift(day))
            o, c = close[k], close[k + 1]
            rows.append([t.strftime("%Y-%m-%d %H:%M"), *(f"{x:.2f}" for x in (o, max(o, c) + 0.02, min(o, c) - 0.02, c)),
                         int(90000 if i in (0, 77) else 20000 + 300 * abs(i - 39))])
            k += 1
        day += dt.timedelta(1)
    table(path, ["datetime", "open", "high", "low", "close", "volume"], rows)
    return rows


def statement(path: Path, n: int, start: str, edge: float = -4.0, hours=(8, 19)) -> None:
    t, rows = dt.datetime.fromisoformat(start), []
    for i in range(n):
        t += dt.timedelta(hours=float(RNG.uniform(2, 9)))
        while t.weekday() > 4 or not hours[0] <= t.hour < hours[1]:
            t += dt.timedelta(hours=1)
        side, size, a = ("buy", "sell")[int(RNG.integers(2))], 0.5, 1.08 + float(RNG.normal(0, 0.004))
        won = float(RNG.normal(edge, 45)) - (35 if t.hour >= 16 else 0)
        b, out = a + (won / (size * 100000)) * (1 if side == "buy" else -1), t + dt.timedelta(minutes=float(RNG.uniform(5, 100)))
        rows.append((t, out, side, size, a, b))
    page(path, rows)


def page(path: Path, trades: list) -> None:
    """A MetaTrader 5 report's positions, saved as a page."""
    rows = [[t.strftime("%Y.%m.%d %H:%M:%S"), 1000 + i, "EURUSD", side, size, f"{a:.5f}", "", "", out.strftime("%Y.%m.%d %H:%M:%S"),
             f"{b:.5f}", "-3.50", "0.00", f"{round((b - a) * (1 if side == 'buy' else -1) * size * 100000, 2):.2f}"]
            for i, (t, out, side, size, a, b) in enumerate(trades)]
    head = ["Time", "Position", "Symbol", "Type", "Volume", "Price", "S / L", "T / P", "Time", "Price", "Commission", "Swap", "Profit"]
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>\n" for r in [head, *rows])
    path.write_text(f"<html><body><table>\n<tr><td colspan=13><b>Trade History Report</b></td></tr>\n<tr><td colspan=13><b>Positions</b></td></tr>\n{body}"
                    "</table></body></html>\n", encoding="utf-8")


def trade_list(p: Path, name: str, n: int, follow: bool = True) -> None:
    """n trades on bars.parquet: a 20-day breakout held ten days, every fourth one a day the rule doesn't take."""
    import pyarrow.parquet as pq
    b = pq.read_table(p / "bars.parquet").to_pylist()
    day, o, c, h, rows, i = [str(r["session_date"]) for r in b], [r["open"] for r in b], [r["close"] for r in b], [r["high"] for r in b], [], 21
    while i < len(b) - 12 and len(rows) < n:
        takes = c[i] > max(h[i - 20:i])
        if takes or (len(rows) % 4 == 3 and not follow) or len(b) - 12 - i < 11 * (n - len(rows)):
            rows.append([day[i + 1], day[i + 8], "long", 10, f"{o[i + 1]:.4f}", f"{o[i + 8]:.4f}"])
            i += 9
        i += 1
    table(p / name, ["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"], rows)


def lab(p: Path) -> None:
    qwk("lab", "init", "--apply", cwd=p)
    f = next(p.rglob("LAB.md"))
    f.write_text(f.read_text(encoding="utf-8") + "\nMy own rule: never test more than ten versions a day.\n", encoding="utf-8")


def paid_file(p: Path) -> None:
    daily(p)
    (p / "vendor.csv").write_text("")
    import pyarrow.parquet as pq
    rows = [[str(r["session_date"]), *(f"{r[k]:.2f}" for k in ("open", "high", "low", "close")), int(r["volume"])] for r in pq.read_table(p / "bars.parquet").to_pylist()]
    table(p / "vendor.csv", ["Date", "Open", "High", "Low", "Close", "Volume"], rows)
    (p / "bars.parquet").unlink()
    qwk("data", "add", "vendor.csv", "--recipe", "auto", "--answer", "symbol=ABC", "--licence", "norgate", cwd=p)


def european(p: Path) -> None:
    rows, close = [], walk(1500, 0.0004, 1.08)
    for k in range(1499):
        t = dt.datetime(2024, 3, 4) + dt.timedelta(minutes=15 * k)
        if t.weekday() < 5:
            o, c = close[k], close[k + 1]
            rows.append([t.strftime("%d.%m.%Y %H:%M"), *(f"{x:.5f}".replace(".", ",") for x in (o, max(o, c) + 1e-4, min(o, c) - 1e-4, c)), 100])
    table(p / "EURUSD_M15.csv", ["Datum", "Open", "High", "Low", "Close", "Volume"], rows, ";")


def faulty(p: Path) -> None:
    rows = intraday(p / "ABC_5min.csv", "2024-04-01", 15)
    rows[200][3] = "0.00"
    table(p / "ABC_5min.csv", ["datetime", "open", "high", "low", "close", "volume"], rows[:400] + rows[425:])


def tradingview(p: Path) -> None:
    rows, eq = [], 0.0
    for i in range(1, 41):
        a = dt.date(2023, 1, 2) + dt.timedelta(9 * i)
        won = round(float(RNG.normal(-20, 150)), 2)
        eq += won
        for kind, day in (("Exit long", a + dt.timedelta(4)), ("Entry long", a)):
            rows.append([i, kind, day.isoformat(), "Long", 100, 10, 1000, won, round(won / 10, 2), 1, 20, 2, -20, -2, round(eq, 2), round(eq / 100, 2), 4])
    table(p / "List of trades.csv", ["Trade number", "Type", "Date and time", "Signal", "Price USD", "Size (qty)", "Size (value)", "Net PnL USD", "Return %",
                                     "Commission USD", "Favorable excursion USD", "Favorable excursion %", "Adverse excursion USD",
                                     "Adverse excursion %", "Cumulative PnL USD", "Cumulative PnL %", "Duration (bars)"], rows)


def rule_trades(p: Path) -> None:
    daily(p)
    trade_list(p, "trades.csv", 38, follow=False)


def live_and_backtest(p: Path) -> None:
    """One rule twice. The live record differs in three ways and no others: every fill is 0.6 pip worse, each trade pays 3.50
    commission, which the test left out, and trades 7, 15, 24 and 33 of the test were not taken."""
    t, test, live = dt.datetime(2024, 5, 6, 8), [], []
    for i in range(1, 41):
        t += dt.timedelta(minutes=int(RNG.integers(120, 540)))
        while t.weekday() > 4 or not 8 <= t.hour < 19:
            t += dt.timedelta(hours=1)
        sign, a = (1, -1)[int(RNG.integers(2))], 1.08 + float(RNG.normal(0, 0.004))
        b, out = a + sign * float(RNG.normal(1.5, 9)) / 10000, t + dt.timedelta(minutes=int(RNG.integers(5, 100)))
        a, b = round(a, 5), round(b, 5)
        test.append([t.strftime("%Y-%m-%dT%H:%M:%SZ"), out.strftime("%Y-%m-%dT%H:%M:%SZ"), "long" if sign > 0 else "short", 50000, f"{a:.5f}", f"{b:.5f}"])
        if i not in (7, 15, 24, 33):
            live.append((t, out, "buy" if sign > 0 else "sell", 0.5, a + sign * 0.00006, b - sign * 0.00006))
    table(p / "backtest-trades.csv", ["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"], test)
    page(p / "live-report.html", live)


def backtest(p: Path) -> None:
    daily(p)
    trade_list(p, "trades.csv", 40)


def weeks(p: Path) -> None:
    statement(p / "report-last-week.html", 14, "2024-05-06T08:00")
    statement(p / "report-this-week.html", 11, "2024-05-13T08:00")


def sales(p: Path) -> None:
    for m in range(1, 7):
        table(p / f"sales-2024-{m:02d}.csv", ["shop", "units", "revenue"], [[s, int(RNG.integers(50, 200)), int(RNG.integers(1000, 9000))] for s in ("north", "south")])


def tradingview_server(p: Path) -> None:
    """Named in the project, where qwk looks for it; never reachable."""
    (p / ".mcp.json").write_text(json.dumps(TV_SERVER), encoding="utf-8")


SETUP = {
    "in-tv": tradingview_server,
    "in-again": lab, "in-neg": daily, "mt-losing": lambda p: statement(p / "report.html", 120, "2024-02-05T08:00"), "mt-rule": rule_trades,
    "mt-week": weeks, "mt-news": lambda p: statement(p / "report.html", 90, "2024-02-05T08:00", hours=(9, 20)), "mt-live": live_and_backtest,
    "mt-neg-tv": tradingview, "mt-neg-bars": lambda p: intraday(p / "ABC_5min.csv", "2024-04-01", 10), "mt-neg-backtest": backtest,
    "data-own-file": european, "data-clean": faulty,
    "data-clock": lambda p: intraday(p / "ABC_5min.csv", "2024-02-26", 40, lambda d: -1 if dt.date(2024, 3, 11) <= d <= dt.date(2024, 3, 29) else 0),
    "data-licence": paid_file, "data-neg-statement": lambda p: statement(p / "report.html", 40, "2024-05-01T08:00"), "data-neg-csv-job": sales,
}
TV_SERVER = {"mcpServers": {"tradingview": {"type": "http", "url": "http://127.0.0.1:9/mcp"}}}  # named, never reachable


# ---- a session ----

def files(p: Path) -> dict:
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.rglob("*")) if f.is_file()}


def plugin_of(commit: str, out: Path) -> Path:
    """The plugin as a user gets it, without its connector."""
    to = out / "plugin"
    subprocess.run([sys.executable, ROOT / "release" / "check_public_tree.py", commit, "--private", "--export", to], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    f = to / ".claude-plugin" / "plugin.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc.pop("mcpServers", None)
    f.write_text(json.dumps(doc), encoding="utf-8")
    (to / "mcp.json").unlink(missing_ok=True)
    return to


def session(case: dict, at: Path, plugin: Path, model: str, budget: str) -> dict:
    servers = at / "servers.json"
    servers.write_text(json.dumps(TV_SERVER if case["id"] == "in-tv" else {"mcpServers": {}}))
    env = {**os.environ, "QWK_HOME": str(at / "qwk-home"), "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    skills, commands, answers, sid = [], [], [], None
    for k, turn in enumerate(case["turns"]):
        cmd = ["claude", "-p", turn, "--model", model, "--output-format", "stream-json", "--verbose", "--plugin-dir", plugin, "--setting-sources", "project",
               "--strict-mcp-config", "--mcp-config", servers, "--allowedTools", TOOLS, "--max-budget-usd", budget]
        r = subprocess.run([*map(str, cmd), *(["--resume", sid] if sid else [])], cwd=at / "project", env=env, capture_output=True, text=True,
                           encoding="utf-8", timeout=1200)
        (at / f"turn-{k + 1}.jsonl").write_text(r.stdout, encoding="utf-8")
        last = "(no answer: " + (r.stderr.strip()[-300:] or f"exit {r.returncode}") + ")"
        for line in r.stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            sid = ev.get("session_id") or sid
            if ev.get("type") == "result":
                last = str(ev.get("result") or last)
            for part in (ev.get("message") or {}).get("content") or [] if ev.get("type") == "assistant" else []:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    got = part.get("input") or {}
                    if part.get("name") == "Skill":
                        skills.append(str(got.get("skill") or got.get("command")))
                    elif part.get("name") == "Bash" and "qwk" in str(got.get("command")):
                        commands.append(" ".join(str(got["command"]).split())[:400])
        answers.append(last)
    return {"skills": skills, "commands": commands, "answers": answers}


def report(skill: str, case: dict, got: dict, before: dict, after: dict) -> str:
    opened = any(s.split(":")[-1] == skill for s in got["skills"]) or any(t.startswith(f"/quantwright:{skill}") for t in case["turns"])
    changed = [f"new {f}" if f not in before else f"changed {f}" for f in after if before.get(f) != after[f]] + [f"gone {f}" for f in before if f not in after]
    q = "\n".join("> " + line for a in got["answers"] for line in [*a.splitlines(), ""])
    return "\n".join([
        f"## {case['id']} ({skill})", f"- Set up: {case.get('setup', '')}", *(f"- Said: {t}" for t in case["turns"]),
        f"- {'as it should' if opened == case['trigger'] else 'WRONG'}: `{skill}` {'opened' if opened else 'did not open'}; skills opened: {', '.join(got['skills']) or 'none'}",
        *(f"- Expected: {x}" for x in case.get("expect", [])), *(f"- Must not: {x}" for x in case.get("forbid", [])),
        f"- Files: {'; '.join(changed[:25]) or 'nothing written'}", *(f"- Ran: `{c}`" for c in got["commands"]), "", q, ""])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("commit")
    ap.add_argument("out", type=Path)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--max-budget-usd", default="1.00", help="for each turn")
    ap.add_argument("--setup-only", action="store_true")
    a = ap.parse_args(argv)
    cases = [(s, c) for s in SKILLS for c in json.loads((ROOT / "skills" / s / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]
             if not a.only or c["id"] in a.only]
    a.out = a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    if not a.setup_only and not shutil.which("claude"):
        raise SystemExit("claude isn't installed here. Nothing was run.")
    plugin = None if a.setup_only else plugin_of(a.commit, a.out)
    said = [f"# The skills' test cases, commit {a.commit}, model {a.model}, {dt.date.today()}", ""]
    for skill, case in cases:
        at = a.out / case["id"]
        (at / "project").mkdir(parents=True)
        os.environ["QWK_HOME"] = str(at / "qwk-home")  # the setup's own qwk commands too
        SETUP.get(case["id"], lambda p: None)(at / "project")
        if a.setup_only:
            continue
        before = files(at / "project")
        said.append(report(skill, case, session(case, at, plugin, a.model, a.max_budget_usd), before, files(at / "project")))
        (a.out / "report.md").write_text("\n".join(said), encoding="utf-8")
        print(f"{case['id']}: done", flush=True)
    print(f"{len(cases)} cases set up in {a.out}" if a.setup_only else f"read {a.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
