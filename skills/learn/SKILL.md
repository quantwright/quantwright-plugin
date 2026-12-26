---
name: learn
description: "Use when the user wants to learn or practise: \"explain overfitting with an example\", \"show me how a backtest can be luck\", \"teach me to test a strategy\", or an exercise. Made-up markets, answers after a guess."
---

# Learn on made-up markets

All of it runs on synthetic prices (`qwk sim`); say so, and use R or points, not money. Say in the first message what it needs: nothing for this, and for real prices either a price file of their own or a QuantWright account with its terms accepted (quantwright.com).

Explain a trading word the first time you use it, in one short clause: *hold short* (earn when the price falls), *the close* (the day's last price), *Sharpe* (return for each unit of ups and downs), *deflated Sharpe* (how sure the result is after allowing for the number of tries; about 0.5 is luck).

## A backtest that is only luck (one minute)
`qwk sim --seed 20261125 --edge 0` makes a market with no edge in it and holds back the last 600 bars. Search a family of rules on it, log each with `qwk run`, and keep the best. Show its backtest, then the number of tries: the rules, and also how many made-up markets you looked through before you showed this one (if it was only this one, say that), then the deflated Sharpe with the card's own sentence for it (`qwk card --json`, `luck.dsr`), then the same rule on the bars held back (`qwk sim --seed 20261125 --edge 0 --holdout`, once). Same seed, same numbers.

## Three worked cases
`$(qwk path learn/lab/cases.json)` has `SIM-PLANTED`, `SIM-ZERO` and `SIM-REPLICATE`, each with the `build` line for its market; `$(qwk path learn/lab/README.md)` has the order. Copy `$(qwk path learn/lab)` to `lab/` if it isn't there.
1. Walk through the solved version: `PYTHONPATH="$(qwk path pythonpath)" python3 lab/<case>/worked.py`.
2. The learner fills in `lab/<case>/faded.py`, where the steps are left as `todo(...)`.
3. They guess the answer and how sure they are: `qwk learn commit <case> <guess> <confidence>`.
4. `qwk learn reveal <case>` gives the answer from our server. Compare it with the guess; `$(qwk path learn/learn-map.json)` names the lesson on that measure.

Guessing first is what makes it work, so keep your own answer until they have committed one. If they say "just tell me", tell them. If they ask you to, offer two variants: *mistake lab* (they look for the planted mistake first) and *no hints*.

## Decisions
`qwk learn decide` lists short research situations with lettered options. Same order: `qwk learn commit DEC-<name> <letter> <confidence>`, then `qwk learn reveal DEC-<name>`.

If our server can't be reached, the guess is saved here and the answer comes on a later try.

No measured gain yet from this skill.
