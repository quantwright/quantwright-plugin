# Seasonality: pitfalls

1. **Slicing finds patterns in noise.** Twelve months, five weekdays and 24 hours are 41 looks. Each slice dimension is a try.
2. **Compare with a shuffle**, not with zero. Shuffle whole days for weekday effects and within each day for hour effects.
3. **Calendar effects move.** A month effect that vanished in the latest years has probably vanished.
4. **Time zone and daylight saving** change which bar is "the open". State the zone and check the weeks the clocks change.
5. **Holidays and half days** carry different volume. Do not mix them without saying so.
6. **A filter from a slice is a new version.** Log it before testing it.

Credit: methods from statsmodels (BSD-3-Clause).
