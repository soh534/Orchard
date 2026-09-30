"""THE SWING STRATEGIES ON THE ENGINE (2026-10-01, step 2 of the engine core). The swing turn and the swing
break - long, short or both, with a trailing, fixed, swing or time stop, with re-entry - as a strategy the run loop drives: at each
session's close it reads the candles that closed through the door (nothing else), steps its swing structure (library/stepwise.py),
reads what its orders did from its book, and places the orders for the next session. The matcher fills them; nothing here prices a fill.

  ORDER STYLE (a setting):
    "level"      the default. Every entry rests at its level from the close before: the turn at the swing's confirmation level, the
                 break at the last confirmed high not yet broken (a short: the mirror), a re-entry at its level. The stop is attached
                 and live from the fill.
    "next_open"  a level reached inside a session is bought at the next session's open (a market-on-open placed at that close) - the
                 reading today's chart draws. A deferred entry (a re-entry) is not placed when the close of the session that reached
                 its level turned the swing against the side.
  TRAIL STYLE (a setting; IBKR's by default):
    "intraday"   IBKR's trailing stop, attached to the entry: its line follows the best price since the fill, minute by minute; its
                 distance is the one known when the entry was placed.
    "close"      the study's trail: a stop re-set at every close at the best price since the entry (each session's extreme; on the
                 entry's own session the extreme after an open fill, the close after a fill at a level) times one minus the distance
                 known at that close.

Part 2 speaks the family's core: swbreak | swturn, a side, the swing's unit, a stop and its unit, re-entry. The options (the gates,
after a loss, the memo, sitting out, auto k) and the closes view are refused by name until they are ported.

  run_swing(name, spec, ps, source, ...)  one run per side (both = a long run and a short run, as the chart's fold has them); each
                                          side's fills in the chart's words, its columns per session (the position at the close, the
                                          stop in force, the entry waiting) and the engine's result.

Run: python swing_strategy.py"""
import sys

import matcher as M
import position as _pos
import readers as _rd
import simulate as S
import stepwise as SW

ORDER_STYLES = ("level", "next_open")
TRAIL_STYLES = ("intraday", "close")
OPTIONS = ("trend", "late", "bb", "rng", "sme", "smr", "alb", "sit", "memo")
STOPS = ("trail", "fixed", "swing")
NAMED = ("swing-end", "turn-exit", "event")


def _fill_up(o, lvl):
    return o if o >= lvl else lvl


def _fill_down(o, lvl):
    return o if o <= lvl else lvl


class Swing(S.Strategy):
    """One side of a swing strategy (see the module head). `spec` is the family's name (readers.GRAMMAR), `ps` its params."""

    def __init__(self, name, spec, ps, side=1, order="level", trail="intraday"):
        q = _rd.parse(spec)
        if order not in ORDER_STYLES:
            raise ValueError("the order style is one of %s: %r" % (ORDER_STYLES, order))
        if trail not in TRAIL_STYLES:
            raise ValueError("the trail style is one of %s: %r" % (TRAIL_STYLES, trail))
        if q["basis"] == "cl":
            raise ValueError("the closes view is not on the engine yet (a close-judged exit filled at that close is not an order anyone could place): %r" % spec)
        bad = [t for t in OPTIONS if q[t]]
        if bad:
            raise ValueError("not on the engine yet: %s in %r" % (", ".join(bad), spec))
        k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
        if k == 0:
            raise ValueError("auto k is not on the engine yet: %r" % spec)
        self.name, self.q, self.k = name, q, k
        self.sgn = 1 if side > 0 else -1
        self.order, self.trail = order, trail
        st = q["stop"] or None
        self.stop = st
        self.k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
        self.bars = int(self.k2) if st == "time" else None
        self.re, self.brk = q["re"], q["entry"] == "swbreak"

    # ---- the structure, one closed candle at a time (rebuilt from the door at every run's start)
    def initial_state(self):
        self._feed = None
        self._units = {u: (SW.AtrUnit() if u == "atr" else SW.WiggleUnit()) for u in {self.q["sunit"], self.q["stunit"]} if u in ("atr", "wig")}
        self._zz = SW.ZigZag()
        self._t_prev = None if self.q["sunit"] else self.k / 100.0
        self._khi = self._klo = None                              # the last confirmed high / low: its index in the zigzag's pivots
        self._brokenU = self._brokenD = None                      # the break events' bookkeeping (swings.break_events)
        self._i = -1
        self.cols = {"date": [], "pos": [], "stop": [], "wait": []}
        self.fl = []                                              # the fills in the chart's words: (bar, in | out, price, why)
        return {"inpos": False, "entry_px": None, "entry_i": None, "best": None, "lvl": None, "re_pos": False, "floor": None, "prev_buy": None,
                "rest": None, "lost": False, "pending": None, "placed": None, "wait_next": None, "nf": 0,
                "thr": None, "dist": None, "run": (0, None, None), "leg": 0, "ph": None, "pl": None}

    def _step(self, c):
        self._i += 1
        i = self._i
        o, h, l, cl = c["o"], c["h"], c["l"], c["c"]
        ev = None
        piv = self._zz.piv
        if self.brk and i > 0:                                    # a break: the first touch of a confirmed level not yet broken, as known at the previous close
            ku, kd = self._khi, self._klo
            up = piv[ku]["px"] if ku is not None else None
            dn = piv[kd]["px"] if kd is not None else None
            hitU = ku is not None and ku != self._brokenU and h >= up
            hitD = kd is not None and kd != self._brokenD and l <= dn
            if hitU and hitD:
                if o - dn <= up - o:
                    hitU = False
                else:
                    hitD = False
            if hitU:
                self._brokenU, self._brokenD = ku, None
                ev = (1, _fill_up(o, up))
            elif hitD:
                self._brokenD, self._brokenU = kd, None
                ev = (-1, _fill_down(o, dn))
        v = self._zz.update(h, l, self._t_prev)
        if v is not None:
            if v["hi"]:
                self._khi = len(piv) - 1
            else:
                self._klo = len(piv) - 1
            if not self.brk:
                ev = (-1, _fill_down(o, v["lvl"])) if v["hi"] else (1, _fill_up(o, v["lvl"]))
        uv = {u: x.update(h, l, cl) for u, x in self._units.items()}
        su, tu = self.q["sunit"], self.q["stunit"]
        thr = (uv[su] * self.k if uv[su] is not None else None) if su else self.k / 100.0
        self._t_prev = thr
        dist = None
        if self.stop in ("trail", "fixed"):
            dist = (uv[tu] * self.k2 if uv[tu] is not None else None) if tu in ("atr", "wig") else self.k2 / 100.0
        leg = 0 if not piv else (-1 if piv[-1]["hi"] else 1)
        return {"i": i, "date": c["date"], "o": o, "h": h, "l": l, "c": cl, "ev": ev, "thr": thr, "dist": dist, "run": self._zz.run, "leg": leg, "ph": self._zz.ph, "pl": self._zz.pl}

    # ---- the decision at a close
    def decide(self, door, book, state):
        if self._feed is None:
            self._feed = SW.Feed(door, self.name)
            self._cal = door.calendar()
        new = self._feed.new()
        st = dict(state)
        bar = None
        for c in new:
            bar = self._step(c)
            self._close(st, bar, [f for f in book.fills[st["nf"]:] if f["session"] == bar["date"]], book)
        st["nf"] = len(book.fills)
        if bar is None:
            return S.Decision(state=st)
        if st["inpos"] != (abs(book.pos) > 1e-12):
            raise RuntimeError("%s %s: the strategy's position (%s) is not the book's (%s)" % (self.name, bar["date"], st["inpos"], book.pos))
        place, keep = self._orders(st, bar, book)
        return S.Decision(place=tuple(place), cancel=[od.id for od in book.orders if od.id not in keep], state=st)

    def _close(self, st, bar, fills, book):
        """The session that just closed: its fills, then the close - the trail, the structure, the triggers it reached (next_open)."""
        sgn, i = self.sgn, bar["i"]
        prev = dict(st)
        entry_side = "BUY" if sgn > 0 else "SELL"
        fl_ = lambda v, floor: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
        stop_col = prev["lvl"] if (prev["inpos"] and self.stop in STOPS) else None
        wait_col = prev["wait_next"]
        st["pending"] = None
        entered = None
        entered_open = False
        for f in fills:
            px = f["price"]
            if f["side"] == entry_side:
                pl_ = prev["placed"] or {}
                kind = f["why"]
                self.fl.append((i, "in", px, _pos.FILL_WHY.get(kind, kind)))
                st.update(inpos=True, entry_px=px, entry_i=i, best=px, re_pos=(kind == "re-entry"), floor=(prev["prev_buy"] if kind == "re-entry" else None), rest=None)
                d0 = pl_.get("d0")
                if self.stop in ("trail", "fixed") and d0 is not None:
                    st["lvl"] = fl_(px * (1 - sgn * d0), st["floor"])
                elif self.stop == "swing":
                    st["lvl"] = (pl_.get("swing") or {}).get(kind)
                else:
                    st["lvl"] = None
                if self.stop in STOPS:
                    stop_col = st["lvl"]
                entered, entered_open = px, bool(f["at_open"]) and f["t"] == self._cal.open(f["session"])   # the session's opening print, not a minute's
            else:
                why = f["why"]
                cw = _pos.FILL_WHY.get(why, why)
                self.fl.append((i, "out", px, cw))
                epx = st["entry_px"]
                lost = (px - epx) * sgn <= 0 if epx is not None else True
                st.update(inpos=False, lost=lost, entry_px=None, entry_i=None, best=None, lvl=None)
                if self.re and cw == "stop":
                    st["prev_buy"] = epx if lost else None
                    st["rest"] = max(px, epx) if sgn > 0 else min(px, epx)     # RE-ENTRY at the stricter of the buy price and the stop-out price
                st["re_pos"] = False
                st["floor"] = None
        h, l, c = bar["h"], bar["l"], bar["c"]
        if st["inpos"]:
            ext = h if sgn > 0 else l
            if entered is not None and not entered_open:
                ext = c                                           # a fill at a level: of its session only the close is known to come after it
            if st["best"] is None or ((ext > st["best"]) if sgn > 0 else (ext < st["best"])):
                st["best"] = ext
            if self.stop == "trail" and self.trail == "close" and bar["dist"] is not None:
                st["lvl"] = fl_(st["best"] * (1 - sgn * bar["dist"]), st["floor"])
            elif self.stop == "swing":
                st["lvl"] = fl_(bar["pl"] if sgn > 0 else bar["ph"], st["floor"])
        st.update(thr=bar["thr"], dist=bar["dist"], run=bar["run"], leg=bar["leg"], ph=bar["ph"], pl=bar["pl"])
        own = bar["ev"] is not None and bar["ev"][0] == sgn
        if st["rest"] is not None and (bar["leg"] != sgn or own):
            st["rest"] = None                                     # THE SWING'S DIRECTION: a re-entry rests only while the swing runs with the side; the side's own event takes over
        if self.order == "next_open" and not st["inpos"] and entered is None:
            pend = "entry" if own else None
            if pend is None and prev["rest"] is not None and ((bar["o"] >= prev["rest"] or h >= prev["rest"]) if sgn > 0 else (bar["o"] <= prev["rest"] or l <= prev["rest"])):
                pend = "re-entry"
            if pend is not None and pend != "entry" and bar["leg"] != sgn:
                pend = None                                       # the session that reached the level turned the swing against the side: no order
            if pend is not None:
                st["pending"] = pend
                if pend != "re-entry":
                    st["rest"] = None
        self.cols["date"].append(bar["date"])
        self.cols["pos"].append(sgn if st["inpos"] else 0)
        self.cols["stop"].append(stop_col)
        self.cols["wait"].append(wait_col)

    def _exit_levels(self, st):
        sgn = self.sgn
        d, hiP, loP = st["run"]
        thr = st["thr"]
        end_px = None                                             # the swing's confirmation level against the side, as of this close
        if thr is not None:
            if sgn > 0 and d >= 0 and hiP is not None:
                end_px = hiP * (1 - thr)
            elif sgn < 0 and d <= 0 and loP is not None:
                end_px = loP * (1 + thr)
        kd = self._klo if sgn > 0 else self._khi                  # the break's own exit: the last confirmed level against the side
        return end_px, kd

    def _children(self, st, kind, end_px, ev_lvl, swing_lvl):
        """The exits attached to an entry, the swing's own first (at one price the swing's exit is the one named), then the stop."""
        sgn = self.sgn
        xs = "SELL" if sgn > 0 else "BUY"
        ch = []
        if end_px is not None and (not self.brk or kind == "re-entry") and not (self.order == "level" and kind == "turn"):
            ch.append(M.Child(xs, "STP", level=end_px, why="swing-end" if kind == "re-entry" else "turn-exit"))
        if ev_lvl is not None:
            ch.append(M.Child(xs, "STP", level=ev_lvl, why="event"))
        floor = st["prev_buy"] if kind == "re-entry" else None
        dist = st["dist"]
        if self.stop == "trail" and dist is not None:
            ch.append(M.Child(xs, "TRAIL" if self.trail == "intraday" else "STP", pct=dist, floor=floor, why="trail"))
        elif self.stop == "fixed" and dist is not None:
            ch.append(M.Child(xs, "STP", pct=dist, floor=floor, why="fixed"))
        elif self.stop == "swing" and swing_lvl is not None:
            ch.append(M.Child(xs, "STP", level=swing_lvl, why="swing"))
        return tuple(ch)

    def _orders(self, st, bar, book):
        """The orders resting during the next session, and the live orders kept (IBKR's trail, which carries its own peak)."""
        sgn, i = self.sgn, bar["i"]
        es, xs = ("BUY", "SELL") if sgn > 0 else ("SELL", "BUY")
        end_px, kd = self._exit_levels(st)
        piv = self._zz.piv
        broken_against = self._brokenD if sgn > 0 else self._brokenU
        ev_held = piv[kd]["px"] if (self.brk and kd is not None and kd != broken_against) else None
        out, keep = [], set()
        st["placed"] = None
        st["wait_next"] = None
        if st["inpos"]:
            qty = abs(book.pos)
            live = next((od for od in book.orders if od.kind == "TRAIL" and od.side == xs), None)
            grp = live.oca if live is not None else "x%d" % i       # every exit of the position in one group: the first to fill ends it
            if st["re_pos"] and st["leg"] == -sgn:
                out.append(M.Order(xs, "MOO", None, qty, "swing-end", oca=grp))
            elif end_px is not None and (not self.brk or st["re_pos"]):
                out.append(M.Order(xs, "STP", end_px, qty, "swing-end" if st["re_pos"] else "turn-exit", oca=grp))
            if ev_held is not None:
                out.append(M.Order(xs, "STP", ev_held, qty, "event", oca=grp))
            if self.stop == "trail" and self.trail == "intraday":
                if live is not None:
                    keep.add(live.id)
                    st["lvl"] = live.level
                elif st["dist"] is not None and st["best"] is not None:
                    out.append(M.Order(xs, "TRAIL", None, qty, "trail", oca=grp, pct=st["dist"], peak=st["best"], floor=st["floor"]))   # a trail the entry could not carry (no distance known then)
                    st["lvl"] = M.line(xs, st["dist"], st["floor"], st["best"])
            elif self.stop in STOPS and st["lvl"] is not None:
                out.append(M.Order(xs, "STP", st["lvl"], qty, self.stop, oca=grp))
            if self.stop == "time" and self.bars and st["entry_i"] is not None and (i + 1) - st["entry_i"] >= self.bars:
                out.append(M.Order(xs, "MOC", None, qty, "time", oca=grp))
            return out, keep
        swing_now = st["pl"] if sgn > 0 else st["ph"]
        if self.order == "next_open":
            pend = st["pending"]
            if pend is not None:
                kind = "re-entry" if pend == "re-entry" else "turn"
                out.append(M.Order(es, "MOO", None, 1.0, kind, children=self._children(st, kind, end_px, ev_held if self.brk else None, swing_now)))
                st["placed"] = {"d0": st["dist"], "swing": {kind: swing_now}}
            elif st["rest"] is not None:
                st["wait_next"] = st["rest"]
            return out, keep
        d, hiP, loP = st["run"]
        thr = st["thr"]
        entries = []
        if self.brk:
            ku = self._khi if sgn > 0 else self._klo
            broken_with = self._brokenU if sgn > 0 else self._brokenD
            if ku is not None and ku != broken_with:
                ev_own = piv[kd]["px"] if kd is not None else None  # the break re-arms the level against it: the exit is the last confirmed level, broken before or not
                entries.append(("turn", piv[ku]["px"], ev_own, swing_now))
        elif thr is not None:
            if sgn > 0 and d <= 0 and loP is not None:
                entries.append(("turn", loP * (1 + thr), None, loP))      # the turn confirms the running low: the swing stop sits under it
            elif sgn < 0 and d >= 0 and hiP is not None:
                entries.append(("turn", hiP * (1 - thr), None, hiP))
        if st["rest"] is not None:
            entries.append(("re-entry", st["rest"], ev_held, swing_now))
        for kind, lvl, ev_lvl, sw_lvl in entries:
            out.append(M.Order(es, "STP", lvl, 1.0, kind, oca="e%d" % i if len(entries) > 1 else None, children=self._children(st, kind, end_px, ev_lvl, sw_lvl)))
        if entries:
            st["placed"] = {"d0": st["dist"], "swing": {kind: sw for kind, _l, _e, sw in entries}}
            st["wait_next"] = entries[0][1]
        return out, keep


def run_swing(name, spec, ps, source, cal=None, order="level", trail="intraday", start=None, end=None, unclear="stopped", mode="auto"):
    """The swing strategy over one name, one run per side. Returns [{"side", "result", "fills", "cols"}]."""
    q = _rd.parse(spec)
    sides = (1, -1) if q["side"] == "both" else (-1,) if q["side"] == "short" else (1,)
    out = []
    for sd in sides:
        stg = Swing(name, spec, ps, sd, order, trail)
        res = S.run(stg, name, source, cal, start=start, end=end, mode=mode, unclear=unclear)
        out.append({"side": sd, "result": res, "fills": list(stg.fl), "cols": {k: list(v) for k, v in stg.cols.items()}})
    return out


def _selftest():
    import random
    import swings as _sw
    import timeline as TL
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = TL.Calendar.xnys()
    r9 = lambda x: None if x is None else round(x, 9)

    def one_minute_source(cands):
        return TL.TapeSource({"T": cands}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1}] for c in cands})

    def fold(spec, ps, cands, sd):
        q = _rd.parse(spec)
        Sb = _sw.build(q, ps, cands)
        cl, opens, H, L, Hr, Lr, sw, thr = (Sb[x] for x in ("cl", "opens", "H", "L", "Hr", "Lr", "sw", "thr"))
        brk = q["entry"] == "swbreak"
        raw, rfills = _sw.break_events(sw, cl, opens, H, L) if brk else _sw.turn_events(sw, cl, opens)
        st = q["stop"] or None
        k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
        su = _sw.yardstick(q["stunit"], Hr, Lr, cl) if q["stunit"] in ("atr", "wig") else None
        dist = [(v * k2 if v is not None else None) for v in su] if su is not None else (k2 / 100.0 if q["stunit"] == "pct" else None)
        return _pos.walk(raw, cl, st, dist, sw, int(k2) if st == "time" else None, opens=opens, lows=L, rule_fills=rfills, side=sd, highs=H, gated=set(),
                         reenter=q["re"], real=None, small_leg=None, after_loss=False, events_break=brk, refused=[], memo=False, memo_ref=[], thr=thr)

    def tape(seed, n=700):
        rng = random.Random(seed)
        k0 = cal.index("2019-01-02")
        px, out = 50.0, []
        for d in cal.dates[k0:k0 + n]:
            o = px * (1 + rng.gauss(0, 0.008)); c = o * (1 + rng.gauss(0, 0.02))
            out.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, 0.008))), "l": min(o, c) * (1 - abs(rng.gauss(0, 0.008))), "c": c, "v": 1})
            px = c
        return out

    # 1. THE CHART'S FOLD, REPRODUCED: next_open + the close trail, each day one minute equal to its daily candle
    SPECS = [("swturnwigtrailwigre", [2, 2]), ("swturnatrfixedatrre", [2, 1.5]), ("swturnswingre", [8]), ("swturntime", [6, 8]),
             ("swbreakwigtrailwigre", [2, 2]), ("swturnbothwigtrailwig", [2, 2]), ("swturnshortatrfixedatr", [2, 2]), ("swbreakshortwigswing", [2])]
    n_eq = n_runs = n_fills = n_time = 0
    other = []
    for spec, ps in SPECS:
        for seed in range(4):
            cands = tape(seed)
            for e in run_swing("T", spec, ps, one_minute_source(cands), cal, order="next_open", trail="close"):
                pos, stopA, fl, restA = fold(spec, ps, cands, e["side"])
                a = [(b, d, r9(p), w) for b, d, p, w in fl]
                b_ = [(b, d, r9(p), w) for b, d, p, w in e["fills"]]
                cols_ok = list(pos) == e["cols"]["pos"] and [r9(x) for x in stopA] == [r9(x) for x in e["cols"]["stop"]] and [r9(x) for x in restA] == [r9(x) for x in e["cols"]["wait"]]
                n_runs += 1
                n_fills += len(b_)
                if a == b_ and cols_ok:
                    n_eq += 1
                    continue
                # THE FOLD'S TIME-STOP FAULT: of a market-on-close and a stop reached in the same session it booked the higher price, not the first
                fault = lambda x, y: x[3] == "time" and y[0] == x[0] and y[1] == "out" and y[3] != "time" and y[2] < x[2]
                if spec == "swturntime" and cols_ok and len(a) == len(b_) and all(x == y or fault(x, y) for x, y in zip(a, b_)):
                    n_time += sum(1 for x, y in zip(a, b_) if x != y)
                    n_eq += 1
                else:
                    other.append((spec, seed, e["side"]))
    chk("THE CHART'S FOLD REPRODUCED (next open, the close trail, a day read as one minute): 8 variants x 4 tapes, fills, position, stop and waiting entry per session - equal in %d of %d runs (%d fills); every other difference is the fold's time-stop fault (%d exits: the fold booked the higher close over a stop reached earlier that session)" % (n_eq, n_runs, n_fills, n_time),
        n_eq == n_runs and not other and n_fills > 2000, str(other[:3]))

    # 2. THE LEVEL STYLE BY HAND: a 10 % swing turn, a fixed 5 % stop, re-entry (swturnfixedpctre 10 5)
    D = cal.dates[cal.index("2024-03-04"):cal.index("2024-03-04") + 7]
    C = lambda d, o, h, l, c: {"date": d, "o": o, "h": h, "l": l, "c": c, "v": 1}
    days = [C(D[0], 100, 101, 99, 100), C(D[1], 100, 105, 95, 96), C(D[2], 100, 106, 100, 105), C(D[3], 105, 110, 103, 108),
            C(D[4], 107, 108, 99.1, 100), C(D[5], 101, 106, 100.5, 105.5), C(D[6], 105, 105.2, 104, 104.2)]
    one_row = lambda xs: {("T", x["date"]): [{"t": cal.open(x["date"]), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "v": 1}] for x in xs}
    mins = one_row(days)
    o5 = cal.open(D[5])
    mins[("T", D[5])] = [{"t": o5, "o": 101, "h": 102, "l": 100.5, "c": 101.5, "v": 1}, {"t": o5 + 1, "o": 104.6, "h": 105, "l": 104.55, "c": 104.9, "v": 1},
                         {"t": o5 + 2, "o": 104.9, "h": 106, "l": 104.8, "c": 105.5, "v": 1}]
    rl = run_swing("T", "swturnfixedpctre", [10, 5], TL.TapeSource({"T": days}, mins), cal)[0]
    got = [(b, d, r9(p), w) for b, d, p, w in rl["fills"]]
    want = [(2, "in", 104.5, "entry"), (4, "out", 99.275, "stop"), (5, "in", 104.6, "re-entry"), (6, "out", 104.5, "stop")]
    chk("THE LEVEL STYLE BY HAND: the turn bought at its confirmation level 104.5 (the running low 95 x 1.1); the fixed stop 99.275 sold before the swing end 99.0; the re-entry rests at the stricter of the buy and the sale, 104.5, and fills at 104.6 - the open of the minute that jumped past it; its stop floored at the lost buy 104.5 sells there",
        got == want and rl["cols"]["pos"] == [0, 0, 1, 1, 0, 1, 0] and [r9(x) for x in rl["cols"]["stop"]] == [None, None, 99.275, 99.275, 99.275, 104.5, 104.5]
        and [r9(x) for x in rl["cols"]["wait"]] == [None, None, 104.5, None, None, 104.5, None] and rl["result"].assumed == [], str((got, rl["cols"])))

    # 3. THE TWO TRAILS BY HAND: the same turn with a 5 % trail (swturntrailpct 10 5)
    days3 = days[:3] + [C(D[3], 105, 110, 104, 104.2), C(D[4], 104.3, 104.4, 103, 103.5)]
    m3 = one_row(days3)
    o2, o3 = cal.open(D[2]), cal.open(D[3])
    m3[("T", D[2])] = [{"t": o2, "o": 100, "h": 100.5, "l": 100, "c": 100.4, "v": 1}, {"t": o2 + 1, "o": 100.4, "h": 104.8, "l": 100.3, "c": 104.7, "v": 1},
                       {"t": o2 + 2, "o": 104.7, "h": 106, "l": 104.6, "c": 105, "v": 1}]
    m3[("T", D[3])] = [{"t": o3, "o": 105, "h": 110, "l": 105, "c": 109.5, "v": 1}, {"t": o3 + 1, "o": 109.5, "h": 109.6, "l": 104, "c": 104.2, "v": 1}]
    src3 = TL.TapeSource({"T": days3}, m3)
    ti = run_swing("T", "swturntrailpct", [10, 5], src3, cal, trail="intraday")[0]
    tc = run_swing("T", "swturntrailpct", [10, 5], src3, cal, trail="close")[0]
    fi = [(b, d, r9(p), w) for b, d, p, w in ti["fills"]]
    fc = [(b, d, r9(p), w) for b, d, p, w in tc["fills"]]
    sale_t = [TL.wall(f["t"])[-5:] for f in ti["result"].fills if f["side"] == "SELL"]
    chk("IBKR TRAIL (intraday): bought 104.5; the peak follows the minutes to 110, the line to 104.5; the next minute falls to 104 - sold at 104.5 at 09:31 the day after the buy",
        fi == [(2, "in", 104.5, "entry"), (3, "out", 104.5, "stop")] and sale_t == ["09:31"] and ti["result"].assumed == [], str((fi, sale_t)))
    chk("THE STUDY TRAIL (close): the same buy; the stop re-set at the close to 105 x 0.95 = 99.75 (the close after a fill at a level) holds through that fall; re-set to 110 x 0.95 = 104.5 at the next close, the next day opens through it at 104.3 - sold at that open",
        fc == [(2, "in", 104.5, "entry"), (4, "out", 104.3, "stop")] and [r9(x) for x in tc["cols"]["stop"]] == [None, None, 99.275, 99.75, 104.5], str((fc, tc["cols"]["stop"])))

    # 4. THE DAY WHERE IT PROVES, THE MINUTES ELSEWHERE, and 5. CAUSAL
    agree = n4 = nf4 = 0
    causal = []
    for seed in (3, 4, 5):
        dly, mns = S._tape(cal, "2024-01-02", 140, seed, gaps=True)
        src = TL.TapeSource({"T": dly}, mns)
        for spec, ps, order, trail in (("swturnwigtrailwigre", [1.5, 1.5], "level", "intraday"), ("swturnwigtrailwigre", [1.5, 1.5], "next_open", "close"),
                                       ("swbreakbothwigfixedwigre", [1.5, 1.5], "level", "intraday")):
            a_ = run_swing("T", spec, ps, src, cal, order=order, trail=trail)
            m_ = run_swing("T", spec, ps, src, cal, order=order, trail=trail, mode="minutes")
            k_ = lambda r: [([(f["t"], f["side"], r9(f["price"]), f["why"], f.get("assumed")) for f in x["result"].fills], x["result"].halted) for x in r]
            n4 += 1
            agree += k_(a_) == k_(m_)
            nf4 += sum(len(x["result"].fills) for x in a_)
            if seed == 3:
                for sd in ((1, -1) if "both" in spec else (1,)):
                    n_, c_ = S.causal_run(Swing("T", spec, ps, sd, order, trail), "T", src, cal.close(dly[90]["date"]), cal)
                    causal.append((n_, c_))
    chk("the swing strategies read by the day where it proves and by the minutes elsewhere equal the same runs walked in minutes, fill for fill (%d of %d runs, %d fills)" % (agree, n4, nf4), agree == n4 and nf4 > 50)
    chk("CAUSAL: every run on the full data and on the data cut at a close agree up to the cut (%s fills compared)" % [n_ for n_, _c in causal], all(c_ is None for _n, c_ in causal) and sum(n_ for n_, _c in causal) > 10, str([c_ for _n, c_ in causal if c_]))

    # 6. WHAT IS NOT ON THE ENGINE YET IS REFUSED BY NAME
    refused = []
    for spec, ps in (("swturnclwigtrailwig", [2, 2]), ("swturnwigtrailwigmemo", [2, 2]), ("swturnwigtrailwigalb", [2, 2]), ("swturnwigtrailwig", [0, 2])):
        try:
            Swing("T", spec, ps)
            refused.append(False)
        except ValueError:
            refused.append(True)
    chk("the closes view, the memo, after a loss and auto k are refused by name, never approximated", all(refused))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
