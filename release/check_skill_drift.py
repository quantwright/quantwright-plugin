# SPDX-License-Identifier: MIT
"""Skill-drift check: a shipped skill's text must not change without its eval re-running.

Each skill has `skills/<name>/evals/record.lock`: the SHA-256 of the skill's text (every file in the skill folder except
`evals/`) and of its `evals/cases.json`, with the eval result it was measured with, if any. This fails when:
  - a skill has no record;
  - the skill's text or its cases no longer hash to what the record holds (it changed since it was measured);
  - a record carries a result with no `env_lock_sha256` (every result names the environment it ran in).
A skill that was never measured is recorded as `"lift": "untested"` and `"result": null`; that passes, and is what the README
entry and the description must say.

Re-recording takes an eval result for the CURRENT text: `--record NAME --result FILE`, where FILE is JSON with
`skill`, `skill_sha256` (the hash the eval ran against), `env_lock_sha256` and `ran_on`. A result for older text is refused,
so the record cannot be refreshed without the eval having run on this text. `--record NAME --untested` stamps an unmeasured
skill and is refused where the record already holds a result.

Usage: python release/check_skill_drift.py [--root DIR]            (exit 0 clean, 1 findings)
       python release/check_skill_drift.py --record NAME (--result FILE | --untested) [--root DIR]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "qw-skill-record/1"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _norm(b: bytes) -> bytes:
    return b.replace(b"\r\n", b"\n")


def skill_hash(skill_dir: Path) -> str:
    """The skill's text: every file under its folder except `evals/`, by relative path, line endings normalised."""
    h = hashlib.sha256()
    files = (q for q in skill_dir.rglob("*") if q.is_file() and "evals" not in q.relative_to(skill_dir).parts[:1])
    for p in sorted(files, key=lambda q: q.relative_to(skill_dir).parts):  # by name as written; Windows sorts paths without case
        h.update(p.relative_to(skill_dir).as_posix().encode() + b"\0" + _norm(p.read_bytes()) + b"\0")
    return h.hexdigest()


def cases_hash(skill_dir: Path) -> str | None:
    f = skill_dir / "evals" / "cases.json"
    return hashlib.sha256(_norm(f.read_bytes())).hexdigest() if f.is_file() else None


def _skills(root: Path) -> list[Path]:
    return sorted(p for p in (root / "skills").iterdir() if p.is_dir())


def errors(root: Path = ROOT) -> list[str]:
    errs = []
    for d in _skills(root):
        rec_file = d / "evals" / "record.lock"
        if not rec_file.is_file():
            errs.append(f"skills/{d.name}: no eval record (evals/record.lock)")
            continue
        try:
            rec = json.loads(rec_file.read_text(encoding="utf-8"))
        except ValueError:
            errs.append(f"skills/{d.name}: evals/record.lock isn't JSON")
            continue
        if rec.get("skill_sha256") != skill_hash(d):
            errs.append(f"skills/{d.name}: the skill's text changed since its eval was recorded; re-run the eval and record it")
        if rec.get("cases_sha256") != cases_hash(d):
            errs.append(f"skills/{d.name}: evals/cases.json changed since its eval was recorded; re-run the eval and record it")
        res = rec.get("result")
        if res is not None:
            if not HEX64.match(str(res.get("env_lock_sha256", ""))):
                errs.append(f"skills/{d.name}: the recorded result carries no env_lock_sha256")
            if res.get("skill_sha256") != rec.get("skill_sha256"):
                errs.append(f"skills/{d.name}: the recorded result was measured on other text than the record's")
        elif rec.get("lift") != "untested":
            errs.append(f"skills/{d.name}: no result and the lift isn't labelled untested")
    return errs


def record(root: Path, name: str, result_file: Path | None = None, untested: bool = False) -> str:
    d = root / "skills" / name
    if not d.is_dir():
        raise SystemExit(f"no skill {name}")
    rec_file = d / "evals" / "record.lock"
    old = json.loads(rec_file.read_text(encoding="utf-8")) if rec_file.is_file() else {}
    sh, ch = skill_hash(d), cases_hash(d)
    rec = {"schema": SCHEMA, "skill": name, "skill_sha256": sh, "cases_sha256": ch,
           "recorded_on": dt.date.today().isoformat()}
    if untested == (result_file is not None):
        raise SystemExit("give exactly one of --result FILE or --untested")
    if untested:
        if old.get("result") is not None:
            raise SystemExit(f"skills/{name} holds a measured result; re-record it with --result from a run on this text")
        rec.update(lift="untested", result=None)
    else:
        res = json.loads(Path(result_file).read_text(encoding="utf-8"))
        if res.get("skill") != name or res.get("skill_sha256") != sh:
            raise SystemExit("refused: that result was not measured on this skill's current text")
        if not HEX64.match(str(res.get("env_lock_sha256", ""))):
            raise SystemExit("refused: the result carries no env_lock_sha256")
        rec.update(lift="measured", result={"file": Path(result_file).name, "skill_sha256": sh,
                                            "env_lock_sha256": res["env_lock_sha256"], "ran_on": res.get("ran_on")})
    rec_file.parent.mkdir(exist_ok=True)
    rec_file.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    return f"skills/{name}: recorded ({rec['lift']})"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--record", metavar="NAME")
    ap.add_argument("--result")
    ap.add_argument("--untested", action="store_true")
    a = ap.parse_args()
    root = Path(a.root)
    if a.record:
        print(record(root, a.record, Path(a.result) if a.result else None, a.untested))
        sys.exit(0)
    errs = errors(root)
    print("\n".join(errs) or "skill records ok")
    sys.exit(1 if errs else 0)
