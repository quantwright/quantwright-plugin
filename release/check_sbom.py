# SPDX-License-Identifier: MIT
"""The SBOM (CycloneDX JSON) lists every package in the lock (uv.lock, or the
runtime closure exported from it as requirements text).
A package missing from the SBOM fails the release."""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path


def norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _for_this_python(marker: str) -> bool:
    """The export names packages for every platform; the SBOM is of what was installed on this one."""
    if not marker.strip():
        return True
    from packaging.markers import Marker
    return Marker(marker).evaluate()


def lock_packages(lock: Path, own: str = "quantwright") -> set[str]:
    text = lock.read_text(encoding="utf-8")
    if lock.suffix == ".txt":  # `uv export` requirements format: name==version lines
        rows = re.findall(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:(?:==|@|\[)[^;\n]*)?(?:;([^\n\\]*))?(?:\\)?$", text, re.M)
        return {norm(n) for n, marker in rows if _for_this_python(marker)} - {norm(own)}
    data = tomllib.loads(text)
    return {norm(p["name"]) for p in data.get("package", [])} - {norm(own)}


def sbom_packages(sbom: Path) -> set[str]:
    data = json.loads(sbom.read_text(encoding="utf-8"))
    return {norm(c["name"]) for c in data.get("components", [])}


def missing(lock: Path, sbom: Path) -> list[str]:
    return sorted(lock_packages(lock) - sbom_packages(sbom))


if __name__ == "__main__":
    miss = missing(Path(sys.argv[1]), Path(sys.argv[2]))
    if miss:
        print("SBOM is missing: " + ", ".join(miss))
        sys.exit(1)
    print("SBOM lists every locked package")
