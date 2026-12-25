# SPDX-License-Identifier: MIT
"""The run commitment client: salted fingerprints of a run, made on your machine.

    run_commitment  = SHA-256(salt || H(run_manifest) || result_hash)
    data_commitment = SHA-256(salt || data_root || code_hash)

`run_manifest` = {data_root, leaves used, code_hash, env.lock hash, params, costs.toml hash, seed ids, qwk version};
`result_hash` = SHA-256 of the canonical card. The 32-byte salt is made once per study, kept in `.quant/salts/`, and
never leaves the machine unless you export it (`qwk export` puts it in the bundle, and says so); `data_root` never does. Only the two 32-byte values and the code hash may be sent, and only
through a server client (`HttpServer`; without one, `send` sends nothing). The server has one route for this:
POST /api/studies/<id>/seeds issues a seed before the run, and the run's two fingerprints are committed by the held-out
test that cites them (`run_commitment`, `data_commitment`). There is no commit-only route, so `HttpServer.register`
says so rather than pretend. The token is read by its environment variable's name only and never printed. Never over a
TradingView export. The card says "committed", never "verified" or "proof".
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .util import Refused, canonical, file_sha256, lab_dir

UNREACHABLE = "Our server is unreachable. Nothing was committed; your local results are below and are yours only."
SALT_LOST = ("The salt for this study is missing from .quant/, so the fingerprint can't be checked. "
             "Nothing was opened.")
TV_REFUSED = "No commitment over a TradingView export (TradingView's terms). Nothing was made."
BASE_URL = "https://quantwright.com"
TOKEN_ENV = "QUANTWRIGHT_API_KEY"
NO_TOKEN = f"No key found: set {TOKEN_ENV}. Nothing was sent."
REGISTERED_BY_TEST = ("The server commits a run's fingerprints when the held-out test cites them: pass `run_commitment` "
                      "and `data_commitment` (qwk commitment payload <run>) to run_held_out_test. Nothing was sent.")
PAYLOAD_FIELDS = ("run_commitment", "data_commitment", "code_hash")


def _h(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def salt(study: str, lab=None, create: bool = True) -> bytes:
    p = lab_dir(lab) / "salts" / f"{study}.salt"
    if p.exists():
        return bytes.fromhex(p.read_text(encoding="utf-8").strip())
    if not create:
        raise Refused(SALT_LOST)
    p.parent.mkdir(parents=True, exist_ok=True)
    s = secrets.token_bytes(32)
    p.write_text(s.hex() + "\n", encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass
    return s


def code_hash(files: list) -> str:
    rows = sorted((Path(f).name, file_sha256(Path(f))) for f in files)
    return hashlib.sha256(canonical(rows)).hexdigest()


def manifest(*, data_root: str, leaves: list[str], code: str, params: dict | None = None,
             env_lock: Path | None = None, costs: Path | None = None, seed_ids: list[str] | None = None) -> dict:
    return {"data_root": data_root, "leaves_used": sorted(leaves), "code_hash": code,
            "env_lock_sha256": file_sha256(Path(env_lock)) if env_lock else None, "params": params or {},
            "costs_sha256": file_sha256(Path(costs)) if costs and Path(costs).exists() else None,
            "seed_ids": sorted(seed_ids or []), "qwk_version": __version__}


def result_hash(card: dict) -> str:
    if card.get("mode") == 1 or card.get("dataset_from_tradingview_export"):
        raise Refused(TV_REFUSED)
    stable = {k: v for k, v in card.items() if k != "made_at"}  # the clock isn't the result
    return hashlib.sha256(canonical(stable)).hexdigest()


def commitments(s: bytes, man: dict, rhash: str) -> dict:
    run = _h(s + _h(canonical(man)) + bytes.fromhex(rhash)).hex()
    data = _h(s + bytes.fromhex(man["data_root"]) + bytes.fromhex(man["code_hash"])).hex()
    return {"run_commitment": run, "data_commitment": data, "code_hash": man["code_hash"]}


def make(study: str, card: dict, datasets: list[tuple[dict, dict]], code_files: list, lab=None, **kw) -> dict:
    """datasets: (bars, catalogue manifest) pairs the run read. Writes .quant/commitments/<run>.json; returns it."""
    for _, m in datasets:
        if str(m.get("licence_row", "")).startswith("tradingview") or "tradingview" in str(m.get("source", "")).lower():
            raise Refused(TV_REFUSED)
    if not datasets:
        raise Refused("A commitment needs the dataset(s) the run read (--dataset). Nothing was made.")
    from .data import catalog
    roots, leaves = [], []
    for a, m in datasets:
        root, lv = catalog.data_root(a, m["symbol"], m.get("root_extra"))
        roots.append(root)
        leaves += [f"{m['ds_id']}:{k}={v}" for k, v in sorted(lv.items())]
    data_root = roots[0] if len(roots) == 1 else hashlib.sha256("".join(sorted(roots)).encode()).hexdigest()
    man = manifest(data_root=data_root, leaves=leaves, code=code_hash(code_files), **kw)
    rh = result_hash(card)
    rec = {"study": study, "run_id": card.get("run_id"), "manifest": man, "result_hash": rh,
           **commitments(salt(study, lab), man, rh)}
    out = lab_dir(lab) / "commitments" / f"{card.get('run_id') or 'run'}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    # The card the result hash was taken over, as it was, for `qwk export` (a card rebuilt later can differ,
    # e.g. once more versions are logged in the study)
    out.with_suffix(".card.json").write_text(json.dumps(card, indent=1) + "\n", encoding="utf-8")
    return rec


def check(rec: dict, study: str, card: dict, datasets: list[tuple[dict, dict]], code_files: list, lab=None,
          **kw) -> list[str]:
    """Recompute against today's files: [] when the same, else what differs (a data leaf month is named)."""
    s = salt(study, lab, create=False)
    from .data import catalog
    leaves = []
    roots = []
    for a, m in datasets:
        root, lv = catalog.data_root(a, m["symbol"], m.get("root_extra"))
        roots.append(root)
        leaves += [f"{m['ds_id']}:{k}={v}" for k, v in sorted(lv.items())]
    data_root = roots[0] if len(roots) == 1 else hashlib.sha256("".join(sorted(roots)).encode()).hexdigest()
    man = manifest(data_root=data_root, leaves=leaves, code=code_hash(code_files), **kw)
    diffs = []
    old = rec["manifest"]
    if man["data_root"] != old["data_root"]:
        was = {x.split("=")[0]: x for x in old["leaves_used"]}
        now = {x.split("=")[0]: x for x in man["leaves_used"]}
        months = sorted(k.split(":", 1)[1] for k in set(was) | set(now) if was.get(k) != now.get(k))
        diffs.append("data: leaf month(s) " + ", ".join(months) + " differ")
    for k in ("code_hash", "env_lock_sha256", "params", "costs_sha256", "seed_ids"):
        if man[k] != old.get(k):
            diffs.append(f"{k.replace('_sha256', '')} differs")
    if result_hash(card) != rec["result_hash"]:
        diffs.append("the result differs")
    if not diffs and commitments(s, man, rec["result_hash"]) != {k: rec[k] for k in PAYLOAD_FIELDS}:
        diffs.append("the salt differs from the one these values were made with")
    return diffs


def payload(rec: dict) -> dict:
    """Exactly what may leave the machine: two 32-byte values and the code hash. Never the salt or data_root."""
    return {k: rec[k] for k in PAYLOAD_FIELDS}


def send(rec: dict, server=None) -> str:
    if server is None:
        return UNREACHABLE
    try:
        server.register(payload(rec))
    except OSError:
        return UNREACHABLE
    return "Committed: the two fingerprints were sent; your data and salt stayed on this machine."


class HttpServer:
    """The server client: the one route that exists, seeds. Tests pass an `opener` that stubs the HTTP."""

    def __init__(self, base: str | None = None, env=None, opener=None):
        self.env = os.environ if env is None else env
        from .server import server_base  # QW_SERVER_URL, else production (BASE_URL)
        self.base = (base or server_base(self.env)).rstrip("/")
        self.opener = opener or urllib.request.urlopen

    def _token(self) -> str:
        t = self.env.get(TOKEN_ENV)
        if not t:
            raise Refused(NO_TOKEN)
        return t

    def issue_seed(self, study_id: str) -> dict:
        """POST /api/studies/<id>/seeds: a server-issued seed for one random check (single-use, kept hashed there)."""
        if not study_id or "/" in study_id:
            raise Refused("A study id is needed. Nothing was sent.")
        req = urllib.request.Request(f"{self.base}/api/studies/{study_id}/seeds", data=b"{}", method="POST", headers={
            "Authorization": "Bearer " + self._token(), "Content-Type": "application/json",
            "User-Agent": "qwk"})  # the server refuses Python-urllib's own agent
        try:
            with self.opener(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # a refusal has a body that says why
            try:
                return json.loads(e.read().decode("utf-8"))
            except (ValueError, OSError):
                raise OSError(f"HTTP {e.code}") from None

    def register(self, payload: dict) -> None:
        raise Refused(REGISTERED_BY_TEST)
