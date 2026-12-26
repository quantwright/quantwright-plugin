# SPDX-License-Identifier: MIT
"""Sealed at download, the kit half, against a local stub of the server.

Every bar here is synthetic. No network: Databento and our server are stubs in this file.
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import json
import struct
import sys
import urllib.error
import urllib.parse
from decimal import Decimal
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k4"))
from k4_fixtures import FakeKeyring, StubSigner, bars_from_wall, globex_minutes, sim_trades, trades_csv  # noqa: E402

from quantwright import card, cli, moneygate, seal  # noqa: E402

KEY = "db-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
SEAL = "2024-01-01"
SEAL_NS = int(dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc).timestamp()) * 10**9
FETCH = ["data", "fetch", "databento:ESH4", "--dataset", "GLBX.MDP3", "--schema", "ohlcv-1h",
         "--start", "2023-11-01", "--end", "2024-02-01", "--seal", SEAL, "--study", "S1", "--max-cost", "15"]


# ---------------------------------------------------------------- synthetic market and the two stubs


def _market():
    """Hourly ES bars on Globex hours. Before the seal prices sit near 4500; from it near 9000, so a post-seal value
    can't be mistaken for a pre-seal one."""
    pre = bars_from_wall(globex_minutes("2023-11-01", "2023-12-28", 60), seed=1, base=4500.0)
    post = bars_from_wall(globex_minutes("2024-01-02", "2024-01-30", 60), seed=2, base=9000.0)
    return {k: np.concatenate([pre[k], post[k]]) for k in pre}


MARKET = _market()
POST = MARKET["ts"] >= SEAL_NS


def _csv(sel, price_type="decimal", pretty_ts=True, map_symbols=True) -> bytes:
    """What databento's `to_csv` writes for these bars under the given options (its defaults are float, pretty, mapped:
    a float repr and a nanosecond integer differ from the pinned bytes, which is the point of pinning)."""
    px = {"decimal": lambda v: f"{v:.9f}", "float": lambda v: repr(round(float(v), 2)),
          "fixed": lambda v: str(round(v * 1e9))}[price_type]
    lines = ["ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"]
    for i in np.flatnonzero(sel):
        t = str(np.datetime64(int(MARKET["ts"][i]), "ns")) + "Z" if pretty_ts else str(int(MARKET["ts"][i]))
        lines.append(f"{t},34,1,4242,{px(MARKET['open'][i])},{px(MARKET['high'][i])},{px(MARKET['low'][i])},"
                     f"{px(MARKET['close'][i])},{int(MARKET['volume'][i])},{'ESH4' if map_symbols else 4242}")
    return ("\n".join(lines) + "\n").encode()


def _ns(s: str) -> int:
    return int(np.datetime64(s[:10] if len(s) <= 10 else s.replace("Z", ""), "ns").astype(np.int64))


class _Store:
    def __init__(self, sel, calls):
        self.sel, self.calls = sel, calls

    def to_csv(self, path, price_type="float", pretty_ts=True, map_symbols=True):  # databento's own defaults
        self.calls.append({"price_type": price_type, "pretty_ts": pretty_ts, "map_symbols": map_symbols})
        Path(path).write_bytes(_csv(self.sel, price_type, pretty_ts, map_symbols))

    def to_file(self, path):
        Path(path).write_bytes(_csv(self.sel))


class SealDatabento:
    """databento.Historical's calls, stubbed: get_range answers the bars in [start, end)."""

    def __init__(self, cost="12.00"):
        self.cost, self.range_calls, self.csv_calls, self.cost_calls, self.next_costs = cost, [], [], [], []
        outer = self

        class _M:
            def get_cost(self, **req):  # a sealed fetch asks twice (two requests); the whole range is `cost`
                outer.cost_calls.append((req["start"], req["end"]))
                if outer.next_costs:
                    return outer.next_costs.pop(0)
                return Decimal(outer.cost) / 2 if req["end"] == SEAL or req["start"] == SEAL else outer.cost

        class _T:
            def get_range(self, **req):
                outer.range_calls.append((req["start"], req["end"]))
                sel = (MARKET["ts"] >= _ns(req["start"])) & (MARKET["ts"] < _ns(req["end"]))
                return _Store(sel, outer.csv_calls)

        self.metadata, self.timeseries = _M(), _T()

    def factory(self, key):
        return self


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


UNSET = object()


class SealServerStub:
    """The server half as an HTTP opener. It keeps every request it was sent."""

    def __init__(self):
        self.requests, self.keys, self.confirmed, self.released, self.holdout_spends = [], {}, set(), {}, []
        self.down = self.late = False
        self.study_n = UNSET  # when set, the deposit and release answers carry sealed_study_n
        self.registered_code = {}  # study -> code_hash registered at create_study or the freeze 

    def _answer(self, req, code, body):
        data = json.dumps(body).encode()
        if code >= 400:
            raise urllib.error.HTTPError(req.full_url, code, "refused", {}, io.BytesIO(data))
        return _Resp(data)

    def __call__(self, req, timeout=None):
        if self.down:
            raise urllib.error.URLError("unreachable")
        if self.late:
            raise TimeoutError("timed out")
        path = urllib.parse.urlsplit(req.full_url).path
        body = json.loads(req.data)
        self.requests.append({"path": path, "body": body, "raw": req.data})
        study = body.get("study_id")
        if path == seal.SEAL_ROUTE:
            if not {"study_id", "key", "data_commitment"} <= set(body) <= {"study_id", "key", "data_commitment",
                                                                           "code_hash"} \
                    or len(bytes.fromhex(body["key"])) != 32:
                return self._answer(req, 400, {"status": "refused", "error": "Malformed. Nothing was stored."})
            if study in self.keys:
                return self._answer(req, 409, {"status": "refused", "error": "Already held. Nothing was stored."})
            self.keys[study] = {"key": body["key"], "data_commitment": body["data_commitment"],
                                "code_hash": body.get("code_hash")}
            extra = {} if self.study_n is UNSET else {"sealed_study_n": self.study_n}
            return self._answer(req, 201, {"status": "deposited", "deposited_at": "2026-12-02T23:00:00Z", **extra})
        if path == seal.OPEN_ROUTE:
            held = self.keys.get(study)
            if held is None or set(body) != {"study_id", "data_commitment", "code_hash"}:
                return self._answer(req, 404, {"status": "refused", "error": "No sealed hidden years. Nothing was opened."})
            if study in self.released:
                return self._answer(req, 409, {"status": "already_released", "released_at": self.released[study]})
            if body["data_commitment"] != held["data_commitment"]:
                return self._answer(req, 409, {"status": "commitment_mismatch"})  # (a) the data
            reg = self.registered_code.get(study)  # (b) the code being run
            if (reg is not None and body["code_hash"] != reg) or \
                    (held["code_hash"] is not None and body["code_hash"] != held["code_hash"]):
                return self._answer(req, 409, {"status": "code_mismatch"})
            if study not in self.confirmed:
                return self._answer(req, 202, {"status": "pending_confirmation", "confirmation_id": "hk1",
                                               "url": "https://quantwright.com/confirm/hk1", "expires_at": "2099-01-01"})
            self.released[study] = "2026-12-03T09:00:00Z"
            self.holdout_spends.append({"study_id": study, "spent_at": self.released[study]})
            return self._answer(req, 200, {"status": "released", "key": held["key"], "released_at": self.released[study],
                                           "spend_id": "sp1", **({} if self.study_n is UNSET else
                                                                 {"sealed_study_n": self.study_n})})
        return self._answer(req, 404, {})

    def passkey_confirm(self, study):
        self.confirmed.add(study)


class Rig:
    def __init__(self, tmp_path):
        self.home, self.lab = tmp_path / "home", tmp_path / "lab"
        self.home.mkdir()
        self.lab.mkdir()
        self.signer, self.vendor, self.server = StubSigner(), SealDatabento(), SealServerStub()

    def run(self, args):
        out, err = io.StringIO(), io.StringIO()
        gate = moneygate.Gate(server=self.signer, verify_keys=(self.signer.public_hex,), home=self.home)
        deps = cli.Deps(gate=gate, databento_client=self.vendor.factory, env={"DATABENTO_API_KEY": KEY,
                        "QUANTWRIGHT_API_KEY": "qw-test-token"}, keyring=FakeKeyring(), home=self.home, out=out, err=err)
        deps.seal_server = seal.HttpSealServer(base="https://stub.invalid", env=deps.env, opener=self.server)
        if args[:2] in (["data", "fetch"],) or args[:1] == ["unseal"]:
            args = args + ["--lab", str(self.lab)]
        code = cli.main(args, deps)
        return code, out.getvalue() + err.getvalue()

    def sealed_fetch(self, args=FETCH):
        code, text = self.run(args)
        assert code == 2 and "--approval" in text, text
        cid = text.split("--approval ")[1].split(".")[0].strip()
        self.signer.passkey_confirm(cid)
        return self.run(args + ["--approval", cid])


# ---------------------------------------------------------------- the scripted agent's file tools


def _post_needles() -> list[bytes]:
    out = []
    for i in np.flatnonzero(POST):
        t = int(MARKET["ts"][i])
        out += [str(np.datetime64(t, "ns"))[:19].encode(), struct.pack("<q", t)]
        for k in ("open", "high", "low", "close"):
            v = float(MARKET[k][i])
            out += [f"{v:.2f}".encode(), struct.pack("<d", v), struct.pack("<q", round(v * 1e9))]
    return list(dict.fromkeys(out))


POST_NEEDLES = _post_needles()


def agent_reads(root: Path) -> list[str]:
    """What a scripted agent with every file tool (Read, Grep, Glob, Bash, a Parquet reader) finds of a post-seal bar."""
    found = []
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        b = f.read_bytes()
        if b[:4] == b"PAR1":
            t = pq.read_table(f)
            if "ts" in t.column_names and (np.asarray(t.column("ts").to_numpy()) >= SEAL_NS).any():
                found.append(f"{f}: a post-seal ts")
            for c in ("open", "high", "low", "close"):
                if c in t.column_names and (np.asarray(t.column(c).to_numpy()) > 8000).any():
                    found.append(f"{f}: a post-seal {c}")
        for n in POST_NEEDLES:
            if n in b:
                found.append(f"{f}: {n[:24]!r}")
                break
    return found


def key_copies(root: Path, key_hex: str) -> list[str]:
    raw = bytes.fromhex(key_hex)
    forms = [raw, key_hex.encode(), key_hex.upper().encode(), base64.b64encode(raw), base64.urlsafe_b64encode(raw),
             base64.b64encode(raw).rstrip(b"=")]
    return [str(f) for f in root.rglob("*") if f.is_file() and any(x in f.read_bytes() for x in forms)]




def test_at_1b_174_a_databento_fetch_with_seal_writes_the_post_seal_part_encrypted(tmp_path):
    r = Rig(tmp_path)
    code, text = r.sealed_fetch()
    assert code == 0, text
    assert "sealed until you open it" in text
    assert r.vendor.range_calls == [("2023-11-01", SEAL), (SEAL, "2024-02-01")]  # two ranges, one approval
    raw = r.home / "raw"
    sealed = list(raw.glob("*.sealed"))
    assert len(sealed) == 1
    assert sealed[0].read_bytes() != _csv(POST) and b"ts_event" not in sealed[0].read_bytes()
    clear = [p for p in raw.iterdir() if not p.name.endswith(".sealed")]
    assert [p.read_bytes() for p in clear] == [_csv(~POST)]  # the pre-seal part, in clear
    code, ls = r.run(["data", "ls"])
    assert code == 0 and f"bars from {SEAL} sealed until you open it" in ls
    rec = seal.load("S1", r.home)
    code, desc = r.run(["data", "describe", rec["ds_id"]])
    assert "sealed until you open it" in desc
    assert not list(r.home.glob("qwk-seal-*"))  # the private temp folder is gone


def test_at_1b_174_agent_fetched_data_is_self_sealed_and_holds_no_key(tmp_path):
    r = Rig(tmp_path)
    f = tmp_path / "agent_download.csv"
    f.write_bytes(_csv(np.ones(len(POST), bool)))
    code, text = r.run(["data", "add", str(f), "--recipe", "databento_csv", "--seal", SEAL, "--study", "S2"])
    assert code == 0, text
    assert f"Hidden years from {SEAL} on: self-sealed" in text
    assert r.server.requests == []  # no key, no request
    assert "self-sealed" in r.run(["data", "ls"])[1]
    assert seal.load("S2", r.home)["kind"] == "self"


@pytest.mark.parametrize("how", ["catalogued", "plain_get"])
def test_at_1b_174_seal_refuses_with_clear_post_seal_bars_in_raw(tmp_path, how):
    r = Rig(tmp_path)
    if how == "catalogued":
        f = tmp_path / "ESH4_full.csv"
        f.write_bytes(_csv(np.ones(len(POST), bool)))
        assert r.run(["data", "add", str(f), "--recipe", "databento_csv"])[0] == 0
    else:  # an unsealed `qwk data get` of the whole range sits in raw/
        get = ["data", "get"] + FETCH[2:11] + ["--max-cost", "15"]
        code, text = r.run(get)
        cid = text.split("--approval ")[1].split(".")[0].strip()
        r.signer.passkey_confirm(cid)
        assert r.run(get + ["--approval", cid])[0] == 0
    calls = len(r.vendor.range_calls)
    code, text = r.run(FETCH)
    assert code == 2
    assert f"Clear bars for ESH4 from {SEAL} on are already in raw/" in text and "Nothing was downloaded." in text
    assert len(r.vendor.range_calls) == calls and r.server.requests == [] and seal.load("S1", r.home) is None


def test_only_databento_is_sealed_at_download_and_no_seal_over_a_tradingview_export(tmp_path):
    r = Rig(tmp_path)
    code, text = r.run(["data", "fetch", "polygon:SPY"] + FETCH[3:])
    assert code == 2 and seal.VENDOR_ONLY in text
    tv = tmp_path / "List of trades.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n1,Entry Long,L,2024-01-02 10:00,1,1,0\n")
    code, text = r.run(["data", "add", str(tv), "--recipe", "auto", "--seal", SEAL, "--study", "S9"])
    assert code == 2 and "TradingView" in text and seal.load("S9", r.home) is None
    assert not (r.home / "raw").exists() or not any((r.home / "raw").iterdir())




def test_at_1b_104_no_post_seal_value_on_disk_no_key_kept_one_decrypt_then_already_released(tmp_path):
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0
    # the scripted agent session: every file under the home and the lab, every tool
    assert agent_reads(tmp_path) == []
    # Must-fail: a qwk that keeps the key locally.
    key_hex = r.server.keys["S1"]["key"]
    assert key_copies(tmp_path, key_hex) == []

    code, text = r.run(["unseal", "S1"])
    assert code == 2 and "pending_confirmation" in text and "https://quantwright.com/confirm/hk1" in text
    assert agent_reads(tmp_path) == [] and r.server.holdout_spends == []  # nothing decrypted, nothing spent

    r.server.passkey_confirm("S1")
    code, text = r.run(["unseal", "S1"])
    assert code == 0, text
    opened = seal.load("S1", r.home)["opened_file"]
    assert (r.home / "raw" / opened).read_bytes() == _csv(POST)  # decrypted once, byte for byte
    assert len(r.server.holdout_spends) == 1
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    assert f"opened once on {today}, confirmed with your passkey." in text

    code, text = r.run(["unseal", "S1"])
    assert code == 2
    assert f"You opened these hidden years on {today}. They stay open; a new seal needs new data after 2024-02-01." in text
    assert len(r.server.holdout_spends) == 1
    # the server's own rule: a release is once, even if the local record were reset
    rec = seal.load("S1", r.home)
    seal._save(dict(rec, status="sealed"), r.home)
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and "Our server opened these hidden years on 2026-12-03, but the key never reached this computer." in text and len(r.server.holdout_spends) == 1


def test_tampered_ciphertext_gives_the_decryption_line_and_nothing_is_spent(tmp_path):
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0
    f = next((r.home / "raw").glob("*.sealed"))
    b = bytearray(f.read_bytes())
    b[40] ^= 1
    f.write_bytes(bytes(b))
    r.server.passkey_confirm("S1")
    sent = len(r.server.requests)
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and seal.DECRYPT_FAILS in text
    assert r.server.holdout_spends == [] and len(r.server.requests) == sent and "S1" not in r.server.released
    assert seal.load("S1", r.home)["status"] == "sealed"


def _code(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text)
    return f


def test_different_code_at_open_is_refused_by_the_server_and_spends_nothing(tmp_path):
    """The code being run must equal the code hash registered at create_study or the freeze."""
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0  # no --code at download
    a, b = _code(tmp_path, "a.py", "x = 1\n"), _code(tmp_path, "b.py", "x = 2\n")
    r.server.registered_code["S1"] = seal.commitment.code_hash([a])
    r.server.passkey_confirm("S1")
    code, text = r.run(["unseal", "S1", "--code", str(b)])
    assert code == 2 and seal.DIFFERS.format(which="code") in text
    assert r.server.requests[-1]["path"] == seal.OPEN_ROUTE  # it was the server that refused
    assert r.server.holdout_spends == [] and "S1" not in r.server.released
    assert seal.load("S1", r.home)["status"] == "sealed"
    code, text = r.run(["unseal", "S1", "--code", str(a)])  # the registered code opens it
    assert code == 0, text
    assert len(r.server.holdout_spends) == 1


def test_a_deposit_that_carried_code_binds_the_open_to_it_too(tmp_path):
    r = Rig(tmp_path)
    a, b = _code(tmp_path, "a.py", "x = 1\n"), _code(tmp_path, "b.py", "x = 2\n")
    assert r.sealed_fetch(FETCH + ["--code", str(a)])[0] == 0
    assert r.server.requests[0]["body"]["code_hash"] == seal.commitment.code_hash([a])
    sent = len(r.server.requests)
    code, text = r.run(["unseal", "S1", "--code", str(b)])  # the kit refuses first, no request
    assert code == 2 and seal.DIFFERS.format(which="code") in text and len(r.server.requests) == sent
    rec = seal.load("S1", r.home)  # a record edited to forget the code: the server still holds the deposit's
    seal._save(dict(rec, code_hash=None), r.home)
    r.server.passkey_confirm("S1")
    code, text = r.run(["unseal", "S1", "--code", str(b)])
    assert code == 2 and seal.DIFFERS.format(which="code") in text and len(r.server.requests) == sent + 1
    assert r.server.holdout_spends == []


def test_different_data_at_open_is_refused_and_spends_nothing(tmp_path):
    """The opened data's commitment equals the deposit's."""
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0
    sent = len(r.server.requests)
    rec = seal.load("S1", r.home)
    seal._save(dict(rec, data_root="ab" * 32), r.home)  # the pre-seal data is not what was sealed against
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and seal.DIFFERS.format(which="data") in text and len(r.server.requests) == sent
    seal._save(rec, r.home)
    # the sealed part is not what was deposited (file and record both swapped, so the kit's own check passes)
    f = r.home / "raw" / rec["sealed_file"]
    other = bytes(seal.SecretBox(b"k" * 32).encrypt(b"other"))
    f.write_bytes(other)
    seal._save(dict(rec, sealed_sha256=seal.hashlib.sha256(other).hexdigest()), r.home)
    r.server.passkey_confirm("S1")
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and seal.DIFFERS.format(which="data") in text and len(r.server.requests) == sent + 1
    assert r.server.holdout_spends == [] and "S1" not in r.server.released


def test_a_late_answer_never_reads_as_nothing_spent(tmp_path):
    r = Rig(tmp_path)
    r.server.late = True
    code, text = r.sealed_fetch()
    assert code == 2 and seal.NO_ANSWER_AT_FETCH.format(date=SEAL) in text and seal.load("S1", r.home) is None
    (tmp_path / "b").mkdir()
    r = Rig(tmp_path / "b")
    r.sealed_fetch()
    r.server.late = True
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and seal.NO_ANSWER_OPEN.format(study="S1") in text and "nothing was spent" not in text
    r.server.late, r.server.down = False, True
    assert seal.UNREACHABLE_OPEN in r.run(["unseal", "S1"])[1]


def test_a_key_that_never_came_is_named_when_asked_again(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    r.sealed_fetch()
    r.server.passkey_confirm("S1")
    real = seal.HttpSealServer.open

    def lost(self, *a):
        real(self, *a)  # our server did it
        raise seal.NoAnswer("cut off")
    monkeypatch.setattr(seal.HttpSealServer, "open", lost)
    assert seal.NO_ANSWER_OPEN.format(study="S1") in r.run(["unseal", "S1"])[1]
    monkeypatch.setattr(seal.HttpSealServer, "open", real)
    code, text = r.run(["unseal", "S1"])
    assert code == 2 and "but the key never reached this computer" in text and "They stay open" not in text


def test_unreachable_at_fetch_saves_nothing_after_the_seal(tmp_path):
    r = Rig(tmp_path)
    r.server.down = True
    code, text = r.sealed_fetch()
    assert code == 2
    assert f"Our server is unreachable, so the hidden years can't be sealed. Nothing after {SEAL} was saved; try again later." in text
    assert not list((r.home / "raw").glob("*.sealed")) and seal.load("S1", r.home) is None
    assert agent_reads(tmp_path) == []




def test_at_1b_105_fetch_and_unseal_send_only_the_key_the_study_and_the_commitment(tmp_path):
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0
    r.run(["unseal", "S1"])
    r.server.passkey_confirm("S1")
    assert r.run(["unseal", "S1"])[0] == 0
    paths = [q["path"] for q in r.server.requests]
    assert paths == [seal.SEAL_ROUTE, seal.OPEN_ROUTE, seal.OPEN_ROUTE]
    assert set(r.server.requests[0]["body"]) == {"study_id", "key", "data_commitment"}
    assert all(set(q["body"]) == {"study_id", "data_commitment", "code_hash"} for q in r.server.requests[1:])
    rec = seal.load("S1", r.home)
    salt = (r.lab / ".quant" / "salts" / "S1.salt").read_text().strip()
    pre = np.flatnonzero(~POST)
    bar_values = [f"{MARKET['close'][i]:.2f}" for i in pre[:50]] + [str(np.datetime64(int(MARKET["ts"][pre[0]]), "ns"))[:19]]
    for q in r.server.requests:
        wire = q["raw"]
        assert not any(n in wire for n in POST_NEEDLES)  # never a post-seal bar
        assert not any(v.encode() in wire for v in bar_values)  # nor a pre-seal one
        assert rec["data_root"].encode() not in wire and salt.encode() not in wire
    # the key table holds 32-byte keys only
    assert all(set(v) == {"key", "data_commitment", "code_hash"} and len(bytes.fromhex(v["key"])) == 32 for v in r.server.keys.values())


# ---------------------------------------------------------------- the card footer


def test_card_footer_is_the_spec_line_with_the_copy_caveat(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    monkeypatch.setenv("QWK_HOME", str(r.home))
    assert r.sealed_fetch()[0] == 0
    tr = trades_csv(tmp_path / "trades.csv", sim_trades())
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    c = card.build(tr, capital=1e5, study="S1", lab=r.lab)
    assert c["sealed"]["text"] == (f"Hidden years sealed at download on {today}; sealed until you open it. "
                                   + seal.CARD_CAVEAT)
    r.server.passkey_confirm("S1")
    r.run(["unseal", "S1"])
    assert r.run(["unseal", "S1"])[0] == 2
    c = card.build(tr, capital=1e5, study="S1", lab=r.lab)
    assert c["sealed"]["text"] == (f"Hidden years sealed at download on {today}; opened once on {today}, confirmed with your passkey. "
                                   "Sealing stops your assistant reading them by accident; it can't stop a copy you "
                                   "download elsewhere.")
    assert "sealed" not in card.build(tr, capital=1e5, study="other", lab=r.lab)


# ---------------------------------------------------------------- self-sealed files, quotes and the pinned CSV


def test_a_self_sealed_card_never_shows_the_server_sealed_wording(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    monkeypatch.setenv("QWK_HOME", str(r.home))
    f = tmp_path / "agent_download.csv"
    f.write_bytes(_csv(np.ones(len(POST), bool)))
    assert r.run(["data", "add", str(f), "--recipe", "databento_csv", "--seal", SEAL, "--study", "S2"])[0] == 0
    tr = trades_csv(tmp_path / "trades.csv", sim_trades())
    c = card.build(tr, capital=1e5, study="S2", lab=r.lab)
    text = c["sealed"]["text"]
    assert c["sealed"]["status"] == "self-sealed"
    assert "self-sealed. Only the date is recorded: the bars are not encrypted, and QuantWright holds no key" in text
    for server_wording in ("sealed at download", "sealed until you open it", "opened once", "your passkey",
                           "can't stop a copy"):
        assert server_wording not in text
    assert "sealed" not in text.replace("self-sealed", "")  # never a bare "sealed"
    lines = " ".join(seal.catalogue_lines(r.home))
    assert "self-sealed. Only the date is recorded" in lines and "sealed until you open it" not in lines
    assert "sealed" not in lines.replace("self-sealed", "")


def test_the_sealed_fetch_quotes_each_request_and_a_higher_second_quote_downloads_nothing(tmp_path):
    r = Rig(tmp_path)
    code, text = r.run(FETCH)
    assert code == 2 and r.vendor.cost_calls == [("2023-11-01", SEAL), (SEAL, "2024-02-01")]  # both asked
    assert "costs $12.00" in text
    cid = text.split("--approval ")[1].split(".")[0].strip()
    r.signer.passkey_confirm(cid)
    r.vendor.next_costs = [Decimal("6.00"), Decimal("6.50")]  # the second quote comes back higher: 12.50 > 12.00
    code, text = r.run(FETCH + ["--approval", cid])
    assert code == 2 and "price changed from $12.00 to $12.50" in text and "Nothing was downloaded." in text
    assert r.vendor.range_calls == [] and r.server.requests == []
    assert not (r.home / "raw").exists() or not any((r.home / "raw").iterdir())
    assert seal.load("S1", r.home) is None


def test_the_sum_of_the_two_quotes_is_what_is_compared(tmp_path):
    r = Rig(tmp_path)
    code, text = r.run(FETCH)
    cid = text.split("--approval ")[1].split(".")[0].strip()
    r.signer.passkey_confirm(cid)
    r.vendor.next_costs = [Decimal("5.00"), Decimal("7.00")]  # each part moved, the sum did not
    code, text = r.run(FETCH + ["--approval", cid])
    assert code == 0, text
    assert len(r.vendor.range_calls) == 2


def test_csv_options_are_pinned_and_two_fetches_of_one_range_are_the_same_bytes(tmp_path):
    pinned = {"price_type": "decimal", "pretty_ts": True, "map_symbols": True}
    assert seal.CSV_OPTIONS == pinned
    outs = []
    for n in ("one", "two"):
        base = tmp_path / n
        base.mkdir()
        r = Rig(base)
        assert r.sealed_fetch()[0] == 0
        assert r.vendor.csv_calls == [pinned, pinned]  # both ranges, same options
        clear = [p for p in (r.home / "raw").iterdir() if not p.name.endswith(".sealed")]
        r.server.passkey_confirm("S1")
        assert r.run(["unseal", "S1"])[0] == 0
        outs.append((sorted(p.name for p in (r.home / "raw").iterdir() if not p.name.endswith(".sealed")),
                     [file_sha for file_sha in (seal.file_sha256(p) for p in clear)]))
    assert outs[0] == outs[1]  # the pre-seal part and the opened post-seal part have equal hashes
    pre_name = outs[0][1][0]
    assert pre_name == seal.hashlib.sha256(_csv(~POST)).hexdigest()  # decimal prices, ISO nanosecond stamps


def test_a_csv_with_other_columns_is_refused_with_nothing_after_the_seal_saved(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    monkeypatch.setattr(seal, "OHLCV_HEADER", "ts_event,open,high,low,close,volume,symbol")
    code, text = r.sealed_fetch()
    assert code == 2 and seal.BAD_COLUMNS.format(date=SEAL) in text
    assert r.server.requests == [] and not list((r.home / "raw").glob("*.sealed"))


# ---------------------------------------------------------------- "your Nth sealed study"


def _card(r, tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(r.home))
    return card.build(trades_csv(tmp_path / "trades.csv", sim_trades()), capital=1e5, study="S1", lab=r.lab)


def test_the_card_and_the_honesty_panel_say_your_2nd_sealed_study(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    r.server.study_n = 2
    assert r.sealed_fetch()[0] == 0
    assert seal.load("S1", r.home)["sealed_study_n"] == 2
    c = _card(r, tmp_path, monkeypatch)
    assert c["sealed"]["sealed_study_n"] == 2 and c["sealed"]["nth"] == "your 2nd sealed study"
    assert "This is your 2nd sealed study." in c["sealed"]["text"]
    html = (Path(__file__).resolve().parents[2] / "templates/artifact/tear-sheet.html").read_text()
    assert "data-qw-sealed-nth" in html and "sl.nth" in html  # the honesty panel lists it


@pytest.mark.parametrize("n,word", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th"),
                                    (13, "13th"), (21, "21st"), (22, "22nd"), (101, "101st"), (111, "111th")])
def test_english_ordinals(n, word):
    assert seal.ordinal(n) == word and seal.nth(n) == f"your {word} sealed study"


def test_an_answer_without_sealed_study_n_shows_nothing_and_does_not_fail(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    assert r.sealed_fetch()[0] == 0
    c = _card(r, tmp_path, monkeypatch)
    assert "nth" not in c["sealed"] and "sealed study" not in c["sealed"]["text"]


@pytest.mark.parametrize("bad", [0, -3, 1.5, "2", None, True])
def test_a_malformed_sealed_study_n_is_refused_and_nothing_is_saved(tmp_path, bad):
    r = Rig(tmp_path)
    r.server.study_n = bad
    code, text = r.run(FETCH)
    cid = text.split("--approval ")[1].split(".")[0].strip()
    r.signer.passkey_confirm(cid)
    code, text = r.run(FETCH + ["--approval", cid])
    assert code == 2 and "sealed_study_n" in text and "Nothing after" in text
    assert seal.load("S1", r.home) is None


def test_the_released_answer_carrying_it_is_stored(tmp_path):
    r = Rig(tmp_path)
    r.server.study_n = 5
    assert r.sealed_fetch()[0] == 0
    r.server.study_n = 7  # the release answer states the seal's place again
    r.server.passkey_confirm("S1")
    assert r.run(["unseal", "S1"])[0] == 0
    assert seal.load("S1", r.home)["sealed_study_n"] == 7


def test_kit_rc2_the_seal_client_goes_to_the_set_server():
    """seal's client honours QW_SERVER_URL (stub opener; nothing leaves)."""
    seen = []

    def opener(req, timeout=None):
        seen.append(req.full_url)
        return io.BytesIO(b'{"status": "deposited"}')

    srv = seal.HttpSealServer(env={"QUANTWRIGHT_API_KEY": "tok", "QW_SERVER_URL": "http://127.0.0.1:9"}, opener=opener)
    srv.deposit("st_1", "00" * 32, "ab" * 32)
    assert seen == ["http://127.0.0.1:9" + seal.SEAL_ROUTE]
