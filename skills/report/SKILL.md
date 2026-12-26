---
name: report
description: "Use when the user wants a result as a file: a tear sheet, a report, a one-page summary, a chart page to share, or a bundle that lets someone else check the figures."
---

# A result as a file

The kit's page fills every figure from the card, so what is shared can be traced to a run. Your own charts and pages are fine too: take the figures from the card.

A script you hand over ("run it yourself") names in its first lines what it needs: the Python version, the packages with their install line, the data files. When one is missing it says which and how to get it, instead of a traceback. Run it once in a fresh environment (`uv run --no-project --with <packages> python <script>`) before you call it ready.

## A tear sheet (one HTML file, prints to PDF)
1. `qwk card --json <run> --capital <amount> --bars <bars file> > card.json`. Without bars its Sharpe and drawdown come "from closed trades only; the real drawdown is deeper"; keep that line with them. How each figure is worked out: `$(qwk path quantwright/DATA-CONTRACT.md)`, "The card's figures".
2. `qwk artifact footer card.json > footer.html`, then `qwk mode2-preview card.json > preview.html`, then `qwk artifact join footer.html card.json out.html preview.html`.
3. Add your own words, pointing at the figures ("see the Sharpe tile"). `qwk artifact check out.html` finds a number that isn't the card's.

The page has the equity curve with its drawdown, costs at 0 to 2 times, walk-forward, the deflated Sharpe against tries, results by year and by volatility, and the tries and hidden years.

A QuantWright server run has no card here: its own result has a `card_url`, and `share_result` makes a link.

## A bundle someone else can check
`qwk commitment make --run <run> --dataset <dataset> --code <strategy.py>` fingerprints the run (`qwk data ls` shows the dataset's id), then `qwk export <run> --out bundle.zip --code <strategy.py>` packs the card, code, hashes and log, never the prices. The other person adds their own copy of the prices with `qwk data add` and runs `qwk verify bundle.zip --data <their copy>` on the `bars.parquet` that makes. "data, code and record agree" means the record fits their data and this code. It says nothing about whether the strategy is good.

## What may go in
- Prices and trade rows from a vendor's file stay out unless its licence row allows it (`qwk data licences`).
- TradingView results stay in chat and out of saved files (our rule; TradingView's terms bar storing them systematically, §27.3).
- A page hosted on claude.ai counts as publishing: any prices on it need a licence row that allows passing them on.
- QuantWright's market data: the result's figures as text, no curve or price rows, and no Tiingo price series into a model (the data licence).
- Give the number of tries next to any "best of" figure. A local file can be edited; a server link is what someone else can rely on.

No measured gain yet from this skill.
