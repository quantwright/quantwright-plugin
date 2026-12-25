# Why live results differ from a backtest

Common causes, roughly in the order worth checking.

1. **Fills.** A backtest fills at the bar's price. Live fills happen at a worse price when the market moves, the size is large or the book is thin.
2. **Costs.** Spread, commission, financing, borrow and data fees are often lower in the test than in the account.
3. **Delay.** The signal is seen after the bar closes, the order is sent after that, and it fills after that. The test often acts on the same bar.
4. **Tries.** The rule you run live was picked from many. The best of many versions overstates the next stretch even with no mistake in the code.
5. **Data differences.** The live feed, session times, adjusted history and roll rules are not identical to the history you tested on.
6. **Rule changes.** A filter added after a bad stretch fits that stretch. It was not tested forward.
7. **Regime.** The market that produced the history may not be the one running now.
8. **Behaviour.** A rule skipped, resized or exited early by hand is a different rule. Compare the trades you took with the rule's trades; the `my-trades` skill shows missed, extra, early and late.
9. **Small samples.** A few live trades cannot tell a worse rule from an ordinary bad stretch. The band shows how long a losing stretch can last under the rule's own history.

Use "your record shows" and name the cause the record points to. Do not name one that the record does not show.
