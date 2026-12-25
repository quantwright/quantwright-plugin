# SPDX-License-Identifier: MIT
from __future__ import annotations

import copy
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from helpers import (ROOT, denied_hits, guard_hook_errors, licence_problems, load_json,
                     load_pyproject, manifest_errors, runtime_dep_names)
from release.check_classes import check as check_classes
from release.check_gates import GATES, missing_gates
from release.check_sbom import missing as sbom_missing
import importlib.util

sys.path.insert(0, str(ROOT / "tests" / "krel"))
from gate_kit import make_kit, write_all_good  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_bundle", ROOT / "packaging" / "build_bundle.py")
build_bundle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_bundle)  # `packaging` is also PyPA's library, so load by path
bundle_files = build_bundle.bundle_files


# ---- manifest schema ----
def test_plugin_manifest_is_valid():
    assert manifest_errors(load_json(".claude-plugin/plugin.json")) == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda m: m["engines"].update({"claude-code": ">=2.1.100"}), "engines"),
    (lambda m: m.update({"userConfig": {"quantwright_token": {"type": "string", "sensitive": True}}}), "userConfig"),
    (lambda m: m["mcpServers"]["quantwright"].update({"headers": {"Authorization": "Bearer x"}}), "Authorization"),
    (lambda m: m.pop("network"), "network"),
])
def test_manifest_defects_are_caught(mutate, expect):
    m = copy.deepcopy(load_json(".claude-plugin/plugin.json"))
    mutate(m)
    assert any(expect in e for e in manifest_errors(m))


def test_marketplace_lists_only_the_free_plugin():
    mk = load_json(".claude-plugin/marketplace.json")
    assert [p["name"] for p in mk["plugins"]] == ["quantwright"]


def test_guard_hooks_must_block():
    good = {"hooks": {"PreToolUse": [{"hooks": [{"guard": True, "command": "qwk hook h1", "onFailure": "block"}]}]}}
    bad = copy.deepcopy(good)
    del bad["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"]
    assert guard_hook_errors(good) == []
    assert guard_hook_errors(bad) != []
    real = ROOT / "hooks" / "hooks.json"
    if real.exists():
        assert guard_hook_errors(json.loads(real.read_text(encoding="utf-8"))) == []


# ---- pyproject ----
def test_pypi_name_and_entry_point():
    p = load_pyproject()["project"]
    assert p["name"] == "quantwright"
    assert p["scripts"]["qwk"].startswith("quantwright.")
    assert p["requires-python"] == ">=3.11"
    assert p["license"] == "MIT"


# ---- no AGPL/LGPL/denied package in runtime deps ----
def test_no_copyleft_or_denied_runtime_dependency():
    lic = load_json("packaging/dependency-licences.json")
    flat = {**lic["runtime"], **lic["optional"]}
    names = runtime_dep_names(load_pyproject())
    assert names, "no runtime dependencies found"
    assert denied_hits(names, flat, load_json("packaging/denied-dependencies.json")) == []


def test_denied_dependency_is_caught():
    lic = load_json("packaging/dependency-licences.json")
    flat = {**lic["runtime"], **lic["optional"], "nautilus_trader": "LGPL-3.0", "somelib": "AGPL-3.0-only"}
    hits = denied_hits({"nautilus-trader", "somelib", "numpy"}, flat, load_json("packaging/denied-dependencies.json"))
    assert len(hits) >= 3  # denied name, its LGPL licence, the AGPL licence


# ---- every file is covered by a licence ----
def test_every_shipped_file_is_licensed():
    assert licence_problems() == []


def test_unlicensed_file_is_caught(tmp_path):
    (tmp_path / "a.py").write_text("print(1)\n")
    (tmp_path / "LICENSE").write_text("MIT License\n")
    assert any("SPDX" in p for p in licence_problems(tmp_path))
    (tmp_path / "LICENSE").unlink()
    assert any("no LICENSE" in p for p in licence_problems(tmp_path))


# ---- the free/extras boundary ----
FORBIDDEN_WORDS = re.compile(r"\b(extras|pro|upgrade|checkout|independent|certified|official)\b|kit\.extras|quantwright-extras", re.I)


def test_shipped_free_files_name_no_paid_pack():
    for rel in ["README.md", "SECURITY.md", "THIRD-PARTY-NOTICES.md", "TRADEMARKS.md", "DATA-NOTICE.md",
                ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "pyproject.toml"]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not FORBIDDEN_WORDS.search(text), rel


def test_free_bundle_excludes_release_and_packaging():
    rels = {p.relative_to(ROOT).parts[0] for p in bundle_files(ROOT)}
    assert not rels & {"release", "packaging", "tests", ".github"}


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_the_built_bundle_carries_no_skill_or_agent_evals(tmp_path, host):
    """RC: skills/*/evals/* and agents/evals/* (eval cases, record.lock) stay out of both built bundles; the skills and
    agents themselves ship."""
    import zipfile
    assert list(ROOT.glob("skills/*/evals/*")) and list(ROOT.glob("agents/evals/*"))  # there is something to leave out
    build_bundle.build(ROOT, tmp_path / "b.zip", host=host)
    with zipfile.ZipFile(tmp_path / "b.zip") as z:
        names = z.namelist()
    assert [n for n in names if n.startswith(("skills/", "agents/")) and "evals" in n.split("/")[1:-1]] == []
    assert {f"skills/{p.parent.name}/SKILL.md" for p in ROOT.glob("skills/*/SKILL.md")} <= set(names)
    assert {f"agents/{p.name}" for p in ROOT.glob("agents/*.md")} <= set(names)


def test_no_closed_pack_paths_in_this_repo():
    fm = load_json("release/free-manifest.json")
    assert "tradingview" in fm["never_in_the_closed_pack"]
    for bad in fm["forbidden_in_this_repository"]:
        for p in ROOT.rglob("*"):
            if p.is_file() and ".git" not in p.parts and "release" not in p.parts and p.name != "test_kit_packaging.py":
                if p.suffix in {".md", ".json", ".toml", ".yml", ".py"}:
                    assert bad not in p.read_text(encoding="utf-8", errors="ignore"), (bad, p)
    assert not (ROOT / "extras").exists()


# ---- release classes ----
def test_release_classes_ok():
    assert check_classes(load_json("release/classes.json")) == []


def test_release_class_defects_are_caught():
    doc = load_json("release/classes.json")
    bad = copy.deepcopy(doc)
    bad["flags"]["1b-23"] = "kit"
    assert any("1b-23" in e for e in check_classes(bad))
    wired = {"1b-05": True}  # a planted kit flag wired to the first-signal switch
    assert any("1b-05" in e for e in check_classes(doc, wired))
    assert check_classes(doc, {"1b-23": True, "1b-05": False, "kit.extras": False}) == []


# ---- release gates and SBOM ----
def test_gate_evidence_required(tmp_path):
    kit = make_kit(tmp_path / "kit")
    ev = tmp_path / "evidence"
    assert set(missing_gates(ev, kit)) == set(GATES)
    write_all_good(kit, ev)
    assert missing_gates(ev, kit) == []
    (ev / "budget-report.md").unlink()
    assert missing_gates(ev, kit) == ["budget_report"]


def test_sbom_must_list_every_locked_package(tmp_path):
    lock = tmp_path / "uv.lock"
    lock.write_text('[[package]]\nname = "numpy"\n[[package]]\nname = "Python_Dateutil"\n[[package]]\nname = "quantwright"\n')
    sbom = tmp_path / "sbom.json"
    sbom.write_text(json.dumps({"components": [{"name": "numpy"}, {"name": "python-dateutil"}]}))
    assert sbom_missing(lock, sbom) == []
    sbom.write_text(json.dumps({"components": [{"name": "numpy"}]}))
    assert sbom_missing(lock, sbom) == ["python-dateutil"]
    req = tmp_path / "runtime-lock.txt"
    req.write_text("numpy==2.0.0 \\\n    --hash=sha256:aa\nscipy==1.14.0 ; python_version >= '3.11' \\\n    --hash=sha256:bb\n"
                   "pywin32-ctypes==0.2.3 ; python_version < '3'\n")  # not for this Python, so not in its SBOM
    assert sbom_missing(req, sbom) == ["scipy"]


def test_bundle_is_deterministic(tmp_path):
    build = build_bundle.build
    a = build(ROOT, tmp_path / "a.zip")
    b = build(ROOT, tmp_path / "b.zip")
    assert a == b


def test_classes_cover_the_server_halves_and_the_new_components():
    flags = load_json("release/classes.json")["flags"]
    want = ["1b-14", "1b-37", "1b-45", *[f"1b-{n}" for n in range(46, 71)]]
    assert [k for k in want if k not in flags] == []
    assert flags["1b-22"] == "kit" and flags["1b-22-seed"] == "operated" and flags["1b-45"] == "extras"
    assert {k for k, v in flags.items() if v == "server"} == {"1b-14", "1b-37", "1b-53", "1b-67"}


# ---- the connector entry says the same thing everywhere ----
def test_root_mcp_json_matches_the_plugins_connector_entry():
    plugin = load_json(".claude-plugin/plugin.json")["mcpServers"]["quantwright"]
    root = load_json("mcp.json")["mcpServers"]["quantwright"]
    # same type, same URL, no header (OAuth); Codex's copy also names the scopes it asks for (route (b), 18 Dec):
    # Codex 0.163.0 reads them from a plugin's mcp.json; Claude Code reads plugin.json's entry
    assert root == {**plugin, "scopes": ["openid", "profile", "email", "offline_access"]}
    assert set(plugin) == {"type", "url"}


def test_codex_directory_package_carries_no_lifecycle_hooks(tmp_path):
    """The Codex directory package has no hooks/ files and no `hooks` key in its manifest (Codex
    would load hooks/hooks.json from its default path); the Claude Code bundle still carries hooks/hooks.json."""
    import zipfile
    build_bundle.build(ROOT, tmp_path / "codex.zip", host="codex")
    with zipfile.ZipFile(tmp_path / "codex.zip") as z:
        names = z.namelist()
        manifest = json.loads(z.read(".codex-plugin/plugin.json"))
    assert "hooks" not in manifest and manifest["skills"] and manifest["mcpServers"]
    assert not [n for n in names if n.startswith(("hooks/", "lockbox/"))]
    assert any(n.startswith("skills/") for n in names) and "mcp.json" in names
    build_bundle.build(ROOT, tmp_path / "claude.zip")
    with zipfile.ZipFile(tmp_path / "claude.zip") as z:
        assert "hooks/hooks.json" in z.namelist()
