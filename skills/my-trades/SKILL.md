---
name: my-trades
description: "Use when the user brings a broker statement or their own trade history, or trades live worse than the backtest: \"why am I losing\", \"do I follow my rule\", \"how was this week against last\", \"what did news cost me\". Not for a TradingView export."
---

# The user's own trades

**Look before you ask.** List this folder (`ls`): the statement, trade list, bars or backtest is usually there, also when the user doesn't name it. Use what fits the question and say which files you took. Ask for a file only when none fits. A TradingView "List of trades" goes to the `tradingview-data` skill instead of this one.

**Read the file with `qwk statement <statement>`,** not by eye: it reads MetaTrader, NinjaTrader, cTrader, IBKR Flex and plain CSV on this machine and prints the net after commission, swap and tax. Give that net; the profit column on the page leaves those out. With `--json` it gives every round trip (`read.statement.trades`), the week, and limits broken. The user's own limits go in as `--daily <pct> --max <pct> --balance <start>` and `--rules '{"maxTradesPerDay": 3, "noEntryBefore": "09:45"}'`. If it can't read the file, read it yourself and write a trade list.

Then answer the question they asked, with your own analysis and these:
- Written as `entry_ts,exit_ts,side,qty,entry_price,exit_price`, the trades go into `qwk slices --trades <trades.csv>` (one bad hour, day or setup, tested against shuffles), `qwk band --trades <trades.csv>` (is this losing streak normal for them; needs 30 trades), `qwk mae --trades <trades.csv> --bars <bars file>` (how far trades went against them) and `qwk card --json --trades <trades.csv> --capital <amount>`.
- `qwk news-window <statement> --statement-zone <zone> --minutes-before 5 --minutes-after 30`: trades near US releases (BLS, BEA, the Fed). The releases on file start in 2026; for earlier trades look the dates up and give them with `--calendar`.
- `qwk costs from-fills <fills.csv>`: what they really pay, for use in backtests.

**The clock.** Exports often use the broker's server time. An hour's error moves every intraday trade, so settle the zone before you compare anything with a chart, a rule or the news.

**This week against last:** `qwk statement --json <statement> --previous <last week's statement>`. In a lab, `qwk debrief --json` adds what ran since the last debrief and what is due for review; `qwk debrief --record` marks it done.

**Worse live than the backtest?** `$(qwk path pitfalls)/why-live-differs.md` lists the causes, in the order worth checking. Read both records first, the live trades (`qwk statement`) and the backtest's, and check that they are the same rule on the same market. Then match them trade by trade and put a number on each cause they show: worse fills (slippage, not "spread", unless quotes show the spread), costs the test left out, trades skipped or added, size, time held.

## Their trades against their rule
Write the rule down as the `idea` skill says, then:
- **On a market QuantWright serves:** open a study without hidden years over the dates of their trades, `run_backtest`, then `compare_trades` with the `run_id` and `{side, entry, exit}` for each trade (up to 50 a call), and `time_zone` set to their clock. It says for each trade whether the rule takes it, and if not, why. This run reads those days, so a later held-out test on that market won't count for them: say so first. A TradingView export isn't sent there (its terms bar passing it to another service); compare it here.
- **On their own daily bars:** compute the days on which the rule says enter (the day whose close completes the signal) and write them to a CSV, one row a day, column `session_date`. Then `qwk rule-vs-you <trades.csv> --bars <daily bars> --signals <signals.csv>` (a statement works too) counts the trades that follow the rule and lists by date those that don't and the signals not taken. Give its exact count and every date it lists, not some of them, say how you read the rule ("20-day high" as the high of the 20 days before; a rule on the close is entered on the next session, the default, unless the user says they buy at that close), and don't blend several readings into one figure. For a rule frozen as one `qwk` can write out itself (`--family ma_cross`), leave `--signals` out: it then compares exits and prices too, and lists the same dates. For the user's own frozen code keep `--signals`: `qwk` can't replay it, so exits and prices are yours to compare, and you say so.

A trade the rule doesn't take can mean the coding is off, the rule left a choice open, or the trader left the rule. Few trades can't tell a leak from bad luck; say how many there were.

Names, account numbers and addresses stay on this machine: leave them out of anything saved, sent or shared.

No measured gain yet from this skill.
