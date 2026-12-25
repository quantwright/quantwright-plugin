# Regime detection (HMM, change points): pitfalls

Use `hmmlearn` and `ruptures` directly.

1. **A full-sample HMM fit is look-ahead.** The states were chosen knowing the whole history. Fit on a window that ends before the bar, refit forward.
2. **Labels switch.** State 0 in one fit may be state 1 in the next. Order states by a rule you set before looking (for example, by volatility) each time.
3. **Change points found with the whole series are look-ahead.** PELT and similar methods see both sides of the break. Online detection is the honest version; say how many bars of delay it needs.
4. **The number of regimes is a try.** Two, three and four states each count.
5. **A regime filter on a rule is a new version of the rule.** Log it.
6. **Terciles of volatility** must use an expanding window, not the full sample.

Credit: methods from hmmlearn (BSD-3-Clause) and ruptures (BSD-2-Clause).
