# -*- coding: utf-8 -*-
"""THE SIM BROKER (mode "sim"): the paper book's mirror and every sim replay, filled by THE MATCHER (library/matcher.py) - the
engine's one price law, the one the chart's runs and the backtests use (2026-10-02: the mirror filled by an older walk of
its own disagreed with the engine, and booked the removed books' sales at an open from before the orders existed).

It holds what a broker holds - one matcher book per name (its position, its average, its live orders) - and the orders as
PLACEMENTS ON THE TIMELINE: place() puts a set at the moment the trader gives (`at`, the ledger's stamp), and settle() carries every
book forward as far as the data reaches, applying each placement when its book reaches that moment. So an order never fills before
it exists: a market-on-open belongs to the first session that opens after its placement (matcher.place). The set placed last is the
whole truth: a placement replaces every live order of every name; an order whose client id has already filled is not placed again
(a command re-deriving from the last close sends today's filled rows again).

Nothing here reads a file or a clock: the trader hands it THE DATA AS IT STANDS (`data()`: a timeline.Source by the broker's tickers -
the store's candles of every size and the feed's of the session under way) and the moments. ONE RULE AT EVERY SETTLE (2026-10-11): a
book is carried as far as the data reaches on the day (Source.reach - the moment each day is seen up to: the feed's last candle in the
session, the archive's last ask after it; never past the day's end), the matcher reading the stored candles largest first; a candle that
cannot settle what it holds is opened into the finer ones inside it; a stretch that needs candles that do not exist stops with
matcher.Halt - never a guess. A rebuild (from_ledger) replays from the last orders record: the state the ledger held then, that
record's orders placed at its moment, the books carried forward; a fill the ledger already holds (its client id) is carried, not
reported again."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from brokers.base import Broker
import books as B
from books import Fill, Order
import candles as C
import exchange_time as XT
import ledger as L
import matcher as M
import timeline as TL
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

_SESSION_SIZE = XT.size_named(1, "day")                  # a book is carried trading day by trading day (exchange date t): the reach it asks is of that day's candle


def view_of(positions, rows):
    """THE BROKER'S WORD AS THE SIM KNOWS IT (the verify instance's stand-in for IBKR): every resting row and its children PreSubmitted
    under the client ids the IBKR adapter uses, no executions reported here, the positions ({ticker: (qty, entry)}) at their entry (no
    quote: mark None), no account values. The sim's view, and the pane's in a verify instance (from the ledger: its positions, the last
    orders record's rows not filled)."""
    import time as _t
    orders = []
    for od in rows:
        orders.append({"coid": od.coid, "ibkr_id": None, "parent": None, "ticker": od.ticker, "side": od.side, "type": od.type, "level": od.level, "qty": od.qty,
                       "filled": 0, "avg": None, "status": "PreSubmitted", "why": od.why})
        for k, ch in enumerate(od.children or []):
            orders.append({"coid": B.child_coid(od.coid, k, ch.get("why", "")), "ibkr_id": None, "parent": od.coid, "ticker": od.ticker, "side": ch.get("side", ""),
                           "type": ch.get("type", ""), "level": ch.get("level"), "qty": od.qty, "filled": 0, "avg": None, "status": "PreSubmitted", "why": ch.get("why", "")})
    pos = {tk: {"qty": q, "avg": e, "mark": None, "unrealized": None} for tk, (q, e) in positions.items()}
    return {"at": _t.strftime("%Y-%m-%d %H:%M:%S"), "account": "SIM", "orders": orders, "fills": [], "positions": pos, "values": {"net_liq": None, "cash": None, "unrealized": None, "realized": None}}


class Sim(Broker):
    mode = "sim"

    def __init__(self, costs=None, data=None, unclear="halt", cal=None):
        self.cal = cal or XT.Calendar.xnys()
        self.costs = costs                                        # THE COST MODEL the sim pays (the book's costs block): slipped fills, a commission on every fill; None = the pure model
        self.data = data                                          # () -> the data as it stands (a timeline.Source by the broker's tickers), asked at every settle
        self.unclear = unclear                                    # what an unclear minute does (the book's execution; 'halt' where none can happen)
        self.books = {}                                           # ticker -> matcher.Book
        self.upto = {}                                            # ticker -> the instant its book is carried to
        self.placements = []                                      # [(instant, {ticker: [Order]})], in time order: every set as the trader placed it
        self.applied = {}                                         # ticker -> how many placements its book has taken
        self.rows = {}                                            # (ticker, the matcher's order id) -> the trader's row it came from
        self.filled = set()                                       # client ids filled - the ledger's and this process's
        self.quiet = set()                                        # client ids the ledger already holds as fills after the rebuild's moment: carried, not reported again
        self.held = {}                                            # ticker -> {"entry", "qty"}: the positions as the fills were priced (the costs on them)
        self.by_t = {}                                            # exchange date -> [Fill]

    @classmethod
    def from_ledger(cls, recs, name, capital, costs=None, data=None, unclear="halt", cal=None):
        """A sim broker rebuilt from the book's own records (the broker's memory IS the ledger, in sim): the state the ledger held at
        its last orders record, that record's orders placed at the moment it states, the fills recorded after it carried as they come
        again - so a process that starts fresh in the middle of a session reports nothing twice. A last orders record that does not
        say when it was placed is refused: the sim cannot know from when its orders rest."""
        b = cls(costs=costs, data=data, unclear=unclear, cal=cal)
        k = next((i for i in range(len(recs) - 1, -1, -1) if recs[i]["kind"] == "orders"), None)
        st = L.replay(name, capital, recs if k is None else recs[:k + 1])
        for p in st.positions.values():                           # BY TICKER (2026-10-25): a mix book keeps a lot per sleeve; the broker holds the ticker - the lots summed, the entry volume-weighted
            h = b.held.get(p.ticker)
            q0 = h["qty"] if h else 0
            b.held[p.ticker] = {"entry": (((h["entry"] * q0) if h else 0.0) + p.entry * p.qty) / (q0 + p.qty), "qty": q0 + p.qty}
        if k is None:
            return b
        rec = recs[k]
        if not rec.get("at"):
            raise ValueError("book %s: its last orders record (%s, from %s) does not say when it was placed - the sim rests orders from that moment" % (name, rec["t"], rec.get("from")))
        T = XT.stamped(rec["at"])
        b.filled = {r["coid"] for r in recs[:k] if r["kind"] == "fill" and r.get("coid")}
        b.quiet = {r["coid"] for r in recs[k + 1:] if r["kind"] == "fill" and r.get("coid")}
        for tk, h in b.held.items():
            b.books[tk] = M.Book(pos=float(h["qty"]), avg=float(h["entry"]))
            b.upto[tk] = T
        b.place(rec["t"], [Order(**od) for od in rec["orders"]], rec["at"])
        return b

    # ---- the orders ---------------------------------------------------------------------------------------------------------
    def place(self, t, orders, at):
        """The whole set from the moment `at` (the ledger's stamp): every name's live orders are replaced by its rows here (none for a
        name not here). An order whose client id has already filled is not placed again."""
        T = XT.stamped(at)
        if self.placements and T < self.placements[-1][0]:
            raise ValueError("a placement at %s before the last one at %s - the sim's time only goes forward" % (at, XT.stamp(XT.moment(self.placements[-1][0]))))
        late = [tk for tk, u in self.upto.items() if u > T]
        if late:
            raise ValueError("a placement at %s behind books already carried past it (%s)" % (at, ", ".join(sorted(late))))
        by = {}
        for od in orders:
            by.setdefault(od.ticker, []).append(od)
        self.placements.append((T, by))

    def cancel(self, tickers):
        """Every live order of these names is gone now, and none rests for them in the placements not yet reached."""
        for tk in tickers:
            if tk in self.books:
                bk = self.books[tk].clone()
                bk.orders = []
                self.books[tk] = bk
            for _T, by in self.placements[self.applied.get(tk, 0):]:
                by.pop(tk, None)

    # ---- the fills ----------------------------------------------------------------------------------------------------------
    def _priced(self, side, px, qty):
        """The matcher's fill slipped against the trade, and its commission, when the book pays costs."""
        if self.costs:
            import costs as _costs
            return _costs.fill_price(side, px, self.costs), _costs.fee(qty, self.costs)
        return px, 0.0

    def _names(self):
        out = set(self.books) | set(self.held)
        for _T, by in self.placements:
            out |= set(by)
        return sorted(out)

    def _target(self, tk, t, src):
        """How far name tk's book can be carried on exchange date t: as far as the data reaches on that trading day, never past its end;
        None before any of it has come."""
        if not self.cal.has(t):
            return None
        k = self.cal.index(t)
        end = XT.day_parts(self.cal)[3][k]
        r = src.reach(tk, k, _SESSION_SIZE, end)                       # how far the trading day's candle is seen - the matcher settles a session from the largest record holding it, opened to finer ones only where it must
        if r == C.NEVER:
            return None
        return min(r, end)

    def _carry(self, tk, target, src):
        """Name tk's book carried to `target`, every placement up to it applied at its own moment, in order. Returns the new fills."""
        b = self.books.get(tk) or M.Book()
        t0 = self.upto.get(tk)
        i = self.applied.get(tk, 0)
        out = []
        walk = M.Sessions(src, self.cal)                          # this carry's own walk: the source grows between two carries, so nothing is held across them
        while True:
            nxt = self.placements[i] if i < len(self.placements) and self.placements[i][0] <= target else None
            stop = nxt[0] if nxt is not None else target
            if t0 is not None and stop > t0:
                n0 = len(b.fills)
                b, _assumed = M.advance(b, tk, t0, stop, walk, "auto", self.unclear)
                out += self._report(tk, b.fills[n0:])
                t0 = stop
            if nxt is None:
                break
            b = b.clone()
            b.orders = []                                         # the set placed last is the whole truth
            for od in nxt[1].get(tk, []):
                if od.coid and od.coid in self.filled:
                    continue                                      # filled already: a re-derived row is not placed again
                M.place(b, B.matcher_order(B.to_dict(od)), nxt[0], self.cal)   # what rests at IBKR for the row (books.ibkr_rows), as the matcher's order
                self.rows[(tk, b.seq)] = od
            t0 = nxt[0] if t0 is None or nxt[0] > t0 else t0
            i += 1
        self.books[tk] = b
        if t0 is not None:
            self.upto[tk] = t0
        self.applied[tk] = i
        return out

    def _report(self, tk, fills):
        out = []
        for f in fills:
            row = self.rows.get((tk, f["order"]))
            if row is not None:
                coid = row.coid
            else:                                                 # a child of a row, born live at its parent's fill
                prow = self.rows[(tk, f["parent"])]
                k = next(j for j, c in enumerate(prow.children or []) if c.get("why", "") == f["why"])
                coid = B.child_coid(prow.coid, k, f["why"])
            q = int(round(f["qty"]))
            px, fee = self._priced(f["side"], f["price"], q)
            h = self.held.get(tk)
            if f["side"] == "BUY":
                q0 = h["qty"] if h else 0
                self.held[tk] = {"entry": ((h["entry"] * q0) if h else 0.0) / (q0 + q) + px * q / (q0 + q), "qty": q0 + q}
            else:
                left = (h["qty"] if h else 0) - q
                if left > 0:
                    self.held[tk] = {"entry": h["entry"], "qty": left}
                else:
                    self.held.pop(tk, None)
            self.filled.add(coid)
            if coid in self.quiet:
                continue                                          # the ledger has it already (a rebuild carried past it)
            fill = Fill(t=self.cal.session_of(f["session"])[0], ticker=tk, side=f["side"], price=px, qty=q, why=f["why"], coid=coid, fee=fee, at=XT.stamp(XT.moment(f["t"])))
            self.by_t.setdefault(fill.t, []).append(fill)
            out.append(fill)
        return out

    def settle(self, t):
        """Exchange date t: every name's book carried as far as the data reaches on that day (the data as it stands now). Returns the
        fills new since the last settle."""
        src = self.data()
        out = []
        for tk in self._names():
            target = self._target(tk, t, src)
            if target is None:
                continue
            out += self._carry(tk, target, src)
        return out

    # ---- what the broker says ------------------------------------------------------------------------------------------------
    def fills(self, t):
        return list(self.by_t.get(t, []))

    def positions(self):
        return {tk: (h["qty"], h["entry"]) for tk, h in self.held.items()}

    def resting(self):
        """The trader's rows still resting: a name's rows of a placement its book has not reached yet (the last such), else the rows of
        its live orders (an attached order born from a fill is its parent's, not a row)."""
        out = []
        for tk in self._names():
            i = self.applied.get(tk, 0)
            if i < len(self.placements):
                out += [od for od in self.placements[-1][1].get(tk, []) if not (od.coid and od.coid in self.filled)]
            elif tk in self.books:
                out += [self.rows[(tk, od.id)] for od in self.books[tk].orders if od.parent is None and (tk, od.id) in self.rows]
        return out

    def view(self):
        return view_of(self.positions(), self.resting())

    def quote(self, tickers):
        return {tk: None for tk in tickers}


def _selftest():
    import scratch
    fails = []

    def chk(nm, cond, note=""):
        if not cond:
            fails.append(nm)
        print(("PASS " if cond else "FAIL "), nm, note)

    cal = XT.Calendar.xnys()
    D0, D, D2 = "2026-09-25", "2026-09-28", "2026-09-29"           # a Friday, the Monday after it, the Tuesday

    def m(date, hhmm, o, h, l, c):
        return {"t": XT.et(date, hhmm), "o": o, "h": h, "l": l, "c": c}

    DAY, FINE = XT.size_named(1, "day"), C.FINEST

    def tape(days=None, mins=None, cut=None):
        """() -> the data as it stands: hand-made trading-day candles {(ticker, date): candle} and finest ones {(ticker, date): [rows]},
        cut[tk] limiting a name's finest candles to the first n (the delayed feed) - read again at every settle."""
        days = days if days is not None else {}
        mins = mins if mins is not None else {}
        cut = cut if cut is not None else {}

        def now():
            names = {tk for tk, _d in days} | {tk for tk, _d in mins}
            by = {}
            for tk in names:
                dd = [dict(c, date=d) for (n, d), c in sorted(days.items()) if n == tk]
                mm = [r for (n, _d), rs in sorted(mins.items()) if n == tk for r in rs][:cut.get(tk, 10 ** 6)]
                by[tk] = [(DAY, dd), (FINE, mm)]
            return TL.TapeSource(by)
        return now

    def sim(days=None, mins=None, costs=None, cut=None):
        return Sim(costs=costs, data=tape(days, mins, cut), cal=cal)

    buy = Order(ticker="T", side="BUY", type="MOO", level=None, qty=10, why="turn", coid="b_T_20260925_turn")
    dayD = {"o": 99.0, "h": 101.0, "l": 97.5, "c": 100.0}
    # A. a market-on-open placed at the close fills at the next session's first print
    s = sim(days={("T", D): dayD})
    s.place(D0, [buy], "20260925-16:00:00")
    f = s.settle(D)
    chk("a market-on-open placed at Friday's close fills at Monday's opening print (99.0, 09:30), under its client id; held; nothing rests after",
        [(x.t, x.side, x.qty, x.price, x.coid, x.at) for x in f] == [(D, "BUY", 10, 99.0, "b_T_20260925_turn", "20260928-09:30:00")] and s.positions() == {"T": (10, 99.0)} and s.resting() == [],
        str([(x.t, x.price, x.at) for x in f]))
    # B. THE BACK-DATING: an order placed after an open never fills at it - the 2026-10-02 removal's sales
    out = Order(ticker="T", side="SELL", type="MOO", level=None, qty=10, why="removed", coid="b_T_20260928_removed")
    rows = [m(D, "09:30", 99.0, 99.5, 98.8, 99.2), m(D, "09:31", 99.2, 99.6, 99.0, 99.4), m(D, "09:32", 99.4, 99.5, 98.0, 98.3),
            m(D, "09:33", 98.3, 98.6, 97.5, 98.0), m(D, "09:34", 98.0, 98.4, 97.9, 98.2)]
    s2 = sim(days={("T", D): dayD, ("T", D2): {"o": 102.0, "h": 103.0, "l": 101.0, "c": 102.5}}, mins={("T", D): rows})   # carrying a book into the middle of a session walks its minutes (the matcher's law)
    s2.place(D0, [buy], "20260925-16:00:00")
    s2.place(D, [out], "20260928-11:00:00")                       # a command at 11:00 Monday, before the day's settle
    chk("placed at 11:00 Monday, before any settle: the sale rests (the book has not reached that moment)", s2.resting() == [out])
    fD = s2.settle(D)
    fD2 = s2.settle(D2)
    chk("Monday's settle: the buy fills at 09:30, the sale placed at 11:00 does not fill at Monday's open", [(x.side, x.price) for x in fD] == [("BUY", 99.0)])
    chk("a market-on-open placed at 11:00 Monday (after that open) fills at Tuesday's open 102.0, never at Monday's 99.0",
        [(x.t, x.side, x.price, x.at) for x in fD2] == [(D2, "SELL", 102.0, "20260929-09:30:00")] and s2.positions() == {} and [x.side for x in s2.fills(D)] == ["BUY"], str([(x.t, x.price) for x in fD2]))
    s3 = sim(days={("T", D): dayD})
    s3.place(D0, [buy], "20260925-16:00:00")
    s3.settle(D)
    try:
        s3.place(D0, [out], "20260925-17:00:00")
        chk("a placement behind a book already carried past it is refused", False)
    except ValueError:
        chk("a placement behind a book already carried past it is refused", True)
    # C. THE INTRADAY ROUNDS: the delayed feed's minutes as they come
    cut = {"T": 0}
    days4 = {}
    s4 = sim(days=days4, mins={("T", D): rows}, cut=cut)
    s4.place(D0, [buy], "20260925-16:00:00")
    chk("no minutes yet (the pre-market): the round fills nothing, the set rests", s4.settle(D) == [] and s4.resting() == [buy])
    cut["T"] = 3
    f1 = s4.settle(D)
    reach1 = s4.upto["T"]
    cut["T"] = 5
    f2 = s4.settle(D)
    days4[("T", D)] = dayD
    f3 = s4.settle(D)
    chk("three minutes in: the market-on-open fills on the first minute at its open 99.0, stamped 09:30, the book carried to 09:33 (as far as the data reaches); two minutes later and with the trading day's candle nothing more - nothing fills twice",
        [(x.side, x.price, x.at) for x in f1] == [("BUY", 99.0, "20260928-09:30:00")] and reach1 == XT.et(D, "09:33") and f2 == [] and f3 == [] and len(s4.fills(D)) == 1,
        str(([(x.side, x.price, x.at) for x in f1], XT.wall(reach1), f2, f3)))
    # C2. THE SOURCE GROWN BETWEEN TWO CARRIES IS READ ANEW (2026-12-16, a session is read once by the walk: each carry its own walk): a buy
    # stop at 99.55 rests; the first round's data holds the 09:30 minute alone (high 99.5), the next round's the 09:31 minute that reaches it
    cutS = {"T": 1}
    sS = sim(mins={("T", D): rows}, cut=cutS)
    sS.place(D0, [Order(ticker="T", side="BUY", type="STP", level=99.55, qty=10, why="break", coid="b_T_20260925_break")], "20260925-16:00:00")
    gS1 = sS.settle(D)
    cutS["T"] = 2
    gS2 = sS.settle(D)
    chk("the source grown between two carries is read anew: one minute in, the stop rests (the book carried to 09:31); the next round's 09:31 minute reaches 99.55 and fills it there",
        gS1 == [] and [(x.side, x.price, x.at) for x in gS2] == [("BUY", 99.55, "20260928-09:31:00")], str((gS1, [(x.price, x.at) for x in gS2])))
    # D. A REBUILD MID-SESSION: the ledger replayed from the last orders record, the fill it holds carried, not reported again
    with scratch.block() as td:
        L.append(td, "rb", {"t": D0, "kind": "orders", "from": D0, "at": "20260925-16:00:00", "orders": [B.to_dict(buy)]})
        L.append(td, "rb", {"t": D, "kind": "fill", "ticker": "T", "side": "BUY", "price": 99.0, "qty": 10, "why": "turn", "coid": buy.coid, "fee": 0.0, "at": "20260928-09:30:00"})
        recs = L.read(td, "rb")
        s5 = Sim.from_ledger(recs, "rb", 10000.0, data=tape(mins={("T", D): rows}), cal=cal)
        f5 = s5.settle(D)
        chk("a restart mid-session: rebuilt from the ledger, the walk passes 09:30 again - the buy the ledger holds is carried (held 10 @ 99), not reported again",
            f5 == [] and s5.positions() == {"T": (10, 99.0)}, str((f5, s5.positions())))
        s5.place(D, [buy], "20260928-11:00:00")
        chk("a command re-sending the filled row (the same client id) after the fill: not placed again - nothing rests, nothing fills", s5.resting() == [] and s5.settle(D) == [])
        L.append(td, "nx", {"t": D0, "kind": "orders", "from": D0, "orders": [B.to_dict(buy)]})
        try:
            Sim.from_ledger(L.read(td, "nx"), "nx", 10000.0, cal=cal)
            chk("a last orders record that does not say when it was placed is refused", False)
        except ValueError:
            chk("a last orders record that does not say when it was placed is refused", True)
    # E. A COMMAND BEFORE THE OPEN: the smaller set replaces the first; it fills under its own id
    small = Order(ticker="T", side="BUY", type="MOO", level=None, qty=3, why="turn", coid="b_T_20260925a2_turn")
    s6 = sim(days={("T", D): dayD})
    s6.place(D0, [buy], "20260925-16:00:00")
    s6.place(D0, [small], "20260928-05:00:00")
    f6 = s6.settle(D)
    chk("revised overnight (05:00 Monday, before the open): the smaller market-on-open fills at the open for 3 under its new id, the first never",
        [(x.qty, x.price, x.coid) for x in f6] == [(3, 99.0, "b_T_20260925a2_turn")], str([(x.qty, x.coid) for x in f6]))
    # F. A RESIZE: a market-on-open for its own quantity, adding to the position at the weighted entry
    with scratch.block() as td:
        L.append(td, "rz", {"t": D0, "kind": "fill", "ticker": "Z", "side": "BUY", "price": 50.0, "qty": 100, "why": "turn", "coid": "rz_Z_x", "fee": 0.0, "at": "20260925-09:30:00"})
        rz = Order(ticker="Z", side="BUY", type="MOO", level=None, qty=40, why="resize", coid="rz_Z_20260925_resize")
        L.append(td, "rz", {"t": D0, "kind": "orders", "from": D0, "at": "20260925-16:00:00", "orders": [B.to_dict(rz)]})
        s7 = Sim.from_ledger(L.read(td, "rz"), "rz", 10000.0, data=tape(days={("Z", D): {"o": 52.0, "h": 53.0, "l": 51.0, "c": 52.5}}), cal=cal)
        f7 = s7.settle(D)
        chk("a resize buy fills at the open for its own quantity and adds to the position at the weighted entry",
            [(x.side, x.qty, x.price, x.why) for x in f7] == [("BUY", 40, 52.0, "resize")] and s7.positions()["Z"][0] == 140 and abs(s7.positions()["Z"][1] - (50.0 * 100 + 52.0 * 40) / 140) < 1e-9,
            str(s7.positions()))
    # G. THE BOOK'S COSTS on a fill
    s8 = sim(days={("T", D): dayD}, costs={"per_share": 0.005, "min": 1.0, "slip": 0.0})
    s8.place(D0, [buy], "20260925-16:00:00")
    chk("the book's costs ride on the fill: the minimum commission $1.00 on 10 shares", [round(x.fee, 2) for x in s8.settle(D)] == [1.0])
    # H. A RESTING STOP, by the matcher's law: a level reached inside the day needs the day's minutes
    stp = Order(ticker="T", side="SELL", type="STP", level=97.0, qty=10, why="stop", coid="b_T_20260925_stop")
    with scratch.block() as td:
        L.append(td, "st", {"t": D0, "kind": "fill", "ticker": "T", "side": "BUY", "price": 100.0, "qty": 10, "why": "turn", "coid": "st_T_x", "fee": 0.0, "at": "20260925-09:30:00"})
        L.append(td, "st", {"t": D0, "kind": "orders", "from": D0, "at": "20260925-16:00:00", "orders": [B.to_dict(stp)]})
        low = {"o": 99.0, "h": 100.0, "l": 96.5, "c": 98.0}
        s9 = Sim.from_ledger(L.read(td, "st"), "st", 10000.0, data=tape(days={("T", D): low}), cal=cal)
        try:
            s9.settle(D)
            chk("a stop reached inside the day with no minutes for it: the run stops (matcher.Halt), never a guessed price", False)
        except M.Halt:
            chk("a stop reached inside the day with no minutes for it: the run stops (matcher.Halt), never a guessed price", True)
        rowsS = [m(D, "09:30", 99.0, 99.4, 98.9, 99.1), m(D, "09:31", 98.0, 98.2, 96.9, 97.2), m(D, "09:32", 97.2, 98.0, 96.5, 98.0)]
        s10 = Sim.from_ledger(L.read(td, "st"), "st", 10000.0, data=tape(days={("T", D): low}, mins={("T", D): rowsS}), cal=cal)
        f10 = s10.settle(D)
        chk("with its minutes: the stop fills at its level 97.0 in the 09:31 minute that reached it", [(x.side, x.price, x.at) for x in f10] == [("SELL", 97.0, "20260928-09:31:00")] and s10.positions() == {},
            str([(x.price, x.at) for x in f10]))
        rowsG = [m(D, "09:30", 99.0, 99.4, 98.9, 99.1), m(D, "09:31", 96.8, 97.5, 96.5, 97.2), m(D, "09:32", 97.2, 98.0, 96.5, 98.0)]
        s11 = Sim.from_ledger(L.read(td, "st"), "st", 10000.0, data=tape(days={("T", D): low}, mins={("T", D): rowsG}), cal=cal)
        chk("a minute that opens through the stop fills it at that minute's open 96.8", [(x.price, x.at) for x in s11.settle(D)] == [(96.8, "20260928-09:31:00")])
    # I. view, cancel
    s12 = sim(days={})
    s12.place(D0, [buy, Order(ticker="U", side="BUY", type="MOO", level=None, qty=5, why="turn", coid="b_U_20260925_turn")], "20260925-16:00:00")
    v = s12.view()
    chk("view(): the resting rows PreSubmitted under their client ids, no executions, no account values",
        sorted(o["coid"] for o in v["orders"]) == ["b_T_20260925_turn", "b_U_20260925_turn"] and all(o["status"] == "PreSubmitted" for o in v["orders"]) and v["fills"] == [] and v["values"]["cash"] is None)
    s12.cancel(["U"])
    chk("cancel empties a name", [o.ticker for o in s12.resting()] == ["T"])
    try:
        s12.place(D0, [buy], "20260925-15:00:00")
        chk("time only goes forward: a placement before the last one is refused", False)
    except ValueError:
        chk("time only goes forward: a placement before the last one is refused", True)
    print("sim selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
