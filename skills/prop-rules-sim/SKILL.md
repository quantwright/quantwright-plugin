---
name: prop-rules-sim
description: "Use before asking what \"this\" is, when the user asks whether trades or a strategy would pass a prop firm's evaluation: \"would this pass FTMO\", a 50k account, daily loss, best-day caps."
---

# Trades against a prop firm's rules

**Look in the folder first** (`ls`). "This" is usually a trade list or a statement lying there: say which file you take. Ask for trades only when there is none.

Then ask the user to open the firm's own page and paste or type its rules, and note the date: firms change them often. Don't open or search a firm's page yourself, as most firms' terms forbid reading it by program. Wait for their rules before you run anything on their own trades; never fill in a target or a limit from memory. quantwright.com/docs/prop-firms lists the evaluations we know, with dates and links to the firms' pages, not the figures.

| What they have | What to run | What it answers |
|---|---|---|
| A QuantWright run | `analyze_run` with `analysis: "prop_sim"` | How many of 2,000 simulated paths passed each evaluation in our list |
| A broker statement | `qwk statement --json <statement> --balance <start> --daily <pct> --max <pct> --target <pct>` | Whether the real path reached a limit or the target, and under `luck`, 10,000 reshuffles of the same trades |
| A trade list | `qwk risk-grid --trades <trades.csv> --prop-drawdown <money> --prop-target <money> --prop-daily <money>` | 10,000 reshuffles under a trailing limit (`--prop-trailing static` for a fixed one); `--risk-levels 0.5,1,2` does it at other sizes. With `--prop-daily` it also counts the paths that reach the daily loss limit, and adds the largest size at which none of the user's days does. Without it no daily limit is checked |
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

**Answer with every size you tried.** For each: how many of the 10,000 orders passed, reached the daily limit, broke the drawdown limit or did none of these, and the size the tool added. Read all of it from the table: don't work out the daily limit yourself, as a day that breaks it doesn't undo a pass that came before. The one real order is a single path: that it fails says nothing about the others, so never turn it into "no size works".

All of these read closed trades, so a dip inside a trade isn't seen, and a firm that counts open losses is stricter than the result. Say that with the answer, and say that reshuffles describe past trades.

No measured gain yet from this skill.
