# The worked example lab

Three cases on `qwk sim` markets. Synthetic, not real prices: `SIM-` symbols, returns in log points, no currency.
Each case is defined in full in `cases.json`: its seed, its planted edge, its rule and the bars each step uses.

| Case | What it teaches |
|---|---|
| `SIM-PLANTED` | A rule fixed in advance on a market with a planted edge: find it, and say how big it is as a range. |
| `SIM-ZERO` | The best of 40 rules on a market with no edge: why it looks strong, and what deflating for 40 tries says. |
| `SIM-REPLICATE` | A stated result checked on its synthetic twin: what "it holds" can and can't mean on 2,000 bars. |

## Each case, in order

1. **Guess first.** Read the case's question in `cases.json`, then commit a guess and how sure you are (0 to 100):
   `qwk learn commit SIM-PLANTED "<your guess>" 70`
2. **Build the market** with the case's `build` line, for example
   `qwk sim --seed 1101 --edge 0.1 --bars 2000 --out lab/SIM-PLANTED/market`.
   It writes the visible bars only. The step files refuse a market built with another seed or edge.
3. **Run the steps.** `worked.py` shows every step; `faded.py` is the same file with some steps for you to write
   (each `todo(...)` line). Run either with the kit on `PYTHONPATH`:
   `PYTHONPATH=<kit folder> python3 lab/SIM-PLANTED/worked.py`
   If that `python3` lacks numpy or pyarrow, the file restarts itself with qwk's own Python.
4. **Take your one hold-out look** with the case's `holdout` line, and run the file again. The look is logged, and a
   second look at the same bars no longer counts as a hold-out.
5. **Reveal:** `qwk learn reveal SIM-PLANTED`. Our server sends the answer only after your commit.

The definitions are public, so you could work out an answer before guessing. The server's part is to keep the order
(guess, then answer) and to say what a correct method gets on the case's seed; guessing first is what makes the
comparison teach you something.
