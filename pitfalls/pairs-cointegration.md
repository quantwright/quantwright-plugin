# Pairs and cointegration: pitfalls

Use `statsmodels` (`coint`, `OLS`, `adfuller`) directly. This page is what goes wrong.

1. **A pair found in-sample is a try.** Scanning N pairs and keeping the best is N tries. Log the scan size with `qwk record`.
2. **Re-test out of sample.** A cointegration test that passes on the years you searched must be run again on years the search never saw. Many pairs pass once and fail again.
3. **The hedge ratio uses the future if you fit it on the whole sample.** Estimate it on a rolling or expanding window that ends before each trade.
4. **Entry thresholds fitted to the spread are tries.** Each z-score band you tried counts.
5. **Costs and borrow.** Two legs cost twice. Short legs may not be available or may cost to hold; say what you assumed.
6. **Structural breaks.** A relationship that held for years can end. Check the spread is still stationary on the latest window before trusting a past result.

Credit: methods from the statsmodels project (BSD-3-Clause).
