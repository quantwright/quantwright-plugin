# Conformance vectors

Each file is a Sim input with its seed and our published expected value for one statistic, to 1e-9 where the value is exact. Anyone can recompute them: `qwk vectors check vectors/`. A failing vector names the statistic, the file and both values.

Covered so far: the court in `court/` (the e-value kernel, the shrunk claim, trades still needed, the frozen statistics, the served ledger rows and state lines, the /check calculator, the matched baseline's draws and ISO weeks; `quantwright/court.py`), the normal CDF (the server's Abramowitz-Stegun form), the deflated Sharpe at N (with the PSR, skew and excess kurtosis behind it), the minimum track record length (labelled "MinTRL (fixed sample, 95%)", never "trades needed"), the expected maximum Sharpe of N tries, the combined number of tries, PBO by CSCV, the losing streak and time underwater, and max drawdown. Also the data-snooping checks on a grid (`quantwright/snooping.py`: White's Reality Check, Hansen's SPA, the Romano-Wolf stepdown, the Model Confidence Set and the haircut Sharpe) and the mechanism control. Their bootstrap p-values are counts of draws from numpy's `default_rng(seed)`, so another language needs the same generator and draw order to match them; the haircut Sharpe values don't depend on the draws.

Not yet covered: the cost ladder, Monte Carlo percentiles (they depend on the random generator, so another language needs the same generator first), the Lens rows and the prop replay distribution.

Inputs are synthetic (`PROVENANCE.json` lists every generator parameter). See `DATA-NOTICE.md`.
