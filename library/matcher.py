"""THE MATCHER: resting orders of any type, filled by ONE price law, read from the
minutes - the finest candle there is - and from a larger candle only where it proves the minutes' answer. A day that cannot is opened
into its minutes, coarse to fine - an hour or five minutes that no order can reach is cleared in one check, only a block an order can
reach is opened further; a minute that cannot say what came first follows the `unclear` setting ("stopped" by default - the
outcome in which the stop fired; "held"; "halt"), its fills labelled assumed and the choice recorded; a day that needs its minutes and has
none stops the run.
  WHAT THE DAY PROVES. Its opening print and its extremes - not how the price moved between minutes: real minutes open away from the
  previous minute's close most of the time (a jump of a basis point or two), so a level reached inside the day may have been jumped past
  between two minutes and filled at the next minute's open, not at the level. The daily candle therefore settles only a day whose fills
  are all at its opening print and in which no trailing stop's peak moves after that print, or a day no order can reach; any other day
  is opened.

  THE PRICE LAW. A market-on-open fills at the session's first print; a market-on-close at the session's closing auction (the daily
  candle's close); a market order at the first print after it is placed; a stop or a limit at the first print of a candle already through
  its level (the open), else at its level when the candle reaches it. Trading is taken as continuous inside a minute (below
  a minute is unknown; no slippage is modelled - the paper book against the mirror measures it).
  WHAT HAPPENED FIRST. A candle's path is known only by its open, high, low and close. The matcher walks the two extreme paths - open, high,
  low, close and open, low, high, close - and accepts the candle when both give the same fills and leave the same book. For the order shapes
  it accepts this on - one entry whose attached exits sit on one side; exits on one side; exits in one one-cancels-all group - the two
  extremes bound every path, so their agreement is proof. Any other shape an order can reach in the candle is opened at once.
  ATTACHED ORDERS live from their parent's fill: the fill's own print does not trigger them; one already beyond the fill price (a stop
  above it) triggers at once, at the fill price. Orders resting before a candle see its first print: a stop the open is through fills at
  the open.
  A ONE-CANCELS-ALL GROUP REDUCES ON FILL (2026-10-18, selling in parts - IBKR's reduce-on-fill): a fill of q takes q from each other
  order of its group, and one left with nothing goes. A group of orders for the same quantity (a bracket's stop and target) is
  one-cancels-all as it always was; the exits of one position, each for its part, never sell more than it holds - a target selling half
  leaves the stop for the half that remains, a sale of all takes the target with it. An order outside the group (a short's entry placed
  beside the long's exit) stands.
  THE TRAILING STOP (IBKR's, the default trail of the engine): a stop whose line follows the best price traded
  since it went live - a sale's line is its peak (the highest price since its parent's fill, or since the reference it was placed with)
  times one minus its distance, never below its floor; it only rises; it fills at its line, or at the open of a candle that opens through
  it. The peak follows every price a path passes. Inside a candle the path is unknown, and a line that can rise inside the candle AND be
  reached in it has a sale price that depends on the path (up a little, down to the line, up to the high sells between the prices of
  the two extreme paths) - so such a candle is never settled above the minute: it is opened. In a minute - the finest candle there is,
  below it unknown - the two extreme paths give the outcomes, the minute is unclear and the setting decides; the trailing
  sale is labelled assumed. The peak is read from the regular-session minutes (the closing auction is the market-on-close's event and
  moves no trailing stop).

Run: python matcher.py"""
import bisect
import copy as _copy
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import exchange_time as XT
import timeline as TL
import trades as T


class Halt(Exception):
    """The market between two instants cannot be told, not even as a set of outcomes."""


@dataclass
class Child:
    """An order attached to a parent, live from the parent's fill: an absolute level, or A LEVEL AS A LINE IN THE FILL - the fill x `scale`
    + `delta` (either said alone: scale 1, delta 0) - a stop a share under the fill (scale 0.925), a target at the entry + 2.25 x the ATR at
    entry (delta); never past `floor` (a SELL never below it, a BUY never above it). kind TRAIL: a trailing stop `pct` from the best price
    since the fill (the fill itself first) - `pct` is the trail's alone. `part`: the share of the parent's quantity it sells (None: all of
    it) - in the parent's group with the others, so what one sells the others no longer do."""
    side: str
    kind: str
    level: float = None
    pct: float = None
    floor: float = None
    why: str = ""
    oca: str = None
    tif: str = "GTC"
    scale: float = None
    delta: float = None
    part: float = None

    def __post_init__(self):
        if self.pct is not None and self.kind != "TRAIL":
            raise ValueError("an attached %s's level is its own or a line in the fill (scale, delta): a distance from the peak (pct) is a trailing stop's" % self.kind)
        if self.level is not None and (self.scale is not None or self.delta is not None):
            raise ValueError("an attached order's level is its own or a line in the fill, never both: %r" % (self,))


@dataclass
class Order:
    side: str                       # BUY | SELL
    kind: str                       # MOO | MOC | MKT | STP | LMT | TRAIL
    level: float = None             # a TRAIL's: its line now (kept by the matcher from `peak`)
    qty: float = 1.0
    why: str = ""
    tif: str = "GTC"                # GTC | DAY (gone at its session's close)
    oca: str = None                 # one-cancels-all: when one fills the others of its group go
    children: tuple = ()
    session: int = None             # MOO / MOC / DAY: the session it lives in - its open, a moment (set at placement)
    id: int = 0
    placed: int = 0
    parent: int = None
    pct: float = None               # TRAIL: the distance from the peak, a fraction
    peak: float = None              # TRAIL: the best price since it went live (a SELL's highest, a BUY's lowest)
    floor: float = None             # TRAIL: the line never below it (a SELL), never above it (a BUY)
    value: float = None             # A VALUE ORDER (2026-10-06, a basket's equal weights): its size is a value - a fraction of one unit -
                                    # and its quantity is set at its fill, the value / the fill price (qty then holds it)
    position: str = None            # THE POSITION IT SERVES (a holding's: its subject and its entry): every leg of one position names the same,
                                    # and its fill carries it - the slot rule counts a position, never a leg (trades.value_slots)


def trig(od):
    """-1: fires when the price is at or below the level; +1: at or above it; 0: a timed order (MOO, MOC, MKT)."""
    if od.kind in ("STP", "TRAIL"):
        return -1 if od.side == "SELL" else 1
    if od.kind == "LMT":
        return 1 if od.side == "SELL" else -1
    return 0


def _ctrig(ch):
    return trig(Order(ch.side, ch.kind))


def _child_level(ch, px):
    """An attached order's level when its parent fills at `px`: its own level, or its line in the fill (px x scale + delta) - held within
    its floor. A trailing stop's is its line from the fill."""
    if ch.kind == "TRAIL":
        return line(ch.side, ch.pct, ch.floor, px)                     # born with the fill as its peak
    lvl = ch.level
    if lvl is None and (ch.scale is not None or ch.delta is not None):
        lvl = px * (1.0 if ch.scale is None else ch.scale) + (0.0 if ch.delta is None else ch.delta)   # A LEVEL AS A LINE IN THE FILL
    if lvl is not None and ch.floor is not None:
        lvl = max(lvl, ch.floor) if ch.side == "SELL" else min(lvl, ch.floor)
    return lvl


def line(side, pct, floor, peak):
    """A trailing stop's line from its peak: a SELL `pct` below the peak and never below its floor; a BUY `pct` above and never above."""
    if side == "SELL":
        v = peak * (1 - pct)
        return v if floor is None else max(v, floor)
    v = peak * (1 + pct)
    return v if floor is None else min(v, floor)


def _marked(b, h, l, own):
    """The book after prints at h and l (_mark): `b` itself, written in place, when it is the walk's `own`, or when no trailing stop's peak
    moves; else a copy - A COPY EXISTS SO THAT A STEP CANNOT WRITE INTO A BOOK SOMEONE ELSE HOLDS (2026-12-16): a step that moves nothing
    has nothing to write, and copies nothing."""
    if not own and any(od.kind == "TRAIL" and ((od.side == "SELL" and max(h, l) > od.peak) or (od.side == "BUY" and min(h, l) < od.peak)) for od in b.orders):
        b = b.clone()
        own = True
    if own:
        _mark(b, h)
        _mark(b, l)
    return b


def _mark(b, p):
    """A print at p: every trailing stop's peak follows it (a SELL's the highest price, a BUY's the lowest), and its line with it."""
    for od in b.orders:
        if od.kind == "TRAIL" and ((od.side == "SELL" and p > od.peak) or (od.side == "BUY" and p < od.peak)):
            od.peak = p
            od.level = line(od.side, od.pct, od.floor, p)


def _line_moves(side, pct, floor, p1, h, l):
    """A trailing stop whose peak is p1 at the start, inside a candle of high h and low l: can its line move and still be reached?"""
    if side == "SELL":
        top = line(side, pct, floor, max(p1, h))
        return top > line(side, pct, floor, p1) and l <= top
    bot = line(side, pct, floor, min(p1, l))
    return bot < line(side, pct, floor, p1) and h >= bot


class Fills(Sequence):
    """A book's fills: its history, which only grows (2026-10-11 - a run of 160,000 fills copied its whole list at every candle the
    matcher opened and every time its strategy was shown its book: the cost grew with the square of the history). A copy shares the
    history up to its own length and keeps what it takes after in a tail of its own - a copy costs nothing, a fill costs nothing. The
    book the matcher returns folds its tail into the shared history (fold), which only ever appends past every copy's length, so no
    copy ever sees a fill taken after it was made. THE FACTS OF A HISTORY (2026-12-16, a step costs what moved in it: the position's open
    trade, the last closed trade) are kept with the shared history itself, by its length (fact): a fill moves them, a decision never."""
    __slots__ = ("_base", "_n", "_tail", "_facts")

    def __init__(self, items=None):
        self._base = list(items or ())
        self._n = len(self._base)
        self._tail = []
        self._facts = {}

    def __len__(self):
        return self._n + len(self._tail)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[j] for j in range(len(self))[i]]
        j = range(len(self))[i]
        return self._base[j] if j < self._n else self._tail[j - self._n]

    def __iter__(self):
        for j in range(self._n):
            yield self._base[j]
        yield from self._tail

    def __repr__(self):
        return "Fills(%r)" % (list(self),)

    def __getstate__(self):
        return list(self)

    def __setstate__(self, items):
        self._base, self._n, self._tail, self._facts = list(items), len(items), [], {}

    def copy(self):
        c = Fills.__new__(Fills)
        c._base, c._n, c._tail, c._facts = self._base, self._n, list(self._tail), self._facts
        return c

    def fact(self, read, pos):
        """read(these fills, pos), kept with the shared history at this length: the first n fills of a history never change (it only
        grows past every copy's length), so what was read of them for a position stands for every copy that holds exactly them - and a
        fill added makes a new length, never the kept one. A copy holding fills of its own (a tail) reads anew; nothing is pickled."""
        if self._tail:
            return read(self, pos)
        key = (read, self._n, pos)
        if key not in self._facts:
            self._facts[key] = read(self, pos)
        return self._facts[key]

    def append(self, f):
        self._tail.append(f)

    def fold(self):
        """The tail joins the shared history: appended in place when nothing was appended past this book's length, else a history of
        its own (a copy carried on by the matcher alone - a result's `until` - folded first)."""
        if not self._tail:
            return
        if len(self._base) == self._n:
            self._base.extend(self._tail)
        else:
            self._base, self._facts = self._base[:self._n] + self._tail, {}
        self._n, self._tail = len(self._base), []


@dataclass
class Book:
    """One world's account for one name: the position, its average price, the live orders in placement order, the fills."""
    pos: float = 0.0
    avg: float = None
    orders: list = field(default_factory=list)
    fills: Fills = field(default_factory=Fills)
    seq: int = 0

    def __post_init__(self):
        if not isinstance(self.fills, Fills):
            self.fills = Fills(self.fills)

    def clone(self):
        """A copy whose orders are its own and whose fills share the history up to now (Fills)."""
        return Book(self.pos, self.avg, [_copy.copy(o) for o in self.orders], self.fills.copy(), self.seq)

    def add_fill(self, f):
        self.fills.append(f)

    def key(self):
        """What decides the future: the position and the live orders (not their ids, not the history)."""
        r = lambda v: None if v is None else round(v, 9)
        return (r(self.pos), r(self.avg), tuple((o.side, o.kind, r(o.level), r(o.qty), o.why, o.tif, o.oca, o.session,
                                                 tuple((c.side, c.kind, r(c.level), r(c.pct), r(c.floor), c.why, c.oca, c.tif, r(c.scale), r(c.delta), r(c.part)) for c in o.children),
                                                 r(o.pct), r(o.peak), r(o.floor), r(o.value)) for o in self.orders))


def position(book):
    """THE POSITION THE BOOK HOLDS, its open trade read from its own fills (trades.open_trade - the one reading of
    a book's trades) - None when flat, else {"qty": what it holds (signed), "entry": its entry price, "bought": the quantity taken, "sold":
    the share of that given back since, "decided": the moment the order that opened it was placed (the decision that made it), "filled":
    the moment it filled}. A fact of the fills, kept with them (Fills.fact): read once per fill, never per decision."""
    got = book.fills.fact(_position, book.pos)
    return None if got is None else dict(got)


def _position(fills, pos):
    tr = T.open_trade(fills, pos)
    if tr is None:
        return None
    f0 = tr["open"]
    return {"qty": pos, "entry": tr["entry"], "bought": tr["took"], "sold": 1.0 - tr["held"], "decided": f0.get("placed"), "filled": f0["t"]}


def last_closed(book):
    """THE LAST TRADE THE BOOK CLOSED, from its own fills (trades.last_closed): {"result": its gain as a fraction (trades.gain - every part
    at its own price for its share), "closed": the moment}; None before the first. Kept with the fills, as position's."""
    got = book.fills.fact(_last_closed, book.pos)
    return None if got is None else dict(got)


def _last_closed(fills, pos):
    tr = T.last_closed(fills, pos)
    if tr is None:
        return None
    return {"result": T.gain(tr), "closed": tr["parts"][-1]["fill"]["t"]}


def _adds(od, pos):
    """True when the order opens or adds to the position; False when it reduces it."""
    return pos == 0 or (od.side == "BUY") == (pos > 0)


def _apply(b, od, px, ctx, at_open):
    """A fill: the position, the one-cancels-all group (reduced by what the fill traded), the attached orders born live, the record."""
    if od.value is not None:
        od.qty = od.value / px                                    # a value order's quantity is known at its fill (its attached orders take it)
    q = od.qty if od.side == "BUY" else -od.qty
    new = b.pos + q
    if abs(new) < 1e-12:
        new = 0.0
    if b.pos == 0 or (b.pos > 0) == (q > 0):
        b.avg = px if b.pos == 0 else (b.avg * abs(b.pos) + px * abs(q)) / (abs(b.pos) + abs(q))
    elif new != 0 and (new > 0) != (b.pos > 0):
        b.avg = px
    elif new == 0:
        b.avg = None
    b.pos = new
    keep = []
    for o in b.orders:
        if o is od:
            continue
        if od.oca is not None and o.oca == od.oca:                # its group: what this fill traded, the others no longer do
            if o.qty is None:
                raise ValueError("a value order has no quantity until it fills - it cannot share a one-cancels-all group: %r" % (o,))
            o.qty -= od.qty
            if o.qty <= 1e-12:
                continue
        keep.append(o)
    b.orders = keep
    born = []
    for ch in od.children:
        lvl = _child_level(ch, px)
        trail = ch.kind == "TRAIL"
        b.seq += 1
        c = Order(ch.side, ch.kind, lvl, od.qty if ch.part is None else od.qty * ch.part, ch.why, ch.tif,
                  ch.oca or "c%d" % od.id, (), ctx["session"] if ch.kind == "MOC" or ch.tif == "DAY" else None,
                  b.seq, ctx["t"], od.id, ch.pct if trail else None, px if trail else None, ch.floor if trail else None)
        b.orders.append(c)
        born.append(c)
    t_open = (ctx["t_open"]() if callable(ctx["t_open"]) else ctx["t_open"]) if at_open else None   # THE MOMENT THE OPEN WAS SET (open_moment): asked of the records only when a fill takes it
    f = {"t": ctx["t"] if not at_open else t_open, "t_end": ctx["t_end"] if not at_open else t_open, "session": ctx["session"],
         "side": od.side, "qty": od.qty, "price": px, "why": od.why, "order": od.id, "parent": od.parent, "kind": od.kind, "res": ctx["res"], "coarse": ctx["coarse"], "at_open": at_open,
         "placed": od.placed}                                        # when its order was placed: the decision that made it
    if od.position is not None:
        f["position"] = od.position
    b.add_fill(f)
    return f, born


def _through(od, p, strict):
    t = trig(od)
    if t < 0:
        return od.level > p if strict else od.level >= p
    if t > 0:
        return od.level < p if strict else od.level <= p
    return False


def _at_print(b, p, ev, ctx, opening, fresh):
    """Orders that fill at a print: at a candle's first print, the orders resting before it that are through (or timed for it); at any
    print, the attached orders just born beyond it. Reductions first, then the rest, each in placement order."""
    while True:
        cands = []
        for od in b.orders:
            if od.id in fresh:
                if _through(od, p, strict=True):
                    cands.append(od)
            elif opening:
                if od.kind == "MKT" or (od.kind == "MOO" and ctx["first_of_session"] and od.session == ctx["session"]) or _through(od, p, strict=False):
                    cands.append(od)
        if not cands:
            return
        cands.sort(key=lambda o: (0 if not _adds(o, b.pos) else 1))
        od = cands[0]
        f, born = _apply(b, od, p, ctx, at_open=opening and od.id not in fresh)
        ev.append(f)
        fresh.update(c.id for c in born)


def _first_crossed(b, cur, nxt):
    """The first level crossed moving from cur to nxt: going down, the highest level at or below cur that is at or above nxt, among the
    orders that fire at or below; going up, the mirror. Ties: placement order."""
    best = None
    if nxt < cur:
        for od in b.orders:
            if trig(od) < 0 and nxt <= od.level <= cur and (best is None or od.level > best.level):
                best = od
    elif nxt > cur:
        for od in b.orders:
            if trig(od) > 0 and cur <= od.level <= nxt and (best is None or od.level < best.level):
                best = od
    return best


def _walk(book, pts, ctx):
    """The candle along one price path (its turning prices): the fills in order, the book after, how many fills came at the opening
    print, and every trailing stop's peak right after that print."""
    b = book.clone()
    ev = []
    fresh = set()
    cur = pts[0]
    _at_print(b, cur, ev, ctx, opening=True, fresh=fresh)
    _mark(b, cur)
    n_open = len(ev)
    peaks_open = {od.id: od.peak for od in b.orders if od.kind == "TRAIL"}
    for nxt in pts[1:]:
        while True:
            od = _first_crossed(b, cur, nxt)                     # a trailing stop's line only moves away from a path heading its way
            if od is None:
                break
            _mark(b, od.level)
            f, born = _apply(b, od, od.level, ctx, at_open=False)
            ev.append(f)
            cur = od.level
            fresh = {c.id for c in born}
            _at_print(b, cur, ev, ctx, opening=False, fresh=fresh)
        _mark(b, nxt)
        cur = nxt
    return ev, b, n_open, peaks_open


def _reachable(od, o, h, l, ctx):
    if od.kind == "TRAIL":                                        # at the line it would have after the candle's best price
        if od.side == "SELL":
            return l <= line(od.side, od.pct, od.floor, max(od.peak, h))
        return h >= line(od.side, od.pct, od.floor, min(od.peak, l))
    t = trig(od)
    if t < 0:
        return l <= od.level or o <= od.level
    if t > 0:
        return h >= od.level or o >= od.level
    if od.kind == "MKT":
        return True
    if od.kind == "MOO":
        return ctx["first_of_session"] and od.session == ctx["session"]
    return False


def _shape_ok(b, o, h, l, ctx):
    """The order shapes whose outcome the two extreme paths bound: one entry alone with attached exits on one side - of those the candle can
    reach from the fill (a target above it and a stop below it the candle never comes to cannot turn the path); exits on one side; exits in
    one one-cancels-all group."""
    live = [od for od in b.orders if _reachable(od, o, h, l, ctx)]
    if not live:
        return True
    market = [od for od in live if trig(od) == 0 and not od.children]   # SETTLED BY THE OPENING PRINT (2026-10-25): a market order with no exits born from it fills at the open on every path, in placement order - no shape; the rest is judged as if it had (two sleeves of a mix book buying one name at the same open)
    pos = b.pos + sum((od.qty if od.side == "BUY" else -od.qty) for od in market)
    live = [od for od in live if not any(od is m for m in market)]
    if not live:
        return True
    entries = [od for od in live if _adds(od, pos)]
    exits = [od for od in live if not _adds(od, pos)]
    if len(entries) > 1 or (entries and exits):
        return False
    if entries:
        en = entries[0]
        fill = o if (trig(en) == 0 or _through(en, o, strict=False)) else en.level
        reach = lambda ch, lv: ch.kind == "TRAIL" or lv is None or (l <= lv if _ctrig(ch) < 0 else h >= lv)
        dirs = {_ctrig(c) for c in en.children if _ctrig(c) != 0 and reach(c, _child_level(c, fill))}
        return len(dirs) <= 1
    dirs = {trig(od) for od in exits if trig(od) != 0}
    if len(dirs) <= 1:
        return True
    groups = {od.oca for od in exits if trig(od) != 0}
    return len(groups) == 1 and None not in groups


def _trail_moves(b, o, h, l, ctx):
    """True when a trailing stop the candle can reach may have its line moved inside the candle before it is reached: a resting one after
    the open, or one attached to an entry the candle fills, after that fill."""
    for od in b.orders:
        if od.kind == "TRAIL":
            if _through(od, o, strict=False):
                continue                                          # the open is through it: it fills at the open on every path
            if _line_moves(od.side, od.pct, od.floor, max(od.peak, o) if od.side == "SELL" else min(od.peak, o), h, l):
                return True
        elif any(ch.kind == "TRAIL" for ch in od.children) and _reachable(od, o, h, l, ctx):
            fill = o if (trig(od) == 0 or _through(od, o, strict=False)) else od.level
            for ch in od.children:
                if ch.kind != "TRAIL":
                    continue
                at_birth = line(ch.side, ch.pct, ch.floor, fill)
                if (ch.side == "SELL" and at_birth > fill) or (ch.side == "BUY" and at_birth < fill):
                    continue                                      # born beyond the fill: it fills at the fill price on every path
                if _line_moves(ch.side, ch.pct, ch.floor, fill, h, l):
                    return True
    return False


def _same(e1, b1, e2, b2):
    k = lambda ev: [(f["order"], f["side"], round(f["price"], 9), f["qty"]) for f in ev]
    return k(e1) == k(e2) and b1.key() == b2.key()


def resolve(book, cnd, ctx):
    """One candle against the book. ('ok', book after, fills) when the candle orders its events; ('unclear', outcomes) otherwise - the
    outcomes of the two extreme paths when the shape lets them bound every path, else None."""
    o, h, l, c = cnd["o"], cnd["h"], cnd["l"], cnd["c"]
    coarse = ctx["coarse"]                                        # above the finest prices a candle proves its opening print and its extremes only
    if not any(_reachable(od, o, h, l, ctx) for od in book.orders):
        trails = [od for od in book.orders if od.kind == "TRAIL"]
        if not trails:
            return ("ok", book, [])
        if coarse and any((od.side == "SELL" and h > od.peak) or (od.side == "BUY" and l < od.peak) for od in trails):
            return ("unclear", None)                              # a new best price inside the candle: its minutes say where the peak went
        return ("ok", _marked(book, h, l, False), [])
    moves = _trail_moves(book, o, h, l, ctx)
    if coarse and moves:
        return ("unclear", None)
    e1, b1, n1, pk1 = _walk(book, [o, h, l, c], ctx)
    e2, b2, n2, pk2 = _walk(book, [o, l, h, c], ctx)
    if coarse and (len(e1) > n1 or len(e2) > n2 or any(od.kind == "TRAIL" and od.peak != pk1.get(od.id) for od in b1.orders)):
        return ("unclear", None)                                  # a fill after the opening print, or a peak moved after it: open the candle
    shape = _shape_ok(book, o, h, l, ctx)
    if shape and not moves and _same(e1, b1, e2, b2):
        return ("ok", b1, e1)
    return ("unclear", [(b1, e1), (b2, e2)] if shape else None)


def close_auction(b, session, day, t_close):
    """The session's close: market-on-close orders for it fill at the closing auction (the daily candle's close), reductions first; then
    the orders that lived only in this session (DAY orders, a market-on-open that never met an open) are gone. Returns the book after: `b`
    itself when no order lived for the session (nothing to write), else a copy - the book handed is never written."""
    if not any(od.session == session for od in b.orders):
        return b
    b = b.clone()
    ctx = {"t": t_close, "t_end": t_close, "t_open": t_close, "session": session, "res": "close", "coarse": False, "first_of_session": False}
    while True:
        moc = [od for od in b.orders if od.kind == "MOC" and od.session == session]
        if not moc:
            break
        moc.sort(key=lambda o: (0 if not _adds(o, b.pos) else 1))
        _apply(b, moc[0], day["c"], ctx, at_open=False)
    b.orders = [od for od in b.orders if od.session != session]
    return b


def life_end(book, name, e, src, cal):
    """AN INSTRUMENT'S LIFE ENDS: CASH AT ITS LAST CLOSE: a name whose life ended at the
    moment e (Source.ended) trades no more - its orders are gone, and a position it holds is closed at its last close: the closing
    auction of the last session at or before e it traded in, read as a session's close is read (the close of the stored candle holding
    the whole session), filled at that close, why "ended". Returns the book."""
    b = book.clone()
    b.orders = []
    if abs(b.pos) <= 1e-12:
        return b
    got = last_close(src, name, e, cal)
    if got is None:
        raise Halt("%s: its life ended at %s holding a position, and no session of it has a close" % (name, XT.wall(int(e))))
    px, op, cl = got
    b.seq += 1
    t = int(cl)
    od = Order("SELL" if b.pos > 0 else "BUY", "END", None, abs(b.pos), "ended", "DAY", None, (), int(op), b.seq, t)
    _apply(b, od, px, {"t": t, "t_end": t, "t_open": t, "session": int(op), "res": "close", "coarse": False, "first_of_session": False}, at_open=False)
    return b


def last_close(src, name, e, cal):
    """THE CLOSE A LIFE ENDED AT (cash at the last close): the closing auction of the last session at or before e that
    `name` traded in, read as a session's close is read (the close of the stored candle holding the whole session) -> (the price, the
    session's open, its close), None when no session of it has a close. What a position held at its life's end is closed at (life_end), and
    what a security held outright stands at after it (strategy.held_outright, the benchmark)."""
    recs = src.records(name)
    for k, op, cl in XT.sessions_closed_by(cal, e):
        levels = _Levels(recs, k, XT.label_at(cal, op), op, cl)
        if levels.get(0) is not None:
            top = levels.day(0)
            whole = np.flatnonzero((top["start"] <= op) & (top["end"] >= cl))
            if len(whole):
                return float(top["c"][whole[0]]), int(op), int(cl)
    return None


UNCLEAR = ("stopped", "held", "halt")       # what an unclear candle of the finest prices does ("stopped" by default)


def _value(ev, pos_after, c):
    """What a minute's outcome leaves, counted at the minute's close: the cash of its fills and the position valued at the close (the
    position it started with is the same in every outcome, so it cancels)."""
    return sum((f["qty"] if f["side"] == "SELL" else -f["qty"]) * f["price"] for f in ev) + pos_after * c


def _choose(outs, c, unclear):
    """Of the two outcomes of an unclear minute: 'stopped' takes the worse (for the order shapes the matcher accepts, the one in which the
    stop fired), 'held' the better. A tie goes to the outcome with more reducing fills for 'stopped', fewer for 'held'."""
    rank = sorted(outs, key=lambda o: (_value(o[1], o[0].pos, c), -len(o[1])))
    return (rank[0], rank[-1]) if unclear == "stopped" else (rank[-1], rank[0])


def _finest_walk(book, name, cols, i0, i1, first_i, session, size, mode, unclear):
    """The finest stored candles i0..i1-1 of a session (columns, in time order) - the finest prices there are: a stretch of them no order
    can reach is cleared by one check of its extremes (the longest such stretch from where the walk stands, halved until one is found);
    a candle an order can reach is resolved - or, when it cannot say what came first, settled by the `unclear` setting and recorded.
    Returns (book, [assumption records])."""
    S, E, O, H, L, Cc = cols["start"], cols["end"], cols["o"], cols["h"], cols["l"], cols["c"]
    b = book                                                      # the book handed is never written: a peak moved is moved on a copy (_marked)
    assumed = []
    i = i0
    while i < i1:
        if not b.orders:
            break
        if mode != "ticks":
            w, step = i1 - i, 0
            while w > 1:
                j = i + w
                bo, bh, bl = float(O[i]), float(np.max(H[i:j])), float(np.min(L[i:j]))
                if not any(_reachable(od, bo, bh, bl, {"session": session, "first_of_session": i == first_i}) for od in b.orders):
                    b = _marked(b, bh, bl, b is not book)
                    step = w
                    break
                w //= 2
            if step:
                i += step
                continue
        r = {"t": int(S[i]), "o": float(O[i]), "h": float(H[i]), "l": float(L[i]), "c": float(Cc[i])}
        ctx = {"t": r["t"], "t_end": int(E[i]), "t_open": r["t"], "session": session, "res": size, "coarse": False, "first_of_session": i == first_i}
        out = resolve(b, r, ctx)
        if out[0] == "ok":
            b = out[1]
            i += 1
            continue
        if out[1] is None:
            raise Halt("%s %s: a candle of the finest prices whose orders the engine cannot order and whose outcomes it cannot list (an order shape two paths do not bound)" % (name, XT.wall(r["t"], True)))
        if unclear == "halt":
            raise Halt("%s %s: the candle cannot say what came first (the setting for an unclear candle of the finest prices is 'halt')" % (name, XT.wall(r["t"], True)))
        (bc, ec), (bo_, eo) = _choose(out[1], r["c"], unclear)
        other = {(f["order"], round(f["price"], 9)) for f in eo}
        moved = _trail_moves(b, r["o"], r["h"], r["l"], ctx)
        for f in ec:
            if (f["order"], round(f["price"], 9)) not in other or (moved and f["kind"] == "TRAIL"):
                f["assumed"] = unclear
        assumed.append({"t": r["t"], "session": session, "name": name, "chose": unclear, "fills": [dict(f) for f in ec], "other": [dict(f) for f in eo],
                        "value": _value(ec, bc.pos, r["c"]), "value_other": _value(eo, bo_.pos, r["c"])})
        b = bc
        i += 1
    return b, assumed


def place(book, od, T, cal):
    """THE PLACEMENT RULE (one, for the engine's runs and the sim broker): an order placed at the moment T joins the book - a copy, its id
    the book's next, `placed` T. A market-on-open belongs to the first session that opens after T (an order cannot fill at an open
    already past - one named for such a session is IllegalOrder); a market-on-close to the first session whose cutoff is at or after
    T; a DAY order to the session T is in (or the next); a trailing stop starts from its reference price."""
    od = _copy.copy(od)
    if od.kind in ("STP", "LMT") and od.level is None:
        raise TL.IllegalOrder("a %s %s without a level" % (od.side, od.kind))
    if od.kind == "TRAIL":                                       # IBKR's: a distance, and a reference price (or its first line) to start from
        if od.pct is None or (od.peak is None and od.level is None):
            raise TL.IllegalOrder("a trailing %s without its distance and its reference price" % od.side)
        if od.peak is None:
            od.peak = od.level / (1 - od.pct) if od.side == "SELL" else od.level / (1 + od.pct)
        od.level = line(od.side, od.pct, od.floor, od.peak)
    if od.kind == "MOO":
        if od.session is None:
            od.session = XT.next_session(cal, T)[0]
        elif od.session <= T:
            raise TL.IllegalOrder("a market-on-open for %s placed at %s, after that open" % (XT.label_at(cal, od.session), XT.wall(T, True)))
    elif od.kind == "MOC":
        if od.session is None:
            od.session = XT.session_for_close(cal, T)[0]
        else:
            cutoff = XT.session_at(cal, od.session)[1] - XT.MOC_CUTOFF
            if cutoff < T:
                raise TL.IllegalOrder("a market-on-close for %s placed at %s, after its cutoff %s" % (XT.label_at(cal, od.session), XT.wall(T, True), XT.wall(cutoff)))
    elif od.tif == "DAY" and od.session is None:
        od.session = (XT.session_at(cal, T) or XT.next_session(cal, T))[0]
    book.seq += 1
    od.id = book.seq
    od.placed = T
    od.parent = None
    book.orders.append(od)


MODES = ("auto", "finest", "ticks")         # auto: a stored candle settles what it proves, else it is opened; finest: every candle is opened down to the finest prices; ticks: and those walked one by one


def _sessions(cal, t0, t1):
    """THE SESSIONS WITH MARKET EVENTS IN (t0, t1], oldest first: (the calendar's index of each, its open, its close) - the calendar's day
    handles read here alone, for the matcher's walk (advance) and the open a reader is shown (open_moments)."""
    for k in cal.overlapping(t0, t1):
        yield int(k), cal.opens[k], cal.closes[k]


class Sessions:
    """THE SESSIONS OF ONE WALK OVER ONE SOURCE (2026-12-16, a session is read once by the run that walks it): per name, its records and
    finest size, and the levels (_Levels) of the session the name stands in - held while the walk stays in that session, dropped when it
    moves to another. The candles a record holds of a session are a fact of the record and the day; the walk asks them at every step, the
    store once. Its life is one walk over a source that does not change under it (simulate.Run.go: one per go; every other caller one per
    its own call) - never part of a run, never kept, never pickled."""

    def __init__(self, src, cal):
        self.src, self.cal = src, cal
        self._names = {}                                          # name -> [records, finest, the levels of the session it stands in or None]

    def __getstate__(self):
        raise TypeError("the sessions of a walk are no part of what a run is: never pickled")

    def _of(self, name):
        got = self._names.get(name)
        if got is None:
            got = self._names[name] = [self.src.records(name), self.src.finest(name), None]
        return got

    def levels(self, name, k, op, cl):
        """The records holding `name`'s session k [op, cl), largest first: the same levels however often the walk asks within it."""
        got = self._of(name)
        lv = got[2]
        if lv is None or lv.k != k:
            lv = got[2] = _Levels(got[0], k, XT.label_at(self.cal, op), op, cl)
        return lv

    def finest(self, name):
        return self._of(name)[1]


def advance(book, name, t0, t1, sessions, mode="auto", unclear="stopped", stats=None):
    """The market between two moments, every event in (t0, t1]: each session inside, oldest first, read from the name's records (the source's
    stored candles, through the walk's Sessions) largest first - ONE RULE AT EVERY SIZE (2026-10-11): a stored candle settles its stretch
    only where it proves what its finer candles would say (resolve: its opening print and its extremes); otherwise it is opened into the
    next stored size inside it, down to the finest prices there are, walked candle by candle. Returns (the book at t1 - the book handed
    when nothing moved, which is never written: a step copies only what it writes -, the assumptions made
    on unclear candles). Raises Halt when the market cannot be told: finer candles needed and absent, or a candle the setting says not to
    settle. `stats`, when given, counts the session stretches settled by a coarser candle ("coarse") and those walked at the finest prices
    ("finest")."""
    if unclear not in UNCLEAR:
        raise ValueError("the setting for an unclear candle is one of %s: %r" % (UNCLEAR, unclear))
    if mode not in MODES:
        raise ValueError("the matcher's mode is one of %s: %r" % (MODES, mode))
    assumed = []
    b = book
    for k, op, cl in _sessions(sessions.cal, t0, t1):
        if not b.orders:                                          # NOTHING RESTS: no candle can fill anything and no order lives to the close - the session is not opened
            if stats is not None:
                stats["idle"] = stats.get("idle", 0) + 1
            continue
        b, a = _session(b, name, op, cl, t0, t1, sessions.levels(name, k, op, cl), sessions.finest(name), mode, unclear, stats)
        assumed += a
    b.fills.fold()
    return b, assumed


def _day_cols(rec, k, op, cl):
    """A record's candles of trading day k that hold prices of its session [op, cl) (a stored candle with no close is no candle)."""
    got = rec.read(k, k)
    keep = ~np.isnan(got["c"]) & (got["end"] > op) & (got["start"] < cl)
    return {f: v[keep] for f, v in got.items()}


def open_moment(levels, p0):
    """THE MOMENT A CANDLE'S OPEN PRICE WAS SET (a next-open fill and the open a reader is shown are one
    fact): the start of the first traded record at or after p0 inside the levels' session, in the deepest record holding their day (levels:
    the name's records holding it, largest first; a stored candle with no close is no record) - p0 itself where none holds it. The
    matcher's at-open stamp and the served open (open_moments, /candles?opens=1) are this one function; None where no record holds the day."""
    i = 0
    while levels.get(i) is not None:
        i += 1
    if i == 0:
        return None                                           # no record holds the day: nothing opened (the matcher never asks there - its session is not opened)
    cols = levels.day(i - 1)                                  # the deepest record's day, read once for the session however often its open is asked
    starts = np.maximum(cols["start"], levels.op)
    j = int(np.searchsorted(starts, p0, side="left"))
    return int(starts[j]) if j < len(starts) else int(p0)


def open_moments(name, spans, src, cal):
    """THE MOMENT EACH CANDLE'S OPEN WAS SET, for a reader (2026-11-07): spans [(t, t_end)] in nanoseconds -> [moment or None], each the
    matcher's own (open_moment) over the name's records, from its first session at or after the candle's start; None where the candle
    holds no session."""
    recs, out = src.records(name), []
    for t, te in spans:
        first = next(_sessions(cal, int(t), int(te)), None)
        if first is None:
            out.append(None)
            continue
        k, op, cl = first
        out.append(open_moment(_Levels(recs, k, XT.label_at(cal, op), op, cl), max(int(t), int(op))))
    return out


class _Levels:
    """THE RECORDS HOLDING ONE SESSION, largest first: trading day k, its label and its session [op, cl), the levels' own - every reader of
    the session (its largest record, the walk into a finer one, the moment its open was set, a halt's words) reads k, the label, op and cl
    here, so what a day was read for and what it is kept as cannot disagree. Each record is asked only when a candle is opened into it (asking a finer record about a day a
    larger candle settles costs a lookup of what it holds)."""

    def __init__(self, recs, k, label, op, cl):
        self.k, self.label, self.op, self.cl = k, label, op, cl
        self._recs, self._got, self._next = recs, [], 0
        self._days, self._spans = {}, {}

    def day(self, i):
        """THE i-TH RECORD'S CANDLES OF THE SESSION (_day_cols of the levels' own k, op, cl), read once: every reader asks the levels,
        never the store again. Kept by i alone because everything else it was read from is the levels' own and fixed at their making."""
        if i not in self._days:
            self._days[i] = _day_cols(self.get(i), self.k, self.op, self.cl)
        return self._days[i]

    def prices_of(self, i):
        """WHERE EACH OF THE i-TH RECORD'S CANDLES HOLDS PRICES OF THE SESSION (its start and end inside [op, cl)), in time order like the
        candles: a step finds the first candle it touches by its moment, never by passing every earlier one. Read once, as day."""
        if i not in self._spans:
            cols = self.day(i)
            self._spans[i] = (np.maximum(cols["start"], self.op), np.minimum(cols["end"], self.cl))
        return self._spans[i]

    def get(self, i):
        while len(self._got) <= i and self._next < len(self._recs):
            r = self._recs[self._next]
            self._next += 1
            if self.k in r.held(self.k, self.k, TL._c().taken_through(self.cl, TL.SESSION)):   # the session's own prices, to its close
                self._got.append(r)
        return self._got[i] if i < len(self._got) else None


def _session(b, name, op, cl, t0, t1, levels, finest, mode, unclear, stats=None):
    """One session of the walk: `levels` the records holding it, largest first (Sessions.levels: the walk's own, read once). The book
    handed is never written: what the session moves is moved on a copy, made where it moves (resolve, _marked, close_auction) - a
    session that moves nothing returns the book handed, copied nowhere."""
    bb = b
    if levels.get(0) is None:                                 # the name did not trade this session: nothing fills; its session orders go at the close
        if cl <= t1 and any(od.session == op for od in bb.orders):
            bb = b.clone()
            bb.orders = [od for od in bb.orders if od.session != op]
        return bb, []
    top = levels.day(0)
    whole = np.flatnonzero((top["start"] <= op) & (top["end"] >= cl))
    auction = float(top["c"][whole[0]]) if len(whole) else None   # the closing auction: the close of the candle that holds the whole session
    if cl <= t1 and auction is None and any(od.kind == "MOC" and od.session == op for od in bb.orders):
        raise Halt("%s %s: no closing price for a market-on-close (no stored candle holds the whole session)" % (name, levels.label))
    bb, assumed = _level(bb, name, levels, 0, max(op, t0), min(cl, t1), finest, mode, unclear, stats, cols=top)
    if cl <= t1:
        bb = close_auction(bb, op, {"c": auction}, cl)
    return bb, assumed


def _level(b, name, levels, i, lo, hi, finest, mode, unclear, stats, cols=None):
    """The candles of the i-th record holding the levels' session inside the stretch [lo, hi) of it, in time order (see advance). The
    session - its day, open and close - is the levels' own: one source, never handed beside them."""
    op, cl = levels.op, levels.cl
    session = op
    rec = levels.get(i)
    cols = levels.day(i) if cols is None else cols
    P0, P1 = levels.prices_of(i)                              # where each candle's prices come from, in time order
    if rec.size == finest:
        if stats is not None:
            stats["finest"] = stats.get("finest", 0) + 1
        i0 = int(P0.searchsorted(lo, "left"))
        i1 = int(P1.searchsorted(hi, "right"))
        return _finest_walk(b, name, cols, i0, max(i0, i1), 0, session, rec.size, mode, unclear)
    assumed = []
    j0 = int(P1.searchsorted(lo, "right"))           # THE CANDLES THE STRETCH [lo, hi) TOUCHES, found by their moments
    j1 = int(P0.searchsorted(hi, "left"))
    for j in range(j0, max(j0, j1)):
        if not b.orders:
            break
        s, e = int(cols["start"][j]), int(cols["end"][j])
        p0, p1 = max(s, op), min(e, cl)                       # the stretch its prices come from
        cnd = {"o": float(cols["o"][j]), "h": float(cols["h"][j]), "l": float(cols["l"][j]), "c": float(cols["c"][j])}
        ctx = {"t": p0, "t_end": p1, "t_open": (lambda p0=p0: open_moment(levels, p0)), "session": session, "res": rec.size, "coarse": True, "first_of_session": p0 == op}   # a coarse candle's open: the moment it was set, read from the deepest record holding the day (opened)
        if p0 >= lo and p1 <= hi and mode == "auto":
            out = resolve(b, cnd, ctx)
            if out[0] == "ok":
                b = out[1]
                if stats is not None:
                    stats["coarse"] = stats.get("coarse", 0) + 1
                continue
        if levels.get(i + 1) is not None:                     # opened into the next stored size inside it
            b, a = _level(b, name, levels, i + 1, max(lo, s), min(hi, e), finest, mode, unclear, stats)
            assumed += a
            continue
        if not any(_reachable(od, cnd["o"], cnd["h"], cnd["l"], ctx) for od in b.orders):
            if any(od.kind == "TRAIL" and ((od.side == "SELL" and cnd["h"] > od.peak) or (od.side == "BUY" and cnd["l"] < od.peak)) for od in b.orders):
                raise Halt("%s %s: no finer candles - a trailing stop's peak moves inside this candle and only its finer candles say where to" % (name, levels.label))
            continue
        raise Halt("%s %s: no finer candles - an order is reached inside this candle and only its finer candles can say where it filled" % (name, levels.label))
    return b, assumed


def _selftest():
    import random
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    import candles as _cndl
    D = "2024-01-04"
    cal = XT.Calendar.xnys()
    op, cl = cal.open(D), cal.close(D)
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")            # the rigs' stored sizes: a trading day's record and Polygon's finest
    M = XT.size_of(FINE)[1].length                                            # the rig lays out its finest candles one after another
    ctx = {"t": op, "t_end": cl, "t_open": op, "session": op, "res": DAY, "coarse": True, "first_of_session": True}
    ctxm = {"t": op, "t_end": op + M, "t_open": op, "session": op, "res": FINE, "coarse": False, "first_of_session": True}
    cols = lambda rows: _cndl.Rows.of(FINE, rows, cal).cols

    def walk(bb, rows, mode, unclear):
        c_ = cols(rows)
        return _finest_walk(bb, "T", c_, 0, len(c_["start"]), 0, op, FINE, mode, unclear)

    def one(od, cnd, pos=0.0, avg=None, cx=None):
        b = Book(pos, avg)
        b.seq += 1
        od.id = b.seq
        if od.kind in ("MOO", "MOC"):
            od.session = op
        b.orders.append(od)
        out = resolve(b, cnd, cx or ctxm)
        return out

    def px(out):
        return [(f["side"], round(f["price"], 4), f["why"]) for f in out[2]] if out[0] == "ok" else out[0]

    C = lambda o, h, l, c: {"o": o, "h": h, "l": l, "c": c}
    chk("a market-on-open buy fills at the first print", px(one(Order("BUY", "MOO"), C(99, 103, 96, 101))) == [("BUY", 99, "")])
    chk("a market order fills at the first print after it is placed", px(one(Order("BUY", "MKT"), C(99, 103, 96, 101))) == [("BUY", 99, "")])
    chk("a buy stop at 100: reached inside the day at 100; the day opens through it at 101; a high of 99.5 leaves it resting",
        px(one(Order("BUY", "STP", 100), C(99, 101, 98, 100.5))) == [("BUY", 100, "")] and px(one(Order("BUY", "STP", 100), C(101, 102, 100.5, 101.5))) == [("BUY", 101, "")]
        and px(one(Order("BUY", "STP", 100), C(99, 99.5, 98, 99))) == [])
    chk("a sell stop at 97 on a held position: reached at 97; opened through at 96; a low of 97.5 leaves it resting",
        px(one(Order("SELL", "STP", 97), C(98, 99, 96, 98.5), 1, 100)) == [("SELL", 97, "")] and px(one(Order("SELL", "STP", 97), C(96, 98, 95, 97.5), 1, 100)) == [("SELL", 96, "")]
        and px(one(Order("SELL", "STP", 97), C(98, 99, 97.5, 98), 1, 100)) == [])
    chk("limits: a buy at 95 fills at 95 when reached, at the open 94 when the day opens below it; a sell at 105 fills at 105, at the open 106 above it",
        px(one(Order("BUY", "LMT", 95), C(96, 97, 94, 96))) == [("BUY", 95, "")] and px(one(Order("BUY", "LMT", 95), C(94, 96, 93, 95))) == [("BUY", 94, "")]
        and px(one(Order("SELL", "LMT", 105), C(104, 106, 103, 105), 1, 100)) == [("SELL", 105, "")] and px(one(Order("SELL", "LMT", 105), C(106, 107, 104, 106), 1, 100)) == [("SELL", 106, "")])
    vo = one(Order("BUY", "MOO", value=0.25, children=(Child("SELL", "STP", scale=1 - 0.05, why="stop"),)), C(40, 41, 39.5, 40.5), cx=ctx)
    vb = vo[1] if vo[0] == "ok" else None
    chk("a value order: a quarter of a unit bought at the open 40 is 0.00625 shares - the fill, the position and its attached stop (at 38) all carry that quantity",
        vb is not None and abs(vo[2][0]["qty"] - 0.25 / 40) < 1e-15 and abs(vb.pos - 0.25 / 40) < 1e-15 and vo[2][0]["price"] == 40
        and len(vb.orders) == 1 and abs(vb.orders[0].qty - 0.25 / 40) < 1e-15 and abs(vb.orders[0].level - 38.0) < 1e-9, vo)
    vp, vn = one(Order("BUY", "MOO", value=0.5, position="P@1"), C(40, 41, 39.5, 40.5), cx=ctx), one(Order("BUY", "MOO", value=0.5), C(40, 41, 39.5, 40.5), cx=ctx)
    chk("THE POSITION AN ORDER SERVES travels on its fill: a leg of position P@1 fills naming it; an order serving none fills naming none", vp[0] == "ok" and vp[2][0].get("position") == "P@1" and vn[0] == "ok" and "position" not in vn[2][0], (vp, vn))
    b = Book(1, 100)
    b.seq = 1
    b.orders.append(Order("SELL", "MOC", qty=1, why="close", session=op, id=1))
    b = close_auction(b, op, C(99, 103, 96, 101), cl)
    chk("a market-on-close sale fills at the closing auction, the daily close", [(f["side"], f["price"], f["res"]) for f in b.fills] == [("SELL", 101, "close")] and b.pos == 0)
    # THE THREE PATHS: a buy stop at 100 with a 3 % stop attached (97)
    bracket = lambda: Order("BUY", "STP", 100, children=(Child("SELL", "STP", scale=1 - 0.03, why="stop"),))
    a_day, c_day = C(99, 103, 96, 101), C(99, 101, 94, 95)
    oa, oc = one(bracket(), a_day), one(bracket(), c_day)
    chk("paths A and B share a candle (open 99, high 103, low 96, close 101): it cannot say whether the dip came before or after the buy - unclear, with two outcomes",
        oa[0] == "unclear" and oa[1] is not None and sorted(len(ev) for _b, ev in oa[1]) == [1, 2])
    chk("path C (close 95, under the stop): the price fell through 97 after the buy - ordered by the candle alone: bought 100, stopped 97",
        px(oc) == [("BUY", 100, ""), ("SELL", 97, "stop")])
    dd = lambda od, cnd, pos=0.0, avg=None: one(od, cnd, pos, avg, cx=ctx)
    day_ok = (px(dd(Order("BUY", "MOO"), a_day)) == [("BUY", 99, "")] and px(dd(Order("BUY", "STP", 98), a_day)) == [("BUY", 99, "")]
              and px(dd(Order("SELL", "STP", 100), a_day, 1, 100)) == [("SELL", 99, "")] and px(dd(Order("BUY", "STP", 104), a_day)) == []
              and px(dd(Order("BUY", "MOO", children=(Child("SELL", "STP", scale=1 - 0.02, floor=101.0, why="floor"),)), a_day)) == [("BUY", 99, ""), ("SELL", 99, "floor")])
    day_opened = all(dd(od, cnd)[0] == "unclear" and dd(od, cnd)[1] is None for od, cnd in ((Order("BUY", "STP", 100), a_day), (Order("BUY", "LMT", 97), a_day), (bracket(), c_day),
                                                                                        (Order("BUY", "MOO", children=(Child("SELL", "STP", scale=1 - 0.02, why="stop"),)), a_day)))
    chk("WHAT THE DAY PROVES: its opening print - a market-on-open, a stop or a limit the open is through, a floor above the open - and a day no order reaches, all settled by the daily candle",
        day_ok)
    chk("a stop or a limit reached inside the day, and an exit attached at the open that the day reaches: never settled by the daily candle (the minutes may show a jump past the level) - the day is opened",
        day_opened)
    mk = lambda seq: [{"t": op + k * M, "o": o, "h": h, "l": l, "c": c} for k, (o, h, l, c) in enumerate(seq)]
    mins_a = mk([(99, 99, 96, 96.5), (96.5, 98.8, 96.5, 98.5), (98.5, 100.5, 98.2, 100.4), (100.4, 103, 100.3, 101)])   # the dip first, then the buy in a minute whose low (98.2) stays above the stop
    mins_b = mk([(99, 100.5, 99, 100.5), (100.5, 103, 100.5, 102), (102, 102, 96, 96.5), (96.5, 101, 96.5, 101)])  # the buy, then the dip
    def via_finest(mins):
        bb = Book(); bb.seq = 1; od = bracket(); od.id = 1; bb.orders.append(od)
        return walk(bb, mins, "finest", "stopped")
    ra, rb = via_finest(mins_a), via_finest(mins_b)
    chk("path A read from its minutes: the dip came before the buy - bought 100, held, nothing assumed", [(f["side"], f["price"]) for f in ra[0].fills] == [("BUY", 100)] and ra[0].pos == 1 and ra[1] == [])
    chk("path B read from its minutes: the dip came after the buy - bought 100, stopped 97 in the minute that crossed it",
        [(f["side"], f["price"], XT.wall(f["t"])[-5:]) for f in rb[0].fills] == [("BUY", 100, "09:30"), ("SELL", 97, "09:32")] and rb[0].pos == 0 and rb[1] == [])
    flo = one(Order("BUY", "MOO", children=(Child("SELL", "STP", scale=1 - 0.02, floor=101.0, why="floor"),)), C(99, 103, 98, 102))
    chk("THE FLOOR ABOVE THE OPEN (AAL 2018-05-09's shape): bought at the open 99 with a stop floored at 101 - beyond the price at once: sold at the open, a zero trade, never at 101",
        px(flo) == [("BUY", 99, ""), ("SELL", 99, "floor")])
    at_fill = one(Order("BUY", "STP", 100, children=(Child("SELL", "STP", scale=1.0, why="floor"),)), C(99.8, 100.5, 99.7, 100.2))
    chk("a stop at its own buy price inside one minute whose low is below it and close above it: the minute cannot say - unclear, two outcomes (stopped at 100, or held)",
        at_fill[0] == "unclear" and at_fill[1] is not None and sorted([(len(ev), bb.pos) for bb, ev in at_fill[1]]) == [(1, 1.0), (2, 0.0)])
    fm1 = [{"t": op, "o": 99.8, "h": 100.5, "l": 99.7, "c": 100.2}]
    def floor_walk(unclear):
        bb = Book(); bb.seq = 1
        od = Order("BUY", "STP", 100, why="entry", children=(Child("SELL", "STP", scale=1.0, why="floor"),)); od.id = 1; bb.orders.append(od)
        return walk(bb, fm1, "finest", unclear)
    st, held = floor_walk("stopped"), floor_walk("held")
    try:
        floor_walk("halt"); halted = None
    except Halt as ex:
        halted = str(ex)
    chk("THE SETTING, 'stopped' (the default): the unclear minute takes the outcome where the stop fired - bought 100, sold 100 in that minute, the sale labelled assumed, the choice recorded",
        [(f["side"], f["price"], f.get("assumed")) for f in st[0].fills] == [("BUY", 100, None), ("SELL", 100, "stopped")] and st[0].pos == 0 and len(st[1]) == 1 and st[1][0]["chose"] == "stopped", str(st[0].fills))
    chk("THE SETTING, 'held': the other outcome - bought 100 and still holding; the choice recorded with the outcome it passed over",
        [(f["side"], f["price"]) for f in held[0].fills] == [("BUY", 100)] and held[0].pos == 1 and len(held[1]) == 1 and [(f["side"], f["price"]) for f in held[1][0]["other"]] == [("BUY", 100), ("SELL", 100)])
    chk("THE SETTING, 'halt': the run stops at that minute and names it", halted is not None and "09:30" in halted and "halt" in halted, str(halted))
    both = one(Order("SELL", "STP", 97, oca="x"), C(100, 106, 96, 101), 1, 100)
    b2 = Book(1, 100); b2.seq = 2; b2.orders = [Order("SELL", "STP", 97, oca="x", id=1), Order("SELL", "LMT", 105, oca="x", id=2)]
    r2 = resolve(b2, C(100, 106, 96, 101), ctxm)
    chk("a stop below and a limit above in one group, both reached: which came first is unclear - two outcomes (the limit at 105, the stop at 97)",
        r2[0] == "unclear" and sorted(round(ev[0]["price"], 2) for _b, ev in r2[1]) == [97, 105])
    b3 = Book(1, 100); b3.seq = 2; b3.orders = [Order("SELL", "STP", 97, id=1), Order("SELL", "LMT", 105, id=2)]
    r3 = resolve(b3, C(100, 106, 96, 101), ctxm)
    chk("the same two exits not in one group: no bound on the paths - unclear with no outcomes listed (the engine opens the day or halts)", r3[0] == "unclear" and r3[1] is None)
    b4 = Book(1, 100); b4.seq = 2; b4.orders = [Order("SELL", "STP", 97, id=1), Order("SELL", "STP", 98, id=2)]
    r4 = resolve(b4, C(100, 101, 96, 99), ctxm)
    chk("two stops below on one side: the higher is reached first on any path - 98", px(r4)[:1] == [("SELL", 98, "")])
    two = one(Order("BUY", "STP", 100, children=(Child("SELL", "STP", scale=1 - 0.03, why="stop"), Child("SELL", "LMT", level=104, why="take"))), C(99, 105, 96, 101))
    chk("an entry with exits on both sides of it (a stop below, a take-profit above) and both reachable: no bound on the paths - unclear with no outcomes listed",
        two[0] == "unclear" and two[1] is None)
    # COARSE TO FINE == EVERY MINUTE, and every fill inside its candle
    rng = random.Random(9)
    agree = 0; inside = True; opened = 0; traded = 0; split = 0; worse_ok = True
    for trial in range(150):
        day, mins = TL.synth_day(cal, D, 100.0, rng, step=0.001, gaps=True)
        lvl = day["o"] * (1 + rng.uniform(-0.004, 0.012))
        def fresh():
            bb = Book(); bb.seq = 1
            od = Order("BUY", "STP", lvl, children=(Child("SELL", "STP", scale=1 - rng2.uniform(0.001, 0.01), why="stop"), Child("SELL", "STP", level=lvl * (1 - rng2.uniform(0.0, 0.004)), why="exit")))
            od.id = 1; bb.orders.append(od)
            return bb
        rng2 = random.Random(trial); f1 = walk(fresh(), mins, "finest", "stopped")
        rng2 = random.Random(trial); f2 = walk(fresh(), mins, "ticks", "stopped")
        rng2 = random.Random(trial); f3 = walk(fresh(), mins, "finest", "held")
        traded += bool(f1[0].fills); split += len(f1[1]) > 0
        worse_ok = worse_ok and all(a["value"] <= a["value_other"] + 1e-9 for a in f1[1]) and all(a["value"] >= a["value_other"] - 1e-9 for a in f3[1])
        key = lambda out: ([(round(f["price"], 9), f["side"], f["t"], f.get("assumed")) for f in out[0].fills], [a["t"] for a in out[1]])
        if key(f1) == key(f2):
            agree += 1
        for bb in (f1[0],):
            for f in bb.fills:
                m = next(x for x in mins if x["t"] == f["t"])
                inside = inside and (m["l"] - 1e-9 <= f["price"] <= m["h"] + 1e-9)
            opened += 1
    chk("the walk of a session's finest candles clearing stretches no order can reach equals the walk of every candle, fill for fill and candle for candle, assumptions included (150 days with gaps between candles; %d traded, %d with an unclear candle)" % (traded, split), agree == 150 and traded > 50 and split > 5, "%d of 150" % agree)
    chk("every 'stopped' choice is the worse of the two outcomes and every 'held' choice the better (counted at the minute's close)", worse_ok)
    chk("every fill lies inside the minute it is stamped with", inside)
    # THE TRAILING STOP
    tr = lambda peak=100.0, pct=0.05, floor=None: Order("SELL", "TRAIL", line("SELL", pct, floor, peak), 1, "trail", pct=pct, peak=peak, floor=floor)
    lv = lambda out: (round(out[1].orders[0].peak, 6), round(out[1].orders[0].level, 6))
    ra, rb, rc, rd = one(tr(), C(99, 99.5, 96, 98), 1, 90), one(tr(), C(101, 104, 99, 103), 1, 90), one(tr(), C(99, 100, 94, 95), 1, 90), one(tr(), C(94, 96, 93, 95), 1, 90)
    chk("a resting trailing sale (peak 100, 5 %, line 95), one minute each: under its peak it stays (100, 95); a minute to 104 that stays above 98.8 lifts it to (104, 98.8); under its peak falling to 94 it sells at 95; opening at 94 it sells at that open",
        px(ra) == [] and lv(ra) == (100, 95) and px(rb) == [] and lv(rb) == (104, 98.8) and px(rc) == [("SELL", 95, "trail")] and px(rd) == [("SELL", 94, "trail")])
    re_ = one(tr(), C(100, 106, 97, 98), 1, 90)
    rdays = [one(tr(), cc, 1, 90, cx=ctx) for cc in (C(99, 99.5, 96, 98), C(94, 96, 93, 95), C(101, 104, 99, 103), C(99, 100, 94, 95))]
    chk("the same by the daily candle: a day under its peak and a day opening through the line are settled by the day; a day that makes a new high (its minutes say where the peak went) and a day reaching the line inside it are opened",
        px(rdays[0]) == [] and lv(rdays[0]) == (100, 95) and px(rdays[1]) == [("SELL", 94, "trail")] and all(r_[0] == "unclear" and r_[1] is None for r_ in rdays[2:]))
    chk("a minute whose high (106) lifts the line to 100.7 and whose low (97) is under it: the sale's price depends on the path inside the minute - unclear, the two outcomes listed", re_[0] == "unclear" and re_[1] is not None)

    def trail_walk(mins, od, pos=1, avg=90, unclear="stopped"):
        bb = Book(pos, avg); bb.seq = 1; od.id = 1; bb.orders.append(od)
        return walk(bb, mins, "finest", unclear)
    seq = [(100, 101, 99.5, 101), (101, 103, 100.8, 102.9), (102.9, 103, 98, 98.5), (98.5, 98.6, 97, 97.2)]
    w1, w2 = trail_walk(mk(seq), tr()), trail_walk(mk(seq[:3] + [(97.5, 97.9, 97, 97.2)]), tr())
    chk("minutes by hand (peak 100, 5 %): 101 lifts the line to 95.95, 103 to 97.85; a minute under the peak dipping to 98 leaves it; the next minute's low 97 sells at the line 97.85 at 09:33, nothing assumed; the same minute opening at 97.5, under the line, sells at that open",
        [(f["side"], round(f["price"], 6), XT.wall(f["t"])[-5:]) for f in w1[0].fills] == [("SELL", 97.85, "09:33")] and w1[0].pos == 0 and w1[1] == []
        and [(f["side"], round(f["price"], 6)) for f in w2[0].fills] == [("SELL", 97.5)] and w2[1] == [])
    bt = lambda: Order("BUY", "STP", 100, why="entry", children=(Child("SELL", "TRAIL", pct=0.02, why="trail"),))
    fm = [{"t": op, "o": 99, "h": 100.5, "l": 98, "c": 100.2}]
    s3, h3 = trail_walk(fm, bt(), 0, None, "stopped"), trail_walk(fm, bt(), 0, None, "held")
    chk("THE BUY'S OWN MINUTE (a buy stop at 100 with a 2 % trailing sale; the minute 99 / 100.5 / 98 / 100.2): whether the high came before the low is unknown - 'stopped' buys 100 and sells at the line the high set, 98.49, labelled assumed; 'held' buys 100 and holds with the peak at 100.5",
        [(f["side"], round(f["price"], 6), f.get("assumed")) for f in s3[0].fills] == [("BUY", 100, None), ("SELL", 98.49, "stopped")] and s3[0].pos == 0
        and [(f["side"], f["price"]) for f in h3[0].fills] == [("BUY", 100)] and h3[0].pos == 1 and round(h3[0].orders[0].peak, 6) == 100.5 and len(h3[1]) == 1)
    ma = [{"t": op, "o": 99, "h": 102, "l": 94, "c": 95}]
    s4, h4 = trail_walk(ma, tr(), 1, 90, "stopped"), trail_walk(ma, tr(), 1, 90, "held")
    chk("a minute that can lift the line and whose low is under it on every path (peak 100, 5 %; the minute 99 / 102 / 94 / 95): sold either way, the price unknown - 'stopped' sells at 95 (the low first), 'held' at 96.9 (the high first), both labelled assumed",
        [(round(f["price"], 6), f.get("assumed")) for f in s4[0].fills] == [(95, "stopped")] and [(round(f["price"], 6), f.get("assumed")) for f in h4[0].fills] == [(96.9, "held")])
    fl = one(Order("BUY", "MOO", why="entry", children=(Child("SELL", "TRAIL", pct=0.05, floor=99.0, why="trail"),)), C(100, 101, 98, 99.5))
    chk("a trailing sale with a floor (5 %, never below 99), bought at the open 100: the line stays at the floor until the peak passes 104.21, so a minute to 101 and down to 98 sells at 99 - settled, the line cannot move",
        px(fl) == [("BUY", 100, "entry"), ("SELL", 99, "trail")])
    sh = one(Order("SELL", "STP", 100, why="short", children=(Child("BUY", "TRAIL", pct=0.03, why="trail"),)), C(101, 101.5, 96, 97), cx=ctx)
    trb = lambda: Order("BUY", "TRAIL", line("BUY", 0.03, None, 100.0), 1, "trail", pct=0.03, peak=100.0)
    ws = trail_walk(mk([(100, 100.2, 98, 98.1), (98.1, 98.5, 97, 97.1), (97.1, 100, 97.05, 99.95)]), trb(), -1, 100)
    chk("THE SHORT SIDE mirrors it: a short from 100 with a 3 % trailing buy - a day down to 96 and back up to 101.5 is not settled by the day; minutes by hand (the line 103, 100.94, 99.91) cover at 99.91 in the minute that reaches it",
        sh[0] == "unclear" and sh[1] is None and [(f["side"], round(f["price"], 6), XT.wall(f["t"])[-5:]) for f in ws[0].fills] == [("BUY", 99.91, "09:32")] and ws[0].pos == 0 and ws[1] == [])
    # THE TICK TRUTH: paths finer than a minute (eight prints a minute, straight lines between them, a jump at a minute's open), the true
    # outcome of a buy stop with a trailing sale known by construction; the engine sees only the minutes built from them.
    def tick_session(rng, p0):
        rows, ticks, q = [], [], p0
        for m, (s_, _e) in enumerate(XT.spans(cal, op, cl, FINE, TL.SESSION)):
            if rng.random() < 0.05:
                q *= 1 + rng.gauss(0, 0.004)
            tk = [q]
            for _ in range(7):
                q *= 1 + rng.gauss(0, 0.0012)
                tk.append(q)
            ticks.append(tk)
            rows.append({"t": s_, "o": tk[0], "h": max(tk), "l": min(tk), "c": tk[-1], "v": 100})
        return rows, ticks

    def truth(ticks, E, pct):
        pos, peak, out = 0, None, []
        for m, tk in enumerate(ticks):
            prev = None
            for q in tk:
                if prev is None:
                    if pos == 0 and q >= E:
                        pos, peak = 1, q
                        out.append(("BUY", q, m))
                    elif pos == 1 and q <= peak * (1 - pct):
                        out.append(("SELL", q, m))
                        return out, None
                    elif pos == 1:
                        peak = max(peak, q)
                elif pos == 0 and prev < E <= q:
                    pos, peak = 1, q
                    out.append(("BUY", E, m))
                elif pos == 1 and q > prev:
                    peak = max(peak, q)
                elif pos == 1 and q <= peak * (1 - pct):
                    out.append(("SELL", peak * (1 - pct), m))
                    return out, None
                prev = q
        return out, peak
    rng = random.Random(33)
    exact = n_ok = n_unclear = among = 0; by_day = by_day_ok = 0; sold_ok = 0
    for trial in range(300):
        rows, ticks = tick_session(rng, 100.0)
        day = {"date": D, "o": rows[0]["o"], "h": max(r["h"] for r in rows), "l": min(r["l"] for r in rows), "c": rows[-1]["c"], "v": 1}
        E = 100.0 * (1 + rng.uniform(-0.02, 0.08))
        pct = rng.uniform(0.002, 0.05)
        tru, tpeak = truth(ticks, E, pct)
        tk = lambda ev: [(sd, round(pp, 9), m) for sd, pp, m in ev]
        src = TL.TapeSource({"T": [(DAY, [day]), (FINE, rows)]})
        at_m = {r["t"]: m for m, r in enumerate(rows)}                        # the candle a fill is stamped in, by its place in the session
        res = {}
        for mode in ("auto", "finest"):
            for unc in ("stopped", "held"):
                bb = Book(); bb.seq = 1
                od = Order("BUY", "STP", E, why="entry", children=(Child("SELL", "TRAIL", pct=pct, why="trail"),)); od.id = 1; bb.orders.append(od)
                res[(mode, unc)] = advance(bb, "T", op - 1, cl, Sessions(src, cal), mode=mode, unclear=unc)
        eng = lambda r_: [(f["side"], round(f["price"], 9), None if f["coarse"] else at_m[f["t"]]) for f in r_[0].fills]
        bm, am = res[("finest", "stopped")]
        if not am:
            n_ok += 1
            pk = [o_.peak for o_ in bm.orders if o_.kind == "TRAIL"]
            exact += eng(res[("finest", "stopped")]) == tk(tru) and (tpeak is None or (len(pk) == 1 and abs(pk[0] - tpeak) < 1e-9))
            sold_ok += any(sd == "SELL" for sd, _p, _m in tru)
        else:
            n_unclear += 1
            k = at_m[min(a["t"] for a in am)]
            before = lambda ev: [e for e in ev if e[2] is not None and e[2] < k]
            at_k = lambda ev: [e[0] for e in ev if e[2] == k]
            outs = [eng(res[("finest", u)]) for u in ("stopped", "held")]
            among += before(outs[0]) == before(tk(tru)) and at_k(tk(tru)) in [at_k(o_) for o_ in outs]
        ba, aa = res[("auto", "stopped")]
        if any(f["coarse"] for f in ba.fills) or (not ba.fills and not aa):
            by_day += 1
            by_day_ok += [(sd, pp) for sd, pp, _m in eng((ba, aa))] == [(sd, pp) for sd, pp, _m in tk(tru)]
    chk("THE TICK TRUTH (300 sessions of eight prints to each finest candle, a buy stop with a trailing sale 0.2 %% .. 5 %%): every session its finest candles settle without an assumption is the truth exactly - every fill, its price, its candle, the peak it ends with (%d of %d, %d of them sold by the trail)" % (exact, n_ok, sold_ok),
        exact == n_ok and n_ok > 100 and sold_ok > 30)
    chk("every session with an unclear candle is the truth up to that candle, and the truth's own events in it are one of the two outcomes the setting chooses between (%d of %d)" % (among, n_unclear), among == n_unclear and n_unclear > 10)
    chk("every session the trading day's candle settles is the truth - %d of %d" % (by_day_ok, by_day), by_day_ok == by_day and by_day > 20)
    # THE DAY AGAINST ITS MINUTES, and coarse to fine against every minute, over five days of a resting trailing stop
    rng = random.Random(21)
    agree_d = agree_m = 0; trailed = 0; inside_t = True; N = 60; st = {}
    for trial in range(N):
        k0 = cal.index("2024-02-01") + trial % 40
        dates = cal.dates[k0:k0 + 5]
        whole, fine, p0 = [], [], 100.0
        for d in dates:
            dy, mm = TL.synth_day(cal, d, p0, rng, step=0.0008, gaps=True)
            whole.append(dy); fine += mm; p0 = dy["c"]
        src = TL.TapeSource({"T": [(DAY, whole), (FINE, fine)]})
        days = {r_["date"]: r_ for r_ in whole}
        pct, E = rng.uniform(0.004, 0.04), whole[0]["o"] * (1 + rng.uniform(-0.003, 0.01))
        def fresh():
            bb = Book(); bb.seq = 1
            od = Order("BUY", "STP", E, why="entry", children=(Child("SELL", "TRAIL", pct=pct, why="trail"),)); od.id = 1; bb.orders.append(od)
            return bb
        t0, t1 = cal.open(dates[0]) - 1, cal.close(dates[-1])
        outs = {m: advance(fresh(), "T", t0, t1, Sessions(src, cal), mode=m, stats=st if m == "auto" else None) for m in ("auto", "finest", "ticks")}
        kk = lambda o_: ([(f["side"], round(f["price"], 9), f["session"], f.get("assumed")) for f in o_[0].fills], o_[0].key(), [a["t"] for a in o_[1]])
        agree_d += kk(outs["auto"]) == kk(outs["finest"])
        agree_m += kk(outs["finest"]) == kk(outs["ticks"])
        trailed += any(f["kind"] == "TRAIL" for f in outs["auto"][0].fills)
        for f in outs["auto"][0].fills:
            if f["coarse"]:
                inside_t = inside_t and days[XT.label_at(cal, f["session"])]["l"] - 1e-9 <= f["price"] <= days[XT.label_at(cal, f["session"])]["h"] + 1e-9
            else:
                m_ = next(x for x in fine if x["t"] == f["t"])
                inside_t = inside_t and m_["l"] - 1e-9 <= f["price"] <= m_["h"] + 1e-9
    chk("five days of a buy stop with a trailing sale, %d runs over finest candles that jump between each other: the day settled by its candle where it can equals the day walked at its finest prices, fill for fill and peak for peak, assumptions included (%d of %d; %d stretches settled by a coarser candle, %d walked; %d runs sold by the trail)" % (N, agree_d, N, st.get("coarse", 0), st.get("finest", 0), trailed),
        agree_d == N and st.get("coarse", 0) > 50 and trailed > 20)
    chk("the walk with trailing stops clearing stretches equals the walk of every candle (%d of %d); every fill inside its candle" % (agree_m, N), agree_m == N and inside_t)
    # A SESSION IS READ ONCE BY THE WALK (Sessions, 2026-12-16): the last five days' trailing stop carried hour by hour - one walk's Sessions
    # against a new one at every call: the same book and assumptions, each record's day read once
    global _day_cols
    day_cols, reads = _day_cols, {"walk": [], "call": []}
    hours = [t0] + [h for d in dates for h in range(cal.open(d) + 3600 * XT.NS, cal.close(d), 3600 * XT.NS)] + [t1]
    outs_h = {}
    for how in ("walk", "call"):
        _day_cols = lambda rec, k, op_, cl_, how=how: (reads[how].append((rec.size, k)), day_cols(rec, k, op_, cl_))[1]
        try:
            walk, b_h, a_h = Sessions(src, cal), fresh(), []
            for h0, h1 in zip(hours, hours[1:]):
                b_h, a_ = advance(b_h, "T", h0, h1, walk if how == "walk" else Sessions(src, cal))
                a_h += a_
            outs_h[how] = kk((b_h, a_h))
        finally:
            _day_cols = day_cols
    chk("A SESSION IS READ ONCE BY THE WALK: a trailing stop carried hour by hour over five days (%d calls) gives the book of a new reader at every call, and reads each record's day once (%d reads, %d distinct; %d with a reader at every call)"
        % (len(hours) - 1, len(reads["walk"]), len(set(reads["walk"])), len(reads["call"])),
        outs_h["walk"] == outs_h["call"] and len(reads["walk"]) == len(set(reads["walk"])) and len(reads["call"]) > 2 * len(reads["walk"]), outs_h)
    # A LEVEL AS A LINE IN THE FILL: the fill x scale + delta - the share under the fill a stop was (pct) is the point scale = 1 - pct, the same number
    lin_lv = [_child_level(Child("SELL", "STP", scale=1 - p_), px_) == px_ * (1 - p_) and _child_level(Child("BUY", "STP", scale=1 + p_), px_) == px_ * (1 + p_)
              and _child_level(Child("SELL", "STP", delta=d_), px_) == px_ + d_ for p_ in (0.0, 0.01, 0.075, 0.3) for px_ in (99.37, 506.32, 12.5) for d_ in (-5.0, 2.25)]
    sl = one(Order("BUY", "MOO", children=(Child("SELL", "STP", scale=0.925, why="stop"),)), C(100, 101, 92, 95))
    ss = one(Order("SELL", "MOO", children=(Child("BUY", "STP", scale=1.075, why="stop"),)), C(100, 108, 99, 106))
    sb = one(Order("BUY", "MOO", children=(Child("SELL", "STP", scale=0.5, delta=45.0, why="stop"),)), C(100, 101, 94, 96))
    sk = one(Order("BUY", "MOO", children=(Child("SELL", "LMT", scale=1.1, why="take"),)), C(100, 111, 99, 105))
    refused_ = []
    for kw_ in ({"kind": "STP", "pct": 0.05}, {"kind": "LMT", "pct": 0.05}, {"kind": "STP", "level": 90.0, "scale": 0.9}, {"kind": "STP", "level": 90.0, "delta": -1.0}):
        try:
            Child("SELL", **kw_)
        except ValueError as ex:
            refused_.append(str(ex))
    chk("A LEVEL AS A LINE IN THE FILL, by hand: the fill x scale is the fill x (1 - pct) a stop's share under the fill was, for a sale and a buy back, at every share and fill (the same "
        "number, not a near one), and the fill + delta as before; bought at the open 100 a stop at scale 0.925 sells at 92.5 on the fill's own candle; sold short at 100 one at 1.075 "
        "buys back at 107.5; 0.5 x 100 + 45 = 95; a target at 1.1 sells at 110; a share from the fill on a stop or a limit, and a level beside a line in the fill, are refused",
        all(lin_lv) and px(sl) == [("BUY", 100, ""), ("SELL", 92.5, "stop")] and px(ss) == [("SELL", 100, ""), ("BUY", 107.5, "stop")] and px(sb) == [("BUY", 100, ""), ("SELL", 95, "stop")]
        and px(sk) == [("BUY", 100, ""), ("SELL", 110, "take")] and len(refused_) == 4, (px(sl), px(ss), px(sb), px(sk), refused_))

    def kb(scale_):
        bk = Book(); bk.seq = 1
        od = Order("BUY", "STP", 100, children=(Child("SELL", "STP", scale=scale_, why="stop"),)); od.id = 1; bk.orders.append(od)
        return bk.key()
    chk("...THE LINE IS WHAT DECIDES THE FUTURE: two books equal but for an attached stop's scale (0.925, 0.92) have different keys; equal ones the same key",
        kb(0.925) != kb(0.92) and kb(0.925) == kb(0.925), (kb(0.925), kb(0.92)))
    # SELLING IN PARTS (2026-10-17): a target at the fill + 10 selling half, a stop at the fill - 5 selling what remains
    pb = Order("BUY", "MOO", why="entry", children=(Child("SELL", "LMT", delta=10.0, part=0.5, why="tp1"), Child("SELL", "STP", delta=-5.0, why="stop")))
    o1 = one(pb, C(100, 111, 99, 105), cx=ctxm)
    b1 = o1[1] if o1[0] == "ok" else None
    p1 = position(b1) if b1 else None
    left = [(x.kind, round(x.level, 4), x.qty, x.oca) for x in b1.orders] if b1 else None
    chk("SELLING IN PARTS: bought at the open 100; the target at 100 + 10 sells half at 110; the stop at 100 - 5 of the same group still rests, for the half that remains; the position "
        "holds half, entry 100, half of it sold, decided when its order was placed", px(o1) == [("BUY", 100, "entry"), ("SELL", 110, "tp1")] and p1 is not None
        and abs(p1["qty"] - 0.5) < 1e-12 and p1["entry"] == 100 and p1["bought"] == 1.0 and abs(p1["sold"] - 0.5) < 1e-12 and p1["decided"] == pb.placed
        and left == [("STP", 95.0, 0.5, "c1")], (px(o1), p1, left))
    o2 = resolve(b1, C(104, 106, 90, 92), ctxm) if b1 else ("none",)
    lc = last_closed(o2[1]) if o2[0] == "ok" else None
    chk("...the next candle falls through the stop: what remains (half) sold at 95, the book flat; the trade: half at 110, half at 95 - (0.5 x 110 + 0.5 x 95) / 100 - 1 = +2.5%",
        o2[0] == "ok" and px(o2) == [("SELL", 95, "stop")] and o2[2][0]["qty"] == 0.5 and o2[1].pos == 0 and position(o2[1]) is None and lc is not None
        and abs(lc["result"] - 0.025) < 1e-12, (px(o2) if o2[0] == "ok" else o2[0], lc))
    bf = Book(1.0, 100.0)
    for od_ in (Order("SELL", "MOO", qty=1.0, why="all", oca="x"), Order("SELL", "LMT", 103.0, qty=0.5, why="tp", oca="x")):
        bf.seq += 1
        od_.id = bf.seq
        od_.session = op if od_.kind == "MOO" else None
        bf.orders.append(od_)
    o3 = resolve(bf, C(100, 104, 99, 102), ctxm)
    chk("A GROUP REDUCES ON FILL: the position's exits in one group - sold whole at the open, the book flat; the target for half goes with it (never a short)",
        o3[0] == "ok" and px(o3) == [("SELL", 100, "all")] and o3[1].pos == 0 and not o3[1].orders, (px(o3) if o3[0] == "ok" else o3[0]))
    bc = Book(1.0, 100.0)
    for od_ in (Order("SELL", "MOO", qty=1.0, why="exit", oca="x"), Order("SELL", "MOO", qty=1.0, why="entry")):
        bc.seq += 1
        od_.id, od_.session = bc.seq, op
        bc.orders.append(od_)
    o4 = resolve(bc, C(100, 101, 99, 100), ctxm)
    chk("...an order outside the group stands: the long's exit and a short's entry at the same open - the 1 held sold, the short opened",
        o4[0] == "ok" and px(o4) == [("SELL", 100, "exit"), ("SELL", 100, "entry")] and o4[1].pos == -1.0, px(o4) if o4[0] == "ok" else o4[0])
    # THE MOMENT THE OPEN WAS SET (a next-open fill and the open a reader is shown are one fact): a day whose
    # first traded minute is a minute after the session's open - settled whole on the day's record, or walked on its minutes, a fill at the
    # open takes that minute's start; with no deeper record than the day's, the session's open
    class _R:                                                  # a hand record holding the day: its candles as columns
        def __init__(self, size, c_):
            self.size, self._c = size, c_
        def read(self, k0, k1):
            return dict(self._c)
    class _L(_Levels):                                         # the records holding the day, largest first (the day's reads the levels' own: day)
        def __init__(self, *rs):
            super().__init__(rs, 0, XT.label_at(cal, op), op, cl)   # the session the levels' own: day 0, its label, its open and close
            self._rs = rs
        def get(self, i):
            return self._rs[i] if i < len(self._rs) else None
    A_ = lambda *v: np.array(v, dtype=float)
    S_ = lambda *v: np.array(v, dtype=np.int64)
    day_r = _R(DAY, {"start": S_(op - 9 * 3600 * XT.NS), "end": S_(cl + 8 * 3600 * XT.NS), "o": A_(99.0), "h": A_(101.0), "l": A_(98.0), "c": A_(100.0)})
    min_r = _R(FINE, {"start": S_(op + M, op + 2 * M), "end": S_(op + 2 * M, op + 3 * M), "o": A_(99.0, 99.5), "h": A_(99.8, 101.0), "l": A_(98.5, 98.0), "c": A_(99.5, 100.0)})
    bc = Book()
    bc.seq += 1
    od_c = Order("BUY", "MOO")
    od_c.id, od_c.session = bc.seq, op
    bc.orders.append(od_c)
    settled, _ac = _level(bc, "T", _L(day_r, min_r), 0, op, cl, FINE, "auto", "stopped", None)   # the day settled whole on its record (the coarse path)
    bw = Book()
    bw.seq += 1
    od_w = Order("BUY", "MOO")
    od_w.id, od_w.session = bw.seq, op
    bw.orders.append(od_w)
    walked, _aw = _finest_walk(bw, "T", min_r.read(0, 0), 0, 2, 0, op, FINE, "auto", "stopped")
    t_c = settled.fills[0]["t"] if len(settled.fills) else None
    t_w = walked.fills[0]["t"] if len(walked.fills) else None
    chk("THE MOMENT THE OPEN WAS SET: a day whose first traded minute starts a minute after the session's open - a fill at the open settled on the day's record and one walked on its minutes both take that minute's start; with no deeper record than the day's, the session's open",
        t_c == op + M == t_w == open_moment(_L(day_r, min_r), op) and open_moment(_L(day_r), op) == op, (t_c, t_w, op + M, op))
    reads = {}

    class _Rn(_R):                                             # a hand record that counts its reads of the day
        def read(self, k0, k1):
            reads[self.size] = reads.get(self.size, 0) + 1
            return _R.read(self, k0, k1)
    lv_n = _L(_Rn(DAY, day_r._c), _Rn(FINE, min_r._c))
    bn = Book()
    for _j in range(3):
        bn.seq += 1
        od_n = Order("BUY", "MOO", qty=1.0, why="entry %d" % _j)
        od_n.id, od_n.session = bn.seq, op
        bn.orders.append(od_n)
    settled_n, _an = _level(bn, "T", lv_n, 0, op, cl, FINE, "auto", "stopped", None)
    asked = [open_moment(lv_n, op) for _j in range(3)]
    chk("A SESSION READS EACH RECORD'S DAY ONCE (_Levels.day): three orders filled at the open on the day's record and the open's moment asked three times more read the day's record once and its minutes once - never the store again for the same day",
        reads == {DAY: 1, FINE: 1} and asked == [op + M] * 3 and len(settled_n.fills) == 3, (reads, asked, len(settled_n.fills)))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
