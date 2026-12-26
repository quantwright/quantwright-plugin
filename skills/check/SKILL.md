---
name: check
description: "Use when a backtest or result needs testing: \"is this real\", \"too good to be true\", \"am I overfitting\", \"does it survive costs\", \"how many more trades\", look-ahead, walk-forward, the held-out test or hidden years, or to freeze a rule."
---

# Check a result

**Tries made outside this lab count too.** If the user hasn't said how many, ask once. Log them: `qwk tries-declared <n> --study <idea>`. Symbols a screener scanned are tries too.

**Say a check is done only when it is.** "Not checked" (exit 2) means it found nothing out: tell the user which check and why. What you see in the code yourself is your own reading: quote the line, never call it the command's result.

## Which command for which question

| Question | Command | Good to know |
|---|---|---|
| Can the code see the future? | `qwk lint <file>` on each strategy file, then `qwk leak-probe --bars <bars file> -- <runner command with {bars} and {trades}>` | It re-runs the backtest on bars cut at its own entries. A trade still open at the end needs an empty exit or the last bar |
| How much is luck, after all the tries? | `qwk card --json latest --study <idea> --capital <amount> --bars <bars file>`: `metrics.dsr`, `tries`, `series.dsr_vs_n` | The Sharpe against the best that so many lucky tries would give: about 0.5 is luck, 0.95 the usual bar. Say it with the card's `luck.dsr`: it isn't the chance of an edge. `null` until a try is logged, and after a found look-ahead |
| What would erase it? | `qwk snooping erase --trades <trades.csv>` | More tries, more cost, the best trades gone |
| Is the best version better than its siblings, or luckier? | `qwk snooping grid --study <idea> --capital <amount>` and `qwk snooping pbo --study <idea> --capital <amount>` | `pbo` needs 11 or more versions over the same 160 or more days |
| Does the choice hold when made again on each stretch? | `qwk validate --study <idea> --method walk-forward --capital <amount>`, or `--method purged-cv --purge-days <n>` | Purge at least the longest hold |
| Do small changes break it? | `qwk robustness rows <run> --json` | A bar, an hour or 30 days off. Logged, not a try. The run needs its bars: `--bars` on `qwk run`, or `qwk record --label <version> --study <idea> --trades <trades.csv> --bars <bars file> --start <first date> --end <last date> --capital <amount> --code <strategy.py>`. Versions that differ only by a setting need `--params '{"stop": 2}'`, or they count as one |
| Does it survive costs? | `series.cost_ladder` on the card, once `.quant/costs.toml` exists (`qwk card` finds it) | At 0, 1, 1.5 and 2 times the costs, never on prices that already carry them. Layout: `costs.md` here |
| Does one weekday, hour or setup carry it? | `qwk slices --trades <trades.csv>` | Tested against shuffles |
| How long can it lose for? | `qwk band --trades <trades.csv>`; how far trades went against it: `qwk mae --trades <trades.csv> --bars <bars file>` | Real losing streaks run longer |
| How many more trades until I know? | The card's `series.trades_needed` | By size of true edge. Usually hundreds. No capital given? Take a round amount, say so |
| How small a leak would these checks catch? | `qwk floor look-ahead <bars file>`; `qwk sim --leak --check` catches a planted leak | Smaller can pass |
| Hidden years used up? | `qwk forward-check run`, as below | Only trades after that date count |
| Freeze a rule before trading it | `qwk rule-freeze`, then `qwk fills court --send` each week | How: `docs/freeze-a-rule.md`. Needs an API key. Most own prices get no verdict; say so. **No `freeze_strategy` in the tools?** Say freezing is off for now, and offer: note today's date, then `qwk forward-check run --trades <trades.csv> --registered-at <date>` judges what follows; it proves nothing to others |
| Is a `qwk` zip someone sent true? | `qwk verify bundle.zip --data <their copy>`, then run its rule yourself | Its `log.json` lists the versions they tried |
| Is this data on QuantWright too? | `qwk route <symbol> <bar size> <first date>:<last date>` | Then `idea` runs it there |

No lint sees: a fill at the close of the bar that gave the signal, a pivot used before the bar that confirms it, a report used from its period instead of its release, a scaler fitted on the whole sample.

## A second reader
When you wrote the code from a rule, let the `reviewer` helper read it before the hidden years are opened, also when the user says "open it": it finds where they differ. Its whole prompt is the output of `qwk review-packet --spec <spec> <strategy.py>` (add `--prereg <question.md>` if there is one): it sees no result. `kill-tester` tries to break the result. A finding you dismiss gets its reason in writing.

## The held-out test
Run it on the version you would keep: it can't be undone. `run_held_out_test` runs once per account and market group until a new window opens (`renews_from` in `hold_out_state` gives the date, one-symbol runs, not on `SIM-`), with the same costs as the run it tests. Under 10 trades it gives no figures and is still used up; `hold_out_estimate` says how many to expect. On own data: run the kept version over the hidden dates; qwk logs the look. A later change is untested out of sample.

No measured gain yet from this skill.
