# SPDX-License-Identifier: MIT
"""Any strategy can be frozen. It is kept by the hash of its code; qwk refuses only to call code a rule it knows when
the trades are not that rule's. An export says how many tries the owner counts and what whoever runs it again does with it."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest

for folder in ("crtk", "kexport"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / folder))

from crtk_fixtures import CODE_HASH, Server, close, days, freeze_args  # noqa: E402
from test_kexport_bundle import Lab, members  # noqa: E402

from quantwright import cli, commitment, freeze, rulevsyou  # noqa: E402

RULE = {"fast": 2, "slow": 5}  # 31 trades or more in every case below: the forward test takes no fewer than 30


def run(argv, srv=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, court_server=srv)), out.getvalue(), err.getvalue()


@pytest.fixture
def lab(tmp_path):
    (tmp_path / ".quant").mkdir()
    return tmp_path


def cross_trades(path: Path, params=RULE, skip=None, lag=0, first=0, last=None) -> Path:
    """The rule's own trades, worked out here from the closes: long while the fast average is above the slow one."""
    c, d = close(), days()
    ma = {n: np.array([c[max(0, i - n + 1):i + 1].mean() if i >= n - 1 else np.nan for i in range(len(c))]) for n in params.values()}
    last = last or len(c) - 2
    on = [i >= first and i <= last and ma[params["fast"]][i] > ma[params["slow"]][i] for i in range(len(c))]
    lines, entry, n = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"], None, 0
    for i, x in enumerate(on):
        if x and entry is None:
            entry = i
        elif not x and entry is not None:
            if n != skip:
                a, b = entry + lag, i + lag
                lines.append(f"{d[a]}T21:00:00,{d[b]}T21:00:00,long,1,{c[a]},{c[b]},SIMSTOCK")
            entry, n = None, n + 1
    path.write_text("\n".join(lines) + "\n")
    return path


def freeze_it(lab, *extra, trades=None):
    srv = Server()
    return (*run(["rule-freeze", "--lab", str(lab), *freeze_args(lab, trades=trades), *extra], srv), srv)


def test_a_strategy_of_the_users_own_is_frozen_by_its_codes_hash(lab):
    code, out, err, srv = freeze_it(lab, "--params", '{"lookback": 20, "exit": "close"}')
    assert code == 0, err
    rec = freeze.find(None, lab)
    assert rec["rule"] == {"family": "own code", "params": {"lookback": 20, "exit": "close"}}
    assert rec["structure_hash"] == CODE_HASH == srv.calls[0][1]["code_sha256"]
    assert srv.calls[0][1]["run_args"]["family"] == "own code" and "pine render" not in out
    code, out, err = run(["pine", "render", "--frozen", rec["freeze_id"], "--lab", str(lab)])
    assert (code, out) == (2, "") and "is your own code" in err and "qwk verify-export" in err
    with pytest.raises(freeze.Refused, match="can replay only the rules it knows"):
        rulevsyou.compare(rec, {"session_date": ["2024-01-02"], "close": [1.0]}, [{"closeTime": "2024-01-02", "openTime": "2024-01-02"}])


def test_verify_export_says_whether_the_code_is_still_the_frozen_one(lab):
    files = [lab / "a.py", lab / "b.py"]
    for f in files:
        f.write_text(f"# {f.name}\n")
    rec = freeze.freeze_rule("own code", {}, 3, lab, code_hash=commitment.code_hash(files))
    check = ["verify-export", *map(str, files), "--lab", str(lab)]
    assert run(check) == (0, f"matches freeze {rec['freeze_id']} (your own code, unchanged)\n", "")
    files[1].write_text("# changed\n")
    code, out, err = run(check)
    assert (code, out) == (2, "") and "isn't the code of a freeze in this lab" in err


@pytest.mark.parametrize("how", [{}, {"lag": 1}, {"first": 200}, {"last": 500}])
def test_trades_that_are_the_known_rules_are_frozen_as_that_rule(lab, how):
    code, out, err, _ = freeze_it(lab, "--family", "ma_cross", "--params", json.dumps(RULE), trades=cross_trades(lab / "t.csv", **how))
    assert code == 0, err
    rec = freeze.find(None, lab)
    assert rec["rule"]["family"] == "ma_cross" and freeze.structure_hash("ma_cross") == rec["structure_hash"]
    code, out, _ = run(["pine", "render", "--frozen", rec["freeze_id"], "--lab", str(lab)])
    assert code == 0 and "ta.sma(close, fast) > ta.sma(close, slow)" in out


@pytest.mark.parametrize("make", [
    lambda lab: None,                                                       # some other strategy's trades
    lambda lab: cross_trades(lab / "t.csv", {"fast": 4, "slow": 15}),        # the same rule with other settings
    lambda lab: cross_trades(lab / "t.csv", skip=3),                         # one of its trades left out
])
def test_code_called_a_rule_it_is_not_is_refused_and_nothing_is_sent(lab, make):
    code, out, err, srv = freeze_it(lab, "--family", "ma_cross", "--params", json.dumps(RULE), trades=make(lab))
    assert (code, out) == (2, "") and "These trades aren't ma_cross" in err and "Leave --family out" in err
    assert srv.calls == [] and freeze.records(lab) == []


def test_an_export_says_the_owners_tries_and_what_to_do_with_the_number(tmp_path):
    lab = Lab(tmp_path)
    rid = lab.run()
    run(["tries-declared", "40", "--study", "s", "--lab", str(lab.lab)])
    z, code, out, _ = lab.export(rid)
    owner = json.loads(members(z)["bundle.json"])["owner"]
    assert owner["tries"] == 40 and owner["grade"] is None
    assert "The owner counts 40 tries on this study." in out and "give 40 as planned variants" in out
    note = tmp_path / "check.txt"
    assert run(["verify", str(z), "--data", str(lab.bars), "--save", str(note)])[0] == 0
    assert "give 40 as planned variants" in note.read_text()
    from quantwright.lab import graph
    graph.append(lab.lab, "run", {"study": "s", "result": {"card": {"grade": "D"}}})
    assert "the last grade on QuantWright was D" in lab.export(rid, "b.zip")[2]
