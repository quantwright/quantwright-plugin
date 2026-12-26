---
name: tradingview-data
description: "Use before any call to TradingView (compile, backtest, trying settings until one works), for a \"List of trades\" export, and for what their connection can read (COT, FRED, open interest, funding), also in their own Pine."
---

# Working with the user's TradingView

Results from the user's own TradingView stay in the chat. Don't save them to a file, don't send them to QuantWright in any field of a call, and don't use them to train, test or benchmark a model. The kit checks for this before a write or a call, but it can't recognise everything, such as a result the user pastes in or brings from an earlier session. TradingView's terms (§27.3) bar storing what its connector returns systematically, passing it on, training or testing models on it, and automated trading with it. Keeping all of it out of files is our own, stricter rule.

**Settings searches don't run in TradingView.** Its help page (tradingview.com/support/solutions/43000674726) says automated optimisation through outside software isn't allowed, and TradingView bans accounts for it. Tell the user that when they ask for one. So a sweep, or "keep trying until it's good", runs on QuantWright (the `idea` skill) or on the user's own data. A single backtest, or a fix so that a script compiles, is fine. With hidden years set, give a TradingView backtest dates that end before them. Without dates it shows the hidden years, so ask the user first.

**Never retry a `compile_timeout`:** repeats can block the user's Pine for an hour. Make the script lighter first: fewer loops and data requests, `math.sum` and the `ta.` functions in place of loops (there is no `ta.sum`).

## A trade list from the Strategy Tester
In TradingView: Strategy Tester, the ⌄ menu, Download…, "Download list of trades". Ask for the file's path and whether the account is personal or business, then `qwk import tv-csv <file> --account <personal or business>`. It reads the file in place, keeps no copy and prints totals.
- Add `--costs .quant/costs.toml`, and `--tries-declared <n>` for the versions they tried.
- `--compare <their trade list>` lines it up with the user's own backtest of the same rule.
- To explain it ("why am I losing?"), go on from those totals with a short script of your own that reads the file and prints totals by hour, day or side. `qwk slices`, `qwk band`, `qwk mae` and the card refuse this file, because we keep no copy of it. They do read a trade list of the same rule run on the user's own bars.

If TradingView refuses dates ("plan_limit"), the plan has no Deep Backtesting: run the dated test on QuantWright. Prices differ a little between the two, so the results won't match trade for trade.

## What the user's connection can read
When they ask, try it on their connection and answer yes or no with a rough depth:
- history for a `COT:` symbol, a `FRED:` symbol, an `_OI` symbol and a crypto funding metric, through `get_ohlcv` (at most 5,000 rows a call) and through a short script;
- a backtest on a spread symbol such as `ES1!-ES2!`;
- whether a `FRED:` value sits on its release date or on the date it describes. On the second, a test sees the future.

It describes their plan today.

TradingView keeps the details of a strategy's latest 9,000 trades and drops the older ones, except in Deep Backtesting: a longer trade list starts in the middle.

## Data in their own Pine
The `templates/` folder beside this file has `carry`, `cot`, `crypto-derivatives`, `crypto-flows`, `finra-short` and `footprint-delta-poc`. Copy one into `pine/`.
- They import TradingView's own `Request` library; take its version number, and any metric name, from the library's page. `request.seed` and `request.quandl` don't work in Pine.
- The first lines say how many of the 40 data requests (64 on Ultimate) each uses. Lines marked `optional` can go when that is too many.
- Each value is held back until it was published, by days worked out, not looked up: the user types the days for a FRED series, COT waits 8 (reports come out on Wednesday and Friday since 16 December 2026), on-chain figures 3 bars, FINRA one. What crypto-derivatives and footprint show isn't held.
- We ran them on TradingView on 25 December 2026. `qwk lint <file>` finds known look-ahead lines.

No measured gain yet from this skill.
