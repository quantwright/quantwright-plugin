# SPDX-License-Identifier: MIT
"""The `qwk` command. Exit codes: 0 ok, 1 problems found, 2 not checked or refused (never a pass).

Nothing here reads a confirmation from stdin or the terminal: an agent can type into both. Spend is
approved only on the passkey page (moneygate.py). (`qwk erase` asks for a yes on stdin only against a slip;
it approves nothing.)
"""
from __future__ import annotations

import argparse
import getpass
import io
import json
import sys
import zipfile
from pathlib import Path

from . import __version__
from .util import LINE, NOT_CHECKED, OK, PROBLEMS, Refused, file_sha256, forget_folders, one_line, shown, test_dates


class Deps:
    """What the CLI talks to. Tests replace these with stubs; the defaults are the real ones."""

    def __init__(self, gate=None, databento_client=None, env=None, keyring=None, home=None, out=None, err=None,
                 court_server=None, commitment_server=None, opener=None, stdin=None):
        from . import moneygate
        self.gate = gate or moneygate.Gate(server=None)
        self.databento_client = databento_client
        self.env = env
        self.keyring = keyring
        self.home = home
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        # The court's real client by default (courtintake.HttpServer); tests pass a stub
        if court_server is None:
            from . import courtintake
            court_server = courtintake.HttpServer(env=env, opener=opener)
        self.court_server = court_server
        self.commitment_server = commitment_server
        self.stdin = stdin  # `qwk settings debrief-count on` asks here; None = sys.stdin, which must be a terminal
        self.opener = opener  # qwk verify <record-url>: the HTTP opener (None = urllib's)


def _p(deps, text=""):
    print(text, file=deps.out)


def tvread_help() -> str:
    from .tvread import SAFE_WORDING
    return SAFE_WORDING


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qwk", description="QuantWright kit. Research software, not financial advice.",
                                epilog="Help: support@quantwright.com")
    p.add_argument("--version", action="version", version=f"qwk {__version__}")
    from .statement.generic import DATE_ORDER_FLAG
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="an ordered checklist with the next step").add_argument("--lab")
    st = sub.add_parser("settings", help="settings you set yourself")
    st.add_argument("name", choices=["databento-cap", "debrief-count"])
    st.add_argument("value", nargs="?", choices=["on", "off", "status"], help="debrief-count: on (you answer in your own "
                    "terminal), off, or status (the default)")
    st.add_argument("--set-on", help="databento-cap: the date you set Databento's monthly limit in its portal")

    rr = sub.add_parser("rerun", help="re-run a card from its record with this kit, for example after a correction")
    rr.add_argument("run", help="a run id from qwk record")
    rr.add_argument("--lab")

    r = sub.add_parser("record", help="log one version you tried (logged on your machine)")
    r.add_argument("--label", required=True)
    r.add_argument("--study", default="default")
    r.add_argument("--trades")
    r.add_argument("--bars")
    r.add_argument("--capital", type=float)
    r.add_argument("--mode", type=int, choices=[3, 4])
    r.add_argument("--params", help="JSON object of the version's parameters")
    r.add_argument("--start", help="the first date tested, YYYY-MM-DD (with --end)")
    r.add_argument("--end", help="the last date tested, YYYY-MM-DD")
    r.add_argument("--source")
    r.add_argument("--code", action="append", default=[], help="the strategy file(s): the same code, parameters "
                   "and data again is one try (the run cache)")
    r.add_argument("--lab")

    # `qwk run -- <runner>`, one backtest with your own runner, its version logged and its facts printed
    rn_ = sub.add_parser("run", help="run one backtest with your own runner (after --), log the version and print the "
                         "facts: version, versions logged since when, net vs holding, trades")
    rn_.add_argument("--study", default="default")
    rn_.add_argument("--each", action="append", default=[], metavar="NAME=V1,V2", help="run once per value, put into the command where "
                     "{NAME} stands (also in --trades, --code and --bars); with several --each, every combination. Each run is a version and a try")
    rn_.add_argument("--label", help="a name for the version (default: the command)")
    rn_.add_argument("--code", action="append", default=[], help="another file whose bytes make the version (the files "
                     "the command names are read already)")
    rn_.add_argument("--trades", help="the trade list the run writes, kept with the version for `qwk card`")
    rn_.add_argument("--bars", help="the bars it ran on, kept with the version for `qwk card` and `qwk robustness`")
    rn_.add_argument("--capital", type=float, help="the account it traded, kept with the version for `qwk card`")
    rn_.add_argument("--lab")

    # leak-test's truncation probe, your runner re-run on bars cut at its own entries
    lp_ = sub.add_parser("leak-probe", help="re-run your runner (after --, with {bars} and {trades}) on bars cut at its "
                         "entries and list the trades that change; logs nothing")
    lp_.add_argument("--bars", required=True, help="the bars file your runner reads (.csv or .parquet)")
    lp_.add_argument("--cuts", type=int, default=10, help="how many cut points (default 10; each is one more run)")

    c = sub.add_parser("card", help="the card as JSON, figures and chart series")
    c.add_argument("--json", action="store_true", required=True)
    c.add_argument("run", nargs="?", default=None, help="a run id from qwk record, or 'latest'")
    c.add_argument("--trades")
    c.add_argument("--bars", help="the bars the run tested: open trades are valued at each day's close (with a run id "
                   "too, in place of any recorded ones)")
    for f, w in (("--start", "first"), ("--end", "last")):
        c.add_argument(f, help=f"the {w} date tested, YYYY-MM-DD (default: what the run stated)")
    c.add_argument("--capital", type=float)
    c.add_argument("--costs")
    c.add_argument("--study", help="the study (default 'default'); with 'latest', that study's latest run")
    c.add_argument("--tries-declared", type=int)
    c.add_argument("--mode", type=int, choices=[1, 3, 4])
    c.add_argument("--title")
    c.add_argument("--source")
    c.add_argument("--lab")
    c.add_argument("--seed-id", action="append", default=[], help="a seed id QuantWright issued before the run")
    c.add_argument("--server-seed", help="that seed's value; the card's Monte Carlo then uses it")
    for f in ("--rule-file", "--band-text", "--decision-text", "--size-typed", "--review-date"):
        c.add_argument(f, help="Rule sheet: your own words, shown as you typed them")

    s = sub.add_parser("sim", help="a seeded synthetic market (synthetic, not market data)")
    s.add_argument("--seed", type=int, default=20261125)
    s.add_argument("--edge", type=float, default=0.0)
    s.add_argument("--bars", type=int, default=2000)
    s.add_argument("--out")
    s.add_argument("--holdout", action="store_true")
    s.add_argument("--leak", action="store_true")
    s.add_argument("--check", action="store_true")
    s.add_argument("--study", default="default")
    s.add_argument("--lab")

    # SIM:IDX1 and the family-shaped Sim generators (synthetic, not market data)
    sm = sub.add_parser("sim-market", help="SIM:IDX1 or a family-shaped synthetic market (synthetic, not market data)")
    sm.add_argument("kind", choices=["SIM:IDX1", "pairs", "cross-section", "carry", "events"])
    sm.add_argument("--seed", type=int, default=20261125)
    sm.add_argument("--out")
    sm.add_argument("--from", dest="start", default="2006-01-02", help="SIM:IDX1 only: the first weekday")
    sm.add_argument("--to", dest="end", default="2025-12-31", help="SIM:IDX1 only: the last weekday")
    sm.add_argument("--no-effect", action="store_true", help="families: the null market of the same shape")
    sm.add_argument("--break-at", type=int, help="families: the day index from which the planted effect is off")

    a = sub.add_parser("artifact", help="footer and check for a quant artifact")
    asub = a.add_subparsers(dest="acmd", required=True)
    asub.add_parser("footer").add_argument("card")
    ac = asub.add_parser("check")
    ac.add_argument("file")
    ac.add_argument("--lab")
    # The kit's join.py as a command, so a skill needs no plugin path; bytes equal to join.py's
    aj = asub.add_parser("join", help="join the template, `qwk artifact footer` and `qwk card --json` into one HTML file")
    aj.add_argument("footer")
    aj.add_argument("card")
    aj.add_argument("out")
    aj.add_argument("preview", nargs="?", help="`qwk mode2-preview` output (empty for any card but a mode-2 one)")
    aj.add_argument("--template", help="default: the kit's templates/artifact/tear-sheet.html")
    aj.add_argument("--lab", help="the lab whose log gives the tries tree (default: the current folder), as join.py --lab")

    h = sub.add_parser("hook", help="hook entry points")
    h.add_argument("name", choices=["artifact-check"])
    h.add_argument("--codex", action="store_true", help="the event comes from Codex (an apply_patch names the files)")

    cb = sub.add_parser("combine", help="the combined number of tries N (the one exact piece of combine)")
    cbs = cb.add_subparsers(dest="ccmd", required=True)
    cn = cbs.add_parser("n")
    cn.add_argument("rules", nargs="+", help="each rule's tries, or its card JSON file")
    cn.add_argument("--weight-sets", type=int, required=True, help="weight sets tried so far, the first included")

    k = sub.add_parser("keep", help="keep your own typed note (no TradingView output)")
    k.add_argument("--note")
    k.add_argument("--study", default="default")
    k.add_argument("--tag", action="append", default=[])
    k.add_argument("--json", dest="as_json")
    k.add_argument("--lab")

    rp = sub.add_parser("review-packet", help="the code, spec and pre-registration for the reviewer subagent, nothing else")
    rp.add_argument("--spec", required=True)
    rp.add_argument("--prereg")
    rp.add_argument("code", nargs="+")

    v = sub.add_parser("verify", help="check the lab's local log (self-reported; only the server's count is one others can rely on), "
                       "a bundle against your copy of the data, or a record link against quantwright.com/ledger")
    v.add_argument("path", nargs="?", default=".quant", help="the lab, a bundle.zip, or a record link")
    v.add_argument("--data", action="append", default=[], help="bundle.zip: your own copy of each dataset, in order")
    v.add_argument("--card", help="record link: your card export, whose ledger block (row, row_salt) rebuilds the leaf; "
                   "bundle.zip: your own recomputed card, compared with the bundle's; needed when the bundle left its series out")
    v.add_argument("--save", help="bundle.zip: write the line and its details to this file (for the read-only checker)")
    # The bundle `qwk verify bundle.zip --data <copy>` checks
    ex = sub.add_parser("export", help="a bundle of a fingerprinted run or study (cards, code, hashes, the log); "
                        "never the prices")
    ex.add_argument("target", help="a run id from qwk record, 'latest', or a study name")
    ex.add_argument("--out", required=True, help="the bundle to write, e.g. bundle.zip")
    ex.add_argument("--code", action="append", default=[], required=True, help="the strategy file(s) the run "
                    "was fingerprinted with")
    ex.add_argument("--lab")

    # The tries you made anywhere, typed by you, into the local log
    td = sub.add_parser("tries-declared", help="log the tries you made anywhere (typed by you; never lowers a count)")
    td.add_argument("n", help="a whole number of 1 or more")
    td.add_argument("--study", default="default")
    td.add_argument("--lab")

    # The effective number of bets, and weights
    wt = sub.add_parser("weights", help="effective number of bets, and weights by a named rule")
    wts = wt.add_subparsers(dest="wcmd", required=True)
    we = wts.add_parser("enb")
    we.add_argument("returns", help="a file of {rule: {date: return}}, written from the user's cards")
    wc = wts.add_parser("calc")
    wc.add_argument("returns")
    wc.add_argument("--objective", required=True, help="equal-risk or min-variance")
    wc.add_argument("--user-started", action="store_true", help=argparse.SUPPRESS)  # asked nothing since 22 Dec 2026
    wc.add_argument("--lab")
    for meth, what in (("hrp", "hierarchical risk parity"), ("erc", "equal risk contribution"),
                       ("lw", "minimum variance on the Ledoit-Wolf shrunk covariance"), ("1n", "equal weights")):
        wm = wts.add_parser(meth, help=f"{what}: information only, counted")
        wm.add_argument("returns")
        wm.add_argument("--user-started", action="store_true", help=argparse.SUPPRESS)
        wm.add_argument("--lab")
    # The link-preview tags of a mode-2 file, from the card
    sub.add_parser("mode2-preview", help="link-preview text for a mode-2 file, written from the card").add_argument("card")
    # A kit file's absolute path, so a skill names `$(qwk path <resource>)` on every host (no plugin variable)
    sub.add_parser("path", help="the absolute path of one of the kit's files (templates, learn, pitfalls, ...)").add_argument(
        "resource")
    # Sim calibration of your pipeline; the robustness rows of a recorded run
    cal = sub.add_parser("calibration", help="Sim calibration of your whole pipeline: 20 sealed synthetic markets, "
                         "your stated p(edge) per market, scored by our server")
    calsub = cal.add_subparsers(dest="calcmd", required=True)
    cf = calsub.add_parser("fetch", help="get the 20 markets and check their committed hashes")
    cf.add_argument("--out", required=True)
    cf.add_argument("--set", default="current", dest="set_id")
    cs = calsub.add_parser("send", help="send only your 20 stated probabilities, then check the answer")
    cs.add_argument("dir")
    cs.add_argument("--predictions", required=True, help='JSON {"<market_id>": p(edge), ...} for all 20 markets')
    rb = sub.add_parser("robustness", help="robustness rows of a recorded run: entry one bar later, start 30 days "
                        "later, session one hour earlier/later, bars shifted by one bar (each logged; none is a try)")
    rbsub = rb.add_subparsers(dest="rbcmd", required=True)
    rbb = rbsub.add_parser("bars", help="write the shifted bars your code runs again on (each variant logged)")
    rbb.add_argument("run", help="a run id from qwk record (with --trades and --bars), or 'latest'")
    rbb.add_argument("--out", required=True)
    rbb.add_argument("--lab")
    rbr = rbsub.add_parser("rows", help="the rows as JSON (each variant that runs is logged first)")
    rbr.add_argument("run", help="a run id from qwk record (with --trades and --bars), or 'latest'")
    rbr.add_argument("--measure", default="net_return", choices=["sharpe", "net_return", "profit_factor",
                                                                  "expectancy", "max_drawdown", "win_rate"])
    rbr.add_argument("--bar", type=float, default=0.0)
    rbr.add_argument("--rerun", action="append", default=[], help="<variant>=<trades>: your code's trades on that "
                     "variant's shifted bars (session_earlier, session_later, bar_shift)")
    rbr.add_argument("--json", action="store_true", required=True)
    rbr.add_argument("--lab")

    sub.add_parser("lint", help="Pine and Python lints (the kit's pine/ engine)", add_help=False)
    sub.add_parser("lab", help="the lab's TradingView guard, count band and lockbox texts", add_help=False)
    sub.add_parser("graph", help="the lab's local log: verify, count, ingest", add_help=False)

    b = sub.add_parser("band", help="losing-streak and time-underwater band from your own trades")
    b.add_argument("--trades", required=True)
    b.add_argument("--json", action="store_true")
    sl = sub.add_parser("slices", help="honest slices: weekday, hour, setup, permutation-tested")
    sl.add_argument("--trades", required=True)
    sl.add_argument("--dims", default="weekday,hour")
    sl.add_argument("--tz", default="America/New_York")
    sl.add_argument("--permutations", type=int, default=10000)
    sl.add_argument("--statement", action="store_true", help="your real trades: slices are not logged as tries")
    sl.add_argument("--study", default="default")
    sl.add_argument("--mode", type=int, choices=[1, 2, 3, 4], default=3)
    sl.add_argument("--lab")
    me = sub.add_parser("mae", help="MAE and MFE of your trades, described (no best exit)")
    me.add_argument("--trades", required=True)
    me.add_argument("--bars", required=True)
    me.add_argument("--study", default="default")  # the exits shown here mark later tested exits
    me.add_argument("--lab")

    stm = sub.add_parser("statement", help="your broker statement, read and counted as /check does (local only)")
    stm.add_argument("file")
    stm.add_argument("--json", action="store_true", help="every trade and every figure; without it, the result in a few lines")
    stm.add_argument("--utc-offset", type=int, help="NinjaTrader: your PC's offset from UTC in minutes (e.g. -300)")
    for f in ("--balance", "--daily", "--max", "--target", "--max-loss", "--daily-loss"):
        stm.add_argument(f, type=float, help="a limit you state (percent of the balance; --max-loss/--daily-loss in money)")
    stm.add_argument(DATE_ORDER_FLAG, choices=["dmy", "mdy"], help="a generic CSV whose dates are all day 12 or less: dmy = day first, mdy = month first")
    stm.add_argument("--rules", help='your own typed rules as JSON, e.g. {"maxTradesPerDay": 3, "noEntryBefore": "09:45"}')
    stm.add_argument("--previous", help="last week's statement, for this week minus last week")
    stm.add_argument("--band-pool", action="append", default=[], help="statements whose trades draw the band")
    stm.add_argument("--trades-out", help="IBKR Flex only: write your round trips as a DATA-CONTRACT.md trade list")
    nw = sub.add_parser("news-window", help="your trades near US agency releases (BLS, BEA, FOMC)")
    nw.add_argument("file")
    nw.add_argument("--calendar", default=None, help="a dated calendar CSV; default: the one shipped with qwk")
    nw.add_argument(DATE_ORDER_FLAG, choices=["dmy", "mdy"], help="a generic CSV whose dates are all day 12 or less: dmy = day first, mdy = month first")
    nw.add_argument("--statement-zone", help="the statement's clock (IANA zone)")
    nw.add_argument("--utc-offset", type=int, help="NinjaTrader: your PC's offset from UTC in minutes")
    nw.add_argument("--firm-rules", help="a firm-rule CSV, or 'shipped' for the made-up sample rows qwk ships (Example Firm A to H; use your own file for a real firm)")
    nw.add_argument("--firm")
    nw.add_argument("--account")
    nw.add_argument("--phase")
    nw.add_argument("--minutes-before", type=float)
    nw.add_argument("--minutes-after", type=float)
    rn = sub.add_parser("rules", help="firm-rule history")
    rns = rn.add_subparsers(dest="rcmd", required=True)
    rno = rns.add_parser("notice", help="has the firm changed the rules you registered against?")
    rno.add_argument("--history", required=True)
    rno.add_argument("--rule-version", required=True, help="the rule_version you registered (<row id>@<date read>)")
    cm = sub.add_parser("commitment", help="salted run fingerprints (committed, never 'verified')")
    cms = cm.add_subparsers(dest="mcmd", required=True)
    for name in ("make", "check"):
        x = cms.add_parser(name)
        x.add_argument("--run", required=True)
        x.add_argument("--dataset", action="append", default=[], required=True)
        x.add_argument("--code", action="append", default=[], required=True)
        x.add_argument("--params")
        x.add_argument("--env-lock")
        x.add_argument("--costs")
        x.add_argument("--seed-id", action="append", default=[])
        x.add_argument("--lab")
    cms.add_parser("payload").add_argument("run")
    cms.add_parser("seed", help="ask the server for a seed for one random check (needs QUANTWRIGHT_API_KEY)").add_argument("study")

    ct = sub.add_parser("court", help="the registered court on your own numbers (opt-in)")
    cts = ct.add_subparsers(dest="kcmd", required=True)
    cs = cts.add_parser("send", help="send one settled week's sums and counts (never trades or prices)",
                        description="Send one settled week's sums and counts (never trades or prices). The week's "
                        "numbers come from `qwk fills court --freeze-id <id> --bars <file> --trades <file>`, "
                        "which works out every week since the freeze and sends them itself with --send; "
                        "never type a number here that you did not read from it.")
    cs.add_argument("--freeze-id", required=True, help="the id `qwk rule-freeze` printed (Frozen <id> ...)")
    cs.add_argument("--week", required=True, help="the ISO week, YYYY-Www")
    cs.add_argument("--net-sum", type=float, required=True, help="net R (or SU) summed over the week's trades, after "
                    "costs (qwk fills court gives it)")
    cs.add_argument("--k", type=int, required=True, help="the week's trade count")
    cs.add_argument("--baseline-sum", type=float, required=True, help="the same trades, each minus its matched "
                    "random entries (qwk fills court gives it)")
    cs.add_argument("--statement-sha256", required=True, help="SHA-256 of the file the week was counted from")
    for f, h in (("missed", "signals in the week none of your trades matched"),
                 ("extra", "trades closed in the week that match no signal"),
                 ("early", "fills more than one bar before the rule's"),
                 ("late-fills", "fills more than one bar after the rule's")):
        cs.add_argument("--" + f, type=int, default=0, help=h + " (qwk fills court counts it; default 0)")
    cs.add_argument("--long-holds", type=int, default=0,
                    help="the week's trades held longer than the freeze's block (more than 7 x b days)")
    cs.add_argument("--dataset", action="append", default=[], help="a catalogue dataset the numbers came from")
    cs.add_argument("--licence-row", action="append", default=[], help="a licence row id (e.g. broker_statement)")
    cs.add_argument("--source", action="append", default=[], help="where the trades came from, in words")
    cs.add_argument("--lab", help="the lab whose local freeze id names the server's freeze")

    co = sub.add_parser("costs", help="a costs.toml from your own fills")
    cos = co.add_subparsers(dest="ccmd", required=True)
    cf = cos.add_parser("from-fills", help="median slippage per side and observed commission from your own fills file")
    cf.add_argument("file")
    cf.add_argument("--out", help="where to write (default .quant/costs.toml)")
    cf.add_argument("--replace", action="store_true", help="overwrite an existing costs.toml (default: show the diff)")
    cf.add_argument("--lab")

    im = sub.add_parser("import", help="read your own TradingView export in place (local only, nothing kept)")
    isub = im.add_subparsers(dest="icmd", required=True)
    tvc = isub.add_parser("tv-csv", help=tvread_help(), description=tvread_help())
    tvc.add_argument("file")
    tvc.add_argument("--symbol", help="what the strategy traded, if the file name doesn't say")
    tvc.add_argument("--account", choices=["personal", "business"], help="your TradingView account type")
    tvc.add_argument("--tries-declared", type=int, help="versions you tried (typed by you): the deflated Sharpe at N")
    tvc.add_argument("--costs", help="a costs.toml (default .quant/costs.toml)")
    tvc.add_argument("--compare", help="your own backtest's trade list (DATA-CONTRACT.md trades): platform backtest")
    tvc.add_argument("--tolerance-minutes", type=float, default=1.0)
    tvc.add_argument("--lab")
    isub.add_parser("tv-chart", help="not available; it reads nothing").add_argument("file", nargs="?")

    va = sub.add_parser("validate", help="local walk-forward or purged CV over the versions you logged")
    va.add_argument("--study", default="default")
    va.add_argument("--method", choices=["walk-forward", "purged-cv"], required=True)
    va.add_argument("--windows", type=int, default=4)
    va.add_argument("--folds", type=int, default=5)
    va.add_argument("--purge-days", type=int, default=5, help="at least your longest holding period, in days")
    va.add_argument("--embargo-days", type=int, default=5)
    va.add_argument("--capital", type=float)
    va.add_argument("--bars", help="the bars the versions ran on: values trades held over a day at each day's close")
    va.add_argument("--lab")

    vc = sub.add_parser("vectors", help="recompute the conformance vectors")
    vc.add_argument("action", choices=["check", "generate"])
    vc.add_argument("dir")

    d = sub.add_parser("data", help="bring your own data")
    dsub = d.add_subparsers(dest="dcmd", required=True)
    pk = dsub.add_parser("peek")
    pk.add_argument("file")
    pk.add_argument("--licence", help="the licence row id of the file's source (for context_ok)")
    pk.add_argument("--show-values", action="store_true")
    pk.add_argument("--json", action="store_true")
    ad = dsub.add_parser("add")
    ad.add_argument("file", nargs="?")
    ad.add_argument("--recipe")
    ad.add_argument("--converter")
    ad.add_argument("--key", action="append", default=[])
    ad.add_argument("--override-multiplier", type=float, help="a multiplier you type; shown on the card")
    ad.add_argument("--answer", action="append", default=[], help="an answer to an open question: key=value")
    ad.add_argument("--licence", help="the licence row id of where the file came from (e.g. kibot, firstrate); stored "
                    "with the dataset instead of 'unknown'. Ask the user where the file came from.")
    ad.add_argument("--json", action="store_true")
    for name in ("verify", "describe"):
        x = dsub.add_parser(name)
        x.add_argument("ds")
    rb = dsub.add_parser("rebuild", help="re-run each dataset from raw/ and its converter; must reach the same root")
    rb.add_argument("ds", nargs="?")
    rb.add_argument("--lock", action="store_true", help="every dataset in .quant/data.lock")
    rb.add_argument("--lab")
    lk = dsub.add_parser("lock", help="pin datasets in .quant/data.lock (commit it; raw data stays out of git)")
    lk.add_argument("ds", nargs="+")
    lk.add_argument("--lab")
    dsub.add_parser("ls")
    # `data show` and `data rm` (rm asks first; raw/ is kept)
    dsh = dsub.add_parser("show", help="a dataset's versions, its licence row and its checks (never prices)")
    dsh.add_argument("ds")
    drm = dsub.add_parser("rm", help="remove a dataset from the catalogue (asks first; its raw file in raw/ is kept)")
    drm.add_argument("ds")
    drm.add_argument("--yes", action="store_true", help="remove without asking")
    drm.add_argument("--lab")
    dq = dsub.add_parser("quality", help="the quality report: quality.json, one line, exit 0 clean, 1 problems, 2 not "
                         "checked; allowances in .quant/data-checks.toml")
    dq.add_argument("ds")
    dq.add_argument("--venue", help="the exchange's four-letter code (XETR for Xetra), to check for missing trading days when the dataset names none")
    dq.add_argument("--lab")
    dsub.add_parser("edgar-ua", help="the User-Agent for an SEC EDGAR request: your own name and email, set once by "
                    "`qwk doctor` (exit 2 if none is set)")
    du = dsub.add_parser("universe", help="survivorship: names on your membership list that left it and have no data "
                         "here (exit 1), none (0), or a list with no end dates (2)")
    du.add_argument("members", help="your membership list: a CSV of symbol, start, end (empty end = still a member)")
    du.add_argument("--have", action="append", default=[], help="a symbol you have data for (default: the catalogue's)")
    du.add_argument("--from", dest="start", help="the study's first date, YYYY-MM-DD")
    du.add_argument("--to", dest="end", help="the study's last date, YYYY-MM-DD")
    du.add_argument("--json", action="store_true")
    dsub.add_parser("licences", help="the licence rows `qwk data add --licence` takes")
    adj = dsub.add_parser("adjust", help="split- or total-return-adjust a dataset from your corporate-actions table")
    adj.add_argument("ds")
    adj.add_argument("--actions", required=True, help="your table: ex_date, type (split|dividend), ratio, amount")
    adj.add_argument("--mode", choices=["splits", "total"], required=True)
    ro = dsub.add_parser("roll")
    ro.add_argument("ds")
    ro.add_argument("--roll-table")
    ro.add_argument("--adjust", choices=["back", "ratio", "none"], required=True)
    ro.add_argument("--rule", choices=["calendar", "volume", "oi"], default="calendar")
    g = dsub.add_parser("get", help="download from a paid vendor (quote, then your passkey approval)")
    g.add_argument("target", help="databento:<symbol>[,<symbol>...]")
    g.add_argument("--dataset", required=True)
    g.add_argument("--schema", required=True)
    g.add_argument("--start", required=True)
    g.add_argument("--end", required=True)
    g.add_argument("--stype-in", default="raw_symbol")
    g.add_argument("--max-cost")
    g.add_argument("--approval")
    cn2 = dsub.add_parser("connect")
    cn2.add_argument("vendor")
    # Sealed at download (`data fetch --seal`), self-sealed adds (`data add --seal`), `unseal`
    ksf = dsub.add_parser("fetch", help="download from Databento with the years from --seal sealed (uses your own Databento key, "
                          "in your keychain or DATABENTO_API_KEY, never sent to QuantWright; QuantWright holds only the "
                          "key to the sealed years; quote, then your passkey approval)")
    ksf.add_argument("target", help="databento:<symbol>[,<symbol>...]")
    for flag in ("--dataset", "--schema", "--start", "--end"):
        ksf.add_argument(flag, required=True)
    ksf.add_argument("--stype-in", default="raw_symbol")
    ksf.add_argument("--max-cost")
    ksf.add_argument("--approval")
    ksf.add_argument("--seal", required=True, help="YYYY-MM-DD: bars from this date on are sealed")
    ksf.add_argument("--study", required=True, help="the study the hidden years belong to")
    ksf.add_argument("--code", action="append", default=[], help="code files already fixed (usually none yet)")
    ksf.add_argument("--lab")
    ad.add_argument("--seal", help="YYYY-MM-DD: bars from this date on are self-sealed (your own file; no key is held)")
    ad.add_argument("--study", help="the study the self-sealed years belong to (with --seal)")
    ksu = sub.add_parser("unseal", help="open a study's sealed years once, after your passkey confirm")
    ksu.add_argument("study")
    ksu.add_argument("--code", action="append", default=[], help="the same code files given at the fetch")
    ksu.add_argument("--lab")
    rt = sub.add_parser("route", help="is the data you asked for already yours, and does the server serve it?")
    rt.add_argument("symbol")
    rt.add_argument("bar")
    rt.add_argument("dates", help="2020-01-01..2020-03-31")
    rt.add_argument("--served", choices=["yes", "no"], help="what describe_data said for this market")
    # The freeze-stamped export, verify-export, the rule-vs-you diff, the owner-row slot
    rf = sub.add_parser("rule-freeze", help="freeze a rule on our server (its clock) and keep its hashes here")
    rf.add_argument("--family", default="own code", help="leave out for your own strategy (it is frozen by its code's hash); "
                    "ma_cross if the trades are that rule's")
    rf.add_argument("--params", help="JSON object of the settings (ma_cross: fast, slow, r_pct, qty)")
    rf.add_argument("--data-mode", type=int, default=3, choices=[2, 3, 4])
    rf.add_argument("--lab")
    rf.add_argument("--max-hold-days", type=float, help="the rule's maximum hold in calendar days")
    rf.add_argument("--trades", help="the in-sample trade list; b follows its 95th-percentile hold")
    rf.add_argument("--json", action="store_true")
    # The server freeze, mode 3 (freeze_strategy with the run's commitment and statistics)
    rf.add_argument("--study", help="the API study (create_study) the run's commitment is made for")
    rf.add_argument("--commitment", metavar="RUN", help="the run id of `qwk commitment make` (its run_commitment)")
    rf.add_argument("--bars", help="the bars the trades ran on (for the matched random entries)")
    rf.add_argument("--symbol")
    rf.add_argument("--timeframe", help="the bar size, e.g. 1d")
    rf.add_argument("--versions", type=int, default=1, help="versions tried (the server never counts below its own)")
    rf.add_argument("--decision", help="what you will do on the verdict, in your words")
    pn = sub.add_parser("pine", help="the frozen rule as code with its stamp (Pine, NinjaScript, MQL5 or LEAN)")
    pns = pn.add_subparsers(dest="pine_cmd", required=True)
    pr = pns.add_parser("render", help="write a frozen rule with the freeze id, hashes and date in its header")
    pr.add_argument("--frozen", required=True, metavar="FREEZE_ID")
    pr.add_argument("--to", default="pine", choices=["pine", "ninjascript", "mql5", "lean"])
    pr.add_argument("--out")
    pr.add_argument("--lab")
    ve = sub.add_parser("verify-export", help="does this exported file still match its freeze?")
    ve.add_argument("file", nargs="+", help="the exported file, or every code file of a freeze of your own code")
    ve.add_argument("--lab")
    rv = sub.add_parser("rule-vs-you", help="your trades against your rule: a frozen rule replayed over their dates, or any rule's signal days (--signals)")
    rv.add_argument("statement", help="a broker statement, or with --signals also a trade list (entry_ts, exit_ts, side, ...)")
    rv.add_argument("--bars", required=True, help="daily bars of the rule's market (session_date, open..volume)")
    rv.add_argument("--freeze", help="a freeze id (the latest if left out)")
    rv.add_argument("--signals", help="a table with one row per day on which the rule says enter: session_date, and side "
                                      "(long or short) if it isn't always long. Counts and lists the trades that follow it and those that don't")
    rv.add_argument("--enter", choices=["next", "same"], default="next", help="with --signals: a trade follows a signal when it "
                                                                              "opens on the session after it (next) or on its day (same)")
    rv.add_argument("--instrument", help="only your trades whose instrument contains this")
    rv.add_argument("--utc-offset", type=int, default=None)
    rv.add_argument(DATE_ORDER_FLAG, choices=["dmy", "mdy"], help="a generic CSV whose dates are all day 12 or less: dmy = day first, mdy = month first")
    rv.add_argument("--tolerance-days", type=int, default=1)
    rv.add_argument("--json", action="store_true")
    rv.add_argument("--lab")
    cl = sub.add_parser("card-ledger", help="put the server's owner-row answer in your card export's ledger block")
    cl.add_argument("card", help="the card export (JSON)")
    cl.add_argument("owner_row", help="the owner-row answer (qw-owner-row-1, JSON)")
    cl.add_argument("--out")
    # The sizing and risk grid, the card's prop_pass series, tv-csv --prop. One block.
    from . import propcli
    said = ("your own past trades reshuffled through a firm's rules (profit target and drawdown limit only) at risk multiples "
            "you type: counts out of 10,000, in the order typed")
    said_grid = said + ". --prop-daily adds the firm's daily loss limit, and the largest size that stays under it"
    rg = sub.add_parser("risk-grid", help=said_grid, description=said_grid)
    rg.add_argument("--trades", required=True)
    rg.add_argument("--bars")
    rg.add_argument("--costs")
    rg.add_argument("--multiplier", type=float, help="point value, if qwk's contract table doesn't know the symbol")
    rg.add_argument("--lab")
    propcli.add_rule_args(rg)
    rg.add_argument("--prop-daily", type=float, help="the firm's daily loss limit, in the firm's dollars (a fixed amount): your days are reshuffled whole")
    propcli.add_rule_args(c, with_levels=True)
    propcli.add_rule_args(tvc, with_levels=True)
    # `data-audit`, `session-align`, `prop-rules-sim`. One block.
    from . import skills7cli
    skills7cli.add_parsers(sub)
    # `kelly`, on the shrunk claim only
    from . import kellycli
    kellycli.add_parsers(sub)
    # `fills`, `forward-check`; the handlers are in kbcli.py
    from . import kbcli
    kbcli.add_parsers(sub)
    # `floor look-ahead`, what a passed check could have caught
    from . import floor
    floor.add_parsers(sub)
    # `snooping grid`, `snooping control`; information only
    from . import snooping
    snooping.add_parsers(sub)
    # `typed-rule check|code|read`, a qw.rule/1 definition and its kit code; handlers in typedrulecli.py
    from . import typedrulecli
    typedrulecli.add_parsers(sub)
    # `study new`, one study folder with its question, pass-or-fail decision and pinned script
    sn = sub.add_parser("study", help="a new study folder: question, decision on pass or fail, versions, kill rule, "
                        "predictions, and a PEP 723 script")
    sns = sn.add_subparsers(dest="scmd", required=True)
    snn = sns.add_parser("new", help="write research/<name>/ (never overwrites)")
    snn.add_argument("name")
    snn.add_argument("--lab", help="the lab folder (default: here)")
    # The search cap. When as many versions are logged, the agent asks you before running more
    snc = sns.add_parser("cap", help="a cap on versions for a study: at the cap the agent asks you before running "
                         "more (it never blocks); logged, so a later change shows")
    snc.add_argument("name")
    snc.add_argument("cap", type=int)
    snc.add_argument("--lab", help="the lab folder (default: here)")
    # The debrief's log facts (since you were away, due for review), from code
    db = sub.add_parser("debrief", help="what the lab's log shows for the weekly debrief: since you were away and due "
                        "for review (--json reads only; --record marks the debrief done; local only)")
    dbx = db.add_mutually_exclusive_group(required=True)
    dbx.add_argument("--json", action="store_true")
    dbx.add_argument("--record", action="store_true", help="the debrief is done: the next one counts from now")
    db.add_argument("--lab", help="the lab folder (default: the nearest one above here)")
    # Erase one line of the local log by its number; the chain still verifies, N still counts it
    er = sub.add_parser("erase", help="erase one line of the local log by its number (its content and salt go; "
                        "its hash stays, so the chain still verifies; it still counts as one try)")
    er.add_argument("seq", type=int, help="the line's number (seq)")
    er.add_argument("--lab")
    er.add_argument("--yes", action="store_true", help="erase without asking (for agents)")
    return p


def utf8_stdio() -> None:
    """qwk's stdin, stdout and stderr are UTF-8 on every OS. On Windows a pipe otherwise takes the ANSI code page
    (cp1252), so a hook's JSON with a non-ASCII path was misread and text cp1252 can't encode crashed the print. A
    Windows console is UTF-8 already (PEP 528), and so is a POSIX UTF-8 locale: those are left as they are."""
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper) and s.encoding.lower().replace("-", "") != "utf8":
            try:
                s.reconfigure(encoding="utf-8", errors=s.errors)
            except (ValueError, OSError):
                pass


def _say_where_to_get_help(kind, error, trace) -> None:
    """sys.excepthook: the normal traceback, then where to ask. It only prints. Where the reader closed the output (`qwk ... | head`), no fault."""
    if issubclass(kind, BrokenPipeError):
        from .runner import close_output
        close_output()
        if sys.argv[1:2] == ["run"]:
            print("qwk run: its output was closed, so it stopped there. Every run that finished is logged; with --each, the same command again goes on.", file=sys.stderr)
        return
    sys.__excepthook__(kind, error, trace)
    if not issubclass(kind, KeyboardInterrupt):
        print("qwk stopped on an error it didn't expect. Nothing was sent to us. For help, send the text above to "
              "support@quantwright.com; take out anything you don't want to share.", file=sys.stderr)


def main(argv: list[str] | None = None, deps: Deps | None = None) -> int:
    if argv is None:  # started as `qwk` or `python -m quantwright` (a test passes its own argv)
        utf8_stdio()
        sys.excepthook = _say_where_to_get_help
    argv = sys.argv[1:] if argv is None else list(argv)
    deps = deps or Deps()
    forget_folders()
    if argv[:1] == ["lint"]:
        return _lint(argv[1:], deps)
    if argv[:1] == ["hook"] and argv[1:2] and argv[1] != "artifact-check":  # every bundled hook runs as `qwk hook <name>`
        from .lab import hooks as lab_hooks
        code, out, err = lab_hooks.run(argv[1], sys.stdin.read(), codex="--codex" in argv[2:])
        for text, stream in ((out, deps.out), (err, deps.err)):
            if text:
                print(text, file=stream)
        return code
    if argv[:2] == ["guard", "tv-codex"]:  # the optional Codex hook: the hook's JSON comes on stdin
        from .lab import hooks as lab_hooks
        code, out, err = lab_hooks.run("tv-codex", sys.stdin.read())
        for text, stream in ((out, deps.out), (err, deps.err)):
            if text:
                print(text, file=stream)
        return code
    if argv[:1] in (["lab"], ["graph"], ["learn"]):  # the lab core: the guard, the band, the local log, learn
        from .lab import cli as lab_cli
        return lab_cli.main(argv, out=deps.out, err=deps.err)
    if argv[:1] == ["leak-probe"]:  # everything after `--` is the runner's command, {bars} {trades}
        cut = argv.index("--") if "--" in argv else len(argv)
        try:
            a = _parser().parse_args(argv[:cut])
        except SystemExit as e:
            return int(e.code or 0) if e.code in (0, None) else NOT_CHECKED
        from . import leakprobe
        try:
            code, text = leakprobe.probe(a.bars, argv[cut + 1:], a.cuts)
        except Refused as e:
            print(e.text, file=deps.err)
            return e.code
        _p(deps, text)
        from . import hiddenyears
        hidden = hiddenyears.of("", None, bars=a.bars)
        end = hiddenyears._bars_end(Path(a.bars)) if hidden else None
        if end and end >= hidden["date"]:
            _p(deps, f"These bars hold the hidden years (from {hidden['date']}). This check shows no result of them, so it is no look.")
        return code
    if argv[:1] == ["run"]:  # everything after `--` is the runner's own command, passed unchanged
        cut = argv.index("--") if "--" in argv else len(argv)
        if "--" not in argv:
            try:
                extra = _parser().parse_known_args(argv)[1]
            except SystemExit as e:
                return int(e.code or 0) if e.code in (0, None) else NOT_CHECKED
            if extra:  # `qwk run python bt.py`: one instruction, not argparse's "unrecognized arguments"
                from .runner import NO_DASHES
                print(NO_DASHES.format(cmd=" ".join(extra)), file=deps.err)
                return NOT_CHECKED
        try:
            a = _parser().parse_args(argv[:cut])
        except SystemExit as e:
            return int(e.code or 0) if e.code in (0, None) else NOT_CHECKED
        from . import runner
        try:
            kw = {"study": a.study, "label": a.label, "lab": a.lab, "code": a.code, "trades": a.trades, "bars": a.bars, "capital": a.capital,
                  "out": deps.out, "err": deps.err}
            return runner.run_each(argv[cut + 1:], runner.read_each(a.each), **kw) if a.each else runner.run(argv[cut + 1:], **kw)
        except Refused as e:
            print(e.text, file=deps.err)
            return e.code
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0) if e.code in (0, None) else NOT_CHECKED
    try:
        code = _run(args, deps)
        _say_hidden(args, code, deps)
        return code
    except Refused as e:
        print(e.text, file=deps.err)
        return e.code
    except UnicodeDecodeError:
        print("A file you named isn't text qwk can read (UTF-8).", file=deps.err)
        return NOT_CHECKED
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError, PermissionError) as e:
        print(f"Couldn't use {e.filename}: {e.strerror}." if e.filename else f"Couldn't read a file: {e}.", file=deps.err)
        return NOT_CHECKED


def _say_hidden(a, code: int, deps) -> None:
    """Every check that described a trade list says when it reaches the hidden years, and logs the look (`run`, `record` and
    `card` do it themselves, before their own figures)."""
    if code != OK or a.cmd in ("card", "record"):
        return
    from . import hiddenyears, records
    lab, said = getattr(a, "lab", None), None
    if a.cmd == "robustness" and a.rbcmd == "rows":
        said = hiddenyears.note_run(records.find(a.run, lab), lab)
    elif getattr(a, "trades", None) and not getattr(a, "statement", False):
        said = hiddenyears.note_trades(getattr(a, "study", None) or "default", a.trades, bars=getattr(a, "bars", None), lab=lab)
    if said:
        print(said[0].upper() + said[1:] + ".", file=deps.err)


def _lint(rest, deps) -> int:
    try:
        import importlib.util
        from .kitroot import KIT_ROOT
        spec = importlib.util.spec_from_file_location("qw_pine_lint", KIT_ROOT / "pine" / "lint.py")
        lint = importlib.util.module_from_spec(spec)
        sys.modules["qw_pine_lint"] = lint  # the lint engine: in the plugin folder, or packaged in the wheel
        spec.loader.exec_module(lint)
    except (ImportError, OSError, AttributeError):
        print("Not checked: qwk lint needs the kit's pine/ folder (run it from the kit or the plugin).", file=deps.err)
        return NOT_CHECKED
    return lint.main(rest)


def _run(a, deps) -> int:
    from . import artifact, card, doctor, keep, records, sim
    from .stats import combined_n

    if a.cmd == "doctor":
        doctor.ask_edgar_user_agent(deps.home, deps.stdin, out=lambda t: _p(deps, t))  # asked once, in a terminal
        code, text = doctor.render(doctor.checklist(deps.home, a.lab, deps.env, deps.keyring))
        _p(deps, text)
        return code
    if a.cmd == "rerun":  # the card again from the same record, trades and bars; refuses if a file changed
        _p(deps, card.dumps(card.from_record(a.run, lab=a.lab)))
        return OK
    if a.cmd == "settings" and a.name == "debrief-count":  # the opt-in debrief count; local, default off
        return doctor.debrief_count_setting(a.value or "status", deps.home, stdin=deps.stdin, out=lambda t: _p(deps, t))
    if a.cmd == "settings":
        if not a.set_on:
            raise Refused("databento-cap needs --set-on <date>. Nothing was changed.")
        doctor.save_setting("databento_portal_cap_set_on", a.set_on, deps.home)
        _p(deps, f"Noted: you set Databento's monthly limit in its portal on {a.set_on}. qwk can't read that limit.")
        return OK
    if a.cmd == "record":
        try:
            params = json.loads(a.params) if a.params else None
        except json.JSONDecodeError as e:
            raise Refused(f"--params isn't JSON ({e}). Nothing was logged.")
        if params is not None and not isinstance(params, dict):
            raise Refused("--params must be a JSON object. Nothing was logged.")
        tested = test_dates(a.start, a.end) if a.start or a.end else None
        rid = records.record(a.label, a.study, params=params, trades=a.trades, bars=a.bars, capital=a.capital,
                             mode=a.mode, source=a.source, lab=a.lab, code=a.code or None, tested=tested)
        from . import hiddenyears
        hidden = hiddenyears.note_run(records.find(rid, a.lab), a.lab)
        n = records.logged_tries(a.study, a.lab)
        _p(deps, f"{rid}: logged on your machine ({n} version(s) in study {a.study}; self-reported).")
        if hidden:
            _p(deps, hidden[0].upper() + hidden[1:] + ".")
        if (a.start or a.end) and not tested:
            _p(deps, "The test dates weren't read, so they aren't in the record: give both as YYYY-MM-DD, the first one first.")
        return OK
    # `risk-grid`, `card --json` with a firm's rules, `import tv-csv --prop`. One block.
    from . import propcli
    if a.cmd == "risk-grid" or (a.cmd in ("card", "import") and propcli.wanted(a)):
        return propcli.run(a, deps)
    # `data-audit`, `session-align`, `prop-rules-sim`. One block.
    if a.cmd in ("data-audit", "session-align", "prop-rules-sim"):
        from . import skills7cli
        return skills7cli.run(a, deps)
    # `typed-rule`. One block.
    if a.cmd == "typed-rule":
        from . import typedrulecli
        return typedrulecli.run(a, deps)
    # `kelly`. One block.
    if a.cmd == "kelly":
        from . import kellycli
        return kellycli.run(a, deps)
    if a.cmd == "card":
        kw = {}
        if a.seed_id and a.server_seed:
            kw.update(seed_ids=a.seed_id, server_seed=a.server_seed)
        _p(deps, card.dumps(card.from_args(a, **kw)))
        return OK
    if a.cmd == "path":
        from . import kitpath
        _p(deps, str(kitpath.resolve(a.resource)))
        return OK
    if a.cmd == "sim":
        if a.leak:
            ok, text = sim.leak_check(a.seed)
            _p(deps, text)
            return OK if ok else PROBLEMS
        out = Path(a.out or f"sim-{a.seed}")
        if a.holdout:
            _p(deps, sim.holdout(a.seed, out, a.bars, a.edge, a.study, a.lab))
        else:
            _p(deps, sim.build(a.seed, out, a.bars, a.edge))
        return OK
    if a.cmd == "sim-market":  # one small block
        from . import simfamilies, simidx
        out = Path(a.out or f"sim-{a.kind.replace(':', '-').lower()}-{a.seed}")
        if a.kind == "SIM:IDX1":
            _p(deps, simidx.build(a.seed, out, a.start, a.end))
        else:
            _p(deps, simfamilies.build(a.kind, a.seed, out, not a.no_effect, a.break_at))
        return OK
    if a.cmd == "artifact":
        if a.acmd == "footer":
            _p(deps, artifact.footer(Path(a.card).read_text(encoding="utf-8")))
            return OK
        if a.acmd == "join":  # templates/artifact/join.py's own join(), so the bytes are the same
            import importlib.util
            from .kitroot import KIT_ROOT
            spec = importlib.util.spec_from_file_location("qw_artifact_join", KIT_ROOT / "templates" / "artifact" / "join.py")
            joiner = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(joiner)
            except OSError:
                raise Refused("Not joined: the kit's templates/artifact/join.py isn't installed. Nothing was written.")
            tpl = Path(a.template) if a.template else KIT_ROOT / "templates" / "artifact" / "tear-sheet.html"
            card_text = Path(a.card).read_text(encoding="utf-8")
            try:  # as join.py's main(): the tries tree from the lab's log and the verify line
                verify = artifact.verify_line(json.loads(card_text), Path(a.out).name)
                html = joiner.join(tpl.read_text(encoding="utf-8"), Path(a.footer).read_text(encoding="utf-8"),
                                   card_text, Path(a.preview).read_text(encoding="utf-8") if a.preview else "",
                                   artifact.tries_tree(a.lab), verify)
            except ValueError as e:
                raise Refused(f"Not joined: {e}. Nothing was written.")
            Path(a.out).write_text(html, encoding="utf-8")
            _p(deps, f"Joined: {a.out}")
            return OK
        probs = artifact.check_text(artifact.read_artifact(Path(a.file)), _recompute(a.lab))
        _p(deps, "\n".join(probs) if probs else "artifact check: every figure comes from the card block.")
        return PROBLEMS if probs else OK
    if a.cmd == "hook":
        return _hook_artifact(deps)
    if a.cmd == "combine":
        counts = []
        for r in a.rules:
            if Path(r).is_file():
                t = (json.loads(Path(r).read_text(encoding="utf-8")).get("tries") or {})
                if not t.get("n"):
                    raise Refused(f"{r}: tries not logged. Type them (--tries-declared) before combining. Nothing was computed.")
                counts.append(int(t["n"]))
            else:
                try:
                    counts.append(int(r))
                except ValueError:
                    raise Refused(f"{r!r} is neither a number of tries nor a card file. Nothing was computed.")
        try:
            n = combined_n(counts, a.weight_sets)
        except ValueError as e:
            raise Refused(f"{e}. Nothing was computed.")
        _p(deps, f"N = {n} (the rules' tries {' + '.join(map(str, counts))}, plus {a.weight_sets - 1} for the "
                 "weight sets tried after the first)")
        return OK
    if a.cmd == "weights":
        from . import weights
        if a.wcmd == "enb":
            _p(deps, weights.run_enb(a.returns))
        elif a.wcmd in weights.METHODS:  # information only
            _p(deps, weights.run_method(a.returns, a.wcmd, a.lab))
        else:
            _p(deps, weights.run_weights(a.returns, a.objective, a.lab))
        return OK
    if a.cmd == "mode2-preview":
        _p(deps, artifact.preview_meta(Path(a.card).read_text(encoding="utf-8")))
        return OK
    if a.cmd == "keep":
        fields = json.loads(a.as_json) if a.as_json else {"note": a.note or "", "study": a.study, "tags": a.tag}
        if not isinstance(fields, dict):
            raise Refused("Refused: --json must be an object. Nothing was kept.")
        _p(deps, keep.keep(fields, a.lab))
        return OK
    if a.cmd == "review-packet":
        from . import reviewpacket
        _p(deps, reviewpacket.from_files(a.spec, a.code, a.prereg))
        return OK
    if a.cmd == "verify" and (a.path.endswith(".zip") or a.path.startswith(("https://", "http://")) or zipfile.is_zipfile(a.path)):
        from . import verify
        notes: list = []
        code, line = verify.run(a.path, a.data, deps.opener, a.card, notes)
        _p(deps, line)
        if a.save:
            Path(a.save).write_text("\n".join([line, *notes]) + "\n", encoding="utf-8")
        return code
    if a.cmd == "export":  # its own block
        from . import export
        _p(deps, export.run(a.target, a.out, a.code, a.lab, deps.home))
        return OK
    if a.cmd == "tries-declared":
        n = int(a.n) if a.n.strip().isdigit() else 0
        before = records.declared_tries(a.study, a.lab)
        records.declare_tries(n, a.study, a.lab)
        logged = records.logged_tries(a.study, a.lab)
        used = card.tries_block(logged, records.declared_tries(a.study, a.lab))
        lines = [f"Logged on your machine: you typed {n} tries for study {a.study} (self-reported)."]
        if before and n < before:
            lines.append(f"You typed {before} before, so {before} stays: a lower number never lowers your tries.")
        lines.append(f"N used: {used['n']} ({used['text'].rstrip('.')}).")
        _p(deps, "\n".join(lines))
        return OK
    if a.cmd == "verify":
        lab = Path(a.path)
        lab = lab.parent if lab.name == ".quant" else lab
        from .lab import graph as _graph  # every line, and how many of them `qwk record` wrote
        if not _graph.events_path(lab).is_file():
            raise Refused(f"No log at {shown(_graph.events_path(lab))}. Give the folder of your lab, a bundle or a record's address. Nothing was checked.")
        bad = records.verify_chain(lab)
        _p(deps, "\n".join(bad) if bad else _graph.intact_text(
            len(_graph.read(lab, include_tradingview=True, include_erased=True)),
            f" ({len(records.read(lab))} of them written by qwk record)"))
        return PROBLEMS if bad else OK
    if a.cmd == "vectors":
        from . import vectors
        if a.action == "generate":
            _p(deps, f"Wrote {len(vectors.generate(Path(a.dir)))} vectors to {a.dir}.")
            return OK
        bad = vectors.check_dir(Path(a.dir))
        _p(deps, "\n".join(bad) if bad else "Every vector matches.")
        return PROBLEMS if bad else OK
    if a.cmd == "import":
        from . import tvread
        if a.icmd == "tv-chart":
            raise Refused(tvread.CHART_HELD)
        res = tvread.tv_csv(Path(a.file), symbol=a.symbol, account=a.account, tries_declared=a.tries_declared,
                            costs_path=Path(a.costs) if a.costs else None, lab=a.lab,
                            compare=Path(a.compare) if a.compare else None, tolerance_minutes=a.tolerance_minutes)
        _p(deps, json.dumps(res, indent=1))
        return OK
    if a.cmd == "validate":
        from . import validate
        variants, read = card._variant_returns(a.study, a.lab, a.capital, card.read_bars(Path(a.bars)) if a.bars else None)
        if len(variants) < 2:
            raise Refused(f"Validation needs at least two versions it can read: {read['text']}. Nothing was computed.")
        mat, labs = card.variant_matrix(variants), card.variant_labels(variants)
        year = card.year_of(variants)
        res = (validate.walk_forward(mat, labs, a.windows, year) if a.method == "walk-forward"
               else validate.purged_cv(mat, labs, a.folds, a.purge_days, a.embargo_days, year))
        if res is None:
            raise Refused(f"Too few dates for {a.method}: each window needs {validate.MIN_BLOCK_DAYS} trading days. "
                          "Nothing was computed.")
        res = {"versions_read": read["text"], **res}
        _p(deps, json.dumps(res, indent=1))
        return OK
    if a.cmd == "statement":
        return _statement(a, deps)
    if a.cmd in ("news-window", "rules", "commitment", "court"):
        return _other(a, deps)
    if a.cmd == "costs":
        from . import costsfromfills
        from .util import lab_dir
        _p(deps, costsfromfills.write(Path(a.file), Path(a.out) if a.out else lab_dir(a.lab) / "costs.toml", a.replace))
        return OK
    if a.cmd in ("band", "slices", "mae"):
        return _analysis(a, deps)
    # `data fetch --seal`, `data add --seal` (self-sealed), `unseal`, and the sealed lines under `data ls`
    if a.cmd == "unseal" or (a.cmd == "data" and (a.dcmd in ("fetch", "ls", "describe") or getattr(a, "seal", None))):
        from . import seal
        return seal.run(a, deps, _data)
    if a.cmd == "data":
        return _data(a, deps)
    if a.cmd == "route":  # one small block
        from .data import route
        _p(deps, route.line(a.symbol, a.bar, a.dates, a.served, deps.home))
        return OK
    if a.cmd in ("rule-freeze", "pine", "verify-export", "rule-vs-you", "card-ledger"):
        return _kx(a, deps)
    if a.cmd in ("fills", "forward-check"):
        from . import kbcli
        return kbcli.run(a, deps)
    if a.cmd == "floor":
        from . import floor
        return floor.run(a, deps)
    if a.cmd == "snooping":
        from . import snooping
        return snooping.run(a, deps)
    if a.cmd in ("calibration", "robustness"):  # one small block
        from . import calibration, robustness
        if a.cmd == "calibration" and a.calcmd == "fetch":
            _p(deps, calibration.fetch(Path(a.out), a.set_id, deps.opener, deps.env))
            return OK
        if a.cmd == "calibration":
            code, line = calibration.send(Path(a.dir), Path(a.predictions), deps.opener, deps.env)
            _p(deps, line)
            return code
        if a.rbcmd == "bars":
            _p(deps, json.dumps(robustness.write_bars(a.run, Path(a.out), a.lab), indent=1))
            return OK
        reruns = {}
        for item in a.rerun:
            v, sep, path = item.partition("=")
            if not sep or not path or v in reruns:
                raise Refused(f"--rerun takes <variant>=<trades>, once per variant ({item!r}). Nothing was computed "
                              "or logged.")
            reruns[v] = path
        _p(deps, json.dumps(robustness.run_rows(a.run, a.measure, a.bar, reruns, a.lab), indent=1))
        return OK
    if a.cmd == "study" and a.scmd == "cap":
        from . import runner
        _p(deps, runner.set_cap(a.name, a.cap, a.lab))
        return OK
    if a.cmd == "debrief":
        from . import debrief
        from .lab.common import find_lab
        from .util import utcnow
        lab = Path(a.lab).resolve() if a.lab else find_lab(Path.cwd())
        lab = lab if lab and (lab / ".quant" / "lab.toml").is_file() else None
        _p(deps, debrief.record(lab, utcnow()) if a.record else json.dumps(debrief.build(lab, utcnow()), indent=1))
        return OK
    if a.cmd == "study":
        from . import study
        folder, written, kept = study.new(a.name, a.lab)
        if written:
            _p(deps, f"Wrote {', '.join(written)} in {shown(folder)}.")
        if kept:
            _p(deps, f"Already there, not overwritten: {', '.join(kept)}.")
        _p(deps, "They are empty: fill in question.md and kill.md before the first run, and write the code in study.py. Log each version with "
                 f"`qwk record --study {a.name}`.")
        return OK
    if a.cmd == "erase":  # prints nothing that was erased
        from .lab import graph
        root = records._root(a.lab)
        line = next((e for e in graph.read(root, include_tradingview=True, include_erased=True)
                     if e.get("seq") == a.seq), None)
        v1 = (f" Line {a.seq} was written before salted lines (schema 1): its hash is unsalted, so anyone holding a "
              "guess of its text could check that guess against it.") if line and line.get("schema") == 1 else ""
        if not a.yes:
            print(f"Erase line {a.seq} of your local log? Its content and salt go for good; its hash stays, so the "
                  "chain still verifies, and it still counts as one try. Copies made before now (git history, "
                  f"backups) keep their own.{v1} Type yes to erase:", file=deps.out)
            if sys.stdin.readline().strip().lower() != "yes":
                raise Refused("Nothing was erased.")
        try:
            tomb = graph.erase(root, a.seq)
        except graph.LogError as e:
            raise Refused(e.text)
        _p(deps, f"Line {a.seq} erased on {tomb['erased']}. Its hash stays, so the chain still verifies; it still "
                 f"counts as one try. Copies made before now (git history, backups) keep their own.{v1}")
        return OK
    raise Refused("Unknown command.")


def _kx(a, deps) -> int:
    """The freeze record, its stamped code, the diff and the owner-row slot."""
    from . import card, freeze, rulevsyou
    if a.cmd == "rule-freeze":
        try:
            params = json.loads(a.params) if a.params else {}
        except ValueError:
            params = None
        if not isinstance(params, dict):
            raise Refused("--params takes a JSON object, like {\"fast\": 10, \"slow\": 30}. Nothing was frozen.")
        if a.max_hold_days is not None and a.max_hold_days < 0:
            raise Refused("--max-hold-days must be 0 or more. Nothing was frozen.")
        from . import courtfreeze  # "Frozen" only after our server's freeze_strategy says so
        return courtfreeze.run(a, deps, params)
    if a.cmd == "pine":
        rec = freeze.find(a.frozen, a.lab)
        code = freeze.render(rec, a.to)
        if a.out:
            Path(a.out).write_text(code, encoding="utf-8")
            _p(deps, f"Wrote {a.out}.")
        else:
            deps.out.write(code)
        _p(deps, freeze.PROP_LINE)
        return OK
    if a.cmd == "verify-export":
        code, line = freeze.verify_export([Path(f) for f in a.file], a.lab)
        _p(deps, line)
        return code
    if a.cmd == "card-ledger":
        try:
            export, block = (json.loads(Path(f).read_text(encoding="utf-8")) for f in (a.card, a.owner_row))
        except (OSError, ValueError):
            raise Refused("Couldn't read the card export or the owner-row answer as JSON. The card export was left as it was.")
        text = card.dumps(card.attach_owner_row(export, block))
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
            _p(deps, f"Wrote {a.out}.")
        else:
            _p(deps, text)
        return OK
    from .statement import UNREADABLE_TEXT, KitError, read
    from .statement.rules import detect_shape
    from .data import peek
    if a.signals and a.freeze:
        raise Refused("Give --signals or --freeze, not both. Nothing was compared.")
    b = Path(a.statement).read_bytes()
    if (detect_shape(b) or {}).get("id", "").startswith("tradingview") or (peek.fingerprint(Path(a.statement)) or "").startswith("tradingview"):
        raise Refused(UNREADABLE_TEXT)  # a TradingView export is never read here (`import tv-csv` reads it in place)
    own = a.signals and rulevsyou.own_list(Path(a.statement))
    try:
        trades, said = own or (read(b, a.utc_offset, a.date_order)["statement"]["trades"], [])
    except KitError as e:
        raise Refused(e.text)
    if a.signals:
        doc = rulevsyou.against_signals(card.read_bars(Path(a.bars)), rulevsyou.read_signals(Path(a.signals)), trades, a.enter, a.instrument, said)
        _p(deps, json.dumps(doc, ensure_ascii=False, indent=1) if a.json else doc["text"])
        return OK
    doc = rulevsyou.run(a.freeze, trades, card.read_bars(Path(a.bars)), a.lab, a.tolerance_days, a.instrument)
    _p(deps, json.dumps(doc, ensure_ascii=False, indent=1) if a.json else doc["text"])
    return OK


def _recompute(lab):
    from . import card, records

    def f(cd):
        try:
            records.find(cd["run_id"], lab)
        except Refused:
            return None
        inp = cd.get("inputs") or {}
        kw = {"tries_declared": inp.get("tries_declared"), "multiplier_override": inp.get("multiplier_override")}
        kw.update({k: inp[k] for k in ("start", "end") if inp.get(k)})
        if inp.get("bars"):
            kw["bars_path"] = card.costs_input_path(inp["bars"], lab)
        if inp.get("costs"):
            kw["costs_path"] = card.costs_input_path(inp["costs"], lab)  # stored lab-relative, not cwd
        try:
            return card.from_record(cd["run_id"], lab=lab, **kw)
        except Refused:
            return None
    return f


def _analysis(a, deps) -> int:
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np

    from . import analysis, card, records
    from .data import peek, specs
    from .tradelist import whole
    if peek.fingerprint(Path(a.trades)):
        raise Refused("This file is shaped like a TradingView export or a broker statement export; it isn't read "
                      "here. Nothing was computed.")
    tr = card.read_trades(Path(a.trades))
    mult = specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0
    trades = whole(tr, card.net_pnl(tr, None, None, mult))
    if a.cmd == "band":
        res = analysis.streak_band(trades["net"])
        _p(deps, json.dumps(res, indent=1) if a.json else res["text"])
        return OK
    if a.cmd == "mae":
        res = analysis.mae_mfe(trades, card.read_bars(Path(a.bars)), mult)
        records.mae_shown(a.study, a.trades, a.lab)  # each exit then tested is one more try
        _p(deps, json.dumps(res, indent=1))
        return OK
    if a.mode in (1, 2):
        raise Refused("Slices are refused on TradingView results (mode 1) and on our data (mode 2). Nothing was computed.")
    dates_only = all(int(t) % (86400 * 10**9) == 0 for t in trades["entry_ts"])  # a date is that day everywhere: no clock turns it into the day before
    z = dt.timezone.utc if dates_only else ZoneInfo(a.tz)
    local = [dt.datetime.fromtimestamp(int(t) // 10**9, z) for t in trades["entry_ts"]]
    days = [x.date().isoformat() for x in local]
    out = []
    for dim in [d.strip() for d in a.dims.split(",") if d.strip()]:
        if dim == "weekday":
            labels = [x.strftime("%a") for x in local]
        elif dim == "hour" and dates_only:
            out.append({"dimension": dim, "rows": [], "looked_at": 0, "note": "Not checked: these trades have dates and no times."})
            continue
        elif dim == "hour":
            labels = [f"{x.hour:02d}" for x in local]
        else:
            t = card.contract.read_table(Path(a.trades))
            if dim not in t.column_names:
                raise Refused(f"The trade list has no {dim!r} column. Nothing was computed.")
            values = t.column(dim).to_pylist()
            labels = [" + ".join(dict.fromkeys(str(values[tr.kept[k]]) for k in ks)) for ks in trades["rows"]]
        res = analysis.honest_slices(trades["net"], labels, days, dim, permutations=a.permutations)
        if not a.statement:  # on a backtest, each dimension looked at is a try (a filter from it is a new variant)
            records.record(f"slices: {dim}", a.study, params={"slices": dim}, lab=a.lab)
        out.append(res)
    _p(deps, json.dumps(out, indent=1))
    return OK


ONE_WEEK = "Only one week found, so there's nothing to compare yet: give last week's statement with --previous."
LONG_FILE = ("The file runs from {a} to {b}, which is more than a week: the figures here are for all of it. For a weekly look, give one week's statement, "
             "and the week before with --previous.")


def _statement(a, deps) -> int:
    """`qwk statement`: /check's reader and numbers, on the user's own statement, on this machine."""
    import datetime as dt

    from .statement import UNREADABLE_TEXT, KitError, read
    from .statement import check as sc
    from .statement import debrief as sd
    from .statement.js import clean
    from .statement.rules import detect_shape

    def load(path):
        b = Path(path).read_bytes()
        if (detect_shape(b) or {}).get("id", "").startswith("tradingview") or peek_tv(Path(path)):
            raise KitError(UNREADABLE_TEXT)  # a TradingView export is never read here (`import tv-csv` reads it in place)
        return read(b, a.utc_offset, a.date_order)

    def peek_tv(p):
        from .data import peek
        return (peek.fingerprint(p) or "").startswith("tradingview")
    doc = {"schema": "qw-statement-1"}
    try:
        rules = json.loads(a.rules) if a.rules else {}
        if not isinstance(rules, dict) or set(rules) - set(sd.RULE_NAMES):
            raise KitError(f"--rules takes a JSON object with {', '.join(sd.RULE_NAMES)}. Nothing was read.")
        stated = sc.stated_from(a.balance, a.daily, a.max, a.target)
        r = load(a.file)
        s = r["statement"]
        if a.trades_out:
            if r["format"] != "ibkr_flex":
                raise KitError("--trades-out is the IBKR Flex recipe only. Nothing was written.")
            _write_trades(Path(a.file), Path(a.trades_out))
        check = sc.analyse(s, stated)
        check.pop("statement")
        if check["luck"] and any(len(sc.steps_of([t], s.get("clock"))) > 1 for t in s["trades"]):
            check["luck"]["note"] = sc.PARTS_NOTE
        if note := sc.minutes_note(s):
            check["note"] = note
        week = sd.week_of(s, rules)
        prev = load(a.previous)["statement"] if a.previous else None
        pool = sd.trade_nets(s) + (sd.trade_nets(prev) if prev else [])
        if a.band_pool:
            pool = [x for f in a.band_pool for x in sd.trade_nets(load(f)["statement"])]
        days = [t[k][:10] for t in s["trades"] for k in ("openTime", "closeTime")]
        long = bool(days) and (dt.date.fromisoformat(max(days)) - dt.date.fromisoformat(min(days))).days > 6
        doc.update(read=r, check=check, week=week,
                   change=sd.change_of(week, sd.week_of(prev, rules)) if prev else None,
                   change_text=None if prev else LONG_FILE.format(a=min(days), b=max(days)) if long else ONE_WEEK,
                   band=sd.band_line(sd.week_nets(s), sd.worst_day_of(s), pool, a.max_loss, a.daily_loss,
                                    trades=len(s["trades"]), apart=sd.week_nets_apart(s), long=long),
                   band_label=sd.BAND_LABEL,
                   leaks="not run here: this command doesn't look for leaks",
                   note="Read on your machine; nothing was sent.")
    except KitError as e:
        doc["error"] = e.text
        _p(deps, json.dumps(doc, ensure_ascii=False) if a.json else e.text)
        return NOT_CHECKED
    except (OSError, json.JSONDecodeError) as e:
        doc["error"] = f"Couldn't read the input ({e.__class__.__name__}). Nothing was read."
        _p(deps, json.dumps(doc, ensure_ascii=False) if a.json else doc["error"])
        return NOT_CHECKED
    _p(deps, json.dumps(clean(doc), ensure_ascii=False, indent=1) if a.json else sd.in_words(Path(a.file).name, doc))
    return OK


def _write_trades(src: Path, out: Path) -> None:
    """IBKR Flex round trips as a DATA-CONTRACT.md trade list: times as Flex writes them (your account's zone)."""
    import csv as _csv

    from .statement import ibkr_flex
    from .statement.text import decode_bytes
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = _csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol", "pnl"])
        for t in ibkr_flex.trade_rows(decode_bytes(src.read_bytes())):
            w.writerow([t["entry_ts"].replace(" ", "T"), t["exit_ts"].replace(" ", "T"), t["side"], t["qty"],
                        t["entry_price"], t["exit_price"], t["symbol"], t["pnl"]])


def _other(a, deps) -> int:
    if a.cmd == "news-window":
        from . import newswindow
        from .data import peek
        from .statement import KitError, read
        if (peek.fingerprint(Path(a.file)) or "").startswith("tradingview"):
            raise Refused("The news-window check never runs on TradingView data. Nothing was checked.")
        cal = newswindow.read_calendar(Path(a.calendar) if a.calendar else newswindow.BUNDLED)
        if a.firm_rules:
            w = newswindow.firm_window(newswindow.BUNDLED_FIRMS if a.firm_rules == "shipped" else Path(a.firm_rules), a.firm, a.account, a.phase)
            before, after, src = w["before"], w["after"], w["source"]
        elif a.minutes_before is not None and a.minutes_after is not None:
            before, after, src = a.minutes_before, a.minutes_after, "minutes you typed"
        else:
            raise Refused("Give your firm's row (--firm-rules with --firm, --account, --phase) or type --minutes-before "
                          "and --minutes-after. Nothing was checked.")
        try:
            r = read(Path(a.file).read_bytes(), a.utc_offset, a.date_order)
        except KitError as e:
            raise Refused(e.text)
        extra = ({"events": w["events"], "restricts": w["restricts"]} if a.firm_rules else {})
        res = newswindow.check(r, cal, before, after, zone=a.statement_zone, offset_minutes=a.utc_offset,
                               window_source=src, **extra)
        if a.firm_rules and res.get("checked"):  # firm rules are dated; say so
            res["firm_rules_as_of"] = w["as_of"]
            res["text"] = f"{res['text']} {w['note']}"
        _p(deps, json.dumps(res, indent=1))
        return OK if res["checked"] else NOT_CHECKED
    if a.cmd == "rules":
        from . import rulenotice
        res = rulenotice.notice(rulenotice.read(Path(a.history)), a.rule_version)
        _p(deps, json.dumps(res, indent=1))
        return OK if res["status"] != "unknown" else NOT_CHECKED
    if a.cmd == "court":
        from . import courtintake
        from .data import catalog
        rows, sources = list(a.licence_row), list(a.source)
        for x in a.dataset:
            m = catalog.load(x, home=deps.home)[1]
            rows.append(str(m.get("licence_row", "unknown")))
            sources.append(str(m.get("source", "")))
        body = courtintake.make_body(a.freeze_id, a.week, a.net_sum, a.k, a.baseline_sum, a.statement_sha256,
                                     a.missed, a.extra, a.early, a.late_fills, a.long_holds)  # long_holds
        if a.freeze_id.startswith("fz-"):  # a local copy's id is not a freeze on our server
            from . import freeze
            try:
                srv_id = freeze.find(a.freeze_id, a.lab).get("server_freeze_id")
            except Refused:
                srv_id = None
            raise Refused(courtintake.LOCAL_ID.format(id=a.freeze_id) +
                          (f" Its freeze on our server is {srv_id}." if srv_id else ""))
        text = courtintake.send(body, rows, sources, deps.court_server)
        _p(deps, text)
        if not courtintake.was_sent(text):
            return NOT_CHECKED
        line = courtintake.state_line(deps.court_server, a.freeze_id)
        if line:
            _p(deps, line)
        return OK
    if a.cmd == "commitment":
        from . import card, commitment, records
        from .data import catalog
        from .util import lab_dir
        if a.mcmd == "payload":
            rec = json.loads((lab_dir(None) / "commitments" / f"{a.run}.json").read_text(encoding="utf-8"))
            _p(deps, json.dumps(commitment.payload(rec), indent=1))
            return OK
        if a.mcmd == "seed":
            srv = deps.commitment_server or commitment.HttpServer(env=deps.env)
            try:
                out = srv.issue_seed(a.study)
            except OSError as e:
                from .server import NoAnswer
                _p(deps, commitment.NO_ANSWER_SEED if isinstance(e, NoAnswer) else commitment.UNREACHABLE)
                return NOT_CHECKED
            _p(deps, json.dumps(out, indent=1))
            return OK if out.get("status") == "issued" else PROBLEMS
        cd = card.from_record(a.run, lab=a.lab)
        ds = [catalog.load(x, home=deps.home) for x in a.dataset]
        kw = {"params": json.loads(a.params) if a.params else None, "env_lock": a.env_lock, "costs": a.costs,
              "seed_ids": a.seed_id}
        if a.mcmd == "make":
            rec = commitment.make(records.find(a.run, a.lab)["study"], cd, ds, a.code, lab=a.lab, **kw)
            _p(deps, json.dumps(commitment.payload(rec), indent=1))
            return OK
        rec = json.loads((lab_dir(a.lab) / "commitments" / f"{cd['run_id']}.json").read_text(encoding="utf-8"))
        bad = commitment.check(rec, rec["study"], cd, ds, a.code, lab=a.lab, **kw)
        _p(deps, "\n".join(bad) if bad else "Same data, code, settings and result as when the fingerprint was made.")
        return PROBLEMS if bad else OK
    raise Refused("Unknown command.")


STATE = "artifact-hook.json"


def _hook_artifact(deps) -> int:
    """PostToolUse on Write/Edit (Claude Code) or apply_patch (Codex): block once (exit 2, reason on stderr) when a
    written artifact fails the check. When the check itself fails, the edit goes ahead with one line."""
    import os
    try:
        from .lab.hooks import edit_paths, in_project
        try:
            ev = json.loads(sys.stdin.read() or "{}")
        except json.JSONDecodeError:
            return OK
        if not isinstance(ev, dict):
            return OK
        with in_project(ev, os.environ):
            for p in edit_paths(ev):
                code = _artifact_one(deps, p)
                if code != OK:
                    return code
        return OK
    except Exception as e:  # Refused included: a check that can't run decides nothing
        print(f"QuantWright hook artifact-check: couldn't run ({type(e).__name__}); it decided nothing, so the edit "
              "goes ahead.", file=deps.err)
        return OK


def _artifact_one(deps, p: Path) -> int:
    import hashlib

    from . import artifact
    from .util import lab_dir
    if p.suffix.lower() not in {".html", ".htm", ".ipynb"} or not p.is_file():
        return OK
    text = artifact.read_artifact(p)
    if "qw-card" not in text and "qw-footer" not in text:
        return OK
    probs = artifact.check_text(text, _recompute(None))
    if not probs:
        return OK
    key = hashlib.sha256((str(p.resolve()) + "\n".join(probs)).encode()).hexdigest()
    st_path = lab_dir(None) / STATE
    seen = json.loads(st_path.read_text(encoding="utf-8")) if st_path.exists() else []
    if key in seen:
        print("artifact check (already flagged once; not blocking again): " + probs[0], file=deps.out)
        return OK
    st_path.parent.mkdir(parents=True, exist_ok=True)
    st_path.write_text(json.dumps(seen + [key]), encoding="utf-8")
    print("qwk artifact check: " + " ".join(probs), file=deps.err)
    return NOT_CHECKED


def _data(a, deps) -> int:
    from . import databento_connector
    from .data import catalog, convert, licences, peek, recipes, roll

    if a.dcmd == "peek":
        row = a.licence or recipes.licence_of(Path(a.file)) if a.show_values else None
        ok = bool(a.show_values and (row is None or licences.context_ok(row)))
        info = peek.peek(Path(a.file), context_ok=ok)
        if a.show_values and not ok and "sample" in info:
            info["values_hidden"] = (f"Values stay masked: this is {licences.row(row)['vendor']} data, and we haven't read its licence "
                                     "as letting rows into an AI conversation.")
        _p(deps, json.dumps(info, indent=1) if a.json else "\n".join(x for x in (peek.render(info), info.get("values_hidden")) if x))
        return OK
    if a.dcmd == "add":
        if a.converter:
            m = convert.add(converter=Path(a.converter), input_file=Path(a.file) if a.file else None, keys=a.key,
                            multiplier_override=a.override_multiplier, home=deps.home, env=deps.env, kr=deps.keyring,
                            licence=a.licence)
        else:
            if not a.file and not a.recipe:  # on Windows, NinjaTrader 8's export folder by default
                from .data import folder
                nt = folder.ninjatrader_export()
                if nt is not None:
                    _p(deps, f"No file named: reading NinjaTrader 8's export folder, {nt}.")
                    a.file = str(nt)
            if not a.recipe and a.file and Path(a.file).is_dir():  # a folder needs no recipe name
                a.recipe = "auto"
            if not a.recipe or not a.file:
                raise Refused("qwk data add needs --recipe <name> <folder> or --converter <conv.py> <file>.")
            answers = {}
            for kv in a.answer:
                k, sep, v = kv.partition("=")
                if not sep or not k.strip():
                    raise Refused(f"--answer takes key=value, not {kv!r}. Nothing was added.")
                answers[k.strip()] = v.strip()
            unknown = [k for k in answers if k not in recipes.ANSWERS]
            if unknown:
                print(f"Not used: --answer {', '.join(unknown)}. The keys are {', '.join(recipes.ANSWERS)}.", file=deps.err)
            try:
                m = convert.add(recipe=a.recipe, out_dir=Path(a.file), multiplier_override=a.override_multiplier,
                                home=deps.home, answers=answers, licence=a.licence,
                                plan_out=None if a.json else (lambda line: _p(deps, line)))
            except recipes.Questions as q:
                _p(deps, json.dumps({"questions": q.questions, "answer_with": "--answer key=value",
                                     "note": "Nothing was added."}, indent=1))
                return NOT_CHECKED
        if "groups" in m:  # a folder; the plan lines were printed before anything was written
            if a.json:
                _p(deps, json.dumps(m, indent=1, default=str))
                return PROBLEMS if m["refused"] else OK
            for g in m["groups"]:
                label = f"{one_line(g['symbol'])} {g['bar']}"
                if g["status"] in ("added", "already"):
                    _p(deps, (f"Added {g['ds_id']} v{g['version']}" if g["status"] == "added" else
                              f"Already in catalog as {g['ds_id']}, v{g['version']}") + f" ({label}, {g['bars']} bars).")
                    _p(deps, f"  saved in {shown(catalog.bars_path(g['ds_id'], g['version'], deps.home, g['data_root']))}")
                    for w in g["report"].get("warnings", []):
                        _p(deps, f"  warning: {w}")
                elif g.get("late"):
                    _p(deps, f"{label}: refused. {one_line(g['reason'], LINE)} Nothing was added for {label}.")
            return PROBLEMS if m["refused"] else OK
        a.added = None if m.get("kind") else m  # what a self-seal is for
        look = None
        if not m.get("kind"):  # gaps or bad prices in it are said now, not only when somebody asks
            from .data import verify
            got = verify.quality(catalog.bars_path(m["ds_id"], m["version"], deps.home, m["data_root"]), m, {})["problems"]
            look = (", ".join(f"{k.replace('_', ' ')} {n}" for k, n in got.items()) + f". `qwk data-audit {shown(m['path']) if m.get('path') else '<this file>'}` "
                    "says where") if got else None
        ask = licences.question(m.get("recipe")) if m.get("licence_row") == "unknown" and not m.get("kind") else None  # one question per vendor
        if a.json:
            _p(deps, json.dumps({**m, **({"licence_question": ask} if ask else {}), **({"to_look_at": look} if look else {})}, indent=1, default=str))
            return OK
        if m.get("kind"):
            _p(deps, f"{'Kept' if m['created'] else 'Already kept'}: {m['rows']:,} {m['kind']} rows. `qwk data ls` shows bars only; read this table from its file.")
            if m["rows_reconciled"]:
                _p(deps, f"  {m['rows_reconciled']}")
            for line in m["report"].get("checked", []):
                _p(deps, f"  checked: {line}")
            _p(deps, f"  licence: {licences.row(m['licence_row'])['vendor']}" + ("" if m["licence_row"] != "unknown" else
                     ", the strictest row. If you know the source, add it again with `--licence <row>` (`qwk data licences`)"))
        elif m["created"]:
            _p(deps, f"Added {m['ds_id']} v{m['version']} ({m['rows']} bars, data_root {m['data_root'][:12]}).")
        else:
            _p(deps, f"Already in catalog as {m['ds_id']}, v{m['version']}.")
        if m.get("path"):
            _p(deps, f"  saved in {shown(m['path'])}")
        if m.get("clock"):
            _p(deps, f"  clock: {m['clock']}")
        for line in ((m.get("recipe_run") or {}).get("decided") or {}).get("notes", []):
            _p(deps, f"  read: {line}")
        rep = m.get("report", {})
        for line in rep.get("declared_not_verified", []):
            _p(deps, f"  declared, not verified: {line}")
        for line in rep.get("warnings", []):
            _p(deps, f"  warning: {line}")
        if look:
            _p(deps, f"  to look at: {look}")
        if ask:
            _p(deps, "  " + ask)
        elif m.get("licence_remembered"):
            _p(deps, f"  licence: {m['licence_row']} (your earlier answer for {m['recipe']} files; another source? add "
                     "it again with `--licence <row>`)")
        return OK
    if a.dcmd == "verify":
        bad = catalog.verify_stored(a.ds, deps.home)
        _p(deps, "\n".join(bad) if bad else f"{a.ds}: every leaf matches.")
        return PROBLEMS if bad else OK
    if a.dcmd == "lock":
        from .util import lab_dir
        lock = {}
        for ds in a.ds:
            _, m = catalog.load(ds, home=deps.home)
            lock[ds] = {"version": m["version"], "data_root": m["data_root"], "made_by": m["made_by"],
                        "symbol": m["symbol"], "bar": m["bar"], "licence_row": m.get("licence_row"),
                        "converter_sha256": (m.get("converter") or {}).get("sha256"),
                        "raw_sha256": (m.get("converter") or {}).get("raw_sha256")}
        p = lab_dir(a.lab) / "data.lock"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        _p(deps, f"Pinned {len(lock)} dataset(s) in {shown(p)}. Commit it; keep raw vendor data out of git (pushing it "
                 "would be redistribution).")
        return OK
    if a.dcmd == "rebuild":
        from .util import lab_dir
        if a.lock:
            p = lab_dir(a.lab) / "data.lock"
            if not p.exists():
                raise Refused("No .quant/data.lock here. Pin datasets with qwk data lock first.")
            targets = [(ds, e) for ds, e in json.loads(p.read_text(encoding="utf-8")).items()]
        elif a.ds:
            targets = [(a.ds, None)]
        else:
            raise Refused("qwk data rebuild needs a dataset id or --lock.")
        bad = 0
        for ds, e in targets:
            try:
                roots = [m["data_root"] for m in catalog.versions(ds, deps.home)]
                meant = e["data_root"] if e and e["data_root"] in roots else None
                ok, text = convert.rebuild(ds, e["version"] if e else None, home=deps.home, data_root=meant)
                if ok and e and not meant:
                    _, m = catalog.load(ds, e["version"], deps.home)
                    if m["data_root"] != e["data_root"]:
                        ok, text = False, f"{ds}: data_root {m['data_root'][:12]} differs from the lock's {e['data_root'][:12]}."
            except Refused as err:
                ok, text = False, f"{ds}: {err.text} Re-fetch it (qwk data get goes through your approval), then rebuild."
            bad += not ok
            _p(deps, text)
        return PROBLEMS if bad else OK
    if a.dcmd == "licences":
        for rid, r in sorted(licences.load().items()):
            _p(deps, f"{rid}: {r['vendor']}")
        _p(deps, licences.GUIDANCE)
        return OK
    if a.dcmd == "ls":
        for ds in catalog.ids(deps.home):
            vs = catalog.versions(ds, deps.home)
            _p(deps, f"{ds} {one_line(vs[-1]['symbol'])} {vs[-1]['bar']} v{vs[-1]['version']} ({vs[-1]['made_by']})"
                     + (" PARTIAL: gaps in the bars (qwk data describe)" if vs[-1].get("coverage") == "partial" else ""))
        return OK
    if a.dcmd == "show":  # every version, the full licence row and the checks; no bar values
        vs = catalog.versions(a.ds, deps.home)
        if not vs:
            raise Refused(f"No dataset {a.ds} in the catalogue. `qwk data ls` lists them.")
        m = vs[-1]
        row = licences.row(m.get("licence_row"))
        lines = [f"{m['ds_id']}: {one_line(m['symbol'])} {m['bar']} from {one_line(m['source'], 80)} ({m['made_by']})"]
        lines += [f"  v{x['version']}: {x['rows']} bars, data_root {x['data_root'][:16]}, added {x.get('created_at', '?')}"
                  for x in vs]
        lines.append(f"licence row {row['id']}: {row['vendor']}" + (" (given with --licence)" if m.get("licence_set_by") else ""))
        for k in ("terms_url", "date_read", "ai_tools", "context_ok", "egress", "redistribution", "attribution", "status"):
            v = row.get(k)
            lines.append(f"  {k}: {', '.join(v) if isinstance(v, list) else v}")
        lines.append(licences.GUIDANCE)
        rep = m.get("report", {})
        lines += [f"checked: {x}" for x in rep.get("checked", [])]
        lines += [f"declared, not verified: {x}" for x in rep.get("declared_not_verified", [])]
        lines += [f"warning: {x}" for x in rep.get("warnings", [])]
        _p(deps, "\n".join(lines))
        return OK
    if a.dcmd == "rm":  # asks first; without a yes nothing is removed
        from .util import lab_dir
        vs = catalog.versions(a.ds, deps.home)
        if not vs:
            raise Refused(f"No dataset {a.ds} in the catalogue. Nothing was removed.")
        lock = lab_dir(a.lab) / "data.lock"
        pinned = lock.exists() and a.ds in json.loads(lock.read_text(encoding="utf-8"))
        note = (f" It is pinned in {lock}: `qwk data rebuild --lock` fails for it until you add it again." if pinned else "")
        if not a.yes:
            _p(deps, f"Remove {a.ds} ({one_line(vs[-1]['symbol'])} {vs[-1]['bar']}, {len(vs)} version(s)) from the catalogue? "
                     f"Its raw file stays in raw/, so you can add it again.{note} Type yes to remove:")
            if (deps.stdin or sys.stdin).readline().strip().lower() != "yes":
                raise Refused("Nothing was removed.")
        catalog.remove(a.ds, deps.home)
        _p(deps, f"Removed {a.ds} from the catalogue ({len(vs)} version(s)). Its raw file is kept in raw/.{note}")
        return OK
    if a.dcmd == "universe":  # a survivorship check against the user's own membership list
        have = set(a.have) if a.have else catalog.symbols(deps.home)
        r = catalog.universe_check(Path(a.members), have, a.start, a.end)
        if a.json:
            _p(deps, json.dumps(r, indent=1))
            return r["exit"]
        _p(deps, f"{r['members_in_window']} name(s) on your list in the window; {r['in_your_data']} have data here.")
        if r["left_and_missing"]:
            _p(deps, "Left the list and missing from your data (a study without them is a study of survivors): "
                     + ", ".join(f"{one_line(m['symbol'])} (left {m['end']})" for m in r["left_and_missing"]))
        elif r["left_the_list"]:
            _p(deps, f"Every name that left the list ({r['left_the_list']}) has data here.")
        else:
            _p(deps, "Not checked: no name on the list has an end date, so the names that left can't be told apart. "
                     "A list of today's members is itself a list of survivors.")
        if r["still_listed_and_missing"]:
            _p(deps, "Still listed and missing: " + ", ".join(map(one_line, r["still_listed_and_missing"])))
        return r["exit"]
    if a.dcmd == "edgar-ua":  # never ours; without one, nothing is fetched
        from . import doctor
        ua = doctor.edgar_user_agent(deps.home)
        if not ua:
            raise Refused(doctor.EDGAR_NONE)
        _p(deps, ua)
        return OK
    if a.dcmd == "quality":
        from .data import verify
        from .util import lab_dir
        _, m = catalog.load(a.ds, home=deps.home)
        allow, src = verify.quality_allowances(lab_dir(a.lab))
        q = verify.quality(catalog.bars_path(a.ds, m["version"], deps.home, m["data_root"]), m, allow, a.venue)
        q["allowances_from"] = src
        out = lab_dir(a.lab) / "quality" / a.ds / "quality.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(q, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        _p(deps, q["line"])
        for x in q["not_checked"]:
            _p(deps, f"Not checked: {x['check']} ({x['why']})")
        _p(deps, f"Written: {out}")
        return q["exit"]
    if a.dcmd == "describe":
        _, m = catalog.load(a.ds, home=deps.home)
        row = licences.row(m.get("licence_row"))
        lines = [f"{m['ds_id']} v{m['version']}: {one_line(m['symbol'])} {m['bar']} from {one_line(m['source'], 80)} ({m['made_by']})",
                 f"rows {m['rows']}; data_root {m['data_root'][:16]}",
                 f"licence row: {row['vendor']} (read {row['date_read']}); context_ok {row['context_ok']}"
                 + (" (given with --licence)" if m.get("licence_set_by") else ""),
                 licences.GUIDANCE]
        if m.get("coverage") == "partial":
            lines.append("coverage: partial. " + " ".join(m["report"].get("warnings", [])))
        lines.append(f"currency: {m['currency']}, as given" if m.get("currency") else "currency: not stated (add the file again with --answer currency=EUR)")
        lines += [f"checked: {x}" for x in m["report"]["checked"]]
        lines += [f"declared, not verified: {x}" for x in m["report"]["declared_not_verified"]]
        _p(deps, "\n".join(lines[:30]))
        return OK
    if a.dcmd == "adjust":
        from .data import actions
        a_, m = catalog.load(a.ds, home=deps.home)
        acts = actions.read_actions(Path(a.actions))
        adj_bars, notes = actions.adjust(a_, acts, a.mode)
        extra = {"actions_sha256": file_sha256(Path(a.actions)), "mode": a.mode}
        root, lv = catalog.data_root(adj_bars, m["symbol"], extra)
        divs = sum(1 for x in acts if x["type"] == "dividend")
        derived = dict(m, ds_id=f"{m['ds_id']}-adj-{a.mode}", data_root=root, leaves=lv, root_extra=extra,
                       derived_from=f"{m['ds_id']} v{m['version']}", made_by=f"qwk adjust ({a.mode})",
                       dividends=(f"adjusted from your corporate-actions table ({divs} dividend(s))" if a.mode == "total"
                                  else actions.DIVIDENDS_UNKNOWN.replace("no corporate-actions table",
                                                                         "splits only")))
        ds, v, created = catalog.store(adj_bars, derived, deps.home)
        left = divs if a.mode == "splits" else 0
        if left:
            notes.append(f"{left} dividend(s) left out by --mode splits (--mode total applies them)")
        _p(deps, f"{'Built' if created else 'Already built'} {ds} v{v} (data_root {root[:12]}): "
                 f"{len(acts) - left - len(notes) + bool(left)} action(s) applied" + ("".join(f"; {n}" for n in notes)))
        return OK
    if a.dcmd == "roll":
        a_, m = catalog.load(a.ds, home=deps.home)
        if not m.get("roll_schedule"):
            raise Refused(f"{a.ds} has no roll table. Nothing was built.")
        rt = {"at_ns": m["roll_schedule"]["at_ns"], "gap": m["roll_schedule"]["gap"]}
        rt = convert.read_roll_table(Path(a.roll_table)) if a.roll_table else rt
        adj = roll.adjust(a_, rt, a.adjust)
        sched = roll.schedule(rt, a.adjust, a.rule)
        root, lv = catalog.data_root(adj, m["symbol"], sched)
        derived = dict(m, ds_id=f"{m['ds_id']}-{a.adjust}-{a.rule}", data_root=root, leaves=lv, root_extra=sched,
                       derived_from=f"{m['ds_id']} v{m['version']}", made_by=f"qwk roll ({a.adjust}, {a.rule})")
        ds, v, created = catalog.store(adj, derived, deps.home)
        _p(deps, f"{'Built' if created else 'Already built'} {ds} v{v} (data_root {root[:12]}); "
                 f"{len(rt['gap'])} roll(s) in its manifest.")
        return OK
    if a.dcmd == "get":
        vendor, _, syms = a.target.partition(":")
        if vendor != "databento" or not syms:
            raise Refused("qwk data get takes databento:<symbol>. Nothing was downloaded.")
        req = {"dataset": a.dataset, "symbols": syms.split(","), "schema": a.schema, "start": a.start,
               "end": a.end, "stype_in": a.stype_in}
        kw = {}
        if deps.databento_client is not None:
            kw["client_factory"] = deps.databento_client
        text = databento_connector.get(req, max_cost=a.max_cost, approval=a.approval, gate=deps.gate,
                                       env=deps.env, kr=deps.keyring, home=deps.home, **kw)
        _p(deps, text)
        return OK if a.approval else NOT_CHECKED
    if a.dcmd == "connect":
        from .secrets_helper import set_key
        if not sys.stdin.isatty():
            raise Refused(f"Type the key in your own terminal: qwk data connect {a.vendor}. Nothing was stored.")
        value = getpass.getpass(f"Paste your {a.vendor} key (hidden; stored in your OS keychain): ")
        if not value.strip():
            raise Refused("No key typed. Nothing was stored.")
        set_key(a.vendor, value.strip(), deps.keyring)
        _p(deps, f"{a.vendor} key stored in your OS keychain. qwk doctor will say \"key present\", never the key.")
        return OK
    raise Refused("Unknown data command.")


if __name__ == "__main__":
    sys.exit(main())
