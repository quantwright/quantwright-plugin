# SPDX-License-Identifier: MIT
"""Every body qwk sends to our server, captured at the HTTP stub, carries only allowlisted fields.

Four senders, each driven through its own client: the run commitment (`commitment.send`), the seal (deposit at
`qwk data fetch --seal`, open at `qwk unseal`), the weekly court (`qwk court send`) and the calibration predictions
(`qwk calibration send`). The planted twins add a `trades` field to each and the capture must name it."""
from __future__ import annotations

import io
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
for d in ("atkit", "kseal", "kc", "d29"):
    if str(TESTS / d) not in sys.path:
        sys.path.insert(0, str(TESTS / d))

import test_atkit_kit as at  # noqa: E402
import test_kc_calibration as kc  # noqa: E402
import test_kseal_seal as ks  # noqa: E402

from quantwright import calibration as cal  # noqa: E402
from quantwright import commitment, courtintake, seal  # noqa: E402
from quantwright.util import Refused  # noqa: E402

# route -> the fields that may leave, and for a list field the fields of each item
ALLOW = {
    "commitment": ({"run_commitment", "data_commitment", "code_hash"}, {}),
    seal.SEAL_ROUTE: ({"study_id", "key", "data_commitment", "code_hash"}, {}),
    seal.OPEN_ROUTE: ({"study_id", "data_commitment", "code_hash"}, {}),
    "/api/court/weeks": (set(courtintake.FIELDS), {}),
    "/api/calibration/sets/cal-1/predictions": ({"set_id", "predictions"}, {"predictions": {"market_id", "p"}}),
}


def egress_errors(sent: list[tuple[str, dict]]) -> list[str]:
    errs = []
    for route, body in sent:
        if route not in ALLOW:
            errs.append(f"{route}: not an allowlisted route")
            continue
        top, items = ALLOW[route]
        errs += [f"{route}: {k}" for k in sorted(set(body) - top)]
        for k, allowed in items.items():
            for item in body.get(k) or []:
                errs += [f"{route}: {k}[].{x}" for x in sorted(set(item) - allowed)]
    return errs


# ---------- the four senders, each returning what reached the server ----------

def commitment_sent(tmp_path) -> list[tuple[str, dict]]:
    rec = at._run_with_code(tmp_path, at.PINE_SRC)
    got = []

    class Reg:
        def register(self, payload):
            got.append(("commitment", json.loads(json.dumps(payload))))
    commitment.send(rec, Reg())
    return got


def seal_sent(tmp_path) -> list[tuple[str, dict]]:
    """No assertion on the outcome: a planted body may be refused by the stub, and what was sent still counts."""
    r = ks.Rig(tmp_path)
    if r.sealed_fetch()[0] == 0:
        r.server.passkey_confirm("S1")
        r.run(["unseal", "S1"])
    return [(q["path"], q["body"]) for q in r.server.requests]


class _Capture:
    def __init__(self, answer: dict):
        self.answer, self.requests = answer, []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        return io.BytesIO(json.dumps(self.answer).encode())


def court_sent() -> list[tuple[str, dict]]:
    op = _Capture({"ok": True})
    body = courtintake.make_body("fz_1", "2029-W01", 1.5, 3, 0.5, "a" * 64, missed=1)
    srv = courtintake.HttpServer(env={courtintake.TOKEN_ENV: "qw-test"}, opener=op)
    assert courtintake.was_sent(courtintake.send(body, ["broker_statement"], server=srv))
    return [(urllib.parse.urlsplit(q.full_url).path, json.loads(q.data)) for q in op.requests]


def calibration_sent(tmp_path) -> list[tuple[str, dict]]:
    srv = kc.FakeServer()
    d = kc.fetched(tmp_path, srv)
    srv.requests.clear()
    code, _ = cal.send(d, kc.preds_file(tmp_path, kc.P), opener=srv, env=kc.ENV)
    assert code == 0
    return [(q["url"][len(kc.BASE_URL):], q["body"]) for q in srv.requests if q["body"] is not None]


def test_every_outbound_body_carries_only_allowlisted_fields(tmp_path):
    for d in ("c", "s", "k"):
        (tmp_path / d).mkdir()
    sent = (commitment_sent(tmp_path / "c") + seal_sent(tmp_path / "s") + court_sent()
            + calibration_sent(tmp_path / "k"))
    assert {r for r, _ in sent} == set(ALLOW)  # each sender was reached, the seal twice (deposit and open)
    assert egress_errors(sent) == []


# ---------- must fail: a sender that adds a `trades` field ----------

TRADES = [{"entry_ts": "2024-01-02T15:00:00", "entry_price": 100.0, "exit_price": 101.0}]


def test_must_fail_a_commitment_that_adds_trades(tmp_path, monkeypatch):
    real = commitment.payload
    monkeypatch.setattr(commitment, "payload", lambda rec: dict(real(rec), trades=TRADES))
    assert egress_errors(commitment_sent(tmp_path)) == ["commitment: trades"]


def test_must_fail_a_seal_deposit_that_adds_trades(tmp_path, monkeypatch):
    real = seal.HttpSealServer._post
    monkeypatch.setattr(seal.HttpSealServer, "_post", lambda self, path, body: real(self, path, dict(body, trades=TRADES))
                        if path == seal.SEAL_ROUTE else real(self, path, body))
    errs = egress_errors(seal_sent(tmp_path))
    assert errs == [f"{seal.SEAL_ROUTE}: trades"]


def test_must_fail_a_court_week_that_adds_trades(monkeypatch):
    """The licence filter judges every field the body carries, so an unknown
    `trades` is refused before anything is sent; with that filter gone too, the capture still names it."""
    monkeypatch.setattr(courtintake, "check_body", lambda body: dict(body, trades=TRADES))
    with pytest.raises(Refused, match="licence row"):
        court_sent()
    monkeypatch.setattr(courtintake, "check_sources", lambda *a, **k: None)
    assert egress_errors(court_sent()) == ["/api/court/weeks: trades"]


def test_must_fail_calibration_predictions_that_add_trades(tmp_path, monkeypatch):
    real = cal.body
    monkeypatch.setattr(cal, "body", lambda *a: dict(real(*a), trades=TRADES))
    assert egress_errors(calibration_sent(tmp_path)) == ["/api/calibration/sets/cal-1/predictions: trades"]


@pytest.mark.parametrize("route,body,expect", [
    ("/api/court/weeks", {"freeze_id": "x", "net_sum": 1.0, "trades": []}, ["/api/court/weeks: trades"]),
    ("/api/calibration/sets/cal-1/predictions", {"set_id": "cal-1", "predictions": [{"market_id": "m1", "p": 0.5,
                                                                                      "bars": [1]}]},
     ["/api/calibration/sets/cal-1/predictions: predictions[].bars"]),
    ("/api/kit/trades", {"trades": []}, ["/api/kit/trades: not an allowlisted route"]),
])
def test_the_capture_names_an_extra_field_an_item_field_and_an_unknown_route(route, body, expect):
    assert egress_errors([(route, body)]) == expect
