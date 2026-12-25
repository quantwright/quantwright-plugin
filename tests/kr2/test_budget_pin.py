# SPDX-License-Identifier: MIT
"""The kit's static counter must stay within 10% of the recorded Claude Code measurement (2.1.345 since 13 Dec, 2.1.335 before; no model call).
The fixture is release/evidence/measure/*.json, so no Claude Code run is needed. A kit change that moves the always-on text
(a skill description, an agent, the stand-in tool lists) by more than 10% of the measured start fails here until the
measurement is retaken (release/evidence/measure_context.sh)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release" / "evidence"))
import budget_model as bm  # noqa: E402

CONFIGS = ["off", "alpha"]
pytestmark = pytest.mark.skipif(not bm.MEASURE.is_dir(), reason="the raw measurement isn't in the public tree")


@pytest.mark.parametrize("config", CONFIGS)
def test_the_static_counter_is_within_ten_percent_of_the_measured_start(config):
    est = sum(bm.estimate(config, hook_tokens=bm.measured(config)["hooks"]).values())
    got = bm.measured(config)["net_start"]
    assert abs(est - got) <= 0.10 * got, f"{config}: counted {est}, measured {got}"


@pytest.mark.parametrize("config", CONFIGS)
@pytest.mark.parametrize("cat", ["skills", "agents", "tools", "instructions"])
def test_each_category_is_within_ten_percent_or_sixty_tokens(config, cat):
    est = bm.estimate(config)[cat]
    got = bm.measured(config)[cat]
    assert abs(est - got) <= max(0.10 * got, 60), f"{config} {cat}: counted {est}, measured {got}"


def test_the_flat_estimator_is_visibly_off_so_the_calibration_is_not_dropped():
    """Planted twin: at a flat 3.5 bytes a token the tool definitions come out more than 10% under the measurement (the reason for
    3.1); if this stops failing, the calibration is idle."""
    est = bm.estimate("alpha", bytes_per_token=3.5)["tools"]
    got = bm.measured("alpha")["tools"]
    assert abs(est - got) > 0.10 * got
