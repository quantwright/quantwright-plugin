# SPDX-License-Identifier: MIT
"""The weekly court intake on your own numbers: what `qwk court send` sends, and the
state both sides compute from the weeks that arrived.

Sent, and only this: freeze id, ISO week, net sum, k, baseline-adjusted sum, the statement's SHA-256 and the
missed / extra / early / late-fill counts and the count of trades held longer than the freeze's block
(long_holds; the server keeps b from the freeze). Never a trade row, a price or anything from TradingView.

The state is `court.settle_week` and `court.state` over the weeks that arrived on time. A week is settled at the end of
its ISO week (Monday 00:00 UTC after it) and is late when it arrives more than 7 days after that, on the server's clock.
A late week is kept and shown as late but does not count toward the state; a week with no row is missing, counted from
the calendar. `lib/core/courtIntake.ts` in the app is the same functions, checked on vectors/court-intake/.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from . import court
from .util import Refused

FIELDS = ("freeze_id", "iso_week", "net_sum", "k", "baseline_sum", "statement_sha256",
          "missed", "extra", "early", "late_fills", "long_holds")
COUNTS = ("missed", "extra", "early", "late_fills", "long_holds")
WORDS = "numbers you sent; we checked the timing and the maths"
LATE_AFTER = _dt.timedelta(days=7)
TV_REFUSED = ("Nothing was sent: these numbers are from a TradingView export. The kit is built to keep TradingView's results off "
              "our server (our rule).")
LICENCE_REFUSED = ("Nothing was sent: a dataset's licence row doesn't let weekly sums, counts and hashes leave your "
                   "machine (qwk data ls shows the row).")
NEEDS_SOURCE = "Say which dataset or licence row the numbers come from (--dataset or --licence-row). Nothing was sent."
UNREACHABLE = "Our server is unreachable. Nothing was sent; your numbers stay on this machine."
LOCAL_ID = ("{id} is the id of a rule's local copy, not of a freeze on our server: send the freeze id qwk rule-freeze "
            "printed. Nothing was sent.")
_WEEK = re.compile(r"^[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])$")
_HEX = re.compile(r"^[0-9a-f]{64}$")
# What each field is, for the licence row's egress list (licences.toml): the strictest row among the sources wins.
_CATEGORY = {"net_sum": "weekly_sums", "baseline_sum": "weekly_sums", "k": "counts", "missed": "counts",
             "extra": "counts", "early": "counts", "late_fills": "counts", "long_holds": "counts",
             "statement_sha256": "hashes"}


def _utc(s: str) -> _dt.datetime:
    d = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


def week_monday(iso_week: str) -> _dt.datetime:
    if not _WEEK.match(iso_week or ""):
        raise Refused(f"{iso_week!r} is not an ISO week (YYYY-Www). Nothing was sent.")
    y, w = int(iso_week[:4]), int(iso_week[6:])
    try:
        d = _dt.date.fromisocalendar(y, w, 1)
    except ValueError:
        raise Refused(f"{iso_week} is not a week of that year. Nothing was sent.")
    return _dt.datetime(d.year, d.month, d.day, tzinfo=_dt.timezone.utc)


def settled_at(iso_week: str) -> _dt.datetime:
    """The week is settled at the end of its ISO week in UTC: after the last session of any market, 24/7 included."""
    return week_monday(iso_week) + _dt.timedelta(days=7)


def is_late(iso_week: str, received: str) -> bool:
    return _utc(received) > settled_at(iso_week) + LATE_AFTER


def check_body(body: dict) -> dict:
    """The eleven fields (the nine week fields, the freeze id and the hash) and nothing else, each of the right kind.
    Returns the body; raises Refused otherwise."""
    if not isinstance(body, dict) or set(body) != set(FIELDS):
        raise Refused("A weekly number has exactly these fields: " + ", ".join(FIELDS) + ". Nothing was sent.")
    for k in ("freeze_id", "iso_week", "statement_sha256"):
        if not isinstance(body[k], str):
            raise Refused(f"{k} must be text. Nothing was sent.")
    for k in ("net_sum", "baseline_sum"):
        v = body[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise Refused(f"{k} must be a number. Nothing was sent.")
    for k in ("k",) + COUNTS:
        v = body[k]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise Refused(f"{k} must be a whole number, 0 or more. Nothing was sent.")
    if not _HEX.match(body["statement_sha256"]):
        raise Refused("statement_sha256 must be 64 lower-case hex characters. Nothing was sent.")
    week_monday(body["iso_week"])
    return body


# The one field judged against another row than the run's data: statement_sha256 is a fingerprint of the user's own
# broker statement, so the broker_statement row decides it. Any other field, hash-like or unknown, is judged against
# the data vendor's rows (a row without "hashes" keeps fingerprints of vendor data on the machine).
OWN_STATEMENT = {"statement_sha256": "broker_statement"}
_IDS = ("freeze_id", "iso_week")  # the freeze's id and the week name: not derived from any data


def check_sources(licence_rows: list[str], sources: list[str] | None = None, fields=None) -> None:
    """The egress filter: refuse a TradingView-sourced run and any licence row that doesn't allow these fields.
    `fields` are the names the body carries (default: the intake's eleven)."""
    from .data import licences
    if not licence_rows:
        raise Refused(NEEDS_SOURCE)
    for r in list(licence_rows) + list(sources or []):
        if str(r).lower().startswith("tradingview") or "tradingview" in str(r).lower():
            raise Refused(TV_REFUSED)
    names = [f for f in (FIELDS if fields is None else fields) if f not in _IDS]
    groups: dict[tuple, set] = {}
    for f in names:
        rows = (OWN_STATEMENT[f],) if f in OWN_STATEMENT else tuple(licence_rows)
        groups.setdefault(rows, set()).add(_CATEGORY.get(f, f))
    for rows, cats in groups.items():
        probe = {c: True for c in cats}
        if set(licences.egress_filter(probe, list(rows))) != set(probe):
            raise Refused(LICENCE_REFUSED)


def make_body(freeze_id: str, iso_week: str, net_sum: float, k: int, baseline_sum: float, statement_sha256: str,
              missed: int = 0, extra: int = 0, early: int = 0, late_fills: int = 0, long_holds: int = 0) -> dict:
    return check_body({"freeze_id": freeze_id, "iso_week": iso_week, "net_sum": net_sum, "k": k,
                       "baseline_sum": baseline_sum, "statement_sha256": statement_sha256, "missed": missed,
                       "extra": extra, "early": early, "late_fills": late_fills, "long_holds": long_holds})


def send(body: dict, licence_rows: list[str], sources: list[str] | None = None, server=None) -> str:
    """Opt-in: nothing leaves unless the caller passes a server client. Checks the sources, then sends the body.
    A server refusal is passed on in the server's own words (they end "Nothing was kept.")."""
    check_sources(licence_rows, sources, list(body) if isinstance(body, dict) else None)
    check_body(body)
    if server is None:
        return UNREACHABLE
    try:
        res = server.court_week(dict(body))
    except OSError:
        return UNREACHABLE
    except Refused as e:  # no key set; nothing left the machine
        return e.text
    if isinstance(res, dict) and res.get("ok") is False:  # the server's refusal, as it said it
        return str(res.get("error") or "The server refused the week. Nothing was kept.")
    return SENT + f" ({WORDS})"


SENT = "Sent: the week's sums, counts and statement fingerprint. Your trades and prices stayed on this machine."


def was_sent(text: str) -> bool:
    return text.startswith(SENT)


# ---------- the server client (built like commitment.HttpServer) ----------

TOKEN_ENV = "QUANTWRIGHT_API_KEY"
NO_TOKEN = f"No key found: set {TOKEN_ENV}. Nothing was sent."
MCP_PROTOCOL = "2026-07-28"


def _default_opener(req, timeout=None):  # looked up at call time, so tests can shut it (tests/conftest.py)
    return urllib.request.urlopen(req, timeout=timeout)


class HttpServer:
    """The court's server client: POST /api/court/weeks (one settled week), GET /api/court/weeks?freeze_id= (the state
    from the weeks that arrived) and the API's freeze_strategy (mode 3, through /api/mcp). The key is read by its
    environment variable's name only and never printed. Tests pass an `opener` that stubs the HTTP."""

    def __init__(self, base: str | None = None, env=None, opener=None):
        self.env = os.environ if env is None else env
        from .server import server_base  # QW_SERVER_URL, else production
        self.base = (base or server_base(self.env)).rstrip("/")
        self.opener = opener

    def _token(self) -> str:
        t = self.env.get(TOKEN_ENV)
        if not t:
            raise Refused(NO_TOKEN)
        return t

    def _open(self, req, timeout: int) -> str:
        with (self.opener or _default_opener)(req, timeout=timeout) as r:
            return r.read().decode("utf-8")

    def _call(self, req) -> dict:
        try:
            text = self._open(req, 20)
        except urllib.error.HTTPError as e:  # a refusal has a body that says why
            try:
                out = json.loads(e.read().decode("utf-8"))
            except (ValueError, OSError):
                raise OSError(f"HTTP {e.code}") from None
            return {**out, "ok": False} if isinstance(out, dict) else {"ok": False, "error": f"HTTP {e.code}"}
        try:
            out = json.loads(text)
        except ValueError:
            raise OSError("the answer was not JSON") from None
        if not isinstance(out, dict):
            raise OSError("the answer was not a JSON object")
        return out

    def _headers(self, **extra) -> dict:
        return {"Authorization": "Bearer " + self._token(), "Content-Type": "application/json",
                "User-Agent": "qwk", **extra}  # the server refuses Python-urllib's own agent

    def court_week(self, body: dict) -> dict:
        """POST /api/court/weeks with exactly the intake fields: {"ok": true, ...}, or {"ok": false, "error", "reason"}."""
        data = json.dumps(check_body(dict(body))).encode("utf-8")
        req = urllib.request.Request(f"{self.base}/api/court/weeks", data=data, method="POST", headers=self._headers())
        return self._call(req)

    def court_state(self, freeze_id: str) -> dict:
        """GET /api/court/weeks?freeze_id=<id>: the server's state from the weeks that arrived (its `line`)."""
        q = urllib.parse.urlencode({"freeze_id": freeze_id})
        req = urllib.request.Request(f"{self.base}/api/court/weeks?{q}", method="GET", headers=self._headers())
        return self._call(req)

    def freeze_strategy(self, arguments: dict) -> dict:
        """The API's freeze_strategy over /api/mcp (stateless MCP, one tools/call): its structuredContent."""
        from . import __version__
        meta = {"io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL,
                "io.modelcontextprotocol/clientInfo": {"name": "qwk", "version": __version__},
                "io.modelcontextprotocol/clientCapabilities": {}}
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "freeze_strategy", "arguments": arguments, "_meta": meta}}
        req = urllib.request.Request(f"{self.base}/api/mcp", data=json.dumps(rpc).encode("utf-8"), method="POST",
                                     headers=self._headers(**{"Accept": "application/json, text/event-stream",
                                                              "MCP-Protocol-Version": MCP_PROTOCOL,
                                                              "Mcp-Method": "tools/call",
                                                              "Mcp-Name": "freeze_strategy"}))
        try:
            text = self._open(req, 60)
        except urllib.error.HTTPError as e:  # e.g. a 401 for a key the server didn't take: say so, with its code
            try:
                body = json.loads(e.read().decode("utf-8"))
            except (ValueError, OSError):
                raise OSError(f"HTTP {e.code}") from None
            msg = (body.get("message") or body.get("error_description") or body.get("error")) if isinstance(body, dict) else None
            return {"status": "refused", "reason": f"http_{e.code}", "message": str(msg or f"HTTP {e.code}")}
        data = text.strip()
        if not data.startswith("{"):  # an SSE answer: the first `data:` line holds the JSON-RPC message
            data = next((ln[6:] for ln in text.splitlines() if ln.startswith("data: ")), "")
        try:
            msg = json.loads(data)
        except ValueError:
            raise OSError("the answer was not JSON") from None
        sc = (msg.get("result") or {}).get("structuredContent") if isinstance(msg, dict) else None
        if not isinstance(sc, dict):
            err = (msg.get("error") or {}).get("message") if isinstance(msg, dict) else None
            return {"status": "refused", "reason": "rpc_error", "message": str(err or "The server gave no answer.")}
        return sc


# ---------- the state both sides compute ----------

def frozen_from_row(row: dict) -> dict:
    """The frozen statistics from a court_freezes row, as court.freeze's tail derives them. A row with no
    block_weeks (an older freeze) reads as b = 1 week."""
    c = row["c"]
    cz = c - row["beta_bt"]
    f = {"n_bt": row["n_bt"], "B_bt": row["b_bt"], "m_bt": row["m_bt"], "s2_bt": row["s2_bt"], "q_bt": row["q_bt"],
         "r_bt": row["r_bt"], "beta_bt": row["beta_bt"], "s2z_bt": row["s2z_bt"], "n_eff": row["n_eff"],
         "E_N": court.e_n(row["n_eff"]), "c": c, "c_z": cz, "rho_x": None, "rho_z": None, "N_cap": row["n_cap"],
         "N0": None, "N1": None, "day_one": None}
    if int(row.get("block_weeks") or 1) > 1:
        f["block_weeks"] = int(row["block_weeks"])
    if c <= 0:
        f["day_one"] = "within_luck"
        return f
    if cz <= 0:
        f["day_one"] = "random_entries"
        return f
    f["rho_x"], f["rho_z"] = court.rho(c, row["s2_bt"]), court.rho(cz, row["s2z_bt"])
    n0 = [court.trades_needed(c, row["s2_bt"], row["q_bt"], f["rho_x"], 80, "end"),
          court.trades_needed(cz, row["s2z_bt"], row["q_bt"], f["rho_z"], 80, "end")]
    n1 = [court.trades_needed(c, row["s2_bt"], row["q_bt"], f["rho_x"], 80, "mid"),
          court.trades_needed(cz, row["s2z_bt"], row["q_bt"], f["rho_z"], 80, "mid")]
    f["N0"] = None if None in n0 else max(n0)
    f["N1"] = None if None in n1 else max(n1)
    if f["N0"] is None or f["N0"] > f["N_cap"]:
        f["day_one"] = "too_slow"
    return f


def expected_weeks(first_at: str, now: str) -> list[str]:
    """ISO weeks that began on or after the freeze and are settled by `now`, oldest first."""
    t0, now_ = _utc(first_at), _utc(now)
    d = t0.replace(hour=0, minute=0, second=0, microsecond=0)
    d = d + _dt.timedelta(days=(7 - d.weekday()) % 7)           # the first Monday on or after the freeze day
    if d < t0:
        d += _dt.timedelta(days=7)
    out = []
    while d + _dt.timedelta(days=7) <= now_:
        y, w, _ = d.date().isocalendar()
        out.append(f"{y:04d}-W{w:02d}")
        d += _dt.timedelta(days=7)
    return out


GAP_NEED = 0.9                                              # holding up needs 90% of calendar weeks on time
GAP_WINDOW, GAP_RUN = 13, 3                                 # ... and no run of 3 missing-or-late weeks in the last 13


def gap_blocked(expected: list[str], on_time: set[str]) -> tuple[bool, int]:
    """(blocked, k): k of the calendar weeks since the freeze are missing or late. From arrival stamps only, never P&L."""
    bad = [w not in on_time for w in expected]
    k, w = sum(bad), len(bad)
    run = best = 0
    for b in bad[-GAP_WINDOW:]:
        run = run + 1 if b else 0
        best = max(best, run)
    return ((w - k) * 10 < 9 * w) or best >= GAP_RUN, k


def _blocks(f: dict, ordered: list[dict], now: str) -> list[tuple]:
    """The on-time weeks as the court counts them: (week, net, k, baseline, long), with long the week's trades held
    longer than b (`long_holds`; 0 on a row from before it was sent). With b > 1, summed into b-week blocks, and a block
    counts once its closing week is settled by `now`; an open block is not counted."""
    b = court.block_weeks(f)
    rows = [(w["iso_week"], w["net_sum"], w["k"], w["baseline_sum"], w.get("long_holds", 0))
            for w in ordered if not w["late"]]
    if b == 1:
        return rows
    acc: dict[int, list] = {}
    for r in rows:
        i = court.block_index(r[0], b)
        if i in acc:
            acc[i] = acc[i][:1] + [p + q for p, q in zip(acc[i][1:], r[1:])]
        else:
            acc[i] = [court.closing_week(r[0], b)] + list(r[1:])
    return [tuple(acc[i]) for i in sorted(acc) if settled_at(acc[i][0]) <= _utc(now)]


def intake_state(row: dict, weeks: list[dict], first_at: str, now: str) -> dict:
    """weeks: [{iso_week, net_sum, k, baseline_sum, late}] as stored. The state counts on-time weeks only (a week has
    k trades in both series). "Holding up" needs 90% of calendar weeks on time and no 3 missing-or-late
    weeks in a row among the last 13; otherwise it is capped at "too early". Negative states are never blocked.
    Weeks are summed into the freeze's b-week blocks, and with more than 5% of the counted trades held
    longer than b (`long_holds` per week) "holding up" is capped too, with a caveat.
    Returns the 4.9 fields plus received, late and missing counts and the card's line."""
    f = frozen_from_row(row)
    acc = court.new_acc()
    ordered = sorted(weeks, key=lambda w: w["iso_week"])
    n_long = 0
    for wk, net, k, base, long in _blocks(f, ordered, now):
        acc = court.settle_week(f, acc, wk, net, k, base, k, long=long)
        n_long += long
    st, qual, more = court.state(f, acc)
    have = {w["iso_week"] for w in ordered}
    expected = expected_weeks(first_at, now)
    missing = [w for w in expected if w not in have]
    late = [w["iso_week"] for w in ordered if w["late"]]
    n = acc["x"]["sk"]
    blocked, k_bad = gap_blocked(expected, {w["iso_week"] for w in ordered if not w["late"]})
    capped = st == "holding_up" and blocked
    if capped:
        st, qual = "too_early", False
        more = court.capped_more(f, n)
    text = court.line(f, {"state": st, "qualifier": qual, "n": n, "n_more": more}, first_at[:10], long_holds=n_long)
    gaps = []
    if capped:
        gaps.append(f"{k_bad} of {len(expected)} weeks missing or late; holding up needs 90% on time")
    else:
        if missing:
            gaps.append(f"{len(missing)} week{'s' if len(missing) != 1 else ''} missing")
        if late:
            gaps.append(f"{len(late)} week{'s' if len(late) != 1 else ''} sent late and not counted")
    line = text + (" " + "; ".join(gaps) + "." if gaps else "") + f" ({WORDS})"
    return {"state": st, "qualifier": qual, "n": n, "n_more": more, "received": len(ordered),
            "late": late, "missing": missing, "capped_by_gaps": capped, "line": line}


def lifetime_log_e(row: dict, weeks: list[dict], now: str, bar: float = court.LN40) -> float | None:
    """A freeze's ln e for the lifetime check (section 4.8), from its court_freezes row and the weeks as stored: the
    on-time weeks summed into the freeze's b-week blocks, a block counted once its closing week is settled by `now`
    (the blocks intake_state counts), then court.freeze_log_e stopped at `bar`. With b = 1 these are the weekly rows."""
    f = frozen_from_row(row)
    bl = [{"x_y": net, "x_k": k, "z_y": base, "z_k": k}
          for _, net, k, base, _ in _blocks(f, sorted(weeks, key=lambda w: w["iso_week"]), now)]
    return court.freeze_log_e(f, bl, bar)


def lifetime_vector(inp: dict) -> dict:
    """What a court_lifetime conformance vector computes (the app's lifetimeFdr.ts reader computes the same)."""
    return {"log_e": [[lifetime_log_e(c["row"], c["weeks"], c["now"], bar) for bar in inp["bars"]]
                      for c in inp["cases"]]}


def _iso(d: _dt.datetime) -> str:
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def vector(inp: dict) -> dict:
    """What a court_intake conformance vector computes (the app's courtIntake.ts computes the same)."""
    return {"calendar": [{"iso_week": c["iso_week"], "settled_at": _iso(settled_at(c["iso_week"])),
                          "late": [is_late(c["iso_week"], r) for r in c["received"]]} for c in inp["calendar"]],
            "scenarios": [intake_state(s["row"], s["weeks"], s["first_at"], s["now"]) for s in inp["scenarios"]]}
