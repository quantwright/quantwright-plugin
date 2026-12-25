# Bring your own data: the one-page note

Every dataset enters the catalogue only as contract-shaped data plus a sidecar, passed by the verifier. Three routes make it: a recipe (`qwk data add --recipe`), a converter your agent writes, or a connector that stays in `qwk` (Databento, the agency sources).

## Contract in brief
- **Bars:** `ts` int64 ns UTC at bar open; open, high, low, close; `volume`; optional `oi`; one symbol per dataset; unadjusted only. Daily bars carry `session_date`.
- **Roll table** for futures; **corporate-actions table** for stocks. Without actions the card says "dividends unknown".
- **Trades or fills:** the round-trip shape /check reads.
- **Events, fundamentals, macro, COT:** `as_of` plus `available_at`. Kept as a table: `qwk data add` prints the file to read. One raw row that becomes several is logged as `split`.
- **`retrieved_at`** is required.

## Sidecar `dataset.toml`
Declares source, venue or calendar, bar size, original time zone, stamp convention, price units, roll method, converter path and hash. It never declares the multiplier or the licence row.

## What a converter writes
`converter_template.py` is a working skeleton. qwk runs it as `python -I converter.py <one raw file> <empty out folder>`, and it writes `dataset.toml`, `bars.parquet` and `drops.jsonl` (one line per drop, dedupe, merge, fill or split, with `op`, `rows` and `reason`). Two fields are easy to miss: `header_rows` (header lines in the raw file; qwk counts the rows in from it) and `rows_in` (declare it only when qwk cannot count your raw format; it is then shown as declared, and qwk has not counted it). Rows in, minus those removed, plus those added, must equal the rows written, or the import is refused.

## What the verifier checks
Time zone against the other candidates, session calendar, bar size and units, roll gaps, look-ahead rules, and that your converter reproduces the import from `raw/`. A mismatch refuses the import with a reason. A claim the data cannot confirm is shown as "declared".

## Words
Data claims are **checked** or **declared**. A seal is **sealed** (done at download by `qwk`) or **self-sealed** (data your agent fetched).

## Money
Converters never call a paid host. `qwk` prints a quote and a confirmation link; only the user can approve spend. Set Databento's monthly limit in Databento's own portal.

## Rebuild
Keep API responses in `raw/` and the converter under the dataset. A rebuild from `raw/` plus the converter must give the same `data_root`.
