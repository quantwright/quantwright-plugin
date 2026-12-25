# SPDX-License-Identifier: MIT
"""200 ordinary strategies: 20 rules, each written with 10 different things people put around a rule. Made up here."""
RULES = [
    "fast = SMA(close, {a})\nslow = SMA(close, {b})\nif crossover(fast, slow):\n    self.buy()\nelif crossover(slow, fast):\n    self.position.close()",
    "rsi = RSI(close, {a})\nif rsi[-1] < {c}:\n    self.buy(sl=close[-1] * 0.98)\nif rsi[-1] > 100 - {c}:\n    self.position.close()",
    "hi = max(high[-{b}:-1])\nif close[-1] > hi:\n    self.buy(size=0.5)\nif close[-1] < min(low[-{a}:-1]):\n    self.position.close()",
    "mid = mean(close[-{a}:])\nsd = std(close[-{a}:])\nif close[-1] < mid - 2.0 * sd:\n    self.buy(tp=mid)\nif close[-1] > mid + 2.0 * sd:\n    self.sell(tp=mid)",
    "atr = ATR(high, low, close, {a})\nstop = close[-1] - 2.5 * atr[-1]\nif not self.position and close[-1] > close[-{b}]:\n    self.buy(sl=stop)",
    "macd = EMA(close, 12) - EMA(close, 26)\nsignal = EMA(macd, 9)\nif macd[-1] > signal[-1] and macd[-2] <= signal[-2]:\n    self.buy()",
    "if self.data.index[-1].weekday() == 0 and close[-1] < close[-2]:\n    self.buy()\nelif self.data.index[-1].weekday() == {d}:\n    self.position.close()",
    "gap = open[-1] / close[-2] - 1\nif gap < -0.0{c}:\n    self.buy(tp=close[-2])",
    "vol = std(returns[-{a}:]) * 252 ** 0.5\nself.target = min(1.0, 0.10 / vol)\nself.order_target(self.target)",
    "k = 100 * (close[-1] - min(low[-{a}:])) / (max(high[-{a}:]) - min(low[-{a}:]))\nif k < 20:\n    self.buy()\nif k > 80:\n    self.position.close()",
    "mom = close[-1] / close[-{b}] - 1\nif mom > 0 and self.day == 1:\n    self.buy()\nif mom <= 0:\n    self.position.close()",
    "streak = sum(1 for x in returns[-{d}:] if x < 0)\nif streak == {d}:\n    self.buy()\nif returns[-1] > 0:\n    self.position.close()",
    "//@version=6\nstrategy(\"Channel\", overlay=true)\nlen = input.int({b}, \"Length\")\nif close > ta.highest(high, len)[1]\n    strategy.entry(\"L\", strategy.long)\nif close < ta.lowest(low, len)[1]\n    strategy.close(\"L\")",
    "//@version=6\nstrategy(\"EMA pull\", overlay=true)\ne = ta.ema(close, {b})\nif low <= e and close > e\n    strategy.entry(\"L\", strategy.long, comment=\"pull\")\nstrategy.exit(\"x\", \"L\", loss={a}0, profit={b}0)",
    "z = (spread[-1] - mean(spread[-{b}:])) / std(spread[-{b}:])\nif z < -2:\n    self.buy()\nif z > 0:\n    self.position.close()",
    "vwap = cumsum(close * volume) / cumsum(volume)\nif close[-1] > vwap[-1] and self.time >= \"10:30\":\n    self.buy()\nif self.time >= \"15:55\":\n    self.position.close()",
    "body = abs(close[-1] - open[-1])\nwick = min(open[-1], close[-1]) - low[-1]\nif wick > {d} * body and close[-1] > SMA(close, {b})[-1]:\n    self.buy()",
    "x = [close[-1] / close[-{a}] - 1, RSI(close, {a})[-1] / 100, volume[-1] / mean(volume[-{b}:])]\np = 1 / (1 + exp(-(0.3 * x[0] - 0.7 * x[1] + 0.1 * x[2])))\nif p > 0.55:\n    self.buy()",
    "tr = max(high[-1] - low[-1], abs(high[-1] - close[-2]), abs(low[-1] - close[-2]))\nif tr < min(self.ranges[-{d}:]):\n    self.buy(stop=high[-1] + 0.05)\n    self.sell(stop=low[-1] - 0.05)",
    "held = len(self.data) - self.entry_bar\nif self.position and held >= {a}:\n    self.position.close()\nif not self.position and close[-1] == min(close[-{b}:]):\n    self.buy()",
]
AROUND = [
    "# Keep it only if net profit after costs is above zero and the drawdown stays under 20%.\n",
    "FOMC = {{'2023-02-01', '2023-03-22', '2023-05-03', '2023-06-14', '2023-07-26', '2023-09-20', '2023-11-01', '2023-12-13'}}\n",
    '"""Notes\n2024-01-05: tried length {a}, too many trades, so I made it slower.\n2024-01-09: {b} looks better to me; the net profit is not the point.\n'
    '2024-01-12: added the 2.5 ATR stop because the losses ran.\n"""\n',
    "PERIODS = [('2015-01-01', '2018-12-31'), ('2019-01-01', '2021-12-31'), ('2022-01-01', '2024-12-31')]\n",
    "THRESHOLDS = {{'min_net_profit': 500, 'max_dd': 0.2, 'min_trades': 30, 'profit_factor': 1.3}}\nnet_profit = 0.0\ngross_loss = 0\n",
    "SKIP = {{\n    '2020-03-16': 'limit down',\n    '2020-03-18': 'limit down',\n    '2015-08-24': 'flash crash',\n    '2018-02-05': 'vol spike',\n}}\n",
    "net_profit = equity[-1] - equity[0]  # same measure the Strategy Tester shows\npercent_profitable = wins / trades\n",
    "SESSIONS = {{'09:30': 1, '12:00': 0, '13:30': 1, '16:00': 0}}\nHALF_DAYS = ['2023-07-03', '2023-11-24', '2024-07-03', '2024-11-29', '2024-12-24']\n",
    "CONFIG = {{\"symbol\": \"AAPL\", \"start\": \"2016-01-04\", \"end\": \"2023-12-29\", \"cash\": 100000, \"commission\": 0.0005}}\nLOTS = [(50, 1.5), (100, 1.2), (200, 1.0)]\n",
    "# Regime by hand: 1 = trend, 0 = range\nREGIME = {{'2022-01-01': 0, '2022-07-01': 1, '2023-01-01': 0, '2023-07-01': 1, '2024-01-01': 1}}\n# target: net profit / max drawdown > 2\n",
]


def all_of_them() -> list[str]:
    out = []
    for i, rule in enumerate(RULES):
        for j, extra in enumerate(AROUND):
            n = {"a": 5 + i + j, "b": 20 + 3 * i + 7 * j, "c": 20 + (i + j) % 15, "d": 2 + (i + j) % 4}
            out.append(extra.format(**n) + rule.format(**n) + "\n")
    return out
