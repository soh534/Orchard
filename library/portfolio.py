"""THE PORTFOLIO PANE'S ROWS (2026-10-03, moved from the browser - the cleanup's thin-app step): the live IBKR account's positions as the
pane shows them, computed here once. Pure: (the account snapshot) -> rows and totals; no I/O.

  Per position: its PROTECTIVE STOP (the order on its closing side that triggers first - a long's highest sell stop, a short's lowest
  buy stop); its MARK and its UNREALIZED P&L, IBKR's own, one source each - unknown when IBKR sends none, never our close standing in;
  the P&L IF THE STOP FILLS at its level, from the average cost; the DISTANCE TO THE STOP in ATRs (the latest daily ATR the server
  attaches); the market value. Sorted by market value, largest first (an unknown mark last).
  The totals: the unrealized P&L over the positions IBKR marks, the P&L at the stops over the stopped ones, how many are stopped and how
  many are UNPROTECTED (none counted when the orders feed failed - protection is then unknown, not missing).

Run: python portfolio.py"""
import sys
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def rows(snap):
    out = []
    stops = snap.get("stops") or []
    for p in snap.get("positions") or []:
        long_ = p["qty"] > 0
        prot = [s["stop"] for s in stops if s.get("t") == p["t"] and s.get("stop") is not None and s.get("action") == ("SELL" if long_ else "BUY")]
        stop = (max(prot) if long_ else min(prot)) if prot else None
        last, atr = p.get("last"), p.get("atr")
        out.append(dict(p, long=long_, stop=stop, last=last, uPnL=p.get("uPnl"),
                        pnlAtStop=(stop - p["avgCost"]) * p["qty"] if stop is not None else None,
                        atrsAway=((last - stop) if long_ else (stop - last)) / atr if (stop is not None and last is not None and atr) else None,
                        mv=abs(last * p["qty"]) if last is not None else None))
    out.sort(key=lambda r: (r["mv"] is None, -(r["mv"] or 0)))
    down = bool(snap.get("stopsError"))
    tot = {"uPnL": sum(r["uPnL"] for r in out if r["uPnL"] is not None), "atStop": sum(r["pnlAtStop"] for r in out if r["pnlAtStop"] is not None),
           "stopped": sum(1 for r in out if r["stop"] is not None), "unprotected": 0 if down else sum(1 for r in out if r["stop"] is None)}
    return out, tot


def _selftest():
    fails = []
    snap = {"positions": [{"t": "A", "qty": 10, "avgCost": 100.0, "last": 110.0, "uPnl": 100.0, "atr": 5.0},
                          {"t": "B", "qty": -5, "avgCost": 50.0, "last": 45.0, "uPnl": 25.0, "atr": 2.0},
                          {"t": "C", "qty": 3, "avgCost": 20.0, "last": None, "uPnl": None, "atr": 1.0}],
            "stops": [{"t": "A", "stop": 95.0, "action": "SELL"}, {"t": "A", "stop": 98.0, "action": "SELL"}, {"t": "A", "stop": 130.0, "action": "BUY"},
                      {"t": "B", "stop": 52.0, "action": "BUY"}, {"t": "B", "stop": 55.0, "action": "BUY"}]}
    r, t = rows(snap)
    by = {x["t"]: x for x in r}
    if [x["t"] for x in r] != ["A", "B", "C"]:
        fails.append("sorted by market value, an unknown mark last: %s" % [x["t"] for x in r])
    if by["A"]["stop"] != 98.0 or by["B"]["stop"] != 52.0 or by["C"]["stop"] is not None:
        fails.append("the protective stop triggers first: a long's highest sell stop, a short's lowest buy stop")
    if by["A"]["pnlAtStop"] != -20.0 or by["B"]["pnlAtStop"] != -10.0 or abs(by["A"]["atrsAway"] - 2.4) > 1e-12 or abs(by["B"]["atrsAway"] - 3.5) > 1e-12:
        fails.append("P&L at the stop from the average cost; ATRs to the stop: %s" % [(x["t"], x["pnlAtStop"], x["atrsAway"]) for x in r])
    if by["C"]["last"] is not None or by["C"]["uPnL"] is not None or by["C"]["atrsAway"] is not None:
        fails.append("no mark from IBKR: the mark, the unrealized P&L and the distance are unknown - nothing stands in")
    if t != {"uPnL": 125.0, "atStop": -30.0, "stopped": 2, "unprotected": 1}:
        fails.append("totals: %s" % t)
    _r, t2 = rows(dict(snap, stopsError="feed down"))
    if t2["unprotected"] != 0:
        fails.append("the orders feed down: protection unknown, none counted unprotected")
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
