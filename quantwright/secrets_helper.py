# SPDX-License-Identifier: MIT
"""The secrets helper: the only way a vendor key reaches qwk or a converter.

Keys come from an environment variable or the OS keychain (`keyring`). A key is never printed, logged,
written to the repo, a manifest or a prompt, and never sent to QuantWright. `qwk doctor` says
"key present", never the key. A key is held in a `Secret`, whose repr and str hide it.
"""
from __future__ import annotations

import os
import re

SERVICE = "quantwright"
ENV_NAMES = {"databento": "DATABENTO_API_KEY"}
PAID = {"databento"}  # released to the connector only after the money gate; never to a converter


class Secret:
    __slots__ = ("_v",)

    def __init__(self, v: str):
        self._v = v

    def reveal(self) -> str:
        return self._v

    def __repr__(self) -> str:
        return "Secret(***)"

    __str__ = __repr__

    def __bool__(self) -> bool:
        return bool(self._v)


def env_name(vendor: str) -> str:
    return ENV_NAMES.get(vendor, re.sub(r"[^A-Z0-9]", "_", vendor.upper()) + "_API_KEY")


def _keyring():
    import keyring
    return keyring


def get_key(vendor: str, env=None, kr=None) -> Secret | None:
    env = os.environ if env is None else env
    v = env.get(env_name(vendor))
    if v:
        return Secret(v)
    try:
        v = (kr or _keyring()).get_password(SERVICE, vendor)
    except Exception:
        v = None
    return Secret(v) if v else None


def set_key(vendor: str, value: str, kr=None) -> None:
    (kr or _keyring()).set_password(SERVICE, vendor, value)


def key_present(vendor: str, env=None, kr=None) -> bool:
    return get_key(vendor, env, kr) is not None


def redact(text: str, *keys: Secret | None) -> str:
    for k in keys:
        if k:
            text = text.replace(k.reveal(), "***")
    return text


# A literal key in a converter: an assignment of a long token to a key-like name, or a known key shape.
_LITERAL = [
    re.compile(r"""(?i)(api[_-]?key|token|secret|password|auth)\w*\s*[:=]\s*['"][A-Za-z0-9_\-\.]{16,}['"]"""),
    re.compile(r"""['"]db-[A-Za-z0-9]{20,}['"]"""),                    # Databento key shape
    re.compile(r"""(?i)bearer\s+[A-Za-z0-9_\-\.]{16,}"""),
    re.compile(r"""(?i)[?&](api[_-]?key|token|apikey)=[A-Za-z0-9_\-]{16,}"""),
]


def literal_key_hits(source: str) -> list[str]:
    hits = []
    for rx in _LITERAL:
        for m in rx.finditer(source):
            line = source.count("\n", 0, m.start()) + 1
            hits.append(f"line {line}")
    return hits
