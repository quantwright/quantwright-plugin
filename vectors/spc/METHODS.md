# The weekly control chart: false alarms and detection delay

`arl0-limits.json` is a seeded simulation on Sim markets (`qwk sim`, edge 0, so no edge is planted). Its header names the
kit commit it was generated at. Regenerate: `python -m quantwright.spcsim vectors/spc/arl0-limits.json`. Same seeds, same file.

**Chart.** Weekly log returns (5-bar weeks). The centre and spread are frozen from the first B weeks (mean, sample sd, B = 26, 52
or 104). Every later week is watched; an alarm is a week more than L spreads from the centre, either side.

**ARL0** is the average number of watched weeks to a false alarm, pooled over 4,000 charts of about 364 weeks each (seeds
51800 to 55799): watched weeks divided by alarms. The limits stay frozen, so each chart's alarm rate is constant.

**What it shows.**
- With the true centre and spread known, 3 spreads gives ARL0 near 370 weeks, the normal-theory value (checked within
  Monte-Carlo error).
- With limits estimated from B weeks, the same 3 spreads alarms much more often (the old in-sample rule). To get a stated
  false-alarm rate, use the L in `limits`: the 1 - 1/ARL0 quantile of the pooled standardised weeks.
- `delay` plants a mean shift of 0.5 to 3 true weekly spreads from the first watched week (B = 52) and reports weeks to the
  first alarm, capped at 104 (mean, median, share detected). Larger shifts are found sooner; looser limits find them later.

**The shipped limit.** The limit asked for is an ARL0 of at least 370 weeks with limits frozen from 52 weeks. `shipped.L` in
the JSON is the simulated limit for that, rounded up to 0.05, and a test checks it gives ARL0 of 370 or more on fresh seeds.
Copy line: "If nothing changed, a false alarm about once in 7 years of weekly checks."

**Limits of the study.** Sim weeks are independent and normal. Real weeks have fat tails and clustering, so these L are a
floor, not a promise. The chart is still hidden on cards; this only makes the limits exist for when the data
provider answers.
