# Freeze a rule: the first walkthrough

**Look first whether freezes are offered:** they are when `freeze_strategy` is among the tools of QuantWright's connector. Until then `qwk rule-freeze` says that nothing was frozen, and there is nothing to prepare. Once it is there, update the plugin and `qwk` before the first freeze.

A freeze is made on QuantWright's server, because the forward weeks are counted from the server's clock. It works on your own data (mode 3). Your trades and prices are not sent to us: we get statistics, settings and fingerprints.

1. **Get an API key.** Sign in at quantwright.com, open the **API keys** pane, create a key and confirm once that your AI assistant has training turned off (steps: quantwright.com/docs/agent-api#api-key). In your own terminal, set it for the session: `export QUANTWRIGHT_API_KEY=<your key>`. `qwk` reads it by that name and never prints it. The connector sign-in in Claude Code is separate: `qwk` does not use it.
2. **Make a study** with the connector (`create_study`) and note its id.
3. **Log the run you like:** `qwk record` (see `qwk record --help`), then fingerprint it: `qwk commitment make --run <run id> --dataset <your dataset> --code <your strategy file>`.
4. **Freeze:** `qwk rule-freeze --study <study id> --commitment <run id> --trades <trades.csv> --bars <bars.csv> --symbol <SYMBOL> --timeframe 1d`. Any strategy can be frozen: it is kept by the hash of the code you fingerprinted. If it is one of the rules `qwk` can write out itself, say so and `qwk` checks your trades against it: `--family ma_cross --params '{"fast": 10, "slow": 50}'`.

It prints `Frozen <id> ... on our server` when the server confirms. With no key, offline, or on a refusal it says "nothing was frozen" and logs nothing as frozen. A run that opens or closes a trade in more than one piece, or enters more than once on the same bar, can't be frozen yet; the run and its figures are fine. Then `qwk verify-export <file>` says whether a copy of your code is still the frozen one. For an `ma_cross` freeze, `qwk pine render --frozen <id>` writes the rule with its stamp.
