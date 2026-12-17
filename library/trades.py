# -*- coding: utf-8 -*-
"""THE TRADES OF A BOOK (the chart and the signal test run the same code, one engine, so a bug in one cannot
make the two disagree). The engine's books are
the one source of trades: a book's fills make its trades and nothing else does - the chart's trade boxes, the Signal test's equity, its
trades and its ledger, the engine's own reading of the position it holds and the trade it last closed are all read here.

  A TRADE opens at the fill that leaves a flat book holding - its side the fill's (a buy opens a long, a sale a short), its entry that
  fill's price - gives back PARTS at the fills that reduce it, each its share of what was taken at its own price, and ends at the fill
  that leaves the book flat, or is still open. Its GAIN is each part's move from the entry for its share and what is still held marked at
  a price: side x (sum share x (price / entry - 1) + held x (mark / entry - 1)). A fill that adds to an open trade, or that reverses one
  through flat, is refused by name: the engine's strategies take one entry per trade and close before they open the other side.
  ON CANDLES (on_candles): a fill lies on the candle whose stretch holds its moment - a closing-auction print just before the close it is
  stamped at; a moment between candles on the candle after it, the first close after it; before the first candle -1 (a trade entered
  before the grid keeps its own entry); after the last candle it has not happened on this grid. A trade's numbers on the grid: its gain,
  the deepest give-back from its best close and the worst cost against its entry (its entry and exit candles counting at their fills).
  THE BOOK'S VALUE (value): every trade made with all the book is worth when it opens - one position at a time - its value at each
  candle's close that worth times the trade's own value there (1 + its gain marked at the close), the book's value flat between trades.
  What it holds at a close: the stock's share of that value. Two positions held at once are refused by name.

Pure: no I/O, no clock. Run: python trades.py"""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import bisect
import sys

import numpy as np

WHY = {"turn": "entry", "re-entry": "re-entry", "break": "break", "memo": "memo",    # an order's why -> the trade's words (what opened it, what ended it)
       "trail": "stop", "fixed": "stop", "swing": "stop", "time": "time", "turn-exit": "signal", "swing-end": "turn", "event": "signal",
       "ended": "life ended"}                                   # what it held stopped trading: cash at its last close (matcher.life_end)
FLAT = 1e-12                                                    # the matcher's flat: a position this small is none


def words(why):
    """An order's why in the trade's words."""
    return WHY.get(why, why)


def moment(f):
    """Where a fill lies in time: its moment - a closing-auction print the session's last, just before the close it is stamped at."""
    return f["t"] - 1 if f.get("res") == "close" else f["t"]


def _signed(f):
    return f["qty"] if f["side"] == "BUY" else -f["qty"]


def _where(f):
    return "%s %s at %s" % (f["side"], f["qty"], f["t"])


def _one(fills, k0, k1):
    """ONE TRADE: fills[k0:k1] - the first opens it, each other gives back part of it."""
    f0 = fills[k0]
    side = 1 if f0["side"] == "BUY" else -1
    took = f0["qty"]
    held = took
    parts = []
    for k in range(k0 + 1, k1):
        f = fills[k]
        if (f["side"] == "BUY") == (side > 0):
            raise ValueError("a fill adds to an open trade (%s): a trade has one entry" % _where(f))
        if f["qty"] - held > FLAT:
            raise ValueError("a fill reverses the position through flat (%s): a strategy closes before it opens the other side" % _where(f))
        held -= f["qty"]
        parts.append({"fill": f, "price": f["price"], "share": f["qty"] / took})
    if held <= FLAT:
        held = 0.0
    return {"side": side, "entry": f0["price"], "took": took, "open": f0, "parts": parts, "held": held / took}


def of_fills(fills):
    """Every trade of a book's fills, in order."""
    out, pos, k0 = [], 0.0, None
    for k, f in enumerate(fills):
        if k0 is None:
            k0 = k
        pos += _signed(f)
        if abs(pos) <= FLAT:
            pos = 0.0
            out.append(_one(fills, k0, k + 1))
            k0 = None
    if k0 is not None:
        out.append(_one(fills, k0, len(fills)))
    return out


def held_from(fills, t):
    """WHETHER A BOOK'S FILLS HOLD ITS SECURITY AT OR AFTER THE MOMENT t (of_fills' own walk): a fill there, or a position still open when
    they end. A security they do not has no price anyone reads past t: a trade reads its closes only while it stands."""
    pos = 0.0
    for f in fills:
        if moment(f) >= t:
            return True
        pos += _signed(f)
        if abs(pos) <= FLAT:
            pos = 0.0
    return abs(pos) > FLAT


def open_trade(fills, pos):
    """The trade a book holding `pos` has open - from its fills back to the one that opened it - or None when flat."""
    if abs(pos) <= FLAT:
        return None
    k, p = len(fills), pos
    while k > 0:
        k -= 1
        p -= _signed(fills[k])
        if abs(p) <= FLAT:
            return _one(fills, k, len(fills))
    raise RuntimeError("the book's record does not hold the opening of its position (%s)" % pos)


def last_closed(fills, pos):
    """The last trade a book holding `pos` closed, or None before its first."""
    k, p, end = len(fills), pos, None
    while k > 0:
        k -= 1
        before = p - _signed(fills[k])
        if end is None:
            if abs(p) <= FLAT < abs(before):
                end = k + 1
        elif abs(before) <= FLAT:
            return _one(fills, k, end)
        p = before
    return None


def gain(tr, mark=None):
    """A trade's gain as a fraction: each part's move from the entry for its share, what is still held at `mark` (a short gains when the
    price falls); None when a price it needs is not known."""
    e = tr["entry"]
    if not e or e <= 0 or any(p["price"] is None for p in tr["parts"]) or (tr["held"] > 0 and mark is None):
        return None
    g = sum(p["share"] * (p["price"] / e - 1) for p in tr["parts"]) + (tr["held"] * (mark / e - 1) if tr["held"] > 0 else 0.0)
    return tr["side"] * g


def candle_of(m, starts, ends):
    """THE CANDLE A MOMENT LIES ON: the first whose end is past it (inside a candle's stretch that candle; in a gap the candle after it);
    -1 before the first candle; len(starts) after the last."""
    if not len(starts) or m < starts[0]:
        return -1
    return bisect.bisect_right(ends, m)


class Closes:
    """A SERIES' CLOSES ON A GRID, READ AS ARRAYS: the closes (NaN where the series has none) and, at each candle, the index of the last
    candle at or before it that has one (-1 before any) - what a held share is marked at (mark), for every candle of a stretch at once."""

    def __init__(self, cl, n):
        c = np.full(n, np.nan)
        m = min(len(cl), n)
        if m:
            c[:m] = np.asarray(cl[:m], dtype=float)                       # a list (None where none) or an array (NaN where none)
        self.c = c
        self.last = np.maximum.accumulate(np.where(np.isnan(c), -1, np.arange(n))) if n else np.zeros(0, dtype=np.int64)

    def marks(self, t_, k0, k1):
        """mark(t_, cl, k) for every k in k0..k1-1: the close there, else the last since the trade opened, else its entry."""
        j = self.last[k0:k1]
        return np.where(j >= max(t_["a"], 0), self.c[np.maximum(j, 0)], t_["p0"])


def closes_of(closes, n):
    """Each series' Closes over the grid's n candles: {key: Closes} from {key: its closes} - Closes as they are (made once by the reader
    that holds the grid), an array or a list (None where none) read as one, no series none."""
    return {key: cl if isinstance(cl, Closes) else Closes(cl if cl is not None else [], n) for key, cl in closes.items()}


class Held:
    """WHAT A BOOK HOLDS AT EACH CLOSE, MADE WHERE IT IS READ: a sequence over the grid's candles whose item k is what the book holds at
    k's close, in the valuation's own words, made whole in one pass on its first read - the Strategy pane reads it at every one of its
    own candles, a chart's run reads none of it, so a book valued over every candle of a long history makes no dictionary per candle."""

    def __init__(self, n, made):
        self._n, self._made, self._list = n, made, None              # `made()`: every item, in order

    def _all(self):
        if self._list is None:
            self._list = self._made()
        return self._list

    def __len__(self):
        return self._n

    def __getitem__(self, k):
        return self._all()[k]

    def __iter__(self):
        return iter(self._all())

    def __eq__(self, other):
        return self._all() == list(other)

    def __repr__(self):
        return repr(self._all())


def on_candles(books, starts, ends, closes):
    """THE TRADES ON A GRID OF CANDLES, for every pane: `books` [(key, fills)] - the engine's books, each a security's (the key names
    it); `starts` / `ends` the candles' stretches (nanoseconds); `closes` {key: [close or None per candle]} the prices a held position is
    marked at (a list or an array each, or their Closes). -> {"trades": every trade with a candle on the grid, in the order they
    opened - {key, side (+1 | -1), a (its opening candle, -1 before the grid), t0 (its opening moment), p0 (its entry), parts [{b, t, p,
    share, why, fill}] (given back on the grid), held (the share still held at the grid's end), end (its last candle: its closing part's,
    or the grid's last for one still open), p1 (its closing price, or its mark there), why (what ended it, "open" while held), why0 (what
    opened it), fill0 (its opening fill), gain (a fraction)}, "pos": the side held at each candle's close (0 flat)}. Its path numbers are
    the reader's that draws them (path_numbers)."""
    starts = np.asarray(starts, dtype=np.int64)
    ends = np.asarray(ends, dtype=np.int64)
    n = len(starts)
    arrs = closes_of({key: closes.get(key) for key, _f in books}, n)
    out = []
    for key, fills in books:
        c = arrs[key].c
        for tr in of_fills(list(fills)):
            a = candle_of(moment(tr["open"]), starts, ends)
            if a >= n:
                continue                                      # opened after the grid's last candle
            parts = []
            for p in tr["parts"]:
                b = candle_of(moment(p["fill"]), starts, ends)
                if b < n:
                    parts.append({"b": b, "t": p["fill"]["t"], "p": p["price"], "share": p["share"], "why": words(p["fill"]["why"]), "fill": p["fill"]})
            held = 1.0 - sum(p["share"] for p in parts)
            held = 0.0 if held <= FLAT else held
            if held == 0.0 and parts and parts[-1]["b"] < 0:
                continue                                      # wholly before the grid
            t_ = {"key": key, "side": tr["side"], "a": a, "t0": tr["open"]["t"], "p0": tr["entry"], "parts": parts, "held": held,
                  "why0": words(tr["open"]["why"]), "fill0": tr["open"]}
            if "position" in tr["open"]:
                t_["position"] = tr["open"]["position"]               # the position it is a leg of (a holding's): the slot rule counts that
            if held > 0:
                e = n - 1
                while e > max(a, 0) and np.isnan(c[e]):
                    e -= 1                                    # still held: marked at its series' last real close on the grid
                t_.update(end=e, p1=float(c[e]) if (e >= 0 and not np.isnan(c[e])) else None, why="open")
            else:
                t_.update(end=parts[-1]["b"], p1=parts[-1]["p"], why=parts[-1]["why"])
            t_["gain"] = gain({"side": tr["side"], "entry": tr["entry"], "parts": [{"price": p["p"], "share": p["share"]} for p in parts], "held": held}, t_["p1"])
            out.append(t_)
    out.sort(key=lambda x: x["t0"])
    pos = np.zeros(n, dtype=np.int64)
    for t_ in out:
        pos[max(t_["a"], 0):(n if t_["held"] > 0 else t_["end"])] = t_["side"]   # held at each close from its opening candle's until the candle it ended in - one still open through the grid's last
    return {"trades": out, "pos": pos.tolist()}


def path_numbers(t_, C):
    """A TRADE'S PATH NUMBERS, MADE WHERE THEY ARE DRAWN: the deepest give-back from the trade's best close and the worst cost against its
    entry (fractions) - over its entry, its candles' closes between, its exit, the entry and exit candles counting at their fills (a
    short's adverse move is up). `C` its series' Closes on the grid."""
    c = C.c
    mid = c[t_["a"] + 1:t_["end"]] if t_["end"] > t_["a"] + 1 else c[:0]
    mid = mid[~np.isnan(mid)]
    path = np.concatenate(([t_["p0"]] if t_["p0"] is not None else [], mid, [t_["p1"]] if t_["p1"] is not None else []))
    if not len(path):
        return 0.0, 0.0
    ep = t_["p0"]
    if t_["side"] >= 0:
        best = np.maximum.accumulate(path)[:-1]                       # the best close before each one: a new best gives nothing back
        give = 1 - path[1:] / best
        cost = 1 - path / ep if (ep and ep > 0) else None
    else:
        best = np.minimum.accumulate(path)[:-1]
        give = path[1:] / best - 1
        cost = path / ep - 1 if (ep and ep > 0) else None
    give = give[best > 0]
    dd = max(0.0, float(give.max())) if len(give) else 0.0
    return dd, (max(0.0, float(cost.max())) if cost is not None else 0.0)


def mark(t_, C, k):
    """The price a trade's held share stands at at candle k's close: its series' close there, else the last one since it opened, else its
    entry. `C` the series' Closes."""
    kk = min(k, len(C.last) - 1)
    j = int(C.last[kk]) if kk >= 0 else -1
    return float(C.c[j]) if j >= max(t_["a"], 0) else t_["p0"]


def held_share(t_, k):
    """WHAT OF A TRADE IS HELD AT CANDLE k'S CLOSE, ONE DEFINITION (2026-12-15: the book's value, the slot book, a window's results, a mix's
    ledger and the pane's holdings all ask it here): nothing before the candle it opened on; else 1 less the shares of its parts given
    back at candles up to k - a part given back inside candle k, at its open or anywhere in it, is gone by k's close, so a leg SOLD AT
    THE OPEN of k is NOT held at k's close, a leg bought at k's open is; a share at or below FLAT is none."""
    if t_["a"] > k:
        return 0.0
    h = 1.0 - sum(p["share"] for p in t_["parts"] if p["b"] <= k)
    return 0.0 if h <= FLAT else h


def _as_list(val):
    """A book's value per candle as the readers take it: floats, None where no candle was valued."""
    out = val.tolist()
    for k in np.flatnonzero(np.isnan(val)).tolist():
        out[k] = None
    return out


def _places(rows):
    """Every candle of many stretches at once: `rows` [(first candle, past the last)] -> (each place's candle, each place's row), the
    rows in their order, each row's candles in time order."""
    L = np.array([k1 - k0 for k0, k1 in rows], dtype=np.int64)
    if not len(L) or not L.sum():
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    row = np.repeat(np.arange(len(rows)), L)
    ks = np.arange(int(L.sum()), dtype=np.int64) + np.repeat(np.array([k0 for k0, _k1 in rows], dtype=np.int64) - (np.cumsum(L) - L), L)
    return ks, row


def _marks(trades, row, ks, arrs):
    """mark(t_, C, k) at every place at once: the close of the place's trade's series at its candle, else the last since the trade opened,
    else its entry."""
    m = np.empty(len(ks))
    a0 = np.array([max(t_["a"], 0) for t_ in trades], dtype=np.int64)[row]
    p0 = np.array([t_["p0"] for t_ in trades], dtype=float)[row]
    code = {k: i for i, k in enumerate(dict.fromkeys(t_["key"] for t_ in trades))}
    kc = np.array([code[t_["key"]] for t_ in trades], dtype=np.int64)[row]
    for key, i in code.items():
        sel = kc == i
        C = arrs[key]
        j = C.last[ks[sel]]
        m[sel] = np.where(j >= a0[sel], C.c[np.maximum(j, 0)], p0[sel])
    return m


def value(placed, closes, n):
    """THE BOOK'S VALUE AT EACH CANDLE'S CLOSE over a grid's `n` candles, from on_candles' trades: 1 before the first trade, every trade
    made with all it is worth when it opens (its "e0", set on it here), worth that times the trade's value at each close it is held through
    (marked at its series' close there, the last known one where there is none, its entry before any) and that times (1 + its gain) once
    it ends -> (value per candle, what is held at each close (Held): None flat, else {key, side, held (the share of the trade still held),
    w (the stock's share of the value, signed)}). What each trade starts with is decided in turn; every trade's candles are then valued in
    one pass over arrays, by the same arithmetic."""
    arrs = closes_of({t_["key"]: closes.get(t_["key"]) for t_ in placed}, n)
    val = np.full(n, np.nan)
    rows = []                                                           # each trade valued: (trade, first candle, past the last, what the book was worth when it opened, after each part what was sold and the share still held, where the parts fall)
    E, fill_from, prev = 1.0, 0, None
    for t_ in placed:
        if prev is not None and (prev["held"] > 0 or prev["parts"][-1]["t"] > t_["t0"]):
            raise ValueError("two positions held at once (%s and %s): the book's value counts one position at a time" % (prev["key"], t_["key"]))
        a = max(t_["a"], 0)
        if fill_from < min(a, n):
            val[fill_from:min(a, n)] = E
        t_["e0"] = E
        k1 = min(n if t_["held"] > 0 else t_["end"], n)
        if a < k1:
            p0, parts = t_["p0"], t_["parts"]
            sold, solds = 0.0, [0.0]                                  # after each part: what was sold (its moves summed in turn) and the share still held
            for p in parts:
                sold += p["share"] * (p["p"] / p0 - 1)
                solds.append(sold)
            hs = [held_share(t_, k_) for k_ in [a] + [p["b"] for p in parts]]   # held at its first close, and at the close of each part's candle (held_share); a candle reads the one after the parts given back by its close (J below) - an entry for parts sharing a candle that no candle reads is that candle's
            rows.append((t_, a, k1, E, solds, hs, np.maximum.accumulate(np.array([p["b"] for p in parts], dtype=np.int64)) if parts else np.zeros(0, dtype=np.int64)))
        if t_["held"] > 0:
            fill_from = n
        else:
            E = E * (1 + t_["gain"])
            fill_from = max(t_["end"], 0)
        prev = t_
    if fill_from < n:
        val[fill_from:n] = E
    ks, row = _places([(a, k1) for _t, a, k1, _e, _s, _h, _b in rows])
    trades = [r[0] for r in rows]
    if len(ks):
        nb = np.array([len(r[6]) for r in rows], dtype=np.int64)
        big = n + 2                                                     # each trade's parts in a range of its own: a part's candle is -1 .. n-1
        J = np.zeros(len(ks), dtype=np.int64)
        if nb.sum():
            keys = np.concatenate([i * big + r[6] for i, r in enumerate(rows)])
            J = np.searchsorted(keys, row * big + ks, side="right") - (np.cumsum(nb) - nb)[row]   # the parts given back by each candle
        at = (np.cumsum(nb + 1) - (nb + 1))[row] + J
        S = np.concatenate([np.asarray(r[4]) for r in rows])[at]
        H = np.concatenate([np.asarray(r[5]) for r in rows])[at]
        m = _marks(trades, row, ks, arrs)
        side = np.array([t_["side"] for t_ in trades], dtype=np.int64)[row]
        p0 = np.array([t_["p0"] for t_ in trades], dtype=float)[row]
        v = 1 + side * (S + H * (m / p0 - 1))
        val[ks] = np.array([r[3] for r in rows])[row] * v
    else:
        H = m = v = np.zeros(0)

    def made():
        out = [None] * n
        for k, i, h, mk, vk in zip(ks.tolist(), row.tolist(), H.tolist(), m.tolist(), v.tolist()):
            t_ = trades[i]
            out[k] = {"key": t_["key"], "side": t_["side"], "held": h, "w": t_["side"] * h * (mk / t_["p0"]) / vk} if h > 0 else None
        return out
    return _as_list(val), Held(n, made)


def _worth_now(cash, held, arrs, k):
    """The book's value at candle k's close, as the per-candle reckoning has it: the cash and each position's worth there (`held`
    [(trade, its worth as now held)] in the order the book took them), summed in that order."""
    pos = 0.0
    for t_, worth in held:
        pos += worth * (1 + t_["side"] * (mark(t_, arrs[t_["key"]], k) / t_["p0"] - 1))
    return cash + pos


def _valued(n, stretches, positions, arrs):
    """THE BOOK'S VALUE OVER ARRAYS: `stretches` [(first candle, its cash)] in time order - the cash from each to the next; `positions`
    [(trade, first candle, past the last, its worth there)] in the order the book took them - each position's worth times its value at
    each close (marked at its series' close), added in that order, so every candle sums what it held in the order the book holds it."""
    held = [(t_, k0, k1, worth) for t_, k0, k1, worth in positions if k1 > k0]
    ks, row = _places([(k0, k1) for _t, k0, k1, _w in held])
    trades = [x[0] for x in held]
    pos = np.zeros(n)
    if len(ks):
        terms = np.array([x[3] for x in held])[row] * (1 + np.array([t_["side"] for t_ in trades], dtype=np.int64)[row]
                                                       * (_marks(trades, row, ks, arrs) / np.array([t_["p0"] for t_ in trades], dtype=float)[row] - 1))
        pos = np.bincount(ks, weights=terms, minlength=n)              # summed place by place in the order given: each candle's positions in the order taken
    cash = np.empty(n)
    for i, (k0, c) in enumerate(stretches):
        cash[k0:stretches[i + 1][0] if i + 1 < len(stretches) else n] = c
    return cash + pos


def _held_at(snaps, val, arrs, n):
    """What a book of several positions holds at each close: {key: its share of the value, signed} or None (Held's items); `snaps`
    [(first candle, [(trade, its worth)] held from it)] in time order."""
    def made():
        out = [None] * n
        for i, (k0, held) in enumerate(snaps):
            k1 = snaps[i + 1][0] if i + 1 < len(snaps) else n
            if k1 <= k0 or not held:
                continue
            marks = [arrs[t_["key"]].marks(t_, k0, k1).tolist() for t_, _w in held]
            for j, k in enumerate(range(k0, k1)):
                w = {}
                for (t_, worth), m in zip(held, marks):
                    w[t_["key"]] = w.get(t_["key"], 0.0) + t_["side"] * worth * (m[j] / t_["p0"])
                vk = val[k]
                out[k] = {key: x / vk for key, x in w.items()} if (w and vk > 0) else None
        return out
    return made


def _spans(snaps, n):
    """Each position's stretches of one worth, in the order the book took them, from the book's states (_held_at's snaps)."""
    order, spans = [], {}
    for i, (k0, held) in enumerate(snaps):
        k1 = snaps[i + 1][0] if i + 1 < len(snaps) else n
        for t_, worth in held:
            if id(t_) not in spans:
                order.append(t_)
                spans[id(t_)] = []
            s_ = spans[id(t_)]
            if s_ and s_[-1][1] == k0 and s_[-1][2] == worth:
                s_[-1][1] = k1                                         # the same worth on: one stretch
            else:
                s_.append([k0, k1, worth])
    return [(t_, a, b, w) for t_ in order for a, b, w in spans[id(t_)]]


def value_slots(placed, closes, n, slots):
    """THE BOOK WITH A FIXED SLOT (2026-10-24, from the study on the IBS sleeve's own trades: a fixed slot of 1/40 made 5.6 %/yr at
    a worst fall of 7.5 %, an equal split among what was held 6.9 % at 49.6 %): ONE book over many names. A trade opening at candle a takes
    a slot - 1/N of the book's value at the close before (1 before any), never more than the cash it has; at most N positions are held at
    once, and a signal with no free slot is NOT TAKEN (it leaves the book - the slots go to the first to open, ties in the dataset's
    record order); each position is marked at its series' close (mark), a part given back at its price frees its share of the slot; the
    whole = the cash + the positions; idle cash earns nothing. -> (value per candle, what is held at each close {key: its
    share of the value, signed} or None (Held), the trades taken (each with "e0" = its slot in the book's units), the trades not taken).
    The book changes only at a candle where a trade opens or gives a part back: there it is decided in turn; its value at every close is
    then reckoned over arrays, each position added in the order the book took it - the per-candle arithmetic, at once.
    A POSITION OF SEVERAL LEGS (a holding: every trade whose opening fill names one position) takes ONE slot: taken or not as one thing at
    its first leg's opening, open while any leg is held; each leg takes its share of the slot - its opening fill's money, a value order's
    share of the position's unit - never more than the cash there is. A trade naming no position is a position of one leg, all of its slot."""
    N = int(slots) if isinstance(slots, (int, float)) and not isinstance(slots, bool) else 0
    if N < 1:
        raise ValueError("a book's slots are a count of positions, 1 or more: %r" % (slots,))
    arrs = closes_of({t_["key"]: closes.get(t_["key"]) for t_ in placed}, n)
    by_open = {}
    for t_ in placed:
        by_open.setdefault(max(t_["a"], 0), []).append(t_)
    events = sorted(k for k in set(by_open) | {p["b"] for t_ in placed for p in t_["parts"]} if 0 <= k < n)
    cash, open_, taken, skipped = 1.0, [], [], []
    slot_of, refused = {}, set()                                          # a taken position -> its slot; the positions not taken
    pos_of = lambda t_: t_.get("position", id(t_))
    held_at = lambda k: [(t_, t_["e0"] * held_share(t_, k)) for t_ in open_ if held_share(t_, k) > 0]
    stretches, snaps = [(0, cash)], [(0, [])]
    for k in events:
        prev_held = snaps[-1][1]                                          # what the book held through the candle before this one
        for t_ in open_:                                                  # the parts given back at this candle: the cash gets each part's worth at its price
            for p in t_["parts"]:
                if p["b"] == k:
                    cash += t_["e0"] * p["share"] * (1 + t_["side"] * (p["p"] / t_["p0"] - 1))
        open_ = [t_ for t_ in open_ if held_share(t_, k) > 0]
        prev = None
        for t_ in by_open.get(k, []):
            pid = pos_of(t_)
            if pid in refused:
                skipped.append(t_)
                continue
            if pid not in slot_of:
                if len({pos_of(x) for x in open_}) >= N:
                    refused.add(pid)
                    skipped.append(t_)
                    continue
                if prev is None:
                    prev = _worth_now(stretches[-1][1], prev_held, arrs, k - 1) if k > 0 else 1.0   # the value at the close before, as that candle reckoned it
                slot_of[pid] = min(prev / N, cash)
            size = min(slot_of[pid] * (t_["fill0"]["qty"] * t_["fill0"]["price"] if "position" in t_ else 1.0), cash)
            if size <= FLAT:
                if pid not in {pos_of(x) for x in open_}:
                    refused.add(pid)
                skipped.append(t_)
                continue
            t_["e0"] = size
            cash -= size
            for p in t_["parts"]:                                         # a part given back on the opening candle itself (a trade inside one candle of the grid): its sale comes back now
                if p["b"] <= k:
                    cash += size * p["share"] * (1 + t_["side"] * (p["p"] / t_["p0"] - 1))
            if held_share(t_, k) > 0:
                open_.append(t_)
            taken.append(t_)
        stretches.append((k, cash))
        snaps.append((k, held_at(k)))
    val = _as_list(_valued(n, stretches, _spans(snaps, n), arrs))
    return val, Held(n, _held_at(snaps, val, arrs, n)), taken, skipped


def value_shares(placed, closes, n):
    """THE BOOK AT CHOSEN SHARES (the board): ONE book holding several names at once, each trade the share its opening fill bought - a value order's money, its quantity at its price - of what
    the book is worth at that moment, never more than the cash it has; marked at each close as a slot's position is. In the order things happened inside a candle, so at one open the sales come first and the
    buys share what they gave. A name that could not sell keeps its money in it, marked at its last close, and the others take the cash there is; idle cash earns nothing. -> (value per candle, what is held at
    each close {key: its share of the value, signed} or None (Held)); each trade gets "share" and "e0" (its worth when it opened, in the book's units). Decided in turn at the candles where something happens;
    its value at every close then reckoned over arrays, each position added in the order the book took it."""
    arrs = closes_of({t_["key"]: closes.get(t_["key"]) for t_ in placed}, n)
    events = {}
    for t_ in placed:
        events.setdefault(max(t_["a"], 0), []).append((moment(t_["fill0"]), 1, t_, None))
        t_["share"] = t_["fill0"]["qty"] * t_["fill0"]["price"]
        for p in t_["parts"]:
            events.setdefault(max(p["b"], 0), []).append((moment(p["fill"]), 0, t_, p))
    cash, open_, left = 1.0, [], {}
    at = lambda t_, k: mark(t_, arrs[t_["key"]], k)
    stretches, snaps = [(0, cash)], [(0, [])]
    for k in sorted(k for k in events if k < n):
        for _m, opens, t_, p in sorted(events[k], key=lambda x: x[:2]):
            if not opens:
                cash += t_["e0"] * p["share"] * (1 + t_["side"] * (p["p"] / t_["p0"] - 1))
                left[id(t_)] -= p["share"]
                if left[id(t_)] <= FLAT:
                    open_.remove(t_)
                continue
            worth = cash + sum(x["e0"] * left[id(x)] * (1 + x["side"] * (at(x, k - 1) / x["p0"] - 1)) for x in open_)
            t_["e0"] = min(t_["share"] * worth, cash)
            cash -= t_["e0"]
            left[id(t_)] = 1.0
            open_.append(t_)
        stretches.append((k, cash))
        snaps.append((k, [(t_, t_["e0"] * left[id(t_)]) for t_ in open_]))
    val = _as_list(_valued(n, stretches, _spans(snaps, n), arrs))
    return val, Held(n, _held_at(snaps, val, arrs, n))


def in_window(placed, closes, val, a, b):
    """THE TRADES' RESULTS INSIDE A WINDOW of the grid's candles - from candle a's close to candle b's (value's trades, each with its
    "e0"), in units of the book's value at a's close: each part given back inside the window its share of the move from where the window
    found it (its entry when it opened after a's close, else its mark there), what is still held at b's close the same to its mark there
    -> [{trade, e0 (its worth when it opened, in those units), parts [(part, result)], open: result or None}] for every trade held inside
    the window. Their sum is the value's move over the window, (value[b] - value[a]) / value[a]."""
    out, read = [], {}
    for t_ in placed:
        if t_["a"] > b or (t_["held"] == 0 and t_["end"] <= a):
            continue                                          # opened after the window, or ended by its start
        if t_["key"] not in read:
            read.update(closes_of({t_["key"]: closes.get(t_["key"])}, len(val)))   # its series' Closes, as given (the account's) or read once
        cl = read[t_["key"]]
        e0 = t_["e0"] / val[a]
        ref = t_["p0"] if t_["a"] > a else mark(t_, cl, a)
        move = lambda share, px: e0 * share * t_["side"] * (px - ref) / t_["p0"]
        held_b = held_share(t_, b)                            # what is still held at b's close
        out.append({"trade": t_, "e0": e0, "parts": [(p, move(p["share"], p["p"])) for p in t_["parts"] if a < p["b"] <= b],
                    "open": move(held_b, mark(t_, cl, b)) if held_b > 0 else None})
    return out


def strip(bands, merge=True):
    """THE TRADE STRIP'S NUMBERS (2026-10-03, served - the page compounded them): `bands` = one source's trades on screen as
    (a, b, pct) - the visible part of each trade and its whole gain in percent. merge: consecutive bands of one sign become one
    streak spanning the run, its percentage the run's compounded result. -> {"streaks": [[a, b, pct, n]] in order of start,
    "total": every band's percentage compounded (the same merged or not), None with no bands, "atOnce": the most positions held at once}.
    A ROW WHOSE TRADES OVERLAP HAS NO SUM (2026-11-04, a name held by several pairs of a mix read 'Σ +730.8%' against a whole of x2.15): compounding is one position after
    another; several at once multiply into a number that means nothing, so such a row gives no streaks and no total, only how many it holds. One that ends at the open another begins at is no overlap.
    WHAT A ROW ADDED TO THE WHOLE (the board): a band may carry a fourth number, what its trade added to the book in points (strategy.backtest, the ledger's own): -> "added", their sum. Compounding such a row's boxes would only give the fund's own gain."""
    added = [x[3] for x in bands if len(x) > 3]
    bands = [x[:3] for x in bands]
    said = {"added": sum(added)} if added else {}
    open_ends, at_once = [], 0
    for a, b, _p in sorted(bands, key=lambda x: x[0]):
        open_ends = [e for e in open_ends if e > a]
        open_ends.append(b)
        at_once = max(at_once, len(open_ends))
    if at_once > 1:
        return dict(said, streaks=[], total=None, atOnce=at_once)
    out = []
    for a, b, p in sorted(bands, key=lambda x: x[0]):
        last = out[-1] if out else None
        if merge and last is not None and (last[2] < 0) == (p < 0):
            last[1] = max(last[1], b)
            last[2] = ((1 + last[2] / 100) * (1 + p / 100) - 1) * 100
            last[3] += 1
        else:
            out.append([a, b, p, 1])
    total = None
    if bands:
        m = 1.0
        for _a, _b, p in bands:
            m *= 1 + p / 100
        total = (m - 1) * 100
    return dict(said, streaks=out, total=total, atOnce=at_once)


# ---------------------------------------------------------------- selftest ------------------------------
def _selftest():
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  -- %s" % (note,)))
        if not cond:
            fails.append(name)
    S = 10 ** 9                                                    # a rig's candles: one a second, k at [k s, k+1 s)
    st, en = [k * S for k in range(8)], [(k + 1) * S for k in range(8)]
    F = lambda k, side, q, px, why="", res=None, off=0: {"t": k * S + off, "side": side, "qty": q, "price": px, "why": why, "res": res}
    cl = [100, 100, 104, 110, 101, 95, 96, 98]
    # ONE TRADE SOLD IN PARTS: bought 1 at 100 on candle 1, half sold at 110 on candle 3, the rest at 95 on candle 5
    fs = [F(1, "BUY", 1.0, 100.0, "turn"), F(3, "SELL", 0.5, 110.0, "tp1"), F(5, "SELL", 0.5, 95.0, "trail")]
    tr = of_fills(fs)
    chk("ONE TRADE: opened by the buy, two parts each half of what was taken, flat after; its gain each part's move for its share - 0.5 x 10% + 0.5 x -5% = +2.5%",
        len(tr) == 1 and tr[0]["side"] == 1 and tr[0]["entry"] == 100.0 and [p["share"] for p in tr[0]["parts"]] == [0.5, 0.5] and tr[0]["held"] == 0.0 and abs(gain(tr[0]) - 0.025) < 1e-12, tr)
    auction = [F(1, "BUY", 1.0, 100.0), F(4, "SELL", 1.0, 101.0, res="close")]
    chk("HELD FROM A MOMENT: a fill there or later, or a position still open at the end; a trade wholly before it is not; never traded is not; a short still open is; a closing-auction print lies just before the close it is stamped at",
        held_from(fs, 5 * S) and held_from(fs, 4 * S) and not held_from(fs, 5 * S + 1) and held_from(fs[:2], 7 * S) and not held_from([], 0) and held_from([F(6, "SELL", 1.0, 90.0)], 7 * S)
        and held_from(auction, 4 * S - 1) and not held_from(auction, 4 * S), [held_from(fs, k * S) for k in range(8)])
    seam_h = []
    for fills_h in (fs, fs[:2], [F(2, "BUY", 1.0, 100.0), F(3, "SELL", 1.0, 104.0), F(5, "BUY", 1.0, 95.0)]):
        tr_h = on_candles([("X", fills_h)], st, en, {"X": cl})["trades"]
        seam_h.extend(held_from(fills_h, st[k]) == any(t_["held"] > 0 or t_["end"] >= k for t_ in tr_h) for k in range(8))
    chk("HELD FROM A MOMENT AGREES WITH THE TRADES: at each candle's start, held_from says so exactly when a trade on the grid is still held or ends at or after that candle", all(seam_h), seam_h)
    oc = on_candles([("X", fs)], st, en, {"X": cl})
    t0 = oc["trades"][0]
    chk("ON CANDLES: in on candle 1, parts on candles 3 and 5 in the trade's words (a trailing stop's sale says stop), ended there; held at the closes of candles 1-4",
        (t0["a"], [(p["b"], p["p"], p["share"], p["why"]) for p in t0["parts"]], t0["end"], t0["p1"], t0["why"], t0["why0"]) == (1, [(3, 110.0, 0.5, "tp1"), (5, 95.0, 0.5, "stop")], 5, 95.0, "stop", "entry")
        and oc["pos"] == [0, 1, 1, 1, 1, 0, 0, 0] and abs(t0["gain"] - 0.025) < 1e-12, (t0, oc["pos"]))
    pn0 = path_numbers(t0, closes_of({"X": cl}, 8)["X"])
    chk("...the deepest give-back from its best close (110 on candle 3 to its exit 95: 13.6%) and the worst cost against its entry (95: 5%)",
        abs(pn0[0] - (1 - 95 / 110)) < 1e-12 and abs(pn0[1] - 0.05) < 1e-12, pn0)
    v, h = value(oc["trades"], {"X": cl}, 8)
    want = [1.0, 1.0, 1.04, 1.1, 0.5 * 1.1 + 0.5 * 1.01, 1.025, 1.025, 1.025]   # candle 4: half sold at 110, half held at 101
    chk("THE BOOK'S VALUE: all of it in at 100, marked at each close; after the half sold, the cash and the half held at 101; flat at +2.5% once the rest is sold",
        all(abs(x - y) < 1e-12 for x, y in zip(v, want)), v)
    hw = [None if x is None else (x["key"], x["held"], round(x["w"], 12)) for x in h]
    chk("...what it holds: all of it in the stock until the sale; at the sale's close half (55 held at 110, 55 cash), then the half held's share of the value (50.5 of 105.5); flat after",
        hw[:6] == [None, ("X", 1.0, 1.0), ("X", 1.0, 1.0), ("X", 0.5, 0.5), ("X", 0.5, round(0.505 / 1.055, 12)), None], hw)
    hsh = [held_share(t0, k) for k in range(8)]
    chk("WHAT IS HELD AT A CLOSE, ONE DEFINITION (held_share): bought at candle 1's open - held at 1's close; half given back at candle 3 - half held at 3's close; the rest sold at candle 5's OPEN - nothing held at 5's close; nothing before the entry; the book's value holds exactly that at every close",
        hsh == [0.0, 1.0, 1.0, 0.5, 0.5, 0.0, 0.0, 0.0] and [0.0 if x is None else x["held"] for x in h] == hsh, (hsh, hw))
    for wa, wb in ((0, 7), (2, 4), (3, 7), (4, 5)):
        iw = in_window(oc["trades"], {"X": cl}, v, wa, wb)
        tot = sum(r for x in iw for _p, r in x["parts"]) + sum(x["open"] or 0.0 for x in iw)
        chk("IN A WINDOW (%d, %d]: the parts given back inside it and what is held at its end sum to the value's move over it (%.6f)" % (wa, wb, (v[wb] - v[wa]) / v[wa]),
            abs(tot - (v[wb] - v[wa]) / v[wa]) < 1e-12, (tot, iw))
    # THE SEAM WITH THE BOOK: the matcher's own reading of the same fills
    import matcher as M
    bk = M.Book()
    for f in fs:
        M._apply(bk, M.Order(f["side"], "MKT", qty=f["qty"], why=f["why"]), f["price"], {"t": f["t"], "t_end": f["t"], "t_open": f["t"], "session": 0, "res": "x", "coarse": False}, False)
    lc = M.last_closed(bk)
    chk("THE BOOK READS THE SAME: the matcher's last closed trade from its own fills is this trade, its gain the same", lc is not None and abs(lc["result"] - t0["gain"]) < 1e-12, lc)
    bk2 = M.Book()
    for f in fs[:2]:
        M._apply(bk2, M.Order(f["side"], "MKT", qty=f["qty"], why=f["why"]), f["price"], {"t": f["t"], "t_end": f["t"], "t_open": f["t"], "session": 0, "res": "x", "coarse": False}, False)
    ps = M.position(bk2)
    chk("...and the position it holds: half, entry 100 (the book's average), half sold, filled when the buy filled", ps is not None and abs(ps["qty"] - 0.5) < 1e-12 and ps["entry"] == bk2.avg == 100.0
        and abs(ps["sold"] - 0.5) < 1e-12 and ps["filled"] == fs[0]["t"], ps)
    # STILL OPEN at the grid's end, marked at the last real close; a part after the grid is not on it
    oo = on_candles([("X", fs)], st[:5], en[:5], {"X": cl[:4] + [None]})
    t1 = oo["trades"][0]
    chk("STILL HELD AT THE GRID'S END: the sale after the grid has not happened on it; half held, marked at the last real close (110 on candle 3 - candle 4 has none)",
        (t1["why"], t1["held"], t1["end"], t1["p1"], len(t1["parts"])) == ("open", 0.5, 3, 110, 1) and abs(t1["gain"] - 0.1) < 1e-12 and oo["pos"] == [0, 1, 1, 1, 1], (t1, oo["pos"]))
    # A SHORT: sold at 96 on candle 2, covered at 90 on candle 5 - a short gains when the price falls; held as a short book
    cs = [100, 100, 96, 110, 120, 90, 90, 90]
    ss = on_candles([("C", [F(2, "SELL", 1.0, 96.0, "turn"), F(5, "BUY", 1.0, 90.0, "turn-exit")])], st, en, {"C": cs})
    vs, hs = value(ss["trades"], {"C": cs}, 8)
    chk("A SHORT: sold at 96, covered at 90 - its gain (96 - 90) / 96 = +6.25%; the book worth 1 + (96 - P) / 96 at each close (candle 4 at 120: 0.75), +6.25% once covered",
        ss["trades"][0]["side"] == -1 and abs(ss["trades"][0]["gain"] - 0.0625) < 1e-12 and abs(vs[4] - 0.75) < 1e-12 and abs(vs[5] - 1.0625) < 1e-12 and ss["pos"][2:5] == [-1, -1, -1]
        and hs[2]["w"] < 0 and hs[2]["side"] == -1, (vs, ss["pos"]))
    sn = on_candles([("C", [F(1, "SELL", 1.0, 95.0), F(4, "BUY", 1.0, 80.0)])], st[:5], en[:5], {"C": [100, 95, 90, 99, 80]})["trades"][0]
    pns = path_numbers(sn, closes_of({"C": [100, 95, 90, 99, 80]}, 5)["C"])
    chk("A SHORT'S NUMBERS: sold at 95, covered at 80 = +15.79%; the give-back from its best close 90 up to 99 = 10%; the worst cost against 95 = the 99 close, 4.21%",
        abs(sn["gain"] - (1 - 80 / 95)) < 1e-12 and abs(pns[0] - (99 / 90 - 1)) < 1e-12 and abs(pns[1] - (99 / 95 - 1)) < 1e-12, (sn, pns))
    # A FLIP: the long sold at 105 at candle 5's open and a short sold there - one after the other, at one moment
    fl = [("L", [F(2, "BUY", 1.0, 100.0), F(5, "SELL", 1.0, 105.0)]), ("S", [F(5, "SELL", 1.0, 105.0), F(7, "BUY", 1.0, 100.0)])]
    cf = [100, 100, 100, 110, 120, 100, 104, 100]
    of = on_candles(fl, st, en, {"L": cf, "S": cf})
    vf, _hf = value(of["trades"], {"L": cf, "S": cf}, 8)
    chk("A FLIP AT ONE MOMENT: the long ends at 105 (+5%) and the short opens with all of it there - worth 1.05 x (1 + (105 - P) / 105) at each close, 1.05 x (1 + 5/105) covered at 100",
        [t["key"] for t in of["trades"]] == ["L", "S"] and abs(vf[5] - 1.05 * (1 + 5 / 105)) < 1e-12 and abs(vf[6] - 1.05 * (1 + 1 / 105)) < 1e-12 and abs(vf[7] - 1.05 * (1 + 5 / 105)) < 1e-12, vf)
    # A TRIP: in and out in one candle (an entry and its own stop at one instant); a closing-auction print on the candle it closes
    tp = on_candles([("D", [F(1, "BUY", 1.0, 50.0), F(1, "SELL", 1.0, 48.0, "trail")])], st, en, {"D": cl})
    mc = on_candles([("D", [F(1, "BUY", 1.0, 50.0), F(4, "SELL", 1.0, 52.0, "time", res="close")])], st, en, {"D": cl})
    chk("A TRIP: bought and stopped in candle 1 - one trade on one candle, flat at its close; a sale at the close stamped at candle 3's end lies on candle 3",
        (tp["trades"][0]["a"], tp["trades"][0]["end"], tp["pos"][1]) == (1, 1, 0) and mc["trades"][0]["end"] == 3 and mc["pos"][3] == 0 and mc["pos"][2] == 1, (tp, mc["pos"]))
    # BEFORE THE GRID: a trade entered before the first candle keeps its own entry and starts at -1; one wholly before is not on the grid
    bg = on_candles([("E", [F(0, "BUY", 1.0, 5.0), F(3, "SELL", 1.0, 6.0)]), ("W", [F(0, "BUY", 1.0, 5.0), F(1, "SELL", 1.0, 6.0)])], st[2:], en[2:], {"E": [5.5] * 6})
    chk("BEFORE THE GRID: E entered before the first candle at 5 - on the grid from -1, its own entry, sold on candle 1 (the grid's); W wholly before is not there",
        [(t["key"], t["a"], t["p0"], t["end"]) for t in bg["trades"]] == [("E", -1, 5.0, 1)] and bg["pos"][:2] == [1, 0], bg)
    # A MOMENT IN A GAP lies on the candle after it
    gst, gen = [0, 10 * S], [5 * S, 15 * S]
    chk("A MOMENT BETWEEN CANDLES lies on the candle after it (the first close after it); inside a candle that candle; before -1; after the last none",
        (candle_of(7 * S, gst, gen), candle_of(3 * S, gst, gen), candle_of(-1, gst, gen), candle_of(16 * S, gst, gen)) == (1, 0, -1, 2))
    # REFUSED BY NAME: an add, a reversal through flat, two positions at once
    def raises(f):
        try:
            f()
            return False
        except ValueError:
            return True
    chk("REFUSED BY NAME: a fill adding to an open trade; a fill reversing it through flat; two positions held at once in the book's value",
        raises(lambda: of_fills([F(1, "BUY", 1.0, 10.0), F(2, "BUY", 1.0, 11.0)])) and raises(lambda: of_fills([F(1, "BUY", 1.0, 10.0), F(2, "SELL", 2.0, 11.0)]))
        and raises(lambda: value(on_candles([("A", [F(1, "BUY", 1.0, 10.0)]), ("B", [F(2, "BUY", 1.0, 10.0)])], st, en, {})["trades"], {}, 8)))
    # THE BOOK WITH A FIXED SLOT (2026-10-24): X bought at 100 on candle 1, sold at 120 on candle 3 (+20 %); Y bought at 50 on candle 2, held to
    # the end at 55; two slots: X takes 1/2 of the book (1.0) at candle 1, Y 1/2 of the book's value at candle 1's close (1.0) at candle 2 - the cash
    # is then 0; X's sale returns 0.6 at candle 3; the book 1.05 at candle 2 (0.55 + 0.5), 1.12 at 3 (0.6 cash + 0.52), 1.15 at the end. One slot: Y is not taken
    import numpy as np
    stw = np.arange(6, dtype=np.int64) * 10 ** 9
    fx = [F(1, "BUY", 1.0, 100.0), F(3, "SELL", 1.0, 120.0)]
    fy = [F(2, "BUY", 1.0, 50.0)]
    clw = {"X": [100, 100, 110, 120, 120, 120], "Y": [50, 50, 50, 52, 54, 55], "Z": [10] * 6}
    ocw = on_candles([("X", fx), ("Y", fy)], stw, stw + 10 ** 9, clw)
    vw, hw, taken, skipped = value_slots(ocw["trades"], clw, 6, 2)
    want_w = [1.0, 1.0, 1.05, 1.12, 1.14, 1.15]
    chk("THE BOOK WITH TWO SLOTS: X's slot 0.5 at candle 1, Y's 0.5 at candle 2 (the cash gone), X's sale 0.6 back at candle 3 - the book 1, 1, 1.05, 1.12, 1.14, 1.15; held: X and Y at candle 2 each its market value over the book, Y alone at 4; both trades taken with their slots as e0",
        all(abs(a_ - b_) < 1e-12 for a_, b_ in zip(vw, want_w)) and set(hw[2]) == {"X", "Y"} and abs(hw[2]["X"] - 0.55 / 1.05) < 1e-12 and abs(hw[2]["Y"] - 0.5 / 1.05) < 1e-12 and set(hw[4]) == {"Y"} and hw[0] is None
        and [t_["key"] for t_ in taken] == ["X", "Y"] and abs(sum(t_["e0"] for t_ in taken) - 1.0) < 1e-12 and not skipped, (vw, hw, [t_["key"] for t_ in taken]))
    said_w = [sorted(hw[k] or {}) for k in range(6)]
    chk("...WHAT THE SLOT BOOK HOLDS AT A CLOSE IS held_share's: X sold at candle 3's open is not held at 3's close, Y bought at 2's open is held at 2's - at every close the names it holds are the trades held_share says are held",
        said_w == [sorted(t_["key"] for t_ in taken if held_share(t_, k) > 0) for k in range(6)] and said_w[3] == ["Y"] and said_w[2] == ["X", "Y"], said_w)
    ocw1 = on_candles([("X", fx), ("Y", fy)], stw, stw + 10 ** 9, clw)
    v1, h1, taken1, skipped1 = value_slots(ocw1["trades"], clw, 6, 1)
    chk("ONE SLOT: X takes the whole book at candle 1, Y's signal at candle 2 finds no free slot and is NOT TAKEN - the book 1.1 at candle 2, 1.2 from the sale on; Y alone among the trades not taken",
        all(abs(a_ - b_) < 1e-12 for a_, b_ in zip(v1, [1.0, 1.0, 1.1, 1.2, 1.2, 1.2])) and [t_["key"] for t_ in taken1] == ["X"] and [t_["key"] for t_ in skipped1] == ["Y"] and h1[4] is None, (v1, [t_["key"] for t_ in skipped1]))
    # THE BOOK IS VALUED OVER ARRAYS: a seeded book of four slots over five names - closes with gaps, parts given back, a trade from before
    # the grid, signals with no free slot - valued at once, and by the per-candle reckoning that defines it: the cash and each position held
    # marked at its last close, in the order the book took them, at every close; the value and what is held the same to the last bit
    import random as _rnd
    rg = _rnd.Random(7)
    n5 = 60
    keys5 = ["A", "B", "C", "D", "E"]
    cl5 = {k_: [None if rg.random() < 0.15 else round(50 + 30 * rg.random(), 2) for _ in range(n5)] for k_ in keys5}
    placed5 = []
    for i_ in range(40):
        a_ = rg.randrange(-1, n5 - 2)
        parts_ = []
        b_ = a_
        left_ = 1.0
        while left_ > 0 and rg.random() < 0.8:
            b_ = min(n5 - 1, max(b_, 0) + rg.randrange(0, 6))
            sh_ = left_ if rg.random() < 0.6 else round(left_ / 2, 6)
            parts_.append({"b": b_, "p": round(50 + 30 * rg.random(), 2), "share": sh_})
            left_ = left_ - sh_
        held_ = 0.0 if left_ <= FLAT else left_
        placed5.append({"key": rg.choice(keys5), "side": rg.choice((1, -1)), "a": a_, "t0": i_, "p0": round(50 + 30 * rg.random(), 2), "parts": parts_, "held": held_,
                        "end": (n5 - 1) if held_ > 0 else parts_[-1]["b"]})
    placed5[0]["a"] = -1                                           # one entered before the grid's first candle
    placed5.sort(key=lambda t_: (max(t_["a"], 0), t_["t0"]))
    covers5 = (any(t_["a"] < 0 for t_ in placed5), any(t_["parts"] and t_["parts"][0]["b"] == max(t_["a"], 0) for t_ in placed5), any(t_["held"] > 0 for t_ in placed5))
    got5 = value_slots([dict(t_) for t_ in placed5], cl5, n5, 4)

    def by_candle(placed, closes, n, N):                            # the book, candle by candle
        by_open = {}
        for t_ in placed:
            by_open.setdefault(max(t_["a"], 0), []).append(t_)
        cash, open_, val, held, taken = 1.0, [], [None] * n, [None] * n, []
        h_at = lambda t_, k: max(0.0, 1.0 - sum(p_["share"] for p_ in t_["parts"] if p_["b"] <= k))
        C = closes_of(closes, n)
        for k in range(n):
            for t_ in open_:
                for p_ in t_["parts"]:
                    if p_["b"] == k:
                        cash += t_["e0"] * p_["share"] * (1 + t_["side"] * (p_["p"] / t_["p0"] - 1))
            open_ = [t_ for t_ in open_ if h_at(t_, k) > FLAT]
            prev = val[k - 1] if k > 0 else 1.0
            for t_ in by_open.get(k, []):
                if len(open_) >= N:
                    continue
                size = min(prev / N, cash)
                if size <= FLAT:
                    continue
                t_["e0"] = size
                cash -= size
                for p_ in t_["parts"]:
                    if p_["b"] <= k:
                        cash += size * p_["share"] * (1 + t_["side"] * (p_["p"] / t_["p0"] - 1))
                if h_at(t_, k) > FLAT:
                    open_.append(t_)
                taken.append(t_)
            pos, w = 0.0, {}
            for t_ in open_:
                h = h_at(t_, k)
                m = mark(t_, C[t_["key"]], k)
                pos += t_["e0"] * h * (1 + t_["side"] * (m / t_["p0"] - 1))
                w[t_["key"]] = w.get(t_["key"], 0.0) + t_["side"] * t_["e0"] * h * (m / t_["p0"])
            val[k] = cash + pos
            held[k] = {key: x / val[k] for key, x in w.items()} if (w and val[k] > 0) else None
        return val, held, taken
    want5 = by_candle([dict(t_) for t_ in placed5], cl5, n5, 4)
    chk("THE BOOK IS VALUED OVER ARRAYS: a seeded book of four slots over five names with gaps in their closes, parts given back, a trade from before the grid and signals with no free slot - "
        "its value and what it holds at every close, valued at once, are the per-candle reckoning's to the last bit, and the same trades taken",
        got5[0] == want5[0] and list(got5[1]) == want5[1] and [t_["t0"] for t_ in got5[2]] == [t_["t0"] for t_ in want5[2]] and len(got5[3]) > 0 and all(covers5),
        (covers5, len(got5[3]), [(k_, x, y) for k_, (x, y) in enumerate(zip(got5[0], want5[0])) if x != y][:3]))
    chk("THE SLOTS ARE A COUNT, 1 OR MORE: 0 and 'many' refused by name", raises(lambda: value_slots([], clw, 6, 0)) and raises(lambda: value_slots([], clw, 6, "many")))
    # A TRADE INSIDE ONE CANDLE OF THE GRID (2026-10-24, found at month candles): bought at 100 and sold at 110 on candle 2 - its slot (1/2 of the book)
    # comes back with its gain on that candle; the book 1.05 from candle 2, a second slot free for Y at candle 3
    fz = [F(2, "BUY", 1.0, 100.0, off=10), F(2, "SELL", 1.0, 110.0, off=20)]
    ocz = on_candles([("X", fz), ("Y", [F(3, "BUY", 1.0, 50.0)])], stw, stw + 10 ** 9, clw)
    vz, hz, takenz, skippedz = value_slots(ocz["trades"], clw, 6, 2)
    chk("A TRADE OPENED AND GIVEN BACK ON ONE CANDLE keeps its money: X's half slot bought at 100 and sold at 110 on candle 2 - the book 1.05 from there, nothing held of X at that close, Y's slot at candle 3 a half of 1.05; both trades taken",
        all(abs(a_ - b_) < 1e-12 for a_, b_ in zip(vz, [1.0, 1.0, 1.05, 1.05 + 0.525 * (52 / 50 - 1), 1.05 + 0.525 * (54 / 50 - 1), 1.05 + 0.525 * (55 / 50 - 1)])) and hz[2] is None and set(hz[3]) == {"Y"}
        and [t_["key"] for t_ in takenz] == ["X", "Y"] and not skippedz, (vz, hz, [t_["key"] for t_ in takenz]))
    # A POSITION OF SEVERAL LEGS TAKES ONE SLOT (a holding): two slots; P = A and B at half its money each from candle 1 to 4, Q = C from candle 2,
    # R = D at candle 3 not taken (P and Q open), R2 = D again at candle 6 taken (P gone). By hand: P's slot 1/2 of 1 -> A 0.25, B 0.25; Q's 1/2 of
    # the book at candle 1's close (1.0) -> C 0.5, the cash 0; P sold at candle 4 -> A 0.25 x 1.2 + B 0.25 = 0.55; R2's slot 1/2 of 1.05 = 0.525
    st8 = np.arange(8, dtype=np.int64) * 10 ** 9
    P_ = lambda f, pid: dict(f, position=pid)
    bp = [("A", [P_(F(1, "BUY", 0.005, 100.0), "P"), F(4, "SELL", 0.005, 120.0)]), ("B", [P_(F(1, "BUY", 0.01, 50.0), "P"), F(4, "SELL", 0.01, 50.0)]),
          ("C", [P_(F(2, "BUY", 0.05, 20.0), "Q")]), ("D", [P_(F(3, "BUY", 0.1, 10.0), "R"), F(5, "SELL", 0.1, 10.0), P_(F(6, "BUY", 0.1, 10.0), "R2")])]
    cp = {"A": [100, 100, 100, 110, 120, 120, 120, 120], "B": [50] * 8, "C": [20] * 8, "D": [10] * 8}
    vp, hp, takenp, skippedp = value_slots(on_candles(bp, st8, st8 + 10 ** 9, cp)["trades"], cp, 8, 2)
    e0s = [(t_["key"], t_.get("position"), round(t_["e0"], 12)) for t_ in takenp]
    chk("A POSITION OF SEVERAL LEGS TAKES ONE SLOT: P's two legs one slot (A 0.25, B 0.25), Q taken beside it (C 0.5), R not taken while P and Q are open, R2 taken once P has left (D 0.525 = half of 1.05); the book 1.05 at the end",
        e0s == [("A", "P", 0.25), ("B", "P", 0.25), ("C", "Q", 0.5), ("D", "R2", 0.525)] and [t_.get("position") for t_ in skippedp] == ["R"] and abs(vp[-1] - 1.05) < 1e-12 and abs(vp[3] - (0.25 * 1.1 + 0.25 + 0.5)) < 1e-12, (e0s, [t_.get("position") for t_ in skippedp], vp))
    # A POSITION REFUSED IS REFUSED WHOLE: one slot; Q = C from candle 1, sold at candle 3; S's first leg E opens at candle 2 (Q open: S refused), its
    # second leg F a candle later, at candle 3, where Q's sale has freed the slot - F is not taken: S was refused as one thing at its first leg
    br = [("C", [P_(F(1, "BUY", 0.05, 20.0), "Q"), F(3, "SELL", 0.05, 20.0)]), ("E", [P_(F(2, "BUY", 0.1, 10.0), "S")]), ("F", [P_(F(3, "BUY", 0.1, 10.0), "S")])]
    cr = {"C": [20] * 8, "E": [10] * 8, "F": [10] * 8}
    vr, hr, takenr, skippedr = value_slots(on_candles(br, st8, st8 + 10 ** 9, cr)["trades"], cr, 8, 1)
    chk("A POSITION REFUSED AT ITS FIRST LEG STAYS REFUSED: S's leg E not taken at candle 2 (Q holds the one slot), its leg F not taken at candle 3 though Q's sale freed the slot there; the book holds nothing after Q",
        [(t_["key"], t_.get("position")) for t_ in takenr] == [("C", "Q")] and sorted((t_["key"], t_.get("position")) for t_ in skippedr) == [("E", "S"), ("F", "S")] and all(h_ is None for h_ in hr[3:]),
        ([(t_["key"], t_.get("position")) for t_ in takenr], [(t_["key"], t_.get("position")) for t_ in skippedr], hr))
    # ---- THE TRADE STRIP (strip): streaks, the total, what a row added, a row held at once
    bd = strip([(0, 5, 10.0, 1.25), (5, 8, -20.0, -0.5)], False)
    chk("a row whose bands carry what they added says their sum, and its boxes still make their streaks", bd["added"] == 0.75 and len(bd["streaks"]) == 2 and bd["atOnce"] == 1 and "added" not in strip([(0, 5, 10.0)]), bd)
    ov = strip([(0, 5, 10.0), (3, 8, 20.0), (4, 9, 5.0)])
    chk("A ROW WHOSE TRADES OVERLAP HAS NO SUM: three at once, no streaks, no total, how many said; one that ends where the next begins is one position after another, compounded", ov == {"streaks": [], "total": None, "atOnce": 3} and strip([(0, 5, 10.0), (5, 8, 10.0)])["atOnce"] == 1 and abs(strip([(0, 5, 10.0), (5, 8, 10.0)])["total"] - 21.0) < 1e-9, ov)
    sb = strip([(0, 3, 19.6), (4, 9, -7.1), (10, 10, -0.3), (11, 20, -8.9), (21, 30, 8.5)], merge=False)
    sm = strip([(0, 3, 19.6), (4, 9, -7.1), (10, 10, -0.3), (11, 20, -8.9), (21, 30, 8.5)])
    ow = strip([(0, 3, 19.6), (2, 9, -7.1)])
    chk("A SOURCE WHOSE TRADES ARE HELD TOGETHER GIVES ITS STRETCHES AS BANDS: stretches follow one another (one's last candle, the next's first after it), so the row is one position after another - one band each with merging off, the total their product (the money's growth: 1.196 x 0.929 x 0.997 x 0.911 x 1.085), the losses of three in a row one streak with merging on; trades that still overlap (another source) give no sum, as before",
        sb["atOnce"] == 1 and len(sb["streaks"]) == 5 and abs(sb["total"] - ((1.196 * 0.929 * 0.997 * 0.911 * 1.085) - 1) * 100) < 1e-9 and [s_[:2] for s_ in sm["streaks"]] == [[0, 3], [4, 20], [21, 30]] and sm["streaks"][1][3] == 3
        and abs(sm["total"] - sb["total"]) < 1e-9 and ow == {"streaks": [], "total": None, "atOnce": 2}, (sb, sm, ow))
    s1 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0), (8, 9, -5.0), (10, 12, 4.0)])
    chk("the strip merged: in order of start, +10 and +10 make one +21 streak over 0..4 (two trades), -2 and -5 one -6.9 over 5..9, +4 alone; the total compounds every band",
        [[a, b, round(p, 6), n] for a, b, p, n in s1["streaks"]] == [[0, 4, 21.0, 2], [5, 9, -6.9, 2], [10, 12, 4.0, 1]] and abs(s1["total"] - (1.1 * 1.1 * 0.98 * 0.95 * 1.04 - 1) * 100) < 1e-9, str(s1))
    s2 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0)], merge=False)
    chk("the strip unmerged: every trade its own band, the same total; no bands = no total",
        [[a, b, p, n] for a, b, p, n in s2["streaks"]] == [[0, 2, 10.0, 1], [3, 4, 10.0, 1], [5, 7, -2.0, 1]] and abs(s2["total"] - (1.1 * 1.1 * 0.98 - 1) * 100) < 1e-9 and strip([]) == {"streaks": [], "total": None, "atOnce": 0}, str(s2))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
