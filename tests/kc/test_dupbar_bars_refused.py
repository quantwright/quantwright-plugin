# SPDX-License-Identifier: MIT
"""A bars file with a repeated or out-of-order time is refused by the readers that skip the catalogue
(card.read_bars, robustness.read_bars), naming the first offender, the way the sidecar engine and `qwk data add` do.
Synthetic bars."""
from __future__ import annotations

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quantwright import card, robustness
from quantwright.util import Refused

MIN = 60 * 10**9
T0 = 1_700_000_000 * 10**9


def write(path, ts):
    n = len(ts)
    c = 100 + np.arange(n, dtype=float)
    pq.write_table(pa.table({"ts": pa.array(ts, pa.int64()), "open": c, "high": c + 1, "low": c - 1, "close": c,
                             "volume": np.full(n, 10.0)}), path)
    return path


CLEAN = [T0 + i * MIN for i in range(20)]
READERS = [("card.read_bars", card.read_bars), ("robustness.read_bars", lambda p: robustness.read_bars(p)[1])]


@pytest.mark.parametrize("name,reader", READERS)
def test_clean_bars_are_read(tmp_path, name, reader):
    assert len(reader(write(tmp_path / "b.parquet", CLEAN))["close"]) == 20


@pytest.mark.parametrize("name,reader", READERS)
def test_a_repeated_bar_is_refused_naming_it(tmp_path, name, reader):
    ts = CLEAN[:8] + [CLEAN[7]] + CLEAN[8:]
    with pytest.raises(Refused, match=r"Bar 8 .* repeats the time of bar 7"):
        reader(write(tmp_path / "b.parquet", ts))


@pytest.mark.parametrize("name,reader", READERS)
def test_an_out_of_order_bar_is_refused_naming_it(tmp_path, name, reader):
    ts = CLEAN[:5] + [CLEAN[6], CLEAN[5]] + CLEAN[7:]
    with pytest.raises(Refused, match=r"Bar 6 .* is earlier than bar 5"):
        reader(write(tmp_path / "b.parquet", ts))
