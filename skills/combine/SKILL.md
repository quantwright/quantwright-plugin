---
name: combine
description: "Use when the user has two or more strategies and asks how they work together: \"combine these three\", \"do they overlap\", \"how much of each\". Correlation, joint drawdown, effective number of bets, weights."
---

# Two or more strategies together

This works on the daily returns of the user's own rules, on their own data or a simulated market. Start from `$(qwk path combine/combine_example.py)` and read each rule's daily returns from its card (`qwk card --json`).

1. **Align** on the dates every rule has. Under 60 shared days, compute anyway and say how few there are.
2. **Weights:** the user's own, equal, or inverse volatility, side by side. Weights that don't add to 1: compute with them as they are, and say what they add to.
3. **Print one block:** the correlation matrix, the weights, the combined maximum drawdown and how long it lasted, the deflated Sharpe at the combined number of tries, and the effective number of bets. For the last one, write the aligned returns to a file as `{rule: {date: return}}` and copy the line `qwk weights enb <file>` prints.
4. **The combined number of tries** comes from `qwk combine n <tries a> <tries b> <tries c> --weight-sets <sets tried>`: every rule's own tries, plus one for each weight set after the first. Log the combination with `qwk record`.

**Searching weights:** you may search on the user's own data. The user picks the goal (lowest drawdown, highest Sharpe, equal risk), or you say which one you used. Count every set, and report the result as "best of N on this past data": it says what would have worked, not what will. `qwk weights calc <file> --objective equal-risk` or `min-variance`, `qwk weights hrp <file>` and `qwk weights lw <file>` compute the usual ones and count each set.

- QuantWright's own market data (mode 2) isn't combined on the user's machine: its licence keeps the series on our server. Say so, and combine on their own data or a simulated market.
- A rule read from a TradingView export is combined on screen only; write nothing from it to a file.

No measured gain yet from this skill.
