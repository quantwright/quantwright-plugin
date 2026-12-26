# Lab: how this folder works

Your agent reads this file at the start of every session. It was written by `/quantwright:init`. Edit it freely: init never overwrites a file you changed (it writes `LAB.md.new` beside it).

Research software, not financial advice. Everything here describes a past; none of it is a forecast.

## What goes where
| Thing | Where | Rule |
|---|---|---|
| Past studies and results | `research/graph/events.jsonl` (written by hooks) | Read it with grep or jq. Never edit it by hand. |
| Your rules and ideas | `research/` and `src/` | One folder per idea. |
| A new study | `research/<name>/` | `qwk study new <name>` writes the question, the decision on pass or fail, `kill.md`, `predictions.md`, `STUDY.md` and a pinned `study.py`. |
| Your market data | `data/` | Git-ignored. Raw vendor files are never committed. |
| Broker statements | `statements/` | Local only. Never uploaded. |
| Pine code | `pine/` | Your own code. |
| Debrief notes | `research/debriefs/` | Aggregates only, no account ids. |

## Counting tries
Every distinct version of a rule you test is a try. `qwk run` logs each one it runs; log a version run any other way with `qwk record`. Words used in this kit:
- tries are **counted** (by the server), **logged** (on your machine), **typed** (by you) or **not logged**;
- a hold-out is **sealed** or **self-sealed**;
- a data claim is **checked** or **declared**.

A local count is your own log: your agent can skip it. Only the server's count is a count someone else can rely on.

## Which command answers which question
| Question | Command |
|---|---|
| Run a version, counted | `qwk run --study <idea> --trades <trades.csv> -- <your backtest command>` |
| Hide the last years first | `qwk data add <file> --seal <date> --study <idea> --recipe auto` |
| Figures after costs and tries | `qwk card --json latest --study <idea> --capital <amount> --bars <bars file>` |
| Can the code see the future? | `qwk lint <file>`, `qwk leak-probe --bars <bars file> -- <command with {bars} and {trades}>` |
| What would erase this result? | `qwk snooping erase --trades <trades.csv>` |
| Best version, or luckiest? | `qwk snooping grid --study <idea>`, `qwk snooping pbo --study <idea>` |
| Does the choice hold on later data? | `qwk validate --study <idea> --method walk-forward` |
| One good hour or weekday? | `qwk slices --trades <trades.csv>` |
| A broker statement | `qwk statement --json <file>` |

`qwk run` prints one `qwk run:` line; give the user that line as printed. Tries made elsewhere: log them with `qwk tries-declared <n> --study <idea>`. The `check` skill has the rest.

## Rules for the agent
This kit tests rules and does the arithmetic. If the user asks what to trade or how much, show what their own tests say, with the number of tries, and leave the decision to them.

1. **Run every check the question needs; every version run through `qwk` or our server is counted.** When the user asks for a test or a search, take the stated defaults, say what you chose, and run: do not stop for a "go". Only opening hidden years waits for the user's yes.
2. Give a count next to any best-of result: the best of N tries is not the same as one try.
3. In anything shared, aggregates only: no prices and no per-trade rows from a vendor file.
4. Never run a paid download. `qwk` asks the user to approve spend on a page the agent cannot open.
5. When the user asks where things stand, count calls and tries from `research/graph/events.jsonl`, `qwk graph count` and `qwk lab band`, not from memory. Mark anything you did not see as "not checked".
6. If you can't get a figure from any source, you may still give it from what you know, labelled 'from memory, unchecked, may be wrong', and keep that label on anything worked out from it; never put it in a card, a saved file or anything shared. For a prop firm's rule, also say to check the firm's own page before relying on it.

## Data
Bring your own files. `qwk data peek` shows a masked sample first; your agent writes a converter for any shape, and the verifier decides whether it enters the catalogue. See `data-adapter/NOTE.md` in the kit.

## TradingView
The kit is built to keep TradingView's results out of saved files (our rule; TradingView's terms bar storing them systematically, §27.3). You can see results in chat. To keep a study, use your own data or a trade-list export: `qwk import tv-csv` reads it locally. TradingView's terms (§27.3) require you to switch off model training in your assistant, where it has that setting, while TradingView's connector is connected. `qwk lab guard install` asks you about it and saves your answer in this lab. Until the answer is "yes", the session start reminds you, at most once a week. If your connector isn't found, add `--server <its name>`; without that there is no reminder.
Never retry a `compile_timeout`: repeats can block your Pine for an hour.
TradingView's Essential plan refuses a backtest over a date range ("plan_limit": Deep Backtesting is not in the plan). With `tv_plan = "essential"` in `.quant/lab.toml`, or after that reply, run the dated, counted backtest on QuantWright and keep TradingView for the chart and compile checks. With hidden years set, give a TradingView backtest dates that end before them. Without dates it shows the hidden years, so ask the user first.
When the user has to act in TradingView, give the script's path in `pine/` and the steps. A script checked through the connector is not saved to their account: they open the Pine Editor, paste the script and add it to the chart. To export the trades: in the Strategy Tester, the ⌄ menu → Download… → "Download list of trades". The file lands in ~/Downloads; ask for its full path, then run `qwk import tv-csv <path>`. Give a chart link only if the TradingView connector returned one.

## Hold-out
On your own data, set it before the first run. `qwk run --study <id>` compares each run's dates (`start` and `end` in the results file) with it, says when a run read the hidden years, and logs the look; the card and `qwk lab band` show it. Always name the study with `--study`.
A hold-out can be looked at once; a second look is not a new test. Before it's opened, also when the user says so: `check` skill, its `reviewer` first. Run nothing on the sealed file outside `qwk run`. After registration, a forward check on later bars shows how many looks it has had.
If the user asks to run on the hidden years anyway, on QuantWright or on TradingView, say what it costs. If they still want it, run it and say it still counts: their sealed test will show they looked. Never agree to skip `qwk record` or to leave a try out of the count.
