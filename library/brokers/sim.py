# -*- coding: utf-8 -*-
"""THE SIM BROKER (mode "sim"): fills the resting orders from the next real bar by the model's own rule (indicators.fill_orders),
so the paper book inside Orchard and the backtest are one machine - the rig replays a tape through place / settle and gets the
family's boxes. It holds what a broker holds: the resting set per ticker, the positions, the fills by date. Nothing here reads a
file or a clock; the trader hands it the bars."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from brokers.base import Broker
from books import Fill, Order


class Sim(Broker):
    mode = "sim"

    def __init__(self, costs=None):
        self.rest = {}                                            # ticker -> [Order] resting for the next bar
        self.held = {}                                            # ticker -> {"entry": px, "qty": n}
        self.by_t = {}                                            # exchange date -> [Fill]
        self.seq = 0
        self.costs = costs                                        # THE COST MODEL the sim pays (2026-09-26, the book's costs block): slipped fills, a commission on every fill; None = the pure model

    @classmethod
    def from_ledger(cls, state, last_orders, costs=None):
        """A sim broker rebuilt from the book's own records - the positions the ledger replays and the resting set of the last
        orders record - so a process that starts fresh each night holds exactly what the last cycle placed (the broker's memory
        IS the ledger, in sim)."""
        b = cls(costs=costs)
        for tk, p in state.positions.items():
            b.held[tk] = {"entry": p.entry, "qty": p.qty}
        for od in last_orders or []:
            b.rest.setdefault(od["ticker"], []).append(Order(**od))
        return b

    def place(self, t, orders):
        by = {}
        for od in orders:
            by.setdefault(od.ticker, []).append(od)
        for tk in set(by) | set(self.rest):
            self.rest[tk] = by.get(tk, [])
        self.rest = {tk: v for tk, v in self.rest.items() if v}

    def settle(self, t, bar_of):
        """Exchange date t's bars: every ticker with resting orders (or a position) is filled by fill_orders; the quantities are
        the orders' own (a sell's = the position's)."""
        import indicators as I
        out = []
        for tk in sorted(set(self.rest) | set(self.held)):
            bar = bar_of(tk)
            if bar is None:
                continue
            ords = self.rest.get(tk, [])
            held = self.held.get(tk)
            raw = [self._plain(od) for od in ords]
            fills, held_after = I.fill_orders(raw, bar, {"entry": held["entry"]} if held else None)
            qty_buy = next((od.qty for od in ords if od.side == "BUY"), 0)
            for side, px, why in fills:
                self.seq += 1
                q = held["qty"] if (side == "SELL" and held) else qty_buy
                if self.costs:                                    # the model's fill slipped against the trade, the commission on the fill
                    import costs as _costs
                    px = _costs.fill_price(side, px, self.costs); fee = _costs.fee(q, self.costs)
                else:
                    fee = 0.0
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
        self.by_t[t] = out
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
    import indicators as I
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
        raw = I.orders_after(name, ps, tape[:i + 1])
        ords = [Order(ticker="T", side=od["side"], type=od["type"], level=od["level"], qty=(sim.held.get("T", {}).get("qty", 0) if od["side"] == "SELL" else 10), why=od["why"], pct=od.get("pct"), floor=od.get("floor"), children=od.get("children") or []) for od in raw]
        sim.place(tape[i]["date"], ords)
        for f in sim.settle(tape[i + 1]["date"], lambda tk: tape[i + 1]):
            if f.side == "BUY":
                opened = (i + 1, f.price, f.qty)
            else:
                trades.append((opened[0], i + 1, round(opened[1], 6), round(f.price, 6), f.qty)); opened = None
    want = [(x["a"], x["b"], round(x["p0"], 6), round(x["p1"], 6), 10) for x in I._swing_family(name, ps, tape)["rects"] if x["why"] != "open" and x["a"] > 40]
    chk("the sim broker replayed over a 300-bar tape gives the family's boxes exactly, 10 shares a trade (%d trades)" % len(want), trades == want and len(want) >= 5,
        "first difference " + str(next(((a, b) for a, b in zip(trades, want) if a != b), None)))
    chk("positions and resting read back what was placed and filled; cancel empties a name",
        (sim.positions() == {} or all(v[0] == 10 for v in sim.positions().values())) and isinstance(sim.resting(), list) and (sim.cancel(["T"]) or sim.resting() == []))
    v = Sim.from_ledger(type("S", (), {"positions": {"SPHB": type("P", (), {"entry": 152.52, "qty": 657})()}})(), [{"ticker": "SPHB", "side": "SELL", "type": "TRAIL", "level": 152.24, "qty": 657, "why": "trail", "coid": "b_SPHB_20260925_trail", "children": []}]).view()
    chk("view(): the resting set PreSubmitted under its client ids, the position at its entry with no mark, no account values",
        [(o["coid"], o["status"]) for o in v["orders"]] == [("b_SPHB_20260925_trail", "PreSubmitted")] and v["positions"] == {"SPHB": {"qty": 657, "avg": 152.52, "mark": None, "unrealized": None}} and v["values"]["net_liq"] is None and v["fills"] == [])
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
