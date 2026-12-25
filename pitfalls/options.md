# Options on your own chains: pitfalls

For option chains you supply yourself (a file from your broker or data vendor). The kit does not provide options data.

1. **A quote is not a trade.** Mid prices on wide or stale quotes were not available to you. Use bid for sells and ask for buys, or state the haircut.
2. **Stale and crossed quotes.** Drop rows with a bid above the ask, zero bid, or a timestamp older than the underlying's. Say how many were dropped.
3. **Implied volatility is a model output.** It depends on the rate, dividend and day-count you assumed. Write them down. A different input gives a different number.
4. **Survivorship in strikes and expiries.** Chains that list only contracts that exist today leave out ones that were listed and expired. Check that history includes expired contracts.
5. **American versus European.** Early exercise and dividends change prices near the money for American options on dividend payers.
6. **Pin risk, assignment and expiry.** A backtest that holds to expiry must say what it assumed about exercise and settlement, and the fee for it.
7. **Fill assumptions dominate small edges.** A multi-leg order does not fill at the sum of mids. Test the rule at the worst reasonable fill and look at the change.
8. **Greeks are local.** Delta and vega describe small moves. Do not use them to describe a large gap.
9. **Few separate trades.** Weekly or monthly expiries give few trades that do not overlap. Overlapping positions are not separate samples.
10. **Each strike, expiry or delta filter is a try.** Log them with `qwk record`.
11. **Licensing.** Your chain file stays on your machine. Do not send contract rows to the server or paste them into a shared document unless the vendor's terms allow it.

Contract shape (what the kit asks of an options file): `ts, underlying, expiry, strike, right (C or P), bid, ask, last, volume, open_interest, available_at`.
