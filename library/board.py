# -*- coding: utf-8 -*-
"""THE BOARD (2026-11-05: a square board, one tile per ticker, the higher tiles getting more money). ONE book over a universe's names,
held all at once at shares the heights choose. Through the engine's door: a mix's reset moves its money at the close before, so a share read at that close would own the gap to the next open.

  THE FACT. A name's share is born at a close, from its height against the other names' heights, and can be acted on only from the next open. A height is two lines of the language
  (lines): h = ln(close) - SMA n of ln(close), at the board's own candles. A pair's log line above its average is h_A - h_B, so the pairs of a set are the set's heights and only gaps count.
  w_i = 2^(h_i / d) / the sum over the names of 2^(h_j / d) (shares): asking that the split of two names depends only on their gap forces an exponential, and d is the height gap worth
  twice the money.
  THE RE-SET. Shares are read at the end of each candle of the reset's size (the run's schedule: decision_sizes) and moved at the next open by market-on-open orders: every holding sold,
  every share bought. A trade is one fund's holding between two re-sets, so the gap at that open belongs to the old shares. A value order's money is the share it was decided at: the
  fill carries it, trades.value_shares makes it the book's money at that open, and nothing else names a share.
  WHO HAS NO SHARE. A name with no readable height yet; a name outside the universe at that close, as a rule's buy is gated; a name whose life has ended (cash at its last close: matcher.life_end).
  The others share all the money. With no name readable the book stands in cash. A name that does not trade at the open rests its orders, its money stays in it until it trades, and
  the others take the cash there is (trades.value_shares).

  rule: {"universe": ..., "board": {"n": 50, "size": a candle size, "d": 0.10, "reset": a candle size}, "buy": [], "sell": []}.     lines(name, n, size)  shares(heights, d)  runs(rule, src, cal, end) -> (books, halted)

Run: python board.py"""
import math
import sys

import derivations as D
import matcher as M
import rule_strategy as RS
import simulate as S
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

RESET = "re-set"                                         # an order's why, and the trade's words: what opened it and what ended it


def lines(name, n, size):
    """A NAME'S HEIGHT, AS THE LANGUAGE SAYS IT: its log close and that line's own SMA n, at `size`. The same words a pair's line is made of (mix.pair_rules)."""
    line = "ln(close~s%s/%s)" % (name, size)
    return line, "sma:%d(%s)" % (n, line)


def shares(heights, d):
    """THE MONEY BY THE HEIGHTS: {name: its height} -> {name: its share}, summing to 1 (none: nothing). Measured from the top tile, so only the gaps enter."""
    if not heights:
        return {}
    top = max(heights.values())
    raw = {nm: 2.0 ** ((h - top) / d) for nm, h in heights.items()}
    whole = sum(raw.values())
    return {nm: x / whole for nm, x in raw.items()}


class Board(S.Strategy):
    """Reads every height at each close of the reset's size, through the door, and answers with the orders that move the money at the next open."""

    def __init__(self, names, board, universe):
        self.names, self.d, self.universe = list(names), float(board["d"]), universe
        self.size = board["reset"]
        self._lines = {nm: [RS.Sourced(s_, None, board["size"]) for s_ in lines(nm, board["n"], board["size"])] for nm in self.names}
        self._said = {nm: [None, None] for nm in self.names}

    def decides_from(self, borns):
        return min(borns)                                # a name not born yet has no share; the others do not wait for it

    def _in_universe(self, name, t):
        if "kind" not in self.universe:
            return True
        return bool(RS._sel().member_at(self.universe["kind"], name, t))

    def _height(self, door, name, now):
        said = self._said[name]
        for k, ln in enumerate(self._lines[name]):
            vals = ln.advance(door, name, now, now)
            if vals:
                said[k] = vals[-1][0]
        return None if said[0] is None or said[1] is None else said[0] - said[1]

    def decide(self, door, books, state):
        now = door.now()
        heights = {}
        for nm in self.names:
            D.check()
            h = self._height(door, nm, now)
            if h is not None and door.ended(nm) is None and self._in_universe(nm, now):
                heights[nm] = h
        sells = [(nm, M.Order("SELL", "MOO", qty=books[nm].pos, why=RESET)) for nm in self.names if books[nm].pos > 0]
        buys = [(nm, M.Order("BUY", "MOO", value=w, why=RESET)) for nm, w in shares(heights, self.d).items()]
        return S.Decision(place=tuple(sells + buys), cancel=True, state=state)


def _carried(src, end):
    """How far a board's last orders are carried: as far as the data reaches, its next decision may be a long way off."""
    latest = src.latest()
    return latest if end is None or (latest is not None and latest < end) else end


def runs(rule, src, cal, end):
    """The board over its universe: one run, every name its own matcher book -> (books [(name, fills)], the run's halt or None)."""
    import selection as SEL
    names = SEL.universe_names(rule["universe"])
    if not names:
        raise ValueError("the universe holds no name the world knows")
    r = S.run_many(Board(names, rule["board"], rule["universe"]), names, src, cal, end, progress=lambda k, n, _t: D.count(k, n), until=_carried(src, end))
    return [(nm, r.fills[nm]) for nm in names if nm in r.fills], r.halted


def _selftest():
    """Rigged cases with answers known by construction. The hand reckoning reads only the tape's own opens and closes: no line, no share and no order of the code under test."""
    import random

    import exchange_time as XT
    import mix as MX
    import rules as RL
    import strategy as ST
    import timeline as TL
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    close_to = lambda a, b, tol=1e-12: abs(a - b) <= tol

    # the money by the heights, by construction
    w = shares({"A": 0.03, "B": 0.03, "C": 0.03}, 0.05)
    chk("equal heights get equal shares", all(close_to(x, 1 / 3) for x in w.values()), w)
    H = {"A": 0.02, "B": -0.01, "C": 0.07}
    a_, b_ = shares(H, 0.05), shares({k: v + 0.31 for k, v in H.items()}, 0.05)
    chk("a common shift of every height changes nothing", all(close_to(a_[k], b_[k]) for k in H), (a_, b_))
    c_ = shares(dict(H, C=-0.4), 0.05)
    chk("the split of two names does not move when a third moves", close_to(a_["A"] / a_["B"], c_["A"] / c_["B"]) and not close_to(a_["C"], c_["C"]), (a_, c_))
    two = shares({"A": 0.13, "B": 0.03}, 0.10)
    chk("a gap of d is exactly twice the money", close_to(two["A"] / two["B"], 2.0) and close_to(sum(two.values()), 1.0), two)
    chk("no height, no shares", shares({}, 0.05) == {})

    # a tape of three names, ending inside a period; C begins later, so it has no height at the first re-sets
    cal = XT.Calendar.xnys()
    DAY, MONTH = XT.size_named(1, "day"), XT.size_named(1, "month")
    days = [d_ for d_ in cal.dates if "2025-01-02" <= d_ <= "2025-09-17"]
    rnd = random.Random(7)
    opens, closes = {}, {}
    for nm, from_k in (("A", 0), ("B", 0), ("C", 70)):
        px, o_, c2 = 100.0 + from_k, {}, {}
        for k in range(from_k, len(days)):
            o_[k] = px * math.exp(rnd.gauss(0, 0.01))
            px = c2[k] = o_[k] * math.exp(rnd.gauss(0, 0.012))
        opens[nm], closes[nm] = o_, c2

    def tape(ops=None, cls=None, **kw):
        ops, cls = ops or opens, cls or closes
        rows = {nm: [{"date": days[k], "o": ops[nm][k], "h": max(ops[nm][k], cls[nm][k]) + 0.5, "l": min(ops[nm][k], cls[nm][k]) - 0.5, "c": cls[nm][k], "v": 1000, "vw": cls[nm][k]} for k in sorted(ops[nm])] for nm in ops}
        return TL.TapeSource({nm: [(DAY, r_)] for nm, r_ in rows.items()}, **kw)
    N, D_ = 5, 0.05
    names = sorted(opens)
    board = {"n": N, "size": DAY, "d": D_, "reset": MONTH}
    universe = {"list": names}
    a0, b0 = XT.stretches(cal, [(days[0], days[-1])])[0]
    sp = XT.spans(cal, a0, b0, DAY, TL.SESSION)
    run = lambda src, nms=None: S.run_many(Board(nms or names, board, universe), nms or names, src, cal, until=int(sp[-1][1]))
    R = run(tape())
    chk("the run has no halt", R.halted is None, R.halted)
    latest_at = lambda t: type("Src", (), {"latest": lambda self: t})()
    chk("the last orders are carried as far as the data reaches, never past the moment asked", _carried(latest_at(5), 9) == 5 and _carried(latest_at(9), 5) == 5 and _carried(latest_at(5), None) == 5 and _carried(latest_at(None), 5) == 5)
    month = lambda d_: d_[:7]
    ends = [k for k in range(len(days) - 1) if month(days[k]) != month(days[k + 1])]

    def height(nm, e, cls=None):
        """By hand, from the tape's closes alone: None until the name has n of them."""
        cls = cls or closes
        have = [cls[nm][k] for k in range(max(0, e - N + 1), e + 1) if k in cls[nm]]
        return None if len(have) < N else math.log(cls[nm][e]) - sum(math.log(x) for x in have) / N

    def by_hand(e, cls=None):
        hs = {nm: height(nm, e, cls) for nm in names}
        hs = {nm: h for nm, h in hs.items() if h is not None}
        top = max(hs.values())
        raw = {nm: 2 ** ((h - top) / D_) for nm, h in hs.items()}
        return {nm: x / sum(raw.values()) for nm, x in raw.items()}

    # the fills: at each re-set's open every holding sold at its own open, every share bought at it, at the share read by hand at the close before
    session_open = lambda k: int(XT.next_session(cal, int(sp[k][0]))[0])
    fills_on = lambda nm, k, side: [f for f in R.fills.get(nm, []) if f["side"] == side and f["t"] == session_open(k)]
    good, seen = True, []
    for e in ends:
        hand = by_hand(e)
        for nm in names:
            got = fills_on(nm, e + 1, "BUY")
            if nm not in hand:
                good = good and not got
                continue
            good = good and len(got) == 1 and close_to(got[0]["price"], opens[nm][e + 1]) and close_to(got[0]["qty"] * got[0]["price"], hand[nm])
            seen.append((nm, e))
    chk("each re-set's open buys every name at the share reckoned by hand from the closes before it, at that name's own open", good and len(seen) >= 8 * 2, seen[:4])
    chk("a name with no readable height gets nothing, and the others share all the money", not fills_on("C", ends[2], "BUY") and {f["t"] for f in R.fills["C"]} and min(f["t"] for f in R.fills["C"]) == session_open(next(e for e in ends if height("C", e) is not None) + 1) and close_to(sum(by_hand(ends[0]).values()), 1.0) and set(by_hand(ends[0])) == {"A", "B"})
    chk("every holding is sold at the re-set's open before its new share is bought: one trade per name per period", all(len([t_ for t_ in R.fills[nm] if t_["side"] == "SELL"]) >= len([t_ for t_ in R.fills[nm] if t_["side"] == "BUY"]) - 1 for nm in R.fills) and fills_on("A", ends[1] + 1, "SELL") and fills_on("A", ends[1] + 1, "SELL")[0]["why"] == RESET)

    # the future cannot reach a share; the gap at the open is the old shares'
    e0 = ends[3]
    bent_o = {nm: dict(o_) for nm, o_ in opens.items()}
    bent_c = {nm: dict(c_x) for nm, c_x in closes.items()}
    for nm in names:
        bent_o[nm][e0 + 1] = bent_o[nm][e0 + 1] * {"A": 1.5, "B": 0.6, "C": 1.1}[nm]    # the gap to the re-set's open, and everything after the close read
        for k in range(e0 + 1, len(days)):
            bent_c[nm][k] = bent_c[nm][k] * 1.3 if nm == "A" else bent_c[nm][k] * 0.8
    R2 = run(tape(bent_o, bent_c))
    money = lambda r_, nm, k: [f["qty"] * f["price"] for f in r_.fills.get(nm, []) if f["side"] == "BUY" and f["t"] == session_open(k)]
    chk("nothing after the close read changes the shares read at it", all(close_to(money(R, nm, e0 + 1)[0], money(R2, nm, e0 + 1)[0]) for nm in names), [(money(R, nm, e0 + 1), money(R2, nm, e0 + 1)) for nm in names])
    chk("a share is not read from the open it moves at: the bent open is its fill's price and no part of its share", close_to([f["price"] for f in R2.fills["A"] if f["side"] == "BUY" and f["t"] == session_open(e0 + 1)][0], bent_o["A"][e0 + 1]))

    # the whole run against a hand reckoning from the funds' own opens and closes, to the digit
    G = {"starts": [int(s_) for s_, _e in sp], "ends": [int(e_) for _s, e_ in sp], "px": {nm: [closes[nm].get(k) for k in range(len(days))] for nm in names}}
    books = [(nm, R.fills[nm]) for nm in names]
    A = ST.account(G, books, len(days) - 1, "chosen")
    def reckon(ops, cls):
        """The book by hand: its value at each close, every re-set's money what the old holdings fetch at that open."""
        out, held_now, cash = [], {}, 1.0                # held_now: name -> (its money when it opened, its entry)
        for k in range(len(days)):
            if k - 1 in ends:
                worth = cash + sum(e_ * ops[nm][k] / p_ for nm, (e_, p_) in held_now.items())
                held_now = {nm: (x * worth, ops[nm][k]) for nm, x in by_hand(k - 1, cls).items()}
                cash = 0.0
            out.append(cash + sum(e_ * cls[nm][k] / p_ for nm, (e_, p_) in held_now.items()))
        return out
    hand_v = reckon(opens, closes)
    worst = max(abs(x - y) for x, y in zip(hand_v, A["value"]))
    chk("the book's value at every close equals the hand reckoning, to the digit", worst < 1e-12 and not close_to(hand_v[-1], 1.0, 1e-6), (worst, hand_v[-1]))
    chk("what it holds at a close sums to the whole, each name by its own money", close_to(sum(A["held"][-1].values()), 1.0) and set(A["held"][-1]) == set(by_hand(ends[-1])), A["held"][-1])
    G2 = dict(G, px={nm: [bent_c[nm].get(k) for k in range(len(days))] for nm in names})
    A2 = ST.account(G2, [(nm, R2.fills[nm]) for nm in names], len(days) - 1, "chosen")
    hand_b = reckon(bent_o, bent_c)
    chk("the gap to the re-set's open belongs to the old shares: on the bent tape the book still equals the hand reckoning, whose old holdings fetch the bent opens", max(abs(x - y) for x, y in zip(hand_b, A2["value"])) < 1e-12 and abs(hand_b[e0 + 1] - hand_v[e0 + 1]) > 1e-3, max(abs(x - y) for x, y in zip(hand_b, A2["value"])))
    tr_ = [t_ for t_ in A["trades"] if t_["key"] == "A"]
    chk("a trade is one fund's holding between two re-sets, its gain from open to open, carrying its share", len(tr_) == len(ends) and close_to(tr_[0]["p1"] / tr_[0]["p0"] - 1, tr_[0]["gain"]) and close_to(tr_[0]["share"], by_hand(ends[0])["A"]) and tr_[-1]["why"] == "open", (len(tr_), tr_[-1]["why"]))

    # the seam: the height and the pair's own line
    rule_a = RL.decode(MX.pair_rules("A", "B", N, DAY, "log")[0])
    row = rule_a["buy"][0]["while"][0]
    src_ = tape()
    door = TL.Door(TL.Clock(0), src_, cal)
    pair_line, pair_avg = RS.Sourced(row["src"], None, DAY), RS.Sourced(row["obj"]["src"], None, DAY)
    own = {nm: [RS.Sourced(s_, None, DAY) for s_ in lines(nm, N, DAY)] for nm in ("A", "B")}
    seam = []
    for e in ends:
        door._clock.advance(int(sp[e][1]))
        now = door.now()
        pl, pa = pair_line.advance(door, "A", now, now)[-1][0], pair_avg.advance(door, "A", now, now)[-1][0]
        hs = {nm: own[nm][0].advance(door, nm, now, now)[-1][0] - own[nm][1].advance(door, nm, now, now)[-1][0] for nm in own}
        seam.append((pl - pa) - (hs["A"] - hs["B"]))
    chk("a height's gap equals the pair's own line above its average, at every re-set", len(seam) == len(ends) and all(abs(x) < 1e-12 for x in seam), seam)

    # the ledger and the row's number
    spec = RL.encode({"universe": universe, "board": board, "buy": [], "sell": []})
    cfg = {"strategy": "signal", "spec": spec, "res": DAY}
    chk("a board's rule says it shares the money by its heights", ST._shares_of(cfg) == "chosen", ST._shares_of(cfg))
    bt, acct = ST.backtest(G, cfg, books, 0, len(days) - 1)
    L = ST.ledger(G, bt, acct)
    chk("the ledger reconciles to the curve, residual 0", abs(L["resid"]) < 1e-12, L["resid"])
    added = sum(x["added"] for x in bt["legs"])
    chk("the rows' numbers add to the book's gain, each trade's the ledger's own", close_to(added, (bt["eq"][-1] - 1) * 100, 1e-9) and all("share" in x for x in bt["legs"]) and all(close_to(x["added"], 100 * L["pnl"][k], 1e-9) for k, x in enumerate(bt["legs"])), (added, bt["eq"][-1]))
    a_mid = ends[2]
    bt2, acct2 = ST.backtest(G, cfg, books, a_mid, len(days) - 1)
    chk("...and over a window, from where the window found the book", close_to(sum(x["added"] for x in bt2["legs"]), (bt2["eq"][-1] - 1) * 100, 1e-9) and abs(ST.ledger(G, bt2, acct2)["resid"]) < 1e-12)

    # a life that ends: cash at its last close, and no share after it
    t_end = sp[100][1]
    gone_o = {nm: {k: v for k, v in o_.items() if nm != "B" or k <= 100} for nm, o_ in opens.items()}
    gone_c = {nm: {k: v for k, v in c3.items() if nm != "B" or k <= 100} for nm, c3 in closes.items()}
    R3 = run(tape(gone_o, gone_c, ended={"B": int(t_end)}))
    last_b = R3.fills["B"][-1]
    chk("a name whose life ended is cash at its last close and gets no share after it", last_b["why"] == "ended" and close_to(last_b["price"], closes["B"][100]) and all(f["t"] <= t_end for f in R3.fills["B"]) and R3.halted is None, (last_b["why"], R3.halted))

    # outside the universe at the close read: nothing
    was_at = RS._sel().member_at
    RS._sel().member_at = lambda kind, name, t: name != "A"
    try:
        R4 = S.run_many(Board(names, board, {"kind": "a kind"}), names, tape(), cal)
    finally:
        RS._sel().member_at = was_at
    chk("a name outside the universe at the close read gets no share", "A" not in R4.fills and R4.fills["B"], sorted(R4.fills))

    # a rule's words
    for bad, why in (({"universe": universe, "board": dict(board, d=0), "buy": [], "sell": []}, "a gap of nothing"), ({"board": board, "buy": [], "sell": []}, "no universe"), ({"universe": {"lineages": {"grouping": "x"}, "avg": "x"}, "board": board, "buy": [], "sell": []}, "the lifelong clusters"),
                     ({"universe": universe, "board": board, "slots": 3, "buy": [], "sell": []}, "slots beside it"), ({"universe": universe, "board": dict(board, n=0), "buy": [], "sell": []}, "SMA 0"), ({"universe": universe, "board": dict(board, reset="never"), "buy": [], "sell": []}, "a reset that never comes"),
                     ({"universe": universe, "board": board, "buy": [{"exec": "next_open", "while": [{"src": "close", "what": "above", "obj": {"num": 0}}]}], "sell": []}, "a buy line beside it")):
        try:
            RL.check(bad)
            chk("a board refuses " + why, False)
        except ValueError:
            chk("a board refuses " + why, True)
    RL.check({"universe": universe, "board": board, "buy": [], "sell": []})
    print("\n%s" % ("ALL PASS" if not fails else "FAILED: %s" % fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
