# SPDX-License-Identifier: MIT
"""The rule-change notice says "changed by" and gives each changed field its own day."""
from quantwright import rulenotice

BASE = {"firm": "F", "account": "a", "phase": "evaluation", "source_url": "https://example.invalid/r"}


def _hist(tmp_path):
    h = tmp_path / "history.jsonl"
    v1 = {"x": 1, "y": 1}
    v2 = dict(v1, x=2)
    v3 = dict(v2, y=2)
    for rv, eff, old, new in (("f-a@2026-01-01", "2026-01-01", None, v1), ("f-a@2026-02-01", "2026-02-01", v1, v2),
                              ("f-a@2026-03-01", "2026-03-01", v2, v3)):
        rulenotice.append(h, dict(BASE, version=rv, effective=eff, rules_hash=rulenotice.rule_hash(new),
                                  changed=rulenotice.changed_fields(old, new) if old else []))
    return h


def test_two_fields_changing_on_different_days_each_get_their_own_day(tmp_path):
    t = rulenotice.notice(rulenotice.read(_hist(tmp_path)), "f-a@2026-01-01")["text"]
    assert t == "x changed by 2026-02-01; y changed by 2026-03-01; see the firm's rules page (https://example.invalid/r)."


def test_the_old_wording_is_gone():
    src = open(rulenotice.__file__, encoding="utf-8").read()
    assert " changed on " not in src and "changed by" in src
