# Bureau of Economic Analysis (GDP and others)

- **Endpoint:** https://apps.bea.gov/api/data (the user's own free key)
- **Cite as:** Source: U.S. Bureau of Economic Analysis. Accessed <date>.
- **`available_at` rule:** the release calendar date of each estimate (advance, second, third); vintages are separate rows
- **Rate:** per the agency's limits
- **Licence row:** public domain, cite BEA (AI tools: allowed; storage: allowed locally; redistribution: cite)
- BEA's API terms apply to your key; anything you publish from it needs their notice.


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence bea`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
