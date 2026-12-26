# SPDX-License-Identifier: MIT
"""The forward court on the user's own numbers is reachable from `qwk`.

- `qwk court send` and `qwk fills court --send` have a real server client by default (courtintake.HttpServer), so
  `main()` never runs with court_server None.
- `qwk rule-freeze` makes the server's freeze (freeze_strategy, mode 3) and prints "Frozen" only after the server
  confirms; offline or refused, it says "A freeze needs our server's clock; nothing was frozen." and logs nothing.
- The walk: freeze (stubbed server) -> first week sent -> the state word.
Synthetic data only; the network is shut (tests/conftest.py)."""
from __future__ import annotations

import io
import json
import re
import urllib.error

import pytest
from crtk_fixtures import Server, freeze_args

from quantwright import cli, courtfreeze, courtintake, freeze
from quantwright.data import catalog

SHA = "a" * 64
KEY = "qw-test-key-0123456789"


def run(argv, **deps):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, **deps)), out.getvalue(), err.getvalue()


def send_args(fid, week="2029-W01", *extra):
    return ["court", "send", "--freeze-id", fid, "--week", week, "--net-sum", "1.5", "--k", "4", "--baseline-sum",
            "0.7", "--statement-sha256", SHA, "--licence-row", "broker_statement", *extra]


class Resp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    """Records every request; answers from `answer(req)` (bytes, or an exception to raise)."""

    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        a = self.answer(req)
        if isinstance(a, BaseException):
            raise a
        return Resp(a)


# ---------- the default client ----------

def test_main_has_a_real_court_client_not_none():
    """Red once: with Deps' default put back to None, this failed (court_server was None)."""
    assert isinstance(cli.Deps().court_server, courtintake.HttpServer)


def test_main_sends_one_week_to_the_court_route_with_the_key_and_only_the_eleven_fields(monkeypatch):
    """`qwk court send` through main() with no deps given: the default client POSTs /api/court/weeks."""
    op = Opener(lambda req: b'{"ok": true, "week": {"late": false}}' if req.get_method() == "POST"
                else b'{"state": "too_early", "line": "Clock running since 2029-01-01, no verdict yet."}')
    monkeypatch.setattr(courtintake, "_default_opener", op)
    monkeypatch.setenv(courtintake.TOKEN_ENV, KEY)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    code = cli.main(send_args("6f1d2e3c-0000-4000-8000-000000000001"))
    assert code == 0, err.getvalue()
    post, get = op.requests
    assert (post.get_method(), post.full_url) == ("POST", "https://quantwright.com/api/court/weeks")
    assert post.get_header("Authorization") == "Bearer " + KEY and post.get_header("User-agent") == "qwk"
    body = json.loads(post.data)
    assert tuple(body) == courtintake.FIELDS and body["net_sum"] == 1.5 and body["k"] == 4
    assert get.get_method() == "GET" and get.full_url.endswith("/api/court/weeks?freeze_id=6f1d2e3c-0000-4000-8000-000000000001")
    assert "stayed on this machine" in out.getvalue()
    assert "State: Clock running since 2029-01-01, no verdict yet." in out.getvalue()
    assert KEY not in out.getvalue() + err.getvalue()


def test_no_key_sends_nothing_and_says_so():
    op = Opener(lambda req: AssertionError("sent"))
    code, out, _ = run(send_args("6f1d2e3c-0000-4000-8000-000000000001"), env={}, opener=op)
    assert code == 2 and courtintake.NO_TOKEN in out and op.requests == []


def test_offline_is_unreachable_and_a_refusal_is_passed_on_in_the_servers_words():
    code, out, _ = run(send_args("f-9"), env={courtintake.TOKEN_ENV: KEY},
                       opener=Opener(lambda req: urllib.error.URLError("offline")))
    assert code == 2 and courtintake.UNREACHABLE in out
    refusal = b'{"error": "That week was already sent; the first one stands. Nothing was changed.", "reason": "duplicate"}'
    err = urllib.error.HTTPError("u", 409, "Conflict", {}, io.BytesIO(refusal))
    code, out, _ = run(send_args("f-9"), env={courtintake.TOKEN_ENV: KEY}, opener=Opener(lambda req: err))
    assert code == 2 and "the first one stands. Nothing was changed." in out and "Sent:" not in out


def test_fills_court_send_goes_through_the_default_client(tmp_path, monkeypatch):
    """`qwk fills court --send` with no court_server given: the default client POSTs each week to /api/court/weeks."""
    from pathlib import Path
    from frozen_rule import lab_args

    from quantwright import fillscourt
    statement = Path(__file__).resolve().parents[2] / "vectors/statement/fixtures/check-parsers/ibkr/flex_futures.xml"
    weeks = [{"iso_week": w, "net_sum": 1.0, "k": 2, "baseline_sum": 0.5, "missed": 0, "extra": 0, "early": 0,
              "late_fills": 0, "long_holds": 0} for w in ("2029-W01", "2029-W02")]
    monkeypatch.setattr(fillscourt, "ruleVsYou", lambda r, s: {"weeks": weeks})
    op = Opener(lambda req: b'{"ok": true}')
    code, out, err = run(["fills", "court", *lab_args(tmp_path), "--statement", str(statement),
                          "--from-week", "2029-W01", "--to-week", "2029-W02", "--send"],
                         env={courtintake.TOKEN_ENV: KEY}, opener=op)
    assert code == 0, err
    assert [(r.get_method(), r.full_url) for r in op.requests] == [("POST", "https://quantwright.com/api/court/weeks")] * 2
    assert [json.loads(r.data)["iso_week"] for r in op.requests] == ["2029-W01", "2029-W02"]


def test_a_local_copy_id_is_not_a_server_freeze(tmp_path):
    srv = Server()
    code, _, err = run(send_args("fz-0123456789ab", "2029-W01", "--lab", str(tmp_path)), court_server=srv)
    assert code == 2 and "not of a freeze on our server" in err and srv.calls == []


def test_freeze_strategy_reads_an_sse_answer_and_a_401_is_a_refusal_with_its_code():
    sc = {"status": "frozen", "freeze_id": "x"}
    sse = ("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": sc}}) + "\n\n")
    op = Opener(lambda req: sse.encode())
    srv = courtintake.HttpServer(env={courtintake.TOKEN_ENV: KEY}, opener=op)
    assert srv.freeze_strategy({"a": 1}) == sc
    req = op.requests[0]
    assert req.full_url == "https://quantwright.com/api/mcp"
    rpc = json.loads(req.data)
    assert rpc["method"] == "tools/call" and rpc["params"]["name"] == "freeze_strategy"
    assert rpc["params"]["arguments"] == {"a": 1}
    e = urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(b'{"error": "invalid_token"}'))
    out = courtintake.HttpServer(env={courtintake.TOKEN_ENV: KEY}, opener=Opener(lambda r: e)).freeze_strategy({})
    assert out == {"status": "refused", "reason": "http_401", "message": "invalid_token"}


# ---------- qwk rule-freeze: the server freeze ----------

def rule_freeze(tmp_path, srv, *extra):
    (tmp_path / ".quant").mkdir(exist_ok=True)
    return run(["rule-freeze", "--lab", str(tmp_path), *freeze_args(tmp_path), *extra], court_server=srv)


def test_frozen_is_printed_only_after_the_server_confirms_and_its_id_is_kept(tmp_path):
    srv = Server()
    code, out, err = rule_freeze(tmp_path, srv)
    assert code == 0, err
    [(name, args)] = srv.calls
    sid = next(iter(srv.freezes))
    assert out.startswith(f"Frozen {sid} on 2029-01-01 on our server")
    assert "State: Too early to say. Likely decided within 391 more trades." in out
    rec = freeze.find(sid, tmp_path)                         # found by the server's id
    assert rec["server_freeze_id"] == sid and rec["frozen_at"] == "2029-01-01"
    assert rec["freeze_id"] == args["run_args"]["kit_freeze_id"]  # the local id seeded the baseline draws
    assert rec["block_weeks"] == 4 and args["stats"]["block_weeks"] == 4 and args["stats"]["block_basis"] == "p95_hold"
    # what left the machine: the statistics and fingerprints, no trade row, no price
    assert args["run_commitment"] == "c" * 64 and args["code_sha256"] == "d" * 64 and args["unit_mode"] == "R"
    assert args["stats"]["n_bt"] >= 30 and args["stats"]["s2_bt"] > 0
    sent = json.dumps(args)
    assert "entry_price" not in sent and "2023-01-02T15" not in sent and "SIMSTOCK" in sent  # the symbol is named
    # the strategy is the user's own: its code is what is frozen, by its hash (a known rule: tests/ka/test_ka5_freeze.py)
    assert rec["rule"]["family"] == "own code" and rec["structure_hash"] == "d" * 64


@pytest.mark.parametrize("srv,code_in_line", [
    (None, None),                                            # offline: the client raises OSError
    (Server(refuse={"status": "refused", "reason": "commitment_mismatch",
                    "message": "Freeze refused: this run_commitment is not the one the study registered at create_study. Nothing was frozen."}),
     "(commitment_mismatch)"),
])
def test_offline_or_refused_nothing_is_frozen_and_the_refusal_code_is_passed_on(tmp_path, srv, code_in_line):
    """Red once: with the status check taken out, a refusal was logged and printed as "Frozen"."""
    class Offline:
        def freeze_strategy(self, args):
            raise OSError("offline")
    code, out, _ = rule_freeze(tmp_path, srv or Offline())
    assert code == 2 and out.startswith(courtfreeze.NEEDS_SERVER) and "Frozen" not in out
    assert courtfreeze.NEEDS_SERVER == "A freeze needs our server's clock; nothing was frozen."
    if code_in_line:
        assert out.rstrip().endswith(code_in_line)
    assert freeze.records(tmp_path) == []


class PasskeyServer(Server):
    """Asks for the passkey first, as the live server does: a freeze needs the id of a confirmed link."""

    def __init__(self):
        super().__init__()
        self.links, self.confirmed, self.dead, self.asked = 0, set(), {}, []

    def freeze_strategy(self, args):
        args = dict(args)
        cid = args.pop("confirmation_id", None)
        self.asked.append((cid, args))
        if cid in self.dead:
            return {"status": self.dead[cid], "reason": "human_key_used", "message": "gone"}
        if cid in self.confirmed:
            return super().freeze_strategy(args)
        if cid is None:
            self.links += 1
        n = cid or f"kc_{self.links}"
        return {"status": "pending" if cid else "pending_confirmation", "confirmation_id": n, "url": f"https://quantwright.com/confirm/{n}",
                "expires_at": "2029-01-01T10:15:00.000Z", **({} if cid else {"verdict_estimate": "A verdict would take about 40 weeks."})}


def test_the_passkey_link_is_kept_and_the_same_command_finishes_the_freeze(tmp_path):
    srv = PasskeyServer()
    code, out, _ = rule_freeze(tmp_path, srv)
    assert code == 2 and "Frozen" not in out and freeze.records(tmp_path) == []
    assert out.startswith("A verdict would take about 40 weeks.\nNothing is frozen yet: confirm with your passkey at\nhttps://quantwright.com/confirm/kc_1\n")
    assert "2029-01-01 10:15 UTC" in out
    assert rule_freeze(tmp_path, srv)[0] == 2 and srv.links == 1        # not confirmed yet: the same link, no new one
    srv.confirmed.add("kc_1")
    code, out, err = rule_freeze(tmp_path, srv)
    assert code == 0 and out.startswith("Frozen "), err
    assert [c for c, _ in srv.asked] == [None, "kc_1", "kc_1"]
    assert srv.asked[0][1] == srv.asked[2][1]                           # the freeze that was confirmed is the one that is made
    [rec] = freeze.records(tmp_path)
    assert rec["freeze_id"] == srv.asked[0][1]["run_args"]["kit_freeze_id"]
    assert list((tmp_path / ".quant" / "pending-freezes").iterdir()) == []


def test_prices_whose_weeks_must_stay_here_are_named_before_the_passkey(tmp_path, monkeypatch):
    """A customer froze a rule on a file whose source nobody had named and learned five weeks later that no week could be sent. The real
    commands from the file to the freeze; naming the source later counts without a new fingerprint."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".quant").mkdir()
    args = freeze_args(tmp_path)
    bars, trades, code = args[args.index("--bars") + 1], args[args.index("--trades") + 1], tmp_path / "rule.py"
    code.write_text("# buys every fifth session\n", encoding="utf-8")
    home = tmp_path / "home"

    def add(*extra):
        c, out, err = run(["data", "add", bars, "--recipe", "auto", "--answer", "symbol=SIMSTOCK", "--answer", "venue=TEST", *extra], home=home)
        assert c == 0, out + err
    add()
    [ds] = catalog.ids(home)
    c, out, err = run(["record", "--label", "fifth", "--trades", trades, "--bars", bars, "--capital", "10000", "--code", str(code)], home=home)
    assert c == 0, out + err
    rid = re.search(r"^(\S+): logged on your machine", out, re.M)[1]
    c, out, err = run(["commitment", "make", "--run", rid, "--dataset", ds, "--code", str(code)], home=home)
    assert c == 0, out + err
    args[args.index("--commitment") + 1] = rid
    c, out, _ = run(["rule-freeze", *args], court_server=PasskeyServer(), home=home)
    assert c == 2 and f"for {ds} (unknown) keeps" in out and courtfreeze.WEEKS_SOURCE in out and courtfreeze.WEEKS_STATEMENT not in out
    assert out.index("can't be sent to our server") < out.index("confirm with your passkey")
    assert f"for {ds} (unknown) keeps" in json.loads(run(["rule-freeze", *args, "--json"], court_server=PasskeyServer(), home=home)[1])["weeks_note"]
    add("--licence", "firstrate")
    c, out, _ = run(["rule-freeze", *args], court_server=PasskeyServer(), home=home)
    assert c == 2 and "can't be sent" not in out
    add("--licence", "yahoo")
    rec = courtfreeze.read_commitment(rid)
    said = courtfreeze.weeks_note(rec, "ma_cross", home)                # a known rule can send what was really traded
    assert "(yahoo)" in said and said.endswith(courtfreeze.WEEKS_STATEMENT)
    assert courtfreeze.weeks_note(rec, freeze.OWN, tmp_path / "elsewhere") is None


@pytest.mark.parametrize("how", ["expired", "refused"])
def test_a_link_that_is_gone_is_replaced_and_another_freeze_never_takes_it(tmp_path, how):
    srv = PasskeyServer()
    rule_freeze(tmp_path, srv)
    rule_freeze(tmp_path, srv, "--decision", "Drop it on a fail.")       # another freeze: its own link
    assert [c for c, _ in srv.asked] == [None, None]
    srv.dead["kc_1"] = how
    code, out, _ = rule_freeze(tmp_path, srv)
    assert code == 2 and "confirm/kc_3" in out
    srv.confirmed.add("kc_3")
    assert rule_freeze(tmp_path, srv)[0] == 0


def test_json_says_what_is_waited_for(tmp_path):
    code, out, _ = rule_freeze(tmp_path, PasskeyServer(), "--json")
    assert code == 2 and json.loads(out)["status"] == "pending_confirmation" and json.loads(out)["url"].endswith("kc_1")


def test_the_same_freeze_asked_for_again_keeps_its_one_record(tmp_path):
    class Same(Server):
        def freeze_strategy(self, args):
            ans = super().freeze_strategy(args)
            return ans if len(self.freezes) == 1 else {**ans, "freeze_id": next(iter(self.freezes)), "already_frozen": True}
    srv = Same()
    first, again = rule_freeze(tmp_path, srv), rule_freeze(tmp_path, srv)
    assert first[0] == again[0] == 0 and first[1] == again[1]  # the id on this machine included: it seeded what the server holds
    [rec] = freeze.records(tmp_path)
    assert rec["freeze_id"] == srv.calls[0][1]["run_args"]["kit_freeze_id"]


def test_a_rule_frozen_before_and_withdrawn_is_not_logged_as_frozen(tmp_path):
    class Withdrawn(Server):
        def freeze_strategy(self, args):
            return {**super().freeze_strategy(args), "already_frozen": True, "withdrawn_at": "2029-02-03"}
    code, out, err = rule_freeze(tmp_path, Withdrawn())
    assert code != 0 and "withdrawn on 2029-02-03" in err and freeze.records(tmp_path) == []


@pytest.mark.parametrize("refuse", [{"reason": "freeze_off", "message": "freeze_strategy is not offered yet. Nothing was frozen."},
                                    {"reason": "rpc_error", "message": "Tool freeze_strategy not found"}], ids=["switched off", "not listed"])
def test_a_server_that_takes_no_freezes_is_said_plainly(tmp_path, refuse):
    code, out, _ = rule_freeze(tmp_path, Server(refuse={"status": "refused", **refuse}))
    assert code == 2 and out.startswith("QuantWright's server doesn't take freezes yet; nothing was frozen.") and "rpc" not in out
    assert freeze.records(tmp_path) == []


def test_no_key_is_offline_too(tmp_path):
    code, out, _ = rule_freeze(tmp_path, courtintake.HttpServer(env={}))
    assert code == 2 and out.startswith(courtfreeze.NEEDS_SERVER) and courtintake.NO_TOKEN in out
    assert freeze.records(tmp_path) == []


def test_without_the_runs_inputs_nothing_is_frozen(tmp_path):
    (tmp_path / ".quant").mkdir()
    code, out, err = run(["rule-freeze", "--lab", str(tmp_path)], court_server=Server())
    assert code == 2 and err.strip() == courtfreeze.NEEDS_INPUTS and freeze.records(tmp_path) == []


def test_the_kit_names_itself_as_a_kit_with_its_version_and_a_hash_of_its_code():
    from quantwright import __version__
    e = courtfreeze.kit_build()
    assert set(e) == {"kind", "version", "code_sha256"} and e["kind"] == "kit" and e["version"] == __version__
    assert len(e["code_sha256"]) == 64 and len(set(e["code_sha256"])) > 1
    assert e == courtfreeze.kit_build()  # the same code, the same hash


def test_the_freeze_call_sends_engine_and_no_git_sha_or_image(tmp_path):
    srv = Server()
    code, _, err = rule_freeze(tmp_path, srv)
    assert code == 0, err
    args = srv.calls[0][1]
    assert args["engine"] == courtfreeze.kit_build()
    assert "engine_git_sha" not in args and "sidecar_image_digest" not in args


# ---------- the walk: freeze -> first week -> the state word ----------

def test_the_walk_freeze_then_the_first_week_then_the_state_word(tmp_path):
    srv = Server()
    code, out, err = rule_freeze(tmp_path, srv)
    assert code == 0, err
    sid = next(iter(srv.freezes))
    code, out, err = run(send_args(sid, "2029-W01"), court_server=srv)
    assert code == 0, err
    assert [c[0] for c in srv.calls] == ["freeze_strategy", "court_week"]
    state = srv.court_state(sid)
    assert state["received"] == 1 and state["state"] in ("too_early", "cant_reach")
    assert f"State: {state['line']}" in out
    assert "numbers you sent; we checked the timing and the maths" in out


# ---- the help says where the sums come from ----

def test_court_send_help_says_where_the_numbers_come_from_and_every_flag_has_help():
    import argparse
    p = cli._parser()
    sub = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction)).choices["court"]
    send = next(a for a in sub._actions if isinstance(a, argparse._SubParsersAction)).choices["send"]
    text = send.format_help()
    assert "qwk fills court" in text
    for act in send._actions:
        if act.option_strings and act.dest != "help":
            assert act.help, act.option_strings


def test_kit_rc2_the_court_client_goes_to_the_set_server():
    """courtintake's client honours QW_SERVER_URL (stub opener; nothing leaves)."""
    sc = {"status": "frozen", "freeze_id": "x"}
    op = Opener(lambda req: json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": sc}}).encode())
    srv = courtintake.HttpServer(env={courtintake.TOKEN_ENV: KEY, "QW_SERVER_URL": "http://127.0.0.1:9"}, opener=op)
    srv.freeze_strategy({})
    assert op.requests[0].full_url == "http://127.0.0.1:9/api/mcp"
