"""A CLUSTER TRADED ON THE ENGINE (2026-10-06): a strategy over one series - a buy / sell rule (library/rule_strategy.py) or a swing turn or break (library/swing_strategy.py),
unchanged - reads the cluster's line as if it were one security's closes; this strategy turns its buy into a buy of every member and its
sell into the sale of every member held. The engine fills each member on its own candles (simulate.run_many, the matcher).

  THE LINE. The cluster's line as the chart draws it (candles.group_candles - the one definition), served beside the members by
  LineSource as a series with its closes alone. The rule reads it through the door like any closes: indicators that read closes
  (indicators.REGISTRY kind "c") and swings on the closes; anything reading highs, lows or volume is refused by name (the line has none).
  THE ORDERS. The line is known at its close, so its members are bought and sold at the next open (2026-10-06: next-open
  orders only for now - any other execution, a resting order or an attached stop is refused by name; a stop judged at a close and
  sold at the next open is a next-open order): at a session's close the next session's opening auction, at an intraday candle's end
  (2026-10-07: the line at intraday sizes) a market order filled at the next minute's open. A buy is one unit split equally over the
  members that traded by the decision - at a session's close that session, intraday its minutes so far (matcher value orders: each
  member's share of the unit, its quantity set at its fill); a member that did not is not bought - its share stays cash. A sell sells
  what the trade bought of every member that traded by the decision. The long side only (a short side is not built for a cluster yet).
  WHAT THE INNER STRATEGY SEES: its own book on the line - the entry filled at the line's close it was decided on, the exit at that
  times the trade's value (so a stop measured from the entry is measured on the line, and "the last trade lost" is the trade's own).
  A MEMBER THAT STOPS TRADING (2026-10-06: kept at its last close, as the line keeps it): a held member with no session at the
  sell, or no open at the sell's session, is valued at its last close; nothing sells it, and its shares never join another trade.
  A TRADE'S RESULT is the members' real fills: worth 1 at the entry (the unit), at its exit the sales plus the stopped members at their
  last close plus the cash no member took; its path each session the same sum at that session's closes (trade_path).

Run: python basket_strategy.py"""
import sys

import candle_strategy as CS
import indicators as I
import matcher as M
import rule_strategy as RS
import rules as RL
import simulate as S
import swings as _sw
import timeline as TL
import exchange_time as XT

NEXT_OPEN_ONLY = "a cluster's line is known at its close: its members are bought and sold at the next open"
DAY = XT.size_named(1, "day")                                  # the trading day: whether a member traded, and its last close, are the trading day's
LINE = "\u2300cluster"                                          # the line's name beside the members in a run's data


class LineSource(TL.Source):
    """The members' data with the cluster's line beside them under the name `line`: its records (candles.group_records - its value each
    trading day and, inside the day, at its members' finest candles; closes alone). The line's data reaches the end of its newest
    trading-day value (candles.Rows.seen): the session under way is not worked out for it yet - it decides on its settled days alone
    (a call owed)."""

    def __init__(self, inner, line, records, born=None):
        self._in, self.line, self._recs = inner, line, list(records)
        self._born = born                                  # the moment the line exists from: the close its members were chosen at (selection.born)

    def records(self, name):
        return self._recs if name == self.line else self._in.records(name)

    def born(self, name):
        return self._born if name == self.line else self._in.born(name)

    def latest(self):
        return self._in.latest()

    def files(self):
        out = set(self._in.files())
        for r in self._recs:
            out |= r.files()
        return out

    def horizon(self):
        return self._in.horizon()

    def closes_only(self, name):
        return name == self.line or self._in.closes_only(name)


def refusal(rule):
    """Why a rule cannot read a cluster's line (None: it can): everything it reads of the line must be closes alone - an indicator on
    another ticker reads that ticker's own candles (rule_strategy.Sourced)."""
    for c in RS._clauses(rule):
        base, tk, _sres = I.split_source(c["src"])
        if tk:
            continue
        if RL.family(base) == "swings":
            if _sw.parse(I.parse_spec(base)[0])["basis"] != "cl":
                return "a cluster's line has its closes alone: read the swings on the closes (%s reads highs and lows)" % c["src"]
            continue
        for src, _col in RS._value_keys(dict(c, src=base)):
            if I.universe_line(src) is not None:                              # a universe's line (breadth) is closes alone: a cluster's rule may read it
                continue
            parts = [I._OPERAND.match(p.strip()).group(1) for p in src.split(I.RATIO_SEP)] if I.RATIO_SEP in src else [src]
            for sp in parts:
                if (I.REGISTRY.get(I.parse_spec(sp)[0]) or (None, None))[1] != "c":
                    return "a cluster's line has its closes alone: %s reads highs, lows or volume" % sp
    return None


def rule_basket(line, members, rule, res="1D"):
    """A buy / sell rule over the cluster's line, trading its members - on a chart of `res` candles (what a word without a source reads);
    it decides at the closes of the candles its words read (rule_strategy.decision_res). Every line acts at the next open and sells all
    (a basket buys and sells one unit)."""
    if any(ln.get("exec") != "next_open" for side in ("buy", "sell") for ln in rule.get(side) or []):
        raise ValueError(NEXT_OPEN_ONLY)
    if any("part" in ln for ln in rule.get("sell") or []):
        raise ValueError("a cluster's basket buys and sells one unit: a sell line sells all of it")
    why = refusal(rule)
    if why:
        raise ValueError(why)
    return Basket(line, members, RS.Rule(line, rule, res))


def swing_basket(line, members, spec, ps, execution, res="1D"):
    """A swing turn or break over the cluster's line, trading its members - its long side (a short side is not built for a cluster)."""
    import readers as _rd
    import swing_strategy as SS
    if execution is None or execution.entry != "next_open" or execution.exit != "next_open":
        raise ValueError(NEXT_OPEN_ONLY)
    q = _rd.parse(spec)
    if q["basis"] != "cl":
        raise ValueError("a cluster's line has its closes alone: read the swings on the closes")
    if q["side"] == "short":
        raise ValueError(SHORT_NOT_BUILT)
    return Basket(line, members, SS.Swing(line, spec, ps, 1, execution, res))


SHORT_NOT_BUILT = "the short side of a cluster is not built yet: its long side alone trades"


class Basket(S.Strategy):
    """`inner` - a strategy over the cluster's line `line` that buys and sells one unit at the next open - trading `members`."""

    def __init__(self, line, members, inner):
        if inner.ex.kinds() != {"next_open"}:
            raise ValueError(NEXT_OPEN_ONLY)
        self.inner, self.ex = inner, inner.ex
        self.line, self.members = line, list(members)
        self.size, self.before_close = inner.size, inner.before_close

    def decision_sizes(self):
        return self.inner.decision_sizes()

    def reads(self, names):
        return [self.line]                                 # it decides from the cluster's line

    def initial_state(self):
        self._seen = {}                                    # member -> the fills of its book already taken
        self._vfills = []                                  # the cluster's own fills, as the rule sees them: entry at 1 (the unit), exit at its value
        self._vpos = 0.0
        self._cur = None                                   # the trade under way
        self.trades = []                                   # every trade: {entry, exit, owned, cash, value, stopped}
        return self.inner.initial_state()

    def _take(self, n, f):
        tr = self._cur
        if tr is None:
            return
        if f["side"] == "BUY":
            tr["owned"][n] = tr["owned"].get(n, 0.0) + f["qty"]
            tr["spent"] += f["qty"] * f["price"]
        else:
            tr["sold"][n] = tr["sold"].get(n, 0.0) + f["qty"]
            tr["proceeds"] += f["qty"] * f["price"]

    def _last_close(self, door, n):
        """A member's last price by now: its trading day's candle so far when it has traded today, else its last trading day's close."""
        c = door.so_far(n, DAY)
        if c is not None:
            return c["c"]
        v = door.candles(n, DAY)
        return v.last()["c"] if len(v) else None

    def _traded(self, door, n, day):
        """Did a member trade in the trading day `day` by now: its candle of that day known, or so far."""
        v = door.candles(n, DAY)
        return (len(v) > 0 and v.last()["date"] == day) or door.so_far(n, DAY) is not None

    def decide(self, door, books, state):
        cal = door.calendar()
        now = door.now()
        today = cal.dates[int(XT.days_of(cal, [now - 1])[0])]    # the trading day the decision's candle ends in
        for n in self.members:                             # the members' fills since the last decision
            fl = books[n].fills
            k0 = self._seen.get(n, 0)
            if len(fl) > k0:
                for f in fl[k0:]:
                    self._take(n, f)
                self._seen[n] = len(fl)
        tr = self._cur
        if tr is not None and tr["phase"] == "buying":   # the buys have filled (the next open, or the minute after an intraday decision): the entry happened, or no member took a share
            if tr["owned"]:
                tr["cash"] = 1.0 - tr["spent"]
                tr["phase"] = "held"
                self._vfills.append(self._vfill("BUY", tr["L0"], tr["entry"], tr["why_in"], cal, tr["entry_t"], tr["kind"]))
                self._vpos = 1.0
            else:
                self._cur = tr = None
        elif tr is not None and tr["phase"] == "selling":   # the sales' session has closed: the stopped members count at their last close
            stopped = {n: q - tr["sold"].get(n, 0.0) for n, q in tr["owned"].items() if q - tr["sold"].get(n, 0.0) > 1e-15}
            value = tr["cash"] + tr["proceeds"] + sum(q * self._last_close(door, n) for n, q in stopped.items())
            self.trades.append({"entry": tr["entry"], "exit": tr["exit"], "entry_t": tr["entry_t"], "exit_t": tr["exit_t"], "owned": dict(tr["owned"]), "cash": tr["cash"],
                                "value": value, "stopped": sorted(stopped), "L0": tr["L0"], "why": tr["why_out"]})
            self._vfills.append(self._vfill("SELL", tr["L0"] * value, tr["exit"], tr["why_out"], cal, tr["exit_t"], tr["kind_out"]))
            self._vpos = 0.0
            self._cur = tr = None
        vbook = M.Book(self._vpos, self._vfills[-1]["price"] if self._vpos else None, [], list(self._vfills))
        d = self.inner.decide(door, vbook, state)
        place = []
        for od in d.place:
            if od.kind not in ("MOO", "MKT") or od.children:
                raise ValueError("a cluster trades at the next open only: the strategy placed %s" % ("an order with attached exits" if od.children else "a %s order" % od.kind))
            traded = [n for n in self.members if self._traded(door, n, today)]   # the members that traded in the decision's trading day by now
            L0 = door.candles(self.line, self.size).last()["c"]   # the line at the decision: the close of the candle it was decided on
            if od.kind == "MKT":                           # inside a session: a market order each, filled at the next print
                nxt, at = (XT.session_at(cal, now) or XT.next_session(cal, now))[0], now
            else:                                          # after a session's close: at the next session's open
                nxt = XT.next_session(cal, now)[0]
                at = nxt
            if od.side == "BUY":
                if traded:
                    self._cur = {"phase": "buying", "entry": nxt, "entry_t": at, "exit": None, "exit_t": None, "kind": od.kind, "kind_out": None, "owned": {}, "sold": {},
                                 "spent": 0.0, "proceeds": 0.0, "cash": 1.0, "L0": L0, "why_in": od.why, "why_out": None}
                    for n in traded:
                        place.append((n, M.Order("BUY", od.kind, value=1.0 / len(traded), why=od.why)))
            elif tr is not None:
                tr["phase"], tr["exit"], tr["exit_t"], tr["kind_out"], tr["why_out"] = "selling", nxt, at, od.kind, od.why
                for n in traded:
                    q = tr["owned"].get(n, 0.0)
                    if q > 1e-15:
                        place.append((n, M.Order("SELL", od.kind, qty=q, why=od.why)))
        return S.Decision(place=tuple(place), cancel=True, state=d.state)

    def _vfill(self, side, price, session, why, cal, t, kind):
        """The inner strategy's own fill on the line: one unit at `t` of `session` - the session's open (MOO), or the minute after an
        intraday decision (MKT)."""
        return {"side": side, "price": price, "qty": 1.0, "session": session, "t": t, "t_end": t, "res": self.inner.size,
                "at_open": kind == "MOO", "why": why, "order": 0, "parent": None, "kind": kind}

    def open_trade(self):
        """The trade still held at the run's end: {entry, owned, cash} - or None."""
        tr = self._cur
        if tr is None or tr["phase"] == "buying":
            return None
        return {"entry": tr["entry"], "entry_t": tr["entry_t"], "exit": None, "exit_t": None, "owned": dict(tr["owned"]), "cash": tr["cash"], "L0": tr["L0"]}


def trade_path(trade, closes, sessions):
    """A trade's value at each session's close (its path): the cash plus every member it bought at its last close by then. `closes` =
    {member: {date: close}} - a member with no close by a session counts at its last one."""
    out = []
    last = {}
    for d in sessions:
        v = trade["cash"]
        for n, q in trade["owned"].items():
            c = (closes.get(n) or {}).get(d)
            if c is not None:
                last[n] = c
            if n in last:
                v += q * last[n]
        out.append(v)
    return out


def basket_runs(stg, cal=None, mode="auto"):
    """A Basket's run over its members - not yet run (simulate.Run, a book per member)."""
    return [S.Run(stg, stg.members, cal, mode, stg.ex.matcher_unclear, one=False)]


def said(run):
    """What a Basket's run made: {"result": simulate.ManyResult, "trades": [...], "open": the trade still held or None, "fills": the
    line's own fills (the inner strategy's book on the line: each trade bought at the line's close it was decided on, sold at that times
    its value - library/trades.py reads its trades from them), "strategy": the Basket (its inner strategy's cols: the line's position at
    each candle)}."""
    stg = run.strategy
    return {"result": run.result(), "trades": list(stg.trades), "open": stg.open_trade(), "fills": list(stg._vfills), "strategy": stg}


def run_basket(stg, source, cal=None, end=None, mode="auto"):
    """A Basket's run over its members (said)."""
    run = basket_runs(stg, cal, mode)[0]
    run.go(source, end)
    return said(run)


def _selftest():
    import execution as E
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    cal = XT.Calendar.xnys()
    days = [d for d in cal.dates if d >= "2025-03-03"][:12]
    line = [100, 100, 100, 104, 108, 103, 99, 101, 106, 107, 102, 98]   # the price crosses SMA(2) up on day 3 and day 7, down on day 5 and day 10
    opens = {"A": [10, 10, 10, 10, 10, 10, 11, 11, 12, 12, 12, 12.6], "B": [20, 20, 20, 20, 20, 20, 19, 19, 19, 19, 19, 19], "C": [50, 50, 50, 50, 50, 52, 55, 58, 60, 64, 0, 0]}
    closes = {"A": [10, 10, 10, 10, 10, 10.5, 11, 11.5, 12, 12.2, 12.4, 12.6], "B": [20, 20, 20, 20, 20, 19.5, 19, 19, 19, 19, 19, 19], "C": [50, 50, 50, 50, 51, 54, 57, 59, 62, 66, 0, 0]}
    gone = {"B": {days[7]}, "C": {days[10], days[11]}}   # B does not trade on day 7 (the second buy's decision); C stops after day 9
    tapes = {}
    for n in ("A", "B", "C"):
        rows = []
        for k, d in enumerate(days):
            if d in gone.get(n, ()):
                continue
            o, c = opens[n][k], closes[n][k]
            rows.append({"date": d, "o": o, "h": max(o, c) + 0.5, "l": min(o, c) - 0.5, "c": c, "v": 1000, "vw": c})
        tapes[n] = rows
    L = "⌀test"
    FINE = XT.size_named(1, "minute")
    M_ = XT.size_of(FINE)[1].length                                           # the rig lays out its finest candles one after another
    tape = lambda by, **kw: TL.TapeSource({n: [(DAY, rs_)] for n, rs_ in by.items()}, **kw)
    tapes[L] = [{"date": d, "o": None, "h": None, "l": None, "c": float(v), "v": None, "vw": None} for d, v in zip(days, line)]
    src = tape(tapes, closes_only=(L,))
    rule = {"buy": [{"when": {"src": "close", "what": "cross_up", "obj": {"src": "sma:2"}}}], "sell": [{"when": {"src": "close", "what": "cross_down", "obj": {"src": "sma:2"}}}]}
    NN = E.Execution("next_open", "next_open")
    XN = lambda r, k="next_open": {s_: [dict(ln, exec=k) if isinstance(ln, dict) else ln for ln in r[s_]] for s_ in ("buy", "sell")}   # each line stating its execution (the rigs' rules are about their words)
    out = run_basket(rule_basket(L, ["A", "B", "C"], XN(rule)), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    tr = out["trades"]
    lab = lambda m: None if m is None else XT.wall(m)[:10]                   # a session's open as the rig's day
    got = [(lab(t["entry"]), lab(t["exit"]), round(t["value"] - 1, 10), t["stopped"]) for t in tr]
    want = [(days[4], days[6], round((1.1 + 0.95 + 1.1) / 3 - 1, 10), []), (days[8], days[11], round(0.5 * 1.05 + 0.5 * 66 / 60 - 1, 10), ["C"])]
    chk("by hand: the line's cross up on day 3 buys A, B and C at day 4's open, a third of the unit each; the cross down on day 5 sells them at day 6's open: (11/10 + 19/20 + 55/50) / 3 - 1 = +5 %",
        got[:1] == want[:1], got)
    chk("...the cross up on day 7 buys only the members that traded that day (B did not: its third stays out, the unit split over A and C); the cross down on day 10 sells A at day 11's open, C stopped trading after day 9 and counts at its last close 66: 0.5 x 12.6/12 + 0.5 x 66/60 - 1 = +7.5 %",
        got[1:] == want[1:] and set(tr[1]["owned"]) == {"A", "C"} and abs(tr[1]["cash"]) < 1e-12, (got, tr[1:]))
    fa = [(lab(f["session"]), f["side"], f["price"], round(f["qty"], 12)) for f in out["result"].fills.get("A", [])]
    chk("the members' own fills: A bought a third of the unit at 10 (1/30 share) and sold it at 11, then half the unit at 12 (1/24) sold at 12.6",
        fa == [(days[4], "BUY", 10, round(1 / 30, 12)), (days[6], "SELL", 11, round(1 / 30, 12)), (days[8], "BUY", 12, round(1 / 24, 12)), (days[11], "SELL", 12.6, round(1 / 24, 12))], fa)
    sessions = days[8:12]
    path = trade_path(tr[1], {n: {r["date"]: r["c"] for r in tapes[n]} for n in ("A", "C")}, sessions)
    chk("a trade's path: its value at each close - A's and C's shares at their closes, C held at 66 once it stops",
        [round(v, 10) for v in path] == [round(0.5 * a / 12 + 0.5 * c / 60, 10) for a, c in ((12, 62), (12.2, 66), (12.4, 66), (12.6, 66))], path)
    door = TL.Door(TL.Clock(XT.stretch(cal, None, days[-1])[1]), src, cal)
    wk = list(door.candles(L, "1W"))
    chk("the line's weeks are its closes alone: each week the last close, no open, high or low (the third week, two sessions in, has not ended)",
        [(c["date"], c["c"], c["o"], c["h"]) for c in wk] == [(days[4], 108.0, None, None), (days[9], 107.0, None, None)], wk)
    bad = []
    for mk_ in (lambda: rule_basket(L, ["A"], XN(rule, "resting")),
                lambda: rule_basket(L, ["A"], XN({"buy": [{"when": {"src": "swings:10", "what": "upturn"}}], "sell": rule["sell"]})),
                lambda: rule_basket(L, ["A"], XN({"buy": [{"while": [{"src": "atr:14", "what": "above", "obj": {"num": 1}}]}], "sell": rule["sell"]})),
                lambda: rule_basket(L, ["A"], XN({"buy": [{"while": [{"src": "sma:5~/~adx:14", "what": "above", "obj": {"num": 1}}]}], "sell": rule["sell"]})),
                lambda: swing_basket(L, ["A"], "swturn", [3], NN),
                lambda: swing_basket(L, ["A"], "swturnshortcl", [3], NN),
                lambda: swing_basket(L, ["A"], "swturncl", [3], E.Execution("resting", "resting"))):
        try:
            mk_()
            bad.append(None)
        except ValueError as e:
            bad.append(str(e))
    chk("refused, each said: an execution other than the next open; swings read on highs and lows; an indicator that reads highs and lows; a ratio with such a side; a swing strategy on highs and lows, its short side, its resting orders",
        bad[0] == NEXT_OPEN_ONLY and bad[1] and "swings on the closes" in bad[1] and bad[2] and "atr:14" in bad[2] and bad[3] and "adx:14" in bad[3]
        and bad[4] and "on the closes" in bad[4] and bad[5] == SHORT_NOT_BUILT and bad[6] == NEXT_OPEN_ONLY, bad)
    sw_rule = {"buy": [{"when": {"src": "swingscl:3", "what": "upturn"}}], "sell": [{"when": {"src": "swingscl:3", "what": "downturn"}}]}
    a_ = run_basket(swing_basket(L, ["A", "B", "C"], "swturncl", [3], NN), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    b_ = run_basket(rule_basket(L, ["A", "B", "C"], XN(sw_rule)), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    key_ = lambda o: [(t["entry"], t["exit"], round(t["value"], 12)) for t in o["trades"]] + [("open", (o["open"] or {}).get("entry"))]
    chk("THE SEAM: a swing turn on the cluster's line (3 %% turns on its closes) trades the members exactly as its buy / sell rule does (when the swings turn up / down) - %d trades" % len(a_["trades"]),
        key_(a_) == key_(b_) and len(a_["trades"]) >= 1, (key_(a_), key_(b_)))
    sw_ok = rule_basket(L, ["A"], XN({"buy": [{"when": {"src": "swingscl:10", "what": "upturn"}}], "sell": [{"when": {"src": "swingscl:10", "what": "downturn"}}]}))
    chk("swings on the closes and indicators that read closes run on the line", sw_ok is not None and refusal({"buy": [{"while": [{"src": "macd:12,26,9", "what": "above_signal"}, {"src": "rsi:14", "what": "below", "obj": {"num": 70}}]}], "sell": rule["sell"]}) is None)
    # A CLUSTER'S RULE READING ANOTHER TICKER (2026-10-06): X's own candles, highs and lows included - the market filter on a cluster chart
    xc = [10, 10, 10, 10, 12, 9, 9, 9, 9, 9, 9, 9]
    flat = lambda v: [{"date": d, "o": v, "h": v + 0.5, "l": v - 0.5, "c": v, "v": 1000, "vw": v} for d in days]
    tape_x = {"A": flat(10.0), "B": flat(20.0), "C": flat(50.0), L: tapes[L],
              "X": [{"date": d, "o": float(v), "h": v + 0.5, "l": v - 0.5, "c": float(v), "v": 1000, "vw": float(v)} for d, v in zip(days, xc)]}
    rx = {"buy": [{"while": [{"src": "close~sX", "what": "above", "obj": {"src": "sma:2~sX"}}]}], "sell": [{"while": [{"src": "close~sX", "what": "below", "obj": {"src": "sma:2~sX"}}]}]}
    ox = run_basket(rule_basket(L, ["A", "B", "C"], XN(rx)), tape(tape_x, closes_only=(L,)), cal, end=XT.stretch(cal, None, days[-1])[1])
    gx = [(lab(t["entry"]), lab(t["exit"])) for t in ox["trades"]]
    chk("A CLUSTER'S RULE READING ANOTHER TICKER: \"in while X is above its SMA 2\" - X rises above it on day 4 (12 > 11) and falls below on day 5 (9 < 10.5): the members bought at day 5's open, sold at day 6's; the cluster's own line, crossing on days 3 and 7, plays no part; X's highs and lows are no refusal",
        gx == [(days[5], days[6])] and ox["open"] is None and refusal({"buy": [{"while": [{"src": "atr:14~sX", "what": "above", "obj": {"num": 1}}]}], "sell": rx["sell"]}) is None, gx)
    # A BASKET TRADED AT AN INTRADAY SIZE (2026-10-07): the line hourly - 100 by 10:30, 105 by 11:30, 95 by 12:30 (its minutes, closes alone)
    d1 = days[1]
    op = cal.open(d1)
    lm = [{"t": op + k * M_, "o": None, "h": None, "l": None, "c": v, "v": None, "vw": None} for k, v in ((0, 100.0), (59, 100.0), (119, 105.0), (179, 95.0), (239, 95.0))]
    mm = lambda pts: [{"t": op + k * M_, "o": a, "h": max(a, c), "l": min(a, c), "c": c, "v": 100, "vw": c} for k, a, c in pts]
    mins_ = {"A": mm(((0, 9.0, 9.0), (120, 10.0, 10.2), (180, 11.0, 11.1))), "B": mm(((0, 20.0, 20.0), (120, 20.0, 20.5), (180, 19.0, 19.2)))}
    dly = {n: [{"date": d1, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1000, "vw": 1.0}] for n in ("A", "B")}
    line_day = [{"date": d1, "o": None, "h": None, "l": None, "c": 95.0, "v": None, "vw": None}]
    import candles as _cndl
    srcI = LineSource(TL.TapeSource({n: [(DAY, dly[n]), (FINE, mins_[n])] for n in dly}), L, [_cndl.Rows.of(DAY, line_day, cal), _cndl.Rows.of(FINE, lm, cal)])
    ri = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"src": "sma:2"}}]}], "sell": [{"while": [{"src": "close", "what": "below", "obj": {"src": "sma:2"}}]}]}
    oi = run_basket(rule_basket(L, ["A", "B"], XN(ri), "1h"), srcI, cal, end=XT.stretch(cal, None, d1)[1])
    ti = oi["trades"]
    fa_ = [((f["t"] - op) // M_, f["side"], f["price"]) for n in ("A", "B") for f in oi["result"].fills.get(n, [])]
    chk("A BASKET AT AN INTRADAY SIZE: the line's 10:30-11:30 hour closes at 105, above its 2-hour average (102.5) - A and B bought at 11:30, the next minute's open (10, 20); "
        "the next hour closes at 95, below (100) - sold at 12:30's open (11, 19): (11/10 + 19/20) / 2 - 1 = +2.5 %, the trade's minutes recorded",
        len(ti) == 1 and ((ti[0]["entry_t"] - op) // M_, (ti[0]["exit_t"] - op) // M_) == (120, 180) and abs(ti[0]["value"] - 1.025) < 1e-12
        and fa_ == [(120, "BUY", 10.0), (180, "SELL", 11.0), (120, "BUY", 20.0), (180, "SELL", 19.0)], (ti, fa_))
    # a steadily rising line and a rule that wants in once the price is above its 4-day average. Without a birth it buys at day 4's open
    # (the average exists from day 3). Born at day 5's close it reads the line's past at its first decision - the average already has its
    # four days - and buys at day 6's open, never before; the door refuses the line at day 3 (the same refusal as a candle not closed)
    up = [100.0 + k for k in range(len(days))]
    tapesB = dict(tapes)
    tapesB[L] = [{"date": d, "o": None, "h": None, "l": None, "c": v, "v": None, "vw": None} for d, v in zip(days, up)]
    inn = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"src": "sma:4"}}]}], "sell": [{"while": [{"src": "close", "what": "below", "obj": {"src": "sma:4"}}]}]}
    first_buy = lambda o_: min((f["t"] for n in ("A", "B", "C") for f in o_["result"].fills.get(n, []) if f["side"] == "BUY"), default=None)
    b5 = cal.close(days[5])
    oc = run_basket(rule_basket(L, ["A", "B", "C"], XN(inn)), tape(tapesB, closes_only=(L,)), cal, end=XT.stretch(cal, None, days[-1])[1])
    ob = run_basket(rule_basket(L, ["A", "B", "C"], XN(inn)), tape(tapesB, closes_only=(L,), born={L: b5}), cal, end=XT.stretch(cal, None, days[-1])[1])
    door_ = TL.Door(TL.Clock(cal.close(days[3])), tape(tapesB, closes_only=(L,), born={L: b5}), cal)
    try:
        door_.candles(L, DAY)
        refused = False
    except TL.LookAhead:
        refused = True
    seen = TL.Door(TL.Clock(XT.stretch(cal, None, days[5])[1]), tape(tapesB, closes_only=(L,), born={L: b5}), cal).candles(L, DAY)
    chk("A BASKET EXISTS FROM THE CLOSE ITS MEMBERS WERE CHOSEN AT: without a birth the rule buys at day 4's open; born at day 5's close it reads the line's past (its 4-day average whole) and buys at day 6's open, never before; the door refuses the line at day 3 and shows all six days once day 5's candle has ended",
        first_buy(oc) == cal.open(days[4]) and first_buy(ob) == cal.open(days[6]) and refused and len(seen) == 6, (first_buy(oc), first_buy(ob), refused))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
