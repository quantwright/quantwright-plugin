# SPDX-License-Identifier: MIT
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_network_for_errata(monkeypatch):
    """No test reaches quantwright.com: `qwk doctor`'s online errata read is stubbed to fail unless a test passes its own."""
    def offline(*a, **k):
        raise OSError("no network in tests")
    from quantwright import errata
    monkeypatch.setattr(errata, "fetch_online", offline)


@pytest.fixture(autouse=True)
def _no_network_for_the_court(monkeypatch):
    """qwk's court client (courtintake.HttpServer) is the default in Deps; no test reaches quantwright.com
    through it and no key from the machine is read. A test passes its own opener or stub server."""
    def offline(*a, **k):
        raise OSError("no network in tests")
    from quantwright import courtintake
    monkeypatch.setattr(courtintake, "_default_opener", offline)
    monkeypatch.delenv("QUANTWRIGHT_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _a_home_of_its_own(monkeypatch, tmp_path_factory):
    """No test reads or writes the ~/.qwk of the person who runs it: a seal or a record there would change what a test sees.
    uv keeps its cache and its Pythons where they are."""
    import os
    real = Path.home()
    monkeypatch.setenv("UV_CACHE_DIR", os.environ.get("UV_CACHE_DIR") or str(real / ".cache" / "uv"))
    monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", os.environ.get("UV_PYTHON_INSTALL_DIR") or str(real / ".local" / "share" / "uv" / "python"))
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
