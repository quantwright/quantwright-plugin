---
name: prop-rules-sim
description: "Use when the user asks whether trades or a strategy would pass a prop firm's evaluation: \"would this pass FTMO\", \"would I survive a 50k account\", drawdown floors, daily loss, best-day caps."
---

# Trades against a prop firm's rules

Take the rules from the firm's own page and give the date you read them: firms change them often. QuantWright's dated list of evaluations is at quantwright.com/docs/prop-firms.

| What they have | What to run | What it answers |
|---|---|---|
| A QuantWright run | `analyze_run` with `analysis: "prop_sim"` | How many of 2,000 simulated paths passed each evaluation in our list |
| A broker statement | `qwk statement --json <statement> --balance <start> --daily <pct> --max <pct> --target <pct>` | Whether the real path reached a limit or the target, and under `luck`, 10,000 reshuffles of the same trades |
| A trade list | `qwk risk-grid --trades <trades.csv> --prop-drawdown <money> --prop-target <money>` | 10,000 reshuffles under a trailing limit (`--prop-trailing static` for a fixed one); `--risk-levels 0.5,1,2` does it at other sizes. Checked: profit target and drawdown limit only. A daily loss limit isn't checked, so a path that breaks one can still count as passed |
| Exact rules, day by day | `qwk prop-rules-sim <file.json>` | The day this one path ended, and which rule ended it |

The last one reads the rules and the days from one file:

```json
{"profile": {"accountSize": 80000, "profitTargetPct": 0.08, "maxDailyLossPct": 0.04, "maxTrailingLossPct": 0.08,
             "minTradingDays": 4, "drawdownType": "static"},
 "days": [[1700], [1200, 500], [-300, 2000], [1700]]}
```

- `days` has one list per trading day: each trade's profit or loss in account money, in the order it closed. For a trade closed in parts, each part counts on the day it closed.
- `drawdownType` is `static`, `trailing-eod` or `trailing-intraday`. Where the firm has the rule, add `hasDailyLossLimit` (false for none), `dailyLossBreach` (`{"action": "pause-day"}` when a breach only pauses the day), `dailyLossFrom` (`{"amountOf": "base"}` for a share of the day's starting balance), `consistencyPct` (best-day cap), `minProfitableDays`, `profitableDayMin`, `trailingLockAt` (`"target"` when the floor stops rising at start plus target).
- `breachOn`, beside `days`, marks days when a rule the walk can't see was broken: news, holding overnight, position size.

All of these read closed trades, so a dip inside a trade isn't seen, and a firm that counts open losses is stricter than the result. Say that with the answer, and say that reshuffles describe past trades.

No measured gain yet from this skill.
