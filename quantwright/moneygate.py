# SPDX-License-Identifier: MIT
"""The money gate.

`qwk` never asks for a yes on the terminal, stdin or `/dev/tty`: anything typed there can be typed by an
agent through `script`, `expect`, a pty or tmux. Instead:

1. `qwk` builds a quote (what would be downloaded, and the vendor's price) and asks our server for a
   confirmation, sending only the quote's SHA-256.
2. It prints the human-key link `/confirm/<id>#<quote>`. The fragment (the quote itself) never reaches
   our server; the page hashes it, shows it, and binds the passkey challenge to that hash.
3. After the user's passkey, the server signs an approval for that hash. `qwk` downloads only with a
   valid server signature over the exact quote it saved, once, before it expires.

The agent can't approve spend through `qwk`. The keychain still holds paid keys, but it is not described
as agent-proof: an agent with the user's shell can read what the user can. The one cap an agent can't
move is the monthly limit set in Databento's own portal, which `qwk doctor` asks for.

The server half (after alpha) does not exist yet: no signing key is pinned, so the shipped gate
refuses every paid download until one is. Tests pass a stub signer's key in code; nothing reads a key
from the environment or a file, because an agent could plant its own there.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import secrets as _secrets
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from .util import Refused, canonical, in_homes, iso, parse_iso, qwk_home, sha256_hex, utcnow

CONFIRM_BASE = "https://quantwright.com/confirm/"
APPROVAL_DOMAIN = b"qw-money-approval-v1\n"
# Ed25519 public keys of the server's approval signer, hex. Empty until L5 ships the signer.
PINNED_APPROVAL_KEYS: tuple[str, ...] = ()

HONEST_LINE = "The agent can't approve spend through qwk."


def make_quote(vendor: str, request: dict, cost_usd: Decimal | str, now: dt.datetime | None = None) -> dict:
    return {
        "v": 1,
        "vendor": vendor,
        "request": request,
        "cost_usd": str(Decimal(str(cost_usd)).quantize(Decimal("0.01"))),
        "quoted_at": iso(now or utcnow()),
        "nonce": _secrets.token_hex(16),
    }


def quote_hash(quote: dict) -> str:
    return sha256_hex(canonical(quote))


def quote_fragment(quote: dict) -> str:
    return base64.urlsafe_b64encode(canonical(quote)).decode("ascii").rstrip("=")


def quote_from_fragment(fragment: str) -> dict:
    pad = "=" * (-len(fragment) % 4)
    return json.loads(base64.urlsafe_b64decode(fragment + pad))


def confirm_link(confirmation_id: str, quote: dict, base: str = CONFIRM_BASE) -> str:
    return f"{base}{confirmation_id}#{quote_fragment(quote)}"


def approval_message(confirmation_id: str, qhash: str, expires_at: str) -> bytes:
    return APPROVAL_DOMAIN + f"{confirmation_id}\n{qhash}\n{expires_at}".encode("ascii")


class ApprovalServer(Protocol):
    def create_confirmation(self, quote_hash: str) -> dict: ...   # -> {confirmation_id, expires_at}
    def fetch_approval(self, confirmation_id: str) -> dict: ...   # -> {status: pending} | approval


@dataclass
class Gate:
    server: ApprovalServer | None
    verify_keys: tuple[str, ...] = PINNED_APPROVAL_KEYS
    home: Path | None = None

    @property
    def _dir(self) -> Path:
        d = (self.home or qwk_home()) / "quotes"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _ready(self) -> None:
        if not self.verify_keys or self.server is None:
            raise Refused("Paid downloads need your approval on the QuantWright confirm page, which isn't "
                          "available yet. Nothing was downloaded.")

    def open(self, quote: dict, base: str = CONFIRM_BASE) -> tuple[str, str]:
        """Register the quote's hash and save the quote. Returns (confirmation_id, link)."""
        self._ready()
        res = self.server.create_confirmation(quote_hash(quote))
        cid = str(res["confirmation_id"])
        if not cid.replace("-", "").isalnum():
            raise Refused("The server returned a malformed confirmation id. Nothing was downloaded.")
        (self._dir / f"{cid}.json").write_text(json.dumps({"quote": quote, "expires_at": res.get("expires_at")}),
                                              encoding="utf-8")
        return cid, confirm_link(cid, quote, base)

    def saved_quote(self, cid: str) -> dict:
        if not cid.replace("-", "").isalnum():
            raise Refused(f"No quote {cid!r} on this machine. Nothing was downloaded.")
        p = in_homes("quotes", f"{cid}.json", home=self.home)
        if not p.exists():
            raise Refused(f"No quote {cid} on this machine. Ask for a new quote. Nothing was downloaded.")
        return json.loads(p.read_text(encoding="utf-8"))["quote"]

    def require_approval(self, cid: str, quote: dict, now: dt.datetime | None = None) -> dict:
        """Raise unless the server has signed an approval for this exact quote. Marks it used."""
        self._ready()
        used = in_homes("quotes", f"{cid}.used", home=self.home)
        if used.exists():
            raise Refused(f"This approval was already used on {used.read_text(encoding='utf-8').strip()}. "
                          "Nothing new was downloaded. Ask for a new quote.")
        res = self.server.fetch_approval(cid)
        if res.get("status") == "pending":
            raise Refused(f"Waiting for you to confirm at the link qwk printed for {cid}. Nothing was downloaded.")
        check_approval(res, cid, quote, self.verify_keys, now)
        (self._dir / f"{cid}.used").write_text(iso(now or utcnow()), encoding="utf-8")
        return res


def check_approval(appr: dict, cid: str, quote: dict, verify_keys: tuple[str, ...],
                   now: dt.datetime | None = None) -> None:
    now = now or utcnow()
    qh = quote_hash(quote)
    if appr.get("confirmation_id") != cid:
        raise Refused("This approval is for a different confirmation. Nothing was downloaded.")
    if appr.get("quote_hash") != qh:
        raise Refused("This approval is for a different quote. Nothing was downloaded.")
    try:
        exp = parse_iso(str(appr["expires_at"]))
        sig = base64.b64decode(appr["signature"])
    except Exception:
        raise Refused("The approval is malformed. Nothing was downloaded.")
    msg = approval_message(cid, qh, str(appr["expires_at"]))
    for k in verify_keys:
        try:
            VerifyKey(bytes.fromhex(k)).verify(msg, sig)
            break
        except (BadSignatureError, ValueError):
            continue
    else:
        raise Refused("The approval's signature isn't from QuantWright's server. Nothing was downloaded.")
    if now > exp:
        raise Refused(f"This approval expired at {iso(exp)}. Nothing was downloaded. Ask for a new quote.")
