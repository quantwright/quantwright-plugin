# SPDX-License-Identifier: MIT
"""Synthetic fixtures for the card and data tests. No vendor, exchange or TradingView data: every price is made here."""
from __future__ import annotations

import base64
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
from nacl.signing import SigningKey

from quantwright import moneygate
from quantwright.data import calendars as cal

ET = ZoneInfo("America/New_York")
NS = 10**9


def globex_minutes(start: str, end: str, step_min: int = 1) -> list[dt.datetime]:
    """Bar-open wall times (ET, aware) for CME Globex sessions between two dates."""
    d0, d1 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    out = []
    d = d0
    while d <= d1:
        if d.weekday() in (6, 0, 1, 2, 3):  # sessions open Sun..Thu 18:00 ET and run to 17:00 next day
            t = dt.datetime.combine(d, dt.time(18, 0), ET)
            stop = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(17, 0), ET)
            while t < stop:
                out.append(t)
                t = (t.astimezone(dt.timezone.utc) + dt.timedelta(minutes=step_min)).astimezone(ET)
        d += dt.timedelta(days=1)
    return out


def bars_from_wall(walls: list[dt.datetime], seed: int = 1, base: float = 5000.0, tick: float = 0.25) -> dict:
    rng = np.random.default_rng(seed)
    n = len(walls)
    steps = rng.integers(-2, 3, n) * tick
    close = base + np.cumsum(steps)
    opn = np.concatenate([[base], close[:-1]])
    high = np.maximum(opn, close) + rng.integers(0, 2, n) * tick
    low = np.minimum(opn, close) - rng.integers(0, 2, n) * tick
    ts = np.array([int(w.timestamp()) * NS for w in walls], dtype=np.int64)
    return {"ts": ts, "open": opn, "high": high, "low": low, "close": close,
            "volume": rng.integers(1, 500, n).astype(float)}


def wall_read_as(walls: list[dt.datetime], wrong_zone: str) -> np.ndarray:
    """What a converter writes if it reads these wall-clock times as `wrong_zone`."""
    z = cal.zone(wrong_zone)
    out = []
    for w in walls:
        naive = w.replace(tzinfo=None)
        off = cal._wall_off(z, naive)
        out.append(int((naive - off).replace(tzinfo=dt.timezone.utc).timestamp()) * NS)
    return np.array(out, dtype=np.int64)


def walls_in(walls: list[dt.datetime], zone: str) -> list[dt.datetime]:
    """The same instants shown on another clock (e.g. broker server time), as aware datetimes there."""
    z = cal.zone(zone)
    res = []
    for w in walls:
        u = w.astimezone(dt.timezone.utc)
        res.append((u + cal._off(z, u)).replace(tzinfo=None).replace(tzinfo=dt.timezone.utc))
    return res


def write_bars(a: dict, folder: Path, fmt: str = "parquet", name: str = "bars") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    cols = {k: pa.array(v) for k, v in a.items()}
    if "session_date" in a:
        cols["session_date"] = pa.array(a["session_date"].astype("datetime64[D]"))
    t = pa.table(cols)
    fn = f"{name}.{fmt}"
    if fmt == "parquet":
        pq.write_table(t, folder / fn)
    else:
        pacsv.write_csv(t, folder / fn)
    return fn


def sidecar(folder: Path, **kw) -> None:
    base = dict(contract="qw-data-1", kind="bars", symbol="ES", source="synthetic fixture", venue="CME_GLOBEX",
                bar="1m", original_tz="America/New_York", stamp="open", price_units="dollars", adjustment="none",
                retrieved_at="2030-01-01T00:00:00Z", data="bars.parquet")
    base.update(kw)
    lines = []
    for k, v in base.items():
        if v is None:
            continue
        lines.append(f"{k} = {json.dumps(v) if not isinstance(v, bool) else str(v).lower()}")
    (folder / "dataset.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- money gate stubs ----

class StubSigner:
    """The server half as a stub: it sees only quote hashes and signs approvals after a 'passkey'."""

    def __init__(self, ttl_s: int = 900):
        self.key = SigningKey.generate()
        self.ttl = ttl_s
        self.seen_hashes: list[str] = []
        self.pending: dict[str, str] = {}
        self.approved: dict[str, dict] = {}
        self.n = 0

    @property
    def public_hex(self) -> str:
        return self.key.verify_key.encode().hex()

    def create_confirmation(self, quote_hash: str) -> dict:
        self.n += 1
        cid = f"c{self.n:04d}"
        self.seen_hashes.append(quote_hash)
        self.pending[cid] = quote_hash
        return {"confirmation_id": cid, "expires_at": "2099-01-01T00:00:00Z"}

    def passkey_confirm(self, cid: str, now: dt.datetime | None = None, key: SigningKey | None = None,
                        qhash: str | None = None) -> None:
        """What a WebAuthn assertion on /confirm/<id> would cause: a signed approval of that exact hash."""
        now = now or dt.datetime.now(dt.timezone.utc)
        exp = (now + dt.timedelta(seconds=self.ttl)).strftime("%Y-%m-%dT%H:%M:%SZ")
        qh = qhash or self.pending[cid]
        sig = (key or self.key).sign(moneygate.approval_message(cid, qh, exp)).signature
        self.approved[cid] = {"confirmation_id": cid, "quote_hash": qh, "expires_at": exp,
                              "signature": base64.b64encode(sig).decode()}

    def fetch_approval(self, cid: str) -> dict:
        return self.approved.get(cid, {"status": "pending"})


class StubStore:
    def __init__(self, payload: bytes):
        self.payload = payload

    def to_file(self, path: str) -> None:
        Path(path).write_bytes(self.payload)


class StubDatabento:
    """databento.Historical's two calls we use, stubbed. No real call is ever made."""

    def __init__(self, cost: str = "12.00"):
        self.cost = cost
        self.cost_calls = 0
        self.range_calls = 0
        outer = self

        class _M:
            def get_cost(self, **req):
                outer.cost_calls += 1
                return outer.cost

        class _T:
            def get_range(self, **req):
                outer.range_calls += 1
                return StubStore(b"DBN synthetic payload " + json.dumps(req, sort_keys=True).encode())

        self.metadata, self.timeseries = _M(), _T()

    def factory(self, key):
        self.key_seen = key.reveal()
        return self


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, user):
        return self.store.get((service, user))

    def set_password(self, service, user, value):
        self.store[(service, user)] = value


def trades_csv(path: Path, rows: list[dict]) -> Path:
    cols = list(rows[0])
    lines = [",".join(cols)] + [",".join(str(r[c]) for c in cols) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def sim_trades(n: int = 60, seed: int = 3, symbol: str = "SIM-1", start: str = "2024-01-02", mult_px: float = 1.0):
    rng = np.random.default_rng(seed)
    days = np.busday_offset(np.datetime64(start), np.arange(n * 3), roll="forward")
    rows = []
    for i in range(n):
        e, x = days[3 * i], days[3 * i + 2]
        ep = round(100 + rng.normal() * 2, 2)
        xp = round(ep + rng.normal() * 1.5, 2)
        rows.append({"entry_ts": f"{e}T14:30:00", "exit_ts": f"{x}T20:00:00", "side": "long" if i % 3 else "short",
                     "qty": 10, "entry_price": ep * mult_px, "exit_price": xp * mult_px, "symbol": symbol})
    return rows
