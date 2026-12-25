# SPDX-License-Identifier: MIT
"""No expected-failure test ships quietly. Every `pytest.mark.xfail` in the kit's tests has a row in
release/xfail-owners.json with its spec id, an owner and a wave; every row still names a live xfail. The release gate
(check_gates.py) refuses while either side is off."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "release" / "xfail-owners.json"
TEST_DIRS = ("tests", "lens/tests", "futures/tests", "pine/tests")


def _is_xfail(dec: ast.expr) -> bool:
    node = dec.func if isinstance(dec, ast.Call) else dec
    return isinstance(node, ast.Attribute) and node.attr == "xfail"


def xfail_tests(root: Path = ROOT) -> list[str]:
    """`path::test_name` for every test function or method marked xfail."""
    out = []
    for d in TEST_DIRS:
        for f in sorted((root / d).rglob("*.py")) if (root / d).exists() else []:
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(map(_is_xfail, node.decorator_list)):
                    out.append(f"{f.relative_to(root).as_posix()}::{node.name}")
    return out


def check(root: Path = ROOT, ledger: dict | None = None) -> list[str]:
    rows = ledger if ledger is not None else json.loads((root / "release" / "xfail-owners.json").read_text(encoding="utf-8"))
    live = set(xfail_tests(root))
    errors = []
    for t in sorted(live):
        r = rows.get(t)
        if not r:
            errors.append(f"{t}: expected to fail, with no row in release/xfail-owners.json")
        elif not all((r.get(k) or "").strip() for k in ("spec", "owner", "wave")):
            errors.append(f"{t}: its row needs a spec id, an owner and a wave")
    for t in sorted(set(rows) - live):
        errors.append(f"{t}: the row names a test that is no longer expected to fail; remove the row")
    return errors


if __name__ == "__main__":
    errs = check()
    print("\n".join(errs) or f"xfails tracked ({len(xfail_tests())})")
    sys.exit(1 if errs else 0)
