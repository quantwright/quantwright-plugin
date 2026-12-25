# U.S. Treasury daily par yield curve rates

- **Endpoint:** https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve&field_tdr_date_value=<year> (Download CSV), or the XML feed https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=<year>
- **Cite as:** Source: U.S. Department of the Treasury. Accessed <date>.
- **`available_at` rule:** the business day after the rate date unless the page states the publication time
- **Rate:** light
- **Licence row:** US-government data, CC0 on data.gov ("Daily Treasury Yield Curve Rates", read 2026-12-06); cite Treasury, no endorsement implied (AI tools: allowed; storage: allowed locally; redistribution: cite; no endorsement implied)


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence treasury`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
