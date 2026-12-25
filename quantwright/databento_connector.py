# SPDX-License-Identifier: MIT
"""The Databento connector. It costs money, so every download is quoted and approved first.

`metadata.get_cost` runs before any `get_range`. Nothing downloads without (1) `--max-cost` at or above
the quote and (2) a server-signed approval of that exact quote from the passkey page (moneygate.py).
`--max-cost` alone is never enough: an agent can type a flag. The key comes only from the
secrets helper and never reaches output, logs or the manifest. Continuous symbols are labelled unadjusted.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from . import moneygate
from .secrets_helper import Secret, get_key, redact
from .util import Refused, file_sha256, iso, qwk_home, utcnow

VENDOR = "databento"
HOSTS = ("hist.databento.com", "live.databento.com", "databento.com")


def _real_client(key: Secret):
    try:
        import databento as db  # optional extra `quantwright[data]`
    except ImportError:
        raise Refused("The Databento connector needs `pip install \"quantwright[data]\"`. Nothing was downloaded.")
    return db.Historical(key.reveal())


def _money(s: str) -> Decimal:
    try:
        d = Decimal(str(s))
    except InvalidOperation:
        raise Refused(f"--max-cost {s!r} isn't an amount in dollars. Nothing was downloaded.")
    if d < 0:
        raise Refused("--max-cost can't be negative. Nothing was downloaded.")
    return d


def get(request: dict, *, max_cost: str | None, approval: str | None, gate: moneygate.Gate,
        client_factory: Callable[[Secret], object] = _real_client, env=None, kr=None,
        home: Path | None = None, download: Callable[[object, Decimal], str] | None = None,
        quote_fn: Callable[[object], Decimal] | None = None) -> str:
    """Quote, then (with an approval) download. Returns the text to print; raises Refused otherwise."""
    home = home or qwk_home()
    key = get_key(VENDOR, env, kr)
    if key is None:
        raise Refused("No Databento key found. Set DATABENTO_API_KEY or run `qwk data connect databento`. "
                      "Nothing was downloaded.")
    try:
        client = client_factory(key)
        # A sealed fetch quotes each of its two requests; quote_fn returns the SUM
        cost = Decimal(str(quote_fn(client) if quote_fn else client.metadata.get_cost(**request))).quantize(Decimal("0.01"))
    except Refused:
        raise
    except Exception as e:  # the vendor's reason, never the key
        raise Refused(f"Databento said: {redact(str(e), key)}. Nothing was added; partial files were removed.")

    if approval is None:
        if max_cost is None or _money(max_cost) < cost:
            raise Refused(f"This download costs ${cost} (Databento's quote). Nothing was downloaded. "
                          f"Re-run with --max-cost <{cost} or more> to confirm.")
        quote = moneygate.make_quote(VENDOR, request, cost)
        quote["max_cost_usd"] = str(_money(max_cost))
        cid, link = gate.open(quote)
        return (f"This download costs ${cost} (Databento's quote). Nothing was downloaded yet.\n"
                f"{moneygate.HONEST_LINE} Open this link and confirm with your passkey:\n{link}\n"
                f"Then run the same command with --approval {cid}.")

    quote = gate.saved_quote(approval)
    if quote.get("vendor") != VENDOR or quote.get("request") != request:
        raise Refused("This approval is for a different download. Nothing was downloaded.")
    if cost > Decimal(quote["cost_usd"]):
        raise Refused(f"Databento's price changed from ${quote['cost_usd']} to ${cost}. Nothing was downloaded. "
                      "Ask for a new quote.")
    gate.require_approval(approval, quote)
    if download is not None:  # a sealed fetch writes its own two halves (seal.py)
        try:
            return download(client, cost)
        except Refused:
            raise
        except Exception as e:
            raise Refused(f"Databento said: {redact(str(e), key)}. Nothing was added; partial files were removed.")

    raw = home / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(dir=home))
    try:
        part = tmpdir / "download.dbn.zst"
        store = client.timeseries.get_range(**request)
        store.to_file(str(part))
        digest = file_sha256(part)
        dest = raw / digest
        if not dest.exists():
            shutil.move(str(part), dest)
    except Refused:
        raise
    except Exception as e:
        raise Refused(f"Databento said: {redact(str(e), key)}. Nothing was added; partial files were removed.")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    fetches = home / "fetches"
    fetches.mkdir(parents=True, exist_ok=True)
    unadjusted = any(".c." in s or ".v." in s or ".n." in s for s in request.get("symbols", []))
    (fetches / f"{approval}.json").write_text(json.dumps({
        "vendor": VENDOR, "request": request, "cost_usd": str(cost), "raw_sha256": digest,
        "fetched_at": iso(utcnow()), "continuous_unadjusted": unadjusted}, indent=1), encoding="utf-8")
    label = " Continuous symbols are unadjusted." if unadjusted else ""
    return f"Downloaded into raw/{digest[:12]} (${cost}).{label} Next: `qwk data add` with the Databento recipe."
