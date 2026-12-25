# SPDX-License-Identifier: MIT
"""Read containment. `qwk lab init` OFFERS Claude Code's `permissions.blockReadsOutsideWorkingDirectories` (in the
pinned 2.1.345's settings schema) for the lab's `.claude/settings.json`; it is written only by `qwk lab read-limit`,
which init runs on the user's yes. Never silently: --plan and --apply leave it out."""
import json
import sys
from pathlib import Path

from quantwright.lab import initlab
from quantwright.lab.cli import main

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
from k2_fixtures import make_lab  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
KEY = "blockReadsOutsideWorkingDirectories"


def _settings(lab):
    p = lab / ".claude" / "settings.json"
    return json.loads(p.read_text()) if p.is_file() else None


def test_init_offers_it_and_writes_nothing(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server=None)
    text = initlab.plan_text(lab, home=tmp_path)
    assert "Optional, default no: keep the agent's file reads inside this folder" in text and KEY in text
    assert _settings(lab) is None
    assert initlab.apply(lab)[0] == 0
    assert KEY not in json.dumps(_settings(lab) or {})


def test_read_limit_writes_the_key_keeps_the_rest_and_leaves_the_users_own_value(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server=None)
    (lab / ".claude").mkdir()
    (lab / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"ask": ["Bash(rm:*)"]}}))
    assert main(["lab", "read-limit", "--lab", str(lab)]) == 0
    assert _settings(lab) == {"permissions": {"ask": ["Bash(rm:*)"], KEY: True}}
    once = (lab / ".claude" / "settings.json").read_bytes()
    assert main(["lab", "read-limit", "--lab", str(lab)]) == 0
    assert (lab / ".claude" / "settings.json").read_bytes() == once
    doc = _settings(lab)
    doc["permissions"][KEY] = False
    (lab / ".claude" / "settings.json").write_text(json.dumps(doc))
    assert main(["lab", "read-limit", "--lab", str(lab)]) == 0
    assert _settings(lab)["permissions"][KEY] is False


def test_the_offer_claims_nothing_about_ssh_or_the_sandbox(tmp_path):
    """Until verified, nothing in the offer's code, skill line or README says what ~/.ssh or the
    sandbox blocks."""
    from quantwright.lab import guard
    lab = make_lab(tmp_path / "lab", tv_server=None)
    texts = [guard.READ_LIMIT_OFFER, guard.read_limit(lab)[1], (ROOT / "skills" / "init" / "SKILL.md").read_text(encoding="utf-8"),
             (ROOT / "README.md").read_text(encoding="utf-8")]
    for t in texts:
        for line in t.splitlines():
            if "read-limit" in line or "blockReadsOutside" in line or "reads inside" in line:
                assert not any(w in line.lower() for w in (".ssh", "sandbox", "credential")), line
