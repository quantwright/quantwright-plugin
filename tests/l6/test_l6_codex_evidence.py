# SPDX-License-Identifier: MIT
"""check_gates' codex_evidence gate: the README names a Codex version, and release/evidence/ holds a
codex-*.md run record saying `codex-cli <that version>`. A record marked superseded does not count, and
neither does one without a passing gate-evidence block for the kit being released."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release"))
import check_gates  # noqa: E402

sys.path.insert(0, str(ROOT / "tests" / "krel"))
from gate_kit import good, make_kit  # noqa: E402

README = "- Codex: Tested in Codex 0.163.0 (`codex exec`): after two one-time steps, the hook runs.\n"
RUN = "# B-67\n\n- `codex --version`: `codex-cli 0.163.0`.\n\n| Run | Hook test |\n|---|---|\n| 2 | PASSED |\n"


def _passed(tmp_path, text=RUN):
    """The run record as evidence for the small kit at tmp_path/kit."""
    kit = tmp_path / "kit"
    return good(kit if kit.is_dir() else make_kit(kit), "codex_evidence") + text


def _gate(ev, tmp_path):
    return check_gates.codex_evidence(ev, tmp_path, check_gates.Kit(tmp_path / "kit"))


def _tree(tmp_path, readme=README, runs=None):
    (tmp_path / "README.md").write_text(readme)
    ev = tmp_path / "evidence"
    ev.mkdir()
    for name, text in (runs or {}).items():
        (ev / name).write_text(text)
    return ev


def test_refused_with_no_codex_file(tmp_path):
    ev = _tree(tmp_path, runs={"budget-report.md": "codex-cli 0.163.0 named elsewhere"})
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:no_codex_file"]


def test_refused_when_the_readme_names_another_version(tmp_path):
    ev = _tree(tmp_path, readme=README.replace("0.163.0", "0.174.0"), runs={"codex-b67.md": RUN})
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:no_run_on_codex_0.174.0"]
    (tmp_path / "README.md").write_text(README.replace("0.163.0", "0.16"))  # a prefix of the run's version is not it
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:no_run_on_codex_0.16"]


def test_passes_when_the_readme_and_the_run_record_name_the_same_version(tmp_path):
    ev = _tree(tmp_path, runs={"codex-b67.md": _passed(tmp_path)})
    assert _gate(ev, tmp_path) == []
    (ev / "codex-b67.md").write_text(RUN)  # the version alone, with no result for this kit
    assert _gate(ev, tmp_path) == ["codex_evidence:no_passing_run_on_this_kit"]


def test_refused_when_the_readme_names_no_version(tmp_path):
    ev = _tree(tmp_path, readme="- Codex: Not yet tested inside Codex: the hook runs in CI before the first release.\n",
               runs={"codex-b67.md": RUN})
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:readme_names_no_codex_version"]


def test_the_superseded_failed_run_is_not_evidence(tmp_path):
    ev = _tree(tmp_path)
    (ev / "codex-run.md").write_text("# A run\n\n**Superseded by codex-b67.md**: the harness failed.\n\n- `codex --version`: `codex-cli 0.163.0`\n")
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:no_codex_file"]
    (ev / "codex-b67.md").write_text(_passed(tmp_path))
    assert _gate(ev, tmp_path) == []


def test_the_release_command_names_the_gate(tmp_path):
    import subprocess
    r = subprocess.run([sys.executable, str(ROOT / "release" / "check_gates.py"), str(tmp_path)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 1 and "codex_evidence:" in r.stdout


R8_LINE = "- Its hooks are tested on macOS, and in CI on Linux and Windows, with Claude Code and with Codex 0.163.0.\n"


def test_r8b_the_readme_s_with_codex_line_names_the_version(tmp_path):
    """The README's own line 21 says "with Codex <ver>"; the gate reads that version."""
    assert R8_LINE.strip() in (ROOT / "README.md").read_text(encoding="utf-8")
    assert check_gates.README_CODEX_VERSION.search(R8_LINE)[1] == "0.163.0"
    ev = _tree(tmp_path, readme=R8_LINE, runs={"codex-ci.md": _passed(tmp_path, "- `codex --version`: `codex-cli 0.163.0`.\n")})
    assert _gate(ev, tmp_path) == []


def test_r8b_a_with_codex_line_naming_no_version_still_refuses(tmp_path):
    ev = _tree(tmp_path, readme="- Its hooks are tested with Claude Code and with Codex.\n", runs={"codex-b67.md": RUN})
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:readme_names_no_codex_version"]


def test_r8c_the_kits_own_evidence_backs_the_readme_codex_version():
    """release/evidence/codex-k8-ci.md records both CI runs on Codex 0.163.0, the version the README
    names. They ran on older commits, so the release gate asks for a run on the kit being released."""
    ci = (ROOT / "release" / "evidence" / "codex-k8-ci.md").read_text(encoding="utf-8")
    for fact in ("`codex-cli 0.163.0`", "50382845471", "70296bcbe561ac0791896843d6dfed68a8b5ea53", "50392037835",
                 "4203aa2911c2f053526ff6520dce9e4f3094e0be",
                 "test_11_codex_lists_37_skills_and_the_quantwright_mcp_entry_and_none_of_claudes_hooks",
                 "test_codex_reads_the_connector_and_approval_snippet",
                 "test_codex_runs_the_lab_hook_only_after_both_trust_steps",
                 "test_codex_session_with_approval_policy_never_has_its_tradingview_call_blocked"):
        assert fact in ci, fact
    assert not check_gates.SUPERSEDED.search(ci)
    assert check_gates.codex_evidence(ROOT / "release" / "evidence", ROOT) in ([], ["codex_evidence:no_passing_run_on_this_kit"])
