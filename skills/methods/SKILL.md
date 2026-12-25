---
name: methods
description: "Use before a study of pairs, volatility, regimes, factors, events, seasonality, options, time-of-day slices, position sizing or machine learning (tuning a model): one page each on how that kind of study goes wrong."
---

# How this kind of study goes wrong

One page each, about a minute to read: what fools people, the out-of-sample step that catches it, and which library does the work. Read the one that fits before you write the code: `$(qwk path pitfalls)/<family>.md`.

| Study | Page |
|---|---|
| Pairs, spreads, cointegration | `pairs-cointegration` |
| Volatility forecasts, GARCH | `volatility-models` |
| Regimes, hidden Markov models, change points | `regime-detection` |
| Factors, cross-sections | `factor-models` |
| Earnings, news, index changes | `event-study` |
| Month, weekday, holiday effects | `seasonality` |
| Results by hour, day or setup | `honest-slices` |
| Bet size, Kelly, risk of ruin | `sizing-and-kelly` |
| Cross-validation, walk-forward | `validation` |
| Options | `options` |
| Machine learning | `validation`, and the trial counter below |
| What a good-looking result can hide | `how-this-can-be-fooled` |
| Live or paper differs from the test | `why-live-differs` |

**Tuning a model:** every setting tried is a try. `$(qwk path recipes/ml/trial_counter.py)` logs each one from Optuna, scikit-learn's searches or LightGBM; without it, a search of 200 settings can count as one. Use it or `tries` in `results.json`, not both.

Bet size on the user's own trades: `qwk kelly --trades <trades.csv> --kelly 0.25,0.5` shrinks the edge for the tries before it applies the formula; the trade list needs a `risk` column.

No measured gain yet from this skill.
