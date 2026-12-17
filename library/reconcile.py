# -*- coding: utf-8 -*-
"""THE RECONCILE (the books stay in full sync with the broker): pure arithmetic between what a book
INTENDS to rest at the broker, what the broker says RESTS, and what the two sides say is HELD. No I/O: the trader reads both sides
every round and applies what this module says (cancel the extras, re-place a name's set when one of its orders is missing or
drifted, halt on positions that disagree), then reads the broker back next round.

  expected(orders)            the intent, expanded to the rows the broker holds for it: the parents and their children, each
                              with the client id the adapter gives it and the level the adapter places it at
  orders_diff(...)            {"extra": live client ids the intent does not carry, "missing": intent rows that should rest and
                              do not, "drifted": rows resting with another side / quantity / stop level}
  positions_diff(mine, theirs) {ticker: (the ledger's, the broker's)} where they differ

What is NOT missing: an order that filled (the ledger has its fill); a SELL for a name the book no longer holds (its sibling exit
took the position out - IBKR cancels the other of the pair); a child whose parent is itself missing (the parent's re-placement
brings its children); a parent whose whole quantity filled in pieces. What is NOT drifted: a trailing stop's moving trigger; a
market-on-open's price; a child's quantity (IBKR keeps the pair's).

A paper book carried two children of Thursday's re-entry beside Friday's exits for three sessions; both sets sold on the
same night. Every round through this, that set would have been cancelled at once.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import books as B
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

TOL = 0.011                                                       # a stop level's tolerance: a cent, and rounding


def expected(orders, judged=(), fills=None):
    """The intent (order dicts as the ledger's orders record holds them) as the rows the broker holds: books.ibkr_rows - the parents, then
    their children - less the children of an entry judged for the day (it filled at its level, not the open: no stop that day, the close
    judges - trader.judge_entries records it as an entryday record)."""
    rows = []
    for od in orders:
        for r in B.ibkr_rows(od, fill=(fills or {}).get(od["coid"])):   # fills = {parent id: its fill price}: a trail child under the fill once known (the study's entry-day stop)
            if r["parent"] is not None and r["parent"] in judged:
                continue
            rows.append({"coid": r["coid"], "ticker": od["ticker"], "side": r["side"], "type": r["type"], "level": r["level"], "qty": r["qty"], "parent": r["parent"]})
    return rows


def orders_diff(intent_rows, live, filled_qty, held):
    """intent_rows from expected(); live = the broker's resting orders for the book (objects with coid, side, type, level, qty);
    filled_qty = {client id: shares filled so far, from the ledger}; held = {ticker: the ledger's quantity}."""
    live_by = {o.coid: o for o in live}
    exp_by = {r["coid"]: r for r in intent_rows}
    extra = sorted(c for c in live_by if c not in exp_by)
    missing = []
    for c, r in exp_by.items():
        if c in live_by:
            continue
        remaining = r["qty"] - filled_qty.get(c, 0)
        if remaining <= 0:
            continue                                              # it filled, wholly or in pieces: the ledger has it
        if r["side"] == "SELL" and held.get(r["ticker"], 0) <= 0:
            continue                                              # nothing to sell: the position is gone (its sibling exit took it; IBKR cancelled the other)
        if r["parent"] and r["parent"] not in live_by and (exp_by[r["parent"]]["qty"] - filled_qty.get(r["parent"], 0)) > 0:
            continue                                              # its parent is missing and unfilled: re-placing the parent brings its children
        missing.append(c)
    drifted = []
    for c, r in exp_by.items():
        o = live_by.get(c)
        if o is None:
            continue
        if (o.side or "").upper() != r["side"]:
            drifted.append(c); continue
        if r["type"] == "STP" and (o.type or "").upper().startswith("TRAIL"):   # A TRAILING ORDER WHERE A FIXED STOP BELONGS (2026-09-29): IBKR moved it inside the day, the study never did - re-placed as the stop
            drifted.append(c); continue
        if r["parent"] is None and r["type"] != "MKT" and o.qty != r["qty"] - filled_qty.get(c, 0):
            drifted.append(c); continue                           # a parent's remaining quantity (a child's is the pair's: IBKR keeps it)
        if r["parent"] is not None and r["parent"] not in live_by and o.qty != r["qty"]:
            drifted.append(c); continue                           # ITS PARENT FILLED (2026-09-29): the child is the position's exit now and its quantity is the cover the intent states (a resize moved it), not the pair's
        if r["type"] == "STP" and r["parent"] is None and r["level"] is not None and o.level is not None and abs(o.level - r["level"]) > TOL:
            drifted.append(c); continue                           # a stop's trigger moved (a trailing stop's moves by design: not compared)
        if r["parent"] is not None and r["level"] is not None and o.level is not None and abs(o.level - r["level"]) > TOL and (o.type or "").upper().startswith(("STP", "STOP")):   # IBKR says "Stop"; the adapter asks "STP"
            drifted.append(c)
    return {"extra": extra, "missing": missing, "drifted": drifted}


def standing(orders, opened, filled):
    """WHAT OF AN ORDERS RECORD STILL STANDS, AND WHAT IBKR IS FINISHING (2026-10-03, the order window at the reconcile's door;
    2026-11-02, AN OPENING ORDER'S END IS IBKR'S WORD): a next-open order (MOO) belongs to the opening auction of the open its record
    names. Before that open it stands - handed over when missing, cancelled when not intended. Once the open has begun (`opened`), one
    not yet filled is IBKR's to finish: the name's auction prints when its exchange opens it (an NYSE name seconds to minutes after
    the bell) and IBKR reports the fill after that, or cancels an unfilled opening order itself - so the trader neither hands it over
    again nor cancels it (2026-10-30: the clock called two buys over at the bell and the reconcile cancelled them 13 s after it, before
    NYSE's auction had filled them). A market order sent in an opening order's place is the same (2026-11-04, THE PAPER BOOK AT A LATE OPEN): IBKR's to finish, never handed over again.
    A filled one stands (its exits live from the fill), as does every order resting at a level.
    `filled`: client id -> quantity filled. Returns (standing, finishing): the orders the trader keeps in sync, and the opening orders
    IBKR is finishing."""
    if not opened:
        return list(orders), []
    return ([od for od in orders if od["type"] not in ("MOO", "MKT") or filled.get(od["coid"])],
            [od for od in orders if od["type"] in ("MOO", "MKT") and not filled.get(od["coid"])])


def positions_diff(mine, theirs):
    out = {}
    for tk in sorted(set(mine) | set(theirs)):
        a, b = int(mine.get(tk, 0)), int(theirs.get(tk, 0))
        if a != b:
            out[tk] = (a, b)
    return out


def _selftest():
    from books import Order
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    buy = {"ticker": "GILD", "side": "BUY", "type": "STP", "level": 123.0, "qty": 16, "why": "reentry", "coid": "b_GILD_20260925_reentry",
           "children": [{"type": "TRAIL", "pct": 0.02, "floor": 123.0, "why": "trail"}, {"type": "STP", "level": 113.63, "why": "swing-end"}]}
    trail = {"ticker": "ACME", "side": "SELL", "type": "TRAIL", "level": 52.24, "qty": 640, "why": "trail", "pct": 0.0094, "coid": "b_ACME_20260925_trail", "children": []}
    tex = {"ticker": "ACME", "side": "SELL", "type": "STP", "level": 47.9, "qty": 640, "why": "turn-exit", "coid": "b_ACME_20260925_turnexit", "children": []}
    rows = expected([buy, trail, tex])
    chk("expected: a parent and its children with the adapter's client ids and levels (the trail child at the floor 123, the swing-end at its level), the position's two exits - the trail as the STOP the study means, at its level",
        [(r["coid"], r["side"], r["type"], round(r["level"], 2), r["qty"], r["parent"]) for r in rows] ==
        [("b_GILD_20260925_reentry", "BUY", "STP", 123.0, 16, None), ("b_GILD_20260925_reentry_c0_trail", "SELL", "STP", 123.0, 16, "b_GILD_20260925_reentry"), ("b_GILD_20260925_reentry_c1_swingend", "SELL", "STP", 113.63, 16, "b_GILD_20260925_reentry"),
         ("b_ACME_20260925_trail", "SELL", "STP", 52.24, 640, None), ("b_ACME_20260925_turnexit", "SELL", "STP", 47.9, 640, None)], str(rows))
    rj = expected([buy, trail, tex], judged={"b_GILD_20260925_reentry"})
    chk("an entry judged for the day (filled at its level): its children are not expected at the broker", [r["coid"] for r in rj] == ["b_GILD_20260925_reentry", "b_ACME_20260925_trail", "b_ACME_20260925_turnexit"], str([r["coid"] for r in rj]))
    L = lambda coid, side, typ, lvl, qty: Order(ticker=coid.split("_")[1], side=side, type=typ, level=lvl, qty=qty, why="", coid=coid)
    live_ok = [L("b_GILD_20260925_reentry", "BUY", "Stop", 123.0, 16), L("b_GILD_20260925_reentry_c0_trail", "SELL", "Stop", 123.0, 16), L("b_GILD_20260925_reentry_c1_swingend", "SELL", "Stop", 113.63, 16),
               L("b_ACME_20260925_trail", "SELL", "Stop", 52.24, 640), L("b_ACME_20260925_turnexit", "SELL", "Stop", 47.9, 640)]
    d = orders_diff(rows, live_ok, {}, {"ACME": 640})
    chk("in sync: nothing extra, nothing missing, nothing drifted", d == {"extra": [], "missing": [], "drifted": []}, str(d))
    dt = orders_diff(rows, live_ok[:3] + [L("b_ACME_20260925_trail", "SELL", "TRAILING_STOP", 50.26, 640), live_ok[4]], {}, {"ACME": 640})
    chk("a trailing order resting where the study's fixed stop belongs is drifted - re-placed as the stop (the 09-28 exit: 51.69 by the rule, 50.11 by IBKR's trail)", dt["drifted"] == ["b_ACME_20260925_trail"] and not dt["extra"] and not dt["missing"], str(dt))
    stale = live_ok + [L("b_ACME_20260924a6_reentry_c0_trail", "SELL", "Stop", 50.72, 640), L("b_ACME_20260924a6_reentry_c1_swingend", "SELL", "Stop", 47.82, 640)]
    d = orders_diff(rows, stale, {}, {"ACME": 640})
    chk("THE STALE CHILDREN (Thursday's re-entry beside Friday's exits): extra, to be cancelled", d["extra"] == ["b_ACME_20260924a6_reentry_c0_trail", "b_ACME_20260924a6_reentry_c1_swingend"] and not d["missing"] and not d["drifted"], str(d))
    d = orders_diff(rows, [o for o in live_ok if not o.coid.startswith("b_GILD")], {}, {"ACME": 640})
    chk("a parent gone without a fill is missing - its children are not listed twice (the parent's re-placement brings them)", d["missing"] == ["b_GILD_20260925_reentry"] and not d["extra"], str(d))
    d = orders_diff(rows, [o for o in live_ok if o.coid != "b_GILD_20260925_reentry"], {"b_GILD_20260925_reentry": 16}, {"ACME": 640, "GILD": 16})
    chk("a parent that filled is not missing; its children rest and are expected", d == {"extra": [], "missing": [], "drifted": []}, str(d))
    d = orders_diff(rows, [o for o in live_ok if not o.coid.startswith("b_ACME")], {"b_ACME_20260925_trail": 640}, {})
    chk("an exit that filled took the position out: neither it nor its pair (IBKR cancelled it) is missing", d == {"extra": [], "missing": [], "drifted": []}, str(d))
    part = [o for o in live_ok]; part[0] = L("b_GILD_20260925_reentry", "BUY", "Stop", 123.0, 6)
    d = orders_diff(rows, part, {"b_GILD_20260925_reentry": 10}, {"GILD": 10, "ACME": 640})
    chk("a parent filled in part: the remaining quantity resting is right, not a drift (re-placing it would buy the filled part again)", d["drifted"] == [] and d["missing"] == [], str(d))
    moved = [o for o in live_ok]; moved[4] = L("b_ACME_20260925_turnexit", "SELL", "Stop", 46.0, 640); moved[0] = L("b_GILD_20260925_reentry", "BUY", "Stop", 123.0, 20)
    d = orders_diff(rows, moved, {}, {"ACME": 640})
    chk("a stop resting at another level or another quantity is drifted", sorted(d["drifted"]) == ["b_ACME_20260925_turnexit", "b_GILD_20260925_reentry"], str(d))
    child_moved = [o for o in live_ok]; child_moved[2] = L("b_GILD_20260925_reentry_c1_swingend", "SELL", "Stop", 110.0, 16)
    d = orders_diff(rows, child_moved, {}, {"ACME": 640})
    chk("a child resting at another level is drifted - with the type as IBKR reports it (\"Stop\", not the \"STP\" the adapter asked)", d["drifted"] == ["b_GILD_20260925_reentry_c1_swingend"], str(d))
    d = orders_diff(expected([dict(buy, qty=16)]), [L("b_GILD_20260925_reentry_c0_trail", "SELL", "Stop", 123.0, 20), L("b_GILD_20260925_reentry_c1_swingend", "SELL", "Stop", 113.63, 16)], {"b_GILD_20260925_reentry": 20}, {"GILD": 16})
    chk("a filled parent's child at another quantity than the intent's cover (20 resting, 16 to be held after a resize sale) is drifted; the sibling at the cover is not", d["drifted"] == ["b_GILD_20260925_reentry_c0_trail"] and not d["missing"], str(d))
    d = orders_diff(rows, [], {}, {})
    chk("nothing at the broker and nothing filled: the buy is missing; the position's exits are not (nothing held to sell)", d["missing"] == ["b_GILD_20260925_reentry"], str(d))
    chk("positions: the ledger against the broker, differences only, absent = 0", positions_diff({"ACME": 640, "BOLT": 10}, {"ACME": 640}) == {"BOLT": (10, 0)} and positions_diff({}, {"ACME": -640}) == {"ACME": (0, -640)} and positions_diff({"A": 1}, {"A": 1}) == {})
    d = orders_diff(expected([buy], fills={"b_GILD_20260925_reentry": 130.0}), [L("b_GILD_20260925_reentry_c0_trail", "SELL", "Stop", 123.0, 16), L("b_GILD_20260925_reentry_c1_swingend", "SELL", "Stop", 113.63, 16)], {"b_GILD_20260925_reentry": 16}, {"GILD": 16})
    chk("the parent filled at 130 on a gap over its 123 level: its trail child belongs at 127.40 (2% under the fill, the study's entry day), so the one resting at 123 (under the level) is drifted", d["drifted"] == ["b_GILD_20260925_reentry_c0_trail"] and not d["missing"], str(d))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
