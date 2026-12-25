# SPDX-License-Identifier: MIT
"""Helpers for these tests: the statement fixtures and a run of the command line."""
from __future__ import annotations

import io
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLEX = ROOT / "vectors" / "statement" / "fixtures" / "check-parsers" / "ibkr"


def run(argv, **deps_kw):
    from quantwright import cli
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err, **deps_kw))
    return code, out.getvalue(), err.getvalue()
