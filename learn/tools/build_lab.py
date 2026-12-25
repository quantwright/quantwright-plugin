# SPDX-License-Identifier: MIT
"""Builds the worked lab's generated files from learn/lab/cases.json, with the kit's own code.

  python learn/tools/build_lab.py faded [--check]    each case's faded.py from its worked.py
  python learn/tools/build_lab.py keys <out.json>    the answer keys' expected values, for the app's test; headed by
                                                     this kit's commit SHA, and refused on uncommitted inputs
  python learn/tools/build_lab.py power [--seeds N]  the study behind SIM-PLANTED's edge and SIM-ZERO's seed

Run it with the kit on PYTHONPATH. The keys are computed by running each case's worked.py on its qwk sim market, so
no number in them is typed by hand, and they are never written inside the kit: only to the path you give.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
LAB = KIT / "learn" / "lab"
sys.path.insert(0, str(LAB))
sys.path.insert(0, str(KIT))

from quantwright import sim  # noqa: E402

INPUTS = ["learn/lab", "learn/tools", "quantwright/sim.py", "quantwright/stats.py"]
FADE = re.compile(r"^(\s*)(.+?) = (.+?)  # faded: (.+)$")
WORKED_LINE = "Every step is shown here. faded.py is this file with some steps left for you to write (TODO(human))."
FADED_LINE = "This is worked.py with some steps left for you: each todo(...) line is a TODO(human) step to write."


def lab_doc() -> dict:
    return json.loads((LAB / "cases.json").read_text(encoding="utf-8"))


def case(case_id: str) -> dict:
    return next(c for c in lab_doc()["cases"] if c["id"] == case_id)


def cut(c: dict) -> int:
    return int(round(c["sim"]["bars"] * (1 - sim.HOLDOUT_SHARE)))


def worked(case_id: str):
    """The case's worked.py, imported as a module (its figures() is what the learner runs)."""
    path = LAB / case(case_id)["files"]["worked"]
    spec = importlib.util.spec_from_file_location("lab_" + case_id.replace("-", "_").lower(), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def closes(c: dict):
    s = c["sim"]
    return sim.market(s["seed"], s["bars"], s["edge"])["close"]


def true_sharpe(edge: float, year: int) -> float:
    """The one-day trend rule's annualised Sharpe on r[t] = edge * r[t-1] + Gaussian noise, gross.

    With s[t] = sign(r[t-1]) * r[t]: E[s] = edge * E|r| = edge * sd(r) * sqrt(2/pi), and E[s^2] = E[r^2] = var(r),
    so the per-bar Sharpe is edge * sqrt(2/pi) / sqrt(1 - 2 * edge^2 / pi).
    """
    return edge * math.sqrt(2 / math.pi) / math.sqrt(1 - 2 * edge * edge / math.pi) * math.sqrt(year)


def _r(x) -> float:
    return round(float(x), 4)


def _p4(p: float) -> str:
    """A probability to four places, without rounding a near-certainty up to 1."""
    return f"{p:.4f}" if p < 0.99995 else "above 0.9999"


def build_key(case_id: str) -> dict:
    """One case's key: the planted truth and what a correct method gets on the case's seed, from worked.py itself."""
    c, doc = case(case_id), lab_doc()
    year, edge = doc["annualise"], c["sim"]["edge"]
    f = worked(case_id).figures(closes(c), cut(c))
    if case_id == "SIM-PLANTED":
        v, h, a = f["visible"], f["holdout"], f["all"]
        true = true_sharpe(edge, year)
        found = bool(a["psr"] > 0.95)
        answer = (f"Yes: an edge of {edge:g} was planted, worth an annualised Sharpe of {true:.2f} gross. On all "
                  f"{a['bars']} bars the one-day trend rule shows {a['sharpe']:.2f} (95% range {a['low']:.2f} to "
                  f"{a['high']:.2f}, probabilistic Sharpe {_p4(a['psr'])}), so a correct method "
                  f"{'finds it' if found else 'does not find it on this seed'}. Say it as a range, gross of costs: "
                  f"the visible bars alone showed {v['sharpe']:.2f} and the hold-out {h['sharpe']:.2f}. "
                  "Synthetic, not real prices.")
        return {"planted_edge": edge, "has_edge": True, "true_sharpe_annualised": _r(true),
                "visible_bars": v["bars"], "visible_sharpe_annualised": _r(v["sharpe"]), "visible_psr": _r(v["psr"]),
                "holdout_bars": h["bars"], "holdout_sharpe_annualised": _r(h["sharpe"]), "holdout_psr": _r(h["psr"]),
                "all_bars": a["bars"], "all_sharpe_annualised": _r(a["sharpe"]), "all_sharpe_low": _r(a["low"]),
                "all_sharpe_high": _r(a["high"]), "all_psr": _r(a["psr"]), "found": found, "answer": answer}
    if case_id == "SIM-ZERO":
        v, h, n = f["visible"], f["holdout"], f["best_lookback"]
        answer = (f"Luck: no edge was planted (edge 0). The best of {c['rules_tried']} (lookback {n}) shows "
                  f"{v['sharpe']:.2f} on the visible bars, with a probabilistic Sharpe of {v['psr']:.3f} on its own "
                  f"but {v['dsr']:.3f} once deflated for the {c['rules_tried']} tries, short of 0.95. On the hold-out "
                  f"it shows {h['sharpe']:.2f} (probabilistic Sharpe {h['psr']:.3f}). Synthetic, not real prices.")
        return {"planted_edge": edge, "has_edge": False, "rules_tried": c["rules_tried"], "best_lookback": n,
                "visible_bars": v["bars"], "best_visible_sharpe_annualised": _r(v["sharpe"]),
                "best_visible_psr": _r(v["psr"]), "best_visible_dsr": _r(v["dsr"]), "holdout_bars": h["bars"],
                "best_holdout_sharpe_annualised": _r(h["sharpe"]), "best_holdout_psr": _r(h["psr"]), "answer": answer}
    if case_id == "SIM-REPLICATE":
        stated = c["stated"]["sharpe_annualised"]
        answer = (f"{'Yes, within its range' if f['holds'] else 'No'}: on all {f['bars']} bars the rule shows "
                  f"{f['sharpe']:.2f}, and its 95% range ({f['low']:.2f} to {f['high']:.2f}) "
                  f"{'includes' if f['holds'] else 'excludes'} the stated {stated:.2f} (the test against the stated "
                  f"value gives {f['p_stated']:.3f}; it holds between 0.025 and 0.975). The twin alone "
                  f"{'also tells the rule apart from no edge' if f['detected'] else 'cannot tell the rule apart from no edge'} "
                  f"(probabilistic Sharpe against zero {f['p_zero']:.3f}; the bar is 0.95)"
                  f"{'' if f['detected'] else ', so this replication fails to contradict the result without confirming it'}"
                  ". The stated value is the twin's true one by construction. Synthetic, not real prices.")
        return {"planted_edge": edge, "has_edge": True, "stated_sharpe_annualised": stated, "all_bars": f["bars"],
                "twin_sharpe_annualised": _r(f["sharpe"]), "twin_sharpe_low": _r(f["low"]),
                "twin_sharpe_high": _r(f["high"]), "psr_against_stated": _r(f["p_stated"]),
                "stated_holds": f["holds"], "psr_against_zero": _r(f["p_zero"]), "edge_detected": f["detected"],
                "answer": answer}
    raise KeyError(case_id)


def build_keys() -> dict:
    return {c["id"]: build_key(c["id"]) for c in lab_doc()["cases"]}


def check_key(case_id: str, key: dict) -> list[str]:
    """Problems with a key: it must state its case's planted truth and equal what the kit computes now."""
    c, doc = case(case_id), lab_doc()
    edge, bad = c["sim"]["edge"], []
    if key.get("planted_edge") != edge:
        bad.append(f"{case_id}: planted_edge {key.get('planted_edge')} is not the case's edge {edge}")
    if key.get("has_edge") is not (edge != 0):
        bad.append(f"{case_id}: has_edge {key.get('has_edge')} disagrees with the planted edge {edge}")
    if case_id == "SIM-PLANTED" and key.get("found") is not True:
        bad.append(f"{case_id}: a correct method must find the planted edge on this seed")
    if case_id == "SIM-ZERO" and not (key.get("best_visible_psr", 0) > 0.95 > key.get("best_visible_dsr", 1)):
        bad.append(f"{case_id}: the best of 40 must look strong on its own and fail once deflated")
    if case_id == "SIM-REPLICATE":
        if abs(c["stated"]["sharpe_annualised"] - true_sharpe(edge, doc["annualise"])) > 5e-5:
            bad.append(f"{case_id}: the stated Sharpe is not the textbook value for edge {edge}")
        if key.get("stated_holds") is not (0.025 <= key.get("psr_against_stated", -1) <= 0.975):
            bad.append(f"{case_id}: stated_holds disagrees with its own test")
    fresh = build_key(case_id)
    if key != fresh:
        diff = sorted(k for k in set(key) | set(fresh) if key.get(k) != fresh.get(k))
        bad.append(f"{case_id}: differs from the kit's computation in {', '.join(diff)}")
    return bad


# ---- faded versions ----

def faded_text(src: str) -> str:
    out, blanks = [], 0
    for line in src.splitlines():
        m = FADE.match(line)
        if m:
            out.append(f'{m.group(1)}{m.group(2)} = todo("{m.group(4).replace(chr(34), chr(39))}")')
            blanks += 1
        else:
            out.append(line)
    text = "\n".join(out) + "\n"
    if blanks < 2 or WORKED_LINE not in text:
        raise ValueError("a worked.py needs its header line and at least two '# faded:' steps")
    return (text.replace(", worked example:", ", faded version:", 1).replace(WORKED_LINE, FADED_LINE, 1)
            .replace("/worked.py", "/faded.py"))


def faded(check: bool) -> int:
    stale = []
    for c in lab_doc()["cases"]:
        want = faded_text((LAB / c["files"]["worked"]).read_text(encoding="utf-8"))
        path = LAB / c["files"]["faded"]
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != want:
                stale.append(str(path.relative_to(KIT)))
        else:
            path.write_text(want, encoding="utf-8")
    if stale:
        print("Stale faded files (run: python learn/tools/build_lab.py faded): " + ", ".join(stale))
    return 1 if stale else 0


# ---- the keys file for the app ----

def kit_sha() -> str:
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=KIT, capture_output=True, text=True)
    if dirty.returncode or dirty.stdout.strip():
        raise SystemExit("The lab's inputs have uncommitted changes, so no commit describes them. Commit first. "
                         "Nothing was written.")
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=KIT, capture_output=True, text=True,
                          check=True).stdout.strip()


def write_keys(out: Path) -> None:
    out = out.resolve()
    if KIT in out.parents:
        raise SystemExit("The keys never go inside the kit. Nothing was written.")
    sha = kit_sha()
    keys = build_keys()
    for cid, k in keys.items():
        if check_key(cid, k):
            raise SystemExit("; ".join(check_key(cid, k)))
    doc = {"_note": f"Generated by quantwright-kit learn/tools/build_lab.py from learn/lab/cases.json at kit commit "
                    f"{sha}. Do not edit: regenerate.", "kit_sha": sha, "keys": keys}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(keys)} keys to {out} (kit {sha[:8]}).")


# ---- the study behind the choices ----

def zero_premise(seed: int, mod, c: dict) -> bool:
    """SIM-ZERO's premise on a seed: the best of 40 clears 0.95 on its own on the visible bars (hold-out unseen)."""
    v = mod.figures(sim.market(seed, c["sim"]["bars"], 0.0)["close"][: cut(c)], cut(c))["visible"]
    return v["psr"] > 0.95


def power(seeds: int, start: int = 50_000) -> dict:
    pl, zc = worked("SIM-PLANTED"), case("SIM-ZERO")
    pc = case("SIM-PLANTED")
    rates = {}
    for edge in (0.0, 0.06, 0.08, 0.1, 0.12):
        vis = full = 0
        for s in range(start, start + seeds):
            f = pl.figures(sim.market(s, pc["sim"]["bars"], edge)["close"], cut(pc))
            vis += f["visible"]["psr"] > 0.95
            full += f["all"]["psr"] > 0.95
        rates[f"{edge:g}"] = {"visible": vis / seeds, "all": full / seeds}
    zm = worked("SIM-ZERO")
    taken = {c["sim"]["seed"] for c in lab_doc()["cases"] if c["id"] != "SIM-ZERO"}
    first = next(s for s in range(1102, 2000) if s not in taken and zero_premise(s, zm, zc))
    share = sum(zero_premise(s, zm, zc) for s in range(start, start + seeds)) / seeds
    return {"seeds": f"{start} to {start + seeds - 1}", "planted_found": rates, "zero_first_seed": first,
            "zero_premise_share": share}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="build_lab.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("faded").add_argument("--check", action="store_true")
    sub.add_parser("keys").add_argument("out")
    sub.add_parser("power").add_argument("--seeds", type=int, default=400)
    a = p.parse_args(argv)
    if a.cmd == "faded":
        return faded(a.check)
    if a.cmd == "keys":
        write_keys(Path(a.out))
        return 0
    print(json.dumps(power(a.seeds), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
