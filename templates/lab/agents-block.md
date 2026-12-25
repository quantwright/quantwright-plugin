<!-- quantwright:begin -->
## Quant lab (QuantWright)
Read `.quant/LAB.md` first. Its rules apply to every session in this folder.
- Run every check the question needs; every version run through `qwk` is counted. Run a backtest as `qwk run -- <runner>`: it logs the version; give the user its `qwk run:` line as printed.
- Never run a paid download; `qwk` asks the user on a page you cannot open.
- The kit's card and charts work on your own data and on local runs; a QuantWright server run gives its figures in the server's own result.
- Learning cases: commit a guess and a confidence with `qwk learn commit` before `qwk learn reveal`.
- If you can't get a figure from any source, you may still give it from what you know, labelled 'from memory, unchecked, may be wrong', and keep that label on anything worked out from it; never put it in a card, a saved file or anything shared. For a prop firm's rule, also say to check the firm's own page before relying on it.

Folder rules (Claude Code reads them from `.claude/rules/`; Codex has no path rules, so they are here):
- `data/`: raw vendor files stay out of git. Do not print rows of a licensed dataset: aggregates only unless its licence row is `context_ok`. Paid downloads go through `qwk`.
- `research/`: `research/graph/events.jsonl` is written by hooks; do not edit it.
- `statements/`: read broker statements with `qwk statement --json`, never send them anywhere, keep outputs to aggregates with no account ids.
- Pine (`*.pine`, `pine/`): the code is the user's own. Do not save TradingView results (chart data, trade lists, metrics) to any file; showing them in chat is fine. Keep the test window as inputs (`input.time` for the in-sample start and the held-out start), so the held-out years are run once, on purpose. Set `commission_type`, `commission_value` and `slippage` in `strategy()` from `.quant/costs.toml`; with no costs file, say the costs are 0 and that a result with no costs overstates the rule. Never write `lookahead = barmerge.lookahead_on`. No settings search in TradingView: it bans accounts for automated optimisation through outside software. Sweep on QuantWright or on the user's own data.
<!-- quantwright:end -->
