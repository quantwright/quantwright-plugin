# SPDX-License-Identifier: MIT
"""Every flag has a known class; only `operated` flags sit on the
first-signal switch; 1b-23 is never `kit`; the extras class is never on the switch."""
from __future__ import annotations

import json
import sys
from pathlib import Path

CLASSES = {"kit", "operated", "extras", "server"}


def check(doc: dict, switch_wired: dict[str, bool] | None = None) -> list[str]:
    errors = []
    flags = doc["flags"]
    for flag, cls in flags.items():
        if cls not in CLASSES:
            errors.append(f"{flag}: unknown class {cls!r}")
    if flags.get("1b-23") != "operated":
        errors.append("1b-23 (sealed at download) must be class operated")
    on_switch = set(doc.get("first_signal_switch", []))
    if on_switch != {"operated"}:
        errors.append("the first-signal switch must hold exactly the class operated")
    # switch_wired: flag -> is it actually wired to the first-signal switch (from the flag file)
    for flag, wired in (switch_wired or {}).items():
        cls = flags.get(flag)
        if cls is None:
            errors.append(f"{flag}: wired to the switch but has no class")
        elif wired and cls not in on_switch:
            errors.append(f"{flag}: class {cls} is wired to the first-signal switch")
        elif not wired and cls in on_switch:
            errors.append(f"{flag}: class {cls} is not wired to the first-signal switch")
    return errors


if __name__ == "__main__":
    doc = json.loads((Path(__file__).parent / "classes.json").read_text(encoding="utf-8"))
    errs = check(doc)
    print("\n".join(errs) or "classes ok")
    sys.exit(1 if errs else 0)
