# SPDX-License-Identifier: MIT
"""`qwk export <run|study> --out bundle.zip`: the bundle a third party
checks with `qwk verify bundle.zip --data <their copy>`.

The same run (or study) exported twice gives the same bytes: members in name order, one fixed zip date, JSON with
sorted keys, and nothing read from the clock. A bundle (`qw-bundle-1`, the `runs` shape) holds:
  - `bundle.json`: {"schema", "study", "salt", "datasets": [provenance], "runs": [{"run_id", "record", "datasets",
    "trades"}]}. `record` is the run's commitment record (its manifest carries the data leaves' hashes, the
    code hash, env.lock's hash when the run had one, and costs.toml's). Each dataset is named with its provenance
    (source, licence row, attribution), never its prices;
  - `runs/<run_id>/card.json`, the card the result hash was taken over; `runs/<run_id>/code/<file>`, the code;
    `runs/<run_id>/costs.toml` when the lab's file still has the recorded hash;
  - `runs/<run_id>/trades.<ext>`, the trade list, only when every dataset's licence row allows redistribution
    (`redistribution = "yes"`). Otherwise only its SHA-256 is in `bundle.json` (licences.toml, DATA-NOTICE.md);
    `owner` in it says how many tries the study counts, the server's last grade if the log has one, and that whoever runs it
    again should give that number as planned variants;
  - `log.json`: the study's lines from the lab's log (their local paths and line salts left out) and its counts,
    all self-reported;
  - `manifest.json`: the SHA-256 of every other member.
env.lock itself is never bundled (it can name private package indexes); its hash is in the record. The study's salt
is bundled so the record's two commitments can be recomputed; the salt never leaves the machine unless you
export it, and `qwk export` says so. Where a dataset's licence doesn't allow redistribution the card's equity and
drawdown series are replaced by their SHA-256 (`series_sha256` in bundle.json; `qwk verify` compares them).

Nothing here makes a request or calls a model. A run is exported only once `qwk commitment make` has fingerprinted it.
"""
from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

from . import card as card_mod
from . import commitment, records
from .verify import strip_series
from .data import catalog, licences
from .lab import graph
from .util import Refused, file_sha256, lab_dir, parse_iso, sha256_hex

SCHEMA = "qw-bundle-1"
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
DATASET_FIELDS = ("ds_id", "symbol", "bar", "source", "licence_row", "version", "root_extra")


def _nothing(text: str) -> Refused:
    return Refused(text + " Nothing was written.")


# A run logged from a QuantWright server run has no trade list here; say what export bundles.
BUNDLES = "qwk export bundles runs made on this machine (qwk record --trades --bars, then qwk commitment make --dataset)."


def _server_run(rid: str) -> Refused:
    return _nothing(f"Run {rid} has no trade list here. {card_mod.SERVER_RUN} {BUNDLES}")


def _json(obj) -> bytes:
    return (json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def _is_run(target: str) -> bool:
    return target == "latest" or target.startswith("run-")


def _commitment(run_id: str, lab) -> dict | None:
    p = lab_dir(lab) / "commitments" / f"{run_id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _card(ev: dict, rec: dict, lab) -> dict:
    """The card the record's result hash was taken over: the one `commitment make` kept, else rebuilt as of the
    run's own time and accepted only when its result hash is the record's."""
    p = lab_dir(lab) / "commitments" / f"{ev['run_id']}.card.json"
    if p.exists():
        cd = json.loads(p.read_text(encoding="utf-8"))
    else:
        cd = card_mod.from_record(ev["run_id"], lab=lab, now=parse_iso(ev["at"]))
    if commitment.result_hash(cd) != rec.get("result_hash"):
        raise _nothing(f"The card of {ev['run_id']} can't be had as it was when it was fingerprinted (the study or the "
                       "kit changed since). Run `qwk commitment make` for it again, then export.")
    return cd


def _datasets(rec: dict, home) -> list[dict]:
    """Each dataset the record read, at the catalogue version whose leaves are the record's, with its provenance."""
    want: dict[str, set] = {}
    for x in rec["manifest"].get("leaves_used", []):
        ds, _, rest = x.partition(":")
        want.setdefault(ds, set()).add(rest)
    out = []
    for ds in sorted(want):
        m = next((v for v in catalog.versions(ds, home)
                  if {f"{k}={h}" for k, h in (v.get("leaves") or {}).items()} == want[ds]), None)
        if m is None:
            raise _nothing(f"Dataset {ds} isn't in this machine's catalogue at the version {rec.get('run_id')} read.")
        row = licences.row(m.get("licence_row"))
        if str(m.get("licence_row", "")).startswith("tradingview"):
            raise _nothing("No bundle over a TradingView export (TradingView's terms).")
        d = {k: m.get(k) for k in DATASET_FIELDS}
        d.update(attribution=row.get("attribution"), redistribution=row.get("redistribution"))
        out.append(d)
    return out


def _run_members(ev: dict, rec: dict, code: list, lab, home) -> tuple[dict, list[dict], dict[str, bytes]]:
    rid = ev["run_id"]
    names = [Path(c).name for c in code]
    if len(set(names)) != len(names):
        raise _nothing("Two code files share a name; the bundle keeps files by name.")
    if not code or commitment.code_hash(code) != rec["manifest"].get("code_hash"):
        raise _nothing(f"The --code files given aren't the code {rid} was fingerprinted with (its code hash "
                       "differs).")
    ds = _datasets(rec, home)
    base = f"runs/{rid}/"
    blocked = sorted({d["licence_row"] or "unknown" for d in ds if d.get("redistribution") != "yes"})
    cd, series = _card(ev, rec, lab), {}
    if blocked:  # same licence test as the trade list: the equity and drawdown series go, their hashes stay
        cd, series = strip_series(cd)
    files = {base + "card.json": (card_mod.dumps(cd) + "\n").encode("ascii")}
    for c in code:
        files[base + "code/" + Path(c).name] = Path(c).read_bytes()
    costs = lab_dir(lab) / "costs.toml"
    if rec["manifest"].get("costs_sha256") and costs.exists() and file_sha256(costs) == rec["manifest"]["costs_sha256"]:
        files[base + "costs.toml"] = costs.read_bytes()
    t = (ev.get("result") or {}).get("trades")
    if not t:
        raise _server_run(rid)
    try:
        raw = Path(t["path"]).read_bytes()
    except OSError:
        raise _nothing(f"The trade list of {rid} can't be read where it was recorded.")
    if sha256_hex(raw) != t["sha256"]:
        raise _nothing(f"The trade list of {rid} changed since it was recorded.")
    trades = {"sha256": t["sha256"]}
    if blocked:
        trades["left_out"] = ("its prices come from data whose licence doesn't allow redistribution ("
                              + ", ".join(blocked) + "); only its hash is here")
    else:
        name = base + "trades" + (Path(t["path"]).suffix or ".csv")
        files[name] = raw
        trades["file"] = name
    entry = {"run_id": rid, "record": rec, "datasets": [d["ds_id"] for d in ds], "trades": trades}
    if series:
        entry["series_sha256"] = series
    return entry, ds, files


def _clean(ev: dict) -> dict:
    """A log line without its line salt or any local path (a path names the user's folders)."""
    out = {k: v for k, v in ev.items() if k != "line_salt"}
    if isinstance(out.get("result"), dict):
        out["result"] = {k: ({kk: vv for kk, vv in v.items() if kk not in ("path", "from")} if isinstance(v, dict) else v)
                         for k, v in out["result"].items()}
    return out


def _owner(study: str, lab) -> dict:
    """What the owner's own results were counted with. A second person starts a new count, so they need the number."""
    tries = max(records.logged_tries(study, lab), records.declared_tries(study, lab) or 0)
    grades = [g for e in graph.read(lab_dir(lab).parent)
              if study in (e.get("study"), (e.get("result") or {}).get("study_id")) and (g := _grade(e.get("result")))]
    grade = grades[-1] if grades else None
    return {"tries": tries, "grade": grade, "note": owner_note(tries, grade)}


def owner_note(tries: int, grade: str | None) -> str:
    said = f"The owner counts {tries} {'try' if tries == 1 else 'tries'} on this study" + (
        f"; the last grade on QuantWright was {grade}" if grade else "")
    return (f"{said}. Running it again elsewhere starts a new count at 1: give {tries} as planned variants "
            f"(`planned_variants` in create_study, or `qwk tries-declared {tries}`), or its luck check is too kind.")


def _grade(result) -> str | None:
    if not isinstance(result, dict):
        return None
    g = result.get("grade")
    return g if isinstance(g, str) else next((x for v in result.values() if (x := _grade(v))), None)


def _log(study: str, lab) -> dict:
    root = lab_dir(lab).parent
    entries = [_clean(e) for e in graph.read(root) if e.get("study") == study]
    return {"study": study, "self_reported": True, "entries": entries,
            "counts": {"logged_tries": records.logged_tries(study, lab),
                       "declared_tries": records.declared_tries(study, lab),
                       "erased_lines": graph.erased_count(root),
                       "log_check": graph.verify(root)[1][0]}}


def build(target: str, code: list, lab=None, home=None) -> tuple[bytes, dict]:
    """(the zip's bytes, a summary). Raises Refused when the bundle can't be made; then nothing is written."""
    if _is_run(target):
        ev = records.find(target, lab)
        evs, study = [ev], ev["study"]
        if not (ev.get("result") or {}).get("trades"):
            raise _server_run(ev["run_id"])
        if _commitment(ev["run_id"], lab) is None:
            raise _nothing(f"Run {ev['run_id']} has no fingerprint yet: run `qwk commitment make --run "
                           f"{ev['run_id']}` first.")
    else:
        study = target
        evs = [e for e in records.read(lab) if e.get("study") == study and e.get("kind") == "version"
               and _commitment(e["run_id"], lab) is not None]
        if not evs:
            local = any(e.get("study") == study and e.get("kind") == "version" and (e.get("result") or {}).get("trades")
                        for e in records.read(lab))
            raise _nothing(f"No fingerprinted run in study {study}: run `qwk commitment make` on a run first." if local
                           else f"No run in study {study} was made on this machine. {BUNDLES} "
                                f"{card_mod.SERVER_RUN.split('. ', 1)[1]}")
    runs, datasets, files = [], {}, {}
    for ev in evs:
        entry, ds, f = _run_members(ev, _commitment(ev["run_id"], lab), code, lab, home)
        runs.append(entry)
        files.update(f)
        for d in ds:
            datasets[d["ds_id"]] = d
    files["bundle.json"] = _json({"schema": SCHEMA, "study": study,
                                  "salt": commitment.salt(study, lab, create=False).hex(), "owner": _owner(study, lab),
                                  "datasets": [datasets[k] for k in sorted(datasets)], "runs": runs})
    files["log.json"] = _json(_log(study, lab))
    files["manifest.json"] = _json({"schema": "qw-bundle-manifest-1",
                                    "members": {n: sha256_hex(b) for n, b in sorted(files.items())}})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            z.writestr(info, files[name], compresslevel=9)
    left_out = sum(1 for r in runs if "left_out" in r["trades"])
    return buf.getvalue(), {"owner": _owner(study, lab)["note"], "runs": len(runs), "members": len(files), "trades_left_out": left_out,
                            "series_left_out": sum(1 for r in runs if r.get("series_sha256")),
                            "datasets": sorted(datasets)}


def run(target: str, out: str, code: list, lab=None, home=None) -> str:
    data, s = build(target, code, lab, home)
    p = Path(out)
    tmp = p.with_name(p.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    line = f"Wrote {p.name}: {s['runs']} run(s), {s['members']} files."
    if s["trades_left_out"]:
        line += (" The trade list was left out where the data's licence doesn't allow redistribution; its hash is "
                 "in the bundle.")
    if s["series_left_out"]:
        line += (" The equity and drawdown series were left out there too (a series from a strategy always in the "
                 "market reproduces the price series); their hashes are in the bundle.")
    line += (f" Check it with: qwk verify {p.name} --data <your copy of each dataset, in this order: "
             f"{', '.join(s['datasets'])}>.")
    return line + "\n" + s["owner"] + "\nThis bundle includes the study's salt, so anyone with it can check the record against the data."
