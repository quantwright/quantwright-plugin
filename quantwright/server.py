# SPDX-License-Identifier: MIT
"""The QuantWright server's address, in one place. Production unless QW_SERVER_URL says otherwise (staging tests).

Only https is accepted, plus http://localhost (and 127.0.0.1) for the kit's own tests. Anything else is refused,
so a typo or a planted value can't send a token or a guess over plain http or to a look-alike scheme."""
from __future__ import annotations

import http.client
import json
import os
import urllib.error
from urllib.parse import urlsplit

from .util import Refused

ENV = "QW_SERVER_URL"
DEFAULT = "https://quantwright.com"


def server_base(env=None) -> str:
    """The server's base URL with no trailing slash. Raises Refused on a value that isn't https (or local http)."""
    env = os.environ if env is None else env
    raw = (env.get(ENV) or "").strip()
    if not raw:
        return DEFAULT
    u = urlsplit(raw)
    local_http = u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")
    if not (u.hostname and (u.scheme == "https" or local_http)) or u.username or u.password or u.query or u.fragment:
        raise Refused(f"{ENV} must be an https address (or http://localhost for tests), with no login or query. "
                      "Nothing was sent.")
    return raw.rstrip("/")


class NoAnswer(OSError):
    """Our server got the request, but its answer was late, cut off or unreadable: what was asked for may have been done."""


def ask(opener, req, timeout: int, read=json.loads) -> tuple[int, dict]:
    """(HTTP status, the answer's object) of one request that changes something on our server; a refusal has an object too.

    Raises NoAnswer once the request was sent, and any other OSError when it wasn't: urllib raises URLError for what goes wrong while
    it connects or sends, and everything after that comes bare, partly as http.client's own errors, which aren't OSErrors."""
    status = 200
    try:
        try:
            with opener(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:  # a refusal has a body that says why
            status, raw = e.code, e.read()
        out = read(raw.decode("utf-8"))
        if not isinstance(out, dict):
            raise ValueError("not an object")
        return status, out
    except urllib.error.URLError:
        raise
    except (OSError, ValueError, http.client.HTTPException) as e:
        if 400 <= status < 500:  # refused, by our server or by something on the way to it: nothing was done
            raise OSError(f"HTTP {status}") from None
        raise NoAnswer(f"HTTP {status}" if status != 200 else f"no readable answer ({type(e).__name__})") from None
