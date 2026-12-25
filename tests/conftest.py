# SPDX-License-Identifier: MIT
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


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
