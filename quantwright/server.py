# SPDX-License-Identifier: MIT
"""The QuantWright server's address, in one place. Production unless QW_SERVER_URL says otherwise (staging tests).

Only https is accepted, plus http://localhost (and 127.0.0.1) for the kit's own tests. Anything else is refused,
so a typo or a planted value can't send a token or a guess over plain http or to a look-alike scheme."""
from __future__ import annotations

import os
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
