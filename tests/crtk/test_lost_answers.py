# SPDX-License-Identifier: MIT
"""A request that was sent but whose answer never came whole: no command says that nothing happened, and none ends in a traceback.

A real server breaks its answer in each way, so that urllib raises what it raises for a user."""
import io
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from quantwright import calibration, cli, commitment, courtintake, seal, verify
from quantwright.server import NoAnswer, ask
from quantwright.util import Refused

BODY = courtintake.make_body("f-1", "2029-W01", 1.5, 4, 0.5, "a" * 64)
ENV = {commitment.TOKEN_ENV: "qw_test"}
ANSWERS = {
    "late": None,
    "hangs up": b"",
    "cut off": b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{\"ok\"",
    "cut off in a chunk": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n64\r\n{\"ok\"",
    "cut-off 502": b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 100\r\n\r\n<html>",
    "502 page": b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 6\r\n\r\n<html>",
    "a page": b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n<html>",
    "a list": b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]",
    "not HTTP": b"hello\r\n\r\n",
}


@pytest.fixture
def broken(request):
    """The address of a server that reads one request, answers with these bytes and hangs up; with None it lets the reader wait."""
    done, s = threading.Event(), socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            with c:
                got = b""
                while b"\r\n\r\n" not in got:
                    got += c.recv(65536)
                head, _, body = got.partition(b"\r\n\r\n")
                size = next((int(ln.split(b":")[1]) for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length:")), 0)
                while len(body) < size:
                    body += c.recv(65536)
                if request.param is None:
                    done.wait(5)
                else:
                    c.sendall(request.param)

    threading.Thread(target=serve, daemon=True).start()
    yield f"http://127.0.0.1:{s.getsockname()[1]}"
    done.set()
    s.close()


def opener(req, timeout):
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=0.5)


every_way = pytest.mark.parametrize("broken", list(ANSWERS.values()), ids=list(ANSWERS), indirect=True)


@every_way
def test_every_request_that_changes_something_raises_no_answer(broken):
    court = courtintake.HttpServer(base=broken, env=ENV, opener=opener)
    sealed = seal.HttpSealServer(base=broken, env=ENV, opener=opener)
    for call in (lambda: commitment.HttpServer(base=broken, env=ENV, opener=opener).issue_seed("S1"),
                 lambda: sealed.deposit("S1", "a" * 64, "b" * 64), lambda: sealed.open("S1", "b" * 64, "c" * 64),
                 lambda: court.court_week(BODY), lambda: court.freeze_strategy({})):
        with pytest.raises(NoAnswer):
            call()


@every_way
def test_the_seed_and_the_weekly_numbers_say_so(broken):
    court = courtintake.HttpServer(base=broken, env=ENV, opener=opener)
    assert courtintake.send(BODY, ["broker_statement"], ["ibkr"], court) == courtintake.NO_ANSWER
    out = io.StringIO()
    deps = cli.Deps(env=ENV, out=out, commitment_server=commitment.HttpServer(base=broken, env=ENV, opener=opener))
    assert cli.main(["commitment", "seed", "S1"], deps) == 2
    assert out.getvalue().strip() == commitment.NO_ANSWER_SEED


@pytest.mark.parametrize("broken", [v for k, v in ANSWERS.items() if k != "a list"], ids=[k for k in ANSWERS if k != "a list"], indirect=True)
def test_the_calibration_and_a_plain_read_end_in_words(broken):
    with pytest.raises(Refused, match="Send the same file again"):
        calibration._json(calibration._request(broken, lambda r, timeout: opener(r, timeout), ENV, {}, calibration._send_failed,
                                               calibration._send_unanswered), calibration._send_unanswered)
    with pytest.raises(Refused):
        verify._get_json(broken, opener)


def failing(error):
    def fail(req, timeout):
        raise error
    return fail


@pytest.mark.parametrize("fail", [
    lambda req, timeout: opener(urllib.request.Request("http://127.0.0.1:1/"), timeout),  # nobody listens there
    failing(urllib.error.URLError(TimeoutError("timed out"))),  # while connecting
    failing(urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b"<html>"))),  # refused on the way
], ids=["refused", "no connection", "404 page"])
def test_what_was_not_taken_is_not_no_answer(fail):
    with pytest.raises(OSError) as e:
        ask(fail, urllib.request.Request("http://127.0.0.1:1/"), 1)
    assert not isinstance(e.value, NoAnswer)
    assert courtintake.send(BODY, ["broker_statement"], ["ibkr"], courtintake.HttpServer(env=ENV, opener=fail)) == courtintake.UNREACHABLE


def test_a_refusal_keeps_its_words():
    why = urllib.error.HTTPError("u", 409, "Conflict", {}, io.BytesIO(json.dumps({"error": "held"}).encode()))
    assert ask(failing(why), urllib.request.Request("http://127.0.0.1:1/"), 1) == (409, {"error": "held"})
