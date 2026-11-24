# -*- coding: utf-8 -*-
"""A MIX BOOK'S STAGES (2026-10-25: paper-trade the frontier, triggered from the Strategy pane). A book whose rule is a saved mix
("mix:<name>", books.Book.mix) trades what the pane runs: each SLEEVE is a saved strategy (a rule with a universe or a list, and its
slots) run by the rule engine through the door at the session's end; each sleeve has its own MONEY - the allocation of the book's equity
it was handed at the last reset, following its own lots and cash since (library/mix.py's arithmetic, kept here as ledger facts: per-sleeve
cash and lots, a 'reset' record at the first session of each candle of the reset size); a buy takes one slot of the sleeve's money, never
more than the sleeve's cash; a sell gives the sleeve's lot back. Two sleeves may hold one ticker - each its own lot, the broker's position
their sum. Borrowing: a sleeve's cash goes negative at a reset when the allocations exceed the equity; the paper account's own margin
carries it; the sim mirror pays the mix's rate on the net debit (an 'interest' record). Every function here is pure over the state and
the MOMENTS it is handed (a session's end, never its date); the trader (app/trader.py) is the one caller with a clock and a broker."""
import exchange_time as XT
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

DAY = XT.size_named(1, "day")
YEAR_NS = 365.25 * 86400 * 1e9


# ---------------------------------------------------------------- the definition
def definition(book, mixes=None, saved=None, names_of=None):
    """The mix a book trades, resolved: {name, reset, borrowing, sleeves: [{name, allocation, rule, slots, names, spec}]} - the saved mix,
    each sleeve's saved strategy decoded to its rule (a rule with a universe or a list, as the pane saved it), its slots and the names its
    universe holds (selection.universe_names: the research's set - the rule's own rows choose among them at each moment)."""
    import indicators as I
    import mix as _mix
    import rules as RL
    import saved_strategies as _ss
    import selection as SEL
    mixes = _mix.every() if mixes is None else mixes
    M = mixes.get(book.mix)
    if M is None:
        raise ValueError("book %s: no saved mix named %r" % (book.name, book.mix))
    _mix.check(M)
    if "pairs" in M:
        raise ValueError("book %s: the mix %r is every pair of a set, which has no paper book yet" % (book.name, book.mix))
    saved = _ss.every() if saved is None else saved
    out = {"name": book.mix, "reset": M["reset"], "borrowing": float(M["borrowing"]), "sleeves": []}
    for sl in M["sleeves"]:
        R = saved.get(sl["name"])
        if R is None:
            raise ValueError("book %s: the mix's sleeve %r is not among the saved strategies" % (book.name, sl["name"]))
        spec = R.get("spec")
        if not isinstance(spec, str) or not spec.startswith("rule:"):
            raise ValueError("book %s: the sleeve %r was saved before the mix existed - open it on the chart and save it again" % (book.name, sl["name"]))
        rule = RL.decode(I.split_costs(spec)[0])
        import books as B
        B.long_only_rule(book.name, "the sleeve %r" % sl["name"], rule)                   # a paper book is long only (books.long_only_rule)
        import rule_strategy as RS
        if RS.read_sizes(rule, DAY) != RS.read_sizes(rule, XT.size_named(1, "week")):   # the sizes it reads change with the chart's: a row says 'as the chart'
            raise ValueError("book %s: the sleeve %r has a row that reads the chart's candles - a paper book has no chart: name the candles in every row and save it again" % (book.name, sl["name"]))
        if rule.get("holding"):
            raise ValueError("book %s: the sleeve %r is a holding - a paper book's orders are not a holding's yet" % (book.name, sl["name"]))
        if not rule.get("universe"):
            raise ValueError("book %s: the sleeve %r trades this chart's security alone - a sleeve names what it trades" % (book.name, sl["name"]))
        if rule.get("board"):
            raise ValueError("book %s: the sleeve %r is a board - a paper book holds a fixed slot per name, and a board's shares are not its orders yet" % (book.name, sl["name"]))
        if "lineages" in rule["universe"]:
            raise ValueError("book %s: the sleeve %r trades the lifelong clusters - a paper book trades securities, and a lifelong cluster's members are not its orders yet" % (book.name, sl["name"]))
        names = (names_of or SEL.universe_names)(rule["universe"])
        if not names:
            raise ValueError("book %s: the sleeve %r trades a universe holding no name the world knows" % (book.name, sl["name"]))
        out["sleeves"].append({"name": sl["name"], "allocation": float(sl["allocation"]), "rule": rule, "slots": int(rule["slots"]), "names": list(names), "spec": spec})
    return out


def names(mixdef):
    """Every name any sleeve may trade (ids), once each."""
    return list(dict.fromkeys(n for sl in mixdef["sleeves"] for n in sl["names"]))


# ---------------------------------------------------------------- the model (the engine through the door)
def model(book, sleeve, ticker, source, end, cal=None):
    """ONE SLEEVE'S MODEL OF ONE NAME AT A SESSION'S END (`end`, a moment; the rule engine, as the pane runs it): the sleeve's rule over the
    name's data as it stood then (the door), stepping at the finest candles its rows read. Returns (rows, holds): the market-on-open
    orders resting for the next session, in the trader's shape, and whether the model holds then. A run that stops is an error, never
    a guess; a run not known through `end` raises timeline.NotKnownYet (books.alpha)."""
    import books as B
    import rule_strategy as RS
    import timeline as TL
    cal = cal or B._calendar()
    runs = RS.run_rule(ticker, sleeve["rule"], TL.Truncated(source, cal, end), cal, res=DAY, end=end)
    res = runs[0]["result"]
    if res.halted is not None:
        raise RuntimeError("book %s: %s: %s: the model stopped at %s: %s" % (book.name, sleeve["name"], ticker, XT.wall(res.halted["at"]), res.halted["why"]))
    if res.known < end:                                       # THE MODEL AT A MOMENT IS KNOWN OR IS NOT (books.alpha's word): never an earlier state as the state at `end`
        raise TL.NotKnownYet([{"name": ticker, "size": "/".join(runs[0]["strategy"].decision_sizes()), "known": res.known, "asked": int(end)}])
    nxt = XT.next_session(cal, end)[0]
    rows = []
    for od in res.book.orders:
        if od.kind != "MOO" or od.children or od.session != nxt:
            raise RuntimeError("book %s: %s: %s: the model rests a %s %s for %s at %s - the trader places market-on-open orders for the next session only, so far"
                               % (book.name, sleeve["name"], ticker, od.side, od.kind, XT.wall(od.session) if od.session else "?", XT.wall(end)))
        rows.append({"side": od.side, "type": "MOO", "level": None, "pct": None, "floor": None, "why": od.why, "children": []})
    return rows, res.book.pos > 1e-12


# ---------------------------------------------------------------- the money
def lots_of(state, sleeve_name):
    """The sleeve's lots: {ticker: Position}."""
    return {p.ticker: p for p in state.positions.values() if p.sleeve == sleeve_name}


def money(state, sleeve_name, marks):
    """A SLEEVE'S MONEY at a close: its own cash and its lots marked there (the allocation it was handed at the last reset, following its
    own book since - library/mix.py's rule). None when a lot has no mark."""
    sl = state.sleeves.get(sleeve_name) or {"cash": 0.0, "base": 0.0}
    v = float(sl["cash"])
    for tk, p in lots_of(state, sleeve_name).items():
        m = marks.get(tk)
        if m is None:
            return None
        v += p.qty * float(m)
    return v


def slot_qty(state, sleeve, mark, marks):
    """Whole shares for a sleeve's buy at `mark`: one slot of the sleeve's money (its money over its slots), never more than the sleeve's
    cash; none while every slot is held, while the name is held by this sleeve, or without a mark."""
    if mark is None or mark <= 0:
        return 0
    lots = lots_of(state, sleeve["name"])
    if len(lots) >= sleeve["slots"]:
        return 0
    m = money(state, sleeve["name"], marks)
    if m is None:
        return 0
    cash = float((state.sleeves.get(sleeve["name"]) or {"cash": 0.0})["cash"])
    return max(0, int(min(m / sleeve["slots"], max(0.0, cash)) // mark))


def equity(state, marks):
    """The book's equity at a close: its cash and every lot marked there; None when a lot has no mark."""
    v = float(state.cash)
    for p in state.positions.values():
        m = marks.get(p.ticker)
        if m is None:
            return None
        v += p.qty * float(m)
    return v


def reset_due(cal, end, size, first=False):
    """IS THE NEXT SESSION THE FIRST OF A NEW CANDLE OF THE RESET SIZE? `end`: the session's end, a moment. The mix re-bases at the close
    before it (library/mix.py: the allocations handed at candle k-1's close when candle k begins a new one). `first`: the book's first
    cycle hands the allocations whatever the moment. 'never' never resets after the first."""
    if first:
        return True
    if size == "never":
        return False
    nxt = XT.next_session(cal, end)[0]
    here, there = XT.span(cal, int(end) - 1, size), XT.span(cal, int(nxt), size)   # the candle holding this session (its last moment) and the one holding the next session's open
    return here is not None and there is not None and int(here[0]) != int(there[0])


def reset(state, mixdef, marks):
    """THE RESET: every sleeve handed its allocation of the book's equity at this close - {sleeve: {"cash", "base"}}: base = allocation x
    equity; cash = base less the sleeve's lots marked here (negative = borrowed: the allocations exceed the equity). The ledger keeps
    these as the facts of the reset."""
    E = equity(state, marks)
    if E is None:
        raise ValueError("the reset needs every lot's mark")
    out = {}
    for sl in mixdef["sleeves"]:
        base = sl["allocation"] * E
        held = sum(p.qty * float(marks[p.ticker]) for p in lots_of(state, sl["name"]).values())
        out[sl["name"]] = {"cash": base - held, "base": base}
    return out, E


def interest(state, rate, end_prev, end):
    """THE SIM MIRROR'S BORROWING COST from one session's end to the next (moments): the mix's rate a year on the net debit at the earlier
    close (the book's cash below zero = the positions beyond the equity), by the time elapsed."""
    debit = max(0.0, -float(state.cash))
    if debit <= 0 or rate <= 0 or end_prev is None:
        return 0.0
    return rate * ((int(end) - int(end_prev)) / YEAR_NS) * debit


# ---------------------------------------------------------------- the orders
def coid(book, sleeve_index, ticker, tkey, why):
    """The client id of a sleeve's order: the book, the ticker, the submission key with the sleeve's place in the mix, the why - the
    ticker second and the why last, as every reader of a client id expects."""
    return "%s_%s_%s.s%d_%s" % (book.name, ticker, tkey, sleeve_index, why.replace("_", "").replace("-", ""))


def orders(book, state, mixdef, models, marks, tkey, log):
    """THE BOOK'S ORDERS FOR THE NEXT OPEN from every sleeve's models at this close: `models[sleeve name][ticker] = (rows, holds)`. The book
    follows each sleeve's model out on the sleeve's own lot: the model out while the lot is held - sold (follow); the model's own orders
    otherwise - a sell of the lot, a buy of a slot (none while the book is not running). AN ENTRY THE BOOK MISSED IS NOT TAKEN LATER: the
    model holding past the next open while no lot is held - nothing for the name (said through `log`), the book takes the model's next
    entry. Returns [books.Order] with the sleeve on each."""
    import books as B
    out = []
    for si, sl in enumerate(mixdef["sleeves"]):
        lots = lots_of(state, sl["name"])
        for tk in sorted(models.get(sl["name"], {})):
            rows, holds = models[sl["name"]][tk]
            mark = marks.get(tk)
            lot = lots.get(tk)
            entering = next((od for od in rows if od["side"] == "BUY" and od["type"] == "MOO"), None)
            leaving = any(od["side"] == "SELL" and od["type"] == "MOO" for od in rows)
            if lot is not None and lot.qty > 0 and not holds and entering is not None and state.status != "removed":
                continue                                          # the book already holds what the model buys at the next open: kept
            if lot is not None and lot.qty > 0 and not holds and state.status != "removed":
                out.append(B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=lot.qty, why="follow", coid=coid(book, si, tk, tkey, "follow"), sleeve=sl["name"]))
                continue
            if lot is None and holds and not leaving and state.status == "running":   # the model's entry belongs to the close it became true at, the buy to the next open; the lot was not bought then - not bought late
                log("%s: the model has held it since before this close and the book was not in at its entry - not bought late; the book takes the model's next entry (%s)" % (tk, sl["name"]))
                continue
            for od in rows:
                if od["side"] == "SELL":
                    if lot is None:
                        continue
                    out.append(B.Order(ticker=tk, side="SELL", type="MOO", level=None, qty=lot.qty, why=od["why"], coid=coid(book, si, tk, tkey, od["why"]), sleeve=sl["name"]))
                else:
                    if state.status != "running" or lot is not None:
                        continue
                    q = slot_qty(state, sl, mark, marks)
                    if q <= 0:
                        continue
                    out.append(B.Order(ticker=tk, side="BUY", type="MOO", level=None, qty=q, why=od["why"], coid=coid(book, si, tk, tkey, od["why"]), sleeve=sl["name"], mark=mark))
    return out


def risk(book, state, mixdef, orders_, marks, filled=()):
    """The veto over a mix book's orders, sleeve by sleeve: a sell has its lot and takes all of it; a buy has no lot, a free slot, and is
    paid from the sleeve's own cash (the borrowing happens at a reset, never by a buy); the quantities whole and positive; no short lot.
    A row whose client id has filled (`filled`) stands as a fact, as books.risk keeps one."""
    import books as B
    by = {sl["name"]: sl for sl in mixdef["sleeves"]}
    cash = {name: float(v["cash"]) for name, v in state.sleeves.items()}
    buys = {}
    out = []
    for p in state.positions.values():
        if p.qty < 0:
            raise B.Halt("a short of %d %s in sleeve %s: a long-only book cannot hold it" % (-p.qty, p.ticker, p.sleeve))
    for od in orders_:
        sl = by.get(od.sleeve)
        if sl is None:
            raise B.Halt("an order for %s of a sleeve the mix does not have: %r" % (od.ticker, od.sleeve))
        lots = lots_of(state, od.sleeve)
        if od.qty <= 0:
            continue
        if od.coid and od.coid in filled:
            out.append(od); continue
        if od.side == "SELL":
            if od.ticker not in lots:
                raise B.Halt("sleeve %s: a sell for %s with no lot" % (od.sleeve, od.ticker))
            if od.qty != lots[od.ticker].qty:
                raise B.Halt("sleeve %s: a sell for %s of %d against a lot of %d" % (od.sleeve, od.ticker, od.qty, lots[od.ticker].qty))
        elif od.side == "BUY":
            if od.ticker in lots:
                raise B.Halt("sleeve %s: a buy for %s while its lot is held" % (od.sleeve, od.ticker))
            if len(lots) + buys.get(od.sleeve, 0) >= sl["slots"]:
                continue                                          # no slot free: the buy waits (not a contradiction)
            cost = od.qty * float(marks.get(od.ticker) or 0)
            if cost > cash.get(od.sleeve, 0.0) + 1e-9:
                raise B.Halt("sleeve %s: a buy for %s of %.2f against its cash %.2f" % (od.sleeve, od.ticker, cost, cash.get(od.sleeve, 0.0)))
            cash[od.sleeve] = cash.get(od.sleeve, 0.0) - cost
            buys[od.sleeve] = buys.get(od.sleeve, 0) + 1
        else:
            raise B.Halt("an order that is neither a buy nor a sell: %r" % od.side)
        out.append(od)
    return out


# ---------------------------------------------------------------- the rig
def _selftest():
    import books as B
    import ledger as L
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name + (": " + str(note) if note else ""))
        print(("PASS " if cond else "FAIL "), name, note)
    cal = B._calendar()
    end_of = lambda d: XT.stretch(cal, d, d)[1]                   # the rig speaks days; the functions take moments
    book = B.Book(name="mb", rule="mix:m", res="", list={}, slots=0, capital=100000.0, mode="sim")
    mixdef = {"name": "m", "reset": "1M", "borrowing": 0.06, "sleeves": [
        {"name": "a", "allocation": 1.0, "rule": {}, "slots": 2, "names": ["X", "Y"], "spec": ""},
        {"name": "b", "allocation": 0.5, "rule": {}, "slots": 1, "names": ["X"], "spec": ""}]}
    st = B.BookState(name="mb", cash=100000.0, capital=100000.0)
    marks = {"X": 100.0, "Y": 50.0}
    sl, E = reset(st, mixdef, marks)
    chk("THE RESET hands each sleeve its allocation of the equity: a 100,000 (base, cash), b 50,000; the allocations past the equity are borrowing to come",
        E == 100000.0 and sl == {"a": {"cash": 100000.0, "base": 100000.0}, "b": {"cash": 50000.0, "base": 50000.0}}, sl)
    st.sleeves = sl
    buy = [{"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn", "children": []}]
    models = {"a": {"X": (buy, False), "Y": (buy, False)}, "b": {"X": (buy, False)}}   # a model entering at the next open is flat at this close
    saidM = []
    ods = orders(book, st, mixdef, models, marks, "20260102", saidM.append)
    got = [(o.sleeve, o.ticker, o.side, o.qty, o.coid) for o in ods]
    chk("THE ORDERS: a buys X 500 (half of 100,000 at 100) and Y 1000 (half at 50), b buys X 500 (all of 50,000 at 100) - two lots of X, one per sleeve; the client ids carry the ticker second, the sleeve's place in the key, the why last",
        got == [("a", "X", "BUY", 500, "mb_X_20260102.s0_turn"), ("a", "Y", "BUY", 1000, "mb_Y_20260102.s0_turn"), ("b", "X", "BUY", 500, "mb_X_20260102.s1_turn")], got)
    chk("THE RISK lets them through: each paid from its sleeve's cash, a free slot each", [o.coid for o in risk(book, st, mixdef, ods, marks)] == [o.coid for o in ods])
    recs = [{"t": "2026-01-02", "kind": "reset", "equity": E, "sleeves": sl}]
    for o in ods:
        recs.append({"t": "2026-01-05", "kind": "fill", "ticker": o.ticker, "side": o.side, "price": marks[o.ticker], "qty": o.qty, "why": o.why, "coid": o.coid, "fee": 1.0, "sleeve": o.sleeve})
    st2 = L.replay("mb", 100000.0, recs)
    chk("THE LEDGER keeps a lot per sleeve: a/X 500, a/Y 1000, b/X 500 - the book's X 1000 (the broker's view); a's cash 0 - 2 fees, b's 0 - 1 fee; the book's cash -50,000 - 3 fees (the borrowing)",
        {k: (p.sleeve, p.ticker, p.qty) for k, p in st2.positions.items()} == {"a/X": ("a", "X", 500), "a/Y": ("a", "Y", 1000), "b/X": ("b", "X", 500)} and st2.by_ticker() == {"X": 1000, "Y": 1000}
        and abs(st2.sleeves["a"]["cash"] + 2.0) < 1e-9 and abs(st2.sleeves["b"]["cash"] + 1.0) < 1e-9 and abs(st2.cash + 50003.0) < 1e-9, (st2.positions, st2.sleeves, st2.cash))
    m2 = {"X": 110.0, "Y": 50.0}
    chk("THE MONEY: a 104,998 (its X lot up 10 %, its Y flat, 2 fees paid), b 54,999, the equity 109,997 (both X lots up 5,000, 3 fees)",
        abs(money(st2, "a", m2) - 104998.0) < 1e-9 and abs(money(st2, "b", m2) - 54999.0) < 1e-9 and abs(equity(st2, m2) - 109997.0) < 1e-9, (money(st2, "a", m2), money(st2, "b", m2), equity(st2, m2)))
    sell = [{"side": "SELL", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn-exit", "children": []}]
    models2 = {"a": {"X": (sell, True), "Y": ([], True)}, "b": {"X": ([], True)}}     # a holds X with its exit resting, holds Y steady; b holds X steady
    ods2 = orders(book, st2, mixdef, models2, m2, "20260105", saidM.append)
    chk("A SELL takes the sleeve's whole lot and only its own: a sells X 500 with the model's why (b's 500 stays); the steady lots rest",
        [(o.sleeve, o.ticker, o.side, o.qty, o.coid) for o in ods2] == [("a", "X", "SELL", 500, "mb_X_20260105.s0_turnexit")], [(o.sleeve, o.ticker, o.side, o.qty, o.coid) for o in ods2])
    models3 = {"a": {"X": ([], False), "Y": ([], True)}, "b": {"X": ([], True), "Y": ([], True)}}   # a's model is out of X with no order (the book missed the exit); b's model holds Y the book never bought
    ods3 = orders(book, st2, mixdef, models3, m2, "20260105", saidM.append)
    chk("THE FOLLOW: a lot the model no longer holds is sold; a name the model holds without a lot is not bought (b's Y) - said once",
        [(o.sleeve, o.ticker, o.side, o.qty, o.why) for o in ods3] == [("a", "X", "SELL", 500, "follow")] and [m for m in saidM if m.startswith("Y: ")] == ["Y: the model has held it since before this close and the book was not in at its entry - not bought late; the book takes the model's next entry (b)"],
        ([(o.sleeve, o.ticker, o.side, o.qty, o.why) for o in ods3], saidM))
    saidM4 = []
    ods4 = orders(book, st, mixdef, {"a": {"X": ([], True), "Y": (buy, False)}}, marks, "20260102", saidM4.append)   # no lot anywhere, two free slots in a: the model holds X since before this close and enters Y at the next open
    chk("AN ENTRY THE BOOK MISSED IS NOT TAKEN LATER: a free slot, the model holding X without a lot - nothing for X, said once; Y's entry at the next open is bought",
        [(o.sleeve, o.ticker, o.side, o.qty, o.why) for o in ods4] == [("a", "Y", "BUY", 1000, "turn")] and saidM4 == ["X: the model has held it since before this close and the book was not in at its entry - not bought late; the book takes the model's next entry (a)"],
        ([(o.sleeve, o.ticker, o.side, o.qty, o.why) for o in ods4], saidM4))
    i1 = interest(st2, 0.06, end_of("2026-01-05"), end_of("2026-01-06"))
    chk("THE INTEREST: 6 % a year on 50,003 borrowed over one night (1/365.25 of a year) = 8.22", abs(i1 - 50003.0 * 0.06 / 365.25) < 1e-9, i1)
    chk("THE RESET IS DUE at 2026-01-30's close (the next session, 02-02, begins February), not at 01-29's; the first cycle whatever the day; never after the first with reset 'never'",
        reset_due(cal, end_of("2026-01-30"), "1M") and not reset_due(cal, end_of("2026-01-29"), "1M") and reset_due(cal, end_of("2026-01-29"), "1M", first=True) and not reset_due(cal, end_of("2026-01-30"), "never"))
    sl3, E3 = reset(st2, mixdef, m2)
    chk("THE SECOND RESET: equity 109,997 - a's base 109,997 with lots of 105,000 held -> cash 4,997; b's base 54,998.5 with its X lot 55,000 -> cash -1.5 (borrowed)",
        abs(E3 - 109997.0) < 1e-9 and abs(sl3["a"]["cash"] - 4997.0) < 1e-6 and abs(sl3["b"]["base"] - 54998.5) < 1e-9 and abs(sl3["b"]["cash"] + 1.5) < 1e-9, (sl3, E3))
    bad = [B.Order(ticker="Y", side="SELL", type="MOO", level=None, qty=10, why="x", coid="c", sleeve="b")]
    try:
        risk(book, st2, mixdef, bad, m2); refused = False
    except B.Halt:
        refused = True
    chk("THE RISK refuses a sell for a lot the sleeve does not hold", refused)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
