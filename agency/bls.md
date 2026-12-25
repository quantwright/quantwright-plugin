# Bureau of Labor Statistics public API (CPI and others)

- **Endpoint:** https://api.bls.gov/publicAPI/v2/timeseries/data/<series id>
- **Cite as:** Source: U.S. Bureau of Labor Statistics. Accessed <date>. BLS.gov cannot vouch for the data or analyses derived from these data after the data have been retrieved from BLS.gov.
- **`available_at` rule:** the agency's release calendar date for that month's release, never the reference month
- **Rate:** daily query limits apply; the user's own registration key if they have one
- **Errors:** an answer with status 200 can still hold no data (`REQUEST_NOT_PROCESSED`, for example once the daily limit is reached). Read its `status` and `message` first.
- **Licence row:** public domain, cite BLS and carry its disclaimer (AI tools: allowed; storage: allowed locally; redistribution: cite with access date)


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence bls_fed`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
