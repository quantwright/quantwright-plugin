# Factor models: pitfalls

Use `statsmodels` regressions on factor returns you downloaded yourself.

1. **Factors are published after the fact.** Check the date a factor series was available, not the date it describes.
2. **Fundamentals are lagged.** Use the filing date, not the period end.
3. **Survivorship.** A universe of today's survivors flatters every factor. Say what the universe was on each date.
4. **Many factors, one winner.** Testing 30 and reporting the one with the best t-statistic is 30 tries. Use a stricter threshold or log the count.
5. **Alpha is relative to your factor set.** Change the set and the alpha changes.
6. **Overlapping returns** inflate t-statistics. Use robust errors (Newey-West) and say so.

Credit: methods from statsmodels (BSD-3-Clause).
