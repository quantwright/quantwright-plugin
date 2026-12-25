# SPDX-License-Identifier: MIT
"""`qwk calibration` fetches the K = 20 Sim markets, checks their committed hashes,
and sends only the stated probabilities. HTTP is stubbed here by a fake server holding the answers, and no request leaves the machine. Synthetic markets only (qwk sim)."""
from __future__ import annotations

import hashlib
import io
import json
import urllib.error
from pathlib import Path

import pytest

from quantwright import calibration as cal
from quantwright import cli, sim
from quantwright.commitment import BASE_URL, TOKEN_ENV
from quantwright.util import Refused

TOKEN = "qw_test_token_never_printed"
ENV = {TOKEN_ENV: TOKEN}
IDS = [f"m{i:02d}" for i in range(1, 21)]
PLANTED = set(IDS[:8])  # m01..m08 carry a planted effect; the fake server alone knows it
# The pinned score vector (worked by hand): power 5 of 8, false alarms 3 of 12, Brier 3.4977 / 20 = 0.174885.
P = dict(zip(IDS, [0.9, 0.8, 0.7, 0.6, 0.4, 0.3, 0.55, 0.2,
                   0.1, 0.2, 0.5, 0.6, 0.05, 0.0, 0.3, 0.45, 0.49, 0.51, 0.1, 0.2]))
EMPTY = hashlib.sha256(b"").hexdigest()


def csv_bytes(seed: int, edge: float) -> bytes:
    a = sim.market(seed, bars=120, edge=edge)
    lines = ["session_date,open,high,low,close,volume"]
    for i in range(len(a["close"])):
        lines.append(f"{a['session_date'][i]},{a['open'][i]},{a['high'][i]},{a['low'][i]},{a['close'][i]},"
                     f"{a['volume'][i]}")
    return ("\n".join(lines) + "\n").encode()


class FakeServer:
    """The β routes as the kit expects them (calibration.py docstring), with the answers kept server-side."""

    def __init__(self, k: int = 20):
        self.ids = IDS[:k] if k <= 20 else IDS + [f"m{i}" for i in range(21, k + 1)]
        self.bars = {m: csv_bytes(1000 + i, 0.3 if m in PLANTED else 0.0) for i, m in enumerate(self.ids)}
        self.salt = {m: hashlib.sha256(b"salt" + m.encode()).digest() for m in self.ids}
        self.answer = {m: int(m in PLANTED) for m in self.ids}
        self.requests: list[dict] = []
        self.scores_override = None
        self.reveal_override = None

    def set_doc(self) -> dict:
        ms = [{"market_id": m, "bars_path": f"/api/calibration/sets/cal-1/markets/{m}.csv",
               "data_sha256": hashlib.sha256(self.bars[m]).hexdigest(),
               "commitment": cal.commitment(self.salt[m], self.answer[m], hashlib.sha256(self.bars[m]).hexdigest())}
              for m in self.ids]
        return {"schema": "qw-cal-set-1", "set_id": "cal-1", "committed_at": "2026-12-01T00:00:00Z", "k": len(ms),
                "root": cal.root([m["commitment"] for m in ms]), "markets": ms}

    def answer_doc(self, sent: dict) -> dict:
        preds = {p["market_id"]: p["p"] for p in sent["predictions"]}
        sc = cal.score(preds, self.answer, 0.5)
        return {"schema": "qw-cal-score-1", "set_id": "cal-1", "threshold": 0.5, "scores": self.scores_override or sc,
                "reveal": self.reveal_override or [{"market_id": m, "answer": self.answer[m],
                                                    "salt": self.salt[m].hex()} for m in self.ids]}

    def __call__(self, req, timeout=None):
        body = json.loads(req.data) if req.data else None
        self.requests.append({"method": req.get_method(), "url": req.full_url, "headers": dict(req.header_items()),
                              "body": body})
        base = getattr(self, "base", BASE_URL)
        assert req.full_url.startswith(base + "/"), req.full_url
        path = req.full_url[len(base):]
        if req.get_method() == "GET" and path == "/api/calibration/sets/current":
            raw = json.dumps(self.set_doc()).encode()
        elif req.get_method() == "GET" and path.startswith("/api/calibration/sets/cal-1/markets/"):
            raw = self.bars[path.rsplit("/", 1)[1][:-4]]
        elif req.get_method() == "POST" and path == "/api/calibration/sets/cal-1/predictions":
            raw = json.dumps(self.answer_doc(body)).encode()
        else:
            raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b'{"error":"no route"}'))
        return io.BytesIO(raw)


def preds_file(tmp_path: Path, p: dict) -> Path:
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p))
    return f


def fetched(tmp_path: Path, srv: FakeServer) -> Path:
    d = tmp_path / "cal"
    cal.fetch(d, opener=srv, env=ENV)
    return d


# ---- the hashes and the score, pinned ----
def test_pinned_commitment_and_root_vectors():
    """The bytes the server half must reproduce: SHA-256("qw-cal-1" 0x00 || salt || answer || data_sha256)."""
    a = cal.commitment(bytes([0x11]) * 32, 1, EMPTY)
    b = cal.commitment(bytes([0x22]) * 32, 0, EMPTY)
    assert a == "ffe20fc096f4b2efb89c6d3d92f40789c83cc0144299f055310d79efff68a608"
    assert b == "5ee9705cc23d7aac2f49c8b0430b832492b5627d80844c9639ab6b1ec4bbc271"
    assert cal.root([a, b]) == "5db98ec80c92937bbb0e7d08a73aab668f88a248bce70a163cd31869b16ab115"
    assert a == hashlib.sha256(b"qw-cal-1\x00" + bytes([0x11]) * 32 + b"\x01" + bytes.fromhex(EMPTY)).hexdigest()


def test_pinned_score_vector():
    sc = cal.score(P, {m: int(m in PLANTED) for m in IDS}, 0.5)
    assert sc["power"] == {"count": 5, "of": 8}
    assert sc["false_alarms"] == {"count": 3, "of": 12}  # 0.5 itself is a call: p >= threshold
    assert sc["brier"] == pytest.approx(0.174885, abs=1e-15)


# ---- fetch: K = 20, each committed hash checked, no answer readable ----
def test_fetch_writes_the_20_markets_after_checking_every_hash(tmp_path):
    srv = FakeServer()
    d = tmp_path / "cal"
    text = cal.fetch(d, opener=srv, env=ENV)
    assert "20 markets" in text and "synthetic, not market data" in text
    for m in IDS:
        assert (d / m / "bars.csv").read_bytes() == srv.bars[m]
    kept = json.loads((d / "set.json").read_text())
    assert [m["market_id"] for m in kept["markets"]] == IDS and kept["root"] == srv.set_doc()["root"]
    assert [r["method"] for r in srv.requests] == ["GET"] * 21
    assert all(r["url"].startswith(BASE_URL + "/api/calibration/sets/") and r["body"] is None for r in srv.requests)
    assert all(r["headers"]["Authorization"] == "Bearer " + TOKEN for r in srv.requests)
    assert TOKEN not in text and TOKEN not in (d / "set.json").read_text()


def test_a_market_that_differs_from_its_hash_is_named_and_nothing_is_kept(tmp_path):
    """Must-fail: shown red once with the hash check removed from fetch."""
    srv = FakeServer()
    doc = srv.set_doc()
    srv.set_doc = lambda: doc  # committed before the run ...
    srv.bars["m07"] = srv.bars["m07"].replace(b",", b";", 1)  # ... then the served bars change
    with pytest.raises(Refused) as e:
        cal.fetch(tmp_path / "cal", opener=srv, env=ENV)
    assert e.value.text.startswith("differs at m07:")
    assert not (tmp_path / "cal" / "set.json").exists()


@pytest.mark.parametrize("bad", ["k19", "k21", "answer", "salt", "planted", "root", "dup"])
def test_sets_that_are_not_sealed_k20_sets_are_refused(tmp_path, bad):
    srv = FakeServer(19 if bad == "k19" else 21 if bad == "k21" else 20)
    doc = srv.set_doc()
    if bad in ("answer", "salt", "planted"):
        doc["markets"][3][bad] = 1 if bad != "salt" else "00" * 32
    if bad == "root":
        doc["markets"][0], doc["markets"][1] = doc["markets"][1], doc["markets"][0]
    if bad == "dup":
        doc["markets"][1] = dict(doc["markets"][0])
    srv.set_doc = lambda: doc
    with pytest.raises(Refused) as e:
        cal.fetch(tmp_path / "cal", opener=srv, env=ENV)
    if bad in ("answer", "salt", "planted"):
        assert "carries an answer before your predictions" in e.value.text
        assert len(srv.requests) == 1  # no market was fetched
    elif bad == "root":
        assert e.value.text.startswith("differs at root")
    else:
        assert "Nothing was kept" in e.value.text
    assert not (tmp_path / "cal" / "set.json").exists()


def test_no_key_nothing_sent(tmp_path):
    srv = FakeServer()
    with pytest.raises(Refused) as e:
        cal.fetch(tmp_path / "cal", opener=srv, env={})
    assert TOKEN_ENV in e.value.text and srv.requests == []


# ---- send: only the stated probabilities, all 20 or none; the answer is checked ----
def test_send_sends_only_the_20_probabilities_and_checks_the_answer(tmp_path):
    srv = FakeServer()
    d = fetched(tmp_path, srv)
    srv.requests.clear()
    code, line = cal.send(d, preds_file(tmp_path, P), opener=srv, env=ENV)
    assert code == 0
    assert line.startswith("matches: every answer opens its commitment from before your run.")
    assert "False alarms 3 of 12, power 5 of 8, Brier 0.1749" in line
    (post,) = srv.requests
    assert post["method"] == "POST" and post["url"] == BASE_URL + "/api/calibration/sets/cal-1/predictions"
    assert set(post["body"]) == {"set_id", "predictions"}  # must-fail: shown red once with an extra field sent
    assert post["body"]["set_id"] == "cal-1"
    assert [sorted(p) for p in post["body"]["predictions"]] == [["market_id", "p"]] * 20
    assert {p["market_id"]: p["p"] for p in post["body"]["predictions"]} == P
    assert TOKEN not in json.dumps(post["body"])
    assert json.loads((d / "sent.json").read_text()) == post["body"]


@pytest.mark.parametrize("change", ["missing", "extra", "range", "bool", "text"])
def test_all_20_or_none(tmp_path, change):
    srv = FakeServer()
    d = fetched(tmp_path, srv)
    srv.requests.clear()
    p = dict(P)
    if change == "missing":
        del p["m20"]
    elif change == "extra":
        p["m21"] = 0.5
    elif change == "range":
        p["m03"] = 1.2
    elif change == "bool":
        p["m03"] = True
    else:
        p["m03"] = "0.4"
    with pytest.raises(Refused) as e:
        cal.send(d, preds_file(tmp_path, p), opener=srv, env=ENV)
    assert e.value.text.endswith("Nothing was sent.")
    assert srv.requests == [] and not (d / "sent.json").exists()


def test_a_reveal_that_does_not_open_its_commitment_differs(tmp_path):
    srv = FakeServer()
    d = fetched(tmp_path, srv)
    srv.reveal_override = [{"market_id": m, "answer": (1 - srv.answer[m]) if m == "m07" else srv.answer[m],
                            "salt": srv.salt[m].hex()} for m in IDS]
    assert cal.send(d, preds_file(tmp_path, P), opener=srv, env=ENV) == (1, "differs at m07")


def test_server_scores_that_differ_from_the_reference_are_named(tmp_path):
    srv = FakeServer()
    d = fetched(tmp_path, srv)
    srv.scores_override = {"false_alarms": {"count": 3, "of": 12}, "power": {"count": 6, "of": 8}, "brier": 0.17}
    assert cal.send(d, preds_file(tmp_path, P), opener=srv, env=ENV) == (1, "differs at power, brier")


def test_cli_fetch_and_send_without_printing_the_key(tmp_path):
    srv = FakeServer()
    out, err = io.StringIO(), io.StringIO()
    deps = cli.Deps(out=out, err=err, opener=srv, env=ENV)
    assert cli.main(["calibration", "fetch", "--out", str(tmp_path / "cal")], deps) == 0
    assert cli.main(["calibration", "send", str(tmp_path / "cal"), "--predictions",
                     str(preds_file(tmp_path, P))], deps) == 0
    assert out.getvalue().splitlines()[-1].startswith("matches")
    partial = {m: p for m, p in P.items() if m != "m01"}  # a partial file is refused with exit 2
    assert cli.main(["calibration", "send", str(tmp_path / "cal"), "--predictions",
                     str(preds_file(tmp_path, partial))], deps) == 2
    assert "All 20 markets or none" in err.getvalue()
    assert TOKEN not in out.getvalue() + err.getvalue()


# ---- calibration honours QW_SERVER_URL, so a run against a test server never reaches production ----
def test_calibration_fetch_and_send_go_to_the_set_server(tmp_path):
    srv = FakeServer()
    srv.base = "http://127.0.0.1:9"  # a stub opener answers; nothing leaves the machine
    env = {**ENV, "QW_SERVER_URL": srv.base + "/"}
    deps = cli.Deps(out=io.StringIO(), err=io.StringIO(), opener=srv, env=env)
    assert cli.main(["calibration", "fetch", "--out", str(tmp_path / "cal")], deps) == 0
    assert cli.main(["calibration", "send", str(tmp_path / "cal"), "--predictions",
                     str(preds_file(tmp_path, P))], deps) == 0
    assert srv.requests and all(r["url"].startswith("http://127.0.0.1:9/api/") for r in srv.requests)
