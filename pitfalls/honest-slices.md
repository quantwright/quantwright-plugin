# Honest slices: pitfalls

Breakdowns by weekday, hour, setup and so on are easy to over-read.

1. **Look at the largest difference only after correcting for how many you looked at.** The reference test is Westfall-Young max-T on a Welch statistic with 10,000 seeded permutations; weekday slices shuffle whole days, other slices shuffle within each day.
2. **Minimums:** 30 trades in the slice and 30 in the rest. A smaller slice shows "too few" and still counts as looked at.
3. **On a backtest, each slice dimension is logged as tries**, because a filter built from a slice is a new version.
4. **Not for TradingView results or exports.** Use your own broker statements or own-data backtests.
5. Say "your record shows"; do not say "trade only on Tuesdays".
