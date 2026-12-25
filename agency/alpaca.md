# Alpaca market data (the user's own key; data only)

- **Endpoint:** alpaca-py market data client; free IEX bars from 2016
- **Cite as:** Source: Alpaca Markets, IEX feed. Accessed <date>.
- **`available_at` rule:** bar close time plus the feed's stated delay; bars that close after retrieved_at are dropped
- **Rate:** the user's plan limits
- **Licence row:** verify: the user's own account terms; paper-account keys preferred; data-only toolset (AI tools: verify; storage: verify; redistribution: no)
- **Notes:** Use read-only data calls only. A key that can place orders stays out of any converter.

How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence alpaca`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
