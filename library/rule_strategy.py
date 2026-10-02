"""THE STRATEGY CHIP ON THE ENGINE (2026-10-03; the cleanup's fill step - one fill law): a rule written in what the chips on the chart
can say (library/rules.py: buy lines and sell lines - an event and conditions per line, OR between lines, AND inside, NOT per condition)
run by the engine as the swing strategies are: it reads only through the door, one closed candle at a time, and places the orders its
stated execution gives its wants; the matcher fills them. Nothing here prices a fill.

  ITS WORDS, ONE CLOSED CANDLE AT A TIME. A swings chip's four events (SwingWords: the swing strategies' structure - the zigzag at k x
  its unit, library/stepwise.py - turns and breaks together, as swing_strategy.Swing steps them); any line-like chip's value (its own
  machine from indicators.REGISTRY fed each candle as it closes - a machine reads its bars in order, so a value is what was known at that
  close; a chip that reads a benchmark beside the stock is refused by name until the door carries one); the close.
  ITS EXECUTION (library/execution.py, stated as a swing strategy states it - entry and exits, the unclear minute where one can happen):
    resting    a line's event rests as an order at its level from the decision before (a buy: a stop on the way up, a limit on the
               way down; a sell the other way) while the line's conditions hold at that close - only where every line of that side
               has an event: a line of conditions alone has no level to rest at (execution.Execution.check refuses it)
    next_open  at a close a line fires when its event happened on that candle - its conditions as known at the close before, when the
               event was armed - or, a line of conditions alone, when they hold at that close; bought or sold at the next open
    at_close   the same a minute before the close, on the candle so far (the words stepped on a copy with it); at the close
  A strategy decides at one moment: next_open and at_close never mix. A swings chip on the closes or the VWAP: the next open only.
  WHEN THE EXITS REST, the entry carries them: the sell lines' levels as of the entry's decision, live from the fill, one cancelling
  the others. TRADE FACTS: lost / paid = the strategy's own last closed trade (the book's fills), never unknown (before the first,
  neither). EVENT FACTS: delay = candles from the pivot to the candle that confirms it (a turn) / from the broken level's confirmation
  to the break (a break) - for a resting order, as it is if the next candle confirms it. Long only.

  facts(rule)                 what the execution check needs from a rule: (end_input, rest_entry, rest_exit)
  Rule(name, rule, execution, res, since)      the strategy; run_rule(...) one run

Run: python rule_strategy.py"""
import copy as _copy
import sys

import candle_strategy as CS
import execution as E
import indicators as I
import matcher as M
import rules as RL
import simulate as S
import stepwise as SW
import swings as _sw
import exchange_time as XT

UP = ("upturn", "breakup")                                    # the events on the way up: a buy rests as a stop, a sell as a limit


def _up(o, lvl):
    return o if o >= lvl else lvl


def _down(o, lvl):
    return o if o <= lvl else lvl


class SwingWords:
    """A swings chip's four events, one candle at a time - the structure swing_strategy.Swing steps (the zigzag at k x the unit, the
    unit on the real ranges, the breaks of the last confirmed levels as known at the previous close)."""

    def __init__(self, spec):
        name, ps, unit = I.parse_spec(spec)
        if unit != "b":
            raise ValueError("a rule reads bar-unit chips: %r" % spec)
        if not _sw.is_name(name):
            raise ValueError("a rule's event source is a swings chip, not %r" % spec)
        q = _sw.parse(name)
        if q["entry"] != "swings":
            raise ValueError("a rule's swing source is a swings chip, not %r" % spec)
        k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
        if k == 0:
            raise ValueError("auto k is not yet written as step-by-step strategy logic: %r" % spec)
        self.spec, self.q, self.k = spec, q, k
        self.closes = q["basis"] in ("cl", "vw")
        self.unit = (SW.AtrUnit() if q["sunit"] == "atr" else SW.WiggleUnit(window=q["swin"])) if q["sunit"] in ("atr", "wig") else None
        self.zz = SW.ZigZag()
        self.t_prev = None if q["sunit"] else k / 100.0
        self.khi = self.klo = None
        self.bU = self.bD = None
        self.i = -1

    def step(self, c):
        """One candle: the events it made, {event: (its price - the level, or the open through it - , {"delay": n})}."""
        self.i += 1
        i = self.i
        o, h, l, cl = c.get("o"), c.get("h"), c.get("l"), c.get("c")
        rh, rl, rc = h, l, cl
        if self.q["basis"] == "vw":
            cl = c.get("vw")
        if self.closes:
            o = h = l = cl
        ev = {}
        piv = self.zz.piv
        if i > 0 and h is not None:
            ku, kd = self.khi, self.klo
            up = piv[ku]["px"] if ku is not None else None
            dn = piv[kd]["px"] if kd is not None else None
            hitU = ku is not None and ku != self.bU and h >= up
            hitD = kd is not None and kd != self.bD and l <= dn
            if hitU and hitD:
                if o - dn <= up - o:
                    hitU = False
                else:
                    hitD = False
            if hitU:
                self.bU, self.bD = ku, None
                ev["breakup"] = (_up(o, up), {"delay": i - piv[ku]["conf"]})
            elif hitD:
                self.bD, self.bU = kd, None
                ev["breakdown"] = (_down(o, dn), {"delay": i - piv[kd]["conf"]})
        v = self.zz.update(h, l, self.t_prev)
        if v is not None:
            if v["hi"]:
                self.khi = len(piv) - 1
                ev["downturn"] = (_down(o, v["lvl"]), {"delay": v["conf"] - v["i"]})
            else:
                self.klo = len(piv) - 1
                ev["upturn"] = (_up(o, v["lvl"]), {"delay": v["conf"] - v["i"]})
        if self.unit is not None:
            u = self.unit.update(rh, rl, rc)
            self.t_prev = u * self.k if u is not None else None
        return ev

    def levels(self):
        """Each event's level for the next candle, as known at this close: {event: (level, {"delay": n if that candle makes it})}."""
        out = {}
        i = self.i + 1
        z, t = self.zz, self.t_prev
        if t is not None and z.hiP is not None:
            if z.d >= 0:
                out["downturn"] = (z.hiP * (1 - t), {"delay": i - z.hiI})
            if z.d <= 0:
                out["upturn"] = (z.loP * (1 + t), {"delay": i - z.loI})
        piv = z.piv
        if self.khi is not None and self.khi != self.bU:
            out["breakup"] = (piv[self.khi]["px"], {"delay": i - piv[self.khi]["conf"]})
        if self.klo is not None and self.klo != self.bD:
            out["breakdown"] = (piv[self.klo]["px"], {"delay": i - piv[self.klo]["conf"]})
        return out


class ValueWords:
    """Any line-like chip's value, one candle at a time: its own machine (indicators.REGISTRY), or a ratio of two."""

    def __init__(self, src, col=None):
        self.src, self.col, self.sides, self.m = src, col, None, None
        if I.RATIO_SEP in src:
            parts = src.split(I.RATIO_SEP)
            if len(parts) != 2 or col is not None:
                raise ValueError("bad ratio %r" % src)
            self.sides = []
            for part in parts:
                m_ = I._OPERAND.match(part.strip())
                if not m_:
                    raise ValueError("bad ratio operand %r" % part)
                self.sides.append(ValueWords(m_.group(1), m_.group(2)))
            return
        name, ps, unit = I.parse_spec(src)
        if unit != "b":
            raise ValueError("a rule reads bar-unit chips for now, not %r" % src)
        if name in I.SERIES_FN:
            raise ValueError("%r says events, not a value" % src)
        if name in I.BENCH_NEEDS:
            raise ValueError("%r reads a benchmark beside the stock - not written for the engine yet (the door carries the stock alone)" % src)
        if name not in I.REGISTRY:
            raise ValueError("no indicator %r" % name)
        ctor, self.kind, fan = I.REGISTRY[name]
        keys = (fan(ps) if callable(fan) else fan) if fan else None
        if keys and col not in keys:
            raise ValueError("%r has several columns (%s): name one" % (src, ", ".join(keys)))
        if not keys and col is not None:
            raise ValueError("%r has one column, not %r" % (src, col))
        self.m = ctor(ps)

    def step(self, c):
        if self.sides is not None:
            a, b = (s.step(c) for s in self.sides)
            return (a / b) if (a is not None and b is not None and b != 0) else None
        v = I._feed(self.m, self.kind, c)
        return v.get(self.col) if isinstance(v, dict) else v


def _sources(rule):
    swing = sorted({ln["on"]["src"] for part in ("buy", "sell") for ln in rule[part] if ln.get("on")})
    value = sorted({(o["src"], o.get("col")) for part in ("buy", "sell") for ln in rule[part] for c in (ln.get("if") or []) if "l" in c
                    for o in (c["l"], c["r"]) if "src" in o}, key=lambda x: (x[0], x[1] or ""))
    return swing, value


def facts(rule):
    """What the execution check needs from a rule: (end_input - a swings chip it reads is on the closes or the VWAP; rest_entry - every
    buy line has an event; rest_exit - every sell line has one). Every source it names is read here, so a bad one fails now."""
    RL.check(rule)
    swing, value = _sources(rule)
    ws = [SwingWords(s) for s in swing]
    for s, col in value:
        ValueWords(s, col)
    return (any(w.closes for w in ws), all(ln.get("on") for ln in rule["buy"]), all(ln.get("on") for ln in rule["sell"]))


class Rule(CS.CandleStrategy):
    """The strategy chip over one name (see the module head)."""

    def __init__(self, name, rule, execution, res="1D", since=None):
        if execution is None:
            raise ValueError("a strategy chip states its entry and exits (execution.Execution)")
        end_input, rest_entry, rest_exit = facts(rule)
        ex = execution.check(trail=False, end_input=end_input, rest_entry=rest_entry, rest_exit=rest_exit)
        CS.CandleStrategy.__init__(self, name, res, since, ex)
        self.rule = rule
        self.swing_src, self.value_src = _sources(rule)

    def initial_state(self):
        self._begin()
        self._sw = {s: SwingWords(s) for s in self.swing_src}
        self._val = {k: ValueWords(*k) for k in self.value_src}
        self._prev, self._cur = {}, {}                              # the values as known at the close before the last, and at the last
        self._cprev = self._ccur = None                             # the closes, likewise
        self._ev = {}
        self._i = -1
        self._bars = []
        self.cols = {"date": [], "t": [], "pos": []}
        self.fl = []                                                # the fills in the chart's words: (bar, in | out, price, why)
        return {"inpos": False, "entry_px": None, "last": None, "nf": 0, "pending": False, "exit_pending": False}

    # ---- the words, one candle at a time
    def _step(self, c):
        self._i += 1
        ev = {s: w.step(c) for s, w in self._sw.items()}
        vals = {k: v.step(c) for k, v in self._val.items()}
        self._prev, self._cur = self._cur, vals
        self._cprev, self._ccur = self._ccur, c.get("c")
        self._ev = ev
        return {"i": self._i, "date": c.get("date"), "t": c.get("t"), "t_end": c.get("t_end"), "t_close": c.get("t_close", c.get("t_end"))}

    def _words(self):
        return (self._sw, self._val, self._prev, self._cur, self._cprev, self._ccur, self._ev, self._i)

    def _set_words(self, w):
        self._sw, self._val, self._prev, self._cur, self._cprev, self._ccur, self._ev, self._i = w

    def _value(self, o, at):
        if "num" in o:
            return o["num"]
        if "price" in o:
            return self._cprev if at == "prev" else self._ccur
        return (self._prev if at == "prev" else self._cur).get((o["src"], o.get("col")))

    def _holds(self, c, at, efacts, st):
        """One condition read at `at` (the close before the last, or the last). Unknown = not satisfied, negated or not."""
        if "fact" in c:
            v = st["last"] is not None and ((st["last"] <= 0) if c["fact"] == "lost" else (st["last"] > 0))
        elif "evfact" in c:
            f = (efacts or {}).get(c["evfact"])
            if f is None:
                return False
            v = RL.OPS[c["op"]](f, c["r"])
        else:
            a, b = self._value(c["l"], at), self._value(c["r"], at)
            if a is None or b is None:
                return False
            v = RL.OPS[c["op"]](a, b)
        return (not v) if c.get("not") else v

    def _fires(self, lines, st):
        """Does a line fire on the candle just stepped: its event happened on it (its conditions as of the close before), or - a line of
        conditions alone - they hold at its close."""
        for ln in lines:
            on = ln.get("on")
            if on is not None:
                e = self._ev.get(on["src"], {}).get(on["ev"])
                if e is not None and all(self._holds(c, "prev", e[1], st) for c in ln.get("if") or []):
                    return True
            elif all(self._holds(c, "cur", None, st) for c in ln["if"]):
                return True
        return False

    def _resting(self, lines, side, st):
        """The orders a side's event lines rest for the next candle: one per line whose conditions hold at this close, at its event's level."""
        out = []
        for ln in lines:
            on = ln["on"]
            lv = self._sw[on["src"]].levels().get(on["ev"])
            if lv is None or not all(self._holds(c, "cur", lv[1], st) for c in ln.get("if") or []):
                continue
            up = on["ev"] in UP
            kind = ("STP" if up else "LMT") if side == "BUY" else ("LMT" if up else "STP")
            out.append((kind, lv[0], on["ev"]))
        return out

    # ---- fills
    def _fill(self, st, f, i):
        px = f["price"]
        if f["side"] == "BUY":
            self.fl.append((i, "in", px, "entry"))
            st.update(inpos=True, entry_px=px)
        else:
            self.fl.append((i, "out", px, "signal"))
            st.update(inpos=False, last=(px / st["entry_px"] - 1) if st["entry_px"] else None, entry_px=None)

    # ---- the decision
    def decide(self, door, book, state):
        self._open(door)
        st = dict(state)
        fills = book.fills[st["nf"]:]
        st["nf"] = len(book.fills)
        k = 0
        bar = None
        for c in self._new_candles(door):
            bar = self._step(c)
            self._bars.append({"i": bar["i"], "date": bar["date"], "start": c.get("dateStart", c.get("date")), "t": c["t"], "t_end": c["t_end"]})
            while k < len(fills) and self._in(fills[k], self._bars[-1]):
                self._fill(st, fills[k], bar["i"])
                k += 1
            if self.ex.entry == "next_open":
                st["pending"] = (not st["inpos"]) and self._fires(self.rule["buy"], st)
            if self.ex.exit == "next_open":
                st["exit_pending"] = st["inpos"] and self._fires(self.rule["sell"], st)
            self.cols["date"].append(bar["date"])
            self.cols["t"].append(bar["t"])
            self.cols["pos"].append(1 if st["inpos"] else 0)
        for f in fills[k:]:
            self._fill(st, f, self._i + 1)
        if bar is None and not self.ex.before_close:
            return S.Decision(state=st)
        if st["inpos"] != (abs(book.pos) > 1e-12):
            raise RuntimeError("%s %s: the strategy's position (%s) is not the book's (%s)" % (self.name, XT.wall(door.now()), st["inpos"], book.pos))
        if self.ex.before_close:
            saved = _copy.deepcopy(self._words())
            pbar = self._step(self._partial(door))
            if self.ex.entry == "at_close":
                st["pending"] = (not st["inpos"]) and self._fires(self.rule["buy"], st)
            if self.ex.exit == "at_close":
                st["exit_pending"] = st["inpos"] and self._fires(self.rule["sell"], st)
            place = self._orders(st, pbar, book)
            self._set_words(saved)
        else:
            place = self._orders(st, bar, book)
        return S.Decision(place=tuple(place), cancel=True, state=st)

    def _orders(self, st, bar, book):
        ends = self.nmin is None or bar["t_close"] == self._cal.close(bar["date"])
        grp = "r%d" % bar["i"]
        out = []
        if st["inpos"]:
            qty = abs(book.pos)
            if self.ex.exit == "resting":
                for kind, lvl, why in self._resting(self.rule["sell"], "SELL", st):
                    out.append(M.Order("SELL", kind, lvl, qty, why, oca=grp))
            elif st["exit_pending"]:
                out.append(E.act(self.ex.exit, "SELL", qty, "signal", reached=True, ends_session=ends, oca=grp))
            return out
        kids = tuple(M.Child("SELL", kind, level=lvl, why=why) for kind, lvl, why in self._resting(self.rule["sell"], "SELL", st)) if self.ex.exit == "resting" else ()
        if self.ex.entry == "resting":
            rest = self._resting(self.rule["buy"], "BUY", st)
            for kind, lvl, why in rest:
                out.append(M.Order("BUY", kind, lvl, 1.0, why, oca=grp if len(rest) > 1 else None, children=kids))
        elif st["pending"]:
            out.append(E.act(self.ex.entry, "BUY", 1.0, "entry", reached=True, ends_session=ends, children=kids))
        return out


def run_rule(name, rule, source, cal=None, execution=None, res="1D", start=None, end=None, mode="auto", since=None):
    """The strategy chip over one name. Returns [{"side": 1, "result", "fills", "cols", "strategy"}] - one run, the swing runs' shape."""
    stg = Rule(name, rule, execution, res, since)
    res_ = S.run(stg, name, source, cal, start=start, end=end, mode=mode, unclear=stg.ex.matcher_unclear)
    return [{"side": 1, "result": res_, "fills": list(stg.fl), "cols": {k: list(v) for k, v in stg.cols.items()}, "strategy": stg}]


def _selftest():
    import timeline as TL
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    cal = XT.Calendar.xnys()
    days = [d for d in cal.dates if d >= "2026-03-02"][:10]
    rows = [(100, 100, 100, 100), (100, 102, 95, 96), (96, 97, 88, 89), (89, 92, 85, 90), (90, 95, 89, 94), (95, 101, 94, 100), (100, 104, 99, 103),
            (103, 103, 92, 93), (93, 94, 90, 91), (91, 92, 90, 91)]
    cands = [{"date": d, "o": o, "h": h, "l": l, "c": c, "v": 1000, "vw": c} for d, (o, h, l, c) in zip(days, rows)]
    src = TL.TapeSource({"T": cands}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1000, "vw": c["c"]}] for c in cands})
    S10 = "swings:10b"                                           # a 10 % turn: day 2 confirms the high 102 (downturn at 91.8), day 4 the low 85 (upturn at 93.5), day 7 the high 104 (downturn at 93.6)
    turn = {"buy": [{"on": {"src": S10, "ev": "upturn"}}], "sell": [{"on": {"src": S10, "ev": "downturn"}}]}

    def fills(rule, *ex):
        r = run_rule("T", rule, src, cal, execution=E.Execution(*ex), start=days[0], end=days[-1])[0]
        return [(b, a, round(px, 4)) for b, a, px, _w in r["fills"]], r
    f1, _r = fills(turn, "next_open", "resting")
    chk("next open, exits resting: the upturn on day 4 buys at day 5's open (95); the exit rests at the downturn level as known at each close - day 7 trades through 93.6 (104 x 0.9) and sells there",
        f1 == [(5, "in", 95.0), (7, "out", 93.6)], f1)
    f2, _r = fills(turn, "resting", "resting", None, "hit")
    chk("a resting buy: after day 3's close the upturn level is the low 85 x 1.1 = 93.5 - day 4 opens at 90 and reaches it: bought AT 93.5 the day it happens; the same exit",
        f2 == [(4, "in", 93.5), (7, "out", 93.6)], f2)
    cross = {"buy": [{"if": [{"l": {"price": "close"}, "op": ">", "r": {"num": 100}}]}], "sell": [{"if": [{"l": {"price": "close"}, "op": "<", "r": {"num": 95}}]}]}
    f3, _r = fills(cross, "at_close", "at_close")
    chk("at the close: judged a minute before it on the candle so far - day 6 closes 103 > 100: bought at that close; day 7 closes 93 < 95: sold at that close",
        f3 == [(6, "in", 103.0), (7, "out", 93.0)], f3)
    f4, r4 = fills(cross, "next_open", "next_open")
    chk("the same lines at the next open: judged at day 6's close, bought at day 7's open (103); judged at day 7's close, sold at day 8's open (93); the position column at each close",
        f4 == [(7, "in", 103.0), (8, "out", 93.0)] and r4["cols"]["pos"] == [0, 0, 0, 0, 0, 0, 0, 1, 0, 0], (f4, r4["cols"]["pos"]))
    notlost = {"buy": [{"on": {"src": S10, "ev": "upturn"}, "if": [{"fact": "lost", "not": True}]}], "sell": turn["sell"]}
    f5, _r = fills(notlost, "next_open", "resting")
    chk("a trade fact: before the first trade nothing was lost, so 'not lost' holds - the same first trade", f5 == f1, f5)

    def refused(rule, *ex):
        try:
            Rule("T", rule, E.Execution(*ex))
            return None
        except ValueError as e:
            return str(e)
    r1 = refused(cross, "resting", "next_open")
    r2 = refused(turn, "next_open", "at_close")
    r3 = refused({"buy": [{"on": {"src": "swingscl:10b", "ev": "upturn"}}], "sell": [{"on": {"src": "swingscl:10b", "ev": "downturn"}}]}, "next_open", "resting")
    r4_ = refused({"buy": [{"if": [{"l": {"src": "beta:63b"}, "op": ">", "r": {"num": 1}}]}], "sell": cross["sell"]}, "next_open", "next_open")
    r5 = refused({"buy": [{"on": {"src": "ema:20b", "ev": "upturn"}}], "sell": turn["sell"]}, "next_open", "resting")
    chk("refused, each said: a line of conditions alone cannot rest; next open and the close never mix; a swings chip on the closes acts only at the next open; a chip reading a benchmark is not on the engine yet; an event's source is a swings chip",
        r1 and "cannot rest" in r1 and r2 and "one moment" in r2 and r3 and "next open" in r3 and r4_ and "benchmark" in r4_ and r5 and "swings chip" in r5, (r1, r2, r3, r4_, r5))

    # ---- THE OLD FOLD'S RIGS, ON THE ENGINE (2026-10-03): its behaviour is the strategy chip's specification
    import swing_strategy as SS

    def mk(rows):
        ds = [d for d in cal.dates if d >= "2025-01-02"][:len(rows)]
        cs = [dict(r, date=d, v=1000, vw=r["c"]) for d, r in zip(ds, rows)]
        return cs, TL.TapeSource({"T": cs}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1000, "vw": c["c"]}] for c in cs})

    def closes(vals):
        return [{"o": v, "h": v, "l": v, "c": v} for v in vals]

    def run_(rule, rows, *ex):
        cs, sr = mk(rows)
        r = run_rule("T", rule, sr, cal, execution=E.Execution(*ex), start=cs[0]["date"], end=cs[-1]["date"])[0]
        return [(b, a, round(px, 4)) for b, a, px, _w in r["fills"]]
    NR = ("next_open", "resting")
    SWs = "swings:10b"
    up, dn, bu, bd = ({"on": {"src": SWs, "ev": e}} for e in ("upturn", "downturn", "breakup", "breakdown"))
    turn10 = {"buy": [up], "sell": [dn]}
    h2 = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 104, "h": 112, "l": 103, "c": 111}, {"o": 115, "h": 121, "l": 114, "c": 120}, {"o": 105, "h": 106, "l": 104, "c": 105}]
    chk("by hand, real bars: the low 100 confirmed at 110 on bar 1 -> in at bar 2's open 115; the high 121 confirms at 108.9, a resting sell, and bar 3 OPENS at 105 through it -> out at that open",
        run_(turn10, h2, *NR) == [(2, "in", 115.0), (3, "out", 105.0)], run_(turn10, h2, *NR))

    def zz(lengths, down=1.5, thr=0.10, step=0.01, jag=0.0):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        out = []
        for i, v in enumerate(px):
            c = v * (1 + jag if i % 5 == 0 else 1 - jag if i % 5 == 2 else 1.0)
            o = px[i - 1] * (1 + (jag if i % 7 == 0 else 0)) if i else c
            out.append({"o": o, "h": max(o, c) * (1 + jag / 2), "l": min(o, c) * (1 - jag / 2), "c": c})
        return out
    tape = zz([1.5, 1.5, 4, 4, 1.5, 4, 2.5, 1.2, 3, 1.3, 3.5, 1.2, 4, 1.5, 1.4, 5, 1.2, 3], jag=0.02)
    cs_t, sr_t = mk(tape)
    for label, rule, chip, ex_ in (("swing turn", turn10, "swturn", NR), ("swing break", {"buy": [bu], "sell": [bd]}, "swbreak", NR),
                                   ("swing turn on the closes", {"buy": [{"on": {"src": "swingscl:10b", "ev": "upturn"}}], "sell": [{"on": {"src": "swingscl:10b", "ev": "downturn"}}]}, "swturncl", ("next_open", "next_open"))):
        a = run_(rule, tape, *ex_)
        sw = SS.run_swing("T", chip, [10], sr_t, cal, execution=E.Execution(*ex_), start=cs_t[0]["date"], end=cs_t[-1]["date"])[0]
        b = [(i, act, round(px, 4)) for i, act, px, _w in sw["fills"]]
        chk("THE SEAM - the %s strategy is a sentence of the strategy chip: on the engine, the same trades fill for fill on a jagged gapping tape (%d fills)" % (label, len(b)), a == b and len(b) >= 10, (len(a), len(b), a[:4], b[:4]))
    ev_bars = {"upturn": set(), "breakup": set()}
    w_ = SwingWords(SWs)
    for i, c in enumerate(tape):
        for e, (_px, f) in w_.step(c).items():
            if e in ev_bars:
                ev_bars[e].add(i)
    t_in = [f[0] for f in run_(turn10, tape, *NR) if f[1] == "in"]
    b_in = [f[0] for f in run_({"buy": [bu], "sell": [dn]}, tape, *NR) if f[1] == "in"]
    o_in = [f[0] for f in run_({"buy": [up, bu], "sell": [dn]}, tape, *NR) if f[1] == "in"]
    chk("OR: with 'up-turn OR break-up' the first entry is the earlier of the two rules' first entries, and every entry is the candle after an up-turn or a break-up",
        o_in and o_in[0] == min(t_in[0], b_in[0]) and all((i - 1) in ev_bars["upturn"] or (i - 1) in ev_bars["breakup"] for i in o_in), (o_in[:4], t_in[:4], b_in[:4]))
    sma = {"l": {"price": "close"}, "op": ">", "r": {"src": "sma:3b"}}
    h3 = closes((100, 100, 100, 111, 121, 108, 96, 107, 118, 105))
    r0 = run_(turn10, h3, *NR)
    r1 = run_({"buy": [dict(up, **{"if": [sma]})], "sell": [dn]}, h3, *NR)
    chk("AND with a value, by hand: up-turns on bars 3 and 7 (the plain rule enters at bars 4 and 8); at bar 3 the close before, 100, is not above its SMA(3) 100, at bar 7 the close before, 96, is below its 108.3 - both refused",
        [f[0] for f in r0 if f[1] == "in"] == [4, 8] and r1 == [], (r0, r1))
    below = dict(sma, op="<")
    r2 = run_({"buy": [dict(up, **{"if": [below]})], "sell": [dn]}, h3, *NR)
    chk("the mirror: 'the close before BELOW its SMA(3)' takes the bar-7 turn (96 < 108.3; in at bar 8) and refuses bar 3", [f[0] for f in r2 if f[1] == "in"] == [8], r2)
    h3b = [dict(c) for c in h3]; h3b[7] = {"o": 140, "h": 140, "l": 140, "c": 140}
    r2b = run_({"buy": [dict(up, **{"if": [below]})], "sell": [dn]}, h3b, *NR)
    chk("NO LOOK-AHEAD: the event candle's own close does not reach the decision - bar 7 at 140 instead of 107 leaves the entry at bar 8", [(f[0], f[1]) for f in r2b][:1] == [(8, "in")], r2b)
    r3 = run_({"buy": [dict(up, **{"if": [dict(sma, **{"not": True})]})], "sell": [dn]}, h3, *NR)
    r3u = run_({"buy": [dict(up, **{"if": [dict({"l": {"price": "close"}, "op": ">", "r": {"src": "sma:9b"}}, **{"not": True})]})], "sell": [dn]}, h3, *NR)
    chk("NOT: 'not (the close before above its SMA)' takes both turns; a value not known yet satisfies nothing, negated or not", [f[0] for f in r3 if f[1] == "in"] == [4, 8] and r3u == [], (r3, r3u))
    lost = {"fact": "lost"}
    seq = zz([1.5, 1.5, 4, 4, 1.5, 4])
    ra = run_({"buy": [dict(up, **{"if": [dict(lost, **{"not": True})]}), dict(bu, **{"if": [lost]})], "sell": [dn]}, seq, *NR)
    wv = {"upturn": set(), "breakup": set()}
    w2 = SwingWords(SWs)
    for i, c in enumerate(seq):
        for e in w2.step(c):
            if e in wv:
                wv[e].add(i)
    ins = [f for f in ra if f[1] == "in"]; outs = [f for f in ra if f[1] == "out"]
    won = [None] + [o_[2] > i_[2] for i_, o_ in zip(ins, outs)]
    chk("trade facts, 'after a loss, only a break' as two lines: the first entry follows an up-turn, every entry after a losing trade a break-up, after a paying one an up-turn - both kinds occur",
        len(ins) >= 3 and (ins[0][0] - 1) in wv["upturn"] and all(((f[0] - 1) in wv["breakup"]) if w is False else ((f[0] - 1) in wv["upturn"]) for f, w in zip(ins, won)) and any(w is False for w in won[:len(ins)]) and any(w for w in won[1:len(ins)]), (ins, won))
    chk("before the first trade nothing was lost and nothing paid: 'lost' and 'paid' are both false, 'not lost' is true",
        run_({"buy": [dict(up, **{"if": [lost]})], "sell": [dn]}, seq, *NR) == [] and run_({"buy": [dict(up, **{"if": [{"fact": "paid"}]})], "sell": [dn]}, seq, *NR) == []
        and len(run_({"buy": [dict(up, **{"if": [dict(lost, **{"not": True})]})], "sell": [dn]}, seq, *NR)) >= 2)
    st6 = [{"o": o, "h": max(o, c), "l": min(o, c), "c": c} for o, c in ((100, 100), (100, 100), (100, 100), (101, 106), (107, 109), (108, 99), (98, 97), (97, 104), (105, 108))]
    above = {"l": {"price": "close"}, "op": ">", "r": {"src": "sma:3b"}}
    st_rule = {"buy": [{"if": [above]}], "sell": [{"if": [dict(above, op="<")]}]}
    ro = run_(st_rule, st6, "next_open", "next_open")
    rc = run_(st_rule, st6, "at_close", "at_close")
    chk("lines with no event at the next open: close 106 > SMA 102 on bar 3 -> in at bar 4's open 107; 99 < 104.7 on bar 5 -> out at bar 6's open 98; 104 > 100 on bar 7 -> in at bar 8's open 105",
        ro == [(4, "in", 107.0), (6, "out", 98.0), (8, "in", 105.0)], ro)
    chk("...and at the close, judged a minute before it on the candle so far: in at 106 (bar 3), out at 99 (bar 5), in at 104 (bar 7)", rc == [(3, "in", 106.0), (5, "out", 99.0), (7, "in", 104.0)], rc)
    dl_ = {}
    w3 = SwingWords(SWs)
    for i, c in enumerate(tape):
        e = w3.step(c).get("upturn")
        if e is not None:
            dl_[i] = e[1]["delay"]
    dls = sorted(set(dl_.values())); cut_ = dls[len(dls) // 2]
    rd = run_({"buy": [dict(up, **{"if": [{"evfact": "delay", "op": "<=", "r": cut_}]})], "sell": [dn]}, tape, *NR)
    chk("an event's own fact: 'up-turn with delay <= %d bars' enters only on such turns, and there are turns it refuses (delays on this tape: %s)" % (cut_, dls),
        len(dls) > 1 and rd and all(dl_[f[0] - 1] <= cut_ for f in rd if f[1] == "in") and len([f for f in rd if f[1] == "in"]) < len(t_in), rd[:4])
    mixed = {"buy": [dict(up, **{"if": [below]}), bu], "sell": [dn]}
    T_ = len(tape) * 2 // 3
    full = run_(mixed, tape, *NR); part = run_(mixed, tape[:T_ + 1], *NR)
    chk("causal: the fills up to bar t are the same whether the tape ends at t or runs on", [f for f in full if f[0] <= T_] == part and len(part) >= 4, (len(full), len(part)))
    rv, av, wvv = ValueWords("rangepct:21b~/~wiggle:b"), ValueWords("rangepct:21b"), ValueWords("wiggle:b")
    ser = [(rv.step(c), av.step(c), wvv.step(c)) for c in tape]
    hot = {"l": {"src": "rangepct:21b~/~wiggle:b"}, "op": ">=", "r": {"num": 1.0}}
    rq = run_({"buy": [dict(up, **{"if": [hot]})], "sell": [dn]}, tape, *NR)
    chk("a ratio is a value like any other: rangepct 21 / wiggle equals the two machines divided candle by candle, and 'on up-turn if the ratio >= 1' enters only where the ratio at the close before the turn was >= 1",
        all((r is None) == (a is None or w is None) and (r is None or abs(r - a / w) < 1e-12) for r, a, w in ser) and len(rq) >= 2
        and all(ser[f[0] - 2][0] is not None and ser[f[0] - 2][0] >= 1.0 for f in rq if f[1] == "in"), rq[:4])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
