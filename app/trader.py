# -*- coding: utf-8 -*-
"""THE TRADER (the Books foundation, 2026-09-24): the one always-on process that owns the books. Orchestration only - every
number comes from the library: universe / alpha (books.alpha: the engine) / allocation / risk (books.py), the ledger (ledger.py),
the broker (brokers/). It runs on the DESKTOP, separately from serve.py, so a file save never restarts it; the app reads its
state files and appends commands to `commands.jsonl` beside the ledger - the only things that cross the process line.

The cycle, once exchange date t's bar has landed, per book:
  0. commands  - every round, before anything: pause / resume / remove / capital lines not yet acted on enter the ledger and the
                 book's orders are derived again from the last close (a command acts the round it arrives, 2026-09-29)
  2. settle    - the broker reports what filled on t; every fill goes into the ledger; the state is REPLAYED from the ledger and
                 reconciled against the broker's positions (a disagreement halts the book - verify, don't assume)
  3. pick      - on a pick date the list is re-picked and recorded
  4. orders    - for every name in the list (and every name still held): the alpha's orders for the next bar, quantities from
                 the allocation (buys) or the position (sells); paused: no buys; removed: every position sold at the next open
  5. risk      - the veto; a Halt is recorded and the book stops with its resting orders untouched
  6. place     - the orders are written to the ledger BEFORE they go to the broker (the day does not exist yet), then placed
  7. done      - the date is recorded and the snapshot written
A cycle is keyed by the exchange date: running it twice is a no-op; a restart replays the days it missed in order (--replay) and
stops at the first one that cannot complete.

  python app/trader.py --once                  one step of every book under books/ now: each decides the day it stands at, or waits
  python app/trader.py --loop                  every round: each book moves on, then decides the day it stands at
  python app/trader.py --replay 2026-01-02     the sim, day by day from that date (the rig on real data; a sim book's backfill)
  python app/trader.py --ibkr-check paper|live    a read of the account, no order placed
  python app/trader.py --selftest
  python app/trader.py --frozen-round          a rig: one round as the loop runs it, on the frozen world over copies of the ledgers
  any other word, or none, is refused named, and nothing starts (MODES, read by library/modes.py)
"""
import os
import sys
import json
import time
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))

import fileio
import modes
import procs
import books as B
import exchange_time as XT
import ledger as L
import indicators as I
import account as A
import reconcile as R
import mixbook as MB
from brokers.sim import Sim
from brokers.base import BrokerDidNotAnswer, NotAcceptedYet
from brokers import session as SESSION
import picks
from rounds import ROUND_SECS                                     # the wait between rounds: one definition, beside the marker's one reader (rounds.trader_marker) that judges it

import paths as _paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
MODES = {                                                         # THE TRADER RUNS ONLY WHEN ASKED TO: every word it knows; a word it does not know, or none, is refused, named, nothing started
    "--selftest": {},
    "--ibkr-check": {"<account>": ("paper", "live")},             # a READ of that IBKR account (the paper one through the gateway, the live one with its keys - settings): the account, its positions, its live orders, SPHB's contract id - no order is placed
    "--once": {},                                                 # one step of every book now: where each stands is its ledger's word, never a date named
    "--replay": {"<date>": str},                                  # the sim, day by day from that date
    "--loop": {},                                                 # the real run: every round, a new date -> the cycle (the supervisor's child)
    "--frozen-round": {},                                         # a rig: one round as the loop runs it, on the frozen world (ORCHARD_NOW) over copies of the machine's ledgers in a fresh ORCHARD_STATE, no broker but the simulator
}
BOOKS_DIR = _paths.BOOKS                                          # the books' definitions, named once (paths.BOOKS, 2026-10-25)


def state_root():
    import paths
    return paths.books_dir()


def mark_round(phase, t, words):
    """THE ROUND MARKER (2026-09-29): what the loop is doing, written atomically to .local/state/round.json every round - the
    supervisor's liveness probe for the trader and the page's 'last round' line. A loop in sync says nothing in its log; the marker
    is how that silence differs from a stuck loop."""
    import paths
    try:
        body = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": time.time(), "pid": os.getpid(), "code": (procs.head(ROOT) or "?")[:7], "phase": phase, "t": t, "books": words or {}}
        fileio.write_json(paths.round_file(), body)
    except Exception as ex:
        say("round marker not written: %s: %s" % (type(ex).__name__, str(ex)[:120]))


def say(msg):
    """THE TRADER'S OWN LOG (the first night's lesson: launched detached, its output was lost and it died without a trace): every
    line to .local/state/trader.log with a timestamp, rolled at 5 MB (one previous kept), and to stdout as before."""
    import paths
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg)
    print(line, flush=True)
    try:
        fileio.append_line(paths.STATE / "state" / "trader.log", line)
    except Exception:
        pass


def _broker_names(ids, t):
    """THE BOOK'S LIST IN THE BROKER'S WORDS (2026-10-08): a book names securities by their permanent ids (books/*.json, a rule list's
    picks); its ledger and its broker speak tickers - each id becomes the ticker the security carried on exchange date t
    (dataset_query.ticker_on). A BOOK'S LIST IS KEPT OUTSIDE THE WORLD: each id is its security's record's at this door
    (dataset_query.own_id), each security once, whichever id the list was saved with. One that carried none then cannot be traded:
    refused, naming it."""
    import dataset_query as dq
    out = []
    for sid in dict.fromkeys(dq.own_id(x) or x for x in ids):
        tk = dq.ticker_on(sid, t)
        if tk is None:
            raise ValueError("%s carried no ticker on %s - it cannot be traded" % (sid, t))
        out.append(tk)
    return out


def ticker_of(sid, t):
    """The ticker a security (permanent id) carried on trading day t, None when it carried none (dataset_query.ticker_on) - the mix
    cycle's step from the engine's ids to the broker's words."""
    import dataset_query as dq
    return dq.ticker_on(sid, t)


def ticker_data():
    """THE DATA AS IT STANDS, BY THE BROKER'S TICKERS (2026-10-11, one source for every price the trader reads): the candle store's candles of
    every size and the feed's of the session under way, each ledger ticker read as the security it named that day (timeline.TickerSource).
    Fresh each call - a source keeps what it has read."""
    import timeline as TL
    return TL.TickerSource()


def id_data():
    """The data as it stands by permanent id (timeline.StoreSource): what the books' lists name."""
    import timeline as TL
    return TL.StoreSource()


def day_end(t):
    """The moment trading day t ends: its midnight - when its candle is complete and the book decides on it (2026-10-11)."""
    return XT.stretch(B._calendar(), t, t)[1]


def make_broker(book, brokers, root, data=ticker_data):
    """The book's broker. In sim (a mirror, a sim book, every replay): THE MATCHER'S BROKER (2026-10-02), REBUILT FROM THE LEDGER AT EVERY
    ASK (2026-11-02, no memory between rounds - the mirror's broker too): the state at the last orders record, its orders placed at the
    moment it states, carried forward over the data as it stands (`data()`: by the broker's tickers), so it reports nothing twice and
    what it says is the ledger's and the data's alone. A cursor a long-running process carried past a session's open is never
    remembered (2026-10-30: the long-running mirror's broker had carried three names past that open without their fills - from the
    night's data, gone with the process; a broker built from the same ledger at the next close, on that close's data, filled all three
    at the open - the trader decided from the close and the fills were never taken). The book's execution says what an unclear candle
    does. An IBKR adapter is kept for the process (its session); `brokers` holds those alone."""
    if book.mode == "sim":
        return Sim.from_ledger(L.read(root, book.name), book.name, book.capital, costs=book.costs, data=data,
                               unclear="halt" if book.mix is not None else B.model(book).ex.matcher_unclear)   # a mix book places market-on-open orders alone: no minute is ever unclear for it
    if book.mode in ("ibkr-paper", "ibkr-live"):
        from brokers.ibkr import Ibkr
        if book.name not in brokers:
            brokers[book.name] = Ibkr(mode=book.mode, book=book.name)
        return brokers[book.name]
    raise ValueError("book %s: mode %r has no adapter" % (book.name, book.mode))


def _tkey(ledger, t):
    """THE SUBMISSION KEY of a derivation from trading day t: ONE CLIENT ID PER SUBMISSION (the first night: a retry reused the id IBKR had
    registered and was refused) - a further derivation from the same close carries a2, a3 ..."""
    attempt = sum(1 for r in ledger if r.get("kind") == "orders" and r.get("from") == t)
    return t.replace("-", "") + ("" if attempt == 0 else "a%d" % (attempt + 1))


def _fill_rec(book, f, ledger, t=None):
    """A fill's ledger record. A MIX BOOK'S FILL CARRIES ITS SLEEVE (2026-10-25): the sleeve of the order whose client id the broker echoed,
    as the ledger's own orders records name it (ledger.sleeves_by_coid); a fill under an id no record names cannot be a sleeve's lot - the
    book stops on it rather than guess."""
    rec = {"t": t or f.t, "kind": "fill", "ticker": f.ticker, "side": f.side, "price": f.price, "qty": f.qty, "why": f.why, "coid": f.coid, "fee": f.fee, "at": f.at}
    if book.mix is not None:
        sl = L.sleeves_by_coid(ledger).get(f.coid)
        if sl is None:
            raise ValueError("book %s: a fill of %s under %r, an id no orders record of its ledger names - whose sleeve's lot is it?" % (book.name, f.ticker, f.coid))
        rec["sleeve"] = sl
    return rec


def derive(book, st, t, data, ledger, log=say):
    """THE ONE DERIVATION from trading day t's end, by the book's kind: a book of one strategy's (derive_orders), a mix book's
    (derive_orders_mix). The moment the day's candle is complete - the book decides on it - is derived here, once, and handed down."""
    end = day_end(t)
    if book.mix is not None:
        return derive_orders_mix(book, st, t, end, data, ledger, log=log)
    return derive_orders(book, st, t, end, data, ledger, log=log)


def _close_of(door, src, name, t, end):
    """A NAME'S MARK AT THE CLOSE OF TRADING DAY t, read through the door at its end (`end`, the door's moment): the close of the newest
    candle of a day's size, when that candle is t's. NO CANDLE OF t IS TWO FACTS (A BOOK DECIDES WHEN WHAT IT READS IS KNOWN): the record
    that would hold it has seen the day whole (the reach for the size read) - the name did not trade, None; it has not - the candle is not
    known yet, timeline.NotKnownYet (never 'no candle')."""
    import timeline as TL
    size = XT.size_named(1, "day")
    days = door.candles(name, size)
    day = days.last() if len(days) else None
    if day is not None and day["date"] == t:
        return day["c"]
    known = src.reach(name, B._calendar().index(t), size, end)
    if known >= end:
        return None
    raise TL.NotKnownYet([{"name": name, "size": size, "known": known, "asked": int(end)}])


def _marks_of(names, door, src, t, end):
    """EVERY NAME'S MARK AT THE CLOSE OF t, READ WHOLE BEFORE ANYTHING IS SAID OF IT: {name: its close, None when it did not trade}; any
    name not known yet raises one timeline.NotKnownYet naming them all."""
    import timeline as TL
    out, late = {}, []
    for n in names:
        try:
            out[n] = _close_of(door, src, n, t, end)
        except TL.NotKnownYet as ex:
            late.append(ex)
    if late:
        raise TL.NotKnownYet.of(late)
    return out


def veto(book, st, orders, marks, filled=()):
    """THE RISK STAGE, by the book's kind: books.risk over one strategy's book, mixbook.risk sleeve by sleeve."""
    if book.mix is not None:
        return MB.risk(book, st, MB.definition(book), orders, marks, filled=filled)
    return B.risk(book, st, orders, marks, filled=filled)


def mix_marks(book, st, t, end, mixdef, log=say):
    """THE MARKS OF A MIX BOOK AT THE CLOSE OF t (`end`: the moment its candle is complete), by the broker's ticker: every name of every
    sleeve as the security's own data stands (the store's source by permanent id, the engine's seat, read through the door at that
    moment), the ticker it carried on t. A name carrying no ticker on t, or without a candle of t, is not traded tonight (counted, said
    once). A name whose candle of t is not known yet raises timeline.NotKnownYet, before anything is said. Returns (marks, id of each
    ticker, skipped)."""
    key = (book.name, int(end))
    if key not in _MARKS:                                            # ONE READ PER ROUND: the reset and the orders read the same marks
        import timeline as TL
        src = id_data()
        door = TL.Door(TL.Clock(end), src, B._calendar())
        tks = {}
        for sl in mixdef["sleeves"]:
            for sid in sl["names"]:
                if sid not in tks:
                    tks[sid] = ticker_of(sid, t)
        closes = _marks_of([sid for sid, tk in tks.items() if tk is not None], door, src, t, end)
        _MARKS[key] = (tks, closes)
    tks, closes = _MARKS[key]
    marks, ids, skipped = {}, {}, 0
    for sid, tk in tks.items():
        if tk is None or closes[sid] is None:
            skipped += 1; continue
        marks[tk] = closes[sid]; ids[tk] = sid
    missing = sorted(tk for tk in st.by_ticker() if tk not in marks)
    if missing:
        log("[%s %s] no candle of %s for the held %s - no orders for %s" % (book.name, t, t, ", ".join(missing), "it" if len(missing) == 1 else "them"))
    if skipped:
        log("[%s %s] %d of the sleeves' names carry no ticker or no candle of %s - not traded tonight" % (book.name, t, skipped, t))
    return marks, ids, skipped


def mix_money(book, st, t, end, root, log=say):
    """A MIX BOOK'S MONEY AT THE CLOSE OF t (2026-10-25; `end`: the moment its candle is complete), as ledger records before its orders
    are derived. THE INTEREST: a sim book (the mirror, a sim) pays the mix's rate on what it borrowed - its cash below zero after the
    fills - over the stretch since the last money record's own moment (a reset's or an interest's 'at': the ledger keeps moments) to
    this one (an 'interest' record; a paper book's margin is the broker's own business, charged on the account). THE RESET: when the
    next session begins a new candle of the mix's reset size, or at the book's first close, every sleeve is handed its allocation of
    the equity at this close (a 'reset' record: each sleeve's cash and base; library/mix.py's rule, the pane's). READ, NOT WRITTEN: returns
    the records (the cycle writes them with the decision, once all it reads is known) - its marks not known yet raise NotKnownYet."""
    mixdef = MB.definition(book)
    cal = B._calendar()
    at = XT.stamp(XT.moment(end))
    ledger = L.read(root, book.name)
    recs = []
    since = next((r["at"] for r in reversed(ledger) if r["kind"] in ("reset", "interest") and r.get("at")), None)
    if book.mode == "sim" and since is not None and XT.stamped(since) < end:
        amt = MB.interest(st, mixdef["borrowing"], XT.stamped(since), end)
        if amt > 0:
            recs.append({"t": t, "kind": "interest", "amount": round(amt, 6), "at": at, "since": since})
            log("[%s %s] interest %.2f on %s borrowed since %s (%.2f %% a year)" % (book.name, t, amt, "{:,.0f}".format(-st.cash), since, 100 * mixdef["borrowing"]))
            st = L.replay(book.name, book.capital, ledger + recs)
    if st.status != "removed" and MB.reset_due(cal, end, mixdef["reset"], first=not st.sleeves):
        marks, _ids, _n = mix_marks(book, st, t, end, mixdef, log=log)
        sl, E = MB.reset(st, mixdef, marks)
        recs.append({"t": t, "kind": "reset", "equity": round(E, 6), "sleeves": sl, "at": at})
        log("[%s %s] reset: equity %s -> %s" % (book.name, t, "{:,.0f}".format(E), "; ".join("%s %s (cash %s)" % (k, "{:,.0f}".format(v["base"]), "{:,.0f}".format(v["cash"])) for k, v in sl.items())))
    return recs


_MARKS = {}                                                       # ONE READ OF A MIX BOOK'S MARKS PER ROUND: (the book, the moment) -> (each id's ticker, each id's close) - the reset and the orders read the same


def _new_round():
    """A ROUND'S OWN READS BEGIN: the models and marks of the round before are the data as it stood then."""
    _MODELS.clear()
    _MARKS.clear()


_MODELS = {}                                                      # ONE MODEL PER ROUND (2026-10-25): (a sleeve's spec, a name, the moment) -> (rows, holds); a mirror's models are its book's - cleared at each round's start (one_round, replay_from)


def _model_at(book, sl, sid, src, end, cal):
    """A sleeve's model of a name at a moment, computed once per round (mixbook.model is pure over them; the data as it stands this round)."""
    key = (sl["spec"], sid, int(end))
    if key not in _MODELS:
        _MODELS[key] = MB.model(book, sl, sid, src, end, cal)
    return _MODELS[key]


def derive_orders_mix(book, st, t, end, data, ledger, log=say):
    """A MIX BOOK'S ORDERS FROM A SESSION'S END (2026-10-25: a mix is paper-traded from the Strategy pane). The mix's sleeves
    (mixbook.definition: each a saved strategy with its universe and its slots), each run by the rule engine over every name of its
    universe as the data stood at t's end (mixbook.model, by permanent id through the store's own source - the engine's seat, as the pane
    runs it); the book follows each model out on the sleeve's own lot, a buy sized from the sleeve's money, never a late one (mixbook.orders). The ledger
    speaks the broker's tickers (mix_marks). A name filled since that close keeps its rows as placed (its id already filled is never placed
    again). A removed book sells every lot at the next open. Returns (orders, marks by ticker, tkey), as derive_orders does; a mark or a
    model not known yet raises timeline.NotKnownYet."""
    import timeline as TL
    cal = B._calendar()
    mixdef = MB.definition(book)
    tkey = _tkey(ledger, t)
    last = L.last_orders(ledger)
    unseen = {r["ticker"] for r in ledger if r["kind"] == "fill" and r["t"] > t}
    marks, ids, _n = mix_marks(book, st, t, end, mixdef, log=log)
    src = id_data()
    models = {}
    todo = [(sl, sid) for sl in mixdef["sleeves"] for sid in sl["names"]]
    beat = time.time()
    late = []
    for i, (sl, sid) in enumerate(todo):
        models.setdefault(sl["name"], {})
        tk = next((k for k, v in ids.items() if v == sid), None)
        if tk is None or tk in unseen:
            continue
        try:
            models[sl["name"]][tk] = _model_at(book, sl, sid, src, end, cal)
        except TL.NotKnownYet as ex:                                  # every model read before the book waits: the word names them all
            late.append(ex)
        if time.time() - beat > 30:                                   # THE MARKER IS THE HEARTBEAT (2026-10-25): the supervisor's probe reads it; a run of hundreds of models says where it is
            mark_round("cycle", t, {book.name: "models %d of %d" % (i + 1, len(todo))}); beat = time.time()
    if late:
        raise TL.NotKnownYet.of(late)
    orders = []
    for tk in sorted(unseen):                                         # FILLED SINCE THAT CLOSE: the rows stand as placed (the same ids; a filled one is a fact the broker never takes twice)
        for od in (last or {}).get("orders", []):
            if od["ticker"] == tk:
                orders.append(B.Order(**od))
    orders += MB.orders(book, st, mixdef, models, marks, tkey, lambda m: log("[%s %s] %s" % (book.name, t, m)))
    if st.status == "removed":
        orders = [B.Order(ticker=p.ticker, side="SELL", type="MOO", level=None, qty=p.qty, why="removed", coid=MB.coid(book, [s["name"] for s in mixdef["sleeves"]].index(p.sleeve), p.ticker, tkey, "removed"), sleeve=p.sleeve) for p in st.positions.values()]
    for o in orders:
        if o.type == "MOO" and o.ticker in marks:
            o.mark = marks[o.ticker]
    return orders, marks, tkey


def derive_orders(book, st, t, end, data, ledger, log=say):
    """THE BOOK'S ORDERS FROM A TRADING DAY'S END (2026-09-29; the day's end 2026-10-11): one derivation for the cycle (t = the trading day
    that just ended - its data reaching its midnight) and for a command between cycles (t = the newest such day, the state as the command
    left it). The data as it stands (`data()`, by the broker's tickers), read as it stood at the end of t. The model's orders, sized
    from the allocation; the drop rule; the book following the model; a name filled since that close kept as placed (the model has
    not seen the fill; the same ids - the entry's children, its entry-day reading and the reconcile's view hang on them); the resize
    a capital move owes every held name (the last capital record with no fill for the name after it - a resize filled, or an entry
    sized from the new allocation, settles it; owed until then, derivation after derivation); every exit sized to what the book will
    surely hold after the next open (the held quantity less a resize sale: the sale and a stop can both fill at the open and leave
    the book flat, never short; a resize buy is not counted on until it fills, when the exits follow); a removed book's positions
    sold at the next open. THE MODEL IS THE ENGINE (2026-10-02, step 4): each name's book strategy run over its data through the end of t
    at the book's candle size (books.alpha) - what rests then and whether it holds; the book follows the model out at the next open (a
    sale when the model is out while the book holds), never in: it buys only at the open after the model's entry became true, and an
    entry it missed is not bought later - it takes the model's next entry. A name's mark is the close of trading day t, read through the door at its
    end. Returns (orders, marks, tkey), tkey the client ids' submission key - unique per derivation from one day."""
    import timeline as TL
    cal = B._calendar()
    src = data()
    door = TL.Door(TL.Clock(end), src, cal)                           # `end`: the moment the day's candle is complete - the book decides on it (derive)
    tkey = _tkey(ledger, t)
    last = L.last_orders(ledger)
    unseen = {r["ticker"] for r in ledger if r["kind"] == "fill" and r["t"] > t}
    cap_i = max((i for i, r in enumerate(ledger) if r["kind"] == "capital"), default=None)
    owed = set()
    if cap_i is not None and st.status == "running":
        touched = {r["ticker"] for r in ledger[cap_i + 1:] if r["kind"] == "fill"}
        owed = {tk for tk in st.positions if tk not in touched}
    marks = {}
    for tk, m in sorted(_marks_of(sorted(set(st.names) | set(st.positions)), door, src, t, end).items()):
        if m is None:
            log("[%s %s] %s: no candle of %s - no orders for it" % (book.name, t, tk, t))
            continue
        marks[tk] = m
    resize = {}                                                       # ticker -> shares at the next open: + a buy, - a sale
    if owed:
        eq = B.equity(st, marks)
        for tk in sorted(owed):
            if tk in marks and tk in st.names:
                target = int(eq / book.slots / marks[tk])
                if target > 0 and target != st.positions[tk].qty:
                    resize[tk] = target - st.positions[tk].qty
    cover = {tk: p.qty + min(0, resize.get(tk, 0)) for tk, p in st.positions.items()}   # what the book surely holds after the next open
    orders = []
    late = []
    for tk in sorted(marks):
        held = st.positions.get(tk)
        if tk in unseen:                                          # FILLED SINCE THAT CLOSE: the rows stand as placed, an exit at the cover
            for od in (last or {}).get("orders", []):
                if od["ticker"] != tk:
                    continue
                if held is not None:
                    if od["side"] == "SELL":
                        od = dict(od, qty=cover[tk])
                    elif od.get("children"):
                        od = dict(od, children=[dict(c, qty=cover[tk]) for c in od["children"]])
                orders.append(B.Order(**od))
            continue
        if held is not None and tk not in st.names:               # THE DROP RULE: a held name that left the list is sold at the next open; the entrant takes the slot on the rule's own entry
            orders.append(B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=held.qty, why="dropped", coid="%s_%s_%s_dropped" % (book.name, tk, tkey)))
            resize.pop(tk, None)
            continue
        try:
            model, model_in = B.alpha(book, tk, src, end, cal)      # THE ENGINE (2026-10-02): what rests at the end of t, whether the model holds then
        except TL.NotKnownYet as ex:                                  # the model at t's end not known yet: every name read before the book waits
            late.append(ex)
            continue
        entering = next((od for od in model if od["side"] == "BUY" and od["type"] == "MOO"), None)   # the model enters at the next open (the one reading, 2026-09-30)
        leaving = any(od["side"] == "SELL" and od["type"] == "MOO" for od in model)   # the model sells at the next open
        if held is not None and held.qty > 0 and not model_in and entering is not None and st.status != "removed":   # THE BOOK ALREADY HOLDS WHAT THE MODEL BUYS AT THE NEXT OPEN (2026-09-30): from that open on the two are the same position - the book keeps it and carries the entry's exits on the held quantity; a stop from the fill is set from this close's mark, the nearest known price to that open (the model's is from the open itself; the next close re-sets it from the model's peak), a level exit at its level
            for c in entering.get("children") or []:
                lvl = c["level"] if c.get("level") is not None else max(marks[tk] * (1 - c["pct"]), c.get("floor") or 0.0)
                orders.append(B.Order(ticker=tk, side="SELL", type=c["type"], level=lvl, qty=cover[tk], why=c["why"], pct=c.get("pct"), floor=c.get("floor"), coid="%s_%s_%s_%s" % (book.name, tk, tkey, c["why"].replace("-", ""))))
            log("[%s %s] %s: the model buys at the next open, the book already holds %d - kept, the entry's exits on it" % (book.name, t, tk, held.qty))
            continue
        if held is not None and held.qty > 0 and not model_in and st.status != "removed":   # THE BOOK FOLLOWS THE MODEL (2026-09-29): the model is out at this close (its entry day judged by the close, or a stop it reached that the broker did not) - out at the next open; the model's next buy rests from the following close
            orders.append(B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=held.qty, why="follow", coid="%s_%s_%s_follow" % (book.name, tk, tkey)))
            resize.pop(tk, None)
            log("[%s %s] %s: the model is out at this close, the book still holds %d - sold at the next open (follow)" % (book.name, t, tk, held.qty))
            continue
        if held is None and model_in and not leaving and st.status == "running":  # AN ENTRY THE BOOK MISSED IS NOT TAKEN LATER: the model's entry belongs to the close its condition became true, the buy to the next open; the book was not in then (not running, paused, no order, no slot or cash) - nothing for the name until the model's next entry
            log("[%s %s] %s: the model has held it since before this close and the book was not in at its entry - not bought late; the book takes the model's next entry" % (book.name, t, tk))
            continue
        for od in model:
            if od["side"] == "SELL":
                if held is None:
                    continue                                      # the reader is in on price alone; the book never bought (no slot) - nothing to sell
                qty = cover[tk]
            else:
                if st.status != "running" or held is not None:
                    continue                                      # paused / removed: no new entries
                qty = B.allocation(book, st, tk, marks[tk] if od["type"] == "MOO" else od["level"], marks)   # a market-on-open has no level: sized at the mark (2026-09-30)
                if qty <= 0:
                    continue
            ch = [dict(c, qty=qty) for c in (od.get("children") or [])]
            orders.append(B.Order(ticker=tk, side=od["side"], type=od["type"], level=od["level"], qty=qty, why=od["why"], pct=od.get("pct"), floor=od.get("floor"), children=ch, coid="%s_%s_%s_%s" % (book.name, tk, tkey, od["why"].replace("-", ""))))
    if late:
        raise TL.NotKnownYet.of(late)
    for tk, delta in sorted(resize.items()):                          # THE RESIZE OWED (the capital command, 2026-09-28/29): every held name to its slice at the next open - more when the allocation rose, less when it fell
        if delta > 0:
            orders.append(B.Order(ticker=tk, side="BUY", type="MOO", level=None, qty=delta, why="resize", coid="%s_%s_%s_resize" % (book.name, tk, tkey)))
        else:
            orders.append(B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=-delta, why="resize", coid="%s_%s_%s_resize" % (book.name, tk, tkey)))
        log("[%s %s] resize %s: %d -> %d shares at the open" % (book.name, t, tk, st.positions[tk].qty, st.positions[tk].qty + delta))
    if st.status == "removed":
        orders = [B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=p.qty, why="removed", coid="%s_%s_%s_removed" % (book.name, tk, tkey)) for tk, p in st.positions.items()]
    for o in orders:                                                  # THE CLOSE A NEXT-OPEN ORDER WAS DECIDED AT (2026-10-03): its trail child sits under it at IBKR until the fill is known (books.ibkr_rows)
        if o.type == "MOO" and o.ticker in marks:
            o.mark = marks[o.ticker]
    return orders, marks, tkey


def stands(book, root, at):
    """WHERE THE BOOK STANDS (THE BOOK'S ROUND), read at the moment `at` (a ledger stamp): the day of _stands over the ledger's replay."""
    return _stands(L.replay(book.name, book.capital, L.read(root, book.name)), at)[0]


def _stands(st, at):
    """THE DAY A BOOK STANDS AT, and the moment it ends: the trading day after its last closed day (the replay's `closed`: its newest
    decision's close or undecided day - the ledger's word, never a clock's day nor another record's date) - the day holding the first open
    after that day's end; a book that has closed no day, the newest day ended by the first open after the moment `at` - the newest ended
    day whose next open has not passed, else the day in session (nothing is written of the days before the book could act)."""
    cal = B._calendar()
    size = XT.size_named(1, "day")
    if st.closed is None:
        o = XT.next_session(cal, XT.stamped(at))[0]
        return XT.newest_ended(cal, o), XT.ended_by(cal, o, size)[1]
    e = day_end(st.closed)
    return B.open_for(e), XT.span(cal, XT.next_session(cal, e)[0], size)[1]


def _passed(end, at):
    """Has the next open after a day's end (`end`) passed at the moment `at`? Only an ended day has a next open behind it; past its end the
    window says (books.window, the one owner of the question)."""
    if XT.stamped(at) < end:
        return False
    try:
        B.window(end, at)
    except B.Late:
        return True
    return False


def _theirs(broker, others):
    """The broker's positions less what the other books on the account hold (SEVERAL BOOKS ON ONE ACCOUNT, 2026-09-28): this book's."""
    theirs = {tk: q - (others or {}).get(tk, 0) for tk, (q, _px) in broker.positions().items()}
    return {tk: q for tk, q in theirs.items() if q}


def _decision(book, st, t, end, data, root, names_of=None):
    """THE DECISION OF t, READ WHOLE BEFORE ANY OF ITS RECORDS IS WRITTEN (A BOOK DECIDES WHEN WHAT IT READS IS KNOWN): a mix book's money
    (the night's interest, the reset when due), the pick (a book of one strategy; its entrants are read by the derivation), the orders -
    each record held here, the state replayed over them, the one derivation over that state. A read not known yet raises
    timeline.NotKnownYet with nothing written. Returns (records, words to say, the state over them, orders, marks)."""
    ledger = L.read(root, book.name)
    recs, said_ = [], []
    if book.mix is not None:
        recs += mix_money(book, st, t, end, root, log=said_.append)
    if book.mix is None and st.status != "removed" and B.is_pick_date(book, t, st.picked_on):
        names = _broker_names(B.universe(book, end, names_of or picks.names_of), t)   # a rule list's names as of that moment, walk-forward (library/picks.py); the ledger keeps the broker's words
        was = set(st.names)
        recs.append({"t": t, "kind": "pick", "names": names})
        said_.append("[%s %s] picked %d names%s%s" % (book.name, t, len(names), (" · in: " + ", ".join(sorted(set(names) - was))) if set(names) - was else "", (" · out: " + ", ".join(sorted(was - set(names)))) if was - set(names) else ""))
    st = L.replay(book.name, book.capital, ledger + recs)
    orders, marks, _tkey_ = derive(book, st, t, data, ledger + recs, log=said_.append)   # the one derivation (derive: the book's kind) - the cycle's here, a command's between cycles (rederive)
    return recs, said_, st, orders, marks


def cycle(book, broker, data, root, at, names_of=None, log=say, others=lambda: {}):
    """ONE BOOK'S STEP OF THE ROUND (THE BOOK'S ROUND) at the moment `at` (a ledger stamp: the moment its orders go to the broker): it moves
    on (move_on: every day whose next open has passed closed, its facts first), then decides the day it stands at once that day has ended -
    the day's fills taken in, the holdings against the broker's (`others`: what the account's other books hold, asked here), the decision
    read whole and only then written, its orders written before they are sent. A day not ended: nothing to decide ("done already"). THE ONE
    DOOR TO A HALT: a books.Halt - the book's own contradiction - goes to halt_book. THE ONE WAIT: every other exception is said by wait,
    nothing of the decision written, the next round reads again. Returns a word."""
    where = {}
    return door(book, root, at, lambda: _cycle(book, broker, data, root, at, names_of, log, others, where), log, lambda: where.get("t"))


def door(book, root, at, work, log=say, t=lambda: None):
    """A BOOK'S DOOR (THE BOOK'S ROUND): everything a round does for one book - the making of its broker included - is `work` passed through
    here. A books.Halt (the book's own contradiction) goes to the one door to a halt (halt_book); every other exception is the one wait (`t`:
    the day it was met at, when known). One book's trouble delays that book alone; the round goes on to the next. Returns the word."""
    try:
        return work()
    except B.Halt as h:
        return halt_book(root, book, h, at, log)
    except Exception as ex:
        return wait(book, t(), ex, root, log)


def _cycle(book, broker, data, root, at, names_of, log, others, where):
    st = L.load_state(root, book.name, book.capital, log=log)
    if st.status == "removed" and not st.positions:              # REMOVED IS THE TRADER'S UNTIL FLAT (2026-10-02): its sells at the next open are placed and settled; gone once it holds nothing
        return "removed"
    moved = move_on(book, broker, data, root, at, others, log=log)
    st = L.replay(book.name, book.capital, L.read(root, book.name))
    t, end = _stands(st, at)                                          # the day it stands at, and the moment its candle is complete: the pick and the next open are judged from it
    where["t"] = t
    if XT.stamped(at) < end:
        if moved:
            return "late" if moved[-1] == "late" else "never decided: " + moved[-1]
        return "halted already" if st.status == "halted" else "done already"
    # 2. settle: what filled on t
    ledger0 = L.read(root, book.name)
    for f in broker.settle(t):
        L.append(root, book.name, _fill_rec(book, f, ledger0, t))
        log("[%s %s] fill %s %d %s @ %.4f (%s)" % (book.name, t, f.side, f.qty, f.ticker, f.price, f.why))
    slips_owed(book, end, data, root, log)
    st = L.replay(book.name, book.capital, L.read(root, book.name))
    if st.status == "halted":
        return "halted already"                                  # A HALTED BOOK'S CLOSE IS ASKED EVERY ROUND UNTIL IT IS RESUMED (no memory between rounds): its fills settled, nothing else; its day is closed by move_on when its next open passes
    mine = st.by_ticker()                                             # by ticker: a mix book's lots of one name summed - the broker's own view (2026-10-25)
    theirs = _theirs(broker, others())
    if mine != theirs:                                            # ONE RULE FOR THE POSITIONS (2026-10-03): the cycle never decides on positions the broker does not show - the close waits
        log("[%s %s] positions differ: ledger %s, broker %s - the close waits; the reconcile's rule decides (the view's lag allowed, halted the second round)" % (book.name, t, mine, theirs))
        return "positions differ - waiting"
    # 3.-4. THE DECISION, READ WHOLE BEFORE ANY OF ITS RECORDS IS WRITTEN; the window is move_on's at this same moment: a day whose next open has passed is closed before it is reached here
    recs, said_, st, orders, marks = _decision(book, st, t, end, data, root, names_of)
    for r in recs:
        L.append(root, book.name, r)
    for m in said_:
        log(m)
    _WAIT_SAID.pop(book.name, None)
    if st.status == "removed":
        broker.cancel(list(st.positions))
    orders = veto(book, st, orders, marks)                            # 5. risk: the veto - a books.Halt goes to the one door
    # 6. the ledger first, then the broker
    _written_then_sent(book, broker, root, t, end, orders, at, log)
    return "ok"


def _written_then_sent(book, broker, root, t, end, orders, at, log):
    """A DECISION OF t: its orders record first (from t, at `at`, for the open after t's end), then the broker - THE PLACE DOOR: a failure
    there is never a halt, the orders stand in the ledger and reach the broker from it (an IBKR book by the reconcile, the simulator rebuilt
    from the ledger at its next ask) - then done; the day is closed by the record. The cycle's decision and a late day's empty one alike."""
    L.append(root, book.name, {"t": t, "kind": "orders", "from": t, "at": at, "for": B.open_for(end), "orders": [B.to_dict(o) for o in orders]})
    try:
        broker.place(t, orders, at)
    except NotAcceptedYet as ex:                                  # NOT YET, NOT A FAILURE (2026-10-02, the 2026-09-30 halt): the orders stand in the ledger; the reconcile places them again next round
        log("[%s %s] %s - the orders stand in the ledger; the reconcile places them again next round" % (book.name, t, ex))
    except Exception as ex:
        word, kind = waits(ex, t)
        if kind is not None:
            trouble(root, book.name, kind, word)
        log("[%s %s] the orders were not placed (%s) - they stand in the ledger and reach the broker from it" % (book.name, t, word))
    else:
        for o in orders:
            log("[%s %s] rests %s %s %d %s @ %s%s" % (book.name, t, o.why, o.side, o.qty, o.ticker, ("%.4f" % o.level) if o.level is not None else "open", (" trail %.3f%%" % (100 * o.pct)) if o.pct else ""))
    L.append(root, book.name, {"t": t, "kind": "done"})
    L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
    _decided_said(book, root)


def move_on(book, broker, data, root, at, others, log=say):
    """MOVE ON, ONE DAY AT A TIME (THE BOOK'S ROUND): while the next open after the day the book stands at has passed at the moment `at`
    (_passed: books.window), that day is closed and the book stands at the next - its facts first (the broker's fills of its session, each
    dated by its own session, and the slips they owe), then one of the two answers below. A day is closed before any fact of a later session
    enters the ledger. What is known is asked now, with NO MEMORY BETWEEN ROUNDS (a fresh process writes the same): a halted book
    "halted: <its halt's reason>"; else the decision's reads asked again - the close's candles (the names not known kept, as `unknown`),
    the broker's holdings against the ledger's - the wait's own words; all known, the day was simply not reached: its late decision. The
    alert of a day never decided (rounds.said under the book's name) stands for every reason but a halt (a halted book has its own), until
    the next close is decided.
    A removed and flat book is gone. A read that fails while the facts are taken in ends the move there (the caller's wait): what is
    written stands, the next round moves on. Returns the words of the days closed."""
    import rounds
    import timeline as TL
    out = []
    while True:
        recs = L.read(root, book.name)
        st = L.replay(book.name, book.capital, recs)
        if st.status == "removed" and not st.positions:
            return out
        t, end = _stands(st, at)
        if not _passed(end, at):
            return out
        for f in broker.settle(t):
            L.append(root, book.name, _fill_rec(book, f, recs))
            log("[%s %s] fill %s %d %s @ %.4f (%s)" % (book.name, f.t, f.side, f.qty, f.ticker, f.price, f.why))
        slips_owed(book, end, data, root, log)
        st = L.replay(book.name, book.capital, L.read(root, book.name))
        # A DAY PAST ITS WINDOW, ONE PLACE, TWO ANSWERS (each the owner's sentence, kept as it stands):
        # (a) the decision could not be MADE - its reads not known in time, the book halted, an error, the broker not askable, holdings the
        #     broker does not show: "undecided" with its why; nothing is sent and nothing is cancelled (books.Halt's own sentence, "halted
        #     until resumed"; the close recorded as never decided, nothing sent).
        # (b) the decision could be made and no round reached it before the next open: books.Late's own sentence - "none is placed, the set
        #     placed before is replaced by nothing, and the book decides again at the next close" - an orders record with no orders, from
        #     that day, said late: a decision record, so the day is closed by it.
        rec, late = {"t": t, "kind": "undecided"}, None
        if st.status == "halted":
            rec["why"] = "halted: %s" % st.reason
        else:
            try:
                made = _decision(book, st, t, end, data, root)
                mine, theirs = st.by_ticker(), _theirs(broker, others())
                if mine != theirs:
                    rec["why"] = "positions differ: ledger %s, broker %s" % (mine, theirs)
                else:
                    late = made
            except TL.NotKnownYet as ex:
                rec["why"] = waits(ex, t)[0]
                rec["unknown"] = [{"name": str(u["name"]), "size": str(u["size"]), "known": int(u["known"]), "asked": int(u["asked"])} for u in ex.unknown]
            except Exception as ex:
                rec["why"] = waits(ex, t)[0]
        if late is not None:
            recs_, said_, st_, _orders, _marks = late
            for r in recs_:
                L.append(root, book.name, r)
            for m in said_:
                log(m)
            _WAIT_SAID.pop(book.name, None)
            if st_.status == "removed":
                broker.cancel(list(st_.positions))
            try:
                B.window(end, at)
            except B.Late as ex:
                log("[%s %s] late: %s" % (book.name, t, ex))
            _written_then_sent(book, broker, root, t, end, [], at, log)
            out.append("late")
            continue
        L.append(root, book.name, rec)
        L.append(root, book.name, {"t": t, "kind": "done"})
        L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
        _WAIT_SAID.pop(book.name, None)
        why = "the close of %s was never decided: %s" % (t, rec["why"])
        if st.status != "halted":
            rounds.said(book.name, why, state=_rounds_state(root))
        log("[%s %s] %s" % (book.name, t, why))
        out.append(rec["why"])


NOT_KNOWN = "not known yet"                                       # the cycle's word while the book waits on its decision of the day it stands at
_WAIT_SAID = {}                                                   # the log's memory of each waiting book's word: said when it changes, not every round


def waiting_on(word):
    """IS THE BOOK WAITING ON ITS DECISION BECAUSE WHAT IT READS IS NOT KNOWN YET? Its cycle's word says so."""
    return str(word or "").startswith(NOT_KNOWN)


def waits(ex, t=None):
    """THE ONE WAIT'S WORDS (THE BOOK'S ROUND: everything that is not the book's own contradiction can only delay it), for an exception met
    in a book's step: (words, the trouble's kind or None). A close not known yet (timeline.NotKnownYet), the broker not answering (named
    by the broker's own client: brokers.base.BrokerDidNotAnswer), an account-mate's trouble (account.Waiting) are foreseen - kind None;
    anything else is an error nobody foresaw, "an error: <Type>: <text>", of the kind trouble_kind names - its caller writes the trouble
    file, so the supervisor alerts each round until it clears."""
    import timeline as TL
    if isinstance(ex, TL.NotKnownYet):
        return "%s: %s's close: %s" % (NOT_KNOWN, t, ex.words()), None
    if isinstance(ex, BrokerDidNotAnswer):
        return "the broker did not answer: %s" % str(ex)[:300], None
    if isinstance(ex, A.Waiting):
        return "waits: %s" % ex, None
    return "an error: %s: %s" % (type(ex).__name__, str(ex)[:400]), trouble_kind(ex)


def trouble_kind(ex):
    """THE KIND OF AN ERROR NOBODY FORESAW, decided where it is caught: a ledger that cannot be replayed is the ledger's own fact
    (ledger.Unreplayable, raised where the replay meets it); every other is an error - Orchard's own code, or a broker answer it does
    not know. One definition: the wait and the fills round ask it."""
    return "ledger" if isinstance(ex, L.Unreplayable) else "error"


def wait(book, t, ex, root, log=say):
    """THE ONE WAIT: the book's step met trouble from outside it (waits: its words) - nothing of the decision is written, the words are said
    when they change, an error nobody foresaw is written where the supervisor reads it (trouble), and the next round reads again. Returns
    the words."""
    word, kind = waits(ex, t)
    if kind is not None:
        trouble(root, book.name, kind, word)
    if _WAIT_SAID.get(book.name) != word:
        _WAIT_SAID[book.name] = word
        log("%s %s - waits, nothing written; the next round reads again" % ("[%s %s]" % (book.name, t) if t else "[%s]" % book.name, word))
    return word


def _decided_said(book, root):
    """A CLOSE DECIDED ENDS THE ALERT OF ONE NEVER DECIDED (rounds.said under the book's name, in the state its ledgers are under) - written
    only when it stands."""
    import rounds
    if book.name in rounds.failing(_rounds_state(root)):
        rounds.said(book.name, None, state=_rounds_state(root))


def _rounds_state(root):
    """THE STATE A BOOK'S ROUND WORD IS KEPT IN: the one its ledgers are under, never the process's default. The books folder of an
    instance's state (paths.books_dir(S): S/state/books) keeps its words in S - the live loop's are where the supervisor reads them
    (paths.STATE/rounds); any other folder of books (a rig's) keeps them in itself, so a rig's book can never say a word into the live
    instance's state."""
    r = Path(root).resolve()
    if r.name == "books" and r.parent.name == "state" and _paths.books_dir(r.parent.parent).resolve() == r:
        return r.parent.parent
    return r


def round_close():
    """THE ROUND'S DAY FOR ITS MARKER: the calendar's newest trading day ended by now (exchange_time.newest_ended) - each book's own day is
    where it stands (stands). None before the calendar's first."""
    return XT.newest_ended(B._calendar(), XT.inst(XT.now()))


_SESSION_SAID = {"word": None, "at": 0.0}


def gateway_ready(books_, log=say, fact=None):
    """For any IBKR book: the broker session's fact says ready (the owner, app/gateway.py --own, logs in and keeps it; nothing
    here logs in, tickles or probes). Not ready is said when its word changes and every half hour while it lasts; the IBKR books
    wait with their orders at IBKR untouched; the sim books run regardless."""
    if not any(b.mode in ("ibkr-paper", "ibkr-live") for b in books_):
        return True
    f = fact if fact is not None else SESSION.read()
    if SESSION.ready(f):
        _SESSION_SAID["word"] = None
        return True
    word = SESSION.phrase(f); now = time.time()
    if word != _SESSION_SAID["word"] or now - _SESSION_SAID["at"] > 1800:
        log("session: not ready - %s" % word)
        _SESSION_SAID["word"] = word; _SESSION_SAID["at"] = now
    return False


def fills_round(books_, brokers, root, broker_of=None, log=say, gw=True, *, at):
    """FILLS ENTER THE LEDGER AS THEY ARRIVE: between cycles, every running IBKR book asks its broker for the
    executions not yet reported and appends them - the state follows (positions, cash, the snapshot). Decisions, the reconcile and
    the done mark stay at the cycle, which then finds nothing new to settle. A MIRROR (2026-09-29) settles the same way from the
    day's minutes so far - its fills enter as the minute that made them arrives; it needs no session (gw=False leaves only the
    IBKR books waiting). The day asked is the day the book stands at (stands, at the moment `at`); the records that are not facts of a
    session (the reconcile's notes) carry it, an unknown fee's note too; a fill carries its own session's date (_fill_rec from the broker's
    fill). Returns {book: fills appended}."""
    broker_of = broker_of or (lambda bk: make_broker(bk, brokers, root))
    out = {}
    for book in books_:
        if B.is_mirror(book):
            try:
                t = stands(book, root, at)
                st = L.replay(book.name, book.capital, L.read(root, book.name))
                if st.status == "removed" and not st.positions:
                    continue                                          # the book is gone (removed and flat)
                n = 0; whys = []
                ledger0 = L.read(root, book.name)
                for f in broker_of(book).settle(t):
                    L.append(root, book.name, _fill_rec(book, f, ledger0))
                    log("[%s %s] fill %s %d %s @ %.4f (%s) - as the minute came" % (book.name, f.t, f.side, f.qty, f.ticker, f.price, f.why)); n += 1; whys.append(f.why)
                if "resize" in whys:                              # A RESIZE FILLED (2026-09-29): the record's exits follow the new quantity
                    stR = L.replay(book.name, book.capital, L.read(root, book.name))
                    rederive(book, stR, root, t, brokers, at, stR.decided, log=log)
                if n:
                    L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
                out[book.name] = n
            except B.Halt as h:                                       # the book's own contradiction, wherever met: the one door
                halt_book(root, book, h, at, log)
            except Exception as ex:
                log("[%s] fills: %s: %s - next round" % (book.name, type(ex).__name__, str(ex)[:200]))
            continue
        if book.mode not in ("ibkr-paper", "ibkr-live") or not gw:
            continue
        try:
            t = stands(book, root, at)
            st = L.replay(book.name, book.capital, L.read(root, book.name))
            if st.status == "removed" and not st.positions:      # removed and flat: gone; removed and holding: its sells are settled and reconciled like any book's (2026-10-02)
                continue                                          # FILLS ARE FACTS (2026-09-28): a paused or halted book still settles what the broker did under its ids (the flatten that ends a halt arrives this way); only a removed book is done
            n = 0; whys = []
            ledger0 = L.read(root, book.name)
            for f in broker_of(book).settle(t):
                L.append(root, book.name, _fill_rec(book, f, ledger0))
                log("[%s %s] fill %s %d %s @ %.4f (%s) - as it arrived" % (book.name, f.t, f.side, f.qty, f.ticker, f.price, f.why)); n += 1; whys.append(f.why)
            n += fees_learned(root, book, broker_of(book), at, log)
            if "resize" in whys:                                  # A RESIZE FILLED (2026-09-29): the exits follow the new quantity - derived again, matched by this round's reconcile
                stR = L.replay(book.name, book.capital, L.read(root, book.name))
                rederive(book, stR, root, t, brokers, at, stR.decided, log=log)
            if n:
                L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
            out[book.name] = n
            if hasattr(broker_of(book), "resting"):                # THE RECONCILE ROUND (2026-09-29): after the fills, the orders and the positions against the broker
                try:
                    if hasattr(broker_of(book), "order_ends"):
                        opening_orders(book, broker_of(book), root, at, log)
                    word = reconcile_book(book, broker_of(book), root, t, A.others_holdings(books_, root, book), log, traded=traded_today(books_, root, book, t), at=at)
                    if word and word != "in sync":
                        out[book.name + ":sync"] = word
                except A.Waiting as w:
                    log("[%s] waits: %s" % (book.name, w))
                    out[book.name + ":sync"] = "waiting"
        except B.Halt as h:                                           # the book's own contradiction, wherever met: the one door
            halt_book(root, book, h, at, log)
        except BrokerDidNotAnswer as ex:                              # the broker did not answer (its client names it): said, asked again next round - no trouble file
            log("[%s] fills: the broker did not answer - %s - next round" % (book.name, str(ex)[:160]))
        except Exception as ex:
            log("[%s] fills: %s: %s - next round" % (book.name, type(ex).__name__, str(ex)[:200]))
            trouble(root, book.name, trouble_kind(ex), "fills: %s: %s" % (type(ex).__name__, str(ex)[:400]))
    return out


def fees_learned(root, book, broker, at, log=say):
    """A FACT LEARNED LATER (2026-09-26): a fill recorded without its fee (the ones before fees were read) gets ONE fee record when the
    broker's execution list shows the commission - matched by client id, side, quantity and price on the same day; an execution already
    carrying a fee record, or a fill recorded with its fee, is left alone; one beyond the broker's reach at the moment `at` gets one note
    of an unknown fee, dated the day the book stands at. Returns the records appended."""
    if not hasattr(broker, "executions"):
        return 0
    recs = L.read(root, book.name)
    have = {r.get("exec") for r in recs if r["kind"] == "fee"}
    keyed = {(r.get("coid"), r.get("side"), int(r.get("qty") or 0), round(float(r.get("price") or 0), 6)) for r in recs if r["kind"] == "fee"}   # a fee record answers its fill by client id, side, quantity and price - with or without an execution id
    bare = [r for r in recs if r["kind"] == "fill" and "fee" not in r and (r.get("coid"), r["side"], int(r["qty"]), round(float(r["price"]), 6)) not in keyed]
    if not bare:
        return 0
    n = 0
    exs = broker.executions(3)                                        # THE BROKER'S REACH (2026-09-29): its execution list answers three days back; asked for seven it answered nothing
    for e in exs:
        if e["id"] in have or not e["fee"]:
            continue
        hit = next((r for r in bare if r.get("coid") == e["coid"] and r["side"] == e["side"] and int(r["qty"]) == e["qty"] and abs(float(r["price"]) - e["price"]) < 1e-6 and r["t"] == e["t"]), None)
        if hit is None:
            continue
        bare.remove(hit)
        L.append(root, book.name, {"t": e["t"], "kind": "fee", "exec": e["id"], "coid": e["coid"], "ticker": e["ticker"], "side": e["side"], "qty": e["qty"], "price": e["price"], "fee": e["fee"]})
        log("[%s %s] fee $%.2f learned for %s %d %s @ %.4f" % (book.name, e["t"], e["fee"], e["side"], e["qty"], e["ticker"], e["price"])); n += 1
    import datetime as _dt
    asked = XT.wall(XT.stamped(at))[:10]                              # the exchange date of the moment asked: the reach is the broker's, counted from now
    for r in list(bare):                                              # A FILL BEYOND THE BROKER'S REACH (2026-09-29): its fee will never be listed - recorded once as unknown, so the round is quiet after
        try:
            age = (_dt.date.fromisoformat(asked) - _dt.date.fromisoformat(r["t"])).days
        except Exception:
            age = 0
        if age > 3:
            bare.remove(r)
            L.append(root, book.name, {"t": stands(book, root, at), "kind": "fee", "exec": None, "coid": r.get("coid"), "ticker": r["ticker"], "side": r["side"], "qty": int(r["qty"]), "price": float(r["price"]), "fee": None, "note": "no execution listed by the broker within its three-day reach"})
            log("[%s] fee unknown for %s %d %s @ %.4f on %s: beyond the broker's reach - recorded once" % (book.name, r["side"], int(r["qty"]), r["ticker"], float(r["price"]), r["t"])); n += 1
    if not n:                                                         # THE LOOP SAYS WHY IT DID NOTHING (once per situation): bare fills remain and no execution matched
        msg = "[%s] fees: %d fill records without a fee; IBKR lists %d executions, %d with a commission%s" % (book.name, len(bare), len(exs), sum(1 for e in exs if e["fee"]),
              ("; IBKR's execution fields: " + ", ".join(exs[0].get("fields", []))) if exs and not any(e["fee"] for e in exs) else "")
        if _FEES_SAID.get(book.name) != msg:
            _FEES_SAID[book.name] = msg; log(msg)
    return n


_FEES_SAID = {}


def traded_today(books_, root, book, t):
    """THE ACCOUNT'S NAMES TRADED TODAY (2026-09-30): every name any IBKR book on this book's account filled on date t, this book's own
    included. IBKR's positions view lags its executions by minutes, and the attribution (the account less the mates' ledgers) lands a
    mate's sale still showing on THIS book's side: one book sold a name at 00:10, the view still held 5, its mate saw that name (0, 5)."""
    out = set()
    for b in books_:
        if b.mode != book.mode or b.mode not in ("ibkr-paper", "ibkr-live"):
            continue
        for r in L.read(root, b.name):
            if r["kind"] == "fill" and r["t"] == t:
                out.add(r["ticker"])
    return out


def replaceable(intent, names, filled, held, judged=(), fills=None):
    """A NAME'S SET, PLACED AGAIN (2026-09-29): the intent's orders for these names as they can be placed now. An order that filled is
    not placed again (a parent placed twice buys twice); its children stand alone as the position's exits under their own client ids,
    at the intent's quantity within what is held (the reconcile's expected rows still match); the children of an entry judged for
    the day are off. A partly filled parent goes for its remaining quantity."""
    out = []
    for od in intent:
        if od["ticker"] not in names:
            continue
        done = filled.get(od["coid"], 0)
        if done >= int(od["qty"]):
            if od["coid"] in judged:
                continue
            q = held.get(od["ticker"], 0)
            for r in B.ibkr_rows(od, fill=(fills or {}).get(od["coid"])):
                if r["parent"] is not None and q > 0:
                    out.append(B.Order(ticker=od["ticker"], side=r["side"], type="STP", level=r["level"], qty=min(int(r["qty"]), q), why=r["why"], coid=r["coid"]))
            continue
        out.append(B.Order(**dict(od, qty=int(od["qty"]) - done)) if done else B.Order(**od))
    return out


def resent_coid(coid):
    """The client id of an order sent in an opening order's place: one client id per submission, its why still last."""
    head, why = coid.rsplit("_", 1)
    return head + "r_" + why


def opening_orders(book, broker, root, at, log=say):
    """THE PAPER BOOK AT A LATE OPEN (2026-11-04, from a trace of 11-02: IBKR's paper side cancels an opening order ~30 s after the bell when the name's auction has
    not printed; a real account's waits for it): the last orders record's opening orders past their bell, unfilled in the ledger and with no end recorded, are read at IBKR. An end is
    written to the ledger with IBKR's reason. A cancel by its system for a late auction is answered once with a market order for the day, the ledger first and then the broker: a failure
    between them leaves an order of unknown state and never a second one, and resent orders are IBKR's to finish (reconcile.standing). Any other end (a cancel of ours has no system's
    reason) is only said, as is one read after the session's close. A halted book sends nothing; a book not running sends no buy. Returns whether IBKR still works one of them."""
    recs = L.read(root, book.name)
    last = L.last_orders(recs)
    if last is None or "at" not in last:
        return False
    bell, shut = XT.next_session(XT.Calendar.xnys(), XT.stamped(last["at"]))   # the session a next-open order placed at that moment belongs to: its open and its close
    now = XT.stamped(at)
    if now < bell:
        return False
    filled = {r.get("coid") for r in recs if r["kind"] == "fill"}
    over = {r["coid"] for r in recs if r["kind"] == "order_end"}
    todo = [od for od in last["orders"] if od["type"] == "MOO" and od["coid"] not in filled and od["coid"] not in over]
    if not todo:
        return False
    words = broker.order_ends([od["coid"] for od in todo])
    st = L.replay(book.name, book.capital, recs)
    working = False
    for od in todo:
        w = words.get(od["coid"])
        if w is None or w["filled"]:
            continue                                                  # no word, or filled: the executions say which
        if w["status"].lower() not in ("cancelled", "inactive"):
            working = True
            continue
        L.append(root, book.name, {"t": last["for"], "kind": "order_end", "coid": od["coid"], "ticker": od["ticker"], "side": od["side"], "qty": od["qty"], "status": w["status"], "reason": w["reason"], "at": at})
        log("[%s %s] %s %d %s: IBKR ended its opening order (%s)" % (book.name, last["for"], od["side"], od["qty"], od["ticker"], w["reason"] or w["status"]))
        if not w["late_open"]:
            continue
        if now >= shut or st.status == "halted" or (st.status != "running" and od["side"] == "BUY"):
            log("[%s %s] %s not sent again: %s" % (book.name, last["for"], od["ticker"], "the session is over" if now >= shut else "the book is " + st.status))
            continue
        order = dict(od, type="MKT", coid=resent_coid(od["coid"]))
        L.append(root, book.name, {"t": last["for"], "kind": "resend", "of": od["coid"], "order": order, "reason": w["reason"], "at": at})
        try:
            broker.send(last["for"], B.Order(**order))
            log("[%s %s] sent again at the market: %s %d %s" % (book.name, last["for"], od["side"], od["qty"], od["ticker"]))
        except Exception as ex:
            L.append(root, book.name, {"t": last["for"], "kind": "resend_failed", "of": od["coid"], "reason": "%s: %s" % (type(ex).__name__, str(ex)[:300]), "at": at})
            log("[%s %s] %s: the market order's sending failed, its state not known, never sent twice: %s" % (book.name, last["for"], od["ticker"], str(ex)[:200]))
    return working


def slips_owed(book, end, data, root, log=say):
    """A RE-SENT FILL'S SLIP AGAINST THE OFFICIAL OPEN (2026-11-04): each order sent in an opening order's place, filled and with no slip recorded, whose session's candle the data holds as
    of the moment `end`: the mean of its fills against that candle's open, % - positive is worse: paid above it, or sold below it. A record, once."""
    recs = L.read(root, book.name)
    done = {r["coid"] for r in recs if r["kind"] == "slip"}
    owed = [r for r in recs if r["kind"] == "resend" and r["order"]["coid"] not in done]
    if not owed:
        return
    import timeline as TL
    door = TL.Door(TL.Clock(end), data(), XT.Calendar.xnys())
    for r in owed:
        od = r["order"]
        fills = [f for f in recs if f["kind"] == "fill" and f.get("coid") == od["coid"]]
        if not fills:
            continue
        sent_at = XT.stamped(r["at"])
        bars = door.candles(od["ticker"], XT.size_named(1, "day"))
        bar = next((bars[i] for i in range(len(bars) - 1, -1, -1) if bars[i]["t"] <= sent_at < bars[i]["t_end"]), None)
        if bar is None or not bar["o"]:
            continue
        qty = sum(int(f["qty"]) for f in fills)
        price = sum(int(f["qty"]) * float(f["price"]) for f in fills) / qty
        slip = (price / float(bar["o"]) - 1.0) * 100.0 * (1.0 if od["side"] == "BUY" else -1.0)
        L.append(root, book.name, {"t": r["t"], "kind": "slip", "coid": od["coid"], "ticker": od["ticker"], "open": float(bar["o"]), "price": price, "slip": slip})
        log("[%s %s] %s %d %s: filled %.4f against the official open %.4f: %+.2f %%" % (book.name, r["t"], od["side"], qty, od["ticker"], price, float(bar["o"]), slip))


WATCH_SECS = 5                                                         # how often IBKR's word is read while it works an opening order past its bell
QUEUE_NAP_SECS = 1                                                     # how often the books' queues are read while waiting: a press is taken by a round begun within about a second, so it is answered within the round's own seconds


def untaken(root, book):
    """How many lines of a book's queue the trader has not taken (ledger.pending_commands, the count against the ledger's cmd records)."""
    return len(L.pending_commands(root, book.name, L.read(root, book.name)))


def between_rounds(books_, brokers, root, left=None, log=say, sleep=time.sleep):
    """THE WAIT BETWEEN ROUNDS (2026-11-04, THE PAPER BOOK AT A LATE OPEN: a cancel answered at the next round was minutes late): a round's wait, woken at the bell, and while IBKR works an
    opening order its word is read at once and again, so a late auction's cancel is answered within seconds. The rounds keep everything else.
    A COMMAND IS TAKEN WHEN IT ARRIVES (2026-12-12): the wait ends when a book's queue holds an untaken line the round just ended did not leave there -
    `left`, per book, the untaken lines its taking left (act_commands); a book that taking did not reach, what this wait first reads - so a line
    written while the round was in its last steps ends the wait at once, and a line the round could not take (an unknown command, a taking that
    failed) never makes the rounds run back to back. The queues are read every QUEUE_NAP_SECS; IBKR's word at the bell and every WATCH_SECS as before."""
    cal = XT.Calendar.xnys()
    end = XT.now_ns() + ROUND_SECS * XT.NS
    since = dict(left or {})
    watch = XT.now_ns()                                                # when IBKR's word is read next: at once, then at the bell, or every WATCH_SECS while it works an opening order
    while True:
        now = XT.now_ns()
        if now >= end:
            return
        for book in books_:
            try:
                n = untaken(root, book)
            except Exception:                                          # a queue or a ledger that cannot be read: the round's taking says it (act_commands' wait), the wait does not end for it
                continue
            if book.name not in since:
                since[book.name] = n
            elif n > since[book.name]:
                log("[%s] a command arrived (%d untaken, %d left by the round) - the round begins" % (book.name, n, since[book.name]))
                return
        if now >= watch:
            working = False
            for book in books_:
                if book.mode in ("ibkr-paper", "ibkr-live") and not B.is_mirror(book):
                    try:
                        at_, br_ = XT.stamp(XT.now()), make_broker(book, brokers, root)
                        move_on(book, br_, ticker_data, root, at_, lambda b=book: A.others_holdings(books_, root, b), log)          # at the bell a day undecided is closed before an opening order's end - a fact of the session after it - enters
                        working = opening_orders(book, br_, root, at_, log) or working
                    except B.Halt as h:                                          # the book's own contradiction, wherever met: the one door
                        halt_book(root, book, h, at_, log)
                    except Exception as ex:
                        log("[%s] the opening orders' word: %s: %s - next round" % (book.name, type(ex).__name__, str(ex)[:200]))
            bell = XT.next_session(cal, now)
            watch = now + WATCH_SECS * XT.NS if working else min(end, int(bell[0]) if bell else end)
        sleep(max(min(watch, end, now + QUEUE_NAP_SECS * XT.NS) - now, 1) / XT.NS)


def reconcile_book(book, broker, root, t, others, log=say, traded=frozenset(), *, at):
    """THE RECONCILE ROUND (2026-09-29: Orchard in full sync with the broker), for one running IBKR book after its fills
    are settled: the resting orders at the broker against the intent (the last orders record) - extras cancelled, a name's whole set
    re-placed when one of its orders is missing or drifted, the deed a sync record, the broker read back next round; the positions
    against the ledger less the account-mates' - a disagreement said the first round (the executions feed lags the positions by
    minutes) and a halt the second; a short halted at once with its flatten queued for the account layer. Its two halts are the book's own
    contradiction (books.Halt), and that alone goes to the one door (halt_book). Returns a word."""
    try:
        return _reconcile(book, broker, root, t, others, log, traded, at)
    except B.Halt as h:
        return halt_book(root, book, h, at, log)


def _reconcile(book, broker, root, t, others, log, traded, at):
    recs = L.read(root, book.name)
    st = L.replay(book.name, book.capital, recs)
    if st.status == "halted":
        return None                                               # halted: the account layer's until resumed (a paused or removed book's intent - no entries, or every position sold at the open - is held to, 2026-09-29)
    held = st.by_ticker()                                             # by ticker: the broker's view (a mix book's lots of one name summed, 2026-10-25)
    short = sorted({p.ticker for p in st.positions.values() if p.qty < 0})
    if short:
        aroot = A.root_of(root)
        for tk in short:
            queued = any(c.get("cmd") == "flatten" and c.get("book") == book.name and c.get("ticker") == tk for c in A.new_commands(aroot))
            done_ = any(r["kind"] == "flatten" and r.get("book") == book.name and r.get("ticker") == tk and r["t"] == t and r.get("qty") for r in A.read(aroot))
            if not queued and not done_:
                A.queue_command(aroot, {"cmd": "flatten", "book": book.name, "ticker": tk})
                log("[%s %s] a short of %d %s: its flatten queued for the account layer" % (book.name, t, -held[tk], tk))
        raise B.Halt("a short of %s: a long-only book cannot hold it - flattened by the account layer, resume when flat" % ", ".join("%d %s" % (-held[tk], tk) for tk in short))
    last = L.last_orders(recs)
    if last is not None and "for" not in last:
        raise ValueError("ledger %s: its last orders record names no session (written before records carried one) - derived again by a command, it does" % book.name)
    filled = {}; fill_px = {}
    for r in recs:
        if r["kind"] == "fill" and r.get("coid"):
            filled[r["coid"]] = filled.get(r["coid"], 0) + int(r["qty"])
            if r["side"] == "BUY":
                fill_px[r["coid"]] = float(r["price"])            # a trail child belongs pct under the FILL once known (the study's entry day, 2026-09-29)
    intent, finishing = R.standing(last["orders"] if last else [], last is not None and XT.stamped(at) >= XT.Calendar.xnys().open(last["for"]), filled)   # THE ORDER WINDOW AT THE RECONCILE'S DOOR (2026-10-03): a next-open order past its open is IBKR's to finish (2026-11-02)
    live = broker.resting()
    prev = next(({k: v for k, v in r.items() if k not in ("t", "kind")} for r in reversed(recs) if r["kind"] == "sync"), None)   # the reconcile's last deed, as recorded
    judged = L.judged(recs)   # a level entry's children are off for the day (judge_entries): not expected at the broker
    rows = R.expected(intent, judged=judged, fills=fill_px)
    ibkrs = {r["coid"] for r in R.expected(finishing, judged=judged, fills=fill_px)}   # AN OPENING ORDER'S END IS IBKR'S WORD (2026-11-02): one IBKR still holds after the bell is neither extra nor missing - its auction fills it, or IBKR cancels it
    d = R.orders_diff(rows, [o for o in live if o.coid not in ibkrs], filled, held)
    deed = {}
    if d["extra"]:
        broker.cancel_orders(d["extra"]); deed["cancelled"] = d["extra"]
    name_of = {r["coid"]: r["ticker"] for r in rows}
    redo = sorted({name_of[c] for c in d["missing"] + d["drifted"]})   # THE NAME FROM THE ROW (2026-09-29): a parse of the client id read a book name's second word (alpha_book -> "book"), so no set was ever placed again for a book named with an underscore
    if redo:
        try:
            broker.place(t, replaceable(intent, redo, filled, held, judged, fills=fill_px), XT.stamp(XT.now()))   # the name's whole set again: the set placed last is the whole truth
            deed["replaced"] = redo
        except NotAcceptedYet as ex:                              # STAGED (IBKR's window for a next-open order is not open): the next rounds hand it over again
            if (prev or {}).get("waiting") != redo:
                log("[%s %s] %s - %s handed over again each round until IBKR takes it" % (book.name, t, ex, ", ".join(redo)))
            deed["waiting"] = redo
        deed["missing"] = d["missing"]; deed["drifted"] = d["drifted"]
    if deed != (prev or {}) and (deed or prev):                    # THE DEED AS THE LEDGER LAST SAYS IT (2026-10-03): a staged set waiting for hours is recorded once; back in sync after a deed is recorded (an empty sync), so the same deed later is a new one
        L.append(root, book.name, {"t": t, "kind": "sync", **deed})
        log("[%s %s] sync: %s" % (book.name, t, json.dumps(deed) if deed else "in sync again"))
    theirs = {tk: q - (others or {}).get(tk, 0) for tk, (q, _px) in broker.positions().items()}
    pd = R.positions_diff(held, {tk: q for tk, q in theirs.items() if q})
    lag = {tk for tk in pd if tk in traded}                          # IBKR'S POSITIONS VIEW LAGS ITS OWN EXECUTIONS (2026-09-29: eight fills at the open, five still missing from the view three minutes later, a false halt): a name any book on the account traded today (traded_today - this one's fills are IBKR's executions, a mate's sale still showing lands on this side of the attribution, 2026-09-30) differs because the view has not caught up - said, never counted
    if pd and set(pd) <= lag:
        log("[%s %s] positions differ on names traded today: %s - IBKR's positions view lags its executions; waiting" % (book.name, t, pd))
        return "positions lag"
    seen_ = next((r["kind"] for r in reversed(recs) if r["kind"] in ("differ", "agree", "halt", "cmd")), None)   # TWO ROUNDS RUNNING, AS THE LEDGER SAYS (2026-10-03): the last word on the positions since the last halt or command
    if pd:
        if seen_ == "differ":
            raise B.Halt("positions disagree two rounds running: (ledger, broker) %s" % pd)
        L.append(root, book.name, {"t": t, "kind": "differ", "positions": pd})
        log("[%s %s] positions differ this round: %s (the executions feed lags the positions by minutes; halted if still so next round)" % (book.name, t, pd))
        return "positions differ"
    if seen_ == "differ":
        L.append(root, book.name, {"t": t, "kind": "agree"})
    return "synced" if deed else "in sync"


TROUBLE_KINDS = ("halt", "ledger", "error")                         # what a trouble file says it is, born where it is caught: a halt (halt_book), a ledger that cannot be replayed, an error nobody foresaw (trouble_kind)


def trouble(root, name, kind, reason):
    """A BOOK IN TROUBLE, SAID WHERE THE SUPERVISOR READS IT (2026-09-28): trouble.json beside the ledger says what is wrong and its KIND
    (TROUBLE_KINDS), decided where the failure was caught - the supervisor chooses what to tell the owner by the kind, never by the file
    merely existing. A wait (the broker not answering, a close not known, an account-mate) is never trouble. Cleared by trouble_cleared."""
    if kind not in TROUBLE_KINDS:
        raise ValueError("a trouble's kind is one of %s, not %r" % (", ".join(TROUBLE_KINDS), kind))
    p = Path(root) / name / "trouble.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "reason": reason[:600]}), encoding="utf-8")


def trouble_cleared(root, name):
    """The book's trouble file gone (a round begins: the trouble still there is written again by the step that meets it)."""
    p = Path(root) / name / "trouble.json"
    if p.exists():
        p.unlink()


def make_account_broker(books_, brokers, root):
    """The account's own adapter (client-id prefix `account`): the paper account when a paper book sits on it, the live one otherwise."""
    if "account" not in brokers:
        from brokers.ibkr import Ibkr
        mode = next((b.mode for b in books_ if b.mode in ("ibkr-paper", "ibkr-live")), None)
        if mode is None:
            return None
        brokers["account"] = Ibkr(mode=mode, book=A.BOOK)
    return brokers["account"]


def account_round(books_, brokers, root, t=None, log=say):
    """THE ACCOUNT'S BUSINESS FIRST (2026-09-28): the new account commands (flatten a name, repair a book's day) executed and recorded,
    then the account's own executions settled into its ledger. Nothing here touches a book's decisions."""
    t = t or XT.today()
    acct = make_account_broker(books_, brokers, root)
    if acct is None:
        return []
    aroot = A.root_of(root)
    try:
        out = A.run_commands(lambda name: acct if name == A.BOOK else make_broker(next(b for b in books_ if b.name == name), brokers, root), root, aroot, t, log, books=[b.name for b in books_])
        A.settle(acct, aroot, t, log)
        return out
    except BrokerDidNotAnswer as ex:
        log("[account] the broker did not answer - %s - next round" % str(ex)[:160])
        return []
    except Exception as ex:
        log("[account] %s: %s - next round" % (type(ex).__name__, str(ex)[:300]))
        return []


def rederive(book, st, root, t, brokers, at, n, log=say, data=ticker_data):
    """A COMMAND RE-DERIVES THE BOOK'S ORDERS (2026-09-29: a command acts when it arrives): the derivation the cycle
    makes, from the last close with the state as the command left it - a capital move re-sizes the entries still resting and owes
    every held name its slice at the next open, a pause takes the entries away, a resume brings them back, a remove sells everything
    at the next open. The record enters the ledger dated `t` (the round's label for the book), from the last close, with fresh client ids; a sim (the mirror)
    takes the set from its moment (place at `at`); an IBKR book's broker is brought to the record by this round's reconcile. Returns a word.
    FROM THE CLOSE n THE CALLER NAMES (2026-10-03): a command, the newest close - a book resumed after its close's cycle halted decides
    from that close now, its pick first when one is due (the cycle never got there); a resize filled, the close the standing orders
    came from."""
    said_, pick = [], None
    if book.mix is None and st.status != "removed" and B.is_pick_date(book, n, st.picked_on):
        names = _broker_names(B.universe(book, XT.stamped(at), picks.names_of), n)   # as of the command's moment: the newest candle ended by it is n's
        pick = {"t": t, "kind": "pick", "names": names}
        st.names = names; st.picked_on = n
        said_.append("[%s %s] picked %d names as of %s's close" % (book.name, t, len(names), n))
    ledger = L.read(root, book.name)
    orders, marks, tkey = derive(book, st, n, data, ledger, log=said_.append)   # THE DERIVATION READ WHOLE BEFORE ANY OF ITS RECORDS IS WRITTEN (as the cycle's): n's candles not known yet raise timeline.NotKnownYet with nothing written
    if pick is not None:
        L.append(root, book.name, pick)
    for m in said_:
        log(m)
    try:
        orders = veto(book, st, orders, marks, filled={r["coid"] for r in ledger if r["kind"] == "fill" and r.get("coid")})   # a filled entry's row is a fact (2026-09-29)
    except B.Halt as h:
        return halt_book(root, book, h, at, log)
    L.append(root, book.name, {"t": t, "kind": "orders", "from": n, "at": at, "for": B.open_for(XT.stamped(at)), "orders": [B.to_dict(o) for o in orders]})
    if book.mode == "sim":
        make_broker(book, brokers, root, data=data).place(t, orders, at)
    log("[%s %s] orders derived again from %s's close: %s" % (book.name, t, n, "; ".join("%s %s %d %s%s" % (o.why, o.side, o.qty, o.ticker, (" @ %.2f" % o.level) if o.level is not None else " at the open") for o in orders) or "none"))
    return "ok"


def act_commands(books_, brokers, root, at, log=say, data=ticker_data, left=None):
    """A COMMAND IS ACTED ON THE ROUND IT ARRIVES (2026-09-29), AND NEVER CLOSES A DAY (THE BOOK'S ROUND): every untaken line of a book's
    queue - pause / resume / remove / capital - enters the ledger now, labeled the day the book stands at (stands, at the round's moment
    `at`; a capital line as its cmd record and the capital record: the difference enters or leaves the cash), and the state changes at once.
    A book standing at a day that has ENDED, undecided: nothing is derived - the round's cycle decides that day next round with the state the
    command left (a resumed book is no longer halted: its cycle reads the decision). A book standing at a day not ended: its orders are
    derived again from its last closed day at the round's moment (rederive), as ever. The snapshot follows. A failure is the one wait (said,
    the next round). An unknown command is said and left, holding the queue behind it. Returns {book: [commands acted on]}; `left` (given)
    gets, for every book whose queue it read, how many of the lines it read it did not take (between_rounds: a line beyond them is new)."""
    out = {}
    for book in books_:
        read, took = None, 0
        try:
            st = L.replay(book.name, book.capital, L.read(root, book.name))
            t, end = _stands(st, at)
            ledger = L.read(root, book.name)
            acted = []
            read = L.pending_commands(root, book.name, ledger)
            for c in read:
                cmd = c.get("cmd")
                if cmd not in L.COMMANDS:
                    log("[%s] command %r is not one of pause / resume / remove / capital - left in the queue" % (book.name, cmd))
                    break
                L.append(root, book.name, {"t": t, "kind": "cmd", "cmd": cmd})
                took += 1                                             # the cmd record is the queue's cursor: this line is taken
                if cmd == "capital":
                    L.append(root, book.name, {"t": t, "kind": "capital", "capital": float(c["value"])})
                    log("[%s %s] capital set to %s" % (book.name, t, "{:,.0f}".format(float(c["value"]))))
                else:
                    log("[%s %s] command %s" % (book.name, t, cmd))
                acted.append(cmd)
            if acted:
                out[book.name] = acted
                st = L.replay(book.name, book.capital, L.read(root, book.name))
                if st.status in ("running", "paused", "removed"):
                    if XT.stamped(at) >= end:
                        log("[%s %s] %s taken while the book stands at %s, ended and undecided: its orders follow from the cycle's decision of %s" % (book.name, t, ", ".join(acted), t, t))
                    elif st.closed is not None:
                        rederive(book, st, root, t, brokers, at, st.closed, log=log, data=data)
                L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
        except B.Halt as h:                                           # the book's own contradiction, wherever met: the one door
            halt_book(root, book, h, at, log)
        except Exception as ex:
            log("[%s] commands: %s - next round" % (book.name, waits(ex)[0]))
        if left is not None and read is not None:
            left[book.name] = len(read) - took
    return out


def begin(book, make, root, at, others, log=say):
    """A BOOK'S ROUND BEGINS: whatever trouble an earlier round said of it is cleared (the round asks again, and a trouble still there is
    written again by the step that meets it), then its broker is made (`make`) and it moves on (move_on) - both through the book's door."""
    trouble_cleared(root, book.name)
    return door(book, root, at, lambda: move_on(book, make(), ticker_data, root, at, others, log=log), log)


def one_round(books_, brokers, root, ready=gateway_ready, log=say, left=None):
    """ONE ROUND OF THE LOOP (THE BOOK'S ROUND; NO MEMORY BETWEEN ROUNDS - where a book stands is the ledger's word, so a fresh process does
    exactly what a long-running one would): the marker; the gateway (its readiness is the session owner's fact, nothing here logs in; not
    ready = said, and the account round and the IBKR books wait for it - the sim books run regardless); FIRST, FOR EVERY BOOK IT CAN ASK,
    MOVE ON (move_on: each day whose next open has passed closed, its facts first - before the account's business or any book's step can
    enter a fact of a later session), whatever trouble an earlier round said of it cleared there; the account's business; EACH BOOK'S STEP
    (cycle: the day it stands at decided once it has ended, or waited on); THE COMMANDS; THE INTRADAY (the fills as they arrive, then the
    reconcile - which brings the broker to a command's record this same round). Returns the round's day (round_close, the marker's); `left`
    (given) gets what the commands' taking left untaken, per book (act_commands, for the wait after the round)."""
    _new_round()                                                   # this round's models (a book's and its mirror's are one)
    t = round_close()
    mark_round("starting", t, {})
    gw = ready(books_)
    at = XT.stamp(XT.now())
    for book in books_:
        if book.mode in ("ibkr-paper", "ibkr-live") and not gw:
            continue                                               # its broker cannot be asked: it waits, its facts and its days alike
        begin(book, lambda b=book: make_broker(b, brokers, root), root, at, lambda b=book: A.others_holdings(books_, root, b), log=log)
    if gw:
        account_round(books_, brokers, root, log=log)              # the account's commands and its own fills, before any book
    words = {k: w for k, w in run_once(books_, brokers, root, log=log, gw=gw).items() if w != "done already"}   # a halted book's "halted already" stays in the marker's words
    act_commands(books_, brokers, root, XT.stamp(XT.now()), log=log, left=left)   # the pane's pause / resume / remove / capital, this round (2026-09-29)
    side = fills_round(books_, brokers, root, log=log, gw=gw, at=XT.stamp(XT.now()))   # the IBKR books' executions into the ledger as they arrive, then the reconcile; the mirrors' fills from the minutes
    if not gw:
        side["gateway"] = "not ready - the account round and the IBKR books wait"
    cycled = any(w not in ("gateway not ready - skipped", "halted already") for w in words.values())
    mark_round("cycle" if cycled else ("fills" if gw else "gateway not ready"), t, {**words, **side})
    return t


def loop_round(load, books_, brokers, root, round_=None, log=say, left=None):
    """ONE ROUND OF THE LOOP, ITS OUTCOME SAID (rounds.said): THE LOOP NEVER DIES ON AN EXCEPTION (the first night) - a book's trouble is its
    own wait or its own halt, anything else ends this round, said in the log and the marker, and the next round tries again - and a failing
    round is the loop's word at once, the supervisor's alert 'trader failing' until a round passes (every round failed for days on one error,
    said only in this log). The books are read every round (2026-10-25: a book the pane creates is traded from the next round, no restart; a
    broken file is this round's error). `left` (given) is handed to one_round. -> the books the round read (the ones before it when the read
    itself failed)."""
    import rounds
    try:
        books_ = load()
        if books_:
            if round_ is None:
                one_round(books_, brokers, root, left=left)
            else:
                round_(books_, brokers, root)
        else:
            mark_round("no books", None, {})
    except Exception as ex:
        why = "%s: %s" % (type(ex).__name__, str(ex)[:300])
        log("loop: %s - next round" % why)
        mark_round("error", None, {"loop": why[:200]})
        rounds.said("trader", why)
        return books_
    rounds.said("trader", None)
    return books_


def halt_book(root, book, h, at, log=say):
    """THE ONE DOOR TO A HALT (THE BOOK'S ROUND): a books.Halt - the book contradicting itself (the risk stage's refusal, holdings that
    disagree two rounds running, a short in a long-only book) - and only that, reached from an `except B.Halt` alone. The reason enters
    the ledger as a halt record labeled the day the book stands at, its snapshot follows, the trouble file says it, the pane shows it, and
    the other books run their round. Returns "halted"."""
    reason = str(h)
    t = stands(book, root, at)
    log("[%s %s] HALT: %s" % (book.name, t, reason))
    trouble(root, book.name, "halt", reason)
    L.append(root, book.name, {"t": t, "kind": "halt", "reason": reason[:600]})
    L.snapshot(root, book.name, L.replay(book.name, book.capital, L.read(root, book.name)))
    return "halted"


def run_once(books_, brokers, root, data=ticker_data, log=say, *, gw):
    """Every book's step (cycle) at this moment: an IBKR book with the gateway not ready is skipped (it waits); the account's other books'
    holdings are asked inside the step, so an account-mate's trouble is the step's one wait. Returns {book: its word}."""
    out = {}
    for book in books_:
        if book.mode in ("ibkr-paper", "ibkr-live") and not gw:
            out[book.name] = "gateway not ready - skipped"; log("[%s] %s" % (book.name, out[book.name])); continue
        at = XT.stamp(XT.now())
        out[book.name] = door(book, root, at, lambda b=book, at=at: cycle(b, make_broker(b, brokers, root, data=data), data, root, at, log=log, others=lambda: A.others_holdings(books_, root, b)), log)   # the making of its broker inside the book's door
        if out[book.name] not in ("done already", "halted already") and _WAIT_SAID.get(book.name) != out[book.name]:   # a decided day, or a halted book's, is asked every round (the ledger's word, no memory): said only when something happened; a wait is said by wait when its word changes
            log("[%s] %s" % (book.name, out[book.name]))
    return out


def replay_from(books_, root, start, log=say):
    """The sim, trading day by trading day from `start` through the newest ended day whose decision is known - a book's backfill and the
    rig on real data: each step at the end of the day the book stands at; the first day whose decision is not known yet ends the book's
    replay (it waits)."""
    brokers = {}
    now = XT.inst(XT.now())
    for book in books_:
        if book.mode != "sim":
            raise ValueError("replay is for sim books")
        at = XT.stamp(XT.moment(day_end(start)))
        while XT.stamped(at) <= now:
            _new_round()
            word = cycle(book, make_broker(book, brokers, root), ticker_data, root, at, log=log)
            if waiting_on(word):
                break
            nxt = _stands(L.replay(book.name, book.capital, L.read(root, book.name)), at)[1]
            if nxt <= XT.stamped(at):
                break                                              # the day stood at did not close (a halted book, holdings that differ): the replay stops there
            at = XT.stamp(XT.moment(nxt))
    return brokers


def _frozen_round():
    """THE ROUND THE LOOP RUNS, ON THE FROZEN WORLD (a rig on the machine's data, never on its books): run with ORCHARD_NOW at the frozen
    moment (proving.moment) and ORCHARD_STATE a fresh folder. The machine's book definitions are read, their ledgers copied into the folder,
    and one round runs as the loop runs it (loop_round, one_round: the calendar's newest ended close, each book deciding it or waiting on its
    reads over the store) with the gateway not ready - no IBKR is asked (the IBKR books wait, their mirrors cycle; the folder holds no
    broker's files, and a broker other than the simulator is refused here). Green: the round passes (its word is not failing) on a close,
    and every mirror's copied ledger handles that close or waits on it (its decision not known yet) with nothing of it written."""
    import shutil
    import rounds
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, "" if cond else note)
    if _paths.STATE == _paths.LOCAL or XT._PINNED is None:
        print("REFUSED: the frozen round runs with ORCHARD_NOW set and ORCHARD_STATE a fresh folder (never the machine's state)")
        return False
    root = _paths.books_dir()
    if root.exists():
        print("REFUSED: %s holds books already - the folder must be fresh" % root)
        return False
    shutil.copytree(_paths.LOCAL / "state" / "books", root)
    copied = {p.parent.name: p.read_bytes() for p in root.glob("*/ledger.jsonl")}   # each ledger as copied: a book that waits writes nothing
    real_broker = globals()["make_broker"]

    def sim_only(book, brokers, root_, data=ticker_data):
        if book.mode != "sim":
            raise RuntimeError("the frozen round asks no broker but the simulator (%s is %s)" % (book.name, book.mode))
        return real_broker(book, brokers, root_, data=data)
    globals()["make_broker"] = sim_only
    log = lambda m: print("  " + m)
    try:
        books_ = B.with_mirrors(B.load(str(BOOKS_DIR)))
        got = loop_round(lambda: books_, [], {}, str(root), round_=lambda b_, br_, r_: one_round(b_, br_, r_, ready=lambda bks: False, log=log), log=log)
    finally:
        globals()["make_broker"] = real_broker
    mk = fileio.read_json(_paths.round_file())
    t = mk.get("t")
    print("now %s; the round's close %s; its words %s" % (XT.wall(XT.inst(XT.now())), t, mk.get("books")))
    chk("the round passes on the frozen world, on a close: no failing word, the marker's phase the round's own", t and "trader" not in rounds.failing() and mk.get("phase") != "error" and got == books_, (rounds.failing(), mk))
    mirrors = [b for b in books_ if b.mode == "sim"]
    words = mk.get("books") or {}
    closed_ = {b.name: bool(t) and ((L.replay(b.name, b.capital, L.read(str(root), b.name)).closed or "") >= t
                                    or (waiting_on(words.get(b.name)) and stands(b, str(root), XT.stamp(XT.now())) == t)) for b in mirrors}   # a round with no close closed none
    chk("every mirror's copied ledger has closed the round's close (decided, or recorded as never decided), or stands at it waiting on its reads", mirrors and t and all(closed_.values()), closed_)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


def _rig_day(m):
    """A fill's session (its open, a moment) as the rig's day: the calendar's label of the day holding it."""
    return XT.label_at(XT.Calendar.xnys(), m)


def _asked_rig(chk):
    """THE TRADER RUNS ONLY WHEN ASKED TO: its table read for every starter's words and for words it does not know; the reading before it
    reproduced in a stand-in (argparse: a prefix of a flag taken for the flag, and no word at all ran on to load the books and print help)."""
    import argparse
    import io
    import contextlib

    def reading(argv):
        try:
            return modes.read(argv, MODES)
        except modes.Refused as r:
            return "refused: %s" % r

    def old(argv):
        ap = argparse.ArgumentParser()
        for f in ("--once", "--loop", "--selftest"):
            ap.add_argument(f, action="store_true")
        ap.add_argument("--replay")
        ap.add_argument("--date", dest="named")
        ap.add_argument("--ibkr-check")
        try:
            got = ap.parse_args(argv)
        except SystemExit:
            return "refused"
        return "--loop" if got.loop else "--once" if got.once or got.named else "--selftest" if got.selftest else "no mode, the books loaded"
    named = "2026-01-02"
    with contextlib.redirect_stderr(io.StringIO()):
        olds = {tuple(a): old(a) for a in (["--lo"], ["--l"], ["--sel"], [], ["--date", named])}
    refused_ = (["--lo"], ["--l"], ["--sel"], [], ["--date", named], ["--loop", "x"], ["--loop", "--once"], ["--ibkr-check", "demo"], ["--replay"], ["--loop", "--date", named], ["--once", "--date", named])
    chk("THE TRADER RUNS ONLY WHEN ASKED TO: a prefix of a flag, no word, an option without its mode, a stray word, two modes, a config it does not know - each refused and named; "
        "a date named for the step (a book's day is where it stands, never a date named); the reading before ran the loop on '--lo' and '--l', the rigs on '--sel', the cycle on a bare --date, and loaded the books on no word",
        all(str(reading(a)).startswith("refused") for a in refused_) and olds[("--lo",)] == olds[("--l",)] == "--loop" and olds[("--sel",)] == "--selftest"
        and olds[()] == "no mode, the books loaded" and olds[("--date", named)] == "--once",
        ([(a, reading(a)) for a in refused_ if not str(reading(a)).startswith("refused")], olds))
    chk("...and every starter's words read to its mode: the supervisor's child (--loop), one step, a replay, the account's read, the frozen round",
        reading(["--loop"]) == ("--loop", {}) and reading(["--once"]) == ("--once", {})
        and reading(["--replay", named]) == ("--replay", {"date": named}) and reading(["--ibkr-check", "paper"]) == ("--ibkr-check", {"account": "paper"})
        and reading(["--frozen-round"]) == ("--frozen-round", {}))


def _selftest():
    import timeline as TL_L
    import timeline as TL
    import datetime as _dt
    import rounds as _rounds
    import paths as _pS
    import scratch
    import brokers.ibkr as _ibR
    _started_on = _pS.STATE

    def _listing(state):                                          # what lies under a state's rounds/, state/ and ibkr/ (each file's path, size, mtime) - read, never opened for writing
        out = {}
        for sub in ("rounds", "state", "ibkr"):
            base = Path(state) / sub
            if base.exists():
                for p in sorted(base.rglob("*")):
                    s = p.stat()
                    out[str(p.relative_to(state))] = None if p.is_dir() else (s.st_size, s.st_mtime_ns)
        return out
    _left = _listing(_started_on)                                 # the state this rig was started on, as it lies: compared at the end
    # THE RIG'S STATE IS ITS OWN, BY STRUCTURE: whatever the environment names, every rig below runs on a fresh folder - the state root and
    # every location read from it at import (the broker's files, the session fact); the round marker, the trader's log, the round words and
    # the trouble files are read from paths.STATE or a rig's own root at each ask. Restored at the end, so nothing of a rig can land in the
    # state the process was started on.
    _was = (_pS.STATE, _pS.IBKR, _ibR.IBKR_DIR, SESSION.FILE, procs.head)
    _own = Path(scratch.folder(prefix="trader-rig-state-")).resolve()
    _pS.STATE, _pS.IBKR, _ibR.IBKR_DIR, SESSION.FILE = _own, _own / "ibkr", _own / "ibkr", _own / "state" / "session.json"
    procs.head = lambda root: "5e" * 20                           # the commit the round marker names: a hand one
    _cmd_at = lambda d: XT.stamp(XT.moment(XT.et(d, "08:00")))   # a rig's command acts at 08:00 of its date: after the last day's end, before the next open
    _at = lambda d: XT.stamp(XT.moment(XT.et((_dt.date.fromisoformat(d) + _dt.timedelta(days=1)).isoformat(), "00:30")))   # a rig's cycle runs half an hour after its trading day ended (its midnight)
    DAY = XT.size_named(1, "day")
    tape_of = lambda by: (lambda: TL.TapeSource({tk: [(DAY, rows)] for tk, rows in by.items()}))   # the data as it stands: hand-made trading-day candles - a rig's tapes have no finer ones (a day that needs them stops the run: matcher.Halt)
    # THE BOOK'S LIST'S DOOR BY HAND, before the stand-in below: a hand world where OLD@2018-01-02 carried OLD until mid-2020 and NEW after,
    # B@2018-01-02 carried B - so OLD@2019-09-03 is a name kept for the first record
    import dataset_query as _dqB
    _recsB = [{"t": "OLD@2018-01-02", "labels": [["OLD", "2018-01-02", "2020-06-30"], ["NEW", "2020-07-01", "2026-10-07"]]}, {"t": "B@2018-01-02", "labels": [["B", "2018-01-02", "2026-10-07"]]}]
    _wasB = _dqB._load
    _dqB._load = lambda: {"mtime": ("trader rig", 1.0), "recs": _recsB, "by_t": {m["t"]: m for m in _recsB}, "dates": ["2018-01-02", "2026-10-07"]}
    try:
        try:
            _doorB = (_broker_names(["OLD@2019-09-03", "OLD@2018-01-02", "B@2018-01-02"], "2021-01-04"), _broker_names(["B@2018-01-02", "OLD@2019-09-03"], "2019-09-03"))
        except LookupError as e:
            _doorB = str(e)
        try:
            _goneB = _broker_names(["B@2018-01-02", "GONE@2020-01-01"], "2021-01-04")
        except LookupError as e:
            _goneB = str(e)
    finally:
        _dqB._load = _wasB
    globals()["_broker_names"] = lambda ids, t: list(ids)          # the rig's books name its tapes, already in the broker's words (the dataset's ids are not the rig's subject; this process ends with the rig)
    import math, random, scratch, shutil
    ok = True
    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    chk("A BOOK'S LIST IS KEPT OUTSIDE THE WORLD, READ AT ITS DOOR (_broker_names): a list holding a kept id, the record's own id and another name gives each security's ticker on the day, once - NEW after the rename, OLD before it; an id nobody carried is refused naming it",
        _doorB == (["NEW", "B"], ["B", "OLD"]) and "GONE@2020-01-01" in str(_goneB) and not isinstance(_goneB, list), str((_doorB, _goneB)))
    import saved_strategies as _ssR
    from pathlib import Path as _PathR
    _was_saved = _ssR.PATH
    _ssR.PATH = _PathR(scratch.folder(prefix="trader-rig-")) / "strategies.json"   # the rig's saved strategies (books.rig_saved): every hand book names one
    for _nm, _r in B.rig_saved().items():
        _ssR.save(_nm, _r, machine=False)
    _homes = []                                                   # every rounds folder a word was said into during the rig, as the call resolved it
    _said0 = _rounds.said

    def _said_seen(name, error=None, state=None):
        _homes.append((name, str(_rounds._home(state).resolve())))
        return _said0(name, error, state=state)
    _rounds.said = _said_seen
    _real_ibkr, _asked_ibkr = _ibR.Ibkr, []

    class _NoIbkr:                                                # A RIG ASKS NO BROKER: an IBKR adapter made anywhere inside the rig is refused, named - a rig's IBKR book has a stand-in or its step waits
        def __init__(self, *a, **k):
            _asked_ibkr.append(k.get("book"))
            raise RuntimeError("a rig asks no IBKR (book %s)" % k.get("book"))
    _ibR.Ibkr = _NoIbkr
    try:
        _rigs(chk, _cmd_at, _at, DAY, tape_of)
    finally:
        _ssR.PATH = _was_saved
        _rounds.said = _said0
        _ibR.Ibkr = _real_ibkr
        _pS.STATE, _pS.IBKR, _ibR.IBKR_DIR, SESSION.FILE, procs.head = _was
    chk("A RIG ASKS NO BROKER: no IBKR adapter was made by any rig (each was refused, and none was asked)", not _asked_ibkr, str(_asked_ibkr))
    live_home = str(_rounds._home(_started_on).resolve())
    chk("A RIG'S BOOK NEVER SPEAKS INTO THE STATE IT WAS STARTED ON: of the %d round words the rig's books and loops said, none resolved to %s (each book's word is kept in the state its ledgers are under)" % (len(_homes), live_home),
        _homes and not any(h == live_home for _n, h in _homes), str(sorted({(n, h) for n, h in _homes if h == live_home})))
    _now_lies = _listing(_started_on)
    chk("THE RIG LEFT THE STATE IT WAS STARTED ON UNTOUCHED: its rounds/, state/ and ibkr/ (every file's name, size and mtime) are as they were at the rig's first line",
        _now_lies == _left, str(sorted(set(_now_lies.items()) ^ set(_left.items()))[:12]))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


def _rig_known(chk, _cmd_at, _at, DAY, tape_of, tape):
    """A BOOK DECIDES WHEN WHAT IT READS IS KNOWN: the 11-21 case (a), a name held with no candle against one not known (c), the window (d),
    nothing written while waiting (e, a pick date), a command while the book waits (g); where a book stands is its ledger's word - the
    seam with the window, an IBKR book skipped (i), a halted book resumed (ii), the labels of a standing book's round (iii)."""
    import timeline as TL
    import rounds as _rounds
    import paths as _pK
    import scratch
    quiet = lambda *a: None
    FINE = XT.size_named(1, "minute")
    ref = tape_of({"T": tape[:120]})
    rootF = scratch.folder(prefix="orchard-known-ref-")
    bk = lambda nm, **kw: B.validate(dict({"name": nm, "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000}, **kw))
    for b in tape[40:110]:
        cycle(bk("kf"), make_broker(bk("kf"), {}, rootF, data=ref), ref, rootF, _at(b["date"]), log=quiet)
    buys = [r["from"] for r in L.read(rootF, "kf") if r["kind"] == "orders" and any(o["side"] == "BUY" for o in r["orders"])]
    t = buys[1]; K = [b["date"] for b in tape].index(t); t1 = tape[K + 1]["date"]
    end = day_end(t)
    fine = [{"t": int(XT.et(t, "15:59")), "o": tape[K]["c"], "h": tape[K]["c"], "l": tape[K]["c"], "c": tape[K]["c"]}]

    def asked(day_ask, through=t, upto=K + 1):
        """T as the store holds it: its 1-day record asked at `day_ask` (less the feed's delay), its finest record of t asked past the day's end."""
        return lambda: TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, tape[:upto], day_ask, through), TL.rig_asked_rows(FINE, fine, end + 600 * 10 ** 9, t)]})
    short = asked(end - 265 * 10 ** 9)                                 # the market's 1-day record asked 4 min 25 s short of the day's end
    whole = asked(end + 60 * 10 ** 9)                                  # asked again past it
    ledger_of = lambda root, nm: (Path(root) / nm / "ledger.jsonl").read_bytes()
    # (a) THE 11-21 CASE
    rootA = scratch.folder(prefix="orchard-known-a-")
    for b in tape[40:K]:
        cycle(bk("ka"), make_broker(bk("ka"), {}, rootA, data=short), short, rootA, _at(b["date"]), log=quiet)
    src = short()
    k = B._calendar().index(t)
    before = ledger_of(rootA, "ka"); saidA = []
    _new_round()
    w1 = cycle(bk("ka"), make_broker(bk("ka"), {}, rootA, data=short), short, rootA, _at(t), log=saidA.append)
    _new_round()
    w2 = cycle(bk("ka"), make_broker(bk("ka"), {}, rootA, data=short), short, rootA, _at(t), log=saidA.append)
    chk("(a) THE 11-21 CASE: T's finest record seen past t's end, its 1-day record (the one holding the day) asked 4 min 25 s short - the reach for the 1-day reader is short, the finest one's whole; the book waits, its ledger's bytes unchanged, said once over two rounds",
        src.reach("T", k, DAY, end) < end <= src.reach("T", k, FINE, end) and waiting_on(w1) and waiting_on(w2) and ledger_of(rootA, "ka") == before and len(saidA) == 1 and "T" in w1, str((w1, saidA)))
    through = []

    class _Noting(TL.TapeSource):
        def reach(self, name, k_, size, t_):
            through.append(t_)
            return TL.TapeSource.reach(self, name, k_, size, t_)
    noted = _Noting.of_records({"T": [TL.rig_asked_rows(DAY, tape[:K + 1], end - 265 * 10 ** 9, t), TL.rig_asked_rows(FINE, fine, end + 600 * 10 ** 9, t)]})
    try:
        _close_of(TL.Door(TL.Clock(end), noted, B._calendar()), noted, "T", t, end)
        late_ = False
    except TL.NotKnownYet:
        late_ = True
    chk("...the mark's own read of how far the day is seen is through the day's end, the door's moment", late_ and through[-1:] == [end], (late_, through))
    _new_round()
    w3 = cycle(bk("ka"), make_broker(bk("ka"), {}, rootA, data=whole), whole, rootA, _at(t), log=quiet)
    oA = next((r for r in L.read(rootA, "ka") if r["kind"] == "orders" and r["from"] == t), {"orders": []})
    oF = next(r for r in L.read(rootF, "kf") if r["kind"] == "orders" and r["from"] == t)
    chk("(a) ...the 1-day record asked again past the end: the next round decides t and places what the model says - the orders of a book whose data was whole all along (a BUY)",
        w3 == "ok" and [(o["side"], o["type"], o["qty"], o["why"]) for o in oA["orders"]] == [(o["side"], o["type"], o["qty"], o["why"]) for o in oF["orders"]] and any(o["side"] == "BUY" for o in oA["orders"]), str((w3, oA["orders"], oF["orders"])))
    # (c) KNOWN TO HOLD NONE against NOT KNOWN YET: T without a candle of t, its 1-day record seen through t whole, then not seen past t-1
    none_ = TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, tape[:K], end + 60 * 10 ** 9, t)]})
    unseen = TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, tape[:K], end + 60 * 10 ** 9, tape[K - 1]["date"])]})
    try:
        _close_of(TL.Door(TL.Clock(end), unseen, B._calendar()), unseen, "T", t, end)
        c2 = "answered"
    except TL.NotKnownYet as ex:
        c2 = ex.unknown
    chk("(c) NO CANDLE OF t IS TWO FACTS: the record holding t seen whole with no candle - T did not trade, no mark (None); the record not seen past t-1 - not known yet, never 'no candle'",
        _close_of(TL.Door(TL.Clock(end), none_, B._calendar()), none_, "T", t, end) is None and isinstance(c2, list) and c2[0]["name"] == "T" and c2[0]["asked"] == int(end), str(c2))
    # (d) THE WINDOW, and (g) A COMMAND WHILE THE BOOK WAITS - from the same state, in two folders
    rootD = scratch.folder(prefix="orchard-known-d-")
    rootG = scratch.folder(prefix="orchard-known-g-")
    for b in tape[40:K]:
        for nm, rt in (("kd", rootD), ("kg", rootG)):
            cycle(bk(nm), make_broker(bk(nm), {}, rt, data=short), short, rt, _at(b["date"]), log=quiet)
    _new_round()
    opened = int(XT.next_session(B._calendar(), end)[0]) + 60 * 10 ** 9
    wd = cycle(bk("kd"), make_broker(bk("kd"), {}, rootD, data=short), short, rootD, XT.stamp(XT.moment(opened)), log=quiet)
    recD = L.read(rootD, "kd")
    failD = _rounds.failing(_rounds_state(rootD))
    chk("(d) THE WINDOW: the next open passed with t not known - nothing sent, the close recorded as never decided (an 'undecided' record naming T and how far it was known, then 'done'), the alert under the book's name, kept in the state its ledgers are under (the rig's folder itself)",
        wd.startswith("never decided") and [r["kind"] for r in recD[-2:]] == ["undecided", "done"] and recD[-2]["unknown"][0]["name"] == "T" and recD[-2]["unknown"][0]["known"] == end - 265 * 10 ** 9
        and not any(r["kind"] == "orders" and r["from"] == t for r in recD) and "never decided" in failD.get("kd", "") and _rounds_state(rootD) == Path(rootD).resolve()
        and _rounds_state(_pK.books_dir(Path(rootD) / "inst")) == (Path(rootD) / "inst").resolve(), str((wd, recD[-2:], failD)))
    _new_round()
    next_ = asked(int(day_end(t1)) + 60 * 10 ** 9, t1, K + 2)
    wd2 = cycle(bk("kd"), make_broker(bk("kd"), {}, rootD, data=next_), next_, rootD, _at(t1), log=quiet)
    chk("(d) ...the next close is decided normally, and its decision ends the alert", wd2 == "ok" and "kd" not in _rounds.failing(_rounds_state(rootD)), str((wd2, _rounds.failing(_rounds_state(rootD)))))
    _new_round()
    wg = cycle(bk("kg"), make_broker(bk("kg"), {}, rootG, data=short), short, rootG, _at(t), log=quiet)
    (Path(rootG) / "kg" / "commands.jsonl").write_text(json.dumps({"cmd": "pause", "at": "x"}) + "\n" + json.dumps({"cmd": "capital", "value": 50000, "at": "x"}) + "\n", encoding="utf-8")
    saidG = []
    cal = B._calendar()
    o1, c1 = XT.next_session(cal, end)
    seam = [end - 3600 * 10 ** 9, end + 60 * 10 ** 9, o1 - 60 * 10 ** 9, o1, o1 + 60 * 10 ** 9, c1 + 3600 * 10 ** 9]   # t's last hour, its end, the next open's minute before, at and after, past the next close
    def in_window(m):
        try:
            B.window(end, XT.stamp(XT.moment(m)))
        except B.Late:
            return False
        return True
    chk("THE SEAM: a book that has not closed t stands at t at every moment around the next open (its ledger's word, no clock), and the move on's question (t's next open passed) is the window's (books.window from t's end) at each",
        all(stands(bk("kg"), rootG, XT.stamp(XT.moment(m))) == t for m in seam) and [_passed(end, XT.stamp(XT.moment(m))) for m in seam] == [not in_window(m) for m in seam] == [False, False, False, True, True, True],
        str([(XT.wall(m), stands(bk("kg"), rootG, XT.stamp(XT.moment(m))), _passed(end, XT.stamp(XT.moment(m))), in_window(m)) for m in seam]))
    act_commands([bk("kg")], {}, rootG, _cmd_at(t1), log=saidG.append, data=short)
    recG = L.read(rootG, "kg")
    chk("(g) A COMMAND WHILE THE BOOK WAITS: a pause and a capital move enter now, labeled the round's close t (never after it), no orders derived from an older close, said that the orders follow from the cycle",
        waiting_on(wg) and [(r["t"], r["kind"]) for r in recG[-3:]] == [(t, "cmd"), (t, "cmd"), (t, "capital")] and not any(r["kind"] == "orders" and r["t"] >= t for r in recG)
        and any("follow from the cycle" in m for m in saidG) and stands(bk("kg"), rootG, _cmd_at(t1)) == t and stands(bk("kg"), rootG, XT.stamp(XT.moment(opened))) == t, str((wg, recG[-3:], saidG)))
    _new_round()
    wg2 = cycle(bk("kg"), make_broker(bk("kg"), {}, rootG, data=whole), whole, rootG, _at(t), log=quiet)
    recG = L.read(rootG, "kg")
    oG = [r for r in recG if r["kind"] == "orders" and r["from"] == t]
    chk("(g) ...when the candles come, t is decided once with the commands applied: paused - no BUY (the model's entry at t is not bought), the capital 50,000 in the state; the labels never step back",
        wg2 == "ok" and len(oG) == 1 and not any(o["side"] == "BUY" for o in oG[0]["orders"]) and L.replay("kg", 100000, recG).capital == 50000.0
        and all(a["t"] <= b["t"] for a, b in zip(recG, recG[1:])), str((wg2, oG)))
    # (e) NOTHING WRITTEN WHILE WAITING, a book of one strategy on a pick date (its first close: its list picked there)
    rootE = scratch.folder(prefix="orchard-known-e-")
    L.append(rootE, "ke", {"t": tape[K - 1]["date"], "kind": "cmd", "cmd": "resume"})
    beforeE = ledger_of(rootE, "ke")
    we = []
    for _ in range(2):
        _new_round()
        we.append(cycle(bk("ke"), make_broker(bk("ke"), {}, rootE, data=short), short, rootE, _at(t), log=quiet))
    chk("(e) A PICK DATE WHILE WAITING: two rounds, the ledger's bytes as before each (no pick, no orders, no done)", all(waiting_on(w) for w in we) and ledger_of(rootE, "ke") == beforeE, str(we))
    _new_round()
    we2 = cycle(bk("ke"), make_broker(bk("ke"), {}, rootE, data=whole), whole, rootE, _at(t), log=quiet)
    kindsE = [r["kind"] for r in L.read(rootE, "ke")]
    chk("(e) ...then one decision, each record once: the pick, the orders, done", we2 == "ok" and kindsE == ["cmd", "pick", "orders", "done"], str((we2, kindsE)))
    # WHERE A BOOK STANDS IS ITS LEDGER'S WORD: (i) an IBKR book the round skipped (the gateway not ready), (ii) a halted book resumed,
    # (iii) the labels of a standing book's round - none of them reached its decision's read, each stands at t
    at_t1 = XT.stamp(XT.moment(XT.et(t1, "08:30")))                     # the gateway back, the candles come: before t1's open
    no_back = lambda recs: all(a["t"] <= b["t"] for a, b in zip(recs, recs[1:]))
    rootI = scratch.folder(prefix="orchard-stands-i-")
    bkI = bk("ki", mode="ibkr-paper")
    for b in tape[40:K]:
        cycle(bkI, make_broker(bk("ki"), {}, rootI, data=short), short, rootI, _at(b["date"]), log=quiet)   # the IBKR book's closes before t, its broker a stand-in
    _new_round()
    wI = run_once([bkI], {}, rootI, data=short, log=quiet, gw=False)
    (Path(rootI) / "ki" / "commands.jsonl").write_text(json.dumps({"cmd": "pause", "at": "x"}) + "\n", encoding="utf-8")
    saidI = []
    act_commands([bkI], {}, rootI, _cmd_at(t1), log=saidI.append, data=short)
    cmdI = [(r["t"], r["kind"]) for r in L.read(rootI, "ki")][-1:]
    _new_round()
    wI2 = cycle(bkI, make_broker(bk("ki"), {}, rootI, data=whole), whole, rootI, at_t1, log=quiet)
    recI = L.read(rootI, "ki")
    oI = [r for r in recI if r["kind"] == "orders" and r["from"] == t]
    chk("(i) THE GATEWAY NOT READY: an IBKR book skipped by the round while t is not known stands at t - a pause taken then is labeled t, said that the orders follow from the cycle (no error); when the candles come and the gateway returns, t is decided once, no BUY for the paused book",
        wI == {"ki": "gateway not ready - skipped"} and cmdI == [(t, "cmd")] and any("follow from the cycle" in m for m in saidI) and not any("commands:" in m for m in saidI)
        and wI2 == "ok" and len(oI) == 1 and not any(o["side"] == "BUY" for o in oI[0]["orders"]) and [r["kind"] for r in recI if r["t"] == t][-2:] == ["orders", "done"], str((wI, cmdI, saidI, wI2, oI)))
    rootH = scratch.folder(prefix="orchard-stands-ii-")
    for b in tape[40:K]:
        cycle(bk("kh"), make_broker(bk("kh"), {}, rootH, data=short), short, rootH, _at(b["date"]), log=quiet)
    L.append(rootH, "kh", {"t": tape[K - 1]["date"], "kind": "halt", "reason": "the rig's halt, after t-1's close"})
    L.snapshot(rootH, "kh", L.replay("kh", 100000, L.read(rootH, "kh")))
    _new_round()
    wH = cycle(bk("kh"), make_broker(bk("kh"), {}, rootH, data=short), short, rootH, _at(t), log=quiet)
    (Path(rootH) / "kh" / "commands.jsonl").write_text(json.dumps({"cmd": "resume", "at": "x"}) + "\n", encoding="utf-8")
    beforeH = len(L.read(rootH, "kh")); saidH = []
    act_commands([bk("kh")], {}, rootH, _cmd_at(t1), log=saidH.append, data=short)
    recH0 = L.read(rootH, "kh")
    _new_round()
    wH2 = cycle(bk("kh"), make_broker(bk("kh"), {}, rootH, data=whole), whole, rootH, at_t1, log=quiet)
    recH = L.read(rootH, "kh")
    oH = [r for r in recH if r["kind"] == "orders" and r["from"] == t]
    chk("(ii) A HALTED BOOK RESUMED while t is not known (its halt labeled before t): the resume labeled t, nothing derived, said; the cycle decides t once the candles come - the model's BUY at t's close, as a book whose data was whole all along",
        wH == "halted already" and [(r["t"], r["kind"], r.get("cmd")) for r in recH0[beforeH:]] == [(t, "cmd", "resume")] and any("follow from the cycle" in m for m in saidH)
        and wH2 == "ok" and len(oH) == 1 and [(o["side"], o["type"], o["qty"], o["why"]) for o in oH[0]["orders"]] == [(o["side"], o["type"], o["qty"], o["why"]) for o in oF["orders"]], str((wH, recH0[beforeH:], saidH, wH2, oH)))
    # (iii) A STANDING BOOK'S ROUND: the fills round of an IBKR book standing at t (current t1) - a fill of t's session, the reconcile's
    # note (a stale order cancelled), an unknown fee's note (a bare fill beyond the broker's reach)
    class _AtBroker:
        def __init__(self):
            self.live = [B.Order(ticker="T", side="SELL", type="Stop", level=1.0, qty=10, why="", coid="kr_T_stale")]; self.cancelled = []
            self.fills = [B.Fill(t=t, ticker="T", side="SELL", price=50.0, qty=5, why="trail", coid="kr_T_x", fee=1.0, at=t.replace("-", "") + "-15:59:00")]
        def resting(self): return list(self.live)
        def cancel_orders(self, coids): self.cancelled += list(coids); self.live = [o for o in self.live if o.coid not in set(coids)]
        def place(self, t_, orders, at): pass
        def positions(self): return {"T": (5, 0.0)}
        def settle(self, t_): out, self.fills = self.fills, []; return out
        def executions(self, days=3): return []
    rootR = scratch.folder(prefix="orchard-stands-iii-")
    bkR = bk("kr", mode="ibkr-paper")
    L.append(rootR, "kr", {"t": tape[K - 10]["date"], "kind": "fill", "ticker": "T", "side": "BUY", "price": 50.0, "qty": 10, "why": "turn", "coid": "kr_T_old"})   # no fee field: a bare fill
    L.append(rootR, "kr", {"t": tape[K - 1]["date"], "kind": "orders", "from": tape[K - 1]["date"], "at": _at(tape[K - 1]["date"]), "for": t, "orders": []})
    L.append(rootR, "kr", {"t": tape[K - 1]["date"], "kind": "done"})
    fbR = _AtBroker()
    outR = fills_round([bkR], {}, rootR, broker_of=lambda b_: fbR, log=quiet, at=_cmd_at(t1))
    recR = L.read(rootR, "kr")
    chk("(iii) THE LABELS OF A STANDING BOOK'S ROUND: the fill carries its session's date, the reconcile's note and the unknown fee's note the day the book stands at (t, not the current %s) - no record past t, so t is still the book's to decide" % t1,
        stands(bkR, rootR, _cmd_at(t1)) == t and fbR.cancelled == ["kr_T_stale"] and [(r["t"], r["kind"]) for r in recR[3:]] == [(t, "fill"), (t, "fee"), (t, "sync")]
        and recR[3]["coid"] == "kr_T_x" and recR[4]["fee"] is None and outR.get("kr:sync") == "synced", str((outR, recR[3:])))
    chk("(iii) ...and through (i), (ii) and this round the ledgers' labels never step back", no_back(recI) and no_back(recH) and no_back(recR) and no_back(L.read(rootG, "kg")), "")
    _rig_doors(chk, _at, _cmd_at, bk, tape, K, t, t1, short, whole, oF)


def _rig_doors(chk, _at, _cmd_at, bk, tape, K, t, t1, short, whole, oF):
    """THE BOOK'S ROUND, ITS THREE IMPOSSIBLES TRIED: a day closed by a date (R5, R6), a day skipped (R7, the two answers of a day past its
    window), outside trouble halting a book (R1, R2, R3); the book's own contradiction still halts (R4); a fresh process each round (R9).
    Each book has closed t-1 and stands at t; `oF` is t's decision of a book whose data was whole all along."""
    import scratch
    import timeline as TL
    quiet = lambda *a: None
    cal = B._calendar()
    at_t1 = XT.stamp(XT.moment(XT.et(t1, "08:30")))
    want = [(o["side"], o["type"], o["qty"], o["why"]) for o in oF["orders"]]
    of = lambda recs, d: [r for r in recs if r["kind"] == "orders" and r["from"] == d]
    rows = lambda r: [(o["side"], o["type"], o["qty"], o["why"]) for o in r["orders"]]
    kind_of = lambda root, nm: (json.loads((Path(root) / nm / "trouble.json").read_text(encoding="utf-8")).get("kind", "no kind written") if (Path(root) / nm / "trouble.json").exists() else None)   # the trouble file's kind, None when there is none

    def fresh(nm, mode="sim"):
        root = str(Path(scratch.folder(prefix="orchard-doors-%s-" % nm)) / "books")   # its account beside it (account.root_of), its own
        for b in tape[40:K]:
            cycle(bk(nm), make_broker(bk(nm), {}, root, data=whole), whole, root, _at(b["date"]), log=quiet)
        return root, bk(nm, mode=mode)

    def decided_once(root, nm, word):
        recs = L.read(root, nm)
        o = of(recs, t)
        return (word == "ok" and len(o) == 1 and rows(o[0]) == want and not any(r["kind"] == "undecided" and r["t"] >= t for r in recs)
                and L.replay(nm, 100000, recs).status == "running")

    def cmd(root, nm, c, data, at):
        (Path(root) / nm / "commands.jsonl").write_text(json.dumps({"cmd": c, "at": "x"}) + "\n", encoding="utf-8")
        act_commands([bk(nm)], {}, root, at, log=quiet, data=data)
    # R5. A HALT LABELED AFTER MIDNIGHT NEW YORK (t1: the base's date for a halt at 00:15 of t1) WHILE THE BOOK STANDS AT t, then a resume
    # before t1's open - the close known before the resume, and only after it
    r5 = {}
    for case, at_resume, first in (("known before", whole, whole), ("known after", short, short)):
        nm = "r5" + case[6]
        root, b5 = fresh(nm)
        L.append(root, nm, {"t": t1, "kind": "halt", "reason": "the broker session ended under the client"})
        w0 = cycle(b5, make_broker(b5, {}, root, data=first), first, root, _at(t), log=quiet)
        cmd(root, nm, "resume", at_resume, _cmd_at(t1))
        w1 = cycle(b5, make_broker(b5, {}, root, data=first), first, root, XT.stamp(XT.moment(XT.et(t1, "08:15"))), log=quiet)
        w2 = cycle(b5, make_broker(b5, {}, root, data=whole), whole, root, at_t1, log=quiet)
        r5[case] = (w0, w1, w2, decided_once(root, nm, w2 if case == "known after" else w1))
    chk("R5. A HALT LABELED AFTER MIDNIGHT NEW YORK WHILE THE BOOK STANDS AT t, RESUMED BEFORE THE NEXT OPEN: the round decides t once, the orders of a book whose data was whole all along - the close known before the resume, and after it",
        r5["known before"][0] == "halted already" and r5["known before"][1] == "ok" and r5["known before"][3]
        and waiting_on(r5["known after"][1]) and r5["known after"][3], str(r5))
    # R6. NOTHING BUT ITS TWO RECORDS CLOSES A DAY: every label kind, dated t1 (after the day stood at)
    body = {"cmd": {"cmd": "resume"}, "capital": {"capital": 100000.0}, "halt": {"reason": "the rig's label"}, "differ": {"positions": {}}}
    r6 = {}
    for k in sorted(L.LABELS):
        nm = "r6" + k
        root, b6 = fresh(nm)
        L.append(root, nm, dict({"t": t1, "kind": k}, **body.get(k, {})))
        if k == "halt":
            L.append(root, nm, {"t": t1, "kind": "cmd", "cmd": "resume"})
        stood = stands(b6, root, at_t1)
        w = cycle(b6, make_broker(b6, {}, root, data=whole), whole, root, at_t1, log=quiet)
        r6[k] = (stood, w, decided_once(root, nm, w))
    chk("R6. NOTHING BUT ITS TWO RECORDS CLOSES A DAY: for each of the %d label kinds a record dated %s (after t) is in the ledger - the book still stands at t and decides it once" % (len(L.LABELS), t1),
        all(v[0] == t and v[2] for v in r6.values()), str(r6))
    # R1 / R2. THE SESSION ENDS UNDER THE CLIENT at each broker call of a book's step, and every outside trouble: one wait - no halt,
    # nothing written but what stood, said once; the trouble gone, t decided once and its orders at the broker once

    class _Session:                                               # an IBKR book's broker: the simulator rebuilt from the ledger beneath, the trouble raised at the named call
        def __init__(self, root, nm, down, ex):
            self.root, self.nm, self.down, self.ex, self.placed, self.live = root, nm, set(down), ex, [], []
        def _ask(self, call):
            if call in self.down:
                raise self.ex
        def _sim(self):
            return make_broker(bk(self.nm), {}, self.root, data=whole)
        def settle(self, t_): self._ask("settle"); return self._sim().settle(t_)
        def positions(self): self._ask("positions"); return self._sim().positions()
        def place(self, t_, orders, at): self._ask("place"); self.placed.append([o.coid for o in orders]); self.live = list(orders)
        def resting(self): self._ask("resting"); return list(self.live)
        def cancel(self, names): self._ask("cancel")
        def cancel_orders(self, coids): self._ask("cancel"); self.live = [o for o in self.live if o.coid not in set(coids)]
        def executions(self, days=3): self._ask("executions"); return []
    troubles = {"the session (BrokerDidNotAnswer)": BrokerDidNotAnswer("the brokerage session ended under the client: the gateway asked for its accounts call again"),
                "the broker not answering (BrokerDidNotAnswer)": BrokerDidNotAnswer("GET iserver/account/trades: no reply in time :: TimeoutError: Reached max retries (3) for GET https://127.0.0.1:5000/v1/api/iserver/account/trades"),
                "a close not known (NotKnownYet)": TL.NotKnownYet([{"name": "T", "size": "1D", "known": 0, "asked": 1}]),
                "an account-mate (account.Waiting)": A.Waiting("the rig's account-mate cannot be read")}
    r1 = {}
    for wname, ex in troubles.items():
        for call in (("settle", "positions", "place") if isinstance(ex, BrokerDidNotAnswer) else ("positions",)):
            nm = "r1%s%s" % (call[:3], wname[4:7].strip())
            root, b1 = fresh(nm, mode="ibkr-paper")
            br = _Session(root, nm, {call}, ex)
            before = (Path(root) / nm / "ledger.jsonl").read_bytes()
            saidR = []
            ws, trs = [], []
            for _ in range(3):
                ws.append(cycle(b1, br, whole, root, at_t1, log=saidR.append))
                trs.append(kind_of(root, nm))
            recs = L.read(root, nm)
            kept = (Path(root) / nm / "ledger.jsonl").read_bytes() == before if call != "place" else (len(of(recs, t)) == 1 and not any(r["kind"] == "halt" for r in recs))
            br.down = set()
            w3 = cycle(b1, br, whole, root, at_t1, log=quiet)
            r1[(wname, call)] = (ws, kept, sum(1 for m in saidR if "waits" in m or "not placed" in m), w3, decided_once(root, nm, "ok" if call == "place" else w3), len(br.placed), trs)
    chk("R1 / R2. THE SESSION ENDS UNDER THE CLIENT, OR THE BROKER DOES NOT ANSWER A QUESTION, AT EACH BROKER CALL OF A BOOK'S STEP (settle, positions, place), AND EVERY OUTSIDE TROUBLE (a close not known, an account-mate): no halt, no trouble file on any of three rounds, nothing written but what stood (at place: the decision written, the day closed), said once over the three; the trouble gone, t decided once",
        all(v[1] and v[2] == 1 and v[4] and not any(w == "halted" for w in v[0]) and v[6] == [None, None, None] for v in r1.values()), str(r1))
    # THE PLACE DOOR, an IBKR book: the placing raises after the orders record is written - the day closed, no halt; the next round's
    # reconcile finds the record's orders missing at the broker and places them, once
    nm = "pdi"; root, bp = fresh(nm, mode="ibkr-paper")
    br = _Session(root, nm, {"place"}, RuntimeError("the rig's broker refused the placing"))
    wp = cycle(bp, br, whole, root, at_t1, log=quiet)
    br.down = set()
    rec_p = of(L.read(root, nm), t)
    sp = reconcile_book(bp, br, root, t, {}, log=quiet, at=XT.stamp(XT.moment(XT.et(t1, "08:32"))))
    sp2 = reconcile_book(bp, br, root, t, {}, log=quiet, at=XT.stamp(XT.moment(XT.et(t1, "08:34"))))
    coids = sorted(o["coid"] for r in rec_p for o in r["orders"])
    chk("THE PLACE DOOR, an IBKR book: a placing that raises after the orders record is written is no halt, the day closed; the next round's reconcile places the record's orders (missing at the broker), once - the next round in sync",
        wp == "ok" and len(rec_p) == 1 and rows(rec_p[0]) == want and L.replay(nm, 100000, L.read(root, nm)).status == "running" and kind_of(root, nm) == "error"
        and len(br.placed) == 1 and sorted(br.placed[0]) == coids and sp == "synced" and sp2 == "in sync", str((wp, sp, sp2, br.placed, coids)))
    # R3. AN ERROR NOBODY FORESAW (a broker call raising RuntimeError; the derivation raising): no halt, the trouble file written, the next
    # round reads again; cleared: t decided; the next open passed first: "could not be decided" with the error's words
    r3 = {}
    for where_ in ("broker", "derivation"):
        for then in ("cleared", "open passed"):
            nm = "r3%s%s" % (where_[0], then[0])
            root, b3 = fresh(nm, mode="ibkr-paper")
            br = _Session(root, nm, {"positions"} if where_ == "broker" else set(), RuntimeError("the rig's unforeseen answer"))
            was_derive = globals()["derive"]
            if where_ == "derivation":
                def _boom(*a, **k):
                    raise RuntimeError("the rig's defect in the derivation")
                globals()["derive"] = _boom
            try:
                w1 = cycle(b3, br, whole, root, at_t1, log=quiet)
                tr = kind_of(root, nm) == "error"
                if then == "open passed":
                    w2 = cycle(b3, br, whole, root, XT.stamp(XT.moment(XT.et(t1, "09:31"))), log=quiet)
            finally:
                globals()["derive"] = was_derive
            br.down = set()
            recs = L.read(root, nm)
            if then == "cleared":
                w2 = cycle(b3, br, whole, root, at_t1, log=quiet)
                r3[(where_, then)] = (w1, tr, w2, decided_once(root, nm, w2))
            else:
                u = [r for r in recs if r["kind"] == "undecided" and r["t"] == t]
                r3[(where_, then)] = (w1, tr, w2, len(u) == 1 and u[0]["why"].startswith("an error: RuntimeError") and not of(recs, t) and not any(r["kind"] == "halt" for r in recs))
    chk("R3. AN ERROR NOBODY FORESAW (a broker call raising RuntimeError; the derivation raising): no halt, the trouble file written, of kind error; cleared - t decided once; the next open passed first - t 'could not be decided' with the error's words",
        all(v[0].startswith("an error: RuntimeError") and v[1] and v[3] for v in r3.values()), str(r3))
    # R4. THE BOOK'S OWN CONTRADICTION STILL HALTS: the risk stage's refusal (books.Halt from the veto), holdings that disagree two rounds
    # running, a short in a long-only book - each through the one door, a halt record
    nm = "r4v"; root, b4 = fresh(nm)
    was_veto = globals()["veto"]

    def _refuse(*a, **k):
        raise B.Halt("the rig's refusal at the risk stage")
    globals()["veto"] = _refuse
    try:
        w4v = cycle(b4, make_broker(b4, {}, root, data=whole), whole, root, at_t1, log=quiet)
    finally:
        globals()["veto"] = was_veto
    h4v = L.replay(nm, 100000, L.read(root, nm)).status
    nm = "r4d"; root, b4 = fresh(nm, mode="ibkr-paper")
    br = _Session(root, nm, set(), None)
    br.positions = lambda: {"ZZZ": (7, 1.0)}
    w4d = [reconcile_book(b4, br, root, t, {}, log=quiet, at=at_t1) for _ in range(2)]
    h4d = L.replay(nm, 100000, L.read(root, nm)).status
    nm = "r4s"; root, b4 = fresh(nm, mode="ibkr-paper")
    L.append(root, nm, {"t": t, "kind": "fill", "ticker": "QQQ", "side": "SELL", "price": 1.0, "qty": 3, "why": "trail", "coid": "r4s_QQQ_x"})
    br = _Session(root, nm, set(), None)
    br.positions = lambda: {"QQQ": (-3, 1.0)}
    w4s = reconcile_book(b4, br, root, t, {}, log=quiet, at=at_t1)
    h4s = L.replay(nm, 100000, L.read(root, nm)).status
    chk("R4. THE BOOK'S OWN CONTRADICTION STILL HALTS: the risk stage's refusal, holdings that disagree two rounds running (the first round said, the second the halt), a short in a long-only book",
        (w4v, h4v) == ("halted", "halted") and w4d == ["positions differ", "halted"] and h4d == "halted" and (w4s, h4s) == ("halted", "halted"), str(((w4v, h4v), w4d, h4d, (w4s, h4s))))
    # THE TWO ANSWERS OF A DAY PAST ITS WINDOW (one place, move_on): (a) the decision could not be made - nothing sent, nothing cancelled;
    # (b) it could be made and no round reached it - an orders record with no orders from t, said late: the set placed before replaced by
    # nothing (what the reconcile holds the broker to: none)
    late_at = XT.stamp(XT.moment(XT.et(t1, "10:00")))
    nm = "wa"; root, ba = fresh(nm)
    intent_before = L.last_orders(L.read(root, nm))["orders"]
    wa = cycle(ba, make_broker(ba, {}, root, data=short), short, root, late_at, log=quiet)
    recA = L.read(root, nm)
    nm = "wb"; root, bb = fresh(nm)
    said_b = []
    wb = cycle(bb, make_broker(bb, {}, root, data=whole), whole, root, late_at, log=said_b.append)
    recB = L.read(root, nm)
    chk("A DAY PAST ITS WINDOW, (a) NOT MADE: t's reads not known by t1's open - 'undecided' with its why and then done, no orders record from t: the intent at the broker is the decision before it, untouched",
        [r["kind"] for r in recA if r["t"] >= t][-2:] == ["undecided", "done"] and not of(recA, t) and L.last_orders(recA)["orders"] == intent_before and wa.startswith("never decided"), str((wa, recA[-3:])))
    chk("A DAY PAST ITS WINDOW, (b) NOT REACHED: t's reads known, no round before t1's open - an orders record from t with no orders (said late), then done: the intent the reconcile holds the broker to is none - the set placed before replaced by nothing",
        len(of(recB, t)) == 1 and of(recB, t)[0]["orders"] == [] and L.last_orders(recB)["from"] == t and [r["kind"] for r in recB][-2:] == ["orders", "done"]
        and any("late:" in m for m in said_b) and not any(r["kind"] == "undecided" for r in recB), str((wb, recB[-3:])))
    # R7 / R9. ONE DAY AT A TIME: halted over three trading days - each day's 'could not be decided: halted' in order as its next open
    # passes, resumed: the newest day whose open has not come decided; a trader that ran no round for two days writes the missed days in
    # order in its first round, then decides; a fill of a later session meanwhile enters after the closes. Each round a fresh process
    # (no memory: the module's wait memory emptied, the broker rebuilt)
    d = [b["date"] for b in tape]
    def at_of(day, hhmm):
        return XT.stamp(XT.moment(XT.et(day, hhmm)))
    ahead = lambda: TL.TapeSource({"T": [(XT.size_named(1, "day"), tape[:K + 6])]})   # the days after t, each known whole
    nm = "r7h"; root, b7 = fresh(nm)
    L.append(root, nm, {"t": t, "kind": "halt", "reason": "the rig's contradiction"})
    words = []
    for day in d[K + 1:K + 4]:                                     # each next open passes in turn: t, t+1, t+2 closed halted
        _WAIT_SAID.clear()
        words.append(cycle(b7, make_broker(b7, {}, root, data=ahead), ahead, root, at_of(day, "09:45"), log=quiet))
    (Path(root) / nm / "commands.jsonl").write_text(json.dumps({"cmd": "resume", "at": "x"}) + "\n", encoding="utf-8")
    _WAIT_SAID.clear()
    act_commands([b7], {}, root, at_of(d[K + 4], "08:00"), log=quiet, data=ahead)
    _WAIT_SAID.clear()
    w7 = cycle(b7, make_broker(b7, {}, root, data=ahead), ahead, root, at_of(d[K + 4], "08:30"), log=quiet)
    rec7 = L.read(root, nm)
    und = [(r["t"], r["why"][:7]) for r in rec7 if r["kind"] == "undecided"]
    chk("R7 / R9. HALTED OVER THREE TRADING DAYS, A FRESH PROCESS EACH ROUND: each day's 'could not be decided: halted' in order as its next open passes; resumed before the fourth open, the newest ended day decided",
        und == [(d[K], "halted:"), (d[K + 1], "halted:"), (d[K + 2], "halted:")] and w7 == "ok" and len(of(rec7, d[K + 3])) == 1, str((words, und, w7)))
    nm = "r7d"; root, b7 = fresh(nm)
    _WAIT_SAID.clear()
    w7d = cycle(b7, make_broker(b7, {}, root, data=ahead), ahead, root, at_of(d[K + 3], "08:30"), log=quiet)
    rec7d = L.read(root, nm)
    closes = [(r["t"], r["kind"]) for r in rec7d if r["kind"] in ("orders", "undecided") and r["t"] >= t]
    facts = [r["t"] for r in rec7d if r["kind"] in L.FACTS]
    chk("R7 / R9. A TRADER THAT RAN NO ROUND FOR TWO DAYS: its first round closes the two missed days in order (reads known, not reached: (b), each an orders record with no orders), then decides the newest; the fills of those sessions enter after the closes, the facts' dates never stepping back",
        closes == [(d[K], "orders"), (d[K + 1], "orders"), (d[K + 2], "orders")] and w7d == "ok"
        and of(rec7d, d[K])[0]["orders"] == [] and of(rec7d, d[K + 1])[0]["orders"] == [] and all(a <= b for a, b in zip(facts, facts[1:])), str((w7d, closes)))
    nm = "r7g"; root, b7 = fresh(nm, mode="ibkr-paper")
    br = _Session(root, nm, {"settle"}, BrokerDidNotAnswer("the broker session is not ready: the rig's gateway"))
    wg = []
    for day in d[K + 1:K + 3]:                                     # the broker cannot be asked across two opens: a delay, never a skip
        _WAIT_SAID.clear()
        wg.append(cycle(b7, br, ahead, root, at_of(day, "09:45"), log=quiet))
    still = [r for r in L.read(root, nm) if r["t"] >= t]
    br.down = set()
    _WAIT_SAID.clear()
    wg.append(cycle(b7, br, ahead, root, at_of(d[K + 2], "09:50"), log=quiet))
    rec7g = L.read(root, nm)
    closes = [(r["t"], r["kind"]) for r in rec7g if r["kind"] in ("orders", "undecided") and r["t"] >= t]
    # F1. THE MAKING OF A BOOK'S BROKER IS INSIDE THE BOOK'S DOOR: two books, the first's broker cannot be made - (i) an ordinary error: it
    # waits with its words and trouble file; (ii) a books.Halt: halted through the door; in both the second gets its step in the same
    # round (run_once, and the round's beginning), and the loop's word is not failing
    import rounds as _rds
    import shutil
    real_make = globals()["make_broker"]
    f1 = {}
    for kind, ex in (("error", RuntimeError("the rig's broker cannot be made")), ("halt", B.Halt("the rig's contradiction at the making"))):
        base_ = Path(scratch.folder(prefix="orchard-f1-")) / "books"
        ra, _b = fresh("f1a"); rb, _b = fresh("f1b")
        shutil.copytree(Path(ra) / "f1a", base_ / "f1a"); shutil.copytree(Path(rb) / "f1b", base_ / "f1b")
        fa, fb = bk("f1a"), bk("f1b")

        def failing(book, brokers, root_, data=ticker_data, ex=ex):
            if book.name == "f1a":
                raise ex
            return real_make(book, brokers, root_, data=data)
        globals()["make_broker"] = failing
        was_now = XT.now
        XT.now = lambda: XT.moment(XT.stamped(at_t1))
        try:
            wb = begin(fa, lambda: make_broker(fa, {}, str(base_)), str(base_), at_t1, lambda: {}, log=quiet)
            _rds.said("trader", None)
            words = {}
            loop_round(lambda: [fa, fb], [fa, fb], {}, str(base_), round_=lambda b_, br_, r_: words.update(run_once(b_, br_, r_, data=whole, log=quiet, gw=True)), log=quiet)
        finally:
            globals()["make_broker"] = real_make
            XT.now = was_now
        recs = L.read(str(base_), "f1a")
        f1[kind] = (wb, words, sum(1 for r in recs if r["kind"] == "halt"), kind_of(str(base_), "f1a"), "trader" in _rds.failing(), len(of(L.read(str(base_), "f1b"), t)))
    chk("F1. THE MAKING OF A BOOK'S BROKER IS INSIDE THE BOOK'S DOOR: the first book's broker cannot be made - an ordinary error: it waits with its words and its trouble file, of kind error; a books.Halt: halted through the door, its trouble file of kind halt; in both the second book decides in the same round and the loop's word is not failing",
        f1["error"][1].get("f1a", "").startswith("an error: RuntimeError") and f1["error"][2] == 0 and f1["error"][3] == "error" and str(f1["error"][0]).startswith("an error")
        and f1["halt"][1].get("f1a") == "halted" and f1["halt"][2] >= 1 and f1["halt"][0] == "halted" and f1["halt"][3] == "halt"
        and all(v[1].get("f1b") == "ok" and v[5] == 1 and not v[4] for v in f1.values()), str(f1))
    chk("R7. THE BROKER NOT ASKABLE ACROSS TWO OPENS:nothing written while it cannot be asked (a delay, not a skip); back, the days closed in order one at a time",
        not still and [c[0] for c in closes] == [d[K], d[K + 1]] and all(w.startswith("the broker did not answer") for w in wg[:2]), str((wg, closes)))


def _rigs(chk, _cmd_at, _at, DAY, tape_of):
    import timeline as TL_L
    import timeline as TL
    import datetime as _dt
    import rounds as _rounds
    import paths as _pS
    import math, random, scratch, shutil
    _asked_rig(chk)
    rg = random.Random(3); px = 80.0; tape = []
    sess = B._calendar().dates; k0 = sess.index("2025-01-02")
    for i in range(320):
        o = px * (1 + rg.gauss(0, 0.007)); c = o * (1 + 0.011 * math.sin(i / 8.0) + rg.gauss(0, 0.012))
        tape.append({"date": sess[k0 + i], "o": o, "h": max(o, c) * (1 + abs(rg.gauss(0, 0.005))), "l": min(o, c) * (1 - abs(rg.gauss(0, 0.005))), "c": c}); px = c
    _rig_known(chk, _cmd_at, _at, DAY, tape_of, tape)
    by_date = {b["date"]: i for i, b in enumerate(tape)}
    bars_of = tape_of({"T": tape})
    root = scratch.folder(prefix="orchard-trader-")
    book = B.validate({"name": "t1", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    brokers = {}; quiet = lambda *a: None
    for t in [b["date"] for b in tape[40:]]:
        cycle(book, make_broker(book, brokers, root, data=bars_of), bars_of, root, _at(t), log=quiet)
    recs = L.read(root, "t1"); fills = [r for r in recs if r["kind"] == "fill"]
    trades = []; op = None
    for f in fills:
        if f["side"] == "BUY":
            op = (by_date[f["t"]], f["price"], f["qty"])
        else:
            trades.append((op[0], by_date[f["t"]], round(op[1], 6), round(f["price"], 6))); op = None
    import simulate as _S, timeline as _TL
    stg = B.model(book, "T")
    eng = _S.run(stg, "T", bars_of(), B._calendar(), unclear=stg.ex.matcher_unclear)
    etr = []; op = None
    for f in eng.fills:
        if f["side"] == "BUY":
            op = (by_date[_rig_day(f["session"])], f["price"])
        else:
            etr.append((op[0], by_date[_rig_day(f["session"])], round(op[1], 6), round(f["price"], 6))); op = None
    held40 = [x for x in etr if x[0] <= 40 < x[1]]                # the model already in at the book's first close: that trade is not the book's, whole (nothing bought late, nothing sold)
    want = [x for x in etr if x[0] >= 41]                         # the engine's trades whose entry was decided at or after the book's first close
    chk("THE BOOK ON THE ENGINE: the trader's cycle, day by day through the ledger and the sim broker, makes the engine's own trades whose entry was decided at or after the book's first close, exactly - entry and exit sessions and prices (%d trades%s)" % (len(want), "; the trade the model was already in at that close absent whole" if held40 else ""),
        trades == want and len(want) >= 5, "first difference " + str(next(((a, b) for a, b in zip(trades, want) if a != b), None)) + " got %d want %d" % (len(trades), len(want)))
    # A WEEKLY BOOK ON THE CLOSES (2026-10-02, a paper book at a 2x turn so the tape trades): cycled every session, the
    # model decides at each week's last close; the trades are the engine's own whose entry was decided from the book's first close on
    bookW = B.validate({"name": "tw", "rule": B.SAVED_RULE + "turn closes weekly 2", "res": "1W", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    rootW1 = scratch.folder(prefix="orchard-traderW-"); brokersW = {}
    tapeW = []; pxW = 80.0; rgW = random.Random(5); kW = sess.index("2023-01-03")
    for i in range(700):                                          # a trend that turns every few months under daily noise: the weekly swings trade on it
        o = pxW * (1 + rgW.gauss(0, 0.007)); c = o * (1 + 0.02 * math.sin(i / 11.0) + rgW.gauss(0, 0.012))
        tapeW.append({"date": sess[kW + i], "o": o, "h": max(o, c) * (1 + abs(rgW.gauss(0, 0.005))), "l": min(o, c) * (1 - abs(rgW.gauss(0, 0.005))), "c": c}); pxW = c
    byW = {b["date"]: i for i, b in enumerate(tapeW)}
    barsW = tape_of({"T": tapeW})
    startW = 300
    for t in [b["date"] for b in tapeW[startW:]]:
        cycle(bookW, make_broker(bookW, brokersW, rootW1, data=barsW), barsW, rootW1, _at(t), log=quiet)
    trW = []; op = None
    for f in [r for r in L.read(rootW1, "tw") if r["kind"] == "fill"]:
        if f["side"] == "BUY":
            op = (byW[f["t"]], f["price"])
        else:
            trW.append((op[0], byW[f["t"]], round(op[1], 6), round(f["price"], 6))); op = None
    stgW = B.model(bookW, "T")
    engW = _S.run(stgW, "T", barsW(), B._calendar(), unclear=stgW.ex.matcher_unclear)
    eW = []; op = None
    for f in engW.fills:
        if f["side"] == "BUY":
            op = (byW[_rig_day(f["session"])], f["price"])
        else:
            eW.append((op[0], byW[_rig_day(f["session"])], round(op[1], 6), round(f["price"], 6))); op = None
    heldW = [x for x in eW if x[0] <= startW < x[1]]
    wantW = [x for x in eW if x[0] > startW]                      # a trade the model was already in at the book's first close is absent whole
    wk_end = lambda d: XT.span(B._calendar(), day_end(d) - 1, "1W")[1] == day_end(d)            # the week's candle ends with this day's
    weekly = all(wk_end(tapeW[x[0] - 1]["date"]) for x in eW)                                     # every engine entry follows a week's end
    chk("A WEEKLY BOOK ON THE ENGINE: cycled every session from session %d, it makes the engine's trades exactly - every entry and exit at the open after a week's last close (%d trades%s)"
        % (startW, len(wantW), "; the trade the model was already in at the book's first close absent whole" if heldW else ""),
        trW == wantW and len(wantW) >= 4 and weekly, "first difference " + str(next(((a, b) for a, b in zip(trW, wantW) if a != b), None)) + " got %d want %d" % (len(trW), len(wantW)))
    shutil.rmtree(rootW1, ignore_errors=True)
    # A HAND WEEKLY BOOK NAMING A SAVED RULE: buy when the swings on the weekly closes at 10 % turn up, sell when they turn down, the next
    # open; each week's sessions at one price - the low 90 confirmed up at week 3's close (100), the high 120 down at week 5's (105): the
    # book buys at week 4's first open (120) and sells at week 6's (105), cycled every session; a book naming a raw spec is refused in words
    import saved_strategies as _ssH
    import rules as _rlH
    _ssH.save("turn weekly 10 %", {"rule": B.rig_turn("swingscl:10~s/1W"), "spec": _rlH.encode(B.rig_turn("swingscl:10~s/1W"))}, machine=False)
    wk_px = [100.0, 100.0, 90.0, 100.0, 120.0, 105.0, 105.0, 105.0]
    k_h = sess.index("2023-01-09"); tapeH = []
    while (_dt.date.fromisoformat(sess[k_h]) - _dt.date(2023, 1, 9)).days // 7 < len(wk_px):
        p_h = wk_px[(_dt.date.fromisoformat(sess[k_h]) - _dt.date(2023, 1, 9)).days // 7]
        tapeH.append({"date": sess[k_h], "o": p_h, "h": p_h, "l": p_h, "c": p_h}); k_h += 1
    bookH = B.validate({"name": "th", "rule": B.SAVED_RULE + "turn weekly 10 %", "res": "1W", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    rootH = scratch.folder(prefix="orchard-traderH-"); barsH = tape_of({"T": tapeH})
    for t in [b["date"] for b in tapeH]:
        cycle(bookH, make_broker(bookH, {}, rootH, data=barsH), barsH, rootH, _at(t), log=quiet)
    wk_of = lambda d: (_dt.date.fromisoformat(d) - _dt.date(2023, 1, 9)).days // 7
    fillsH = [(wk_of(r["t"]), r["side"], r["price"], r["why"]) for r in L.read(rootH, "th") if r["kind"] == "fill"]
    first_of = lambda w: next(b["date"] for b in tapeH if wk_of(b["date"]) == w)
    datesH = [r["t"] for r in L.read(rootH, "th") if r["kind"] == "fill"]
    shutil.rmtree(rootH, ignore_errors=True)
    try:
        B.validate({"name": "old", "rule": "smacross50:200~xnext_open/next_open", "res": "1W", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
        said_old = None
    except ValueError as e:
        said_old = str(e)
    chk("A HAND WEEKLY BOOK NAMING A SAVED RULE: cycled every session it buys at week 4's first open (120) and sells at week 6's (105), the reasons the rule's (entry, signal); a book naming a raw spec is refused in words",
        fillsH == [(4, "BUY", 120.0, "entry"), (6, "SELL", 105.0, "signal")] and datesH == [first_of(4), first_of(6)] and said_old is not None and "a book names a saved strategy" in said_old, (fillsH, datesH, said_old))
    root3 = scratch.folder(prefix="orchard-trader3-")
    for t in [b["date"] for b in tape[40:]]:
        cycle(book, make_broker(book, {}, root3, data=bars_of), bars_of, root3, _at(t), log=quiet)         # a FRESH process every day: the sim broker rebuilt from the ledger alone
    fills3 = [(r["t"], r["side"], round(r["price"], 6), r["qty"]) for r in L.read(root3, "t1") if r["kind"] == "fill"]
    chk("a fresh process every day (the broker rebuilt from the ledger) gives the same fills as one long-running process", fills3 == [(r["t"], r["side"], round(r["price"], 6), r["qty"]) for r in fills] and len(fills3) > 5)
    shutil.rmtree(root3, ignore_errors=True)
    st = L.load_state(root, "t1", 100000)
    orders_recs = [r for r in recs if r["kind"] == "orders"]
    chk("every day's orders were written before its fills: each orders record is dated at the close it came from, and the fill that follows is on the next date",
        all(recs[i]["kind"] != "fill" or any(r["kind"] == "orders" and r["t"] < recs[i]["t"] for r in recs[:i]) for i in range(len(recs))) and len(orders_recs) == len(tape) - 40)
    chk("every orders record carries the moment it went to the broker: a cycle's the moment it was given (here half an hour after its day's end)",
        all(r.get("at") == _at(r["from"]) for r in orders_recs), [r.get("at") for r in orders_recs[:2]])
    cashC = 100000.0; sized = []; dips = []
    for f in fills:                                               # A BUY IS SIZED AT THE CLOSE (2026-10-02: the intended number of shares; the cash may go below zero by what the open costs above that close)
        if f["side"] == "BUY":
            px0 = tape[by_date[f["t"]] - 1]["c"]                   # the close the order was sized at (one slot, flat before every buy: the slice is the cash)
            sized.append(f["qty"] == int(cashC // px0) and f["qty"] > 0)
            cashC -= f["qty"] * f["price"] + (f.get("fee") or 0.0)
            if cashC < -1e-6:
                dips.append(f["price"] > px0)
        else:
            cashC += f["qty"] * f["price"] - (f.get("fee") or 0.0)
    chk("a buy is the whole shares the cash bought at the close it was decided on (%d buys); the cash went below zero %d times, each only because the open was above that close; a sale sells the whole position" % (len(sized), len(dips)),
        sized and all(sized) and all(dips) and abs(cashC - st.cash) < 1e-6 and all(f["qty"] == fills[i - 1]["qty"] for i, f in enumerate(fills) if f["side"] == "SELL" and i > 0), str((sized, dips, cashC, st.cash)))
    n0 = len(recs); cycle(book, make_broker(book, brokers, root, data=bars_of), bars_of, root, _at(tape[-1]["date"]), log=quiet)
    chk("a date already done is a no-op", len(L.read(root, "t1")) == n0)
    # commands: pause drops the buys, resume brings them back, remove sells at the next open
    root2 = scratch.folder(prefix="orchard-trader2-"); brokers2 = {}
    for t in [b["date"] for b in tape[40:200]]:
        cycle(book, make_broker(book, brokers2, root2, data=bars_of), bars_of, root2, _at(t), log=quiet)
    # THE WINDOW IN THE CYCLE (2026-10-02: a book's first cycle for the close of 10-01 ran at 09:50 on 10-02, IBKR refused its market-on-open
    # orders and the mirror booked them at that morning's open): the cycle for a close run after the next open places nothing, is not a halt,
    # and the cycle of the next close trades as ever
    rootL = scratch.folder(prefix="orchard-late-"); brokersL = {}; saidL = []
    for t in [b["date"] for b in tape[40:200]]:
        cycle(book, make_broker(book, brokersL, rootL, data=bars_of), bars_of, rootL, _at(t), log=quiet)
    tL, tN = tape[200]["date"], tape[201]["date"]
    wL = cycle(book, make_broker(book, brokersL, rootL, data=bars_of), bars_of, rootL, XT.stamp(XT.moment(XT.et(tN, "09:50"))), log=saidL.append)
    recL = [r for r in L.read(rootL, "t1") if r["t"] == tL and r["kind"] in ("orders", "undecided", "done")]
    stL = L.load_state(rootL, "t1", 100000)
    chk("THE WINDOW: the step for a close first run at 09:50 of the next session sends nothing - its orders record is empty (books.Late: the set before replaced by nothing), then done; the day closed by it, not a halt, said late",
        [r["kind"] for r in recL] == ["orders", "done"] and recL[0]["orders"] == [] and stL.status == "running" and stL.closed == tL
        and any("late:" in m for m in saidL) and wL != "halted", (wL, recL, stL.status, saidL[-1:]))
    wN = cycle(book, make_broker(book, brokersL, rootL, data=bars_of), bars_of, rootL, _at(tN), log=quiet)
    chk("...and the next close's cycle trades as ever (its orders record written, the book running)", wN != "halted" and any(r["kind"] == "orders" and r["t"] == tN for r in L.read(rootL, "t1")), wN)
    p = Path(root2) / "t1" / "commands.jsonl"
    p.write_text(json.dumps({"cmd": "pause"}) + "\n", encoding="utf-8")
    act_commands([book], brokers2, root2, _cmd_at(tape[200]["date"]), log=quiet, data=bars_of)   # a command in the session of tape[200]: the newest close is tape[199]'s
    for t in [b["date"] for b in tape[200:230]]:
        cycle(book, make_broker(book, brokers2, root2, data=bars_of), bars_of, root2, _at(t), log=quiet)
    recs2 = L.read(root2, "t1"); after = [r for r in recs2 if r["t"] >= tape[201]["date"]]
    buys_after = [r for r in after if r["kind"] == "fill" and r["side"] == "BUY"]
    chk("pause: the command is recorded once, and no buy fills after it", sum(1 for r in recs2 if r["kind"] == "cmd") == 1 and buys_after == [] and L.load_state(root2, "t1", 100000).status == "paused")
    p.write_text(p.read_text(encoding="utf-8") + json.dumps({"cmd": "remove"}) + "\n", encoding="utf-8")
    act_commands([book], brokers2, root2, _cmd_at(tape[230]["date"]), log=quiet, data=bars_of)
    for t in [b["date"] for b in tape[230:236]]:
        cycle(book, make_broker(book, brokers2, root2, data=bars_of), bars_of, root2, _at(t), log=quiet)
    st2 = L.load_state(root2, "t1", 100000)
    chk("remove: the book is removed, holds nothing, and its last sell (if it held) was at the open, why removed", st2.status == "removed" and st2.positions == {} and all(r["why"] == "removed" for r in L.read(root2, "t1") if r["kind"] == "fill" and r["t"] >= tape[231]["date"] and r["side"] == "SELL"))
    # REMOVED WHILE HOLDING (2026-10-02: both paper books removed holding, their sells never placed - the cycle returned at once for a removed book)
    rootH = scratch.folder(prefix="orchard-trader-rm-"); brokersH = {}
    kH = None
    for i in range(40, len(tape) - 3):
        cycle(book, make_broker(book, brokersH, rootH, data=bars_of), bars_of, rootH, _at(tape[i]["date"]), log=quiet)
        if i >= 60 and L.load_state(rootH, "t1", 100000).positions:
            kH = i + 1
            break
    heldH = dict((tk, p.qty) for tk, p in L.load_state(rootH, "t1", 100000).positions.items())
    (Path(rootH) / "t1" / "commands.jsonl").write_text(json.dumps({"cmd": "remove"}) + "\n", encoding="utf-8")
    act_commands([book], brokersH, rootH, _cmd_at(tape[kH]["date"]), log=quiet, data=bars_of)
    wH = [cycle(book, make_broker(book, brokersH, rootH, data=bars_of), bars_of, rootH, _at(tape[kH + j]["date"]), log=quiet) for j in range(3)]
    stH = L.load_state(rootH, "t1", 100000)
    soldH = [r for r in L.read(rootH, "t1") if r["kind"] == "fill" and r["side"] == "SELL" and r["t"] >= tape[kH]["date"]]
    chk("REMOVED WHILE HOLDING: the book holding %s is removed; the next cycle sells everything at that session's open (why removed) and settles it; then the book is gone (removed, flat, the cycle says removed)" % heldH,
        kH is not None and heldH and wH[0] == "ok" and wH[2] == "removed" and stH.status == "removed" and stH.positions == {}
        and [(r["ticker"], r["qty"], r["why"], r["t"]) for r in soldH] == [(tk, q, "removed", tape[kH]["date"]) for tk, q in sorted(heldH.items())]
        and all(abs(r["price"] - tape[kH]["o"]) < 1e-9 for r in soldH), str((kH, heldH, wH, [(r["ticker"], r["qty"], r["why"], r["t"], r["price"]) for r in soldH])))
    shutil.rmtree(rootH, ignore_errors=True)
    # THE PLACE DOOR: a broker failure at placing, after the orders record is written, is never a halt - the day is closed (done), the
    # trouble said, and the simulator rebuilt from the ledger at its next ask rests the record's orders (nothing lost)
    td = next(r["from"] for r in recs if r["kind"] == "orders" and r["orders"] and by_date[r["from"]] >= 120)   # a date the plain run rested at least one order on
    root4 = scratch.folder(prefix="orchard-trader4-"); brokers4 = {}
    for t in [b["date"] for b in tape[40:by_date[td]]]:
        cycle(book, make_broker(book, brokers4, root4, data=bars_of), bars_of, root4, _at(t), log=quiet)
    class _Failing:
        def __init__(self, inner): self.inner = inner
        def __getattr__(self, k): return getattr(self.inner, k)
        def place(self, t, orders, at): raise RuntimeError("IBKR refused the order: Local order ID=x is already registered.")
    said4 = []
    r4 = cycle(book, _Failing(make_broker(book, brokers4, root4, data=bars_of)), bars_of, root4, _at(td), log=said4.append)
    recs4 = L.read(root4, "t1"); halt4 = [r for r in recs4 if r["kind"] == "halt"]
    rest4 = sorted(o.coid for o in make_broker(book, {}, root4, data=bars_of).resting())
    tj4 = Path(root4) / "t1" / "trouble.json"
    chk("THE PLACE DOOR, the simulator: a placing that fails after the orders record is written is no halt - the record stands, the day is closed (done), the error said and in the trouble file; the broker rebuilt from the ledger rests exactly the record's orders",
        r4 == "ok" and not halt4 and [r["kind"] for r in recs4[-2:]] == ["orders", "done"] and recs4[-2]["from"] == td and L.load_state(root4, "t1", 100000).status == "running"
        and rest4 == sorted(od["coid"] for od in recs4[-2]["orders"]) and rest4 and tj4.exists() and "IBKR refused" in tj4.read_text(encoding="utf-8") and any("stand in the ledger" in m for m in said4), str((r4, recs4[-3:], rest4, said4[-2:])))
    root5 = scratch.folder(prefix="orchard-trader5-"); brokers5 = {}
    for t in [b["date"] for b in tape[40:by_date[td]]]:
        cycle(book, make_broker(book, brokers5, root5, data=bars_of), bars_of, root5, _at(t), log=quiet)
    class _NotYet:
        def __init__(self, inner): self.inner = inner
        def __getattr__(self, k): return getattr(self.inner, k)
        def place(self, t, orders, at): raise NotAcceptedYet("IBKR does not take next-open orders yet (just after the close): Exchange is closed.")
    said5 = []
    r5 = cycle(book, _NotYet(make_broker(book, brokers5, root5, data=bars_of)), bars_of, root5, _at(td), log=said5.append)
    recs5_ = L.read(root5, "t1")
    chk("NOT ACCEPTED YET is not a failure (the 2026-09-30 halt): the cycle completes, no halt record, the orders stand in the ledger for the reconcile, and it is said",
        r5 != "halted" and not [r for r in recs5_ if r["kind"] == "halt"] and recs5_[-1]["kind"] == "done" and any(r["kind"] == "orders" and r["from"] == td for r in recs5_)
        and L.load_state(root5, "t1", 100000).status == "running" and any("places them again next round" in m for m in said5), str((r5, [r["kind"] for r in recs5_[-3:]])))
    shutil.rmtree(root5, ignore_errors=True)
    # one client id per submission: the book resumed after its close's orders were refused - the resume decides from that close again (its ids carry a2 in the date
    # field, the first attempt's the plain date) and the close is handled: its cycle, asked again (a fresh process), answers done already and writes nothing
    (Path(root4) / "t1" / "commands.jsonl").write_text(json.dumps({"cmd": "resume"}) + "\n", encoding="utf-8")
    act_commands([book], brokers4, root4, _cmd_at(tape[by_date[td] + 1]["date"]), log=quiet, data=bars_of)   # the morning after the close whose placing failed
    r4b = cycle(book, make_broker(book, brokers4, root4, data=bars_of), bars_of, root4, _at(td), log=quiet)
    orders4 = [r for r in L.read(root4, "t1") if r["kind"] == "orders" and r["from"] == td]
    ids_first = [o["coid"] for o in orders4[0]["orders"]]; ids_second = [o["coid"] for o in orders4[-1]["orders"]]
    chk("one client id per submission: a command's orders from the close whose placing failed carry a2 in the date field, the first attempt's the plain date; the close stays closed - its step asked again writes nothing",
        r4b == "done already" and len(orders4) == 2 and len(ids_first) >= 1 and all(("_%s_" % td.replace("-", "")) in c for c in ids_first) and all(("_%sa2_" % td.replace("-", "")) in c for c in ids_second), str(ids_first) + str(ids_second) + " " + str(r4b))
    shutil.rmtree(root4, ignore_errors=True)
    # a snapshot that disagrees with the ledger stops the cycle
    sp = Path(root) / "t1" / "state.json"; s_ = json.load(open(sp, encoding="utf-8")); s_["state"]["cash"] += 5; json.dump(s_, open(sp, "w", encoding="utf-8"))
    n_sp = len(L.read(root, "t1"))
    w_sp = cycle(book, make_broker(book, brokers, root, data=bars_of), bars_of, root, _at(tape[-1]["date"]), log=quiet)
    tk_sp = json.loads((Path(root) / "t1" / "trouble.json").read_text(encoding="utf-8")).get("kind") if (Path(root) / "t1" / "trouble.json").exists() else None
    chk("a snapshot that disagrees with the ledger stops the step as an error nobody foresaw: its words, the trouble file of kind ledger (the ledger's own fact: it cannot be replayed), nothing written, no halt", w_sp.startswith("an error: Unreplayable") and "snapshot disagrees" in w_sp and tk_sp == "ledger" and len(L.read(root, "t1")) == n_sp, (w_sp, tk_sp))
    # AN ERROR NOBODY FORESAW HALTS NO BOOK AND STOPS NO ROUND (THE BOOK'S ROUND; before it, 2026-09-28, a book's failure halted it): the
    # disagreeing book waits, the error said and its trouble file standing; the book after it runs its step in the same round; the next round the same
    book2 = B.validate({"name": "t2", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    said = []
    r_iso = run_once([book, book2], brokers, root, data=bars_of, log=said.append, gw=True)
    halts = [r for r in L.read(root, "t1") if r["kind"] == "halt"]
    r_iso2 = run_once([book, book2], brokers, root, data=bars_of, log=quiet, gw=True)
    chk("an error nobody foresaw halts no book: t1 waits with the snapshot's disagreement said (the field named) and in its trouble file, no halt record; t2 ran its step in the same round; the next round t1 waits the same",
        r_iso.get("t1", "").startswith("an error: Unreplayable") and "cash" in r_iso["t1"] and r_iso.get("t2") not in (None, "halted") and not halts and (Path(root) / "t1" / "trouble.json").exists()
        and r_iso2.get("t1") == r_iso["t1"] and len(L.read(root, "t1")) == n_sp, str(r_iso) + str(r_iso2))
    shutil.rmtree(root, ignore_errors=True); shutil.rmtree(root2, ignore_errors=True)
    class _Stub:                                                  # a broker that reports one execution once, in two pieces
        def __init__(self): self.given = False
        def settle(self, t):
            if self.given:
                return []
            self.given = True
            return [B.Fill(t=t, ticker="ACME", side="BUY", price=52.42, qty=100, why="reentry", coid="ip_ACME_20260925_reentry"), B.Fill(t=t, ticker="ACME", side="BUY", price=52.54, qty=540, why="reentry", coid="ip_ACME_20260925_reentry")]
    root5 = Path(scratch.folder(prefix="orchard-fills-"))
    bp = B.validate({"name": "ip", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(root5, "ip", {"t": "2026-09-24", "kind": "orders", "for": "2026-09-25", "orders": [], "from": "2026-09-24"})
    stub = _Stub()
    r1 = fills_round([bp], {}, root5, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk: stub, log=lambda m: None)
    st5 = L.replay("ip", 100000, L.read(root5, "ip"))
    snap = L.read_snapshot(root5, "ip")
    r2 = fills_round([bp], {}, root5, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk: stub, log=lambda m: None)
    chk("the fills round: the executions enter the ledger as they arrive (two pieces -> one position of 640, the snapshot written); a second round adds nothing; no done mark",
        r1 == {"ip": 2} and st5.positions["ACME"].qty == 640 and snap["positions"]["ACME"]["qty"] == 640 and r2 == {"ip": 0} and st5.last_t is None and sum(1 for r in L.read(root5, "ip") if r["kind"] == "fill") == 2, (r1, r2, st5.positions))
    class _Late(_Stub):                                       # the same broker, now able to list its executions with their commissions
        def executions(self, days=3):
            return [{"id": "x1", "coid": "ip_ACME_20260925_reentry", "t": "2026-09-25", "ticker": "ACME", "side": "BUY", "price": 52.42, "qty": 100, "why": "reentry", "fee": 1.0},
                    {"id": "x2", "coid": "ip_ACME_20260925_reentry", "t": "2026-09-25", "ticker": "ACME", "side": "BUY", "price": 52.54, "qty": 540, "why": "reentry", "fee": 2.2}]
    late = _Late(); late.given = True
    recs5 = L.read(root5, "ip")
    lp = Path(root5) / "ip" / "ledger.jsonl"                    # the two fills were written by the stub WITHOUT a fee field (the records before fees were read): strip it to rig the past
    lp.write_text("".join(json.dumps({k: v for k, v in r.items() if k != "fee"}) + "\n" for r in recs5), encoding="utf-8")
    r3 = fills_round([bp], {}, root5, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk: late, log=lambda m: None)
    st6 = L.replay("ip", 100000, L.read(root5, "ip"))
    r4 = fills_round([bp], {}, root5, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk: late, log=lambda m: None)
    chk("a fill recorded without its fee gets one fee record when the broker lists the execution's commission; the cash pays it; a second round appends nothing",
        r3 == {"ip": 2} and sum(1 for r in L.read(root5, "ip") if r["kind"] == "fee") == 2 and abs(st6.cash - (100000 - 100 * 52.42 - 540 * 52.54 - 3.2)) < 1e-6 and r4 == {"ip": 0}, (r3, r4, st6.cash))
    # the drop rule and the others' holdings, on a sim book with a constant list that shrinks
    root6 = Path(scratch.folder(prefix="orchard-drop-"))
    bd = B.validate({"name": "dr", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["X", "Y"]}, "slots": 2, "capital": 100000, "mode": "sim"})
    L.append(root6, "dr", {"t": "2026-09-24", "kind": "orders", "for": "2026-09-25", "from": "2026-09-24", "at": "20260924-16:00:00",
                           "orders": [B.to_dict(B.Order(ticker="Y", side="BUY", type="MOO", level=None, qty=100, why="turn", coid="dr_Y_20260925_turn"))]})
    L.append(root6, "dr", {"t": "2026-09-25", "kind": "fill", "ticker": "Y", "side": "BUY", "price": 50.0, "qty": 100, "why": "turn", "coid": "dr_Y_20260925_turn", "at": "20260925-09:30:00"})
    L.append(root6, "dr", {"t": "2026-09-25", "kind": "pick", "names": ["X"]})       # Y left the list at this pick
    L.append(root6, "dr", {"t": "2026-09-25", "kind": "done"})
    rows6 = [{"date": d, "o": 50.0, "h": 51.0, "l": 49.0, "c": 50.0, "v": 1.0} for d in ("2026-09-24", "2026-09-25", "2026-09-28")]
    bars6 = tape_of({"X": rows6, "Y": rows6})
    simd = Sim.from_ledger(L.read(root6, "dr"), "dr", 100000, data=bars6)
    cycle(bd, simd, bars6, root6, _at("2026-09-28"), log=lambda m: None)
    last6 = next(r for r in reversed(L.read(root6, "dr")) if r["kind"] == "orders")
    chk("the drop rule: a held name that left the list is sold at the next open (MOO, why dropped); the entrant gets the rule's own entry only",
        any(o["ticker"] == "Y" and o["side"] == "SELL" and o["type"] == "MOO" and o["why"] == "dropped" for o in last6["orders"]) and not any(o["ticker"] == "Y" and o["side"] == "BUY" for o in last6["orders"]), str(last6["orders"])[:300])
    class _Acct:                                                  # a broker whose account holds MORE than this book: the other book's 300 on the same name
        def settle(self, t): return []
        def positions(self): return {"Y": (400, 50.0)}
        def resting(self): return []
        def place(self, t, orders, at): pass
        def cancel(self, tickers): pass
    root7 = Path(scratch.folder(prefix="orchard-others-"))
    L.append(root7, "dr", {"t": "2026-09-24", "kind": "orders", "for": "2026-09-25", "orders": [], "from": "2026-09-24"})
    L.append(root7, "dr", {"t": "2026-09-25", "kind": "fill", "ticker": "Y", "side": "BUY", "price": 50.0, "qty": 100, "why": "turn", "coid": "dr_Y_20260925_turn"})
    L.append(root7, "dr", {"t": "2026-09-25", "kind": "done"})
    r7 = cycle(bd, _Acct(), bars6, root7, _at("2026-09-28"), log=lambda m: None, others=lambda: {"Y": 300})
    root8 = Path(scratch.folder(prefix="orchard-others2-"))                 # the same ledger again, fresh: the first cycle marked the date done
    for rec in L.read(root7, "dr"):
        if rec["kind"] in ("orders", "fill") and rec["t"] <= "2026-09-25":
            L.append(root8, "dr", rec)
    L.append(root8, "dr", {"t": "2026-09-25", "kind": "done"})
    r7b = cycle(bd, _Acct(), bars6, root8, _at("2026-09-28"), log=lambda m: None, others=lambda: {})
    chk("the cycle subtracts the other books' holdings on the account: 400 at the account less 300 elsewhere = this book's 100 (ok); with nothing else claimed it disagrees - the close waits, nothing written (the reconcile's rule decides)",
        r7 != "halted" and r7b == "positions differ - waiting" and not [r for r in L.read(root8, "dr") if r["t"] == "2026-09-28"], (r7, r7b))
    # THE CAPITAL COMMAND ACTS THE ROUND IT ARRIVES (2026-09-29): the record, the resting entry re-sized, the held name's resize owed at the next open, the exits at the cover
    root9 = Path(scratch.folder(prefix="orchard-capital-"))
    bc = B.validate({"name": "cp", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["Y", "Z"]}, "slots": 2, "capital": 10000, "mode": "sim"})
    rowsYZ = [{"date": d, "o": 50.0, "h": 51.0, "l": 49.0, "c": 50.0} for d in ("2026-09-23", "2026-09-24", "2026-09-25")]
    barsYZ = tape_of({"Y": rowsYZ, "Z": rowsYZ})

    def model_yz(book_, tk, src, t, cal=None):                                # a model injected at the engine's seat (books.alpha): rows and whether it holds
        if tk == "Y":
            return [{"side": "SELL", "type": "STP", "level": 47.0, "pct": None, "floor": None, "why": "turn-exit"}], True
        return [{"side": "BUY", "type": "STP", "level": 52.0, "pct": None, "floor": None, "why": "turn", "children": [{"side": "SELL", "type": "STP", "level": 49.0, "pct": None, "floor": None, "why": "swing-end"}]}], False
    L.append(root9, "cp", {"t": "2026-09-24", "kind": "pick", "names": ["Y", "Z"]})
    L.append(root9, "cp", {"t": "2026-09-25", "kind": "fill", "ticker": "Y", "side": "BUY", "price": 50.0, "qty": 100, "why": "turn", "coid": "cp_Y_20260924_turn"})
    L.append(root9, "cp", {"t": "2026-09-25", "kind": "orders", "for": "2026-09-28", "from": "2026-09-25", "orders": [B.to_dict(B.Order(ticker="Y", side="SELL", type="STP", level=47.0, qty=100, why="turn-exit", coid="cp_Y_20260925_turnexit")), B.to_dict(B.Order(ticker="Z", side="BUY", type="STP", level=52.0, qty=96, why="turn", coid="cp_Z_20260925_turn"))]})
    L.append(root9, "cp", {"t": "2026-09-25", "kind": "done"})
    q9 = Path(root9) / "cp" / "commands.jsonl"
    q9.write_text(json.dumps({"cmd": "capital", "value": 20000, "at": "x"}) + "\n", encoding="utf-8")
    brokers9 = {}; _oa2 = B.alpha
    try:
        B.alpha = model_yz
        a9 = act_commands([bc], brokers9, root9, _cmd_at("2026-09-26"), log=lambda m: None, data=barsYZ)
        recs9 = L.read(root9, "cp"); st9 = L.replay("cp", 10000, recs9); last9 = next(r for r in reversed(recs9) if r["kind"] == "orders")
        by9 = {(o["ticker"], o["why"]): o for o in last9["orders"]}
        chk("a command's orders record carries the moment the command placed them (now, in exchange time - not the close it derived from)",
            isinstance(last9.get("at"), str) and len(last9["at"]) == 17 and last9["at"][8] == "-" and last9["at"] != _at(last9["from"]), last9.get("at"))
        chk("capital 10,000 -> 20,000 the round it arrives: cmd + capital records (cash 5,000 -> 15,000); the orders derived again from 09-25's close, dated the day the book stands at (09-28, never the command's calendar date 09-26), fresh ids (a2): Z's entry re-sized 96 -> 192 at the same 52.00 (its child too), Y's resize buy of 100 at the open (20,000 / 2 slots / 50 = 200 against 100 held), Y's exit for the 100 surely held",
            a9 == {"cp": ["capital"]} and st9.capital == 20000.0 and abs(st9.cash - 15000.0) < 1e-6 and last9["t"] == "2026-09-28" and last9["from"] == "2026-09-25"
            and by9.get(("Z", "turn"), {}).get("qty") == 192 and by9[("Z", "turn")]["level"] == 52.0 and by9[("Z", "turn")]["coid"] == "cp_Z_20260925a2_turn" and by9[("Z", "turn")]["children"][0]["qty"] == 192
            and by9.get(("Y", "resize"), {}).get("qty") == 100 and by9[("Y", "resize")]["side"] == "BUY" and by9[("Y", "resize")]["type"] == "MOO" and by9[("Y", "resize")]["coid"] == "cp_Y_20260925a2_resize"
            and by9.get(("Y", "turn-exit"), {}).get("qty") == 100, str((a9, st9.capital, st9.cash, last9)))
        chk("the sim took the set from now: Z's entry rests for 192, Y's exit and resize rest", sorted((o.ticker, o.why, o.qty) for o in make_broker(bc, brokers9, root9, data=barsYZ).resting()) == [("Y", "resize", 100), ("Y", "turn-exit", 100), ("Z", "turn", 192)], str([(o.ticker, o.why, o.qty) for o in make_broker(bc, brokers9, root9, data=barsYZ).resting()]))
        q9.write_text(q9.read_text(encoding="utf-8") + json.dumps({"cmd": "capital", "value": 6000, "at": "x"}) + "\n", encoding="utf-8")
        act_commands([bc], brokers9, root9, _cmd_at("2026-09-26"), log=lambda m: None, data=barsYZ)
        recs9b = L.read(root9, "cp"); st9b = L.replay("cp", 10000, recs9b); last9b = next(r for r in reversed(recs9b) if r["kind"] == "orders")
        by9b = {(o["ticker"], o["why"]): o for o in last9b["orders"]}
        chk("capital down to 6,000 (cash 1,000): Y's resize is a sale of 40 at the open (6,000 / 2 / 50 = 60 against 100) and Y's exit covers the 60 surely held - the sale and the stop can both fill at the open and leave the book flat, never short; Z's entry re-sized to the cash (19); ids a3",
            abs(st9b.cash - 1000.0) < 1e-6 and by9b.get(("Y", "resize"), {}).get("qty") == 40 and by9b[("Y", "resize")]["side"] == "SELL" and by9b.get(("Y", "turn-exit"), {}).get("qty") == 60 and by9b.get(("Z", "turn"), {}).get("qty") == 19 and by9b[("Y", "resize")]["coid"] == "cp_Y_20260925a3_resize", str((st9b.cash, last9b["orders"])))
        L.append(root9, "cp", {"t": "2026-09-28", "kind": "fill", "ticker": "Y", "side": "SELL", "price": 50.0, "qty": 40, "why": "resize", "coid": "cp_Y_20260925a3_resize"})
        q9.write_text(q9.read_text(encoding="utf-8") + json.dumps({"cmd": "resume", "at": "x"}) + "\n", encoding="utf-8")
        act_commands([bc], brokers9, root9, _cmd_at("2026-09-26"), log=lambda m: None, data=barsYZ)
        last9c = next(r for r in reversed(L.read(root9, "cp")) if r["kind"] == "orders")
        chk("the resize filled (Y 60 now): nothing owed - the next derivation (a resume on a running book) carries no new resize; Y, filled since 09-25's close, keeps its rows as placed, its exit at the 60 held",
            not any(o["why"] == "resize" and o["coid"].endswith("a4_resize") for o in last9c["orders"]) and any(o["ticker"] == "Y" and o["why"] == "turn-exit" and o["qty"] == 60 and o["coid"] == "cp_Y_20260925a3_turnexit" for o in last9c["orders"]), str(last9c["orders"]))
    finally:
        B.alpha = _oa2
    # THE RECONCILE ROUND (2026-09-29): a fake broker that says what rests and what is held, and remembers what it was told to do
    class _FakeBroker:
        def __init__(self): self.live = []; self.pos = {}; self.cancelled = []; self.placed = []; self.fills = []; self.exs = []
        def resting(self): return list(self.live)
        def cancel_orders(self, coids): self.cancelled += list(coids); self.live = [o for o in self.live if o.coid not in set(coids)]
        def place(self, t, orders, at):
            self.placed.append((t, [o.coid for o in orders])); tks = {o.ticker for o in orders}
            self.live = [o for o in self.live if o.ticker not in tks] + [B.Order(ticker=r["ticker"], side=r["side"], type=r["type"], level=r["level"], qty=r["qty"], why="", coid=r["coid"]) for r in R.expected([B.to_dict(o) for o in orders])]
        def positions(self): return {tk: (q, 0.0) for tk, q in self.pos.items()}
        def settle(self, t): out, self.fills = self.fills, []; return out
        def executions(self, days=3): return list(self.exs)
    rootR = Path(scratch.folder(prefix="orchard-reconcile-"))
    br = B.validate({"name": "rc", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME", "GILD"]}, "slots": 2, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootR, "rc", {"t": "2026-09-25", "kind": "fill", "ticker": "ACME", "side": "BUY", "price": 52.52, "qty": 640, "why": "reentry", "coid": "rc_ACME_20260924a6_reentry", "fee": 3.2})
    intentR = [{"ticker": "GILD", "side": "BUY", "type": "STP", "level": 123.0, "qty": 16, "why": "reentry", "pct": None, "floor": None, "coid": "rc_GILD_20260925_reentry", "children": [{"type": "TRAIL", "pct": 0.02, "floor": 123.0, "why": "trail", "qty": 16}, {"type": "STP", "level": 113.63, "why": "swing-end", "qty": 16}]},
               {"ticker": "ACME", "side": "SELL", "type": "TRAIL", "level": 52.24, "qty": 640, "why": "trail", "pct": 0.0094, "floor": None, "coid": "rc_ACME_20260925_trail", "children": []},
               {"ticker": "ACME", "side": "SELL", "type": "STP", "level": 47.9, "qty": 640, "why": "turn-exit", "pct": None, "floor": None, "coid": "rc_ACME_20260925_turnexit", "children": []}]
    L.append(rootR, "rc", {"t": "2026-09-25", "kind": "orders", "for": "2026-09-28", "from": "2026-09-25", "orders": intentR}); L.append(rootR, "rc", {"t": "2026-09-25", "kind": "done"})
    fb = _FakeBroker(); fb.pos = {"ACME": 640}
    mk = lambda coid, side, typ, lvl, qty: B.Order(ticker=coid.split("_")[1], side=side, type=typ, level=lvl, qty=qty, why="", coid=coid)
    fb.live = [mk("rc_GILD_20260925_reentry", "BUY", "Stop", 123.0, 16), mk("rc_GILD_20260925_reentry_c0_trail", "SELL", "Stop", 123.0, 16), mk("rc_GILD_20260925_reentry_c1_swingend", "SELL", "Stop", 113.63, 16),
               mk("rc_ACME_20260925_trail", "SELL", "TRAILING_STOP", 50.26, 640), mk("rc_ACME_20260925_turnexit", "SELL", "Stop", 47.9, 640),
               mk("rc_ACME_20260924a6_reentry_c0_trail", "SELL", "Stop", 50.72, 640), mk("rc_ACME_20260924a6_reentry_c1_swingend", "SELL", "Stop", 47.82, 640)]
    saidR = []
    rr1 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    syncs = [r for r in L.read(rootR, "rc") if r["kind"] == "sync"]
    chk("the reconcile round: the two stale children (Thursday's re-entry beside Friday's exits) are cancelled at the broker on the first round, the deed a sync record, the book running",
        fb.cancelled == ["rc_ACME_20260924a6_reentry_c0_trail", "rc_ACME_20260924a6_reentry_c1_swingend"] and rr1.get("rc:sync") == "synced" and len(syncs) == 1 and syncs[0]["cancelled"] == fb.cancelled and L.replay("rc", 100000, L.read(rootR, "rc")).status == "running", str(rr1) + str(fb.cancelled))
    rr2 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    rr2b = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    syncs2 = [r for r in L.read(rootR, "rc") if r["kind"] == "sync"]
    chk("the next round: in sync, nothing done at the broker - the return to sync recorded once (an empty sync, so the same deed later is a new one); the round after records nothing",
        "rc:sync" not in rr2 and "rc:sync" not in rr2b and len(syncs2) == 2 and set(syncs2[1]) == {"t", "kind"}, str((rr2, rr2b, syncs2)))
    fb.live = [o for o in fb.live if not o.coid.startswith("rc_GILD")]
    rr3 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    chk("a buy that vanished without a fill: the name's whole set is placed again (the parent with its children), the deed recorded, and the next round finds it resting",
        fb.placed and fb.placed[-1][1] == ["rc_GILD_20260925_reentry"] and any(o.coid == "rc_GILD_20260925_reentry_c1_swingend" for o in fb.live) and rr3.get("rc:sync") == "synced" and "rc:sync" not in fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append), str(fb.placed) + str(rr3))
    fb.live = [o for o in fb.live if not o.coid.startswith("rc_GILD")]
    real_place = fb.place
    fb.place = lambda t, orders, at: (_ for _ in ()).throw(NotAcceptedYet("IBKR does not take next-open orders yet (just after the close): Exchange is closed."))
    rr3w = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    st3w = L.replay("rc", 100000, L.read(rootR, "rc"))
    rr3w2 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)   # a second round, still staged
    waits = [r for r in L.read(rootR, "rc") if r["kind"] == "sync" and r.get("waiting")]
    chk("a staged set waiting round after round is recorded once (the same deed is not appended every minute)", len(waits) == 1, len(waits))
    fb.place = real_place
    rr3p = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    chk("the reconcile's set placed again but NOT ACCEPTED YET: the book keeps running, the deed says waiting; the next round places it",
        st3w.status == "running" and waits and waits[-1]["waiting"] == ["GILD"] and fb.placed[-1][1] == ["rc_GILD_20260925_reentry"] and rr3p.get("rc:sync") == "synced"
        and any(o.coid == "rc_GILD_20260925_reentry" for o in fb.live), str((rr3w, rr3p, waits[-1:] if waits else None)))
    fb.pos = {"ACME": 640, "BOLT": 5}
    rr4 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    st4 = L.replay("rc", 100000, L.read(rootR, "rc"))
    rr5 = fills_round([br], {}, rootR, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fb, log=saidR.append)
    st5 = L.replay("rc", 100000, L.read(rootR, "rc"))
    chk("positions that disagree: said the first round (the executions feed lags), halted the second with both sides named",
        rr4.get("rc:sync") == "positions differ" and st4.status == "running" and rr5.get("rc:sync") == "halted" and st5.status == "halted" and "BOLT" in st5.reason and "(5" not in st5.reason.replace("(0, 5)", "") , str(rr4) + str(rr5) + st5.reason)
    # A PAPER BOOK REMOVED WHILE HOLDING (2026-10-02): the fills round settles it and its reconcile places the removal's sale; once the sale
    # is filled the book is flat and skipped
    rootX = Path(scratch.folder(prefix="orchard-removed-"))
    bxr = B.validate({"name": "rm", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootX, "rm", {"t": "2026-09-25", "kind": "fill", "ticker": "ACME", "side": "BUY", "price": 50.0, "qty": 100, "why": "turn", "coid": "rm_ACME_20260924_turn", "fee": 1.0})
    L.append(rootX, "rm", {"t": "2026-09-25", "kind": "done"})
    L.append(rootX, "rm", {"t": "2026-09-28", "kind": "cmd", "cmd": "remove"})
    L.append(rootX, "rm", {"t": "2026-09-28", "kind": "orders", "for": "2026-09-29", "from": "2026-09-25", "orders": [B.to_dict(B.Order(ticker="ACME", side="SELL", type="MOO", level=None, qty=100, why="removed", coid="rm_ACME_20260925a2_removed"))]})
    fx = _FakeBroker(); fx.pos = {"ACME": 100}; saidX = []
    x1 = fills_round([bxr], {}, rootX, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fx, log=saidX.append)
    placedX = fx.placed[-1][1] if fx.placed else None
    fx.fills = [B.Fill(t="2026-09-29", ticker="ACME", side="SELL", price=51.0, qty=100, why="removed", coid="rm_ACME_20260925a2_removed", fee=1.0, at="20260929-13:30:00")]
    fx.pos = {}; fx.live = []
    x2 = fills_round([bxr], {}, rootX, at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), broker_of=lambda bk: fx, log=saidX.append)
    stX = L.replay("rm", 100000, L.read(rootX, "rm")); nX = len(fx.placed)
    x3 = fills_round([bxr], {}, rootX, at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), broker_of=lambda bk: fx, log=saidX.append)
    chk("A PAPER BOOK REMOVED WHILE HOLDING: the fills round places the removal's sale at IBKR (the reconcile), records its fill, and once flat the book is skipped (nothing settled, nothing placed)",
        placedX == ["rm_ACME_20260925a2_removed"] and x1.get("rm:sync") == "synced" and x2.get("rm") == 1 and stX.status == "removed" and stX.positions == {} and x3 == {} and len(fx.placed) == nX,
        str((placedX, x1, x2, x3, stX.status, stX.positions, saidX[-4:])))
    # a short: halted at once, its flatten queued for the account layer (once)
    rootS = Path(scratch.folder(prefix="orchard-short-"))
    bs = B.validate({"name": "sh", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootS, "sh", {"t": "2026-09-28", "kind": "fill", "ticker": "ACME", "side": "SELL", "price": 50.11, "qty": 640, "why": "trail", "coid": "sh_ACME_20260925_trail", "fee": 5.0})
    fs = _FakeBroker(); fs.pos = {"ACME": -640}
    rs1 = fills_round([bs], {}, rootS, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fs, log=saidR.append)
    cmds = [json.loads(x) for x in (A.root_of(rootS) / "commands.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rs2 = fills_round([bs], {}, rootS, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fs, log=saidR.append)
    cmds2 = [json.loads(x) for x in (A.root_of(rootS) / "commands.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    chk("a short in the ledger: the book halts at once, its flatten is queued for the account layer once, and a halted book is left to the account layer next round",
        rs1.get("sh:sync") == "halted" and cmds == [{"cmd": "flatten", "book": "sh", "ticker": "ACME"}] and L.replay("sh", 100000, L.read(rootS, "sh")).status == "halted" and cmds2 == cmds and "sh:sync" not in rs2, str(rs1) + str(cmds))
    # an account-mate that cannot be replayed: this book waits, said, no halt
    rootW = Path(scratch.folder(prefix="orchard-wait-"))
    bw = B.validate({"name": "wa", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    bm = B.validate({"name": "wb", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootW, "wb", {"t": "2026-09-28", "kind": "fill", "ticker": "ACME", "side": "X", "price": 1.0, "qty": 1, "why": "?", "coid": "wb_ACME_x"})   # a side that is neither: a corrupt ledger
    fw = _FakeBroker(); saidW = []
    rw = fills_round([bw, bm], {}, rootW, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: fw, log=saidW.append)
    tkW = json.loads((rootW / "wb" / "trouble.json").read_text(encoding="utf-8")).get("kind") if (rootW / "wb" / "trouble.json").exists() else None
    chk("an account-mate whose ledger cannot be replayed: the book waits, said each round, no halt record; the corrupt mate itself is said in trouble, of kind ledger", rw.get("wa:sync") == "waiting" and any("waits: wb" in m for m in saidW) and not any(r["kind"] == "halt" for r in L.read(rootW, "wa")) and tkW == "ledger" and not (rootW / "wa" / "trouble.json").exists(), str(rw) + str(saidW[-2:]) + str(tkW))
    # a fee beyond the broker's reach: recorded once as unknown, the round quiet after
    rootF = Path(scratch.folder(prefix="orchard-fee-"))
    bf = B.validate({"name": "fe", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootF, "fe", {"t": "2026-09-15", "kind": "fill", "ticker": "ACME", "side": "BUY", "price": 50.0, "qty": 10, "why": "turn", "coid": "fe_ACME_20260914_turn"})
    ff = _FakeBroker(); saidF = []
    n1 = fees_learned(rootF, bf, ff, XT.stamp(XT.now()), log=saidF.append); n2 = fees_learned(rootF, bf, ff, XT.stamp(XT.now()), log=saidF.append)
    fees = [r for r in L.read(rootF, "fe") if r["kind"] == "fee"]
    chk("a fill beyond the broker's three-day reach gets one fee record of unknown, said once; the next round asks nothing more", n1 == 1 and n2 == 0 and len(fees) == 1 and fees[0]["fee"] is None and "reach" in fees[0]["note"] and len(saidF) == 1, str(fees) + str(saidF))
    # TROUBLE ENDS WHEN THE ROUND GOES THROUGH (2026-09-29): a book whose fills round failed (the session dropped) is in trouble until a round succeeds - not until tomorrow's cycle
    rootT = Path(scratch.folder(prefix="orchard-trouble-"))
    bt = B.validate({"name": "tr", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootT, "tr", {"t": "2026-09-25", "kind": "done"})
    class _Dead:
        def settle(self, t): raise RuntimeError("the Client Portal Gateway on port 5000 has nobody logged in")
    fills_round([bt], {}, rootT, at=XT.stamp(XT.moment(XT.et("2026-09-28", "15:59"))), broker_of=lambda bk: _Dead(), log=lambda m: None)
    tj = rootT / "tr" / "trouble.json"
    chk("a round whose settle fails with an error nobody foresaw leaves the book in trouble, the reason and its kind (error) in the file the supervisor reads", tj.exists() and "nobody logged in" in tj.read_text(encoding="utf-8") and json.loads(tj.read_text(encoding="utf-8")).get("kind") == "error", tj.read_text(encoding="utf-8") if tj.exists() else "no file")
    begin(bt, _FakeBroker, rootT, XT.stamp(XT.moment(XT.et("2026-09-28", "16:01"))), lambda: {}, log=lambda m: None)
    fills_round([bt], {}, rootT, at=XT.stamp(XT.moment(XT.et("2026-09-28", "16:01"))), broker_of=lambda bk: _FakeBroker(), log=lambda m: None)
    chk("the next round goes through: its start clears the trouble (begin) and nothing writes it again - the file gone", not tj.exists())
    # ONE ROUND WITH THE GATEWAY NOT READY (2026-09-29): the account round and the IBKR books' fills round wait, said by the marker, no 401; the sim books cycle
    import paths as _paths
    rootG = Path(scratch.folder(prefix="orchard-round-"))
    bg = B.validate({"name": "gs", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "sim", "repick": "never"})
    bi = B.validate({"name": "gi", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    dG = round_close()                                                 # both books have closed the newest ended day: each stands at the next, not ended - nothing to decide
    for nmG in ("gs", "gi"):
        L.append(rootG, nmG, {"t": dG, "kind": "orders", "from": dG, "at": XT.stamp(XT.moment(day_end(dG))), "for": B.open_for(day_end(dG)), "orders": []}); L.append(rootG, nmG, {"t": dG, "kind": "done"})
    _mbG = make_broker
    globals()["make_broker"] = lambda bk, brs, rt, data=ticker_data: _FakeBroker() if bk.mode != "sim" else _mbG(bk, brs, rt, data=data)   # the IBKR book's stand-in: a rig asks no broker
    calls = {"account": 0, "fills": 0}
    _ar, _id, _ld, _st = account_round, fills_round, round_close, _paths.STATE
    globals()["account_round"] = lambda *a, **k: calls.__setitem__("account", calls["account"] + 1)
    gws = []
    globals()["fills_round"] = lambda *a, **k: (calls.__setitem__("fills", calls["fills"] + 1), gws.append(k.get("gw"))) and {}
    globals()["round_close"] = lambda: "2026-09-25"
    _paths.STATE = rootG
    try:
        one_round([bg, bi], {}, str(rootG), ready=lambda bks: False, log=lambda m: None)
        mk = json.loads((rootG / "state" / "round.json").read_text(encoding="utf-8"))
        chk("the gateway not ready: the account round is not asked; the fills round runs for the mirrors only (gw=False - the IBKR books wait, no 401 to say); the marker says the gateway is what the round waits for", calls == {"account": 0, "fills": 1} and gws == [False] and mk["phase"] == "gateway not ready" and "gateway" in mk["books"], str(calls) + str(gws) + str(mk))
        one_round([bg, bi], {}, str(rootG), ready=lambda bks: True, log=lambda m: None)
        mk = json.loads((rootG / "state" / "round.json").read_text(encoding="utf-8"))
        chk("the gateway ready: the account round, then the fills round for everyone (no new date), the marker's phase fills", calls == {"account": 1, "fills": 2} and gws == [False, True] and mk["phase"] == "fills", str(calls) + str(gws) + str(mk))
    finally:
        globals()["account_round"] = _ar; globals()["fills_round"] = _id; globals()["round_close"] = _ld; _paths.STATE = _st; globals()["make_broker"] = _mbG
    L.append(root5, "ip", {"t": "2026-09-25", "kind": "cmd", "cmd": "pause"})
    stub.given = False
    chk("a paused book still settles its fills between cycles (they are facts: its resting exits can fill) - the broker is asked, nothing new here", fills_round([bp], {}, root5, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk: stub, log=lambda m: None) == {"ip": 2} and stub.given is True)
    # THE SESSION FACT IN THE ROUND (2026-09-29)
    said = []
    ibk = type("Bk", (), {"name": "sess_paper", "mode": "ibkr-paper", "capital": 1000.0, "list": {"names": []}, "slots": 1})()
    good = {"up": True, "authenticated": True, "connected": True, "generation": 1, "phase": "authenticated", "since": "t", "logins": 1, "age_s": 1}
    chk("gateway_ready: a ready fact = ready; no IBKR book = ready without a fact", gateway_ready([ibk], log=said.append, fact=good) and gateway_ready([], log=said.append, fact=None) and not said)
    chk("a stale fact is not ready, said once with the owner's words", not gateway_ready([ibk], log=said.append, fact=dict(good, age_s=999)) and len(said) == 1 and "silent" in said[0], said)
    gateway_ready([ibk], log=said.append, fact=dict(good, age_s=999))
    chk("the same word again is not said again", len(said) == 1)
    chk("a lost session is not ready, said as its own word", not gateway_ready([ibk], log=said.append, fact=dict(good, authenticated=False, phase="lost", why="session ended")) and len(said) == 2 and "lost" in said[1])
    chk("ready again: quiet, and the next trouble will be said afresh", gateway_ready([ibk], log=said.append, fact=good) and _SESSION_SAID["word"] is None)
    root6 = scratch.folder(prefix="orchard-trader-")

    class _NotAnswering:                                               # each round the broker does not answer in another of the ways its client names
        def __init__(self, words):
            self.words = words
        def settle(self, t):
            raise BrokerDidNotAnswer(self.words)
    said, out6, tr6 = [], [], []
    for words6 in ("the broker session is not ready: lost since t", "GET iserver/account/trades: no reply in time :: TimeoutError: Reached max retries (3) for GET https://127.0.0.1:5000/v1/api/iserver/account/trades",
                   "GET iserver/account/trades: it answered 500 :: ExternalBrokerError: response error :: 500 :: Internal Server Error", "GET iserver/account/trades: it answered 503 :: ExternalBrokerError: response error :: 503 :: Service Unavailable"):
        out6.append(fills_round([ibk], {}, root6, at=XT.stamp(XT.moment(XT.et("2026-09-25", "15:59"))), broker_of=lambda bk, w=words6: _NotAnswering(w), log=said.append))
        tr6.append((Path(root6) / ibk.name / "trouble.json").exists())
    chk("THE BROKER NOT ANSWERING INSIDE THE FILLS ROUND, round after round (the session not ready, a read timed out, answered 500, answered 503): said each round as the broker not answering, no trouble file on any round, nothing appended",
        out6 == [{}, {}, {}, {}] and tr6 == [False, False, False, False] and len(said) == 4 and all("the broker did not answer" in m for m in said) and not (Path(root6) / ibk.name / "ledger.jsonl").exists(), (said, tr6))
    class _OrderUnanswered(_FakeBroker):                               # the reconcile's placing (a write) unanswered: raised as ibind raised it - the broker may have taken it
        def place(self, t, orders, at):
            raise TimeoutError("Reached max retries (3) for POST https://127.0.0.1:5000/v1/api/iserver/account/DU1/orders")
    rootO = Path(scratch.folder(prefix="orchard-write-"))
    bo = B.validate({"name": "wo", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootO, "wo", {"t": "2026-09-25", "kind": "orders", "from": "2026-09-25", "at": "20260925-16:00:00", "for": "2026-09-28", "orders": [B.to_dict(B.Order(ticker="ACME", side="BUY", type="STP", level=50.0, qty=10, why="turn", coid="wo_ACME_20260925_turn"))]})
    L.append(rootO, "wo", {"t": "2026-09-25", "kind": "done"})
    saidO = []
    fills_round([bo], {}, rootO, at=XT.stamp(XT.moment(XT.et("2026-09-28", "10:00"))), broker_of=lambda bk: _OrderUnanswered(), log=saidO.append)
    tjO = rootO / "wo" / "trouble.json"
    chk("AN ORDER UNANSWERED STAYS LOUD: the reconcile's placing times out (a write: the broker may have taken it) - an error nobody foresaw, the trouble file of kind error, as before",
        tjO.exists() and json.loads(tjO.read_text(encoding="utf-8")).get("kind") == "error" and "TimeoutError" in tjO.read_text(encoding="utf-8"), (saidO[-2:], tjO.read_text(encoding="utf-8") if tjO.exists() else "no file"))
    rootAc = Path(scratch.folder(prefix="orchard-acct-")) / "books"
    saidAc = []
    outAc = [account_round([ibk], {"account": _NotAnswering("GET iserver/account/trades: it answered 503 :: ExternalBrokerError: response error :: 503 :: Service Unavailable")}, str(rootAc), t="2026-09-25", log=saidAc.append) for _ in range(2)]
    chk("THE BROKER NOT ANSWERING THE ACCOUNT ROUND: said each round as the broker not answering, nothing done, nothing written",
        outAc == [[], []] and len(saidAc) == 2 and all(m.startswith("[account] the broker did not answer") for m in saidAc) and not (A.root_of(rootAc) / "ledger.jsonl").exists(), saidAc)
    # THE MIRROR IN THE ROUND (2026-09-29)
    rootM = scratch.folder(prefix="orchard-trader-")
    bpm = B.validate({"name": "mp", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    mm = B.mirror_of(bpm)
    entryM = B.Order(ticker="T", side="BUY", type="MOO", level=None, qty=10, why="turn", coid="mp.mirror_T_20260925_turn", children=[{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}])
    L.append(rootM, mm.name, {"t": "2026-09-25", "kind": "orders", "for": "2026-09-28", "from": "2026-09-25", "at": "20260925-16:00:00", "orders": [B.to_dict(entryM)]})
    L.append(rootM, mm.name, {"t": "2026-09-25", "kind": "done"})
    DM = "2026-09-28"
    def mrow(hhmm, o, h, l, c):
        return {"t": XT.et(DM, hhmm), "o": o, "h": h, "l": l, "c": c}
    dayM = [mrow("09:30", 99.0, 99.5, 98.8, 99.2), mrow("09:31", 99.3, 100.4, 99.1, 100.2), mrow("09:32", 100.1, 100.6, 99.8, 100.3), mrow("09:33", 100.2, 100.3, 97.5, 97.9), mrow("09:34", 97.8, 98.9, 97.6, 98.7)]
    cutM = [3]; brokersM = {}
    import candles as _C
    C_FINE = _C.FINEST
    def boM(bk):                                                       # the mirror's broker as the trader asks it: from the ledger at every ask
        return Sim.from_ledger(L.read(rootM, bk.name), bk.name, bk.capital, costs=bk.costs, data=lambda: TL.TapeSource({"T": [(C_FINE, dayM[:cutM[0]])]}))
    saidM = []
    o1 = fills_round([bpm, mm], {}, rootM, at=XT.stamp(XT.moment(XT.et(DM, "15:59"))), broker_of=boM, log=saidM.append, gw=False)
    recsM = L.read(rootM, mm.name)
    chk("the mirror settles in the fills round without a session (the paper book waits): the market-on-open fills on the first minute, enters its ledger stamped with the minute, the snapshot written; the paper book untouched",
        o1 == {mm.name: 1} and [(r["side"], r["price"], r["at"]) for r in recsM if r["kind"] == "fill"] == [("BUY", 99.0, "20260928-09:30:00")] and (Path(rootM) / mm.name / "state.json").exists() and not L.read(rootM, bpm.name), str((o1, saidM[-2:])))
    cutM[0] = 5
    o2 = fills_round([mm], {}, rootM, at=XT.stamp(XT.moment(XT.et(DM, "15:59"))), broker_of=boM, log=saidM.append)
    chk("two minutes later: 09:33's dip to 97.5 sells nothing - IBKR holds no stop for a market-on-open's trail child (books.ibkr_rows needs the parent's level), so neither does its mirror; the ledger holds the buy alone", o2 == {mm.name: 0} and [(r["side"], r["price"], r["why"]) for r in L.read(rootM, mm.name) if r["kind"] == "fill"] == [("BUY", 99.0, "turn")], str(o2))
    o3 = fills_round([mm], {}, rootM, at=XT.stamp(XT.moment(XT.et(DM, "15:59"))), broker_of=boM, log=saidM.append)
    chk("the same minutes again: nothing new", o3 == {mm.name: 0})
    brokersM.clear()                                                   # a restart mid-session: the sim rebuilt from the ledger resumes after the last fill recorded today
    o4 = fills_round([mm], {}, rootM, at=XT.stamp(XT.moment(XT.et(DM, "15:59"))), broker_of=boM, log=saidM.append)
    chk("after a restart the mirror's sim is rebuilt from its ledger and resumes after the last fill of the day: nothing fills twice", o4 == {mm.name: 0} and sum(1 for r in L.read(rootM, mm.name) if r["kind"] == "fill") == 1)
    chk("the trader runs every IBKR book with its mirror", [b.name for b in B.with_mirrors([bpm])] == ["mp", "mp.mirror"])
    # A COMMAND IS ACTED ON THE ROUND IT ARRIVES (2026-09-29): every kind, the capital included
    rootC = scratch.folder(prefix="orchard-trader-")
    bcm = B.validate({"name": "cm", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    L.append(rootC, "cm", {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "at": "20260929-00:30:00", "for": "2026-09-29", "orders": []})
    L.append(rootC, "cm", {"t": "2026-09-28", "kind": "done"}); L.append(rootC, "cm", {"t": "2026-09-28", "kind": "halt", "reason": "a check that tripped"})
    L.snapshot(rootC, "cm", L.replay("cm", 100000.0, L.read(rootC, "cm")))
    qC = Path(rootC) / "cm" / "commands.jsonl"
    qC.write_text("".join(json.dumps(x) + "\n" for x in ({"cmd": "resume", "at": "x"}, {"cmd": "capital", "value": 50000, "at": "x"}, {"cmd": "pause", "at": "x"})), encoding="utf-8")
    saidC = []
    a1 = act_commands([bcm], {}, rootC, _cmd_at("2026-09-29"), log=saidC.append, data=lambda: TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, [], XT.et("2026-09-29", "08:00"), "2026-09-28")]}))
    stC = L.replay("cm", 100000.0, L.read(rootC, "cm")); snapC = L.read_snapshot(rootC, "cm")
    chk("a halted book with resume, capital 50,000 and pause queued: all three taken in one round, in order - running, then the capital (cash 50,000), then paused; the cmd records dated the round's day, the snapshot rewritten, the orders derived again from 09-28's close (no bar: none), nothing left pending",
        a1 == {"cm": ["resume", "capital", "pause"]} and stC.status == "paused" and stC.capital == 50000.0 and abs(stC.cash - 50000.0) < 1e-6 and snapC and snapC.get("status") == "paused" and [r for r in L.read(rootC, "cm") if r["kind"] == "cmd"][-1]["t"] == "2026-09-29"
        and L.pending_commands(rootC, "cm", L.read(rootC, "cm")) == [] and any(r["kind"] == "orders" and r["t"] == "2026-09-29" and r.get("from") == "2026-09-28" for r in L.read(rootC, "cm")), str((a1, stC.status, stC.capital, stC.cash)))
    chk("the next round takes nothing more", act_commands([bcm], {}, rootC, _cmd_at("2026-09-29"), log=saidC.append, data=lambda: TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, [], XT.et("2026-09-29", "08:00"), "2026-09-28")]})) == {})
    qC.write_text("".join(json.dumps(x) + "\n" for x in ({"cmd": "resume", "at": "x"}, {"cmd": "capital", "value": 50000, "at": "x"}, {"cmd": "pause", "at": "x"}, {"cmd": "explode", "at": "x"})), encoding="utf-8")   # the first three stand for the ones acted on (the count), the fourth is new
    a3 = act_commands([bcm], {}, rootC, _cmd_at("2026-09-29"), log=saidC.append, data=lambda: TL.TapeSource.of_records({"T": [TL.rig_asked_rows(DAY, [], XT.et("2026-09-29", "08:00"), "2026-09-28")]}))
    chk("an unknown command is said and left, nothing enters the ledger", a3 == {} and any("not one of" in m for m in saidC) and not any(r["kind"] == "cmd" and r["cmd"] == "explode" for r in L.read(rootC, "cm")), str(saidC[-1:]))
    # THE BOOK FOLLOWS THE MODEL (2026-09-29): the model out at the close while the book holds -> sold at the next open
    rootF = scratch.folder(prefix="orchard-trader-")
    bf = B.validate({"name": "fl", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootF, "fl", {"t": "2026-09-25", "kind": "pick", "names": ["T"]}); L.append(rootF, "fl", {"t": "2026-09-25", "kind": "done"})
    L.append(rootF, "fl", {"t": "2026-09-28", "kind": "fill", "ticker": "T", "side": "BUY", "price": 100.0, "qty": 10, "why": "turn", "coid": "fl_T_20260925_turn"})
    barsF = [{"date": "2026-09-%02d" % d, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0} for d in range(1, 29) if B._calendar().has("2026-09-%02d" % d)]
    dataF = tape_of({"T": barsF})

    class _Bk:
        def __init__(self, pos): self.placed = []; self.pos = pos
        def settle(self, t): return []
        def positions(self): return dict(self.pos)
        def place(self, t, orders, at): self.placed.append([(o.side, o.type, o.qty, o.why, o.coid, [(c["type"], c["level"], c["why"]) for c in (o.children or [])]) for o in orders])
        def cancel(self, tickers): pass
    _oa = B.alpha

    def model_out(book_, tk, src, t, cal=None):
        return [{"side": "BUY", "type": "STP", "level": 103.0, "pct": None, "floor": None, "why": "re-entry", "children": []}], False

    def model_in(book_, tk, src, t, cal=None):
        return [{"side": "SELL", "type": "TRAIL", "level": 98.5, "pct": 0.01, "floor": None, "why": "trail"}, {"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "turn-exit"}], True

    def model_leaving(book_, tk, src, t, cal=None):                           # the model holds at the close and sells at the next open
        return [{"side": "SELL", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn-exit", "children": []}], True
    saidF = []
    try:
        B.alpha = model_out
        bk1 = _Bk({"T": (10, 100.0)})
        w1 = cycle(bf, bk1, dataF, rootF, _at("2026-09-28"), log=saidF.append)
        rootF2 = scratch.folder(prefix="orchard-trader-")
        L.append(rootF2, "fl", {"t": "2026-09-25", "kind": "pick", "names": ["T"]}); L.append(rootF2, "fl", {"t": "2026-09-25", "kind": "done"})
        B.alpha = model_in
        bk2 = _Bk({})
        w2 = cycle(bf, bk2, dataF, rootF2, _at("2026-09-28"), log=saidF.append)
        rootF4 = scratch.folder(prefix="orchard-trader-")
        L.append(rootF4, "fl", {"t": "2026-09-25", "kind": "pick", "names": ["T"]}); L.append(rootF4, "fl", {"t": "2026-09-25", "kind": "done"})
        B.alpha = model_leaving
        bk4 = _Bk({})
        w4 = cycle(bf, bk4, dataF, rootF4, _at("2026-09-28"), log=saidF.append)
        shutil.rmtree(rootF4, ignore_errors=True)
        rootF3 = scratch.folder(prefix="orchard-trader-")
        L.append(rootF3, "fl", {"t": "2026-09-25", "kind": "pick", "names": ["T"]})
        L.append(rootF3, "fl", {"t": "2026-09-28", "kind": "orders", "for": "2026-09-29", "from": "2026-09-28", "orders": [B.to_dict(B.Order(ticker="T", side="BUY", type="STP", level=100.0, qty=10, why="turn", coid="fl_T_20260928_turn", children=[{"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "swing-end", "qty": 10}]))]})
        L.append(rootF3, "fl", {"t": "2026-09-28", "kind": "done"})
        L.append(rootF3, "fl", {"t": "2026-09-29", "kind": "fill", "ticker": "T", "side": "BUY", "price": 100.0, "qty": 10, "why": "turn", "coid": "fl_T_20260928_turn", "at": "20260929-10:00:00"})
        B.alpha = model_out
        stF3 = L.replay("fl", 100000.0, L.read(rootF3, "fl"))
        o3, _m3, k3 = derive(bf, stF3, "2026-09-28", dataF, L.read(rootF3, "fl"), log=saidF.append)
        chk("a derivation between cycles: T filled this morning, after 09-28's close - the model, out at that close, has not seen it: no follow sale; the name's rows stand as placed under the same id; the next key is a2",
            [(o.side, o.coid, [c["qty"] for c in o.children]) for o in o3] == [("BUY", "fl_T_20260928_turn", [10])] and k3 == "20260928a2", str([(o.side, o.why, o.coid) for o in o3]) + " " + k3)
    finally:
        B.alpha = _oa
    chk("the model holds at the close but sells at the next open while the book is flat: nothing bought (the book follows the model's position at the next open)",
        w4 == "ok" and (not bk4.placed or bk4.placed[-1] == []), str((w4, bk4.placed[-1:])))
    chk("the model is out at the close while the book holds 10: the book sells at the next open, marked follow; the model's next buy is not placed that night",
        w1 == "ok" and bk1.placed and bk1.placed[-1] == [("SELL", "MOO", 10, "follow", "fl_T_20260928_follow", [])], str((w1, bk1.placed[-1:])))

    def model_entering(book_, tk, src, t, cal=None):                           # THE ONE READING'S PENDING ENTRY: out at this close, a market-on-open for the morning with its exits
        return [{"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.01, "floor": None, "why": "trail"}, {"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "turn-exit"}]}], False
    try:
        B.alpha = model_entering
        stE = L.replay("fl", 100000.0, L.read(rootF, "fl"))           # rootF's ledger: T bought 10 @ 100 on 09-28
        oE, _mE, _kE = derive(bf, stE, "2026-09-28", dataF, L.read(rootF, "fl"), log=saidF.append)
    finally:
        B.alpha = _oa
    chk("the model buys at the next open while the book already holds 10: no follow sale, no second buy - the held 10 carry the entry's exits, the trail from the mark (100 x 0.99) and the turn-exit at its level",
        [(o.side, o.type, o.qty, o.why, round(o.level, 4)) for o in oE] == [("SELL", "TRAIL", 10, "trail", 99.0), ("SELL", "STP", 10, "turn-exit", 95.0)], str([(o.side, o.type, o.qty, o.why, o.level) for o in oE]))
    late = lambda said, tk: [m for m in said if ("] %s: the model has held it since before this close and the book was not in at its entry - not bought late; the book takes the model's next entry" % tk) in m]
    chk("AN ENTRY THE BOOK MISSED IS NOT TAKEN LATER: the model holds while the book is flat with a free slot - nothing placed, said once in the book's log",
        w2 == "ok" and (not bk2.placed or bk2.placed[-1] == []) and len(late(saidF, "T")) == 1, str((w2, bk2.placed[-1:], late(saidF, "T"))))
    # AN ENTRY THE BOOK MISSED IS NOT TAKEN LATER, round by round: the model's state per close (stubbed), the book's rounds on the ledger
    sessN = B._calendar().dates; kN = sessN.index("2026-09-28")
    dN = sessN[kN:kN + 8]                                             # d0 .. d7: the closes the rounds stand on
    dataN = tape_of({"T": [{"date": d, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0} for d in sessN[sessN.index("2026-09-01"):kN + 8]]})
    stateN = {}

    def model_by_close(book_, tk, src, end, cal=None):                 # the model at the close the round stands on: flat, entering at the next open, in, or leaving at it
        kind = stateN[next(d for d in dN if day_end(d) == end)]
        return {"flat": lambda: ([], False), "entering": lambda: model_entering(book_, tk, src, end), "in": lambda: model_in(book_, tk, src, end), "leaving": lambda: model_leaving(book_, tk, src, end)}[kind]()

    def rounds_n(name, plan, rounds, cmds=()):                         # plan: close -> the model's state; rounds: the closes the book's round runs on; cmds: (close, cmd) entered after that close's round
        stateN.clear(); stateN.update(plan)
        rootN = scratch.folder(prefix="orchard-trader-")
        L.append(rootN, name, {"t": "2026-09-25", "kind": "pick", "names": ["T"]}); L.append(rootN, name, {"t": "2026-09-25", "kind": "done"})
        bN = B.validate({"name": name, "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
        out = {}
        for d in rounds:
            bkN = _Bk({}); saidN = []
            w = cycle(bN, bkN, dataN, rootN, _at(d), log=saidN.append)
            out[d] = (w, [o for ods in bkN.placed for o in ods], len(late(saidN, "T")))
            for dc, cmd in cmds:
                if dc == d:
                    L.append(rootN, name, {"t": d, "kind": "cmd", "cmd": cmd})
        ordered = [(r["t"], o["side"], o["why"]) for r in L.read(rootN, name) if r["kind"] == "orders" for o in r["orders"]]
        shutil.rmtree(rootN, ignore_errors=True)
        return out, ordered
    try:
        B.alpha = model_by_close
        planA = {dN[0]: "in", dN[1]: "in", dN[2]: "in", dN[3]: "leaving", dN[4]: "flat", dN[5]: "entering"}
        outA, ordA = rounds_n("na", planA, dN[:6])
        planB = {dN[0]: "flat", dN[1]: "entering", dN[2]: "in", dN[3]: "in"}
        outB, ordB = rounds_n("nb", planB, [dN[0], dN[2], dN[3]])
        planC = {dN[0]: "flat", dN[1]: "entering", dN[2]: "in", dN[3]: "in"}
        outC, ordC = rounds_n("nc", planC, dN[:4], cmds=[(dN[0], "pause"), (dN[1], "resume")])
        planC2 = {dN[0]: "flat", dN[1]: "entering", dN[2]: "entering"}
        outC2, ordC2 = rounds_n("nd", planC2, dN[:3], cmds=[(dN[0], "pause"), (dN[1], "resume")])
    finally:
        B.alpha = _oa
    flat_said = lambda r: r[0] == "ok" and r[1] == [] and r[2] == 1
    chk("(a) the model in at the book's first three closes while the book is flat with a free slot: nothing placed on any of those rounds, each says it once; nothing when the model leaves or is flat; the model's next entry is bought at its open",
        all(flat_said(outA[d]) for d in dN[:3]) and all(outA[d][:3] == ("ok", [], 0) for d in dN[3:5])
        and outA[dN[5]][0] == "ok" and [o[:4] for o in outA[dN[5]][1]] == [("BUY", "MOO", 1000, "turn")] and outA[dN[5]][2] == 0 and ordA == [(dN[5], "BUY", "turn")], str((outA, ordA)))
    chk("(b) a round missed: the book's last round two closes back, the model entered at the close between - not bought late (said once); nor on the next round",
        outB[dN[0]][:3] == ("ok", [], 0) and flat_said(outB[dN[2]]) and flat_said(outB[dN[3]]) and ordB == [], str((outB, ordB)))
    chk("(c) a book paused over an entry and resumed after: nothing on the paused round, not bought late on the rounds after the resume (said once each)",
        outC[dN[0]][:3] == ("ok", [], 0) and outC[dN[1]][1] == [] and flat_said(outC[dN[2]]) and flat_said(outC[dN[3]]) and ordC == [], str((outC, ordC)))
    chk("(c) ...an entry that becomes true at the first close after the resume is bought at its open",
        outC2[dN[1]][1] == [] and outC2[dN[2]][0] == "ok" and [o[:4] for o in outC2[dN[2]][1]] == [("BUY", "MOO", 1000, "turn")] and ordC2 == [(dN[2], "BUY", "turn")], str((outC2, ordC2)))
    # THE NAME FROM THE ROW; A SET PLACED AGAIN WITHOUT ITS FILLED PARENT; A PAUSED BOOK RECONCILED (2026-09-29)
    rootU = Path(scratch.folder(prefix="orchard-trader-"))
    bu = B.validate({"name": "u_book", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["GILD"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    kidsU = [{"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "swing-end", "qty": 10}, {"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}]
    L.append(rootU, "u_book", {"t": "2026-09-25", "kind": "pick", "names": ["GILD"]})
    L.append(rootU, "u_book", {"t": "2026-09-25", "kind": "orders", "for": "2026-09-28", "from": "2026-09-25", "orders": [B.to_dict(B.Order(ticker="GILD", side="BUY", type="STP", level=100.0, qty=10, why="turn", coid="u_book_GILD_20260925_turn", children=kidsU))]})
    L.append(rootU, "u_book", {"t": "2026-09-25", "kind": "done"})
    L.append(rootU, "u_book", {"t": "2026-09-26", "kind": "fill", "ticker": "GILD", "side": "BUY", "price": 100.0, "qty": 10, "why": "turn", "coid": "u_book_GILD_20260925_turn", "at": "20260926-09:30:00"})
    fu = _FakeBroker(); fu.pos = {"GILD": 10}
    fu.live = [B.Order(ticker="GILD", side="SELL", type="Stop", level=95.0, qty=10, why="", coid="u_book_GILD_20260925_turn_c0_swingend")]   # the trail child is gone from the broker
    wu = reconcile_book(bu, fu, rootU, "2026-09-26", {}, at=XT.stamp(XT.moment(XT.et("2026-09-26", "15:59"))), log=lambda m: None)
    syncU = [r for r in L.read(rootU, "u_book") if r["kind"] == "sync"]
    chk("a book named with an underscore, a child missing under a filled parent: the name comes from the row (GILD, not 'book'); the set is placed again as the two exits alone, under the children's ids - the filled parent is never placed again",
        wu == "synced" and syncU and syncU[-1].get("replaced") == ["GILD"] and fu.placed and fu.placed[-1][1] == ["u_book_GILD_20260925_turn_c0_swingend", "u_book_GILD_20260925_turn_c1_trail"], str((wu, syncU[-1:], fu.placed[-1:])))
    rootP = Path(scratch.folder(prefix="orchard-trader-"))
    bpz = B.validate({"name": "pz", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["GILD"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootP, "pz", {"t": "2026-09-25", "kind": "done"}); L.append(rootP, "pz", {"t": "2026-09-26", "kind": "cmd", "cmd": "pause"})
    L.append(rootP, "pz", {"t": "2026-09-26", "kind": "orders", "for": "2026-09-28", "from": "2026-09-25", "orders": []})
    fpz = _FakeBroker(); fpz.live = [B.Order(ticker="GILD", side="BUY", type="Stop", level=100.0, qty=10, why="", coid="pz_GILD_20260925_turn")]
    wp = reconcile_book(bpz, fpz, rootP, "2026-09-26", {}, at=XT.stamp(XT.moment(XT.et("2026-09-26", "15:59"))), log=lambda m: None)
    chk("a paused book is reconciled too: the entry still resting at the broker is not in the intent (no entries while paused) - cancelled", wp == "synced" and fpz.cancelled == ["pz_GILD_20260925_turn"] and fpz.live == [], str((wp, fpz.cancelled)))
    # THE ENTRY DAY'S TRAIL UNDER THE FILL, PLACED AGAIN; A LAGGING POSITIONS VIEW IS NOT A DISAGREEMENT (2026-09-29)
    rootV = Path(scratch.folder(prefix="orchard-trader-"))
    bv = B.validate({"name": "v_book", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["DYNA"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    kidsV = [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.0158, "floor": None, "why": "trail", "qty": 4}, {"side": "SELL", "type": "STP", "level": 156.88, "pct": None, "floor": None, "why": "swing-end", "qty": 4}]
    L.append(rootV, "v_book", {"t": "2026-09-28", "kind": "pick", "names": ["DYNA"]})
    L.append(rootV, "v_book", {"t": "2026-09-28", "kind": "orders", "for": "2026-09-29", "from": "2026-09-28", "orders": [B.to_dict(B.Order(ticker="DYNA", side="BUY", type="STP", level=179.98, qty=4, why="re-entry", coid="v_book_DYNA_20260928_reentry", children=kidsV))]})
    L.append(rootV, "v_book", {"t": "2026-09-28", "kind": "done"})
    L.append(rootV, "v_book", {"t": "2026-09-29", "kind": "fill", "ticker": "DYNA", "side": "BUY", "price": 206.32, "qty": 4, "why": "re-entry", "coid": "v_book_DYNA_20260928_reentry", "at": "20260929-13:30:27"})
    fv = _FakeBroker(); fv.pos = {}                                   # the positions view has not caught up
    fv.live = [B.Order(ticker="DYNA", side="SELL", type="Stop", level=177.14, qty=4, why="", coid="v_book_DYNA_20260928_reentry_c0_trail"), B.Order(ticker="DYNA", side="SELL", type="Stop", level=156.88, qty=4, why="", coid="v_book_DYNA_20260928_reentry_c1_swingend")]
    wv1 = reconcile_book(bv, fv, rootV, "2026-09-29", {}, at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), log=lambda m: None, traded=traded_today([bv], rootV, bv, "2026-09-29"))
    wv2 = reconcile_book(bv, fv, rootV, "2026-09-29", {}, at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), log=lambda m: None, traded=traded_today([bv], rootV, bv, "2026-09-29"))
    trailV = next((o for o in fv.live if o.coid == "v_book_DYNA_20260928_reentry_c0_trail"), None)
    chk("DYNA bought at the open on a gap (206.32 over its 179.98 level): the trail child resting under the level (177.14) is drifted and placed again alone at 203.06, 1.58% under the fill - the study's entry-day stop; the swing's exit with it",
        trailV is not None and abs(trailV.level - 203.06) < 1e-9 and fv.placed and fv.placed[-1][1] == ["v_book_DYNA_20260928_reentry_c0_trail", "v_book_DYNA_20260928_reentry_c1_swingend"], str((fv.placed[-1:], [(o.coid, o.level) for o in fv.live])))
    chk("the positions view missing a name bought today, two rounds running: said as the view lagging, the book never halted", wv1 == "positions lag" and wv2 == "positions lag" and L.replay("v_book", 100000.0, L.read(rootV, "v_book")).status == "running", str((wv1, wv2)))
    # A RESUME WITH A NAME BOUGHT TODAY: the filled entry's row is a fact, not a new buy (2026-09-29, the halt "a buy for DYNA while it is held")
    rootW2 = scratch.folder(prefix="orchard-trader-")
    bw2 = B.validate({"name": "w2", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootW2, "w2", {"t": "2026-09-25", "kind": "pick", "names": ["T"]})
    L.append(rootW2, "w2", {"t": "2026-09-28", "kind": "orders", "for": "2026-09-29", "from": "2026-09-28", "orders": [B.to_dict(B.Order(ticker="T", side="BUY", type="STP", level=100.0, qty=10, why="turn", coid="w2_T_20260928_turn", children=[{"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "swing-end", "qty": 10}]))]})
    L.append(rootW2, "w2", {"t": "2026-09-28", "kind": "done"})
    L.append(rootW2, "w2", {"t": "2026-09-29", "kind": "fill", "ticker": "T", "side": "BUY", "price": 100.0, "qty": 10, "why": "turn", "coid": "w2_T_20260928_turn", "at": "20260929-13:30:01"})
    L.append(rootW2, "w2", {"t": "2026-09-29", "kind": "halt", "reason": "a false one"})
    (Path(rootW2) / "w2" / "commands.jsonl").write_text(json.dumps({"cmd": "resume", "at": "x"}) + "\n", encoding="utf-8")
    aw2 = act_commands([bw2], {}, rootW2, _cmd_at("2026-09-29"), log=lambda m: None, data=dataF)
    stW2 = L.replay("w2", 100000.0, L.read(rootW2, "w2")); lastW2 = next(r for r in reversed(L.read(rootW2, "w2")) if r["kind"] == "orders")
    chk("a resume while T, bought this morning, is held: the filled entry's row stands in the new record as a fact (its children hang on it) and the book runs - no 'buy while held' halt",
        aw2 == {"w2": ["resume"]} and stW2.status == "running" and [o["coid"] for o in lastW2["orders"]] == ["w2_T_20260928_turn"] and lastW2["t"] == "2026-09-29", str((aw2, stW2.status, stW2.reason, [o["coid"] for o in lastW2["orders"]])))
    # A MATE'S SALE STILL SHOWING IN THE VIEW LANDS ON THIS BOOK: the lag rule is the account's (2026-09-30)
    rootX = Path(scratch.folder(prefix="orchard-trader-"))
    bx = B.validate({"name": "x_flat", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    by = B.validate({"name": "y_mate", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["COG"]}, "slots": 1, "capital": 30000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootX, "x_flat", {"t": "2026-09-29", "kind": "done"}); L.append(rootX, "x_flat", {"t": "2026-09-29", "kind": "orders", "for": "2026-09-30", "from": "2026-09-29", "orders": []})
    L.append(rootX, "y_mate", {"t": "2026-09-29", "kind": "fill", "ticker": "COG", "side": "BUY", "price": 111.99, "qty": 5, "why": "reentry", "coid": "y_mate_COG_20260928_reentry", "at": "20260929-13:30:10"})
    L.append(rootX, "y_mate", {"t": "2026-09-29", "kind": "fill", "ticker": "COG", "side": "SELL", "price": 105.0, "qty": 5, "why": "trail", "coid": "y_mate_COG_20260928_reentry_c0_trail", "at": "20260929-15:10:51"})
    fx = _FakeBroker(); fx.pos = {"COG": 5}                            # the account's view still holds the mate's COG
    chk("traded_today names the account's fills of the day, the mate's included", traded_today([bx, by], rootX, bx, "2026-09-29") == {"COG"} and traded_today([bx, by], rootX, bx, "2026-09-28") == set())
    wx1 = reconcile_book(bx, fx, rootX, "2026-09-29", A.others_holdings([bx, by], rootX, bx), at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), log=lambda m: None, traded=traded_today([bx, by], rootX, bx, "2026-09-29"))
    wx2 = reconcile_book(bx, fx, rootX, "2026-09-29", A.others_holdings([bx, by], rootX, bx), at=XT.stamp(XT.moment(XT.et("2026-09-29", "15:59"))), log=lambda m: None, traded=traded_today([bx, by], rootX, bx, "2026-09-29"))
    chk("a flat book sees the mate's sold COG (0 held, 5 in the view) two rounds running: the view lagging on a name the account traded today - never a halt", wx1 == "positions lag" and wx2 == "positions lag" and L.replay("x_flat", 100000.0, L.read(rootX, "x_flat")).status == "running", str((wx1, wx2)))
    # PICKED UP FROM THE LEDGER ALONE (2026-10-03, the halt after a restart): TONIGHT'S CASE - a close decided and refused by the broker,
    # the book halted, resumed in the NEXT session (the command dated after the close), then a fresh process asks the close again
    rootN = scratch.folder(prefix="orchard-trader-n-"); brokersN = {}
    for t in [b["date"] for b in tape[40:by_date[td]]]:
        cycle(book, make_broker(book, brokersN, rootN, data=bars_of), bars_of, rootN, _at(t), log=quiet)
    wN0 = cycle(book, _Failing(make_broker(book, brokersN, rootN, data=bars_of)), bars_of, rootN, _at(td), log=quiet)
    tn = tape[by_date[td] + 1]["date"]
    (Path(rootN) / "t1" / "commands.jsonl").write_text(json.dumps({"cmd": "resume"}) + "\n", encoding="utf-8")
    act_commands([book], brokersN, rootN, XT.stamp(XT.moment(XT.et(tn, "14:36"))), log=quiet, data=bars_of)
    nN = len(L.read(rootN, "t1"))
    wN1 = cycle(book, make_broker(book, {}, rootN, data=bars_of), bars_of, rootN, _at(td), log=quiet)   # a fresh process asks again at that close's moment: nothing remembered
    recsN = L.read(rootN, "t1"); lastN = next(r for r in reversed(recsN) if r["kind"] == "orders")
    chk("THAT NIGHT REPLAYED: a close decided and its placing refused (the place door: no halt, the day closed), a command in the next session, then a fresh process asks that close again - closed: nothing written, no halt, the book running",
        wN0 == "ok" and wN1 == "done already" and len(recsN) == nN and not any(r["kind"] == "halt" for r in recsN) and L.replay("t1", 100000, recsN).status == "running", str((wN0, wN1, len(recsN), nN, [r["kind"] for r in recsN[-4:]])))
    chk("...the command decided from that close at its own moment: the record dated the day the book stands at (the command's session), from the refused close, its next-open orders for the first session after the resume (not the open the refused close was for)",
        lastN["t"] == tn and lastN["from"] == td and lastN["for"] == B.open_for(XT.et(tn, "14:36")) and lastN["for"] > tn, str({k: lastN.get(k) for k in ("t", "from", "for", "at")}))
    wN2 = cycle(book, make_broker(book, {}, rootN, data=bars_of), bars_of, rootN, _at(tn), log=quiet)
    chk("...and the resume's session's own close is cycled as ever (its orders record written)", wN2 != "halted" and any(r["kind"] == "orders" and r["from"] == tn for r in L.read(rootN, "t1")), wN2)
    # A CLOSE HALTED BEFORE IT WAS DECIDED (the risk stage's veto, before the orders record), asked every round while halted, resumed in the next session
    rootQ = scratch.folder(prefix="orchard-trader-q-"); brokersQ = {}
    for t in [b["date"] for b in tape[40:by_date[td]]]:
        cycle(book, make_broker(book, brokersQ, rootQ, data=bars_of), bars_of, rootQ, _at(t), log=quiet)
    _risk = B.risk

    def _veto(*a_, **k_):
        raise B.Halt("a rigged veto: the orders contradict the state")
    try:
        B.risk = _veto
        wQ = [cycle(book, make_broker(book, brokersQ, rootQ, data=bars_of), bars_of, rootQ, _at(td), log=quiet) for _ in range(3)]
    finally:
        B.risk = _risk
    haltsQ = [r for r in L.read(rootQ, "t1") if r["kind"] == "halt"]
    chk("a close halted before it was decided (the risk stage's veto), asked three rounds while halted: halted, then halted already - the halt recorded once, no orders from that close",
        wQ == ["halted", "halted already", "halted already"] and len(haltsQ) == 1 and not any(r["kind"] == "orders" and r["from"] == td for r in L.read(rootQ, "t1")), str((wQ, len(haltsQ))))
    (Path(rootQ) / "t1" / "commands.jsonl").write_text(json.dumps({"cmd": "resume"}) + "\n", encoding="utf-8")
    atQ = XT.stamp(XT.moment(XT.et(tn, "11:00")))
    begin(book, lambda: make_broker(book, {}, rootQ, data=bars_of), rootQ, atQ, lambda: {}, log=quiet)          # the round in the next session begins: the halted close's next open has passed - it is closed, halted
    act_commands([book], brokersQ, rootQ, atQ, log=quiet, data=bars_of)
    nQ = len(L.read(rootQ, "t1"))
    wQ2 = cycle(book, make_broker(book, {}, rootQ, data=bars_of), bars_of, rootQ, _at(td), log=quiet)
    recQ = L.read(rootQ, "t1"); stQ = L.replay("t1", 100000, recQ)
    undQ = [r for r in recQ if r["kind"] == "undecided" and r["t"] == td]
    chk("...the next session's round: the halted close, its next open passed, is closed as could not be decided (halted: its reason); the resume then derives from it (the book stands at a day not ended), and a fresh process asking that close again writes nothing",
        stQ.status == "running" and len(undQ) == 1 and undQ[0]["why"].startswith("halted: a rigged veto") and stQ.decided == td and stQ.closed == td and wQ2 == "done already" and len(recQ) == nQ, str((stQ.status, undQ, stQ.decided, wQ2)))
    # THE PAPER BOOK AT A LATE OPEN (2026-11-04), on a trace of 11-02: IBKR's status for an opening buy at the bell and after it
    REASON_L = "Cancelled by System: At the open order can not be executed."

    class _LateBroker:
        mode = "ibkr-paper"
        def __init__(self): self.word = {}; self.sent = []; self.asked = 0; self.fail = None; self.live = []; self.placed = []; self.cancelled = []; self.pos = {}; self.fills_ = []
        def order_ends(self, coids): self.asked += 1; return {c: self.word[c] for c in coids if c in self.word}
        def send(self, t, order):
            if self.fail:
                raise self.fail
            self.sent.append(order); self.live.append(B.Order(ticker=order.ticker, side=order.side, type="MKT", level=None, qty=order.qty, why="", coid=order.coid))
        def resting(self): return list(self.live)
        def cancel_orders(self, coids): self.cancelled += list(coids); self.live = [o for o in self.live if o.coid not in set(coids)]
        def place(self, t, orders, at): self.placed.append((t, [o.coid for o in orders]))
        def positions(self): return {tk: (q, 0.0) for tk, q in self.pos.items()}
        def settle(self, t): out, self.fills_ = self.fills_, []; return out
        def executions(self, days=3): return []
    word_l = lambda status, reason="", late=False: {"status": status, "filled": 0, "reason": reason, "late_open": late}
    day_l = "2026-09-29"
    at_l = lambda hhmm, ss=0: XT.stamp(XT.moment(XT.et(day_l, hhmm, ss)))

    def book_l(name, side="BUY", status=None):
        rootL = Path(scratch.folder(prefix="orchard-late-"))
        bk = B.validate({"name": name, "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["EXO"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
        if side == "SELL":
            L.append(rootL, name, {"t": "2026-09-25", "kind": "fill", "ticker": "EXO", "side": "BUY", "price": 170.0, "qty": 12, "why": "entry", "coid": name + "_EXO_1_entry", "fee": 0.0})
        L.append(rootL, name, {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "for": day_l, "at": "20260928-16:30:00", "orders": [B.to_dict(B.Order(ticker="EXO", side=side, type="MOO", level=None, qty=12, why="follow", coid=name + "_EXO_20260928.s0_follow"))]})
        L.append(rootL, name, {"t": "2026-09-28", "kind": "done"})
        if status:
            L.append(rootL, name, {"t": "2026-09-28", "kind": "cmd", "cmd": status})
        return bk, rootL
    bl, rootLt = book_l("lt"); coid_l = "lt_EXO_20260928.s0_follow"; new_l = "lt_EXO_20260928.s0r_follow"
    fl = _LateBroker(); quiet_l = []
    before_bell = opening_orders(bl, fl, rootLt, at_l("09:29", 36), quiet_l.append)
    asked_before = fl.asked
    fl.word = {coid_l: word_l("Submitted")}
    at_bell = opening_orders(bl, fl, rootLt, at_l("09:30", 11), quiet_l.append)
    recs_bell = [r["kind"] for r in L.read(rootLt, "lt")]
    chk("A LATE OPEN, BEFORE ITS CANCEL: before the bell IBKR is not asked; at the bell it works the order (the trace's Submitted at 23:30:11): nothing written, nothing sent, read again",
        before_bell is False and asked_before == 0 and at_bell is True and fl.sent == [] and "order_end" not in recs_bell, (before_bell, asked_before, at_bell, fl.sent, recs_bell))
    fl.word = {coid_l: word_l("Cancelled", REASON_L, True)}
    after_cancel = opening_orders(bl, fl, rootLt, at_l("09:30", 31), quiet_l.append)
    recs_c = L.read(rootLt, "lt")
    ended = [r for r in recs_c if r["kind"] == "order_end"]
    sent_r = [r for r in recs_c if r["kind"] == "resend"]
    chk("IBKR'S SYSTEM CANCELS IT AT 23:30:31, THE AUCTION LATE: one market order for the day under its own client id, its quantity and side and why; the ledger holds IBKR's reason and the deed before the broker heard it",
        after_cancel is False and [(o.type, o.side, o.qty, o.ticker, o.why, o.coid) for o in fl.sent] == [("MKT", "BUY", 12, "EXO", "follow", new_l)] and len(ended) == 1 and ended[0]["reason"] == REASON_L and len(sent_r) == 1 and sent_r[0]["of"] == coid_l,
        (fl.sent, ended, sent_r))
    n_l = len(L.read(rootLt, "lt"))
    again_l = opening_orders(bl, _LateBroker(), rootLt, at_l("09:31"), quiet_l.append)
    again_f = opening_orders(bl, fl, rootLt, at_l("09:32"), quiet_l.append)
    syn_l = reconcile_book(bl, fl, rootLt, day_l, {}, at=at_l("09:32"), log=quiet_l.append)
    chk("ONE MARKET ORDER, WHATEVER ASKS AGAIN: a fresh process and the next rounds send nothing and write nothing; the reconcile neither cancels what was sent nor hands it over; the last orders record stands as what was sent",
        again_l is False and again_f is False and len(fl.sent) == 1 and len(L.read(rootLt, "lt")) == n_l and fl.cancelled == [] and fl.placed == [] and syn_l == "in sync" and [od["coid"] for od in L.last_orders(L.read(rootLt, "lt"))["orders"]] == [new_l],
        (again_l, again_f, len(fl.sent), fl.cancelled, fl.placed, syn_l))
    fl.live = []
    syn_l2 = reconcile_book(bl, fl, rootLt, day_l, {}, at=at_l("09:33"), log=quiet_l.append)
    chk("...and gone from IBKR's list before its fill reached the ledger, it is not handed over again: a duplicate is the one cost never paid", fl.placed == [] and fl.sent[1:] == [] and syn_l2 == "in sync", (fl.placed, syn_l2))
    fl.fills_ = [B.Fill(t=day_l, ticker="EXO", side="BUY", price=80.8, qty=12, why="follow", coid=new_l, fee=1.0, at="20260929-13:32:00")]
    fl.pos = {"EXO": 12}
    fills_round([bl], {}, rootLt, at=at_l("09:34"), broker_of=lambda bk: fl, log=quiet_l.append)
    st_l = L.replay("lt", 100000, L.read(rootLt, "lt"))
    day_cand = {"t": XT.et(day_l, "00:00"), "t_end": XT.et(day_l, "23:59"), "o": 80.0}

    class _DaysL:
        def __init__(self, rows): self.rows = rows
        def __len__(self): return len(self.rows)
        def __getitem__(self, i): return self.rows[i]
    door_was = TL_L.Door
    TL_L.Door = lambda clock, src, cal: type("D", (), {"candles": lambda self, name, size: _DaysL([day_cand])})()
    try:
        slips_owed(bl, XT.et(day_l, "23:59"), lambda: None, rootLt, quiet_l.append)
        slips_owed(bl, XT.et(day_l, "23:59"), lambda: None, rootLt, quiet_l.append)
    finally:
        TL_L.Door = door_was
    slips_l = [r for r in L.read(rootLt, "lt") if r["kind"] == "slip"]
    view_l = L.opening_ends(L.read(rootLt, "lt"))
    chk("ONE FILL, ITS SLIP AGAINST THE OFFICIAL OPEN: the fill enters under the sent order's id and the position is held; bought 80.80 against the open 80.00 is 1.00 % worse, recorded once; the pane's row says IBKR's reason, the sending, the fill and the slip",
        st_l.by_ticker() == {"EXO": 12} and len(slips_l) == 1 and abs(slips_l[0]["slip"] - 1.0) < 1e-9 and slips_l[0]["open"] == 80.0
        and view_l == [{"t": day_l, "at": at_l("09:30", 31), "ticker": "EXO", "side": "BUY", "qty": 12, "status": "Cancelled", "reason": REASON_L, "sent": new_l, "sent_at": at_l("09:30", 31), "failed": None, "price": 80.8, "open": 80.0, "slip": slips_l[0]["slip"]}], (st_l.by_ticker(), slips_l, view_l))
    bo2, rootOurs = book_l("ou"); fo2 = _LateBroker(); fo2.word = {"ou_EXO_20260928.s0_follow": word_l("Cancelled")}
    w_o = opening_orders(bo2, fo2, rootOurs, at_l("09:31"), quiet_l.append)
    chk("A CANCEL WITH NO SYSTEM'S REASON (ours): nothing sent again; its end is written once", w_o is False and fo2.sent == [] and [r["reason"] for r in L.read(rootOurs, "ou") if r["kind"] == "order_end"] == [""] and not [r for r in L.read(rootOurs, "ou") if r["kind"] == "resend"], fo2.sent)
    bo3, rootLate = book_l("lc"); fo3 = _LateBroker(); fo3.word = {"lc_EXO_20260928.s0_follow": word_l("Cancelled", REASON_L, True)}
    opening_orders(bo3, fo3, rootLate, at_l("16:01"), quiet_l.append)
    bo4, rootPz = book_l("pz", status="pause"); fo4 = _LateBroker(); fo4.word = {"pz_EXO_20260928.s0_follow": word_l("Cancelled", REASON_L, True)}
    opening_orders(bo4, fo4, rootPz, at_l("09:31"), quiet_l.append)
    bo5, rootPs = book_l("ps", side="SELL", status="pause"); fo5 = _LateBroker(); fo5.word = {"ps_EXO_20260928.s0_follow": word_l("Cancelled", REASON_L, True)}
    opening_orders(bo5, fo5, rootPs, at_l("09:31"), quiet_l.append)
    chk("...read after the close: its end written, nothing sent; a paused book sends no buy, and its sell goes - the side named on the order",
        fo3.sent == [] and [r["kind"] for r in L.read(rootLate, "lc")].count("order_end") == 1 and fo4.sent == [] and [(o.side, o.type) for o in fo5.sent] == [("SELL", "MKT")], (fo3.sent, fo4.sent, fo5.sent))
    bo6, rootFail = book_l("fa"); fo6 = _LateBroker(); fo6.word = {"fa_EXO_20260928.s0_follow": word_l("Cancelled", REASON_L, True)}; fo6.fail = RuntimeError("no session")
    opening_orders(bo6, fo6, rootFail, at_l("09:31"), quiet_l.append)
    fo6.fail = None
    opening_orders(bo6, fo6, rootFail, at_l("09:32"), quiet_l.append)
    reconcile_book(bo6, fo6, rootFail, day_l, {}, at=at_l("09:33"), log=quiet_l.append)
    view_f = L.opening_ends(L.read(rootFail, "fa"))
    chk("THE SENDING FAILS: said on the ledger and the pane, its state not known - never sent a second time",
        fo6.sent == [] and fo6.placed == [] and len(view_f) == 1 and "no session" in (view_f[0]["failed"] or ""), (fo6.sent, fo6.placed, view_f))
    # the wait between rounds: on a hand clock, asleep until the bell, then IBKR's word at once and again until its cancel
    bw_, rootW = book_l("wt"); fw = _LateBroker(); clock_w = [XT.et(day_l, "09:29", 0)]
    was_now = XT.now; XT.now = lambda: XT.moment(clock_w[0])
    slept, asked_w = [], []

    def sleep_w(secs):
        slept.append(secs); clock_w[0] += int(round(secs * XT.NS))
        fw.word = {"wt_EXO_20260928.s0_follow": word_l("Cancelled", REASON_L, True) if clock_w[0] >= XT.et(day_l, "09:30", 25) else word_l("Submitted")}
    was_mb = globals()["make_broker"]
    globals()["make_broker"] = lambda bk, brokers, root: (asked_w.append(clock_w[0]), fw)[1]
    try:
        start_w = clock_w[0]
        between_rounds([bw_], {}, rootW, log=quiet_l.append, sleep=sleep_w)
        first_wait, first_asked, first_sent = list(slept), [(a - start_w) / XT.NS for a in asked_w], list(fw.sent)
        slept.clear(); asked_w.clear()
        between_rounds([bw_], {}, rootW, log=quiet_l.append, sleep=sleep_w)
    finally:
        XT.now = was_now
        globals()["make_broker"] = was_mb
    chk("THE WAIT BETWEEN ROUNDS: IBKR asked at the wait's start, then not until the bell, then every few seconds while it works the order, the cancel answered within them; nothing sent once it is over; the queues read every nap, the wait its whole length",
        first_asked == [0.0, 60.0] + [60.0 + WATCH_SECS * k for k in range(1, 6)] and len(first_sent) == 1 and len(fw.sent) == 1 and len(asked_w) == 1
        and all(x <= QUEUE_NAP_SECS for x in first_wait + slept) and abs(sum(first_wait) - ROUND_SECS) < 1e-6, (first_asked, len(first_wait), sum(first_wait), len(asked_w), fw.sent))
    # A COMMAND IS TAKEN WHEN IT ARRIVES (2026-12-12): on a hand clock, the wait ends for a queue line the round's taking did not leave - written
    # during the wait, at the next nap; written after the taking and before the wait, at once - and never for a line the round left (an unknown
    # command, a taking that failed): that wait runs its whole length, so the rounds do not run back to back
    clock_q, said_q = [XT.et(day_l, "12:00", 0)], []

    def book_q(name):
        return B.validate({"name": name, "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["EXO"]}, "slots": 1, "capital": 100000, "mode": "sim", "repick": "never"}), Path(scratch.folder(prefix="orchard-queue-"))

    def wait_q(bk_, root_, left, write_at=None, line=None):
        start, naps, wrote = clock_q[0], [], []

        def sleep_q(secs):
            naps.append(secs); clock_q[0] += int(round(secs * XT.NS))
            if write_at is not None and not wrote and clock_q[0] >= start + write_at * XT.NS:
                L.queue_command(root_, bk_.name, line); wrote.append(clock_q[0])
        between_rounds([bk_], {}, root_, left=left, log=said_q.append, sleep=sleep_q)
        return (clock_q[0] - start) / XT.NS, naps

    def take_q(bk_, root_):
        left = {}
        act_commands([bk_], {}, root_, _cmd_at("2026-09-29"), log=said_q.append, data=lambda: None, left=left)
        return left
    was_now = XT.now; XT.now = lambda: XT.moment(clock_q[0])
    was_st = globals()["_stands"]
    try:
        qa, rqa = book_q("qa")
        left_a = take_q(qa, rqa)
        waited_a, naps_a = wait_q(qa, str(rqa), left_a, write_at=10, line={"cmd": "resume", "at": "2026-12-12 02:26:09"})
        qb, rqb = book_q("qb")
        left_b = take_q(qb, rqb)
        L.queue_command(str(rqb), "qb", {"cmd": "pause", "at": "2026-12-12 02:26:09"})   # written while the round was in its last steps, after its taking
        waited_b, naps_b = wait_q(qb, str(rqb), left_b)
        qc, rqc = book_q("qc")
        L.queue_command(str(rqc), "qc", {"cmd": "explode", "at": "2026-12-12 02:26:09"})
        left_c = take_q(qc, rqc)
        waited_c, naps_c = wait_q(qc, str(rqc), left_c)
        waited_c2, _n = wait_q(qc, str(rqc), left_c, write_at=20, line={"cmd": "resume", "at": "2026-12-12 02:26:17"})   # a new line behind the unknown one is new: the round begins
        left_c3 = take_q(qc, rqc)                                                       # ...and cannot take it either: the wait after that round runs its whole length
        waited_c3, _n = wait_q(qc, str(rqc), left_c3)
        qd, rqd = book_q("qd")
        L.queue_command(str(rqd), "qd", {"cmd": "resume", "at": "2026-12-12 02:26:09"})
        globals()["_stands"] = lambda st, at: (_ for _ in ()).throw(RuntimeError("the rig's taking fails"))
        left_d = take_q(qd, rqd)
        globals()["_stands"] = was_st
        waited_d, naps_d = wait_q(qd, str(rqd), left_d)
        qe, rqe = book_q("qe")
        waited_e, naps_e = wait_q(qe, str(rqe), take_q(qe, rqe))
    finally:
        XT.now = was_now
        globals()["_stands"] = was_st
    chk("A COMMAND IS TAKEN WHEN IT ARRIVES: a line written during the wait (at 10 s) ends it at the next nap (waited %.0f s, every nap at most %d s)" % (waited_a, QUEUE_NAP_SECS),
        left_a == {"qa": 0} and 10 <= waited_a <= 10 + QUEUE_NAP_SECS and all(x <= QUEUE_NAP_SECS for x in naps_a), (left_a, waited_a, naps_a[-3:]))
    chk("...a line untaken when the wait begins but written after the round's taking ends it at once (no nap)", left_b == {"qb": 0} and waited_b == 0 and naps_b == [], (left_b, waited_b, naps_b))
    chk("...a line the round left (an unknown command, said and left) does not end it: the wait runs its whole length; a new line behind it does (the round begins), and the round after, which cannot take it either, is followed by a whole wait",
        left_c == {"qc": 1} and abs(waited_c - ROUND_SECS) < 1e-6 and 20 <= waited_c2 <= 20 + QUEUE_NAP_SECS and left_c3 == {"qc": 2} and abs(waited_c3 - ROUND_SECS) < 1e-6
        and any("left in the queue" in m for m in said_q), (left_c, waited_c, waited_c2, left_c3, waited_c3))
    chk("...a taking that failed (said, next round) leaves no count: its line is read as the round left it, and the wait runs its whole length",
        left_d == {} and abs(waited_d - ROUND_SECS) < 1e-6 and any("the rig's taking fails" in m and "next round" in m for m in said_q), (left_d, waited_d))
    chk("...nothing waiting: the wait runs its whole length, the queues read every nap", abs(waited_e - ROUND_SECS) < 1e-6 and all(x <= QUEUE_NAP_SECS for x in naps_e) and len(naps_e) >= ROUND_SECS // QUEUE_NAP_SECS, (waited_e, len(naps_e)))
    # THE ORDER WINDOW AT THE RECONCILE'S DOOR: a next-open buy from Monday's close is handed over before Tuesday's open; after it, unfilled, it is over
    rootO = Path(scratch.folder(prefix="orchard-window-"))
    bo = B.validate({"name": "ow", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["GILD"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootO, "ow", {"t": "2026-09-28", "kind": "pick", "names": ["GILD"]})
    L.append(rootO, "ow", {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "for": "2026-09-29", "at": "20260928-16:30:00", "orders": [B.to_dict(B.Order(ticker="GILD", side="BUY", type="MOO", level=None, qty=10, why="follow", coid="ow_GILD_20260928_follow", children=[{"side": "SELL", "type": "STP", "level": 90.0, "pct": None, "floor": None, "why": "turn-exit", "qty": 10}]))]})
    L.append(rootO, "ow", {"t": "2026-09-28", "kind": "done"})
    fo = _FakeBroker()
    wO1 = reconcile_book(bo, fo, rootO, "2026-09-28", {}, at=XT.stamp(XT.moment(XT.et("2026-09-28", "16:10"))), log=lambda m: None)
    placedO = list(fo.placed); fo.placed = []
    liveO = sorted(o.coid for o in fo.live)
    wOm = reconcile_book(bo, fo, rootO, "2026-09-29", {}, at=XT.stamp(XT.moment(XT.et("2026-09-29", "09:30", 13))), log=lambda m: None)
    chk("AN OPENING ORDER'S END IS IBKR'S WORD: 13 s after Tuesday's bell the next-open buy and its exit still rest at IBKR, unfilled (its exchange has not opened the name yet) - nothing cancelled, nothing placed again, in sync",
        wOm == "in sync" and fo.cancelled == [] and fo.placed == [] and sorted(o.coid for o in fo.live) == liveO and len(liveO) >= 2, str((wOm, fo.cancelled, fo.placed, liveO)))
    fo.live = []
    wO2 = reconcile_book(bo, fo, rootO, "2026-09-29", {}, at=XT.stamp(XT.moment(XT.et("2026-09-29", "10:00"))), log=lambda m: None)
    chk("the order window at the reconcile: Monday's next-open buy is handed over before Tuesday's open (with its exit); after that open, unfilled, it is over - nothing placed again, nothing missing",
        wO1 == "synced" and placedO and placedO[-1][1] == ["ow_GILD_20260928_follow"] and wO2 == "in sync" and fo.placed == [], str((wO1, placedO, wO2, fo.placed)))
    # A COMMAND ENDS A RUN OF DISAGREEMENTS: positions differ (recorded), a command, they differ again - a first again, not a halt
    rootD = Path(scratch.folder(prefix="orchard-differ-"))
    bdd = B.validate({"name": "dd", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["GILD"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"})
    L.append(rootD, "dd", {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "for": "2026-09-29", "orders": []}); L.append(rootD, "dd", {"t": "2026-09-28", "kind": "done"})
    fd = _FakeBroker(); fd.pos = {"BOLT": 5}
    atD = XT.stamp(XT.moment(XT.et("2026-09-29", "11:00")))
    wD1 = reconcile_book(bdd, fd, rootD, "2026-09-29", {}, at=atD, log=lambda m: None)
    L.append(rootD, "dd", {"t": "2026-09-29", "kind": "cmd", "cmd": "pause"})
    wD2 = reconcile_book(bdd, fd, rootD, "2026-09-29", {}, at=atD, log=lambda m: None)
    wD3 = reconcile_book(bdd, fd, rootD, "2026-09-29", {}, at=atD, log=lambda m: None)
    fd.pos = {}
    wD4 = reconcile_book(bdd, fd, rootD, "2026-09-29", {}, at=atD, log=lambda m: None)
    kindsD = [r["kind"] for r in L.read(rootD, "dd") if r["kind"] in ("differ", "agree", "halt", "cmd")]
    chk("the positions' disagreement in the ledger: differ (recorded), a command, differ again = a first again (recorded), the next = two running (halted); the record kinds in order",
        wD1 == "positions differ" and wD2 == "positions differ" and wD3 == "halted" and kindsD[:4] == ["differ", "cmd", "differ", "halt"], str((wD1, wD2, wD3, wD4, kindsD)))
    rootA = Path(scratch.folder(prefix="orchard-agree-"))
    L.append(rootA, "dd", {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "for": "2026-09-29", "orders": []}); L.append(rootA, "dd", {"t": "2026-09-28", "kind": "done"})
    fa = _FakeBroker(); fa.pos = {"BOLT": 5}
    wA1 = reconcile_book(bdd, fa, rootA, "2026-09-29", {}, at=atD, log=lambda m: None)
    fa.pos = {}
    wA2 = reconcile_book(bdd, fa, rootA, "2026-09-29", {}, at=atD, log=lambda m: None)
    wA3 = reconcile_book(bdd, fa, rootA, "2026-09-29", {}, at=atD, log=lambda m: None)
    fa.pos = {"BOLT": 5}
    wA4 = reconcile_book(bdd, fa, rootA, "2026-09-29", {}, at=atD, log=lambda m: None)
    kindsA = [r["kind"] for r in L.read(rootA, "dd") if r["kind"] in ("differ", "agree", "halt")]
    chk("positions differ, then agree (recorded once), then differ again: a first again, not a halt", (wA1, wA2, wA3, wA4) == ("positions differ", "in sync", "in sync", "positions differ") and kindsA == ["differ", "agree", "differ"], str((wA1, wA2, wA3, wA4, kindsA)))
    # THE MIX BOOK (2026-10-25): two sleeves over a tape - the models and the definition injected at the engine's seat, the ids the tape's
    # own words (ticker_of identity), the sim broker filling at the next open. X 100 then 110 from 01-07, Y 50 throughout.
    rootM = Path(scratch.folder(prefix="orchard-mixbook-"))
    sessM = [d for d in B._calendar().dates if "2026-01-02" <= d <= "2026-02-03"]
    rowsX = [{"date": d, "o": (110.0 if d >= "2026-01-07" else 100.0), "h": (111.0 if d >= "2026-01-07" else 101.0), "l": (109.0 if d >= "2026-01-07" else 99.0), "c": (110.0 if d >= "2026-01-07" else 100.0)} for d in sessM]
    rowsY = [{"date": d, "o": 50.0, "h": 51.0, "l": 49.0, "c": 50.0} for d in sessM]
    tapeM = tape_of({"X": rowsX, "Y": rowsY})
    mixdefM = {"name": "m", "reset": "1M", "borrowing": 0.06, "sleeves": [{"name": "a", "allocation": 1.0, "rule": {}, "slots": 2, "names": ["X", "Y"], "spec": "rule:a"},
                                                                           {"name": "b", "allocation": 0.5, "rule": {}, "slots": 1, "names": ["X"], "spec": "rule:b"}]}   # each sleeve its own spec: a model is the sleeve's rule over a name at a moment
    buyM = [{"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn", "children": []}]
    sellM = [{"side": "SELL", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn-exit", "children": []}]
    saysM = {("a", "X"): {"2026-01-05": (buyM, False), "2026-01-07": (sellM, True)}, ("a", "Y"): {"2026-01-05": (buyM, False)}, ("b", "X"): {"2026-01-05": (buyM, False)}}   # by (sleeve, name): what the model says at that close; before its first word flat, after it holding, after a sell flat

    callsM = []

    def model_m(book_, sleeve, sid, src, end, cal=None):
        callsM.append((sleeve["name"], sid, int(end)))
        d = XT.label_at(B._calendar(), int(end) - 1)                          # the session that ended at `end`: the calendar's label of the day holding its last moment
        said = saysM[(sleeve["name"], sid)]
        if d in said:
            return said[d]
        past = [k for k in said if k < d]
        if not past:
            return [], False
        rows, _h = said[max(past)]
        return [], rows[0]["side"] == "BUY"
    bookM = B.validate({"name": "mb", "rule": "mix:m", "capital": 100000, "mode": "sim"}, mixes={"m": {"sleeves": [{"name": "a", "allocation": 1.0}, {"name": "b", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}})
    _defM, _modM, _idM, _tkM = MB.definition, MB.model, globals()["id_data"], globals()["ticker_of"]
    brokersM = {}
    try:
        MB.definition = lambda book_, *a_, **k_: mixdefM
        MB.model = model_m
        globals()["id_data"] = tapeM
        globals()["ticker_of"] = lambda sid, t: sid
        wM = {}
        for t in [d for d in sessM if "2026-01-05" <= d <= "2026-01-30"]:
            wM[t] = cycle(bookM, make_broker(bookM, brokersM, rootM, data=tapeM), tapeM, rootM, _at(t), log=quiet)
        recsM = L.read(rootM, "mb"); stM = L.replay("mb", 100000, recsM)
        kindsM = [(r["t"], r["kind"]) for r in recsM]
        resets = [r for r in recsM if r["kind"] == "reset"]
        o1 = next(r for r in recsM if r["kind"] == "orders" and r["from"] == "2026-01-05")
        chk("THE MIX BOOK'S FIRST CLOSE: the reset first (its first close - a 100,000 / b 50,000 of the 100,000), then the orders - a buys X 500 and Y 1000, b buys X 500, each on its sleeve with the sleeve's place in the id",
            resets and (resets[0]["t"], resets[0]["equity"]) == ("2026-01-05", 100000.0) and resets[0]["sleeves"] == {"a": {"cash": 100000.0, "base": 100000.0}, "b": {"cash": 50000.0, "base": 50000.0}}
            and kindsM.index(("2026-01-05", "reset")) < kindsM.index(("2026-01-05", "orders"))
            and [(o["sleeve"], o["ticker"], o["side"], o["qty"], o["coid"]) for o in o1["orders"]] == [("a", "X", "BUY", 500, "mb_X_20260105.s0_turn"), ("a", "Y", "BUY", 1000, "mb_Y_20260105.s0_turn"), ("b", "X", "BUY", 500, "mb_X_20260105.s1_turn")],
            str((wM.get("2026-01-05"), resets[:1], [(o["sleeve"], o["ticker"], o["qty"], o["coid"]) for o in o1["orders"]])))
        fillsM = [r for r in recsM if r["kind"] == "fill"]
        chk("THE FILLS CARRY THEIR SLEEVE (from the ledger's orders records): three buys at 01-06's open, a/X a/Y b/X; the ledger's lots per sleeve, the broker's X 1000 = the two lots summed - the positions agree, the cycles went on",
            sorted((f["t"], f["sleeve"], f["ticker"], f["qty"], f["price"]) for f in fillsM[:3]) == [("2026-01-06", "a", "X", 500, 100.0), ("2026-01-06", "a", "Y", 1000, 50.0), ("2026-01-06", "b", "X", 500, 100.0)]
            and all(w == "ok" for w in wM.values()), str((wM, [(f["t"], f.get("sleeve"), f["ticker"], f["qty"]) for f in fillsM])))
        i1 = next((r for r in recsM if r["kind"] == "interest"), None)
        chk("THE INTEREST, a sim book's: 01-06's close charges 6 % a year on the 50,000 borrowed (three buys of 50,000 against 100,000) over the stretch since the reset's moment, 01-05's end (one day of 365.25) = 8.21; the record keeps both moments",
            i1 is not None and i1["t"] == "2026-01-06" and i1["since"] == XT.stamp(XT.moment(XT.et("2026-01-06", "00:00"))) and i1["at"] == XT.stamp(XT.moment(XT.et("2026-01-07", "00:00"))) and abs(i1["amount"] - 50000.0 * 0.06 / 365.25) < 1e-6
            and resets[0].get("at") == i1["since"], str(i1))
        sX = next((r for r in recsM if r["kind"] == "orders" and r["from"] == "2026-01-07"), None)
        fX = next((f for f in fillsM if f["side"] == "SELL"), None)
        chk("A SLEEVE'S SELL: at 01-07's close a's model leaves X - a sells its 500 at 01-08's open at 110 (b's 500 stay); afterwards a's lot of X is gone and b's remains",
            sX is not None and [(o["sleeve"], o["ticker"], o["side"], o["qty"], o["coid"]) for o in sX["orders"]] == [("a", "X", "SELL", 500, "mb_X_20260107.s0_turnexit")]
            and fX is not None and (fX["t"], fX["sleeve"], fX["qty"], fX["price"]) == ("2026-01-08", "a", 500, 110.0)
            and sorted(stM.positions) == ["a/Y", "b/X"] and stM.by_ticker() == {"X": 500, "Y": 1000}, str((sX and sX["orders"], fX, sorted(stM.positions), stM.by_ticker())))
        paid = sum(r["amount"] for r in recsM if r["kind"] == "interest")
        E2 = 100000.0 + 5000.0 + 5000.0 - paid                       # a's X +5,000, b's X +5,000 (both up 10), less the nights' interest
        r2 = resets[-1] if len(resets) > 1 else None
        chk("THE SECOND RESET at 01-30's close (02-02 begins February): equity = 110,000 less the interest paid; a's base the whole equity, its cash that less its Y lot (50,000); b's base half, its cash that less its X lot (55,000) - borrowed",
            r2 is not None and r2["t"] == "2026-01-30" and abs(r2["equity"] - E2) < 1e-6 and abs(r2["sleeves"]["a"]["base"] - E2) < 1e-6 and abs(r2["sleeves"]["a"]["cash"] - (E2 - 50000.0)) < 1e-6
            and abs(r2["sleeves"]["b"]["base"] - E2 / 2) < 1e-6 and abs(r2["sleeves"]["b"]["cash"] - (E2 / 2 - 55000.0)) < 1e-6 and len(resets) == 2, str((len(resets), r2, E2)))
        freshM = make_broker(bookM, {}, rootM, data=tapeM)
        chk("A FRESH PROCESS rebuilds the sim from the ledger by ticker: X 500 (b's lot), Y 1000 (a's) - the sleeves' lots summed, as the broker holds them", {tk: q for tk, (q, _e) in freshM.positions().items()} == {"X": 500, "Y": 1000}, str(freshM.positions()))
        (Path(rootM) / "mb" / "commands.jsonl").write_text(json.dumps({"cmd": "pause", "at": "x"}) + "\n", encoding="utf-8")
        act_commands([bookM], brokersM, rootM, _cmd_at("2026-02-02"), log=quiet, data=tapeM)
        stP = L.replay("mb", 100000, L.read(rootM, "mb")); lastP = L.last_orders(L.read(rootM, "mb"))
        chk("A COMMAND on a mix book goes through the one derivation: paused from the pane, its orders derived again from 01-30's close (nothing to place - the lots stay, no entries), the book paused", stP.status == "paused" and lastP["from"] == "2026-01-30" and lastP["t"] == "2026-02-02" and lastP["orders"] == [], str((stP.status, lastP)))
        n0 = len(callsM); _new_round()
        bookM2 = B.validate({"name": "mb2", "rule": "mix:m", "capital": 50000, "mode": "sim"}, mixes={"m": {"sleeves": [{"name": "a", "allocation": 1.0}, {"name": "b", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}})
        rootM2 = Path(scratch.folder(prefix="orchard-mixbook2-"))
        cycle(bookM, make_broker(bookM, brokersM, rootM, data=tapeM), tapeM, rootM, _at("2026-02-02"), log=quiet)
        n1 = len(callsM)
        cycle(bookM2, make_broker(bookM2, {}, rootM2, data=tapeM), tapeM, rootM2, _at("2026-02-02"), log=quiet)
        chk("ONE MODEL PER ROUND: a second book of the same mix cycled at the same close (a mirror's case) asks the engine for nothing - the three models were computed once", n1 - n0 == 3 and len(callsM) == n1, str((n0, n1, len(callsM))))
        bookM3 = B.validate({"name": "mb3", "rule": "mix:m", "capital": 100000, "mode": "sim"}, mixes={"m": {"sleeves": [{"name": "a", "allocation": 1.0}, {"name": "b", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}})
        rootM3 = Path(scratch.folder(prefix="orchard-mixbook3-")); brokersM3 = {}; _new_round()
        cycle(bookM3, make_broker(bookM3, brokersM3, rootM3, data=tapeM), tapeM, rootM3, _at("2026-01-05"), log=quiet)
        heldM3 = make_broker(bookM3, brokersM3, rootM3, data=tapeM)
        calM3 = B._calendar(); passed = int(calM3.closes[calM3.index("2026-01-06")])
        for tk in ("X", "Y"):
            heldM3.upto[tk] = passed                                     # a process's memory: its cursor carried past 01-06's open, nothing filled
        _new_round()
        cycle(bookM3, make_broker(bookM3, brokersM3, rootM3, data=tapeM), tapeM, rootM3, _at("2026-01-06"), log=quiet)
        fillsM3 = sorted((r["t"], r["sleeve"], r["ticker"], r["qty"], r["price"]) for r in L.read(rootM3, "mb3") if r["kind"] == "fill")
        chk("NO MEMORY BETWEEN ASKS, THE MIRROR'S BROKER TOO: a broker whose cursor a process carried past 01-06's open without a fill is not the one the 01-06 close asks - the broker is the ledger's, and the three buys fill at 01-06's open",
            fillsM3 == [("2026-01-06", "a", "X", 500, 100.0), ("2026-01-06", "a", "Y", 1000, 50.0), ("2026-01-06", "b", "X", 500, 100.0)] and brokersM3 == {}, str((fillsM3, list(brokersM3))))
        # (e) NOTHING WRITTEN WHILE WAITING, a mix book: 01-07 with the night's interest due (the sleeves borrowed 50,000 at 01-06's open),
        # 01-30 with the reset due (February begins at the next session)
        rootMW = Path(scratch.folder(prefix="orchard-mixwait-"))
        bookMW = B.validate({"name": "mw", "rule": "mix:m", "capital": 100000, "mode": "sim"}, mixes={"m": {"sleeves": [{"name": "a", "allocation": 1.0}, {"name": "b", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}})
        for t in [d for d in sessM if "2026-01-05" <= d <= "2026-01-30"]:
            if t in ("2026-01-07", "2026-01-30"):
                endW = day_end(t)
                shortW = lambda t_=t, e_=endW: TL.TapeSource.of_records({tk: [TL.rig_asked_rows(DAY, [r for r in rows if r["date"] <= t_], e_ - 265 * 10 ** 9, t_)] for tk, rows in (("X", rowsX), ("Y", rowsY))})
                beforeW = (rootMW / "mw" / "ledger.jsonl").read_bytes()
                globals()["id_data"] = shortW
                wW = []
                for _ in range(2):
                    _new_round()
                    wW.append(cycle(bookMW, make_broker(bookMW, {}, rootMW, data=tapeM), tapeM, rootMW, _at(t), log=quiet))
                chk("(e) A MIX BOOK WHILE ITS MARKS ARE NOT KNOWN at %s (%s due): two rounds, the ledger's bytes as before each" % (t, "the interest" if t == "2026-01-07" else "the reset"),
                    all(waiting_on(w) for w in wW) and (rootMW / "mw" / "ledger.jsonl").read_bytes() == beforeW, str(wW))
                globals()["id_data"] = tapeM
            _new_round()
            wW2 = cycle(bookMW, make_broker(bookMW, {}, rootMW, data=tapeM), tapeM, rootMW, _at(t), log=quiet)
            if t in ("2026-01-07", "2026-01-30"):
                kW = [r["kind"] for r in L.read(rootMW, "mw") if r["t"] == t]
                chk("(e) ...then one decision at %s, each record once" % t, wW2 == "ok" and kW == (["interest", "orders", "done"] if t == "2026-01-07" else ["reset", "orders", "done"]), str((wW2, kW)))
    finally:
        MB.definition, MB.model = _defM, _modM
        globals()["id_data"], globals()["ticker_of"] = _idM, _tkM
    # THE ROUND AS THE LOOP RUNS IT, UNSTUBBED: the round's close is the calendar's newest ended day (round_close), never a reading of the
    # data; the whole round over it, and its outcome said (rounds) - every round failed for days on a read of a series' insides
    import paths as _pR
    dR =tape[-1]["date"]; dR2 = tape[-3]["date"]
    nextR = sess[sess.index(dR) + 1]
    tapeR = lambda: TL.TapeSource({"LA": [(DAY, tape[-60:])], "LB": [(DAY, tape[-60:-2])]})
    bookR = B.validate({"name": "lr", "rule": B.SAVED_RULE + "turn", "res": "1D", "list": {"names": ["LA", "LB"]}, "slots": 1, "capital": 100000, "mode": "sim"})
    rootR = Path(scratch.folder(prefix="orchard-round-real-"))
    _idR, _stR, _nowR = id_data, _pR.STATE, XT.now
    globals()["id_data"] = tapeR
    _pR.STATE = rootR
    XT.now = lambda: XT.moment(XT.et(nextR, "00:30"))
    try:
        saidR = []
        L.append(str(rootR), "lr", {"t": dR, "kind": "orders", "from": dR, "at": XT.stamp(XT.moment(day_end(dR))), "for": nextR, "orders": []})
        L.append(str(rootR), "lr", {"t": dR, "kind": "done"})           # the close decided already: the round's own reads, not a cycle's (a cycle's data is the store's)
        tR = one_round([bookR], {}, str(rootR), ready=lambda bks: False, log=saidR.append)
        chk("A WHOLE ROUND, NOTHING STUBBED BUT THE TAPE: the round's close is the calendar's newest ended day (LA's last, though LB's data stops two days short - whether a book can decide it is the book's own read), said in its marker",
            tR == dR and dR2 < dR and json.loads((rootR / "state" / "round.json").read_text(encoding="utf-8"))["t"] == dR and not saidR, str((tR, dR, saidR[-3:])))
        boom = lambda *a, **k: (_ for _ in ()).throw(AttributeError("'_Series' object has no attribute 'seen'"))
        saidR.clear()
        got = loop_round(lambda: [bookR], [], {}, str(rootR), round_=boom, log=saidR.append)
        failR = _rounds.failing(rootR)
        chk("A ROUND THAT RAISES IS SAID AT ONCE: the loop goes on (the books returned), the log and the marker say it, and the trader's round word is failing, in its words",
            got == [bookR] and any("next round" in m for m in saidR) and json.loads((rootR / "state" / "round.json").read_text(encoding="utf-8"))["phase"] == "error"
            and "AttributeError" in failR.get("trader", ""), str((saidR, failR)))
        loop_round(lambda: [bookR], [], {}, str(rootR), log=saidR.append)
        chk("...and the next round that passes clears it", "trader" not in _rounds.failing(rootR), _rounds.failing(rootR))
        loop_round(lambda: (_ for _ in ()).throw(ValueError("a book's file cannot be read")), [bookR], {}, str(rootR), log=saidR.append)
        chk("a round whose books cannot be read is a failing round too, the books before it kept", "a book's file cannot be read" in _rounds.failing(rootR).get("trader", ""), _rounds.failing(rootR))
    finally:
        globals()["id_data"] = _idR
        _pR.STATE = _stR
        XT.now = _nowR


if __name__ == "__main__":
    mode, opt = modes.asked(sys.argv[1:], MODES, "app/trader.py")   # a word it does not know, or none: refused, named, nothing started
    if mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    if mode == "--frozen-round":
        sys.exit(0 if _frozen_round() else 1)
    if mode == "--ibkr-check":
        from brokers.ibkr import Ibkr
        b = Ibkr(mode="ibkr-paper" if opt["account"] == "paper" else "ibkr-live")
        c = b.client()
        print("account", b.account, "(%s)" % b.mode)
        print("positions", b.positions())
        print("live orders", [(o.ticker, o.side, o.type, o.level, o.qty, o.coid) for o in b.resting()])
        print("SPHB conid", b.conid("SPHB"))
        sys.exit(0)
    def load_books():
        """Every book under the books' folder with its mirror (2026-09-29: a sim is never added on its own), and the capital allocated per
        account said when the set changes (SEVERAL BOOKS ON ONE ACCOUNT, 2026-09-28: their capital must fit the account's)."""
        out = B.with_mirrors(B.load(str(BOOKS_DIR))) if BOOKS_DIR.exists() else []
        key = tuple((b.name, b.mode, b.capital) for b in out)
        if key != load_books.said:
            load_books.said = key
            cap = {}
            for b in out:
                if b.mode in ("ibkr-paper", "ibkr-live"):
                    cap[b.mode] = cap.get(b.mode, 0.0) + b.capital
            say("books: %s" % (", ".join("%s (%s)" % (b.name, b.mode) for b in out) or "none"))
            for mode, total in cap.items():
                say("%s: %d book(s), capital allocated %s" % (mode, sum(1 for b in out if b.mode == mode), "{:,.0f}".format(total)))
        return out
    load_books.said = None
    books_ = load_books()
    if not books_ and mode != "--loop":
        print("no books under", BOOKS_DIR); sys.exit(0)
    root = str(state_root())
    if mode == "--replay":
        replay_from(books_, root, opt["date"])
        sys.exit(0)
    brokers = {}
    if mode == "--once":
        run_once(books_, brokers, root, gw=gateway_ready(books_))
        sys.exit(0)
    if mode == "--loop":
        born = procs.head(ROOT)
        say("trader loop up (pid %d, code %s)" % (os.getpid(), (born or "?")[:7]))
        while True:
            if born and procs.head(ROOT) not in (None, born):           # A PUSH REACHES THE TRADER: the repo moved under us (the supervisor pulled it) - exit 3 between cycles; the supervisor brings us back on the new code (a child never restarts itself, 2026-09-26)
                say("code changed (%s -> %s) - exiting for the supervisor to respawn me" % (born[:7], procs.head(ROOT)[:7]))
                sys.exit(3)
            left = {}                                                  # what this round's taking leaves untaken, per book: the wait ends for a line beyond it
            books_ = loop_round(load_books, books_, brokers, root, left=left)
            between_rounds(books_, brokers, root, left=left)
    raise SystemExit("app/trader.py: %s is in its table of modes but nothing here does it" % mode)
