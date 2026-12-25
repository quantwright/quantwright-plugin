# Ken French data library (user's machine only)

- **Endpoint:** fetched by the user's own machine from the library's download page
- **Cite as:** Source: Kenneth R. French Data Library. Accessed <date>.
- **`available_at` rule:** the date the user downloaded it (retrieved_at); the library has no release calendar, so treat as available after retrieval
- **Rate:** light; one file at a time
- **Licence row:** read 2026-12-23; use it as academics would, to produce summary statistics, charts and figures; the permission may be withdrawn (AI tools: the page doesn't mention AI tools; our reading: your agent may read your own copy; storage: local only; redistribution: no, in any form, including in software that is distributed)


How to fetch: write a converter with the `data` skill. Keep the response in `raw/`, keep `retrieved_at`, and add it with `--licence ken_french`. The verifier refuses `available_at` equal to `as_of` on a lagged series.
