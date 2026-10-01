"""THE SWING STRATEGIES ON THE ENGINE (2026-10-01; step 2 of the engine core, step 3's separable pieces). The swing turn and the swing
break - long, short or both, with a trailing, fixed, swing or time stop, with re-entry, on the highs and lows or on the closes only, at any
candle size - as a strategy the run loop drives: at each decision it reads through the door only what its decision time allows, steps its
swing structure (library/stepwise.py), reads what its orders did from its book, and places the orders the swings want in the forms its
chosen execution gives them (library/execution.py: the entry, the exits, the stop, the unclear minute - part of what the strategy IS).
The matcher fills them; nothing here prices a fill.

  THE DECISION. At each candle's close, or - when the entry or the exits act at the close - a minute before it, on the candle so far.
  A minute before the close the exits are judged against the levels of the structure as of the last close (the zigzag judges a candle
  against the state before it); then the swings are stepped on a COPY with the candle so far as if it had closed (what the strategy knows
  at that minute), the entry judged and the orders placed, and the copy dropped - the real candle steps the structure at the next decision.
  WHAT IS JUDGED. next_open: the candle that closed reached a level (after the entry, when the entry was inside it: the minutes after the
  fill) - bought or sold at the next open. at_close: the candle so far reached it - bought or sold at this close. THE SWINGS ON THE
  CLOSES act only at the next open, entry and exits: the close is their signal, known only after it - a resting
  order would trade prices the close line never shows, and a decision before the close would trade a close not yet printed (the unit
  still measures the real ranges).
  A deferred entry (a re-entry) is not taken when the candle that reached its level turned the swing against the side (
  "if it's determined that it's a downturn, why would you buy it?").

Refused by name until written as step-by-step strategy logic: the options (the gates, after a loss, the memo, sitting out, auto k).

  run_swing(name, spec, ps, source, execution=, res=, ...)  one run per side (both = a long run and a short run); each side's fills in
                                          the chart's words, its columns per candle (the position at the close, the stop in force, the
                                          entry waiting) and the engine's result.

Run: python swing_strategy.py"""
import bisect
import copy as _copy
import sys

import execution as E
import matcher as M
import polygon_minute as _pm
import position as _pos
import readers as _rd
import simulate as S
import stepwise as SW
import timeline as TL

OPTIONS = ("trend", "late", "bb", "rng", "sme", "smr", "alb", "sit", "memo")
STOPS = ("trail", "fixed", "swing")
NAMED = ("swing-end", "turn-exit", "event")
PERIODS = ("1D", "1W", "1M")


def _fill_up(o, lvl):
    return o if o >= lvl else lvl


def _fill_down(o, lvl):
    return o if o <= lvl else lvl


def res_minutes(res):
    """An intraday candle size ('15m') in minutes; None for a session or longer."""
    if isinstance(res, str) and res.endswith("m") and res[:-1].isdigit() and int(res[:-1]) > 0:
        return int(res[:-1])
    return None


class Swing(S.Strategy):
    """One side of a swing strategy (see the module head). `spec` is the family's name (readers.GRAMMAR), `ps` its params, `execution`
    its entry / exits / stop / unclear minute, `res` its candle size ('1D', '1W', '1M' or '<n>m'), `since` the first candle its swings
    read (None: the whole history; an intraday strategy: the run's first day)."""

    def __init__(self, name, spec, ps, side=1, execution=None, res="1D", since=None):
        q = _rd.parse(spec)
        if execution is None:
            raise ValueError("a swing strategy states its entry and exits, and where they apply its trailing stop's form and its unclear minute (execution.Execution): %r" % spec)
        st = q["stop"] or None
        ex = execution.check(trail=st == "trail", end_input=q["basis"] in ("cl", "vw"))
        bad = [t for t in OPTIONS if q[t]]
        if bad:
            raise ValueError("not yet written as step-by-step strategy logic: %s in %r" % (", ".join(bad), spec))
        k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
        if k == 0:
            raise ValueError("auto k is not yet written as step-by-step strategy logic: %r" % spec)
        if res not in PERIODS and res_minutes(res) is None:
            raise ValueError("a candle size is 1D, 1W, 1M or <n>m: %r" % res)
        self.name, self.q, self.k, self.ex, self.res, self.since = name, q, k, ex, res, since
        self.sgn = 1 if side > 0 else -1
        self.stop = st
        self.k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
        self.bars = int(self.k2) if st == "time" else None
        self.re, self.brk, self.basis = q["re"], q["entry"] == "swbreak", q["basis"]
        self.closes = self.basis in ("cl", "vw")                  # the swings read one price per candle, known when it ends: its close, or its VWAP
        self.nmin = res_minutes(res)

    # ---- when it decides
    def _ends(self, cal, date):
        cl = cal.close(date)
        if self.res == "1D":
            return [cl]
        if self.res in ("1W", "1M"):
            return [cl] if cal.period_last(date, self.res) == date else []
        out, t = [], cal.open(date) + self.nmin
        while t < cl:
            out.append(t)
            t += self.nmin
        return out + [cl]

    def times(self, cal, date):
        return [E.decision_time(cal, date, t, self.ex.before_close) for t in self._ends(cal, date)]

    # ---- the structure, one closed candle at a time (rebuilt from the door at every run's start)
    def initial_state(self):
        self._feed = None
        self._cal = None
        self._iday = None
        self._icount = 0
        self._units = {u: (SW.AtrUnit() if u == "atr" else SW.WiggleUnit()) for u in {self.q["sunit"], self.q["stunit"]} if u in ("atr", "wig")}
        self._zz = SW.ZigZag()
        self._t_prev = None if self.q["sunit"] else self.k / 100.0
        self._khi = self._klo = None                              # the last confirmed high / low: its index in the zigzag's pivots
        self._brokenU = self._brokenD = None                      # the break events' bookkeeping (swings.break_events)
        self._i = -1
        self._bars = []                                           # every closed candle: {i, date, t, t_end, last} - where a fill belongs
        self.cols = {"date": [], "t": [], "pos": [], "stop": [], "wait": []}
        self.fl = []                                              # the fills in the chart's words: (bar, in | out, price, why)
        return {"inpos": False, "entry_px": None, "entry_i": None, "entry_t": None, "entry_how": None, "entry_date": None, "best": None, "lvl": None,
                "re_pos": False, "floor": None, "prev_buy": None, "rest": None, "lost": False, "pending": None, "exit_pending": None,
                "placed": None, "wait_next": None, "nf": 0, "thr": None, "dist": None, "run": (0, None, None), "leg": 0, "ph": None, "pl": None,
                "entered_i": None, "entry_lvl": None, "start_lvl": None, "start_rest": None, "exit_levels": []}

    def _structure(self):
        return (self._units, self._zz, self._t_prev, self._khi, self._klo, self._brokenU, self._brokenD, self._i)

    def _set_structure(self, s):
        self._units, self._zz, self._t_prev, self._khi, self._klo, self._brokenU, self._brokenD, self._i = s

    def _step(self, c):
        self._i += 1
        i = self._i
        o, h, l, cl = c["o"], c["h"], c["l"], c["c"]
        rh, rl, rc = h, l, cl                                     # the unit measures the real ranges - the real high, low and close - whatever the swings read
        if self.basis == "vw":
            cl = c["vw"]
        if self.closes:
            o = h = l = cl                                        # one price per candle: the close, or the VWAP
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
        uv = {u: x.update(rh, rl, rc) for u, x in self._units.items()}
        su, tu = self.q["sunit"], self.q["stunit"]
        thr = (uv[su] * self.k if uv[su] is not None else None) if su else self.k / 100.0
        self._t_prev = thr
        dist = None
        if self.stop in ("trail", "fixed"):
            dist = (uv[tu] * self.k2 if uv[tu] is not None else None) if tu in ("atr", "wig") else self.k2 / 100.0
        leg = 0 if not piv else (-1 if piv[-1]["hi"] else 1)
        return {"i": i, "date": c.get("date"), "t": c.get("t"), "t_end": c.get("t_end"), "t_close": c.get("t_close", c.get("t_end")), "o": o, "h": h,
                "l": l, "c": cl, "ev": ev, "thr": thr, "dist": dist, "run": self._zz.run, "leg": leg, "ph": self._zz.ph, "pl": self._zz.pl}

    # ---- reading through the door
    def _today(self, now):
        return self._cal.dates[bisect.bisect_left(self._cal.opens, now) - 1]    # the last session whose open is before now

    def _vwap(self, door, c):
        """A daily, weekly or monthly candle's VWAP: its regular-session minutes, by the one reducer (polygon_minute.bucket_ohlc) - read
        through the door once the candle has closed; its minutes missing = no data, the run stops naming the day."""
        days = self._cal.dates[self._cal.index(c["date"]):self._cal.index(c.get("last", c["date"])) + 1]
        rows = []
        for d in days:
            rows += list(door.candles(self.name, "1m", day=d))
        got = _pm.bucket_ohlc(rows, lambda r: 0)
        if not got or got[0]["vw"] is None:
            raise TL.NoData("%s %s: no regular-session VWAP - no minute with a VWAP and volume" % (self.name, c["date"]))
        return got[0]["vw"]

    def _new_candles(self, door):
        if not self.nmin:
            out = [dict(c, t=self._cal.open(c["date"]), t_end=self._cal.close(c.get("last", c["date"]))) for c in self._feed.new()
                   if self.since is None or c["date"] >= self.since]
            if self.basis == "vw":
                for c in out:
                    c["vw"] = self._vwap(door, c)
            return out
        now, out = door.now(), []
        today = self._today(now)
        if self._iday is None:
            k0 = self._cal.index(self.since) if (self.since and self._cal.has(self.since) and self.since <= today) else self._cal.index(today)
            days = self._cal.dates[k0:self._cal.index(today) + 1]
        else:
            days = [today] if self._iday == today else [self._iday, today]
        for d in days:
            v = door.candles(self.name, self.res, day=d)
            start = self._icount if d == self._iday else 0
            out += [dict(b, date=d) for b in v[start:len(v)]]
            self._iday, self._icount = d, len(v)
        if self.basis == "vw":
            gone = next((b for b in out if b.get("vw") is None), None)
            if gone is not None:
                raise TL.NoData("%s %s: no regular-session VWAP for the candle at %s" % (self.name, gone["date"], TL.wall(gone["t"])))
        return out

    def _minutes(self, door, date, t0, t1):
        """The minutes of `date` in [t0, t1) that have closed - through the door."""
        return [r for r in door.candles(self.name, "1m", day=date) if t0 <= r["t"] < t1]

    def _after_fill(self, door, st, t_end):
        """The prices known to come after the entry's fill, to t_end: the fill minute's close, then every minute after it. (high, low,
        last); the swings on the closes judge the last alone."""
        seq = self._minutes(door, st["entry_date"], st["entry_t"], t_end)
        if not seq:
            raise TL.NoData("%s %s: no minutes after the fill to judge the exits" % (self.name, st["entry_date"]))
        if self.basis == "vw":
            v = _pm.bucket_ohlc(seq, lambda r: 0)[0]["vw"]       # the VWAP of the part after the fill (a buy at the open: the whole candle's)
            return v, v, v
        if self.closes:
            return seq[-1]["c"], seq[-1]["c"], seq[-1]["c"]
        hs = [seq[0]["c"]] + [r["h"] for r in seq[1:]]
        ls = [seq[0]["c"]] + [r["l"] for r in seq[1:]]
        return max(hs), min(ls), seq[-1]["c"]

    def _partial(self, door):
        """The candle so far at a decision a minute before its close: its open, high, low and the last price, from the minutes closed by now."""
        now = door.now()
        today = self._today(now)
        mins = list(door.candles(self.name, "1m", day=today))
        if self.nmin:
            op = self._cal.open(today)
            t0 = op + ((now - op) // self.nmin) * self.nmin
            rows = [r for r in mins if r["t"] >= t0]
            t_close = min(t0 + self.nmin, self._cal.close(today))
        else:
            rows = mins
            t0 = self._cal.open(today)
            t_close = self._cal.close(today)
        if not rows:
            raise TL.NoData("%s %s: no prices yet in the candle at its decision" % (self.name, TL.wall(now)))
        o, h, l, c = rows[0]["o"], max(r["h"] for r in rows), min(r["l"] for r in rows), rows[-1]["c"]
        if self.res in ("1W", "1M"):
            prior = [d for d in door.candles(self.name, "1D") if TL._period(d["date"], self.res) == TL._period(today, self.res) and d["date"] < today]
            if prior:
                o, h, l = prior[0]["o"], max([h] + [d["h"] for d in prior]), min([l] + [d["l"] for d in prior])
                t0 = self._cal.open(prior[0]["date"])
        return {"date": today, "t": t0, "t_end": now, "t_close": t_close, "o": o, "h": h, "l": l, "c": c}

    # ---- the decision
    def decide(self, door, book, state):
        if self._cal is None:
            self._cal = door.calendar()
            if not self.nmin:
                self._feed = SW.Feed(door, self.name, self.res)
        st = dict(state)
        fills = book.fills[st["nf"]:]
        st["nf"] = len(book.fills)
        k = 0
        bar = None
        for c in self._new_candles(door):
            bar = self._step(c)
            self._bars.append({"i": bar["i"], "date": bar["date"], "t": c["t"], "t_end": c["t_end"], "last": c.get("last")})
            while k < len(fills) and self._in(fills[k], self._bars[-1]):
                self._fill(st, fills[k], bar["i"])
                k += 1
            self._on_close(st, bar, door)
        cur = self._i + 1                                         # the candle not closed yet: fills before a decision a minute before its close
        for f in fills[k:]:
            self._fill(st, f, cur)
        if bar is None and not self.ex.before_close:
            return S.Decision(state=st)
        if st["inpos"] != (abs(book.pos) > 1e-12):
            raise RuntimeError("%s %s: the strategy's position (%s) is not the book's (%s)" % (self.name, TL.wall(door.now()), st["inpos"], book.pos))
        if self.ex.before_close:
            pc = self._partial(door)
            st["exit_levels"] = self._levels(st) if st["inpos"] else []    # in force today: the structure as of the last close, the stop as last set
            saved = _copy.deepcopy(self._structure())
            pbar = self._step(pc)
            self._judge_now(st, pbar, door)
            place, keep = self._orders(st, pbar, book)
            self._set_structure(saved)
        else:
            place, keep = self._orders(st, bar, book)
        st["start_lvl"] = st["lvl"] if (st["inpos"] and self.stop in STOPS) else None
        st["start_rest"] = st["rest"]
        return S.Decision(place=tuple(place), cancel=[od.id for od in book.orders if od.id not in keep], state=st)

    def _in(self, f, b):
        if self.nmin:
            return b["t"] <= f["t"] < b["t_end"] or (f["t"] == b["t_end"] and b["t_end"] == self._cal.close(b["date"]))
        return b["date"] <= f["session"] <= (b["last"] or b["date"])

    def _fill(self, st, f, i):
        """One fill, in time order: an entry or an exit, as the strategy books it; `i` = the candle it belongs to."""
        sgn = self.sgn
        px = f["price"]
        fl_ = lambda v, floor: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
        if f["side"] == ("BUY" if sgn > 0 else "SELL"):
            pl_ = st["placed"] or {}
            kind = f["why"]
            self.fl.append((i, "in", px, _pos.FILL_WHY.get(kind, kind)))
            t_open = None if self.nmin else self._cal.open(f["session"])
            how = "close" if f["res"] == "close" else ("open" if (f["at_open"] and (self.nmin or f["t"] == t_open)) else "level")
            st.update(inpos=True, entry_px=px, entry_i=i, entry_t=f["t"], entry_how=how, entry_date=f["session"], best=px, re_pos=(kind == "re-entry"),
                      floor=(st["prev_buy"] if kind == "re-entry" else None), rest=None, entered_i=i, exit_pending=None)
            d0 = pl_.get("d0")
            if self.stop in ("trail", "fixed") and d0 is not None:
                st["lvl"] = fl_(px * (1 - sgn * d0), st["floor"])
            elif self.stop == "swing":
                st["lvl"] = (pl_.get("swing") or {}).get(kind)
            else:
                st["lvl"] = None
            st["entry_lvl"] = (i, st["lvl"] if self.stop in STOPS else None)
            xs = (pl_.get("exits") or {}).get(kind) or []         # the exits the entry carries when they are judged, not resting: their levels from the fill
            st["exit_levels"] = [(w, lv) for w, lv in xs if lv is not None] + ([(self.stop, st["lvl"])] if (self.stop in STOPS and st["lvl"] is not None) else [])
        else:
            why = f["why"]
            cw = _pos.FILL_WHY.get(why, why)
            self.fl.append((i, "out", px, cw))
            epx = st["entry_px"]
            lost = (px - epx) * sgn <= 0 if epx is not None else True
            st.update(inpos=False, lost=lost, entry_px=None, entry_i=None, entry_t=None, entry_how=None, entry_date=None, best=None, lvl=None,
                      exit_pending=None, exit_levels=[])
            if self.re and cw == "stop":
                st["prev_buy"] = epx if lost else None
                st["rest"] = max(px, epx) if sgn > 0 else min(px, epx)     # RE-ENTRY at the stricter of the buy price and the stop-out price
            st["re_pos"] = False
            st["floor"] = None

    def _post_entry(self, st, bar, door, t_end):
        """The part of this candle known to come after the entry: all of it after an open fill, nothing after a close fill, the minutes
        after the fill after a fill at a level. (high, low, last) or None."""
        if st["entry_i"] != bar["i"] or st["entry_how"] == "open":
            return (bar["h"], bar["l"], bar["c"])
        if st["entry_how"] == "close":
            return None
        return self._after_fill(door, st, t_end)

    def _reached(self, st, part):
        """The exit levels in force that this part of a candle reached, in the order they would fill at one price: the swing's own first."""
        if part is None:
            return None
        h, l, c = part
        hit = [(w, lv) for w, lv in st["exit_levels"] if (l <= lv if self.sgn > 0 else h >= lv)]
        if not hit:
            return None
        named = [x for x in hit if x[0] in NAMED]
        return (named or hit)[0][0]

    def _on_close(self, st, bar, door):
        """A candle that closed: the trail's best and level, the swing stop, the structure; the next-open judgements; the chart's columns."""
        sgn, i = self.sgn, bar["i"]
        fl_ = lambda v, floor: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
        el = st["entry_lvl"]
        stop_col = el[1] if (el and el[0] == i) else st["start_lvl"]
        wait_col = st["wait_next"]
        h, l, c = bar["h"], bar["l"], bar["c"]
        if st["inpos"]:
            ext = h if sgn > 0 else l
            if st["entry_i"] == i and st["entry_how"] == "level":
                ext = c                                           # a fill at a level: of its candle only the close is known to come after it
            elif st["entry_i"] == i and st["entry_how"] == "close":
                ext = st["entry_px"]
            if st["best"] is None or ((ext > st["best"]) if sgn > 0 else (ext < st["best"])):
                st["best"] = ext
            if self.stop == "trail" and self.ex.stop == "replaced" and bar["dist"] is not None:
                st["lvl"] = fl_(st["best"] * (1 - sgn * bar["dist"]), st["floor"])
            elif self.stop == "swing":
                st["lvl"] = fl_(bar["pl"] if sgn > 0 else bar["ph"], st["floor"])
        st.update(thr=bar["thr"], dist=bar["dist"], run=bar["run"], leg=bar["leg"], ph=bar["ph"], pl=bar["pl"])
        own = bar["ev"] is not None and bar["ev"][0] == sgn
        if st["rest"] is not None and (bar["leg"] != sgn or own):
            st["rest"] = None                                     # THE SWING'S DIRECTION: a re-entry rests only while the swing runs with the side; the side's own event takes over
        st["pending"] = None
        if self.ex.entry == "next_open" and not st["inpos"] and st["entered_i"] != i:
            pend = "entry" if own else None
            r0 = st["start_rest"]
            if pend is None and r0 is not None and ((bar["o"] >= r0 or h >= r0) if sgn > 0 else (bar["o"] <= r0 or l <= r0)):
                pend = "re-entry"
            if pend is not None and pend != "entry" and bar["leg"] != sgn:
                pend = None                                       # the candle that reached the level turned the swing against the side: no order
            if pend is not None:
                st["pending"] = pend
                if pend != "re-entry":
                    st["rest"] = None
        if self.ex.exit == "next_open" and st["inpos"]:
            why = self._reached(st, self._post_entry(st, bar, door, bar["t_end"]))
            if why is None and self.stop == "time" and self.bars and (i + 1) - st["entry_i"] >= self.bars:
                why = "time"
            st["exit_pending"] = why
        self.cols["date"].append(bar["date"])
        self.cols["t"].append(bar["t"])
        self.cols["pos"].append(sgn if st["inpos"] else 0)
        self.cols["stop"].append(stop_col)
        self.cols["wait"].append(wait_col)

    def _judge_now(self, st, pbar, door):
        """A decision a minute before the close, on the candle so far (pbar, stepped on a copy): the exits at the close judged against
        the levels in force, then the trail's best from what the candle has shown, then the entry at the close."""
        sgn, i = self.sgn, pbar["i"]
        fl_ = lambda v, floor: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
        part = self._post_entry(st, pbar, door, pbar["t_end"]) if st["inpos"] else None
        st["exit_pending"] = None
        if st["inpos"] and self.ex.exit == "at_close":
            why = self._reached(st, part)
            if why is None and self.stop == "time" and self.bars and (i + 1) - st["entry_i"] >= self.bars:
                why = "time"
            st["exit_pending"] = why
        if st["inpos"] and part is not None:
            ext = part[0] if sgn > 0 else part[1]
            if st["best"] is None or ((ext > st["best"]) if sgn > 0 else (ext < st["best"])):
                st["best"] = ext
        st.update(thr=pbar["thr"], dist=pbar["dist"], run=pbar["run"], leg=pbar["leg"], ph=pbar["ph"], pl=pbar["pl"])
        if st["inpos"]:
            if self.stop == "trail" and self.ex.stop == "replaced" and pbar["dist"] is not None:
                st["lvl"] = fl_(st["best"] * (1 - sgn * pbar["dist"]), st["floor"])
            elif self.stop == "swing":
                st["lvl"] = fl_(pbar["pl"] if sgn > 0 else pbar["ph"], st["floor"])
        own = pbar["ev"] is not None and pbar["ev"][0] == sgn
        st["pending"] = None
        if self.ex.entry == "at_close" and not st["inpos"] and st["entered_i"] != i:
            pend = "entry" if own else None
            r0 = st["rest"]
            if pend is None and r0 is not None and ((pbar["o"] >= r0 or pbar["h"] >= r0) if sgn > 0 else (pbar["o"] <= r0 or pbar["l"] <= r0)):
                pend = "re-entry"
            if pend is not None and pend != "entry" and pbar["leg"] != sgn:
                pend = None
            st["pending"] = pend

    # ---- the orders
    def _exit_levels(self, st):
        sgn = self.sgn
        d, hiP, loP = st["run"]
        thr = st["thr"]
        end_px = None                                             # the swing's confirmation level against the side, as of this decision
        if thr is not None:
            if sgn > 0 and d >= 0 and hiP is not None:
                end_px = hiP * (1 - thr)
            elif sgn < 0 and d <= 0 and loP is not None:
                end_px = loP * (1 + thr)
        kd = self._klo if sgn > 0 else self._khi                  # the break's own exit: the last confirmed level against the side
        return end_px, kd

    def _levels(self, st):
        """The exits of a held position as levels, from the structure as it stands and the stop as last set: the swing's own end, the
        break's event, the stop - the order they fill in at one price."""
        sgn = self.sgn
        end_px, kd = self._exit_levels(st)
        piv = self._zz.piv
        broken_against = self._brokenD if sgn > 0 else self._brokenU
        ev_held = piv[kd]["px"] if (self.brk and kd is not None and kd != broken_against) else None
        out = []
        if end_px is not None and (not self.brk or st["re_pos"]) and not (st["re_pos"] and st["leg"] == -sgn):
            out.append(("swing-end" if st["re_pos"] else "turn-exit", end_px))
        if ev_held is not None:
            out.append(("event", ev_held))
        if self.stop in STOPS and st["lvl"] is not None:
            out.append((self.stop, st["lvl"]))
        return out

    def _named_exits(self, kind, end_px, ev_lvl):
        """The swing's own exits an entry of this kind carries: (why, level). A turn bought at its level or at the close cannot see its
        swing end on the candle that confirmed it; bought at the next open it can."""
        out = []
        if end_px is not None and (not self.brk or kind == "re-entry") and not (self.ex.entry != "next_open" and kind == "turn"):
            out.append(("swing-end" if kind == "re-entry" else "turn-exit", end_px))
        if ev_lvl is not None:
            out.append(("event", ev_lvl))
        return out

    def _children(self, st, kind, end_px, ev_lvl, swing_lvl):
        """The exits attached to an entry when the exits rest, the swing's own first (at one price the swing's exit is the one named),
        then the stop."""
        if self.ex.exit != "resting":
            return ()
        sgn = self.sgn
        xs = "SELL" if sgn > 0 else "BUY"
        ch = [M.Child(xs, "STP", level=lv, why=w) for w, lv in self._named_exits(kind, end_px, ev_lvl)]
        floor = st["prev_buy"] if kind == "re-entry" else None
        dist = st["dist"]
        if self.stop == "trail" and dist is not None:
            ch.append(M.Child(xs, "TRAIL" if self.ex.stop == "trailing" else "STP", pct=dist, floor=floor, why="trail"))
        elif self.stop == "fixed" and dist is not None:
            ch.append(M.Child(xs, "STP", pct=dist, floor=floor, why="fixed"))
        elif self.stop == "swing" and swing_lvl is not None:
            ch.append(M.Child(xs, "STP", level=swing_lvl, why="swing"))
        return tuple(ch)

    def _orders(self, st, bar, book):
        """The orders for what comes after this decision, and the live orders kept (IBKR's trail, which carries its own peak)."""
        sgn, i = self.sgn, bar["i"]
        es, xs = ("BUY", "SELL") if sgn > 0 else ("SELL", "BUY")
        ends_session = self.nmin is None or bar["t_close"] == self._cal.close(bar["date"])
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
            if self.stop == "trail" and self.ex.stop == "trailing" and live is not None:
                st["lvl"] = live.level
            levels = self._levels(st)
            if not self.ex.before_close:
                st["exit_levels"] = levels                        # what the next candle is judged against when the exits are judged at its close
            if self.ex.exit == "resting":
                if st["re_pos"] and st["leg"] == -sgn:
                    out.append(M.Order(xs, "MOO", None, qty, "swing-end", oca=grp))
                for w, lv in levels:
                    if w == "trail" and self.ex.stop == "trailing":
                        continue
                    out.append(M.Order(xs, "STP", lv, qty, w, oca=grp))
                if self.stop == "trail" and self.ex.stop == "trailing" and live is not None:
                    keep.add(live.id)
                elif self.stop == "trail" and self.ex.stop == "trailing" and st["dist"] is not None and st["best"] is not None:
                    out.append(M.Order(xs, "TRAIL", None, qty, "trail", oca=grp, pct=st["dist"], peak=st["best"], floor=st["floor"]))   # a trail the entry could not carry (no distance known then)
                    st["lvl"] = M.line(xs, st["dist"], st["floor"], st["best"])
                if self.stop == "time" and self.bars and st["entry_i"] is not None and (i + 1) - st["entry_i"] >= self.bars:
                    out.append(M.Order(xs, "MOC", None, qty, "time", oca=grp))
            elif st["exit_pending"] is not None:
                out.append(E.act(self.ex.exit, xs, qty, st["exit_pending"], reached=True, ends_session=ends_session, oca=grp))
            return out, keep
        swing_now = st["pl"] if sgn > 0 else st["ph"]
        if self.ex.entry in ("next_open", "at_close"):
            pend = st["pending"]
            if pend is not None:
                kind = "re-entry" if pend == "re-entry" else "turn"
                ev_lvl = ev_held if self.brk else None
                out.append(E.act(self.ex.entry, es, 1.0, kind, reached=True, ends_session=ends_session, children=self._children(st, kind, end_px, ev_lvl, swing_now)))
                st["placed"] = {"d0": st["dist"], "swing": {kind: swing_now}, "exits": {kind: self._named_exits(kind, end_px, ev_lvl)}}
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
            st["placed"] = {"d0": st["dist"], "swing": {kind: sw for kind, _l, _e, sw in entries},
                            "exits": {kind: self._named_exits(kind, end_px, ev_l) for kind, _l, ev_l, _s in entries}}
            st["wait_next"] = entries[0][1]
        return out, keep


def run_swing(name, spec, ps, source, cal=None, execution=None, res="1D", start=None, end=None, mode="auto", since=None):
    """The swing strategy over one name, one run per side, its unclear minutes as the strategy states them. Returns [{"side", "result",
    "fills", "cols"}]."""
    q = _rd.parse(spec)
    sides = (1, -1) if q["side"] == "both" else (-1,) if q["side"] == "short" else (1,)
    out = []
    for sd in sides:
        stg = Swing(name, spec, ps, sd, execution, res, since)
        res_ = S.run(stg, name, source, cal, start=start, end=end, mode=mode, unclear=stg.ex.matcher_unclear)
        out.append({"side": sd, "result": res_, "fills": list(stg.fl), "cols": {k: list(v) for k, v in stg.cols.items()}, "strategy": stg})
    return out


def _selftest():
    import random
    import swings as _sw
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = TL.Calendar.xnys()
    r9 = lambda x: None if x is None else round(x, 9)
    trails = lambda spec: _rd.parse(spec)["stop"] == "trail"
    X = lambda spec, e, x, s="replaced", u="hit": E.Execution(e, x, s if trails(spec) else None, u if E.unclear_possible(e, x, s if trails(spec) else None) else None)
    CHART = lambda spec: X(spec, "next_open", "resting")         # the chart's reading today: next-open buy, exits resting, the stop replaced at each close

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

    # 1. THE CHART'S FOLD, REPRODUCED: the chart's reading, each day one minute equal to its daily candle
    SPECS = [("swturnwigtrailwigre", [2, 2]), ("swturnatrfixedatrre", [2, 1.5]), ("swturnswingre", [8]), ("swturntime", [6, 8]),
             ("swbreakwigtrailwigre", [2, 2]), ("swturnbothwigtrailwig", [2, 2]), ("swturnshortatrfixedatr", [2, 2]), ("swbreakshortwigswing", [2])]
    n_eq = n_runs = n_fills = n_time = 0
    other = []
    for spec, ps in SPECS:
        for seed in range(4):
            cands = tape(seed)
            for e in run_swing("T", spec, ps, one_minute_source(cands), cal, execution=CHART(spec)):
                pos, stopA, fl, restA = fold(spec, ps, cands, e["side"])
                a = [(b, d, r9(p), w) for b, d, p, w in fl]
                b_ = [(b, d, r9(p), w) for b, d, p, w in e["fills"]]
                cols_ok = list(pos) == e["cols"]["pos"] and [r9(x) for x in stopA] == [r9(x) for x in e["cols"]["stop"]] and [r9(x) for x in restA] == [r9(x) for x in e["cols"]["wait"]]
                n_runs += 1
                n_fills += len(b_)
                if a == b_ and cols_ok:
                    n_eq += 1
                    continue
                fault = lambda x, y: x[3] == "time" and y[0] == x[0] and y[1] == "out" and y[3] != "time" and y[2] < x[2]
                if spec == "swturntime" and cols_ok and len(a) == len(b_) and all(x == y or fault(x, y) for x, y in zip(a, b_)):
                    n_time += sum(1 for x, y in zip(a, b_) if x != y)
                    n_eq += 1
                else:
                    other.append((spec, seed, e["side"]))
    chk("THE CHART'S FOLD REPRODUCED (next-open buy, exits resting, the stop replaced at each close; a day read as one minute): 8 variants x 4 tapes, fills, position, stop and waiting entry per session - equal in %d of %d runs (%d fills); every other difference is the fold's time-stop fault (%d exits)" % (n_eq, n_runs, n_fills, n_time),
        n_eq == n_runs and not other and n_fills > 2000, str(other[:3]))

    # 2. RESTING BUYS BY HAND: a 10 % swing turn, a fixed 5 % stop, re-entry (swturnfixedpctre 10 5)
    D = cal.dates[cal.index("2024-03-04"):cal.index("2024-03-04") + 8]
    C = lambda d, o, h, l, c: {"date": d, "o": o, "h": h, "l": l, "c": c, "v": 1}
    days = [C(D[0], 100, 101, 99, 100), C(D[1], 100, 105, 95, 96), C(D[2], 100, 106, 100, 105), C(D[3], 105, 110, 103, 108),
            C(D[4], 107, 108, 99.1, 100), C(D[5], 101, 106, 100.5, 105.5), C(D[6], 105, 105.2, 104, 104.2)]
    one_row = lambda xs: {("T", x["date"]): [{"t": cal.open(x["date"]), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "v": 1}] for x in xs}
    mins = one_row(days)
    o5 = cal.open(D[5])
    mins[("T", D[5])] = [{"t": o5, "o": 101, "h": 102, "l": 100.5, "c": 101.5, "v": 1}, {"t": o5 + 1, "o": 104.6, "h": 105, "l": 104.55, "c": 104.9, "v": 1},
                         {"t": o5 + 2, "o": 104.9, "h": 106, "l": 104.8, "c": 105.5, "v": 1}]
    rl = run_swing("T", "swturnfixedpctre", [10, 5], TL.TapeSource({"T": days}, mins), cal, execution=X("swturnfixedpctre", "resting", "resting"))[0]
    got = [(b, d, r9(p), w) for b, d, p, w in rl["fills"]]
    want = [(2, "in", 104.5, "entry"), (4, "out", 99.275, "stop"), (5, "in", 104.6, "re-entry"), (6, "out", 104.5, "stop")]
    chk("RESTING BUYS BY HAND: the turn bought at its confirmation level 104.5; the fixed stop 99.275 sold before the swing end 99.0; the re-entry rests at 104.5 and fills at 104.6, the open of the minute that jumped past it; its stop floored at the lost buy sells at 104.5",
        got == want and rl["cols"]["pos"] == [0, 0, 1, 1, 0, 1, 0] and [r9(x) for x in rl["cols"]["stop"]] == [None, None, 99.275, 99.275, 99.275, 104.5, 104.5]
        and [r9(x) for x in rl["cols"]["wait"]] == [None, None, 104.5, None, None, 104.5, None] and rl["result"].assumed == [], str((got, rl["cols"])))

    # 3. THE TWO STOPS BY HAND: the same turn with a 5 % trail (swturntrailpct 10 5)
    days3 = days[:3] + [C(D[3], 105, 110, 104, 104.2), C(D[4], 104.3, 104.4, 103, 103.5)]
    m3 = one_row(days3)
    o2, o3 = cal.open(D[2]), cal.open(D[3])
    m3[("T", D[2])] = [{"t": o2, "o": 100, "h": 100.5, "l": 100, "c": 100.4, "v": 1}, {"t": o2 + 1, "o": 100.4, "h": 104.8, "l": 100.3, "c": 104.7, "v": 1},
                       {"t": o2 + 2, "o": 104.7, "h": 106, "l": 104.6, "c": 105, "v": 1}]
    m3[("T", D[3])] = [{"t": o3, "o": 105, "h": 110, "l": 105, "c": 109.5, "v": 1}, {"t": o3 + 1, "o": 109.5, "h": 109.6, "l": 104, "c": 104.2, "v": 1}]
    src3 = TL.TapeSource({"T": days3}, m3)
    ti = run_swing("T", "swturntrailpct", [10, 5], src3, cal, execution=X("swturntrailpct", "resting", "resting", "trailing"))[0]
    tc = run_swing("T", "swturntrailpct", [10, 5], src3, cal, execution=X("swturntrailpct", "resting", "resting", "replaced"))[0]
    fi = [(b, d, r9(p), w) for b, d, p, w in ti["fills"]]
    fc = [(b, d, r9(p), w) for b, d, p, w in tc["fills"]]
    sale_t = [TL.wall(f["t"])[-5:] for f in ti["result"].fills if f["side"] == "SELL"]
    chk("IBKR TRAILING STOP: bought 104.5; the peak follows the minutes to 110, the line to 104.5; the next minute falls to 104 - sold at 104.5 at 09:31 the day after the buy",
        fi == [(2, "in", 104.5, "entry"), (3, "out", 104.5, "stop")] and sale_t == ["09:31"] and ti["result"].assumed == [], str((fi, sale_t)))
    chk("THE STOP REPLACED AT EACH CLOSE: the same buy; replaced at the close at 105 x 0.95 = 99.75 (the close after a fill at a level), it holds through that fall; replaced at 110 x 0.95 = 104.5 at the next close, the next day opens through it at 104.3 - sold at that open",
        fc == [(2, "in", 104.5, "entry"), (4, "out", 104.3, "stop")] and [r9(x) for x in tc["cols"]["stop"]] == [None, None, 99.275, 99.75, 104.5], str((fc, tc["cols"]["stop"])))

    # 4. EXITS JUDGED AT THE CLOSE, SOLD AT THE NEXT OPEN (swturnfixedpct 10 5, resting buy): the fixed stop 99.275 touched on D4 (low 99.1) - sold at D5's open 101
    ro = run_swing("T", "swturnfixedpct", [10, 5], TL.TapeSource({"T": days}, mins), cal, execution=X("swturnfixedpct", "resting", "next_open"))[0]
    go = [(b, d, r9(p), w) for b, d, p, w in ro["fills"]]
    chk("EXITS AT THE NEXT OPEN BY HAND: bought 104.5 at its level; the buy minute's close 105 after the fill stays above the stop; D4's low 99.1 reaches the stop 99.275 - judged at D4's close, sold at D5's open 101; nothing rests but the buy",
        go == [(2, "in", 104.5, "entry"), (5, "out", 101.0, "stop")], str(go))

    # 5. THE CLOSE LINE, DECIDED AT 15:49 (swturnclfixedpct 10 5, buy and exits at the close): the swings read closes; each day a price at 15:48 and a different close
    closes_d = [(100, 100, 100), (99, 95, 95), (96, 104.4, 104.4), (104, 105, 105.2), (105.5, 108, 108.5), (107, 99.5, 99.2), (99, 99.3, 99.5)]
    days5, mins5 = [], {}
    for d, (o_, p1548, c_) in zip(D, closes_d):
        days5.append(C(d, o_, max(o_, p1548, c_), min(o_, p1548, c_), c_))
        op_ = cal.open(d)
        mins5[("T", d)] = [{"t": op_, "o": o_, "h": o_, "l": o_, "c": o_, "v": 1}, {"t": op_ + 378, "o": p1548, "h": p1548, "l": p1548, "c": p1548, "v": 1}]
    rc = run_swing("T", "swturnfixedpct", [10, 5], TL.TapeSource({"T": days5}, mins5), cal, execution=X("swturnfixedpct", "at_close", "at_close"))[0]
    gc = [(b, d, r9(p), w) for b, d, p, w in rc["fills"]]
    fk = [(f["session"], f["side"], f["res"], TL.wall(f["t"])[-5:]) for f in rc["result"].fills]
    chk("15:49 BY HAND (the highs and lows so far): D2's high 104.4 is short of the turn level 104.5; D3's high by 15:48, 105, turns it - bought at D3's closing auction 105.2; the fixed stop from that fill 99.94; D5's 15:48 price 99.5 is under it - sold at D5's close 99.2; both orders sent at 15:49, both filled at 16:00",
        gc == [(3, "in", 105.2, "entry"), (5, "out", 99.2, "stop")] and fk == [(D[3], "BUY", "close", "16:00"), (D[5], "SELL", "close", "16:00")], str((gc, fk)))

    # 6. ANY CANDLE SIZE: the swings on 60-minute candles and on weekly candles are the whole-series zigzag over the same candles
    dly, mns = S._tape(cal, "2024-01-02", 6, 11, gaps=True)
    src6 = TL.TapeSource({"T": dly}, mns)
    stg = Swing("T", "swturnfixedpct", [0.8, 0.5], 1, X("swturnfixedpct", "resting", "resting"), "60m", since=dly[0]["date"])
    r60 = S.run(stg, "T", src6, cal)
    H60, L60 = [], []
    for d_ in dly:
        op_, cl_ = cal.open(d_["date"]), cal.close(d_["date"])
        blocks = {}
        for r_ in mns[("T", d_["date"])]:
            kk = (r_["t"] - op_) // 60
            b_ = blocks.setdefault(kk, [r_["h"], r_["l"]])
            b_[0], b_[1] = max(b_[0], r_["h"]), min(b_[1], r_["l"])
        for kk in sorted(blocks):
            H60.append(blocks[kk][0]); L60.append(blocks[kk][1])
    want60 = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines(H60, L60, 0.008)["piv"]]
    got60 = [(p["i"], p["conf"], r9(p["px"])) for p in stg._zz.piv]
    ends = stg.times(cal, dly[1]["date"])
    chk("60-MINUTE CANDLES: the strategy decides at each candle's end (7 a session, the last at the close); its swings over 6 sessions equal the whole-series zigzag on the same candles (%d pivots); %d fills, none halted" % (len(got60), len(r60.fills)),
        len(ends) == 7 and TL.wall(ends[0])[-5:] == "10:30" and TL.wall(ends[-1])[-5:] == "16:00" and got60 == want60 and len(got60) > 5 and r60.halted is None and len(H60) == len(stg.cols["pos"]), str((got60[:4], want60[:4])))
    n6, c6 = S.causal_run(Swing("T", "swturnfixedpct", [0.8, 0.5], 1, X("swturnfixedpct", "resting", "resting"), "60m", since=dly[0]["date"]), "T", src6, cal.open(dly[3]["date"]) + 180, cal)
    chk("60-MINUTE CANDLES, CAUSAL: the run on the full data and on the data cut at 12:30 of the fourth session agree up to the cut (%d fills)" % n6, c6 is None and n6 > 0, str(c6))
    dlyw, mnsw = S._tape(cal, "2024-01-02", 70, 12, gaps=True)
    srcw = TL.TapeSource({"T": dlyw}, mnsw)
    stw = Swing("T", "swturnfixedpct", [4, 3], 1, X("swturnfixedpct", "next_open", "resting"), "1W")
    rw = S.run(stw, "T", srcw, cal)
    weeks = []
    for d_ in dlyw:
        p_ = TL._period(d_["date"], "1W")
        if weeks and weeks[-1][0] == p_:
            weeks[-1][1] = max(weeks[-1][1], d_["h"]); weeks[-1][2] = min(weeks[-1][2], d_["l"])
        else:
            weeks.append([p_, d_["h"], d_["l"]])
    if cal.period_last(dlyw[-1]["date"], "1W") != dlyw[-1]["date"]:
        weeks = weeks[:-1]                                        # a week not closed by the tape's end is not a candle yet
    wantw = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines([w[1] for w in weeks], [w[2] for w in weeks], 0.04)["piv"]]
    gotw = [(p["i"], p["conf"], r9(p["px"])) for p in stw._zz.piv]
    chk("WEEKLY CANDLES: the swings over 14 weeks equal the whole-series zigzag on the weekly candles (%d pivots); one column per week; %d fills, none halted" % (len(gotw), len(rw.fills)),
        gotw == wantw and len(gotw) >= 3 and len(stw.cols["pos"]) == len(weeks) and rw.halted is None, str((gotw, wantw)))

    # 7. THE CLOSE LINE WITH RESTING BUYS: its swings are the zigzag on the closes
    dlyc, mnsc = S._tape(cal, "2024-01-02", 120, 13, gaps=True)
    srcc = TL.TapeSource({"T": dlyc}, mnsc)
    stc = Swing("T", "swturnclfixedpct", [3, 2], 1, X("swturnclfixedpct", "next_open", "next_open"))
    rcl = S.run(stc, "T", srcc, cal)
    clc = [d_["c"] for d_ in dlyc]
    wantc = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines(clc, clc, 0.03)["piv"]]
    gotc = [(p["i"], p["conf"], r9(p["px"])) for p in stc._zz.piv]
    by_ = {d_["date"]: d_ for d_ in dlyc}
    inside = all(by_[f["session"]]["l"] - 1e-9 <= f["price"] <= by_[f["session"]]["h"] + 1e-9 for f in rcl.fills)
    at_open = all(f["res"] in ("1D", "1m") and f["at_open"] and abs(f["price"] - by_[f["session"]]["o"]) < 1e-9 for f in rcl.fills)
    chk("THE CLOSE LINE AT THE NEXT OPEN: the swings are the zigzag on the closes (%d pivots); every buy and every sale is a market-on-open at that day's open, after the close that decided it (%d fills)" % (len(gotc), len(rcl.fills)),
        gotc == wantc and len(gotc) > 5 and inside and at_open and len(rcl.fills) > 4 and rcl.halted is None, str((gotc[:3], wantc[:3], [(f["session"], f["price"], f["at_open"]) for f in rcl.fills[:3]])))

    # 8. THE DAY WHERE IT PROVES, THE MINUTES ELSEWHERE, and CAUSAL, across the executions
    agree = n4 = nf4 = 0
    causal = []
    for seed in (3, 4, 5):
        dly8, mns8 = S._tape(cal, "2024-01-02", 140, seed, gaps=True)
        src8 = TL.TapeSource({"T": dly8}, mns8)
        for spec, ps, ex in (("swturnwigtrailwigre", [1.5, 1.5], X("swturnwigtrailwigre", "resting", "resting", "trailing")), ("swturnwigtrailwigre", [1.5, 1.5], CHART("swturnwigtrailwigre")),
                             ("swbreakbothwigfixedwigre", [1.5, 1.5], X("swbreakbothwigfixedwigre", "resting", "resting")), ("swturnwigtrailwigre", [1.5, 1.5], X("swturnwigtrailwigre", "at_close", "at_close")),
                             ("swturnclwigfixedwig", [1.5, 1.5], X("swturnclwigfixedwig", "next_open", "next_open")), ("swturnwigtrailwigre", [1.5, 1.5], X("swturnwigtrailwigre", "resting", "at_close", "replaced", "missed"))):
            a_ = run_swing("T", spec, ps, src8, cal, execution=ex)
            m_ = run_swing("T", spec, ps, src8, cal, execution=ex, mode="minutes")
            k_ = lambda r: [([(f["t"], f["side"], r9(f["price"]), f["why"], f.get("assumed")) for f in x["result"].fills], x["result"].halted) for x in r]
            n4 += 1
            agree += k_(a_) == k_(m_)
            nf4 += sum(len(x["result"].fills) for x in a_)
            if seed == 3:
                for sd in ((1, -1) if "both" in spec else (1,)):
                    n_, c_ = S.causal_run(Swing("T", spec, ps, sd, ex), "T", src8, cal.close(dly8[90]["date"]), cal)
                    causal.append((n_, c_))
    chk("every execution read by the day where it proves and by the minutes elsewhere equals the same run walked in minutes, fill for fill (%d of %d runs, %d fills)" % (agree, n4, nf4), agree == n4 and nf4 > 100)
    chk("CAUSAL across the executions: the full and the cut run agree up to the cut (%s fills compared)" % [n_ for n_, _c in causal], all(c_ is None for _n, c_ in causal) and sum(n_ for n_, _c in causal) > 20, str([c_ for _n, c_ in causal if c_]))

    # 9. WHAT CANNOT BE IS REFUSED BY NAME
    refused = []
    XE = E.Execution
    for spec, ps, ex in (("swturnwigtrailwigmemo", [2, 2], CHART("swturnwigtrailwigmemo")), ("swturnwigtrailwigalb", [2, 2], CHART("swturnwigtrailwigalb")), ("swturnwigtrailwig", [0, 2], CHART("swturnwigtrailwig")),
                         ("swturnwigfixedwig", [2, 2], XE("resting", "resting", "trailing", "hit")), ("swturnwigtrailwig", [2, 2], None),
                         ("swturnclwigfixedwig", [2, 2], XE("resting", "resting", None, "hit")), ("swturnclwigfixedwig", [2, 2], XE("at_close", "at_close")),
                         ("swturnclwigfixedwig", [2, 2], XE("next_open", "resting")),
                         ("swturnwigtrailwig", [2, 2], XE("next_open", "resting", "replaced", "hit")), ("swturnwigfixedwig", [2, 2], XE("resting", "resting")),
                         ("swturnwigtrailwig", [2, 2], XE("next_open", "resting")), ("swturnwigfixedwig", [2, 2], XE("next_open", "resting", "replaced"))):
        try:
            Swing("T", spec, ps, 1, ex)
            refused.append(False)
        except ValueError:
            refused.append(True)
    try:
        XE("next_open", "at_close").check(trail=False)
        refused.append(False)
    except ValueError:
        refused.append(True)
    chk("refused by name: the memo, after a loss, auto k, IBKR's trailing stop on a fixed stop, a strategy without its execution, swings on the closes with a resting buy, at the close, or with exits resting; an unclear minute stated where none can happen, missing where one can; a trailing stop without its form, a fixed stop with one; a next-open buy with exits at the close", all(refused), str(refused))

    # 10. AN UNCLEAR MINUTE ONLY WHERE THE CHOICES ALLOW ONE: every valid execution of three strategies on tapes whose minutes jump - where
    # the strategy states no unclear minute it runs with the matcher's 'halt', so one unclear minute would stop the run; where it states one,
    # the tapes meet them (the rule is not empty), under a resting buy and under IBKR's trail after a buy at the open
    n10, bad10, met = 0, [], {"resting buy": 0, "IBKR trail after an auction buy": 0}
    for seed in (21, 22, 23):
        d10, m10 = S._tape(cal, "2024-01-02", 140, seed, gaps=True)
        s10 = TL.TapeSource({"T": d10}, m10)
        for spec, ps in (("swturnwigtrailwigre", [1.5, 1.0]), ("swturntrailpct", [3, 0.1]), ("swbreakwigfixedwigre", [1.5, 1.0]), ("swturnwigswing", [1.5])):
            for e in E.ENTRIES:
                for x in E.EXITS:
                    for f in (E.STOPS if trails(spec) else (None,)):
                        ex = XE(e, x, f, "hit" if E.unclear_possible(e, x, f) else None)
                        try:
                            ex.check(trails(spec))
                        except ValueError:
                            continue
                        n10 += 1
                        for r_ in run_swing("T", spec, ps, s10, cal, execution=ex):
                            res_ = r_["result"]
                            if ex.unclear is None and (res_.halted is not None or res_.assumed):
                                bad10.append((seed, spec, ex.text(), res_.halted))
                            elif ex.unclear is not None:
                                met["resting buy" if e == "resting" else "IBKR trail after an auction buy"] += len(res_.assumed)
    chk("AN UNCLEAR MINUTE ONLY WHERE THE CHOICES ALLOW ONE: %d runs of every valid execution of two trailing stops (one at 0.1 %%), a fixed and a swing stop on jumping minutes - none stating no unclear minute met one; those stating one met %s" % (n10, met),
        not bad10 and n10 == 3 * (10 + 10 + 7 + 7) and all(v > 0 for v in met.values()), str(bad10[:3]))
    vwap = lambda rs: sum(r["vw"] * r["v"] for r in rs) / sum(r["v"] for r in rs)
    dlyv, mnsv = S._tape(cal, "2024-01-02", 120, 31, gaps=True)
    srcv = TL.TapeSource({"T": dlyv}, mnsv)
    stv = Swing("T", "swturnvwfixedpct", [3, 2], 1, X("swturnvwfixedpct", "next_open", "next_open"))
    rv = S.run(stv, "T", srcv, cal)
    vwd = [vwap(mnsv[("T", d_["date"])]) for d_ in dlyv]
    wantv = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines(vwd, vwd, 0.03)["piv"]]
    gotv = [(p["i"], p["conf"], r9(p["px"])) for p in stv._zz.piv]
    byv = {d_["date"]: d_ for d_ in dlyv}
    at_openv = all(f["at_open"] and abs(f["price"] - byv[f["session"]]["o"]) < 1e-9 for f in rv.fills)
    chk("THE VWAP, DAILY: the swings are the zigzag on each day's VWAP (its minutes, volume-weighted - %d pivots); every buy and sale a market-on-open after the close that decided it (%d fills)" % (len(gotv), len(rv.fills)),
        gotv == wantv and len(gotv) > 5 and at_openv and len(rv.fills) > 4 and rv.halted is None and gotv != [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines([d_["c"] for d_ in dlyv], [d_["c"] for d_ in dlyv], 0.03)["piv"]],
        str((gotv[:3], wantv[:3])))
    dly6, mns6 = S._tape(cal, "2024-01-02", 10, 32, gaps=True)
    st6 = Swing("T", "swturnvwfixedpct", [0.5, 0.5], 1, X("swturnvwfixedpct", "next_open", "next_open"), "60m", since=dly6[0]["date"])
    r6 = S.run(st6, "T", TL.TapeSource({"T": dly6}, mns6), cal)
    vw60 = []
    for d_ in dly6:
        blocks = {}
        for r_ in mns6[("T", d_["date"])]:
            blocks.setdefault(TL.cut(cal, r_["t"], 60)[0], []).append(r_)
        vw60 += [vwap(blocks[k_]) for k_ in sorted(blocks)]
    want6 = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines(vw60, vw60, 0.005)["piv"]]
    got6 = [(p["i"], p["conf"], r9(p["px"])) for p in st6._zz.piv]
    chk("THE VWAP, HOURLY: on 60-minute candles cut from the open, the swings are the zigzag on each hour's VWAP (%d pivots, %d fills, none halted)" % (len(got6), len(r6.fills)),
        got6 == want6 and len(got6) > 5 and r6.halted is None, str((got6[:3], want6[:3])))
    stw2 = Swing("T", "swturnvwwig", [2], 1, X("swturnvwwig", "next_open", "next_open"))
    S.run(stw2, "T", srcv, cal)
    wig = _sw.yardstick("wig", [d_["h"] for d_ in dlyv], [d_["l"] for d_ in dlyv], [d_["c"] for d_ in dlyv])
    vw2 = [(p["i"], p["conf"], r9(p["px"])) for p in _sw.lines(vwd, vwd, [(u * 2 if u is not None else None) for u in wig])["piv"]]
    chk("THE VWAP'S TURN SIZE IS THE REAL RANGES': on a 2x wiggle turn the unit is the real highs, lows and closes' wiggle (= the highs-and-lows chip's), the zigzag the VWAP's",
        r9(stw2._t_prev) == r9(wig[-1] * 2) and [(p["i"], p["conf"], r9(p["px"])) for p in stw2._zz.piv] == vw2, str((stw2._t_prev, wig[-1] * 2)))
    gap_day = dlyv[40]["date"]
    srcg = TL.TapeSource({"T": dlyv}, {k_: v_ for k_, v_ in mnsv.items() if k_[1] != gap_day})
    rg = S.run(Swing("T", "swturnvwfixedpct", [3, 2], 1, X("swturnvwfixedpct", "next_open", "next_open")), "T", srcg, cal)
    chk("THE VWAP WITHOUT ITS MINUTES: a day whose minutes do not exist stops the run there, naming it - no VWAP stands in (%s)" % (rg.halted and rg.halted["why"]),
        rg.halted is not None and gap_day in rg.halted["why"] and all(f["session"] < gap_day or f["session"] == gap_day for f in rg.fills) and [f["t"] for f in rg.fills] == [f["t"] for f in rv.fills if f["session"] <= gap_day][:len(rg.fills)])
    refusedv = []
    for ex_ in (XE("resting", "next_open"), XE("at_close", "at_close"), XE("next_open", "resting")):
        try:
            Swing("T", "swturnvwfixedpct", [3, 2], 1, ex_)
            refusedv.append(False)
        except ValueError:
            refusedv.append(True)
    chk("THE VWAP IS KNOWN WHEN THE CANDLE ENDS: a resting buy, the close, resting exits - refused like the closes", all(refusedv), str(refusedv))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
