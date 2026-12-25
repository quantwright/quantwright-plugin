---
name: data
description: "Use when the user has a price file, vendor export or messy sheet, asks if data is clean, says its times look wrong or an hour off, or a test needs free public data (yields, CPI, COT, EDGAR facts, factors). Not for a broker statement."
---

# Get data ready

`qwk` keeps a catalogue: each file converted to one shape, its rows counted in and out, its clock checked, its licence noted. It changes copies, never the user's file.

1. `qwk data peek <file>` says what the file is.
2. `qwk data add <file> --recipe auto` takes the usual shapes and asks what it can't tell (`--answer symbol=<symbol>`). Prices in another currency than dollars: `--answer currency=EUR`. For Kibot's or FirstRate Data's files, `--recipe kibot` or `--recipe firstrate` sets the clock and the licence row. To hide years for a last test, add `--seal <date> --study <idea>` now, and don't print the file's rows from that date on, not even to look for errors. It prints where the data went.
3. Any other shape: write a converter from `$(qwk path data-adapter/converter_template.py)`; the contract is one page, `$(qwk path data-adapter/NOTE.md)`. Then `qwk data add <file> --converter <path>`. The verifier runs your converter again on the raw file and compares rows, so put every fill, drop and merge in the drop log. If it refuses, its reason names what to fix.
4. Ask the user where the file came from. A row from `qwk data licences` goes in with `--licence <row>`. Unknown gets the strictest row.

**Facts the checks rely on**
- Bars: `session_date` for daily, else `ts` in UTC nanoseconds at the bar's open, then `open,high,low,close,volume`. Prices unadjusted; splits, dividends and futures rolls go in their own tables (`qwk data adjust`, `qwk data roll`).
- A figure published later than the period it describes (CPI, COT, fundamentals) needs `available_at`, the date it came out. Tests that use the period's date see the future.
- For a list of stocks, include the ones that were delisted: `qwk data universe <members.csv>` says which are missing.

## Check a file
- **Bad bars:** `qwk data-audit <bars file> --venue XNYS` (or `CME_GLOBEX`; `--session eth` for extended hours): gaps, duplicates, bad prices, bars outside the session, and jumps of 30% or more, which can be a split, a roll, a bad print or a real move. For daily bars, any exchange's four-letter code (`--venue XETR` for Xetra) also counts its trading days with no bar; without one, say that missing days weren't checked. Exit 2 means not checked.
- **Wrong clock:** `qwk session-align <bars file> --venue XNYS` finds a constant or daylight-saving error in intraday bars and says which weeks. `--write-aligned <new file>` writes a corrected copy.

## Free public data
`$(qwk path agency/sources.json)` lists sources with their address, release rule, rate limit and licence; `$(qwk path agency)/<source>.md` has the details. When the user named the series and the source, fetch it. When you pick the source, show them which one and its licence row, and get a yes. Write a converter (`kind = "macro"`, `cot`, `fundamentals` or `events`); `qwk data add` checks the table, keeps it and prints its file. Read it there, by `available_at`. EDGAR wants the user's own name and email in the request. FRED allows no storage and no model training, so take yields from the Fed's H.15 file instead. For stock prices: the user's own file, or Alpaca on their own key (`$(qwk path agency)/alpaca.md`).

## Paid data and licences
- Databento downloads through `qwk` (`data get`, `data fetch`) aren't open yet. Until they are, the user downloads the file from Databento and you load it with `qwk data add`. Any other paid download: show the price first and get a yes. Keys go in through `qwk`, not into code.
- Work with totals in chat; print a vendor's rows only when its licence row says `context_ok: yes`.

"Checked" means the verifier confirmed it; "declared" means somebody said so.

No measured gain yet from this skill.
