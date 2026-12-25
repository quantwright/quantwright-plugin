# CFTC Commitments of Traders (static files first)

- **Endpoint:** https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm (historical compressed files)
- **Cite as:** Source: U.S. Commodity Futures Trading Commission, Commitments of Traders. Accessed <date>.
- **`available_at` rule:** as_of up to 8 December 2026: the Friday 15:30 US Eastern release after the Tuesday as_of. From 14 December 2026 twice a week: Monday as_of on Wednesday, Wednesday as_of on Friday, both 15:30. Holidays delay a release by a day or two, shutdowns by weeks, and so did the attack on ION's software (reports due 3 February to mid-March 2023): take the date from the CFTC's release schedule or a later one, never an earlier one
- **Rate:** light
- **Licence row:** public domain per the CFTC web policy, cite the CFTC (AI tools: allowed; storage: allowed locally; redistribution: cite)


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence cftc_cot`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
