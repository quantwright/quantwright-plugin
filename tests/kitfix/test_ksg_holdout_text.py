# SPDX-License-Identifier: MIT
"""No hook refuses `run_held_out_test` in the turn of a development run, and no skill asks for a turn of its own. The
held-out test runs only after the person confirms with their passkey on the server's page."""
import json
from pathlib import Path

from quantwright.lab import hooks

ROOT = Path(__file__).resolve().parents[2]


def test_the_holdout_hook_is_gone():
    assert not hasattr(hooks, "HOLDOUT_DENY") and "holdout" not in hooks.HANDLERS
    wired = [h["command"] for es in json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"].values()
             for e in es for h in e["hooks"]]
    assert not any("holdout" in c.split()[-1].split("+") for c in wired), wired
