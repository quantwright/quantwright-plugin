# SEC EDGAR company facts

- **Endpoint:** https://data.sec.gov/api/xbrl/companyfacts/CIK<10-digit>.json
- **Cite as:** Source: U.S. Securities and Exchange Commission, EDGAR. Accessed <date>.
- **`available_at` rule:** each fact's `filed` date; never the period end
- **Rate:** at most 10 requests a second; a User-Agent with the user's own name and email, never ours
- **Licence row:** public information, free to copy and redistribute (SEC website policy); cite the SEC (AI tools: allowed; storage: allowed locally; redistribution: cite; no SEC mark)


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence sec_edgar`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
