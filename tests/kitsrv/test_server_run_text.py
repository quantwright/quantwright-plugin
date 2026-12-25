# SPDX-License-Identifier: MIT
"""Q1-F6: the kit says one true thing about a QuantWright server run, everywhere; and the server address is one setting."""
import io
from pathlib import Path

import pytest

from quantwright import card, cli, export, records, robustness
from quantwright.lab import learn
from quantwright.server import server_base
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
LINE = ("The kit's card and charts work on your own data and on local runs. A QuantWright server run gives its "
        "figures in the server's own result: open its card_url, or make a link with share_result.")


@pytest.fixture
def lab_run(tmp_path):
    lab = tmp_path / "lab"
    lab.mkdir()
    return lab, records.record("server-v1", "s", lab=lab)  # no trade list: what a server run looks like here


def _msg(fn, *a, **k):
    with pytest.raises(Refused) as e:
        fn(*a, **k)
    return str(e.value)


def test_card_refuses_a_run_with_no_trades_without_the_trades_instruction(lab_run):
    lab, rid = lab_run
    m = _msg(card.from_record, rid, lab)
    assert LINE in m and "--trades" not in m and "record it with" not in m


def test_cli_card_on_such_a_run_says_it_in_one_line(lab_run, tmp_path):
    pytest.importorskip("nacl")
    lab, rid = lab_run
    out = io.StringIO()
    cli.main(["card", "--json", rid, "--lab", str(lab)], cli.Deps(home=tmp_path / "h", out=out, err=out))
    assert LINE in out.getvalue() and "--trades" not in out.getvalue()


def test_the_robustness_and_trades_needed_reads_say_the_same(lab_run):
    lab, rid = lab_run
    m = _msg(robustness._recorded, rid, lab)
    assert LINE in m and "--trades" not in m


def test_init_text_says_it_in_both_blocks():
    """CLAUDE.md and AGENTS.md both load LAB.md beside their block, so LAB.md doesn't say it again."""
    for rel in ("templates/lab/claude-block.md", "templates/lab/agents-block.md"):
        t = (ROOT / rel).read_text()
        assert "server run gives its figures in the server's own result" in t, rel
        assert "on your own data and on local runs" in t, rel


def test_the_report_skill_says_a_server_run_has_no_card_here():
    t = (ROOT / "skills/report/SKILL.md").read_text()
    assert "A QuantWright server run has no card here: its own result has a `card_url`" in t


# ---- the server address ----

def test_server_default_is_production():
    assert server_base({}) == "https://quantwright.com"


def test_server_override_is_honoured_and_trailing_slash_dropped():
    assert server_base({"QW_SERVER_URL": "https://staging.example.com/"}) == "https://staging.example.com"
    assert server_base({"QW_SERVER_URL": "http://localhost:3000"}) == "http://localhost:3000"


@pytest.mark.parametrize("bad", ["http://quantwright.com", "ftp://x.com", "quantwright.com", "https://u:p@x.com",
                                 "http://localhost.evil.com", "https://"])
def test_server_non_https_override_is_refused(bad):
    with pytest.raises(Refused):
        server_base({"QW_SERVER_URL": bad})


def test_learn_posts_to_the_set_server(tmp_path):
    seen = []
    env = {"QWK_HOME": str(tmp_path), "QW_SERVER_URL": "https://staging.example.com"}
    learn._send_commit("c", {"token": "t", "guess": "g", "confidence": 5}, lambda u, b: (seen.append(u) or (200, {})), env)
    assert seen == ["https://staging.example.com/api/learn/commit"]
    seen.clear()
    learn._send_commit("c", {"token": "t", "guess": "g", "confidence": 5}, lambda u, b: (seen.append(u) or (200, {})), {})
    assert seen == ["https://quantwright.com/api/learn/commit"]


# ---- a server run is pointed to its card on the server, and export says what it bundles ----

POINTER = "open its card_url, or make a link with share_result"
BUNDLES = ("qwk export bundles runs made on this machine (qwk record --trades --bars, then qwk commitment make "
           "--dataset)")


def test_kit1_card_points_a_server_run_to_its_card_url_or_share_result(lab_run):
    lab, rid = lab_run
    m = _msg(card.from_record, rid, lab)
    assert POINTER in m and m.endswith("Nothing was made.")


def test_kit1_export_of_a_server_run_names_what_export_bundles_not_an_impossible_step(lab_run):
    lab, rid = lab_run
    for target in (rid, "s"):  # the run itself, and its study
        m = _msg(export.build, target, [], lab)
        assert POINTER in m and BUNDLES in m and m.endswith("Nothing was written."), target
        assert "run `qwk commitment make" not in m, target
