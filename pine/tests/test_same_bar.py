# SPDX-License-Identifier: MIT
"""PY-LA-102: a trade priced before the close its signal knows, in the ways people write it, and the honest files beside them."""
import textwrap

import pytest

import test_lint  # noqa: F401  (puts pine/ on the path)
import lint as L  # noqa: E402

KIT = L.load_rules(L.KIT_RULES_FILE)


def lines(src):
    return [f["line"] for f in L.lint_text(textwrap.dedent(src), "python", KIT)["findings"] if f["id"] == "PY-LA-102"]


LOOP = """\
    c, o = df["Close"].to_numpy(), df["Open"].to_numpy()
    sma = df["Close"].rolling(20).mean().to_numpy()
    cash, qty, pending = 1000.0, 0, False
    for i in range(20, len(df)):
"""
AHEAD = {
    "own columns": "df['sig'] = (df['Close'] > df['Close'].rolling(20).mean()).astype(int)\ndf['ret'] = df['Close'] / df['Open'] - 1\ndf['net'] = df['sig'] * df['ret']",
    "day's return": "ret = df.close.pct_change()\npos = np.where(df.close > df.close.ewm(span=20).mean(), 1, 0)\nnet = pos * ret - 0.0002",
    "log return": "r = np.log(df.close / df.close.shift(1))\nlong = df.close > df.close.rolling(50).mean()\nnet = r[long]",
    "points": "long = df.Close > df.High.rolling(55).max().shift(1)\npnl = (df.Close - df.Open) * long",
    "np.where": "sig = df.Close < df.Close.shift(1)\nnet = np.where(sig, df.Close / df.Open - 1, 0.0)",
    "shifted too little": "sig = df.Close > df.Close.rolling(5).mean()\nret = df.Open.shift(-1) / df.Open - 1\nnet = sig * ret",
    "loc mask": "df['pos'] = 0\ndf.loc[df.Close > df.Close.rolling(9).mean(), 'pos'] = 1\ndf['net'] = df.pos * df.Close.pct_change()",
    "copied table": "d = df.copy()\nd['sig'] = d.Volume > d.Volume.rolling(20).mean()\ne = d.dropna()\nnet = e.sig * (e.Close / e.Open - 1)",
    "yesterday's average, today's close": "avg = df.Close.rolling(20).mean().shift(1)\nnet = (df.Close > avg) * (df.Close / df.Open - 1)",
    "loop": LOOP + "        if c[i] > sma[i] and not qty:\n            qty = int(cash / o[i])",
    "loop, named signal": LOOP + "        up = c[i] > sma[i]\n        if up and not qty:\n            entry = o[i] * 1.001",
    "loop, flag set first": LOOP + "        buy = False\n        if c[i] > sma[i]:\n            buy = True\n        if buy:\n            entry = o[i]",
    "loop, flag both ways": LOOP + "        if c[i] > sma[i]:\n            want = 1\n        else:\n            want = 0\n        if want:\n            entry = o[i]",
    "loop, guard": LOOP + "        if c[i] <= sma[i]:\n            continue\n        entry = o[i]",
    "loop, one line": LOOP + "        net = c[i] / o[i] - 1.0002 if c[i] > sma[i] else 0.0",
    "comprehension": "c, o = df.Close.values, df.Open.values\nnets = [c[i] / o[i] - 1 for i in range(1, len(c)) if c[i] < c[i - 1]]",
    "rows": "df['sma'] = df.Close.rolling(20).mean()\nfor i, row in df.iterrows():\n    if row.Close > row.sma:\n        trades.append((i, row.Open))",
    "tuples": "for r in df.itertuples():\n    if r.close > last:\n        entry = r.open",
    "iloc": "for i in range(20, len(df)):\n    if df['Close'].iloc[i] > df['Close'].iloc[i - 20:i].mean():\n        price = df['Open'].iloc[i]",
    "in a function": "def backtest(df):\n    sig = df['close'] > df['close'].rolling(10).mean()\n    return (sig * df['close'].pct_change()).sum()",
}
HONEST = {
    "shifted": "sig = df.Close > df.Close.rolling(20).mean()\nnet = sig.shift(1) * (df.Close / df.Open - 1)\nnet2 = sig.shift() * df.Close.pct_change()",
    "shifted column": "df['sig'] = (df.Close > df.Close.rolling(20).mean()).astype(int)\ndf['sig'] = df['sig'].shift(1).fillna(0)\ndf['net'] = df.sig * df.Close.pct_change()",
    "forward return": "sig = df.Close > df.Close.rolling(5).mean()\nfwd = df.Close.shift(-1) / df.Close - 1\nfwd2 = df.Open.shift(-2) / df.Open.shift(-1) - 1\nnet = sig * fwd\nnet2 = sig * fwd2",
    "gap at the open": "gap = df.Open / df.Close.shift(1) - 1\nnet = (df.Close / df.Open - 1).where(gap < -0.01, 0)",
    "winners": "ret = df.Close.pct_change()\nwins = ret[ret > 0].mean()\ngain = ret.where(ret > 0, 0)\nd = df.Close.diff()\nup = np.where(d > 0, d, 0)",
    "candles": "green = df.Close > df.Open\nbody = (df.Close - df.Open)[green].mean()",
    "stop": "stop = df.Close.shift(1) * 0.98\nnet = np.where(df.Low < stop, stop / df.Close.shift(1) - 1, df.Close.pct_change())",
    "volatility": "ret = df.Close.pct_change()\nvol = ret.rolling(20).std()\nw = 0.1 / vol.shift(1)\nnet = w * ret",
    "next open": LOOP + "        if c[i] > sma[i] and i + 1 < len(o):\n            entry = o[i + 1]",
    "day before": LOOP + "        if c[i - 1] > sma[i - 1] and not qty:\n            qty = cash / o[i]",
    "pending order": LOOP + "        if pending:\n            entry = o[i]\n            pending = False\n        if c[i] > sma[i]:\n            pending = True",
    "pending order, leaving early": LOOP + "        if pending:\n            entry, pending = o[i], False\n            continue\n        pending = c[i] > sma[i]",
    "signal kept for tomorrow": LOOP + "        now = c[i] > sma[i]\n        if pending:\n            entry = o[i]\n        pending = now",
    "bought at the close, sold at an open": LOOP + "        if not qty and c[i] > sma[i]:\n            qty, entry, day = 1, c[i], i\n        if qty and i - day >= 5:\n            pnl = o[i] - entry",
    "stop through a gap": LOOP + "        if qty and df.Low.iloc[i] <= stop:\n            fill = min(o[i], stop)",
    "index moved on": LOOP.replace("for i in range(20, len(df)):", "i = 20\n    while i < len(c) - 1:") + "        if c[i] > sma[i]:\n            i += 1\n            entry = o[i]\n        i += 1",
    "inner loop": LOOP + "        if c[i] > sma[i]:\n            for j in range(i + 1, len(o)):\n                last = o[j]",
    "rows, yesterday": "prev = None\nfor i, row in df.iterrows():\n    if prev is not None and prev.Close > prev.sma:\n        entry = row.Open\n    prev = row",
    "own function": "sig = decide(df)\nnet = sig * df.Close.pct_change()",
    "shift in between": "def lag(x):\n    return x.shift(1)\nsig = lag(df.Close > df.Close.rolling(9).mean())\nnet = sig * df.Close.pct_change()",
}


@pytest.mark.parametrize("src", AHEAD.values(), ids=AHEAD.keys())
def test_it_finds(src):
    src = textwrap.dedent(src)
    assert lines(src) == [len(src.splitlines())]


@pytest.mark.parametrize("src", HONEST.values(), ids=HONEST.keys())
def test_it_leaves_honest_files_alone(src):
    assert lines(src) == []


def test_a_file_it_cannot_follow_is_read_to_the_end():
    odd = "import x\nclass A:\n    def f(self, *a, **k):\n        yield self.close[a[0]:]\nwith open('f') as f:\n    a = [*f]\ntry:\n    b = {**a}\nexcept E:\n    b = lambda q: q.close\nasync def g(): await b\nx[1:2, ..., None] = a\nmatch a:\n    case 1: pass\n"
    assert lines(odd) == []
