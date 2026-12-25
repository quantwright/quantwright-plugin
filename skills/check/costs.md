# `.quant/costs.toml`

Every key is optional; a top-level key that isn't listed here is refused.

```toml
commission     = { value = <number>, unit = "per_contract" }                # per side; or "per_share", "bp_notional"
slippage       = { value = <number>, unit = "ticks", tick_size = <number> } # per side; or unit = "bp_notional", no tick_size
spread         = { value = <number>, unit = "ticks", tick_size = <number> } # the half-spread per side, units as slippage; or { column = "<column in the bars>" }
fill           = "next_bar_open"                                            # for a list of signals only; or "bar_close"; either needs --bars
costs_included = false                                                      # true: the user's engine already applied costs
borrow         = { rate_bp_per_year = <number> }                            # shorts only, charged per day held
financing      = { rate_bp_per_year = <number>, side = "long" }             # per day held; or side "short", "both"
```

- `qwk costs from-fills <fills.csv>` works out commission and slippage from the user's broker fills. It needs 20 or more fills with an intended price. If the file exists and differs, it shows the change and writes nothing; `--replace` overwrites it.
- `qwk card` uses this file by itself; `--costs` names another. It takes the costs off the trade list's prices. If those prices already carry costs, set `costs_included = true`, or they are charged twice.
- `fill` fills every entry and exit again, `next_bar_open` at the bar after its time. Leave it out when the trade list already holds the fills, as most backtests write it.
- `qty` in the trade list is the real number of shares or contracts for the account size given with `--capital`. With 1 share each, the return on a 10,000 account is near zero.
- With neither fills nor a number from the user, use a figure from their broker's price page and say where it came from.
- With `costs_included = true`, or no file, the card has no ladder and says "Fills and costs are your own; not checked."
