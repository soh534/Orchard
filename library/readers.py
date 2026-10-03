# -*- coding: utf-8 -*-
"""THE READERS OF THE SWINGS - the chart's strategies (what the strategy dropdown lists beside the rule layer, library/rules.py):
swing turn and swing break over the structure in library/swings.py, with a side (long | both | short), a stop (trail | fixed |
swing | time, live from the fill), re-entry after a stop-out, the gates (trend, late, bb, rng, sme, smr), after-a-loss rules (alb,
memo, sit); the position layer (apply_stop) where every fill is a RESTING ORDER placed at the previous close (the 2026-09-13
ruling); the trade rectangles and their numbers; THE ALPHA'S ORDERS for the next bar (orders_after) and THE MODEL'S FILLS of
them (fill_orders) - the one machine the backtest, the sim broker and the trader stand on (rigged equal below). Split out of
indicators.py 2026-09-28 (pure organization): the structure and its events stay in swings.py; the spec grammar, the ~c cost
suffix and the evaluator in indicators.py, whose whole-series registry composes swings.GRAMMAR and this module's.

Decision layer, pure: (bars, a name, its params) -> positions, fills, orders. No I/O, no clock, no broker.
"""
import math

import swings as _sw
import position as _pos


ENTRIES = ("swbreak", "swturn")                    # the readers of the swings
SIDES = ("", "both", "short")
STOP_KINDS = ("trail", "fixed", "swing", "time")
STOP_UNITS = ("atr", "wig", "pct")
GRAMMAR = "sw(break|turn)[both|short][cl|vw][atr|wig[N]][swing|time|(trail|fixed)(atr|wig[N]|pct)][re][trend][late|lateday][bb][rng][sme][smr][alb][sit][memo]"


def parse(name):
    """'swturnwigtrailatr' -> entry swturn, sunit wig, stop trail, stunit atr; the side, the basis and the unit are read first, then the
    stop and its unit, then the options in their fixed order (re, trend, late, bb, rng, sme, smr, alb, sit, memo)."""
    e, rest = _sw.entry_of(name, ENTRIES)
    side = ""
    for sd in ("both", "short"):
        if rest.startswith(sd):
            side, rest = sd, rest[len(sd):]
            break
    basis, sunit, swin, rest = _sw.basis_unit(rest)
    stop = stunit = ""
    stwin = None
    for st in STOP_KINDS:
        if rest.startswith(st):
            stop, rest = st, rest[len(st):]
            break
    if stop in ("trail", "fixed"):
        for u in STOP_UNITS:
            if rest.startswith(u):
                stunit, rest = u, rest[len(u):]
                break
        stwin, rest = _sw.unit_window(stunit, rest)
    re = False
    if stop in ("trail", "fixed", "swing") and rest.startswith("re"):
        re, rest = True, rest[2:]
    trend = False
    if e == "swturn" and rest.startswith("trend"):
        trend, rest = True, rest[5:]
    late = ""
    for tk in ("lateday", "late"):
        if rest.startswith(tk):
            late, rest = tk, rest[len(tk):]
            break
    bb = False
    if rest.startswith("bb"):
        bb, rest = True, rest[2:]
    rng = False
    if rest.startswith("rng"):
        rng, rest = True, rest[3:]
    sme = smr = False
    if rest.startswith("sme"):
        sme, rest = True, rest[3:]
    if re and rest.startswith("smr"):                             # THE SMALL SWING GUARDS THE RE-ENTRY: only while the small leg runs with the side
        smr, rest = True, rest[3:]
    alb = False
    if rest.startswith("alb"):
        alb, rest = True, rest[3:]
    sit = False
    if rest.startswith("sit"):
        sit, rest = True, rest[3:]
    memo = False
    if e == "swturn" and rest.startswith("memo"):
        memo, rest = True, rest[4:]
    if rest or (stop in ("trail", "fixed") and not stunit):
        raise ValueError(f"bad swing spec name {name!r}")
    return {"entry": e, "side": side, "sunit": sunit, "stop": stop, "stunit": stunit, "re": re, "late": late, "trend": trend, "bb": bb, "rng": rng, "basis": basis, "sme": sme, "smr": smr, "alb": alb, "sit": sit, "memo": memo, "swin": swin, "stwin": stwin}


def is_name(name):
    """A reader name belongs when it parses: the grammar is the one statement of the names (once also a list of 10,374 - removed 2026-09-20)."""
    try:
        parse(name)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _raises(fn):
    try:
        fn()
    except Exception:
        return True
    return False


def break_state(highs, los, closes, thr):
    sw = _sw.lines(highs, los, thr)
    N = len(closes); out = [None] * N; s = -1
    for i in range(N):
        p = closes[i]
        if p is None:
            out[i] = s; continue
        if sw["pl"][i] is not None and p < sw["pl"][i]:
            s = -1
        elif sw["ph"][i] is not None and p > sw["ph"][i]:
            s = 1
        out[i] = s
    return out


def trail_state(highs, los, closes, thr):
    sw = _sw.lines(highs, los, thr)
    N = len(closes); out = [None] * N; stopA = [None] * N
    thr_at = (lambda i: thr[i]) if isinstance(thr, list) else (lambda i: thr)
    s, peak, stop = -1, None, None
    NEG = float("-inf")
    for i in range(N):
        p = closes[i]
        if p is None:
            out[i] = s; stopA[i] = stop if s == 1 else None; continue
        if s == 1:
            if p > peak:
                peak = p
            th = thr_at(i); trail = peak * (1 - th) if th is not None else None
            f = stop if stop is not None else NEG
            if sw["pl"][i] is not None and sw["pl"][i] > f:
                f = sw["pl"][i]
            if trail is not None and trail > f:
                f = trail
            stop = None if f == NEG else f
            if stop is not None and p < stop:
                s, peak, stop = -1, None, None
        elif sw["ph"][i] is not None and p > sw["ph"][i]:
            s, peak = 1, p
            th = thr_at(i); f = NEG
            if sw["pl"][i] is not None and sw["pl"][i] > f:
                f = sw["pl"][i]
            if th is not None and p * (1 - th) > f:
                f = p * (1 - th)
            stop = None if f == NEG else f
        out[i] = s; stopA[i] = stop if s == 1 else None
    return {"sig": out, "stop": stopA}


def sit_out(results):
    """SIT OUT AFTER A LOSS: over a reader's trades in time order (each one's result, > 0 = it paid),
    which are TAKEN. After a taken trade that did not pay the reader watches; a watched trade is not taken; the first watched
    trade that would have paid puts it back - the trade after that one is taken again. Causal: a trade's flag reads only the
    trades closed before it opened. Said in one line: a trade is taken when the trade before it - taken or watched - paid."""
    out = []; watching = False
    for r in results:
        out.append(not watching)
        watching = not (r is not None and r > 0)                 # after a taken loss: watch; after a watched loss: keep watching; after any winner: back in
    return out


def trend_gate(raw, rfills, sw, sides):
    """THE HIGHER-TURN GATE: the turn entries refused because the pivot just
    confirmed does not extend the trend in the swing's own structure - an up-turn whose low is not above the previous confirmed
    swing low, a down-turn whose high is not below the previous confirmed swing high (the previous pivot of the kind, traded or
    not; the pivots alternate, so it is two back). The series' first turn of a kind has no reference and is refused. Only for the
    sides that would enter on it. Returns ({bar}, {bar: (the pivot's price, the previous pivot's price or None)})."""
    gated = set(); info = {}
    piv = sw["piv"]
    byconf = {v["conf"]: k_ for k_, v in enumerate(piv)}
    for i in rfills:
        if i not in byconf:
            continue
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides):
            continue
        k_ = byconf[i]; v = piv[k_]
        if k_ < 2:
            gated.add(i); info[i] = (v["px"], None); continue      # no previous turn of this kind: refused
        prev = piv[k_ - 2]
        if (v["px"] <= prev["px"]) if not v["hi"] else (v["px"] >= prev["px"]):
            gated.add(i); info[i] = (v["px"], prev["px"])
    return gated, info


def boll_gate(raw, rfills, closes, n, kk, sides, opens=None, highs=None, lows=None, skip=None):
    """THE OUTSIDE-BAND GATE: the
    entry bars refused because the fill sits inside the Bollinger band AS KNOWN AT THE PREVIOUS CLOSE. The band of bar i-1 =
    the mean +- kk population sd of the n closes ending at bar i-1 (BOLL's own definition) - both levels are known before bar i
    opens, so a resting order can be checked against them. A long is taken only with its fill above the upper band, a short
    only with its fill below the lower; with no band yet (fewer than n bars before the entry) the entry is refused. Only for
    the sides that would enter. THE BAND ARMS, THE PRICE TRIGGERS (after LYB's October slide): a refused
    entry stays ARMED until the reader's next event; while armed an order rests at the band's edge as known at the previous
    close - the lower band for a short, the upper for a long - re-placed each bar as the band moves; it fills at the level when
    the bar reaches it, at the open when the bar opens through it (a closes-only series at its close). An event in `skip`
    (another gate already refused it) is neither judged nor armed. Returns ({bar}, {bar: (the band level it failed to clear or
    None, "upper" | "lower" | None)}, the armed fills {bar: price}, the resting level per bar while armed)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    bars = sorted(rfills)

    def band(i):
        w = [c for c in closes[max(0, i - n):i] if c is not None] if i >= n else []
        if len(w) < 2:
            return None
        m = sum(w) / len(w); sd = (sum((x - m) ** 2 for x in w) / len(w)) ** 0.5
        return m + kk * sd, m - kk * sd

    for i in bars:
        px = rfills[i]; d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        bd = band(i)
        if bd is None:
            gated.add(i); info[i] = (None, None)                   # no band known yet: refused (and armed: the band may come)
        elif d > 0 and not (px > bd[0]):
            gated.add(i); info[i] = (bd[0], "upper")
        elif d < 0 and not (px < bd[1]):
            gated.add(i); info[i] = (bd[1], "lower")
        else:
            continue
        nxt = next((b for b in bars if b > i), N)                 # ARMED until the reader's next event
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            bj = band(j)
            if bj is None:
                continue
            lvl = bj[0] if d > 0 else bj[1]
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if d > 0 else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if d > 0 else (x <= lvl):
                extra[j] = _sw.fill_up(o, lvl) if d > 0 else _sw.fill_down(o, lvl)
                break
    return gated, info, extra, wait


def range_gate(raw, rfills, sw_at, closes, margin, nlegs, sides, opens=None, highs=None, lows=None, skip=None):
    """SKIP RANGES (equal waves, one long leg, equal waves). At an entry, THE LEG IT RIDES runs from the leg's starting
    spike - the last confirmed low for a long, the last confirmed high for a short, confirmed at or before the entry bar - to
    the fill, as a percent of the start. THE AMPLITUDE of the waves before it = the largest of the last `nlegs` completed legs
    ending at that spike, up or down alike, each a percent of its own start. A leg not longer than margin x amplitude rides
    waves of the same size: refused. With fewer than `nlegs` legs behind it there are no waves to compare and the entry passes.
    REFUSED IS ARMED: until the reader's next event an order rests where the leg will have outgrown the waves - the start x
    (1 + margin x amplitude) for a long, x (1 - ...) for a short, a fixed level known at the previous close; it fills at the
    level when the bar reaches it, at the open when the bar opens through it. `sw_at(i)` gives the structure judging event i
    (under auto k the rung listened to on that bar). An event in `skip` is neither judged nor armed. Returns ({bar},
    {bar: (the leg at the fill, the amplitude, the resting level)}, the armed fills {bar: price}, the resting level per bar)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    bars = sorted(rfills)
    for i in bars:
        px = rfills[i]; d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        sw = sw_at(i)
        if not sw:
            continue
        piv = sw["piv"]; up = d > 0
        ks = max((j for j, v in enumerate(piv) if v["conf"] <= i and (v["hi"] != up)), default=None)   # the leg's starting spike
        if ks is None or ks < nlegs or not piv[ks]["px"]:
            continue                                               # no waves to compare against yet: the entry passes
        start = piv[ks]["px"]
        amp = max(abs(piv[j]["px"] - piv[j - 1]["px"]) / piv[j - 1]["px"] for j in range(ks - nlegs + 1, ks + 1) if piv[j - 1]["px"])
        need = margin * amp
        leg = (px - start) / start if up else (start - px) / start
        if leg > need:
            continue
        lvl = start * (1 + need) if up else start * (1 - need)
        gated.add(i); info[i] = (leg, amp, lvl)
        nxt = next((b for b in bars if b > i), N)                 # ARMED until the reader's next event
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if up else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if up else (x <= lvl):
                extra[j] = _sw.fill_up(o, lvl) if up else _sw.fill_down(o, lvl)
                break
    return gated, info, extra, wait


def small_entry_gate(raw, rfills, trace, thr, closes, sides, opens=None, highs=None, lows=None, skip=None):
    """THE SMALL SWING TIMES THE ENTRY (BXP weekly: the big turn gives the direction, the small turn the
    entry - the 3x short entered on the week its turn confirmed, the exhausted bottom of the small leg, and was stopped on the
    bounce; the winner got in the week the small swing confirmed the bounce was over). Every entry event is refused AND ARMED
    until the reader's next event. While armed, on each bar the small zigzag's state AS OF THE PREVIOUS CLOSE (`trace`) says
    whether a turn the entry's way is pending: for a long the small swing must be running DOWN, and the order rests at its
    confirmation level - the running low x (1 + the small threshold) - the very level the small walk judges that bar against;
    for a short the mirror. It fills at the level when the bar reaches it, at the open when it opens through it. While the
    small swing runs the entry's own way there is no pending turn and no order. An event in `skip` is neither refused nor
    armed. Returns ({bar}, {bar: True}, the armed fills {bar: price}, the resting level per bar)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    th = (lambda j: (thr[j - 1] if j >= 1 else None)) if isinstance(thr, list) else (lambda j: thr)
    bars = sorted(rfills)
    for i in bars:
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        up = d > 0
        gated.add(i); info[i] = True
        nxt = next((b for b in bars if b > i), N)
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            sd_, hiP, loP = trace[j - 1]; t = th(j)
            if t is None:
                continue
            if up and sd_ < 0 and loP:
                lvl = loP * (1 + t)
            elif (not up) and sd_ > 0 and hiP:
                lvl = hiP * (1 - t)
            else:
                continue                                           # the small swing runs the entry's own way: no turn pending, no order
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if up else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if up else (x <= lvl):
                extra[j] = _sw.fill_up(o, lvl) if up else _sw.fill_down(o, lvl)
                break
    return gated, info, extra, wait


def late_gate(raw, rfills, sw, cands, maxn, days, sides, brk=False):
    """THE MAX DELAY: the entry bars
    refused for lateness. ONE CLOCK, FROM THE TURN ITSELF: THE TURN is refused
    when more than `maxn` bars ran from the pivot's bar to the bar that confirmed it; THE BREAK when more than `maxn` bars ran
    from the pivot's bar of the turn before it - the pivot confirmed after the broken level's own pivot - to the bar that breaks
    the level (so the confirmation and the break must both fall within N of the low); a break with no confirmed turn since the
    level's pivot is refused ("no turn"). With `days` the bars are
    sessions by the candles' session index (a weekly bucket counts as its last session, an intraday bar as its session). Only
    for the sides that would enter on it. Returns ({bar}, {bar: (delay or None, the pivot's price)})."""
    gated = set(); info = {}
    piv = sw["piv"]
    byconf = {v["conf"]: k_ for k_, v in enumerate(piv)}
    def span(j, i):
        a, b = cands[j].get("di"), cands[i].get("di")
        return (b - a) if (days and a is not None and b is not None) else (i - j)
    for i in rfills:
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides):
            continue
        if not brk:
            if i not in byconf:
                continue
            pv = piv[byconf[i]]
            delay = span(pv["i"], i)
            if delay > maxn:
                gated.add(i); info[i] = (delay, pv["px"])
            continue
        want_hi = d > 0                                                     # an up-break breaks the last confirmed HIGH; the turn before it is the low confirmed after that high
        k_ = max((k for k, v in enumerate(piv) if v["hi"] == want_hi and v["conf"] <= i - 1), default=None)
        turn = piv[k_ + 1] if (k_ is not None and k_ + 1 < len(piv) and piv[k_ + 1]["conf"] <= i) else None
        if turn is None:
            gated.add(i); info[i] = (None, piv[k_]["px"] if k_ is not None else rfills[i]); continue
        delay = span(turn["i"], i)                                          # from the turn itself (its pivot bar), not its confirmation
        if delay > maxn:
            gated.add(i); info[i] = (delay, turn["px"])
    return gated, info


def merge_fills(lists):
    """One time-ordered list from the sides' lists (each already in order): at a bar, the side whose events start with an "out"
    (closing what was open before the bar) goes first, then the side that enters - a flip reads out / in, a same-bar round trip
    stays in / out."""
    bars = sorted({f[0] for L in lists for f in L})
    out = []
    for t in bars:
        groups = [[f for f in L if f[0] == t] for L in lists]
        groups = [g for g in groups if g]
        groups.sort(key=lambda g: 0 if g[0][1] == "out" else 1)
        for g in groups:
            out += g
    return out


def trade_rects(closes, fills, sides=None):
    """Trade rectangles from the reader's FILLS in time order ([(bar, "in" | "out", price, why)], the side of each "in" given in
    `sides` as {index in fills: +1 | -1}, else long): an "in" opens a rect at its fill, the next "out" closes it at its fill on
    its own bar - the same bar for a same-day stop-out. Each rect says its SIDE and WHY it ended ("signal", "stop", "time", "turn",
    or "open" - still held at the tape's end, marked at its last real close), and re: True when a re-entry opened it (the
    2026-09-17 ask: the box itself says it is a re-entry)."""
    out = []; cur = None
    def rect(t, px, why):
        r = {"a": cur["t"], "b": t, "p0": cur["p"], "p1": px, "side": "long" if cur["s"] > 0 else "short", "why": why}
        if cur["re"]:
            r["re"] = True
        if cur["brk"]:
            r["brk"] = True
        if cur["memo"]:
            r["memo"] = True
        return r
    for k, (t, act, px, why) in enumerate(fills):
        if act == "out":
            if cur is not None:
                out.append(rect(t, px, why)); cur = None
        else:
            cur = {"t": t, "p": px, "s": (sides or {}).get(k, 1), "re": why == "re-entry", "brk": why == "break", "memo": why == "memo"}
    if cur is not None:
        e = len(closes) - 1
        while e > cur["t"] and closes[e] is None:
            e -= 1
        out.append(rect(e, closes[e], "open"))
    return out


def rects_metrics(cl, fills, sideOf=None):
    """The trades of a list of fills WITH THEIR NUMBERS: pct (the gain; a short gains when the price falls), dd (the deepest
    give-back from the trade's best close, %), cl (the worst cost against the entry fill, %). The entry and exit bars count at
    their fills. ONE function for every caller - the swing chips and the rule layer (library/rules.py)."""
    rects = []
    for tr in trade_rects(cl, fills, sideOf):                   # the DENOISED series decides WHEN; here the candles ARE the real prices, so pct/dd/cl come from them (and the stop's fill); each rect says its side and why it ended
        short = tr["side"] == "short"; best = None; dd = 0.0; cl_ = 0.0; ep = tr["p0"]   # the cost measure runs from the ENTRY FILL; a short's adverse move is UP
        path = [tr["p0"]] + [cl[t2] for t2 in range(tr["a"] + 1, tr["b"])] + [tr["p1"]]   # the entry and exit bars count at their fills (a one-bar trade: the entry, then the exit)
        for v in path:
            if v is None:
                continue
            if not short:
                if best is None or v > best:
                    best = v
                elif best > 0:
                    dd = max(dd, 1 - v / best)
                if ep and ep > 0:
                    cl_ = max(cl_, 1 - v / ep)
            else:
                if best is None or v < best:
                    best = v
                elif best > 0:
                    dd = max(dd, v / best - 1)
                if ep and ep > 0:
                    cl_ = max(cl_, v / ep - 1)
        pct = ((tr["p1"] / tr["p0"] - 1) * (-100 if short else 100)) if (tr["p0"] and tr["p1"] and tr["p0"] > 0) else None   # the trade's gain: a short gains when the price falls
        rects.append(dict(tr, pct=pct, dd=dd * 100, cl=cl_ * 100))
    return rects


def strip(bands, merge=True):
    """THE TRADE STRIP'S NUMBERS (2026-10-03, served - the page compounded them): `bands` = one source's trades on screen as
    (a, b, pct) - the visible part of each trade and its whole gain in percent. merge: consecutive bands of one sign become one
    streak spanning the run, its percentage the run's compounded result. -> {"streaks": [[a, b, pct, n]] in order of start,
    "total": every band's percentage compounded (the same merged or not), None with no bands}."""
    out = []
    for a, b, p in sorted(bands, key=lambda x: x[0]):
        last = out[-1] if out else None
        if merge and last is not None and (last[2] < 0) == (p < 0):
            last[1] = max(last[1], b)
            last[2] = ((1 + last[2] / 100) * (1 + p / 100) - 1) * 100
            last[3] += 1
        else:
            out.append([a, b, p, 1])
    total = None
    if bands:
        m = 1.0
        for _a, _b, p in bands:
            m *= 1 + p / 100
        total = (m - 1) * 100
    return {"streaks": out, "total": total}


def orders_after(name, ps, cands, state=None):
    """THE ALPHA'S ORDERS (2026-09-24, the Books foundation): the rows resting on the book during the candle AFTER the last one given -
    position.orders on the reader's state at that close, the same function the chart's fold placed every candle from, so what the
    trader places, what the chart draws and what the sim fills are one thing by construction. v1 speaks the flagship family only:
    swing turn, long, a unit, an optional trailing or fixed stop, re-entry; every other token is refused (no silent fallback). A row:
    {"side": BUY | SELL, "type": STP | TRAIL | MOO | MOC, "level": the price (a child's None = from its parent's fill), "pct": the
    distance as a fraction of price (TRAIL / a fixed child), "floor": a price the stop never sits below (a re-entry after a loss),
    "why": turn | re-entry | trail | fixed | turn-exit | swing-end, "children": the orders attached to a BUY, live from its fill}."""
    q = parse(name)
    if q["entry"] != "swturn" or q["side"] not in ("", "long") or q["basis"] in ("cl", "vw") or q["late"] or q["stop"] not in ("", "trail", "fixed") or any(q[t] for t in ("alb", "sit", "memo", "rng", "bb", "trend", "sme", "smr")):
        raise ValueError("orders_after: v1 speaks the flagship family only (swing turn, long, a unit, a trailing or fixed stop, re-entry): %r" % name)
    if not ps or float(ps[0]) == 0:
        raise ValueError("orders_after: auto k is not an order (the rung is chosen bar by bar)")
    if not cands:
        return []
    tail = []
    family(name, ps, cands, tail=tail)
    T = tail[0]
    if state is not None:                                                    # THE MODEL'S POSITION AT THIS CLOSE (2026-09-29): what the paper book must hold too - it follows at the next open where reality parted
        state.append({"inpos": bool(T.get("inpos")), "re_pos": bool(T.get("re_pos")), "in_next_open": T.get("in_next_open")})
    return _pos.orders(T)


def fill_orders(orders, bar, held):
    """THE ONE PRICE LAW over one candle's rows (position.execute): the sim broker's daily fill rule and the chart's fold are one
    function. `held` = None when flat, else {"entry": the fill price}. Returns (fills [(side, price, why)] in the candle's own order,
    held_after)."""
    return _pos.execute(orders, bar, held)


def chart(name, ps, cands):
    """THE READER AS THE CHART SHOWS IT: the family - one engine, one reading (position.py), nothing priced after the fact."""
    return family(name, ps, cands)


def family(name, ps, cands, tail=None):
    """A READER of the swings (swbreak | swturn, + a side, the swing's unit, + a stop and its unit, + the options): the position per
    bar, the flips, the trade rectangles with their numbers, the stop's level, the resting entry's level while one waits. Params:
    k[, the stop's k or bars[, the gates' numbers in the grammar's order]]. Bar-space indices. `tail`, a list, receives the reader's
    state at the last close - what orders_after places from."""
    q = parse(name)
    S = _sw.build(q, ps, cands)
    k, unit, H, L, cl, opens, hasHL, real_hl, ropens, Hr, Lr = (S[x] for x in ("k", "unit", "H", "L", "cl", "opens", "hasHL", "real_hl", "ropens", "Hr", "Lr"))
    auto, views, exit_only, lisA, sw, thr, meta = (S[x] for x in ("auto", "views", "exit_only", "lisA", "sw", "thr", "meta"))
    if auto:
        raw, rfills = S["raw"], S["rfills"]
    if not auto:
        raw, rfills = _sw.break_events(sw, cl, opens, H, L) if q["entry"] == "swbreak" else _sw.turn_events(sw, cl, opens)
    side = q["side"]; sides = (1, -1) if side == "both" else (-1,) if side == "short" else (1,)
    meta["side"] = side
    pos = [0] * len(cl); stopA = None; lists = []; sideOf = {}
    nstop = 1 if q["stop"] in ("trail", "fixed", "time") else 0                 # the params: k, then the stop's number when the stop takes one, then the room
    gated, wait, reN, tinfo = set(), None, 0, {}
    gated |= set(exit_only)                                                  # AUTO K: a bar where no rung pays, or where the rung changed against the state, closes and opens nothing
    real = lambda t: t in rfills and t not in exit_only                      # a real event of the rung listened to (the per-rung gates judge it in that rung's own structure)
    def per_rung(fn):                                                        # AUTO K: a gate that reads a structure runs in each rung's own and answers for the events that rung gave
        g, inf = set(), {}
        for kk, v in views.items():
            gk, ik = fn(v["raw"], v["fills"], v["sw"])
            for t in gk:
                if lisA[t] == kk and real(t):
                    g.add(t); inf[t] = ik[t]
        return g, inf
    nlate = 1 if q["late"] else 0                                            # the params: k, the stop's number, then the max delay, then the room
    rinfo = {}
    if q["trend"]:
        rg2, rinfo = per_rung(lambda r_, f_, s_: trend_gate(r_, f_, s_, sides)) if auto else trend_gate(raw, rfills, sw, sides)
        gated |= rg2
        meta["trend"] = True; meta["trendSkipped"] = len(rg2)
    if q["late"]:
        maxn = int(ps[1 + nstop]) if len(ps) > 1 + nstop else 5
        tg, tinfo = per_rung(lambda r_, f_, s_: late_gate(r_, f_, s_, cands, maxn, q["late"] == "lateday", sides, brk=q["entry"] == "swbreak")) if auto else late_gate(raw, rfills, sw, cands, maxn, q["late"] == "lateday", sides, brk=q["entry"] == "swbreak")
        gated |= tg
        meta["late"] = maxn; meta["lateUnit"] = "d" if q["late"] == "lateday" else "b"; meta["lateSkipped"] = len(tg)
    qinfo = {}; qextra = {}; qwait = None                                     # the params: k, the stop's number, the max delay, the band's window and sigmas, then skip ranges' margin and legs
    nbb_ = 2 if q["bb"] else 0
    if q["rng"]:
        rm = float(ps[1 + nstop + nlate + nbb_]) if len(ps) > 1 + nstop + nlate + nbb_ else 1.5
        rn = int(ps[2 + nstop + nlate + nbb_]) if len(ps) > 2 + nstop + nlate + nbb_ else 4
        sw_at = (lambda t: (views[lisA[t]]["sw"] if lisA[t] in views else None)) if auto else (lambda t: sw)
        qg, qinfo, qextra, qwait = range_gate(raw, rfills, sw_at, cl, rm, max(1, rn), sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
        gated |= qg
        meta["rng"] = [rm, max(1, rn)]; meta["rngSkipped"] = len(qg); meta["rngArmed"] = len(qextra)
    sinfo = {}; sextra = {}; swait = None; small_leg = None
    if q["sme"] or q["smr"]:
        if auto:
            raise ValueError("the small swing is not defined under auto k: auto already chooses among sizes")
        nrng_ = 2 if q["rng"] else 0
        ksm = float(ps[1 + nstop + nlate + nbb_ + nrng_]) if len(ps) > 1 + nstop + nlate + nbb_ + nrng_ else 1.0
        thr_s = [(v * ksm if v is not None else None) for v in unit] if unit is not None else ksm / 100.0
        tr_ = []; piv_s = _sw.pivots(H, L, thr_s, None, tr_)   # THE SMALL SWING: the same walk, the same basis, a finer threshold in the reader's own unit
        meta["small"] = ksm
        if q["smr"]:
            small_leg = [0] * len(cl)                             # the small leg as known at the previous close
            for v in piv_s:
                for j in range(v["conf"] + 1, len(cl)):
                    small_leg[j] = -1 if v["hi"] else 1
        if q["sme"]:
            sg, sinfo, sextra, swait = small_entry_gate(raw, rfills, tr_, thr_s, cl, sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
            gated |= sg
            meta["smallWaited"] = len(sg); meta["smallArmed"] = len(sextra)
    binfo = {}; bextra = {}; bwait = None; nbb = 2 if q["bb"] else 0                                     # the params: k, the stop's number, the max delay, then the band's window and sigmas, then the room
    if q["bb"]:
        bn = int(ps[1 + nstop + nlate]) if len(ps) > 1 + nstop + nlate else 20
        bk = float(ps[2 + nstop + nlate]) if len(ps) > 2 + nstop + nlate else 2.0
        bg, binfo, bextra, bwait = boll_gate(raw, rfills, cl, bn, bk, sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
        gated |= bg
        meta["bb"] = [bn, bk]; meta["bbSkipped"] = len(bg); meta["bbArmed"] = len(bextra)
    for ex_, wt_ in ((bextra, bwait), (qextra, qwait), (sextra, swait)):            # THE ARMED ORDERS (the band's, skip ranges') join the rule's fills; their resting levels join the wait column
        if ex_ or (wt_ and any(v is not None for v in wt_)):
            rfills = {**rfills, **ex_}
            if wait is None:
                wait = [None] * len(cl)
            for j, v in enumerate(wt_):
                if v is not None:
                    wait[j] = v
    alb_ref = []; memo_ref = []
    st = q["stop"] or None
    k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
    su = _sw.yardstick(q["stunit"], Hr, Lr, cl, q["stwin"]) if q["stunit"] in ("atr", "wig") else None
    dist = [(v * k2 if v is not None else None) for v in su] if su is not None else (k2 / 100.0 if q["stunit"] == "pct" else None)
    stopA = [None] * len(cl) if st in ("trail", "fixed", "swing") else None
    for sd in sides:
        p_, sa, fl, ra = _pos.walk(raw, cl, st, dist, sw, int(k2) if st == "time" else None, opens=opens, lows=L if hasHL else None, rule_fills=rfills, side=sd, highs=H if hasHL else None, gated=gated, reenter=q["re"],
                                   real=((ropens, Hr, Lr) if (q["basis"] in ("cl", "vw") and real_hl) else None), small_leg=small_leg, after_loss=q["alb"], events_break=q["entry"] == "swbreak", refused=alb_ref, memo=q["memo"], memo_ref=memo_ref, thr=thr, tail=tail)
        for i in range(len(cl)):
            if p_[i]:
                pos[i] = p_[i]
            if stopA is not None and sa[i] is not None:
                stopA[i] = sa[i]
            if ra[i] is not None:                                  # the trigger level in force while an entry waits (a re-entry, a break, the memo): the wait column, the dotted stair
                if wait is None:
                    wait = [None] * len(cl)
                wait[i] = ra[i]
        reN += sum(1 for f in fl if f[1] == "in" and f[3] == "re-entry")
        lists.append([(f, sd) for f in fl])
    if q["alb"]:
        meta["alb"] = True; meta["albSkipped"] = len(alb_ref); meta["albBreaks"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "break")
    if q["memo"]:
        meta["memo"] = True; meta["memoWaited"] = len(memo_ref); meta["memoEntries"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "memo")
    if st:
        meta.update({"stop": st, "stopUnit": q["stunit"], "stopK": k2, "stopLast": _sw.last_value(dist) if isinstance(dist, list) else dist})
    if q["re"]:
        meta["re"] = True; meta["reentries"] = reN
    tagged = merge_fills([[f for f, _ in L] for L in lists])
    sideAt = {}
    for L in lists:                                              # the side of each "in", by identity of the fill
        for f, sd in L:
            if f[1] == "in":
                sideAt[(f[0], f[2])] = sd
    fills = tagged
    for k, f in enumerate(fills):
        if f[1] == "in":
            sideOf[k] = sideAt.get((f[0], f[2]), 1)
    ghost_k = set(); taken = None
    if q["sit"]:
        pairs = []; curk = None                                  # each trade's fills, by index: the same walk trade_rects makes
        for k_, f_ in enumerate(fills):
            if f_[1] == "in":
                curk = k_
            elif curk is not None:
                pairs.append((curk, k_)); curk = None
        if curk is not None:
            pairs.append((curk, None))
        pre = trade_rects(cl, fills, sideOf)
        taken = sit_out([((r_["p1"] / r_["p0"] - 1) * (-1 if r_["side"] == "short" else 1)) if (r_["p0"] and r_["p1"] and r_["p0"] > 0) else None for r_ in pre])
        for j, (r_, tk_) in enumerate(zip(pre, taken)):
            if tk_:
                continue
            ghost_k.add(pairs[j][0])
            if pairs[j][1] is not None:
                ghost_k.add(pairs[j][1])
            nxt_real_here = j + 1 < len(pre) and pre[j + 1]["a"] == r_["b"] and taken[j + 1]   # the next trade opens on this one's last bar and is real: that bar's position and stop are ITS
            for t2 in range(r_["a"], r_["b"] + 1):
                if t2 < r_["b"] or r_["why"] == "open" or not nxt_real_here:
                    if t2 < r_["b"] or r_["why"] == "open":
                        pos[t2] = 0                              # no position was held
                    if stopA is not None:
                        stopA[t2] = None
            if wait is not None:                                 # the resting entry that opened a watched trade was never placed
                for t2 in range((pre[j - 1]["b"] + 1) if j > 0 else 0, r_["a"] + 1):
                    wait[t2] = None
    def _mk(t_, px_, dir_, k_):                                  # a watched trade's fills draw hollow: it was followed, not taken
        m_ = {"t": t_, "v": px_, "dir": dir_}
        if k_ in ghost_k:
            m_.update({"hollow": True, "lvl": px_, "note": "watched, not taken: sitting out after a loss"})
        return m_
    sig = pos                                                    # the served series IS the position at the close: +1 long, 0 flat, -1 short
    marks, vlines = [], []
    k = 0
    while k < len(fills):                                        # every mark sits at its FILL; a flip at one price is ONE order (stop and reverse), one mark
        t, act, px, why = fills[k]
        if act == "out" and k + 1 < len(fills) and fills[k + 1][1] == "in" and fills[k + 1][0] == t and abs(fills[k + 1][2] - px) < 1e-12 and ((k in ghost_k) == ((k + 1) in ghost_k)):   # one mark only when both halves are real, or both watched
            marks.append(_mk(t, px, "up" if sideOf.get(k + 1, 1) > 0 else "down", k + 1)); k += 2; continue
        if act == "in":
            marks.append(_mk(t, px, "up" if sideOf.get(k, 1) > 0 else "down", k))
        else:
            prev_in = max((j for j in range(k) if fills[j][1] == "in"), default=None)
            marks.append(_mk(t, px, "down" if (prev_in is None or sideOf.get(prev_in, 1) > 0) else "up", k))   # the leaving order: a long sells, a short buys
        k += 1
    held = lambda i: i > 0 and pos[i - 1] == (1 if raw[i] > 0 else -1)   # an event on a side already held: no entry was possible, so no refusal to show (the break reader emits events while holding)
    tinfo = {i: v for i, v in tinfo.items() if not held(i)}; rinfo = {i: v for i, v in rinfo.items() if not held(i)}; binfo = {i: v for i, v in binfo.items() if not held(i)}; qinfo = {i: v for i, v in qinfo.items() if not held(i)}; sinfo = {i: v for i, v in sinfo.items() if not held(i)}
    if "smallWaited" in meta:
        meta["smallWaited"] = len(sinfo)
    if "rngSkipped" in meta:
        meta["rngSkipped"] = len(qinfo)
    if "bbSkipped" in meta:
        meta["bbSkipped"] = len(binfo)
    if "trendSkipped" in meta:
        meta["trendSkipped"] = len(rinfo)
    if "lateSkipped" in meta:
        meta["lateSkipped"] = len(tinfo)
    for i in sorted(rinfo):                                      # a turn the higher-turn gate refused: a hollow mark at its level with a stem to the previous pivot it failed to clear
        pxv, prev = rinfo[i]
        up = raw[i] > 0
        marks.append({"t": i, "v": rfills[i], "dir": "up" if up else "down", "lvl": prev if prev is not None else pxv, "hollow": True, "note": (("skipped: low not above the last low" if up else "skipped: high not below the last high") if prev is not None else ("skipped: no last low" if up else "skipped: no last high"))})
    for i in sorted(t for t, why in exit_only.items() if why == "no scale" and not held(t) and ((raw[t] > 0 and 1 in sides) or (raw[t] < 0 and -1 in sides))):   # AUTO K: an entry refused because no rung pays
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": rfills[i], "hollow": True, "note": "skipped: no scale pays"})
    for i, ml_, sd_ in sorted(memo_ref):                         # a turn not bought under the memo: a hollow mark at its level with a stem to the memo level it waits at
        marks.append({"t": i, "v": rfills[i], "dir": "up" if sd_ > 0 else "down", "lvl": ml_ if ml_ is not None else rfills[i], "hollow": True, "note": ("waiting at the memo level %.2f" % ml_) if ml_ is not None else "waiting: the memo has no leg yet"})
    for i, bl_, sd_ in sorted(alb_ref):                          # a turn refused after a loss: a hollow mark at its level with a stem to the level it must break
        marks.append({"t": i, "v": rfills[i], "dir": "up" if sd_ > 0 else "down", "lvl": bl_ if bl_ is not None else rfills[i], "hollow": True, "note": "skipped: after a loss, waiting for a break"})
    for i in sorted(sinfo):                                      # an entry waiting for its small turn: a hollow mark at the event's own level
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": rfills[i], "hollow": True, "note": "waiting for the small turn"})
    for i in sorted(qinfo):                                      # an entry skip ranges refused: a hollow mark at its level with a stem to where the leg would have outgrown the waves
        leg_, amp_, lvl_ = qinfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": lvl_, "hollow": True, "note": "skipped: leg %.1f%%, waves %.1f%%" % (leg_ * 100, amp_ * 100)})
    for i in sorted(binfo):                                      # an entry the outside-band gate refused: a hollow mark at its level with a stem to the band edge it failed to clear
        lvl, which = binfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": lvl if lvl is not None else rfills[i], "hollow": True, "note": ("skipped: inside the band (%s %.2f)" % (which, lvl)) if lvl is not None else "skipped: no band yet"})
    for i in sorted(tinfo):                                      # a turn the max delay refused: a hollow mark at its level with a stem to the pivot it confirmed too late
        delay, pxv = tinfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": pxv, "hollow": True, "note": ("skipped: late %d %s" % (delay, "days" if meta.get("lateUnit") == "d" else "bars")) if delay is not None else "skipped: no turn before the break"})
    rects = rects_metrics(cl, fills, sideOf)
    ghosts = []
    if taken is not None:                                        # the watched trades leave the trades and travel in their own channel: whoever reads `rects` sees only what was really traded
        ghosts = [dict(r_, watched=True) for r_, tk_ in zip(rects, taken) if not tk_]
        rects = [r_ for r_, tk_ in zip(rects, taken) if tk_]
        meta["sit"] = True; meta["sitWatched"] = len(ghosts)
    cols = {"sig": sig}
    if stopA is not None:
        cols["stop"] = stopA
    if wait is not None:
        cols["wait"] = wait                                        # ELSE BREAK: the resting entry's level while it waits (a dotted stair on the chart)
    if tail is not None:                                                     # the reader's state at the last close, for orders_after: the position layer's (when a stop or an after-a-loss rule ran) or the plain position's
        if not tail:
            tail.append({"inpos": bool(pos and pos[-1] == 1), "entry_px": None, "best": None, "lvl": None, "stop": "", "dist": None, "rest": None, "re_pos": False, "floor": None, "prev_buy": None, "armed": False,
                         "leg_next": ((-1 if sw["piv"][-1]["hi"] else 1) if sw["piv"] else 0)})
        tail[0]["sw"] = sw
    return {"cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "ghosts": ghosts, "meta": meta}


def _selftest():
    """Rigged cases with answers known by construction (no dataset): every fill a resting order, the stops live from the fill, the
    gates, re-entry, the memo, sit-out, both sides; the alpha's orders filled bar by bar reproduce the backtest. Run: python readers.py"""
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    in_family = lambda n: _sw.is_name(n) or is_name(n)        # a name the chart accepts: the structure's grammar or the readers'
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]   # wicks rise 100->110->121, fall to 108 (confirms the 121 high on bar 3), rise to 130 (confirms the 107 low on bar 5)
    sig = break_state(hs, ls, cs_, 0.10)
    chk("swing break: +1 once the CLOSE exceeds the latest confirmed swing high (bar 5: 130 > 121)", sig[4] == -1 and sig[5] == 1, str(sig))
    T1 = [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)]                # a tape without opens: the engine reads the close as the open (a market-on-open lands on the close)
    tl_ = []; r = family("swbreak", [10], T1, tail=tl_)
    chk("THE LAW: the break touched on the tape's last candle (bar 5 reaches the 121 high confirmed at bar 3) is a trigger, not a fill - nothing is drawn, the entry is pending for the next candle's open",
        r["marks"] == [] and r["rects"] == [] and r["cols"]["sig"] == [0] * 6 and tl_[0]["in_next_open"] == "entry", str((r["marks"], r["rects"], tl_[0].get("in_next_open"))))
    chk("swing spec names: entry + the swing's unit + the stop + the stop's unit; the old break+trail name is no spec",
        parse("swturnwig63trailwig20re")["swin"] == 63 and parse("swturnwig63trailwig20re")["stwin"] == 20 and parse("swturnwig63trailwig20re")["re"] is True
        and parse("swturnwigtrailwig")["swin"] is None and parse("swturnwigtrailwig")["stwin"] is None and
        parse("swturnwigtrailatr") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "atr", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and parse("swbreak") == {"entry": "swbreak", "side": "", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and not in_family("swbreaktrail") and not in_family("swturnwigtrail")
        and parse("swturnatrswing") == {"entry": "swturn", "side": "", "sunit": "atr", "stop": "swing", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and _sw.parse("swingswig")["entry"] == "swings" and parse("swturnbothwigtrailatr")["side"] == "both" and parse("swbreakshort") == parse("swbreak") | {"side": "short"})
    rt = family("swturn", [10], T1)
    R = lambda x: round(x, 4)
    chk("swing turn under the law: the low confirmed at bar 1 (108.9 reached) buys at bar 2's open [= its close 121 on a tape without opens]; the high confirmed at bar 3 rests the exit at 108.9 and bar 3 opens [closes] at 108 through it - out at 108; the turn at bar 5 is pending",
        rt["cols"]["sig"] == [0, 0, 1, 0, 0, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in rt["rects"]] == [(2, 3, 121, 108, "signal")] and [(m["t"], m["dir"], R(m["v"])) for m in rt["marks"]] == [(2, "up", 121), (3, "down", 108)], str(rt["cols"]["sig"]) + str(rt["rects"]))
    gap = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 112, "h": 114, "l": 111, "c": 113}, {"o": 113, "h": 121, "l": 112, "c": 121}]   # bar 1 opens at 112, above the 110 level: a gap up
    rg = family("swturn", [10], gap)
    chk("a candle that opens through the turn's level is the trigger, not the fill: bought at the NEXT candle's open 113 - never at the level 110, never at bar 1's open 112", rg["cols"]["sig"] == [0, 0, 1] and [(x["a"], R(x["p0"])) for x in rg["rects"]] == [(2, 113)], str(rg["rects"]))
    wide = T1 + [{"o": 131, "h": 140, "l": 90, "c": 100}]   # bar 6: the break of bar 5 buys at its open 131; its low 90 touches the last confirmed low 107 (the break's own exit)
    rw_ = family("swbreak", [10], wide)
    chk("the break's exit is its own event: the break touched at bar 5 buys at bar 6's open 131; bar 6's low 90 touches the last confirmed low 107 - out at 107 (opened above it), the swing's confirmation level 117 is not this reader's exit",
        rw_["cols"]["sig"] == [0] * 7 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in rw_["rects"]] == [(6, 6, 131, 107, "signal")], str(rw_["rects"]))
    dip = [100, 111, 121, 113, 125, 112]                 # the low@0 confirms at bar 1 (111 >= 110); 121 is never confirmed (113 > 108.9); the high@4 (125) confirms at bar 5 (112 <= 112.5): turn = [-1, 1, 1, 1, 1, -1]
    dc = [{"h": v, "l": v, "c": v} for v in dip]
    r_tr = family("swturntrailpct", [10, 5], dc)
    chk("trailing stop 5 %: the turn confirmed at bar 1 buys at bar 2 [121]; the stop from the fill, 114.95, holds that candle and stays 114.95 for bar 3 (the peak is the fill); bar 3 opens [closes] at 113 through it - out at the open; nothing after (no re-entry)",
        r_tr["cols"]["sig"] == [0, 0, 1, 0, 0, 0] and abs(r_tr["cols"]["stop"][2] - 114.95) < 1e-9 and abs(r_tr["cols"]["stop"][3] - 114.95) < 1e-9 and r_tr["cols"]["stop"][4] is None and [(x["a"], x["b"], R(x["p0"]), x["p1"], x["why"]) for x in r_tr["rects"]] == [(2, 3, 121, 113, "stop")] and r_tr["meta"]["stop"] == "trail" and abs(r_tr["meta"]["stopLast"] - 0.05) < 1e-12, str(r_tr["cols"]) + str(r_tr["rects"]))
    wk = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111, "l": 105, "c": 111}, {"o": 115, "h": 121, "l": 118, "c": 121}, {"o": 120, "h": 122, "l": 112, "c": 119}, {"o": 118, "h": 119, "l": 116, "c": 117}]
    r_wk = family("swturntrailpct", [10, 5], wk)
    chk("a resting stop: the turn of bar 1 buys at bar 2's open 115; the candle's high 121 sets the trail at 114.95 for bar 3; bar 3's low 112 touches it while the close 119 sits above - filled AT THE LEVEL, the rect runs 115 -> 114.95, the marks sit at the fills",
        r_wk["cols"]["sig"] == [0, 0, 1, 0, 0] and abs(r_wk["cols"]["stop"][3] - 114.95) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), round(x["p1"], 2), round(x["pct"], 2)) for x in r_wk["rects"]] == [(2, 3, 115, 114.95, -0.04)] and [(m["t"], m["dir"], round(m["v"], 2)) for m in r_wk["marks"]] == [(2, "up", 115), (3, "down", 114.95)], str(r_wk["rects"]) + str(r_wk["marks"]))
    wk2 = [dict(b) for b in wk]; wk2[3] = {"o": 110, "h": 122, "l": 108, "c": 119}
    r_wk2 = family("swturntrailpct", [10, 5], wk2)
    chk("a gap through the stop: bar 3 opens at 110 below 114.95 - filled at the open, not at the level; flat after (no re-entry)", [(x["b"], x["p1"], x["why"]) for x in r_wk2["rects"]] == [(3, 110, "stop")], str(r_wk2["rects"]))
    chk("a rect says why it ended: the SLV trade by its trailing stop at the level, the gap case by its stop at the open", r_wk["rects"][0]["why"] == "stop" and [x["why"] for x in r_wk2["rects"]] == ["stop"], str(r_wk["rects"]) + str(r_wk2["rects"]))
    wkh = [dict(b) for b in wk]; wkh[2] = {"o": 115, "h": 125, "l": 118, "c": 121}   # bar 2 prints 125 and closes 121: the trail follows the HIGH, 118.75 for bar 3, and bar 3's low 112 fills it there
    r_wkh = family("swturntrailpct", [10, 5], wkh)
    chk("the trail follows the high, not the close: 125 x 0.95 = 118.75 in force at bar 3, filled there", abs(r_wkh["cols"]["stop"][3] - 118.75) < 1e-9 and [(x["b"], round(x["p1"], 2), x["why"]) for x in r_wkh["rects"]][:1] == [(3, 118.75, "stop")], str(r_wkh["cols"]["stop"]) + str(r_wkh["rects"]))
    wk3 = [dict(b) for b in wk]; wk3[3] = {"o": 105, "h": 122, "l": 104, "c": 119}   # bar 3 opens at 105, through the stop (114.95) AND the swing's exit level (108.9): both fill at the open
    r_wk3 = family("swturntrailpct", [10, 5], wk3)
    chk("a gap through the stop and the swing's exit level at once: one price, the open 105, named the rule's own exit", [(x["b"], x["p1"], x["why"]) for x in r_wk3["rects"]][:1] == [(3, 105, "signal")], str(r_wk3["rects"]))
    r_fx = family("swturnfixedpct", [10, 5], dc)
    chk("fixed stop 5 %: 114.95 from the 121 fill (bar 2's open); bar 3 opens [closes] at 113 through it - out at the open, why stop", r_fx["cols"]["sig"] == [0, 0, 1, 0, 0, 0] and abs(r_fx["cols"]["stop"][3] - 114.95) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_fx["rects"]] == [(2, 3, 121, 113, "stop")], str(r_fx["cols"]) + str(r_fx["rects"]))
    r_fx2 = family("swturnfixedpct", [10, 10], dc)
    chk("fixed stop 10 %: 108.9 from the 121 fill, never hit - the swing's exit rests at 112.5 (the 125 high x 0.9) from bar 4's close and bar 5 opens [closes] at 112 through it: out at 112, why signal",
        r_fx2["cols"]["sig"] == [0, 0, 1, 1, 1, 0] and abs(r_fx2["cols"]["stop"][4] - 108.9) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_fx2["rects"]] == [(2, 5, 121, 112, "signal")], str(r_fx2["cols"]) + str(r_fx2["rects"]))
    nv = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 92, "h": 93, "l": 90, "c": 91}, {"o": 105, "h": 106, "l": 95, "c": 96}, {"o": 97, "h": 98, "l": 96, "c": 97}]   # the 90 low confirms at bar 2 (o 105 > 99): the gap-open candle is the TRIGGER; the buy is bar 3's open 97
    lv = [dict(b) for b in nv]; lv[2] = {"o": 98, "h": 106, "l": 95, "c": 96}   # the level 99 reached inside bar 2 instead: the same trigger
    r_nv = family("swturnfixedpct", [10, 2.5], nv); r_lv = family("swturnfixedpct", [10, 2.5], lv)
    chk("the NVDA shape under the law: the candle that gaps through the level (or reaches it inside) is the trigger, never the fill - bought at the NEXT candle's open 97, the 2.5 % stop 94.575 live from it, bar 3's low 96 holds; nothing is booked on the trigger candle",
        r_nv["cols"]["sig"] == [0, 0, 0, 1] and [(x["a"], x["b"], R(x["p0"]), x["why"]) for x in r_nv["rects"]] == [(3, 3, 97, "open")] and abs(r_nv["cols"]["stop"][3] - 94.575) < 1e-9 and [(x["a"], R(x["p0"])) for x in r_lv["rects"]] == [(3, 97)] and [(m["t"], m["dir"]) for m in r_nv["marks"]] == [(3, "up")], str(r_nv["cols"]) + str(r_nv["rects"]) + str(r_lv["rects"]))
    nv2 = nv[:3] + [{"o": 97, "h": 98, "l": 94, "c": 95}]   # bar 3's low 94 is under the 94.575 stop: stopped the same candle, at the level
    r_nv2 = family("swturnfixedpct", [10, 1], nv2)
    chk("the stop live from the open fill: a 1 % stop 96.03 above the swing's exit level 95.4 - the low 94 reaches both, the higher fills first: sold at 96.03 that candle, a one-candle trade of -1 %", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], round(x["pct"], 2)) for x in r_nv2["rects"]] == [(3, 3, 97, 96.03, "stop", -1.0)], str(r_nv2["rects"]))
    r_nv3 = family("swturnfixedpct", [10, 2.5], nv2)
    chk("the same candle with the 2.5 % stop 94.575 under the swing's exit level 95.4: the swing's exit is reached first on the way down - out at 95.4, why signal", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_nv3["rects"]] == [(3, 3, 97, 95.4, "signal")], str(r_nv3["rects"]))
    fb = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 111, "h": 112, "l": 110, "c": 111}, {"o": 99, "h": 106, "l": 98, "c": 105}]   # the low 100 confirms at bar 1; the long buys at bar 2's open 99, which is through the swing's exit level 100.8 (112 x 0.9) - out at the open at once; the high 112 confirms at bar 2: the short is pending
    r_fb = family("swturnbothtrailpct", [10, 5], fb)
    chk("both sides: the long buys at bar 2's open 99 with the swing's exit level 100.8 already passed - out at the open at once, a zero trade; the down-turn bar 2 confirms makes the short pending for the next candle: one rect, flat at the close",
        r_fb["cols"]["sig"] == [0, 0, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fb["rects"]] == [(2, 2, 99, 99, "long", "signal")], str(r_fb["cols"]["sig"]) + str(r_fb["rects"]))
    r_sw = family("swturnswing", [10], dc)
    chk("last-swing-low stop: the level is the confirmed low (100) from the fill on; out at 112 when bar 5 opens through the swing's exit level 112.5", r_sw["cols"]["sig"] == [0, 0, 1, 1, 1, 0] and r_sw["cols"]["stop"][2] == 100 and r_sw["cols"]["stop"][4] == 100 and r_sw["meta"]["stop"] == "swing" and [(x["a"], x["b"], x["p1"], x["why"]) for x in r_sw["rects"]] == [(2, 5, 112, "signal")], str(r_sw["cols"]) + str(r_sw["rects"]))
    r_tm = family("swturntime", [10, 2], dc)
    chk("time stop 2 candles: in at bar 2 (the turn of bar 1), out at bar 4's close (a market-on-close placed at bar 3's close), why time", r_tm["cols"]["sig"] == [0, 0, 1, 1, 0, 0] and [(x["a"], x["b"], x["p1"], x["why"]) for x in r_tm["rects"]] == [(2, 4, 125, "time")], str(r_tm["cols"]["sig"]) + str(r_tm["rects"]))
    tb_ = []; r_bt = family("swbreaktrailpct", [10, 5], T1, tail=tb_)
    chk("swing break with a trailing stop: the touch of 121 at bar 5 is the trigger; the entry (and its stop) belong to the next candle - nothing drawn, the stop column empty, the trail's unit says pct", r_bt["rects"] == [] and all(v is None for v in r_bt["cols"]["stop"]) and tb_[0]["in_next_open"] == "entry" and r_bt["meta"]["stopUnit"] == "pct", str(r_bt["cols"]["stop"]) + str(r_bt["rects"]))
    co = [{"c": v} for v in [100, 111, 121, 113, 125, 112]]   # a CLOSES-ONLY series (a group average): no o/h/l at all
    r_co = family("swturn", [10], co)
    chk("a closes-only series fills at the close: the turn confirmed by the 111 close buys at the next close 121; the swing's exit level 112.5 is crossed by the 112 close - out at 112",
        [(x["a"], x["b"], x["p0"], x["p1"], x["why"]) for x in r_co["rects"]] == [(2, 5, 121, 112, "signal")], str(r_co["rects"]))
    fd = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 95]]   # the low 108 (bar 3) is confirmed at bar 4; bar 5's 106 takes it out: the short is pending, bar 6 opens it
    r_fd = family("swbreakboth", [10], fd); r_fl = family("swbreak", [10], fd)
    chk("swing break, bidirectional, on a tape that falls first: the down-break at bar 5 (the confirmed low 108 taken out) opens the short at bar 6's open [95] with no long before it; long-only takes nothing",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fd["rects"]] == [(6, 6, 95, 95, "short", "open")] and r_fd["cols"]["sig"] == [0, 0, 0, 0, 0, 0, -1] and r_fl["rects"] == [] and r_fl["cols"]["sig"] == [0] * 7, str(r_fd["rects"]) + str(r_fd["cols"]["sig"]) + str(r_fl["rects"]))
    bb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 118, "h": 122, "l": 107, "c": 110}]
    tbb = []; r_bb = family("swbreakboth", [10], bb, tail=tbb)
    chk("a flat book touching both levels on one candle: the open 118 is nearer the high 121 than the low 108 - the up-break is the event, and the long is pending for the next candle; nothing drawn on this one",
        r_bb["rects"] == [] and r_bb["cols"]["sig"][5] == 0 and tbb[0]["in_next_open"] == "entry" and tbb[1]["in_next_open"] is None, str(r_bb["rects"]) + str([t_.get("in_next_open") for t_ in tbb]))
    rt_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121]] + [{"o": 112, "h": 113, "l": 109.2, "c": 110.5}, {"o": 118, "h": 122, "l": 117, "c": 121}, {"o": 121.5, "h": 123, "l": 120.8, "c": 122}]
    r_re = family("swturnfixedpctre", [10, 0.5], rt_); r_no = family("swturnfixedpct", [10, 0.5], rt_)
    chk("re-entry at the stricter price, the floor: bought 121 (bar 2), bar 3 opens at 112 through the 0.5 % stop 120.395 - stopped at the open, a loss, so the re-entry level is the BUY price 121; bar 4 reaches it (122) with the leg still up - the entry is bar 5's open 121.5; its stop may not sit below the losing buy: 121 (not 120.89) and bar 5's low 120.8 takes it out there; without the option the reader stays flat",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_re["rects"]] == [(2, 3, 121, 112, "stop", None), (5, 5, 121.5, 121, "stop", True)] and abs(r_re["cols"]["wait"][4] - 121) < 1e-9 and r_re["cols"]["wait"][3] is None and r_re["cols"]["wait"][5] is None
        and abs(r_re["cols"]["stop"][5] - 121) < 1e-9 and r_re["meta"]["reentries"] == 1 and [(x["a"], x["b"]) for x in r_no["rects"]] == [(2, 3)] and r_no["cols"]["sig"] == [0, 0, 1, 0, 0, 0], str(r_re["rects"]) + str(r_re["cols"]["wait"]) + str(r_re["cols"]["stop"]) + str(r_no["rects"]))
    fq_ = rt_[:5] + [{"o": 120, "h": 123, "l": 119.5, "c": 122}]   # the re-entry lands on an open BELOW its floor
    r_fq = family("swturnfixedpctre", [10, 0.5], fq_)
    chk("THE FLOOR ABOVE THE OPEN (the case that inflated the study): the re-entry's open 120 is already under its floor 121 - the stop is through at the first print: out at the open, 120, a zero trade; never booked at the floor",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_fq["rects"]][1:] == [(5, 5, 120, 120, "stop", True)], str(r_fq["rects"]))
    sq_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 112]] + [{"o": 113, "h": 121, "l": 112.5, "c": 120}, {"o": 120, "h": 120.5, "l": 117, "c": 119}, {"o": 118, "h": 120, "l": 117.8, "c": 120}, {"o": 119, "h": 119.5, "l": 116, "c": 117}, {"o": 117, "h": 118, "l": 116.5, "c": 117.5}]
    r_sq = family("swturntrailpctre", [10, 2], sq_)
    chk("the stricter of the buy price and the stop-out price: in at 112 (bar 2), the high 121 sets the trail at 118.58, bar 4 stops it there - a WIN, so the buy rests at the stop-out 118.58 (the higher); bar 5 reaches it, the re-entry is bar 6's open 119 and its trail 116.62 is hit that candle - a LOSS, so the next level is the buy price 119, not the cheaper stop-out; bar 7 tops at 118 - no second attempt",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sq["rects"]] == [(2, 4, 112, 118.58, "stop", None), (6, 6, 119, 116.62, "stop", True)] and abs(r_sq["cols"]["wait"][5] - 118.58) < 1e-9 and abs(r_sq["cols"]["wait"][7] - 119) < 1e-9 and r_sq["meta"]["reentries"] == 1,
        str(r_sq["rects"]) + str(r_sq["cols"].get("wait")))
    ib = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111.5, "l": 104.9, "c": 111}, {"o": 112, "h": 113, "l": 111, "c": 112}, {"o": 113, "h": 115, "l": 105, "c": 114}]
    ig = ib[:3] + [{"o": 104, "h": 115, "l": 103, "c": 114}]
    r_ib = family("swturnclfixedpct", [10, 5], ib); r_ig = family("swturnclfixedpct", [10, 5], ig)
    chk("stops the IBKR way in the closes view: the turn confirmed by the 111 close buys at the next close 112 (the view has no open); the 5 % stop 106.4 rests on the real bar - filled at 106.4 when bar 3's real low 105 reaches it though the close 114 is up, at the open 104 when the bar opens through it",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ib["rects"]] == [(2, 3, 112, 106.4, "stop")] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ig["rects"]] == [(2, 3, 112, 104, "stop")], str(r_ib["rects"]) + str(r_ig["rects"]))
    it = ib[:2] + [{"o": 112, "h": 130, "l": 111, "c": 112}, {"o": 113, "h": 114, "l": 112.5, "c": 113}, {"o": 114, "h": 131, "l": 113.5, "c": 115}, {"o": 116, "h": 117, "l": 110, "c": 116}]
    r_it = family("swturncltrailpct", [10, 5], it)
    chk("the trail follows the REAL high in the closes view, as IBKR's does, from the fill on: the entry candle's 130 came before its close fill (the trail starts at 112 x 0.95 = 106.4); bar 4 runs to 131 - the trail stands at 124.45 for bar 5, which opens at 116 through it: filled at its open",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_it["rects"]] == [(2, 5, 112, 116, "stop")] and abs(r_it["cols"]["stop"][3] - 106.4) < 1e-9 and abs(r_it["cols"]["stop"][5] - 124.45) < 1e-9, str(r_it["rects"]) + str(r_it["cols"]["stop"]))
    iy = ib[:2] + [{"o": 120, "h": 121, "l": 119, "c": 121}, {"o": 120, "h": 120.5, "l": 104, "c": 108}]
    r_iy = family("swturnclfixedpct", [10, 5], iy)
    chk("a stop that triggers during the day comes before anything decided at that day's close: in at the 121 close; bar 3 dips to 104 (the stop 114.95) and its close 108 confirms the down-turn - out at the stop, not at the close",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_iy["rects"]] == [(2, 3, 121, 114.95, "stop")], str(r_iy["rects"]))
    co2 = [{"c": v} for v in [100, 111, 112, 104.5, 105]]   # the high 112 needs 100.8 to confirm, so the 104.5 close breaks only the stop
    chk("a series with no real bars (a group average) keeps its closes-only stop: in at the 112 close, the 5 % stop 106.4; out at the close that broke it, 104.5",
        [(x["a"], x["b"], x["p0"], x["p1"], x["why"]) for x in family("swturnfixedpct", [10, 5], co2)["rects"]][:1] == [(2, 3, 112, 104.5, "stop")], str(family("swturnfixedpct", [10, 5], co2)["rects"]))
    # loss, loss, win, win, loss, win. With sit: the first loss is real; the second trade is WATCHED (a loss - still watching); the third is watched and would have paid - back in; the fourth is real
    # (a win); the fifth real (a loss); the sixth watched. Real = 1st, 4th, 5th; watched = 2nd, 3rd, 6th; nothing about the trades themselves changes
    def zz_(lengths, down=1.5, thr=0.10, step=0.01):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        return [{"c": v} for v in px]
    st_ = zz_([1.5, 1.5, 4, 4, 1.5, 4])
    r_s0 = family("swturn", [10], st_); r_s1 = family("swturnsit", [10], st_)
    key_ = lambda x: (x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"])
    chk("sit out after a loss: of the plain reader's six trades (loss, loss, win, win, loss, win) the 1st, 4th and 5th are real and the 2nd, 3rd and 6th only watched - the same trades, split; the watched ones are flagged and leave the rects",
        [x["pct"] > 0 for x in r_s0["rects"]] == [False, False, True, True, False, True] and [key_(x) for x in r_s1["rects"]] == [key_(r_s0["rects"][j]) for j in (0, 3, 4)]
        and [key_(x) for x in r_s1["ghosts"]] == [key_(r_s0["rects"][j]) for j in (1, 2, 5)] and all(x.get("watched") for x in r_s1["ghosts"]) and r_s1["meta"]["sitWatched"] == 3 and r_s0["ghosts"] == [] and "sit" not in r_s0["meta"],
        str([key_(x) for x in r_s1["rects"]]) + str([key_(x) for x in r_s1["ghosts"]]))
    chk("sit out after a loss: no position is held across a watched trade and the real ones keep theirs; a watched trade's two marks are hollow and say so, the real ones' are solid",
        all(r_s1["cols"]["sig"][t2] == 0 for g_ in r_s1["ghosts"] for t2 in range(g_["a"], g_["b"])) and all(r_s1["cols"]["sig"][t2] == 1 for x in r_s1["rects"] for t2 in range(x["a"], x["b"]))
        and sum(1 for m_ in r_s1["marks"] if m_.get("hollow")) == 6 and sum(1 for m_ in r_s1["marks"] if not m_.get("hollow")) == 6 and all("watched" in m_["note"] for m_ in r_s1["marks"] if m_.get("hollow")),
        str(r_s1["marks"]))
    chk("sit out: the rule itself - a break-even counts as a loss, a watched winner puts the NEXT trade back, an unknown result keeps it watching",
        sit_out([-1, -2, 3, 4, -1, 2, -1, -1, 5, 1]) == [True, False, False, True, True, False, True, False, False, True] and sit_out([0, 5, 5]) == [True, False, True] and sit_out([-1, None, 2, 2]) == [True, False, False, True]
        and parse("swturnwigtrailwigrealbsit")["sit"] is True and not in_family("swingssit"), str(sit_out([-1, -2, 3, 4, -1, 2, -1, -1, 5, 1])))
    sj_ = [{"c": x["c"] * (1.015 if i % 5 == 0 else 0.985 if i % 5 == 2 else 1.0)} for i, x in enumerate(st_)]   # the same zigzag made jagged: stops get hit, re-entries happen, both sides lose sometimes
    sb_ = family("swturnbothtrailpctresit", [10, 4], sj_); sb0 = family("swturnbothtrailpctre", [10, 4], sj_)
    chk("sit out over a stop, re-entries and both sides: real + watched together are exactly the plain reader's trades, in order; the flags follow the rule from the results",
        len(sb_["ghosts"]) >= 3 and len(sb_["rects"]) >= 3 and any(x.get("re") for x in sb_["ghosts"] + sb_["rects"]) and any(x["side"] == "short" for x in sb_["ghosts"] + sb_["rects"])
        and sorted([key_(x) for x in sb_["rects"]] + [key_(x) for x in sb_["ghosts"]]) == sorted(key_(x) for x in sb0["rects"])
        and [not x.get("watched") for x in sorted(sb_["rects"] + sb_["ghosts"], key=lambda x: (x["a"], x["b"]))][:len(sb0["rects"]) - 1] == sit_out([x["pct"] for x in sb0["rects"]])[:len(sb0["rects"]) - 1],
        str(len(sb_["rects"])) + "+" + str(len(sb_["ghosts"])) + " vs " + str(len(sb0["rects"])))
    # (the leg was 15 %). The memo = [0.15]; the next low is confirmed -> a buy rests at low x 1.15; leg 2 tops at +12 % - never reached, the turn is not bought (hollow), the leg joins the memo
    # (average 13.5 %); the next low -> level low x 1.135; leg 3 runs 40 % - filled AT the level (why memo), the down-turn sells 10 % under the 40 % top: a WIN, the memo closes; leg 4 is
    # bought as a plain turn again and loses, and a fresh memo opens
    def mz_(lengths, down=1.5, thr=0.10, step=0.01):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        return [{"c": v} for v in px]
    mt_ = mz_([1.5, 1.2, 4, 1.5])
    r_m = family("swturnmemo", [10], mt_); r_m0 = family("swturn", [10], mt_)
    mk_ = [(x["a"], x["why"], x.get("memo")) for x in r_m["rects"]]; lows_ = [v for v in sorted(r_m0["marks"], key=lambda m: m["t"]) if v["dir"] == "up"]
    lo3 = mz_([1.5, 1.2])[-1]["c"]                                 # the low that starts leg 3 (the tape's value after two full swings)
    hol_ = [(m["t"], m["lvl"]) for m in sorted(r_m["marks"], key=lambda m: m["t"]) if m.get("hollow")]
    cl_m = [b["c"] for b in mt_]; a3 = r_m["rects"][1]["a"]
    chk("the memo after a loss: the plain reader takes all four turns; with the memo trade 1 loses; the turn of leg 2 is not bought (hollow, waiting at low x 1.15 - never reached, leg 2 tops at +12 %); the turn of leg 3 is not bought either (hollow, waiting at low x 1.135 - the average of the 15 % lost leg and the 12 % watched one) and leg 3 is entered when a close goes through that level (why memo; a closes-only series fills at the close); after that win leg 4 is a plain turn again",
        len(r_m0["rects"]) == 4 and len(r_m["rects"]) == 3 and [x.get("memo") for x in r_m["rects"]] == [None, True, None] and [x["pct"] > 0 for x in r_m["rects"]] == [False, True, False]
        and len(hol_) == 2 and abs(hol_[0][1] - mz_([1.5])[-1]["c"] * 1.15) < 1e-6 and abs(hol_[1][1] - lo3 * 1.135) < 1e-6 and hol_[1][0] == lows_[2]["t"] - 1
        and cl_m[a3 - 1] >= lo3 * 1.135 > cl_m[a3 - 2] and abs(r_m["rects"][1]["p0"] - cl_m[a3]) < 1e-9 and r_m["meta"]["memoWaited"] == 2 and r_m["meta"]["memoEntries"] == 1,
        str(mk_) + " " + str([(t_, R(l_)) for t_, l_ in hol_]) + " p0=%.4f level %.4f" % (r_m["rects"][1]["p0"], lo3 * 1.135))
    # close comes through a memo ENTRY on that leg - won or lost. Legs 1.9 (plain, lost -> memo), 1.7 (watched, lost -> joins: level low x 1.18), 2.6 (the level is reached, the entry LOSES
    # late, but a plain turn would have paid -> the memo CLOSES), 1.5 (a plain turn again, lost -> memo), 4 (a memo entry, wins)
    mt2 = mz_([1.9, 1.7, 2.6, 1.5, 4]); r_m2 = family("swturnmemo", [10], mt2); r_m20 = family("swturn", [10], mt2)
    hol2 = [(m["t"], m["lvl"]) for m in sorted(r_m2["marks"], key=lambda m: m["t"]) if m.get("hollow")]
    chk("the memo holds losing legs only, and a late-entry loss is not evidence: the memo entry on the 2.6 leg loses, but that leg would have paid a plain turn, so the memo closes and the next turn is bought plain (and loses, and the memo reopens); the level after two losing legs of 19 % and 17 % is low x 1.18",
        [(x.get("memo"), x["pct"] > 0) for x in r_m2["rects"]] == [(None, False), (True, False), (None, False), (True, True)] and len(r_m20["rects"]) == 5
        and abs(hol2[1][1] - mz_([1.9, 1.7])[-1]["c"] * 1.18) < 1e-6 and r_m2["meta"]["memoEntries"] == 2,
        str([(x["a"], x["why"], x.get("memo"), round(x["pct"], 2)) for x in r_m2["rects"]]) + " " + str([(t_, R(l_)) for t_, l_ in hol2]))
    # THE ALPHA'S ORDERS FILLED BAR BY BAR ARE THE BACKTEST (the Books foundation, 2026-09-24; one engine, 2026-09-30): a 360-bar constructed tape with gaps and real ranges; from bar 40 on, the orders placed at each close and filled against the next bar by the engine's fill rule must give the family's boxes exactly
    import random as _rnd
    rg_ = _rnd.Random(7); px_ = 100.0; ot_ = []
    for i_ in range(360):
        drift = 0.012 * math.sin(i_ / 9.0)
        o_ = px_ * (1 + rg_.gauss(0, 0.006)); c_ = o_ * (1 + drift + rg_.gauss(0, 0.012))
        h_ = max(o_, c_) * (1 + abs(rg_.gauss(0, 0.006))); l_ = min(o_, c_) * (1 - abs(rg_.gauss(0, 0.006)))
        ot_.append({"o": o_, "h": h_, "l": l_, "c": c_}); px_ = c_
    def replay_(name_, ps_):
        held_ = None; trades_ = []; open_ = None
        for i_ in range(40, len(ot_) - 1):
            ords_ = orders_after(name_, ps_, ot_[:i_ + 1])
            fills_, held_ = fill_orders(ords_, ot_[i_ + 1], held_)
            for side_, p_, why_ in fills_:
                if side_ == "BUY":
                    open_ = (i_ + 1, p_)
                else:
                    trades_.append((open_[0], i_ + 1, R(open_[1]), R(p_))); open_ = None
        return trades_, open_
    for name_, ps_ in (("swturnwigtrailwigre", [2, 0.5]), ("swturnwig", [2]), ("swturnfixedpctre", [2, 1.5]), ("swturnwigtrailwig", [2, 1])):
        fam_ = family(name_, ps_, ot_)
        want_ = [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in fam_["rects"] if x["why"] != "open" and x["a"] > 40]
        got_, open_ = replay_(name_, ps_)
        wopen_ = [(x["a"], R(x["p0"])) for x in fam_["rects"] if x["why"] == "open"]
        chk("the alpha's orders, filled bar by bar by the engine's rule, reproduce the family's boxes exactly: " + name_ + " (" + str(len(want_)) + " trades on the constructed tape)",
            got_ == want_ and (open_ is None or [(open_[0], R(open_[1]))] == wopen_) and len(want_) >= 5,
            "first difference: " + str(next(((a_, b_) for a_, b_ in zip(got_, want_) if a_ != b_), None)) + " got %d vs want %d" % (len(got_), len(want_)) + " open " + str(open_) + " vs " + str(wopen_))
    # CASE 2 IN ORDERS under the law (the exit-at-open tape: 10 %, 0.5 % fixed, re-enter): the low of bar 1 confirms at bar 2 -> in at bar 3's open 98; bar 4 opens at 97 through the 97.51 stop - out at the open, a loss, the re-entry level 98 - and bar 4's close confirms the high (the leg turns): the level is cancelled; at bar 4's close NOTHING rests; bar 5 confirms the low 89 -> a market-on-open with the fixed child and the swing's exit; bar 6 buys at 105
    xo2 = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    o4 = orders_after("swturnfixedpctre", [10, 0.5], xo2[:5]); o5 = orders_after("swturnfixedpctre", [10, 0.5], xo2[:6])
    held_ = None; seq_ = []
    for i_ in range(1, len(xo2) - 1):
        f_, held_ = fill_orders(orders_after("swturnfixedpctre", [10, 0.5], xo2[:i_ + 1]), xo2[i_ + 1], held_)
        seq_ += [(i_ + 1, sd_, R(p_), w_) for sd_, p_, w_ in f_]
    chk("case 2 as orders under the law: at bar 4's close nothing rests (the loss's re-entry level cancelled by the leg turning that close); at bar 5's close one market-on-open with the fixed child and the swing's exit at 90.9; the tape's fills: in 98 (bar 3), out 97 at bar 4's open, in 105 at bar 6",
        o4 == [] and [(od["side"], od["type"], od["why"], [c_["why"] for c_ in od.get("children") or []]) for od in o5] == [("BUY", "MOO", "turn", ["fixed", "turn-exit"])] and abs(o5[0]["children"][1]["level"] - 90.9) < 1e-9
        and seq_ == [(3, "BUY", 98, "turn"), (4, "SELL", 97, "fixed"), (6, "BUY", 105, "turn")] and held_ is not None,
        str(o4) + " " + str(o5) + " " + str(seq_))
    # THE MEMO LEVEL RESTS FROM THE RUNNING LOW, LIKE THE TURN'S OWN CONFIRMATION (PLTR 2026-08-04; under the law it is a TRIGGER: reached on a candle, the entry is the next open). Real bars, a 10 % turn.
    # Bar 3 confirms the low 85 -> in at bar 4's open 96; bar 5 confirms the high 96 (level 86.4, opened through at 86): out at 86, a loss; the leg 85 -> 96 lost a plain turn too -> memo [12.9 %]; bar 7 makes the low 78:
    # the memo level for bar 8 is 78 x 1.129 = 88.09 and bar 8 runs to 99 through it (the plain turn at 85.8 is not bought under the memo: hollow) -> the memo entry is bar 9's open 90; bar 9 confirms the high 99 (level 89.1):
    # out at 89.1 - the trade lost, but the LEG (86 -> 89.1 level to level) paid: the memo CLOSES; bar 12's up-turn is bought plain at bar 13's open 80
    fb_ = lambda v: {"o": v, "h": v, "l": v, "c": v}
    ms_ = [fb_(100), fb_(90), fb_(85), fb_(94), fb_(96), fb_(86), fb_(80), fb_(78), {"o": 86, "h": 99, "l": 84, "c": 86}, {"o": 90, "h": 91, "l": 84, "c": 85}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms = family("swturnmemo", [10], ms_)
    got_ms = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms["rects"]]
    chk("the memo level is a trigger from the running low: reached on bar 8 (h 99 over 88.09), the memo entry is bar 9's open 90, out at the high's level 89.1 - the trade lost, the leg paid, the memo closes and bar 12's turn is bought plain at bar 13's open",
        got_ms == [(4, 5, 96, 86, "signal", None), (9, 9, 90, 89.1, "signal", True), (13, 13, 80, 80, "open", None)] and abs(r_ms["cols"]["wait"][8] - 78 * 96 / 85) < 1e-6 and r_ms["cols"]["wait"][9] is None and r_ms["meta"]["memoWaited"] == 0, str(got_ms) + " wait8=" + str(r_ms["cols"]["wait"][8]))
    # A LOSING MEMO LEG JOINS THE MEMO: bar 9 confirms the low 78 (the plain turn refused under the memo: hollow) with the running high 87 - the memo level 88.09 is not reached; bar 10 opens at 90 through it and does not turn the swing (low 89.5)
    # -> the memo entry is bar 11's open 91 with the swing's exit at 91 x 0.9 = 81.9 (the running high 91 as of bar 10's close); bar 11 falls to 78.3 - out at 81.9, and that leg (78 -> 91) lost a plain turn (in 86, out 81.9): it JOINS the memo
    # (average of 12.9 % and 16.7 %); the low 70 of bar 13 confirms at bar 14 (plain 77.5 refused: hollow; the memo waits at 70 x 1.148 = 80.36); bar 15 tops at 80 - not reached
    ms2 = ms_[:8] + [{"o": 80, "h": 82, "l": 79, "c": 81}, {"o": 86, "h": 87, "l": 85, "c": 86}, {"o": 90, "h": 91, "l": 89.5, "c": 90.5}, {"o": 91, "h": 92, "l": 78.3, "c": 78.4}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms2 = family("swturnmemo", [10], ms2)
    got_ms2 = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms2["rects"]]
    avg2 = ((96 / 85 - 1) + (91 / 78 - 1)) / 2
    chk("a memo entry whose leg lost a plain turn too keeps the memo on and the leg joins it: in at bar 11's open 91 (the level 88.09 reached on bar 10), out at the swing's exit 81.9 on bar 11; the next turn waits at the new low plus the average of the two lost legs",
        got_ms2 == [(4, 5, 96, 86, "signal", None), (11, 11, 91, 81.9, "signal", True)] and abs(r_ms2["cols"]["wait"][10] - 78 * 96 / 85) < 1e-6 and abs(r_ms2["cols"]["wait"][15] - 70 * (1 + avg2)) < 1e-6 and r_ms2["meta"]["memoWaited"] == 2,
        str(got_ms2) + " wait10=" + str(r_ms2["cols"]["wait"][10]) + " wait15=" + str(r_ms2["cols"]["wait"][15]) + " waited=" + str(r_ms2["meta"]["memoWaited"]))
    wcol = r_m["cols"].get("wait") or []
    chk("the memo level is served as the resting-entry column while the memo waits, and gone while a position is held", any(v is not None for v in wcol) and all(v is None for v in wcol[r_m["rects"][1]["a"] + 1:r_m["rects"][1]["b"]]) and wcol[r_m["rects"][0]["b"]] is None, str([R(v) if v is not None else None for v in wcol]))
    chk("the memo parses on the turn reader only; the plain reader's trades are untouched by the option's existence", parse("swturnwigtrailwigrememo")["memo"] is True and not in_family("swbreakmemo") and not in_family("swingsmemo")
        and [(x["a"], x["b"]) for x in r_m0["rects"]] == [(x["a"], x["b"]) for x in family("swturn", [10], mt_)["rects"]])
    rc_ = rt_[:4] + [{"o": 108, "h": 108.5, "l": 105, "c": 106}, {"o": 107, "h": 120, "l": 106, "c": 119}]
    r_rc = family("swturnfixedpctre", [10, 0.5], rc_)
    chk("re-entry cancelled by a turn: stopped at bar 3's open 112 (a loss: the level is the buy price 121); the level is on the book through bar 4 (the wait column shows it; the high 108.5 does not reach it) and bar 4's down-turn (105 <= 108.9) cancels it at the close - no re-entry; bar 5's up-turn is pending for the next candle",
        [(x["a"], x["b"], R(x["p0"]), x["why"]) for x in r_rc["rects"]] == [(2, 3, 121, "stop")] and [R(v) if v is not None else None for v in r_rc["cols"]["wait"]] == [None, None, None, None, 121, None] and r_rc["meta"]["reentries"] == 0, str(r_rc["rects"]) + str(r_rc["cols"].get("wait")))
    # THE RE-ENTRY LEVEL DIES WITH THE SAME CANDLE'S DOWN-TURN (10 % turn, a 0.5 % fixed stop, re-enter): in at bar 3's open 98 (the low 90 confirmed at bar 2); bar 4 (o 100, l 88) reaches the stop 97.51 - out at the level, a loss, the level would be 98 -
    # but bar 4's close confirms the high 99.5 (89.55 reached): the leg turns, the level is cancelled at that close; bar 5 (85) takes nothing
    ro_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 100, "h": 101, "l": 88, "c": 89}, {"h": 85, "l": 85, "c": 85}]
    r_ro = family("swturnfixedpctre", [10, 0.5], ro_)
    chk("a stop-out on the candle that also confirms the down-turn: out at the stop 97.51 (reached before the turn's 89.55 on the way down), the re-entry level cancelled by the turn at that close - no re-entry, the wait column empty",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_ro["rects"]] == [(3, 4, 98, 97.51, "stop", None)] and r_ro["meta"]["reentries"] == 0 and all(v is None for v in (r_ro["cols"].get("wait") or [None])), str(r_ro["rects"]) + str(r_ro["cols"].get("wait")))
    # AN EXIT AT THE OPEN AND THE TURN'S ENTRY (AAPL 2018-10-24's shape under the law): in at bar 3's open 98; bar 4 opens at 97 through the 97.51 stop - out at the open, a loss - and its close confirms the high 99.5: the re-entry level is cancelled;
    # bar 5's high 101 confirms the low 89 (97.9): the turn's entry is bar 6's open 105 - the same for the reader without re-entry
    xo_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    r_xo = family("swturnfixedpctre", [10, 0.5], xo_); r_xo0 = family("swturnfixedpct", [10, 0.5], xo_)
    chk("an exit at the open, the level cancelled by the turn at that close, the next turn's entry the candle after its confirmation: both readers read [(3, 4, 98, 97), (6, 6, 105, 105)]",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x.get("re")) for x in r_xo["rects"]] == [(3, 4, 98, 97, None), (6, 6, 105, 105, None)] and [(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]] == [(3, 4, 98), (6, 6, 105)],
        str([(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_xo["rects"]]) + " | plain " + str([(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]]))
    # THE BREAK ORDER UNDER THE LAW (after a loss, enter only on a break; 10 %, no stop): in at bar 3's open 95 (the low 90 confirmed at bar 2), out at 89 on bar 4 (the high 99.5's level 89.55 opened through) - a loss: the break order
    # rests at the last confirmed high 99.5 (confirmed by the same candle's low) from bar 5. Bar 6 confirms the low 89 at 97.9 - refused (under 99.5), its high 99 short of the level. Bar 7 opens at 101 through 99.5 - the break is
    # reached - but the same candle falls to 88 and confirms the high 99 (level 89.1): the leg turns at that close, so no order goes in for the next open (THE LEG RULE); the break order stays, now at 99. On the second tape the refused
    # turn's own candle (bar 6: o 96, h 100.5, c 100) reaches 99.5 with the leg still up: the break entry is bar 7's open 104
    bo_ = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92, 99]] + [{"o": 101, "h": 102, "l": 88, "c": 88.5}, {"h": 86, "l": 86, "c": 86}]
    r_bo = family("swturnalb", [10], bo_)
    bo2 = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92]] + [{"o": 96, "h": 100.5, "l": 95, "c": 100}, {"h": 104, "l": 104, "c": 104}]
    r_bo2 = family("swturnalb", [10], bo2)
    chk("the break reached on a candle that turns the swing at its close places nothing (the leg rule), the order stays at the new high; a refused turn whose own candle reaches the break level with the leg up enters at the next open",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo["rects"]] == [(3, 4, 95, 89, "signal", None)] and r_bo["meta"]["albBreaks"] == 0 and [R(v) if v is not None else None for v in r_bo["cols"]["wait"]][5:] == [99.5, 99.5, 99.5, 99]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo2["rects"]] == [(3, 4, 95, 89, "signal", None), (7, 7, 104, 104, "open", True)] and r_bo2["meta"]["albSkipped"] == 1 and r_bo2["meta"]["albBreaks"] == 1,
        str(r_bo["rects"]) + str(r_bo["cols"].get("wait")) + " | " + str(r_bo2["rects"]))
    # (low 112 <= 112.5): the level lived through bar 7 (the wait column shows it) and is cancelled at that close; bar 8 reaches 123 > 122 and does NOT re-enter
    rl_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 120, "c": 121}, {"o": 119, "h": 119.5, "l": 112, "c": 112.5}, {"o": 118, "h": 123, "l": 117, "c": 122}]
    r_rl = family("swbreakfixedpctre", [10, 0.5], rl_)
    chk("the leg rule on the re-entry: stopped on bar 6 (the entry candle), the high confirmed on bar 7 - the level lives through bar 7 and is cancelled from bar 8; bar 8 comes back through the level (122, the buy price) and does not re-enter",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_rl["rects"]] == [(6, 6, 122, 121.39, "stop")] and abs(r_rl["cols"]["wait"][7] - 122) < 1e-9 and r_rl["cols"]["wait"][8] is None and r_rl["meta"]["reentries"] == 0 and r_rl["cols"]["sig"][8] == 0, str(r_rl["rects"]) + str(r_rl["cols"].get("wait")))
    # is the buy price 122 and the re-entry's stop may not sit below it (2026-09-21); bar 7 opens 116 and runs to 140 through 122 with the leg up - the re-entry is bar 8's open 131, its stop 124.45 (5 % under 131, above the floor), the running high 140
    # (its confirmation level 126); bar 8 (low 125) reaches 126 first - the position leaves THERE, why "turn"
    rx_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 116, "h": 140, "l": 115.5, "c": 138}, {"o": 131, "h": 132, "l": 125, "c": 125.5}]
    r_rx = family("swbreakfixedpctre", [10, 5], rx_); r_rx0 = family("swbreakfixedpct", [10, 5], rx_)
    chk("the re-entered position leaves with its swing: re-entered at bar 8's open 131 (the level 122 reached on bar 7), out at the high's confirmation level 126 on bar 8 (why turn) - above the stop 124.45; the plain reader has only the first trade",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_rx["rects"]] == [(6, 6, 122, 115.9, "stop", None), (8, 8, 131, 126, "turn", True)] and r_rx["meta"]["reentries"] == 1 and abs(r_rx["cols"]["stop"][8] - 124.45) < 1e-9
        and [(x["a"], x["b"], x["why"]) for x in r_rx0["rects"]] == [(6, 6, "stop")], str(r_rx["rects"]) + str(r_rx["cols"]["stop"]) + str(r_rx0["rects"]))
    # flat reader has an entry pending for the next candle; the old machine, still +1, sat it out. With no stop the reader is long from bar 6 throughout (the last confirmed low 108 is never touched): one rect, one mark
    ev_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 115, "h": 116, "l": 112, "c": 113}, {"o": 114, "h": 118, "l": 113, "c": 117}, {"o": 120, "h": 127, "l": 119, "c": 126}]
    te_ = []; r_ev = family("swbreakfixedpct", [10, 5], ev_, tail=te_); r_ev0 = family("swbreak", [10], ev_)
    chk("the break is an event: stopped out on bar 6, the reader's next entry is the break of the newly confirmed high 125 on bar 9 - pending at the tape's end; without a stop one position from bar 6, one mark",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ev["rects"]] == [(6, 6, 122, 115.9, "stop")] and te_[0]["in_next_open"] == "entry" and r_ev["cols"]["stop"][9] is None
        and [(x["a"], x["b"], x["why"]) for x in r_ev0["rects"]] == [(6, 9, "open")] and [(m["t"], m["dir"]) for m in r_ev0["marks"]] == [(6, "up")], str(r_ev["rects"]) + str(te_[0].get("in_next_open")) + str(r_ev0["rects"]) + str(r_ev0["marks"]))
    # 88), the bar-6 down-turn cancels it, the bar-7 up-turn buys at bar 8's open 99. With the rule: no re-entry, the break order rests at the last confirmed high - 100 during bar 6, 99.5 from bar 7 (the high 99.5 confirmed at bar 6); the bar-7 turn (96.8 under 99.5) is
    # refused; bar 9 (102) reaches 99.5 with the leg up: in at bar 10's open 106, a break entry. With no stop the same (the bar-6 exit at 88 through 89.55 is the loss)
    al_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 99.5, 96, 92, 88, 97, 99, 102, 106]]
    r_al = family("swturnfixedpctrealb", [10, 2], al_); r_al0 = family("swturnfixedpctre", [10, 2], al_); r_an = family("swturnalb", [10], al_); r_an0 = family("swturn", [10], al_)
    chk("after a loss, enter only on a break: the plain reader buys the bar-7 turn at bar 8's open 99; with the rule the losing stop-out rests no re-entry, the break order rests at 100 then 99.5, the bar-7 turn is refused (hollow, stem to 99.5) and bar 9's reach of 99.5 enters at bar 10's open 106 as a break; with no stop the same",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_al0["rects"]] == [(4, 5, 96, 92, "stop"), (8, 10, 99, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_al["rects"]] == [(4, 5, 96, 92, "stop", None), (10, 10, 106, 106, "open", True)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_al["marks"] if m.get("hollow")] == [(7, "skipped: after a loss, waiting for a break", 99.5)]
        and [R(v) if v is not None else None for v in r_al["cols"]["wait"]] == [None, None, None, None, None, None, 100, 99.5, 99.5, 99.5, None] and r_al["meta"]["albSkipped"] == 1 and r_al["meta"]["albBreaks"] == 1
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_an0["rects"]] == [(4, 6, 96, 88, "signal"), (8, 10, 99, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_an["rects"]] == [(4, 6, 96, 88, "signal", None), (10, 10, 106, 106, "open", True)] and "stop" not in r_an["cols"]
        and parse("swbreakwigtrailwigresmesmralb")["alb"] is True and not in_family("swingsalb"),
        str(r_al0["rects"]) + str(r_al["rects"]) + str(r_al["cols"].get("wait")) + str(r_an["rects"]) + str(r_an0["rects"]))
    # confirmed on bar 6 (97 <= 97.97); from bar 7 the order rests at the running low x 1.03: 99.91 on bar 7 (not reached), 98.88 on bar 8 - bar 8 (99.5) reaches it: the entry is bar 9's open 104
    se_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 101, 97, 96, 99.5, 104, 108]]
    r_se = family("swturnsme", [10, 3], se_); r_se0 = family("swturn", [10], se_)
    chk("the small swing times the entry: the plain reader buys the big turn at bar 5's open 101; with the rule the event waits (hollow), no order rests while the small swing runs up (bars 5-6), the order rests at 99.91 then 98.88 once it runs down, bar 8 reaches it and the entry is bar 9's open 104",
        [(x["a"], R(x["p0"])) for x in r_se0["rects"]] == [(5, 101)] and [(x["a"], R(x["p0"])) for x in r_se["rects"]] == [(9, 104)] and [(m["t"], m["note"]) for m in r_se["marks"] if m.get("hollow")] == [(4, "waiting for the small turn")]
        and r_se["cols"]["wait"][5] is None and r_se["cols"]["wait"][6] is None and abs(r_se["cols"]["wait"][7] - 97 * 1.03) < 1e-9 and abs(r_se["cols"]["wait"][8] - 96 * 1.03) < 1e-9
        and r_se["meta"]["small"] == 3.0 and r_se["meta"]["smallWaited"] == 1 and r_se["meta"]["smallArmed"] == 1,
        str(r_se0["rects"]) + str(r_se["rects"]) + str(r_se["cols"].get("wait")) + str([(m["t"], m.get("note")) for m in r_se["marks"]]))
    # THE SMALL SWING GUARDS THE RE-ENTRY (big 10 %, small 5 %, a 2 % fixed stop): in at bar 5's open 100 (the low 90 confirmed at bar 4), the stop 98; bar 6 runs to 105, bar 7 (99.5) confirms the small high 105 (99.75 reached) - the small leg is DOWN;
    # bar 8 (97.9) is through the stop: out at the open, a loss, the level is the buy price 100; bar 10 (h 100.2) reaches it with the small low 97.9 unconfirmed (it needs 102.8): the plain re-enter buys at bar 11's open 103, the guarded one does not; smr without re-enter is not a name
    sr_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 100, 105, 99.5, 97.9, 99]] + [{"o": 99.5, "h": 100.2, "l": 99, "c": 100}, {"h": 103, "l": 103, "c": 103}]
    r_sr = family("swturnfixedpctresmr", [10, 2, 5], sr_); r_sr0 = family("swturnfixedpctre", [10, 2], sr_)
    chk("the small swing guards the re-entry: the level reached on bar 10 with the small swing still down (its low unconfirmed) - the plain re-enter buys at bar 11's open 103, the guarded one takes nothing; smr without re-enter is not a name",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sr0["rects"]] == [(5, 8, 100, 97.9, "stop", None), (11, 11, 103, 103, "open", True)]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_sr["rects"]] == [(5, 8, 100, 97.9, "stop")] and r_sr["meta"]["small"] == 5.0 and r_sr["meta"]["reentries"] == 0
        and parse("swturnwigtrailwigresmesmr")["sme"] is True and parse("swturnwigtrailwigresmesmr")["smr"] is True and not in_family("swturnsmr") and not in_family("swingssme") and in_family("swbreakwigsme"),
        str(r_sr0["rects"]) + str(r_sr["rects"]))
    vb_ = [{"o": c, "h": h, "l": c, "c": c} for c, h in zip([100, 105, 106, 104, 105, 94], [100, 105, 120, 104, 105, 94])]
    r_vw = _sw.chip("swings", [10], vb_); r_vc = _sw.chip("swingscl", [10], vb_)
    long_ = [{"o": 100 + (i % 7), "h": 103 + (i % 7), "l": 98 + (i % 7), "c": 100 + (i % 7)} for i in range(80)]
    chk("the swings follow the view: on the wicks the spike to 120 makes a high (low 100 confirmed on bar 2, high 120 on bar 3); on closes the spike is not there - one pivot, the 106 close, confirmed on bar 5; the unit is measured from the real ranges in both (the same threshold)",
        [(m["t"], m["v"], m["dir"]) for m in r_vw["marks"]] == [(2, 100, "up"), (3, 120, "down")] and [(m["t"], m["v"], m["dir"]) for m in r_vc["marks"]] == [(5, 106, "down")] and r_vc["meta"].get("closes") is True and "closes" not in r_vw["meta"]
        and _sw.chip("swingsclwig", [2], long_)["meta"]["thrLast"] == _sw.chip("swingswig", [2], long_)["meta"]["thrLast"] and parse("swturnbothclwigtrailwigre")["basis"] == "cl" and parse("swturnbothclwigtrailwigre")["side"] == "both",
        str(r_vw["marks"]) + str(r_vc["marks"]))
    # where the last confirmed low 150 is touched at once - a zero trade. With the gate the bar-11 break is refused (leg 13.1 % against waves 13.0 %, under the 1.5 x margin), a buy is armed at 99 x 1.195 = 118.305, bar 12 reaches it: in at bar 13's open 140, out at 150 on bar 18; the bar-19 break is refused against the long leg's 71.7 %
    rq_ = [{"h": v, "l": v, "c": v} for v in [100, 115, 100, 114, 100, 113, 100.5, 112, 99, 105, 111, 118, 126, 140, 155, 170, 150, 171, 150, 172, 150, 160]]
    r_q = family("swbreakrng", [10, 1.5, 4], rq_); r_q0 = family("swbreak", [10], rq_)
    chk("skip ranges: the plain reader buys the break of 112 at bar 12's open and the break of 171 at bar 20's open (a zero trade at the touched low); with the gate the bar-11 break is refused, the armed buy at 118.305 is reached on bar 12 and enters at bar 13's open 140, out at 150 on bar 18; the bar-19 break is refused",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q0["rects"]] == [(12, 18, 126, 150), (20, 20, 150, 150)] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q["rects"]] == [(13, 18, 140, 150)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_q["marks"] if m.get("hollow")] == [(11, "skipped: leg 13.1%, waves 13.0%", R(99 * 1.195)), (19, "skipped: leg 14.0%, waves 71.7%", R(150 * (1 + 1.5 * 71 / 99)))]
        and abs(r_q["cols"]["wait"][12] - 99 * 1.195) < 1e-9 and r_q["meta"]["rng"] == [1.5, 4] and r_q["meta"]["rngSkipped"] == 2 and r_q["meta"]["rngArmed"] == 1
        and parse("swturnwigtrailwigrebbrng")["rng"] is True and not in_family("swingsrng"),
        str(r_q0["rects"]) + str(r_q["rects"]) + str([(m["t"], m["note"], m.get("lvl")) for m in r_q["marks"] if m.get("hollow")]) + str(r_q["meta"]))
    tt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 104, 115, 103, 114, 106, 117]]
    r_tt = family("swturntrend", [10], tt); r_tt0 = family("swturn", [10], tt); r_ts = family("swturnshorttrend", [10], tt)
    chk("the higher-turn gate: the first low (no last low) and the lower lows 104 and 103 are refused, hollow with a stem to the last low; only the higher low 108 enters (its turn on bar 4, the entry bar 5's open); the plain reader enters after all four; the short mirror refuses the first high and takes the lower highs 119 and 115 (entries at bars 6 and 8)",
        [x["a"] for x in r_tt["rects"]] == [5] and [x["a"] for x in r_tt0["rects"]] == [2, 5, 7, 9] and r_tt["meta"]["trendSkipped"] == 3
        and [(m["t"], m["note"], m.get("lvl")) for m in r_tt["marks"] if m.get("hollow")] == [(1, "skipped: no last low", 100), (6, "skipped: low not above the last low", 108), (8, "skipped: low not above the last low", 104)]
        and [x["a"] for x in r_ts["rects"]] == [6, 8] and r_ts["meta"]["trendSkipped"] == 1 and [(m["t"], m["note"]) for m in r_ts["marks"] if m.get("hollow")] == [(3, "skipped: no last high")]
        and parse("swturnwigtrailwigretrendlateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "wig", "re": True, "bb": False, "late": "lateday", "trend": True, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and not in_family("swbreaktrend") and not in_family("swturntrendleg"),
        str(r_tt["rects"]) + str(r_tt0["rects"]) + str([m for m in r_tt["marks"] if m.get("hollow")]) + str(r_ts["rects"]) + str([m for m in r_ts["marks"] if m.get("hollow")]))
    # the 10 % tape of the gates' rigs: turns at bars 1 (up), 3 (down), 4 (up), 5 (down), 6 (up)
    lt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 125]]
    # session index bars 6-9 sit in sessions 5, 5, 5, 6 so the same confirmation is one session late
    lt2 = [{"h": v, "l": v, "c": v, "di": di} for v, di in zip([100, 111, 121, 108, 119, 106, 107, 108, 110, 125], [0, 1, 2, 3, 4, 5, 5, 5, 5, 6])]
    r_t2 = family("swturnlate", [10, 2], lt2); r_t4 = family("swturnlate", [10, 4], lt2); r_td = family("swturnlateday", [10, 2], lt2)
    chk("max delay 2 bars: the bar-1 and bar-4 turns (confirmed one bar after their lows) are taken (entries at bars 2 and 5, the second out at once through the swing's exit level 107.1), the bar-9 turn (four bars after) is refused, hollow with the delay; at 4 bars it is taken and pends at the tape's end; in DAYS the same turn is one session late and taken at 2",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_t2["rects"]] == [(2, 3, 121, 108, "signal"), (5, 5, 106, 106, "signal")] and r_t2["meta"]["late"] == 2 and r_t2["meta"]["lateUnit"] == "b" and r_t2["meta"]["lateSkipped"] == 1
        and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_t2["marks"])
        and [(x["a"], x["b"]) for x in r_t4["rects"]] == [(2, 3), (5, 5)] and r_t4["meta"]["lateSkipped"] == 0
        and [(x["a"], x["b"]) for x in r_td["rects"]] == [(2, 3), (5, 5)] and r_td["meta"]["lateUnit"] == "d" and r_td["meta"]["lateSkipped"] == 0, str(r_t2["rects"]) + str(r_t2["marks"]) + str(r_t4["rects"]) + str(r_td["rects"]))
    lb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 117, 115, 116, 125]]
    tb3 = []; tb0 = []
    r_b2 = family("swbreaklate", [10, 3], lb); r_b3 = family("swbreaklate", [10, 4], lb, tail=tb3); r_b0 = family("swbreak", [10], lb, tail=tb0)
    chk("the break's max delay: the bar-9 up-break came four bars after the turn itself (the low on bar 5) - refused at 3 (hollow, stem to the low), taken at 4 and with no gate (the entry pending for the next candle: nothing drawn)",
        r_b2["meta"]["lateSkipped"] == 1 and [(x["a"], x["b"]) for x in r_b2["rects"]] == [] and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_b2["marks"])
        and r_b3["meta"]["lateSkipped"] == 0 and r_b3["rects"] == [] and tb3[0]["in_next_open"] == "entry" and r_b0["rects"] == [] and tb0[0]["in_next_open"] == "entry" and parse("swbreakshortlateday") == {"entry": "swbreak", "side": "short", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and not in_family("swbreaklateroom"),
        str(r_b2["rects"]) + str(r_b2["marks"]) + str(r_b3["rects"]) + str(r_b0["rects"]))
    r_tl = family("swturnfixedpctlate", [10, 5, 2], lt)
    chk("params order with a stop and the max delay: fixed 5 %, late 2 parse as (10, 5, 2); the leg gate and room are gone from the grammar",
        r_tl["meta"]["stopK"] == 5.0 and r_tl["meta"]["late"] == 2 and "leg" not in r_tl["meta"] and "room" not in r_tl["meta"] and parse("swturnwiglateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None} and not in_family("swturnleg") and not in_family("swturnlateroom"), str(r_tl["meta"]))
    # lower band is 10.667 - 2 x 0.9428 = 8.781: a short filled at 9.5 is inside it; an entry on bar 1 has no band yet
    bg_, bi_, _bx, _bw = boll_gate([0, 1, 0, 0, 1, -1], {1: 10.5, 4: 11.0, 5: 9.5}, [10, 10, 10, 10, 12, 9], 3, 2.0, (1, -1))
    chk("outside-band gate: a fill above the band known at the previous close is taken, a short fill inside it refused with the lower edge it failed to clear, no band yet refused; long-only ignores the short",
        bg_ == {1, 5} and bi_[1] == (None, None) and bi_[5][1] == "lower" and abs(bi_[5][0] - (32 / 3 - 2 * (8 / 9) ** 0.5)) < 1e-9 and boll_gate([0, 1, 0, 0, 1, -1], {4: 11.0, 5: 9.5}, [10, 10, 10, 10, 12, 9], 3, 2.0, (1,))[0] == set(), str(bg_) + str(bi_))
    chk("the gate never reads the entry bar's own close: moving it leaves the verdict unchanged",
        boll_gate([0, 0, 0, 0, 1], {4: 11.0}, [10, 10, 10, 10, 50], 3, 2.0, (1,)) == boll_gate([0, 0, 0, 0, 1], {4: 11.0}, [10, 10, 10, 10, 1], 3, 2.0, (1,)), "")
    # has its lower edge at 9.6835 and the bar trades down to 8.9 having opened at 10.3 - the resting sell fills AT 9.6835; an event the other way on bar 5 would have cancelled it
    ac = [10, 11, 10, 11, 10.5, 9.0, 8.5]; ao = [10, 11, 10, 11, 10.6, 10.3, 8.9]; al = [10, 11, 10, 11, 10.1, 8.9, 8.4]
    ag, ai, ax, aw = boll_gate([0, 0, 0, 0, -1, -1, -1], {4: 10.2}, ac, 3, 2.0, (1, -1), opens=ao, highs=ac, lows=al)
    lo5 = 10.5 - 2 * ((0.25 + 0.25 + 0) / 3) ** 0.5
    ag2, _, ax2, aw2 = boll_gate([0, 0, 0, 0, -1, 1, 1], {4: 10.2, 5: 10.6}, ac, 3, 2.0, (-1,), opens=ao, highs=ac, lows=al)
    chk("the band arms, the price triggers: the refused short rests a sell at the band's lower edge as known at the previous close and fills there on the bar that reaches it; the reader's next event cancels it; an event another gate refused is not armed",
        ag == {4} and ai[4][1] == "lower" and list(ax) == [5] and abs(ax[5] - lo5) < 1e-9 and aw[4] is None and abs(aw[5] - lo5) < 1e-9 and aw[6] is None
        and ag2 == {4} and ax2 == {} and all(v is None for v in aw2) and boll_gate([0, 0, 0, 0, -1, -1, -1], {4: 10.2}, ac, 3, 2.0, (1, -1), opens=ao, highs=ac, lows=al, skip={4})[0] == set(), str(ax) + str(aw) + str(ax2))
    pg1 = _pos.walk([0, 1, 1, 1], [10, 10, 11, 12], None, None, None, None, rule_fills={1: 10, 3: 12}, side=1, gated={3})
    pg2 = _pos.walk([0, 1, 1, -1], [10, 10, 11, 9], None, None, None, None, rule_fills={1: 10, 3: 9}, side=1, gated={3})
    chk("a refused event in the direction already held leaves the position alone; the rule's exit event is never a gate's to refuse - it closes the position and opens none",
        (pg1[0], pg1[2]) == ([0, 0, 1, 1], [(2, "in", 11, "entry")]) and (pg2[0], pg2[2]) == ([0, 0, 1, 0], [(2, "in", 11, "entry"), (3, "out", 9, "signal")]), str((pg1[0], pg1[2], pg2[0], pg2[2])))
    r_bq = family("swbreakfixedpctlatebb", [10, 5, 2, 3, 1.5], lt); r_tq = family("swturntrendbb", [10, 3, 1], lt)
    chk("params order with the band: fixed 5 %, late 2, band 3 / 1.5 sigma parse as (10, 5, 2, 3, 1.5); on the turn with the higher-turn gate band 3 / 1 sigma as (10, 3, 1)",
        r_bq["meta"]["stopK"] == 5.0 and r_bq["meta"]["late"] == 2 and r_bq["meta"]["bb"] == [3, 1.5] and r_tq["meta"]["bb"] == [3, 1.0] and r_tq["meta"]["trend"] is True and parse("swbreakbb")["bb"] is True and not in_family("swingsbb"), str(r_bq["meta"]) + str(r_tq["meta"]))
    def _tape(n):
        out = []; x = 100.0; sd = 12345
        for t in range(n):
            sd = (sd * 1103515245 + 12345) % 2147483648; nz = (sd / 2147483648.0 - 0.5) * 0.012
            drift = 0.0 if (t < 150 or t >= 450) else (0.006 if ((t - 150) // 50) % 2 == 0 else -0.006)
            c = x * (1 + drift + nz); h = max(x, c) * 1.003; l = min(x, c) * 0.997
            out.append({"o": x, "h": h, "l": l, "c": c}); x = c
        return out
    tp = _tape(600)
    t_full = family("swturnbothwig", [0], tp); t_pre = family("swturnbothwig", [0], tp[:400])
    done = lambda R, n: [(x["a"], x["b"], x["side"], round(x["p0"], 9), round(x["p1"], 9)) for x in R["rects"] if x["b"] < n - 1]
    chk("auto k never looks ahead: every closed trade over the first 400 bars is identical whether the tape ends there or 200 bars later",
        done(t_full, 400) == done(t_pre, 400) and len(done(t_pre, 400)) > 3 and t_full["meta"]["autoSteps"] >= 1, str(len(done(t_pre, 400))))
    # A GAPPING CHOP where every rung loses by construction: closes alternate 100 / 102, each bar gapping half-way toward its close (up bar o 101.5 h 102.5 l 101, down bar o 100.5 h 101 l 99.5), true range 2.5.
    # At 0.5x and 0.75x both turn levels sit inside the gap, so the reader buys the open 101.5 and sells the open 100.5; at 1x it buys 101.96 and sells 99.96; from 1.5x the up level (103.2) is never reached - no swings.
    # (The first attempt used a two-price tape with no gaps: there the 0.5x rung is EXACTLY break-even - a swing of 2 units - and earns a hair, so auto rightly traded it: my expectation was wrong, the code stood.)
    ch = [({"o": 100.5, "h": 101.0, "l": 99.5, "c": 100.0} if t % 2 == 0 else {"o": 101.5, "h": 102.5, "l": 101.0, "c": 102.0}) for t in range(300)]
    r_ch = family("swturnbothwig", [0], ch)
    chk("auto k stands aside when no scale pays: on a gapping chop every rung that turns loses on every swing - no trades, k 0", r_ch["rects"] == [] and r_ch["meta"]["k"] == 0.0, str(r_ch["rects"][:3]) + str(r_ch["meta"]))
    r_as = family("swturnwigtrailwigre", [0, 1], tp)
    chk("auto k carries a stop and re-entry: k 0 then the stop's number parse as (0, 1); a percent threshold refuses auto",
        r_as["meta"]["auto"] is True and r_as["meta"]["stopK"] == 1.0 and r_as["meta"]["re"] is True and _raises(lambda: family("swturn", [0], tp)), str(r_as["meta"]))
    chk("the ground token is the measure's only: a reader never carries it", not is_name("swturngwig") and not is_name("sweffbothwig") and not is_name("swefftrailpct"))
    r_nd = family("swturnwigtrailatr", [], dc)
    chk("a reader on a tape too short for the wiggle: no swings, no trades, the stop's defaults in the meta (k 2, stop k 2)", r_nd["rects"] == [] and r_nd["meta"]["k"] == 2.0 and r_nd["meta"]["stopK"] == 2.0 and r_nd["meta"]["stopUnit"] == "atr", str(r_nd["meta"]))
    # the browser selftest's swing-rect rigs (15c + the pct/dd/cl rig), moved here when the client builder was deleted
    highs = [101, 102, 103, 130, 104, 103, 102, 102, 103, 104, 113, 131, 132, 95]; los = [99, 100, 101, 105, 96, 95, 94, 90, 95, 96, 99, 100, 120, 80]
    px = [100, 101, 102, 112, 100, 99, 98, 101, 100, 102, 110, 131, 125, 85]
    sb = break_state(highs, los, px, 0.10); sbf = [(t, "in" if sb[t] == 1 else "out", px[t], "entry" if sb[t] == 1 else "signal") for t in range(1, len(px)) if sb[t] != sb[t - 1]]
    tr = trade_rects(px, sbf)
    chk("swing rects: one CLOSED losing trade — bought at the 131 break-close (bar 11), sold at the 85 breakdown-close (bar 13)", tr == [{"a": 11, "b": 13, "p0": 131, "p1": 85, "side": "long", "why": "signal"}], str(tr))
    chk("swing rects: still long -> an OPEN rect to the edge, mark-to-market", trade_rects([10, 11, 12, 13, 14], [(2, "in", 12, "entry")]) == [{"a": 2, "b": 4, "p0": 12, "p1": 14, "side": "long", "why": "open"}])
    chk("swing rects: a null tail walks the open edge back to the last REAL close", trade_rects([10, 12, 13, None, None], [(1, "in", 12, "entry")]) == [{"a": 1, "b": 2, "p0": 12, "p1": 13, "side": "long", "why": "open"}])
    chk("swing rects: a short rect from its fills, in at 12.5 on bar 1 and out at 11.2 on bar 3", trade_rects([10, 12, 13, 11, 11], [(1, "in", 12.5, "entry"), (3, "out", 11.2, "signal")], {0: -1}) == [{"a": 1, "b": 3, "p0": 12.5, "p1": 11.2, "side": "short", "why": "signal"}])
    chk("swing rects: a same-bar round trip is a one-bar rect", trade_rects([10, 12, 13], [(1, "in", 12.5, "entry"), (1, "out", 12.0, "stop"), (2, "in", 13, "entry")]) == [{"a": 1, "b": 1, "p0": 12.5, "p1": 12.0, "side": "long", "why": "stop"}, {"a": 2, "b": 2, "p0": 13, "p1": 13, "side": "long", "why": "open"}])
    tbo = []; r_bo = family("swturnboth", [10], dc, tail=tbo)
    chk("bidirectional turn on the dip tape: long from bar 2 (the turn of bar 1), out at 112 when bar 5 opens through the high's level 112.5; the down-turn bar 5 confirms makes the short pending for the next candle - no flip on one candle any more, the short's own open is tomorrow's",
        r_bo["cols"]["sig"] == [0, 0, 1, 1, 1, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bo["rects"]] == [(2, 5, 121, 112, "long", "signal")]
        and [(m["t"], m["dir"], R(m["v"])) for m in r_bo["marks"]] == [(2, "up", 121), (5, "down", 112)] and tbo[1]["in_next_open"] == "entry" and tbo[0]["in_next_open"] is None and r_bo["meta"]["side"] == "both", str(r_bo["cols"]["sig"]) + str(r_bo["rects"]) + str(r_bo["marks"]) + str([t_.get("in_next_open") for t_ in tbo]))
    tsh = []; r_sh = family("swturnshort", [10], dc, tail=tsh)
    chk("short-only turn: flat through the up-leg; the down-turn bar 5 confirms makes the short pending for the next candle - nothing drawn on this tape", r_sh["cols"]["sig"] == [0] * 6 and r_sh["rects"] == [] and tsh[0]["in_next_open"] == "entry" and tsh[0]["sgn"] == -1, str(r_sh["rects"]) + str(tsh[0].get("in_next_open")))
    r_bt2 = family("swturnbothtrailpct", [10, 5], dc)
    chk("bidirectional with a trailing stop: the long from bar 2 (121) stopped at bar 3's open 113 (through 114.95), flat until the down-turn, whose short is pending at the tape's end",
        r_bt2["cols"]["sig"] == [0, 0, 1, 0, 0, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bt2["rects"]] == [(2, 3, 121, 113, "long", "stop")] and r_bt2["cols"]["stop"][5] is None, str(r_bt2["cols"]) + str(r_bt2["rects"]))
    dn = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 95, "h": 95, "l": 89, "c": 89}, {"o": 85, "h": 88, "l": 82, "c": 82}, {"o": 84, "h": 90, "l": 83, "c": 86}, {"o": 86, "h": 87, "l": 85, "c": 86}]   # the 100 high confirms at bar 1 (89 <= 90): short at the 90 level; the trough close 82 sets a 5 % trail at 86.1 for bar 3; bar 3's high 90 touches it
    r_st = family("swturnshorttrailpct", [10, 5], dn)
    chk("a short's trailing stop is above and trails the running low: the high confirmed at bar 1 sells short at bar 2's open 85, the stop 89.25 from the fill; the 82 low sets it at 86.1 for bar 3, filled AT 86.1 when bar 3's high reaches it; the short lost 1.29 %",
        r_st["cols"]["sig"] == [0, 0, -1, 0, 0] and abs(r_st["cols"]["stop"][2] - 89.25) < 1e-9 and abs(r_st["cols"]["stop"][3] - 86.1) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"], round(x["pct"], 2)) for x in r_st["rects"]] == [(2, 3, 85, 86.1, "short", "stop", -1.29)], str(r_st["cols"]) + str(r_st["rects"]))
    dn2 = [dict(b) for b in dn]; dn2[3] = {"o": 84, "h": 91, "l": 83, "c": 86}   # bar 3 also reaches the up-turn's level 90.2 (the 82 low x 1.1): the LOWER level fills first on the way up
    r_s8 = family("swturnshorttrailpct", [10, 8], dn2); r_s12 = family("swturnshorttrailpct", [10, 12], dn2)
    chk("a short's stop against the rule's own exit on one bar - the lower fills first on the way up: trail 8 % (88.56) beats the 90.2 turn level; trail 12 % (91.84) loses to it, why signal",
        [(x["b"], R(x["p1"]), x["why"]) for x in r_s8["rects"]] == [(3, 88.56, "stop")] and [(x["b"], R(x["p1"]), x["why"]) for x in r_s12["rects"]] == [(3, 90.2, "signal")], str(r_s8["rects"]) + str(r_s12["rects"]))
    own = [10, 12, 11.5, 13, 14, 15, 13, 13.2, 12, 11]                # swbreak(5%, wicks +-0.5): the high 12.5 confirms at bar 2 and bar 3 touches it -> the entry is bar 4's open [= its close 14]; the low 12.5 confirms at 7 and bar 8 (l 11.5) touches it, opening [closing] at 12 through it -> out at 12
    r2 = family("swbreak", [5], [{"h": o + 0.5, "l": o - 0.5, "c": o} for o in own])
    chk("swbreak 5%: the rig's one trade is bars 4 -> 8, in at 14 and out at 12", [(x["a"], x["b"], x["p0"], x["p1"]) for x in r2["rects"]] == [(4, 8, 14, 12)], str(r2["rects"]))
    chk("rect metrics from the fills: 14 -> 12 = -14.29 %; dd = the peak close 15 -> the 12 exit = 20 %; cl = the entry 14 -> the worst 12 = 14.29 %", abs(r2["rects"][0]["pct"] - (12 / 14 - 1) * 100) < 1e-9 and abs(r2["rects"][0]["dd"] - (1 - 12 / 15) * 100) < 1e-9 and abs(r2["rects"][0]["cl"] - (1 - 12 / 14) * 100) < 1e-9, str(r2["rects"]))
    # the browser selftest's swing property rigs (15c ratchet / 15i identity+causality), moved here with the client swing functions
    ownR = [100, 111, 101, 96, 113, 126, 141, 161, 181, 201, 186, 176, 161, 151]; losR = [99, 109, 95, 94, 105, 124, 139, 159, 179, 199, 183, 173, 158, 148]
    pxR = [100, 110, 100, 95, 112, 125, 140, 160, 180, 200, 185, 175, 160, 150]
    sbR = break_state(ownR, losR, pxR, 0.10); trR = trail_state(ownR, losR, pxR, 0.10)
    ratchet = all(trR["stop"][i] is not None and (i == 4 or trR["stop"][i] >= trR["stop"][i - 1] - 1e-9) for i in range(4, 11))
    chk("swing break+trail: same entry on the 111 break, the trail exits at 175 < 180 while the break rides to 150, the ratchet is monotone and sits at 200x0.9 at the peak",
        sbR[4] == 1 and trR["sig"][4] == 1 and sbR[13] == 1 and trR["sig"][10] == 1 and trR["sig"][11] == -1 and ratchet and abs(trR["stop"][9] - 180) < 1e-9)
    chk("break vs trail identical on the crash path (both the floor and the trail break on the same bar)", break_state(highs, los, px, 0.10) == trail_state(highs, los, px, 0.10)["sig"])
    import random as _rnd
    g_ = _rnd.Random(7); tapeC = []; px_ = 100.0
    for j_ in range(400):
        o_ = px_ * (1 + g_.uniform(-0.01, 0.01)); c_ = o_ * (1 + g_.uniform(-0.03, 0.03))
        tapeC.append({"date": "d%03d" % j_, "o": o_, "h": max(o_, c_) * (1 + g_.uniform(0, 0.015)), "l": min(o_, c_) * (1 - g_.uniform(0, 0.015)), "c": c_}); px_ = c_
    key_ = lambda rs: [(x["a"], x["b"], round(x["p0"], 6), round(x["p1"], 6), x["why"]) for x in rs]
    rc_ = chart("swturnwigtrailwigre", [2, 0.5], tapeC); rn_ = family("swturnwigtrailwigre", [2, 0.5], tapeC)
    chk("the chart's reader is the family itself - one engine, no reading to choose (%d boxes)" % len(rc_["rects"]), key_(rc_["rects"]) == key_(rn_["rects"]) and len(rc_["rects"]) > 10)
    chk("every entry the family books is its candle's open (a market-on-open the candle after the trigger)", all(abs(x["p0"] - tapeC[x["a"]]["o"]) < 1e-9 for x in rc_["rects"]))
    kinds = set(); moo = None
    for k_ in range(80, len(tapeC), 3):
        for o_ in orders_after("swturnwigtrailwigre", [2, 0.5], tapeC[:k_]):
            if o_["side"] == "BUY":
                kinds.add(o_["type"])
                if moo is None and o_["why"] == "turn":
                    moo = o_
    chk("orders_after: every buy it ever places on this tape is a market-on-open (no resting stop), and a turn's buy carries the trail child and the swing's exit",
        kinds == {"MOO"} and moo is not None and [c["why"] for c in moo["children"]] == ["trail", "turn-exit"] and moo["children"][0]["pct"] is not None, str((kinds, moo)))
    fm, hm = fill_orders([{"side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "turn", "coid": "m", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}]}], {"o": 101.0, "h": 103.0, "l": 100.0, "c": 102.0}, None)
    fm2, hm2 = fill_orders([{"side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "turn", "coid": "m", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}]}], {"o": 101.0, "h": 103.0, "l": 98.0, "c": 102.0}, None)
    chk("the daily fill rule buys a market-on-open at the open (101) with the stop live from it: a low of 100 holds, a low of 98 (under 98.98) sells at 98.98 the same candle",
        [(f[0], f[1]) for f in fm] == [("BUY", 101.0)] and hm == {"entry": 101.0} and [(f[0], round(f[1], 2), f[2]) for f in fm2] == [("BUY", 101.0, "turn"), ("SELL", 98.98, "trail")] and hm2 is None, str((fm, fm2)))
    s1 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0), (8, 9, -5.0), (10, 12, 4.0)])
    chk("the strip merged: in order of start, +10 and +10 make one +21 streak over 0..4 (two trades), -2 and -5 one -6.9 over 5..9, +4 alone; the total compounds every band",
        [[a, b, round(p, 6), n] for a, b, p, n in s1["streaks"]] == [[0, 4, 21.0, 2], [5, 9, -6.9, 2], [10, 12, 4.0, 1]] and abs(s1["total"] - (1.1 * 1.1 * 0.98 * 0.95 * 1.04 - 1) * 100) < 1e-9, str(s1))
    s2 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0)], merge=False)
    chk("the strip unmerged: every trade its own band, the same total; no bands = no total",
        [[a, b, p, n] for a, b, p, n in s2["streaks"]] == [[0, 2, 10.0, 1], [3, 4, 10.0, 1], [5, 7, -2.0, 1]] and abs(s2["total"] - (1.1 * 1.1 * 0.98 - 1) * 100) < 1e-9 and strip([]) == {"streaks": [], "total": None}, str(s2))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
