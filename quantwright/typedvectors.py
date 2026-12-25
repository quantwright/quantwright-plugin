# SPDX-License-Identifier: MIT
"""The shared `qw.rule/1` vectors: `vectors/qw-rule-1/vectors.json`, written from `definitions.json`.

For each valid definition: its canonical text, the two hashed parts' canonical text, both typed hashes, the definition's
SHA-256, the strategy code, the `def=` fragment and the "Open in Claude Code" command. For each invalid one: every field
error, path and words. Plus canonical floats and the borrow-rate sentences. The app copies both files into its tests and
checks its TypeScript against them; tests/bld7 checks this Python against them.

    python -m quantwright.typedvectors            # rewrite vectors/qw-rule-1/vectors.json
"""
from __future__ import annotations

import json
from pathlib import Path

from . import typedcode, typedrule

from .kitroot import KIT_ROOT  # noqa: E402

DIR = KIT_ROOT / "vectors" / "qw-rule-1"
COMMAND = "/quantwright:typed-rule"  # the skill is gone; the field stays while the app's copy of these vectors checks it


def command_for(d: dict) -> str:
    return f"{COMMAND} {typedrule.fragment_for(d)}"


def build(inputs: dict) -> dict:
    valid = []
    for c in inputs["valid"]:
        d = c["def"]
        errs = typedrule.validate(d)
        if errs:
            raise ValueError(f"{c['id']}: {errs}")
        valid.append({
            "id": c["id"],
            "canonical": typedrule.canonical(d),
            "structure_canonical": typedrule.canonical(typedrule.structure_doc(d)),
            "params_canonical": typedrule.canonical(typedrule.params_doc(d)),
            **typedrule.typed_hashes(d),
            "definition_sha256": typedrule.definition_sha256(d),
            "fragment": typedrule.fragment_for(d),
            "command": command_for(d),
            "code": typedcode.generate_code(d),
        })
    invalid = []
    for c in inputs["invalid"]:
        errs = typedrule.validate(c["def"])
        if not errs:
            raise ValueError(f"{c['id']} validates")
        invalid.append({"id": c["id"], "errors": errs})
    return {
        "note": "Written by quantwright/typedvectors.py from definitions.json; never edit by hand.",
        "schema": typedrule.SCHEMA,
        "valid": valid,
        "invalid": invalid,
        "numbers": [{"x": x, "v": typedrule.canon_float(x)} for x in inputs["numbers"]],
        "borrow": [{**b, "message": typedrule.borrow_problem(b["rate"], b["market"])} for b in inputs["borrow"]],
    }


def dumps(v: dict) -> str:
    return json.dumps(v, indent=1) + "\n"


def write(d: Path = DIR) -> None:
    inputs = json.loads((d / "definitions.json").read_text(encoding="utf-8"))
    (d / "vectors.json").write_text(dumps(build(inputs)), encoding="utf-8")


if __name__ == "__main__":
    write()
