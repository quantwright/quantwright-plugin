---
name: check
description: "Use when a backtest or result needs testing: \"is this real\", \"too good to be true\", \"am I overfitting\", \"does it survive costs\", \"how many more trades\", look-ahead, walk-forward, the held-out test, or to freeze a rule before trading it."
---

# Check a result

**Tries made outside this lab count too.** If the user hasn't said how many, ask once. Log them: `qwk tries-declared <n> --study <idea>`; the larger of the typed and logged number is used. If a screener picked the symbol, the symbols it scanned are tries too.

## Which command for which question

| Question | Command | Good to know |
|---|---|---|
| Can the code see the future? | `qwk lint <file>` on every strategy file, then `qwk leak-probe --bars <bars file> -- <runner command with {bars} and {trades}>` | The probe re-runs the backtest on bars cut at its own entries. A trade still open when the bars end needs an empty exit, or the last bar as its exit |
| How much is luck, after all the tries? | `qwk card --json latest --study <idea> --capital <amount> --bars <bars file>`: `metrics.dsr`, `tries`, `series.dsr_vs_n` | `metrics.dsr` sets the Sharpe against the best that this many lucky tries would give: about 0.5 is luck, 0.95 the usual bar. It isn't the chance that the edge is real. `null` until a try is logged, and after a found look-ahead |
| What would erase it? | `qwk snooping erase --trades <trades.csv>` | More tries, more cost, or the few best trades gone |
| Is the best version better than its siblings, or luckier? | `qwk snooping grid --study <idea> --capital <amount>` and `qwk snooping pbo --study <idea> --capital <amount>` | `pbo` needs 11 or more versions over the same 160 or more days |
| Does the choice hold when it's made again on each stretch? | `qwk validate --study <idea> --method walk-forward --capital <amount>`, or `--method purged-cv --purge-days <n>` | Purge at least the longest hold |
| Do small changes break it? | `qwk robustness rows <run> --json` | One bar later, 30 days later, an hour either way. Each is logged, none is a try. The run needs its bars: `--bars` on `qwk run`, or `qwk record --label <version> --study <idea> --trades <trades.csv> --bars <bars file> --start <first date> --end <last date> --capital <amount> --code <strategy.py>`. When versions differ only by a setting, add it as `--params '{"stop": 2}'`, or they count as one |
| Does it survive costs? | `series.cost_ladder` on the card, once `.quant/costs.toml` exists (`qwk card` finds it) | At 0, 1, 1.5 and 2 times the costs, never on prices that already carry them. Layout: `costs.md` beside this file |
| Does one weekday, hour or setup carry it? | `qwk slices --trades <trades.csv>` | Tested against shuffles, so a lucky Tuesday reads as one |
| How long can it lose for? | `qwk band --trades <trades.csv>`; how far trades went against it: `qwk mae --trades <trades.csv> --bars <bars file>` | Real losing streaks run longer than the band: shuffling breaks clusters |
| How many more trades until I know? | The card's `series.trades_needed` | By size of true edge. Usually hundreds. |
| How small a leak would these checks catch? | `qwk floor look-ahead <bars file>`; `qwk sim --leak --check` shows a planted leak being caught | Smaller can pass |
| The hidden years are used up. What now? | `qwk forward-check run --trades <trades.csv> --registered-at <date>` | Only trades after that date count |
| Put a rule on record before trading it (freeze) | `qwk rule-freeze`, then `qwk court send` each week with the figures from `qwk fills court` | Needs an API key and `freeze_strategy` in the connector's tools: `docs/freeze-a-rule.md` in the plugin. Without them, `qwk forward-check run` from a noted date proves nothing to others |
| Is a result someone sent true (a `qwk` zip)? | `qwk verify bundle.zip --data <their copy>`, then run its rule yourself | Its `log.json` lists the versions they tried |
| Is the user's data on QuantWright too? | `qwk route <symbol> <bar size> <first date>:<last date>` | Then `idea` runs it there, with a grade |

No lint sees these: a fill at the close of the bar that gave the signal, a pivot used before the bar that confirms it, a report used from its period instead of its release, a scaler fitted on the whole sample.

## A second reader
When you wrote the code from a written rule, let the `reviewer` helper read it before the hidden years are opened: it finds where code and rule differ. Its whole prompt is the output of `qwk review-packet --spec <spec> <strategy.py>` (add `--prereg <question.md>` if there is one), so it sees no result. The `kill-tester` helper tries to break the result. A finding you dismiss gets its reason in writing.

## The held-out test
Run it on the version you would keep: it can't be undone. `run_held_out_test` runs once per account and market group until a new window opens (`renews_from` in `hold_out_state` gives the date, one-symbol runs, not on `SIM-`), with the same costs as the run it tests. Under 10 trades it gives no figures and is still used up; `hold_out_estimate` says how many to expect. On own data: run the kept version over the hidden dates; qwk logs the look. A change made afterwards has not been tested out of sample.

No measured gain yet from this skill.
