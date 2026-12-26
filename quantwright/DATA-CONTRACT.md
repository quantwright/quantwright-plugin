# The data contract, `qw-data-1`

Every dataset enters the `qwk` catalogue only as contract-shaped data plus a sidecar (`dataset.toml`), passed by the verifier. Three routes make it: a recipe (`qwk data add --recipe <name>`), a converter your agent writes (`qwk data add --converter conv.py <file>`), or a connector inside `qwk` (Databento). Run `qwk data peek <file>` first: TradingView exports and broker statements are routed away before any converter sees them.

## Files

| Kind | Columns |
|---|---|
| `bars` (intraday) | `ts` int64 nanoseconds since 1970 UTC, **bar-open** convention; `open`, `high`, `low`, `close` in the venue's quote units; `volume`; optional `oi`. One symbol per dataset. **Unadjusted only.** |
| `bars` (daily) | `session_date` (YYYY-MM-DD, no time) instead of `ts`. `qwk` derives `available_at` from the venue's session close. |
| `roll_table` | `at` (ISO time) or `ts`, `gap` (= to-contract price minus from-contract price at the roll), optional `from_contract`, `to_contract`. `qwk` builds back- and ratio-adjusted series itself (`qwk data roll`). |
| `corporate_actions` | `ex_date` (YYYY-MM-DD), `type` (`split` or `dividend`), `ratio` (a split's new shares per old: 2 for 2-for-1, 1.5 for 3-for-2), `amount` (cash per share). Beside unadjusted prices; `qwk data adjust <ds> --actions <file> --mode splits\|total` builds the adjusted series. Without this table the card says "dividends unknown". |
| `options_chain` | your own chain: `as_of`, `available_at`, `underlying`, `expiry` (YYYY-MM-DD), `strike`, `right` (C/P), `bid`, `ask`; optional `last`, `volume`, `oi`, `iv`, `underlying_price`. Checked (bid <= ask, rights, strikes, expiries, duplicates) and kept as a table (below). |
| `order_book` | your own book, market by price: `ts`, `side` (B/A), `level` (0 = best), `price`, `size`. Checked (no crossed snapshot, levels in price order) and kept as a table (below). |
| `trades` | the round-trip shape: `entry_ts`, `exit_ts`, `side` (long/short), `qty`, `entry_price`, `exit_price`; optional `symbol`, `pnl`, `risk`. Times: UTC when they name no zone, or with `Z` or an offset, or nanoseconds since 1970. A trade still open at the end has a blank `exit_ts` and `exit_price`: the card values it, the other checks leave it out and say so. A trade closed in parts has a row for each exit, with the same symbol, side, `entry_ts` and `entry_price`: it is one trade, and each part's money still arrives on its own day. Each row then has the `risk` of its own size, not of the whole trade: the parts are added up. When one of the parts can't be read, the trade is left out of the counts and the per-trade figures. In a list with dates and no times, two trades of one day at one price look the same as two parts, so they count as one. For a run closed in parts the card also gives the Monte Carlo band and the prop replay, which the app's `analyze_run` can't give yet. |
| `events`, `fundamentals`, `macro`, `cot` | `as_of` plus a mandatory `available_at`. `available_at = as_of` on a lagged kind is refused unless the sidecar cites the source field (`available_at_source`). Kept as a table (below). |

A table that isn't bars is checked, its rows are counted against the raw file and the drop log, and it is kept as it was written: `qwk data add` prints the file, with its licence and its converter beside it. `qwk data ls`, `verify` and `rebuild` read bars only. When one raw row becomes several (a yield table with a column for each maturity), log the added rows as `split`.

Data files are `.parquet` (preferred) or `.csv` with a header.

## `dataset.toml`

```toml
contract = "qw-data-1"
kind = "bars"
symbol = "ES"                  # or a ticker
source = "kibot"               # where the file came from (free text)
venue = "CME_GLOBEX"           # CME_GLOBEX, XNYS, CRYPTO_24_7, or another name (then: declared, not verified)
bar = "1m"                     # 1m 5m 15m 30m 1h 1d
original_tz = "America/Chicago"
stamp = "close"                # the original file's convention; the data you write is bar-open
price_units = "units"          # the original file's units: units (of its currency), dollars, cents, 1e-9, deci-cents
currency = "EUR"               # optional: the currency the prices are in, when somebody said it
adjustment = "none"            # unadjusted only
continuous = true              # a continuous futures series: needs roll_table
roll_table = "rolls.csv"
retrieved_at = "2026-11-20T10:00:00Z"   # mandatory; bars that close after it are dropped by qwk
data = "bars.parquet"
drops = "drops.jsonl"          # every fill, drop, dedupe or merge, one JSON line each
header_rows = 1                # header lines in the raw file, for qwk's own row count
```

**Never declared:** the **multiplier** (it always comes from `qwk`'s contract-spec table; a sidecar that declares one is refused; `--override-multiplier` is your typed value and shows on the card) and the **licence row** (yours to say with `--licence <row>`; without it a converter's data gets the Unknown, strictest row, and a declared one is ignored).

## The drop log

One line per change: `{"op": "drop" | "dedupe" | "merge" | "fill" | "split", "rows": <n>, "reason": "..."}`. `qwk` copies your input into `raw/`, re-runs the converter on that copy, counts the rows itself and reconciles: rows in, minus drops, dedupes and merges, plus fills and splits, must equal rows out. An unlogged difference refuses the import. Flat zero-volume bars that repeat the previous close count as fills.

## What the verifier checks

The time zone against other candidates (UTC, US Eastern and Central, London, Athens, broker server time, fixed offsets) with the DST gap-week test; the session calendar; bar size; bar-open stamps against the session open; price units against the tick grid and a plausible band; the multiplier against your trades' P&L; roll gaps against the roll table (an adjusted series is refused); look-ahead rules. A back-adjusted or continuous series is refused: its source or symbol saying so (`back-adjusted`, `ES.c.0`, `ES1!`), or a bare futures root such as `ES` running more than 120 days without `continuous = true` and a roll table. A mismatch refuses the import with the reason. A claim the data can't confirm (24/7 crypto's zone, a venue with no session rules) is shown as "declared, not verified" and never counts as a pass.

## Keys

A converter gets a key only through `qwk`'s secrets helper (`--key <vendor>` puts it in `QWK_KEY_<VENDOR>` for that run). A converter that holds a literal key, imports `databento` or calls Databento's hosts is refused.

## The content hash

`data_root` is a Merkle root over one SHA-256 leaf per UTC month, each over a fixed encoding (`qw-leaf-v1`: values as int64 at 1e-9, little-endian, column by column, rows sorted by time). The same bars from CSV or Parquet give the same root; one changed tick changes one leaf. `qwk data verify <ds>` names a drifted leaf; `qwk data rebuild <ds>` re-runs the stored converter on `raw/` and must reach the same root.

## The card's figures

`qwk card --json` works these out from your trade list and, with `--bars`, your bars.

- **Day:** a UTC date that has a bar, from the first to the last date tested, both included. Days with no position count, as a return of 0.
- **Marking:** at each day's last close an open trade is worth its quantity times the move since its entry. On its entry and exit days the real fill prices count.
- **Costs:** charged on the day of the fill they belong to; borrow and financing evenly over the days held. A net `pnl` column doesn't say when its costs were paid, so they fall on the exit day.
- **Daily return:** the day's equity over the day before's, minus 1. The first tested day is measured against the account size. The account size stays fixed.
- **Sharpe:** the mean of the daily returns over their sample standard deviation, times the square root of 252.
- **Max drawdown:** the lowest day-end equity against the highest one before it, starting from the account size. A dip inside a day isn't in it. Without a costs file the card says beside it that no costs are in it.
- **Rows on days the exchange was shut:** they count like any day; the card names them. The exchange is the one you gave with the file (`--venue`); without one, only rows on 25 December and 1 January are named, and not for currencies and futures.
- **Still open at the end:** a trade with a blank exit, or one that exits after the last tested date, is valued at the last tested close with no exit cost, and counted apart from the closed trades.
- **Buy and hold:** the close of the first tested bar to the close of the last one. No test dates, no figure.
- **Without bars:** profit and loss is booked on the exit day, on every weekday from the first to the last date. The card labels its Sharpe and drawdown "from closed trades only; the real drawdown is deeper". Bars that don't fit the trades aren't used, and the card says why.
- **Combining rules:** the stated weights are set again every day.

The test dates come from `start` and `end` in the results file `qwk run` reads, from `qwk record --start --end`, or from `qwk card --start --end`.
