# Card fixtures with known answers

Written Mon 21 Dec 2026, against the kit at 90e36fd. All prices are made up. Start capital is 10,000 everywhere.
Written without reading `quantwright/card.py`, `quantwright/stats.py` or their tests, and without running `qwk card`.
What was read: the kit's skills, `quantwright/DATA-CONTRACT.md`, `learn/definitions.toml`, `templates/lab/lab.toml.template`,
`qwk card/record/run/combine/weights/costs/sim --help`, and the timestamp format in `vectors/card/cost-ladder.json`.

## Files

| File | What it is |
|---|---|
| `trades.csv` | `entry_ts, exit_ts, side, qty, entry_price, exit_price, symbol` (+ `pnl` in 07b). Times are UTC with no suffix. |
| `bars.csv` | `session_date, open, high, low, close, volume`. No bar on Good Friday, 29 Mar 2024. |
| `results.json` | `start, end, net, hold, trades`. The last three are the documented runner contract and hold the right answers. |
| `results-dates-only.json` | `start, end` only. **Test with this one too**: a card that copies `net` or `hold` passes the first file without computing anything. |
| `expected.json` | Per figure: `value`, `tolerance`, `old_wrong`, `tells_old_from_new`, and where useful `other_readings` (a definition we could have chosen), `wrong_readings` and `wrong_methods` (never right). Also `daily_equity`. |
| `_check/build.py`, `_check/verify.py` | The two workings. `python3 -I _check/verify.py` re-checks every number. |

`old_wrong` is **my reconstruction** of the old method from the brief ("booked on exit days only"): a trade's whole P&L on its exit day, zero on every other bar day. It was not read from the code.
Where `tells_old_from_new` is false, the old and new figures are equal and that figure only guards against a new fault.

## Definitions

E(t) = 10,000 + P&L banked by day t + open P&L at day t's close. E(0) = 10,000, before the first tested day.

| # | Question | Used here | Documented? | Other reading in the files |
|---|---|---|---|---|
| D1 | Which price marks an open trade | that day's close; the real fill price on the entry and exit day | No ("daily equity" only) | `trough_at_the_days_worst_price` (01, 02) |
| D2 | Drawdown | deepest fall of daily equity below its running peak, over the peak; negative | Yes, `def-max_dd` (the sign is from `templates/artifact/fixtures/card-sim.json`) | - |
| D3 | Does the first peak count the start capital | Yes | No | `peak_starts_at_first_close_not_at_capital` (04, 07a differ) |
| D4 | Daily return | E(t)/E(t-1) - 1 | **Ambiguous**: "daily returns of your equity (on your account size)" | `daily_pnl_over_starting_capital` |
| D5 | Is the first tested day a return | Yes, against the start capital: n sessions give n returns | No | `first_tested_day_gives_no_return` (n - 1) |
| D6 | Deviation, year | sample (n - 1), root 252 | Yes, `def-sharpe` | listed as wrong: `population_deviation`, `root_365` |
| D7 | Flat days | zero returns, over the whole tested range | From the brief, not the docs | listed as wrong: `flat_days_left_out` |
| D8 | Which days exist | the dates with a bar, from start to end, both included | No | `weekdays_with_no_bar_count_as_zero_days` (06) |
| D9 | Simple or log returns | simple | No | `log_returns` |
| D10 | When a cost is charged | on the day of its own fill: entry side on entry, exit side on exit | "per side" is documented, the day is not | `all_costs_on_the_exit_day`, `all_costs_on_the_entry_day` (07a) |
| D11 | A net `pnl` column with no cost split | the gap to the price P&L is charged on the exit day | No | `half_on_entry_half_on_exit`, `all_on_the_entry_day` (07b) |
| D12 | Buy-and-hold | last tested close / first tested close - 1, no costs | Close to close: yes. The tested dates: from the brief | `from_the_close_before_the_start` (05) |
| D13 | A trade open at the end | marked at the last tested close, no exit cost, counted apart from closed trades | No | `open_trade_counted` (08) |
| D14 | Combined drawdown | weights set again every day | No | `weights_set_once_at_the_start` (10) |

If a chosen definition differs, change the expected value to the `other_readings` figure and say so in the docs. Don't widen a tolerance.

Tolerances: 1e-6 for fractions and correlation, 1e-4 for Sharpes. Compare the raw value, before any rounding for display.

## Derivations

Money is in units; qty is 100 unless said, so a price move of 1 is 100.
Shorthand: S = sum of the daily returns, Q = sum of their squares, n = tested sessions.
Sharpe = (S/n) / sqrt((Q - S^2/n)/(n - 1)) x sqrt(252).
Two short cuts: **one** non-zero day in n gives sqrt(252/n). **k equal** gains in n days give sqrt(252 k (n-1) / (n (n-k))).

**01-long-deep-dip.** Long 100 at 100, closes 100 90 80 90 100 110, out at 110.
E = 10000 9000 8000 9000 10000 11000. Drawdown 8000/10000 - 1 = **-20%**. Old: one booking of +1000, so 0.
Returns 0, -1/10, -1/9, 1/8, 1/9, 1/10: S = 1/8, Q = 2/100 + 2/81 + 1/64 = 0.0603164. Sharpe **3.0783**. Old: one non-zero day in 6, sqrt(42) = 6.4807.

**02a-short-same-bars.** The same as a short. E = 10000 11000 12000 11000 10000 9000. Drawdown 9000/12000 - 1 = **-25%**. Old: 9000/10000 - 1 = -10%.
Returns 0, 1/10, 1/11, -1/12, -1/11, -1/10. Sharpe **-2.3966**. Old: -sqrt(42) = -6.4807.

**02b-short-mirrored.** Closes 100 110 120 110 100 90, short from 100 to 90. E is the same as in 01, so **-20%** and **3.0783**. Old: 0 and 6.4807. Buy-and-hold is -10%.

**03-overlapping.** Closes 100 110 120 105 115 110 125. A: long from 100 (day 1) to 115 (day 5). B: long from 120 (day 3) to 125 (day 7).

| Day | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| A | 0 | 1000 | 2000 | 500 | 1500 banked | 1500 | 1500 |
| B | | | 0 | -1500 | -500 | -1000 | 500 banked |
| E | 10000 | 11000 | 12000 | 9000 | 11000 | 10500 | 12000 |

Drawdown 9000/12000 - 1 = **-25%**. Old: 10000, 11500, 12000, so 0. The worse single trade alone gives -15%; adding the two trades' own drawdowns gives -27.5%.
Sharpe **3.8281**, from the returns 0, 1/10, 1/11, -1/4, 2/9, -1/22, 1/7. Old: 7.7884, from 0.15 on day 5 and 500/11500 on day 7.

**04-within-one-day.** Day 1: long 100 to 95 = -500, though the day closes at 102. Day 2: none. Day 3: short 104 to 101 = +300, close 106. Day 4: long 106 to 112 = +600, close 105.
E = 9500 9500 9800 10400. Drawdown 9500/10000 - 1 = **-5%**, old the same. Sharpe **3.5713**, old the same.
Two faults it catches: a peak that starts at the first close gives 0; marking at the day's close and correcting the next day gives 10200 9500 9300 9700, so 9300/10200 - 1 = -8.82%.

**05-bars-past-the-end.** Closes 80 90 | 100 105 94 115 120 | 140 160; the tested dates are between the bars.
Buy-and-hold 120/100 - 1 = **20%**. Whole file 160/80 - 1 = 100%. Only the end cut: 120/80 - 1 = 50%. Only the start cut: 160/100 - 1 = 60%.
The trade goes in at 95 on day 2 (close 105) and out at 112 on day 4 (close 115). E = 10000 11000 9900 11700 11700. Drawdown 9900/11000 - 1 = **-10%**, old 0. Net 17%.
Sharpe **5.3570** on 5 sessions. Old: sqrt(252/5) = 7.0993 on the tested dates, sqrt(252/9) = 5.2915 on every bar in the file.

**06-flat-days.** 28 tested sessions, one trade held from session 10 to 16, with +10% on three days (100 to 110 to 121 to 133.1) and no change on the others.
k = 3, n = 28: 252 x 3 x 27 / (28 x 25) = 29.16, so the Sharpe is **5.4 exactly**. Old: one booking of +33.1%, sqrt(252/28) = 3 exactly.
Only the 7 sessions from entry to exit: 252 x 3 x 6 / (7 x 4) = 162, so 12.7279 (booked at the exit: sqrt(36) = 6). Drawdown is 0 either way.

**07a-costs-per-side.** Closes 100 95 105 110 110, long 100 from 100 to 110, commission 1 per share per side, so 100 each side.
E = 9900 9400 10400 10900 10800. Drawdown 9400/10000 - 1 = **-6%**. Both sides charged at the exit, or no costs at all: -5%. Both at the entry: -7%. Old: 0. Net **8%** (10% with no costs).
Sharpe **4.4064**. The ladder at x0, x1, x1.5, x2: **5.5751, 4.4064, 3.8448, 3.3010**. The old method gives 7.0993 on every rung, because one booking in 5 days is always sqrt(252/5): the old ladder could not show costs biting here.

**07b-net-pnl-column.** The same trade with no costs file and a `pnl` column of 800 against a price P&L of 1000.
E = 10000 9500 10500 11000 10800. Drawdown **-5%**, Sharpe **4.4294**. Half of the gap at each end gives -6% and 4.4064. Net is **8%** under every reading. The drawdown and Sharpe here rest wholly on D11; the net return does not.

**08a-open-no-exit.** Closes 100 110 105 115 91. First trade 100 to 110 = +1000. Second trade: in at 105 on day 3, still open, exit cells blank.
E = 10000 11000 11000 12000 9600. Drawdown 9600/12000 - 1 = **-20%**, old 0. Net **-4%**, old +10%. Sharpe **-0.2392**, old 7.0993. Buy-and-hold -9%.
1 closed trade and 1 open. The contract lists `exit_ts` and `exit_price` as required, so refusing the file with a stated reason is also a fair answer. Dropping the row silently is not.

**08b-open-exit-after-end.** As 08a, but the file runs two sessions on (closes 100, 130) and the trade closes at 130. Every expected figure equals 08a. Old: +1000 and +2500 = +35%, drawdown 0, buy-and-hold +30%.

**09-no-bars.** 100 to 110 = +1000, then 110 to 104.5 = -550, both held over days. Closed-trade drawdown 10450/11000 - 1 = **-5%**. The number is unchanged; the label must contain "closed trades only".
The Sharpe must be **null, with a reason**. A number is wrong; the old way gives 2.1514 (0.10 and -0.05 among 10 weekdays). Buy-and-hold is null (it needs the bars), so `results.json` has no `hold`.

**10-combine.** 68 shared sessions (20 Feb to 24 May 2024), above the 60 the combine skill asks for. Each rule puts all its equity in each trade, and each trade moves on one day only, +10% or -10%, then sits flat until it closes.
Sessions are numbered from 0, the first tested day.

| Rule | Days it moves (+ - + -) | Days it closes |
|---|---|---|
| a | 10, 20, 35, 50 | 12, 23, 38, 52 |
| b | 10, 20, 40, 55 | 13, 22, 43, 57 |

Both mean returns are 0. Marked daily: the sum of products is 2 x 0.01 (days 10 and 20) and each sum of squares is 4 x 0.01, so the correlation is 2/4 = **0.5 exactly**.
Booked at the exits no day is shared, so it is **0 exactly**. (On start capital, D4: 0.50496 and -0.00013.)
If the old series holds exit days only, with no zeros, the two share no dates and combine refuses.
Inverse-volatility weights are 0.5 and 0.5. Combined at those weights: 1.1, 0.99, 1.0395, 1.091475, 1.03690125, 0.9850561875, so the drawdown is 0.9850561875/1.1 - 1 = **-10.4494%**. Old: 0.9900374/1.1025 - 1 = -10.2007%. Weights set once: -10.9%.
Each leg alone has a Sharpe of exactly 0 and a drawdown of 9801/11000 - 1 = -10.9%, old and new alike; the legs only matter together.

## Which figures rest on an undocumented definition

- **On none of them:** net return, buy-and-hold close to close, the closed-trade count in every fixture but 08, and the "closed trades only" label.
- **Drawdown:** D1 everywhere bars are given (except 04); D3 in 04 and 07a; D10 in 07a; D11 in 07b; D13 in 08; D14 for the combined one.
- **Sharpe:** D4, D5, D8 and D9 everywhere. D4 and D5 move it the most: in 03, 3.8281 becomes 2.7002 under D4 and 4.1003 under D5.
- **Correlation:** D4 (0.5 or 0.50496). D5 leaves it at 0.5.
- **Trade count in 08:** D13.

The docs say nothing about a smallest sample for a Sharpe. These fixtures have 4 to 28 sessions (68 in 10), so if the card holds a Sharpe back on short samples, test the figure in the function below that gate and test the gate apart.

Not covered: exposure, slippage, spread, borrow and financing, PSR and DSR, several symbols in one file, intraday bars, partial exits.

## Second working

Every number in every `expected.json`, the wrong and other readings included, was worked out twice.
`build.py` adds up one day's P&L at a time in exact fractions, with a running peak and hand-written sums.
`verify.py` reads the CSV files back, values a cash account at each close in floats, takes the drawdown over all pairs of days, and uses Python's `statistics` module. It stops if any number has no second working.
Both were written by the same author from the definitions above, so they guard against slips of arithmetic, not against a wrong definition. The main figures are also checked against hand values typed in from this page.
