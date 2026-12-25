# Third-party notices

The licences of the packages the kit installs directly, read from each package's own metadata. The packages come from PyPI and are not included here; each carries its own licence text. The matching data is in `packaging/dependency-licences.json`.

## Runtime dependencies
| Package | Licence |
|---|---|
| duckdb, pandera, pandas_market_calendars, python-calamine, ibflex, keyring | MIT |
| numpy, pandas, scipy | BSD-3-Clause |
| pyarrow, exchange_calendars, PyNaCl (libsodium is ISC) | Apache-2.0 |
| python-dateutil | BSD-3-Clause |

## Optional dependencies (installed by the user)
| Package | Licence |
|---|---|
| databento (and dbn) | Apache-2.0 |
| edgartools, polars | MIT |
| statsmodels, hmmlearn, scikit-learn | BSD-3-Clause |
| ruptures | BSD-2-Clause |
| arch (an oracle, or a user-installed package with its own notice) | NCSA-style |

## Ported or adapted
- ssap-pa/tilt-check: MIT, Copyright (c) 2026 ssap-pa; attributed port of the parsers (pinned `aa43eb788d96`).
- csingley/ibflex: MIT, Copyright (c) 2017 Christopher Singley; adapted in `quantwright/statement/ibkr_flex.py` (pinned `9cfc26c574b1`). Licence text below, from github.com/csingley/ibflex, LICENSE.txt.

  ```
  MIT License

  Copyright (c) 2017 Christopher Singley

  Permission is hereby granted, free of charge, to any person obtaining a copy
  of this software and associated documentation files (the "Software"), to deal
  in the Software without restriction, including without limitation the rights
  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
  copies of the Software, and to permit persons to whom the Software is
  furnished to do so, subject to the following conditions:

  The above copyright notice and this permission notice shall be included in all
  copies or substantial portions of the Software.

  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
  SOFTWARE.
  ```
- Skills: credited for ideas only. As built, every skill was written from our own spec text, without copying text or code from any source, so no skill carries an "Adapted from" line and no upstream NOTICE file is carried. The ideas in that spec came from HKUDS/Vibe-Trading, tradermonty/claude-trading-skills, VectorSpell/backtestloop-claude-plugin and agiprolabs/claude-trading-skills (MIT), Blave-TW/blave-agent (Apache-2.0), and a pattern from anthropics/financial-services. A skill later ported from one of them gets its "Adapted from <repo>@<SHA>, <licence>" line and an entry here.

## Development and CI only (not shipped)
pytest, build, cyclonedx-bom (Apache-2.0), skfolio, purged-cross-validation, inspect_ai, inspect_swe, the PyPI publish action, attest-build-provenance; hypothesis (MPL-2.0). Two copyleft tools are used only outside the shipped kit: PineTS (AGPL-3.0, internal CI only) and opentimestamps-client (LGPL-3.0, run as a separate program, never imported or shipped).

## NOTICE files
This repository includes no third-party binaries. Packages that ship a NOTICE file (for example pyarrow) install it with themselves.

## OpenTimestamps
opentimestamps-client (LGPL-3.0) is called as a separate program (`ots`). Nothing imports, vendors or ships it. The ledger verify script checks for a copy the user installed themselves.

## Never bundled
vectorbt (Commons Clause), ArcticDB (BSL 1.1) and nautilus_trader (LGPL-3.0) may only be recipes a user installs themselves. `backtesting` (AGPL-3.0) is never a dependency.

## Licences of this repository
`LICENSE` (MIT, QuantWright) covers the repository. `lens/` carries its own MIT `LICENSE` (holder "The Lens authors"; `lens/AUTHORS` names QuantWright as author of that directory).
