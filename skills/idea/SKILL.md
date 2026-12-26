---
name: idea
description: "Use when the user wants to test a trading idea or rule, change or re-run a backtest, or look for better settings: \"does this work\", \"backtest this\", \"try it with X\", \"has anyone tested this?\". On QuantWright's markets or the user's own data."
---

# Test an idea

Run what the user asked for, with your own research, data, code and judgement. QuantWright adds three things you can't give yourself: a count of the versions tried on its own markets that neither you nor the user can edit, hidden years that open once, and a grade. The count is a record, not a budget: run every check the question needs. What QuantWright can't serve, do yourself, call it "not counted" and say how many versions that was.

**Pin the rule.** Write it as lines a program can check, and mark each line *stated*, *set by you* or *judgement*. Show the list and run; an open choice is a default the user can change. Two sources that disagree are two rules. If the setup or entry is a judgement call, have three subagents code it from the lines alone and compare their trades on `qwk sim --seed 20261125 --edge 0 --out spec-ports` (made-up prices, no try counted): where they differ, the lines are unclear.

A question worth keeping a record of gets a folder: `qwk study new <idea>` writes the question and what a pass and a fail would mean, before the first run.

**What is already known.** A paper's figure comes from the paper's own text, with the page. If you find no earlier test, say so.

## On QuantWright's markets
- `describe_data` lists the markets, costs and what is left today. For a stand-in (QQQ for Nasdaq futures), say it is one.
- Set the hidden years in `create_study` before the first run on that market: days any earlier run read no longer count. Leave room for enough trades: 20 is the least, 70 to 150 can usually decide, fewer can still say no. Each run's `hold_out_estimate` says how many to expect.
- The grade allows for the tries. It uses at least the larger of two counts: the versions in this study, and the distinct settings among your stored runs and searches on that market and bar size in the last 30 days. The study's own versions and the markets tried in it have no such time limit. A new study or chat doesn't reset the second count. A held-out test is graded on the number of held-out tests instead.
- State the costs. A fee per order is `costs: [{side: "commission", amount: <fee>, unit: "usd_per_order", basis: "per_side"}]`.
- Nearby settings: `analyze_run` with `analysis: "plateau"`. A search wider than the day's runs goes on your own data; then run the finalists here with `planned_variants` set to the number tried. Over 50, the user confirms it on quantwright.com.
- `run_held_out_test` opens the hidden years once per account and market group, so give it the version you would keep. For one-symbol runs, a new hidden window opens 12 months after that test, made only of the bars since; when `hold_out_state` says `renewable`, `renews_from` is the date. A portfolio's test, a sealed study's years and the made-up `SIM-` markets aren't renewed. The call returns a link the user confirms with a passkey: carry on working and call again with the `confirmation_id`.
- On every market but SPY this grade stops at C, because one check (market independence) isn't measured. The held-out test says whether the rule holds up; it won't raise the letter.
- The server says whether a run beat buy-and-hold, not by how much. A figure you work out is "yours, from public data, not counted".

## On the user's own data
- Hide the last years first: `qwk data add <file> --recipe auto --seal <date> --study <idea>`. End every version's dates before it. Opening them works once and needs the user's yes: give the result so far, say what opening costs, and stop there. After the yes, `check` says what comes first. A run that reads them is logged as a look.
- Have the backtest write `results.json` with `{"start", "end", "net", "hold", "trades"}` (and `"tries"` only when one run goes through several settings itself: how many; for a search done outside a run, `qwk tries-declared <n> --study <idea>`) and a trade list `entry_ts,exit_ts,side,qty,entry_price,exit_price`, with the real number of shares in `qty`: enough to use the account, or `net` and `hold` aren't the same money and say nothing about which is better. `runner_results = "results.json"` in `.quant/lab.toml` makes qwk read it (`qwk lab init-file` creates the file).
- Run each version through `qwk run --study <idea> --trades <trades.csv> -- python3 <strategy.py>`. It counts the version and keeps its trades. Several settings at once: `--each fast=10,20,30` with `{fast}` in the command. It runs one after another, and each counts.
- Figures: `qwk card --json latest --study <idea> --capital <amount> --bars <bars file>`. Without bars, Sharpe and drawdown come "from closed trades only; the real drawdown is deeper".

Is the result real? The `check` skill has the command for each question.

With a result, give the tries (counted and not), whether the hidden years are open, and the grade. The result's `record` line says it when there is one.

No measured gain yet from this skill.
