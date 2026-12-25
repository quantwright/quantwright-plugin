---
paths: ["data/**"]
---
Raw vendor files stay out of git. Do not print rows of a licensed dataset: aggregates only unless the dataset's licence row is `context_ok`. Do not call a paid vendor's host from a converter; paid downloads go through `qwk`.

## Local-use licence table
Guidance, not legal advice. "Verify" marks a cell not yet settled on primary text.

| Vendor | AI tools on your own copy | What may reach our server | Status |
|---|---|---|---|
| **Kibot** | allowed: its terms allow AI tools on the user's own copy | aggregate results ("statistics and backtest summaries") per its terms: registrations, hashes, dates, counts; never prices or trade rows | see `licences.toml` |
| **Databento** | allowed for a user who doesn't redistribute | **grey:** its Exchange Data Policy requires a CME licence (ILA) for any API distribution, so for CME data send only the code hash and dates; counts and summaries wait | **verify** (counts on CME data) |
| **FirstRate** | allowed: your own copy, in your own assistant acting only for you; no model training | code hash, dates, run fingerprints, counts and weekly sums; never bars | read 6 December 2026 |

Vendor data itself is never uploaded, and prices are never sent.

Every dataset you add gets a row from `licences.toml` (27 rows); see `qwk data describe`.

## Spend limit
Set a monthly limit for Databento in Databento's own portal. It is the one cap an agent cannot move.
