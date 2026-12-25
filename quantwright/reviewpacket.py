# SPDX-License-Identifier: MIT
"""`qwk review-packet`: the input of the framing-blind `reviewer` subagent.

The packet holds code, the spec and the pre-registered decision text, and nothing else. Any other field the
caller passes (the user's story, a result, a grade, a summary) is dropped here, so it never reaches the reviewer.
"""
from __future__ import annotations

from pathlib import Path

from .util import Refused

ALLOWED = ("prereg", "spec", "code")  # the order the reviewer reads them in


def build(inputs: dict) -> str:
    """`inputs`: prereg (text), spec (text), code ({path: text}). Other keys are ignored."""
    if not inputs.get("spec") or not inputs.get("code"):
        raise Refused("Refused: a review packet needs a spec and at least one code file. Nothing was built.")
    parts = []
    for key in ALLOWED:
        v = inputs.get(key)
        if not v:
            continue
        if key == "code":
            parts.append("== CODE ==\n" + "\n".join(f"--- {name} ---\n{text}" for name, text in sorted(v.items())))
        else:
            parts.append(f"== {key.upper()} ==\n{v}")
    return "\n\n".join(parts) + "\n"


def from_files(spec: str, code: list[str], prereg: str | None = None) -> str:
    inputs = {"spec": Path(spec).read_text(encoding="utf-8"),
              "code": {c: Path(c).read_text(encoding="utf-8") for c in code}}
    if prereg:
        inputs["prereg"] = Path(prereg).read_text(encoding="utf-8")
    return build(inputs)
