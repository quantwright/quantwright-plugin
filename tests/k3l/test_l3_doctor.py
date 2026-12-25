# SPDX-License-Identifier: MIT
"""`qwk doctor` asks once for the EDGAR User-Agent (in a terminal) and keeps it; an EDGAR
fetch without one gets the spec line and exit 2; the checklist has a network line. No network: the errata read is
stubbed by conftest, or passed in."""
from __future__ import annotations

import io

from quantwright import cli, doctor, errata
from quantwright.data import licences

SPEC_LINE = "SEC asks for a name and email in each request. Run `qwk doctor` to set yours. Nothing was fetched."


class Tty(io.StringIO):
    def isatty(self):
        return True


def run(home, argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(home=home, out=out, err=err, stdin=stdin))
    return code, out.getvalue(), err.getvalue()


def test_doctor_asks_for_the_edgar_user_agent_once_and_keeps_it(tmp_path):
    code, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)], Tty("Jane Doe jane@example.com\n"))
    assert "SEC EDGAR asks each request for your own name and email" in out and "Kept." in out
    assert "EDGAR User-Agent: set" in out
    code, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)], Tty("Someone Else else@example.com\n"))
    assert "SEC EDGAR asks" not in out and "EDGAR User-Agent: set" in out
    assert run(tmp_path, ["data", "edgar-ua"])[1].strip() == "Jane Doe jane@example.com"


def test_doctor_does_not_ask_outside_a_terminal(tmp_path):
    code, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)], io.StringIO("Jane Doe jane@example.com\n"))
    assert "SEC EDGAR asks" not in out and "EDGAR User-Agent: not set" in out
    assert doctor.edgar_user_agent(tmp_path) is None


def test_a_line_without_an_email_is_not_kept_and_is_asked_again(tmp_path):
    _, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)], Tty("\n"))
    assert "Not kept" in out and doctor.edgar_user_agent(tmp_path) is None
    _, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)], Tty("Jane jane@example.com\n"))
    assert "SEC EDGAR asks" in out and "Kept." in out


def test_an_edgar_fetch_without_a_user_agent_prints_the_spec_line_and_exits_2(tmp_path):
    code, out, err = run(tmp_path, ["data", "edgar-ua"])
    assert code == 2 and err.strip() == SPEC_LINE and out == ""


def test_the_checklist_has_a_network_line(tmp_path):
    items = doctor.checklist(tmp_path, tmp_path, {}, None, claude_version=lambda: None,
                             errata_fetch=lambda: errata.parse({"as_of": "2026-12-01", "errata": []}))
    assert ("Network: quantwright.com reached (errata list read)", True, "") in items
    assert (f"licences.toml reads ({len(licences.load())} rows)", True, "") in items
    _, out, _ = run(tmp_path, ["doctor", "--lab", str(tmp_path)])  # conftest: the errata read fails, as offline
    assert "Network: quantwright.com not reached" in out
