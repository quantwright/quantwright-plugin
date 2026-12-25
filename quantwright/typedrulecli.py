# SPDX-License-Identifier: MIT
"""`qwk typed-rule`: a `qw.rule/1` definition checked, written as kit code, and read back.

  qwk typed-rule check <source>          its field errors, or its hashes and the builder link (JSON)
  qwk typed-rule code <source> [--out]   the kit file: the definition's canonical text, then the code it generates
  qwk typed-rule read <file> [--out]     the definition's canonical text, only if the code is still what it generates

<source> is a JSON file, `-` for stdin, or text holding `def=<base64url>` (the app's "open in the builder" fragment and
its "Open in Claude Code" command carry the definition that way). Local only: nothing is sent, run or counted here.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import typedcode, typedrule
from .util import OK, PROBLEMS, Refused, loads_refusing_duplicates


def _reject_constant(name: str):
    raise ValueError(f"{name} is not JSON")


def definition_from_text(text: str) -> dict:
    """The definition a source text holds: JSON, or the first `def=<base64url>` in it. Refused when it holds neither."""
    t = text.strip()
    if not t.startswith("{"):
        decoded = typedrule.definition_text_from_fragment(t)
        if decoded is None:
            raise Refused("No qw.rule/1 definition here: give a JSON file, `-` for stdin, or the def=... text from the app. "
                          "Nothing was done.")
        t = decoded
    try:
        return loads_refusing_duplicates(t, parse_constant=_reject_constant)
    except ValueError as e:
        raise Refused(f"The definition isn't JSON ({e}). Nothing was done.")


def _source(src: str) -> dict:
    if src == "-":
        return definition_from_text(sys.stdin.read())
    p = Path(src)
    if "def=" not in src and p.is_file():
        try:
            return definition_from_text(p.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            raise Refused(f"{p.name} isn't UTF-8 text. Nothing was done.")
    if "def=" in src:
        return definition_from_text(src)
    raise Refused(f"No file {src}. Nothing was done.")


def _write(text: str, out: str | None, deps) -> None:
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)  # `--out strategies/<name>.py` in a lab with no strategies/ yet
        Path(out).write_bytes(text.encode("ascii"))
        print(f"Wrote {out}.", file=deps.err)
    else:
        deps.out.write(text if text.endswith("\n") else text + "\n")


def _refuse_invalid(d: dict, what: str) -> None:
    errs = typedrule.validate(d)
    if errs:
        raise Refused(f"{what}: the definition does not validate ({typedrule.first_error(errs)}"
                      + (f"; {len(errs) - 1} more" if len(errs) > 1 else "") + "). `qwk typed-rule check` lists each.")


def add_parsers(sub) -> None:
    tr = sub.add_parser("typed-rule", help="a qw.rule/1 definition: check it, write it as kit code, read it back")
    trs = tr.add_subparsers(dest="trcmd", required=True)
    ck = trs.add_parser("check", help="field errors, or the hashes and the builder link")
    ck.add_argument("source")
    ck.add_argument("--market", choices=["equity", "futures", "crypto", "forex"],
                    help="the market it will run on, for the borrow rate's market check")
    cd = trs.add_parser("code", help="the definition, then the strategy code it generates")
    cd.add_argument("source")
    cd.add_argument("--out")
    rd = trs.add_parser("read", help="the definition back from a kit file, if its code was not changed")
    rd.add_argument("file")
    rd.add_argument("--out")


def run(a, deps) -> int:
    if a.trcmd == "check":
        d = _source(a.source)
        errs = typedrule.validate(d, a.market)
        if errs:
            print(json.dumps({"schema": typedrule.SCHEMA, "valid": False, "errors": errs}, indent=1), file=deps.out)
            return PROBLEMS
        print(json.dumps({"schema": typedrule.SCHEMA, "valid": True, **typedrule.typed_hashes(d),
                          "definition_sha256": typedrule.definition_sha256(d)}, indent=1), file=deps.out)
        return OK
    if a.trcmd == "code":
        d = _source(a.source)
        _refuse_invalid(d, "Nothing was written")
        _write(typedcode.kit_code(d), a.out, deps)
        return OK
    if a.trcmd == "read":
        p = Path(a.file)
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise Refused(f"Couldn't read {p.name}. Nothing was read.")
        _write(typedcode.read_kit_code(text), a.out, deps)
        return OK
    raise Refused("Unknown typed-rule command.")
