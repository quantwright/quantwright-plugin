# Dated sources: re-read before each kit release

Every row below was read on a date. Before a kit release, re-read each source and either update its date or change the row.

| What | File | Read | Re-read before release |
|---|---|---|---|
| The sample firm news rules (Example Firm A to H, made-up values: 9 rows with a stated window, plus the no-restriction and unknown rows) | `quantwright/data/firm_news_rules.csv` | 2026-12-06, invented for the sample | No real firm's values ship here; users bring their own file. Re-read each firm's own page for your own rows. |
| US agency release calendar (BLS, BEA, FOMC) | `quantwright/data/us_agency_calendar.csv` | see each row's `date_read` | Yes: extend past the last row. |
| Vendor licence rows | `quantwright/data/licences.toml` | see each row's `date_read` | Yes: any row still "verify" blocks its vendor in the AI context. |
| Agency endpoints and licence rows (EDGAR, H.15, Treasury, BLS, BEA, COT, FRED, French, Alpaca) | `agency/` | 2026-12-06 (French 2026-12-23), each against the agency's or vendor's own pages. Changed: Treasury's endpoint (the old page is gone) and its row, CC0 on data.gov; BLS's required statement in its citation (BEA's API terms ask an application built on the API to show BEA's own not-endorsed notice; the kit's row keeps the plain citation, so a converter or report that shows BEA data should add that notice); the SEC's own words on copying; H.15's Data Download Program end dates. French's page now carries terms: use as academics would, no redistribution in any form, including in software that is distributed, and the permission may be withdrawn. Alpaca (its market-data agreements were not read) stays "verify" | Yes: H.15's preformatted packages end 31 March 2027 and the Data Download Program page 1 July 2027; move the H.15 rows to the release pages' XML before then. |
| Vendor licence rows Alpha Vantage, Dukascopy, Sierra Chart, TradeStation | `quantwright/data/licences.toml` | 2026-12-02; re-read 2026-12-06, each row still matches its terms page (Alpha Vantage's terms also bind its FRED-sourced endpoints to the FRED API terms, as the row's attribution says) | Yes: re-read each terms page. |
| Kit errata | `quantwright/errata.json` | `as_of` | Yes: date it on release. |
