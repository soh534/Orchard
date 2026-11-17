"""THE SWING INDICATORS, ONE CLOSED CANDLE AT A TIME (2026-09-30, step 2 part 1 of the engine core). What a strategy on the engine
computes its levels from, fed only with candles the door has let out (candle_strategy.Closed): nothing here can see a candle that has
not closed.

  AtrUnit   the trailing ATR as a fraction of price (swings.trail_atr_pct, value for value).
  WiggleUnit  the stock's own wiggle, the median true range / close over the whole history so far (swings.wiggle_pct, value for value).
  ZigZag    the swing structure: the same walk as swings.pivots - a bar judged against the running extreme as of the previous bar at the
            size read at that extreme's candle; the pivots, the running state after every bar (the trace swings.lines calls `run`), the
            last confirmed high and low (its ph / pl).
  Band      the Bollinger band as known at the previous close: the mean +- k population sd of the n closes before it.

Each is proven equal to the whole-series version it replaces at every bar of the rigs' tapes and of real names.

Run: python stepwise.py"""
import heapq
import sys
from collections import deque
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


class Median:
    """The median of the values held, each value leaving once `window` newer ones have come in (None: none leave) - two heaps, the
    lower half's largest on top of one and the upper half's smallest on top of the other, a leaving value removed when it reaches a top
    (2026-10-11: the sorted list it replaces moved half its length at every value - a whole history of 1-minute candles spent minutes
    there). Exactly the sorted list's median: the middle value, or the mean of the two middle ones."""

    def __init__(self, window=None):
        self.window, self.lo, self.hi, self.nlo, self.nhi, self.gone, self.held = window, [], [], 0, 0, {}, deque()

    def __len__(self):
        return self.nlo + self.nhi

    def _prune(self, heap, sign):
        while heap and self.gone.get(sign * heap[0], 0):
            v = sign * heapq.heappop(heap)
            self.gone[v] -= 1

    def _balance(self):
        if self.nlo > self.nhi + 1:
            heapq.heappush(self.hi, -heapq.heappop(self.lo))
            self.nlo, self.nhi = self.nlo - 1, self.nhi + 1
            self._prune(self.lo, -1)
        elif self.nlo < self.nhi:
            heapq.heappush(self.lo, -heapq.heappop(self.hi))
            self.nlo, self.nhi = self.nlo + 1, self.nhi - 1
            self._prune(self.hi, 1)

    def add(self, x):
        if not self.lo or x <= -self.lo[0]:
            heapq.heappush(self.lo, -x)
            self.nlo += 1
        else:
            heapq.heappush(self.hi, x)
            self.nhi += 1
        self._balance()
        self.held.append(x)
        if self.window is not None and len(self.held) > self.window:
            self._remove(self.held.popleft())

    def _remove(self, x):
        self.gone[x] = self.gone.get(x, 0) + 1
        if x <= -self.lo[0]:
            self.nlo -= 1
            if x == -self.lo[0]:
                self._prune(self.lo, -1)
        else:
            self.nhi -= 1
            if x == self.hi[0]:
                self._prune(self.hi, 1)
        self._balance()

    def value(self):
        if not len(self):
            return None
        return -self.lo[0] if len(self) % 2 else (-self.lo[0] + self.hi[0]) / 2


def _hlc(c):
    cl = c.get("c")
    h = c.get("h") if c.get("h") is not None else cl
    l = c.get("l") if c.get("l") is not None else cl
    return h, l, cl


class AtrUnit:
    """The trailing ATR as a fraction of price: the mean of true range / close over the last `win` valid bars, once 5 are in."""

    def __init__(self, win=63):
        self.win, self.q, self.sm, self.prev, self.value = win, deque(), 0.0, None, None

    def update(self, h, l, c):
        h = c if h is None else h
        l = c if l is None else l
        if c is not None and h is not None and l is not None:
            tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
            self.prev = c
            if c > 0:
                r = tr / c
                self.q.append(r)
                self.sm += r
        while len(self.q) > self.win:
            self.sm -= self.q.popleft()
        self.value = self.sm / len(self.q) if len(self.q) >= 5 else None
        return self.value


class WiggleUnit:
    """The median of true range / close over the whole history so far, once `min_n` bars are in - or, with a `window` N, over the last N
    candles, none until N are in; a missing bar carries the unit. swings.wiggle_pct, one candle at a time."""

    def __init__(self, min_n=20, window=None):
        self.min_n, self.window, self.trs, self.prev, self.value = min_n, window, Median(window or None), None, None

    def update(self, h, l, c):
        h = c if h is None else h
        l = c if l is None else l
        if c is None or h is None or l is None or c <= 0:
            return self.value
        tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
        self.prev = c
        self.trs.add(tr / c)
        if (len(self.trs) >= self.window) if self.window else (len(self.trs) >= self.min_n):
            self.value = self.trs.value()
        return self.value


class ZigZag:
    """The swing structure, bar by bar (swings.pivots' walk). A SWING'S TURN SIZE IS READ AT ITS EXTREME: each running extreme carries the
    unit as it stood at the candle that made it (`t`, handed in with that candle - known at its close), re-read only when a new extreme
    is made; bar i is judged against the running extreme as of bar i-1 at that extreme's own size, so a slide's own wide candles never
    widen the fall it must make. A bar that crosses the confirmation level confirms the pivot there, whatever else it did; only a bar
    that confirms nothing moves the running extremes. A candle with no unit is passed over (nothing without a size can be the extreme
    of a swing measured by one), so the walk begins at the first candle with a unit: it is the first high and the first low, its trace
    written and its levels placed like any other candle's. After each bar: `piv` (the pivots, each {i, px, hi, conf, lvl, thr}), `run`
    (the running state (direction, running high, running low) as swings.lines traces it), `ph` / `pl` (the last confirmed high / low
    price), `levels()` the next candle's two confirmation levels, `size()` the open swing's size and the candle it was read at."""

    def __init__(self):
        self.i = -1
        self.piv = []
        self.d, self.hiI, self.hiP, self.loI, self.loP = 0, -1, None, -1, None
        self.hiT = self.loT = None
        self.run = (0, None, None)
        self.ph = self.pl = None

    def levels(self):
        """(down, up): the price the next candle must reach to confirm the running high (None while the swing runs down) and the running
        low (None while it runs up), each at its own extreme's size."""
        if self.hiP is None:
            return None, None                                     # no candle with a unit yet: no extreme, nothing to confirm
        dn = self.hiP * (1 - self.hiT) if self.d >= 0 else None
        up = self.loP * (1 + self.loT) if self.d <= 0 else None
        return dn, up

    def size(self):
        """The open swing's turn size and the candle it was read at, {thr, i}: the running high's in an up-swing, the running low's in a
        down-swing; None before the first turn, while both extremes are open (swings.lines' `size`)."""
        if self.d > 0:
            return {"thr": self.hiT, "i": self.hiI}
        if self.d < 0:
            return {"thr": self.loT, "i": self.loI}
        return None

    def peek(self, h, l):
        """What the NEXT bar would confirm if it ended with this high and low (a candle so far), without stepping: +1 a low (the swing
        turns up), -1 a high (it turns down), 0 nothing - the same test update applies, in the same order."""
        i = self.i + 1
        if h is None or l is None or self.hiP is None:
            return 0
        if self.d >= 0 and self.hiI < i and l <= self.hiP * (1 - self.hiT):
            return -1
        if self.d <= 0 and self.loI < i and h >= self.loP * (1 + self.loT):
            return 1
        return 0

    def update(self, h, l, t):
        """Bar i (the next one) with its high and low, and the unit as of its close (`t`, the size an extreme it makes carries). Returns
        the pivot it confirmed, or None."""
        self.i += 1
        i = self.i
        if h is None or l is None or t is None:
            return None                                           # a candle with no price or no unit is passed over
        v = None
        if self.hiP is None:
            self.hiI = self.loI = i
            self.hiP, self.loP = h, l
            self.hiT = self.loT = t                               # the first candle with a unit starts the walk: its own high and low are the first extremes
        elif self.d >= 0 and self.hiI < i and l <= self.hiP * (1 - self.hiT):
            v = {"i": self.hiI, "px": self.hiP, "hi": True, "conf": i, "lvl": self.hiP * (1 - self.hiT), "thr": self.hiT}
            self.d = -1
            self.loI, self.loP, self.loT = i, l, t
        elif self.d <= 0 and self.loI < i and h >= self.loP * (1 + self.loT):
            v = {"i": self.loI, "px": self.loP, "hi": False, "conf": i, "lvl": self.loP * (1 + self.loT), "thr": self.loT}
            self.d = 1
            self.hiI, self.hiP, self.hiT = i, h, t
        else:
            if self.d >= 0 and h >= self.hiP:
                self.hiI, self.hiP, self.hiT = i, h, t
            if self.d <= 0 and l <= self.loP:
                self.loI, self.loP, self.loT = i, l, t
        if v is not None:
            self.piv.append(v)
            if v["hi"]:
                self.ph = v["px"]
            else:
                self.pl = v["px"]
        self.run = (self.d, self.hiP, self.loP)
        return v


class Band:
    """The Bollinger band as known at the previous close: the mean +- k population sd of the n closes ending there; None until n bars
    are in (and 2 closes among them)."""

    def __init__(self, n, k):
        self.n, self.k, self.w, self.seen = n, k, deque(maxlen=n), 0

    def update(self, c):
        """Takes bar i's close; afterwards value() is the band for bar i+1."""
        self.w.append(c)
        self.seen += 1

    def value(self):
        if self.seen < self.n:
            return None
        w = [c for c in self.w if c is not None]
        if len(w) < 2:
            return None
        m = sum(w) / len(w)
        sd = (sum((x - m) ** 2 for x in w) / len(w)) ** 0.5
        return m + self.k * sd, m - self.k * sd


def _selftest():
    import random
    import swings as _sw
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    same = lambda a, b: (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= 1e-12 * max(1.0, abs(a)))
    import bisect
    ok_med, n_med = True, 0
    for seed in range(8):
        r = random.Random(100 + seed)
        xs = [r.choice([0.01, 0.02, 0.02, 0.03]) if seed % 2 else r.random() for _ in range(3000)]   # half the tapes full of equal values
        for win in (None, 1, 2, 5, 63):
            md, ref, held = Median(win), [], deque()
            for x in xs:
                md.add(x)
                bisect.insort(ref, x)                          # the sorted list it replaces, the answer by construction
                held.append(x)
                if win is not None and len(held) > win:
                    del ref[bisect.bisect_left(ref, held.popleft())]
                m = len(ref) // 2
                want = ref[m] if len(ref) % 2 else (ref[m - 1] + ref[m]) / 2
                ok_med = ok_med and md.value() == want and len(md) == len(ref)
                n_med += 1
    chk("THE MEDIAN OF TWO HEAPS is the sorted list's median exactly at every value (%d values: 8 tapes, half of them full of equal values, the whole history and windows of 1, 2, 5, 63)" % n_med, ok_med)
    rng = random.Random(4)
    tapes = []
    for seed in range(6):
        r = random.Random(seed); px = 50.0; t = []
        for i in range(700):
            if i in (40, 41, 300):
                t.append({"h": None, "l": None, "c": None})           # missing bars: the units carry, the walk skips
                continue
            o = px * (1 + r.gauss(0, 0.006)); c = o * (1 + r.gauss(0, 0.015))
            t.append({"h": max(o, c) * (1 + abs(r.gauss(0, 0.005))), "l": min(o, c) * (1 - abs(r.gauss(0, 0.005))), "c": c}); px = c
        tapes.append(t)
    ok_atr = ok_wig = True
    for t in tapes:
        H = [b["h"] for b in t]; L = [b["l"] for b in t]; C = [b["c"] for b in t]
        full_a, full_w = _sw.trail_atr_pct(H, L, C), _sw.wiggle_pct(H, L, C)
        ua, uw = AtrUnit(), WiggleUnit()
        for i, b in enumerate(t):
            ok_atr = ok_atr and same(ua.update(*_hlc(b)), full_a[i])
            ok_wig = ok_wig and same(uw.update(*_hlc(b)), full_w[i])
    chk("the ATR unit bar by bar equals swings.trail_atr_pct at every bar of six tapes, missing bars included", ok_atr)
    chk("the wiggle unit bar by bar equals swings.wiggle_pct at every bar of six tapes, missing bars carried", ok_wig)
    ok_ww = True
    for t in tapes:
        H = [b["h"] for b in t]; L = [b["l"] for b in t]; C = [b["c"] for b in t]
        for w in (5, 63, 252):
            full_ww = _sw.wiggle_pct(H, L, C, window=w)
            uww = WiggleUnit(window=w)
            ok_ww = ok_ww and all(same(uww.update(*_hlc(b)), full_ww[i]) for i, b in enumerate(t)) and full_ww[w - 2] is None and full_ww[w + 5] is not None
    chk("THE WINDOWED WIGGLE bar by bar equals swings.wiggle_pct(window) at every bar of six tapes for windows 5, 63, 252 - none before N candles", ok_ww)
    ok_z = True; n_piv = 0; first_bad = None
    for ti, t in enumerate(tapes):
        H = [b["h"] for b in t]; L = [b["l"] for b in t]; C = [b["c"] for b in t]
        for unit_kind, k in (("wig", 1.0), ("wig", 2.0), ("atr", 2.0), ("pct", 5.0)):
            unit = _sw.yardstick(unit_kind, H, L, C)
            thr = [(v * k if v is not None else None) for v in unit] if unit is not None else k / 100.0
            full = _sw.lines(H, L, thr)
            z = ZigZag(); u = AtrUnit() if unit_kind == "atr" else WiggleUnit() if unit_kind == "wig" else None
            for i, b in enumerate(t):
                uv = u.update(*_hlc(b)) if u is not None else None
                t_now = (uv * k if uv is not None else None) if u is not None else k / 100.0   # the unit as of this candle's close
                pk = z.peek(b["h"], b["l"])
                vv = z.update(b["h"], b["l"], t_now)
                if pk != (0 if vv is None else (-1 if vv["hi"] else 1)):
                    ok_z = False; first_bad = first_bad or ("peek", ti, unit_kind, k, i, pk, vv)
                ph_full = full["ph"][i]; pl_full = full["pl"][i]
                if full["run"][i] != z.run or ph_full != z.ph or pl_full != z.pl:
                    ok_z = False; first_bad = first_bad or (ti, unit_kind, k, i, full["run"][i], z.run, ph_full, z.ph, pl_full, z.pl)
            key = lambda ps: [(p["i"], p["px"], p["hi"], p["conf"], round(p["lvl"], 12), round(p["thr"], 12)) for p in ps]
            if key(z.piv) != key(full["piv"]):
                ok_z = False; first_bad = first_bad or (ti, unit_kind, k, "piv")
            n_piv += len(z.piv)
    chk("the zigzag bar by bar equals swings.lines: every pivot, the running state after every bar, the last confirmed high and low (6 tapes x 4 thresholds, %d pivots)" % n_piv, ok_z and n_piv > 500, str(first_bad))
    ok_b = True
    for t in tapes[:3]:
        C = [b["c"] for b in t]
        for n, kk in ((20, 2.0), (5, 1.5)):
            bd = Band(n, kk)
            for i in range(len(C)):
                w = [c for c in C[max(0, i - n):i] if c is not None] if i >= n else []
                ref = None
                if len(w) >= 2:
                    m = sum(w) / len(w); sd = (sum((x - m) ** 2 for x in w) / len(w)) ** 0.5
                    ref = (m + kk * sd, m - kk * sd)
                got = bd.value()
                ok_b = ok_b and ((ref is None and got is None) or (ref is not None and got is not None and all(abs(a - b) < 1e-9 for a, b in zip(ref, got))))
                bd.update(C[i])
    chk("the band as known at the previous close equals the mean +- k sd of the n closes before it, at every bar", ok_b)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
