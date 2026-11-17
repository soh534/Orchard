# -*- coding: utf-8 -*-
"""THE SWING STRUCTURE (an indicator family, whole-series): the zigzag on the wicks or the closes at a threshold that is a fixed %
("swings:3" = 3 %), k x the trailing ATR % ("swingsatr:2") or k x the stock's own wiggle ("swingswig:2"); its EVENTS as resting
orders - a turn's confirmation (turn_events), the touch of a confirmed level (break_events); AUTO K (k = 0 on a unit: the rung in
force per bar, chosen from the past); the swing efficiency; and the two chips the chart draws (swings, sweff). Split out of
indicators.py 2026-09-28: the structure here, the readers that trade it in library/readers.py (they import this module; this
module knows nothing of them), the spec grammar and the evaluator in indicators.py.

Whole-series functions, not machines: the zigzag is hindsight by nature (drawn between CONFIRMED pivots), so it can only be
produced over the series; the levels (ph / pl), the marks and the events are lookahead-free by construction - each pivot is used
from the bar where it became knowable (its confirmation bar), and the level a bar is judged against is the one that could rest
on the book from the previous close. Every walk ticks the route's job (derivations.tick) so
a view abandoned mid-way stops it.
"""
import math
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def trail_atr_pct(highs, los, closes, win=63):
    """Trailing ATR as a fraction of price per bar, strictly causal: rolling mean of TR/close over the last
    `win` valid bars, defined once >= 5 are in (null before — no threshold, no pivot can confirm)."""
    N = len(closes)
    tr = [None] * N
    prev = None
    for i in range(N):
        h = highs[i] if highs is not None and highs[i] is not None else closes[i]
        l = los[i] if los is not None and los[i] is not None else closes[i]
        c = closes[i]
        if c is None or h is None or l is None:
            continue
        tr[i] = (max(h, prev) - min(l, prev)) if prev is not None else h - l
        prev = c
    out = [None] * N
    q, sm = [], 0.0
    for i in range(N):
        if tr[i] is not None and closes[i] is not None and closes[i] > 0:
            r = tr[i] / closes[i]; q.append(r); sm += r
        while len(q) > win:
            sm -= q.pop(0)
        if len(q) >= 5:
            out[i] = sm / len(q)
    return out


WIG_MIN = 20                                       # bars needed before the wiggle is defined (a fresh listing has no wiggle yet: no threshold, no pivot can confirm)


def wiggle_pct(highs, los, closes, min_n=WIG_MIN, window=None):
    """THE STOCK'S OWN WIGGLE, window-free (a swing unit with no time window): per
    bar, the median of the day's TRUE RANGE as a fraction of the close over the WHOLE history so far - the ATR's meaning (a typical
    day's range, gaps included) with no window: a property of the instrument, not of the last quarter; causal (bars <= t); defined
    once `min_n` bars are in. The first reading measured the smallest turn-to-turn leg instead - about two days of range on every
    name - so k on the wiggle chip meant twice what it means on the ATR chip; retired the same day.
    WINDOWED: `window` = N - the median over the last N candles of the size in use (63 on 15-minute candles =
    the last 63 fifteen-minute candles), none until N candles are in: before them there is no wiggle, so no swing and no result.
    ONE MACHINE (2026-10-11): the candle-at-a-time WiggleUnit over the whole series (a missing bar carries the unit forward)."""
    import stepwise
    w = stepwise.WiggleUnit(min_n, window)
    return [w.update(highs[i] if highs is not None else None, los[i] if los is not None else None, closes[i]) for i in range(len(closes))]


def tick(i, n):
    """A checkpoint every so many bars inside the long walks (2026-09-26): the route's job, if any, sees progress and can stop the walk."""
    import derivations
    derivations.tick(i, n)


def pivots(highs, los, thr, state=None, trace=None):
    """Backward-looking ZigZag on the wicks; thr = fraction or per-bar list (the unit as of each bar's close). Each pivot: {i, px, hi, conf, lvl, thr}. `state`, when
    given, is filled with the walk's end: the direction and the running extremes - the leg not yet confirmed. `trace`, when
    given (a list), receives the same three facts AFTER EVERY BAR - (direction, running high, running low) - so a reader can
    place an order at the confirmation level the walk itself will judge the next bar against.
    PLACEABLE BY CONSTRUCTION: the level a bar is judged against is the one that could rest on the book from the previous close - the running
    extreme as of the previous bar (a bar never confirms its own extreme). A SWING'S TURN SIZE IS READ AT ITS EXTREME: the size is the
    unit at the candle that made the running extreme (thr[hiI] / thr[loI], known at that candle's close), re-read only when a new
    extreme is made, so a slide's own wide candles never widen the fall it must make. The walk begins at the first candle with a unit:
    its own high and low are the first extremes. Each pivot carries its size (thr)."""
    N = len(highs)
    at = (lambda j: thr[j]) if isinstance(thr, list) else (lambda j: thr)   # the unit as of candle j's close
    piv = []
    d, hiI, hiP, loI, loP, hiT, loT = 0, -1, None, -1, None, None, None
    for i in range(N):
        if i & 2047 == 0:
            tick(i, N)
        h, l, t = highs[i], los[i], at(i)
        if h is None or l is None or t is None:
            continue                                       # a candle with no price or no unit is passed over: nothing without a size can be the extreme of a swing measured by one
        if hiP is None:
            hiI = loI = i; hiP = h; loP = l; hiT = loT = t   # the first candle with a unit starts the walk: its own high and low are the first extremes, its trace written below like any other's
        # previous bar set the level, each at its own extreme's size; a bar that crosses it fills there whatever else the bar did; only
        # a bar that confirms nothing moves the running extremes
        elif d >= 0 and hiI < i and l <= hiP * (1 - hiT):
            piv.append({"i": hiI, "px": hiP, "hi": True, "conf": i, "lvl": hiP * (1 - hiT), "thr": hiT}); d = -1; loI, loP, loT = i, l, t
        elif d <= 0 and loI < i and h >= loP * (1 + loT):
            piv.append({"i": loI, "px": loP, "hi": False, "conf": i, "lvl": loP * (1 + loT), "thr": loT}); d = 1; hiI, hiP, hiT = i, h, t
        else:
            if d >= 0 and h >= hiP:
                hiI, hiP, hiT = i, h, t
            if d <= 0 and l <= loP:
                loI, loP, loT = i, l, t
        if trace is not None:
            while len(trace) < i:
                trace.append(trace[-1] if trace else (0, None, None))
            trace.append((d, hiP, loP))
    if trace is not None:
        while len(trace) < N:
            trace.append(trace[-1] if trace else (0, None, None))
    if state is not None:
        state.update({"d": d, "hiI": hiI, "hiP": hiP, "loI": loI, "loP": loP, "hiT": hiT, "loT": loT})
    return piv


def lines(highs, los, thr):
    st = {}; run = []
    piv = pivots(highs, los, thr, st, trace=run)             # run[i] = (direction, running high, running low) AS OF bar i's close: what an order placed at that close can be measured from
    N = len(highs)
    zig, ph, pl = [None] * N, [None] * N, [None] * N
    for k in range(1, len(piv)):
        A, B = piv[k - 1], piv[k]
        span = (B["i"] - A["i"]) or 1
        for i in range(A["i"], B["i"] + 1):
            zig[i] = A["px"] + (B["px"] - A["px"]) * (i - A["i"]) / span
    for v in piv:
        arr = ph if v["hi"] else pl
        for i in range(v["conf"], N):
            arr[i] = v["px"]
    tail = [None] * N
    if piv and st.get("d"):
        last = piv[-1]
        ci, cp = (st["hiI"], st["hiP"]) if st["d"] > 0 else (st["loI"], st["loP"])
        if ci > last["i"]:
            span = ci - last["i"]
            for i in range(last["i"], ci + 1):
                tail[i] = last["px"] + (cp - last["px"]) * (i - last["i"]) / span
    knownh, knownl = [None] * N, [None] * N            # WHEN A TURN BECAME KNOWN: its price held from its bar to its confirming bar (the delay, drawn); highs and lows apart so stretches never collide
    for v in piv:
        arr = knownh if v["hi"] else knownl
        for i in range(v["i"], v["conf"] + 1):
            arr[i] = v["px"]
    d = st.get("d")
    size = {"thr": st["hiT"], "i": st["hiI"]} if d and d > 0 else {"thr": st["loT"], "i": st["loI"]} if d and d < 0 else None   # THE OPEN SWING'S SIZE and the candle it was read at (its extreme's); none before the first turn (stepwise.ZigZag.size)
    return {"piv": piv, "zig": zig, "ph": ph, "pl": pl, "tail": tail, "knownh": knownh, "knownl": knownl, "run": run, "size": size}


def fill_up(o, lvl):
    """A resting BUY at `lvl`: filled at the open when the bar opens through it (a gap up), else at the level."""
    return o if (o is not None and o >= lvl) else lvl


def fill_down(o, lvl):
    """A resting SELL at `lvl`: filled at the open when the bar opens through it (a gap down), else at the level."""
    return o if (o is not None and o <= lvl) else lvl


def turn_events(sw, closes, opens=None):
    """SWING TURN as RESTING ORDERS ("the confirmation triangles are good places to long and short";
    2026-09-13: "can't the buy orders and sell orders all be resting? because we already know the level"): +1 from an up-triangle,
    filled at the low's confirmation level (or the open through it), until the next down-triangle, filled at the high's level (or
    the open through it). Returns (sig, {bar: fill})."""
    N = len(closes); out = [None] * N; s = -1; fills = {}
    ev = {v["conf"]: v for v in sw["piv"]}
    for i in range(N):
        v = ev.get(i)
        if v is not None:
            o = opens[i] if opens is not None else None
            s = -1 if v["hi"] else 1
            fills[i] = fill_down(o, v["lvl"]) if v["hi"] else fill_up(o, v["lvl"])
        out[i] = s
    return out, fills


def break_events(sw, closes, opens, highs, lows):
    """SWING BREAK as EVENTS, as RESTING ORDERS (a break
    is an event, not a state). A BREAK is the first touch of a confirmed swing high not yet broken - the level known at the
    previous close - filled there or at the open through it; a DOWN-BREAK the first touch of a confirmed swing low not yet
    broken. Each confirmed level breaks once; the opposite event re-arms the levels (a long's own exit is the touch of the last
    confirmed low, broken before or not). There is no state between events: a stop-out leaves the reader flat and the next
    break of a new confirmed high enters again (CVNA 2023-02-01: the old +1/-1 machine ignored that break because its state was
    still +1 from the break before the stop-out, and sat out the move). Returns (dir, {bar: fill}): dir = the last event's
    direction per bar, 0 before the first; on a flat book that touches both levels on one bar the level nearer the open is the
    one reached first. The close-based _swing_break stays for the engine's ported strategies."""
    N = len(closes); out = [None] * N; s = 0; fills = {}
    piv = sw["piv"]
    hiAt, loAt = [None] * N, [None] * N                  # the last confirmed high / low as of the previous close, by pivot index
    for k, v in enumerate(piv):
        arr = hiAt if v["hi"] else loAt
        for i in range(v["conf"] + 1, N):
            arr[i] = k
    brokenU = brokenD = None                             # the level already broken in each direction; re-armed by the opposite event
    for i in range(N):
        if closes[i] is None or i == 0:
            out[i] = s
            continue
        o = opens[i] if opens is not None else None
        h = highs[i] if highs is not None and highs[i] is not None else closes[i]
        l = lows[i] if lows is not None and lows[i] is not None else closes[i]
        ku, kd = hiAt[i], loAt[i]
        up = piv[ku]["px"] if ku is not None else None
        dn = piv[kd]["px"] if kd is not None else None
        hitU = ku is not None and ku != brokenU and h >= up
        hitD = kd is not None and kd != brokenD and l <= dn
        if hitU and hitD:                                # both levels reached on one bar: the bar left its open toward the nearer one first
            o_ = o if o is not None else closes[i]
            if o_ - dn <= up - o_:
                hitU = False
            else:
                hitD = False
        if hitU:
            s = 1; brokenU, brokenD = ku, None; fills[i] = fill_up(o, up)
        elif hitD:
            s = -1; brokenD, brokenU = kd, None; fills[i] = fill_down(o, dn)
        out[i] = s
    return out, fills


def yardstick(kind, H, L, cl, window=None):
    """The yardstick per bar: a typical candle's range (x ATR, its 63-candle mean), the stock's own wiggle (lifetime, or the median over
    the last `window` candles), or none (percent)."""
    return trail_atr_pct(H, L, cl) if kind == "atr" else wiggle_pct(H, L, cl, window=window) if kind == "wig" else None


def last_value(vals):
    for v in reversed(vals):
        if v is not None:
            return v
    return None


def efficiency(piv, cl, back):
    """SWING EFFICIENCY (the chart's own clock): per bar t, from the pivot `back` pivots before the latest
    one CONFIRMED BY BAR t to the close of t - progress / ground covered along the zigzag, in log terms: progress = ln(close /
    the anchor pivot), signed; ground = the sum of |ln| steps between the confirmed pivots from the anchor to the latest, plus
    |ln(close / the latest pivot)|. `back` even = as many swings up as down in the span, so a range cancels toward 0; +1 =
    straight up, -1 = straight down. None until back + 1 pivots are confirmed. `piv` in confirmation order."""
    import math
    N = len(cl); out = [None] * N; known = []; j = 0
    P = sorted(piv, key=lambda v: v["conf"])
    for t in range(N):
        while j < len(P) and P[j]["conf"] <= t:
            known.append(P[j]["px"]); j += 1
        c = cl[t]
        if len(known) < back + 1 or c is None or c <= 0:
            continue
        span = known[-(back + 1):]
        if any(v is None or v <= 0 for v in span):
            continue
        ground = sum(abs(math.log(span[i + 1] / span[i])) for i in range(back)) + abs(math.log(c / span[-1]))
        out[t] = (math.log(c / span[0]) / ground) if ground > 0 else None
    return out


def efficiency2(big, small, cl, back):
    """SWING EFFICIENCY WITH THE GROUND FROM A FINER ZIGZAG (2026-09-20): per bar t the anchor is the BIG pivot `back` before the
    latest big pivot confirmed by t; the ground is walked along the SMALL zigzag - from the anchor's price through every small
    pivot that lies after the anchor's bar and is confirmed by t, in the order the extremes happened, to the close; progress =
    ln(close / anchor). The span asks the big reader's question, the path is measured at the fine scale. Same sign and range as
    efficiency; with no small pivot in the span the path is the straight line and the score is +-1."""
    import math
    N = len(cl); out = [None] * N
    B = sorted(big, key=lambda v: v["conf"]); S = sorted(small, key=lambda v: v["i"])
    kb = 0; known = []
    for t in range(N):
        while kb < len(B) and B[kb]["conf"] <= t:
            known.append(B[kb]); kb += 1
        c = cl[t]
        if len(known) < back + 1 or c is None or c <= 0:
            continue
        an = known[-(back + 1)]
        if not an["px"] or an["px"] <= 0:
            continue
        prev = an["px"]; ground = 0.0
        for v in S:
            if v["i"] <= an["i"] or v["conf"] > t or not v["px"] or v["px"] <= 0:
                continue
            ground += abs(math.log(v["px"] / prev)); prev = v["px"]
        ground += abs(math.log(c / prev))
        out[t] = (math.log(c / an["px"]) / ground) if ground > 0 else None
    return out


AUTO_LADDER = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)   # the rungs auto k chooses among, in multiples of the unit
AUTO_NS = (10, 20, 40)                               # the score blends the means over the last 10, 20 and 40 completed swings: no single lookback is picked
AUTO_MIN = 8                                         # a rung needs this many completed swings before it may be chosen


def auto_scale(entry, H, L, cl, opens, unit):
    """AUTO K: the rung of AUTO_LADDER in force per bar, and the reader's events under it. Each rung runs
    its own causal zigzag; its SCORE at bar t is what the turn reader actually kept per swing there - (exit fill - entry fill) /
    entry fill, signed by the swing, in units of the size of the turn it entered on (the pivot's own, read at its extreme) - averaged over its last 10, 20
    and 40 swings COMPLETED THROUGH BAR t-1, the three means blended. The rung in force = the best score; none above zero = no
    scale pays = None (stand aside). Returns (kA per bar, the rung listened to per bar - the last one in force, the merged raw
    state and fills, the exit-only bars {bar: why}, the composite structure {piv, ph, pl}, the per-rung views). NO LOOK-AHEAD by construction: every input of bar t is a fact of bars < t; a rig holds a prefix fixed
    while the tape grows."""
    N = len(cl); views = {}
    for k in AUTO_LADDER:
        thr = [(v * k if v is not None else None) for v in unit]
        sw = lines(H, L, thr)
        traw, tfills = turn_events(sw, cl, opens)
        ev = sorted(tfills); done, kept = [], []
        size_at = {v["conf"]: v["thr"] for v in sw["piv"]}           # the turn an entry fills on, at its own size: one size per swing, the walk's
        for a_, b_ in zip(ev, ev[1:]):
            u = size_at[a_]
            fa, fb = tfills[a_], tfills[b_]
            if not u or not fa or fb is None:
                continue
            kept.append((1 if traw[a_] > 0 else -1) * (fb - fa) / fa / u); done.append(b_)
        raw, fills = break_events(sw, cl, opens, H, L) if entry == "swbreak" else (traw, tfills)
        views[k] = {"sw": sw, "raw": raw, "fills": fills, "done": done, "kept": kept}
    kA = [None] * N; ptr = {k: 0 for k in AUTO_LADDER}
    for t in range(N):
        best, bk = None, None
        for k in AUTO_LADDER:
            v = views[k]
            while ptr[k] < len(v["done"]) and v["done"][ptr[k]] <= t - 1:
                ptr[k] += 1
            n = ptr[k]
            if n < AUTO_MIN:
                continue
            ks = v["kept"][:n]
            sc = sum(sum(ks[-m:]) / len(ks[-m:]) for m in AUTO_NS) / len(AUTO_NS)
            if best is None or sc > best:
                best, bk = sc, k
        kA[t] = bk if (best is not None and best > 0) else None
    raw = [0] * N; rfills = {}; exit_only = {}; lisA = [None] * N; ph = [None] * N; pl = [None] * N
    state = 0; lis = None; prev = None
    for t in range(N):
        if kA[t] is not None:
            lis = kA[t]
        lisA[t] = lis
        if lis is not None:
            v = views[lis]
            ph[t], pl[t] = v["sw"]["ph"][t], v["sw"]["pl"][t]
            if t in v["fills"]:
                state = v["raw"][t]; rfills[t] = v["fills"][t]
                if kA[t] is None:
                    exit_only[t] = "no scale"                       # no rung pays: the event may close a position, it opens none
            elif prev is not None and lis != prev and t >= 1:
                st2 = v["raw"][t - 1]
                o = opens[t] if (opens is not None and opens[t] is not None) else cl[t]
                if st2 and st2 != state and o is not None:          # THE RUNG CHANGED and the new zigzag's swing runs against the state: out at the open; a change of rung opens nothing
                    state = st2; rfills[t] = o; exit_only[t] = "rung"
            prev = lis
        raw[t] = state
    piv = sorted((pv for k in AUTO_LADDER for pv in views[k]["sw"]["piv"] if lisA[pv["conf"]] == k), key=lambda pv: pv["conf"])
    return kA, lisA, raw, rfills, exit_only, {"piv": piv, "ph": ph, "pl": pl}, views


STRUCTURES = ("swings", "sweff")                   # the structure, and a measure of it
BASES = ("", "cl", "vw")
UNITS = ("", "atr", "wig")                         # the swing threshold's unit suffix: percent (none), x ATR, x wiggle
GRAMMAR = "swings[cl|vw][atr|wig[N]] | sweff[cl|vw][atr|wig[N]][g(atr|wig[N]|pct)]"


def entry_of(name, entries):
    """A swing-family name's leading token and what follows it; refused when the name starts with none of `entries`."""
    for e in entries:
        if name.startswith(e):
            return e, name[len(e):]
    raise ValueError(f"not a swing spec: {name!r}")


def basis_unit(rest):
    """The tokens every swing-family name carries after its entry (and a reader's side): the basis (cl = the closes, vw = each candle's
    regular-session VWAP; none = the highs and lows) and the swing's unit (atr | wig; none = percent), a wiggle's window following
    it as digits (wig63 = the last 63 candles; none = lifetime). Returns (basis, sunit, window, the rest)."""
    basis = ""
    for b in ("cl", "vw"):
        if rest.startswith(b):
            basis, rest = b, rest[2:]
            break
    sunit = ""
    for u in ("atr", "wig"):
        if rest.startswith(u):
            sunit, rest = u, rest[len(u):]
            break
    win, rest = unit_window(sunit, rest)
    return basis, sunit, win, rest


def unit_window(unit, rest):
    """A wiggle unit's window: the digits after 'wig' (the last N candles, N >= 2); none = lifetime. Returns (N or None, the rest)."""
    k = 0
    while k < len(rest) and rest[k].isdigit():
        k += 1
    if k == 0:
        return None, rest
    if unit != "wig":
        raise ValueError("a window belongs to the wiggle: %r" % rest)
    n = int(rest[:k])
    if n < 2:
        raise ValueError("a wiggle's window is at least 2 candles: %d" % n)
    return n, rest[k:]


def parse(name):
    """'swingsclwig' -> entry swings, basis cl, sunit wig; 'sweffwiggatr' -> entry sweff, sunit wig, gunit atr (the ground's unit). The
    structure has no side, no stop, no gate: those are a reader's words (readers.parse)."""
    e, rest = entry_of(name, STRUCTURES)
    basis, sunit, swin, rest = basis_unit(rest)
    gunit = gwin = None
    if e == "sweff" and rest.startswith("g"):                     # THE GROUND FROM ANOTHER ZIGZAG (2026-09-20): g + that zigzag's unit (atr | wig | pct), its window after a wiggle
        for u in ("atr", "wig", "pct"):
            if rest[1:].startswith(u):
                gunit, rest = u, rest[1 + len(u):]
                break
        gwin, rest = unit_window(gunit, rest)
    if rest:
        raise ValueError(f"bad swing spec name {name!r}")
    return {"entry": e, "basis": basis, "sunit": sunit, "gunit": gunit, "swin": swin, "gwin": gwin}


def is_name(name):
    """A structure name belongs when it parses: the grammar is the one statement of the names."""
    try:
        parse(name)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def inputs(q, ps, cands):
    """What every swing computation reads, from a parsed swing name, its params and the candles - ONE place, so the chips and the
    rule layer (library/rules.py, 2026-09-21) stand on the same numbers: k, the unit's yardstick per bar, the highs / lows / closes /
    opens the zigzag reads in this view, whether it reads real ranges, and the real bars kept for the yardstick and the stop."""
    highs = [c.get("h") for c in cands]; los = [c.get("l") for c in cands]; cl = [c.get("c") for c in cands]
    hasHL = any(h is not None for h in highs) and any(l is not None for l in los)
    H = highs if hasHL else cl; L = los if hasHL else cl
    k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
    unit = yardstick(q["sunit"], H, L, cl, q.get("swin"))
    real_hl = hasHL; ropens = [c.get("o") for c in cands]
    Hr, Lr = H, L
    if q["basis"] == "cl":                                       # THE CLOSES: pivots from closes, events judged on the close (the closes-only path a group average already takes)
        hasHL = False; H = cl; L = cl
    elif q["basis"] == "vw":
        hasHL = False; cl = [c.get("vw") for c in cands]; H = cl; L = cl   # a candle with no trades has none: the walk passes over it (nothing happened)
    opens = [c.get("o") for c in cands] if hasHL else list(cl)
    return k, unit, H, L, cl, opens, hasHL, real_hl, ropens, Hr, Lr


def build(q, ps, cands):
    """THE ZIGZAG A NAME ASKS FOR, from its parse, its params and the candles: the inputs, then the structure at k x the unit - or
    under AUTO K (k = 0 on a unit) the rung in force per bar and the events under it. ONE prologue for the chips and the readers
    (library/readers.py): what a reader trades is the zigzag the chip draws. Returns the inputs, `auto`, the structure `sw` (piv,
    zig, ph, pl, tail, knownh, knownl, run, size), the `meta` (its `size`: the open swing's, said_size) and, under auto, kA / lisA / raw / rfills / exit_only /
    views (the per-rung views)."""
    kA = raw = rfills = None
    k, unit, H, L, cl, opens, hasHL, real_hl, ropens, Hr, Lr = inputs(q, ps, cands)
    auto = (k == 0 and unit is not None)
    if k == 0 and unit is None:
        raise ValueError("auto k needs a unit (xATR or xwiggle): a percent threshold has no ladder to stand on")
    views = None; exit_only = {}; lisA = None
    if auto:
        kA, lisA, raw, rfills, exit_only, sw, views = auto_scale(q["entry"], H, L, cl, opens, unit)
        k = last_value(lisA) or 0.0
        meta = {"size": said_size(views[k]["sw"]["size"] if k in views else None, cands), "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "k": k, "auto": True, "autoNone": sum(1 for t, v in enumerate(kA) if v is None and lisA[t] is not None), "autoSteps": sum(1 for t in range(1, len(kA)) if lisA[t] != lisA[t - 1])}
    else:
        thr = [(v * k if v is not None else None) for v in unit] if unit is not None else k / 100.0
        sw = lines(H, L, thr)
        meta = {"size": said_size(sw["size"], cands), "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "k": k}
    if q["basis"] == "cl":
        meta["closes"] = True
    if q["basis"] == "vw":
        meta["vwap"] = True
    return {"k": k, "unit": unit, "H": H, "L": L, "cl": cl, "opens": opens, "hasHL": hasHL, "real_hl": real_hl, "ropens": ropens, "Hr": Hr, "Lr": Lr, "auto": auto,
            "sw": sw, "meta": meta, "views": views, "exit_only": exit_only, "lisA": lisA, "kA": kA, "raw": raw, "rfills": rfills}


def said_size(size, cands):
    """THE OPEN SWING'S SIZE AS SAID (swings.lines' `size`, the walk's): {thr, at} - its turn size and the moment it was read, the close
    of its extreme's candle (ms; exchange_time.price_end, the moment the engine's candle sets its close); None before the first turn."""
    if size is None:
        return None
    import exchange_time as XT
    return {"thr": size["thr"], "at": XT.price_end(XT.Calendar.xnys(), cands[size["i"]]["tEnd"] * 1_000_000) // 1_000_000}


def chip(name, ps, cands):
    """The swings chip (swings | swingsatr | swingswig -> the structure: zig, tail, known-from, prior high / low, the triangles with
    their confirmation levels) or the efficiency chip (sweff: a measure of the structure just built). Params: k[, back[, the
    ground's k]]. Bar-space indices; the same {cols, marks, vlines, rects, meta} shape as a reader's."""
    q = parse(name)
    S = build(q, ps, cands)
    k, cl, opens, H, L, Hr, Lr, auto, views, lisA, kA, sw, meta = (S[x] for x in ("k", "cl", "opens", "H", "L", "Hr", "Lr", "auto", "views", "lisA", "kA", "sw", "meta"))
    if auto:
        nb = len(cl); at = lambda nm: [(views[lisA[t]]["sw"][nm][t] if lisA[t] in views else None) for t in range(nb)]
        sw = {"piv": sorted((pv for kk, v in views.items() for pv in v["sw"]["piv"] if lisA[pv["conf"]] == kk), key=lambda pv: pv["conf"]),
              "zig": at("zig"), "ph": at("ph"), "pl": at("pl"), "knownh": at("knownh"), "knownl": at("knownl"), "tail": (views[k]["sw"]["tail"] if k in views else [None] * nb)}
    if q["entry"] == "sweff":
        back = int(ps[1]) if len(ps) > 1 else 2
        back = max(2, back + (back % 2))                     # even, at least 2: an odd span holds an unmatched swing and reads one side of a range as a trend
        if len(ps) > 2:                                       # THE GROUND FROM A FINER ZIGZAG (2026-09-20): its size is the third number, its unit the g token (the chip's own unit without one); 0 on a unit = that zigzag under auto
            kg = float(ps[2]); gk = q["gunit"] if q["gunit"] is not None else (q["sunit"] or "pct")
            ug = yardstick("" if gk == "pct" else gk, Hr, Lr, cl, q["gwin"] if q["gunit"] is not None else q.get("swin"))
            if kg == 0 and ug is None:
                raise ValueError("an auto ground needs a unit (gatr or gwig)")
            small = auto_scale("swings", H, L, cl, opens, ug)[5]["piv"] if kg == 0 else lines(H, L, [(v * kg if v is not None else None) for v in ug] if ug is not None else kg / 100.0)["piv"]
            eff = efficiency2(sw["piv"], small, cl, back)
            meta["ground"] = {"k": kg, "unit": gk}
        else:
            eff = efficiency(sw["piv"], cl, back)
        meta["back"] = back; meta["effLast"] = last_value(eff)
        return {"cols": {"eff": eff}, "marks": [], "vlines": [], "rects": [], "meta": meta}
    marks = [{"t": v["conf"], "v": v["px"], "dir": "down" if v["hi"] else "up", "lvl": v["lvl"]} for v in sw["piv"]]   # the hollow mark: the bar on which the turn became known; lvl = the price it had to reach
    cols = {"zig": sw["zig"], "ph": sw["ph"], "pl": sw["pl"], "tail": sw["tail"], "knownh": sw["knownh"], "knownl": sw["knownl"]}
    changes = []
    if auto:
        cols["autok"] = kA                                   # the rung in force per bar; None = no scale pays (stand aside)
        for t in range(1, len(cl)):
            if lisA[t] is not None and lisA[t - 1] is not None and lisA[t] != lisA[t - 1]:
                changes.append({"t": t, "from": lisA[t - 1], "to": lisA[t], "label": "%g\u00d7 \u2192 %g\u00d7" % (lisA[t - 1], lisA[t])})
    return {"cols": cols, "marks": marks, "vlines": changes, "rects": [], "meta": meta}


def _selftest():
    """Rigged cases with answers known by construction (no dataset): the zigzag's pivots and their confirmation levels, the units,
    the tail and the known-from stretches, causality under truncation, auto k's no-look-ahead, the efficiency. Run: python swings.py"""
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    # swing family, fixed 10%: wicks rise 100->110->121, then fall to 108 (a >10% drop from 121 confirms the HIGH at bar 2 on bar 3), then rise to 130 (a >10% rise from 108 confirms the LOW at bar 3 on bar 5)
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]
    piv = pivots(hs, ls, 0.10)
    chk("swing pivots: bootstrap low@0 (99, conf 1: 110 >= 99*1.1), high@2 (121, conf 3), low@3 (107, conf 5)", [(v["i"], v["px"], v["hi"], v["conf"]) for v in piv] == [(0, 99, False, 1), (2, 121, True, 3), (3, 107, False, 5)], str(piv))
    pv_u = pivots([100, 110, 121, 108, 112, 115], [99, 109, 120, 107, 111, 114], [0.10] * 5 + [0.05])
    chk("the size is the extreme's own: with the unit dropping to 5 % ON bar 5, bar 5 (115) does not confirm the 107 low - its size is bar 3's 10 %, the level 117.7, not 112.35; the walk begins at bar 0, the first candle with a unit",
        [(v["i"], v["conf"], v["thr"]) for v in pv_u] == [(0, 1, 0.10), (2, 3, 0.10)], str(pv_u))
    pv_x = pivots([100, 120, 115, 110, 105, 101], [100, 120, 115, 110, 105, 101], [0.10, 0.10, 0.20, 0.25, 0.30, 0.30])
    chk("A SWING'S TURN SIZE IS READ AT ITS EXTREME: the 120 high is made at a 10 % unit; the slide's own wide candles lift the unit to 30 %, yet the 108 level stands and bar 4 (105) confirms it - read at each candle judged, 84 (30 %) would leave the turn unconfirmed",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4), v["thr"]) for v in pv_x][-1] == (1, 120, True, 4, 108.0, 0.10), str(pv_x))
    sz = lines([100, 90, 100, 120, 115, 113], [100, 90, 100, 120, 115, 113], [0.10, 0.10, 0.10, 0.10, 0.20, 0.25])
    chk("THE OPEN SWING'S SIZE IS ITS EXTREME'S: the up-swing's high 120 is made at bar 3 at a 10 % unit; the newest unit is 25 %, the size said is 10 % read at bar 3",
        sz["size"] == {"thr": 0.10, "i": 3} and lines([100, 95], [100, 95], 0.10)["size"] is None, str(sz["size"]))
    import exchange_time as XT_
    wk = [{"t": XT_.et("2026-09-28", "00:00") // 1_000_000, "tEnd": XT_.et("2026-10-03", "00:00") // 1_000_000}]
    chk("the size is said with the moment it was read: the close of its extreme's candle (a week ending Saturday 00:00 reads at Friday's 16:00 close, as the engine's candle sets its close)",
        said_size({"thr": 0.2662, "i": 0}, wk) == {"thr": 0.2662, "at": XT_.et("2026-10-02", "16:00") // 1_000_000}, str(said_size({"thr": 0.2662, "i": 0}, wk)))
    s0 = lines([100, 112], [100, 112], 0.10)
    chk("THE WALK'S FIRST CANDLE IS A CANDLE LIKE ANY OTHER: its trace is written (0, 100, 100) - the levels an order rests at from its close - and the next candle confirms against them (112 >= 110)",
        s0["run"][0] == (0, 100, 100) and [(v["i"], v["conf"], v["hi"]) for v in s0["piv"]] == [(0, 1, False)], str((s0["run"], s0["piv"])))
    pv_v = pivots([100, 101, 100, 100], [100, 99, 90, 100], 0.10)
    chk("a same-bar V never confirms its own extreme: bar 2 makes the 90 low and rallies past 99 within the bar, yet the low confirms at bar 3, against the 99 level placed at bar 2's close",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_v] == [(1, 101, True, 2, 90.9), (2, 90, False, 3, 99.0)], str(pv_v))
    # THE RESTING ORDER IS JUDGED BEFORE THE BAR MOVES THE EXTREMES: a bar that makes a new low and then rallies through the level that
    # rested from the OLD low fills there (the order was on the book); a bar that makes a new high and then dips through the level
    # from the OLD high sells there - it does not get to hold on and sell later, higher, from the new high
    pv_b = pivots([100, 100, 99, 106], [100, 88, 85, 100], 0.10)   # bar 1 confirms the 100 high (88 <= 90); the 88 low rests a buy at 96.8; bar 2 dips to 85 then rallies to 99: filled at 96.8 ON bar 2
    chk("a buy resting from the old low fills on the bar that crosses it, even though that bar made a new low first: the 88 low confirms at bar 2 at 96.8, not at bar 3 from 85",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_b] == [(0, 100, True, 1, 90.0), (1, 88, False, 2, 96.8)], str(pv_b))
    pv_s = pivots([100, 111, 118, 100], [99, 105, 99, 90], 0.10)   # bar 1 confirms the 99 low (111 >= 108.9); the 111 high rests a sell at 99.9; bar 2 rallies to 118 then dips to 99: sold at 99.9 ON bar 2
    chk("a sell resting from the old high fills on the bar that crosses it, even though that bar made a new high first: the 111 high confirms at bar 2 at 99.9, not later from 118",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_s] == [(0, 99, False, 1, 108.9), (1, 111, True, 2, 99.9)], str(pv_s))
    chk("every pivot carries its CONFIRMATION LEVEL: the low 99 confirmed at 108.9 (+10 %), the high 121 at 108.9 (-10 %), the low 107 at 117.7",
        all(abs(v["lvl"] - w) < 1e-9 for v, w in zip(piv, (108.9, 108.9, 117.7))), str([round(v["lvl"], 3) for v in piv]))
    wh = [101, 103, 102, 106, 104]; wl = [99, 101, 100, 104, 102]; wcl = [100, 102, 101, 105, 103]   # true ranges 2, 3 (103 less the prior close 100), 2, 5, 3 -> 0.02, 0.029412, 0.019802, 0.047619, 0.029126
    wg = wiggle_pct(wh, wl, wcl, min_n=1)
    chk("wiggle: the running median of every day's true range over the close, gaps included, as of each bar",
        all(abs(a - b) < 1e-6 for a, b in zip(wg, (0.02, 0.024706, 0.02, 0.024706, 0.029126))), str([round(v, 6) for v in wg]))
    chk("wiggle: undefined until min_n bars are in (a fresh listing has no wiggle)", wiggle_pct(wh, wl, wcl, min_n=3)[1] is None and abs(wiggle_pct(wh, wl, wcl, min_n=3)[2] - 0.02) < 1e-9)
    chk("wiggle is causal: the tape cut at bar 3 reads the same unit at bar 3", abs(wiggle_pct(wh[:4], wl[:4], wcl[:4], min_n=1)[3] - wg[3]) < 1e-12)
    wc = [100, 104, 100, 106, 101, 110, 103, 112]
    rw0 = chip("swingswig", [2], [{"t": j, "tEnd": j + 1, "h": v, "l": v, "c": v} for j, v in enumerate(wc)])
    chk("swingswig on a tape too short for the wiggle: no unit, no size, no pivot (a fresh listing)", rw0["meta"]["wig"] and rw0["meta"]["size"] is None and all(v is None for v in rw0["cols"]["zig"]), str(rw0["meta"]))
    saw = [v for j in range(30) for v in (100 + j, 105 + j)]
    rw = chip("swingswig", [2], [{"t": j, "tEnd": j + 1, "h": v, "l": v, "c": v} for j, v in enumerate(saw)])
    wsaw = wiggle_pct(saw, saw, saw); swsaw = lines(saw, saw, [(v * 2 if v is not None else None) for v in wsaw])
    chk("swingswig: the size is k x the wiggle at the open swing's extreme, said with that candle's close, the meta says wig",
        rw["meta"]["wig"] and not rw["meta"]["atr"] and swsaw["size"] is not None and rw["meta"]["size"] == {"thr": 2 * wsaw[swsaw["size"]["i"]], "at": swsaw["size"]["i"] + 1}, str((rw["meta"], swsaw["size"])))
    sw = lines(hs, ls, 0.10)
    chk("levels held from each pivot's CONFIRMATION bar: ph null before 3 then 121; pl 99 from bar 1, 107 from bar 5", sw["ph"][2] is None and sw["ph"][3] == 121 and sw["ph"][5] == 121 and sw["pl"][0] is None and sw["pl"][1] == 99 and sw["pl"][4] == 99 and sw["pl"][5] == 107)
    chk("swing tail: from the last confirmed turn (low@3, 107) to the running high as of the end (bar 5, 130), nothing before it",
        sw["tail"][2] is None and sw["tail"][3] == 107 and abs(sw["tail"][4] - 118.5) < 1e-9 and sw["tail"][5] == 130, str(sw["tail"]))
    chk("a turn is drawn as known from its confirming bar: 121 held over bars 2..3, 107 over 3..5, 99 over 0..1",
        sw["knownh"][2] == 121 and sw["knownh"][3] == 121 and sw["knownh"][4] is None and sw["knownl"][0] == 99 and sw["knownl"][1] == 99 and sw["knownl"][2] is None and sw["knownl"][3] == 107 and sw["knownl"][5] == 107, str((sw["knownh"], sw["knownl"])))
    sw4 = lines(hs[:5], ls[:5], 0.10)   # the same tape cut before bar 5: the low at 3 is not yet a turn
    chk("causal: cut before the confirming bar, 121 -> 107 is only the dashed tail, the confirmed turns are unchanged, nothing repaints",
        [(v["i"], v["px"]) for v in sw4["piv"]] == [(0, 99), (2, 121)] and sw4["tail"][2] == 121 and sw4["tail"][3] == 107 and sw4["tail"][4] is None and sw4["zig"][3] is None, str(sw4["tail"]))
    # the chip's grammar: the structure and its measure, a basis, a unit, the measure's ground; a side, a stop or a gate is a reader's word and no structure name
    chk("swings names: the structure's grammar reads the basis, the unit and the measure's ground; a reader's side, stop or gate is refused",
        parse("swingswig") == {"entry": "swings", "basis": "", "sunit": "wig", "gunit": None, "swin": None, "gwin": None} and parse("swingsclatr") == {"entry": "swings", "basis": "cl", "sunit": "atr", "gunit": None, "swin": None, "gwin": None}
        and parse("sweffwiggatr") == {"entry": "sweff", "basis": "", "sunit": "wig", "gunit": "atr", "swin": None, "gwin": None} and is_name("sweffcl") and not is_name("swingswigtrailwig") and not is_name("swturnwig")
        and not is_name("swingsbb") and not is_name("swingssit") and not is_name("swturngwig") and not is_name("sweffbothwig") and not is_name("swefftrailpct") and not is_name("ema"))
    def _tape(n):
        out = []; x = 100.0; sd = 12345
        for t in range(n):
            sd = (sd * 1103515245 + 12345) % 2147483648; nz = (sd / 2147483648.0 - 0.5) * 0.012
            drift = 0.0 if (t < 150 or t >= 450) else (0.006 if ((t - 150) // 50) % 2 == 0 else -0.006)
            c = x * (1 + drift + nz); h = max(x, c) * 1.003; l = min(x, c) * 0.997
            out.append({"t": t, "tEnd": t + 1, "o": x, "h": h, "l": l, "c": c}); x = c
        return out
    tp = _tape(600)
    a_full = chip("swingswig", [0], tp); a_pre = chip("swingswig", [0], tp[:400])
    chk("auto k never looks ahead: the rung stair over the first 400 bars is identical whether the tape ends there or 200 bars later",
        a_full["cols"]["autok"][:400] == a_pre["cols"]["autok"] and sum(1 for v in a_pre["cols"]["autok"] if v is not None) > 50, str(a_pre["cols"]["autok"][-5:]))
    ak = a_full["cols"]["autok"]; rungs = sorted({v for v in ak if v is not None})
    lis_ = []; cur_ = None                                       # the size the reader listened to per bar = the last one in force
    for v in ak:
        cur_ = v if v is not None else cur_
        lis_.append(cur_)
    own_ = {kk: chip("swingswig", [kk], tp)["cols"]["zig"] for kk in {v for v in lis_ if v is not None}}
    want_ = [(t, lis_[t - 1], lis_[t]) for t in range(1, len(lis_)) if lis_[t] is not None and lis_[t - 1] is not None and lis_[t] != lis_[t - 1]]
    chk("the swings chip marks where auto changed size and to what: one marker per change of the size listened to, on its bar, labelled from -> to; none on a plain chip",
        [(v["t"], v["from"], v["to"]) for v in a_full["vlines"]] == want_ and len(want_) >= 1 and a_full["vlines"][0]["label"] == "%g\u00d7 \u2192 %g\u00d7" % (want_[0][1], want_[0][2]) and chip("swingswig", [2], tp)["vlines"] == [],
        str(a_full["vlines"][:3]) + str(want_[:3]))
    chk("the swings chip under auto shows the swings the reader uses: on every bar the drawn zigzag is the zigzag of the size listened to on that bar (more than one size over the tape), and every turn mark belongs to the size listened to on its confirming bar",
        len(own_) >= 2 and all((a_full["cols"]["zig"][t] is None and lis_[t] is None) or (lis_[t] is not None and a_full["cols"]["zig"][t] == own_[lis_[t]][t]) for t in range(len(ak)))
        and all(any(m["t"] == m2["t"] and m["v"] == m2["v"] for m2 in chip("swingswig", [lis_[m["t"]]], tp)["marks"]) for m in a_full["marks"]) and len(a_full["marks"]) > 5,
        str(sorted(own_)) + " marks " + str(len(a_full["marks"])))
    chk("auto k chooses from the ladder, only after a rung has 8 completed swings, and the chip says what it did",
        all(v in AUTO_LADDER for v in rungs) and len(rungs) >= 1 and ak[0] is None and a_full["meta"]["auto"] is True and a_full["meta"]["k"] in AUTO_LADDER, str(rungs) + str(a_full["meta"]))
    # A GAPPING CHOP where every rung loses by construction: closes alternate 100 / 102, each bar gapping half-way toward its close (up bar o 101.5 h 102.5 l 101, down bar o 100.5 h 101 l 99.5), true range 2.5.
    # At 0.5x and 0.75x both turn levels sit inside the gap, so the reader buys the open 101.5 and sells the open 100.5; at 1x it buys 101.96 and sells 99.96; from 1.5x the up level (103.2) is never reached - no swings.
    # (The first attempt used a two-price tape with no gaps: there the 0.5x rung is EXACTLY break-even - a swing of 2 units - and earns a hair, so auto rightly traded it: my expectation was wrong, the code stood.)
    ch = [dict({"o": 100.5, "h": 101.0, "l": 99.5, "c": 100.0} if t % 2 == 0 else {"o": 101.5, "h": 102.5, "l": 101.0, "c": 102.0}, t=t, tEnd=t + 1) for t in range(300)]
    a_ch = chip("swingswig", [0], ch)
    chk("auto k stands aside when no scale pays: on a gapping chop every rung that turns loses on every swing - no rung is ever in force", all(v is None for v in a_ch["cols"]["autok"]), str(a_ch["meta"]))
    import math as _m
    pv = [{"px": 100, "conf": 1, "hi": False}, {"px": 120, "conf": 3, "hi": True}, {"px": 112, "conf": 5, "hi": False}]
    ef = efficiency(pv, [101, 105, 118, 119, 113, 113.5, 115], 2)
    want = _m.log(1.15) / (_m.log(1.2) + _m.log(120 / 112) + _m.log(115 / 112))
    rg_ = efficiency([{"px": 100, "conf": 1, "hi": False}, {"px": 110, "conf": 3, "hi": True}, {"px": 100, "conf": 5, "hi": False}], [100, 104, 109, 108, 101, 102, 103], 2)
    dn_ = efficiency([{"px": 100, "conf": 1, "hi": False}, {"px": 104, "conf": 3, "hi": True}, {"px": 90, "conf": 5, "hi": False}], [100, 101, 103, 102, 92, 92, 93], 2)
    chk("swing efficiency: a trend (100, 120, 112, now 115) reads +0.50, a range (100, 110, 100, now 103) +0.13, a downtrend (100, 104, 90, now 93) negative; nothing until three pivots are confirmed; only pivots confirmed by the bar are read",
        ef[:5] == [None] * 5 and ef[5] is not None and abs(ef[6] - want) < 1e-12 and abs(want - 0.503) < 0.001 and abs(rg_[6] - _m.log(1.03) / (2 * _m.log(1.1) + _m.log(1.03))) < 1e-12 and rg_[6] < 0.15 and dn_[6] < -0.3
        and efficiency(pv, [101, 105, 118, 119, 113, 113.5, 115, 999], 2)[:7] == ef, str(ef) + str(rg_[6]) + str(dn_[6]))
    # THE GROUND FROM A FINER ZIGZAG: big pivots 100 (bar 0), 120 (bar 3), 112 (bar 4); the small zigzag also turned at 110 (bar 1) and 106 (bar 2) on the way up - the same progress over MORE ground
    bigp = [{"px": 100, "i": 0, "conf": 1, "hi": False}, {"px": 120, "i": 3, "conf": 4, "hi": True}, {"px": 112, "i": 4, "conf": 5, "hi": False}]
    smlp = [{"px": 100, "i": 0, "conf": 1, "hi": False}, {"px": 110, "i": 1, "conf": 2, "hi": True}, {"px": 106, "i": 2, "conf": 3, "hi": False}, {"px": 120, "i": 3, "conf": 4, "hi": True}, {"px": 112, "i": 4, "conf": 5, "hi": False}]
    e2 = efficiency2(bigp, smlp, [100, 110, 106, 120, 112, 113.5, 115], 2); e1 = efficiency(bigp, [100, 110, 106, 120, 112, 113.5, 115], 2)
    want2 = _m.log(1.15) / (_m.log(1.1) + _m.log(110 / 106) + _m.log(120 / 106) + _m.log(120 / 112) + _m.log(115 / 112))
    chk("swing efficiency, ground from a finer zigzag: the anchor is the big pivot two back, the path walks the small pivots after it - the same progress over more ground reads lower (0.42 against 0.50); a small pivot not yet confirmed is not walked; with the same zigzag for both it is the plain measure",
        abs(e2[6] - want2) < 1e-12 and e2[6] < e1[6] and e2[:5] == [None] * 5 and efficiency2(bigp, [dict(v, conf=99) if v["px"] == 106 else v for v in smlp], [100, 110, 106, 120, 112, 113.5, 115], 2)[6] > e2[6]
        and all((a_ is None and b_ is None) or abs(a_ - b_) < 1e-12 for a_, b_ in zip(efficiency2(bigp, bigp, [100, 110, 106, 120, 112, 113.5, 115], 2), e1)), str(e2) + str(e1))
    r_eg = chip("sweffwiggwig", [3, 2, 0.5], tp); r_e3 = chip("sweffwig", [3, 2], tp)
    pairs = [(a_, b_) for a_, b_ in zip(r_eg["cols"]["eff"], r_e3["cols"]["eff"]) if a_ is not None and b_ is not None]
    chk("the ground spec: a finer zigzag only adds ground, so the score is never further from 0 than the plain one; the ground's unit token and an auto ground parse, a reader does not take them",
        len(pairs) > 100 and sum(1 for a_, b_ in pairs if abs(a_) <= abs(b_) + 1e-9) >= 0.97 * len(pairs) and r_eg["meta"]["ground"] == {"k": 0.5, "unit": "wig"} and chip("sweffwiggatr", [3, 2, 0], tp)["meta"]["ground"]["unit"] == "atr"
        and chip("sweffwig", [3, 2, 0.5], tp)["meta"]["ground"]["unit"] == "wig" and not is_name("swturngwig") and not is_name("swingsgwig"), str(r_eg["meta"]) + " " + str(sum(1 for a_, b_ in pairs if abs(a_) <= abs(b_) + 1e-9)) + "/" + str(len(pairs)))
    r_ef = chip("sweffwig", [2, 3], tp); r_es = chip("swingswig", [2], tp)
    chk("swing efficiency as a spec: it reads the same pivots the swings chip draws, an odd span is lifted to the next even one, the values stay within -1..+1, the auto form parses, a reader's options do not",
        r_ef["meta"]["back"] == 4 and r_ef["cols"]["eff"] == efficiency(lines([c["h"] for c in tp], [c["l"] for c in tp], [(v * 2 if v is not None else None) for v in wiggle_pct([c["h"] for c in tp], [c["l"] for c in tp], [c["c"] for c in tp])])["piv"], [c["c"] for c in tp], 4)
        and all(v is None or -1.0000001 <= v <= 1.0000001 for v in r_ef["cols"]["eff"]) and len(r_es["marks"]) > 4 and chip("sweffwig", [0, 2], tp)["meta"]["auto"] is True and is_name("sweffcl") and not is_name("sweffbothwig") and not is_name("swefftrailpct"), str(r_ef["meta"]))
    zz = []; pz = 100.0                                            # a constant-vol zigzag: k x trailing ATR% must equal a fixed % (identity), truncation must never change confirmed pivots (causality)
    for n_, g_ in [(6, 1.02), (6, 0.98)] * 6:
        for _ in range(n_):
            pz *= g_; zz.append(pz)
    hz = [v * 1.03 for v in zz]; lz = [v * 0.97 for v in zz]        # the wick band CONTAINS the previous close (2% steps inside +-3% wicks) -> TR = h-l = 6% of close exactly, every bar: a truly constant ATR%
    atrz = trail_atr_pct(hz, lz, zz); k_ = 1.5                       # 1.5 x 6% = 9% threshold, inside the ~12.6% legs
    thrArr = [(v * k_ if v is not None else None) for v in atrz]
    pT = pivots(hz, lz, thrArr); pF = pivots(hz, lz, atrz[-1] * k_)
    same = [(q["i"], q["hi"]) for q in pT if q["conf"] >= 70] == [(q["i"], q["hi"]) for q in pF if q["conf"] >= 70]
    chk("trailing swings: constant vol -> the k x ATR pivots equal the fixed-% pivots once the ATR is warm", same and len(pT) >= 6)
    causal = True
    for t in range(40, len(zz), 7):                                   # every truncation: the pivots confirmed by bar t-1 must be the same as in the full run
        a2 = [(v * k_ if v is not None else None) for v in trail_atr_pct(hz[:t], lz[:t], zz[:t])]
        part = {(q["i"], q["hi"], q["px"]) for q in pivots(hz[:t], lz[:t], a2)}
        full = {(q["i"], q["hi"], q["px"]) for q in pT if q["conf"] < t}
        if not part >= full:
            causal = False
    chk("trailing swings are causal: no truncation changes an already-confirmed pivot", causal)
    atr = trail_atr_pct(hs, ls, cs_)
    chk("trailing ATR% needs 5 bars, then = mean(TR/close) — causal", atr[3] is None and atr[4] is not None and abs(atr[5] - sum([(max(hs[i], cs_[i-1]) - min(ls[i], cs_[i-1])) / cs_[i] for i in range(1, 6)] + [(hs[0]-ls[0])/cs_[0]]) / 6) < 1e-12)
    hw = [101, 102, 101, 104, 101, 101]; lw = [99, 98, 99, 96, 99, 99]; cw = [100] * 6        # true range / close: 2 %, 4 %, 2 %, 8 %, 2 %, 2 %
    ww = wiggle_pct(hw, lw, cw, window=3)
    lw_ = wiggle_pct(hw, lw, cw, min_n=1)
    chk("THE WINDOWED WIGGLE BY HAND (window 3): none before 3 candles; then the median of the last three - 2 % (2, 4, 2), 4 % (4, 2, 8), 2 % (2, 8, 2), 2 % (8, 2, 2); the lifetime median, by contrast, 3 % at the 4th (2, 4, 2, 8) and 2 % at the 6th",
        ww[:2] == [None, None] and [round(x, 9) for x in ww[2:]] == [0.02, 0.04, 0.02, 0.02] and round(lw_[3], 9) == 0.03 and round(lw_[5], 9) == 0.02, str((ww, lw_)))
    bad_w = []
    for nm in ("swingsatr63", "swingswig1", "swingswig0"):
        try:
            parse(nm)
            bad_w.append(None)
        except ValueError as ex:
            bad_w.append(str(ex))
    chk("THE WINDOW IN THE NAME: swingswig63 = the wiggle over the last 63 candles, swingswig = lifetime; sweffwig63gwig20 carries both windows; a window on the ATR or under 2 candles refused",
        parse("swingswig63")["swin"] == 63 and parse("swingswig")["swin"] is None and parse("sweffwig63gwig20")["swin"] == 63 and parse("sweffwig63gwig20")["gwin"] == 20
        and all(bad_w), str(bad_w))
    # with no trades (no VWAP) is passed over by the walk - nothing happened - never read as its close
    import random as _r
    rg = _r.Random(5)
    px, cv = 100.0, []
    for t in range(200):
        o = px; c = o * (1 + rg.gauss(0, 0.02)); h = max(o, c) * (1 + abs(rg.gauss(0, 0.006))); l = min(o, c) * (1 - abs(rg.gauss(0, 0.006)))
        cv.append({"date": "d%03d" % t, "t": t, "tEnd": t + 1, "o": o, "h": h, "l": l, "c": c, "vw": None if t in (40, 41, 120) else (o + h + l + c) / 4 * (1 + rg.gauss(0, 0.002))})
        px = c
    rv = chip("swingsvwwig", [2], cv)
    rh = chip("swingswig", [2], cv)
    vws = [c["vw"] for c in cv]
    unit = yardstick("wig", [c["h"] for c in cv], [c["l"] for c in cv], [c["c"] for c in cv])
    want = lines(vws, vws, [(u * 2 if u is not None else None) for u in unit])
    chk("THE VWAP INPUT: the zigzag on each candle's VWAP, three no-trade candles passed over, its turn size from the real ranges (= the highs-and-lows chip's)",
        parse("swingsvwwig") == {"entry": "swings", "basis": "vw", "sunit": "wig", "gunit": None, "swin": None, "gwin": None} and rv["meta"].get("vwap") is True and rv["meta"]["size"]["thr"] == unit[rv["meta"]["size"]["at"] - 1] * 2
        and rv["cols"]["zig"] == want["zig"] and rv["cols"]["zig"] != rh["cols"]["zig"] and len(want["piv"]) > 5)
    rcl = chip("swingsclwig", [2], cv)
    chk("THE CLOSES INPUT: its open swing's size is the real ranges' wiggle at its own extreme, as the highs-and-lows chip's is at its own",
        rcl["meta"]["size"]["thr"] == unit[rcl["meta"]["size"]["at"] - 1] * 2 and rh["meta"]["size"]["thr"] == unit[rh["meta"]["size"]["at"] - 1] * 2, str((rcl["meta"]["size"], rh["meta"]["size"])))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
