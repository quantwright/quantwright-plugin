# SPDX-License-Identifier: MIT
"""Shared bits for the tests in this folder: paths for the sibling test helpers, and a network trap.

Nothing here reaches a network. `NetTrap` replaces `urllib.request.urlopen` and any raw socket connect, and records
what each request would have carried, so a test can say "no request carried X".
"""
from __future__ import annotations

import json
import socket
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in ("tests/k2", "tests/k4", "tests/k4b", "tests/k5", "pine", "lens/reference", "lens/tools", "tests"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))


class _Resp:
    status = 200

    def __init__(self, body: dict):
        self._b = json.dumps(body).encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class NetTrap:
    """Records every urllib request and refuses every raw socket connection. `.text` is everything that was sent."""

    def __init__(self, monkeypatch, answer: dict | None = None):
        import urllib.request
        self.requests: list[dict] = []
        self.answer = answer if answer is not None else {"status": "issued", "seed_id": "seed_x"}

        def urlopen(req, timeout=None, **kw):
            if isinstance(req, str):
                url, hdrs, data, method = req, {}, b"", "GET"
            else:
                url, hdrs, data, method = req.full_url, dict(req.header_items()), req.data or b"", req.get_method()
            self.requests.append({"url": url, "headers": hdrs, "data": data, "method": method})
            return _Resp(self.answer)

        def refuse(*a, **k):
            raise AssertionError("a raw network connection was attempted")

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(socket, "create_connection", refuse)
        monkeypatch.setattr(socket.socket, "connect", refuse)

    @property
    def text(self) -> str:
        parts = []
        for r in self.requests:
            parts += [r["url"], json.dumps(r["headers"], sort_keys=True), r["data"].decode("utf-8", "replace")]
        return "\n".join(parts)
