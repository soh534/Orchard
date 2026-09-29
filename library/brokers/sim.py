# -*- coding: utf-8 -*-
"""THE SIM BROKER (mode "sim"): fills the resting orders by the model's own rule (readers.fill_orders), so the paper book inside
Orchard and the backtest are one machine - the rig replays a tape through place / settle and gets the family's boxes. It holds
what a broker holds: the resting set per ticker, the positions, the fills by date. Nothing here reads a file or a clock; the
trader hands it the bars.

THE FINEST BARS (2026-09-29: the mirror of a paper book fills as the session goes, from Polygon's 15-minute-delayed
minutes): the model is one rule over a sequence of bars. Given a day's minutes (minutes_of), a resting stop fills on the first
minute whose range reaches its level - at the level, or at that minute's open when it opened through - a market-on-open order at
the first minute's open, and a position entered on a minute is guarded from then on by its entry's children (the trail's level
from the entry, the swing's own exit), judged inside the entry minute by its low when the fill was the open and by its close when
it was the level, exactly the daily rule's reading of the one bar it has. Given only the daily bar, the daily rule stands - the
backtest's model, the mirror's own history. The intraday settle (final=False) walks the minutes since the day's cursor and leaves
the day's set resting; the day's settle (final=True) walks to the end and consumes the set. A restart mid-session resumes from
the last fill recorded today (from_ledger's fills_today): the walk is deterministic, so nothing fills twice."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from brokers.base import Broker
from books import Fill, Order

SESSION_FIRST = "09:35:00"                                        # a day's minutes are complete when they begin by here and end past SESSION_LAST (ET)
SESSION_LAST = "15:55:00"


class Sim(Broker):
    mode = "sim"

    def __init__(self, costs=None, minutes_of=None):
        self.rest = {}                                            # ticker -> [Order] resting for the next bar
        self.held = {}                                            # ticker -> {"entry": px, "qty": n}
        self.by_t = {}                                            # exchange date -> [Fill]
        self.seq = 0
        self.costs = costs                                        # THE COST MODEL the sim pays (2026-09-26, the book's costs block): slipped fills, a commission on every fill; None = the pure model
        self.minutes_of = minutes_of                              # (ticker, date) -> that date's RTH minute rows, each {at, o, h, l, c} with `at` the exchange-time stamp (YYYYMMDD-HH:MM:SS); None = the daily bar only
        self.done_t = None                                        # the date the cursors below belong to
        self.done_at = {}                                         # ticker -> the stamp of the last minute walked on done_t
        self.done = set()                                         # DONE FOR THE DAY (2026-09-30): the names whose position LEFT on done_t - nothing more fills for them until the next set
        self.guard = {}                                           # ticker -> the entry's children (dicts) guarding a position entered AT THE OPEN of done_t (the day gapped through the level: the whole day came after the fill)
        self.judge = {}                                           # ticker -> the entry's children of a position entered AT ITS LEVEL during done_t: no stop that day, the day's close judges them at the day's settle

    @classmethod
    def from_ledger(cls, state, last_orders, costs=None, minutes_of=None, fills_today=None, t=None):
        """A sim broker rebuilt from the book's own records - the positions the ledger replays and the resting set of the last
        orders record - so a process that starts fresh each night holds exactly what the last cycle placed (the broker's memory
        IS the ledger, in sim). With today's fills (fills_today, records of date t): the walk resumes after the last of them, and
        a position a buy opened today is guarded by that order's children."""
        b = cls(costs=costs, minutes_of=minutes_of)
        for tk, p in state.positions.items():
            b.held[tk] = {"entry": p.entry, "qty": p.qty}
        for od in last_orders or []:
            b.rest.setdefault(od["ticker"], []).append(Order(**od))
        b.done_t = t
        for f in fills_today or []:
            tk = f["ticker"]; at = str(f.get("at") or "")
            if at and at > b.done_at.get(tk, ""):
                b.done_at[tk] = at
            if f.get("side") == "SELL":
                b.done.add(tk)                                    # its position left today: done for the day (a rebuild must not rest its buy again, 2026-09-30)
            if f.get("side") == "BUY" and tk in b.held:
                od = next((o for o in b.rest.get(tk, []) if o.side == "BUY" and o.coid and o.coid == f.get("coid")), None)
                if od is not None:
                    (b.guard if at.endswith("-09:30:00") else b.judge)[tk] = [dict(c) for c in (od.children or [])]   # at the day's first minute = at the open: guarded; later = at the level: judged at the close
        return b

    def place(self, t, orders):
        by = {}
        for od in orders:
            by.setdefault(od.ticker, []).append(od)
        for tk in set(by) | set(self.rest):
            self.rest[tk] = by.get(tk, [])
        self.rest = {tk: v for tk, v in self.rest.items() if v}
        self.done_t = None; self.done_at = {}; self.guard = {}; self.judge = {}; self.done = set()   # a new set for a new bar: the cursors belong to the day that ended

    def revise(self, orders):
        """THE SET CHANGED MID-DAY (2026-09-29, a command between cycles - a capital move, a pause, a resume): these are the resting
        orders from now on; the day's cursors and the guard or judgement of a position entered today stay as they are (place() is
        a new bar's set and starts the day over). A name filled today keeps its rows as placed, so nothing fills twice."""
        by = {}
        for od in orders:
            by.setdefault(od.ticker, []).append(od)
        self.rest = {tk: v for tk, v in by.items() if v}

    # ---- the fills ---------------------------------------------------------------------------------------------------------
    def _priced(self, side, px, qty):
        """The model's fill slipped against the trade and its commission, when the book pays costs."""
        if self.costs:
            import costs as _costs
            return _costs.fill_price(side, px, self.costs), _costs.fee(qty, self.costs)
        return px, 0.0

    def settle(self, t, bar_of, final=True):
        """Exchange date t: every ticker with resting orders (or a position) is filled - by the day's minutes when minutes_of gives
        them (the walk from the day's cursor), else by the daily bar's rule (bar_of). The quantities are the orders' own (a
        sell's = the position's). final=False is the intraday round: the set stays for the minutes still to come; final is the
        cycle: the day's minutes must be complete to be the judge (a day whose minutes stop short and holds no fill yet falls
        to the daily bar), and the set is consumed."""
        import readers as _rd
        if self.done_t != t:
            self.done_t = t; self.done_at = {}; self.guard = {}; self.judge = {}; self.done = set()
        out = []
        for tk in sorted(set(self.rest) | set(self.held)):
            rows = self.minutes_of(tk, t) if self.minutes_of else None
            if rows and not final:
                out += self._walk(tk, t, rows, final=False)
                continue
            if rows and final:
                whole = rows[0]["at"][-8:] <= SESSION_FIRST and rows[-1]["at"][-8:] >= SESSION_LAST
                if whole or self.done_at.get(tk):
                    out += self._walk(tk, t, rows, final=True)
                    continue
            if not final:
                continue                                          # no minutes yet for the day: nothing to judge until the day's bar
            bar = bar_of(tk)
            if bar is None:
                continue
            ords = self.rest.get(tk, [])
            held = self.held.get(tk)
            for od in [o for o in ords if o.why == "resize"]:     # A RESIZE (the capital command): fills at the open for its own quantity, adding to or taking from the position
                px = float(bar["o"]) if bar.get("o") is not None else float(bar["c"])
                px, fee = self._priced(od.side, px, od.qty)
                self.seq += 1
                if od.side == "BUY":
                    held = {"entry": ((held["entry"] * held["qty"] + px * od.qty) / (held["qty"] + od.qty)) if held else px, "qty": (held["qty"] if held else 0) + od.qty}
                else:
                    held = {"entry": held["entry"], "qty": held["qty"] - od.qty} if held and held["qty"] > od.qty else None
                out.append(Fill(t=t, ticker=tk, side=od.side, price=px, qty=od.qty, why="resize", coid=od.coid or ("sim-%d" % self.seq), fee=fee))
            ords = [o for o in ords if o.why != "resize"]
            if held is None and not ords:
                self.held.pop(tk, None); self.rest.pop(tk, None); continue
            raw = [self._plain(od) for od in ords]
            fills, held_after = _rd.fill_orders(raw, bar, {"entry": held["entry"]} if held else None)
            qty_buy = next((od.qty for od in ords if od.side == "BUY"), 0)
            for side, px, why in fills:
                self.seq += 1
                q = held["qty"] if (side == "SELL" and held) else qty_buy
                px, fee = self._priced(side, px, q)               # the model's fill slipped against the trade, the commission on the fill
                if side == "BUY":
                    held = {"entry": px, "qty": q}
                else:
                    held = None
                out.append(Fill(t=t, ticker=tk, side=side, price=px, qty=q, why=why, coid="sim-%d" % self.seq, fee=fee))
            if held_after is None:
                self.held.pop(tk, None)
            else:
                self.held[tk] = held if held else {"entry": held_after["entry"], "qty": qty_buy}
            self.rest.pop(tk, None)                               # a day's set is consumed; the trader places the next
        if final:
            self.by_t[t] = self.by_t.get(t, []) + out
        else:
            self.by_t.setdefault(t, []).extend(out)
        return out

    def _exits(self, tk, ords, held):
        """The sells guarding a held name: the resting SELL orders, or - for a position entered today - its entry's children priced
        from the entry."""
        if tk in self.guard:
            out = []
            for ch in self.guard[tk]:
                if ch.get("type") in ("TRAIL", "STP") and ch.get("pct") is not None:
                    lvl = held["entry"] * (1 - float(ch["pct"]))
                    if ch.get("floor") is not None:
                        lvl = max(lvl, float(ch["floor"]))
                    out.append({"type": "STP", "level": lvl, "why": ch.get("why", "trail")})
                elif ch.get("type") == "STP" and ch.get("level") is not None:
                    out.append({"type": "STP", "level": float(ch["level"]), "why": ch.get("why", "turn-exit")})
            return out
        return [{"type": od.type, "level": od.level, "why": od.why} for od in ords if od.side == "SELL"]

    def _walk(self, tk, t, rows, final):
        """The minutes of date t for one name, from the day's cursor: one fill per name at most on each side, in the order the
        minutes give it. Returns the new fills; moves the cursor; on a final walk the day's set is consumed."""
        cur = self.done_at.get(tk, "")
        new = [r for r in rows if r["at"] > cur]
        ords = self.rest.get(tk, [])
        held = self.held.get(tk)
        out = []
        first = not cur                                           # the first walk of the day: the open is this walk's first minute
        for i, r in enumerate(new):
            o = float(r["o"]) if r.get("o") is not None else float(r["c"]); h = float(r["h"]) if r.get("h") is not None else o
            l = float(r["l"]) if r.get("l") is not None else o; c = float(r["c"])
            at_open_of_day = first and i == 0
            if at_open_of_day:
                for od in [x for x in ords if x.why == "resize"]:  # a resize at the day's open, for its own quantity
                    px, fee = self._priced(od.side, o, od.qty); self.seq += 1
                    if od.side == "BUY":
                        held = {"entry": ((held["entry"] * held["qty"] + px * od.qty) / (held["qty"] + od.qty)) if held else px, "qty": (held["qty"] if held else 0) + od.qty}
                    else:
                        held = {"entry": held["entry"], "qty": held["qty"] - od.qty} if held and held["qty"] > od.qty else None
                    out.append(Fill(t=t, ticker=tk, side=od.side, price=px, qty=od.qty, why="resize", coid=od.coid or ("sim-%d" % self.seq), fee=fee, at=r["at"]))
                ords = [x for x in ords if x.why != "resize"]
            if held is not None:
                cands = []
                for ex in self._exits(tk, ords, held):
                    if ex["type"] == "MOO":
                        if at_open_of_day:
                            cands.append((o, ex["why"]))
                    elif ex.get("level") is not None:
                        if o <= ex["level"]:
                            cands.append((o, ex["why"]))
                        elif l <= ex["level"]:
                            cands.append((ex["level"], ex["why"]))
                if cands:
                    px = max(x[0] for x in cands)                 # of several exits the one reached first (the higher, on the way down); the swing's own exit at a tie
                    why = next((x[1] for x in cands if x[0] == px and x[1] == "turn-exit"), next(x[1] for x in cands if x[0] == px))
                    q = held["qty"]; px, fee = self._priced("SELL", px, q); self.seq += 1
                    out.append(Fill(t=t, ticker=tk, side="SELL", price=px, qty=q, why=why, coid="sim-%d" % self.seq, fee=fee, at=r["at"]))
                    held = None; self.guard.pop(tk, None); ords = []; self.done.add(tk)
                    cur = r["at"]
                    break                                         # nothing else fills today for this name: the next set comes at the close
            else:
                if tk in self.done:
                    cur = r["at"]; continue                       # DONE FOR THE DAY: its position left earlier today - no entry until the next set (a rebuild or a revise rested the buy again, 2026-09-30)
                for od in ords:
                    if od.side != "BUY" or od.type not in ("STP", "MOO") or (od.type == "STP" and od.level is None):
                        continue
                    if od.type == "MOO":                          # A MARKET-ON-OPEN BUY (2026-09-30, the paper variant): the day's first minute, at its open - an open fill, the children guard it from then
                        if not at_open_of_day:
                            continue
                        pe = o
                    else:
                        pe = o if o >= od.level else (od.level if h >= od.level else None)
                    if pe is None:
                        continue
                    at_open = abs(pe - o) < 1e-12
                    q = od.qty; px, fee = self._priced("BUY", pe, q); self.seq += 1
                    out.append(Fill(t=t, ticker=tk, side="BUY", price=px, qty=q, why=od.why, coid=od.coid or ("sim-%d" % self.seq), fee=fee, at=r["at"]))
                    held = {"entry": px, "qty": q}
                    if at_open and at_open_of_day:                   # THE STUDY'S ENTRY DAY (2026-09-29): bought at the open - the whole day came after the fill, the children guard it from now (the entry minute judged by its low)
                        self.guard[tk] = [dict(ch) for ch in (od.children or [])]
                        ec = []
                        for ex in self._exits(tk, [], held):
                            if ex.get("level") is not None and l <= ex["level"]:
                                ec.append((ex["level"], ex["why"]))
                        if ec:
                            px2 = max(x[0] for x in ec); why2 = next(x[1] for x in ec if x[0] == px2)
                            px2, fee2 = self._priced("SELL", px2, q); self.seq += 1
                            out.append(Fill(t=t, ticker=tk, side="SELL", price=px2, qty=q, why=why2, coid="sim-%d" % self.seq, fee=fee2, at=r["at"]))
                            held = None; self.guard.pop(tk, None); self.done.add(tk)
                    else:                                             # bought at its level during the day - no stop that day; the day's close judges the children at the day's settle
                        self.judge[tk] = [dict(ch) for ch in (od.children or [])]
                    ords = []
                    break
                if held is None and not ords:
                    cur = r["at"]
                    break
            cur = r["at"]
        if new:
            self.done_at[tk] = cur
        if final and held is not None and tk in self.judge and rows:   # THE CLOSE JUDGES a position bought at its level today (the study's reading of the one bar): under a child's level at the close = out at that level
            c_day = float(rows[-1]["c"]); ec = []
            for ch in self.judge[tk]:
                lvl = None
                if ch.get("type") in ("TRAIL", "STP") and ch.get("pct") is not None:
                    lvl = held["entry"] * (1 - float(ch["pct"]))
                    if ch.get("floor") is not None:
                        lvl = max(lvl, float(ch["floor"]))
                elif ch.get("type") == "STP" and ch.get("level") is not None:
                    lvl = float(ch["level"])
                if lvl is not None and c_day <= lvl:
                    ec.append((lvl, ch.get("why", "trail")))
            if ec:
                px2 = max(x[0] for x in ec); why2 = next(x[1] for x in ec if x[0] == px2)
                q = held["qty"]; px2, fee2 = self._priced("SELL", px2, q); self.seq += 1
                out.append(Fill(t=t, ticker=tk, side="SELL", price=px2, qty=q, why=why2, coid="sim-%d" % self.seq, fee=fee2, at=rows[-1]["at"]))
                held = None; self.done.add(tk)
        if held is None:
            self.held.pop(tk, None)
        else:
            self.held[tk] = held
        if final:
            self.rest.pop(tk, None); self.guard.pop(tk, None); self.judge.pop(tk, None)   # a day's set is consumed; the trader places the next
        else:
            self.rest[tk] = ords if held is None else [x for x in self.rest.get(tk, []) if x.side == "SELL" or x.coid in {f.coid for f in out}]
            if not self.rest.get(tk):
                self.rest.pop(tk, None)
        return out

    @staticmethod
    def _plain(od):
        return {"side": od.side, "type": od.type, "level": od.level, "pct": od.pct, "floor": od.floor, "why": od.why,
                "children": [dict(c) for c in (od.children or [])]}

    def fills(self, t):
        return list(self.by_t.get(t, []))

    def positions(self):
        return {tk: (h["qty"], h["entry"]) for tk, h in self.held.items()}

    def resting(self):
        return [od for v in self.rest.values() for od in v]

    def cancel(self, tickers):
        for tk in tickers:
            self.rest.pop(tk, None)

    def view(self):
        """THE BROKER'S WORD AS THE SIM KNOWS IT (2026-09-26: the verify instance's stand-in for IBKR): every resting order and its children
        PreSubmitted under the same client ids the IBKR adapter would use, no executions today, the positions at their entry (the sim
        has no quote: mark None), no account values."""
        import time as _t
        orders = []
        for tk, ords in self.rest.items():
            for od in ords:
                orders.append({"coid": od.coid, "ibkr_id": None, "parent": None, "ticker": tk, "side": od.side, "type": od.type, "level": od.level, "qty": od.qty, "filled": 0, "avg": None, "status": "PreSubmitted", "why": od.why})
                for k, ch in enumerate(od.children or []):
                    orders.append({"coid": "%s_c%d_%s" % (od.coid, k, str(ch.get("why", "")).replace("-", "")), "ibkr_id": None, "parent": od.coid, "ticker": tk, "side": ch.get("side", ""), "type": ch.get("type", ""),
                                   "level": ch.get("level"), "qty": od.qty, "filled": 0, "avg": None, "status": "PreSubmitted", "why": ch.get("why", "")})
        pos = {tk: {"qty": h["qty"], "avg": h["entry"], "mark": None, "unrealized": None} for tk, h in self.held.items()}
        return {"at": _t.strftime("%Y-%m-%d %H:%M:%S"), "account": "SIM", "orders": orders, "fills": [], "positions": pos, "values": {"net_liq": None, "cash": None, "unrealized": None, "realized": None}}

    def quote(self, tickers):
        return {tk: None for tk in tickers}


def _selftest():
    import math, random
    import readers as _rd
    ok = True
    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    rg = random.Random(11); px = 50.0; tape = []
    for i in range(300):
        o = px * (1 + rg.gauss(0, 0.007)); c = o * (1 + 0.01 * math.sin(i / 7.0) + rg.gauss(0, 0.013))
        tape.append({"date": "d%03d" % i, "o": o, "h": max(o, c) * (1 + abs(rg.gauss(0, 0.005))), "l": min(o, c) * (1 - abs(rg.gauss(0, 0.005))), "c": c}); px = c
    name, ps = "swturnwigtrailwigre", [2, 0.5]
    sim = Sim(); trades = []; opened = None
    for i in range(40, len(tape) - 1):
        raw = _rd.orders_after(name, ps, tape[:i + 1])
        ords = [Order(ticker="T", side=od["side"], type=od["type"], level=od["level"], qty=(sim.held.get("T", {}).get("qty", 0) if od["side"] == "SELL" else 10), why=od["why"], pct=od.get("pct"), floor=od.get("floor"), children=od.get("children") or []) for od in raw]
        sim.place(tape[i]["date"], ords)
        for f in sim.settle(tape[i + 1]["date"], lambda tk: tape[i + 1]):
            if f.side == "BUY":
                opened = (i + 1, f.price, f.qty)
            else:
                trades.append((opened[0], i + 1, round(opened[1], 6), round(f.price, 6), f.qty)); opened = None
    want = [(x["a"], x["b"], round(x["p0"], 6), round(x["p1"], 6), 10) for x in _rd.family(name, ps, tape, entry_day=_rd.EXECUTABLE)["rects"] if x["why"] != "open" and x["a"] > 40]   # the family under the one reading the orders follow (2026-09-30)
    chk("the sim broker replayed over a 300-bar tape gives the family's boxes exactly, 10 shares a trade (%d trades)" % len(want), trades == want and len(want) >= 5,
        "first difference " + str(next(((a, b) for a, b in zip(trades, want) if a != b), None)))
    chk("positions and resting read back what was placed and filled; cancel empties a name",
        (sim.positions() == {} or all(v[0] == 10 for v in sim.positions().values())) and isinstance(sim.resting(), list) and (sim.cancel(["T"]) or sim.resting() == []))
    v = Sim.from_ledger(type("S", (), {"positions": {"SPHB": type("P", (), {"entry": 152.52, "qty": 657})()}})(), [{"ticker": "SPHB", "side": "SELL", "type": "TRAIL", "level": 152.24, "qty": 657, "why": "trail", "pct": 0.0094, "floor": None, "children": [], "coid": "b_SPHB_20260925_trail"}]).view()
    chk("view(): the resting set PreSubmitted under its client ids, the position at its entry with no mark, no account values",
        [(o["coid"], o["status"]) for o in v["orders"]] == [("b_SPHB_20260925_trail", "PreSubmitted")] and v["positions"] == {"SPHB": {"qty": 657, "avg": 152.52, "mark": None, "unrealized": None}} and v["values"]["net_liq"] is None)
    sr = Sim(); sr.held["Z"] = {"entry": 50.0, "qty": 100}
    sr.place("d1", [Order("Z", "BUY", "MOO", None, 40, "resize", coid="b_Z_d1_resize")])
    f = sr.settle("d1", lambda tk: {"date": "d1", "o": 52.0, "h": 53.0, "l": 51.0, "c": 52.5})
    chk("a resize buy fills at the open for its own quantity and adds to the position at the weighted entry", [(x.side, x.qty, x.price, x.why) for x in f] == [("BUY", 40, 52.0, "resize")] and sr.held["Z"] == {"entry": (50.0 * 100 + 52.0 * 40) / 140, "qty": 140}, (f, sr.held))
    sr.place("d2", [Order("Z", "SELL", "MOO", None, 60, "resize", coid="b_Z_d2_resize")])
    f2 = sr.settle("d2", lambda tk: {"date": "d2", "o": 55.0, "h": 56.0, "l": 54.0, "c": 55.5})
    chk("a resize sell takes part of the position at the open", [(x.side, x.qty, x.price) for x in f2] == [("SELL", 60, 55.0)] and sr.held["Z"]["qty"] == 80, (f2, sr.held))

    # THE FINEST BARS (2026-09-29): a day of minutes
    D = "2026-09-28"
    def m(hhmm, o, h, l, c):
        return {"at": "20260928-%s:00" % hhmm, "o": o, "h": h, "l": l, "c": c}
    day = [m("09:30", 99.0, 99.5, 98.8, 99.2), m("09:31", 99.3, 100.4, 99.1, 100.2), m("09:32", 100.1, 100.6, 99.8, 100.3), m("09:33", 100.2, 100.3, 97.5, 97.9),
           m("09:34", 97.8, 98.9, 97.6, 98.7)] + [m("%02d:%02d" % (10 + k // 60, k % 60), 98.5, 98.9, 98.2, 98.6) for k in range(0, 355)]
    have = {"T": day}
    entry = Order("T", "BUY", "STP", 100.0, 10, "turn", coid="b_T_20260925_turn", children=[{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}, {"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "turn-exit", "qty": 10}])
    s1 = Sim(minutes_of=lambda tk, t: have.get(tk, [])[:3])       # the intraday round, three minutes in
    s1.place("2026-09-25", [entry])
    f1 = s1.settle(D, lambda tk: None, final=False)
    chk("intraday, three minutes in: the buy stop fills on the minute whose high reaches its level, at the level, stamped with that minute; the position is held; the set rests on",
        [(x.side, x.price, x.qty, x.why, x.at) for x in f1] == [("BUY", 100.0, 10, "turn", "20260928-09:31:00")] and s1.positions() == {"T": (10, 100.0)} and s1.resting() != [], str([(x.side, x.price, x.at) for x in f1]))
    s1.minutes_of = lambda tk, t: have.get(tk, [])[:5]
    f2 = s1.settle(D, lambda tk: None, final=False)
    chk("two minutes later: 09:33 dips under the trail's level from the entry (98.00) but the buy was at its level, not the open - no stop is live that day (the study's rule): still held, nothing fills",
        f2 == [] and s1.positions() == {"T": (10, 100.0)}, str([(x.side, x.price, x.at) for x in f2]))
    s1.minutes_of = lambda tk, t: have.get(tk, [])
    f3 = s1.settle(D, lambda tk: {"date": D, "o": 99.0, "h": 100.6, "l": 97.5, "c": 98.6})
    chk("the day's settle: the close (98.6) judges the children - above the trail's 98, so held; the set consumed; the day's one fill is the buy", f3 == [] and s1.resting() == [] and s1.positions() == {"T": (10, 100.0)} and [(x.side, x.price) for x in s1.fills(D)] == [("BUY", 100.0)], str(f3))
    lowday = have["T"][:5] + [m("%02d:%02d" % (10 + k // 60, k % 60), 98.5, 98.9, 97.2, 97.4) for k in range(0, 355)]   # the same entry, a day that closes under the trail
    s1b = Sim(minutes_of=lambda tk, t: lowday); s1b.place("2026-09-25", [entry])
    s1b.settle(D, lambda tk: None, final=False)
    f3b = s1b.settle(D, lambda tk: {"date": D, "o": 99.0, "h": 100.6, "l": 97.2, "c": 97.4})
    chk("a day that closes under the trail's level: the close judges - out at the level, stamped at the day's last minute (the study's same-day exit)", [(x.side, x.price, x.why, x.at) for x in f3b] == [("SELL", 98.0, "trail", lowday[-1]["at"])] and s1b.positions() == {}, str([(x.side, x.price, x.at) for x in f3b]))
    st = type("S", (), {"positions": {"T": type("P", (), {"entry": 100.0, "qty": 10})()}})()
    s2 = Sim.from_ledger(st, [{"ticker": "T", "side": "BUY", "type": "STP", "level": 100.0, "qty": 10, "why": "turn", "pct": None, "floor": None, "coid": "b_T_20260925_turn", "children": entry.children}],
                         minutes_of=lambda tk, t: have.get(tk, []), fills_today=[{"ticker": "T", "side": "BUY", "coid": "b_T_20260925_turn", "at": "20260928-09:31:00"}], t=D)
    f4 = s2.settle(D, lambda tk: None, final=False)
    chk("a restart mid-session: rebuilt from the ledger (held 10 @ 100, bought today at its level under the resting buy) the walk resumes after 09:31 with no stop live - the close will judge; nothing fills",
        f4 == [] and s2.positions() == {"T": (10, 100.0)} and "T" in s2.judge, str([(x.side, x.price, x.at) for x in f4]))
    s3 = Sim(minutes_of=lambda tk, t: [m("09:30", 101.0, 101.5, 96.0, 101.2)]); s3.place("2026-09-25", [entry])
    f5 = s3.settle(D, lambda tk: None, final=False)
    chk("the day opens through the level: bought at the open, the whole day came after it - the children guard from the first minute, judged by its low: the trail (98.98) sold on the same minute (the study's same-day exit at the open)",
        [(x.side, round(x.price, 2), x.why) for x in f5] == [("BUY", 101.0, "turn"), ("SELL", 98.98, "trail")], str([(x.side, x.price, x.why) for x in f5]))
    s4 = Sim(minutes_of=lambda tk, t: [m("09:30", 99.0, 99.8, 94.0, 94.5)]); s4.held["T"] = {"entry": 100.0, "qty": 10}
    s4.place("2026-09-25", [Order("T", "SELL", "TRAIL", 98.0, 10, "trail", pct=0.02), Order("T", "SELL", "STP", 95.0, 10, "turn-exit")])
    f6 = s4.settle(D, lambda tk: None, final=False)
    chk("two exits reached on one minute: the higher fills (reached first on the way down), at its level", [(x.side, x.price, x.why) for x in f6] == [("SELL", 98.0, "trail")], str([(x.side, x.price, x.why) for x in f6]))
    s5 = Sim(minutes_of=lambda tk, t: day[:2]); s5.held["T"] = {"entry": 100.0, "qty": 10}
    s5.place("2026-09-25", [Order("T", "SELL", "MOO", None, 10, "swing-end")])
    f7 = s5.settle(D, lambda tk: None, final=False)
    chk("a market-on-open exit fills at the first minute's open", [(x.side, x.price, x.why, x.at) for x in f7] == [("SELL", 99.0, "swing-end", "20260928-09:30:00")], str([(x.side, x.price, x.at) for x in f7]))
    s6 = Sim(minutes_of=lambda tk, t: day[:60]); s6.place("2026-09-25", [entry])   # minutes that stop at 10:55: not the whole day
    f8 = s6.settle(D, lambda tk: {"date": D, "o": 99.0, "h": 100.6, "l": 97.5, "c": 98.6})
    chk("the day's settle with minutes that stop short and no fill yet: the daily bar's rule judges the day (the backtest's model) - the buy at the level, and its children judged by the close (98.6 is above the trail's 98): held, where the minutes sold on 09:33", [(x.side, x.price, x.why) for x in f8] == [("BUY", 100.0, "turn")] and s6.positions() == {"T": (10, 100.0)}, str([(x.side, x.price, x.why) for x in f8]))
    s7 = Sim(minutes_of=lambda tk, t: []); s7.place("2026-09-25", [entry])
    f9 = s7.settle(D, lambda tk: None, final=False)
    chk("no minutes yet (pre-market): the intraday round fills nothing and keeps the set", f9 == [] and s7.resting() != [])
    sc = Sim(costs={"per_share": 0.005, "min": 1.0, "slip": 0.0}, minutes_of=lambda tk, t: day[:5]); sc.place("2026-09-25", [entry])
    fc = sc.settle(D, lambda tk: None, final=False)
    chk("the book's costs ride on minute fills too: the commission on the buy (the exit waits for the close under the study's entry-day rule)", [round(x.fee, 2) for x in fc] == [1.0], str([x.fee for x in fc]))
    # THE SET CHANGED MID-DAY (2026-09-29): revise keeps the day's cursor and today's entry
    s8 = Sim(minutes_of=lambda tk, t: have.get(tk, [])[:1]); s8.place("2026-09-25", [entry])
    s8.settle(D, lambda tk: None, final=False)                     # 09:30 alone: no touch
    smaller = Order("T", "BUY", "STP", 100.0, 3, "turn", coid="b_T_20260925a2_turn", children=entry.children)
    s8.revise([smaller])
    s8.minutes_of = lambda tk, t: have.get(tk, [])[:3]
    f8 = s8.settle(D, lambda tk: None, final=False)
    chk("revised mid-day before any fill: the smaller entry rests from now and the cursor stays - it fills on 09:31 for 3 under its new id",
        [(x.side, x.qty, x.coid, x.at) for x in f8] == [("BUY", 3, "b_T_20260925a2_turn", "20260928-09:31:00")] and s8.positions() == {"T": (3, 100.0)}, str([(x.side, x.qty, x.coid, x.at) for x in f8]))
    s9 = Sim(minutes_of=lambda tk, t: have.get(tk, [])[:3]); s9.place("2026-09-25", [entry])
    s9.settle(D, lambda tk: None, final=False)                     # filled 10 at 09:31
    s9.revise([entry])                                             # a name filled today keeps its rows as placed
    s9.minutes_of = lambda tk, t: have.get(tk, [])[:5]
    f9 = s9.settle(D, lambda tk: None, final=False)
    chk("revised after today's fill with the same rows: nothing fills twice, the position and its judgement stand (no stop live: 09:33's dip enters nothing)",
        f9 == [] and s9.positions() == {"T": (10, 100.0)} and "T" in s9.judge, str([(x.side, x.qty, x.at) for x in f9]))
    # DONE FOR THE DAY (2026-09-30): a name whose position left today buys nothing more that day - across a rebuild and a revise
    reday = [m("09:30", 101.0, 101.5, 100.8, 101.2), m("09:31", 101.0, 101.2, 97.0, 97.5), m("09:32", 97.6, 100.5, 97.4, 100.4), m("09:33", 100.4, 101.0, 100.2, 100.9)]   # bought at the open 101, stopped 09:31 (the guard at 98.98), back over the level 09:32
    sD = Sim(minutes_of=lambda tk, t: reday[:2]); sD.place("2026-09-25", [entry])
    fD1 = sD.settle(D, lambda tk: None, final=False)
    chk("bought at the open, stopped a minute later", [(x.side, x.at[-8:-3]) for x in fD1] == [("BUY", "09:30"), ("SELL", "09:31")] and sD.positions() == {}, str([(x.side, x.price, x.at) for x in fD1]))
    sD.minutes_of = lambda tk, t: reday
    chk("the same process: the level crossed again at 09:32 - nothing fills, the name is done for the day", sD.settle(D, lambda tk: None, final=False) == [] and sD.positions() == {})
    stD = type("S", (), {"positions": {}})()
    sR = Sim.from_ledger(stD, [{"ticker": "T", "side": "BUY", "type": "STP", "level": 100.0, "qty": 10, "why": "turn", "pct": None, "floor": None, "coid": "b_T_20260925_turn", "children": entry.children}],
                         minutes_of=lambda tk, t: reday, fills_today=[{"ticker": "T", "side": "BUY", "coid": "b_T_20260925_turn", "at": "20260928-09:30:00"}, {"ticker": "T", "side": "SELL", "coid": "sim-1", "at": "20260928-09:31:00"}], t=D)
    chk("a rebuild after the sale (a trader restart): the buy rests in the set again but the name is done - nothing fills at 09:32 (the beta15 mirror churned SMCI five times on 2026-09-29 through this)",
        sR.settle(D, lambda tk: None, final=False) == [] and sR.positions() == {} and "T" in sR.done, str(sR.done))
    sV = Sim(minutes_of=lambda tk, t: reday[:2]); sV.place("2026-09-25", [entry]); sV.settle(D, lambda tk: None, final=False)
    sV.revise([entry]); sV.minutes_of = lambda tk, t: reday
    chk("a revise after the sale (a command): the buy is in the revised set but the name is done - nothing fills", sV.settle(D, lambda tk: None, final=False) == [] and sV.positions() == {})
    sV.place("2026-09-28", [entry]); sV.minutes_of = lambda tk, t: [m("09:30", 99.0, 100.5, 98.9, 100.2)]
    chk("the next bar's set (place) starts the day over: the name may enter again", [x.side for x in sV.settle("2026-09-29", lambda tk: None, final=False)] == ["BUY"])
    # A MARKET-ON-OPEN BUY in the minute walk (2026-09-30): filled at the first minute's open, guarded from then; not filled later in the day
    mo = Order("T", "BUY", "MOO", None, 10, "turn", coid="b_T_20260928_turn", children=[{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}])
    sM = Sim(minutes_of=lambda tk, t: day[:3]); sM.place("2026-09-25", [mo])
    fM = sM.settle(D, lambda tk: None, final=False)
    chk("a market-on-open buy fills at the first minute's open (99.0) and is guarded: 09:31's high does not sell it, its stop sits at 97.02", [(x.side, x.price, x.at[-8:-3]) for x in fM] == [("BUY", 99.0, "09:30")] and "T" in sM.guard and sM.positions() == {"T": (10, 99.0)}, str(fM))
    sM.minutes_of = lambda tk, t: day[:5]
    fM2 = sM.settle(D, lambda tk: None, final=False)
    chk("the guard is live: 09:33's low 97.5 does not reach 97.02 - still held; a deeper minute would sell", fM2 == [] and sM.positions() == {"T": (10, 99.0)}, str(fM2))
    sN = Sim(minutes_of=lambda tk, t: day[1:3]); sN.done_t = D; sN.done_at["T"] = day[0]["at"]; sN.rest["T"] = [mo]
    chk("a market-on-open buy resting after the first minute is gone (a rebuild mid-day): it does not fill later in the day", sN.settle(D, lambda tk: None, final=False) == [] and sN.positions() == {})
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
