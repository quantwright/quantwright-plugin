# QuantWright kit: a quant lab for your coding agent

Give your coding agent (Claude Code or Codex) your own price files or broker statements. It converts them, codes your rule and tests it with costs. Every version run through `qwk run` or our server is counted, you can keep some years hidden for one last test, and you get an estimate of how much of the result could be luck. The kit runs on your computer and uploads none of your files. Free, MIT licence.

## Install
**Claude Code**, one install:
```
claude plugin marketplace add quantwright/quantwright-plugin
claude plugin install quantwright@quantwright
```
To try it for one session only, download or clone https://github.com/quantwright/quantwright-plugin and start `claude --plugin-dir <that folder>`. The first session takes longer to start (about 20 seconds in our tests, on a fast connection), because the plugin builds its own Python environment: once, about 100 MB from PyPI. It needs `uv` and Python 3.11 or later.

**Codex** has one more step, below. **Then type** what you want, in your own words:

> "Here is my price file. Test buying a 50-day breakout, and keep the last three years hidden."

> "Here is my broker statement. Where am I losing money?"

**You get back** an answer with the count beside it. After three versions of a breakout on made-up prices, the kit printed:
```
qwk run: version 3 of study 'breakout' (logged on your machine) · 3 versions logged by qwk run since 21:52 UTC · net +14.0% vs holding +210.8% · 27 trades
```

With a QuantWright subscription, your agent can also test on our market data (US stocks and ETFs, currencies, gold and silver, crypto), where our server keeps the count, opens the hidden years once and gives a grade. The plugin brings the connector; sign in when your agent asks. You first confirm that model training is off in your assistant. Price and supported countries: quantwright.com/pricing and the subscribe screen.

Research software, not financial advice.

QuantWright is developed independently. It is not affiliated with or endorsed by Anthropic, OpenAI, TradingView or any broker, data vendor or prop firm.

## The skills
Your agent opens these when your question fits. You can also type them: `/quantwright:check` in Claude Code, `$quantwright:check` in Codex.

| Skill | Ask something like |
|---|---|
| `idea` | "Does this work?" "Try it with a 10-day exit" |
| `data` | "Get this file ready" "Is this data ok?" |
| `check` | "Is this too good to be true?" "Does it survive costs?" |
| `my-trades` | "Why am I losing?" "Do I follow my rule?" |
| `methods` | "Test a pairs trade" "What would Kelly say?" |
| `report` | "Make a tear sheet" "Let my partner check this" |
| `state` | "Where were we?" "Park that idea" |
| `learn` | "Show me how a backtest can be luck" |
| `combine` | "Do these three systems overlap?" |
| `prop-rules-sim` | "How often would this pass a 50k challenge in simulation?" |
| `tradingview-data` | "Here's my TradingView export" |
| `init` | You type this one: it sets up a lab in your folder |

None of these skills has a measured gain yet: we haven't shown that an agent does better with a skill than without it.

Five older names still work and open the new skill: `test-an-idea`, `find-settings-honestly`, `check-a-backtest`, `held-out-test` and `check-my-trades`.

**A lab is optional.** `/quantwright:init`, typed inside Claude Code (`$quantwright:init` in Codex), shows a plan, asks once, then writes a few files that keep your ideas, tries and hidden years in this folder.

## `qwk` in your own terminal
`qwk` is the program that does the counting and the statistics. After the install above, your agent has it in Claude Code. Your own terminal does not: there, type
```
uv tool install quantwright
```
You need it there only to run the checks by hand (`qwk doctor`, `qwk card --json`, `qwk record`) and for the few settings an agent can't change. For more, type `uv tool install "quantwright[data]"` (Databento price quotes, EDGAR) or `uv tool install "quantwright[methods]"` (statsmodels, HMM, scikit-learn, ruptures); for both, `"quantwright[data,methods]"`.

## Codex
1. `codex plugin marketplace add quantwright/quantwright-plugin`, then `codex plugin add quantwright@quantwright`.
2. `uv tool install quantwright`, so that Codex finds `qwk`.
3. For a lab's hooks: open Codex in your project and trust the folder when Codex asks. Type `$quantwright:init`. In your own terminal, in that folder, type `qwk lab codex-hook install --server <name>` (your TradingView server's name) or `qwk lab codex-hook install --no-tradingview`; Codex's sandbox can't write that file. Start Codex again there, type `/hooks` and trust the QuantWright entry. Without both trust steps the hook silently does not run (`docs/codex-onboarding.md`).

- Codex: instructions and skills; some local checks; limits are server-side.
- Guards are weaker on Codex; the server-side limits are the same.
- Codex's sandbox can't write `~/.qwk`, where qwk keeps its records (datasets, hidden years, guesses): there it saves them in your project's `.qwk` folder, and it reads both.

## What you need
- Claude Code 2.1.328 or later.
- Its hooks are tested on macOS, and in CI on Linux and Windows, with Claude Code and with Codex 0.163.0.
- `uv` (https://docs.astral.sh/uv/) and Python 3.11 or later. `qwk doctor` says what is missing.
- The hooks for TradingView calls, and the check before a call to QuantWright (`h2`), start through `uv`. Windows: the other hooks need a working python3 (python.org or the Store's Python app); Git Bash alone does not provide one. The other hooks are those at session start, those around files, shell commands and plans, the log of QuantWright runs and the check when a reply ends. In Git Bash the agent finds `qwk`; in PowerShell it doesn't.
- English only.
- 18+.

## What leaves your computer
- **Your files stay.** Nothing in the kit uploads your price files or statements to us. What your agent reads goes to its own AI provider (for example Anthropic or OpenAI), as in any session.
- **What you test on QuantWright** goes to our server: the strategy code, the settings, what your agent writes about the study, and any trades you ask it to compare.
- **Some `qwk` commands send something when they are run**, never your files, trades or prices:
  - `learn commit` and `learn reveal` send your guess and how sure you are.
  - `rule-freeze`, `court send` and `fills court --send` send statistics, weekly sums, settings, fingerprints and any note you add.
  - `data fetch --seal` (once downloads open) sends the key of the sealed years; it and `unseal` send fingerprints. `commitment seed` sends a study's id.
  - `calibration send` sends your probabilities.
- Two more commands, `verify <link>` and `calibration fetch`, only read from our server.
- **With your own key,** `data get` asks Databento for a price quote (its downloads aren't open yet). A request to SEC EDGAR carries the name and email you set.
- What we keep: quantwright.com/privacy.
- `qwk doctor` fetches the errata list from quantwright.com; offline, it uses the copy that comes with the package.
- The weekly debrief count is off by default and sends nothing. `qwk settings debrief-count on`, typed in your own terminal, saves the choice on this computer only; `qwk settings debrief-count off` undoes it.
- Every local guard is best-effort. A count on your machine is your own log; a count someone else can rely on is the server's.

## Good to know
- Without an agent you keep the maths, `qwk card --json`, `qwk record` and the recipes. Charts, the report, combine statistics, the luck demo and the starter set of public data need one.
- `learn` has three worked cases on made-up markets: `SIM-PLANTED`, `SIM-ZERO` and `SIM-REPLICATE`.
- To put a rule on record before you trade it (a freeze), see `docs/freeze-a-rule.md`. It works only while QuantWright's connector lists `freeze_strategy`; until then `qwk rule-freeze` says that nothing was frozen. With most price vendors' data the freeze gives a date but no verdict from us, because their licences keep even weekly sums on your machine. It needs an API key from quantwright.com, read only by `qwk` as `QUANTWRIGHT_API_KEY`.
- For a headless run (`claude -p`), pass `--strict-mcp-config` with `--mcp-config <file>`, so the run loads only the servers in that file.
- If you also copy the plugin's hooks into your own settings file, each hook runs twice (`hooks/README.md` lists them).
- What our engine and your agent can test, for each of 27 kinds of strategy: `families/families.md`.

## Licence
MIT (`LICENSE`). Folders with their own `LICENSE` keep it (for example `lens/`). Third-party notices: `THIRD-PARTY-NOTICES.md`. Names and marks: `TRADEMARKS.md`. Data files: `DATA-NOTICE.md`. Security reports: `SECURITY.md`. `release/free-manifest.json` lists what is free; the paid service keeps the count and the clock for you, and its keys, ledger and seal logic are not in this repository.
