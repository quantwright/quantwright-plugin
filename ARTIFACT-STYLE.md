# Artifact style

How a quant artifact looks and reads. Used by the `report` skill and its template. Figures are never typed: they come from the card block (`qwk card --json`).

## Palette
| Role | Light | Dark | Colour-blind safe (light / dark) |
|---|---|---|---|
| Series 1 | #2b5fa8 | #7aa7e6 | #0072b2 / #56b4e9 |
| Series 2 | #c2571a | #f0955a | #e69f00 / #f0e442 |
| Series 3 | #3a8a5c | #6cc493 | #009e73 / #44c79b |
| Text | #1d1c1a | #ece9e2 | same |
| Muted text | #6b675f | #a29d92 | same |
| Background | #fbfaf7 | #171614 | same |
| Warning | #a63232 | #e27b7b | same |

Colour never carries meaning alone: every series is also named in the caption or axis. The template follows the system light or dark setting and has one button for the colour-blind palette.

## Typography
System sans-serif, 16px body, 1.5 line height. Figures use tabular numerals. Axis text 11px minimum in the drawing, which scales with the page.

## Chart rules
1. **Log scale for long equity.** A series of 750 or more points, or one that moves more than fourfold, is drawn on a log axis, and the axis label says "log scale".
2. **Drawdown is shown with equity**, underwater, on the same dates.
3. **No truncated return axes.** Bars start at zero.
4. **Units and time zone on every axis.** A chart whose data lacks them is not drawn.
5. **Phone width.** The drawing scales to the screen; no side scroll; tiles wrap.
6. **Alt text** on every chart: what it plots, how many points, and the range, taken from the data.
7. **No dollar amounts on Sim.** Use R or points.
8. **Labels you can defend.** The Monte Carlo band is "reshuffles of your past trades, not a forecast". Prop replay is counts out of the replays run, in the order you typed the risk levels, with no row marked.
9. **Terciles use an expanding window.** A full-sample tercile uses the future.
10. **No word that claims a file is authentic.** A file can be edited; a footer hash shows nothing to anyone else. A record counted by the server can be opened with `qwk verify <record-url>`.
11. **Tries wording:** counted (server), logged (your machine), typed (by you), not logged. A card with tries not logged shows no deflated Sharpe and no overfitting figure.

## Where each mode may go
- Mode 1 (your TradingView results): not rendered. Show them in chat only. A dataset that came from a TradingView export is treated as mode 1.
- Mode 2 (Tiingo): statistics as text only. No chart and no monthly table.
- Mode 3 (your own data): follow the dataset's redistribution row before sharing or hosting. Statements are aggregates with no account ids.
- Mode 4 (Sim): everything, labelled "synthetic, not market data".
