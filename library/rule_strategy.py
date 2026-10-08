"""THE STRATEGY CHIP ON THE ENGINE (2026-10-03; the cleanup's fill step - one fill law; 2026-10-05: the indicators' own words): a rule
written in what the indicators on the chart can say (library/rules.py: buy lines and sell lines - a when and while conditions per line, OR
between lines, AND inside, NOT per condition; each indicator family's words, rules.WORDS) run by the engine as the swing strategies are:
it reads only through the door, one closed candle at a time, and places the orders its stated execution gives its wants; the matcher fills
them. Nothing here prices a fill.

  ITS WORDS, ONE CLOSED CANDLE AT A TIME. A swings indicator's four events (SwingWords: the swing strategies' structure - the zigzag at k x
  its unit, library/stepwise.py - turns and breaks together, as swing_strategy.Swing steps them); any other indicator's values (its own
  machine from indicators.REGISTRY fed each candle as it closes - a machine reads its bars in order, so a value is what was known at that
  close; MACD's line and signal; an indicator that reads a benchmark beside the stock is refused by name until the door carries one); a
  swings indicator's STATE (the swing its structure is in: up from the close that confirms an up-turn to the close that confirms the next
  down-turn, down the reverse, none before its first turn); the close. Each value's last three closes are kept: a cross read at the close
  before an event compares it with the close before that. A value not known yet makes a word neither true nor false: it satisfies nothing, negated or not.
  A LINE AGAINST ANOTHER LINE (2026-10-09): a word's object may be another line comparable with it (rules.comparable, judged
  against the chart's security) - read as any value is, at its own candles (another size or source through Sourced), so EMA 50 daily
  crosses above SMA 200 daily when it was at or below it at the last close and above it at this one; the rule checks at the finest of the
  two lines' sizes (both are its words' sizes).
  ITS EXECUTION (library/execution.py, stated as a swing strategy states it - entry and exits, the unclear minute where one can happen):
    resting    a line's event rests as an order at its level from the decision before (a buy: a stop on the way up, a limit on the
               way down; a sell the other way) while the line's conditions hold at that close - only where every line of that side
               has an event: a line of conditions alone has no level to rest at (execution.Execution.check refuses it)
    next_open  at a close a line fires when its event happened on that candle - its conditions as known at the close before, when the
               event was armed - or, a line of conditions alone, when they hold at that close; bought or sold at the next open
    at_close   the same a minute before the close, on the candle so far (the words stepped on a copy with it); at the close
  A strategy decides at one moment: next_open and at_close never mix. A swings chip on the closes or the VWAP: the next open only.
  THE RULE DECIDES AT THE CLOSES OF THE CANDLES ITS WORDS READ (2026-10-07): a word reads its source's
  candle size (~s<T>/<RES>) or, without one, the chart's; the rule steps at the finest of them (decision_res - every other size's closes
  are among that one's: candles are cut from their session's open and the session's close ends them all) and reads each line only at the
  closes of its own words' candles (Rule._due). So a sell on SPY's hourly swings decides at the hour's close and sells at the next open
  of an hour - the next minute (the day's last hour: the next session's open) - and a buy on the chart's daily MACD decides at the day's
  close and buys at the next day's open. A word without a source reads the chart's size even when the rule steps finer (read through
  Sourced, as a word on another source is). There is no rule-wide candle size to choose.
  WHEN THE EXITS REST, the entry carries them: the sell lines' levels as of the entry's decision, live from the fill, one cancelling
  the others. TRADE FACTS: lost / paid = the strategy's own last closed trade (the book's fills), never unknown (before the first,
  neither). EVENT FACTS: delay = candles from the pivot to the candle that confirms it (a turn) / from the broken level's confirmation
  to the break (a break) - for a resting order, as it is if the next candle confirms it. Long only.

  decision_res(rule, chart_res)               the candle size the rule steps at: the finest its words read
  facts(rule, chart_res)      what the execution check needs from a rule: (end_input, rest_entry, rest_exit)
  Rule(name, rule, execution, chart_res, since)      the strategy; run_rule(...) one run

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
        name, ps = I.parse_spec(spec)
        if not _sw.is_name(name):
            raise ValueError("a rule's event source is a swings chip, not %r" % spec)
        q = _sw.parse(name)
        if q["entry"] != "swings":
            raise ValueError("a rule's swing source is a swings chip, not %r" % spec)
        k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
        if k == 0:
            raise ValueError("an automatic turn size (auto k) is not written for the engine yet: %r" % spec)
        self.spec, self.q, self.k = spec, q, k
        self.closes = q["basis"] in ("cl", "vw")
        self.unit = (SW.AtrUnit() if q["sunit"] == "atr" else SW.WiggleUnit(window=q["swin"])) if q["sunit"] in ("atr", "wig") else None
        self.zz = SW.ZigZag()
        self.t_prev = None if q["sunit"] else k / 100.0
        self.khi = self.klo = None
        self.bU = self.bD = None
        self.i = -1
        self.side = None                                          # the swing the structure is in: +1 up, -1 down, None before its first confirmed turn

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
                self.side = -1
                ev["downturn"] = (_down(o, v["lvl"]), {"delay": v["conf"] - v["i"]})
            else:
                self.klo = len(piv) - 1
                self.side = 1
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
        name, ps = I.parse_spec(src)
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


def _sourced(spec):
    """An indicator on another source (another ticker, a set candle size - the ~s tag, indicators.split_source)."""
    return I.split_source(spec)[0] != spec


def _reads(c):
    """The lines a clause reads: its indicator and, where its object is another line, that line."""
    o = c.get("obj") or {}
    return [c["src"]] + ([o["src"]] if "src" in o else [])


def word_res(src, chart_res):
    """The candle size a word reads, as the engine names it: its source's (~s<T>/<RES>) or, without one, the chart's."""
    return CS.engine_res(I.split_source(src)[2] or chart_res)


def decision_res(rule, chart_res):
    """The candle size a rule steps at (see the module head): the finest any of its words reads - the chart's when it has none. Sizes
    whose closes are not all among the finest's (minutes that do not divide each other) are refused."""
    sizes = sorted({word_res(s_, chart_res) for c in _clauses(rule) for s_ in _reads(c)} or {CS.engine_res(chart_res)}, key=CS.rank)
    n0 = CS.res_minutes(sizes[0])
    for r in sizes[1:]:
        n = CS.res_minutes(r)
        if n0 is not None and n is not None and n % n0:
            raise ValueError("a rule reads candles of %d and %d minutes: their closes are not each other's - read sizes that divide each other" % (n0, n))
    return sizes[0]


NO_RULE_SIZE = "this strategy was saved with its own candle size, which strategies no longer have (each line now checks at the candles it reads) - remove it (✕) and add it again"


def _size_words(r):
    n = CS.res_minutes(r)
    if n is None:
        return {"1D": "1 day", "1W": "1 week", "1M": "1 month"}[r]
    if n % 60 == 0:
        return "%d hour%s" % (n // 60, "" if n == 60 else "s")
    return "%d minute%s" % (n, "" if n == 1 else "s")


def checks_note(rule, chart_res):
    """What the chart says about when a rule decides, where it is not simply at each of the chart's candles: the sizes its words read."""
    sizes = sorted({word_res(s_, chart_res) for c in _clauses(rule) for s_ in _reads(c)}, key=CS.rank)
    if not sizes or sizes == [CS.engine_res(chart_res)]:
        return None
    return "decides each line at the close of the candles it reads (" + ", ".join(_size_words(r) for r in sizes) + ") and acts at the next open"


def _external(src, res, chart_res):
    """A word read through Sourced: one on another source, or one on the chart's candles when the rule steps at another size."""
    return _sourced(src) or CS.engine_res(chart_res) != res


class Sourced:
    """AN INDICATOR ON ANOTHER SOURCE, READ BY A RULE (2026-10-06: the market filter): its
    own reader (SwingWords / ValueWords on the base spec) fed that source's candles - another ticker's, at a set candle size (a session
    or longer, or intraday: 2026-10-07) or the rule's - through the door, each once it is complete by the end of the rule's candle
    (candle_strategy.Closed, the one reading of a series: a week at its last session's close, an hour at its end, never one not over):
    the one rule the chart draws by (candles.known_index), so the rule reads what the chart shows at that candle. An intraday source is
    read from the session of the rule's first candle, as the chart computes it there. The source's own close rides along: "the price"
    of a price line on SPY is SPY's."""

    def __init__(self, spec, col=None, rule_res="1D"):
        base, tk, sres = I.split_source(spec)
        self.tk, self.sres = tk, CS.engine_res(sres) if sres else rule_res
        self.swing = RL.family(base) == "swings"
        self.m = SwingWords(base) if self.swing else ValueWords(base, col)
        self.feed, self.value, self.close, self.side, self.ev = None, None, None, None, {}

    def advance(self, door, name, t, t_end):
        """Feed the source's candles complete by `t_end` (the rule candle's end); the swing events of those that completed inside it
        (after `t`, its start) are that candle's - what completed before it is history: on a rule's first candle (a chart that begins
        after its source) the source's past is stepped through, never read as an event now."""
        if self.feed is None:
            self.feed = CS.Closed(self.tk or name, self.sres, None if self.sres in CS.PERIODS else XT.wall(t)[:10])
        self.ev = {}
        for c in self.feed.upto(door, t_end):
            self.close = c.get("c")
            if self.swing:
                e = self.m.step(c)
                if c["t_end"] > t:
                    self.ev.update(e)
                self.side = self.m.side
            else:
                self.value = self.m.step(c)

def _value_keys(c):
    """The values a clause reads: [(spec, column)] - MACD's line and signal, any other indicator's one and the line its word compares it
    with (a swings indicator's state is its structure's, SwingWords.side)."""
    f = RL.family(c["src"])
    return [(c["src"], col) for col in ("line", "sig")] if f == "macd" else [(s_, None) for s_ in _reads(c)] if f in ("price_line", "level") else []


def _clauses(rule):
    for part in ("buy", "sell"):
        for ln in rule[part]:
            if ln.get("when") is not None:
                yield ln["when"]
            for c in ln.get("while") or []:
                if "src" in c:
                    yield c


def _sources(rule):
    cl = list(_clauses(rule))
    swing = sorted({c["src"] for c in cl if RL.family(c["src"]) == "swings"})
    value = sorted({k for c in cl for k in _value_keys(c)}, key=lambda x: (x[0], x[1] or ""))
    return swing, value


def vocabulary(spec, chart=None):
    """What a rule can say with an indicator, as the engine reads it (2026-10-05) - the one list the editor offers: its family's words
    (rules.vocabulary) and what it measures on the chart `chart` (rules.measures: the editor offers as a word's line the other indicators
    that measure the same), {"refused": why} when the engine cannot read it (an automatic turn size, a benchmark beside the stock - each said
    by the reader that refuses it), or None when it speaks no words."""
    v = RL.vocabulary(spec)
    if v is None:
        return None
    v["measures"] = RL.measures(spec, chart)
    try:
        if _sourced(spec):
            for s_, col in (_value_keys({"src": spec}) or [(spec, None)]):
                Sourced(s_, col)
        else:
            if v["family"] == "swings":
                SwingWords(spec)
            for s_, col in _value_keys({"src": spec}):
                ValueWords(s_, col)
    except ValueError as e:
        return {"refused": str(e)}
    return v


def facts(rule, chart_res="1D", chart=None):
    """What the execution check needs from a rule on a chart of `chart_res` candles: (end_input - a swings indicator it reads on its own
    candles is on the closes or the VWAP; rest_entry - every buy line's when is a swing event on the rule's own candles, the only words with
    a price level before the candle trades; rest_exit - likewise every sell line). Every source it names is read here, so a bad one fails
    now; `chart` = the chart's security, against which two lines compared are judged comparable (rules.comparable)."""
    RL.check(rule, chart)
    res = decision_res(rule, chart_res)
    ext = lambda s_: _external(s_, res, chart_res)
    swing, value = _sources(rule)
    ws = [SwingWords(s) for s in swing if not ext(s)]
    for s in swing:
        if ext(s):
            Sourced(s)
    for s, col in value:
        Sourced(s, col) if ext(s) else ValueWords(s, col)
    rests = lambda part: all(ln.get("when") is not None and RL.family(ln["when"]["src"]) == "swings" and not ext(ln["when"]["src"]) for ln in rule[part])   # a swing event read through Sourced has no level in this name's prices
    return (any(w.closes for w in ws), rests("buy"), rests("sell"))


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


class Rule(CS.CandleStrategy):
    """The strategy chip over one name (see the module head)."""

    def __init__(self, name, rule, execution, chart_res="1D", since=None):
        if execution is None:
            raise ValueError("a strategy chip states its entry and exits (execution.Execution)")
        end_input, rest_entry, rest_exit = facts(rule, chart_res, name)
        ex = execution.check(trail=False, end_input=end_input, rest_entry=rest_entry, rest_exit=rest_exit)
        CS.CandleStrategy.__init__(self, name, decision_res(rule, chart_res), since, ex)
        self.rule, self.cres = rule, CS.engine_res(chart_res)
        self.swing_src, self.value_src = _sources(rule)
        self._sizes = {part: [{word_res(s_, chart_res) for c in ([ln["when"]] if ln.get("when") is not None else []) + [c for c in ln.get("while") or [] if "src" in c] for s_ in _reads(c)}
                              for ln in rule[part]] for part in ("buy", "sell")}   # each line's words' candle sizes: the closes it is read at

    def _ext(self, src):
        return _external(src, self.res, self.cres)

    def initial_state(self):
        self._begin()
        self._sw = {s: SwingWords(s) for s in self.swing_src if not self._ext(s)}
        self._val = {k: ValueWords(*k) for k in self.value_src if not self._ext(k[0])}
        self._xw = {(s, None): Sourced(s, None, self.cres) for s in self.swing_src if self._ext(s)}   # a word without a source reads the chart's size
        self._xw.update({k: Sourced(k[0], k[1], self.cres) for k in self.value_src if self._ext(k[0])})
        self._phist = {k[0]: [] for k in self._xw}                  # each source's own close at the last three closes, likewise
        self._t_close = None                                        # the close of the candle just stepped: which lines are read at it (_due)
        self._door = None
        self._hist = {k: [] for k in self.value_src}                # each value at the last three closes, the newest last
        self._chist = []                                            # the closes, likewise
        self._shist = {s: [] for s in self.swing_src}               # each swings indicator's state, likewise
        self._ev = {}
        self._i = -1
        self._bars = []
        self.cols = {"date": [], "t": [], "t_end": [], "pos": []}
        self.fl = []                                                # the fills in the chart's words: (bar, in | out, price, why)
        return {"inpos": False, "entry_px": None, "last": None, "nf": 0, "pending": False, "exit_pending": False}

    # ---- the words, one candle at a time
    def _step(self, c):
        self._i += 1
        ev = {s: w.step(c) for s, w in self._sw.items()}
        for s, w in self._sw.items():
            h = self._shist[s]
            h.append(w.side)
            del h[:-3]
        for k, v in self._val.items():
            h = self._hist[k]
            h.append(v.step(c))
            del h[:-3]
        closes = {}
        for k, x in self._xw.items():                               # an indicator on another source: what it completed by this candle's end
            x.advance(self._door, self.name, c["t"], c["t_end"])
            closes[k[0]] = x.close
            h = self._shist[k[0]] if x.swing else self._hist[k]
            h.append(x.side if x.swing else x.value)
            del h[:-3]
            if x.swing:
                ev[k[0]] = dict(x.ev)
        for s_, cl_ in closes.items():
            h = self._phist[s_]
            h.append(cl_)
            del h[:-3]
        self._chist.append(c.get("c"))
        del self._chist[:-3]
        self._ev = ev
        self._t_close = c.get("t_close", c.get("t_end"))
        return {"i": self._i, "date": c.get("date"), "t": c.get("t"), "t_end": c.get("t_end"), "t_close": c.get("t_close", c.get("t_end"))}

    def _words(self):
        return (self._sw, self._val, self._xw, self._hist, self._chist, self._phist, self._shist, self._ev, self._i, self._t_close)

    def _set_words(self, w):
        self._sw, self._val, self._xw, self._hist, self._chist, self._phist, self._shist, self._ev, self._i, self._t_close = w

    def _at(self, x, back):
        """A value `back` closes before the last (0 = the last): a number is itself, "price" the close, (spec, column) the indicator's."""
        if _num(x):
            return x
        h = self._chist if x == "price" else self._phist[x[1]] if x[0] == "price@" else self._hist[x]
        return h[-1 - back] if len(h) > back else None

    def _says(self, c, t):
        """A clause's word at the close `t` closes before the last: True, False, or None when a value it reads is not known yet - Python's
        own True and False whatever numbers it compares (a numpy comparison answers numpy's, which `is True` does not take)."""
        f, w = RL.family(c["src"]), c["what"]
        if f == "swings":
            h = self._shist[c["src"]]
            side = h[-1 - t] if len(h) > t else None
            return None if side is None else bool(side > 0 if w == "up_swing" else side < 0)
        if f == "macd":
            L, G = (c["src"], "line"), (c["src"], "sig")
            form = {"cross_up_signal": ("xup", L, G), "cross_down_signal": ("xdn", L, G), "cross_up_zero": ("xup", L, 0.0), "cross_down_zero": ("xdn", L, 0.0),
                    "above_signal": ("gt", L, G), "below_signal": ("lt", L, G), "above_zero": ("gt", L, 0.0), "below_zero": ("lt", L, 0.0)}[w]
        else:
            X, o = (c["src"], None), c.get("obj") or {}
            Y = (o["src"], None) if "src" in o else o.get("num")                # the object: another line (comparable - rules.check) or a level's number
            if w.startswith("price_"):
                P = ("price@", c["src"]) if self._ext(c["src"]) else "price"     # a line read through Sourced is compared with its source's own price
                form = {"price_cross_up": ("xup", P, X), "price_cross_down": ("xdn", P, X), "price_above": ("gt", P, X), "price_below": ("lt", P, X)}[w]
            else:
                form = {"cross_up": ("xup", X, Y), "cross_down": ("xdn", X, Y), "above": ("gt", X, Y), "below": ("lt", X, Y)}[w]
        op, a, b = form
        a0, b0 = self._at(a, t), self._at(b, t)
        if op in ("gt", "lt"):
            return None if a0 is None or b0 is None else bool(a0 > b0 if op == "gt" else a0 < b0)
        a1, b1 = self._at(a, t + 1), self._at(b, t + 1)
        if None in (a0, a1, b0, b1):
            return None
        return bool((a1 <= b1 and a0 > b0) if op == "xup" else (a1 >= b1 and a0 < b0))

    def _holds(self, c, t, efacts, st):
        """One condition read at the close `t` closes before the last. Unknown = not satisfied, negated or not."""
        if "fact" in c:
            if c["fact"] == "delay":
                f = (efacts or {}).get("delay")
                if f is None:
                    return False
                v = RL.OPS[c["op"]](f, c["r"])
            else:
                v = st["last"] is not None and ((st["last"] <= 0) if c["fact"] == "lost" else (st["last"] > 0))
        else:
            v = self._says(c, t)
            if v is None:
                return False
        return (not v) if c.get("not") else v

    def _due(self, part, j):
        """Is line j of a side read at the close just stepped: one of its words' candles closes there (decision_res) - a line of the
        rule's own size at every close, one with no word at all likewise."""
        sizes = self._sizes[part][j]
        return not sizes or self.res in sizes or any(CS.ends_at(r, self._cal, self._t_close) for r in sizes)

    def _fires(self, part, st):
        """Does a line of the side fire on the candle just stepped - read only at its own words' closes (_due): its when happened on it
        (its conditions as known at the close before, when the event was armed), or - a line of conditions alone - they hold at its close."""
        for j, ln in enumerate(self.rule[part]):
            if not self._due(part, j):
                continue
            wh = ln.get("when")
            if wh is not None:
                if RL.family(wh["src"]) == "swings":
                    e = self._ev.get(wh["src"], {}).get(wh["what"])
                    if e is None:
                        continue
                    ef = e[1]
                else:
                    if self._says(wh, 0) is not True:
                        continue
                    ef = None
                if all(self._holds(c, 1, ef, st) for c in ln.get("while") or []):
                    return True
            elif all(self._holds(c, 0, None, st) for c in ln["while"]):
                return True
        return False

    def _resting(self, lines, side, st):
        """The orders a side's lines rest for the next candle (every when a swing event - facts() refuses resting otherwise): one per line
        whose conditions hold at this close, at its event's level."""
        out = []
        for ln in lines:
            wh = ln["when"]
            lv = self._sw[wh["src"]].levels().get(wh["what"])
            if lv is None or not all(self._holds(c, 0, lv[1], st) for c in ln.get("while") or []):
                continue
            up = wh["what"] in UP
            kind = ("STP" if up else "LMT") if side == "BUY" else ("LMT" if up else "STP")
            out.append((kind, lv[0], wh["what"]))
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
        self._door = door                                           # the run's door: an indicator on another source reads through it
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
                st["pending"] = (not st["inpos"]) and self._fires("buy", st)
            if self.ex.exit == "next_open":
                st["exit_pending"] = st["inpos"] and self._fires("sell", st)
            self.cols["date"].append(bar["date"])
            self.cols["t"].append(bar["t"])
            self.cols["t_end"].append(bar["t_end"])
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
                st["pending"] = (not st["inpos"]) and self._fires("buy", st)
            if self.ex.exit == "at_close":
                st["exit_pending"] = st["inpos"] and self._fires("sell", st)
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
    """The strategy chip over one name on a chart of `res` candles (it steps at decision_res). Returns [{"side": 1, "result", "fills",
    "cols", "strategy"}] - one run, the swing runs' shape."""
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

    def W(src, what, obj=None, neg=False):
        c = {"src": src, "what": what}
        if obj is not None:
            c["obj"] = obj
        if neg:
            c["not"] = True
        return c
    cal = XT.Calendar.xnys()
    days = [d for d in cal.dates if d >= "2026-03-02"][:10]
    rows = [(100, 100, 100, 100), (100, 102, 95, 96), (96, 97, 88, 89), (89, 92, 85, 90), (90, 95, 89, 94), (95, 101, 94, 100), (100, 104, 99, 103),
            (103, 103, 92, 93), (93, 94, 90, 91), (91, 92, 90, 91)]
    cands = [{"date": d, "o": o, "h": h, "l": l, "c": c, "v": 1000, "vw": c} for d, (o, h, l, c) in zip(days, rows)]
    src = TL.TapeSource({"T": cands}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1000, "vw": c["c"]}] for c in cands})
    S10 = "swings:10"                                           # a 10 % turn: day 2 confirms the high 102 (downturn at 91.8), day 4 the low 85 (upturn at 93.5), day 7 the high 104 (downturn at 93.6)
    turn = {"buy": [{"when": W(S10, "upturn")}], "sell": [{"when": W(S10, "downturn")}]}

    def fills(rule, *ex):
        r = run_rule("T", rule, src, cal, execution=E.Execution(*ex), start=days[0], end=days[-1])[0]
        return [(b, a, round(px, 4)) for b, a, px, _w in r["fills"]], r
    f1, _r = fills(turn, "next_open", "resting")
    chk("next open, exits resting: the upturn on day 4 buys at day 5's open (95); the exit rests at the downturn level as known at each close - day 7 trades through 93.6 (104 x 0.9) and sells there",
        f1 == [(5, "in", 95.0), (7, "out", 93.6)], f1)
    f2, _r = fills(turn, "resting", "resting", None, "hit")
    chk("a resting buy: after day 3's close the upturn level is the low 85 x 1.1 = 93.5 - day 4 opens at 90 and reaches it: bought AT 93.5 the day it happens; the same exit",
        f2 == [(4, "in", 93.5), (7, "out", 93.6)], f2)
    notlost = {"buy": [{"when": W(S10, "upturn"), "while": [{"fact": "lost", "not": True}]}], "sell": turn["sell"]}
    f5, _r = fills(notlost, "next_open", "resting")
    chk("a trade fact: before the first trade nothing was lost, so 'not lost' holds - the same first trade", f5 == f1, f5)

    def refused(rule, *ex):
        try:
            Rule("T", rule, E.Execution(*ex))
            return None
        except ValueError as e:
            return str(e)
    state = {"buy": [{"while": [W("sma:3", "price_above")]}], "sell": [{"while": [W("sma:3", "price_below")]}]}
    r1 = refused(state, "resting", "next_open")
    r2 = refused(turn, "next_open", "at_close")
    r3 = refused({"buy": [{"when": W("swingscl:10", "upturn")}], "sell": [{"when": W("swingscl:10", "downturn")}]}, "next_open", "resting")
    r4_ = refused({"buy": [{"while": [W("beta:63", "above", {"num": 1})]}], "sell": state["sell"]}, "next_open", "next_open")
    r5 = refused({"buy": [{"when": W("rsi:14", "cross_up", {"num": 30})}], "sell": turn["sell"]}, "resting", "resting")
    r6 = refused({"buy": [{"on": {"src": S10, "ev": "upturn"}}], "sell": [{"on": {"src": S10, "ev": "downturn"}}]}, "next_open", "next_open")
    chk("refused, each said: a line of conditions alone cannot rest; next open and the close never mix; a swings indicator on the closes acts only at the next open; an indicator reading a benchmark is not on the engine yet; a level's cross has no price to rest at; a rule written before the vocabulary",
        r1 and "cannot rest" in r1 and r2 and "one moment" in r2 and r3 and "next open" in r3 and r4_ and "benchmark" in r4_ and r5 and "cannot rest" in r5 and r6 and "before the rules' vocabulary" in r6, (r1, r2, r3, r4_, r5, r6))

    # ---- THE OLD FOLD'S RIGS, ON THE ENGINE (2026-10-03): its behaviour is the strategy chip's specification
    import swing_strategy as SS

    def mk(rows):
        ds = [d for d in cal.dates if d >= "2023-01-03"][:len(rows)]
        cs = [dict(r, date=d, v=1000, vw=r["c"]) for d, r in zip(ds, rows)]
        return cs, TL.TapeSource({"T": cs}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1000, "vw": c["c"]}] for c in cs})

    def closes(vals):
        return [{"o": v, "h": v, "l": v, "c": v} for v in vals]

    def run_(rule, rows, *ex):
        cs, sr = mk(rows)
        r = run_rule("T", rule, sr, cal, execution=E.Execution(*ex), start=cs[0]["date"], end=cs[-1]["date"])[0]
        return [(b, a, round(px, 4)) for b, a, px, _w in r["fills"]]
    NR = ("next_open", "resting")
    NN = ("next_open", "next_open")
    SWs = "swings:10"
    up, dn, bu, bd = ({"when": W(SWs, e)} for e in ("upturn", "downturn", "breakup", "breakdown"))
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
                                   ("swing turn on the closes", {"buy": [{"when": W("swingscl:10", "upturn")}], "sell": [{"when": W("swingscl:10", "downturn")}]}, "swturncl", NN),
                                   ("swing turn as two states (no event: in while in an up-swing, out while in a down-swing) at the next open", {"buy": [{"while": [W(SWs, "up_swing")]}], "sell": [{"while": [W(SWs, "down_swing")]}]}, "swturn", NN)):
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
    above3 = W("sma:3", "price_above")
    h3 = closes((100, 100, 100, 111, 121, 108, 96, 107, 118, 105))
    r0 = run_(turn10, h3, *NR)
    r1 = run_({"buy": [dict(up, **{"while": [above3]})], "sell": [dn]}, h3, *NR)
    chk("AND with a value, by hand: up-turns on bars 3 and 7 (the plain rule enters at bars 4 and 8); at bar 3 the close before, 100, is not above its SMA(3) 100, at bar 7 the close before, 96, is below its 108.3 - both refused",
        [f[0] for f in r0 if f[1] == "in"] == [4, 8] and r1 == [], (r0, r1))
    below3 = W("sma:3", "price_below")
    r2 = run_({"buy": [dict(up, **{"while": [below3]})], "sell": [dn]}, h3, *NR)
    chk("the mirror: 'the close before BELOW its SMA(3)' takes the bar-7 turn (96 < 108.3; in at bar 8) and refuses bar 3", [f[0] for f in r2 if f[1] == "in"] == [8], r2)
    h3b = [dict(c) for c in h3]; h3b[7] = {"o": 140, "h": 140, "l": 140, "c": 140}
    r2b = run_({"buy": [dict(up, **{"while": [below3]})], "sell": [dn]}, h3b, *NR)
    chk("NO LOOK-AHEAD: the event candle's own close does not reach the decision - bar 7 at 140 instead of 107 leaves the entry at bar 8", [(f[0], f[1]) for f in r2b][:1] == [(8, "in")], r2b)
    r3 = run_({"buy": [dict(up, **{"while": [W("sma:3", "price_above", neg=True)]})], "sell": [dn]}, h3, *NR)
    r3u = run_({"buy": [dict(up, **{"while": [W("sma:9", "price_above", neg=True)]})], "sell": [dn]}, h3, *NR)
    chk("NOT: 'not (the close before above its SMA)' takes both turns; a value not known yet satisfies nothing, negated or not", [f[0] for f in r3 if f[1] == "in"] == [4, 8] and r3u == [], (r3, r3u))
    lost = {"fact": "lost"}
    seq = zz([1.5, 1.5, 4, 4, 1.5, 4])
    ra = run_({"buy": [dict(up, **{"while": [dict(lost, **{"not": True})]}), dict(bu, **{"while": [lost]})], "sell": [dn]}, seq, *NR)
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
        run_({"buy": [dict(up, **{"while": [lost]})], "sell": [dn]}, seq, *NR) == [] and run_({"buy": [dict(up, **{"while": [{"fact": "paid"}]})], "sell": [dn]}, seq, *NR) == []
        and len(run_({"buy": [dict(up, **{"while": [dict(lost, **{"not": True})]})], "sell": [dn]}, seq, *NR)) >= 2)
    st6 = [{"o": o, "h": max(o, c), "l": min(o, c), "c": c} for o, c in ((100, 100), (100, 100), (100, 100), (101, 106), (107, 109), (108, 99), (98, 97), (97, 104), (105, 108))]
    st_rule = {"buy": [{"while": [above3]}], "sell": [{"while": [below3]}]}
    ro = run_(st_rule, st6, *NN)
    rc = run_(st_rule, st6, "at_close", "at_close")
    chk("lines with no when at the next open: close 106 > SMA 102 on bar 3 -> in at bar 4's open 107; 99 < 104.7 on bar 5 -> out at bar 6's open 98; 104 > 100 on bar 7 -> in at bar 8's open 105",
        ro == [(4, "in", 107.0), (6, "out", 98.0), (8, "in", 105.0)], ro)
    chk("...and at the close, judged a minute before it on the candle so far: in at 106 (bar 3), out at 99 (bar 5), in at 104 (bar 7)", rc == [(3, "in", 106.0), (5, "out", 99.0), (7, "in", 104.0)], rc)
    dl_ = {}
    w3 = SwingWords(SWs)
    for i, c in enumerate(tape):
        e = w3.step(c).get("upturn")
        if e is not None:
            dl_[i] = e[1]["delay"]
    dls = sorted(set(dl_.values())); cut_ = dls[len(dls) // 2]
    rd = run_({"buy": [dict(up, **{"while": [{"fact": "delay", "op": "<=", "r": cut_}]})], "sell": [dn]}, tape, *NR)
    chk("an event's own fact: 'up-turn with delay <= %d bars' enters only on such turns, and there are turns it refuses (delays on this tape: %s)" % (cut_, dls),
        len(dls) > 1 and rd and all(dl_[f[0] - 1] <= cut_ for f in rd if f[1] == "in") and len([f for f in rd if f[1] == "in"]) < len(t_in), rd[:4])
    mixed = {"buy": [dict(up, **{"while": [below3]}), bu], "sell": [dn]}
    T_ = len(tape) * 2 // 3
    full = run_(mixed, tape, *NR); part = run_(mixed, tape[:T_ + 1], *NR)
    chk("causal: the fills up to bar t are the same whether the tape ends at t or runs on", [f for f in full if f[0] <= T_] == part and len(part) >= 4, (len(full), len(part)))
    rv, av, wvv = ValueWords("rangepct:21~/~wiggle"), ValueWords("rangepct:21"), ValueWords("wiggle")
    ser = [(rv.step(c), av.step(c), wvv.step(c)) for c in tape]
    hot = W("rangepct:21~/~wiggle", "above", {"num": 1.0})
    rq = run_({"buy": [dict(up, **{"while": [hot]})], "sell": [dn]}, tape, *NR)
    chk("a ratio is a value like any other: rangepct 21 / wiggle equals the two machines divided candle by candle, and 'on up-turn while the ratio is above 1' enters only where the ratio at the close before the turn was above 1",
        all((r is None) == (a is None or w is None) and (r is None or abs(r - a / w) < 1e-12) for r, a, w in ser) and len(rq) >= 2
        and all(ser[f[0] - 2][0] is not None and ser[f[0] - 2][0] > 1.0 for f in rq if f[1] == "in"), rq[:4])

    # ---- THE INDICATORS' OWN WORDS (2026-10-05): each kind, by hand or against the indicator's own machine
    hx = closes((10, 10, 10, 12, 9, 13, 13, 13))
    rx = run_({"buy": [{"when": W("sma:3", "price_cross_up")}], "sell": [{"when": W("sma:3", "price_cross_down")}]}, hx, *NN)
    chk("a price line's cross, by hand (closes 10 10 10 12 9 13, SMA(3) 10, 10.67, 10.33, 11.33): the price crosses above on bar 3 (10 <= 10, 12 > 10.67) -> in at bar 4's open 9; below on bar 4 (9 < 10.33) -> out at bar 5's open 13; above again on bar 5 -> in at bar 6's open 13",
        rx == [(4, "in", 9.0), (5, "out", 13.0), (6, "in", 13.0)], rx)
    import numpy as _np
    rxn = run_({"buy": [{"when": W("sma:3", "price_cross_up")}], "sell": [{"when": W("sma:3", "price_cross_down")}]},
               [{k: _np.float64(v) for k, v in c.items()} for c in hx], *NN)
    chk("the same prices as numpy numbers (a cluster's line is one) make the same trades: every word answers Python's True or False", rxn == rx, rxn)
    mv = [(ValueWords("macd:3,6,3", "line"), ValueWords("macd:3,6,3", "sig"))]
    ms = [tuple(v.step(c) for v in mv[0]) for c in tape]
    mup = {i for i in range(1, len(ms)) if None not in ms[i][:2] + ms[i - 1][:2] and ms[i - 1][0] <= ms[i - 1][1] and ms[i][0] > ms[i][1]}
    mdn = {i for i in range(1, len(ms)) if None not in ms[i][:2] + ms[i - 1][:2] and ms[i - 1][0] >= ms[i - 1][1] and ms[i][0] < ms[i][1]}
    rm = run_({"buy": [{"when": W("macd:3,6,3", "cross_up_signal")}], "sell": [{"when": W("macd:3,6,3", "cross_down_signal")}]}, tape, *NN)
    chk("MACD's line crossing its signal, against MACD's own machine: entries the open after an up-cross, exits after a down-cross, the first entry after the first up-cross (%d fills)" % len(rm),
        len(rm) >= 6 and all((f[0] - 1) in (mup if f[1] == "in" else mdn) for f in rm) and rm[0][0] - 1 == min(mup), (rm[:4], sorted(mup)[:4]))
    rh = run_({"buy": [{"while": [W("macd:3,6,3", "above_signal"), W("macd:3,6,3", "above_zero")]}], "sell": [{"while": [W("macd:3,6,3", "above_signal", neg=True)]}]}, tape, *NN)
    hot_ = [i for i in range(len(ms)) if None not in ms[i] and ms[i][0] > ms[i][1] and ms[i][0] > 0]
    chk("MACD's conditions alone: in at the open after a close where the line was above its signal and above zero, out after one where it was not above its signal; the first entry follows the first such close - against the machine (%d fills)" % len(rh),
        len(rh) >= 4 and all((ms[f[0] - 1][0] > ms[f[0] - 1][1] and ms[f[0] - 1][0] > 0) if f[1] == "in" else not (ms[f[0] - 1][0] > ms[f[0] - 1][1]) for f in rh)
        and rh[0][0] - 1 == hot_[0], (rh[:4], hot_[:4]))
    sst = {"buy": [{"while": [W(S10, "up_swing")]}], "sell": [{"while": [W(S10, "down_swing")]}]}
    nds = {"buy": [{"while": [W(S10, "down_swing", neg=True)]}], "sell": [{"while": [W(S10, "down_swing")]}]}
    f6, _r = fills(sst, "next_open", "next_open")
    f7, _r = fills(nds, "next_open", "next_open")
    chk("a swing's state, by hand: day 2 confirms the first turn, a down-turn (a down-swing); day 4 confirms the low 85 as an up-turn - in an up-swing -> in at day 5's open (95); day 7 confirms the high 104 - a down-swing -> out at day 8's open (93); before the first turn there is no state, so 'not in a down-swing' buys nothing on days 0 and 1 and makes the same trades",
        f6 == [(5, "in", 95.0), (8, "out", 93.0)] and f7 == f6, (f6, f7))
    rsi_w = ValueWords("rsi:3")
    rs = [rsi_w.step(c) for c in tape]
    rup = {i for i in range(1, len(rs)) if None not in (rs[i], rs[i - 1]) and rs[i - 1] <= 60 < rs[i]}
    rr = run_({"buy": [{"when": W("rsi:3", "cross_up", {"num": 60})}], "sell": [{"when": W("rsi:3", "cross_down", {"num": 40})}]}, tape, *NN)
    chk("a level's cross of a number, against RSI's own machine: every entry the open after RSI(3) went from at-or-below 60 to above it (%d fills)" % len(rr),
        len(rr) >= 4 and all((f[0] - 1) in rup for f in rr if f[1] == "in") and rr[0][0] - 1 == min(rup), (rr[:4], sorted(rup)[:4]))
    vs = {sp_: vocabulary(sp_) for sp_ in ("macd:3,6,3", "sma:20", "rsi:14", "swings:10", "rsi:14d", "swings:0", "beta:63", "boll:20,2")}
    chk("the editor's words are what the engine reads: MACD, a price line, a level and swings speak their family's words; a period with a unit (no spec: an indicator is fed a count of candles), an automatic turn size and a benchmark are refused, each said by its reader; an indicator with no words gets none",
        [vs[k]["family"] for k in ("macd:3,6,3", "sma:20", "rsi:14", "swings:10")] == ["macd", "price_line", "level", "swings"]
        and "no unit" in vs["rsi:14d"]["refused"] and "auto k" in vs["swings:0"]["refused"] and "benchmark" in vs["beta:63"]["refused"] and vs["boll:20,2"] is None, vs)
    # AN INDICATOR ON ANOTHER SOURCE, READ BY A RULE (2026-10-06): S's weekly line read on T's daily candles - never inside S's week
    wd = [d for d in cal.dates if "2025-03-03" <= d <= "2025-04-04"]                  # five whole weeks, Mon .. Fri
    s_close = {0: 10.0, 1: 12.0, 2: 11.0, 3: 13.0, 4: 13.0}
    wk_of = {d: k // 5 for k, d in enumerate(wd)}
    tape2 = {"T": [{"date": d, "o": 50.0, "h": 50.0, "l": 50.0, "c": 50.0, "v": 1000, "vw": 50.0} for d in wd],
             "S": [{"date": d, "o": s_close[wk_of[d]], "h": s_close[wk_of[d]], "l": s_close[wk_of[d]], "c": s_close[wk_of[d]], "v": 1000, "vw": s_close[wk_of[d]]} for d in wd]}
    src2 = TL.TapeSource(tape2, {(n, d): [{"t": cal.open(d), "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": 1000, "vw": r["c"]}] for n in tape2 for d, r in ((r["date"], r) for r in tape2[n])})
    rs = {"buy": [{"while": [W("sma:2~sS/1W", "price_above")]}], "sell": [{"while": [W("sma:2~sS/1W", "price_below")]}]}
    wall_fills = lambda r_: [(XT.wall(f["t"]), f["side"]) for f in r_["result"].fills]
    r2 = run_rule("T", rs, src2, cal, execution=E.Execution("next_open", "next_open"), start=wd[0], end=wd[-1])[0]
    got2 = wall_fills(r2)
    chk("A RULE READS ANOTHER SOURCE ONLY WHERE IT IS COMPLETE: S's weekly close against its 2-week SMA (week 2: 12 > 11, week 3: 11 < 11.5, week 4: 13 > 12) on T's daily chart - the rule reads weeks alone, so it decides at each week's last close (2026-10-07) and acts at the next open of a week: bought at the open after week 2, sold after week 3, bought again after week 4; never inside a week",
        got2 == [(wd[10] + " 09:30", "BUY"), (wd[15] + " 09:30", "SELL"), (wd[20] + " 09:30", "BUY")] and r2["strategy"].res == "1W", got2)
    # ...AND ITS EVENTS ARE THE CANDLE'S IN WHICH THEY HAPPEN: T begins trading after S - S's past is not an event on T's first day
    dd = [d for d in cal.dates if d >= "2025-03-03"][:12]
    s_cl = [100, 100, 110, 121, 110, 99, 99, 110, 121, 121, 121, 121]   # 5 % turns on the closes: up on day 2, down on day 4, up on day 7
    row = lambda d, v: {"date": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 1000, "vw": float(v)}
    tape3 = {"S": [row(d, v) for d, v in zip(dd, s_cl)], "T": [row(d, 50) for d in dd[5:]]}
    src3 = TL.TapeSource(tape3, {(n, r["date"]): [{"t": cal.open(r["date"]), "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": 1000, "vw": r["c"]}] for n in tape3 for r in tape3[n]})
    w3 = SwingWords("swingscl:5")
    ups = [k for k, r in enumerate(tape3["S"]) if "upturn" in w3.step(dict(r))]
    rs3 = {"buy": [{"when": W("swingscl:5~sS", "upturn")}], "sell": [{"when": W("swingscl:5~sS", "downturn")}]}
    r3 = run_rule("T", rs3, src3, cal, execution=E.Execution("next_open", "next_open"), start=dd[5], end=dd[-1])[0]
    got3 = [(tape3["T"][b]["date"], a) for b, a, px, _w in r3["fills"]]
    chk("A SOURCE'S EVENT IS THE CANDLE'S IN WHICH IT HAPPENS: S turns up on day 2 and on day 7 (its own reader), T trades from day 5 - \"buy when S's swings turn up\" buys T at day 8's open; the turn of day 2 (and the down-turn of day 4) are S's past on T's first day, never read as events then",
        ups == [2, 7] and got3 == [(dd[8], "in")], (ups, got3))
    # ...AT AN INTRADAY SIZE (2026-10-07): S's hourly SMA 2 read on T's days. At the close the day's last hour (15:30 - 16:00) is over;
    # a decision a minute before the close (15:49) sees the hours through 15:30 alone
    hd = [d for d in cal.dates if d >= "2025-03-03"][:7]
    s_last = {3: 12.0, 5: 8.0}                                            # S's last hour of day 3 closes at 12, of day 5 at 8; every other hour at 10
    hv = lambda n, k, b: (s_last.get(k, 10.0) if b == 6 else 10.0) if n == "S" else 50.0
    tape4 = {n: [{"date": d, "o": hv(n, k, 0), "h": max(hv(n, k, b) for b in range(7)), "l": min(hv(n, k, b) for b in range(7)), "c": hv(n, k, 6), "v": 7000, "vw": hv(n, k, 6)}
                 for k, d in enumerate(hd)] for n in ("S", "T")}
    min4 = {(n, d): [{"t": cal.open(d) + 60 * b, "o": hv(n, k, b), "h": hv(n, k, b), "l": hv(n, k, b), "c": hv(n, k, b), "v": 1000, "vw": hv(n, k, b)} for b in range(7)]
            for n in ("S", "T") for k, d in enumerate(hd)}
    src4 = TL.TapeSource(tape4, min4)
    rs4 = {"buy": [{"while": [W("sma:2~sS/1h", "price_above")]}], "sell": [{"while": [W("sma:2~sS/1h", "price_below")]}]}
    r4 = run_rule("T", rs4, src4, cal, execution=E.Execution("next_open", "next_open"), start=hd[0], end=hd[-1])[0]
    got4, got5 = wall_fills(r4), wall_fills(run_rule("T", rs4, src4, cal, execution=E.Execution("at_close", "at_close"), start=hd[0], end=hd[-1])[0])
    chk("A RULE READS AN INTRADAY SOURCE AS IT STOOD, AT ITS HOURS (2026-10-07: it reads hours alone, so it decides at each hour's close on T's daily chart): at day 3's last hour S (12) is above its 2-hour average (11) - the session's close, so bought at day 4's open; day 4's first hour (10) is below (11) - sold at the next open of an hour, 10:30; day 5's last hour (8) below (9) holds nothing; day 6's first hour (10) above (9) - bought at 10:30",
        got4 == [(hd[4] + " 09:30", "BUY"), (hd[4] + " 10:30", "SELL"), (hd[6] + " 10:30", "BUY")] and r4["strategy"].res == "60m", got4)
    chk("...and a decision a minute before each hour's close sees S's hours through the hour before alone (the hour under way is never read): each of those trades one hour later, at the close of the hour after",
        got5 == [(hd[4] + " 10:30", "BUY"), (hd[4] + " 11:30", "SELL"), (hd[6] + " 11:30", "BUY")], got5)
    # is below its 2-hour average, on T's daily chart. The rule steps hourly (the sell's size); the buy line is read only at day closes.
    d4 = [d for d in cal.dates if d >= "2025-03-03"][:4]
    s_h = {0: [10] * 7, 1: [12] * 7, 2: [9] + [14] * 6, 3: [14] * 7}           # S's hourly closes; its daily closes 10, 12, 14, 14
    hrow = lambda n, k, b: float(s_h[k][b]) if n == "S" else 50.0
    tape5 = {n: [{"date": d, "o": hrow(n, k, 0), "h": max(hrow(n, k, b) for b in range(7)), "l": min(hrow(n, k, b) for b in range(7)), "c": hrow(n, k, 6), "v": 7000, "vw": hrow(n, k, 6)}
                 for k, d in enumerate(d4)] for n in ("S", "T")}
    min5 = {(n, d): [{"t": cal.open(d) + 60 * b, "o": hrow(n, k, b), "h": hrow(n, k, b), "l": hrow(n, k, b), "c": hrow(n, k, b), "v": 1000, "vw": hrow(n, k, b)} for b in range(7)]
            for n in ("S", "T") for k, d in enumerate(d4)}
    rs5 = {"buy": [{"while": [W("sma:2~sS/1D", "price_above")]}], "sell": [{"while": [W("sma:2~sS/1h", "price_below")]}]}
    r5 = run_rule("T", rs5, TL.TapeSource(tape5, min5), cal, execution=E.Execution("next_open", "next_open"), start=d4[0], end=d4[-1])[0]
    got6 = wall_fills(r5)
    chk("EACH LINE AT ITS OWN WORDS' CLOSES: day 1's close puts S (12) above its 2-day average (11) - bought at day 2's open; day 2's first hour (9 < 10.5) sells at 10:30; the buy, still true as of day 1, is not read again until day 2's close (14 > 13) - bought back at day 3's open, never at 11:30",
        got6 == [(d4[2] + " 09:30", "BUY"), (d4[2] + " 10:30", "SELL"), (d4[3] + " 09:30", "BUY")] and r5["strategy"].res == "60m", got6)
    dres = [decision_res(r_, cr_) for r_, cr_ in ((rs5, "1D"), (rs4, "1D"), (rs, "1D"), ({"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"while": [W("sma:2~sSPY/4h", "price_below")]}]}, "1D"),
                                                   ({"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"when": W("swingscl:5", "downturn")}]}, "15m"), ({"buy": [{"while": [W("sma:2~sSPY/1W", "price_above")]}], "sell": [{"while": [W("sma:2", "price_below")]}]}, "1D"))]
    try:
        decision_res({"buy": [{"while": [W("sma:2~sSPY/15m", "price_above")]}], "sell": [{"while": [W("sma:2", "price_below")]}]}, "10m")
        nodiv = None
    except ValueError as e_:
        nodiv = str(e_)
    chk("THE DECISION SIZE IS THE FINEST ITS WORDS READ, a word without a source reading the chart's: S's day and hour -> 60m; hours alone -> 60m; weeks alone -> 1W; the chart's day and SPY's 4 hours -> 240m; the chart's alone on a 15-minute chart -> 15m; SPY's week and the chart's day -> 1D; 10- and 15-minute candles, whose closes are not each other's, refused",
        dres == ["60m", "60m", "1W", "240m", "15m", "1D"] and nodiv is not None and "10 and 15" in nodiv, (dres, nodiv))
    sw6 = {"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"when": W("swingscl:5", "downturn")}]}
    chk("a swing event on the chart's own candles rests only while the rule steps at the chart's size: alone, both sides can; beside an hourly word the rule steps hourly and reads it through the chart's finished days, which give no level inside the hour - neither side rests",
        facts(sw6, "1D")[1:] == (True, True) and facts(dict(sw6, sell=[{"when": W("swingscl:5", "downturn")}, {"while": [W("sma:2~sSPY/1h", "price_below")]}]), "1D")[1:] == (False, False), facts(sw6, "1D"))
    vs_ = vocabulary("swingsclwig20:2~sSPY/1W")
    chk("the editor's words for an indicator on another source: its family's, read by the engine's own reader on the source - at an intraday size too",
        vs_ and vs_.get("family") == "swings" and [w[0] for w in vs_["while"]] == ["up_swing", "down_swing"] and (vocabulary("sma:3~sSPY/1h") or {}).get("family") == "price_line", vs_)
    cl_ = [c["c"] for c in tape]
    sma_ = lambda n, k: sum(cl_[k - n + 1:k + 1]) / n if k >= n - 1 else None
    xs = {"up": set(), "dn": set()}
    for k in range(1, len(cl_)):
        a0, b0, a1, b1 = sma_(3, k), sma_(8, k), sma_(3, k - 1), sma_(8, k - 1)
        if None not in (a0, b0, a1, b1):
            if a1 <= b1 and a0 > b0:
                xs["up"].add(k)
            if a1 >= b1 and a0 < b0:
                xs["dn"].add(k)
    exp_, pos_ = [], False
    for k in range(len(cl_) - 1):
        if not pos_ and k in xs["up"]:
            exp_.append((k + 1, "in")); pos_ = True
        elif pos_ and k in xs["dn"]:
            exp_.append((k + 1, "out")); pos_ = False
    gx = run_({"buy": [{"when": W("sma:3", "cross_up", {"src": "sma:8"})}], "sell": [{"when": W("sma:3", "cross_down", {"src": "sma:8"})}]}, tape, *NN)
    chk("TWO LINES CROSSING, by hand: SMA 3 crossing above SMA 8 buys at the next open, crossing below sells - every fill the open after a cross worked out from the closes (%d fills)" % len(gx),
        len(gx) >= 6 and [(f[0], f[1]) for f in gx] == exp_ and all(f[2] == round(tape[f[0]]["o"], 4) for f in gx), (gx[:6], exp_[:6]))
    m3, m6 = ValueWords("rsi:3"), ValueWords("rsi:6")
    r36 = [(m3.step(c), m6.step(c)) for c in tape]
    lup = {k for k in range(1, len(r36)) if None not in r36[k] + r36[k - 1] and r36[k - 1][0] <= r36[k - 1][1] and r36[k][0] > r36[k][1]}
    rl = run_({"buy": [{"when": W("rsi:3", "cross_up", {"src": "rsi:6"})}], "sell": [{"when": W("rsi:3", "cross_down", {"src": "rsi:6"})}]}, tape, *NN)
    chk("A LEVEL AGAINST ITS OWN KIND: RSI 3 crossing above RSI 6, against each RSI's own machine - every entry the open after an up-cross, the first after the first (%d fills)" % len(rl),
        len(rl) >= 4 and all((f[0] - 1) in lup for f in rl if f[1] == "in") and rl[0][0] - 1 == min(lup), (rl[:4], sorted(lup)[:4]))
    wcl = [50, 52, 55, 53, 51, 48, 46, 49, 54, 58, 60, 57, 53, 50, 47, 45, 48, 52, 56, 59, 61, 58, 54, 50, 47]   # T's closes over five whole weeks
    tape6 = {"T": [row(d, v) for d, v in zip(wd, wcl)]}
    src6 = TL.TapeSource(tape6, {("T", r["date"]): [{"t": cal.open(r["date"]), "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": 1000, "vw": r["c"]}] for r in tape6["T"]})
    rs6 = {"buy": [{"when": W("sma:2", "cross_up", {"src": "sma:2~s/1W"})}], "sell": [{"when": W("sma:2", "cross_down", {"src": "sma:2~s/1W"})}]}
    r6 = run_rule("T", rs6, src6, cal, execution=E.Execution("next_open", "next_open"), start=wd[0], end=wd[-1])[0]
    got7 = [(b, a, px) for b, a, px, _w in r6["fills"]]
    chk("A DAILY LINE AGAINST A WEEKLY ONE, by hand: T's 2-day average against its own 2-week average (weekly closes 51, 58, 47, 59, 47 - each week counted once its Friday has closed: 54.5 from day 9, 52.5 from day 14, 53 from day 19). Day 17 (50) is at or below 52.5, day 18 (54) above it - an up-cross, bought at day 19's open (59); day 22 (56) above 53, day 23 (52) below - sold at day 24's open (47). The rule decides daily (the finer of the two)",
        got7 == [(19, "in", 59.0), (24, "out", 47.0)] and r6["strategy"].res == "1D", got7)
    bad7 = refused({"buy": [{"when": W("sma:2", "cross_up", {"src": "sma:2~sS/1W"})}], "sell": [{"when": W("sma:2", "cross_down", {"src": "sma:2~sS/1W"})}]}, "next_open", "next_open")
    ok7 = refused({"buy": [{"when": W("sma:2~sS", "cross_up", {"src": "sma:2~sS/1W"})}], "sell": [{"when": W("sma:2~sS", "cross_down", {"src": "sma:2~sS/1W"})}]}, "next_open", "next_open")
    chk("the engine judges two lines against the chart's security: T's line against S's weekly one is refused, saying they do not measure the same thing; S's daily line against S's weekly one is a rule",
        bad7 is not None and "do not measure the same thing" in bad7 and ok7 is None, (bad7, ok7))
    mv_ = [(sp_, (vocabulary(sp_, "T") or {}).get("measures")) for sp_ in ("sma:20", "ema:5~sS/1W", "rsi:14", "atr:14", "macd:3,6,3", "swings:10")]
    chk("the editor learns what each line measures on the chart: a price line its security's price (the chart's, or its source's), RSI its own kind, the ATR in its security's price; MACD and swings nothing to compare",
        mv_ == [("sma:20", ("price", "T")), ("ema:5~sS/1W", ("price", "S")), ("rsi:14", ("rsi",)), ("atr:14", ("atr", "T")), ("macd:3,6,3", None), ("swings:10", None)], mv_)
    # and the trade stayed open - the schedule held settled days alone): T's 5-minute closes rise all of day A (settled); day B is under way,
    # its minutes through 10:44 - 200 .. 205, then 150 in the 10:00 - 10:05 candle
    ub = [d for d in cal.dates if d >= "2025-03-03"][:2]
    blk = {ub[0]: [100.0 + k for k in range(78)], ub[1]: [200.0, 201.0, 202.0, 203.0, 204.0, 205.0] + [150.0] * 9}
    mrow = lambda d, k, j, c: {"t": cal.open(d) + 5 * k + j, "o": c, "h": c, "l": c, "c": c, "v": 100, "vw": c}
    mins_b = {("T", d): [mrow(d, k, j, c) for k, c in enumerate(blk[d]) for j in range(5)] for d in ub}
    day_a = {"date": ub[0], "o": 100.0, "h": 177.0, "l": 100.0, "c": 177.0, "v": 7800, "vw": 140.0}
    rb = {"buy": [{"while": [W("sma:2", "price_above")]}], "sell": [{"while": [W("sma:2", "price_below")]}]}

    class Settled(TL.TapeSource):                                                 # the schedule as it was: settled days alone
        def under_way(self, name):
            return None
    runs_b = [run_rule("T", rb, src_(({"T": [day_a]}), mins_b), cal, execution=E.Execution("next_open", "next_open"), res="5m", start=ub[0], end=ub[1])[0]
              for src_ in (TL.TapeSource, Settled)]
    gb, gs = (wall_fills(r_) for r_ in runs_b)
    last_end = runs_b[0]["strategy"].cols["t_end"][-1]
    chk("THE SESSION UNDER WAY IS A SESSION: bought at day A's 09:40 open (101 above its 2-candle average at 09:40); day B's 10:00 - 10:05 candle closes at 150, below its average 177.5 - sold at 10:05, inside the session under way; no candle is read past its data (the last stepped ends at 10:45); with the settled days alone the trade stays open",
        gb == [(ub[0] + " 09:40", "BUY"), (ub[1] + " 10:05", "SELL")] and [f[2] for f in runs_b[0]["fills"]] == [102.0, 150.0] and gs == [(ub[0] + " 09:40", "BUY")]
        and last_end == cal.open(ub[1]) + 75, (gb, gs, last_end))
    full_b = dict(mins_b)
    full_b[("T", ub[1])] = [mrow(ub[1], k, j, (blk[ub[1]] + [150.0] * 78)[k]) for k in range(78) for j in range(5)]   # day B's every minute, through 15:59 - its day not settled
    r5c = run_rule("T", rb, TL.TapeSource({"T": [day_a]}, full_b), cal, execution=E.Execution("next_open", "next_open"), res="5m", start=ub[0], end=ub[1])[0]
    r1d = run_rule("T", rb, TL.TapeSource({"T": [day_a]}, full_b), cal, execution=E.Execution("next_open", "next_open"), res="1D", start=ub[0], end=ub[1])[0]
    chk("THE CLOSE BELONGS TO THE SETTLED SESSION: day B under way with every minute through 15:59 - the 5-minute rule's last decision is the 15:50 - 15:55 candle's (the 15:55 - 16:00 one ends at the close, judged once the day settles), and the daily rule decides at day A's close alone (at B's close it would act on day A's candle)",
        r5c["strategy"].cols["t_end"][-1] == cal.close(ub[1]) - 5 and r1d["result"].decisions == 1, (r5c["strategy"].cols["t_end"][-1] - cal.open(ub[1]), r1d["result"].decisions))
    asked = []

    class Counting(TL.TapeSource):                                                # the feed's minutes per name cost an ask: who asks for them
        def under_way(self, name):
            asked.append(name)
            return TL.TapeSource.under_way(self, name)
    run_rule("T", rb, Counting({"T": [day_a]}, full_b), cal, execution=E.Execution("next_open", "next_open"), res="1D", start=ub[0], end=ub[1])
    n_daily = len(asked)
    run_rule("T", rb, Counting({"T": [day_a]}, full_b), cal, execution=E.Execution("next_open", "next_open"), res="5m", start=ub[0], end=ub[1])
    chk("ONLY A STRATEGY DECIDING INSIDE A SESSION ASKS FOR THE SESSION UNDER WAY: the daily rule (it decides at closes alone) never asks - over hundreds of names the Strategy pane asked each one's minutes and never settled; the 5-minute rule asks",
        n_daily == 0 and len(asked) > 0, (n_daily, len(asked)))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
