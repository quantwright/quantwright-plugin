# Freeze a rule: the first walkthrough

**Look first whether freezes are offered:** they are when `freeze_strategy` is among the tools of QuantWright's connector. Until then `qwk rule-freeze` says that nothing was frozen.

**Not offered?** Freezing is off for now, and it will need the API key of step 1. What works today:

- Note today's date and leave the strategy file as it is. From then on `qwk forward-check run --trades <trades.csv> --registered-at <date>` judges only the trades after it.
- The date is your own word, so this proves nothing to others. For them a fingerprint of the file (`shasum -a 256 <file>`) has to be dated by someone else, for example in an email you send.

A freeze is made on QuantWright's server, because the forward weeks are counted from the server's clock. It works on your own data (mode 3). Your trades and prices are not sent to us: we get statistics, settings and fingerprints.

1. **Get an API key.** Sign in at quantwright.com, open the **API keys** pane, create a key and confirm once that your AI assistant has training turned off (steps: quantwright.com/docs/agent-api#api-key). In your own terminal, set it for the session: `export QUANTWRIGHT_API_KEY=<your key>`. `qwk` reads it by that name and never prints it. The connector sign-in in Claude Code is separate: `qwk` does not use it.
2. **Log the run you like:** `qwk record --label <name> --trades <trades.csv> --bars <bars.csv> --capital <account size> --code <your strategy file>`, then fingerprint it: `qwk commitment make --run <run id> --dataset <your dataset> --code <your strategy file>`. It prints the run's commitment. The trade list has the columns `entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl`, daily bars `session_date,open,high,low,close,volume`.
3. **Make a study** with the connector: `create_study` with that commitment as `run_commitment`, and note the study's id. The server freezes a run only in the study its commitment was given to.
4. **Freeze:** `qwk rule-freeze --study <study id> --commitment <run id> --trades <trades.csv> --bars <bars.csv> --symbol <SYMBOL> --timeframe 1d`. Any strategy can be frozen: it is kept by the hash of the code you fingerprinted. If it is one of the rules `qwk` can write out itself, say so and `qwk` checks your trades against it: `--family ma_cross --params '{"fast": 10, "slow": 50}'`.

The first time it prints a link: open it, confirm with your passkey, and run the same command again. The link works for 15 minutes; after that the command prints a new one.

It prints `Frozen <id> ... on our server` when the server confirms. With no key, offline, or on a refusal it says "nothing was frozen" and logs nothing as frozen. A position opened or closed in more than one piece counts as one trade, in the week of its last exit. Under 30 trades or 5 weeks the rule and its date are kept, and it says that it can't be judged yet.

## Every week after the freeze

**With most prices there is no verdict from us.** A verdict needs weekly sums from you, and most price vendors' licences don't let even those leave your computer. Today they can be sent for FirstRate's prices, or from a broker statement for a rule `qwk` can replay (`ma_cross`). With any other prices `qwk` refuses to send and says so: the rule stays frozen with its date, and `qwk forward-check run` (below) tells you on your machine whether the new trades look normal. `qwk rule-freeze` says before you confirm which it is.

The weeks count from the first Monday after the freeze. Once a week is over, bring your bars up to date, run your strategy on them as you did for the freeze, and send the week's numbers:

`qwk fills court --freeze-id <id> --trades <trades.csv> --bars <bars.csv> --licence-row <where the prices come from> --send`

It leaves out trades opened before the first counted week, and measures every trade in the unit of the freeze against random entries in the same bars. What is sent for a week are sums and counts, never a trade or a price. Give it bars from a few months before the freeze on, so that the first trades have entries to compare with. The command prints the server's state: "Holding up", "Not shown to be better than luck" or how much is still missing. The first means that the trades since the freeze make money and do better than random entries with the same side and holding time, the second that they fall short of what the backtest claims. A verdict can still change: the check goes on every week and takes it back if later trades stop speaking for it. Send within the week after: a week that comes late isn't counted, and too many missing weeks keep "Holding up" away.

- For a rule `qwk` can replay (`ma_cross`) you can send what you really traded: `--statement <broker statement>` in place of `--trades`. `--licence-row` isn't needed then.
- `qwk` takes the trade list as you give it: it doesn't check that the frozen code made those trades. Run the frozen file, unchanged.

## What else it tells you

The freeze also prints what normal looks like for the rule, from its own backtest: how many trades 13 weeks usually have, and how many losses in a row are ordinary. That stays on your machine. Later, `qwk forward-check run --freeze-id <id> --registered-at <the freeze's date> --trades <new trades.csv> --bars <bars.csv>` says whether the trades since are inside it. It is a description, not a verdict.

`qwk verify-export <file>` says whether a copy of your code is still the frozen one. For an `ma_cross` freeze, `qwk pine render --frozen <id>` writes the rule with its stamp.
