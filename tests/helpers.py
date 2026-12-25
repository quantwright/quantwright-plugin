# SPDX-License-Identifier: MIT
"""Checkers used by the tests. Each takes plain data so a test can feed it a planted defect."""
from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "dist", "__pycache__", ".pytest_cache", "node_modules", ".venv"}


def req_name(spec: str) -> str:
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    return re.sub(r"[-_.]+", "-", m.group(1)).lower() if m else ""


def runtime_dep_names(pyproject: dict) -> set[str]:
    """Runtime and optional (user-installed) dependencies; dev is excluded."""
    proj = pyproject["project"]
    names = {req_name(s) for s in proj.get("dependencies", [])}
    for group, specs in proj.get("optional-dependencies", {}).items():
        if group != "dev":
            names |= {req_name(s) for s in specs}
    return names


def denied_hits(names: set[str], licences: dict[str, str], denied: dict) -> list[str]:
    bad = []
    deny = {req_name(n) for n in denied["names"]}
    for n in sorted(names):
        if n in deny:
            bad.append(f"{n}: denied package")
        lic = licences.get(n) or licences.get(n.replace("-", "_")) or ""
        if not lic:
            bad.append(f"{n}: no licence recorded in dependency-licences.json")
        for marker in denied["denied_licence_markers"]:
            if re.search(rf"(?<![A-Za-z]){marker}(?![A-Za-z])", lic):
                bad.append(f"{n}: licence {lic}")
    return bad


MANIFEST_REQUIRED = ("name", "version", "description", "license", "engines", "network")


def manifest_errors(m: dict) -> list[str]:
    e = []
    for k in MANIFEST_REQUIRED:
        if k not in m:
            e.append(f"missing {k}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(m.get("name", ""))):
        e.append("bad name")
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(m.get("version", ""))):
        e.append("version is not semver")
    if m.get("license") != "MIT":
        e.append("license must be MIT")
    # engines.claude-code >= 2.1.328
    spec = m.get("engines", {}).get("claude-code", "")
    mm = re.fullmatch(r">=\s*(\d+)\.(\d+)\.(\d+)", spec)
    if not mm or tuple(map(int, mm.groups())) < (2, 1, 328):
        e.append("engines.claude-code must be >=2.1.328 or higher")
    # hosts in `network`; no token userConfig; the connector signs in with OAuth and nothing in a
    # manifest consumes a key (the API key is read by `qwk` from QUANTWRIGHT_API_KEY only).
    hosts = m.get("network", {}).get("hosts")
    if not hosts or not all(isinstance(h, str) and "/" not in h and "*" not in h for h in hosts):
        e.append("network.hosts must be a non-empty list of bare hostnames")
    if any("token" in k or "key" in k for k in m.get("userConfig", {})):
        e.append("userConfig declares a token/key that nothing in the manifest uses")
    # No Authorization header, no Bearer, in the MCP entry
    blob = json.dumps(m.get("mcpServers", {}))
    if re.search(r"Authorization|\bBearer\b", blob, re.I):
        e.append("MCP entry must not carry an Authorization header")
    for name, srv in m.get("mcpServers", {}).items():
        if "headers" in srv and re.search(r"Authorization", json.dumps(srv["headers"]), re.I):
            e.append(f"mcpServers.{name} has an Authorization header")
    return e


def guard_hook_errors(hooks_doc: dict) -> list[str]:
    """Every hook entry marked guard must set onFailure: "block"."""
    e = []
    for event, groups in hooks_doc.get("hooks", {}).items():
        for g in groups:
            for h in g.get("hooks", []):
                if h.get("guard") and h.get("onFailure") != "block":
                    e.append(f"{event}: guard hook {h.get('command', '?')} lacks onFailure block")
    return e


def shipped_files(root: Path = ROOT) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_file() and not any(part in SKIP_DIRS for part in rel.parts) and p.name != ".git":
            out.append(p)
    return out


def governing_licence(p: Path, root: Path = ROOT) -> Path | None:
    d = p.parent
    while True:
        if (d / "LICENSE").is_file():
            return d / "LICENSE"
        if d == root or d == d.parent:
            return None
        d = d.parent


def licence_problems(root: Path = ROOT) -> list[str]:
    bad = []
    for p in shipped_files(root):
        lic = governing_licence(p, root)
        rel = p.relative_to(root).as_posix()
        if lic is None:
            bad.append(f"{rel}: no LICENSE covers it")
        elif not lic.read_text(encoding="utf-8").lstrip().startswith("MIT License"):
            bad.append(f"{rel}: governing {lic.relative_to(root)} is not MIT")
        elif p.suffix == ".py" and lic.parent == root and not p.read_text(encoding="utf-8").startswith(
            ("# SPDX-License-Identifier: MIT", "#!/usr/bin/env python3\n# SPDX-License-Identifier: MIT")
        ):
            bad.append(f"{rel}: .py file lacks an SPDX MIT header")
    return bad


def load_json(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def load_pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def in_ci_or_gate() -> bool:
    """CI (GitHub Actions sets CI=true) and the gate (which exports CI=true) must not skip a wheel test."""
    return os.environ.get("CI", "").strip().lower() not in ("", "0", "false", "no")


def no_wheel_builder(reason: str = "no Python with setuptools to build a wheel offline"):
    """Skip on a developer's machine without setuptools; FAIL where CI=true, so a green run proves the wheel."""
    import pytest
    if in_ci_or_gate():
        pytest.fail(reason + " (CI=true: a wheel test may not skip)")
    pytest.skip(reason)


def same_result(got: str, want: str) -> bool:
    """Two JSON texts byte for byte. Python 3.11 adds floats without 3.12's correction and Windows has another maths library, so
    there the last digits may differ and each number has to agree to nine digits; everything else is still equal."""
    import math
    import sys
    if got == want or (sys.version_info >= (3, 12) and sys.platform != "win32"):
        return got == want

    def same(a, b):
        if isinstance(a, float) or isinstance(b, float):
            return isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
        if isinstance(a, dict) and isinstance(b, dict):
            return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(map(same, a, b))
        return type(a) is type(b) and a == b
    return same(json.loads(got), json.loads(want))
