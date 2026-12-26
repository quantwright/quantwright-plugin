# SPDX-License-Identifier: MIT
"""For `qwk lint` on Python: a rule that knows a bar's close and trades at that bar's open, or earlier.

`find(tree)` reads the program from top to bottom and keeps, for each name and table column, the newest close (or volume) it was made from,
counted in half bars from the row at hand: the open of row t is 2t, its close 2t + 1, `shift(1)` takes 2 off. A finding is a trade priced
before the newest close its condition knows. Two shapes are read:

- columns: a return times a signal, or `ret.where(signal, 0)`, `np.where(signal, ret, 0)`, `ret[signal]`. The trade is priced where the
  return starts: close / open - 1 at the open, `close.pct_change()` at the close before.
- loops: `o[i]`, `df.Open.iloc[i]` or `row.Open` used under a condition made from `c[i]` or `row.Close`.

What can't be followed (a function of the user's own, a merge, an index that isn't a plain name) is left out, never guessed. A high or low in a
condition is no finding: an order that rests in the market fills inside the bar. Nor is a condition made of one bar's own prices alone (its
colour), or of the return it picks from: those describe bars."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace

COLUMNS = ""  # the frame of whole columns; a loop's frame is its index name
OPENS = {"open", "opens", "open_", "openprice", "o", "eröffnung", "eroeffnung"}
CLOSES = {"close", "closes", "close_", "closeprice", "adjclose", "volume", "c", "schluss", "stück"}
RANGE = {"high", "highs", "low", "lows", "h", "l", "hoch", "tief"}
KEEP = {"to_numpy", "astype", "fillna", "ffill", "copy", "rolling", "ewm", "expanding", "mean", "std", "sum", "max", "min", "median", "var",
        "quantile", "rank", "abs", "round", "clip", "cumsum", "cumprod", "cummax", "cummin", "gt", "lt", "ge", "le", "eq", "ne",
        "add", "sub", "mul", "div", "infer_objects", "squeeze", "rename", "replace"}
KEEP_ATTR = {"values", "T", "iloc", "loc", "iat", "at", "array"}
COMPARES = {"gt", "lt", "ge", "le", "eq", "ne"}
PASS_THROUGH = {"float", "int", "bool", "abs", "round", "Series", "array", "asarray", "sign", "nan_to_num", "maximum", "minimum", "max", "min", "logical_and",
                "logical_or", "logical_not", "where", "log", "log1p", "sqrt", "exp", "select"}


@dataclass(frozen=True)
class Val:
    known: dict = field(default_factory=dict)  # {frame: the newest close it was made from}
    price: tuple | None = None  # (frame, time, "open" | "close" | "range") of one plain price
    start: tuple | None = None  # (frame, time) at which a return begins
    signal: bool = False  # a comparison is in it
    move: tuple | None = None  # a comparison of a plain return, or of one bar's open and close: where that move starts
    const: bool = False  # no price in it
    table: str | None = None  # a table, or one row of it (`row`: its frame and time)
    row: tuple | None = None
    items: tuple | None = None


NOTHING = Val()


def _join(*vals: Val, **more) -> Val:
    known: dict = {}
    for v in vals:
        for f, t in v.known.items():
            known[f] = max(t, known.get(f, t))
    return Val(known=known, signal=any(v.signal for v in vals), const=all(v.const for v in vals), **more)


def _moved(v: Val, by: int) -> Val:
    """The same column `by` half bars later known (a shift of one row down is -2)."""
    def at(x):
        return (x[0], x[1] + by, *x[2:]) if x and x[0] == COLUMNS else x
    return replace(v, known={f: t + by if f == COLUMNS else t for f, t in v.known.items()}, price=at(v.price), start=at(v.start), move=at(v.move))


def _framed(v: Val, frame: str, by: int) -> Val:
    """One element of a column: row `frame` plus by / 2."""
    def at(x):
        return (frame, x[1] + by, *x[2:]) if x and x[0] == COLUMNS else None
    known = {frame: v.known[COLUMNS] + by} if COLUMNS in v.known else {}
    return replace(v, known=known, price=at(v.price), start=at(v.start), move=at(v.move), table=None, row=None, items=None)


def _word(name) -> str:
    return str(name).lower().replace(" ", "").replace("_", "") if name not in ("open_", "close_") else str(name)


def _named_price(name: str, short: bool = True) -> Val | None:
    w = _word(name)
    if not short and len(w) == 1:
        return None
    if w in OPENS:
        return Val(price=(COLUMNS, 0, "open"))
    if w in CLOSES:
        return Val(known={COLUMNS: 1}, price=(COLUMNS, 1, "close"))
    if w in RANGE:
        return Val(price=(COLUMNS, 1, "range"))
    return None


def _int(node) -> int | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        n = _int(node.operand)
        return None if n is None else -n
    return node.value if isinstance(node, ast.Constant) and type(node.value) is int else None


def _offset(node) -> tuple[str, int] | None:
    """(name, k) of an index written `i`, `i + k` or `i - k`."""
    if isinstance(node, ast.Name):
        return node.id, 0
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)) and isinstance(node.left, ast.Name):
        k = _int(node.right)
        return None if k is None else (node.left.id, k if isinstance(node.op, ast.Add) else -k)
    return None


class Reader:
    def __init__(self):
        self.names: dict[str, Val] = {}
        self.columns: dict[tuple[str, str], Val] = {}
        self.under: list[Val] = []  # the conditions the statement at hand stands under
        self.fresh: set[str] = set()  # names set in this turn of the loop already, whatever its conditions
        self.own: set[str] = set()  # functions defined in the file
        self.found: set[int] = set()

    # ---- expressions ----
    def of(self, n) -> Val:
        if n is None:
            return NOTHING
        return getattr(self, "_" + type(n).__name__, self._other)(n)

    def _other(self, n) -> Val:
        for c in ast.iter_child_nodes(n):
            if isinstance(c, ast.expr):
                self.of(c)
        return NOTHING

    def _Constant(self, n) -> Val:
        return Val(const=True)

    def _Name(self, n) -> Val:
        if n.id in self.names:
            return self.names[n.id]
        got = _named_price(n.id, short=False)
        return got or replace(NOTHING, table=n.id)

    def _Tuple(self, n) -> Val:
        items = tuple(self.of(e) for e in n.elts)
        return _join(*items, items=items) if items else Val(const=True)

    _List = _Tuple

    def _Dict(self, n) -> Val:
        return _join(*(self.of(v) for v in n.values)) if n.values else Val(const=True)

    def _column(self, table: Val, name: str) -> Val:
        v = self.columns.get((table.table, name)) or _named_price(name)
        if v is None:
            return NOTHING
        return _framed(v, table.row[0], table.row[1]) if table.row else v

    def _Attribute(self, n) -> Val:
        base = self.of(n.value)
        if n.attr in KEEP_ATTR:
            return base
        return self._column(base, n.attr) if base.table else NOTHING

    def _Subscript(self, n) -> Val:
        base, key = self.of(n.value), n.slice
        if base.items is not None and (k := _int(key)) is not None and -len(base.items) <= k < len(base.items):
            return base.items[k]
        if isinstance(key, ast.Tuple) and base.table and len(key.elts) == 2 and isinstance(key.elts[1], ast.Constant):  # .loc[i, "Close"]
            col = self._column(base, str(key.elts[1].value))
            if isinstance(key.elts[0], ast.Slice):
                return col if key.elts[0].lower is None and key.elts[0].upper is None else NOTHING
            at = _offset(key.elts[0])
            if at and not self.of(key.elts[0]).signal:
                return _framed(col, at[0], 2 * at[1])
            return self._picked(col, self.of(key.elts[0]), n)
        if isinstance(key, ast.Constant) and isinstance(key.value, str) and base.table:
            return self._column(base, key.value)
        if isinstance(key, ast.List):
            return base if base.table else NOTHING
        if isinstance(key, ast.Slice):
            end = _offset(key.upper) if key.upper is not None else None
            if not base.table and end and key.step is None:  # c[i - 20:i] ends one row before i
                return replace(_framed(base, end[0], 2 * end[1] - 2), price=None, start=None)
            return NOTHING
        mask = self.of(key)
        if mask.signal and COLUMNS in mask.known:
            return replace(base) if base.table else self._picked(base, mask, n)
        at = _offset(key)
        if at is None:
            return NOTHING
        if base.table and not base.row:
            return replace(NOTHING, table=base.table, row=(at[0], 2 * at[1]))
        return _framed(base, at[0], 2 * at[1])

    def _BinOp(self, n) -> Val:
        a, b = self.of(n.left), self.of(n.right)
        out = _join(a, b)
        if isinstance(n.op, (ast.Div, ast.Sub)) and a.price and b.price and a.price[0] == b.price[0] and b.price[1] < a.price[1]:
            return replace(out, start=b.price[:2])  # close / open, close - open
        if isinstance(n.op, ast.Div) and a.start and b.price and a.start[0] == b.price[0]:
            return replace(out, start=a.start)  # (close - open) / open
        if isinstance(n.op, (ast.Mult, ast.BitAnd)):
            for ret, sig in ((a, b), (b, a)):
                if ret.start and sig.signal and not ret.signal:
                    self._judge(ret, sig, n)
                    return replace(out, start=None)
        if b.const or a.const:
            one = a if b.const else b
            return replace(out, price=one.price, start=one.start, move=one.move)
        return out

    def _UnaryOp(self, n) -> Val:
        return self.of(n.operand)

    def _BoolOp(self, n) -> Val:
        vals = [self.of(v) for v in n.values]
        moves = {v.move for v in vals if v.known}
        return _join(*vals, move=moves.pop() if len(moves) == 1 else None)

    def _Compare(self, n) -> Val:
        vals = [self.of(n.left), *(self.of(c) for c in n.comparators)]
        move = next((v.start for v in vals if v.start), None)
        if move is None and all(v.price for v in vals) and len({(v.price[0], v.price[1] // 2) for v in vals}) == 1:
            move = min(v.price for v in vals)[:2]
        return replace(_join(*vals), signal=True, const=False, move=move)

    def _IfExp(self, n) -> Val:
        test = self.of(n.test)
        self.under.append(test)
        a = self.of(n.body)
        self._priced_at(n.body)
        self.under.pop()
        b = self.of(n.orelse)
        return _join(test, a, b)

    def _comprehension(self, n) -> Val:
        depth = len(self.under)
        kept = dict(self.names)
        for g in n.generators:
            self._loop_names(g.target, g.iter)
            for test in g.ifs:
                self.under.append(self.of(test))
        elt = self.of(n.elt)
        self._priced_at(n.elt)
        del self.under[depth:]
        self.names = kept
        return replace(_join(elt), known={})

    _ListComp = _GeneratorExp = _comprehension

    def _Call(self, n) -> Val:
        f, args = n.func, [self.of(a) for a in n.args]
        kw = {k.arg: k.value for k in n.keywords}
        given = {k: self.of(v) for k, v in kw.items()}
        if isinstance(f, ast.Attribute):
            base, m = self.of(f.value), f.attr
            module = isinstance(f.value, ast.Name) and f.value.id in ("np", "numpy", "pd", "pandas", "math")
            if m == "append":
                for a in n.args:
                    self._priced_at(a)
            if not module and (base.known or base.price or base.start):
                k = _int(n.args[0]) if n.args else _int(kw["periods"]) if "periods" in kw else 1
                if m == "shift":
                    return _moved(base, -2 * k) if k is not None and "freq" not in kw else NOTHING
                if m in ("pct_change", "diff"):
                    if k is None or k < 1:
                        return NOTHING
                    begins = (base.price[0], base.price[1] - 2 * k) if base.price and base.price[0] == COLUMNS and k == 1 else None
                    return _join(base, start=begins)
                if m in ("where", "mask") and args:
                    other = args[1] if len(args) > 1 else given.get("other", Val(const=True))
                    if m == "where" and other.const:
                        return self._picked(base, args[0], n)
                    return _join(base, args[0], other)
                if m in KEEP:
                    out = _join(base, *args)
                    if m in COMPARES:
                        return replace(out, signal=True, const=False)
                    same = m in ("to_numpy", "astype", "fillna", "copy", "infer_objects", "squeeze", "rename")
                    return replace(out, price=base.price, start=base.start, move=base.move) if same else out
                return NOTHING
            if not module and base.table:
                if m in ("copy", "dropna", "reset_index", "sort_index", "set_index"):
                    return base
                return NOTHING
            if module and m == "where" and len(args) == 3:
                test, yes, no = args
                if no.const and yes.start:
                    return self._picked(yes, test, n)
                return replace(_join(*args), signal=True)
            if module and m == "sign":
                return replace(_join(*args), signal=True)
            if module and m in ("log", "log1p") and args:
                return replace(_join(*args), start=args[0].start)
            if module and m in PASS_THROUGH:
                same = m in ("Series", "array", "asarray", "nan_to_num")
                return replace(_join(*args[:1]), price=args[0].price, start=args[0].start) if same and args else _join(*args)
            if module:
                return NOTHING
            return _join(*(replace(a, signal=False) for a in args)) if isinstance(f.value, ast.Name) and f.value.id in ("ta", "talib") else NOTHING
        if isinstance(f, ast.Name) and f.id in PASS_THROUGH and f.id not in self.own:
            out = _join(*args) if args else NOTHING
            return replace(out, price=args[0].price, start=args[0].start) if len(args) == 1 else out
        return NOTHING

    # ---- the two findings ----
    def _picked(self, ret: Val, sig: Val, n) -> Val:
        if ret.start and sig.signal:
            self._judge(ret, sig, n)
        return replace(_join(ret, sig), start=None)

    def _judge(self, ret: Val, sig: Val, n) -> None:
        if sig.move != ret.start and sig.known.get(ret.start[0], ret.start[1]) > ret.start[1]:
            self.found.add(n.lineno)

    def _priced_at(self, n) -> None:
        """An open taken as a price under a condition that knows this bar's close, or a later one."""
        for x in ast.walk(n):
            if isinstance(x, ast.Compare) or not isinstance(x, (ast.Subscript, ast.Attribute, ast.Name)):
                continue
            v = self.of(x)
            if v.price and v.price[2] == "open" and v.price[0] != COLUMNS and any(
                    not c.move and c.known.get(v.price[0], v.price[1]) > v.price[1] for c in self.under):
                self.found.add(x.lineno)

    # ---- statements ----
    def run(self, body: list[ast.stmt]) -> bool:
        """Read statements in order. True when they end by leaving (continue, break, return, raise)."""
        depth = len(self.under)
        try:
            return any(self._stmt(s) for s in body)
        finally:
            del self.under[depth:]

    def _set(self, target, v: Val) -> None:
        if isinstance(target, ast.Name):
            self._forget(target.id)
            if not self.under:
                self.fresh.add(target.id)
            self.names[target.id] = v
        elif isinstance(target, (ast.Tuple, ast.List)):
            for k, t in enumerate(target.elts):
                self._set(t, v.items[k] if v.items is not None and len(v.items) == len(target.elts) else NOTHING)
        elif isinstance(target, ast.Starred):
            self._set(target.value, NOTHING)
        elif isinstance(target, (ast.Subscript, ast.Attribute)):
            key = target.slice if isinstance(target, ast.Subscript) else None
            base = self.of(target.value)
            if isinstance(target, ast.Attribute):
                name = target.attr
            elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                name = key.value
            elif isinstance(key, ast.Tuple) and len(key.elts) == 2 and isinstance(key.elts[1], ast.Constant):  # .loc[mask, "signal"] = 1
                name, mask = str(key.elts[1].value), self.of(key.elts[0])
                old = self.columns.get((base.table, name), NOTHING)
                v = _join(v, mask, old) if mask.signal else NOTHING
            else:
                if isinstance(target.value, ast.Name) and target.value.id in self.names:  # x[i] = ...: no longer what it was made as
                    self.names[target.value.id] = NOTHING
                return
            if base.table and not base.row:
                self.columns[(base.table, name)] = v

    def _forget(self, frame: str) -> None:
        """An index that is set again names another row: what was known of its old row isn't of the new one."""
        def clean(v: Val) -> Val:
            if frame not in v.known and not (v.price and v.price[0] == frame) and not (v.start and v.start[0] == frame) and not (v.row and v.row[0] == frame):
                return v
            return replace(v, known={f: t for f, t in v.known.items() if f != frame}, price=None if v.price and v.price[0] == frame else v.price,
                           start=None if v.start and v.start[0] == frame else v.start, row=None if v.row and v.row[0] == frame else v.row,
                           table=None if v.row and v.row[0] == frame else v.table)
        self.names = {k: clean(v) for k, v in self.names.items()}
        self.under = [clean(v) for v in self.under]

    def _loop_names(self, target, it) -> None:
        """`for i, row in df.iterrows()`, `for row in df.itertuples()`, `for i, c in enumerate(close)`; any other target is an index."""
        call = it.func.attr if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) else it.func.id if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) else ""
        for x in ast.walk(target):
            if isinstance(x, ast.Name):
                self._forget(x.id)
                self.names.pop(x.id, None)
                self.names[x.id] = Val(const=True)
        pair = isinstance(target, ast.Tuple) and len(target.elts) == 2 and isinstance(target.elts[0], ast.Name)
        if call in ("iterrows", "itertuples"):
            table, row = self.of(it.func.value), target.elts[1] if pair else target
            frame = target.elts[0].id if pair else f"row of {it.lineno}"
            if table.table and isinstance(row, ast.Name):
                self.names[row.id] = replace(NOTHING, table=table.table, row=(frame, 0))
        elif call == "enumerate" and pair and it.args and isinstance(target.elts[1], ast.Name):
            v = self.of(it.args[0])
            if v.price or v.known:
                self.names[target.elts[1].id] = _framed(v, target.elts[0].id, 0)
        elif call == "zip" and isinstance(target, ast.Tuple) and len(target.elts) == len(it.args):
            for t, a in zip(target.elts, it.args):
                v = self.of(a)
                if isinstance(t, ast.Name) and (v.price or v.known):
                    self.names[t.id] = _framed(v, f"row of {it.lineno}", 0)

    def _merge(self, *states) -> None:
        """What holds whichever way was taken: of two ages of one name, the older."""
        merged = []
        for new in zip(*states):
            old = {}
            for k in {k for d in new for k in d}:
                vals = [d.get(k, NOTHING) for d in new]
                if all(v == vals[0] for v in vals):
                    old[k] = vals[0]
                    continue
                known = {f: min(v.known[f] for v in vals) for f in vals[0].known if all(f in v.known for v in vals)}
                old[k] = Val(known=known, signal=any(v.signal for v in vals), price=vals[0].price if len({v.price for v in vals}) == 1 else None,
                             start=vals[0].start if len({v.start for v in vals}) == 1 else None)
            merged.append(old)
        self.names, self.columns = merged

    def _branches(self, test: Val, *bodies) -> bool:
        """Each body from the same start; what holds after all of them stays. True when all of them leave."""
        start, ends, all_set, lefts = (self.names, self.columns), [], [], []
        for body in bodies:
            self.names, self.columns = dict(start[0]), dict(start[1])
            self.under.append(test)
            lefts.append(self.run(body))
            self.under.pop()
            if not lefts[-1]:
                ends.append((self.names, self.columns))
                all_set.append({k for k, v in self.names.items() if v is not start[0].get(k)})
        if not ends:
            self.names, self.columns = start
            return True
        # a name set either way, or set before in this turn and changed here, says what the condition said
        told = set.intersection(*all_set) | (set.union(*all_set) & self.fresh)
        for names, _ in ends:
            for k in told & names.keys():
                names[k] = replace(names[k], known=_join(names[k], test).known, signal=names[k].signal or test.signal, const=False)
        self._merge(*ends)
        if any(left and len(body) == 1 for left, body in zip(lefts, bodies)):  # `if not ...: continue`: the rest stands under it
            self.under.append(test)
        return False

    def _stmt(self, s) -> bool:
        if isinstance(s, (ast.Continue, ast.Break, ast.Raise)):
            return True
        if isinstance(s, ast.Return):
            self.of(s.value)
            if s.value is not None:
                self._priced_at(s.value)
            return True
        if isinstance(s, (ast.Assign, ast.AnnAssign)):
            if s.value is None:
                return False
            v = self.of(s.value)
            if not isinstance(s.value, ast.IfExp):
                self._priced_at(s.value)
            if v.table and not v.row and isinstance(s.value, (ast.Call, ast.Name)):  # df2 = df.copy(): the same columns under a new name
                for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                    if isinstance(t, ast.Name):
                        self.columns.update({(t.id, c): x for (tab, c), x in list(self.columns.items()) if tab == v.table})
                        self._forget(t.id)
                        self.names[t.id] = replace(NOTHING, table=t.id)
                return False
            for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                self._set(t, v if v.known or v.price or v.start or v.items or v.const or v.row or v.signal else
                          replace(NOTHING, table=t.id) if isinstance(t, ast.Name) else v)
        elif isinstance(s, ast.AugAssign):
            v = self.of(ast.copy_location(ast.BinOp(left=s.target, op=s.op, right=s.value), s))
            self._priced_at(s.value)
            self._set(s.target, replace(v, price=None))
        elif isinstance(s, ast.Expr):
            self.of(s.value)
        elif isinstance(s, ast.If):
            test = self.of(s.test)
            return self._branches(test, s.body, s.orelse)
        elif isinstance(s, (ast.For, ast.While)):
            kept = dict(self.names), dict(self.columns)
            depth, fresh, self.fresh = len(self.under), self.fresh, set()
            if isinstance(s, ast.For):
                self._loop_names(s.target, s.iter)
            else:
                self.under.append(self.of(s.test))
            self.run(s.body)
            del self.under[depth:]
            self.fresh = fresh
            self._merge(kept, (self.names, self.columns))
            self.run(s.orelse)
        elif isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.own.add(s.name)
            inner = Reader()
            inner.names, inner.own = {k: v for k, v in self.names.items()}, self.own
            for a in [*s.args.posonlyargs, *s.args.args, *s.args.kwonlyargs]:
                inner.names.pop(a.arg, None)
            inner.run(s.body)
            self.found |= inner.found
        elif isinstance(s, ast.ClassDef):
            self.run([x for x in s.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))])
        elif isinstance(s, ast.With):
            return self.run(s.body)
        elif isinstance(s, ast.Try):
            self.run(s.body)
            for h in s.handlers:
                self._branches(NOTHING, h.body, [])
            self.run([*s.orelse, *s.finalbody])
        return False


def find(tree: ast.Module) -> list[int]:
    """The lines with a trade priced before the newest close its condition knows, in order."""
    r = Reader()
    r.run(tree.body)
    return sorted(r.found)
