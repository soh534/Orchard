# -*- coding: utf-8 -*-
"""A HOLDING - A SUBJECT'S MEMBERS HELD AT SHARES FROM ENTRY TO EXIT (the engine's one path, its first step). Whatever is bought or sold is
a set of names each held at a share of the position's money; a subject is a group of names (one name is a group of one); a position is
the subject's holding from its entry to its exit.

  THE SUBJECT. A saved strategy names a SET and a GROUPING, never a list and never a ticker. Each group the grouping gives over the set is
  one subject, with its own book. The grouping is one line with two ends - each name alone (every subject a group of one) and the set whole
  (one subject) - and the run has one path for every point on it: a subject's members at a close are the names its group holds there
  (Subject.members). A subject through time is its group's own identity in the grouping: a name's permanent id; a circle's lineage (the
  lineage table the owner: its members at a close are the names the circle holds in the period in force there). A grouping that gives a
  group no identity through time gives no subject and is refused in words.
  THE ENTRY AND THE EXIT. The rule's buy lines are the entry, its sell lines the exit, in the rule row's own grammar, read on the subject's
  own line (a name's candles; a lifelong cluster's line - lineage.Instruments) by the rule's own reader (rule_strategy.Rule, the one owner of a
  row's truth), at the next open only. The position is not a line a row reads in this step: a row reading the book (position:*, trade:gain)
  is refused.
  THE LEGS. A holding is legs: each says WHO - every member, or a member whose place by a line among the subject's members at the entry
  close is within the top n (group_facts.place_among, the one definition of a place: equals share the better place, a member with no value at
  that close has none) - and HOW MUCH, a share of the position's money split equally among the members the leg names. A member's weight is
  the sum of its legs'. Shares above 0, summing to at most 1 of the position's money.
  THE ONE PATH. At each close: flat and the entry true -> the members at that close, each one's weight from what is known at that close
  (through the door: a place is read at the candle that close ends), value orders of each weight at the next open, every one naming the
  position it serves (the subject and its entry close); held and the exit true -> every held quantity sold at the next open, any entry order
  still resting cancelled there. Nothing trades between: a holding is kept as bought. A member that leaves the group while held stays held
  until the exit; one whose life ends is cash at its last close (the run's own rule, matcher.life_end); a subject's own end is a fact born at
  a close: everything held is sold at the next open, and it is never entered again.
  THE MONEY. Each subject runs on its own book, its legs sized against the position's own money (the unit). Across the subjects the book's
  money is the slot rule (trades.value_slots, the strategy's slots): a position - every leg of one subject from its entry to its exit, taken
  or not as one thing - gets 1/N of the book's value at the close before, at most N open, a further entry not taken and said; inside a
  taken position each leg has its share of that slot.

  rule: {"holding": {"set": a universe kind, "grouping": {"g": "name"} | a cluster grouping with a cadence (groups.py, its set the holding's),
  ["avg": a lifelong cluster's line's averaging (group_line.AVGS)], "legs": [{"share": s, "who": "every" | {"by": a line, "top": n}}]},
  "slots": N, "buy": [entry lines], "sell": [exit lines]}.
  bad(rule)  pool(holding, source, cal) -> (source, [Subject])  Holding(subject, rule, res, member_lines)  runs(rule, src, cal, end) -> (books, halt)

Run: python holding.py"""
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candle_strategy as CS
import candles as _c
import derivations as D
import exchange_time as XT
import matcher as M
import simulate as S

EPS = 1e-12
WHO_EVERY = "every"
POSITION_NOT_READ = "a holding's entry and exit do not read the position yet (its gain, entry, the share sold): remove that row"
NEXT_OPEN = "a holding's members are bought and sold at the next open: every entry and exit line acts at the next open"
NO_PART = "a holding's exit sells everything held: an exit line sells no part"
NO_IDENTITY = "a grouping whose groups have no identity through time gives no subject: a cluster grouping is followed through its cadence (a lifelong cluster) - name its cadence"
NOT_BUILT = "a holding over %s is not built yet: each name alone, or a cluster grouping's lifelong clusters"
NAME_LINE = "a name's line is its own candles: the averaging of a group's line belongs to a grouping of several names"
GROUP_LINE = "a lifelong cluster's line is its members' at an averaging: name it (avg)"


class Subject:
    """ONE SUBJECT OF A POOL: `key` its identity (a name's id, a lineage's instrument), `line` the series its entry and exit rows read, `names`
    every name it may ever hold, `periods` [(the moment its members take effect, their names)] in time order, `ended` the moment its own life
    ended (None while it lives). members(t): the names its group holds at the close t - the last period begun at or before t; none before the
    first or after its end."""

    def __init__(self, key, line, periods, ended=None):
        self.key, self.line = key, line
        self.periods = [(int(b), list(m)) for b, m in periods]
        self._births = np.asarray([b for b, _m in self.periods], dtype=np.int64)
        self.names = list(dict.fromkeys(n for _b, m in self.periods for n in m))
        self.ended = None if ended is None else int(ended)

    def members(self, t):
        if self.ended is not None and int(t) >= self.ended:
            return []
        k = int(np.searchsorted(self._births, int(t), side="right")) - 1
        return list(self.periods[k][1]) if k >= 0 else []


def _legs_bad(legs):
    if not isinstance(legs, list) or not legs:
        return "a holding is legs: each its share of the position's money and who it names: %r" % (legs,)
    import rules as RL
    tot = 0.0
    for lg in legs:
        if not isinstance(lg, dict) or set(lg) != {"share", "who"}:
            return "a leg is its share and who it names: %r" % (lg,)
        s_ = lg["share"]
        if isinstance(s_, bool) or not isinstance(s_, (int, float)) or not 0 < s_ <= 1:
            return "a leg's share of the position's money is above 0 and at most 1: %r" % (s_,)
        tot += s_
        w = lg["who"]
        if w == WHO_EVERY:
            continue
        if not isinstance(w, dict) or set(w) != {"by", "top"}:
            return "a leg names every member, or those whose place by a line is within the top n: %r" % (w,)
        if isinstance(w["top"], bool) or not isinstance(w["top"], int) or w["top"] < 1:
            return "a place within the top n: n is 1 or more: %r" % (w["top"],)
        bad = RL._clause_ok({"src": w["by"], "what": "above", "obj": {"num": 0}}, "while", False)   # a line a member can read: the row grammar's own judgement
        if bad:
            return bad
    if tot > 1 + 1e-12:
        return "a holding's legs share at most the position's whole money: they sum to %s" % tot
    return None


def bad(rule):
    """Why a rule's holding is not one (None: it is): its set and grouping, its legs, and its entry and exit lines as a holding can act on them."""
    import groups as _g
    import rule_strategy as RS
    import rules as RL
    h = rule["holding"]
    if not isinstance(h, dict) or not {"set", "grouping", "legs"} <= set(h) or set(h) - {"set", "grouping", "legs", "avg"}:
        return "a holding names its set, its grouping and its legs: %r" % (h,)
    if "universe" in rule or "board" in rule or "unclear" in rule:
        return "a holding's pool is its set and grouping: no universe, board or unclear minute beside it"
    sl = rule.get("slots")
    if isinstance(sl, bool) or not isinstance(sl, int) or sl < 1:
        return "a holding holds up to N positions at once, 1/N of its book each: slots (1 or more) is missing: %r" % (sl,)
    ub = RL.universe_bad({"kind": h["set"]})
    if ub:
        return ub
    g = h["grouping"]
    if not isinstance(g, dict) or "g" not in g:
        return "a grouping is a recipe: %r" % (g,)
    if g == {"g": "name"}:
        if "avg" in h:
            return NAME_LINE
    else:
        try:
            gg = _g.check(dict(g, set=h["set"]))
        except ValueError as ex:
            return str(ex)
        if gg["g"] != "cluster":
            return NOT_BUILT % gg["g"]
        if not gg.get("cadence"):
            return NO_IDENTITY
        if "avg" not in h:
            return GROUP_LINE
        import group_line as _gl
        try:
            _gl.check_avg(h["avg"])
        except ValueError as ex:
            return str(ex)
    lb = _legs_bad(h["legs"])
    if lb:
        return lb
    for part in ("buy", "sell"):
        for ln in rule.get(part) or []:
            if isinstance(ln, dict) and ln.get("exec") not in (None, "next_open"):
                return NEXT_OPEN
            if isinstance(ln, dict) and "part" in ln:
                return NO_PART
    said = lambda c: [c["src"], (c.get("obj") or {}).get("src"), ((c.get("obj") or {}).get("add") or {}).get("src")]   # every line a row names, the book's among them
    if any(RL.book_line(s_) for c in RS._clauses(rule) for s_ in said(c)):
        return POSITION_NOT_READ
    return None


def pool(h, src, cal):
    """THE POOL OF A HOLDING: the groups its grouping gives over its set, each a Subject -> (the source its runs read: the members' own, a
    lifelong cluster's line beside them, [Subject])."""
    import selection as SEL
    g = h["grouping"]
    if g == {"g": "name"}:
        kind = h["set"]
        names = SEL.universe_names({"kind": kind})
        if not names:
            raise ValueError("the set holds no name the world knows")
        return src, [_NameSubject(nm, kind) for nm in names]
    import lineage as _ln
    gg = _ln.check(dict(g, set=h["set"]))
    S_ = _ln.Instruments(src, gg, h["avg"], cal)
    T = _ln.table(gg)
    X = S_.X
    out = []
    for i, lid in enumerate(X["ids"]):
        periods = [(b, per[lid]["members"]) for b, per in zip(T["births"], T["periods"]) if lid in per]
        e = X["ended"][i]
        out.append(Subject(_ln.KEY + lid, _ln.KEY + lid, periods, None if e is None else int(e)))
    return S_, out


class _NameSubject(Subject):
    """A NAME ALONE: a group of one, its identity the name's; it holds the name at a close where the set holds it (the world's membership,
    selection.member_at)."""

    def __init__(self, name, kind):
        Subject.__init__(self, name, name, [(np.iinfo(np.int64).min, [name])])
        self.kind = kind

    def members(self, t):
        import rule_strategy as RS
        return [self.key] if RS._sel().member_at(self.kind, self.key, t) else []


def _place(v):
    """Each value's place among those valued (group_facts.place_among, the one definition)."""
    import group_facts as GF
    return GF.place_among(np.asarray(v, dtype=np.float64))[0]


class Holding(S.Strategy):
    """ONE SUBJECT'S POSITION over its members' books: its entry and exit read by the rule's own reader on the subject's line, its weights read
    at the entry close, the value orders at the next open, kept as bought until the exit."""

    def __init__(self, subject, rule, res, member_lines=False):
        import rule_strategy as RS
        self.subject, self.legs = subject, rule["holding"]["legs"]
        self.inner = RS.Rule(subject.line, {"buy": rule["buy"], "sell": rule["sell"]}, res, member_lines)
        self.inner.drawn = False
        if self.inner.ex.kinds() != {"next_open"}:
            raise ValueError(NEXT_OPEN)
        self.size, self.before_close = self.inner.size, self.inner.before_close
        self.names = list(subject.names)

    def reads(self, names):
        return [self.subject.line]                                 # it decides at the subject's own candles

    def decision_sizes(self):
        return self.inner.decision_sizes()

    def initial_state(self):
        self._phase = None                                         # None flat; "in" its entry ordered or held; "out" its exit ordered and not all sold
        self._vfills = []                                          # the position as the entry and exit rows see it: one unit in, one out
        self._by = {}                                              # (leg, member) -> the leg's line read for the member (rule_strategy.Sourced)
        return self.inner.initial_state()

    def _vfill(self, side, t):
        return {"side": side, "price": 1.0, "qty": 1.0, "session": t, "t": t, "t_end": t, "res": self.size, "at_open": True, "why": "", "order": 0, "parent": None, "kind": "MOO"}

    def _value(self, door, k, lg, nm, now):
        """The leg's line for a member at the close `now`: its value at the candle of its size that close ends, None where the member has no
        candle there (no value: no place)."""
        import rule_strategy as RS
        key = (k, nm)
        if key not in self._by:
            self._by[key] = [RS.Sourced(lg["who"]["by"], None, self.size), None]
        src_, said = self._by[key]
        vals = src_.advance(door, nm, now, now)
        if vals:
            said = self._by[key][1] = vals[-1]
        slot = XT.ended_by(door.calendar(), now, src_.sres, _c.SESSION)
        if said is None or slot is None or int(said[1]) != int(slot[1]) or said[0] is None or said[0] != said[0]:
            return None
        return float(said[0])

    def weights(self, door, now):
        """EVERY MEMBER'S WEIGHT AT THE CLOSE `now`: the sum of its legs' - each leg's share equally over the members it names among the
        subject's members there (a life ended is no member)."""
        mem = [n for n in self.subject.members(now) if door.ended(n) is None]
        w = {}
        for k, lg in enumerate(self.legs):
            if lg["who"] == WHO_EVERY:
                named = list(mem)
            else:
                v = [self._value(door, k, lg, n, now) for n in mem]
                pl = _place([np.nan if x is None else x for x in v])
                named = [n for n, p in zip(mem, pl) if p == p and p <= lg["who"]["top"]]
            for n in named:
                w[n] = w.get(n, 0.0) + lg["share"] / len(named)
        return w

    def decide(self, door, books, state):
        now = door.now()
        flat = all(abs(books[n].pos) <= EPS and not books[n].orders for n in self.names)
        if flat and self._phase is not None:                       # every held quantity sold (or each member's life ended, cash at its last close): flat again
            self._phase = None
            self._vfills.append(self._vfill("SELL", now))
        held = self._phase is not None
        d = self.inner.decide(door, M.Book(1.0 if held else 0.0, 1.0 if held else None, [], list(self._vfills)), state)
        st = d.state
        buy, sell = st["buy"], st["sell"]
        ends = CS.ends_session(door.calendar(), XT.price_end(door.calendar(), now))
        kind = "MOO" if ends else "MKT"
        gone = self.subject.ended is not None and now >= self.subject.ended
        if self._phase is None and buy and not gone:
            w = self.weights(door, now)
            if w:
                self._phase = "in"
                self._vfills.append(self._vfill("BUY", now))
                pid = "%s@%d" % (self.subject.key, now)            # the position these legs serve: its subject and its entry close
                return S.Decision(place=tuple((n, M.Order("BUY", kind, value=x, why="entry", position=pid)) for n, x in w.items() if x > EPS), cancel=True, state=st)
        if self._phase == "in" and (sell is not None or gone):
            self._phase = "out"
            sells = tuple((n, M.Order("SELL", kind, qty=books[n].pos, why="ended" if gone and sell is None else "signal")) for n in self.names if books[n].pos > EPS)
            return S.Decision(place=sells, cancel=True, state=st)   # an entry order still resting is cancelled at the exit
        return S.Decision(place=(), cancel=False, state=st)


def runs(rule, src, cal, end, res):
    """The holding over its pool at the candles `res` it decides at: each subject its own run over its members' books -> (books [(name,
    fills)], the first halt or None)."""
    h = rule["holding"]
    if h["grouping"] != {"g": "name"} and h["grouping"].get("res") != res:
        raise ValueError("a lifelong cluster's line is laid at its clustering's candles (%s): this holding decides at %s - write its rows at %s candles" % (XT.words(h["grouping"].get("res")), XT.words(res), XT.words(h["grouping"].get("res"))))
    source, subjects = pool(h, src, cal)
    books, halted = [], None
    for k, sj in enumerate(subjects):
        D.count(k, len(subjects))
        r = S.run_many(Holding(sj, rule, res, getattr(source, "member_lines", False)), sj.names, source, cal, end, until=_carried(source, end))
        books += [(nm, r.fills[nm]) for nm in sj.names if r.fills.get(nm)]
        if r.halted is not None and halted is None:
            halted = r.halted
    return books, halted


def reads(rule, res):
    """WHAT A HOLDING READS (rule_strategy.Reads): its rows' own reads, and its set at the candles it decides at - every name's candles and who
    was in the set (world.set_id), whatever its grouping: a group's members are names of the set, a circle's lineage is made of the set's cells."""
    import rule_strategy as RS
    r = RS.Reads({"buy": rule["buy"], "sell": rule["sell"]}, [], res)
    r.sets.add((rule["holding"]["set"], res))
    return r


def _carried(src, end):
    latest = src.latest()
    return latest if end is None or (latest is not None and latest < end) else end


def _selftest():
    """Rigged cases with answers known by construction, on hand tapes: the hand reckonings read only the tapes' own opens and closes."""
    import math
    import random

    import basket_strategy as BS
    import rule_strategy as RS
    import rules as RL
    import strategy as ST
    import timeline as TL
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    close_to = lambda a, b, tol=1e-12: abs(a - b) <= tol
    cal = XT.Calendar.xnys()
    DAY = XT.size_named(1, "day")
    days = [d_ for d_ in cal.dates if "2025-01-02" <= d_ <= "2025-07-31"]
    n = len(days)
    rnd = random.Random(11)
    opens, closes = {}, {}
    for nm in ("A", "B", "C", "D", "E"):
        px, o_, c_ = 100.0, {}, {}
        for k in range(n):
            o_[k] = px * math.exp(rnd.gauss(0, 0.01))
            px = c_[k] = o_[k] * math.exp(rnd.gauss(0, 0.012))
        opens[nm], closes[nm] = o_, c_
    shape = lambda k: 0.004 if (k // 30) % 2 == 0 else -0.004       # the subject's own line: thirty candles up, thirty down, so its trades are long and few
    lv, lo_, lc_ = 100.0, {}, {}
    for k in range(n):
        lo_[k] = lv
        lv = lc_[k] = lv * math.exp(shape(k) + rnd.gauss(0, 0.002))
    opens["L"], closes["L"] = lo_, lc_

    def tape(ops=None, cls=None, **kw):
        ops, cls = ops or opens, cls or closes
        rows = {nm: [{"date": days[k], "o": ops[nm][k], "h": max(ops[nm][k], cls[nm][k]) + 0.5, "l": min(ops[nm][k], cls[nm][k]) - 0.5, "c": cls[nm][k], "v": 1000, "vw": cls[nm][k]} for k in sorted(ops[nm])] for nm in ops}
        return TL.TapeSource({nm: [(DAY, r_)] for nm, r_ in rows.items()}, **kw)
    sp = XT.spans(cal, *XT.stretches(cal, [(days[0], days[-1])])[0], DAY, TL.SESSION)
    t_open = lambda k: int(XT.next_session(cal, int(sp[k - 1][1]))[0])  # candle k's open
    k_of = lambda t: next(k for k in range(n) if int(sp[k][0]) <= t < int(sp[k][1]))
    R = {"buy": [{"while": [{"src": "close", "what": "above", "obj": {"src": "sma:5"}}], "exec": "next_open"}],
         "sell": [{"while": [{"src": "close", "what": "below", "obj": {"src": "sma:5"}}], "exec": "next_open"}]}
    every = [{"share": 1, "who": WHO_EVERY}]
    held = lambda legs: dict(R, holding={"set": "sp500", "grouping": {"g": "name"}, "legs": legs}, slots=1)
    always = lambda names: [(np.iinfo(np.int64).min, list(names))]
    run = lambda sj, legs, src=None: S.run_many(Holding(sj, held(legs), DAY), sj.names, src or tape(), cal)
    key3 = lambda fs: [(f["t"], f["side"], round(f["price"], 9)) for f in fs]
    NEVER = np.iinfo(np.int64).max

    # A GROUP OF ONE AT SHARE 1, the rule's lines its entry and exit = the rule's own trades
    rr = RS.run_rule("A", R, tape(), cal, DAY)[0]["result"].fills
    hh = run(Subject("A", "A", always(["A"])), every).fills.get("A", [])
    chk("a group of one at share 1 with a rule's buy and sell lines as entry and exit trades the rule's own trades, fill for fill (moment, side, price)", key3(rr) == key3(hh) and len(rr) >= 6, (len(rr), len(hh), key3(rr)[:4], key3(hh)[:4]))
    chk("...each entry a value order of the whole money, each exit every quantity held", all(close_to(f["qty"] * f["price"], 1.0) for f in hh if f["side"] == "BUY") and all(close_to(f["qty"], hh[k - 1]["qty"]) for k, f in enumerate(hh) if f["side"] == "SELL"))

    # A CLUSTER, ONE LEG OF EVERY MEMBER = THE BASKET BOUGHT, AND HELD AS BOUGHT: B C D chosen at the birth, at the re-forming D leaves and E joins
    k_re = 15
    periods = [(int(sp[0][1]), ["B", "C", "D"]), (int(sp[k_re][1]), ["B", "C", "E"])]
    sj = Subject("L-cluster", "L", periods)
    mem = BS.Membership(periods)
    bk = S.run_many(BS.Basket("L", mem, RS.Rule("L", R, DAY), "rebal"), mem.names, tape(), cal)
    hd = run(sj, every)
    entries = lambda r_: {f["t"] for fs in r_.fills.values() for f in fs if f["side"] == "BUY" and f["why"] == "entry"}
    exits = lambda r_: sorted({f["t"] for fs in r_.fills.values() for f in fs if f["side"] == "SELL"})
    money = lambda r_, t: {nm: round(f["qty"] * f["price"], 12) for nm, fs in r_.fills.items() for f in fs if f["t"] == t and f["side"] == "BUY"}
    chk("a cluster held by one leg of every member enters and exits where the basket on its line does, trade for trade", sorted(entries(bk)) == sorted(entries(hd)) and set(exits(hd)) <= {f["t"] for fs in bk.fills.values() for f in fs if f["side"] == "SELL" and f["why"] == "signal"} and len(entries(hd)) >= 2, (sorted(entries(bk)), sorted(entries(hd)), exits(hd)))
    chk("...and buys at each entry what the basket buys there: the members in force at the entry close, equal money", all(money(bk, t) == money(hd, t) for t in entries(hd)), [(money(bk, t), money(hd, t)) for t in sorted(entries(hd))][:2])
    a0 = min(entries(hd))
    b0 = min([t for t in exits(hd) if t > a0] or [NEVER])
    chk("the rig's first trade is held across the re-forming", k_of(a0) <= k_re and (b0 == NEVER or k_re < k_of(b0)), (k_of(a0), k_re, b0))
    kept = all(not [f for f in fs if a0 < f["t"] < b0] for fs in hd.fills.values())
    chk("NOTHING TRADES BETWEEN: from its entry to its exit no member is bought or sold, while the basket re-balances", kept and any(f["why"] == "rebalance" for fs in bk.fills.values() for f in fs if a0 < f["t"] < b0))
    chk("A MEMBER THAT LEAVES THE GROUP WHILE HELD STAYS HELD until the exit; one that joins is not bought", [f["t"] for f in hd.fills["D"] if f["side"] == "SELL"][:1] == [b0] and not [f for f in hd.fills.get("E", []) if a0 <= f["t"] <= b0])
    ex_q = all(close_to(sum(f["qty"] for f in fs if f["t"] == b0 and f["side"] == "SELL"), sum(f["qty"] for f in fs if f["t"] == a0 and f["side"] == "BUY")) for fs in hd.fills.values())
    chk("...and the exit sells every quantity bought, as bought", ex_q)

    # THE POSITION'S VALUE BY HAND: its cash and its legs at their closes; V at an entry close is the cash (flat)
    G = {"starts": [int(s_) for s_, _e in sp], "ends": [int(e_) for _s, e_ in sp], "px": {nm: [closes[nm].get(k) for k in range(n)] for nm in closes}}
    A = ST.account(G, [(nm, f) for nm, f in hd.fills.items()], n - 1, ("slots", 1))
    cash, qty, by_hand, fills_at = 1.0, {}, [], {}
    for nm, fs in hd.fills.items():
        for f in fs:
            fills_at.setdefault(k_of(f["t"]), []).append((nm, f))
    for k in range(n):
        if fills_at.get(k):
            for nm, f in fills_at[k]:
                if f["side"] == "SELL":
                    cash += qty.pop(nm) * opens[nm][k]
            V = cash
            for nm, f in fills_at[k]:
                if f["side"] == "BUY":
                    q = (f["qty"] * f["price"]) * V / opens[nm][k]
                    qty[nm] = q
                    cash -= q * opens[nm][k]
        by_hand.append(cash + sum(q * closes[nm][k] for nm, q in qty.items()))
    worst = max(abs(x - y) for x, y in zip(by_hand, A["value"]))
    chk("the position's value at every close equals the hand reckoning (V at the entry close its cash, each leg its money / its open, marked at its close), to the digit", worst < 1e-12 and not close_to(by_hand[-1], 1.0, 1e-6), (worst, by_hand[-1]))

    # THE SET WHOLE, three hand members, one leg "first by its close" at share 1 = the hand answer; THE DOOR
    lead = lambda k: "ABC"[k % 3]
    cl3 = {nm: {k: 100.0 + (5.0 if lead(k) == nm else 0.0) + 0.01 * k for k in range(n)} for nm in "ABC"}
    op3 = {nm: {k: 100.0 + 0.3 * ((k * 7 + "ABC".index(nm)) % 5) for k in range(n)} for nm in "ABC"}
    cl3["L"], op3["L"] = closes["L"], opens["L"]
    first_leg = [{"share": 1, "who": {"by": "close", "top": 1}}]
    h3 = run(Subject("the set", "L", always("ABC")), first_leg, tape(op3, cl3))
    buys = sorted((f["t"], nm) for nm, fs in h3.fills.items() for f in fs if f["side"] == "BUY")
    chk("the set whole, one leg 'first by its close' at share 1: each entry buys the one name first by its close at the entry close, all the money", buys and all(nm == lead(k_of(t) - 1) for t, nm in buys) and all(close_to(f["qty"] * f["price"], 1.0) for fs in h3.fills.values() for f in fs if f["side"] == "BUY"), buys[:4])
    on_line = [f["t"] for f in RS.run_rule("L", R, tape(op3, cl3), cal, DAY)[0]["result"].fills if f["side"] == "BUY"]
    chk("THE DOOR: where the first by candle i's close differs from the first by candle i-1's (every candle here), the one known at i-1 is bought at i's open - at every entry the rule on the set's line makes", all(lead(k_of(t)) != nm for t, nm in buys) and [t for t, _nm in buys] == on_line and len(buys) >= 2, ([t for t, _nm in buys][:3], on_line[:3]))

    # TWO LEGS, A TIE: a member's weight is the sum of its legs; equals share the better place, the leg's share split among those it names
    cl4 = {nm: {k: 100.0 + (5.0 if nm in "AB" else 0.0) for k in range(n)} for nm in "ABC"}
    cl4["L"] = closes["L"]
    two = [{"share": 0.5, "who": WHO_EVERY}, {"share": 0.5, "who": {"by": "close", "top": 1}}]
    h4 = run(Subject("the set", "L", always("ABC")), two, tape(op3, cl4))
    t4 = min(f["t"] for fs in h4.fills.values() for f in fs)
    m4 = {nm: f["qty"] * f["price"] for nm, fs in h4.fills.items() for f in fs if f["t"] == t4 and f["side"] == "BUY"}
    chk("two legs and a tie at the top: A and B share the first place, each 0.5/3 + 0.5/2, C 0.5/3", close_to(m4.get("A", 0), 0.5 / 3 + 0.25) and close_to(m4.get("B", 0), 0.5 / 3 + 0.25) and close_to(m4.get("C", 0), 0.5 / 3), m4)

    # A MEMBER WITH NO VALUE AT THE ENTRY CLOSE HAS NO PLACE: C does not trade on the candles up to the first entry close, where it would lead
    k_e = k_of(buys[0][0]) - 1
    cl5 = {nm: dict(c_) for nm, c_ in cl3.items()}
    cl5["C"][k_e] = 200.0                                            # C first by far at the first entry close, where it has a candle
    cl5["C"][k_e - 4] = 300.0                                        # and first by far at its last candle before the gap: a value no longer of the entry close
    gap = lambda tb: {nm: {k: v for k, v in x_.items() if not (nm == "C" and k_e - 3 <= k <= k_e)} for nm, x_ in tb.items()}
    first_at = lambda r_: [nm for t, nm in sorted((f["t"], nm) for nm, fs in r_.fills.items() for f in fs if f["side"] == "BUY") if k_of(t) - 1 == k_e]
    with_c = first_at(run(Subject("the set", "L", always("ABC")), first_leg, tape(op3, cl5)))
    without_c = first_at(run(Subject("the set", "L", always("ABC")), first_leg, tape(gap(op3), gap(cl5))))
    chk("a member with no candle at the entry close has no place there: the first among those placed is bought (C first where it has its candle, the best of A and B where it has none)", with_c == ["C"] and without_c == [max("AB", key=lambda nm: cl3[nm][k_e])], (with_c, without_c))

    # A LIFE THAT ENDS WHILE HELD: cash at its last close; the others held to the exit
    ke = k_of(a0) + 3
    gone_o = {nm: {k: v for k, v in o_.items() if nm != "C" or k <= ke} for nm, o_ in opens.items()}
    gone_c = {nm: {k: v for k, v in c_.items() if nm != "C" or k <= ke} for nm, c_ in closes.items()}
    h6 = run(sj, every, tape(gone_o, gone_c, ended={"C": int(sp[ke][1])}))
    lastC = h6.fills["C"][-1]
    chk("a member whose life ends while held is cash at its last close; the others are sold at the exit", lastC["why"] == "ended" and close_to(lastC["price"], closes["C"][ke]) and [f["t"] for f in h6.fills["B"] if f["side"] == "SELL"][:1] == [b0] and h6.halted is None, (lastC["why"], h6.halted))

    # THE SUBJECT'S MEMBERS, by hand: none before its first period, the period in force at a close (a re-forming's close its new members), none from its end
    k_end = k_re + 3                                                 # inside the first trade, held across the re-forming
    sj7 = Subject("x", "L", periods, ended=int(sp[k_end][1]))
    chk("a subject's members at a close: none before its birth, the birth's, the re-forming's from that close on, none from its end", sj7.members(int(sp[0][1]) - 1) == [] and sj7.members(int(sp[0][1])) == ["B", "C", "D"] and sj7.members(int(sp[k_re][1]) - 1) == ["B", "C", "D"]
        and sj7.members(int(sp[k_re][1])) == ["B", "C", "E"] and sj7.members(int(sp[k_end][1])) == [])
    h7 = run(sj7, every)
    sold7 = [f for fs in h7.fills.values() for f in fs if f["side"] == "SELL" and f["why"] == "ended"]
    after7 = [f for fs in h7.fills.values() for f in fs if f["side"] == "BUY" and f["t"] > int(sp[k_end][1])]
    chk("a subject whose own life ends while held exits at the next open, and is never entered again", len(sold7) == 3 and all(f["t"] == t_open(k_end + 1) for f in sold7) and k_of(a0) <= k_end < k_of(b0) and not after7, ([(f["t"], f["why"]) for f in sold7][:3], len(after7)))

    # THE WORDS
    ok = held(every)
    RL.check(ok)
    MONTH = XT.size_named(1, "month")
    RL.check(dict(R, holding={"set": "sp500", "grouping": {"g": "cluster", "window": 60, "res": DAY, "cadence": MONTH}, "avg": "rebal", "legs": first_leg}, slots=2))
    for bad_, why in ((dict(ok, holding=dict(ok["holding"], legs=[{"share": 0.7, "who": WHO_EVERY}, {"share": 0.4, "who": WHO_EVERY}])), "at most the position's whole money"),
                      (dict(ok, holding=dict(ok["holding"], legs=[{"share": 0, "who": WHO_EVERY}])), "above 0"),
                      (dict(ok, holding=dict(ok["holding"], legs=[{"share": 1, "who": {"by": "close", "top": 0}}])), "1 or more"),
                      (dict(ok, holding=dict(ok["holding"], legs=[{"share": 1, "who": ["A", "B"]}])), "names every member"),
                      (dict(ok, holding=dict(ok["holding"], grouping={"g": "cluster", "window": 60, "res": DAY})), "no identity through time"),
                      (dict(ok, holding=dict(ok["holding"], grouping={"g": "sector"})), "not built yet"),
                      (dict(ok, holding=dict(ok["holding"], avg="rebal")), "its own candles"),
                      (dict(ok, holding={"set": "sp500", "grouping": {"g": "cluster", "window": 60, "res": DAY, "cadence": MONTH}, "legs": every}), "name it (avg)"),
                      (dict(ok, holding=dict(ok["holding"], set="nowhere")), "universe"),
                      (dict(ok, universe={"list": ["A"]}), "no universe"),
                      ({k_: v_ for k_, v_ in ok.items() if k_ != "slots"}, "slots (1 or more) is missing"),
                      (dict(ok, buy=[dict(R["buy"][0], exec="at_close")]), "next open"),
                      (dict(ok, sell=[dict(R["sell"][0], part=0.5)]), "sells no part"),
                      (dict(ok, buy=[{"while": [{"src": "trade:gain", "what": "above", "obj": {"num": 0}}], "exec": "next_open"}]), "do not read the position")):
        try:
            RL.check(bad_)
            chk("a holding refuses, in words: " + why, False)
        except ValueError as ex:
            chk("a holding refuses, in words: " + why, why in str(ex), str(ex))
    chk("a holding's book shares the money by its slots, a position each", ST._shares_of({"strategy": "signal", "spec": RL.encode(dict(ok, slots=2))}) == ("slots", 2))

    # THE MONEY ACROSS SUBJECTS IS THE SLOT RULE, IN THE REPORT: each name alone over A B C at two slots = the rule over them at two slots,
    # the book's value at every close; a further entry not taken, said; every leg names its position (its subject and its entry close)
    names3 = ["A", "B", "C"]
    hold3 = [(nm, run(Subject(nm, nm, always([nm])), every).fills.get(nm, [])) for nm in names3]
    rule3 = [(nm, RS.run_rule(nm, R, tape(), cal, DAY)[0]["result"].fills) for nm in names3]
    A3, B3 = ST.account(G, hold3, n - 1, ("slots", 2)), ST.account(G, rule3, n - 1, ("slots", 2))
    named = all(f.get("position") == "%s@%d" % (nm, f["placed"]) for nm, fs in hold3 for f in fs if f["side"] == "BUY")
    chk("each name alone over three names at two slots = the rule over them at two slots: the book's value at every close, the entries not taken; every leg names its position", max(abs(x - y) for x, y in zip(A3["value"], B3["value"])) < 1e-12 and len(A3["value"]) == len(B3["value"]) and A3["skipped"] == B3["skipped"] > 0 and named,
        (max(abs(x - y) for x, y in zip(A3["value"], B3["value"])), A3["skipped"], B3["skipped"], named))
    sj2 = [Subject("one", "L", always(["B", "C"])), Subject("two", "A", always(["A"])), Subject("three", "D", always(["D"]))]
    books2 = [(nm, f) for sj_ in sj2 for nm, f in run(sj_, every).fills.items()]
    A2 = ST.account(G, books2, n - 1, ("slots", 2))
    pos2 = {t_.get("position") for t_ in A2["trades"]}
    two_legs = [p_ for p_ in pos2 if p_.startswith("one@")]
    chk("a two-leg position takes one slot: its two legs taken together, never one alone; three subjects at two slots leave entries not taken", two_legs and all(len([t_ for t_ in A2["trades"] if t_.get("position") == p_]) == 2 for p_ in two_legs)
        and not [t_ for t_ in A2["notTaken"] if t_.get("position") in pos2] and A2["skipped"] > 0, (len(two_legs), A2["skipped"]))

    # A NAME ALONE HOLDS THE NAME WHERE THE SET HOLDS IT (_NameSubject): A joins the set at the close the rule's second entry is decided at -
    # the rule's first entry, decided while A is out of the set, is not entered; from the second entry on the holding trades the rule's own trades
    buys = [f["t"] for f in rr if f["side"] == "BUY"]
    t_in = int(sp[k_of(buys[1]) - 1][1])                             # the close the rule's second entry is decided at

    class _Set:
        @staticmethod
        def member_at(kind, key, t):
            return kind == "sp500" and key == "A" and t >= t_in
    sel_was = RS._sel
    RS._sel = lambda: _Set
    try:
        alone = run(_NameSubject("A", "sp500"), every).fills.get("A", [])
    finally:
        RS._sel = sel_was
    chk("A NAME ALONE OUT OF THE SET AT ITS ENTRY CLOSE IS NOT ENTERED: the rule's first entry, decided before A joined the set, is not taken; from its second, decided at the close A is in, the rule's own trades fill for fill",
        len(buys) >= 2 and key3(alone) == [x for x in key3(rr) if x[0] >= buys[1]] and not [f for f in alone if f["t"] < buys[1]], (key3(rr)[:4], key3(alone)[:4]))
    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
