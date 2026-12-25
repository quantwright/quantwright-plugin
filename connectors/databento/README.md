# Databento connector

`qwk data get databento:<symbol> --dataset <id> --schema <schema> --start <date> --end <date>` downloads from Databento on your own key. The code is in `quantwright/databento_connector.py`; it needs `pip install "quantwright[data]"`.

1. **Key.** Set `DATABENTO_API_KEY`, or run `qwk data connect databento` to keep it in your OS keychain. `qwk doctor` says "key present", never the key. The key is never written to a file, a log or a manifest, and never sent to QuantWright.
2. **Quote.** `qwk` asks Databento for the price first (`metadata.get_cost`). Without `--max-cost` at or above that price, nothing downloads.
3. **Your approval.** With `--max-cost`, `qwk` prints a link, `/confirm/<id>#<quote>`. Open it and confirm with your passkey. Our server sees only the quote's hash; the quote itself stays in the link's `#` part. Then run the same command with `--approval <id>`. The agent can't approve spend through `qwk`: a "yes" typed in a terminal does nothing.
4. **A real cap.** Set a monthly limit in Databento's own portal. Databento's API can't change it, so it is the one cap an agent can't move. Tell `qwk` you did with `qwk settings databento-cap --set-on <date>`; `qwk doctor` asks until you do.

Downloads land in `~/.qwk/raw/`. Continuous symbols are unadjusted; `qwk data roll` builds adjusted series from the roll table. An agent-written converter that imports `databento` or calls its hosts is refused.

Status: the confirm page is not live yet, so every paid download is refused until it is.
