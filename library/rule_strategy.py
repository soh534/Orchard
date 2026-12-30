"""THE STRATEGY CHIP ON THE ENGINE (2026-10-03; the cleanup's fill step - one fill law; 2026-10-05: the indicators' own words): a rule
written in what the indicators on the chart can say (library/rules.py: buy lines and sell lines - a when and while conditions per line, OR
between lines, AND inside, NOT per condition; each indicator family's words, rules.WORDS) run by the engine:
it reads only through the door, one closed candle at a time, and places the orders its stated execution gives its wants; the matcher fills
them. Nothing here prices a fill.

  ITS WORDS, ONE CLOSED CANDLE AT A TIME. A swings indicator's four events (SwingWords: the swings indicator's structure - the zigzag at k x
  its unit, library/stepwise.py - turns and breaks together); any other indicator's values (its own
  machine from indicators.REGISTRY fed each candle as it closes - a machine reads its bars in order, so a value is what was known at that
  close; MACD's line and signal; an indicator that reads a benchmark beside the stock is refused by name until the door carries one); a
  swings indicator's STATE (the swing its structure is in: up from the close that confirms an up-turn to the close that confirms the next
  down-turn, down the reverse, none before its first turn). EACH LINE AT ITS OWN CANDLES: every value is kept
  candle by candle at the line's own candles - one per candle of the rule's own size, one per candle a line on another source or size is
  fed (Sourced) - and the decision steps mark where each line stood; a side reads its line AT ONE MOMENT - its OFFSET (-k: the k-th of its
  own candles before the one it stands at) or at entry - OR AS THE HIGHEST / LOWEST OVER A STRETCH - its last n ending at its offset, or
  since entry (every candle from the one the buy filled in) - so "1 back" of a 1-day line read in a 15-minute rule is the trading day
  before; a row ON EACH OF ITS LAST n CANDLES is read n times, both sides stepped back one of their own candles each time. A cross read at the close before an event compares it with the close before that. A value not known yet makes a word neither
  true nor false: it satisfies nothing, negated or not.
  THE EXITS (an ATR breakout): EACH LINE ACTS BY ITS OWN EXECUTION (lines_of: execution.Lines, the one law) - a stop sold at
  the next open beside a target resting at its level; a decision sells the largest share any firing sell line asks (a line saying none:
  all that remains). THE POSITION IS THE BOOK'S (matcher.position, last_closed): its entry price, the share sold, when the buy was decided
  and filled, the last trade's result - read at each decision, never kept here. AT ENTRY a line reads the last of its own candles ended
  when the buy was decided. A LINE RESTS where one of its rows is the traded security's candle reaching a level - its high above, its low
  below the object as known at the decision; at an entry decision the sell lines are priced for the position it opens (nothing sold, its
  entry price its fill), so a target at the entry + 2.25 x the ATR at entry rests from the fill itself (matcher.Child's delta).
  A NUMBER PER A CANDLE SIZE: a row whose line is an amount over its candle's trading time (rules.per_chain) compares
  it with its number times the line's SHARE of that size's candle - each candle of the line kept with its own share beside its value (its
  trading minutes over the minutes of the candles of that size it lies in), built through the same averages the line is (an SMA 30 of
  volume against the SMA 30 of the shares): on candles of the size named the share is 1 and the number itself is compared. The share is
  the calendar's fact (exchange_time.share): each candle's computed once in the process, never at a decision.
  A LINE AGAINST ANOTHER LINE: a word's object may be another line comparable with it (rules.comparable, judged
  against the chart's security) - read as any value is, at its own candles (another size or source through Sourced), so EMA 50 daily
  crosses above SMA 200 daily when it was at or below it at the last close and above it at this one; the rule checks at the finest of the
  two lines' sizes (both are its words' sizes).
  ITS EXECUTION (library/execution.py - entry and exits, the unclear minute where one can happen):
    resting    a line's event rests as an order at its level from the decision before (a buy: a stop on the way up, a limit on the
               way down; a sell the other way) while the line's conditions hold at that close - only where every line of that side
               has an event: a line of conditions alone has no level to rest at (execution.Execution.check refuses it)
    next_open  at a close a line fires when its event happened on that candle - its conditions as known at the close before, when the
               event was armed - or, a line of conditions alone, when they hold at that close; bought or sold at the next open
    at_close   the same a minute before the close, on the candle so far (the words stepped on a copy with it); at the close
  A strategy decides at one moment: next_open and at_close never mix. A swings chip on the closes or the VWAP: the next open only.
  THE RULE DECIDES AT THE CLOSES OF THE CANDLES ITS WORDS READ (a condition decides on the latest candle of its own
  size, and the next open it acts at is that size's next open): a word reads its source's
  candle size (~s<T>/<RES>) or, without one, the chart's; the rule steps at the finest of them (decision_res - every other size's closes
  are among that one's: candles are cut from their session's open and the session's close ends them all) and reads each line only at the
  closes of its own words' candles (Rule._due). So a sell on SPY's hourly swings decides at the hour's close and sells at the next open
  of an hour - the next minute (the day's last hour: the next session's open) - and a buy on the chart's daily MACD decides at the day's
  close and buys at the next day's open. A word without a source reads the chart's size even when the rule steps finer (read through
  Sourced, as a word on another source is). There is no rule-wide candle size to choose.
  WHEN THE EXITS REST, the entry carries them: the sell lines' levels as of the entry's decision, live from the fill, one cancelling
  the others. THE BOOK'S LINES (2026-10-18): the candles held (the closes of that size's candles since the buy filled - matcher.position's
  fill) and the last trade's gain in percent (matcher.last_closed) - before the first trade there is none, which is known: a row on its
  gain is false, its negation true (a value not known yet is another thing). EVENT FACTS: delay = candles from the pivot to the candle that confirms it (a turn) / from the broken level's confirmation
  to the break (a break) - for a resting order, as it is if the next candle confirms it.
  A LINE MOVES ONE SIGNED POSITION (rules: a line's act): the state at a close is flat, held long or held short. Flat, an entering buy line
  that fires buys and an entering sell line that fires sells short (both at one close: nothing), the universe asked for either; held long,
  the leaving sell lines act; held short, the leaving buy lines act, the mirror - the share bought back the largest any firing line asks,
  the resting ones at their levels, one group. An entering line never fires while anything is held, a leaving line never on the other
  side's position, so a name goes from long to short in two opens. An entry carries its own side's exits from its fill (a buy the leaving
  sell lines, a sale short the leaving buy lines). The position's lines read the same for a short: its entry price is the price it was
  sold at, the candles held and since entry count from that fill, the share sold is the share bought back, and the last trade's gain is
  the mirror of the price's move (trades.gain: its side times the move).

  decision_res(rule, chart_res)               the candle size the rule steps at: the finest its words read
  lines_facts(rule, chart_res) what each line's execution rests on: (the lines ending their candle, the lines with a level)
  lines_of(rule, chart_res)   the rule's execution, each line's, checked
  Rule(name, rule, chart_res)                        the strategy; run_rule(...) one run

Run: python rule_strategy.py"""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import bisect
import collections
import copy as _copy
import hashlib
import json
import sys

import candle_strategy as CS
import execution as E
import indicators as I
import matcher as M
import rules as RL
import simulate as S
import stepwise as SW
import swings as _sw
import trades as TRD
import exchange_time as XT
from memo import Memo

UP = ("upturn", "breakup")                                    # the events on the way up: a buy rests as a stop, a sell as a limit


def _up(o, lvl):
    return o if o >= lvl else lvl


def _down(o, lvl):
    return o if o <= lvl else lvl


class SwingWords:
    """A swings chip's four events, one candle at a time - the swings indicator's structure (the zigzag at k x the unit, the
    unit on the real ranges, the breaks of the last confirmed levels as known at the previous close)."""

    def __init__(self, spec):
        name, ps = I.parse_spec(spec)
        if not _sw.is_name(name):
            raise ValueError("a rule's event source is a swings chip, not %s" % I.spoken(spec))
        q = _sw.parse(name)
        if q["entry"] != "swings":
            raise ValueError("a rule's swing source is a swings chip, not %s" % I.spoken(spec))
        k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
        if k == 0:
            raise ValueError("an automatic turn size (auto k) is not written for the engine yet: %s" % I.spoken(spec))
        self.spec, self.q, self.k = spec, q, k
        self.closes = q["basis"] in ("cl", "vw")
        self.unit = (SW.AtrUnit() if q["sunit"] == "atr" else SW.WiggleUnit(window=q["swin"])) if q["sunit"] in ("atr", "wig") else None
        self.zz = SW.ZigZag()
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
        u = self.unit.update(rh, rl, rc) if self.unit is not None else None
        t = (u * self.k if u is not None else None) if self.unit is not None else self.k / 100.0   # the unit as of this close: the size an extreme this candle makes carries
        v = self.zz.update(h, l, t)
        if v is not None:
            if v["hi"]:
                self.khi = len(piv) - 1
                self.side = -1
                ev["downturn"] = (_down(o, v["lvl"]), {"delay": v["conf"] - v["i"]})
            else:
                self.klo = len(piv) - 1
                self.side = 1
                ev["upturn"] = (_up(o, v["lvl"]), {"delay": v["conf"] - v["i"]})
        return ev

    def levels(self):
        """Each event's level for the next candle, as known at this close: {event: (level, {"delay": n if that candle makes it})}."""
        out = {}
        i = self.i + 1
        z = self.zz
        dn, up = z.levels()                                       # each at its own extreme's size
        if dn is not None:
            out["downturn"] = (dn, {"delay": i - z.hiI})
        if up is not None:
            out["upturn"] = (up, {"delay": i - z.loI})
        piv = z.piv
        if self.khi is not None and self.khi != self.bU:
            out["breakup"] = (piv[self.khi]["px"], {"delay": i - piv[self.khi]["conf"]})
        if self.klo is not None and self.klo != self.bD:
            out["breakdown"] = (piv[self.klo]["px"], {"delay": i - piv[self.klo]["conf"]})
        return out


class ValueWords:
    """Any line-like chip's value, one candle at a time: its own machine (indicators.REGISTRY), or a ratio of two."""

    def __init__(self, src, col=None):
        self.src, self.col, self.m = src, col, None
        if I.split_ratio(src) is not None:                                 # a ratio of two lines: the one builder's machine (2026-10-20)
            if col is not None:
                raise ValueError("a ratio draws one line, not %s" % col)
            self.m, self.kind, self.out = I.line_machine(src)
            return
        name, ps = I.parse_spec(src)
        if name in I.SERIES_FN:
            raise ValueError("%s says events, not a value" % I.spoken(src))
        if name in I.BENCH_NEEDS:
            raise ValueError("%s reads a benchmark beside the stock - not written for the engine yet (the door carries the stock alone)" % I.spoken(src))
        if name not in I.REGISTRY:
            raise ValueError("no indicator %s" % I.spoken(src))
        self.m, self.kind, outs, bare = I.machine(src)                     # the one builder: an indicator of another line comes with its source's machine
        self.out = I._pick(src, outs, bare, col)                           # the fact (src, its output): the one it names, or the bare one

    def step(self, c):
        return I._feed(self.m, self.kind, c)[self.out]


def _sel():
    import selection
    return selection


def _sourced(spec):
    """An indicator on another source (another ticker, a set candle size - the ~s tag, indicators.split_source), a universe's line
    (breadth, 2026-10-20: never the chart's own series), or a ratio one side of which is a universe's or a group's fact."""
    return I.split_source(spec)[0] != spec or I.universe_line(spec) is not None or _fact_side(spec) or I.is_each(spec)


MEMBER_SIGN = "~member:"                                                   # a member's line on the door: the each's spelling, then the member it is read for


def member_series(spec, name, col=None):
    """A MEMBER'S LINE AS THE DOOR SERVES IT: each(L) read by a rule for the member `name` - the value the group's chart draws for that member
    (group_line.each), under one name the maker serves (engine_chart.chart_rule) and Sourced reads; a place read from the bottom the same
    chip's other end (group_facts.end_series)."""
    import group_facts as _gf
    if I.extreme_of(spec) is not None:                                    # THE HIGHEST OR THE LOWEST AMONG THE MEMBERS is one fact of the group: one series under one key, read by every member's rule alike
        return _gf.end_series(spec + MEMBER_SIGN + "across", col or "top")
    return _gf.end_series(spec + MEMBER_SIGN + str(name), col or "top")


def member_specs(rule):
    """THE MEMBER'S LINES A RULE READS: [(each spec, the end a place is read from)] - a rule reading any is a rule of the member, run for each
    member on a group's chart."""
    out = []
    for c in _clauses(rule):
        for d in _sides(c):
            if "src" in d and I.is_each(d["src"]):
                col = "bottom" if (d is c and RL.family(c["src"]) == "rank" and c.get("what") in FROM_BOTTOM) else "top"
                if (d["src"], col) not in out:
                    out.append((d["src"], col))
    return out


def _fact_side(spec):
    """A RATIO WITH A SIDE THAT LIVES ELSEWHERE THAN THE NAME'S CANDLES: one side of it, at any depth, a universe's or a group's fact (the
    geometric average of the others of its group among them). Written with no size it reads the rule's candles: the line the chart draws
    as the chart, the same written form - each side read where it lives, the fact for the rule's own security through the door."""
    rt = I.split_ratio(spec)
    if rt is None:
        return False
    for p_ in rt[1:]:
        side = I._OPERAND.match(p_).group(1)
        if I.universe_line(side) is not None or _fact_side(side):
            return True
    return False


def _reads(c):
    """The candle lines a clause reads: its indicator and, where its object is another line, that line and the line added to it - the
    position's lines are the book's facts, read at each decision, not candles."""
    o = c.get("obj") or {}
    out = [c["src"]] + ([o["src"]] if "src" in o else []) + ([o["add"]["src"]] if o.get("add") else [])
    return [x for x in out if not RL.book_line(x)]


def _held_sizes(c, chart_res):
    """The candle sizes a clause's candles-held lines count (their closes are where a row on them can turn true)."""
    o = c.get("obj") or {}
    return {word_res(x, chart_res) for x in [c["src"]] + ([o["src"]] if "src" in o else []) if RL.book_line(x) == "position:held"}


def word_res(src, chart_res):
    """The candle size a word reads: its source's (~s<T>/<SIZE>) or, without one, the chart's."""
    return I.split_source(src)[2] or chart_res


def read_sizes(rule, chart_res):
    """Every candle size the rule's words read, the finer first - the chart's when it reads none."""
    held = {r for c in _clauses(rule) for r in _held_sizes(c, chart_res)}   # the candles a candles-held line counts: their closes are where it can turn true
    board = {rule["board"]["size"], rule["board"]["reset"]} if rule.get("board") else set()   # a board reads its heights' candles and decides at its reset's
    return CS.finer_first(XT.Calendar.xnys(), ({word_res(s_, chart_res) for c in _clauses(rule) for s_ in _reads(c)} | held | board) or {chart_res})


def own_res(rule):
    """THE RULE'S OWN CANDLE SIZE WITHOUT A CHART (2026-11-03, the books made with the world): decision_res when every word names the candles it
    reads; None when a word reads the chart's (its book is the chart's to ask)."""
    if rule.get("board"):
        return decision_res(rule, None)
    sizes = [word_res(s_, None) for c in _clauses(rule) for s_ in _reads(c)] + [r for c in _clauses(rule) for r in _held_sizes(c, None)]
    if not sizes or any(s_ is None for s_ in sizes):
        return None
    return decision_res(rule, sizes[0])


def decision_res(rule, chart_res):
    """The candle size the rule's own words are stepped at (see the module head): the finest any of its words reads - the chart's when it
    has none. Every other size it reads must be made of it (exchange_time.nests: its candles lie inside theirs), else refused."""
    cal = XT.Calendar.xnys()
    sizes = read_sizes(rule, chart_res)
    if rule.get("board"):
        return sizes[0]                                                  # its book is marked at the finest it reads; a height read at a reset's close is the door's last closed candle, whatever the two sizes
    for r in sizes[1:]:
        if not XT.nests(cal, sizes[0], r):
            raise ValueError("a rule reads candles of %s and %s: the %s candles are not made of %s ones - read sizes that lie inside each other" % (sizes[0], r, r, sizes[0]))
    return sizes[0]


NO_RULE_SIZE = "this strategy was saved with its own candle size, which strategies no longer have (each line now checks at the candles it reads) - remove it (✕) and add it again"


def checks_note(rule, chart_res):
    """What the chart says about when a rule decides, where it is not simply at each of the chart's candles: the sizes its words read."""
    sizes = read_sizes(rule, chart_res)
    if sizes == [chart_res]:
        return None
    return "decides each line at the close of the candles it reads (" + ", ".join(XT.words(r) for r in sizes) + ") and acts at the next open"


def _external(src, res, chart_res):
    """A word read through Sourced: one on another source, or one on the chart's candles when the rule steps at another size."""
    return _sourced(src) or chart_res != res


class Sourced:
    """AN INDICATOR ON ANOTHER SOURCE, READ BY A RULE (a market filter, such as "while SPY's weekly swings are up"): its
    own reader (SwingWords / ValueWords on the base spec) fed that source's candles - another ticker's, at a set candle size or the
    rule's - through the door, each once it has ended by the moment the rule steps (candle_strategy.Closed, the one reading of a series:
    a candle once it has ended, never one not over): the one rule the chart draws by (candles.known_index), so the rule reads what the
    chart shows there. A source is read from its first trading day (an indicator reads as much as it needs). advance() gives the
    values of the candles it fed, one per candle with its end: the line's own candles (Rule keeps them)."""

    def __init__(self, spec, col=None, rule_res=None, own=None, members=False):
        base, tk, sres = I.split_source(spec)
        self.tk, self.sres = tk, sres or rule_res
        self.swing = RL.family(base) == "swings"
        self.pair, self.outers, self._buf, self.line = None, [], ({}, {}), None
        if I.is_each(spec):                                               # A MEMBER'S LINE (each): the value the group's chart draws for the member this rule runs for, served on the door (member_series), fed as closes
            if self.swing or (col is not None and not (RL.family(spec) == "rank" and col == "bottom")):
                raise ValueError("a member's line is a value: %s" % I.spoken(spec))
            self.line = member_series(spec, own, col)
            self.m, self.feed, self.side, self.ev = None, None, None, {}
            return
        ul = I.universe_line(spec)
        if ul is not None:                                                # A UNIVERSE'S LINE (breadth, 2026-10-20): fed through the door under its own name, an indicator of it stepped over its values
            import group_facts as _gf
            import rank as _rk
            place = RL.family(ul[1]) == "rank"
            if self.swing or (col is not None and not (place and col == "bottom")):
                raise ValueError("a universe's line is a value: %s" % I.spoken(spec))
            self.line = ul[1] + "~s" + (tk or own or "") if (_rk.is_spec(ul[1]) or "~g" in ul[1] or I.LINEAGE_RANK in ul[1]) else ul[1]   # A RANK, or a group's fact (2026-10-23), is read for a security: the tagged one, else the run's own name
            self.line = _gf.end_series(self.line, col or "top")             # A PLACE FROM THE BOTTOM: the same chip's other end, its own series on the door
            self.outers = I.outers_of(reversed(ul[0]))                  # the indicators of it, inside out: stepped on its values (indicators.over)
            self.m, self.feed, self.side, self.ev = None, None, None, {}
            return
        if members and col is None and not self.swing and RL._reads_candles(base) and RL.group_take(base) != "line":   # A LINE OF WHOLE CANDLES ON A GROUP'S INSTRUMENT (2026-11-03, R6): its members', served by the source tagged with the instrument, its values fed as closes (one a group cannot take refused by name; its open is its own)
            self.line = base + "~s" + (tk or own)
            self.m, self.feed, self.side, self.ev = None, None, None, {}
            return
        rt = I.split_ratio(spec)
        after = rt is None and base != spec                               # A TAG AFTER A LINE OVER A RATIO IS EACH SIDE'S (indicators._tagged): the ratio of its base, each side at the line's own size
        rt = I.split_ratio(base) if after else rt
        if rt is not None and (len(I.securities(spec)) > 1 or _fact_side(base if after else spec)):   # A RATIO OF TWO SOURCES (2026-10-20), at any depth: each side read where it lives - a universe's or a group's fact among them, read for this security through the door
            if self.swing or col is not None:
                raise ValueError("a ratio of two sources is a value: %s" % I.spoken(spec))
            pair = []
            for p in rt[1:]:
                m_ = I._OPERAND.match(p)
                pair.append(Sourced(m_.group(1), m_.group(2), self.sres if after else rule_res, own))
            self.pair = tuple(pair)
            self.dist = I.ratio_sep(spec) == I.DIST_SEP                       # a distance of the two (2026-10-21)
            self.outers = I.outers_of(reversed(rt[0]))                  # the indicators of the ratio, inside out: stepped on its values (indicators.over)
            self.m = None
            return
        self.m = SwingWords(base) if self.swing else ValueWords(base, col)
        self.feed, self.side, self.ev = None, None, {}

    def advance(self, door, name, t, t_end):
        """Feed the source's candles ended by `t_end` (the moment the rule steps): a value line's value at each of them, in order (its own
        candles); the swing events of those that ended after `t` (its last step - on its first, its own candle's start) are this step's -
        what ended before is history: on a rule's first candle (a chart that begins after its source) the source's past is stepped
        through, never read as an event now."""
        if self.line is not None:                                        # a universe's line: its closes, in order, through the indicators of it
            if self.feed is None:
                self.feed = CS.Closed(self.line, self.sres)
            got = self.feed.upto(door, t_end)
            return list(zip(I.over(self.outers, [c["c"] for c in got]), [c["t_end"] for c in got]))
        if self.pair is not None:                                        # two sources: each side's values by its candle's end; the ratio at the ends both have (one size: the same ends when both traded), in order
            ba, bb = self._buf
            for side, buf in zip(self.pair, (ba, bb)):
                for v, e in side.advance(door, name, t, t_end):
                    buf[e] = v
            ends = sorted(set(ba) & set(bb))
            vals = list(zip(I.over(self.outers, [I.two_lines(ba.pop(e), bb.pop(e), self.dist) for e in ends]), ends))   # the one division (indicators.two_lines), the indicators of it on its values
            for buf in (ba, bb):                                             # a side's candle the other never had (it did not trade): not a ratio, dropped once the other has moved past it
                for e in [e for e in buf if ends and e < ends[-1]]:
                    buf.pop(e)
            return vals
        if self.feed is None:
            self.feed = CS.Closed(self.tk or name, self.sres)
        self.ev = {}
        vals = []
        for c in self.feed.upto(door, t_end):
            if self.swing:
                e = self.m.step(c)
                if c["t_end"] > t:
                    self.ev.update(e)
                self.side = self.m.side
            else:
                vals.append((self.m.step(c), c["t_end"]))
        return vals

def _value_keys(c):
    """The values a clause reads: [(spec, column)] - MACD's line and signal, any other line's own and the line its word compares it with
    (a swings indicator's state is its structure's, SwingWords.side)."""
    f = RL.family(c["src"])
    if f == "macd":
        return [(c["src"], col) for col in ("line", "sig")]
    if f not in ("line", "rank"):                                   # a rank is a value too (2026-10-21): a place against a count
        return []
    if f == "rank" and c.get("what") in FROM_BOTTOM:                   # a place counted from the bottom: the same chip's other end
        return [(c["src"], "bottom")]
    return [(s_, None) for s_ in _reads(c)]


def _sides(c):
    """A clause's sides: the row's own, its object's when it is a line, the line added to it."""
    o = c.get("obj") or {}
    return [c] + ([o] if "src" in o else []) + ([o["add"]] if o.get("add") else [])


def _spans(rule):
    """How far back each side a rule's rows read reaches into its own candles: [(offset, n)] - its stretch ending at its offset (a moment:
    one candle), stepped back by a row held on each of its last candles."""
    out = []
    for c in _clauses(rule):
        back = c.get("each", 1) - 1
        for d in _sides(c):
            out.append((d.get("offset", 0) - back, d.get("n", 1)))
    return out


def _whole_keys(c):
    """The value keys a clause reads at entry or since entry - kept whole, with each candle's end: MACD's line and signal, any other
    line's, its object's, its added line's."""
    out = []
    for d in _sides(c):
        if d.get("at") == "entry" or d.get("since") == "entry":
            out += [(d["src"], col) for col in ("line", "sig")] if RL.family(d["src"]) == "macd" else [(d["src"], None)]
    return out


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


def group_word(spec):
    """HOW A GROUP'S ROW TAKES A LINE, the one word the menu reads (2026-11-04): {"take": 'line' | 'sum' | 'mean', "form": the row's spec} or {"refused": the words}. The line must be one a rule can
    read at all. What a group takes is the line's, whichever group, so one answer serves every group: the form holds {T} where the group's tag goes, the one spelling of every line a group takes: its value of
    that line, its close being its line itself."""
    try:
        take = RL.group_take(spec)
    except ValueError as e:
        return {"refused": str(e)}
    return {"take": take, "form": "group{T}" if spec == "close" else "gvalue{T}(%s)" % spec}


def vocabulary(spec, chart=None):
    """What a rule can say with an indicator, as the engine reads it (2026-10-05) - the one list the editor offers: its family's words
    (rules.vocabulary) and what it measures on the chart `chart` (rules.measures: the editor offers as a word's line the other indicators
    that measure the same), {"refused": why} when the engine cannot read it (an automatic turn size, a benchmark beside the stock - each said
    by the reader that refuses it, in words - a line the language cannot read among them), or None when it speaks no words."""
    try:
        spec = I.written(I.resolve(spec))                               # ONE SPELLING: a line asked in any of its spellings (a saved line by its name, a machine over each(L)) is read in the one the rule is decoded to
        v = RL.vocabulary(spec)
        if v is None:
            return None
        v["member"] = I.is_each(spec)                                   # a line drawn for each member of the group on view: a rule reads it for the member (the subject 'the member')
        try:
            v["why_rank"] = RL.rank_refusal(spec)                     # THIS LINE'S RANK AMONG ITS PEERS: why it says nothing (a price level), None when it says something - of this line, never of its machine's usual
        except ValueError as e:
            v["why_rank"] = str(e)
        ext = I.extreme_of(spec)
        if ext is not None:                                           # THE HIGHEST OR THE LOWEST AMONG THE MEMBERS of a line that keeps each name's share price is refused by its one owner, in its words
            no = RL.across_refusal(ext[1], ext[0])
            if no:
                return {"refused": no}
        if v["member"]:                                               # THE SAME LAW ACROSS THE MEMBERS: why the highest or the lowest among the members of this line says nothing (it keeps each name's share price), None when it says something - of this line, asked of the one owner (rules.across_refusal)
            v["why_across"] = RL.across_refusal(I.split_of(I.split_source(spec)[0])[1])
        v["measures"] = RL.measures(spec, chart)
        v["units"] = RL.units(spec, chart)                            # what may be added to it (+ k x line, 2026-10-17)
        timed, chain = RL.per_chain(spec, chart)
        v["per"], v["perOk"] = timed, chain is not None              # its number is counted per a candle size (2026-10-18) - and can be
        if RL.book_line(spec):
            return v                                                # the book's line: read from the book, nothing to feed
        if _sourced(spec):
            for s_, col in (_value_keys({"src": spec}) or [(spec, None)]):
                Sourced(s_, col, own="a member" if I.is_each(s_) else None)   # a member's line: read for whichever member the rule runs for
        else:
            if v["family"] == "swings":
                SwingWords(spec)
            for s_, col in _value_keys({"src": spec}):
                ValueWords(s_, col)
    except ValueError as e:
        return {"refused": str(e)}
    return v


def _reaching(c, part):
    """IS THIS ROW THE TRADED SECURITY'S CANDLE REACHING A LEVEL (2026-10-17): its high above / crossing above the object, or its low below /
    crossing below it - the candle's own high or low (no other ticker), read where it stands (no offset, no at entry, no stretch): the
    price path itself, which an order resting at the object's level meets the moment it is reached. 'up' / 'down', or None."""
    if not isinstance(c, dict) or "src" not in c or "fact" in c or c.get("not") or any(k in c for k in RL.READING + ("each",)):
        return None
    base, tk, _res = I.split_source(c["src"])
    if tk or base not in ("high", "low") or "src" not in (c.get("obj") or {}) and "num" not in (c.get("obj") or {}):
        return None
    if base == "high" and c["what"] in ("above", "cross_up"):
        return "up"
    if base == "low" and c["what"] in ("below", "cross_down"):
        return "down"
    return None


def _trigger(ln, ext):
    """A line's level to rest at: ("swing", its when) - a swing event on the rule's own candles - or ("reach", the row, up | down) - its one
    row reaching a level; None when it has none (a line of conditions alone is judged at a close)."""
    wh = ln.get("when")
    if wh is not None and RL.family(wh["src"]) == "swings":
        return ("swing", wh, None) if not ext(wh["src"]) else None   # a swing event read through Sourced has no level in this name's prices
    rows = [c for c in ([wh] if wh is not None else []) + list(ln.get("while") or []) if _reaching(c, None)]
    return ("reach", rows[0], _reaching(rows[0], None)) if len(rows) == 1 else None


def lines_facts(rule, chart_res="1D", chart=None):
    """WHAT EACH LINE'S EXECUTION RESTS ON, on a chart of `chart_res` candles (2026-10-17): (end_input - the lines that read a swings
    indicator on its own candles fed the closes or the VWAP, known only when the candle ends; levels - the lines with a level known before
    the candle trades: a swing event of the rule's own candles, or one row of the traded security's candle reaching a level). The rows are
    checked here (rules.check_rows) and every source they name is read, so a bad one fails now; `chart` = the chart's security, against
    which two lines compared are judged comparable."""
    RL.check_rows(rule, chart)
    res = decision_res(rule, chart_res)
    ext = lambda s_: _external(s_, res, chart_res)
    swing, value = _sources(rule)
    closes = {s: SwingWords(s).closes for s in swing if not ext(s)}
    for s in swing:
        if ext(s):
            Sourced(s)
    for s, col in value:
        Sourced(s, col) if ext(s) else ValueWords(s, col)
    end_input, levels = set(), set()
    for side in ("buy", "sell"):
        for i, ln in enumerate(rule[side]):
            reads = {c["src"] for c in ([ln["when"]] if ln.get("when") is not None else []) + [c for c in ln.get("while") or [] if "src" in c]}
            if any(closes.get(s_) for s_ in reads):
                end_input.add((side, i))
            if _trigger(ln, ext) is not None:
                levels.add((side, i))
    return end_input, levels


def lines_of(rule, chart_res="1D", chart=None):
    """THE RULE'S EXECUTION (2026-10-17): each line's own, and the unclear minute - checked against the rule's facts (execution.Lines.check:
    the one law)."""
    RL.check(rule, chart)
    end_input, levels = lines_facts(rule, chart_res, chart)
    return E.Lines(tuple(ln["exec"] for ln in rule["buy"]), tuple(ln["exec"] for ln in rule["sell"]), frozenset(RL.entering(rule)), rule.get("unclear")).check(end_input, levels)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _out_side(q):
    """THE SIDE WHOSE LEAVING LINES MOVE A POSITION OF SIGN q BACK TOWARD NOTHING: a long's sell lines, a short's buy lines."""
    return "sell" if q > 0 else "buy"


FILL = object()                                                     # the position an entry decision opens: nothing held yet, its entry price its fill, not known yet


class InFill(tuple):
    """A LEVEL AS A LINE IN THE FILL: the value fill x scale + delta, of the fill the entry decision's order will make - not known at the
    decision, carried as its line to the attached order the fill prices (matcher.Child: scale, delta). The entry price is the line (1, 0);
    a line plus k x another is the line of their sum."""
    __slots__ = ()

    def __new__(cls, scale, delta):
        return tuple.__new__(cls, (float(scale), float(delta)))

    @property
    def scale(self):
        return self[0]

    @property
    def delta(self):
        return self[1]


AT_FILL = InFill(1.0, 0.0)                                         # the fill itself


def _plus(b, k, a):
    """b + k x a, either side a number or a line in the fill: a line in the fill when either is one."""
    if isinstance(b, InFill) or isinstance(a, InFill):
        bs, bd = (b.scale, b.delta) if isinstance(b, InFill) else (0.0, b)
        as_, ad = (a.scale, a.delta) if isinstance(a, InFill) else (0.0, a)
        return InFill(bs + k * as_, bd + k * ad)
    return b + k * a


def _fill_prints(src, name):
    """IS THIS LINE A PRICE THE FILL IS A PRINT OF: a candle's own price (rules.CANDLE_PARTS - its open, high, low or close, at any candle size)
    that measures the traded security's price (rules.measures - however its source is spelled: none, or the security's own id) - the only
    lines whose stretch since entry holds the fill when nothing else of it is known yet."""
    part = I.split_source(src)[0]
    return RL.CANDLE_PARTS.get(part) == "price" and RL.measures(src, name) == RL.measures(part, name)   # the row's line measures what the same part measures on the traded security: one unit, one security (rules._security)
NO_TRADE = object()                                                 # the last trade's gain before the first trade: there is none, which is known
NO_MEMBER = "each member's line is read by a rule for each member, on a group's chart: a name's chart has one name and no members"
FROM_BOTTOM = ("bottom", "notbottom", "enter_bottom", "leave_bottom")                               # a place's words read from its bottom end (rules.WORDS["rank"])


def _stepped(c, j):
    """A row read j of its own candles further back (a row held on each of its last n candles, 2026-10-18): every side's offset - a
    moment's, a stretch's end - stepped back j; a side read at entry stays there."""
    def back(d):
        if d.get("at") == "entry":
            return d
        d = dict(d)
        off = d.get("offset", 0) - j
        if off:
            d["offset"] = off
        else:
            d.pop("offset", None)
        return d
    out = back({k: v for k, v in c.items() if k != "each"})
    o = out.get("obj")
    if isinstance(o, dict) and "src" in o:
        out["obj"] = back(o)
        if o.get("add"):
            out["obj"]["add"] = back(o["add"])
    return out


class Worth:
    """THE VALUE OF A POSITION (the position's value, rules.BOOK position:value / group:value): the money held in its legs as bought, every
    entry the same money - 100 at the position's entry (the first fill while nothing of the subject is held, measured from that fill), and
    at each close times (the legs' equity now / the same legs' equity at the close before), a leg counted over every candle it was held
    in: the candle it filled in from its fill, the candle it left in up to its leaving fill. A leg's equity is 1 at its fill and
    1 + sign x (price / fill - 1) after; a share given back stays at what it was given back for until the leg is wholly out. None while
    nothing is held. No re-balancing, no count of legs, no money: a name is a group of one - the same code for the member's leg and for
    everything a rule holds of a group. Stepped at each close with the books as of that close (the door: a fill after it is not seen)."""

    def __init__(self):
        self.v = None                                               # the value at the last close stepped
        self.legs = {}                                              # instrument -> {"s": sign, "p0": its fill price, "q0": its quantity, "held": the share still held, "bank": what the shares given back are worth, "eq": its equity at the last close}
        self.seen = {}                                              # instrument -> the fills of its book stepped so far
        self.vals, self.ends = [], []                              # the value at each close stepped, and that close's moment
        self.names = []                                             # the names held at each close stepped (a count: 0 while nothing is held)
        self.entry = None                                           # the index (in vals) of the close the position entered in, or None while nothing is held
        self.entry_t = None                                         # the moment of the position's entry fill
        self.stretches = []                                         # WHAT IS HELD TOGETHER: each stretch of consecutive closes over which the legs held do not change, its own value from 100 (see _stretch)

    def step(self, t, fills, price):
        """The value at the close `t`: `fills` {instrument: its book's fills (in order)}, `price(instrument)` its close at t."""
        start, done, left, changed = self._fill(t, fills, len(self.vals))
        if not self.legs:
            self.v, self.entry, self.entry_t = None, None, None
        else:
            for n, lg in self.legs.items():
                lg["eq"] = lg["bank"] + lg["held"] * (1 + lg["s"] * (price(n) / lg["p0"] - 1))
            self.v = self.v * (done + sum(lg["eq"] for lg in self.legs.values())) / start
        self._stretch(left, min(changed) if changed else None, max(changed) if changed else None)
        self.vals.append(self.v)
        self.names.append(len(self.legs))
        self.ends.append(t)
        return self.v

    def through(self, t, fills):
        """WHAT IS HELD TOGETHER AS KNOWN AT A MOMENT BETWEEN CLOSES (2026-12-22): the stretches as of `t`, the fills since the last close
        stepped up to `t` taken - what is held changes at a fill's moment, which is known when it happens, not at the close of the step it
        fell in. A stretch ended by them has its end (t1) and its result (the value at the leaving fills where all was closed, else its last
        value); one begun by them is open from its moment (t0) with no close of its own yet (b before a, no values). The fills are taken
        into a Worth holding only what they change - the legs held, the fills seen of their books, the value, the entry - never the
        history (vals, names, ends): what it costs is the fills since the last close and one shallow dict per stretch, at every count of
        steps. The steps go on as if it was never asked."""
        i = len(self.vals)
        w = Worth()
        w.v, w.entry, w.entry_t = self.v, self.entry, self.entry_t
        w.legs = {n: dict(lg) for n, lg in self.legs.items()}
        w.seen = {n: self.seen.get(n, 0) for n in fills}
        _start, _done, left, changed = w._fill(t, fills, i)
        out = [dict(x_) for x_ in self.stretches]
        if changed:
            held = w._held()
            if Worth._end(out, held, w.entry == i, min(changed), left) is None and held:
                out.append({"a": i, "b": i - 1, "legs": held, "base": None, "vals": [], "result": None, "open": True, "t0": max(changed), "t1": None})
        return out

    @staticmethod
    def _end(stretches, held, new, first, left):
        """THE END OF A STRETCH, one rule for a close stepped and a moment between closes: the open stretch (the last of `stretches`, where
        open) ends where what is held now (`held`) is nothing or other than its legs, or a new position began (`new`); it ends at `first`
        (the first moment that changed what is held) with its result - the value at the leaving fills (`left`) over its base where all was
        closed, else its last value - less 100. Ended in place; -> the open stretch that goes on, or None."""
        cur = stretches[-1] if stretches and stretches[-1]["open"] else None
        if cur is not None and (not held or new or held != cur["legs"]):
            cur["open"] = False
            cur["t1"] = first
            cur["result"] = (100 * left / cur["base"] if left is not None else cur["vals"][-1]) - 100
            return None
        return cur

    def _held(self):
        return sorted([n, "long" if lg["s"] > 0 else "short"] for n, lg in self.legs.items())

    def _fill(self, t, fills, i):
        """The fills since the last step's up to the moment `t` taken into the legs, `i` the index of the close they fall before (a position
        begun by them enters there): -> (the legs' equity at the close before, what the legs
        that left were worth at their leaving fills, the position's value at the fills that closed the last of it or None, the moments
        (trades.moment) of the fills that added or removed a leg)."""
        now = []                                                     # A BOOK'S FILLS COME IN TIME ORDER: those since the last step's, up to this close, each read once (2026-12-16: every fill recounted at every close - a chart's rule over its whole history was quadratic in its candles)
        for n, fs in fills.items():
            k = self.seen.get(n, 0)
            while k < len(fs) and fs[k]["t"] <= t:
                now.append((n, fs[k]))
                k += 1
            self.seen[n] = k
        new = sorted([(f["t"], 0 if self._leaves(n, f) else 1, n, f) for n, f in now], key=lambda x: (x[0], x[1]))   # in time order; at one moment a leaving fill before an entry
        start = sum(lg["eq"] for lg in self.legs.values())          # the legs held at the close before, as they stood then
        done = 0.0                                                   # what the legs that left in this candle were worth at their leaving fills
        left = None                                                  # the position's value at the fills that closed the last of it in this candle
        changed = []                                                 # the moments (trades.moment) of the fills of this step that added or removed a leg: what is held changes at them
        for _t, _o, n, f in new:
            q = f["qty"] * RL.SIDE_OF[f["side"].lower()]
            lg = self.legs.get(n)
            if lg is None:
                changed.append(TRD.moment(f))
                if not self.legs:                                    # nothing of the subject held: a new position, 100 from this fill
                    self.v, start, done, self.entry, self.entry_t = 100.0, 0.0, 0.0, i, f["t"]
                self.legs[n] = {"s": 1 if q > 0 else -1, "p0": f["price"], "q0": abs(q), "held": 1.0, "bank": 0.0, "eq": 1.0}
                start += 1.0
                continue
            share = min(lg["held"], abs(q) / lg["q0"])
            lg["bank"] += share * (1 + lg["s"] * (f["price"] / lg["p0"] - 1))
            lg["held"] -= share
            if lg["held"] <= TRD.FLAT:
                changed.append(TRD.moment(f))
                done += lg["bank"]
                del self.legs[n]
                if not self.legs:
                    left = self.v * done / start
        return start, done, left, changed

    def _stretch(self, left, first, last):
        """WHAT IS HELD TOGETHER IS A STRETCH: the closes over which the legs held (instrument and side) do not change; the close in which they change
        belongs to the stretch that follows. A stretch is its own value, 100 at its base - the position's value at the close before its first
        close, or 100 where the position begins in it - and the position's value over that base at each of its closes. Its result is its last
        value less 100; where it ends because all was closed, the value at the leaving fills (`left`) less 100. Nothing held is no stretch. Called
        in `step` before the close is appended: len(self.vals) is this close's index. WHAT IS HELD CHANGES AT A FILL'S MOMENT: `first` / `last`
        the first and last moment of the step's fills that added or removed a leg (None where none did); a stretch ends (t1) at the first, the
        next begins (t0) at the last, an open one has no end - its place on any chart's candles is by these moments (trades.candle_of), its values by its steps."""
        i = len(self.vals)
        held = self._held()
        new = self.entry == i
        cur = Worth._end(self.stretches, held, new, first, left)
        if not held:
            return
        if cur is None:
            base = 100.0 if new else self.vals[-1]
            self.stretches.append({"a": i, "b": i, "legs": held, "base": base, "vals": [100 * self.v / base], "result": None, "open": True, "t0": last, "t1": None})
            cur = self.stretches[-1]
        else:
            cur["b"] = i
            cur["vals"].append(100 * self.v / cur["base"])
        cur["result"] = cur["vals"][-1] - 100

    def count(self, back, d):
        """THE NAMES HELD as a side reads them at the step `back` before the last, at its offset: how many legs the books as of that close hold,
        0 while nothing is held - a count, known at every close. Before the first close stepped nothing was held: 0."""
        top = len(self.names) - 1 - back + d.get("offset", 0)
        return 0 if top < 0 else self.names[top]

    def _leaves(self, n, f):
        lg = self.legs.get(n)
        return lg is not None and (RL.SIDE_OF[f["side"].lower()] > 0) != (lg["s"] > 0)

    def read(self, back, d):
        """The value as a side reads it at the step `back` before the last: at its offset, or the highest / lowest of its last n ending
        there or since the position's entry (the subject's, not one leg's); None where nothing is held at one of them."""
        top = len(self.vals) - 1 - back + d.get("offset", 0)
        if top < 0:
            return None
        take = d.get("take")
        if take is None:
            vs = [self.vals[top]]
        elif "since" in d:
            if self.entry is None or self.entry > top:
                return None
            vs = self.vals[self.entry:top + 1]
        else:
            if top - d["n"] + 1 < 0:
                return None
            vs = self.vals[top - d["n"] + 1:top + 1]
        if any(v is None for v in vs):
            return None
        return vs[0] if take is None else (max(vs) if take == "highest" else min(vs))


class Rule(CS.CandleStrategy):
    """The strategy chip over one name (see the module head)."""
    drawn = True                                                    # a chart reads its candles (cols); a book's piece does not

    def __init__(self, name, rule, chart_res="1D", member_lines=False):
        ex = lines_of(rule, chart_res, name)
        CS.CandleStrategy.__init__(self, name, decision_res(rule, chart_res), ex)
        self.rule, self.cres = rule, chart_res
        self._members = member_lines                                # the source serves a line of whole candles from the instrument's members (lineage.Instruments)
        self._read = read_sizes(rule, chart_res)
        self.swing_src, self.value_src = _sources(rule)
        self._at_keys = {k for c in _clauses(rule) for k in _whole_keys(c)}   # the lines read at entry or since entry: kept whole, with each candle's end
        self._keep = max([1 - off + n for off, n in _spans(rule)] or [2]) + 2   # each line's own candles kept: the deepest a row reads, from two steps back (a cross at the close before an event)
        self._sizes = {part: [{word_res(s_, chart_res) for c in ([ln["when"]] if ln.get("when") is not None else []) + [c for c in ln.get("while") or [] if "src" in c] for s_ in _reads(c)}
                              | {r for c in ([ln["when"]] if ln.get("when") is not None else []) + [c for c in ln.get("while") or [] if "src" in c] for r in _held_sizes(c, chart_res)}
                              for ln in rule[part]] for part in ("buy", "sell")}   # each line's words' candle sizes, and the candles a candles-held line counts: the closes it is read at
        self._each = {}                                             # a row held on each of its last n candles: its n readings, stepped back (built once)
        self._per = {}                                              # A NUMBER PER A CANDLE SIZE: a line compared with one -> {size: the averages its share goes through}
        for c in _clauses(rule):
            o = c.get("obj") or {}
            if "per" in o:
                self._per.setdefault((c["src"], None), {})[o["per"]] = RL.per_chain(c["src"])[1]
        self._trig = {(side, i): _trigger(ln, self._ext) for side in ("buy", "sell") for i, ln in enumerate(rule[side])}
        self._group = None                                          # what the rule holds of the group, together (Members' Worth): a rule of the member's
        self._listed = None                                         # a list's securities under their records' ids (selection.universe_names, the one definition), read once
        self._name, self._universe = name, rule.get("universe")   # THE UNIVERSE (2026-10-20): a buy only while the name is in it at the decision; a list is static. Plain state, never a closure: the chart's machine cache pickles the machine

    def _ext(self, src):
        return _external(src, self.size, self.cres) or self._of_members(src)

    def _of_members(self, src):
        """A word this rule reads from its instrument's members: a value line of whole candles."""
        return self._members and RL.family(src) == "line" and RL._reads_candles(src)

    def decision_sizes(self):
        """It decides at the ends of every size its words read (each line is read at its own: _due)."""
        return self._read

    def initial_state(self):
        self._begin()
        self._sw = {s: SwingWords(s) for s in self.swing_src if not self._ext(s)}
        self._val = {k: ValueWords(*k) for k in self.value_src if not self._ext(k[0])}
        self._xw = {(s, None): Sourced(s, None, self.cres, own=self._name) for s in self.swing_src if self._ext(s)}   # a word without a source reads the chart's size
        self._xw.update({k: Sourced(k[0], k[1], self.cres, own=self._name, members=self._of_members(k[0])) for k in self.value_src if self._ext(k[0])})
        self._t_step = None                                         # the moment of the step just taken: which lines are read at it (_due)
        self._partial_step = False                                  # the step is a decision before a close, on the candle so far
        self._t_last = None                                         # the moment of the last step: a source's events after it are this step's
        self._door = None
        self._own = {k: {"v": collections.deque(maxlen=self._keep), "n": 0} for k in self.value_src}   # each line's values at its own candles, the newest last, and how many it has had
        self._whole = {k: ([], []) for k in self._at_keys}          # a line read at entry: every value of its own candles and each one's end
        self._at_step = {k: collections.deque(maxlen=3) for k in self.value_src}   # how many each had at the last three steps: where each step stood in its own candles
        for k, sizes in self._per.items():                          # each line's share of a candle of each size it is counted per: kept beside its values
            for size in sizes:
                fk = (k[0], ("per", size))
                self._own[fk] = {"v": collections.deque(maxlen=self._keep), "n": 0}
                self._at_step[fk] = collections.deque(maxlen=3)
                if k in self._whole:
                    self._whole[fk] = ([], [])
        self._perm = {(k, size): I.outers_of(chain) for k, sizes in self._per.items() for size, chain in sizes.items()}   # the line's averages, stepped on its candles' shares (indicators.over)
        self._steps = []                                            # the moments of those closes
        self._shist = {s: [] for s in self.swing_src}               # each swings indicator's state, likewise
        self._ev = {}
        self._i = -1
        self._pos = None                                            # the position the book holds at this decision (matcher.position) - read, never kept
        self._last = None                                           # the last position it closed (matcher.last_closed)
        self._held_q = 0.0                                          # what the fills drawn so far hold, signed: the chart's position column
        self._worth = Worth()                                       # the value of the position in the name, at each step (Worth)
        self._book_fills = []                                       # the book's fills as of this decision: what the value at a step reads (those up to its close)
        self._last_c = None                                         # the last close stepped: a step without a candle of its own values the leg at it
        self.cols = {"date": [], "t": [], "t_end": [], "pos": []}
        self.fl = []                                                # the fills in the chart's words: (bar, in | out, price, why, quantity)
        return {"nf": 0, "buy": False, "short": False, "sell": None}   # what the last close decided for the next open: a buy, a sale short, the share of what is held to give back (1: all that remains)

    # ---- the words, one candle at a time
    def _step(self, c):
        self._i += 1
        ev = {s: w.step(c) for s, w in self._sw.items()}
        self._ev_now = ev
        for s, w in self._sw.items():
            h = self._shist[s]
            h.append(w.side)
            del h[:-3]
        for k, v in self._val.items():
            self._push(k, v.step(c), c["t_end"])
        self._advance_sources(self._t_last if self._t_last is not None else c["t"], c["t_end"])
        self._mark()
        self._last_c = c["c"]
        self._worth.step(c["t_end"], {self.name: self._book_fills}, lambda n: c["c"])
        self._steps.append(c["t_end"])
        del self._steps[:-3]                                    # the moments of the last closes: a held row counts to the one it is read at
        self._ev = ev
        self._t_step = c["t_end"]
        self._t_last = c["t_end"]
        t_close = c.get("t_close") or XT.price_end(self._cal, c["t_end"])
        return {"i": self._i, "date": c.get("date"), "t": c.get("t"), "t_end": c.get("t_end"), "t_close": t_close}

    def _bare(self, now):
        """A STEP WITHOUT A CANDLE OF ITS OWN (2026-10-11): a size its lines read ended at `now` where none of its own did (a 1-day line on a
        15-minute rule ends at midnight) - its sources advanced to now, its own words' values held, the lines due at now read."""
        for s, w in self._sw.items():
            h = self._shist[s]
            h.append(h[-1] if h else w.side)
            del h[:-3]
        ev = {}
        self._advance_sources(self._t_last if self._t_last is not None else now, now, ev)   # its own lines had no candle: they stand where they stood
        self._mark()
        self._worth.step(now, {self.name: self._book_fills}, lambda n: self._last_c)
        self._ev = ev
        self._t_step = now
        self._t_last = now
        return {"i": self._i, "date": self._cal.session_of(now - 1)[0], "t": now, "t_end": now, "t_close": XT.price_end(self._cal, now)}

    def _advance_sources(self, t, t_end, ev=None):
        """Every indicator on another source fed what ended by t_end: a value line's value at each candle it fed kept at its own candles;
        a swings indicator's state appended to its history, its events since t."""
        ev = self._ev_now if ev is None else ev
        for k, x in self._xw.items():                               # an indicator on another source: what it completed by this step
            vals = x.advance(self._door, self.name, t, t_end)
            if x.swing:
                h = self._shist[k[0]]
                h.append(x.side)
                del h[:-3]
                ev[k[0]] = dict(x.ev)
            else:
                for v, te in vals:
                    self._push(k, v, te)

    def _push(self, k, v, t_end):
        """A line's value at a candle of its own, ended at t_end - and, where it is counted per a candle size, that candle's share of one."""
        o = self._own[k]
        o["v"].append(v)
        o["n"] += 1
        if k in self._whole:
            self._whole[k][0].append(v)
            self._whole[k][1].append(t_end)
        for size in self._per.get(k, ()):
            self._push((k[0], ("per", size)), I.over(self._perm[(k, size)], [self._share_of(k[0], t_end, size)])[0], t_end)

    def _share_of(self, src, t_end, size):
        """A CANDLE'S SHARE OF A CANDLE OF `size` (2026-10-18): the trading minutes of the line's candle ended at t_end over the minutes of
        the candle of `size` it lies in - of each it overlaps, its part, added up (a 1-week candle holds five 1-day candles: 5). The
        calendar's fact, asked of the calendar (exchange_time.share: each candle's computed once, in arrays, never at a decision)."""
        import candles as _cn
        res = word_res(src, self.cres)
        got = XT.share(self._cal, int(t_end) - 1, res, size, _cn.FINEST, _cn.SESSION)
        if got is None:
            raise ValueError("a candle of %s ending %s lies in no trading day" % (res, XT.wall(int(t_end))))
        return got

    def _mark(self):
        """The step taken: where each line stands in its own candles."""
        for k, o in self._own.items():
            self._at_step[k].append(o["n"])

    def _words(self):
        return (self._sw, self._val, self._xw, self._own, self._whole, self._at_step, self._shist, self._ev, self._i, self._t_step, self._t_last, self._perm, self._worth, self._last_c)

    def _set_words(self, w):
        self._sw, self._val, self._xw, self._own, self._whole, self._at_step, self._shist, self._ev, self._i, self._t_step, self._t_last, self._perm, self._worth, self._last_c = w

    def _vals(self, k, back, off=0, last=1):
        """A line's values as the step `back` steps before the last (0 = the last) stood: its candle at `off` (0 the one it stood at, -1 the
        one of its own before it) and the last - 1 before that, oldest first; None when one of them is not known."""
        at = self._at_step[k]
        if len(at) <= back:
            return None
        o = self._own[k]
        first, top = o["n"] - len(o["v"]), at[-1 - back] - 1 + off
        out = []
        for j in range(top - last + 1, top + 1):
            if j < 0 or j < first:
                return None
            v = o["v"][j - first]
            if v is None or v != v:
                return None
            out.append(v)
        return out

    def _at_entry(self, k, back):
        """A line AS IT STOOD WHEN THE POSITION WAS ENTERED: the last of its own candles ended by the moment the buy was
        decided (the position's own fact, matcher.position) - at an entry decision, now: [value], or None when not known."""
        p = self._pos
        if p is FILL or p is None or p.get("decided") is None:
            return self._vals(k, back) if p is FILL else None
        vs, ends = self._whole[k]
        j = bisect.bisect_right(ends, int(p["decided"])) - 1
        return [vs[j]] if j >= 0 and vs[j] is not None and vs[j] == vs[j] else None

    def _since(self, k, back, off=0):
        """A line's values SINCE ENTRY (2026-10-18): its own candles from the one the buy filled in (the position's fill, matcher.position)
        to the one at `off` as the step `back` stood - None at an entry decision (nothing since yet), while flat, or when one is not known."""
        p = self._pos
        if p is FILL:                                                # AT THE ENTRY DECISION THE STRETCH IS THE FILL ALONE (the design room's derivation): the fill is the only price of the position there is, and the orders for a candle come from what was known before it
            return [AT_FILL] if (off == 0 and _fill_prints(k[0], self._name)) else None
        if p is None:
            return None
        at = self._at_step[k]
        if len(at) <= back:
            return None
        vs, ends = self._whole[k]
        top = at[-1 - back] - 1 + off
        j0 = bisect.bisect_right(ends, int(p["filled"]))
        out = vs[j0:top + 1] if top >= j0 else []
        return out if out and all(v is not None and v == v for v in out) else None

    def _line(self, src, back, d, col=None):
        """THE VALUE A SIDE READS at the step `back` before the last (2026-10-18): its line at one moment (its offset, at entry) or the
        highest / lowest of a stretch (its last n ending at its offset, since entry); the book's lines - the position's from the book (an
        entry decision's position: nothing sold, its entry price its fill - FILL, nothing held yet), the last trade's gain (NO_TRADE before
        the first). None when not known."""
        bk = RL.book_line(src)
        if bk is not None:
            p = self._pos
            if bk in ("position:value", "group:value"):                # THE POSITION'S VALUE: the leg the rule runs for, or all it holds of the group (Worth)
                w = self._worth if bk == "position:value" else self._group
                return None if (p is FILL and w is self._worth) else w.read(back, d)
            if bk in ("position:names", "group:names"):                 # THE NAMES HELD: the leg the rule runs for (1 or 0), or every leg it holds of the group - a count, 0 while nothing is held
                return (self._worth if bk == "position:names" else self._group).count(back, d)
            if bk == "group:held":
                return self._held(self._group.entry_t, self._steps[-1 - back] if len(self._steps) > back else None, I.split_source(src)[2])
            if bk == "trade:gain":
                r = (self._last or {}).get("result")
                return NO_TRADE if self._last is None else (None if r is None else 100.0 * r)
            if p is None:
                return None
            if bk == "position:sold":
                return 0.0 if p is FILL else p["sold"]
            if bk == "position:held":
                return 0 if p is FILL else self._held(p["filled"], self._steps[-1 - back] if len(self._steps) > back else None, I.split_source(src)[2])
            return AT_FILL if p is FILL else p["entry"]
        if d.get("at") == "entry":
            vs = self._at_entry((src, col), back)
            return None if vs is None else vs[0]
        take = d.get("take")
        if take is None:
            vs = self._vals((src, col), back, d.get("offset", 0), 1)
        elif "since" in d:
            vs = self._since((src, col), back, d.get("offset", 0))
        else:
            vs = self._vals((src, col), back, d.get("offset", 0), d["n"])
        if not vs:
            return None
        if isinstance(vs[0], InFill):
            return vs[0]                                                # since entry at the entry decision: the fill alone
        return vs[0] if take is None else (max(vs) if take == "highest" else min(vs))

    def _object(self, o, back):
        """An object's value at the step `back`: a number, or a line as its side reads it plus k x its added line - at an entry decision a line
        in the fill when either reads the fill (InFill: the entry price + -0.075 x the entry price is the fill x 0.925); None when not known."""
        if "src" not in o:
            return o.get("num")
        b = self._line(o["src"], back, o)
        if b is None or b is NO_TRADE:
            return b
        add = o.get("add")
        if add is None:
            return b
        a = self._line(add["src"], back, add)
        if a is None or a is NO_TRADE:
            return None
        return _plus(b, add["k"], a)

    def _says(self, c, t):
        """A clause's word at the close `t` closes before the last: True, False, or None when a value it reads is not known yet - Python's
        own True and False whatever numbers it compares (a numpy comparison answers numpy's, which `is True` does not take)."""
        f, w = RL.family(c["src"]), c["what"]
        if f == "swings":
            h = self._shist[c["src"]]
            side = h[-1 - t] if len(h) > t else None
            return None if side is None else bool(side > 0 if w == "up_swing" else side < 0)
        if c.get("each", 1) > 1:                                    # ON EACH OF ITS LAST n CANDLES (2026-10-18): read n times, both sides stepped back together
            cs = self._each.get(id(c))
            if cs is None:
                cs = self._each[id(c)] = [_stepped(c, j) for j in range(c["each"])]
            vs = [self._says(cj, t) for cj in cs]
            return None if None in vs else all(vs)
        if f == "macd":                                             # its line against its signal (or zero), at one moment
            up, zero = w in ("cross_up_signal", "cross_up_zero", "above_signal", "above_zero"), w.endswith("_zero")

            def state(back):
                a = self._line(c["src"], back, c, "line")
                b = 0.0 if zero else self._line(c["src"], back, c, "sig")
                if a is None or b is None:
                    return None
                return a > b if up else a < b
        elif f == "rank":                                           # A PLACE IN THE UNIVERSE'S ORDERING against a count (2026-10-21): within the top n = the rank at most n; within the bottom n = its place from the bottom at most n
            o = c.get("obj") or {}
            inside = w in ("top", "enter", "bottom", "enter_bottom")
            end_col = "bottom" if w in FROM_BOTTOM else None

            def state(back):
                a = self._line(c["src"], back, c, end_col)
                b = self._object(o, back)
                if a is None or b is None:
                    return None
                return a <= b if inside else a > b
        else:
            o = c.get("obj") or {}
            up = w in ("cross_up", "above")

            def state(back):
                a = self._line(c["src"], back, c)
                if "per" in o:                                      # a number per a candle size: times the line's share of one at the row's moment
                    f = self._line(c["src"], back, c, ("per", o["per"]))
                    b = None if f is None else o["num"] * f
                else:
                    b = self._object(o, back)
                if a is NO_TRADE or b is NO_TRADE:
                    return False                                    # no trade closed yet - known: a row on its gain is false
                if a is None or b is None or isinstance(a, InFill) or isinstance(b, InFill):
                    return None                                     # an entry price not known yet (the fill to come) decides nothing
                return a > b if up else a < b
        cross = w.startswith("cross_") or w in ("enter", "leave", "enter_bottom", "leave_bottom")
        s0 = state(t)
        if not cross or s0 is None:
            return None if s0 is None else bool(s0)
        s1 = state(t + 1)
        return None if s1 is None else bool(s0 and not s1)

    def _held(self, entry_t, at, res):
        """HOW MANY CANDLES OF `res` (the chart's when none) HAVE CLOSED SINCE THE BUY FILLED at `entry_t`, as of the moment `at`: the candle
        the fill lies in and each one after it, once its end has passed by `at` - counted by the calendar; None while nothing is held."""
        import candles as _cn
        if entry_t is None or at is None:
            return None
        size, cal = res or self.cres, XT.Calendar.xnys()
        s0 = XT.slot_at(cal, int(entry_t), size, _cn.SESSION)
        if s0 is None:
            return None
        n = XT.count(cal, s0[0], int(at), size, _cn.SESSION)
        last = XT.slot_at(cal, int(at) - 1, size, _cn.SESSION)
        return n - 1 if (last is not None and last[1] > int(at)) else n   # the candle under way at `at` has not closed

    def _holds(self, c, t, efacts):
        """One condition read at the close `t` closes before the last. Unknown = not satisfied, negated or not."""
        if "fact" in c:                                             # the moment's delay: the swing event's
            f = (efacts or {}).get("delay")
            if f is None:
                return False
            v = RL.OPS[c["op"]](f, c["r"])
        else:
            v = self._says(c, t)
            if v is None:
                return False
        return (not v) if c.get("not") else v

    def _due(self, part, j):
        """Is line j of a side read at the step just taken: one of its words' candles ended there (or, a decision before a close, its
        close is being decided now) - a line with no word at every step."""
        sizes = self._sizes[part][j]
        t = self._t_step
        if not sizes:
            return True
        if self._partial_step:
            return any(E.decision_time(self._cal, XT.span(self._cal, t, r)[1], True) == t for r in sizes if XT.span(self._cal, t, r) is not None)
        return any((lambda sp: sp is not None and sp[1] == t)(XT.span(self._cal, t - 1, r)) for r in sizes)

    def _due_at(self, part, t):
        """Would a line of the side be read at the moment t, a step ending there?"""
        saved, self._t_step = self._t_step, t
        try:
            return any(self._due(part, j) for j in range(len(self.rule[part])))
        finally:
            self._t_step = saved

    def _firing(self, part, kind, act):
        """The lines of a side doing `act` (enter | leave) and acting `kind` (next_open at a close, at_close before one) that fire on the
        candle just stepped - each read only at its own words' closes (_due): its when happened on it (its conditions as known at the close
        before, when the event was armed), or - a line of conditions alone - they hold at its close."""
        out = []
        for j, ln in enumerate(self.rule[part]):
            if ln["exec"] != kind or RL.act_of(part, ln) != act or not self._due(part, j):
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
                if all(self._holds(c, 1, ef) for c in ln.get("while") or []):
                    out.append(j)
            elif all(self._holds(c, 0, None) for c in ln["while"]):
                out.append(j)
        return out

    def _share(self, side, js):
        """The share of what is held a leaving decision gives back: the largest any firing line of `side` asks (a line saying none: all that
        remains, 1)."""
        return max((self.rule[side][j].get("part", 1.0) for j in js), default=None)

    def _resting(self, side, act):
        """The orders a side's resting lines doing `act` rest for the next candle, as known at this close: (kind, level, why, line) per line
        whose other conditions hold - at its swing event's level, or at the level its reaching row's object stands at (the highest of it for
        the high to reach up to, the lowest for the low to reach down to; an entry decision's may be a line in the fill - InFill)."""
        out = []
        for j, ln in enumerate(self.rule[side]):
            if ln["exec"] != "resting" or RL.act_of(side, ln) != act:
                continue
            kind_, row, way = self._trig[(side, j)]
            if kind_ == "swing":
                lv = self._sw[row["src"]].levels().get(row["what"])
                if lv is None or not all(self._holds(c, 0, lv[1]) for c in ln.get("while") or []):
                    continue
                level, up, why = lv[0], row["what"] in UP, row["what"]
            else:
                if not all(self._holds(c, 0, None) for c in ([ln["when"]] if ln.get("when") is not None else []) + list(ln.get("while") or []) if c is not row):
                    continue
                b = self._object(row.get("obj") or {}, 0)
                if b is None or b is NO_TRADE:
                    continue
                level = b                                               # a level known now - or a line in the fill (InFill)
                up, why = way == "up", "line %d" % (j + 1)
            kind = ("STP" if up else "LMT") if side == "buy" else ("LMT" if up else "STP")
            out.append((kind, level, why, j))
        return out

    # ---- fills, drawn
    def _draw_fill(self, f, i):
        """A fill on the chart's candles: in (it moves the one signed position away from nothing) or out (back toward it), its price and
        quantity (a part given back leaves the rest held)."""
        q = f["qty"] * RL.SIDE_OF[f["side"].lower()]
        if abs(self._held_q) <= TRD.FLAT or (q > 0) == (self._held_q > 0):
            self.fl.append((i, "in", f["price"], "entry", f["qty"]))
        else:
            self.fl.append((i, "out", f["price"], f["why"] or "signal", f["qty"]))
        self._held_q += q
        if abs(self._held_q) <= TRD.FLAT:
            self._held_q = 0.0

    # ---- the decision
    def decide(self, door, book, state):
        self._open(door)
        self._door = door                                           # the run's door: an indicator on another source reads through it
        st = dict(state)
        fills = book.fills[st["nf"]:]
        st["nf"] = len(book.fills)
        self._pos, self._last = M.position(book), M.last_closed(book)   # the position and the last trade: the book's own facts, read at each decision
        self._book_fills = book.fills
        k = 0
        bar = None
        nx = self.ex.moment == "next_open"
        for c in self._new_candles(door):
            bar = self._step(c)
            on_candle = {"t": c["t"], "t_end": c["t_end"]}
            while k < len(fills) and self._in(fills[k], on_candle):
                self._draw_fill(fills[k], bar["i"])
                k += 1
            if nx:
                self._decide_close(st, "next_open")
            if self.drawn:                                          # what the chart draws of a candle: a book's piece holds its own facts, its fills and its state, nothing per candle
                self.cols["date"].append(bar["date"])
                self.cols["t"].append(bar["t"])
                self.cols["t_end"].append(bar["t_end"])
                self.cols["pos"].append(1 if self._held_q > TRD.FLAT else -1 if self._held_q < -TRD.FLAT else 0)   # the one signed position's side: long 1, short -1
        for f in fills[k:]:
            self._draw_fill(f, self._i + 1)
        now = door.now()
        if nx and (bar is None or bar["t_end"] != now) and any(self._due_at(p, now) for p in ("buy", "sell")):
            bar = self._bare(now)                                    # a size its lines read ended now where none of its own candles did
            self._decide_close(st, "next_open")
        if bar is None and nx:
            return S.Decision(state=st)
        if not nx:
            saved = _copy.deepcopy(self._words())
            pc = self._partial(door)
            pbar = self._step(pc)
            self._t_step, self._partial_step = door.now(), True
            self._decide_close(st, "at_close")
            place = self._orders(st, pbar, book)
            self._set_words(saved)
            self._partial_step = False
        else:
            place = self._orders(st, bar, book)
        return S.Decision(place=tuple(place), cancel=True, state=st)

    def _in_universe(self, t):
        """Is this name in the rule's universe at the moment t (no universe: always)? A universe by kind asks the world's membership at
        the kept day holding t (selection.member_at); a list is static."""
        u = self._universe
        if u is None:
            return True
        if "kind" in u:
            return bool(_sel().member_at(u["kind"], self._name, t))
        if "lineages" in u:
            return True                                                  # a lifelong cluster trades inside its life alone: its candles are its life (lineage.Instruments), the run closes it at its end
        if self._listed is None:                                         # an instrument is named by its record's id, the list by whichever id it was saved with: the same security
            self._listed = set(_sel().universe_names(u))
        return self._name in self._listed

    def _decide_close(self, st, kind):
        """At a close (or before it), THE ONE SIGNED POSITION'S NEXT MOVE: flat - whether a buy line that enters fires (a buy) and whether a
        sell line that enters fires (a sale short), each while the name is in the rule's universe at that moment (2026-10-20), both at one
        close ordering nothing; held - the share the leaving lines of the side that moves it back toward nothing give back (a long's sell
        lines, a short's buy lines; a name that left the universe still leaves). An entering line never fires while anything is held, a
        leaving line never on the other side's position: a name goes from long to short in two opens."""
        if self._pos is None:
            up, down = bool(self._firing("buy", kind, "enter")), bool(self._firing("sell", kind, "enter"))
            ok = (up or down) and self._in_universe(self._t_step)    # the universe asked only where a line fires
            st["buy"], st["short"], st["sell"] = ok and up and not down, ok and down and not up, None
            return
        side = _out_side(self._pos["qty"])
        st["buy"], st["short"], st["sell"] = False, False, self._share(side, self._firing(side, kind, "leave"))

    def _orders(self, st, bar, book):
        ends = CS.ends_session(self._cal, bar["t_close"])   # its close is the session's: an order for after it goes at the next open
        grp = "r%d" % bar["i"]
        out = []
        moment = self.ex.moment
        if self._pos is not None:                                    # held: the resting leaving lines at their levels, and what the close decided - one group, so what one gives back the others no longer do
            side = _out_side(book.pos)
            qty = abs(book.pos)
            for kind, lvl, why, j in self._resting(side, "leave"):
                out.append(M.Order(side.upper(), kind, lvl, qty * self.rule[side][j].get("part", 1.0), why, oca=grp))
            if st["sell"] is not None:
                out.append(E.act(moment, side.upper(), qty * st["sell"], "signal", reached=True, ends_session=ends, oca=grp))
            return out
        self._pos = FILL                                             # an entry decision: the leaving lines priced for the position it opens - nothing given back, its entry price its fill
        try:
            kids = {s_: tuple(M.Child(_out_side(RL.SIDE_OF[s_]).upper(), kind, level=None if isinstance(lvl, InFill) else lvl,
                                      scale=lvl.scale if isinstance(lvl, InFill) else None, delta=lvl.delta if isinstance(lvl, InFill) else None,
                                      part=self.rule[_out_side(RL.SIDE_OF[s_])][j].get("part"), why=why) for kind, lvl, why, j in self._resting(_out_side(RL.SIDE_OF[s_]), "leave"))
                    for s_ in ("buy", "sell")}                       # each entry's own exits: a buy's the leaving sell lines, a sale short's the leaving buy lines
            rest = [(s_,) + r_ for s_ in ("buy", "sell") for r_ in self._resting(s_, "enter")]
        finally:
            self._pos = None
        for s_, kind, lvl, why, _j in rest:
            if isinstance(lvl, InFill):
                continue                                             # an entry's level is never the fill it would make
            out.append(M.Order(s_.upper(), kind, lvl, 1.0, why, oca=grp if len(rest) > 1 else None, children=kids[s_]))   # the resting entries of both sides one group: one entry, never two
        for s_, fires in (("buy", st["buy"]), ("sell", st["short"])):
            if fires:
                out.append(E.act(moment, s_.upper(), 1.0, "entry", reached=True, ends_session=ends, children=kids[s_]))
        return out


class Members(S.Each):
    """A RULE OF THE MEMBER ON A GROUP'S CHART, ITS MEMBERS STEPPED TOGETHER (simulate.Each): the rule over each member the chart shows,
    each member's Rule on its own book reading its own lines through the one door, at its own moments - and, at every moment, the value
    of everything the rule holds of the group together (Worth over every member's book as of that moment, each leg at its member's
    close), which each member's Rule reads as the group's position (rules.BOOK group:value, group:held)."""

    def __init__(self, members, rule, res):
        rules = {m: Rule(m, rule, res) for m in members}
        S.Each.__init__(self, rules, decision_res(rule, res), any(r.before_close for r in rules.values()))
        self.group = Worth()
        for r in rules.values():
            r._group = self.group

    def at(self, door, books, T):
        def price(n):
            return door.candles(n, self.size).last()["c"]
        self.group.step(T, {n: b.fills for n, b in books.items()}, price)


def member_runs(members, rule, res, cal=None, mode="auto"):
    """The rule of the member over every member in `members` (at least one), in ONE run (Members) - not yet run (simulate.Run)."""
    stg = Members(members, rule, res)
    return [S.Run(stg, list(members), cal, mode, stg.of[members[0]].ex.matcher_unclear, one=False)]


def member_said(run, name, many):
    """One member's part of the one run (`many` its ManyResult: run.result), in the chart's words, as candle_strategy.said says a run
    over that member alone."""
    stg = run.strategy.of[name]
    return {"side": 1, "result": many.of(name), "fills": list(stg.fl), "cols": {k: list(v) for k, v in stg.cols.items()}, "strategy": stg}


def rule_runs(name, rule, res="1D", cal=None, mode="auto", member_lines=False, drawn=True):
    """The strategy chip's run over one name on a chart of `res` candles - not yet run (simulate.Run). `drawn` False: a book's piece, no chart reads its candles."""
    stg = Rule(name, rule, res, member_lines)
    stg.drawn = drawn
    return [S.Run(stg, [name], cal, mode, stg.ex.matcher_unclear)]


def run_rule(name, rule, source, cal=None, res="1D", end=None, mode="auto"):
    """The strategy chip over one name on a chart of `res` candles (it steps at decision_res). Returns [{"side": 1, "result", "fills",
    "cols", "strategy"}] - one run, the swing runs' shape."""
    runs = rule_runs(name, rule, res, cal, mode, member_lines=getattr(source, "member_lines", False))
    for r in runs:
        r.go(source, end)
    return [CS.said(r, source, end) for r in runs]


class Reads:
    """WHAT A RUN OF A RULE OVER EACH OF ITS NAMES READ BEFORE A MOMENT (2026-11-04, A RUN IS MADE IN PIECES): a piece's identity, by the rule's rows, so it is kept by what it read and never
    by the world's version: the name's own candles at each size the rule reads and those of every security a row names (world.cells_id's read); the name's place in the rule's universe at each
    of those candles; and for a row over a set - a rank, a breadth, a group's fact, the lifelong clusters - that set's candles and who was in it (world.set_id). A new candle past the moment moves
    none of it. A line this cannot say what it reads answers with the world's version: never held across a rebuild, never wrong."""

    def __init__(self, rule, names, res):
        self.rule, self.res = rule, res
        self.sizes = read_sizes(rule, res)
        lines = [s_ for c in _clauses(rule) for s_ in _reads(c)]
        self.others = sorted({t for s_ in lines for t in I.securities(s_) if t is not None and not self._over_set(s_)})
        self.sets, self.opaque = set(), False
        for s_ in lines:
            for kind in self._sets_read(s_):
                if kind is None:                                    # a line over a set this cannot name: the world's version
                    self.opaque = True
                else:
                    self.sets.add((kind, word_res(s_, res)))
        u = rule.get("universe") or {}
        if "lineages" in u:
            self.sets.add((u["lineages"]["set"], u["lineages"]["res"]))
        self.kind = u.get("kind")
        self.lineages = "lineages" in u
        self.names = [t for t in names if not str(t).startswith(_sel().GROUP_SIGN)]
        self._at = Memo(64)                                         # every stage of every piece reads at the same few moments
        self._what = None                                           # what the rule reads, as a key (_kept_by)
        self._first = self._reach = None                            # the world's first moment and the laid cells' end, read once: one world for the run

    @staticmethod
    def _over_set(s_):
        return I.universe_line(s_) is not None

    def _sets_read(self, s_):
        """EVERY SET A SPEC READS: the set of each line over a set in it (_set_of; None where this cannot name it) - a ratio's every side, at any
        depth (indicators.split_ratio), each side read where it lives: a universe's or a group's fact through the door, under its own series."""
        rt = I.split_ratio(s_)
        if rt is not None:
            return [k for p_ in rt[1:] for k in self._sets_read(I._OPERAND.match(p_).group(1))]
        return [self._set_of(s_)] if self._over_set(s_) else []

    def _set_of(self, s_):
        """THE SET A LINE READS - of the line over a set the spec reads (indicators.universe_line: its machines over it stepped on its values, its
        security's tag the one it is read for) - or None: a line of its own security's candles, or a line over a set this cannot name."""
        ul = I.universe_line(s_)
        if ul is None:
            return None
        import breadth as _br
        import group_facts as _gf
        import rank as _rk
        line = ul[1]
        got = _rk.split(line) if _rk.is_spec(line) else None
        if got is not None:
            return got[0]
        if _br.is_spec(line):
            return _br.split(line)[1]
        g = _gf.split(line) if "~g" in line else None
        if g is not None and isinstance(g[1], dict) and g[1].get("set"):
            return g[1]["set"]
        u = self.rule.get("universe") or {}
        if line.startswith(I.LINEAGE_RANK) and "lineages" in u:
            return u["lineages"]["set"]
        return None

    def _kept_by(self, at):
        """WHAT THE IDENTITIES AT THE MOMENT `at` ARE KEPT BY ACROSS RUNS (2026-11-06: each run read every moment again - a name whose life ended keeps
        its newest stage at its own end, so a run over the S&P read 99 moments, 0.9 s, for what no candle had moved): what the rule reads, the moment,
        the world (its facts and memberships: its version) and the version of what holds each size the read touches (world.holder_version, written
        last at every laying). Read before the cells it keys (_moment), so what is kept under it is never older than it. () past where the world
        holds a size: the store's candles under way, read for the run alone. What no cube holds is read from the store, whose rewrites of what it
        held are the fix log's (kept.holds), as for every file a piece read."""
        import dataset_query as dq
        import world as W
        ds = dq._load()
        sizes = sorted(set(self.sizes) | {s for _k, s in self.sets})
        if any(at > W.laid_through(ds, s) for s in sizes):
            return ()
        if self._what is None:
            self._what = hashlib.blake2b(repr((self.names, self.others, self.sizes, sorted(self.sets), self.kind, self.opaque)).encode("utf-8"), digest_size=16).digest()
        return (self._what, at, ds["mtime"], tuple(W.holder_version(ds, s) for s in sizes))

    def _moment(self, at):
        """The moment `at` for this run: [what it is kept by, the read (_read_column) or None until a piece's identity needs it] - one entry, so the read is never older than its key."""
        got = self._at.get(at)
        if got is None:
            got = self._at.put(at, [self._kept_by(at), None])
        return got

    def _read_column(self, at):
        """Everything every piece's identity needs at the moment `at`: {size: (its candles' rows by name, the matrix)}, the sets' identities, the places in the universe."""
        import candles as _c
        import dataset_query as dq
        import numpy as np
        import world as W
        ds = dq._load()
        first, ids = int(ds["matrix"]["starts"][0]), self.names + [t for t in self.others if t not in self.names]
        cal = XT.Calendar.xnys()

        def ended_by(size):                                         # the end of the candles ended by the moment: what a run decided on before it, never the candle it lies in
            s_ = XT.slot_at(cal, at - 1, size, _c.SESSION)
            return at if s_ is None or s_[1] <= at else int(s_[0])
        rows = {}
        for size in self.sizes:
            M = W.identity(ds, "full", dq.FLOOR, size, first, ended_by(size), _c.SESSION, ids=ids)
            rows[size] = (M, W.read_ids(M, M.m), M.m)
        sets = sorted((kind, size, W.set_id(W.identity(ds, kind, dq.FLOOR, size, first, ended_by(size), _c.SESSION))) for kind, size in self.sets)
        member = None
        if self.kind:
            m0 = rows[self.sizes[0]][0]
            mem = W.members_of(ds, self.kind, dq.FLOOR)
            by_t = {m_["t"]: i for i, m_ in enumerate(ds["recs"])}
            k_d = int(np.searchsorted(ds["matrix"]["ends"], at, side="right"))
            member = {t: (mem[by_t[t], :k_d].tobytes() if t in by_t else b"") for t in m0.ids}
        return (rows, repr(sets).encode("utf-8"), member, ds["mtime"] if self.opaque else None)

    def first(self):
        """The world's first moment: where a piece's history begins."""
        if self._first is None:
            import dataset_query as dq
            self._first = int(dq._load()["matrix"]["starts"][0])
        return self._first

    def reach(self):
        """WHERE A PIECE IS KEPT: the laid cells' end (world.laid_through), the least over the sizes its rule reads - the same fact the whole run's identity reads; the tail past it is stepped each time.
        Read once for the run (2026-11-06): every piece of it kept at the reach the run read, never a laying that landed while it ran."""
        if self._reach is None:
            import dataset_query as dq
            import world as W
            ds = dq._load()
            self._reach = min(W.laid_through(ds, size) for size in self.sizes)
        return self._reach

    def whole(self, cut):
        """THE IDENTITY OF WHAT A WHOLE RUN READ, THROUGH THE MOMENT cut - the moment its data reaches (candles.run_reach): every name's cells' digests, the laid ones and past them the candles as the data reaches (world.matrix's stretch past its laying: every cell by its content, never a flag saying what is final, a cell rewritten moves it), its sets, who was in the universe. The run's key: a rebuild of the world that moved no candle moves nothing, a reply of the market that moved no candle the run reads nothing, and any candle it read moving - the open it filled at, a candle under way seen further - moves it (2026-11-13: it read the cells as far as they stood laid, and a run kept before the open was read all the session without the fills of the open)."""
        import candles as _c
        import dataset_query as dq
        import numpy as np
        import world as W
        ds = dq._load()
        first = int(ds["matrix"]["starts"][0])
        ids = self.names + [t for t in self.others if t not in self.names]
        h = hashlib.blake2b(digest_size=16)
        through = lambda size: max(first, int(cut))
        if ids:
            for size in self.sizes:
                M = W.identity(ds, "full", dq.FLOOR, size, first, through(size), _c.SESSION, ids=ids)
                h.update(W.read_ids(M, M.m).tobytes())
        for kind, size in sorted(self.sets):
            h.update(W.set_id(W.identity(ds, kind, dq.FLOOR, size, first, through(size), _c.SESSION)).encode("utf-8"))
        if self.kind:
            mem, by_t = W.members_of(ds, self.kind, dq.FLOOR), {m_["t"]: i for i, m_ in enumerate(ds["recs"])}
            h.update(np.asarray(mem)[[by_t[t] for t in self.names if t in by_t]].tobytes())
        h.update(repr(ds["mtime"] if self.opaque else None).encode("utf-8"))
        return h.hexdigest()

    def of(self, name, at, source):
        """The identity of what `name`'s run read before the moment `at`: its cells, sets and places (kept across runs by what that read is
        kept by: _kept_by) and how far what it read was seen (_seen_read, from the series the run reads of `source`)."""
        return hashlib.blake2b((self._cells_of(name, at) + "|" + self._seen_read(name, int(at), source)).encode("utf-8"), digest_size=16).hexdigest()

    def _seen_read(self, name, at, source):
        """WHAT A PIECE READ OF HOW FAR ITS CANDLES WERE SEEN, THROUGH THE MOMENT `at`: for `name` and every name a row reads, at each size
        the rule reads, each candle begun before `at` with its seen as the series the run reads holds it (timeline.series_of: the one its
        door reads, a security's from its records, a line's from its own), capped at the candle's own end and at `at`. The cap is exact: a
        stage only ever compared a candle's seen with moments inside it and at or before its own moment, so past both every comparison it
        made has the same answer - a candle seen whole moves nothing however often it is asked again, and a candle seen short that moves
        moves it, so a decision made inside a candle on what was known then is never continued past a change of it (the cap: timeline.seen_through)."""
        import timeline as TL
        cal = XT.Calendar.xnys()
        h = hashlib.blake2b(digest_size=16)
        for size in self.sizes:
            for t in [name] + self.others:
                h.update(TL.seen_through(TL.series_of(source, t, size, cal), at)[1].tobytes())
        return h.hexdigest()

    def _cells_of(self, name, at):
        """What `name`'s run read before the moment `at` of the cells, sets and places: kept across runs by what that read is kept by (_kept_by)."""
        got = self._moment(int(at))
        kept = got[0] + (name,) if got[0] else None
        hit = _IDS.get(kept) if kept else None
        if hit is not None:
            return hit
        if got[1] is None:
            got[1] = self._read_column(int(at))
        rows, sets, member, world = got[1]
        h = hashlib.blake2b(sets, digest_size=16)
        h.update(repr(world).encode("utf-8"))
        for size in self.sizes:
            M, ids, _k = rows[size]
            for t in [name] + self.others:
                i = M.row.get(t)
                if i is not None:
                    h.update(ids[i].tobytes())
        if member is not None:
            h.update(member.get(name, b""))
        return _IDS.put(kept, h.hexdigest()) if kept else h.hexdigest()


_IDS = Memo(65536)                                # the pieces' identities, across runs: (what the rule reads, the moment, the world's and its holders' versions, the name) -> Reads.of (memo.py: the request threads share it)


def piece_key(rule, name, res):
    """A PIECE'S KEY: the rule as it decides over `name` at `res`. Its slots are no part of it: how many a book holds is the book's accounting, never a decision of one name."""
    return ("rule-piece", json.dumps({k: v for k, v in rule.items() if k != "slots"}, sort_keys=True, default=str), str(name), str(res))


def kept_piece(key, make, name, reads, source, end):
    """The run of one name make() builds, kept when made and continued by what it read (kept.piece; reads: Reads)."""
    import kept as KP
    return KP.piece(key, make, source, reads.first(), reads.reach(), lambda t: reads.of(name, t, source), end)


def run_piece(name, rule, reads, source, cal, res, end):
    """One name's run of a rule, kept -> rule_runs' run, as run_rule says it."""
    member = getattr(source, "member_lines", False)
    return [CS.said(kept_piece(piece_key(rule, name, res), lambda: rule_runs(name, rule, res, cal, "auto", member_lines=member, drawn=False)[0], name, reads, source, end), source, end)]


def _rig_seen_read(chk):
    """WHAT A PIECE READ OF HOW FAR ITS CANDLES WERE SEEN, on a hand series of real days: what moves its identity and what does not."""
    import numpy as np
    import timeline as TL
    cal = XT.Calendar.xnys()
    size = XT.size_named(1, "day")
    _pre, opens, closes, post = XT.day_parts(cal)
    k0 = cal.index("2024-03-04")
    at = int(post[k0 + 3])                                          # the moment: the end of the fourth candle
    starts = np.asarray(_pre[k0:k0 + 5], dtype=np.int64)            # five candles, the fifth begun at the moment
    ends = np.asarray(post[k0:k0 + 5], dtype=np.int64)
    whole = np.asarray(post[k0 + 1:k0 + 6], dtype=np.int64)         # each asked again after it ended: seen whole
    seen = {"A": whole.copy()}

    class Hand:
        def __init__(self, t):
            self.t = t

        def extend(self, t_):
            pass

        @property
        def cols(self):
            return {"start": starts, "end": ends, "seen": seen[self.t]}
    saved = TL.series_of
    TL.series_of = lambda source_, t, size_, cal_, since=None: Hand(t)
    try:
        R = Reads({"buy": [], "sell": []}, ["A"], size)
        i0 = R._seen_read("A", at, None)
        seen["A"] = np.asarray(post[k0 + 2:k0 + 7], dtype=np.int64)   # every candle asked again a session later: still seen whole
        again = R._seen_read("A", at, None)
        seen["A"] = whole.copy()
        seen["A"][2] = int(opens[k0 + 2])                             # the third candle seen only to its session's open
        short = R._seen_read("A", at, None)
        seen["A"][2] = int(closes[k0 + 2])                            # ...and further, to its close - still short of its end
        short_moved = R._seen_read("A", at, None)
        seen["A"] = whole.copy()
        seen["A"][3] = int(post[k0 + 9])                              # the fourth candle seen until well past the moment asked
        seen["A"][4] = int(opens[k0 + 4])                             # and the fifth, begun at the moment, seen into it
        past = R._seen_read("A", at, None)
    finally:
        TL.series_of = saved
    chk("WHAT A PIECE READ OF HOW FAR ITS CANDLES WERE SEEN: every candle seen whole and asked again later moves nothing; a candle seen short moves it, and moves it again as its seen moves short of its end; a candle seen past the moment asked, or begun at it, moves nothing",
        again == i0 and short != i0 and short_moved != short and past == i0, (again == i0, short != i0, short_moved != short, past == i0))


def _rig_reads(chk):
    """What a piece read, on a hand world of real slots: what moves its identity and what does not."""
    import candles as _c
    import dataset_query as dq
    import numpy as np
    import world as W
    cal = XT.Calendar.xnys()
    size = XT.size_named(1, "day")
    sl = XT.slots(cal, 1704067200 * 10 ** 9, 1704067200 * 10 ** 9 + 40 * 86400 * 10 ** 9, size, _c.SESSION)[:12]
    st, en = np.array([a_ for a_, _b in sl], dtype=np.int64), np.array([b_ for _a, b_ in sl], dtype=np.int64)
    names = ["A", "B", "S"]
    base = lambda: {f: 10.0 + np.arange(36, dtype=float).reshape(3, 12) for f in ("o", "h", "l", "c", "vw", "v")}
    member0 = np.ones((3, 12), dtype=bool)
    at = int(en[7])
    plain = {"buy": [{"while": [{"src": "close~s/%s" % size, "what": "above", "obj": {"src": "close~sS/%s" % size}}], "exec": "next_open"}],
             "sell": [{"while": [{"src": "close~s/%s" % size, "what": "below", "obj": {"src": "close~sS/%s" % size}}], "exec": "next_open"}], "universe": {"kind": "sp500"}, "slots": 2}
    ranked = {"buy": [{"while": [{"src": "rank~usp500(sma:3(dollars))~s/%s" % size, "what": "top", "obj": {"num": 1}}], "exec": "next_open"}],
              "sell": [{"while": [{"src": "rank~usp500(sma:3(dollars))~s/%s" % size, "what": "top", "obj": {"num": 1}, "not": True}], "exec": "next_open"}], "universe": {"kind": "sp500"}, "slots": 2}
    saved = (W.identity, W.members_of, dq._load, _c.known_by, W.laid_through, W.holder_version, Reads._seen_read)
    Reads._seen_read = lambda self_, name_, at_, source_: "the seen as read"   # this rig's world has cells alone: what was seen is _rig_seen_read's
    read = [0]                                                      # the cells the pieces' identities read, in the last run

    def ids(rule, cols=None, member=None, version="a version", stamp="a reply", held=True, at_=at, during=None):
        M_ = member0 if member is None else member
        world = {"cols": cols or base()}

        def mk(ds, kind, floor, size_, a, b, parts, ids=None, flow=False):
            read[0] += 1
            got = W.hand(names, st, en, world["cols"], M_, size)(ds, kind, floor, size_, a, b, parts, ids)
            if during is not None:                                  # a laying lands while the run reads: the cells and their record move under it
                world["cols"] = during
            return got
        W.identity = mk
        W.members_of = lambda ds, kind, floor: M_
        dq._load = lambda: {"matrix": {"starts": st, "ends": en}, "mtime": (version, M_.tobytes()), "recs": [{"t": t_} for t_ in names]}   # a world built again: its facts and memberships with it
        W.holder_version = lambda ds_, size_: repr({f: v.tolist() for f, v in world["cols"].items()})                                    # the cube's record, written last at every laying: it follows its cells
        _c.known_by = lambda t: (int(t), stamp)
        W.laid_through = (lambda ds_, size_: int(en[10])) if held else saved[4]   # the cube's end, or the world's own answer where no cube holds the size
        R = Reads(rule, ["A", "B"], size)
        read[0] = 0
        got = {t_: R.of(t_, at_, None) for t_ in ("A", "B")}
        n_ = read[0]
        whole = R.whole(int(en[-1]))
        read[0] = n_
        return got, whole
    try:
        p0, w0 = ids(plain)
        p_slots, w_slots = ids(dict(plain, slots=5))
        chk("WHAT A PIECE READ: its slots are nothing to it, and a rebuild of the world that moved no candle moves neither a piece nor the whole run",
            p_slots == p0 and ids(plain, version="another version") == (p0, w0) and piece_key(plain, "A", size) == piece_key(dict(plain, slots=5), "A", size) and piece_key(plain, "A", size) != piece_key(plain, "B", size), (p0, p_slots))
        moved = lambda i_, j_: (lambda b_: (b_["c"].__setitem__((i_, j_), 999.0), b_)[1])(base())
        later, w_later = ids(plain, moved(0, 9))
        chk("...a candle past the moment it is kept at moves no piece, and the whole run's identity moves", later == p0 and w_later != w0, (later, p0))
        a_moved, _w = ids(plain, moved(0, 3))
        chk("...its own candle before that moment moves its own piece alone", a_moved["A"] != p0["A"] and a_moved["B"] == p0["B"], a_moved)
        s_moved, _w = ids(plain, moved(2, 3))
        chk("...a candle of a security a row names moves every piece that reads it", s_moved["A"] != p0["A"] and s_moved["B"] != p0["B"], s_moved)
        left = member0.copy()
        left[0, 2] = False
        m_moved, _w = ids(plain, member=left)
        chk("...its own place in the universe before that moment moves its own piece alone", m_moved["A"] != p0["A"] and m_moved["B"] == p0["B"], m_moved)
        r0, _w = ids(ranked)
        r_moved, _w = ids(ranked, moved(1, 3))
        r_later, _w = ids(ranked, moved(1, 9))
        chk("...a row over a set reads the set: any member's candle before that moment moves every piece, one past it none", r_moved["A"] != r0["A"] and r_moved["B"] != r0["B"] and r_later == r0, (r_moved, r0))
        _p, w_reply = ids(plain, stamp="a newer reply")
        _p, w_under = ids(plain, moved(0, 11))
        chk("...the whole run's identity is what it read through the moment its data reaches: a candle past the laid cells moving moves it (the open it filled at, a candle under way seen further), a reply of the market that moved no candle nothing, a laid cell rewritten, however near the end, moves it", w_reply == w0 and w_under != w0 and ids(plain, moved(0, 9))[1] != w0, (w_reply, w_under, w0))
        _p, w_none = ids(plain, held=False)
        reach_none = Reads(plain, ["A", "B"], size).reach()
        _p, w_rebuilt = ids(plain, version="another version", held=False)
        _p, w_last = ids(plain, moved(0, 11), held=False)
        _p, w_first = ids(plain, moved(1, 0), held=False)
        chk("...AT A SIZE NO CUBE HOLDS, by the world's own answer (the end of its last candle): a piece is kept that far, a rebuild moves nothing, and any candle moving moves the whole run's identity, the newest too",
            reach_none == int(en[-1]) and w_rebuilt == w_none and w_last != w_none and w_first != w_none, (reach_none, w_none, w_last))
        p1, _w = ids(plain)
        n_again = read[0]
        p2, _w = ids(plain, version="laid again")
        chk("KEPT ACROSS RUNS (2026-11-06: a run over the S&P read 99 moments, 0.9 s, every run): a second run at a moment on the same world reads no cell, and a world laid again is read again and says the same",
            p1 == p0 and n_again == 0 and p2 == p0 and read[0] > 0, (n_again, read[0]))
        ids(plain, at_=int(en[11]))
        _p, _w = ids(plain, at_=int(en[11]))
        chk("...a moment past where the world holds a size is read by every run", read[0] > 0, read[0])
        ids(plain, moved(0, 5), version="laying", during=moved(0, 6))
        p_next, _w = ids(plain, moved(0, 6), version="laying")
        p_fresh, _w = ids(plain, moved(0, 6), version="read fresh")
        p_was, _w = ids(plain, moved(0, 5), version="read fresh")
        chk("...A LAYING LANDING WHILE A RUN READS: what that run read is kept by the world as it stood when it began, so the next run, on the world laid, reads it again - never the cells read before it under the record written after",
            p_next == p_fresh and p_next["A"] != p_was["A"], (p_next, p_fresh, p_was))
    finally:
        W.identity, W.members_of, dq._load, _c.known_by, W.laid_through, W.holder_version, Reads._seen_read = saved


def _rig_sets(chk, sizes):
    """EVERY LINE A ROW READS OVER A COLLECTION NAMES ITS SET IN ITS PIECE'S IDENTITY, at every size - a rank from either end, a crossing into
    or out of either end, a machine over a rank or a breadth, a rank among a group's, a ratio with a group's fact for a side: the set it reads
    is in the identity and nothing of it is the world's version. (The series each reader reads through the door is keyed by what was read of
    it: kept.line_id.)"""
    sec = "~geyJnIjoic2VjdG9yIiwic2V0Ijoic3A1MDAifQ"                # the S&P 500's sectors (groups.tag)
    W_ = lambda s_, w_, n_: {"src": s_, "what": w_, "obj": {"num": n_}}
    forms = [("rank~usp500(ret:5)", w_, True) for w_ in ("top", "nottop", "bottom", "notbottom")] + [("rank~usp500(ret:5)", w_, False) for w_ in ("enter", "leave", "enter_bottom", "leave_bottom")]
    forms += [("rank" + sec + "(ret:5)", "bottom", True), ("rank" + sec + "(ret:5)", "enter_bottom", False), ("sma:3(rank~usp500(ret:5))", "below", True),
              ("sma:3(rank" + sec + "(ret:5))", "below", True), ("sma:3(breadth:50~usp500)", "above", True), ("close~/~othersgeo" + sec, "above", True)]
    sell = [{"while": [W_("rsi:14", "above", 70)], "exec": "next_open"}]
    bare = []
    for size in sizes:
        for src, what, held in forms:
            row = {"while": [W_(src, what, 3)], "exec": "next_open"} if held else {"when": W_(src, what, 3), "exec": "next_open"}
            rule = {"buy": [row], "sell": sell, "universe": {"list": ["A@1", "B@1"]}, "slots": 2}
            r_ = Rule("A@1", rule, size)
            r_.initial_state()
            series = [x.line for x in r_._xw.values() if x.line] + [p_.line for x in r_._xw.values() for p_ in (x.pair or []) if p_.line]
            R = Reads(rule, ["A@1", "B@1"], size)
            if not series or not R.sets or R.opaque:
                bare.append((str(size), src, what, series, sorted(R.sets), R.opaque))
    chk("EVERY LINE A ROW READS OVER A COLLECTION NAMES ITS SET IN ITS PIECE'S IDENTITY: a rank from either end and a crossing into or out of either, a machine over a rank or a breadth, a rank among a group's, a ratio with a group's fact - the set it reads is in the identity, never the world's version (%d forms at %d sizes)" % (len(forms), len(sizes)),
        not bare, bare)


def _rig_worth(chk, cal, DAY, tape_of):
    """THE POSITION'S VALUE BY HAND (Worth), and the members stepped together (Members) equal to their own runs."""
    F = lambda t, side, qty, px: {"t": t, "side": side, "qty": qty, "price": px}
    near = lambda a, b: a is not None and b is not None and abs(a - b) < 1e-9
    w = Worth()
    v = [w.step(10, {"A": [F(5, "BUY", 1, 100)]}, {"A": 105}.get), w.step(20, {"A": [F(5, "BUY", 1, 100)]}, {"A": 110}.get)]
    chk("THE VALUE OF ONE LONG LEG: 100 at its fill, then its own growth - bought at 100, closes 105 and 110: 105 and 110", near(v[0], 105) and near(v[1], 110), v)
    w = Worth()
    v = [w.step(10, {"A": [F(5, "SELL", 1, 100)]}, {"A": 90}.get)]
    chk("...one short leg: sold short at 100, a close of 90 is worth 110", near(v[0], 110), v)
    w = Worth()
    fp = {"A": [F(5, "BUY", 1, 100)], "B": [F(5, "SELL", 1, 50)]}
    v = [w.step(10, fp, {"A": 110, "B": 55}.get), w.step(20, fp, {"A": 120, "B": 45}.get)]
    chk("...A PAIR ENTERED AT ONE OPEN IS THE MEAN OF ITS LEGS' GAINS: A long from 100, B short from 50 - closes (110, 55): (10 % - 10 %) / 2 -> 100; (120, 45): (20 % + 10 %) / 2 -> 115", near(v[0], 100) and near(v[1], 115), v)
    w = Worth()
    fa = {"A": [F(5, "BUY", 1, 100)]}
    fab = {"A": [F(5, "BUY", 1, 100)], "B": [F(15, "SELL", 1, 50)]}
    v = [w.step(10, fa, {"A": 110}.get), w.step(20, fab, {"A": 110, "B": 50}.get), w.step(30, fab, {"A": 121, "B": 45}.get)]
    chk("...LEGS ENTERED AT DIFFERENT OPENS: no leg's entry moves the value by itself - A from 100 is 110; B enters short at 50 and closes there, A unchanged: still 110; then (121, 45): 110 x (1.21 + 1.1) / (1.1 + 1)",
        near(v[0], 110) and near(v[1], 110) and near(v[2], 110 * (1.21 + 1.1) / 2.1), v)
    w = Worth()
    fs = {"A": [F(5, "BUY", 2, 100), F(15, "SELL", 1, 120)]}
    v = [w.step(10, {"A": fs["A"][:1]}, {"A": 110}.get), w.step(20, fs, {"A": 100}.get), w.step(30, {"A": fs["A"] + [F(25, "SELL", 1, 90)]}, {"A": 95}.get)]
    chk("...A SHARE GIVEN BACK STAYS AT WHAT IT WAS GIVEN BACK FOR: half of 2 sold at 120, the close 100 - (0.5 x 1.2 + 0.5 x 1.0) = 1.1, the value 110 still; the rest sold at 90: nothing held, no value",
        near(v[0], 110) and near(v[1], 110) and v[2] is None and w.read(0, {}) is None, v)
    w = Worth()
    v = [w.step(10, fa, {"A": 110}.get), w.step(20, fab, {"A": 130, "B": 50}.get), w.step(30, fab, {"A": 100, "B": 50}.get)]
    hi = w.read(0, {"take": "highest", "since": "entry"})
    chk("...SINCE ENTRY IS THE POSITION'S: its highest since A's fill (the subject's entry), not since B's - 110, 130 x ..., the highest the second close's", near(hi, max(x for x in v if x is not None)) and near(hi, v[1]) and w.entry == 0, (v, hi, w.entry))
    w = Worth()
    v = [w.step(10, {"A": [F(5, "BUY", 1, 100), F(15, "SELL", 1, 120)]}, {"A": 110}.get)]
    chk("...THE DOOR: the value at a close reads the fills up to it - a sale after the close does not move it", near(v[0], 110) and "A" in w.legs, v)
    w = Worth()
    bk = {"A": [F(10, "BUY", 1, 100), F(20, "SELL", 1, 110)], "B": [F(20, "BUY", 1, 50), F(25, "SELL", 1, 66)], "C": [F(30, "BUY", 1, 200)]}
    px = [(10, {"A": 104}), (20, {"A": 108, "B": 60}), (30, {"A": 108, "B": 63, "C": 210}), (40, {"A": 108, "B": 63, "C": 220})]
    v = [w.step(t_, bk, p_.get) for t_, p_ in px]
    chk("...A FILL AT A CLOSE'S OWN MOMENT IS IN THAT CLOSE'S VALUE (the next candle's open is the last candle's close): A bought at 100 at the close 10 itself, A closes 104 - 104 at that close, not first at the next; at 20 A sold at 110 and B bought at 50 at one moment, the leaving first - A's position ends, B's is a new one from 100: B closes 60 - 120 (B entered before A left would be 104 x (1.1 + 1.2) / 2.04); B sold at 66 at 25, between two closes, and C bought at 200 at the close 30 itself: C closes 210 - 105; then 220 - 110",
        all(near(a_, b_) for a_, b_ in zip(v, [104, 120, 105, 110])) and w.entry == 2 and w.entry_t == 30 and w.names == [1, 1, 1, 1], (v, w.entry, w.entry_t, w.names))

    class Read_(list):                                                  # a book that counts the fills read out of it
        n = 0

        def __iter__(self):
            for f_ in list.__iter__(self):
                Read_.n += 1
                yield f_

        def __getitem__(self, k_):
            got_ = list.__getitem__(self, k_)
            Read_.n += len(got_) if isinstance(k_, slice) else 1
            return Read_(got_) if isinstance(k_, slice) else got_
    bk_ = Read_(F(10 * j_ + 5, "BUY" if j_ % 2 == 0 else "SELL", 1, 100 + j_) for j_ in range(200))
    w, Read_.n = Worth(), 0
    for j_ in range(400):
        w.step(5 * j_ + 10, {"A": bk_}, {"A": 100.0}.get)
    chk("A BOOK'S FILLS ARE READ ONCE AS THE CLOSES PASS THEM (2026-12-16: every fill recounted at every close - a chart's rule over its whole history quadratic in its candles): 400 closes over a book of 200 fills read %d fills (each once, and one look past the close at each), flat after its last sale" % Read_.n,
        Read_.n <= 2 * len(bk_) + 400 and w.v is None and len(w.vals) == 400, Read_.n)

    def stretched(Wc):                                                  # WHAT IS HELD TOGETHER IS A STRETCH: the hand's boundaries, values and results of each case, for a Worth made by Wc
        sh = lambda w_: [(x_["a"], x_["b"], x_["legs"], [round(y_, 9) for y_ in x_["vals"]], round(x_["result"], 9), x_["open"]) for x_ in w_.stretches]
        w1 = Wc()
        for t_, p_ in ((10, 105), (20, 110)):
            w1.step(t_, {"A": [F(5, "BUY", 1, 100)]}, {"A": p_}.get)
        one = sh(w1) == [(0, 1, [["A", "long"]], [105.0, 110.0], 10.0, True)]
        w2 = Wc()
        for t_, pr_ in ((10, {"A": 110, "B": 55}), (20, {"A": 120, "B": 45})):
            w2.step(t_, fp, pr_.get)
        pair = sh(w2) == [(0, 1, [["A", "long"], ["B", "short"]], [100.0, 115.0], 15.0, True)]
        w3 = Wc()
        w3.step(10, fa, {"A": 110}.get)
        w3.step(20, fab, {"A": 110, "B": 50}.get)
        w3.step(30, fab, {"A": 121, "B": 45}.get)
        s3 = sh(w3)
        other = len(s3) == 2 and s3[0] == (0, 0, [["A", "long"]], [110.0], 10.0, False) and s3[1][:3] == (1, 2, [["A", "long"], ["B", "short"]]) and \
            near(s3[1][3][0], 100.0) and near(s3[1][3][1], 100 * (1.21 + 1.1) / 2.1) and near((1 + s3[0][4] / 100) * (1 + s3[1][4] / 100), w3.vals[2] / 100)
        w4 = Wc()
        fx = {"A": [F(5, "BUY", 1, 100), F(15, "SELL", 1, 120)], "B": [F(5, "SELL", 1, 50)]}
        for t_, pr_ in ((10, {"A": 110, "B": 55}), (20, {"A": 0, "B": 40}), (30, {"A": 0, "B": 45})):
            w4.step(t_, {"A": fx["A"][:1], "B": fx["B"]} if t_ == 10 else fx, pr_.get)
        s4 = w4.stretches
        stays = len(s4) == 2 and s4[0]["legs"] == [["A", "long"], ["B", "short"]] and (s4[0]["a"], s4[0]["b"]) == (0, 0) and s4[1]["legs"] == [["B", "short"]] and (s4[1]["a"], s4[1]["b"]) == (1, 2) \
            and near(s4[1]["vals"][0], 100 * w4.vals[1] / w4.vals[0]) and near(s4[1]["vals"][1], 100 * w4.vals[2] / w4.vals[0]) and near(s4[0]["result"], w4.vals[0] - 100) and near((1 + s4[0]["result"] / 100) * (1 + s4[1]["result"] / 100), w4.vals[2] / 100)
        w5 = Wc()
        fz = {"A": [F(5, "BUY", 2, 100), F(15, "SELL", 1, 120)]}
        w5.step(10, {"A": fz["A"][:1]}, {"A": 110}.get)
        w5.step(20, fz, {"A": 100}.get)
        w5.step(30, {"A": fz["A"] + [F(25, "SELL", 1, 90)]}, {"A": 95}.get)
        closed = sh(w5) == [(0, 1, [["A", "long"]], [110.0, 110.0], 5.0, False)] and w5.vals[2] is None    # the result is the value at the leaving fills (105), not the last close's 110
        return [one, pair, other, stays, closed]

    class ChangeToBefore(Worth):                                        # the break: the candle in which what is held changes given to the stretch before
        def _stretch(self, left, first, last):
            held = sorted([n, "long" if lg["s"] > 0 else "short"] for n, lg in self.legs.items())
            if self.stretches and self.stretches[-1]["open"] and held and held != self.stretches[-1]["legs"] and self.entry != len(self.vals):
                self.stretches[-1]["vals"].append(self.v)
                self.stretches[-1]["b"] = len(self.vals)
            Worth._stretch(self, left, first, last)

    class BaseHundred(Worth):                                           # the break: a continuing stretch's base taken from 100 instead of the close before
        def _stretch(self, left, first, last):
            was = self.vals[-1] if self.vals else None
            Worth._stretch(self, left, first, last)
            s_ = self.stretches[-1] if self.stretches else None
            if s_ is not None and s_["open"] and was is not None and s_["a"] == len(self.vals) and s_["base"] == was:
                s_["base"], s_["vals"][0] = 100.0, self.v

    class NoLeaving(Worth):                                             # the break: the last stretch's result without the leaving fills
        def _stretch(self, left, first, last):
            Worth._stretch(self, None, first, last)
    st_good, st_bad = stretched(Worth), [stretched(ChangeToBefore), stretched(BaseHundred), stretched(NoLeaving)]
    chk("WHAT IS HELD TOGETHER IS A STRETCH, by hand: one leg (one stretch 105, 110: +10), a pair entered at one open (100, 115: +15), legs at different opens (A alone 110 +10; then A and B from 100 over the close before; their product the position's 121), a leg leaving while the other stays (the change candle is the next stretch's; its base the close before), everything closed (the result is the value at the leaving fills: +5, not the last close's +10)",
        st_good == [True] * 5, st_good)
    chk("...EACH BREAK OF THE STRETCHES IS RED: the change candle given to the stretch before, a base taken from 100 instead of the close before, the last result without the leaving fills",
        st_bad[0][2:4] != [True, True] and st_bad[1][2:4] != [True, True] and st_bad[2][4] is False and st_bad[2][:4] == [True] * 4, st_bad)

    def known_at(through):                                              # WHAT IS HELD TOGETHER AS KNOWN BETWEEN CLOSES: A long from 5, closes at 10 and 20 (105, 110); B short at 25 and A sold at 27 for 121, both before the close at 30
        wk = Worth()
        bk = {"A": [F(5, "BUY", 1, 100), F(27, "SELL", 1, 121)], "B": [F(25, "SELL", 1, 50)]}
        for t_, p_ in ((10, 105), (20, 110)):
            wk.step(t_, {"A": bk["A"][:1]}, {"A": p_}.get)
        was = [dict(x_) for x_ in wk.stretches]
        s26, s28 = through(wk, 26, bk), through(wk, 28, bk)
        return (s26[0]["t1"] == 25 and not s26[0]["open"] and abs(s26[0]["result"] - 10.0) < 1e-9 and (s26[1]["a"], s26[1]["b"], s26[1]["vals"], s26[1]["t0"], s26[1]["open"]) == (2, 1, [], 25, True)
                and s26[1]["legs"] == [["A", "long"], ["B", "short"]] and len(s26) == 2
                and s28[0]["t1"] == 25 and (s28[1]["a"], s28[1]["b"], s28[1]["legs"], s28[1]["t0"], s28[1]["open"]) == (2, 1, [["B", "short"]], 27, True) and len(s28) == 2
                and wk.stretches == was and len(wk.vals) == 2), (s26, s28)
    kn_good, kn_bad = known_at(lambda w_, t_, f_: w_.through(t_, f_)), known_at(lambda w_, t_, f_: [dict(x_) for x_ in w_.stretches])
    chk("WHAT IS HELD TOGETHER AS KNOWN BETWEEN CLOSES (2026-12-22, the suite's NXPI pair at 4 hours: a leg filled at the day's open, its box drawn, its stretch absent until the day's close): A held from 5 (105, 110 at the closes 10 and 20); at 26 B short has come in at 25 - A's stretch ended at 25 (+10, its last value), A and B open from 25 with no close of its own; at 28 A has left at 27 too - as within a step, A's stretch ends at the first change (25) and B alone is open from the last (27); the steps themselves unmoved; red read from the stepped stretches alone",
        kn_good[0] and not kn_bad[0], (kn_good[1], kn_bad[1]))

    class Unread(list):                                                 # a history whose length is known and whose values cannot be read, iterated or copied
        def _no(self, *a, **k):
            raise AssertionError("the history was read")
        __iter__ = __reversed__ = __getitem__ = __contains__ = __add__ = __mul__ = __copy__ = __deepcopy__ = __reduce__ = __reduce_ex__ = copy = index = count = _no

    def unasked(through):                                               # THE READ BETWEEN CLOSES LEAVES THE WORTH AS IT WAS AND READS NO HISTORY: the case of known_at, one Worth asked and one never
        bk = {"A": [F(5, "BUY", 1, 100), F(27, "SELL", 1, 121)], "B": [F(25, "SELL", 1, 50)]}
        asked, never = Worth(), Worth()
        for w_ in (asked, never):
            for t_, p_ in ((10, 105), (20, 110)):
                w_.step(t_, {"A": bk["A"][:1]}, {"A": p_}.get)
        state = lambda w_: (_copy.deepcopy(w_.legs), dict(w_.seen), w_.v, w_.entry, w_.entry_t, _copy.deepcopy(w_.stretches), list(w_.vals), list(w_.names), list(w_.ends))
        was = state(asked)
        through(asked, 26, bk)
        through(asked, 28, bk)
        same = state(asked) == was
        for w_ in (asked, never):
            w_.step(30, bk, {"A": 0, "B": 45}.get)
        then = state(asked) == state(never)
        blind = Worth()
        for t_, p_ in ((10, 105), (20, 110)):
            blind.step(t_, {"A": bk["A"][:1]}, {"A": p_}.get)
        blind.vals, blind.names, blind.ends = Unread(blind.vals), Unread(blind.names), Unread(blind.ends)
        try:
            seen_ = through(blind, 28, bk)
            unread = len(seen_) == 2 and seen_[0]["t1"] == 25 and seen_[1]["legs"] == [["B", "short"]] and seen_[1]["t0"] == 27
        except AssertionError:
            unread = False
        return [same, then, unread]
    ua_good = unasked(lambda w_, t_, f_: w_.through(t_, f_))
    ua_bad = [unasked(lambda w_, t_, f_: (w_._fill(t_, f_, len(w_.vals)), [dict(x_) for x_ in w_.stretches])[1]), unasked(lambda w_, t_, f_: _copy.deepcopy(w_).through(t_, f_))]
    chk("THE READ BETWEEN CLOSES LEAVES THE WORTH AS IT WAS AND READS NO HISTORY (2026-12-22): asked at 26 and 28, the Worth's legs, fills seen, value, entry, stretches and history are as before, and its close at 30 gives what a Worth never asked gives; with a history (values, names held, closes) that raises when read, iterated or copied, it still answers B alone open from 27; red where the fills are taken into the Worth itself, and where the history is copied",
        ua_good == [True] * 3 and ua_bad[0][:2] == [False, False] and ua_bad[1][2] is False, (ua_good, ua_bad))

    def moments(Wc):                                                    # WHAT IS HELD CHANGES AT A FILL'S MOMENT: each stretch's (t0, t1) by hand, for a Worth made by Wc
        sm = lambda w_: [(x_["t0"], x_["t1"]) for x_ in w_.stretches]
        w1 = Wc()
        w1.step(10, fa, {"A": 110}.get)
        w1.step(20, fab, {"A": 110, "B": 50}.get)
        w1.step(30, fab, {"A": 121, "B": 45}.get)
        apart = sm(w1) == [(5, 15), (15, None)]                         # B's fill (15) ends the first stretch and begins the second; the open one has no end
        w2 = Wc()
        fz_ = {"A": [F(5, "BUY", 2, 100), F(15, "SELL", 1, 120)]}
        w2.step(10, {"A": fz_["A"][:1]}, {"A": 110}.get)
        w2.step(20, fz_, {"A": 100}.get)
        w2.step(30, {"A": fz_["A"] + [F(25, "SELL", 1, 90)]}, {"A": 95}.get)
        closed = sm(w2) == [(5, 25)]                                    # the share given back at 15 changes no leg; the leaving fill (25) is the end
        w3 = Wc()
        fq = {"A": [F(5, "BUY", 1, 100)], "B": [F(5, "SELL", 1, 50)]}
        w3.step(10, fq, {"A": 110, "B": 55}.get)
        fq2 = {"A": fq["A"] + [F(12, "SELL", 1, 110)], "B": fq["B"], "C": [F(18, "BUY", 1, 30)]}
        w3.step(20, fq2, {"B": 50, "C": 30}.get)
        swap = sm(w3) == [(5, 12), (18, None)]                          # a leg out at 12, another in at 18, one step: the end is the first fill's moment, the beginning the last's
        w4 = Wc()
        fcl = {"A": [F(5, "BUY", 1, 100), F(12, "SELL", 1, 110)]}
        w4.step(10, {"A": fcl["A"][:1]}, {"A": 110}.get)
        w4.step(20, {"A": fcl["A"] + [F(14, "BUY", 1, 112)]}, {"A": 113}.get)
        again = sm(w4) == [(5, 12), (14, None)]                         # all closed and a new position in one step's fills: the one ends at 12, the next begins at 14
        w5 = Wc()
        fm = {"A": [F(5, "BUY", 1, 100), dict(F(11, "SELL", 1, 110), res="close")]}
        w5.step(10, {"A": fm["A"][:1]}, {"A": 105}.get)
        w5.step(20, fm, {"A": 110}.get)
        auction = sm(w5) == [(5, 10)]                                   # a closing-auction print lies just before the close it is stamped at (trades.moment: t - 1) - here stamped 11, the moment 10
        return [apart, closed, swap, again, auction]

    class OpenAtTheClose(Worth):                                        # the break: a stretch's beginning taken from the close of the step it began in
        def step(self, t, fills, price):
            n = len(self.vals)
            v = Worth.step(self, t, fills, price)
            for x_ in self.stretches:
                if x_["a"] == n:
                    x_["t0"] = t
            return v

    class EndAtTheLast(Worth):                                          # the break: a stretch's end taken from the last fill of the step
        def _stretch(self, left, first, last):
            Worth._stretch(self, left, last, last)
    mo_good, mo_bad = moments(Worth), [moments(OpenAtTheClose), moments(EndAtTheLast)]
    chk("WHAT IS HELD CHANGES AT A FILL'S MOMENT, by hand: a stretch begins at the moment of the last fill that added or removed a leg in its step and ends at the first one's of the step that ended it (legs at different opens: 5-15 then 15-; a share given back changes no leg: 5-25; a leg out at 12 and another in at 18: 5-12 then 18-; closed and opened again in one step: 5-12 then 14-; a closing-auction print one nanosecond before its stamp)",
        mo_good == [True] * 5, mo_good)
    chk("...EACH BREAK OF THE MOMENTS IS RED: a beginning taken from the step's close (the beginnings), an end taken from the last fill of the step (the swap and the reopening)",
        mo_bad[0][0] is False and mo_bad[1][2] is False and mo_bad[1][3] is False and mo_bad[0] != [True] * 5 and mo_bad[1] != [True] * 5, mo_bad)

    def three(Wc):                                                    # the door, legs entered at different opens, since entry: each case's verdict for a Worth made by Wc
        w1 = Wc()
        door = near(w1.step(10, {"A": [F(5, "BUY", 1, 100), F(15, "SELL", 1, 120)]}, {"A": 110}.get), 110)
        w2 = Wc()
        v2 = [w2.step(10, fa, {"A": 110}.get), w2.step(20, fab, {"A": 110, "B": 50}.get)]
        opens = near(v2[1], 110)
        w3 = Wc()
        v3 = [w3.step(10, fa, {"A": 110}.get), w3.step(20, fab, {"A": 100, "B": 50}.get), w3.step(30, fab, {"A": 105, "B": 50}.get)]
        since = near(w3.read(0, {"take": "highest", "since": "entry"}), 110)
        return [door, opens, since]

    class NextFill(Worth):                                              # the break: the value made from the next candle's fill
        def step(self, t, fills, price):
            return Worth.step(self, t + 10, fills, price)

    class EntryMoves(Worth):                                            # the break: the value the mean of the legs' gains from their own fills - a leg's entry moves it
        def step(self, t, fills, price):
            Worth.step(self, t, fills, price)
            if self.legs:
                self.v = self.vals[-1] = 100 * sum(1 + lg["s"] * (price(n) / lg["p0"] - 1) for n, lg in self.legs.items()) / len(self.legs)
            return self.v

    class LegSince(Worth):                                              # the break: since entry taken from the last leg's fill
        def step(self, t, fills, price):
            was = set(self.legs)
            Worth.step(self, t, fills, price)
            if set(self.legs) - was:
                self.entry = len(self.vals) - 1
            return self.v
    good, bad = three(Worth), [three(NextFill), three(EntryMoves), three(LegSince)]
    chk("...EACH BREAK OF THE VALUE IS RED in its own case: made from the next candle's fill (the door), a leg's entry moving it (the mean of the legs' own gains: B entering leaves A's 110 at 105), since entry from the last leg's fill (the highest 110 at A's close before B entered)",
        good == [True] * 3 and [b_[k] for k, b_ in enumerate(bad)] == [False] * 3, (good, bad))
    # THE MEMBERS STEPPED TOGETHER: one run (Members) equals each member's own run, fill for fill; the group's value beside them by hand
    days = [d for d in cal.dates if d >= "2026-04-01"][:14]
    cl = {"A": [100, 101, 103, 106, 104, 99, 97, 100, 105, 108, 104, 101, 99, 103], "B": [50, 49, 48, 50, 52, 51, 48, 47, 49, 52, 53, 50, 49, 48]}
    rows = {n: [{"date": d, "o": float(c_[max(i - 1, 0)]), "h": float(max(c_[max(i - 1, 0)], c_[i])), "l": float(min(c_[max(i - 1, 0)], c_[i])), "c": float(c_[i]), "v": 1000, "vw": float(c_[i])} for i, d in enumerate(days)] for n, c_ in cl.items()}
    src = tape_of(rows)
    end = _rig_end(cal, days[-1])
    ab, bl = {"src": "close", "what": "above", "obj": {"src": "sma:3"}}, {"src": "close", "what": "below", "obj": {"src": "sma:3"}}
    rule = {"buy": [{"while": [ab], "exec": "next_open"}, {"while": [ab], "exec": "next_open", "act": "leave"}],
            "sell": [{"while": [bl], "exec": "next_open"}, {"while": [bl], "exec": "next_open", "act": "enter"}]}
    key = lambda fs: [(f["t"], f["side"], f["qty"], round(f["price"], 9), f["why"]) for f in fs]
    alone = {n: key(run_rule(n, rule, src, cal, DAY, end)[0]["result"].fills) for n in ("A", "B")}

    def together():
        runs = member_runs(["A", "B"], rule, DAY, cal)
        runs[0].go(src, end)
        return runs[0], runs[0].result(src, end)
    run, many = together()
    one = {n: key(many.of(n).fills) for n in ("A", "B")}
    was = S.Run._each_decide

    def crossed(self, door, T, due):                                    # the break: each member handed the other's book
        self.strategy.at(door, self.books, T)
        names = list(self.names)
        for n in due:
            o = names[1 - names.index(n)]
            d = self.strategy.of[n].decide(door, self.books[o].clone(), self.state[n])
            for od in d.place:
                M.place(self.books[n], od, T, self.cal)
            if d.cancel is True:
                self.books[n].orders = [od for od in self.books[n].orders if od in d.place]
            self.state[n] = d.state
    S.Run._each_decide = crossed
    try:
        _r, many_x = together()
    finally:
        S.Run._each_decide = was
    crossed_ = {n: key(many_x.of(n).fills) for n in ("A", "B")}
    chk("THE MEMBERS STEPPED TOGETHER IN ONE RUN ARE THEIR OWN RUNS, fill for fill: each member's Rule on its own book at its own moments (%d and %d fills); red with each member handed the other's book" % (len(one["A"]), len(one["B"])),
        one == alone and len(one["A"]) > 2 and len(one["B"]) > 2 and crossed_ != alone, (one, alone))
    # A NAME IS A GROUP OF ONE, end to end: bought at the next open while the close is above its SMA 3, all of it sold at the next open
    # after the first close where its value stands 5 % below its highest since entry - by hand, the value 100 x close / the entry fill
    gb = {"src": "position:value", "what": "below", "obj": {"src": "position:value", "take": "highest", "since": "entry", "add": {"k": -0.05, "src": "position:value", "take": "highest", "since": "entry"}}}
    rule_g = {"buy": [{"while": [ab], "exec": "next_open"}], "sell": [{"while": [gb], "exec": "next_open"}]}
    got_g = [(f["side"], f["price"]) for f in run_rule("A", rule_g, src, cal, DAY, end)[0]["result"].fills]
    c_, hand_g, held_, p0_, hi_ = cl["A"], [], False, None, None
    for i in range(len(c_) - 1):
        if not held_:
            if i >= 2 and c_[i] > sum(c_[i - 2:i + 1]) / 3:
                hand_g.append(("BUY", float(c_[i])))                    # the next candle opens at this close
                held_, p0_, hi_ = True, float(c_[i]), None
            continue
        v_ = 100 * c_[i] / p0_
        hi_ = v_ if hi_ is None else max(hi_, v_)
        if v_ < 0.95 * hi_:
            hand_g.append(("SELL", float(c_[i])))
            held_ = False
    chk("...A NAME IS A GROUP OF ONE: the give-back of its own position's value (below its highest since entry + -0.05 x the same) leaves at the open after the first close 5 %% below the highest of 100 x close / the entry fill, by hand (%d fills)" % len(hand_g),
        len(hand_g) >= 4 and any(s_ == "SELL" for s_, _p in hand_g) and got_g == hand_g, (got_g, hand_g))
    g = run.strategy.group
    ends = g.ends
    chk("...THE GROUP'S VALUE IS STEPPED AT EVERY MOMENT FROM EVERY MEMBER'S BOOK, by the same Worth: at each close it is None exactly where neither member holds anything",
        len(g.vals) == len(ends) and all((g.vals[i] is None) == all(_held_at(many.of(n).fills, ends[i]) == 0 for n in ("A", "B")) for i in range(len(ends))) and any(v_ is not None for v_ in g.vals), list(zip(ends, g.vals))[:6])

    # THE PAIR LEAVES BY THE PAIR'S VALUE, NOT A LEG'S: A is bought and B sold short at the one open (the first decision's), both leave at the open after the
    # GROUP's value stands 10 % below its highest since entry. By hand, each close (A long from 100, B short from 50; a leg's equity 100 x close / 100 and
    # 100 x (2 - close / 50), the pair's the mean of the two):
    #   close 1: A 110 -> 110, B 49 -> 102, pair 106 (highest 106)    close 2: A 120 -> 120 (its highest), B 45 -> 110, pair 115 (highest 115)
    #   close 3: A 106 -> 106 = 88.3 % of its highest: A's OWN 10 % fall; B 40 -> 120, pair 113 = 98.3 % of 115: not fallen
    #   close 4: A 104, B 42 -> 116, pair 110 = 95.7 %            close 5: A 105, B 50 -> 100, pair 102.5 = 89.1 % of 115: the PAIR's 10 % fall
    # so both leave at the open after close 5 (A sold at 105, B bought back at 50); a leg reading its own value would leave A alone at the open after close 3
    import candles as _cn_p
    import basket_strategy as BS_p
    each_p = {"src": "each(close~/~othersgeo)", "what": "above", "obj": {"num": 0}}   # a rule of the group's position is a rule of the member (rules.check): the member's line, served 1 at every candle, is above 0
    ca = {"A": [100, 110, 120, 106, 104, 105, 103, 102], "B": [50, 49, 45, 40, 42, 50, 51, 52]}
    tape_by = lambda cs: tape_of({n: [{"date": d, "o": float(c_[max(i - 1, 0)]), "h": float(max(c_[max(i - 1, 0)], c_[i])), "l": float(min(c_[max(i - 1, 0)], c_[i])), "c": float(c_[i]), "v": 1000, "vw": float(c_[i])} for i, d in enumerate(days[:8])] for n, c_ in cs.items()})
    src_p, end_p = tape_by(ca), _rig_end(cal, days[7])
    gv = {"src": "group:value", "what": "below", "obj": {"src": "group:value", "take": "highest", "since": "entry", "add": {"k": -0.1, "src": "group:value", "take": "highest", "since": "entry"}}}
    rule_p = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 80}}, each_p], "exec": "next_open"}, {"while": [gv], "exec": "next_open", "act": "leave"}],
              "sell": [{"while": [gv], "exec": "next_open"}, {"while": [{"src": "close", "what": "below", "obj": {"num": 80}}, each_p], "exec": "next_open", "act": "enter"}]}


    def pair_run(rule_, src_):
        served = {member_series(sp_, m_, col_): [_cn_p.Rows.of(DAY, [{"t": XT.stretch(cal, d, d)[0], "o": None, "h": None, "l": None, "c": 1.0, "v": None, "vw": None, "n": None} for d in days[:8]], cal)] for sp_, col_ in member_specs(rule_) for m_ in ("A", "B")}
        src_ = BS_p.Served(src_, served)
        run_ = member_runs(["A", "B"], rule_, DAY, cal)[0]
        run_.go(src_, end_p)
        many_ = run_.result(src_, end_p)
        return {n: [(f["t"], f["side"], f["price"]) for f in many_.of(n).fills[:2]] for n in ("A", "B")}      # each member's entry and its way out: the rule enters again once its rows turn true again
    got_p = pair_run(rule_p, src_p)
    leave_p = cal.open(days[6])
    hand_p = {"A": [(cal.open(days[1]), "BUY", 100.0), (leave_p, "SELL", 105.0)], "B": [(cal.open(days[1]), "SELL", 50.0), (leave_p, "BUY", 50.0)]}
    chk("THE PAIR LEAVES BY THE PAIR'S VALUE, NOT A LEG'S: A long from 100 and B short from 50, A's own value 10 % below its highest at close 3 (106 of 120) while the pair's is 98.3 % of its highest (113 of 115) - neither leaves there; the pair's stands 10 % below at close 5 (102.5 of 115) and both leave at the next open, A at 105 and B bought back at 50, by hand",
        got_p == hand_p, (got_p, hand_p))
    was_l = Rule._line

    def own_value(self, src, back, d, col=None):                        # the break: a row under the group reads the member's own leg
        return was_l(self, "position:value" if RL.book_line(src) == "group:value" else src, back, d, col)
    Rule._line = own_value
    try:
        got_own = pair_run(rule_p, src_p)
    finally:
        Rule._line = was_l
    chk("...RED when a row under the group reads the member's own leg: A leaves alone at the open after its own 10 % fall (close 3), before the pair does",
        got_own != hand_p and got_own["A"][-1][0] == cal.open(days[4]) and got_own["A"][-1][0] < leave_p, got_own)
    # THE HIGHEST AMONG THE MEMBERS OPENS A SIDE FOR ANOTHER MEMBER: the group's highest of the line drawn for each member is one series, served under one key
    # and read by A's rule and B's alike. By hand (X = 1, the highest at each close 0..7: none, 0.5, 2, 2, 0.5, 3, 3, 0.5; A's own line 5 at every close, B's 0.1):
    # B enters short ("sells short": its own line below 0.5 and the highest above X) at the open after the first close that is above X - close 2 - at 45 (its
    # candle 3's open is close 2); with X = 2.5 first at close 5, filled at the open of candle 6 (50); A (own line 5, never below 0.5) never
    ASP = "each(highest(close~/~othersgeo))"
    own_p = "each(close~/~othersgeo)"
    hi_p = [None, 0.5, 2.0, 2.0, 0.5, 3.0, 3.0, 0.5]
    own_v = {"A": [5.0] * 8, "B": [0.1] * 8}
    short_when = lambda x_: {"buy": [{"while": [{"src": "close", "what": "below", "obj": {"num": -1}}], "exec": "next_open", "act": "leave"}], "sell": [{"while": [{"src": ASP, "what": "above", "obj": {"num": x_}}, {"src": own_p, "what": "below", "obj": {"num": 0.5}}], "exec": "next_open", "act": "enter"}]}

    def across_run(rule_, per_member=False):
        mk = lambda vs_: [_cn_p.Rows.of(DAY, [{"t": XT.stretch(cal, d, d)[0], "o": None, "h": None, "l": None, "c": v_, "v": None, "vw": None, "n": None} for d, v_ in zip(days[:8], vs_) if v_ is not None], cal)]
        served = {}
        for sp_, col_ in member_specs(rule_):
            for m_ in ("A", "B"):
                if sp_ == ASP:
                    served[member_series(sp_, m_, col_)] = mk(own_v[m_] if per_member else hi_p)           # per member: the break - each reads its own value
                else:
                    served[member_series(sp_, m_, col_)] = mk(own_v[m_])
        src_ = BS_p.Served(src_p, served)
        run_ = member_runs(["A", "B"], rule_, DAY, cal)[0]
        run_.go(src_, end_p)
        many_ = run_.result(src_, end_p)
        return {n: [(f["t"], f["side"], f["price"]) for f in many_.of(n).fills[:2]] for n in ("A", "B")}
    keys_p = {member_series(ASP, m_, "top") for m_ in ("A", "B")}
    got_x1, got_x2 = across_run(short_when(1.0)), across_run(short_when(2.5))
    hand_x1, hand_x2 = {"A": [], "B": [(cal.open(days[3]), "SELL", 45.0)]}, {"A": [], "B": [(cal.open(days[6]), "SELL", 50.0)]}
    chk("THE HIGHEST AMONG THE MEMBERS OPENS A SIDE FOR ANOTHER MEMBER: one series of the group under one key (%d), read by A's rule and B's alike - B sells short at the open after the first close the highest of the line drawn for each member stands above X (X = 1: close 2, filled at 45; X = 2.5: close 5, filled at 50), A, whose own line is never below 0.5, never" % len(keys_p),
        len(keys_p) == 1 and got_x1 == hand_x1 and got_x2 == hand_x2, (keys_p, got_x1, hand_x1, got_x2, hand_x2))
    was_ms = member_series

    def own_key(spec, name, col=None):                                  # the break: the series is each member's own, the member's name in the key
        import group_facts as _gf_k
        return _gf_k.end_series(spec + MEMBER_SIGN + str(name), col or "top")
    globals()["member_series"] = own_key
    try:
        got_own_hi = across_run(short_when(1.0), per_member=True)
    finally:
        globals()["member_series"] = was_ms
    chk("...RED when the row reads the member's own value instead of the group's highest: B, whose own line is 0.1, never enters, and the group's highest (3 at close 5) opens nothing",
        got_own_hi != hand_x1 and got_own_hi["B"] == [] and got_own_hi["A"] == [], got_own_hi)
    # CANDLES HELD OF THE GROUP'S POSITION: A is bought at the first open (candle 1), B sold short later (its close falls below 46 only at close 2, its
    # fill the open of candle 3); the group's candles held count from A's fill, the candle it lies in and each one after: 1 at close 1, 2 at close 2, 3 at
    # close 3 - above 2 first at close 3, so BOTH leave at the open of candle 4, B whose own leg is one candle old included (B's own count would be 1 there
    # and reach 3 only at close 5)
    src_h = tape_by({"A": [100, 101, 102, 103, 104, 105, 106, 107], "B": [50, 49, 45, 47, 48, 49, 50, 51]})
    gh = {"src": "group:held", "what": "above", "obj": {"num": 2}}
    rule_h = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 80}}, each_p], "exec": "next_open"}, {"while": [gh], "exec": "next_open", "act": "leave"}],
              "sell": [{"while": [gh], "exec": "next_open"}, {"while": [{"src": "close", "what": "below", "obj": {"num": 46}}, each_p], "exec": "next_open", "act": "enter"}]}
    got_h = pair_run(rule_h, src_h)
    hand_h = {"A": [(cal.open(days[1]), "BUY", 100.0), (cal.open(days[4]), "SELL", 103.0)], "B": [(cal.open(days[3]), "SELL", 45.0), (cal.open(days[4]), "BUY", 47.0)]}
    chk("CANDLES HELD OF THE GROUP'S POSITION COUNT FROM ITS ENTRY: A filled at the open of candle 1, B at the open of candle 3 - above 2 candles held first at close 3, and both leave at the open of candle 4, B after one candle of its own, by hand",
        got_h == hand_h, (got_h, hand_h))

    def own_entry(self, src, back, d, col=None):                        # the break: the group's candles held counted from the member's own fill
        p_ = self._pos
        if RL.book_line(src) == "group:held":
            return None if p_ is None else (0 if p_ is FILL else self._held(p_["filled"], self._steps[-1 - back] if len(self._steps) > back else None, I.split_source(src)[2]))
        return was_l(self, src, back, d, col)
    Rule._line = own_entry
    try:
        got_oe = pair_run(rule_h, src_h)
    finally:
        Rule._line = was_l
    chk("...RED when the group's candles held count from the member's own fill: B, one candle old at close 3, leaves later than A",
        got_oe != hand_h and got_oe["B"][-1][0] > got_oe["A"][-1][0], got_oe)

    # THE NAMES HELD, BY HAND: a count, 0 while nothing is held, known at every close. A long from 5, B short from 15, A out at 25 (a fill at 35 is after
    # the close of 30): closes 4 / 10 / 20 / 30 / 40 hold 0 / 1 / 2 / 1 / 0 ... close 30 holds B alone, close 40 B out at 35 - nothing
    fn = {"A": [F(5, "BUY", 1, 100), F(25, "SELL", 1, 110)], "B": [F(15, "SELL", 1, 50), F(35, "BUY", 1, 50)]}
    pn = {"A": 100, "B": 50}.get
    w_n = Worth()
    ns_n = [(w_n.step(t_, fn, pn), w_n.names[-1])[1] for t_ in (4, 10, 20, 30, 40)]
    chk("THE NAMES HELD ARE A COUNT KNOWN AT EVERY CLOSE: A long from 5, B short from 15, A out at 25, B out at 35 - closes 4, 10, 20, 30, 40 hold 0 / 1 / 2 / 1 / 0 names (0 while nothing is held, never unknown); a fill after a close is not in it (close 4 holds none of the fills at 5 or later)",
        ns_n == [0, 1, 2, 1, 0] and all(isinstance(x_, int) for x_ in w_n.names), (ns_n, w_n.names))
    chk("...read at its offset: the close before the last holds what it held, the one before the run none",
        [w_n.count(0, {}), w_n.count(1, {}), w_n.count(0, {"offset": -1}), w_n.count(0, {"offset": -9})] == [0, 1, 1, 0], [w_n.count(0, {}), w_n.count(1, {})])
    was_s = Worth.step

    def counts_late(self, t, fills, price):                              # the break: the count takes every fill of the books, one after its close too
        v_ = was_s(self, t, fills, price)
        self.names[-1] = sum(1 for fs_ in fills.values() if fs_)
        return v_
    Worth.step = counts_late
    try:
        w_l = Worth()
        got_l = [w_l.step(4, fn, pn), w_l.names[-1]][1]
    finally:
        Worth.step = was_s
    chk("...RED when the count takes a fill after its close: at close 4 it counts both names, none held", got_l == 2 and ns_n[0] == 0, got_l)

    # A PAIR OPENS TOGETHER AND NOTHING IS ADDED TO IT: A (closes 100 ...) is above 80 and B (50 ...) below it at the first close - the entering rows hold while
    # the group holds no name, so A is bought and B sold short at the one open (candle 1). C is at 80 (neither) until close 2, where it is above 80 while the pair is
    # held: it is NOT bought. The pair leaves when the group's candles held pass 2 (close 3, its fills at the open of candle 4); the count is 0 at close 4, and
    # the rows hold again: A and C bought and B sold short, all at the open of candle 5. By hand:
    gn = {"src": "group:names", "what": "below", "obj": {"num": 1}}
    src_n = tape_by({"A": [100, 101, 102, 103, 104, 105, 106, 107], "B": [50, 49, 48, 47, 48, 49, 50, 51], "C": [80, 80, 90, 90, 90, 90, 90, 90]})
    rule_n = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 80}}, each_p, gn], "exec": "next_open"}, {"while": [gh], "exec": "next_open", "act": "leave"}],
              "sell": [{"while": [gh], "exec": "next_open"}, {"while": [{"src": "close", "what": "below", "obj": {"num": 80}}, each_p, gn], "exec": "next_open", "act": "enter"}]}

    def trio_run(rule_, src_):
        served = {member_series(sp_, m_, col_): [_cn_p.Rows.of(DAY, [{"t": XT.stretch(cal, d, d)[0], "o": None, "h": None, "l": None, "c": 1.0, "v": None, "vw": None, "n": None} for d in days[:8]], cal)] for sp_, col_ in member_specs(rule_) for m_ in ("A", "B", "C")}
        src_ = BS_p.Served(src_, served)
        run_ = member_runs(["A", "B", "C"], rule_, DAY, cal)[0]
        run_.go(src_, end_p)
        many_ = run_.result(src_, end_p)
        return {n: [(f["t"], f["side"], f["price"]) for f in many_.of(n).fills] for n in ("A", "B", "C")}
    got_n = trio_run(rule_n, src_n)
    hand_n = {"A": [(cal.open(days[1]), "BUY", 100.0), (cal.open(days[4]), "SELL", 103.0), (cal.open(days[5]), "BUY", 104.0)],
              "B": [(cal.open(days[1]), "SELL", 50.0), (cal.open(days[4]), "BUY", 47.0), (cal.open(days[5]), "SELL", 48.0)],
              "C": [(cal.open(days[5]), "BUY", 90.0)]}
    chk("A PAIR OPENS TOGETHER AND NOTHING IS ADDED TO IT: A long and B short at the open of candle 1; C, above 80 from close 2 while the pair is held, is not bought; both leave at the open of candle 4; the count is 0 at close 4 and A, C and B enter at the one open of candle 5, by hand",
        got_n == hand_n, (got_n, hand_n))
    was_n = Rule._line

    def own_leg(self, src, back, d, col=None):                          # the break: the group's count read from the member's own leg
        return was_n(self, "position:names" if RL.book_line(src) == "group:names" else src, back, d, col)
    Rule._line = own_leg
    try:
        got_nl = trio_run(rule_n, src_n)
    finally:
        Rule._line = was_n
    chk("...RED when the group's count is read from the member's own leg: C, holding none itself, is bought at the open of candle 3 while the pair is held",
        got_nl != hand_n and any(f_[0] == cal.open(days[3]) and f_[1] == "BUY" for f_ in got_nl["C"]), got_nl)
    was_c = Worth.count

    def unknown_flat(self, back, d):                                    # the break: the count unknown while nothing is held
        v_ = was_c(self, back, d)
        return None if v_ == 0 else v_
    Worth.count = unknown_flat
    try:
        got_nu = trio_run(rule_n, src_n)
    finally:
        Worth.count = was_c
    chk("...RED when the count is unknown while nothing is held: no entering row ever holds, nothing is bought", got_nu != hand_n and all(not v_ for v_ in got_nu.values()), got_nu)


def _held_at(fills, t):
    """The signed quantity the fills up to moment t hold."""
    q = sum(f["qty"] * RL.SIDE_OF[f["side"].lower()] for f in fills if f["t"] <= t)
    return 0 if abs(q) <= TRD.FLAT else q


def _rig_asks(chk, cal, DAY, tape_of, XR, W):
    """THE CALENDAR AND THE SPEC'S TEXT ARE ASKED PER RUN, NEVER PER CANDLE: a run over n candles and one over twice as many ask the
    calendar's many-moment forms (span_many, days_of, last_closes, price_ends, decision_times) and parse a spec's family (rules._family) the
    same number of times - the one-moment forms answer each step from the calendar's day lists, a text's family is read once. A count, not a
    time: it cannot flake on a busy machine, and it fails the day a per-candle ask comes back. The candle so far a decision before a close
    reads (timeline.Door.so_far) is the door's own reduction of that candle's finest rows, each ask over all its rows at once: not counted."""
    import execution as E
    import timeline as TL
    names = ("span_many", "days_of", "last_closes", "price_ends")
    inside = [0]
    was_sf = TL.Door.so_far

    def so_far(self, *a, **kw):
        inside[0] += 1
        try:
            return was_sf(self, *a, **kw)
        finally:
            inside[0] -= 1
    rule = {"buy": [{"while": [W("close~s/" + DAY, "above", {"src": "sma:3~s/" + DAY})]}], "sell": [{"while": [W("close~s/" + DAY, "below", {"src": "sma:3~s/" + DAY})]}]}
    counts = {}
    for ex in ("next_open", "at_close"):
        for n in (30, 60):
            days = [d for d in cal.dates if d >= "2025-01-02"][:n]
            px = [100.0 + (7 * k % 11) - (3 * k % 5) for k in range(n)]
            tape = {"T": [{"date": d, "o": p, "h": p + 1, "l": p - 1, "c": p, "v": 1000, "vw": p} for d, p in zip(days, px)]}
            got = dict.fromkeys(names + ("decision_times", "_family"), 0)
            was = {k: getattr(XT, k) for k in names}
            was_e, was_f = E.decision_times, RL._family

            def counted(k, f):
                def g(*a, **kw):
                    if not inside[0]:
                        got[k] += 1
                    return f(*a, **kw)
                g.__name__ = f.__name__
                return g
            for k in names:
                setattr(XT, k, counted(k, was[k]))
            E.decision_times, RL._family, TL.Door.so_far = counted("decision_times", was_e), counted("_family", was_f), so_far
            RL._OF_TEXT.clear()
            try:
                r = run_rule("T", XR(rule, ex, ex), tape_of(tape), cal, end=_rig_end(cal, days[-1]))[0]
            finally:
                for k in names:
                    setattr(XT, k, was[k])
                E.decision_times, RL._family, TL.Door.so_far = was_e, was_f, was_sf
            counts[(ex, n)] = (got, len(r["fills"]))
    same = all(counts[(ex, 30)][0] == counts[(ex, 60)][0] and counts[(ex, 60)][1] > counts[(ex, 30)][1] > 0 for ex in ("next_open", "at_close"))
    chk("THE CALENDAR AND THE SPEC'S TEXT ARE ASKED PER RUN, NEVER PER CANDLE: a rule at the next open and one at the close, over 30 and over 60 candles (more fills over more candles), ask span_many, days_of, last_closes, price_ends, decision_times and a spec's family the same number of times",
        same, counts)


def _rig_end(cal, d):
    """A rig's last day as the moment a run ends at: the end of that trading day."""
    return XT.stretch(cal, None, d)[1]


def _selftest():
    import timeline as TL
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    _rig_reads(chk)
    _rig_seen_read(chk)

    def XR(rule, entry, exit, stop=None, unclear=None):
        """A rule whose buy lines act `entry` and sell lines `exit` - the rigs' rules are about their words (each line states its execution)."""
        out = {s_: [dict(ln, exec=entry if s_ == "buy" else exit) if isinstance(ln, dict) and ("when" in ln or "while" in ln) else ln for ln in rule[s_]] for s_ in ("buy", "sell") if s_ in rule}
        if unclear:
            out["unclear"] = unclear
        return out

    def W(src, what, obj=None, neg=False):
        c = {"src": src, "what": what}
        if obj is not None:
            c["obj"] = obj
        if neg:
            c["not"] = True
        return c
    cal = XT.Calendar.xnys()
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")            # the rigs' stored sizes: a trading day's record and Polygon's finest
    _rig_sets(chk, (DAY, FINE))
    M_ = XT.size_of(FINE)[1].length                                           # the rig lays out its finest candles one after another
    at_open = lambda rows_: [{"t": cal.open(r["date"]), "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": 1000, "vw": r["c"]} for r in rows_]   # each day one finest candle at its open
    tape_of = lambda by: TL.TapeSource({n: [(DAY, rs_), (FINE, at_open(rs_))] for n, rs_ in by.items()})
    days = [d for d in cal.dates if d >= "2026-03-02"][:10]
    rows = [(100, 100, 100, 100), (100, 102, 95, 96), (96, 97, 88, 89), (89, 92, 85, 90), (90, 95, 89, 94), (95, 101, 94, 100), (100, 104, 99, 103),
            (103, 103, 92, 93), (93, 94, 90, 91), (91, 92, 90, 91)]
    cands = [{"date": d, "o": o, "h": h, "l": l, "c": c, "v": 1000, "vw": c} for d, (o, h, l, c) in zip(days, rows)]
    src = tape_of({"T": cands})
    S10 = "swings:10"                                           # a 10 % turn: day 2 confirms the high 102 (downturn at 91.8), day 4 the low 85 (upturn at 93.5), day 7 the high 104 (downturn at 93.6)
    turn = {"buy": [{"when": W(S10, "upturn")}], "sell": [{"when": W(S10, "downturn")}]}

    def fills(rule, *ex):
        r = run_rule("T", XR(rule, *ex), src, cal, end=_rig_end(cal, days[-1]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]], r
    f1, _r = fills(turn, "next_open", "resting")
    chk("next open, exits resting: the upturn on day 4 buys at day 5's open (95); the exit rests at the downturn level as known at each close - day 7 trades through 93.6 (104 x 0.9) and sells there",
        f1 == [(5, "in", 95.0), (7, "out", 93.6)], f1)
    mid5 = cal.open(days[5]) + 3600 * XT.NS                     # an hour into the candle after the upturn's close: its candle not ended
    r_mid = run_rule("T", XR(turn, "next_open", "resting"), src, cal, end=mid5)[0]
    got_mid = [(f["side"], f["price"], f["t"]) for f in r_mid["result"].fills]
    chk("EVERY FILL THE DATA REACHES (2026-11-07): as of an hour into the candle after the upturn's close - that candle not ended - the buy the upturn ordered at its open is a fill already, at 95 at that open; the run's last decision is still the upturn's close",
        got_mid == [("BUY", 95.0, cal.open(days[5]))], (got_mid, "orders", [(od.side, od.kind) for od in (r_mid["result"].book.orders if r_mid["result"].book else [])], "decisions", r_mid["result"].decisions, "halted", r_mid["result"].halted, "fl", r_mid["fills"][-2:]))
    f2, _r = fills(turn, "resting", "resting", None, "hit")
    chk("a resting buy: after day 3's close the upturn level is the low 85 x 1.1 = 93.5 - day 4 opens at 90 and reaches it: bought AT 93.5 the day it happens; the same exit",
        f2 == [(4, "in", 93.5), (7, "out", 93.6)], f2)
    notlost = {"buy": [{"when": W(S10, "upturn"), "while": [W("trade:gain", "below", {"num": 0}, neg=True)]}], "sell": turn["sell"]}
    f5, _r = fills(notlost, "next_open", "resting")
    chk("the last trade's gain: before the first trade there is none - 'its gain is below 0' is false, so its negation holds - the same first trade", f5 == f1, f5)

    def refused(rule, *ex):
        try:
            Rule("T", XR(rule, *ex))
            return None
        except ValueError as e:
            return str(e)
    state = {"buy": [{"while": [W("close", "above", {"src": "sma:3"})]}], "sell": [{"while": [W("close", "below", {"src": "sma:3"})]}]}
    r1 = refused(state, "resting", "next_open")
    r2 = refused(turn, "next_open", "at_close")
    r3 = refused({"buy": [{"when": W("swingscl:10", "upturn")}], "sell": [{"when": W("swingscl:10", "downturn")}]}, "next_open", "resting")
    r4_ = refused({"buy": [{"while": [W("beta:63", "above", {"num": 1})]}], "sell": state["sell"]}, "next_open", "next_open")
    r5 = refused({"buy": [{"when": W("rsi:14", "cross_up", {"num": 30})}], "sell": turn["sell"]}, "resting", "resting")
    r6 = refused({"buy": [{"on": {"src": S10, "ev": "upturn"}}], "sell": [{"on": {"src": S10, "ev": "downturn"}}]}, "next_open", "next_open")
    chk("refused, each said: a line of conditions alone cannot rest; next open and the close never mix; a swings indicator on the closes acts only at the next open; an indicator reading a benchmark is not on the engine yet; a level's cross has no price to rest at; a rule written before the vocabulary",
        r1 and "cannot rest" in r1 and r2 and "one moment" in r2 and r3 and "next open" in r3 and r4_ and "benchmark" in r4_ and r5 and "cannot rest" in r5 and r6 and "before the rules' vocabulary" in r6, (r1, r2, r3, r4_, r5, r6))

    # ---- THE OLD FOLD'S RIGS, ON THE ENGINE (2026-10-03): its behaviour is the strategy chip's specification
    def mk(rows):
        ds = [d for d in cal.dates if d >= "2023-01-03"][:len(rows)]
        cs = [dict(r, date=d, v=1000, vw=r["c"]) for d, r in zip(ds, rows)]
        return cs, tape_of({"T": cs})

    def closes(vals):
        return [{"o": v, "h": v, "l": v, "c": v} for v in vals]

    def run_(rule, rows, *ex):
        cs, sr = mk(rows)
        r = run_rule("T", XR(rule, *ex), sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]]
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

    def hand_events(rows, thr, on_closes):
        """BY HAND, apart from SwingWords: each candle's events {event: the price through its level} and the swing it closes in - a zigzag
        of `thr` on the highs and lows (the closes alone on_closes): the running high confirmed when a candle's low reaches it x (1 - thr),
        the running low when a high reaches it x (1 + thr); a break when a high reaches the last confirmed high not broken yet (a low the
        low), both at once the nearer to the open; a gap through a level fills at the open."""
        out, d, hi, lo, ph, pl, bU, bD = [], 0, None, None, None, None, None, None
        for i, r in enumerate(rows):
            o, h, l = (r["c"], r["c"], r["c"]) if on_closes else (r["o"], r["h"], r["l"])
            ev = {}
            up_b = ph is not None and ph != bU and h >= ph[1]
            dn_b = pl is not None and pl != bD and l <= pl[1]
            if up_b and dn_b:
                up_b, dn_b = (False, True) if o - pl[1] <= ph[1] - o else (True, False)
            if up_b:
                bU, bD = ph, None
                ev["breakup"] = max(o, ph[1])
            if dn_b:
                bD, bU = pl, None
                ev["breakdown"] = min(o, pl[1])
            if hi is None:
                hi, lo = (i, h), (i, l)
            elif d >= 0 and hi[0] < i and l <= hi[1] * (1 - thr):
                ph, d, lo = hi, -1, (i, l)
                ev["downturn"] = min(o, hi[1] * (1 - thr))
            elif d <= 0 and lo[0] < i and h >= lo[1] * (1 + thr):
                pl, d, hi = lo, 1, (i, h)
                ev["upturn"] = max(o, lo[1] * (1 + thr))
            else:
                if d >= 0 and h >= hi[1]:
                    hi = (i, h)
                if d <= 0 and l <= lo[1]:
                    lo = (i, l)
            out.append((ev, d))
        return out

    def hand_fills(rows, evs, buy, sell, sell_rests):
        """BY HAND, a long-only book: `buy` / `sell` (candle's events, its swing) -> fires at that close; the buy fills at the next open,
        the sell at the next open or, resting, at the price through its level from the fill on."""
        out, held, want = [], False, None
        for i, (r, (ev, d)) in enumerate(zip(rows, evs)):
            if want == "in":
                out.append((i, "in", round(r["o"], 4)))
                held = True
            elif want == "out":
                out.append((i, "out", round(r["o"], 4)))
                held = False
            want = None
            if held and sell_rests and sell(ev, d) is not None:
                out.append((i, "out", round(sell(ev, d), 4)))
                held = False
            elif held and not sell_rests and sell(ev, d) is not None:
                want = "out"
            if not held and want is None and buy(ev, d) is not None:
                want = "in"
        return out
    ev_of = lambda name_: lambda ev, d: ev.get(name_)
    swing_of = lambda side_: lambda ev, d: 0 if d == side_ else None
    for label, rule, ex_, on_cl, buy_, sell_ in (("swing turn", turn10, NR, False, ev_of("upturn"), ev_of("downturn")),
                                                ("swing break", {"buy": [bu], "sell": [bd]}, NR, False, ev_of("breakup"), ev_of("breakdown")),
                                                ("swing turn on the closes", {"buy": [{"when": W("swingscl:10", "upturn")}], "sell": [{"when": W("swingscl:10", "downturn")}]}, NN, True, ev_of("upturn"), ev_of("downturn")),
                                                ("swing turn as two states (no event: in while in an up-swing, out while in a down-swing) at the next open", {"buy": [{"while": [W(SWs, "up_swing")]}], "sell": [{"while": [W(SWs, "down_swing")]}]}, NN, False, swing_of(1), swing_of(-1))):
        a = run_(rule, tape, *ex_)
        b = hand_fills(tape, hand_events(tape, 0.10, on_cl), buy_, sell_, ex_[1] == "resting")
        chk("THE SEAM - the %s is a rule on the swings indicator's moments: on the engine, the fills the hand computes on a jagged gapping tape, fill for fill (%d fills)" % (label, len(b)), a == b and len(b) >= 10, (len(a), len(b), [(x, y) for x, y in zip(a, b) if x != y][:3]))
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
    above3 = W("close", "above", {"src": "sma:3"})
    h3 = closes((100, 100, 100, 111, 121, 108, 96, 107, 118, 105))
    r0 = run_(turn10, h3, *NR)
    r1 = run_({"buy": [dict(up, **{"while": [above3]})], "sell": [dn]}, h3, *NR)
    chk("AND with a value, by hand: up-turns on bars 3 and 7 (the plain rule enters at bars 4 and 8); at bar 3 the close before, 100, is not above its SMA(3) 100, at bar 7 the close before, 96, is below its 108.3 - both refused",
        [f[0] for f in r0 if f[1] == "in"] == [4, 8] and r1 == [], (r0, r1))
    below3 = W("close", "below", {"src": "sma:3"})
    r2 = run_({"buy": [dict(up, **{"while": [below3]})], "sell": [dn]}, h3, *NR)
    chk("the mirror: 'the close before BELOW its SMA(3)' takes the bar-7 turn (96 < 108.3; in at bar 8) and refuses bar 3", [f[0] for f in r2 if f[1] == "in"] == [8], r2)
    h3b = [dict(c) for c in h3]; h3b[7] = {"o": 140, "h": 140, "l": 140, "c": 140}
    r2b = run_({"buy": [dict(up, **{"while": [below3]})], "sell": [dn]}, h3b, *NR)
    chk("NO LOOK-AHEAD: the event candle's own close does not reach the decision - bar 7 at 140 instead of 107 leaves the entry at bar 8", [(f[0], f[1]) for f in r2b][:1] == [(8, "in")], r2b)
    r3 = run_({"buy": [dict(up, **{"while": [W("close", "above", {"src": "sma:3"}, neg=True)]})], "sell": [dn]}, h3, *NR)
    r3u = run_({"buy": [dict(up, **{"while": [W("close", "above", {"src": "sma:9"}, neg=True)]})], "sell": [dn]}, h3, *NR)
    chk("NOT: 'not (the close before above its SMA)' takes both turns; a value not known yet satisfies nothing, negated or not", [f[0] for f in r3 if f[1] == "in"] == [4, 8] and r3u == [], (r3, r3u))
    lost = W("trade:gain", "below", {"num": 0})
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
    chk("the last trade's gain, 'after a loss, only a break' as two lines: the first entry follows an up-turn, every entry after a losing trade a break-up, after a paying one an up-turn - both kinds occur",
        len(ins) >= 3 and (ins[0][0] - 1) in wv["upturn"] and all(((f[0] - 1) in wv["breakup"]) if w is False else ((f[0] - 1) in wv["upturn"]) for f, w in zip(ins, won)) and any(w is False for w in won[:len(ins)]) and any(w for w in won[1:len(ins)]), (ins, won))
    chk("before the first trade there is none, which is known: its gain below 0 and above 0 are both false, not below 0 is true",
        run_({"buy": [dict(up, **{"while": [lost]})], "sell": [dn]}, seq, *NR) == [] and run_({"buy": [dict(up, **{"while": [W("trade:gain", "above", {"num": 0})]})], "sell": [dn]}, seq, *NR) == []
        and len(run_({"buy": [dict(up, **{"while": [dict(lost, **{"not": True})]})], "sell": [dn]}, seq, *NR)) >= 2)
    st6 = [{"o": o, "h": max(o, c), "l": min(o, c), "c": c} for o, c in ((100, 100), (100, 100), (100, 100), (101, 106), (107, 109), (108, 99), (98, 97), (97, 104), (105, 108))]
    st_rule = {"buy": [{"while": [above3]}], "sell": [{"while": [below3]}]}
    ro = run_(st_rule, st6, *NN)
    rc = run_(st_rule, st6, "at_close", "at_close")
    chk("lines with no when at the next open: close 106 > SMA 102 on bar 3 -> in at bar 4's open 107; 99 < 104.7 on bar 5 -> out at bar 6's open 98; 104 > 100 on bar 7 -> in at bar 8's open 105",
        ro == [(4, "in", 107.0), (6, "out", 98.0), (8, "in", 105.0)], ro)
    chk("...and at the close, judged a minute before it on the candle so far: in at 106 (bar 3), out at 99 (bar 5), in at 104 (bar 7)", rc == [(3, "in", 106.0), (5, "out", 99.0), (7, "in", 104.0)], rc)

    # ---- A LINE MOVES ONE SIGNED POSITION: a sell line that enters sells short, a buy line that leaves buys back - by hand on small tapes
    def run_s(rule, rows, *ex):
        """(fills as (bar, in | out, price, BUY | SELL, quantity), the run's final book) - each fill's side read from the book's record."""
        cs, sr = mk(rows)
        r = run_rule("T", XR(rule, *ex) if ex else rule, sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]   # a rule whose lines state their own execution, as it is
        bk = r["result"].fills
        return [(b, a, round(px, 4), f["side"], round(f["qty"], 6)) for (b, a, px, *_w), f in zip(r["fills"], bk)], r
    SHORT_ = lambda w_: dict(w_, act="enter")
    BACK_ = lambda w_: dict(w_, act="leave")
    up3, dn3 = {"while": [above3]}, {"while": [below3]}
    sh1, _r = run_s({"sell": [SHORT_(dn3)], "buy": [BACK_(up3)]}, st6, *NN)
    chk("SELLS SHORT AND BUYS BACK, by hand (closes 100 100 100 106 109 99 97 104 108, SMA 3): 99 < 104.7 on bar 5 -> sold short at bar 6's open 98; 104 > 100 on bar 7 -> bought back at bar 8's open 105; "
        "the long rule's entries on bars 3 and 8 (above its SMA) buy nothing - a short-only rule enters only short; the trade a short, its gain the mirror -(105 / 98 - 1)",
        sh1 == [(6, "in", 98.0, "SELL", 1.0), (8, "out", 105.0, "BUY", 1.0)] and _r["cols"]["pos"][6:8] == [-1, -1] and _r["cols"]["pos"][8] == 0
        and abs(TRD.gain(TRD.of_fills(_r["result"].fills)[0]) + (105 / 98 - 1)) < 1e-12 and TRD.of_fills(_r["result"].fills)[0]["side"] == -1, (sh1, _r["cols"]["pos"]))
    two, _r = run_s({"buy": [up3, BACK_(up3)], "sell": [dn3, SHORT_(dn3)]}, st6, *NN)
    chk("AN ENTERING LINE NEVER FIRES WHILE ANYTHING IS HELD, A LEAVING LINE NEVER ON THE OTHER SIDE: bought at bar 4 (106 > 102 on bar 3); on bar 5 (below) the long is sold at bar 6 and the sale short "
        "waits - it fires on bar 6 (97 < 101.7), short at bar 7's open 97; on bar 7 (above) the short is bought back at bar 8 and the buy waits: long to short takes two opens, never one order",
        two == [(4, "in", 107.0, "BUY", 1.0), (6, "out", 98.0, "SELL", 1.0), (7, "in", 97.0, "SELL", 1.0), (8, "out", 105.0, "BUY", 1.0)], two)
    always = {"src": "close", "what": "above", "obj": {"num": 0}}
    never = {"src": "close", "what": "below", "obj": {"num": 0}}
    none_, _r = run_s({"buy": [{"while": [always]}, BACK_({"while": [never]})], "sell": [SHORT_({"while": [always]}), {"while": [never]}]}, st6, *NN)
    chk("BOTH ENTERING LINES AT ONE FLAT CLOSE ORDER NOTHING: a buy and a sale short that fire at every close - no fill, no order resting", none_ == [] and not _r["result"].book.orders and _r["result"].book.pos == 0, (none_, _r["result"].book.orders))
    half, _r = run_s({"sell": [SHORT_(dn3)], "buy": [BACK_(dict(up3, part=0.5))]}, st6, *NN)
    chk("A SHARE BOUGHT BACK LEAVES THE REST SHORT: sold short at bar 6 (98), half bought back at bar 8's open (105) - the book holds -0.5, the trade open with half of it",
        half == [(6, "in", 98.0, "SELL", 1.0), (8, "out", 105.0, "BUY", 0.5)] and abs(_r["result"].book.pos + 0.5) < 1e-12 and _r["cols"]["pos"][8] == -1, (half, _r["result"].book.pos))
    tape_r = [{"o": 100, "h": 100, "l": 100, "c": 100}] * 3 + [{"o": 100, "h": 101, "l": 94, "c": 95}, {"o": 96, "h": 99, "l": 95, "c": 97}, {"o": 97, "h": 112, "l": 96, "c": 108},
                                                              {"o": 107, "h": 108, "l": 100, "c": 101}, {"o": 100, "h": 100, "l": 88, "c": 89}]
    stop_r = {"exec": "resting", "act": "leave", "while": [{"src": "high", "what": "above", "obj": {"num": 110}}]}
    tgt_r = {"exec": "resting", "act": "leave", "while": [{"src": "low", "what": "below", "obj": {"src": "position:entry", "add": {"k": -0.1, "src": "close", "at": "entry"}}}]}
    rr_, _r = run_s({"sell": [dict(SHORT_(dn3), exec="next_open")], "buy": [stop_r, tgt_r]}, tape_r)
    chk("THE RESTING BUY-BACK LINES, by hand: 95 < SMA 3 98.3 on bar 3 -> short at bar 4's open 96, the stop resting above at 110 and the target below at the entry - 0.1 x the close at entry "
        "(96 - 9.5 = 86.5); bar 5 trades up to 112 -> bought back AT the stop 110; 101 < 102 on bar 6 -> short at bar 7's open 100, its target 100 - 10.1 = 89.9, and bar 7 trades down to 88 -> bought back AT 89.9",
        rr_ == [(4, "in", 96.0, "SELL", 1.0), (5, "out", 110.0, "BUY", 1.0), (7, "in", 100.0, "SELL", 1.0), (7, "out", 89.9, "BUY", 1.0)], rr_)
    # THE MIRROR: a short-only rule on a tape is the long-only rule on the tape turned over (each price K - p: the high the low), fill for fill
    K_ = 2 * max(c["h"] for c in tape)
    mirror = [{"o": K_ - c["o"], "h": K_ - c["l"], "l": K_ - c["h"], "c": K_ - c["c"]} for c in tape]
    xdn, xup = {"src": "close", "what": "cross_down", "obj": {"src": "sma:5"}}, {"src": "close", "what": "cross_up", "obj": {"src": "sma:5"}}
    stop_s = {"exec": "resting", "act": "leave", "while": [{"src": "high", "what": "above", "obj": {"src": "position:entry", "add": {"k": 0.3, "src": "atr:5", "at": "entry"}}}]}
    stop_l = {"exec": "resting", "while": [{"src": "low", "what": "below", "obj": {"src": "position:entry", "add": {"k": -0.3, "src": "atr:5", "at": "entry"}}}]}
    ms_, rs_m = run_s({"sell": [{"when": xdn, "exec": "next_open", "act": "enter"}], "buy": [{"when": xup, "exec": "next_open", "act": "leave"}, stop_s]}, tape)
    ml_, rl_m = run_s({"buy": [{"when": xup, "exec": "next_open"}], "sell": [{"when": xdn, "exec": "next_open"}, stop_l]}, mirror)
    trs, trl = TRD.of_fills(rs_m["result"].fills), TRD.of_fills(rl_m["result"].fills)
    gains = [(TRD.gain(a_, a_["parts"][-1]["price"] if a_["held"] else None), TRD.gain(b_, b_["parts"][-1]["price"] if b_["held"] else None)) for a_, b_ in zip(trs, trl) if not a_["held"]]
    chk("THE MIRROR: the short-only rule (sells short when the close crosses below SMA 5, buys back above it or at its stop the entry + 0.3 x the ATR 5 at entry) on a jagged gapping tape is the long-only rule "
        "on the tape turned over (K - each price, the high the low) fill for fill - the same candles, each price K - the other's, its stop's fills too; each trade's gain in dollars the same, its sign the same (%d fills, %d trades)" % (len(ms_), len(gains)),
        len(ms_) >= 10 and len(ms_) == len(ml_) and all(a_[:2] == b_[:2] and a_[4] == b_[4] and {a_[3], b_[3]} == {"BUY", "SELL"} for a_, b_ in zip(ms_, ml_))
        and all(abs(f_s["price"] + f_l["price"] - K_) < 1e-9 and f_s["kind"] == f_l["kind"] and f_s["t"] == f_l["t"] for f_s, f_l in zip(rs_m["result"].fills, rl_m["result"].fills))
        and len(gains) >= 4 and all((g_s > 0) == (g_l > 0) for g_s, g_l in gains)
        and all(abs(a_["side"] * (a_["parts"][-1]["price"] - a_["entry"]) - b_["side"] * (b_["parts"][-1]["price"] - b_["entry"])) < 1e-6 for a_, b_ in zip(trs, trl) if not a_["held"]),
        (ms_[:6], ml_[:6], gains[:4]))
    stops_hit = [f for f in rs_m["result"].fills if f["side"] == "BUY" and f["kind"] == "STP"]
    chk("...and the stop above acts in it: the short is bought back at its stop on some trades (%d)" % len(stops_hit), len(stops_hit) >= 1, len(stops_hit))

    # EVERY POSITION WORD READ FOR A SHORT, by the engine at each decision, equals the hand's: the entry price its sale's price, the candles held
    # the closes since that fill, the share sold the share bought back, the highest high and the lowest low since entry, the last trade's gain
    # the mirror of its price's move in percent
    class _Words(Rule):
        def _decide_close(self, st, kind):
            got = None
            if self._pos is not None:
                got = (self._line("position:entry", 0, {}), self._line("position:held", 0, {}), self._line("position:sold", 0, {}),
                       self._line("high", 0, {"take": "highest", "since": "entry"}), self._line("low", 0, {"take": "lowest", "since": "entry"}))
            g_ = self._line("trade:gain", 0, {})
            self.said.append((self._i, got, None if g_ is NO_TRADE else round(g_, 9)))
            Rule._decide_close(self, st, kind)
    pos_rows = [{"o": 100, "h": 100, "l": 100, "c": 100}] * 3 + [{"o": 100, "h": 101, "l": 94, "c": 95}, {"o": 96, "h": 98, "l": 93, "c": 94}, {"o": 93, "h": 95, "l": 91, "c": 92},
                                                                {"o": 92, "h": 100, "l": 92, "c": 99}, {"o": 100, "h": 102, "l": 99, "c": 101}, {"o": 102, "h": 103, "l": 89, "c": 90}, {"o": 91, "h": 92, "l": 87, "c": 88}]
    keep_ = {"while": [{"src": "close", "what": "above", "obj": {"src": "high", "take": "highest", "since": "entry"}}, {"src": "close", "what": "below", "obj": {"src": "low", "take": "lowest", "since": "entry"}}], "act": "leave"}   # never fires: the stretches since entry kept
    sold_ = {"src": "position:sold", "what": "above", "obj": {"num": 0}}
    rule_w = XR({"sell": [SHORT_(dn3)], "buy": [BACK_(dict(up3, part=0.5)), BACK_({"while": [above3, sold_]}), keep_]}, *NN)
    cs_w, sr_w = mk(pos_rows)
    stg_w = _Words("T", rule_w)
    stg_w.said = []
    run_w = S.Run(stg_w, ["T"], cal, "auto", stg_w.ex.matcher_unclear)
    run_w.go(sr_w, _rig_end(cal, cs_w[-1]["date"]))
    fw = [(f["side"], f["price"], f["qty"]) for f in run_w.result(sr_w).fills]
    hand_w = [(3, None, None), (4, (96, 1, 0.0, 98, 93), None), (5, (96, 2, 0.0, 98, 91), None), (6, (96, 3, 0.0, 100, 91), None), (7, (96, 4, 0.5, 102, 91), None),
              (8, None, round(-100 * (0.5 * (100 / 96 - 1) + 0.5 * (102 / 96 - 1)), 9)), (9, (91, 1, 0.0, 92, 87), round(-100 * (0.5 * (100 / 96 - 1) + 0.5 * (102 / 96 - 1)), 9))]
    said_w = [(i_, None if g_ is None else tuple(round(x_, 9) for x_ in g_), t_) for i_, g_, t_ in stg_w.said if i_ >= 3]
    chk("EVERY POSITION WORD READ FOR A SHORT, by hand: sold short at bar 4's open 96 (95 < 98.3); at each close after, the entry price 96, the candles held 1, 2, 3, 4, the share bought back 0 then 0.5 "
        "(half at bar 7's open 100: 99 > 95 on bar 6), the highest high since entry 98 -> 100 -> 102 and the lowest low 93 -> 91; the rest bought back at bar 8's open 102 (some sold, 101 > 97.3); "
        "flat at bar 8 the last trade's gain the mirror, -(0.5 x (100/96 - 1) + 0.5 x (102/96 - 1)) in percent; short again at bar 9's open 91 (90 < 96.7): its own entry, held 1, its own stretch",
        fw == [("SELL", 96.0, 1.0), ("BUY", 100.0, 0.5), ("BUY", 102.0, 0.5), ("SELL", 91.0, 1.0)] and said_w == hand_w, (fw, said_w))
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
    rx = run_({"buy": [{"when": W("close", "cross_up", {"src": "sma:3"})}], "sell": [{"when": W("close", "cross_down", {"src": "sma:3"})}]}, hx, *NN)
    chk("a price line's cross, by hand (closes 10 10 10 12 9 13, SMA(3) 10, 10.67, 10.33, 11.33): the price crosses above on bar 3 (10 <= 10, 12 > 10.67) -> in at bar 4's open 9; below on bar 4 (9 < 10.33) -> out at bar 5's open 13; above again on bar 5 -> in at bar 6's open 13",
        rx == [(4, "in", 9.0), (5, "out", 13.0), (6, "in", 13.0)], rx)
    import numpy as _np
    rxn = run_({"buy": [{"when": W("close", "cross_up", {"src": "sma:3"})}], "sell": [{"when": W("close", "cross_down", {"src": "sma:3"})}]},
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
    chk("the editor's words are what the engine reads: MACD, a line (an average, a level) and swings speak their family's words; a period with a unit (no spec: an indicator is fed a count of candles), an automatic turn size and a benchmark are refused, each said by its reader; an indicator with no words gets none",
        [vs[k]["family"] for k in ("macd:3,6,3", "sma:20", "rsi:14", "swings:10")] == ["macd", "line", "line", "swings"]
        and "no unit" in vs["rsi:14d"]["refused"] and "auto k" in vs["swings:0"]["refused"] and "benchmark" in vs["beta:63"]["refused"] and vs["boll:20,2"] is None, vs)
    wr = {sp_: (vocabulary(sp_) or {}).get("why_rank", "absent") for sp_ in ("sma:12($others)", "$others", "ret:21(sma:12($others))", "sma:12(close~/~sma:20)", "sma:20", "close", "sma:12(close)", "rsi:14")}
    chk("A LINE'S RANK IS THIS LINE'S WORD, NEVER ITS MACHINE'S USUAL: each member over the others and an SMA 12 of it still hold each name's share price, refused in the owner's words; "
        "the return over 21 candles of that SMA and an SMA of a price over its own average have a rank among their peers; the SMA 20 of the close, the close and the SMA 12 of the close are price levels, said so in words; RSI has one",
        wr["ret:21(sma:12($others))"] is None and wr["sma:12(close~/~sma:20)"] is None and wr["rsi:14"] is None
        and all(wr[k] == RL.rank_refusal(k) and isinstance(wr[k], str) and "share price" in wr[k] for k in ("sma:12($others)", "$others"))
        and all(isinstance(wr[k], str) and "price level" in wr[k] for k in ("sma:20", "close", "sma:12(close)")), wr)
    lvl_e, ret_e = "each(sma:12(close~/~othersgeo))", "each(ret:21(sma:12(close~/~othersgeo)))"
    vx = {s_: vocabulary(s_) for s_ in ("highest(" + lvl_e + ")", "lowest(" + lvl_e + ")", "highest(" + ret_e + ")", "lowest(" + ret_e + ")", "highest(each(rank(ret:21(sma:12(close~/~othersgeo)))))", lvl_e, ret_e)}
    chk("THE HIGHEST AND THE LOWEST AMONG THE MEMBERS OF A LINE THAT KEEPS THE SHARE PRICE ARE REFUSED BY THE ONE OWNER, in its words adapted (the highest of each member over the others, an SMA of it, is just the highest-priced member): "
        "the return over 21 candles of that SMA, and a place, are read as a line (is above / below / crosses); the member's line says the same law of itself (why_across)",
        all("refused" in vx["%s(%s)" % (w_, lvl_e)] and vx["%s(%s)" % (w_, lvl_e)]["refused"] == RL.across_refusal("sma:12(close~/~othersgeo)", w_) and "share price" in vx["%s(%s)" % (w_, lvl_e)]["refused"] and w_ in vx["%s(%s)" % (w_, lvl_e)]["refused"] for w_ in ("highest", "lowest"))
        and all(vx[k]["family"] == "line" and [w[0] for w in vx[k]["while"]] == ["above", "below"] and vx[k]["measures"] == vx[ret_e]["measures"] for k in ("highest(" + ret_e + ")", "lowest(" + ret_e + ")"))
        and vx["highest(each(rank(ret:21(sma:12(close~/~othersgeo)))))"]["family"] == "line"
        and vx[lvl_e]["why_across"] == RL.across_refusal("sma:12(close~/~othersgeo)") and vx[ret_e]["why_across"] is None, vx)
    # AN INDICATOR ON ANOTHER SOURCE, READ BY A RULE (2026-10-06): S's weekly line read on T's daily candles - never inside S's week
    wd = [d for d in cal.dates if "2025-03-03" <= d <= "2025-04-04"]                  # five whole weeks, Mon .. Fri
    s_close = {0: 10.0, 1: 12.0, 2: 11.0, 3: 13.0, 4: 13.0}
    wk_of = {d: k // 5 for k, d in enumerate(wd)}
    tape2 = {"T": [{"date": d, "o": 50.0, "h": 50.0, "l": 50.0, "c": 50.0, "v": 1000, "vw": 50.0} for d in wd],
             "S": [{"date": d, "o": s_close[wk_of[d]], "h": s_close[wk_of[d]], "l": s_close[wk_of[d]], "c": s_close[wk_of[d]], "v": 1000, "vw": s_close[wk_of[d]]} for d in wd]}
    src2 = tape_of(tape2)
    WK = "1W"                                                                       # the candles S's line is read at
    rs = {"buy": [{"while": [W("close~sS/" + WK, "above", {"src": "sma:2~sS/" + WK})]}], "sell": [{"while": [W("close~sS/" + WK, "below", {"src": "sma:2~sS/" + WK})]}]}
    wall_fills = lambda r_: [(XT.wall(f["t"]), f["side"]) for f in r_["result"].fills]
    r2 = run_rule("T", XR(rs, "next_open", "next_open"), src2, cal, end=_rig_end(cal, wd[-1]))[0]
    got2 = wall_fills(r2)
    chk("A RULE READS ANOTHER SOURCE ONLY WHERE IT IS COMPLETE: S's weekly close against its 2-week SMA (week 2: 12 > 11, week 3: 11 < 11.5, week 4: 13 > 12) on T's daily chart - the rule reads weeks alone, so it decides at each week's last close (2026-10-07) and acts at the next open of a week: bought at the open after week 2, sold after week 3, bought again after week 4; never inside a week",
        got2 == [(wd[10] + " 09:30", "BUY"), (wd[15] + " 09:30", "SELL"), (wd[20] + " 09:30", "BUY")] and r2["strategy"].size == WK, got2)
    # A RATIO OF TWO SOURCES (such as XLE relative to QQQ): X's close over Y's close, read on T's chart, against its own SMA 2 -
    # each side read where it lives, the ratio at the ends both sides have; Y missing a day = no ratio that day (the SMA steps over the gap);
    # the future of both sides poisoned changes nothing decided before it
    rd = [d for d in cal.dates if d >= "2025-03-03"][:10]
    x_cl = [10, 11, 13, 12, 10, 9, 12, 14, 15, 13]
    y_cl = [10, 10, 10, 10, 10, 10, 10, 10, 10, 10]
    rowc = lambda d, v: {"date": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 1000, "vw": float(v)}
    tape_r = {"T": [rowc(d, 50) for d in rd], "X": [rowc(d, v) for d, v in zip(rd, x_cl)], "Y": [rowc(d, v) for d, v in zip(rd, y_cl) if d != rd[4]]}   # Y did not trade on day 5
    src_r = tape_of(tape_r)
    RX = "close~sX/1D~/~close~sY/1D"
    rule_r = {"buy": [{"while": [W(RX, "above", {"src": "sma:2(" + RX + ")"})]}], "sell": [{"while": [W(RX, "below", {"src": "sma:2(" + RX + ")"})]}]}
    rr_ = run_rule("T", XR(rule_r, "next_open", "next_open"), src_r, cal, end=_rig_end(cal, rd[-1]))[0]
    got_r = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in rr_["result"].fills]
    ratio_days = [k for k in range(len(rd)) if k != 4]                                 # the days both sides have
    rat = [x_cl[k] / y_cl[k] for k in ratio_days]
    sma2 = [None] + [(rat[j] + rat[j - 1]) / 2 for j in range(1, len(rat))]
    want_r, held_r = [], False
    for j, k in enumerate(ratio_days):
        if sma2[j] is None:
            continue
        if not held_r and rat[j] > sma2[j]:
            held_r = True
            want_r.append((k + 1, "BUY"))
        elif held_r and rat[j] < sma2[j]:
            held_r = False
            want_r.append((k + 1, "SELL"))
    want_r = [w_ for w_ in want_r if w_[0] < len(rd)]
    chk("A RATIO OF TWO SOURCES: X's close over Y's close against its SMA 2, read on T's chart - each side where it lives, the ratio at the ends both have (Y missing day 5: no ratio that day, the average steps over the gap); the engine's fills are the ratio's own columns'",
        got_r == want_r and len(want_r) >= 3, (got_r, want_r))
    # A NESTED RATIO THROUGH THE ENGINE: the ratio's SMA 1 (itself) over its SMA 2, each machine over a ratio of two sources - the sources kept at every depth
    RN = "sma:1(" + RX + ")~/~sma:2(" + RX + ")"
    rule_n = {"buy": [{"while": [W(RN, "above", {"num": 1})]}], "sell": [{"while": [W(RN, "below", {"num": 1})]}]}
    rn_ = run_rule("T", XR(rule_n, "next_open", "next_open"), src_r, cal, end=_rig_end(cal, rd[-1]))[0]
    got_n = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in rn_["result"].fills]
    chk("A RATIO WHOSE SIDES ARE MACHINES OVER A RATIO OF TWO SOURCES: the engine reads each source where it lives at every depth, so the fills are the same as the plain ratio against its SMA 2 by hand (it would be none at all if the sources were lost: X / X is 1)",
        got_n == want_r and I.securities(RN) == {"X", "Y"} and I.split_source(RN)[1] is None, (got_n, want_r))
    v_n = vocabulary(RN, "T")
    chk("... and its words: /vocab speaks of it as a line, and a line the language cannot read is refused in words, never a raw spec nor a failure",
        v_n is not None and v_n.get("family") == "line" and "refused" not in v_n and "~" not in (vocabulary("a~/~b~/~c") or {}).get("refused", "~") and "two lines" in vocabulary("a~/~b~/~c")["refused"], (v_n, vocabulary("a~/~b~/~c")))
    KP = 5
    pois_r = {"T": tape_r["T"], "X": [dict(r_, c=r_["c"] * 0.3, o=r_["o"] * 0.3, h=r_["h"] * 0.3, l=r_["l"] * 0.3, vw=r_["vw"] * 0.3) if i_ > KP else r_ for i_, r_ in enumerate(tape_r["X"])],
              "Y": [dict(r_, c=r_["c"] * 2, o=r_["o"] * 2, h=r_["h"] * 2, l=r_["l"] * 2, vw=r_["vw"] * 2) if rd.index(r_["date"]) > KP else r_ for r_ in tape_r["Y"]]}
    rp_ = run_rule("T", XR(rule_r, "next_open", "next_open"), tape_of(pois_r), cal, end=_rig_end(cal, rd[-1]))[0]
    got_p = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in rp_["result"].fills]
    chk("THE FUTURE CANNOT REACH A RATIO'S DECISION: both sides rewritten after day 6 (X cut to a third, Y doubled: the ratio collapses) - the fills through day 6 and the side decided at day 6's close are the same",
        [f_ for f_ in got_r if f_[0] <= KP + 1] == [f_ for f_ in got_p if f_[0] <= KP + 1] and got_r != got_p, (got_r, got_p))
    bad_r = None
    try:
        run_rule("T", XR({"buy": [{"while": [W("close~sX/1W~/~close~sY/1D", "above", {"num": 1})]}], "sell": [{"while": [W("close", "below", {"num": 0})]}]}, "next_open", "next_open"), src_r, cal, end=_rig_end(cal, rd[-1]))
    except ValueError as ex_:
        bad_r = str(ex_)
    chk("a ratio whose sides read different candle sizes is refused by name", bad_r is not None and "one candle size" in bad_r, bad_r)
    # THE UNIVERSE'S GATE ON A BUY (2026-10-20): the same rule, T a member of the universe on days 1-3 alone (a hand table in place of the
    # world's membership - an adapter in the rig alone): a buy that would fire on day 0 waits; the buy on day 1 fires; the sell on day 4
    # fires though T has left; a buy that would fire on day 6 does not; a list universe holding T buys as if no universe; one not holding T never
    import selection as _sel
    gd = [d for d in cal.dates if d >= "2025-03-03"][:8]
    g_cl = [12, 12, 12, 12, 8, 8, 12, 12]                                        # above 10 on days 0-3, below on 4-5, above again 6-7
    tape_g = {"T": [{"date": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 1000, "vw": float(v)} for d, v in zip(gd, g_cl)]}
    rule_g = {"buy": [{"while": [W("close", "above", {"num": 10})]}], "sell": [{"while": [W("close", "below", {"num": 10})]}]}
    in_days = {gd[1], gd[2], gd[3]}
    was_member, was_names = _sel.member_at, _sel.universe_names
    _sel.member_at = lambda kind, name, t: XT.label_at(cal, int(t) - 1) in in_days
    _sel.universe_names = lambda u: list(dict.fromkeys({"T@old": "T"}.get(t, t) for t in u["list"]))   # the hand world: T@old an id of a piece of T's record, every other id its record's own
    try:
        fills_g = lambda u: [(gd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", dict(XR(rule_g, "next_open", "next_open"), universe=u, slots=1), tape_of(tape_g), cal, end=_rig_end(cal, gd[-1]))[0]["result"].fills]   # XR keeps the lines alone: the universe added after
        got_g = fills_g({"kind": "sp500"})
        got_l = fills_g({"list": ["T"]})
        got_n = fills_g({"list": ["U"]})
        got_r = fills_g({"list": ["T@old"]})
    finally:
        _sel.member_at, _sel.universe_names = was_member, was_names
    chk("THE UNIVERSE'S GATE: a member on days 1-3 alone - bought at day 2's open (not day 1's), sold at day 5's open after it left, never bought again on days 6-7; "
        "a list holding T buys at day 1's open; a list without T never buys",
        got_g == [(2, "BUY"), (5, "SELL")] and got_l == [(1, "BUY"), (5, "SELL"), (7, "BUY")] and got_n == [], (got_g, got_l, got_n))
    chk("A LIST HOLDS ITS SECURITIES WHICHEVER ID IT WAS SAVED WITH: a list naming T by T@old, an id of a piece of T's record, trades T as the list naming T does (its names read through selection.universe_names)",
        got_r == got_l, (got_r, got_l))
    import pickle as _pk
    pk_ok = True
    try:                                                                           # the chart's machine cache pickles every machine (indicators.py): a Rule with a universe must pickle - 2026-10-20 a lambda gate broke every saved strategy on the chart
        _pk.dumps(Rule("T", XR(dict(rule_g, universe={"kind": "sp500"}, slots=1), "next_open", "next_open")))
        _pk.dumps(Rule("T", XR(dict(rule_g, universe={"list": ["T"]}, slots=1), "next_open", "next_open")))
    except Exception as e_pk:
        pk_ok = False
        pk_err = e_pk
    chk("A RULE WITH A UNIVERSE PICKLES (the chart's machine cache does it to every machine): by kind and by list", pk_ok, None if pk_ok else pk_err)
    # A RANK READ BY A RULE (2026-10-21): three members' closes in a matrix built in memory, T among them; the rule on T buys while T is
    # within the top 1 by SMA 2 of the dollars (one volume, so the largest average close), sells when outside - decided at each close from the ranks as they stood
    import rank as _rk
    import facts as _facts
    import dataset_query as _dq2
    import numpy as np
    rd = [d for d in cal.dates if d >= "2025-03-03"][:8]
    rst = [XT.stretch(cal, d, d) for d in rd]
    r_cl = {"A": [10, 10, 10, 10, 10, 10, 10, 10], "B": [12, 12, 12, 12, 12, 12, 12, 12], "T": [8, 9, 13, 14, 15, 11, 9, 9]}
    # SMA 2: A 10, B 12 from slot 1; T: 8.5, 11, 13.5, 14.5, 13, 10, 9 at slots 1..7 -> T's rank: 3, 2, 1, 1, 1, 2 (10 ties A: both 2nd), 3 (slot 0: none)
    # within the top 1 at slots 3, 4, 5 -> bought at slot 4's open; outside at slot 6's close -> sold at slot 7's open

    import candles as _cn
    import world as _W
    sl_r = XT.slots(cal, rst[0][0], rst[-1][1], "1D", _cn.SESSION)                # the eight trading days' candles
    cl_r = np.array([r_cl[n_] for n_ in ("A", "B", "T")], dtype=float)
    mk_r = _W.hand(["A", "B", "T"], [s_ for s_, _e in sl_r], [e_ for _s, e_ in sl_r], {"c": cl_r, "v": np.full(cl_r.shape, 1e6), "vw": cl_r.copy()},
                   np.ones(cl_r.shape, dtype=bool))                                 # the world's own matrix over the hand candles (world.hand)

    _rk.MATRIX = mk_r
    _rk._TABLES.clear()
    load_was2 = _dq2._load
    _dq2._load = lambda: {"matrix": {"starts": np.array([rst[0][0]], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0}
    try:
        tape_r = {"T": [{"date": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 1000, "vw": float(v)} for d, v in zip(rd, r_cl["T"])]}
        rule_r = {"buy": [{"while": [W("rank~usp500(sma:2(dollars))", "top", {"num": 1})]}], "sell": [{"while": [W("rank~usp500(sma:2(dollars))", "nottop", {"num": 1})]}]}
        got_r = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_r, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        rule_e = {"buy": [{"when": W("rank~usp500(sma:2(dollars))", "enter", {"num": 1})}], "sell": [{"when": W("rank~usp500(sma:2(dollars))", "leave", {"num": 1})}]}
        got_e = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_e, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        # FROM THE BOTTOM, the same chip: T's place counted from the smallest - 1, 2, 3, 3, 3, 1 (10 ties A: both last, both 1st from the
        # bottom), 1 at slots 1..7 -> within the bottom 1 at slot 1 (bought at 2's open), outside at 2 (sold at 3's), within at 6 (bought at 7's)
        rule_b = {"buy": [{"while": [W("rank~usp500(sma:2(dollars))", "bottom", {"num": 1})]}], "sell": [{"while": [W("rank~usp500(sma:2(dollars))", "notbottom", {"num": 1})]}]}
        bottom_run = lambda: [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_b, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        got_b = bottom_run()
        rule_be = {"buy": [{"when": W("rank~usp500(sma:2(dollars))", "enter_bottom", {"num": 1})}], "sell": [{"when": W("rank~usp500(sma:2(dollars))", "leave_bottom", {"num": 1})}]}
        bottom_moments = lambda: [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_be, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        got_be = bottom_moments()
        g_ = globals()
        ends_was = g_["FROM_BOTTOM"]
        g_["FROM_BOTTOM"] = ()                                             # BROKEN ON PURPOSE: the row reads the top place instead
        try:
            _rk._TABLES.clear()
            got_bt = bottom_run()
            _rk._TABLES.clear()
            got_bet = bottom_moments()
        finally:
            g_["FROM_BOTTOM"] = ends_was
    finally:
        _rk.MATRIX = None
        _rk._TABLES.clear()
        _facts._TABLES.clear()
        _dq2._load = load_was2
    chk("A RANK READ BY A RULE: T within the top 1 by SMA 2 at slots 3-5 - bought at slot 4's open, sold at slot 7's open (a tie at slot 6 shares 2nd place); 'enters the top' / 'leaves the top' fire the same trade as moments",
        got_r == [(4, "BUY"), (7, "SELL")] and got_e == [(4, "BUY"), (7, "SELL")], (got_r, got_e))
    chk("A PLACE FROM THE BOTTOM READ BY A RULE, the same chip: T within the bottom 1 at slot 1 (bought at 2's open), outside at 2 (sold at 3's), within at 6 where it ties A for last (bought at 7's)",
        got_b == [(2, "BUY"), (3, "SELL"), (7, "BUY")], got_b)
    chk("...RED with the row reading the top place instead", got_bt != got_b, got_bt)
    chk("THE BOTTOM'S MOMENTS, THE MIRROR OF THE TOP'S, by hand: 'enters the bottom 1' at slot 6 (from 3rd at 5 to a tie for last: bought at 7's open); at slot 1 the place before is not known, so no moment; 'leaves the bottom 1' at slot 2 with nothing held sells nothing",
        got_be == [(7, "BUY")], got_be)
    chk("...RED with the moments reading the top place instead", got_bet != got_be, got_bet)
    # A GROUP'S FACTS READ BY A RULE (2026-10-23): the same three closes, a hand tree - {A, T} one cluster, {B} another; the rule on T buys
    # while T is within the top 1 INSIDE ITS CLUSTER by SMA 2 of the dollars (T above A's 10 from slot 2; a tie at slot 6 shares 1st; below at slot 7 -
    # too late to sell), and while ITS CLUSTER is within the top 1 among the clusters by its dollars, added up ({A, T} above B's alone from slot 1)
    import groups as _grp
    import group_facts as _gf
    _rk.MATRIX = _facts.MATRIX = _grp.MATRIX = mk_r
    _grp.TREE = lambda end_ns, ids_: __import__("comove").hand_tree({"A": "r.0", "T": "r.0", "B": "r.1"})
    _rk._TABLES.clear(); _facts._TABLES.clear(); _grp._TABLES.clear(); _gf._TABLES.clear()
    _dq2._load = lambda: {"matrix": {"starts": np.array([rst[0][0]], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0, "by_t": {}}
    GT = _grp.tag({"g": "cluster", "set": "sp500", "window": 3, "res": "1D"})
    try:
        rule_gi = {"buy": [{"while": [W("rank" + GT + "(sma:2(dollars))", "top", {"num": 1})]}], "sell": [{"while": [W("rank" + GT + "(sma:2(dollars))", "nottop", {"num": 1})]}]}
        got_gi = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_gi, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        rule_ga = {"buy": [{"while": [W("grank" + GT + "(sma:2(dollars))", "top", {"num": 1})]}], "sell": [{"while": [W("grank" + GT + "(sma:2(dollars))", "nottop", {"num": 1})]}]}
        got_ga = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_ga, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        AG = "close~/~othersgeo" + GT                                              # each member's close over the others of its group: a price over a line that starts at 100, still a price level
        rule_go = {"buy": [{"while": [W("rank" + GT + "(" + AG + ")", "top", {"num": 1})]}], "sell": [{"while": [W("rank" + GT + "(" + AG + ")", "nottop", {"num": 1})]}]}
        try:
            run_rule("T", XR(rule_go, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))
            said_go = None
        except ValueError as ex_go:
            said_go = str(ex_go)
        RG = "ret:1(" + AG + ")"                                                   # its return over 1 candle: no scale, a place among its peers
        rule_rg = {"buy": [{"while": [W("rank" + GT + "(" + RG + ")", "top", {"num": 1})]}], "sell": [{"while": [W("rank" + GT + "(" + RG + ")", "nottop", {"num": 1})]}]}
        got_go = [(rd.index(XT.label_at(cal, f["t"])), f["side"]) for f in run_rule("T", XR(rule_rg, "next_open", "next_open"), tape_of(tape_r), cal, end=_rig_end(cal, rd[-1]))[0]["result"].fills]
        vg = vocabulary("gvalue" + GT + "(sma:2)~s/1D", "T")
        vocab_ok = vg is not None and "refused" not in vg and vg["family"] == "line" and vg["measures"] == ("group", GT) and vocabulary("rank" + GT + "(sma:2(dollars))~s/1D", "T")["family"] == "rank"
    finally:
        _rk.MATRIX = _facts.MATRIX = _grp.MATRIX = None; _grp.TREE = None
        _rk._TABLES.clear(); _facts._TABLES.clear(); _grp._TABLES.clear(); _gf._TABLES.clear()
        _dq2._load = load_was2
    chk("A GROUP'S FACTS READ BY A RULE: T within the top 1 inside its cluster from slot 2's close - bought at slot 3's open, never sold (a tie shares 1st, the fall at slot 7 is the last close); "
        "its cluster the top 1 among clusters by its dollars from slot 1's close - bought at 2's open, never sold; the words: a machine over the cluster's line is a line measuring its own grouping, a rank inside it speaks the rank's words",
        got_gi == [(3, "BUY")] and got_ga == [(2, "BUY")] and vocab_ok, (got_gi, got_ga, vg))
    # by hand: {A, T}; A flat at 10, so T's others' line is 100 from slot 1 and T's ratio T / 100; A's others are T's growth, 100 x T / 8, so A's
    # ratio 0.8 / T: T is 1st by the level wherever T is above 8.94 - its share price, never its move. By its return over 1 candle (from slot 2,
    # the ratio's second value): T's own step against A's inverse step, T 1st where T rises - slots 2, 3, 4 (bought at 3's open), not at 5
    # (11 below 15: sold at 6's open), not at 6, tied at 7 (9 and 9, both 1st: the last close, nothing after it)
    chk("A RULE READS A PLACE BY WHAT HAS NO SCALE: by its close over the others of its group the rule is refused in the owner's words (it orders the members by their share prices); by its return over 1 candle T is within the top 1 where it rose - bought at slot 3's open, sold at slot 6's (by hand)",
        said_go is not None and said_go == RL.rank_refusal(AG) and got_go == [(3, "BUY"), (6, "SELL")], (said_go, got_go))
    # A UNIVERSE'S LINE READ BY A RULE (breadth, 2026-10-20): three members' closes in a matrix built in memory; the rule on T buys while the
    # share above their own SMA 2 is above 0.5, sells below - decided at each close from the share as it stood there, the future unreachable
    import breadth as _br
    import dataset_query as _dq
    import numpy as np
    bd = [d for d in cal.dates if d >= "2025-03-03"][:8]
    bst = [XT.stretch(cal, d, d) for d in bd]
    b_cl = {"A": [10, 11, 12, 13, 12, 11, 10, 9], "B": [20, 21, 22, 21, 20, 19, 18, 17], "C": [30, 31, 32, 33, 34, 35, 36, 37]}
    # SMA 2 above: A from slot 1 to 3 (11>10.5, 12>11.5, 13>12.5), then below; B slots 1, 2 above, below from 3; C above from slot 1 on
    # share: slot 0 none; 1: 3/3; 2: 3/3; 3: 2/3 (A, C); 4: 1/3; 5: 1/3; 6: 1/3; 7: 1/3  -> above 0.5 at slots 1..3, below from 4

    sl_b = XT.slots(cal, bst[0][0], bst[-1][1], "1D", _cn.SESSION)                # the eight trading days' candles
    cl_b = np.array([b_cl[n_] for n_ in ("A", "B", "C")], dtype=float)
    fake_matrix = _W.hand(["A", "B", "C"], [s_ for s_, _e in sl_b], [e_ for _s, e_ in sl_b], {"c": cl_b}, np.ones(cl_b.shape, dtype=bool))   # world.hand
    _br.MATRIX = fake_matrix
    _facts._TABLES.clear()
    load_was = _dq._load
    _dq._load = lambda: {"matrix": {"starts": np.array([bst[0][0]], dtype=np.int64), "ends": np.array([XT.now_ns()], dtype=np.int64)}, "mtime": 0}
    try:
        tape_b = {"T": [{"date": d, "o": 50.0, "h": 50.0, "l": 50.0, "c": 50.0, "v": 1000, "vw": 50.0} for d in bd]}
        rule_b = {"buy": [{"while": [W("breadth:2~usp500", "above", {"num": 0.5})]}], "sell": [{"while": [W("breadth:2~usp500", "below", {"num": 0.5})]}]}
        rb_ = run_rule("T", XR(rule_b, "next_open", "next_open"), tape_of(tape_b), cal, end=_rig_end(cal, bd[-1]))[0]
        got_b = [(bd.index(XT.label_at(cal, f["t"])), f["side"]) for f in rb_["result"].fills]
        rule_b2 = {"buy": [{"while": [W("sma:2(breadth:2~usp500)", "above", {"num": 0.6})]}], "sell": [{"while": [W("sma:2(breadth:2~usp500)", "below", {"num": 0.6})]}]}
        rb2_ = run_rule("T", XR(rule_b2, "next_open", "next_open"), tape_of(tape_b), cal, end=_rig_end(cal, bd[-1]))[0]
        got_b2 = [(bd.index(XT.label_at(cal, f["t"])), f["side"]) for f in rb2_["result"].fills]
    finally:
        _facts._TABLES.clear()
        _br.MATRIX = None
        _dq._load = load_was
    # SMA 2 of the share: slot 2: 1.0, 3: 0.833, 4: 0.5, 5: 0.333 -> above 0.6 at slots 2, 3; below from 4
    chk("A UNIVERSE'S LINE READ BY A RULE: the share of three members above their own SMA 2 (built in memory) - above 0.5 at slots 1..3 (bought at slot 2's open), below from slot 4 (sold at 5's); "
        "its SMA 2 above 0.6 at slots 2, 3 (bought at 3's open), below from 4 (sold at 5's) - each the share's own column, read through the door",
        got_b == [(2, "BUY"), (5, "SELL")] and got_b2 == [(3, "BUY"), (5, "SELL")], (got_b, got_b2))
    # ...AND ITS EVENTS ARE THE CANDLE'S IN WHICH THEY HAPPEN: T begins trading after S - S's past is not an event on T's first day
    dd = [d for d in cal.dates if d >= "2025-03-03"][:12]
    s_cl = [100, 100, 110, 121, 110, 99, 99, 110, 121, 121, 121, 121]   # 5 % turns on the closes: up on day 2, down on day 4, up on day 7
    row = lambda d, v: {"date": d, "o": float(v), "h": float(v), "l": float(v), "c": float(v), "v": 1000, "vw": float(v)}
    tape3 = {"S": [row(d, v) for d, v in zip(dd, s_cl)], "T": [row(d, 50) for d in dd[5:]]}
    src3 = tape_of(tape3)
    w3 = SwingWords("swingscl:5")
    ups = [k for k, r in enumerate(tape3["S"]) if "upturn" in w3.step(dict(r))]
    rs3 = {"buy": [{"when": W("swingscl:5~sS", "upturn")}], "sell": [{"when": W("swingscl:5~sS", "downturn")}]}
    r3 = run_rule("T", XR(rs3, "next_open", "next_open"), src3, cal, end=_rig_end(cal, dd[-1]))[0]
    got3 = [(tape3["T"][b]["date"], a) for b, a, px, *_w in r3["fills"]]
    chk("A SOURCE'S EVENT IS THE CANDLE'S IN WHICH IT HAPPENS: S turns up on day 2 and on day 7 (its own reader), T trades from day 5 - \"buy when S's swings turn up\" buys T at day 8's open; the turn of day 2 (and the down-turn of day 4) are S's past on T's first day, never read as events then",
        ups == [2, 7] and got3 == [(dd[8], "in")], (ups, got3))
    # ...AT AN INTRADAY SIZE (2026-10-07): S's hourly SMA 2 read on T's days. At the close the day's last hour (15:30 - 16:00) is over;
    # a decision a minute before the close (15:49) sees the hours through 15:30 alone
    hd = [d for d in cal.dates if d >= "2025-03-03"][:7]
    s_last = {3: 12.0, 5: 8.0}                                            # S's last hour of day 3 closes at 12, of day 5 at 8; every other hour at 10
    hv = lambda n, k, b: (s_last.get(k, 10.0) if b == 6 else 10.0) if n == "S" else 50.0
    tape4 = {n: [{"date": d, "o": hv(n, k, 0), "h": max(hv(n, k, b) for b in range(7)), "l": min(hv(n, k, b) for b in range(7)), "c": hv(n, k, 6), "v": 7000, "vw": hv(n, k, 6)}
                 for k, d in enumerate(hd)] for n in ("S", "T")}
    HR = "1h"                                                                       # the candles S's line is read at
    hour = lambda d, b: XT.spans(cal, cal.open(d), cal.close(d), HR, TL.SESSION)[b][0]   # the start of the session's hour b, by the one cut
    min4 = {n: [{"t": hour(d, b), "o": hv(n, k, b), "h": hv(n, k, b), "l": hv(n, k, b), "c": hv(n, k, b), "v": 1000, "vw": hv(n, k, b)} for k, d in enumerate(hd) for b in range(7)]
            for n in ("S", "T")}
    src4 = TL.TapeSource({n: [(DAY, tape4[n]), (FINE, min4[n])] for n in tape4})
    rs4 = {"buy": [{"while": [W("close~sS/" + HR, "above", {"src": "sma:2~sS/" + HR})]}], "sell": [{"while": [W("close~sS/" + HR, "below", {"src": "sma:2~sS/" + HR})]}]}
    r4 = run_rule("T", XR(rs4, "next_open", "next_open"), src4, cal, end=_rig_end(cal, hd[-1]))[0]
    got4, got5 = wall_fills(r4), wall_fills(run_rule("T", XR(rs4, "at_close", "at_close"), src4, cal, end=_rig_end(cal, hd[-1]))[0])
    chk("A RULE READS AN INTRADAY SOURCE AS IT STOOD, AT ITS HOURS (2026-10-07: it reads hours alone, so it decides at each hour's close on T's daily chart): at day 3's last hour S (12) is above its 2-hour average (11) - the session's close, so bought at day 4's open; day 4's first hour (10) is below (11) - sold at the next open of an hour, 10:30; day 5's last hour (8) below (9) holds nothing; day 6's first hour (10) above (9) - bought at 10:30",
        got4 == [(hd[4] + " 09:30", "BUY"), (hd[4] + " 10:30", "SELL"), (hd[6] + " 10:30", "BUY")] and r4["strategy"].size == HR, got4)
    chk("...and a decision a minute before each hour's close sees S's hours through the hour before alone (the hour under way is never read): each of those trades one hour later, at the close of the hour after",
        got5 == [(hd[4] + " 10:30", "BUY"), (hd[4] + " 11:30", "SELL"), (hd[6] + " 11:30", "BUY")], got5)
    # EACH LINE AT ITS OWN WORDS' CLOSES: buy while S's daily close is above its 2-day average, sell while S's hour
    # is below its 2-hour average, on T's daily chart. The rule steps hourly (the sell's size); the buy line is read only at day closes.
    d4 = [d for d in cal.dates if d >= "2025-03-03"][:4]
    s_h = {0: [10] * 7, 1: [12] * 7, 2: [9] + [14] * 6, 3: [14] * 7}           # S's hourly closes; its daily closes 10, 12, 14, 14
    hrow = lambda n, k, b: float(s_h[k][b]) if n == "S" else 50.0
    tape5 = {n: [{"date": d, "o": hrow(n, k, 0), "h": max(hrow(n, k, b) for b in range(7)), "l": min(hrow(n, k, b) for b in range(7)), "c": hrow(n, k, 6), "v": 7000, "vw": hrow(n, k, 6)}
                 for k, d in enumerate(d4)] for n in ("S", "T")}
    min5 = {n: [{"t": hour(d, b), "o": hrow(n, k, b), "h": hrow(n, k, b), "l": hrow(n, k, b), "c": hrow(n, k, b), "v": 1000, "vw": hrow(n, k, b)} for k, d in enumerate(d4) for b in range(7)]
            for n in ("S", "T")}
    rs5 = {"buy": [{"while": [W("close~sS/1D", "above", {"src": "sma:2~sS/1D"})]}], "sell": [{"while": [W("close~sS/" + HR, "below", {"src": "sma:2~sS/" + HR})]}]}
    r5 = run_rule("T", XR(rs5, "next_open", "next_open"), TL.TapeSource({n: [(DAY, tape5[n]), (FINE, min5[n])] for n in tape5}), cal, end=_rig_end(cal, d4[-1]))[0]
    got6 = wall_fills(r5)
    chk("EACH LINE AT ITS OWN WORDS' CLOSES: day 1's candle (ended at its midnight) puts S (12) above its 2-day average (11) - bought at day 2's open; day 2's first hour (9 < 10.5) sells at 10:30; the buy, still true as of day 1, is not read again until day 2's candle ends (14 > 13) - bought back at day 3's open, never at 11:30",
        got6 == [(d4[2] + " 09:30", "BUY"), (d4[2] + " 10:30", "SELL"), (d4[3] + " 09:30", "BUY")] and r5["strategy"].size == HR, got6)
    dres = [decision_res(r_, cr_) for r_, cr_ in ((rs5, "1D"), (rs4, "1D"), (rs, "1D"), ({"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"while": [W("close~sSPY/4h", "below", {"src": "sma:2~sSPY/4h"})]}]}, "1D"),
                                                   ({"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"when": W("swingscl:5", "downturn")}]}, "15m"), ({"buy": [{"while": [W("close~sSPY/1W", "above", {"src": "sma:2~sSPY/1W"})]}], "sell": [{"while": [W("close", "below", {"src": "sma:2"})]}]}, "1D"))]
    try:
        decision_res({"buy": [{"while": [W("close~sSPY/15m", "above", {"src": "sma:2~sSPY/15m"})]}], "sell": [{"while": [W("close", "below", {"src": "sma:2"})]}]}, "10m")
        nodiv = None
    except ValueError as e_:
        nodiv = str(e_)
    chk("THE RULE'S OWN SIZE IS THE FINEST ITS WORDS READ, a word without a source reading the chart's: S's day and hour -> 1h; hours alone -> 1h; weeks alone -> 1W; the chart's day and SPY's 4 hours -> 4h; the chart's alone on a 15-minute chart -> 15m; SPY's week and the chart's day -> 1D; 10- and 15-minute candles, the larger not made of the smaller, refused",
        dres == ["1h", "1h", "1W", "4h", "15m", "1D"] and nodiv is not None and "10m and 15m" in nodiv, (dres, nodiv))
    chk("THE RULE'S OWN SIZE WITHOUT A CHART: a rule whose words all name their candles has one (S's day and hour -> 1h); one with a word reading the chart's "
        "(a swing on the chart's candles; a bare close beside SPY's 15 minutes) has none - its book is the chart's to ask",
        own_res(rs5) == HR and own_res({"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"when": W("swingscl:5", "downturn")}]}) is None
        and own_res({"buy": [{"while": [W("close~sSPY/15m", "above", {"src": "sma:2~sSPY/15m"})]}], "sell": [{"while": [W("close", "below", {"src": "sma:2"})]}]}) is None,
        own_res(rs5))
    sw6 = {"buy": [{"when": W("swingscl:5", "upturn")}], "sell": [{"when": W("swingscl:5", "downturn")}]}
    chk("a swing event on the chart's own candles rests only while the rule steps at the chart's size: alone, both sides can; beside an hourly word the rule steps hourly and reads it through the chart's finished days, which give no level inside the hour - neither side rests",
        lines_facts(sw6, "1D")[1] == {("buy", 0), ("sell", 0)} and lines_facts(dict(sw6, sell=[{"when": W("swingscl:5", "downturn")}, {"while": [W("close~sSPY/1h", "below", {"src": "sma:2~sSPY/1h"})]}]), "1D")[1] == set(), lines_facts(sw6, "1D"))
    vs_ = vocabulary("swingsclwig20:2~sSPY/1W")
    chk("the editor's words for an indicator on another source: its family's, read by the engine's own reader on the source - at an intraday size too",
        vs_ and vs_.get("family") == "swings" and [w[0] for w in vs_["while"]] == ["up_swing", "down_swing"] and (vocabulary("sma:3~sSPY/1h") or {}).get("family") == "line", vs_)
    # A LINE AGAINST ANOTHER LINE (an EMA 50 daily crossing a comparable line)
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
    src6 = tape_of(tape6)
    rs6 = {"buy": [{"when": W("sma:2", "cross_up", {"src": "sma:2~s/1W"})}], "sell": [{"when": W("sma:2", "cross_down", {"src": "sma:2~s/1W"})}]}
    CH = "1D"                                                                       # the chart's candles, which the rule's own line reads
    r6 = run_rule("T", XR(rs6, "next_open", "next_open"), src6, cal, res=CH, end=_rig_end(cal, wd[-1]))[0]
    got7 = [(b, a, px) for b, a, px, *_w in r6["fills"]]
    chk("A DAILY LINE AGAINST A WEEKLY ONE, by hand: T's 2-day average against its own 2-week average (weekly closes 51, 58, 47, 59, 47 - each week counted once its Friday has closed: 54.5 from day 9, 52.5 from day 14, 53 from day 19). Day 17 (50) is at or below 52.5, day 18 (54) above it - an up-cross, bought at day 19's open (59); day 22 (56) above 53, day 23 (52) below - sold at day 24's open (47). The rule decides daily (the finer of the two)",
        got7 == [(19, "in", 59.0), (24, "out", 47.0)] and r6["strategy"].size == CH, got7)
    bad7 = refused({"buy": [{"when": W("sma:2", "cross_up", {"src": "sma:2~sS/1W"})}], "sell": [{"when": W("sma:2", "cross_down", {"src": "sma:2~sS/1W"})}]}, "next_open", "next_open")
    ok7 = refused({"buy": [{"when": W("sma:2~sS", "cross_up", {"src": "sma:2~sS/1W"})}], "sell": [{"when": W("sma:2~sS", "cross_down", {"src": "sma:2~sS/1W"})}]}, "next_open", "next_open")
    chk("the engine judges two lines against the chart's security: T's line against S's weekly one is refused, saying they do not measure the same thing; S's daily line against S's weekly one is a rule",
        bad7 is not None and "do not measure the same thing" in bad7 and ok7 is None, (bad7, ok7))
    mv_ = [(sp_, (vocabulary(sp_, "T") or {}).get("measures")) for sp_ in ("sma:20", "ema:5~sS/1W", "rsi:14", "atr:14", "macd:3,6,3", "swings:10")]
    chk("the editor learns what each line measures on the chart: a price line its security's price (the chart's, or its source's), RSI its own kind, the ATR in its security's price; MACD and swings nothing to compare",
        mv_ == [("sma:20", ("price", "T")), ("ema:5~sS/1W", ("price", "S")), ("rsi:14", ("rsi",)), ("atr:14", ("atr", "T")), ("macd:3,6,3", None), ("swings:10", None)], mv_)
    # THE SESSION UNDER WAY IS A SESSION (2026-10-09: SNDK's EMA 50 crossed below its SMA 200 at 10:00 today on 5-minute candles
    # and the trade stayed open - the schedule held settled days alone): T's 5-minute closes rise all of day A (its trading-day candle
    # stored); day B is under way, its finest candles through 10:44 - 200 .. 205, then 150 in the 10:00 - 10:05 candle
    ub = [d for d in cal.dates if d >= "2025-03-03"][:2]
    blk = {ub[0]: [100.0 + k for k in range(78)], ub[1]: [200.0, 201.0, 202.0, 203.0, 204.0, 205.0] + [150.0] * 9}
    mrow = lambda d, k, j, c: {"t": cal.open(d) + (5 * k + j) * M_, "o": c, "h": c, "l": c, "c": c, "v": 100, "vw": c}
    mins_b = [mrow(d, k, j, c) for d in ub for k, c in enumerate(blk[d]) for j in range(5)]
    day_a = {"date": ub[0], "o": 100.0, "h": 177.0, "l": 100.0, "c": 177.0, "v": 7800, "vw": 140.0}
    rb = {"buy": [{"while": [W("close", "above", {"src": "sma:2"})]}], "sell": [{"while": [W("close", "below", {"src": "sma:2"})]}]}
    srcB = TL.TapeSource({"T": [(DAY, [day_a]), (FINE, mins_b)]})
    runs_b = [run_rule("T", XR(rb, "next_open", "next_open"), src_, cal, res="5m", end=_rig_end(cal, ub[1]))[0]
              for src_ in (srcB, TL.Truncated(srcB, cal, XT.stretch(cal, None, ub[0])[1]))]   # the data reaching day B, and the settled day A alone
    gb, gs = (wall_fills(r_) for r_ in runs_b)
    last_end = runs_b[0]["strategy"].cols["t_end"][-1]
    chk("THE SESSION UNDER WAY IS A SESSION: bought at day A's 09:40 open (101 above its 2-candle average at 09:40); day B's 10:00 - 10:05 candle closes at 150, below its average 177.5 - sold at 10:05, inside the session under way; no candle is read past its data (the last stepped ends at 10:45); with day A's data alone the trade stays open",
        gb == [(ub[0] + " 09:40", "BUY"), (ub[1] + " 10:05", "SELL")] and [f[2] for f in runs_b[0]["fills"]] == [102.0, 150.0] and gs == [(ub[0] + " 09:40", "BUY")]
        and last_end == XT.et(ub[1], "10:45"), (gb, gs, XT.wall(last_end)))
    full_b = [m for m in mins_b if XT.label_at(cal, m["t"]) == ub[0]] + [mrow(ub[1], k, j, (blk[ub[1]] + [150.0] * 78)[k]) for k in range(78) for j in range(5)]   # day B's every finest candle, through 15:59 - its trading-day candle not stored
    srcF = TL.TapeSource({"T": [(DAY, [day_a]), (FINE, full_b)]})
    r5c = run_rule("T", XR(rb, "next_open", "next_open"), srcF, cal, res="5m", end=_rig_end(cal, ub[1]))[0]
    r1d = run_rule("T", XR(rb, "next_open", "next_open"), srcF, cal, res="1D", end=_rig_end(cal, ub[1]))[0]
    chk("ONE RULE AT EVERY SIZE AT THE DATA'S EDGE: day B with every finest candle through 15:59 - the 5-minute rule's last decision is the 15:55 - 16:00 candle's end (the data reaches it); the trading-day rule decides once, at day A's candle's end - day B's candle ends at its midnight, past where the data reaches",
        r5c["strategy"].cols["t_end"][-1] == cal.close(ub[1]) and r1d["result"].decisions == 1, (XT.wall(r5c["strategy"].cols["t_end"][-1]), r1d["result"].decisions))
    asked = []
    kB = cal.index(ub[1])

    class _Watch:                                                                 # a record noting every read of day B - the session under way, whose feed costs a call per name
        def __init__(self, r):
            self.r, self.size = r, r.size

        def held(self, k0, k1, takes, want=None, at=None):
            return self.r.held(k0, k1, takes, want, at)

        def read(self, k0, k1, at=None):
            if k0 <= kB <= k1:
                asked.append(self.size)
            return self.r.read(k0, k1, at)

        def seen(self, k0, k1, held, at=None):
            return self.r.seen(k0, k1, held, at)

        def first(self):
            return self.r.first()

    class Feed(TL.TapeSource):                                                    # a source with a feed: its latest moment day B's close - day B is the session under way
        def latest(self):
            return cal.close(ub[1])

        def records(self, name):
            return [_Watch(r) for r in TL.TapeSource.records(self, name)]
    run_rule("T", XR(rb, "next_open", "next_open"), Feed({"T": [(DAY, [day_a]), (FINE, full_b)]}), cal, res="1D", end=_rig_end(cal, ub[1]))
    n_first = len(asked)
    run_rule("T", XR(rb, "next_open", "next_open"), Feed({"T": [(DAY, [day_a]), (FINE, full_b)]}), cal, res="5m", end=_rig_end(cal, ub[1]))
    chk("THE FEED IS ASKED ONLY WHERE A DECISION CAN FALL INSIDE THE SESSION UNDER WAY: the trading-day rule (its next decision is day B's midnight) never reads day B - over hundreds of names the Strategy pane would ask each one's feed; the 5-minute rule reads it",
        n_first == 0 and len(asked) > 0, (n_first, len(asked)))
    # AN INDICATOR OF ANOTHER LINE THROUGH THE DOOR (2026-10-15): the chart's column and the engine agree; the future cannot reach a decision
    vv = [100, 100, 100, 500, 500, 500, 100, 100, 100, 100]
    cands_v = [dict(c_, v=v_) for c_, v_ in zip(cands, vv)]
    src_v = tape_of({"T": cands_v})
    door_rows = lambda world: TL.Door(TL.Clock(XT.stretch(cal, days[-1], days[-1])[1]), world, cal).candles("T", DAY, None)   # the candles as the chart reads them (the accessor's units: millions of shares, millions of dollars)
    rows_v = door_rows(src_v)

    def fills_on(world, rule):
        r = run_rule("T", XR(rule, "next_open", "next_open"), world, cal, end=_rig_end(cal, days[-1]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]]

    def by_column(col, n_, above, below):
        out, held = [], False
        for k in range(n_ - 1):
            v_ = col[k]
            if v_ is None:
                continue
            if not held and above(k):
                out.append((k + 1, "in")); held = True
            elif held and below(k):
                out.append((k + 1, "out")); held = False
        return out
    N_ = 0.02                                                    # millions of dollars
    floor_rule = {"buy": [{"while": [W("sma:2(dollars)", "above", {"num": N_, "per": DAY})]}], "sell": [{"while": [W("sma:2(dollars)", "below", {"num": N_, "per": DAY})]}]}   # per a 1-day candle: on 1-day candles the number itself
    col_d = I._run("sma:2(dollars)", rows_v)
    got_floor = [(b, a) for b, a, _px in fills_on(src_v, floor_rule)]
    want_floor = by_column(col_d, len(rows_v), lambda k: col_d[k] > N_, lambda k: col_d[k] < N_)
    vol_rule = {"buy": [{"when": W("volume", "cross_up", {"src": "sma:2(volume)"})}], "sell": [{"when": W("volume", "cross_down", {"src": "sma:2(volume)"})}]}
    col_s, col_v = I._run("sma:2(volume)", rows_v), I._run("volume", rows_v)
    xup = lambda k: k >= 1 and None not in (col_s[k], col_s[k - 1]) and col_v[k - 1] <= col_s[k - 1] and col_v[k] > col_s[k]
    xdn = lambda k: k >= 1 and None not in (col_s[k], col_s[k - 1]) and col_v[k - 1] >= col_s[k - 1] and col_v[k] < col_s[k]
    got_vol = [(b, a) for b, a, _px in fills_on(src_v, vol_rule)]
    want_vol = by_column(col_s, len(rows_v), xup, xdn)
    chk("THE SEAM: a dollar-volume floor (SMA 2 of dollar volume above $0.02M) and 'the volume crosses above / below its SMA 2' trade on the engine exactly "
        "where the chart's own columns say, candle for candle - the engine feeding each line's machine through the door, the chart computing the column",
        got_floor == want_floor and len(want_floor) >= 2 and got_vol == want_vol and len(want_vol) >= 1, (got_floor, want_floor, got_vol, want_vol))
    base_rule = {"buy": [{"when": W("volume", "cross_up", {"num": 0.0003, "per": DAY})}], "sell": [{"when": W("volume", "cross_down", {"num": 0.0003, "per": DAY})}]}
    got_base = [(b, a) for b, a, _px in fills_on(src_v, base_rule)]
    chk("the chart's own volume as a line, against a number (millions of shares): it crosses above 300 shares at day 3's close (bought at day 4's open) and below at day 6's (sold at day 7's)",
        got_base == [(4, "in"), (7, "out")], got_base)
    K_ = 5
    poison = [dict(c_, o=c_["o"] * 3, h=c_["h"] * 3, l=c_["l"] * 0.2, c=c_["c"] * 2, vw=c_["c"] * 2, v=c_["v"] * 40) if i_ > K_ else c_ for i_, c_ in enumerate(cands_v)]
    src_p = tape_of({"T": poison})
    clean_f, pois_f = fills_on(src_v, vol_rule), fills_on(src_p, vol_rule)
    clean_d, pois_d = fills_on(src_v, floor_rule), fills_on(src_p, floor_rule)
    upto = lambda fs: [f_ for f_ in fs if f_[0] <= K_]
    side_next = lambda fs: [(b, a) for b, a, _px in fs if b == K_ + 1]
    chk("THE FUTURE CANNOT REACH A DECISION: every candle after day 5 rewritten (prices tripled, volume x40) - the fills through day 5 and the side decided "
        "at day 5's close are the same, for an average of volume and for a dollar-volume floor",
        upto(clean_f) == upto(pois_f) and side_next(clean_f) == side_next(pois_f) and upto(clean_d) == upto(pois_d) and side_next(clean_d) == side_next(pois_d)
        and len(upto(clean_f)) + len(upto(clean_d)) >= 2, (clean_f, pois_f, clean_d, pois_d))
    # THE POSITION HELD (2026-10-15): bought whenever the close is above 0, sold once held 3 candles - each trade the 3 closes after its buy
    held_rule = {"buy": [{"while": [W("close", "above", {"num": 0})]}], "sell": [{"while": [W("position:held~s/" + DAY, "below", {"num": 3}, neg=True)]}]}
    hf = [(b, a) for b, a, _px in fills_on(src_v, held_rule)]
    pairs_ = list(zip(hf[0::2], hf[1::2]))
    chk("THE POSITION HELD: bought at day 1's open, held at least 3 candles of 1 day - its closes on days 1, 2, 3 - sold at day 4's open, bought again at day 5's, "
        "sold at day 8's: every trade sold the open after its third close", hf[:4] == [(1, "in"), (4, "out"), (5, "in"), (8, "out")] and all(o[0] - i[0] == 3 for i, o in pairs_), hf)
    # EVERY LINE AT ANY OF ITS CANDLES: the article's rows by hand, the seams, the future
    hs_, ls_, cs_ = [c_["h"] for c_ in cands_v], [c_["l"] for c_ in cands_v], [c_["c"] for c_ in cands_v]
    brk = {"buy": [{"while": [W("close", "above", {"src": "high", "take": "highest", "n": 3, "offset": -1})]}], "sell": [{"while": [W("close", "below", {"src": "low", "offset": -1})]}]}
    got_brk = [(b, a) for b, a, _px in fills_on(src_v, brk)]
    want_brk = by_column(cs_, len(cands_v), lambda k: k >= 3 and cs_[k] > max(hs_[k - 3:k]), lambda k: k >= 1 and cs_[k] < ls_[k - 1])
    chk("THE BREAKOUT BY HAND: 'the close is above the high 1 back over the last 3' - day 5's 100 above 97, 92, 95 (bought at day 6's open); 'the close is below the low 1 "
        "back' - day 7's 93 below 99 (sold at day 8's open); the engine's trades are the candles' own columns'", got_brk == [(6, "in"), (8, "out")] and got_brk == want_brk, (got_brk, want_brk))
    sell1 = [{"while": [W("position:held~s/" + DAY, "below", {"num": 1}, neg=True)]}]
    v1k = lambda what, k: W("volume", what, {"src": "volume", "offset": -1, "add": {"k": k, "src": "volume", "offset": -1}})
    by_ = lambda pct: [(b, a) for b, a, _px in fills_on(src_v, {"buy": [{"while": [v1k("above", pct / 100.0)]}], "sell": sell1})]
    lt_ = [(b, a) for b, a, _px in fills_on(src_v, {"buy": [{"while": [v1k("below", -0.7)]}], "sell": sell1})]
    chk("+ K x LINE: 'the volume is above the volume 1 back + 0.15 x the volume 1 back' - day 3's 500 against day 2's 100 (bought at day 4's open, held one close, sold at "
        "day 5's); + 3 x it still is, + 5 x it is not; 'below the volume 1 back - 0.7 x the volume 1 back' - day 6's 100 against day 5's 500 (bought at day 7's open)",
        by_(15) == [(4, "in"), (5, "out")] and by_(300) == by_(15) and by_(500) == [] and lt_ == [(7, "in"), (8, "out")], (by_(15), by_(300), by_(500), lt_))
    rd = {"buy": [{"while": [W("sma:3~d", "above", {"num": 0, "per": DAY})]}], "sell": [{"while": [W("sma:3~d", "below", {"num": 0, "per": DAY})]}]}
    ro = {"buy": [{"while": [W("sma:3", "above", {"src": "sma:3", "offset": -1})]}], "sell": [{"while": [W("sma:3", "below", {"src": "sma:3", "offset": -1})]}]}
    a_, b_ = run_(rd, tape, *NN), run_(ro, tape, *NN)
    chk("THE SEAM - a line above itself 1 back is its change above 0: SMA 3 above SMA 3 1 back trades as the change of SMA 3 above 0, fill for fill (%d fills)" % len(a_),
        a_ == b_ and len(a_) >= 10, (a_[:4], b_[:4]))
    WK_ = XT.size_named(1, "week")
    rwd = {"buy": [{"while": [W("close~s/" + WK_ + "~d", "above", {"num": 0, "per": DAY})]}], "sell": [{"while": [W("close~s/" + WK_ + "~d", "below", {"num": 0, "per": DAY})]}]}
    rwo = {"buy": [{"while": [W("close~s/" + WK_, "above", {"src": "close~s/" + WK_, "offset": -1})]}], "sell": [{"while": [W("close~s/" + WK_, "below", {"src": "close~s/" + WK_, "offset": -1})]}]}
    c_, d_ = run_(rwd, tape, *NN), run_(rwo, tape, *NN)
    chk("AN OFFSET COUNTS THE LINE'S OWN CANDLES: on a 1-day chart, the 1-week close above itself 1 back trades as the 1-week close's change above 0 - "
        "1 back is the week before, not the day before (%d fills)" % len(c_), c_ == d_ and len(c_) >= 4, (c_[:4], d_[:4]))
    for nm_, rl_ in (("the breakout", brk), ("+ k x line", {"buy": [{"while": [v1k("above", 0.15)]}], "sell": sell1})):
        cf, pf = fills_on(src_v, rl_), fills_on(src_p, rl_)
        chk("THE FUTURE CANNOT REACH A DECISION (%s, read at offsets and over the last candles): every candle after day 5 rewritten - the fills through day 5 and the "
            "side decided at day 5's close are the same" % nm_, upto(cf) == upto(pf) and side_next(cf) == side_next(pf), (cf, pf))
    # THE ATR BREAKOUT'S EXITS (2026-10-17), by hand: bought at bar 2's open (102) after bar 1's close 101 crossed above 100; the ATR of one candle at
    # entry is bar 1's true range, 6 (its high 101 over bar 0's close 95); the stop at 102 - 1.5 x 6 = 93 (a close below it, sold at the next open),
    # the target at 102 + 2.25 x 6 = 115.5 selling half (resting, from the fill), the rest at the next open after a close below SMA 2 once some is sold
    ex_rule = {"buy": [{"exec": "next_open", "when": W("close", "cross_up", {"num": 100})}],
               "sell": [{"exec": "next_open", "while": [W("close", "below", {"src": "position:entry", "add": {"k": -1.5, "src": "atr:1", "at": "entry"}})]},
                        {"exec": "resting", "part": 0.5, "while": [W("high", "above", {"src": "position:entry", "add": {"k": 2.25, "src": "atr:1", "at": "entry"}}),
                                                                   W("position:sold", "above", {"num": 0}, neg=True)]},
                        {"exec": "next_open", "while": [W("close", "below", {"src": "sma:2"}), W("position:sold", "above", {"num": 0})]}]}
    def run_x(rows):
        cs, sr = mk(rows)
        r = run_rule("T", ex_rule, sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]
        return [(b, a, round(px, 4), q) for b, a, px, _w, q in r["fills"]], r
    head = [{"o": 95, "h": 96, "l": 94, "c": 95}, {"o": 99, "h": 101, "l": 98, "c": 101}, {"o": 102, "h": 104, "l": 101, "c": 103}]
    fx, rx_ = run_x(head + [{"o": 103, "h": 116, "l": 102, "c": 112}, {"o": 112, "h": 113, "l": 105, "c": 106}, {"o": 104, "h": 105, "l": 103, "c": 104}])
    import trades as T
    tr_x = [t for t in T.of_fills(rx_["result"].fills) if t["held"] == 0]   # the trade as the one source reads the book's fills
    chk("THE EXITS BY HAND: bought at 102; bar 3 reaches the target 115.5 - half sold there, resting; bar 4 closes at 106 below its SMA 2 (109) with half sold - the rest "
        "sold at bar 5's open (104); one trade, half at 115.5 and half at 104: (13.24% + 1.96%) / 2 = +7.60%",
        fx == [(2, "in", 102.0, 1.0), (3, "out", 115.5, 0.5), (5, "out", 104.0, 0.5)] and len(tr_x) == 1 and abs(T.gain(tr_x[0]) - (0.5 * (115.5 / 102 - 1) + 0.5 * (104 / 102 - 1))) < 1e-12, (fx, tr_x))
    fs, _r = run_x(head + [{"o": 100, "h": 101, "l": 90, "c": 92}, {"o": 91, "h": 92, "l": 89, "c": 90}])
    chk("...THE STOP: bar 3 closes at 92, below 93 - all sold at bar 4's open (91); the resting target goes with the position (never a short)",
        fs == [(2, "in", 102.0, 1.0), (4, "out", 91.0, 1.0)], fs)
    ff, _r = run_x(head[:2] + [{"o": 102, "h": 120, "l": 101, "c": 110}, {"o": 110, "h": 111, "l": 100, "c": 101}, {"o": 100, "h": 101, "l": 99, "c": 100}])
    chk("...THE TARGET LIVE FROM THE FILL (the ATR at entry is the deciding close's): bar 2 - the candle bought at its open - reaches 115.5: half sold there the same "
        "candle; bar 3 closes at 101 below its SMA 2 (105.5) - the rest at bar 4's open (100)",
        ff == [(2, "in", 102.0, 1.0), (2, "out", 115.5, 0.5), (4, "out", 100.0, 0.5)], ff)
    pz = head + [{"o": 103, "h": 116, "l": 102, "c": 112}, {"o": 200, "h": 300, "l": 1, "c": 2}, {"o": 5, "h": 6, "l": 1, "c": 3}]
    fp, _r = run_x(pz)
    chk("...THE FUTURE CANNOT REACH A DECISION: every candle after bar 3 rewritten - the buy and the half sold at the target are the same", fp[:2] == fx[:2], fp)
    # A LEVEL AS A LINE IN THE FILL, by hand: a stop a share under the entry price rests from the fill's own candle, its level the fill's own line
    def run_f(rule, rows):
        cs, sr = mk(rows)
        r = run_rule("T", rule, sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]]
    up100 = [{"exec": "next_open", "when": W("close", "cross_up", {"num": 100})}]
    stop_l = {"buy": up100, "sell": [{"exec": "resting", "while": [W("low", "below", {"src": "position:entry", "add": {"k": -0.075, "src": "position:entry"}})]}]}
    calm = [{"o": 96, "h": 97, "l": 95, "c": 96}, {"o": 96, "h": 97, "l": 95, "c": 96}]
    f_sl = run_f(stop_l, head[:2] + [{"o": 102, "h": 103, "l": 94, "c": 95}] + calm)
    f_sp = run_f(stop_l, head[:2] + [{"o": 102, "h": 103, "l": 94, "c": 95}, {"o": 300, "h": 400, "l": 1, "c": 2}, {"o": 5, "h": 6, "l": 1, "c": 3}])
    head_s = [{"o": 102, "h": 103, "l": 101, "c": 101}, {"o": 100, "h": 101, "l": 98, "c": 99}]
    stop_s = {"sell": [{"exec": "next_open", "act": "enter", "when": W("close", "cross_down", {"num": 100})}],
              "buy": [{"exec": "resting", "act": "leave", "while": [W("high", "above", {"src": "position:entry", "add": {"k": 0.075, "src": "position:entry"}})]}]}
    f_ss = run_f(stop_s, head_s + [{"o": 98, "h": 106, "l": 97, "c": 104}] + [{"o": 104, "h": 105, "l": 103, "c": 104}] * 2)
    chk("A STOP A SHARE UNDER THE ENTRY PRICE, by hand: 'the low is below the entry price + -0.075 x the entry price', resting - bought at bar 2's open (102), the stop at the fill x "
        "0.925 = 94.35 rests from the fill's own candle, whose low of 94 reaches it; sold short at 98 the mirror 'the high above the entry price + 0.075 x the entry price' buys back at "
        "105.35 the same candle; every candle after bar 2 rewritten changes neither",
        f_sl == [(2, "in", 102.0), (2, "out", 94.35)] and f_ss == [(2, "in", 98.0), (2, "out", 105.35)] and f_sp[:2] == f_sl, (f_sl, f_ss, f_sp))
    trail_f = {"buy": up100, "sell": [{"exec": "resting", "while": [W("low", "below", {"src": "high", "take": "highest", "since": "entry", "add": {"k": -0.08, "src": "high", "take": "highest", "since": "entry"}})]}]}
    f_t1 = run_f(trail_f, head[:2] + [{"o": 102, "h": 110, "l": 95, "c": 108}, {"o": 108, "h": 109, "l": 100, "c": 101}] + calm)
    f_t2 = run_f(trail_f, head[:2] + [{"o": 102, "h": 104, "l": 93, "c": 95}] + calm)
    chk("A TRAIL A SHARE UNDER THE HIGHEST SINCE ENTRY, by hand: 'the low is below the highest high since entry + -0.08 x the highest high since entry' - on the fill's own candle "
        "the stretch since entry is the fill alone (102 x 0.92 = 93.84: a low of 95 leaves it, a low of 93 reaches it there); after it, the candles from the one the buy filled "
        "in (bar 2's high 110 x 0.92 = 101.2, reached by bar 3's low of 100)",
        f_t1 == [(2, "in", 102.0), (3, "out", 101.2)] and f_t2 == [(2, "in", 102.0), (2, "out", 93.84)], (f_t1, f_t2))
    # ...ONLY THE TRADED SECURITY'S OWN PRICE IS THE FILL, at any candle size: an indicator read since entry is not known at the entry decision
    def run_o(line, rows):
        cs, sr = mk(rows)
        rule = {"buy": up100, "sell": [{"exec": "resting", "while": [W("low", "below", {"src": line, "take": "highest", "since": "entry", "add": {"k": -0.08, "src": line, "take": "highest", "since": "entry"}})]}]}
        r = run_rule("T", rule, sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]]
    rows_o = head[:2] + [{"o": 102, "h": 104, "l": 93, "c": 95}, {"o": 96, "h": 97, "l": 90, "c": 96}] + calm
    f_oI = run_o("sma:2", rows_o)
    f_oW = run_o("high~s/1W", rows_o)
    chk("...AN INDICATOR SINCE ENTRY IS NOT THE FILL, by hand: 'the low is below the highest SMA 2 since entry + -0.08 x it', bought at bar 2's open (102) - on the fill's own candle "
        "nothing rests (its low of 93 would reach the fill x 0.92 = 93.84); from the next candle it prices as before: the SMA 2 of 98 on bar 2 x 0.92 = 90.16, reached by bar 3's "
        "low of 90; the traded security's own high at weekly candles is its price at another size - the fill alone on the fill's own candle, sold there at 93.84",
        f_oI == [(2, "in", 102.0), (3, "out", 90.16)] and f_oW == [(2, "in", 102.0), (2, "out", 93.84)], (f_oI, f_oW))
    rows_t1 = head[:2] + [{"o": 102, "h": 110, "l": 95, "c": 108}, {"o": 108, "h": 109, "l": 100, "c": 101}] + calm
    rows_t2 = head[:2] + [{"o": 102, "h": 104, "l": 93, "c": 95}] + calm
    f_i1, f_i2, f_iW = run_o("high~sT", rows_t1), run_o("high~sT", rows_t2), run_o("high~sT/1W", rows_o)
    chk("...THE TRADED SECURITY NAMED BY ITS OWN ID IS THE TRADED SECURITY: 'the highest high of T since entry' on T's own rule rests exactly as the bare high does - the fill "
        "alone on the fill's own candle (sold there at 93.84), the candles since the fill after it (110 x 0.92 = 101.2); at weekly candles the same as the unnamed form",
        f_i1 == f_t1 == [(2, "in", 102.0), (3, "out", 101.2)] and f_i2 == f_t2 and f_iW == f_oW, (f_i1, f_i2, f_iW))
    trail_b = {"buy": up100, "sell": [{"exec": "resting", "while": [W("low", "below", {"src": "high", "take": "highest", "since": "entry", "offset": -1, "add": {"k": -0.08, "src": "high", "take": "highest", "since": "entry", "offset": -1}})]}]}
    f_b = run_f(trail_b, head[:2] + [{"o": 102, "h": 110, "l": 93, "c": 108}, {"o": 108, "h": 109, "l": 100, "c": 101}, {"o": 104, "h": 105, "l": 100, "c": 101}, {"o": 96, "h": 97, "l": 95, "c": 96}])
    chk("...SINCE ENTRY AS IT STOOD A CANDLE BACK IS NOT THE FILL: 'the low is below the highest high since entry one candle back + -0.08 x it', bought at bar 2's open (102) - "
        "on the fill's own candle there is no such stretch and nothing rests (its low of 93 would reach the fill x 0.92 = 93.84); on bar 3 the stretch ending a candle back still "
        "ends before the fill (bar 3's low of 100 would reach 101.2); on bar 4 it is bar 2 alone (110 x 0.92 = 101.2), reached by bar 4's low of 100",
        f_b == [(2, "in", 102.0), (4, "out", 101.2)], f_b)
    # THE TWO IDEAS, by hand: a row on each of its last 3 candles is the three rows at offsets 0, -1, -2; the trailing
    # stop - the close below the highest high since entry + -1 x the ATR at entry - from the candle the buy filled in, never before it

    def run_t(rule, rows):
        cs, sr = mk(rows)
        r = run_rule("T", rule, sr, cal, end=_rig_end(cal, cs[-1]["date"]))[0]
        return [(b, a, round(px, 4)) for b, a, px, *_w in r["fills"]]
    held1 = [{"exec": "next_open", "while": [W("position:held~s/" + DAY, "below", {"num": 1}, neg=True)]}]
    rr3 = [{"o": o, "h": max(o, c) + 1, "l": min(o, c) - 1, "c": c} for o, c in ((99, 100), (101, 100), (100, 99), (99, 98), (98, 99), (99, 98), (98, 97), (97, 96), (96, 97), (97, 98), (98, 99))]
    each3 = {"buy": [{"exec": "next_open", "while": [dict(W("close", "below", {"src": "open"}), each=3)]}], "sell": held1}
    rows3 = {"buy": [{"exec": "next_open", "while": [W("close", "below", {"src": "open"}), dict(W("close", "below", {"src": "open", "offset": -1}), offset=-1),
                                                     dict(W("close", "below", {"src": "open", "offset": -2}), offset=-2)]}], "sell": held1}
    e3, r3_ = run_t(each3, rr3), run_t(rows3, rr3)
    chk("ON EACH OF THE LAST 3 CANDLES: three red candles (bars 1-3, bars 5-7) buy at the next open, sold after one candle held - the one row trades as the three rows at "
        "offsets 0, -1, -2, fill for fill", [(b, a) for b, a, _px in e3] == [(4, "in"), (5, "out"), (8, "in"), (9, "out")] and e3 == r3_, (e3, r3_))
    trail = {"buy": [{"exec": "next_open", "when": W("close", "cross_up", {"num": 100})}],
             "sell": [{"exec": "next_open", "while": [W("close", "below", {"src": "high", "take": "highest", "since": "entry", "add": {"k": -1.0, "src": "atr:1", "at": "entry"}})]}]}
    tail_t = [{"o": 103, "h": 110, "l": 102, "c": 108}, {"o": 108, "h": 112, "l": 107, "c": 109}, {"o": 109, "h": 111, "l": 104, "c": 105}, {"o": 104, "h": 105, "l": 100, "c": 101}]
    ft = run_t(trail, head + tail_t)
    fb = run_t(trail, [dict(head[0], h=200)] + head[1:] + tail_t)
    fz = run_t(trail, head + tail_t[:2] + [{"o": 300, "h": 400, "l": 1, "c": 2}, {"o": 5, "h": 6, "l": 1, "c": 3}])
    chk("THE TRAILING STOP BY HAND: bought at bar 2's open (102), the ATR at entry 6; the highest high since entry 104, 110, 112 - the line 98, 104, 106 - bar 5 closes at "
        "105 below 106: sold at bar 6's open (104)", ft == [(2, "in", 102.0), (6, "out", 104.0)], ft)
    chk("...SINCE ENTRY STARTS AT THE CANDLE THE BUY FILLED IN: a high of 200 before it changes nothing", fb == ft, fb)
    chk("...THE FUTURE CANNOT REACH A DECISION: every candle after bar 4 rewritten - the buy, and holding through bar 4's close, the same", fz[:1] == ft[:1] and all(f_[0] > 5 or f_[1] == "in" for f_ in fz), fz)
    # A NUMBER PER A CANDLE SIZE (2026-10-18), by hand: three sessions of 1-minute candles read as 1h candles; "the volume is above 0.39 M shares
    # per 1-day candle" - a 1h candle's share of a 390-minute session 60/390 (0.06 M = 60,000 shares), the 15:30 candle's 30/390 (30,000)
    import candles as _cn
    d3 = [d for d in cal.dates if d >= "2026-03-02"][:3]
    busy = {(0, "11:30"): 2000, (1, "15:30"): 1500, (2, "12:30"): 500, (2, "13:30"): 1200, (2, "14:30"): 500}   # shares a minute in the candle starting then (1,000 elsewhere: exactly the threshold - not above)
    mins_ = []
    for di, d in enumerate(d3):
        for a_, b_ in XT.spans(cal, cal.open(d), cal.close(d), XT.size_named(1, "hour"), _cn.SESSION):
            per_min = busy.get((di, XT.wall(a_)[11:16]), 1000)
            for t_ in range(a_, b_, 60 * 10 ** 9):
                mins_.append({"t": t_, "o": 100.0, "h": 100.5, "l": 99.5, "c": 100.0, "v": per_min, "vw": 100.0})
    days3 = [{"date": d, "o": 100.0, "h": 100.5, "l": 99.5, "c": 100.0, "v": sum(m_["v"] for m_ in mins_ if XT.label_at(cal, m_["t"]) == d), "vw": 100.0} for d in d3]
    tape_h = TL.TapeSource({"T": [(DAY, days3), (FINE, mins_)]})
    H1 = XT.size_named(1, "hour")
    per_rule = {"buy": [{"exec": "next_open", "while": [W("volume", "above", {"num": 0.39, "per": DAY})]}],
                "sell": [{"exec": "next_open", "while": [W("position:held", "below", {"num": 1}, neg=True)]}]}
    rh = run_rule("T", per_rule, tape_h, cal, res=H1, end=_rig_end(cal, d3[-1]))[0]
    got_h = [(XT.wall(f["t"])[5:16], f["side"]) for f in rh["result"].fills]
    want_h = [(d3[0][5:] + " 12:30", "BUY"), (d3[0][5:] + " 13:30", "SELL"), (d3[2][5:] + " 09:30", "BUY"), (d3[2][5:] + " 10:30", "SELL"), (d3[2][5:] + " 14:30", "BUY"), (d3[2][5:] + " 15:30", "SELL")]
    chk("A NUMBER PER A CANDLE SIZE BY HAND: hourly candles from minutes, 0.39 M shares per 1-day candle - the 11:30 hour's 120,000 shares above its 60,000 (bought at 12:30, "
        "sold after one candle at 13:30); the 15:30 candle's 45,000 above its 30,000 - its 30 minutes count for 30/390 (bought at the next session's open); day 3's 13:30 hour's "
        "72,000 above 60,000 (bought at 14:30); every 60,000 hour and 30,000 half hour exactly at the threshold, not above", got_h == want_h, got_h)
    sma_rule = {"buy": [{"exec": "next_open", "while": [W("sma:2(volume)", "above", {"num": 0.39, "per": DAY})]}], "sell": per_rule["sell"]}
    rs_ = run_rule("T", sma_rule, tape_h, cal, res=H1, end=_rig_end(cal, d3[-1]))[0]
    got_s = [(XT.wall(f["t"])[5:16], f["side"]) for f in rs_["result"].fills]
    want_s = [(d3[0][5:] + " 12:30", "BUY"), (d3[0][5:] + " 13:30", "SELL"), (d3[2][5:] + " 09:30", "BUY"), (d3[2][5:] + " 10:30", "SELL")]
    chk("...THROUGH ITS AVERAGE: SMA 2 of volume against 0.39 x SMA 2 of the shares - after the 11:30 hour (90,000 against 60,000); after day 1's 15:30 (45,000 against "
        "0.39 x (60 + 30) / 780 = 45,000: equal, not above); after day 2's 15:30 (52,500 against 45,000); day 3's busy 13:30 hour after a quiet one (51,000 against 60,000: not "
        "above - the raw rule bought there)", got_s == want_s, got_s)
    rd_ = run_rule("T", per_rule, tape_h, cal, res=DAY, end=_rig_end(cal, d3[-1]))[0]
    got_d = [(XT.wall(f["t"])[5:16], f["side"]) for f in rd_["result"].fills]
    chk("...ON CANDLES OF THE SIZE IT NAMES THE NUMBER IS ITSELF: 1-day candles - day 1's 0.45 M above 0.39 (bought at day 2's open, sold after one candle at day 3's); day 3's "
        "0.342 M not above", got_d == [(d3[1][5:] + " 09:30", "BUY"), (d3[2][5:] + " 09:30", "SELL")], got_d)
    walk_ = {"in": 0, "walked": 0}                                  # the calendar walked (spans / count) while a candle's share was asked: never, at a decision
    was_ = (Rule._share_of, XT.spans, XT.count)

    def asked_(self_, *a_):
        walk_["in"] += 1
        try:
            return was_[0](self_, *a_)
        finally:
            walk_["in"] -= 1

    def counted_(f_):
        def g_(*a_, **k_):
            walk_["walked"] += 1 if walk_["in"] else 0
            return f_(*a_, **k_)
        return g_
    Rule._share_of, XT.spans, XT.count = asked_, counted_(XT.spans), counted_(XT.count)
    try:
        cal._ns_shares.clear()
        made_, runs_ = [XT.shares_made[0]], []
        for _ in range(2):
            runs_.append(run_rule("T", sma_rule, tape_h, cal, res=H1, end=_rig_end(cal, d3[-1]))[0])
            made_.append(XT.shares_made[0])
    finally:
        Rule._share_of, XT.spans, XT.count = was_
    steps_ = len(runs_[0]["cols"]["t"])
    first_, again_ = made_[1] - made_[0], made_[2] - made_[1]
    chk("A CANDLE'S SHARE IS THE CALENDAR'S, COMPUTED ONCE (2026-12-16: a chart's rule chip spent seconds walking the calendar for each candle's share, again in every run): "
        "two runs of the hourly rule over %d decisions walk the calendar at no decision; the first has the calendar compute every candle of its days once (%d, in arrays), "
        "the second none - and both decide the same" % (steps_, first_),
        walk_["walked"] == 0 and steps_ > 10 and first_ > 0 and again_ == 0 and [f["t"] for f in runs_[0]["result"].fills] == [f["t"] for f in runs_[1]["result"].fills] == [f["t"] for f in rs_["result"].fills],
        (walk_, steps_, made_))
    import groups as _gp_r
    T_r = _gp_r.tag({"g": "sector", "set": "sp500"})
    ratio_r = "close~s/" + DAY + "~/~othersgeo" + T_r + "~s/" + DAY
    pair_r = Sourced("sma:20(" + ratio_r + ")", None, DAY, "T@1")
    chk("A RATIO ONE SIDE OF WHICH IS A GROUP'S FACT IS A RATIO OF TWO SOURCES: each side read where it lives - the close on the rule's own candles, the geometric average of the others of its group for the rule's security through the door - the SMA over the ratio stepped as the engine steps a ratio's machines",
        pair_r.pair is not None and pair_r.pair[1].line == "othersgeo" + T_r + "~sT@1" and pair_r.pair[0].line is None and len(pair_r.outers) == 1, (pair_r.pair, pair_r.pair and pair_r.pair[1].line))
    bare_r = "close~/~othersgeo" + T_r                                  # the chart's line as the chart writes it: no size, read at the rule's candles
    pair_b = Sourced("sma:20(" + bare_r + ")", None, H1, "T@1")
    voc_b = [vocabulary(s_) for s_ in (bare_r, "sma:20(" + bare_r + ")", "sma:5(sma:20((" + bare_r + ")~/~sma:2))")]
    chk("...WRITTEN WITH NO SIZE IT IS THE SAME RATIO AT THE RULE'S CANDLES: the chart's own line read by a rule as written - each side at the candles the rule steps at, the fact for the rule's security; at any depth (a ratio inside a ratio, machines over it); a ratio of the name's own lines stays its own candles'",
        _sourced(bare_r) and _sourced("sma:20(" + bare_r + ")") and _sourced("(" + bare_r + ")~/~sma:2") and not _sourced("close~/~sma:20") and not _sourced("sma:5(close~/~sma:20)")
        and pair_b.pair is not None and pair_b.pair[0].sres == H1 and pair_b.pair[0].tk is None and pair_b.pair[1].line == "othersgeo" + T_r + "~sT@1" and pair_b.pair[1].sres == H1 and len(pair_b.outers) == 1
        and all(v_ is not None and "refused" not in v_ and v_["family"] == "line" for v_ in voc_b), (voc_b, pair_b.pair and [(p_.tk, p_.sres, p_.line) for p_ in pair_b.pair]))
    import groups as GP_s
    import exchange_time as XT_s
    T_s, D_s, H_s = GP_s.tag({"g": "sector", "set": "sp500"}), XT_s.size_named(1, "day"), XT_s.size_named(1, "hour")
    one_ = ["%s(close~/~othersgeo%s)~s/%s" % (o_, T_s, D_s) for o_ in ("sma:20", "ret:1", "ema:20", "rsi:14")] + ["sma:20(ret:1(close~/~othersgeo%s))~s/%s" % (T_s, D_s)]
    voc_s = [vocabulary(s_) for s_ in one_]
    src_s = Sourced(one_[0], rule_res=H_s)
    chk("A ROW READS THE CHIP'S ONE SPELLING: a machine over a ratio with a group's fact on one side, at a set candle size, as the chart draws it - read by its base, each side at the line's own size "
        "(never the rule's), the machine over it stepped over their quotient; a machine over a machine over it too",
        all(v_ is not None and "refused" not in v_ for v_ in voc_s) and src_s.pair is not None and [p_.sres for p_ in src_s.pair] == [D_s, D_s] and len(src_s.outers) == 1,
        (voc_s, src_s.pair and [(p_.sres, p_.line) for p_ in src_s.pair]))
    # THE SEAM FROM THE LINE'S FIRST VALUE: the name's close over a group's fact that begins at candle 25 - the chart's column (indicators, its candles from
    # the series' first) and the engine's reading (Sourced, fed each side's candles as they end) of the line and of SMA 5 over it, equal at every candle
    import math as _m_s
    import group_facts as _gf_s

    class _Fed:
        """A hand door's feed: the candles ended by the moment asked, each once."""
        def __init__(self, rows):
            self.rows, self.k = rows, 0

        def upto(self, door, t_end):
            got = []
            while self.k < len(self.rows) and self.rows[self.k]["t_end"] <= t_end:
                got.append(self.rows[self.k])
                self.k += 1
            return got
    first_s = 25
    rows_x = [{"t": k * 100, "tEnd": k * 100 + 100, "t_end": k * 100 + 100, "label": str(k), "o": x, "h": x, "l": x, "c": x, "v": 1e6, "vw": x}
              for k, x in enumerate(50.0 + 6.0 * _m_s.sin(k / 3.0) + 0.2 * k for k in range(60))]
    rows_f = [dict(r_, c=40.0 + 4.0 * _m_s.cos(k / 4.0)) for k, r_ in enumerate(rows_x) if k >= first_s]
    sma_s = "sma:5(" + bare_r + ")"
    was_s = I.series_candles, I.dq._load, I._kept_values, _gf_s.candles, _gf_s.read_by
    I.series_candles = lambda tk, g, r, t0, t1, e, o: [c_ for c_ in rows_x if t0 is None or c_["t"] >= t0]
    I.dq._load, I._kept_values = (lambda: {}), (lambda spec, tk, r, e, cands: I._runs(spec, cands))
    _gf_s.candles = lambda spec, size, name, t0=None, t1=None, eth="0": [dict(c_) for c_ in rows_f if t0 is None or c_["t"] >= t0]
    _gf_s.read_by = lambda base, size, name, ats, parts=None: []                # the hand door holds no group table: the names a line read are not this seam's
    try:
        chart_s = I.indicators([bare_r, sma_s], ticker="T@1", res=DAY)
    finally:
        I.series_candles, I.dq._load, I._kept_values, _gf_s.candles, _gf_s.read_by = was_s
    eng_s = {}
    for spec_s in (bare_r, sma_s):
        src_s = Sourced(spec_s, None, DAY, "T@1")
        src_s.pair[0].feed, src_s.pair[1].feed = _Fed(rows_x), _Fed(rows_f)
        eng_s[spec_s] = {}
        for r_ in rows_x:
            eng_s[spec_s].update({e_: v_ for v_, e_ in src_s.advance(None, "T@1", r_["t"], r_["t_end"])})
    same_s = lambda a_, b_: (a_ is None and b_ is None) or (a_ is not None and b_ is not None and abs(a_ - b_) < 1e-9)
    col_s = {s_: chart_s["cols"].get(s_) or [] for s_ in (bare_r, sma_s)}
    chk("THE SEAM FROM THE LINE'S FIRST VALUE: a name's close over a group's fact that begins at candle 25 - the chart's column and the engine's reading of the line and of SMA 5 over it are equal at every candle from the line's first; the SMA has no value before the line's fifth (a window of 5 is 5 values), so every crossing the chart draws is one the engine reads",
        all(len(col_s[s_]) == len(rows_x) for s_ in col_s) and all(col_s[s_][k] is None for s_ in col_s for k in range(first_s))
        and all(same_s(col_s[s_][k], eng_s[s_].get(rows_x[k]["t_end"])) for s_ in col_s for k in range(first_s, len(rows_x)))
        and col_s[sma_s][first_s + 3] is None and col_s[sma_s][first_s + 4] is not None and col_s[bare_r][first_s] is not None,
        ({s_: col_s[s_][first_s - 1:first_s + 6] for s_ in col_s}, {s_: [eng_s[s_].get(rows_x[k]["t_end"]) for k in range(first_s - 1, first_s + 6)] for s_ in col_s}, chart_s.get("meta")))
    _rig_asks(chk, cal, DAY, tape_of, XR, W)
    _rig_worth(chk, cal, DAY, tape_of)
    import dataset_query as _dqF
    _recsF = [{"t": "OLD@2018-01-02", "labels": [["OLD", "2018-01-02", "2020-06-30"], ["NEW", "2020-07-01", "2026-10-07"]]}, {"t": "B@2018-01-02", "labels": [["B", "2018-01-02", "2026-10-07"]]}]
    _wasF = _dqF._load
    _dqF._load = lambda: {"mtime": ("rule_strategy rig", 1.0), "recs": _recsF, "by_t": {m["t"]: m for m in _recsF}}
    try:
        prints_ = (_fill_prints("high~sOLD@2019-09-03/1D", "OLD@2018-01-02"), _fill_prints("high~sOLD@2018-01-02/1D", "OLD@2019-09-03"), _fill_prints("high", "OLD@2019-09-03"),
                   _fill_prints("high~sB@2018-01-02/1D", "OLD@2018-01-02"), _fill_prints("sma:5~sOLD@2018-01-02/1D", "OLD@2018-01-02"))
    finally:
        _dqF._load = _wasF
    chk("A FILL IS A PRINT OF THE TRADED SECURITY HOWEVER IT IS SPELLED (_fill_prints, rules._security): a row's high on the id the security no longer stands under, the rule run under the record's id - and the reverse, and the bare high - each the traded security's; another security's high is not, nor an average",
        prints_ == (True, True, True, False, False), prints_)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
