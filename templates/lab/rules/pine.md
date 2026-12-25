---
paths: ["**/*.pine", "pine/**"]
---
Pine code here is the user's own. Do not save TradingView results (chart data, trade lists, metrics) to any file. Showing them in chat is fine.

- **Grids:** no settings search in TradingView: it bans accounts for automated optimisation through outside software (tradingview.com/support/solutions/43000674726). Sweep on QuantWright, through the connector's `run_backtest`, or on the user's own data, each cell counted.
- **Variations:** vary built-in or open-source Pine only.
- **Walk-forward:** make the dates inputs of the script and move them by date.
- **`get_ohlcv`:** it returns at most 5,000 rows per call. Say so when a window is longer.
- **Mode label:** label every result "mode 1" (TradingView's data) or "mode 2" (our data).
- **Chart match:** say "This won't match your TradingView chart" next to any result from our engine.
- **Pine you write or render:** keep the test window as inputs (`input.time` for the in-sample start and the held-out start), so the held-out years are run once, on purpose. Set `commission_type`, `commission_value` and `slippage` in `strategy()` from the user's `.quant/costs.toml`; with no costs file, say the costs are 0 and that a result with no costs overstates the rule. Never write `lookahead = barmerge.lookahead_on`. Say when to turn on Bar Magnifier (now Bar detalization): when a stop or a target can be hit inside one bar. `qwk pine render` writes the window inputs and the fills line; it writes the costs as 0 with a line that says so, for the user to set.
