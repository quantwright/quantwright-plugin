# SPDX-License-Identifier: MIT
"""`qwk lab …`, `qwk graph …` and `qwk learn …`. Exit codes as `qwk`: 0 ok, 1 problems or a question, 2 not checked."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import band, graph, guard, ingest, lockbox
from .common import find_lab


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qwk")
    top = p.add_subparsers(dest="group", required=True)

    lab = top.add_parser("lab", help="the lab's guard, band and lockbox texts")
    ls = lab.add_subparsers(dest="cmd", required=True)
    g = ls.add_parser("guard", help="the TradingView ask rules")
    gs = g.add_subparsers(dest="gcmd", required=True)
    gi = gs.add_parser("install")
    gi.add_argument("--lab")
    gi.add_argument("--server", help="the TradingView server's name in your MCP config")
    gi.add_argument("--tools", help="comma-separated TradingView tool names, for the snapshot in lab.toml")
    gi.add_argument("--training-off", choices=sorted(guard.ANSWERS))
    gi.add_argument("--ask-optout", choices=["on", "off"], help="on: TradingView backtests follow your own "
                    "allow rule instead of asking each time; off: ask before each one again")
    gs.add_parser("remove").add_argument("--lab")
    ls.add_parser("init-file", help="write .quant/lab.toml if the folder has none").add_argument("--lab")
    ls.add_parser("read-limit", help="keep the agent's file reads inside this lab (Claude Code's "
                  "permissions.blockReadsOutsideWorkingDirectories); init offers it, default no").add_argument("--lab")
    it = ls.add_parser("init", help="the file work of /quantwright:init ($quantwright:init in Codex): --plan lists "
                       "it and writes nothing; --apply does it")
    itg = it.add_mutually_exclusive_group(required=True)
    itg.add_argument("--plan", action="store_true", help="one line per file, what --apply would do; writes nothing")
    itg.add_argument("--apply", action="store_true", help="copy LAB.md and the rules, add the marker blocks, write "
                     "lab.toml and its file hashes; never overwrites a file you changed")
    it.add_argument("--lab")
    ch = ls.add_parser("codex-hook", help="the optional TradingView hook for Codex (.codex/hooks.json)")
    chs = ch.add_subparsers(dest="ccmd", required=True)
    ci = chs.add_parser("install")
    ci.add_argument("--lab")
    ci.add_argument("--server", help="the TradingView server's name in your Codex config")
    ci.add_argument("--all", action="store_true", help="accepted and ignored: every ported hook is the default")
    ci.add_argument("--no-tradingview", action="store_true", help="you don't use TradingView: write every hook but the "
                    "TradingView ones")
    b = ls.add_parser("band", help="the count band for the status line")
    b.add_argument("action", nargs="?", choices=["install", "mcp"],
                   help="install: put the band in Claude Code's status line; mcp: serve it to Codex's status line")
    b.add_argument("--lab")
    se = ls.add_parser("seal", help="the hidden years' start date, set before the first TradingView run")
    ses = se.add_subparsers(dest="scmd", required=True)
    ss = ses.add_parser("set")
    ss.add_argument("date", help="YYYY-MM-DD: the first hidden day; a run that reaches it is told so and logged as a look")
    ss.add_argument("--lab")
    pv = ls.add_parser("plan", help="planned versus done")
    pv.add_argument("planned", type=int)
    pv.add_argument("ran", type=int)
    ls.add_parser("lock", help="how to install the lockbox yourself (writes nothing)")
    ls.add_parser("unlock", help="the command that removes the lockbox (writes nothing)")
    rt = ls.add_parser("retire", help="a retirement record in the lab's log (counts as no try)")
    rt.add_argument("study")
    rt.add_argument("--reason", required=True, help="why you stop, in your own words")
    rt.add_argument("--lab")
    idp = ls.add_parser("idea", help="add an idea or move it on the board (counts as no try)")
    idp.add_argument("study")
    idp.add_argument("--state", default="idea", help="idea, testing, held-out or live")
    idp.add_argument("--note", help="why, in your own words")
    idp.add_argument("--lab")
    cd = ls.add_parser("cadence", help="when an idea is next reviewed (counts as no try)")
    cd.add_argument("study")
    cd.add_argument("--every", type=int, required=True, help="days between reviews")
    cd.add_argument("--from", dest="from_date", help="YYYY-MM-DD; today (UTC) if left out")
    cd.add_argument("--lab")

    ln = top.add_parser("learn", help="worked lab cases: commit a guess, then reveal the answer",
                        epilog=_learn_epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    lns = ln.add_subparsers(dest="cmd", required=True)
    lc = lns.add_parser("commit", help="commit your guess and a confidence for a case (before any reveal)")
    lc.add_argument("case")
    lc.add_argument("guess")
    lc.add_argument("confidence", help="0 to 100")
    lns.add_parser("reveal", help="the answer key, from our server, after your commit").add_argument("case")
    ld = lns.add_parser("decide", help="a research-decision exercise: list them, or show one")
    ld.add_argument("case", nargs="?")

    gr = top.add_parser("graph", help="the lab's local log")
    gsub = gr.add_subparsers(dest="cmd", required=True)
    for name in ("verify", "count"):
        gsub.add_parser(name).add_argument("--lab")
    ig = gsub.add_parser("ingest", help="ingest one QuantWright tool result (JSON on stdin)")
    ig.add_argument("--tool", required=True)
    ig.add_argument("--lab")
    return p


def _learn_epilog() -> str:
    """LRN-ii F-NEW-1: the worked cases, named where `qwk learn --help` shows them (from the kit's cases.json)."""
    from .common import read_json
    from .learn import CASES
    cases = [c for c in (read_json(CASES, {}) or {}).get("cases", []) if isinstance(c, dict) and c.get("id")]
    rows = "\n".join(f"  {c['id']}  {c.get('title', '')}" for c in cases)
    return ("worked cases on a synthetic market (a worked example, then a faded one; in Claude Code, "
            "/quantwright:learn <case>):\n" + rows + "\ndecision exercises: qwk learn decide")


NOT_A_LAB = "No lab here: type /quantwright:init in Claude Code ($quantwright:init in Codex) first."


def main(argv: list[str], out=None, err=None, stdin=None) -> int:
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    try:
        a = _parser().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 2
    if a.group == "lab" and a.cmd in ("lock", "unlock", "plan"):
        print(lockbox.lock_text() if a.cmd == "lock" else lockbox.unlock_text() if a.cmd == "unlock"
              else band.plan_vs_done(a.planned, a.ran), file=out)
        return 0
    if a.group == "learn":
        from . import learn
        code, text = (learn.commit(a.case, a.guess, a.confidence) if a.cmd == "commit" else learn.decide(a.case) if a.cmd == "decide"
                      else learn.reveal(a.case))
        print(text, file=out if code == 0 else err)
        return code
    lab = find_lab(getattr(a, "lab", None))
    if a.group == "lab" and a.cmd == "guard" and a.gcmd == "install":
        root = Path(a.lab).resolve() if a.lab else (lab or Path.cwd())
        tools = [t.strip() for t in a.tools.split(",") if t.strip()] if a.tools else None
        code, text = guard.install(root, a.server, a.training_off, tools,
                                  ask_optout=None if a.ask_optout is None else a.ask_optout == "on")
        if code == 0:
            from .codex import KIT_NOTICE
            text = f"{text}\n{KIT_NOTICE}"
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab" and a.cmd == "init":
        from . import initlab
        root = Path(a.lab).resolve() if a.lab else (lab or Path.cwd())
        if a.plan:
            print(initlab.plan_text(root), file=out)
            return 0
        code, text = initlab.apply(root)
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab" and a.cmd == "read-limit":
        code, text = guard.read_limit(Path(a.lab).resolve() if a.lab else (lab or Path.cwd()))
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab" and a.cmd == "init-file":
        code, text = guard.write_lab_file(Path(a.lab).resolve() if a.lab else (lab or Path.cwd()))
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab" and a.cmd == "codex-hook":
        from . import codex
        code, text = codex.install_hook(Path(a.lab).resolve() if a.lab else (lab or Path.cwd()), a.server,
                                        a.no_tradingview)
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab" and a.cmd == "band" and a.action == "mcp":
        return band.serve(stdin, out)
    if a.group == "lab" and a.cmd == "band" and a.action == "install":
        code, text = band.install(Path(a.lab).resolve() if a.lab else (lab or Path.cwd()))
        print(text, file=out if code == 0 else err)
        return code
    if lab is None:
        print(NOT_A_LAB, file=err)
        return 2
    if a.group == "lab" and a.cmd == "seal":
        code, text = seal_set(lab, a.date)
        print(text, file=out if code == 0 else err)
        return code
    if a.group == "lab":
        if a.cmd == "guard":
            code, text = guard.remove(lab)
            print(text, file=out if code == 0 else err)
            return code
        if a.cmd in ("retire", "idea", "cadence"):
            return _pipeline(a, lab, out, err)
        print(band.band(lab), file=out)
        return 0
    if a.cmd == "verify":
        code, lines = graph.verify(lab)
        print("\n".join(lines), file=out)
        return code
    if a.cmd == "count":
        print(graph.count_line(lab), file=out)
        return 0
    if not ingest.is_ours(a.tool):
        print("qwk graph ingest takes QuantWright's own tools only. Nothing was logged.", file=err)
        return 2
    try:
        ev = ingest.ingest(lab, a.tool, json.loads(stdin.read() or "null"))
    except (ValueError, graph.LogError) as e:
        print(getattr(e, "text", f"Couldn't ingest: {e}"), file=err)
        return 2
    print("Logged run event %d." % ev["seq"] if ev else "Nothing to log.", file=out)
    return 0


def _pipeline(a, lab: Path, out, err) -> int:
    from . import ideas
    try:
        if a.cmd == "retire":
            ev = ideas.retire(lab, a.study, a.reason)
            n = ev["tries_logged"]
            print(f"Retired {ev['study']} on {ev['ts'][:10]}. Your record keeps the reason. Tries logged: "
                  f"{n if n else 'not recorded'}. Hold-out: {ev['hold_out']}. (Event {ev['seq']}; counts as no try.)",
                  file=out)
        elif a.cmd == "idea":
            ev = ideas.idea(lab, a.study, a.state, a.note)
            print(f"{ev['study']}: {ev['state']} on {ev['ts'][:10]}. (Event {ev['seq']}; counts as no try.)", file=out)
        else:
            ev = ideas.cadence(lab, a.study, a.every, a.from_date)
            print(f"{ev['study']}: review every {ev['every_days']} days from {ev['from']}. (Event {ev['seq']}; "
                  "counts as no try.)", file=out)
    except ideas.Refused as e:
        print(e.text, file=err)
        return 1
    except graph.LogError as e:
        print(e.text, file=err)
        return 2
    return 0


def seal_set(lab: Path, date: str) -> tuple[int, str]:
    """The split date written to lab.toml `seal_date` and logged as a register event, before the first
    TradingView run, so the seal guard (H12, and `tv-codex` on Codex) knows the hidden years with no server study.
    Set once: moving it later would let results pick the split. Exit 0 set or already so, 1 refused."""
    import datetime as dt
    from .common import read_lab, set_lab_keys
    try:
        day = dt.date.fromisoformat(date).isoformat()
    except ValueError:
        return 1, f"{date!r} is not a date (YYYY-MM-DD). Nothing was written."
    old = str(read_lab(lab).get("seal_date") or "")
    if old and old[:10] == day:
        return 0, f"The hidden years already start on {day}."
    if old:
        return 1, (f"The hidden years already start on {old[:10]}. A seal is set once: moving it after runs would let "
                   "the results pick the split. Nothing was changed.")
    tv_runs = sum(1 for e in graph.read(lab) if e.get("type") == "version" and e.get("route") == "tv-self")
    set_lab_keys(lab, {"seal_date": day})
    ev = graph.append(lab, "register", {"by": "seal set", "seal_date": day})
    text = (f"Hidden years from {day}. Before a TradingView backtest that reaches them, Claude Code asks you first (Codex stops it), unless "
            f"your script has the seal guard input. A local run that reads them goes ahead and is logged as a look. (Register event {ev['seq']}.)")
    if tv_runs:
        text += f" {tv_runs} TradingView run{'s' if tv_runs > 1 else ''} logged before today saw every year."
    return 0, text
