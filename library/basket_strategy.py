"""A CLUSTER TRADED ON THE ENGINE (2026-10-06): a strategy over one series - a buy / sell rule (library/rule_strategy.py) or a swing turn or break (library/swing_strategy.py),
unchanged - reads the cluster's line as if it were one security's closes; this strategy turns its buy into a buy of every member and its
sell into the sale of every member held. The engine fills each member on its own candles (simulate.run_many, the matcher).

  THE LINE. The cluster's line as the chart draws it (candles.group_candles - the one definition), served beside the members by
  LineSource as a series with its closes alone. The rule reads it through the door like any closes: indicators that read closes
  (indicators.REGISTRY kind "c") and swings on the closes; anything reading highs, lows or volume is refused by name (the line has none).
  THE TRADE FOLLOWS THE LINE (2026-11-02: a box on a cluster's chart is what following the cluster gave): the unit is split by
  the line's own weights at the decision and a held trade trades as the line does - the group's averaging (group_line.AVGS) over its
  members in force (Membership: a group chosen at a moment is one period from its birth, a lifelong cluster one per re-forming); its
  holdings per stretch are its segments, its path their value at each close.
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
import bisect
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
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

NEXT_OPEN_ONLY = "a cluster's line is known at its close: its members are bought and sold at the next open"
DAY = XT.size_named(1, "day")                                  # the trading day: whether a member traded, and its last close, are the trading day's
LINE = "\u2300cluster"                                          # the line's name beside the members in a run's data


class LineSource(TL.Source):
    """The members' data with the cluster's line beside them under the name `line`: its records (candles.group_records - its value each
    trading day and, inside the day, at its members' finest candles; closes alone). The line's data reaches the end of its newest
    trading-day value (candles.Rows.seen): the session under way is not worked out for it yet - it decides on its settled days alone
    (a call owed)."""

    def __init__(self, inner, line, records, born=None, ended=None):
        self._in, self.line, self._recs = inner, line, [r.named(line) for r in records]   # the line's records answer under its name
        self._born = born                                  # the moment the line exists from: the close its members were chosen at (selection.born)
        self._ended = ended                                # the moment its life ended: the re-forming that ended a lifelong cluster (None while it lives)

    def records(self, name):
        return self._recs if name == self.line else self._in.records(name)

    def held(self, name, size, t0, t1):
        return None if name == self.line else self._in.held(name, size, t0, t1)

    def born(self, name):
        return self._born if name == self.line else self._in.born(name)

    def ended(self, name):
        return self._ended if name == self.line else self._in.ended(name)

    def latest(self):
        return self._in.latest()

    def horizon(self):
        return self._in.horizon()

    def closes_only(self, name):
        return name == self.line or self._in.closes_only(name)


class Served(TL.Source):
    """A SOURCE WITH LINES SERVED BESIDE IT (2026-11-02): `lines` {name: records} - a lifelong cluster's place among its clustering's under
    the name its rule reads it by (rank~l(line)); every other name the inner source's."""

    def __init__(self, inner, lines):
        self._in, self._lines = inner, {n: [r.named(n) for r in rs] for n, rs in dict(lines).items()}   # each answers under the name it is read as (answered.line)

    def records(self, name):
        return self._lines[name] if name in self._lines else self._in.records(name)

    def held(self, name, size, t0, t1):
        return None if name in self._lines else self._in.held(name, size, t0, t1)

    def born(self, name):
        return None if name in self._lines else self._in.born(name)

    def ended(self, name):
        return None if name in self._lines else self._in.ended(name)

    def latest(self):
        return self._in.latest()

    def horizon(self):
        return self._in.horizon()

    def closes_only(self, name):
        return name in self._lines or self._in.closes_only(name)


def refusal(rule):
    """Why a rule cannot read a cluster's line (None: it can): everything it reads of the line must be closes alone - an indicator on
    another ticker reads that ticker's own candles (rule_strategy.Sourced)."""
    for c in RS._clauses(rule):
        base, tk, _sres = I.split_source(c["src"])
        if tk:
            continue
        if RL.family(base) == "swings":
            if _sw.parse(I.parse_spec(base)[0])["basis"] != "cl":
                return "a cluster's line has its closes alone: read the swings on the closes (%s reads highs and lows)" % I.spoken(c["src"])
            continue
        for src, _col in RS._value_keys(dict(c, src=base)):
            if I.universe_line(src) is not None:                              # a universe's line (breadth) is closes alone: a cluster's rule may read it
                continue
            try:
                bars = I.reads_bars(src)
            except ValueError as ex:
                return "a cluster's line has its closes alone: %s" % ex
            if bars:
                return "a cluster's line has its closes alone: %s reads highs, lows or volume" % I.spoken(src)
    return None


def rule_basket(line, membership, rule, res="1D", follow="rebal"):
    """A buy / sell rule over the cluster's line, trading its members as the line holds them (`follow`, the group's averaging) - on a chart
    of `res` candles (what a word without a source reads); it decides at the closes of the candles its words read (rule_strategy.
    decision_res). Every line acts at the next open and sells all (a basket buys and sells one unit)."""
    if any(ln.get("exec") != "next_open" for side in ("buy", "sell") for ln in rule.get(side) or []):
        raise ValueError(NEXT_OPEN_ONLY)
    if any("part" in ln for ln in rule.get("sell") or []):
        raise ValueError("a cluster's basket buys and sells one unit: a sell line sells all of it")
    if RL.entering(rule) != {("buy", i) for i in range(len(rule.get("buy") or []))}:
        raise ValueError(SHORT_NOT_BUILT + " - a line that sells short or buys back is no basket's")
    why = refusal(rule)
    if why:
        raise ValueError(why)
    return Basket(line, membership, RS.Rule(line, rule, res), follow)


def swing_basket(line, membership, spec, ps, execution, res="1D", follow="rebal"):
    """A swing turn or break over the cluster's line, trading its members as the line holds them - its long side (a short side is not
    built for a cluster)."""
    import readers as _rd
    import swing_strategy as SS
    if execution is None or execution.entry != "next_open" or execution.exit != "next_open":
        raise ValueError(NEXT_OPEN_ONLY)
    q = _rd.parse(spec)
    if q["basis"] != "cl":
        raise ValueError("a cluster's line has its closes alone: read the swings on the closes")
    if q["side"] == "short":
        raise ValueError(SHORT_NOT_BUILT)
    return Basket(line, membership, SS.Swing(line, spec, ps, 1, execution, res), follow)


SHORT_NOT_BUILT = "the short side of a cluster is not built yet: its long side alone trades"


class Membership:
    """THE MEMBERS A GROUP HOLDS OVER TIME (2026-11-02): `periods` - [(the moment they take effect: the close of the re-forming that chose
    them, their names)] in time order; a group chosen at a moment is one period from its birth, a lifelong cluster one per re-forming.
    at(t): the names in force at the moment t - the last period begun at or before it (the first period's before any), none after
    `ended` (the re-forming that ended a lifelong cluster); births: the re-formings' moments; names: every name it ever holds."""

    def __init__(self, periods, ended=None):
        self.periods = [(int(b), list(m)) for b, m in periods]
        if not self.periods:
            raise ValueError("a group holds members from its birth: no period given")
        self.ended = None if ended is None else int(ended)
        self.births = [b for b, _m in self.periods]
        self.names = list(dict.fromkeys(n for _b, m in self.periods for n in m))

    def at(self, t):
        if self.ended is not None and int(t) > self.ended:
            return []
        k = bisect.bisect_right(self.births, int(t)) - 1
        return list(self.periods[max(k, 0)][1])

    def last_birth(self, t):
        """The last re-forming at or before the moment t (the first before any)."""
        k = bisect.bisect_right(self.births, int(t)) - 1
        return self.births[max(k, 0)]


class Basket(S.Strategy):
    """`inner` - a strategy over the cluster's line `line` that buys and sells one unit at the next open - trading the group's members AS
    THE LINE HOLDS THEM (2026-11-02: a box is what following the cluster gave): `follow` the group's averaging (group_line.AVGS).
    At the entry the unit is split by the line's own weights at the decision - 'rebal' equal over the members in force; 'members' each
    member's close / its close at the last re-forming (equal there, riding its price since); 'hold' each birth member's close / its birth
    close. While the trade is held it trades as the line does, at the next open after the decision: 'rebal' back to equal at every
    decision; 'members' at the decision after each re-forming - the members that left sold, those that joined bought, each back to its
    weight; 'hold' never. A member that did not trade in the decision's trading day is not bought (its share stays cash); one that stops
    trading is kept at its last close."""

    def __init__(self, line, membership, inner, follow="rebal"):
        import group_line as _gl
        if inner.ex.kinds() != {"next_open"}:
            raise ValueError(NEXT_OPEN_ONLY)
        self.inner, self.ex = inner, inner.ex
        self.line, self.membership, self.follow = line, membership, _gl.check_avg(follow)
        self.names = list(membership.names)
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
        self._last = None                                  # the moment of the last decision (a re-forming since then rebalances a held trade)
        self._base_close = {}                              # (member, a base's moment) -> its close then
        self.trades = []                                   # every trade: {entry, exit, owned, cash, segments, value, stopped}
        return self.inner.initial_state()

    def _take(self, n, f):
        tr = self._cur
        if tr is None:
            return
        q, px = f["qty"], f["price"]
        if f["side"] == "BUY":
            tr["owned"][n] = tr["owned"].get(n, 0.0) + q
            tr["cash"] -= q * px
        else:
            tr["owned"][n] = tr["owned"].get(n, 0.0) - q
            tr["cash"] += q * px
            if tr["owned"][n] <= 1e-15:
                del tr["owned"][n]
        tr["moved"] = (XT.Calendar.xnys().session_of(f["session"])[0], int(f["t"]))   # the session its fills came in (the calendar's one rule), and their moment

    def _last_close(self, door, n):
        """A MEMBER'S PRICE AT THE DECISION (2026-11-04): a decision stands at the moment a candle ends, so its price is the close of its candle of that size ending at or before now; None before its first."""
        v = door.candles(n, self.size)
        return v.last()["c"] if len(v) else None

    def _close_at(self, door, n, t):
        """A member's close of the last trading day ended by the moment t (a re-forming's close, the birth's): None before its first - read
        from the newest candle back (a base is a recent close), kept per (member, moment): a past close never changes."""
        key = (n, int(t))
        if key in self._base_close:
            return self._base_close[key]
        v = door.candles(n, DAY)
        best = None
        for k in range(len(v) - 1, -1, -1):
            c = v[k]
            if c["t_end"] <= t:
                best = c["c"]
                break
        self._base_close[key] = best
        return best

    def _traded(self, door, n, day):
        """Did a member trade in the trading day `day` by now: its last candle ending at or before now lies in that day."""
        v = door.candles(n, self.size)
        return len(v) > 0 and v.last()["date"] == day

    def _weights(self, door, now, traded):
        """THE LINE'S WEIGHTS AT THE DECISION over the members it holds that traded today: {member: share of 1}."""
        if self.follow == "hold":
            held = self.membership.periods[0][1]
            base = self.membership.births[0]
        else:
            held = self.membership.at(now)
            base = self.membership.last_birth(now)
        held = [n for n in held if n in traded]
        if self.follow == "rebal":
            return {n: 1.0 / len(held) for n in held} if held else {}
        raw = {}
        for n in held:
            c0, c1 = self._close_at(door, n, base), self._last_close(door, n)
            if c0 and c1:
                raw[n] = c1 / c0
        tot = sum(raw.values())
        return {n: r / tot for n, r in raw.items()} if tot > 0 else {}

    def _rebalances(self, now):
        """Does the line rebalance between the last decision and this one: every decision ('rebal'), a re-forming in (last, now] ('members')."""
        if self.follow == "rebal":
            return True
        if self.follow == "members" and self._last is not None:
            return any(self._last < b <= now for b in self.membership.births)
        return False

    def decide(self, door, books, state):
        cal = door.calendar()
        now = door.now()
        today = cal.dates[int(XT.days_of(cal, [now - 1])[0])]    # the trading day the decision's candle ends in
        tr = self._cur
        for n in self.names:                               # the members' fills since the last decision
            fl = books[n].fills
            k0 = self._seen.get(n, 0)
            if len(fl) > k0:
                for f in fl[k0:]:
                    self._take(n, f)
                self._seen[n] = len(fl)
        if tr is not None and tr.get("moved"):            # THE TRADE'S HOLDINGS PER STRETCH: from the session its fills came in
            day_, t_ = tr.pop("moved")
            tr["segments"].append({"date": day_, "t": t_, "owned": dict(tr["owned"]), "cash": tr["cash"]})
        if tr is not None and tr["phase"] == "buying":   # the buys have filled (the next open, or the minute after an intraday decision): the entry happened, or no member took a share
            if tr["owned"]:
                tr["phase"] = "held"
                self._vfills.append(self._vfill("BUY", tr["L0"], tr["entry"], tr["why_in"], cal, tr["entry_t"], tr["kind"]))
                self._vpos = 1.0
            else:
                self._cur = tr = None
        elif tr is not None and tr["phase"] == "selling":   # the sales' session has closed: the stopped members count at their last close
            stopped = {n: q for n, q in tr["owned"].items() if q > 1e-15}
            value = tr["cash"] + sum(q * self._last_close(door, n) for n, q in stopped.items())
            self.trades.append({"entry": tr["entry"], "exit": tr["exit"], "entry_t": tr["entry_t"], "exit_t": tr["exit_t"], "owned": dict(tr["segments"][0]["owned"]) if tr["segments"] else {}, "cash": tr["cash"],
                                "segments": list(tr["segments"]), "value": value, "stopped": sorted(stopped), "L0": tr["L0"], "why": tr["why_out"]})
            self._vfills.append(self._vfill("SELL", tr["L0"] * value, tr["exit"], tr["why_out"], cal, tr["exit_t"], tr["kind_out"]))
            self._vpos = 0.0
            self._cur = tr = None
        ended = self.membership.ended
        if tr is not None and tr["phase"] == "held" and ended is not None and now >= ended:
            _k, op_, cl_ = next(XT.sessions_closed_by(cal, ended))     # the last session it lived
            px_ = {n: self._close_at(door, n, ended) for n, q in tr["owned"].items() if q > 1e-15}
            if any(v is None for v in px_.values()):
                raise ValueError("a held member with no close by the end of its cluster: %s" % sorted(n for n, v in px_.items() if v is None))
            value = tr["cash"] + sum(tr["owned"][n] * v for n, v in px_.items())
            self.trades.append({"entry": tr["entry"], "exit": int(op_), "entry_t": tr["entry_t"], "exit_t": int(cl_), "owned": dict(tr["segments"][0]["owned"]) if tr["segments"] else {},
                                "cash": tr["cash"], "segments": list(tr["segments"]), "value": value, "stopped": [], "L0": tr["L0"], "why": "ended", "at_close": True})
            self._vfills.append(self._vfill("SELL", tr["L0"] * value, int(op_), "ended", cal, int(cl_), "END"))
            self._vpos = 0.0
            self._cur = tr = None
        vbook = M.Book(self._vpos, self._vfills[-1]["price"] if self._vpos else None, [], list(self._vfills))
        d = self.inner.decide(door, vbook, state)
        place = []
        _tr = []
        traded_ = lambda: _tr[0] if _tr else _tr.append([n for n in self.names if self._traded(door, n, today)]) or _tr[0]   # the members that traded in the decision's trading day by now - read only when orders go out
        exits = False
        for od in d.place:
            if od.kind not in ("MOO", "MKT") or od.children:
                raise ValueError("a cluster trades at the next open only: the strategy placed %s" % ("an order with attached exits" if od.children else "a %s order" % od.kind))
            L0 = door.candles(self.line, self.size).last()["c"]   # the line at the decision: the close of the candle it was decided on
            if od.kind == "MKT":                           # inside a session: a market order each, filled at the next print
                nxt, at = (XT.session_at(cal, now) or XT.next_session(cal, now))[0], now
            else:                                          # after a session's close: at the next session's open
                nxt = XT.next_session(cal, now)[0]
                at = nxt
            if od.side == "BUY" and ended is not None and now >= ended:
                continue                                   # the cluster has ended: nothing is bought into it
            if od.side == "BUY":
                w = self._weights(door, now, set(traded_()))
                if w:
                    self._cur = {"phase": "buying", "entry": nxt, "entry_t": at, "exit": None, "exit_t": None, "kind": od.kind, "kind_out": None, "owned": {}, "cash": 1.0,
                                 "segments": [], "L0": L0, "why_in": od.why, "why_out": None}
                    for n, share in w.items():
                        place.append((n, M.Order("BUY", od.kind, value=share, why=od.why)))
            elif tr is not None:
                exits = True
                tr["phase"], tr["exit"], tr["exit_t"], tr["kind_out"], tr["why_out"] = "selling", nxt, at, od.kind, od.why
                traded = traded_()
                for n, q in tr["owned"].items():
                    if q > 1e-15 and n in traded:
                        place.append((n, M.Order("SELL", od.kind, qty=q, why=od.why)))
        if tr is not None and tr["phase"] == "held" and not exits and self._rebalances(now):   # THE TRADE TRADES AS THE LINE DOES: back to the line's weights at the next open
            traded = traded_()
            w = self._weights(door, now, set(traded))
            px = {n: self._last_close(door, n) for n in set(tr["owned"]) | set(w)}
            V = tr["cash"] + sum(q * px[n] for n, q in tr["owned"].items() if px.get(n))
            kind = "MOO" if self.size and XT.session_at(cal, now) is None else "MKT"
            for n in sorted(set(tr["owned"]) | set(w)):
                if n not in traded or not px.get(n):
                    continue                               # not traded today: kept as it is (it cannot be bought or sold at the next open's auction for sure)
                delta = w.get(n, 0.0) * V - tr["owned"].get(n, 0.0) * px[n]
                if delta > 1e-9 * max(V, 1e-12):
                    place.append((n, M.Order("BUY", kind, value=delta, why="rebalance")))
                elif delta < -1e-9 * max(V, 1e-12):
                    place.append((n, M.Order("SELL", kind, qty=min(tr["owned"].get(n, 0.0), -delta / px[n]), why="rebalance")))
        self._last = now
        return S.Decision(place=tuple(place), cancel=True, state=d.state)

    def _vfill(self, side, price, session, why, cal, t, kind):
        """The inner strategy's own fill on the line: one unit at `t` of `session` - the session's open (MOO), or the minute after an
        intraday decision (MKT)."""
        return {"side": side, "price": price, "qty": 1.0, "session": session, "t": t, "t_end": t, "res": self.inner.size,
                "at_open": kind == "MOO", "why": why, "order": 0, "parent": None, "kind": kind}

    def open_trade(self):
        """The trade still held at the run's end: {entry, owned, cash, segments} - or None."""
        tr = self._cur
        if tr is None or tr["phase"] == "buying":
            return None
        return {"entry": tr["entry"], "entry_t": tr["entry_t"], "exit": None, "exit_t": None, "owned": dict(tr["owned"]), "cash": tr["cash"],
                "segments": list(tr["segments"]), "L0": tr["L0"]}


def trade_path(trade, closes, sessions, ends):
    """A trade's value at each candle's close (its path): its holdings in force then (its segments - each stretch's holdings and cash from
    the moment its fills came in - the last begun before the candle's end, `ends`, epoch ns) at each member's last close by then.
    `closes` = {member: {session key: close}} keyed as `sessions` are - a member with no close by a session counts at its last one."""
    segs = sorted(trade["segments"], key=lambda s_: s_["t"])
    out = []
    last = {}
    k = -1
    for d, e in zip(sessions, ends):
        while k + 1 < len(segs) and segs[k + 1]["t"] < int(e):
            k += 1
        for n in set().union(*[set(s_["owned"]) for s_ in segs]) if segs else ():
            c = (closes.get(n) or {}).get(d)
            if c is not None:
                last[n] = c
        if k < 0:
            out.append(1.0)                                # before its first fills: the unit
            continue
        sg = segs[k]
        out.append(sg["cash"] + sum(q * last[n] for n, q in sg["owned"].items() if n in last))
    return out


def basket_runs(stg, cal=None, mode="auto"):
    """A Basket's run over every name its group ever holds - not yet run (simulate.Run, a book per member)."""
    return [S.Run(stg, stg.names, cal, mode, stg.ex.matcher_unclear, one=False)]


def said(run, source=None, end=None):
    """What a Basket's run made: {"result": simulate.ManyResult, "trades": [...], "open": the trade still held or None, "fills": the
    line's own fills (the inner strategy's book on the line: each trade bought at the line's close it was decided on, sold at that times
    its value - library/trades.py reads its trades from them), "strategy": the Basket (its inner strategy's cols: the line's position at
    each candle)}."""
    stg = run.strategy
    return {"result": run.result(source, end), "trades": list(stg.trades), "open": stg.open_trade(), "fills": list(stg._vfills), "strategy": stg}


def run_basket(stg, source, cal=None, end=None, mode="auto"):
    """A Basket's run over its members (said)."""
    run = basket_runs(stg, cal, mode)[0]
    run.go(source, end)
    return said(run, source, end)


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
    dend = lambda d_: XT.stretch(cal, d_, d_)[1]                        # a trading day's end under the cut (its midnight): a re-forming is a candle's end
    MB = Membership([(dend(days[0]), ["A", "B", "C"])])               # a group chosen at day 0's end: bought and held from there (prices flat to day 4: its weights equal at the first entry)
    out = run_basket(rule_basket(L, MB, XN(rule), follow="hold"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    tr = out["trades"]
    lab = lambda m: None if m is None else XT.wall(m)[:10]                   # a session's open as the rig's day
    got = [(lab(t["entry"]), lab(t["exit"]), round(t["value"] - 1, 10), t["stopped"]) for t in tr]
    wA, wC = 1.15 / (1.15 + 1.18), 1.18 / (1.15 + 1.18)                 # the second entry by the line's weights since the birth: A 11.5 / 10, C 59 / 50 (B did not trade that day)
    want = [(days[4], days[6], round((1.1 + 0.95 + 1.1) / 3 - 1, 10), []), (days[8], days[11], round(wA * 1.05 + wC * 66 / 60 - 1, 10), ["C"])]
    chk("by hand: the line's cross up on day 3 buys A, B and C at day 4's open, a third of the unit each; the cross down on day 5 sells them at day 6's open: (11/10 + 19/20 + 55/50) / 3 - 1 = +5 %",
        got[:1] == want[:1], got)
    chk("...the cross up on day 7 buys only the members that traded that day (B did not), the unit split over A and C by the line's weights since the birth (11.5 / 10 and 59 / 50); the cross down on day 10 sells A at day 11's open, C stopped trading after day 9 and counts at its last close 66: 0.5 x 12.6/12 + 0.5 x 66/60 - 1 = +7.5 %",
        got[1:] == want[1:] and set(tr[1]["owned"]) == {"A", "C"} and abs(tr[1]["cash"] - wA * 1.05) < 1e-12, (got, tr[1:]))
    fa = [(lab(f["session"]), f["side"], f["price"], round(f["qty"], 12)) for f in out["result"].fills.get("A", [])]
    chk("the members' own fills: A bought a third of the unit at 10 (1/30 share) and sold it at 11, then its weight of the unit at 12, sold at 12.6",
        fa == [(days[4], "BUY", 10, round(1 / 30, 12)), (days[6], "SELL", 11, round(1 / 30, 12)), (days[8], "BUY", 12, round(wA / 12, 12)), (days[11], "SELL", 12.6, round(wA / 12, 12))], fa)
    sessions = days[8:12]
    path = trade_path(tr[1], {n: {r["date"]: r["c"] for r in tapes[n]} for n in ("A", "C")}, sessions, [XT.stretch(cal, d_, d_)[1] for d_ in sessions])
    chk("a trade's path: its value at each close - A's and C's shares at their closes, C held at 66 once it stops",
        [round(v, 10) for v in path] == [round(wA * a / 12 + wC * c / 60, 10) for a, c in ((12, 62), (12.2, 66), (12.4, 66), (12.6, 66))], path)
    door = TL.Door(TL.Clock(XT.stretch(cal, None, days[-1])[1]), src, cal)
    wk = list(door.candles(L, "1W"))
    chk("the line's weeks are its closes alone: each week the last close, no open, high or low (the third week, two sessions in, has not ended)",
        [(c["date"], c["c"], c["o"], c["h"]) for c in wk] == [(days[4], 108.0, None, None), (days[9], 107.0, None, None)], wk)
    bad = []
    MA = Membership([(dend(days[0]), ["A"])])
    for mk_ in (lambda: rule_basket(L, MA, XN(rule, "resting")),
                lambda: rule_basket(L, MA, XN({"buy": [{"when": {"src": "swings:10", "what": "upturn"}}], "sell": rule["sell"]})),
                lambda: rule_basket(L, MA, XN({"buy": [{"while": [{"src": "atr:14", "what": "above", "obj": {"num": 1}}]}], "sell": rule["sell"]})),
                lambda: rule_basket(L, MA, XN({"buy": [{"while": [{"src": "sma:5~/~adx:14", "what": "above", "obj": {"num": 1}}]}], "sell": rule["sell"]})),
                lambda: swing_basket(L, MA, "swturn", [3], NN),
                lambda: swing_basket(L, MA, "swturnshortcl", [3], NN),
                lambda: swing_basket(L, MA, "swturncl", [3], E.Execution("resting", "resting")),
                lambda: rule_basket(L, MA, XN({"sell": [dict(rule["sell"][0], act="enter")], "buy": [dict(rule["buy"][0], act="leave")]}))):
        try:
            mk_()
            bad.append(None)
        except ValueError as e:
            bad.append(str(e))
    chk("refused, each said: an execution other than the next open; swings read on highs and lows; an indicator that reads highs and lows; a ratio with such a side; a swing strategy on highs and lows, its short side, its resting orders; a rule that sells short and buys back",
        bad[0] == NEXT_OPEN_ONLY and bad[1] and "swings on the closes" in bad[1] and bad[2] and "ATR 14" in bad[2] and bad[3] and "ADX 14" in bad[3]
        and bad[4] and "on the closes" in bad[4] and bad[5] == SHORT_NOT_BUILT and bad[6] == NEXT_OPEN_ONLY and bool(bad[7]) and bad[7].startswith(SHORT_NOT_BUILT), bad)
    sw_rule = {"buy": [{"when": {"src": "swingscl:3", "what": "upturn"}}], "sell": [{"when": {"src": "swingscl:3", "what": "downturn"}}]}
    a_ = run_basket(swing_basket(L, MB, "swturncl", [3], NN, follow="hold"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    b_ = run_basket(rule_basket(L, MB, XN(sw_rule), follow="hold"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    key_ = lambda o: [(t["entry"], t["exit"], round(t["value"], 12)) for t in o["trades"]] + [("open", (o["open"] or {}).get("entry"))]
    chk("THE SEAM: a swing turn on the cluster's line (3 %% turns on its closes) trades the members exactly as its buy / sell rule does (when the swings turn up / down) - %d trades" % len(a_["trades"]),
        key_(a_) == key_(b_) and len(a_["trades"]) >= 1, (key_(a_), key_(b_)))
    sw_ok = rule_basket(L, MA, XN({"buy": [{"when": {"src": "swingscl:10", "what": "upturn"}}], "sell": [{"when": {"src": "swingscl:10", "what": "downturn"}}]}))
    chk("swings on the closes and indicators that read closes run on the line", sw_ok is not None and refusal({"buy": [{"while": [{"src": "macd:12,26,9", "what": "above_signal"}, {"src": "rsi:14", "what": "below", "obj": {"num": 70}}]}], "sell": rule["sell"]}) is None)
    # A CLUSTER'S RULE READING ANOTHER TICKER (2026-10-06): X's own candles, highs and lows included - the market filter on a cluster chart
    xc = [10, 10, 10, 10, 12, 9, 9, 9, 9, 9, 9, 9]
    flat = lambda v: [{"date": d, "o": v, "h": v + 0.5, "l": v - 0.5, "c": v, "v": 1000, "vw": v} for d in days]
    tape_x = {"A": flat(10.0), "B": flat(20.0), "C": flat(50.0), L: tapes[L],
              "X": [{"date": d, "o": float(v), "h": v + 0.5, "l": v - 0.5, "c": float(v), "v": 1000, "vw": float(v)} for d, v in zip(days, xc)]}
    rx = {"buy": [{"while": [{"src": "close~sX", "what": "above", "obj": {"src": "sma:2~sX"}}]}], "sell": [{"while": [{"src": "close~sX", "what": "below", "obj": {"src": "sma:2~sX"}}]}]}
    ox = run_basket(rule_basket(L, MB, XN(rx), follow="hold"), tape(tape_x, closes_only=(L,)), cal, end=XT.stretch(cal, None, days[-1])[1])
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
    oi = run_basket(rule_basket(L, Membership([(cal.open(d1), ["A", "B"])]), XN(ri), "1h", follow="rebal"), srcI, cal, end=XT.stretch(cal, None, d1)[1])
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
    oc = run_basket(rule_basket(L, MB, XN(inn), follow="rebal"), tape(tapesB, closes_only=(L,)), cal, end=XT.stretch(cal, None, days[-1])[1])
    ob = run_basket(rule_basket(L, MB, XN(inn), follow="rebal"), tape(tapesB, closes_only=(L,), born={L: b5}), cal, end=XT.stretch(cal, None, days[-1])[1])
    door_ = TL.Door(TL.Clock(cal.close(days[3])), tape(tapesB, closes_only=(L,), born={L: b5}), cal)
    try:
        door_.candles(L, DAY)
        refused = False
    except TL.LookAhead:
        refused = True
    seen = TL.Door(TL.Clock(XT.stretch(cal, None, days[5])[1]), tape(tapesB, closes_only=(L,), born={L: b5}), cal).candles(L, DAY)
    chk("A BASKET EXISTS FROM THE CLOSE ITS MEMBERS WERE CHOSEN AT: without a birth the rule buys at day 4's open; born at day 5's close it reads the line's past (its 4-day average whole) and buys at day 6's open, never before; the door refuses the line at day 3 and shows all six days once day 5's candle has ended",
        first_buy(oc) == cal.open(days[4]) and first_buy(ob) == cal.open(days[6]) and refused and len(seen) == 6, (first_buy(oc), first_buy(ob), refused))
    # 5's close it re-forms into A and C. In while the line is above 100.5 (days 3, 4, 5), out after: bought at day 4's open by the line's
    # weights since day 0 (equal: the prices were flat); the re-forming at day 5's close rebalances at day 6's open - B sold, C bought, A back
    # to half of the trade's value at day 5's closes; sold at day 7's open
    MR = Membership([(dend(days[0]), ["A", "B"]), (dend(days[5]), ["A", "C"])])
    rin = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 100.5}}]}], "sell": [{"while": [{"src": "close", "what": "below", "obj": {"num": 100.5}}]}]}
    om = run_basket(rule_basket(L, MR, XN(rin), follow="members"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    qA, qB, cash = 0.5 / 10, 0.5 / 20, 0.0                                  # day 4's open: A 10, B 20
    V5 = qA * 10.5 + qB * 19.5                                            # day 5's closes
    dA = 0.5 * V5 - qA * 10.5                                             # A back to half: a sale (negative)
    sA = -dA / 10.5
    cash += sA * 11 + qB * 19 - 0.5 * V5                                  # day 6's opens: A sold at 11, B at 19, C bought for half of V5 at 55
    qA, qC = qA - sA, 0.5 * V5 / 55
    want_m = cash + qA * 11 + qC * 58                                     # day 7's opens: A 11, C 58
    fm = {n: [(lab(f["session"]), f["side"], f["why"]) for f in om["result"].fills.get(n, []) if f["session"] <= cal.open(days[7])] for n in ("A", "B", "C")}   # the first trade's fills (the line is above 100.5 again from day 7: a second trade)
    tm = om["trades"]
    chk("A CLUSTER THAT CHANGES ITS MEMBERS MID-TRADE: bought A and B at day 4's open; the re-forming at day 5's close rebalances at day 6's open - B sold, C bought, A trimmed to half of the trade's value - and the trade sold at day 7's open: worth %.6f by hand, its segments the three stretches" % want_m,
        len(tm) == 1 and abs(tm[0]["value"] - want_m) < 1e-12 and [s_["date"] for s_ in tm[0]["segments"]] == [days[4], days[6], days[7]]
        and [x[:2] for x in fm["B"]] == [(days[4], "BUY"), (days[6], "SELL")] and fm["B"][1][2] == "rebalance" and [x[:2] for x in fm["C"]] == [(days[6], "BUY"), (days[7], "SELL")] and fm["C"][0][2] == "rebalance"
        and [x[:2] for x in fm["A"]] == [(days[4], "BUY"), (days[6], "SELL"), (days[7], "SELL")] and fm["A"][1][2] == "rebalance", (tm[:1], fm))
    oh = run_basket(rule_basket(L, MR, XN(rin), follow="hold"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    chk("...BOUGHT AND HELD it never trades but at its entry and exit: A and B held through the re-forming (C never bought)",
        len(oh["trades"]) == 1 and set(oh["result"].fills) >= {"A", "B"} and not oh["result"].fills.get("C") and all(f["why"] != "rebalance" for n in oh["result"].fills for f in oh["result"].fills[n]), oh["trades"])
    orb = run_basket(rule_basket(L, MR, XN(rin), follow="rebal"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    rebs = sorted({lab(f["session"]) for n in orb["result"].fills for f in orb["result"].fills[n] if f["why"] == "rebalance"})
    chk("...REBALANCED EACH CANDLE it trades back to equal at every decision it holds through where the prices moved apart (day 6's open in the first trade - day 4 closed where it opened -, days 9, 10, 11 in the second), C taken in at the re-forming",
        rebs == [days[6], days[9], days[10], days[11]] and any(f["side"] == "BUY" and f["why"] == "rebalance" for f in orb["result"].fills.get("C", [])), rebs)
    # ended by the re-forming at day 5's close. In while the line is above 100.5: bought at day 4's open, equal; at day 5's end the trade is
    # cash at day 5's closes (A 10.5, B 19.5), why ended - and nothing is bought after, though the line stays above 100.5 on day 7 on
    MEn = Membership([(dend(days[0]), ["A", "B"])], ended=dend(days[5]))
    oe = run_basket(rule_basket(L, MEn, XN(rin), follow="members"), src, cal, end=XT.stretch(cal, None, days[-1])[1])
    want_e = (0.5 / 10) * 10.5 + (0.5 / 20) * 19.5
    te = oe["trades"]
    late = [(n, lab(f["session"])) for n in oe["result"].fills for f in oe["result"].fills[n] if f["side"] == "BUY" and f["session"] > cal.open(days[5])]
    chk("A CLUSTER'S TRADE ENDS WITH ITS LIFE: bought A and B at day 4's open; the re-forming at day 5's close ended the cluster - the trade is cash at day 5's closes (worth %.6f by hand), why ended, at that close; nothing bought after it" % want_e,
        len(te) == 1 and abs(te[0]["value"] - want_e) < 1e-12 and te[0]["why"] == "ended" and te[0]["exit_t"] == cal.close(days[5]) and not late and oe["open"] is None
        and oe["fills"][-1]["why"] == "ended" and abs(oe["fills"][-1]["price"] - te[0]["L0"] * want_e) < 1e-9, (te, late, oe["fills"][-1:]))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
