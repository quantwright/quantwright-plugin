# Volatility models: pitfalls

Use `arch` (`arch_model`) directly, or a plain rolling estimate.

1. **Fit on past data only.** A GARCH fitted on the full sample then used to size early trades has seen the future. Refit on an expanding window.
2. **Forecast against what you could know.** Compare each forecast with the realised value after it, never with a smoothed series.
3. **Every model order tried is a try** (GARCH(1,1), GJR, EGARCH, distributions). Log them.
4. **Realised volatility from the same bars you trade** needs the bar to have closed.
5. **Vol targeting hides leverage.** Show the leverage the rule used at its peak.
6. **Parameter instability.** Report how much the fitted values move between windows.

Credit: methods from the arch package (NCSA-style licence, user-installed).
