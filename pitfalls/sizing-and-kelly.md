# Sizing and risk grid: framing

General maths on the user's own inputs; not a recommendation of any size.

1. **The risk grid** replays the user's past trades at risk levels the user typed, and shows counts out of the replays run, unsorted, with no row marked. It is a described past.
2. **Kelly**, if the user asks, is computed on the shrunk estimate of the edge, not the raw backtest, with two warnings said every time: a backtest overbets (the best of many tries overstates the edge), and Kelly ignores a trailing drawdown rule.
3. **Never say what size to trade.** Show what the arithmetic gives for the numbers typed, and what it assumes.
4. **No forecast of passing.** A count of simulated paths that passed is not a forecast; it assumes future trades look like past ones.
5. **The command:** `qwk kelly --trades <file> --kelly 0.25,0.5` shows the formula's figure on the shrunk estimate for the multiples you type, with both warnings.
