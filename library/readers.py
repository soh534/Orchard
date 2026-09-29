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


ENTRIES = ("swbreak", "swturn")                    # the readers of the swings
SIDES = ("", "both", "short")
STOP_KINDS = ("trail", "fixed", "swing", "time")
STOP_UNITS = ("atr", "wig", "pct")
GRAMMAR = "sw(break|turn)[both|short][cl][atr|wig][swing|time|(trail|fixed)(atr|wig|pct)][re][trend][late|lateday][bb][rng][sme][smr][alb][sit][memo]"


def parse(name):
    """'swturnwigtrailatr' -> entry swturn, sunit wig, stop trail, stunit atr; the side, the basis and the unit are read first, then the
    stop and its unit, then the options in their fixed order (re, trend, late, bb, rng, sme, smr, alb, sit, memo)."""
    e, rest = _sw.entry_of(name, ENTRIES)
    side = ""
    for sd in ("both", "short"):
        if rest.startswith(sd):
            side, rest = sd, rest[len(sd):]
            break
    basis, sunit, rest = _sw.basis_unit(rest)
    stop = stunit = ""
    for st in STOP_KINDS:
        if rest.startswith(st):
            stop, rest = st, rest[len(st):]
            break
    if stop in ("trail", "fixed"):
        for u in STOP_UNITS:
            if rest.startswith(u):
                stunit, rest = u, rest[len(u):]
                break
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
    return {"entry": e, "side": side, "sunit": sunit, "stop": stop, "stunit": stunit, "re": re, "late": late, "trend": trend, "bb": bb, "rng": rng, "basis": basis, "sme": sme, "smr": smr, "alb": alb, "sit": sit, "memo": memo}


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


def apply_stop(raw, closes, kind, dist, sw, bars, opens=None, lows=None, rule_fills=None, side=1, highs=None, gated=None, reenter=False, small_leg=None, after_loss=False, events_break=False, refused=None, real=None, memo=False, memo_ref=None, tail=None, entry_day="close"):
    """A STOP over an entry rule's state, as a RESTING ORDER, for ONE SIDE of the book (side +1 = the long
    taken while the state is +1, side -1 = the short while it is -1; the bidirectional reader). The stop is LIVE FROM
    THE FILL (the bracket goes in with the entry): placed from the entry fill - trailing = the running HIGH
    since the fill (the running low for a short) less / plus the distance, as IBKR's trailing stop trails (
    on the entry bar only the close is surely after a level fill, the bar's extreme after an open fill), fixed = the fill less / plus the distance,
    swing = the last confirmed swing low (long) / high (short) - and judged on the ENTRY BAR itself as far as a daily bar can
    order it: an entry at the open leaves the whole bar after it, so the bar's low (high) decides; an entry at a level inside
    the bar is judged by the CLOSE, the last print; a low beyond the stop with the close back above it is left to the next bar.
    From the next bar on: the level in force during a bar is set by the bars before it; it fills at the level when the low
    (high) touches it, at the open when the bar opens through it. The rule's own exit is a resting order too (rule_fills); when
    both would fill on one bar the one reached FIRST fills - the higher for a long (the way down), the lower for a short (the
    way up); at one price the rule's own exit is the one named. The time stop leaves at the close of its bar. Having left early,
    the position stays flat until the rule's next fill on this side. Returns (the POSITION per bar: side while in at the close,
    0 otherwise; the level per bar; the FILLS in time order: [(bar, "in" | "out", price, why)], why = "entry" | "re-entry" (an
    "in": what opened it) | "signal" (the rule's own exit) | "stop" | "time" | "turn"; the resting RE-ENTRY level per bar while one waits). RE-ENTRY (
    `reenter`): a stop-out leaves a resting entry at the stop-out price, in force from the next bar - the price coming back
    through it fills it (at the level, at the open through it), the stop restarts from that fill; the rule's next fill cancels
    it and the reader waits for a turn entry again. THE LEG RULE: the re-entry lives only while the swing's leg, as known at the previous close (the last
    pivot confirmed before the bar: a low = up, a high = down), runs with the side - against it the resting entry is cancelled
    and none is placed. THE RE-ENTERED POSITION LEAVES WITH ITS SWING: a position a
    re-entry opened rests a sell at the confirmation level of the running high (a buy at the running low's, for a short) beside
    its stop; the bar that confirms the swing's end fills it there (at the open through it), the one reached first of the two
    fills; a position still held after the leg turned leaves at the next open. Its fill is why = "turn". AFTER A LOSS, ENTER
    ONLY ON A BREAK (`after_loss`): once a trade on this side has not paid (break-even counts), the side's
    next entry must be a BREAK - through the last confirmed swing high (low, for a short) as known at the previous close. A rule
    entry whose fill already sits beyond that level passes; otherwise it is refused (recorded in `refused`) and an order rests at
    the level, re-placed as it moves, until the rule's next fill; a losing stop-out rests that break order instead of a
    re-entry at the stop-out price. A winning trade returns the side to normal. `events_break`: the rule's entries are breaks
    already (the break reader), so only the re-entry changes. A break entry's fill is why = "break"."""
    N = len(closes); pos = [0] * N; stopA = [None] * N; fl = []; restA = [None] * N; rest = None
    rule_fills = rule_fills or {}; gated = gated or set()
    sgn = 1 if side > 0 else -1
    beyond = (lambda v, L: v <= L) if sgn > 0 else (lambda v, L: v >= L)
    inpos, entry_i, best, lvl, fixed_lvl = False, None, None, None, None
    in_next_open_done = None                                       # the bar a deferred entry landed on (under -all it is not deferred again)
    in_next_open = None                                            # ENTRY-NEXT-OPEN (2026-09-30): a level fill deferred to the next bar's open - holds the entry's name until then
    out_next_open = None                                           # THE TRADABLE ENTRY DAY (2026-09-30, entry_day next-open): the level fill's bar closed beyond an exit - sold at the next bar's open; holds the exit's name until then
    dist_at = (lambda i: (dist[i - 1] if i >= 1 else None)) if isinstance(dist, list) else (lambda i: dist)   # THE UNIT PLACED AT THE PREVIOUS CLOSE (2026-09-24, the Books foundation): the stop's distance on bar i is the unit as of bar i - 1 - what an order resting from that close can carry; the swing's threshold already reads it so (_sw.pivots)
    leg = [0] * N                                                  # THE LEG as known at the previous close: +1 from the bar after a low was confirmed, -1 after a high, 0 before the first pivot
    endl = [None] * N                                              # THE SWING'S END: the confirmation level of the pivot against the side, on the bar that confirmed it
    for v in (sw["piv"] if sw else []):
        for j in range(v["conf"] + 1, N):
            leg[j] = -1 if v["hi"] else 1
        if (v["hi"] and sgn > 0) or (not v["hi"] and sgn < 0):
            endl[v["conf"]] = v["lvl"]
    re_pos = False                                                 # the open position was opened by a re-entry
    floor = None; prev_buy = None
    fl_ = lambda v: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
    entry_px = None; lost = False; armed = False                   # AFTER A LOSS: the last trade's result on this side; a break order pending
    memo_on = False; memo_legs = []; memo_lvl = None
    leg_end = {}                                                   # bar -> (the length of the leg WITH the side that a pivot confirmed on that bar - a high's up-leg for a long, from the low pivot before it - as a fraction of its start; whether a PLAIN TURN would have paid on it: in at the low's confirmation fill, out at the high's)
    run = (sw.get("run") if sw else None) or []
    if sw and memo:
        pv = sorted(sw["piv"], key=lambda v: v["conf"])
        for k_, v in enumerate(pv):
            if (v["hi"] and sgn > 0) or (not v["hi"] and sgn < 0):
                prev_ = next((u for u in reversed(pv[:k_]) if u["hi"] != v["hi"]), None)
                if prev_ is not None and prev_["px"]:
                    fin, fout = rule_fills.get(prev_["conf"]), rule_fills.get(v["conf"])
                    paid = (fin is not None and fout is not None and (fout - fin) * sgn > 0)
                    leg_end[v["conf"]] = (abs(v["px"] / prev_["px"] - 1), paid)
    def blevel(i):                                                 # the break level in force on bar i: the last confirmed swing high (low) as known at the previous close
        return ((sw["ph"][i - 1] if sgn > 0 else sw["pl"][i - 1]) if (sw and i >= 1) else None)
    def turn_exit(i, o):                                           # the re-entered position's exit on bar i: (price, "turn") or None
        if not re_pos:
            return None
        if leg[i] != sgn:
            return (o, "turn")                                     # the swing ended before this bar - out at the open
        if endl[i] is not None:
            return ((o if beyond(o, endl[i]) else endl[i]), "turn")   # the confirming bar: at the level, at the open through it
        return None
    for i in range(N):
        if i & 2047 == 0:
            _sw.tick(i, N)
        p = closes[i]; r = raw[i]
        if rest is not None and leg[i] != sgn:
            rest = None                                            # THE LEG RULE: the swing runs against the side - the resting re-entry is cancelled
        if in_next_open == "re-entry" and leg[i] != sgn:
            in_next_open = None                                    # THE LEG RULE reaches a re-entry deferred to this open too (2026-09-30): the bar that reached its level turned the swing - no re-entry
        if rest is not None and small_leg is not None and small_leg[i] != sgn:
            rest = None
        if p is None:
            pos[i] = side if inpos else 0
            continue
        o = opens[i] if opens is not None and opens[i] is not None else p
        x = (lows[i] if lows is not None and lows[i] is not None else p) if sgn > 0 else (highs[i] if highs is not None and highs[i] is not None else p)   # the adverse extreme of the bar
        fav = (highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p)   # the favourable extreme of the bar
        so, sx, sfav = o, x, fav
        if real is not None:
            ro, rh, rl = real[0][i], real[1][i], real[2][i]
            so = ro if ro is not None else o
            sx = ((rl if rl is not None else x) if sgn > 0 else (rh if rh is not None else x))
            sfav = ((rh if rh is not None else fav) if sgn > 0 else (rl if rl is not None else fav))
        rest_live, armed_live = rest, armed                        # THE ORDERS ON THE BOOK DURING THIS BAR: placed by the previous close; a turn this bar's close confirms cancels them AFTER the bar (an order the bar reached has filled), and the reader waits for a turn entry again
        if i in rule_fills:
            rest = None                                            # the re-entry: the rule's fill cancels it (the leg rule has, from the next bar, anyway); THE BREAK ORDER IS NOT CANCELLED BY A TURN - it rests from the loss until an entry
        memo_judged = False                                        # the leg's verdict is given once per bar, after the bar's fills (a resting order fills at the open before anything the close reveals)
        memo_lvl = None
        if memo_on and memo_legs and i >= 1 and i - 1 < len(run):  # the memo level on this bar: the running low (high, for a short) as of the previous close, plus the losing legs' average - it moves down with every lower low, and stays from a confirmed low until the leg turns
            base = run[i - 1][2] if sgn > 0 else run[i - 1][1]
            if base is not None:
                memo_lvl = base * (1 + sgn * sum(memo_legs) / len(memo_legs))
        if inpos:
            cands = []
            deferred, out_next_open = out_next_open, None
            if deferred:
                cands.append((so, deferred))                       # the sale deferred from the level-fill entry bar: at this bar's open, whatever else the bar does
            if kind == "time":
                if bars and i - entry_i >= bars:
                    cands.append((p, "time"))                      # time: leaves at the close
            elif lvl is not None:
                stopA[i] = lvl                                     # the level in force during this bar
                if beyond(so, lvl):
                    cands.append((so, "stop"))                     # opened through the stop: filled at the open
                elif beyond(sx, lvl):
                    cands.append((lvl, "stop"))                    # traded at the stop: filled at the level
            if r != side:
                cands.append((rule_fills.get(i, p), "signal"))     # the rule's own exit, at its resting level (or the close for a rule without one)
            te = turn_exit(i, o)
            if te is not None:
                cands.append(te)                                   # THE SWING'S END: the re-entered position leaves with its swing
            if cands:
                px = max(cd[0] for cd in cands) if sgn > 0 else min(cd[0] for cd in cands)   # the level reached first: the higher on the way down, the lower on the way up
                why = "signal" if (px, "signal") in cands else next(cd[1] for cd in cands if cd[0] == px)
                if real is not None and any(cd[1] == "stop" for cd in cands):   # in the closes view every other exit is decided AT THE CLOSE; a stop that triggers during the day came first
                    px, why = next(cd for cd in cands if cd[1] == "stop")
                if deferred:
                    px, why = so, deferred                         # THE DEFERRED SALE IS THE OPEN'S (2026-09-30): decided at yesterday's close, it is the first print of the bar - a level above the open was never reached before it
                inpos = False; fl.append((i, "out", px, why)); pos[i] = 0
                lost = (px - entry_px) * sgn <= 0                  # the trade's result: a trade that did not pay counts as a loss
                if memo:
                    memo_judged = True
                    if i in leg_end:                               # the trade's leg completed with its exit (a turn exit): a losing LEG joins the memo and keeps it on, a paying leg closes it - whatever this trade's own result (a memo entry can lose on a paying leg by entering late: not evidence)
                        if leg_end[i][1]:
                            memo_on, memo_legs = False, []
                        else:
                            memo_on = True; memo_legs.append(leg_end[i][0])
                    elif lost:                                     # a stop-out before the leg ended: the memo opens (or stays), and the leg is judged when its end confirms
                        memo_on = True
                    else:
                        memo_on, memo_legs = False, []
                if after_loss and lost:
                    armed = True                                   # AFTER A LOSS (any exit): the break order rests at the last confirmed high from the next bar until an entry; no re-entry at the stop-out price - only a break gets back in
                if reenter and why == "stop" and not (memo and lost) and not (after_loss and lost):   # under the memo a losing stop-out rests nothing: the memo level is the only way back in
                    prev_buy = entry_px if lost else None
                    rest = (max(px, entry_px) if sgn > 0 else min(px, entry_px))
                if not (why != "time" and opens is not None and opens[i] is not None and abs(px - opens[i]) < 1e-12):
                    continue                                       # an exit inside the bar or at its close: nothing else fills today
                inpos = False                                      # AN EXIT AT THE OPEN LEAVES THE WHOLE BAR TO THE RESTING ORDERS (found on AAPL 2018-10-24 once re-entries could fill on a turn's bar: the re-entered position left at the open the up-turn's own buy filled at - the same price, the same moment - and the buy was skipped): fall through to the entry section, whose orders are the ones placed by the previous close
            if inpos:                                           # the position held through the bar (an exit at the open fell through, and reaches the entry section below)
                ext = sfav if real is not None else ((highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p))
                if (ext > best) if sgn > 0 else (ext < best):
                    best = ext
                if kind == "trail":
                    d = dist_at(i); lvl = best * (1 - sgn * d) if d is not None else lvl
                elif kind == "fixed":
                    lvl = fixed_lvl
                elif kind == "swing":
                    lvl = sw["pl"][i] if sgn > 0 else sw["ph"][i]
                lvl = fl_(lvl)
                pos[i] = side
                continue
        pe = None; re_pos = False; brk_in = False; memo_in = False
        if in_next_open is not None and not inpos:                 # ENTRY-NEXT-OPEN: the buy deferred from a level fill - at this bar's open, an open fill (the stop live from it)
            pe = o; re_pos = in_next_open == "re-entry"; brk_in = in_next_open == "break"; memo_in = in_next_open == "memo"
            if re_pos:
                rest = None
            in_next_open = None; in_next_open_done = i
        elif memo_on and memo_lvl is not None:                     # THE MEMO LEVEL rests from the previous close: filled at it, or at the open through it
            restA[i] = memo_lvl
            if (o >= memo_lvl) if sgn > 0 else (o <= memo_lvl):
                pe = o
            elif (fav >= memo_lvl) if sgn > 0 else (fav <= memo_lvl):
                pe = memo_lvl
            if pe is not None:
                memo_in = True
        if memo_on and i in rule_fills and r == side and pe is None:   # under the memo a turn is not bought: the entry waits at the level (hollow mark, stem to it)
            if memo_ref is not None:
                memo_ref.append((i, memo_lvl, side))
        elif pe is None and i in rule_fills and r == side and i not in gated:       # the rule's fill on this side: a fresh entry at it (unless a gate refused it); the stop is placed from it and is LIVE FROM THE FILL
            bl = blevel(i)
            if after_loss and lost and not events_break and not (bl is not None and ((rule_fills[i] >= bl) if sgn > 0 else (rule_fills[i] <= bl))):
                armed = True                                       # AFTER A LOSS: a turn is not enough - the entry waits for the break
                if refused is not None:
                    refused.append((i, bl, side))
                if armed_live and bl is not None:
                    restA[i] = bl                                  # the break order was on the book during this bar
                    if (fav >= bl) if sgn > 0 else (fav <= bl):
                        pe = bl; armed = False; brk_in = True      # the refused turn's own bar ran on to the break level: the order resting there filled, on this bar
            elif armed_live and bl is not None:
                restA[i] = bl; pe = o if ((o >= bl) if sgn > 0 else (o <= bl)) else bl; armed = False; brk_in = True   # the turn's fill passes the break level, so the break order - resting below it - was reached first (at the open when the open is through both)
            else:
                pe = rule_fills[i]
        elif pe is None and armed_live:                            # THE BREAK ORDER: at the last confirmed high (low) known at the previous close, filled when the bar goes through it - whatever the close then confirms
            bl = blevel(i)
            if bl is not None:
                restA[i] = bl
                if (o >= bl) if sgn > 0 else (o <= bl):
                    pe = o
                elif (fav >= bl) if sgn > 0 else (fav <= bl):
                    pe = bl
                if pe is not None:
                    armed = False; brk_in = True
        elif pe is None and rest_live is not None:                 # RE-ENTRY: the resting entry at the stop-out price, filled when the bar comes back through it - whatever the close then confirms
            restA[i] = rest_live
            if (o >= rest_live) if sgn > 0 else (o <= rest_live):
                pe = o                                             # opened through it: filled at the open
            elif (fav >= rest_live) if sgn > 0 else (fav <= rest_live):
                pe = rest_live                                     # reached inside the bar: filled at the level
            if pe is not None:
                rest = None; re_pos = True
        if pe is not None and ((abs(pe - o) >= 1e-12 and entry_day in ("open-only", "entry-next-open")) or (entry_day == "entry-next-open-all" and in_next_open_done != i)):   # A LEVEL FILL under the open readings (2026-09-30): not taken, or taken at the next open; under -all a gap-open fill is deferred too (every entry a market-on-open the morning after the level was reached)
            if entry_day in ("entry-next-open", "entry-next-open-all"):
                in_next_open = "re-entry" if re_pos else "break" if brk_in else "memo" if memo_in else "entry"
            pe = None; re_pos = False; brk_in = False; memo_in = False
        if pe is not None:
            floor = prev_buy if re_pos else None                   # only a re-entry after a LOSS carries the floor; a fresh entry has none
            armed = False                                          # an entry of any kind consumes the pending break order
            inpos, entry_i, best, entry_px = True, i, pe, pe
            fl.append((i, "in", pe, "re-entry" if re_pos else "break" if brk_in else "memo" if memo_in else "entry"))   # the fill says what opened it: the rule, the resting re-entry, the break after a loss, or the memo level
            d0 = dist_at(i) if kind in ("trail", "fixed") else None
            lvl = (pe * (1 - sgn * d0) if d0 is not None else None) if kind in ("trail", "fixed") else (sw["pl"][i] if sgn > 0 else sw["ph"][i]) if kind == "swing" else None
            lvl = fl_(lvl)
            fixed_lvl = lvl if kind == "fixed" else None
            stopA[i] = lvl
            at_open = abs(pe - o) < 1e-12
            judge_low = at_open or entry_day == "low"              # WITHOUT THE BEND (2026-09-30): entry_day "low" judges a level fill by the bar's low too - the pessimistic bound of the stop live from the fill; "close" is the study's convention
            hit = None                                             # THE EXACT ENTRY DAY: a callable entry_day is an oracle over the day's minutes - was the stop touched after the fill? True / False / None (unknown: the close judges)
            if not at_open and callable(entry_day) and lvl is not None:
                hit = entry_day(i, pe, lvl)
            ec = []                                                # THE ENTRY BAR: an open fill leaves the whole bar after it (the extreme decides); a level fill is judged by the close, the last print
            if lvl is not None and (hit if hit is not None else (beyond(x, lvl) if judge_low else beyond(p, lvl))):
                ec.append(((so if (at_open and beyond(so, lvl)) else lvl), "stop"))   # the level - or the open when the bar opened through it (a re-entry's floor above a gap-down landing, 2026-09-30)
            if re_pos and endl[i] is not None and (beyond(x, endl[i]) if judge_low else beyond(p, endl[i])):
                ec.append(((so if (at_open and beyond(so, endl[i])) else endl[i]), "turn"))   # the re-entry filled on the very bar that ended its swing (CVNA 2023-12-26): out at the confirmation level - or at the open when the bar opened through it (2026-09-30)
            if (memo_in or brk_in or in_next_open_done == i) and r != side and i in rule_fills and (beyond(x, rule_fills[i]) if judge_low else beyond(p, rule_fills[i])):   # ... or a deferred entry landing on the very bar that confirmed the turn against it (2026-09-30)
                ec.append((rule_fills[i], "signal"))               # the memo level or the break order filled on the very bar that confirmed the turn against the side (AAPL 2020-03-03): the turn's resting sell takes it out the same day
            if ec and not at_open and entry_day in ("next-open", "close-price"):   # THE TRADABLE READINGS (2026-09-30): the CLOSE judged a level fill, so the sale is priced where a price still existed - EVERY exit of that bar (the stop, the swing's end, the signal), not the stop alone: their levels were passed before the close said so
                why_ = (max(ec) if sgn > 0 else min(ec))[1]        # the exit the bar names: the one reached first
                if entry_day == "close-price":
                    ec = [(p, why_)]                               # at the close's own price (a market-on-close)
                else:
                    ec = []; out_next_open = why_                  # at the next bar's open (paper today)
            if ec:
                px, why = max(ec) if sgn > 0 else min(ec)          # the one reached first: the higher for a long
                inpos = False; fl.append((i, "out", px, why))
                lost = (px - entry_px) * sgn <= 0
                if memo:
                    memo_judged = True
                    if i in leg_end:
                        if leg_end[i][1]:
                            memo_on, memo_legs = False, []
                        else:
                            memo_on = True; memo_legs.append(leg_end[i][0])
                    elif lost:
                        memo_on = True
                    else:
                        memo_on, memo_legs = False, []
                if after_loss and lost:
                    armed = True
                if reenter and why == "stop" and not (memo and lost) and not (after_loss and lost):
                    prev_buy = pe if lost else None
                    rest = (max(lvl, pe) if sgn > 0 else min(lvl, pe))   # a same-day stop-out rests its re-entry too, at the stricter of the fill and the stop
            if inpos and kind == "trail":                          # the trail after the entry bar: from the bar's extreme when the fill was the open (the whole bar after it), else from the close (the one print surely after the fill)
                fav = (highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p)
                ext = (fav if at_open else p) if lvl is not None else p
                if (ext > best) if sgn > 0 else (ext < best):
                    best = ext
                d0 = dist_at(i)
                lvl = fl_(best * (1 - sgn * d0) if d0 is not None else lvl)
        if memo and memo_on and not inpos and i in leg_end and not memo_judged:
            if leg_end[i][1]:
                memo_on, memo_legs = False, []
            else:
                memo_legs.append(leg_end[i][0])
        pos[i] = side if inpos else 0
    if tail is not None:                                           # THE STATE AT THE LAST CLOSE (the Books foundation, 2026-09-24): what orders_after reads to place the next bar's orders
        piv_ = sw["piv"] if sw else []
        tail.append({"inpos": inpos, "entry_px": entry_px, "best": best, "lvl": lvl, "stop": kind or "", "dist": dist_at(N), "rest": rest, "re_pos": re_pos, "floor": floor,
                     "prev_buy": prev_buy, "armed": armed, "leg_next": ((-1 if piv_[-1]["hi"] else 1) if piv_ else 0), "in_next_open": in_next_open})
    return pos, stopA, fl, restA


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


def position(raw, rfills, side, gated=None):
    """The POSITION a reader holds from its state and its fills, with no stop: side +1 = long while the state is +1, -1 = short
    while it is -1, 0 = both (the state itself, a stop-and-reverse at every fill). Flat until the first fill. A bar in `gated`
    (an entry a gate refused) leaves the position flat: the rule's exit still happens there, no entry does. Returns
    (pos, the fills in time order [(bar, "in" | "out", price, why)])."""
    N = len(raw); pos = [0] * N; fl = []; cur = 0; gated = gated or set()
    for i in range(N):
        if i in rfills:
            want = raw[i] if (side == 0 or raw[i] == side) else 0
            new = (cur if want == cur else 0) if i in gated else want   # a refused event in the direction ALREADY HELD changes nothing (the break reader emits successive same-direction events); a refused event the other way still closes the position, it only opens none
            if cur != 0 and new != cur:
                fl.append((i, "out", rfills[i], "signal"))
            if new != 0 and new != cur:
                fl.append((i, "in", rfills[i], "entry"))
            cur = new
        pos[i] = cur
    return pos, fl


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


def orders_after(name, ps, cands, state=None, entry_day=None):
    """THE ALPHA'S ORDERS (2026-09-24, the Books foundation; the field's word for the stage): the resting orders for the bar AFTER the
    last one given, from the reader's state at that close - what the trader places overnight, what the chart draws as its resting
    levels, what the sim fills. v1 speaks the flagship family only: swing turn, long, a unit, an optional trailing or fixed stop,
    re-entry; every other token is refused (no silent fallback). An order: {"side": BUY | SELL, "type": STP | TRAIL | MOO, "level":
    the price (STP: the stop price; TRAIL: the level in force from this close; a child's None = from its parent's fill), "pct": the
    distance as a fraction of price (TRAIL / a fixed child), "floor": a price the stop never sits below (a re-entry after a loss),
    "why": turn | re-entry | trail | fixed | turn-exit | swing-end, "children": the orders attached to a BUY, live from its fill}.
    A held position carries its stop and the swing's own exit (the running high's confirmation level) - one cancels the other; a
    re-entered position whose swing turned down at this close leaves at the open (MOO) and the next turn's buy rests beside it."""
    q = parse(name)
    if q["entry"] != "swturn" or q["side"] not in ("", "long") or q["basis"] == "cl" or q["late"] or q["stop"] not in ("", "trail", "fixed") or any(q[t] for t in ("alb", "sit", "memo", "rng", "bb", "trend", "sme", "smr")):
        raise ValueError("orders_after: v1 speaks the flagship family only (swing turn, long, a unit, a trailing or fixed stop, re-entry): %r" % name)
    if not ps or float(ps[0]) == 0:
        raise ValueError("orders_after: auto k is not an order (the rung is chosen bar by bar)")
    if not cands:
        return []
    tail = []
    reading = EXECUTABLE if entry_day is None else entry_day        # THE ONE READING (2026-09-30): the model the book follows is the chart's; a study may name another
    fam = family(name, ps, cands, tail=tail, entry_day=reading)
    T = tail[0]; run = (T.get("sw") or {}).get("run") or []
    if state is not None:                                                    # THE MODEL'S POSITION AT THIS CLOSE (2026-09-29): what the paper book must hold too - it follows at the next open where reality parted
        state.append({"inpos": bool(T.get("inpos")), "re_pos": bool(T.get("re_pos"))})
    if not run:
        return []
    d, hiP, loP = run[-1]
    t = fam["meta"].get("thrLast")
    if t is None:
        t = float(ps[0]) / 100.0
    dist = T["dist"]; stop = T["stop"]
    def children(floor):
        ch = []
        if stop == "trail" and dist is not None:
            ch.append({"side": "SELL", "type": "TRAIL", "level": None, "pct": dist, "floor": floor, "why": "trail"})
        elif stop == "fixed" and dist is not None:
            ch.append({"side": "SELL", "type": "STP", "level": None, "pct": dist, "floor": floor, "why": "fixed"})
        return ch
    out = []
    leaving = T["inpos"] and T["re_pos"] and T["leg_next"] == -1     # the re-entered position held past its swing's end: out at the open
    if T["inpos"]:
        if stop in ("trail", "fixed") and T["lvl"] is not None:
            out.append({"side": "SELL", "type": "TRAIL" if stop == "trail" else "STP", "level": T["lvl"], "pct": dist if stop == "trail" else None, "floor": T["floor"], "why": stop})
        if leaving:
            out.append({"side": "SELL", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "swing-end"})
        elif d >= 0 and hiP is not None:
            out.append({"side": "SELL", "type": "STP", "level": hiP * (1 - t), "pct": None, "floor": None, "why": "turn-exit"})
    if reading == "entry-next-open-all" and stop in ("trail", "fixed"):
        kind = T.get("in_next_open")
        if kind == "re-entry" and T["leg_next"] != 1:
            kind = None                                            # THE LEG RULE: the swing turned on the bar that reached the re-entry's level - no market-on-open for it
        if kind and not T["inpos"]:
            re_ = kind == "re-entry"
            ch = children(T["prev_buy"] if re_ else None)
            if d >= 0 and hiP is not None:
                ch.append({"side": "SELL", "type": "STP", "level": hiP * (1 - t), "pct": None, "floor": None, "why": "swing-end" if re_ else "turn-exit"})   # the reader's own exit beside the stop: the running high's confirmation level - the landing day may be the day the swing turns
            out.append({"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "re-entry" if re_ else "turn", "children": ch})
        return out
    if not T["inpos"] or leaving:
        if not T["inpos"] and T["rest"] is not None and T["leg_next"] == 1:
            ch = children(T["prev_buy"])
            if d >= 0 and hiP is not None:
                ch.append({"side": "SELL", "type": "STP", "level": hiP * (1 - t), "pct": None, "floor": None, "why": "swing-end"})   # the re-entered position leaves with its swing: the running high's confirmation level, live from the fill
            out.append({"side": "BUY", "type": "STP", "level": T["rest"], "pct": None, "floor": None, "why": "re-entry", "children": ch})
        elif d <= 0 and loP is not None:
            out.append({"side": "BUY", "type": "STP", "level": loP * (1 + t), "pct": None, "floor": None, "why": "turn", "children": children(None)})
    return out


def fill_orders(orders, bar, held):
    """THE MODEL'S FILLS of one bar's resting orders - apply_stop's fill rule stated over orders, so the sim broker and the backtest
    are one machine (rigged equal below). `held` = None when flat, else {"entry": the fill price}. Returns (fills, held_after) with
    fills = [(side, price, why)] in the bar's own order. The rule: an exit at the open (MOO, or a stop the open is through) leaves
    the bar to the buy orders; of several exits the one reached first fills (the higher, on the way down; the swing's own exit at a
    tie); a buy fills at the open through its level, else at the level; on the entry bar the children are judged by the bar's low
    when the fill was the open (the whole bar came after it), by the close when the fill was the level (the one print surely after
    it); nothing else fills the same bar."""
    o_raw, h, l, c = bar.get("o"), bar.get("h"), bar.get("l"), bar.get("c")
    if c is None:
        return [], held
    o = c if o_raw is None else o_raw; h = c if h is None else h; l = c if l is None else l   # a bar without an open: the position layer reads the close as the open (as apply_stop does); the reader's own fills (a turn, its exit) fill at the level (_sw.fill_up / _sw.fill_down) - real bars carry an open and never see the difference
    fills = []
    if held is not None:
        cands = []
        for od in orders:
            if od["side"] != "SELL":
                continue
            if od["type"] == "MOO":
                cands.append((o, od["why"], True))
            elif od["level"] is not None:
                if od["why"] == "turn-exit" and o_raw is None:        # the reader's own exit on a bar without an open: judged by the low, filled at the level
                    if l <= od["level"]:
                        cands.append((od["level"], od["why"], False))
                elif o <= od["level"]:
                    cands.append((o, od["why"], True))
                elif l <= od["level"]:
                    cands.append((od["level"], od["why"], False))
        if cands:
            moo = [x for x in cands if x[1] == "swing-end" and x[2]]
            if moo:
                px, why, at_open = moo[0]
            else:
                px = max(x[0] for x in cands)
                why = next((x[1] for x in cands if x[0] == px and x[1] == "turn-exit"), next(x[1] for x in cands if x[0] == px))
                at_open = abs(px - o) < 1e-12
            fills.append(("SELL", px, why)); held = None
            if not at_open:
                return fills, held
    if held is None:
        for od in orders:
            if od["side"] != "BUY" or od["type"] not in ("STP", "MOO") or (od["type"] == "STP" and od["level"] is None):
                continue
            if od["type"] == "MOO":
                pe = o                                                # ENTRY AT THE OPEN (2026-09-30): a market-on-open buys the first print; the children live from it
            elif od["why"] == "turn" and o_raw is None:               # the reader's own entry on a bar without an open: judged by the high, filled at the level
                pe = od["level"] if h >= od["level"] else None
            else:
                pe = o if o >= od["level"] else (od["level"] if h >= od["level"] else None)
            if pe is None:
                continue
            fills.append(("BUY", pe, od["why"])); held = {"entry": pe}
            at_open = abs(pe - o) < 1e-12
            ec = []
            for ch in od.get("children") or []:
                if ch["type"] in ("TRAIL", "STP") and ch.get("pct") is not None:
                    lvl = pe * (1 - ch["pct"])
                    if ch.get("floor") is not None:
                        lvl = max(lvl, ch["floor"])
                    if (l <= lvl) if at_open else (c <= lvl):
                        ec.append((min(lvl, o) if at_open else lvl, ch["why"]))   # the level, or the open when the bar opened through it (an open fill under a level already passed: the sale is the open, 2026-09-30)
                elif ch["type"] == "STP" and ch.get("level") is not None:
                    if (l <= ch["level"]) if at_open else (c <= ch["level"]):
                        ec.append((min(ch["level"], o) if at_open else ch["level"], ch["why"]))
            if ec:
                px = max(x[0] for x in ec); why = next(x[1] for x in ec if x[0] == px)
                fills.append(("SELL", px, why)); held = None
            break
    return fills, held


EXECUTABLE = "entry-next-open-all"


def chart(name, ps, cands):
    """THE READER AS THE CHART SHOWS IT (2026-09-30): family under the executable entry-day reading, and the meta says which. The
    boxes, their percents and the curve drawn from them are what an order could have earned. `family`'s own default stays the
    study's reading because orders_after and the simulator still stand on it (the trader's and the mirror's turn, not the chart's)."""
    r = family(name, ps, cands, entry_day=EXECUTABLE)
    r["meta"]["entryDay"] = EXECUTABLE
    return r


def family(name, ps, cands, tail=None, entry_day="close"):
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
    if q["stop"] or q["alb"] or q["memo"]:                                    # AFTER A LOSS lives in the position layer (the one place that knows a trade's result): with no stop the positions go through it too, the rule's own exit the only one
        st = q["stop"] or None
        k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
        su = _sw.yardstick(q["stunit"], Hr, Lr, cl) if q["stunit"] in ("atr", "wig") else None
        dist = [(v * k2 if v is not None else None) for v in su] if su is not None else (k2 / 100.0 if q["stunit"] == "pct" else None)
        stopA = [None] * len(cl)
        for sd in sides:                                          # the stop applies per side; the sides never hold at once
            p_, sa, fl, ra = apply_stop(raw, cl, st, dist, sw, int(k2) if st == "time" else None, entry_day=entry_day, opens=opens, lows=L if hasHL else None, rule_fills=rfills, side=sd, highs=H if hasHL else None, gated=gated, reenter=q["re"], real=((ropens, Hr, Lr) if (q["basis"] == "cl" and real_hl) else None), small_leg=small_leg, after_loss=q["alb"], events_break=q["entry"] == "swbreak", refused=alb_ref, memo=q["memo"], memo_ref=memo_ref, tail=tail)
            for i in range(len(cl)):
                if p_[i]:
                    pos[i] = p_[i]
                if sa[i] is not None:
                    stopA[i] = sa[i]
                if ra[i] is not None:                                  # RE-ENTRY: the resting level joins the wait column (the dotted stair)
                    if wait is None:
                        wait = [None] * len(cl)
                    wait[i] = ra[i]
            reN += sum(1 for f in fl if f[1] == "in" and f[3] == "re-entry")
            lists.append([(f, sd) for f in fl])
        if not st:
            stopA = None
        if q["alb"]:
            meta["alb"] = True; meta["albSkipped"] = len(alb_ref); meta["albBreaks"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "break")
        if q["memo"]:
            meta["memo"] = True; meta["memoWaited"] = len(memo_ref); meta["memoEntries"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "memo")
        if st:
          meta.update({"stop": st, "stopUnit": q["stunit"], "stopK": k2, "stopLast": _sw.last_value(dist) if isinstance(dist, list) else dist})
        if q["re"]:
            meta["re"] = True; meta["reentries"] = reN
    else:
        for sd in sides:
            p_, fl = position(raw, rfills, sd if side != "both" else 0, gated)
            for i in range(len(cl)):
                if p_[i]:
                    pos[i] = p_[i]
            lists.append([(f, (f[2] and (raw[f[0]] if side == "both" else sd))) for f in fl])
            if side == "both":
                break
    tagged = merge_fills([[f for f, _ in L] for L in lists])
    sideAt = {}
    for L in lists:                                              # the side of each "in", by identity of the fill
        for f, sd in L:
            if f[1] == "in":
                sideAt[(f[0], f[2])] = (raw[f[0]] if side == "both" else sd)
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
    r = family("swbreak", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swbreak family: one ▲ mark at bar 5, one OPEN trade rect from bar 5", [(m["t"], m["dir"]) for m in r["marks"]] == [(5, "up")] and len(r["rects"]) == 1 and r["rects"][0]["a"] == 5 and r["rects"][0]["why"] == "open")
    chk("swing spec names: entry + the swing's unit + the stop + the stop's unit; the old break+trail name is no spec",
        parse("swturnwigtrailatr") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "atr", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and parse("swbreak") == {"entry": "swbreak", "side": "", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False}
        and parse("swturnatrswing") == {"entry": "swturn", "side": "", "sunit": "atr", "stop": "swing", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and _sw.parse("swingswig")["entry"] == "swings" and parse("swturnbothwigtrailatr")["side"] == "both" and parse("swbreakshort") == {"entry": "swbreak", "side": "short", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and in_family("swturnbothclwigtrailwigretrendlatedaybbrng") and in_family("swingsclwig") and not in_family("swingswigtrailwig") and not in_family("swturnwigtrail") and not in_family("swbreakwigrngbb") and not in_family("swturntimere") and not in_family("swturnwiglegroom") and not in_family("swturnleg") and parse("swturnwigfixedpctre")["re"] is True and not in_family("swturntimere") and not in_family("swturnre") and not in_family("swturnroom") and not in_family("swturnwigroombrk") and not in_family("swtrail") and not in_family("swtrailatr"))
    rt = family("swturn", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    R = lambda x: round(x, 4)
    chk("swing turn as resting orders: in at bar 1 at the low's level 108.9 (99 x 1.1), out at bar 3 at the high's level 108.9 (121 x 0.9), in again at bar 5 at 117.7 (107 x 1.1); marks at the fills",
        rt["cols"]["sig"] == [0, 1, 1, 0, 0, 1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in rt["rects"]] == [(1, 3, 108.9, 108.9, "signal"), (5, 5, 117.7, 130, "open")] and [(m["t"], m["dir"], R(m["v"])) for m in rt["marks"]] == [(1, "up", 108.9), (3, "down", 108.9), (5, "up", 117.7)], str(rt["cols"]["sig"]) + str(rt["rects"]))
    gap = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 112, "h": 114, "l": 111, "c": 113}, {"o": 113, "h": 121, "l": 112, "c": 121}]   # bar 1 opens at 112, above the 110 level: a gap up
    rg = family("swturn", [10], gap)
    chk("a buy that gaps through its level fills at the open: 112, not 110", rg["cols"]["sig"][1] == 1 and R(rg["rects"][0]["p0"]) == 112, str(rg["rects"]))
    rb = family("swbreak", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swing break on the touch: the 121 high confirmed at bar 3 is the level; bar 5 touches it (130) and fills AT 121, not at the 130 close",
        rb["cols"]["sig"] == [0, 0, 0, 0, 0, 1] and [(x["a"], R(x["p0"]), x["why"]) for x in rb["rects"]] == [(5, 121, "open")], str(rb["rects"]))
    wide = [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)] + [{"o": 131, "h": 140, "l": 90, "c": 100}]   # bar 6 touches the 121 high (long since bar 5) AND the 107 low: the low sells
    rw_ = family("swbreak", [10], wide)
    chk("the break's exit on the touch of the last confirmed low: bar 6 low 90 <= 107 -> out at 107 (opened above it)", rw_["cols"]["sig"][6] == 0 and R(rw_["rects"][0]["p1"]) == 107, str(rw_["rects"]))
    dip = [100, 111, 121, 113, 125, 112]                 # the low@0 confirms at bar 1 (111 >= 110); 121 is never confirmed (113 > 108.9); the high@4 (125) confirms at bar 5 (112 <= 112.5): turn = [-1, 1, 1, 1, 1, -1]
    dc = [{"h": v, "l": v, "c": v} for v in dip]
    r_tr = family("swturntrailpct", [10, 5], dc)
    chk("trailing stop 5 %: the entry fills at the 110 level (100 x 1.1), the stop is placed from it at 104.5 and the entry bar's 111 close lifts it to 105.45 for bar 2; the 121 high lifts it to 114.95 for bar 3; bar 3 opens at 113 through it - filled at the open; no re-entry while the rule stays +1",
        r_tr["cols"]["sig"] == [0, 1, 1, 0, 0, 0] and abs(r_tr["cols"]["stop"][1] - 104.5) < 1e-9 and abs(r_tr["cols"]["stop"][2] - 105.45) < 1e-9 and abs(r_tr["cols"]["stop"][3] - 114.95) < 1e-9 and r_tr["cols"]["stop"][4] is None and [(x["a"], x["b"], R(x["p0"]), x["p1"]) for x in r_tr["rects"]] == [(1, 3, 110, 113)] and r_tr["meta"]["stop"] == "trail" and abs(r_tr["meta"]["stopLast"] - 0.05) < 1e-12, str(r_tr["cols"]) + str(r_tr["rects"]))
    wk = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111, "l": 105, "c": 111}, {"o": 115, "h": 121, "l": 118, "c": 121}, {"o": 120, "h": 122, "l": 112, "c": 119}, {"o": 118, "h": 119, "l": 116, "c": 117}]
    r_wk = family("swturntrailpct", [10, 5], wk)
    chk("a resting stop: in at the 110 level (bar 1 opened at 105, below it); 114.95 in force at bar 3 (peak close 121 x 0.95); the low 112 touches it while the close 119 sits above - filled AT THE LEVEL, the rect runs 110 -> 114.95, the marks sit at the fills",
        r_wk["cols"]["sig"] == [0, 1, 1, 0, 0] and abs(r_wk["cols"]["stop"][3] - 114.95) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), round(x["p1"], 2), round(x["pct"], 2)) for x in r_wk["rects"]] == [(1, 3, 110, 114.95, 4.5)] and [(m["t"], m["dir"], round(m["v"], 2)) for m in r_wk["marks"]] == [(1, "up", 110), (3, "down", 114.95)], str(r_wk["rects"]) + str(r_wk["marks"]))
    wk2 = [dict(b) for b in wk]; wk2[3] = {"o": 110, "h": 122, "l": 108, "c": 119}
    r_wk2 = family("swturntrailpct", [10, 5], wk2)
    chk("a gap through the stop: bar 3 opens at 110 below 114.95 - filled at the open, not at the level", [(x["b"], x["p1"]) for x in r_wk2["rects"]] == [(3, 110), (4, 117)], str(r_wk2["rects"]))
    chk("a rect says why it ended: the SLV trade ended by its trailing stop, the gap case by its stop at the open (110 above the rule's 108.9), the re-entry still open",
        r_wk["rects"][0]["why"] == "stop" and [x["why"] for x in r_wk2["rects"]] == ["stop", "open"], str(r_wk["rects"]) + str(r_wk2["rects"]))
    wkh = [dict(b) for b in wk]; wkh[2] = {"o": 115, "h": 125, "l": 118, "c": 121}   # bar 2 prints 125 and closes 121: the trail follows the HIGH, 118.75 for bar 3, and bar 3's low 112 fills it there
    r_wkh = family("swturntrailpct", [10, 5], wkh)
    chk("the trail follows the high, not the close: 125 x 0.95 = 118.75 in force at bar 3, filled there", abs(r_wkh["cols"]["stop"][3] - 118.75) < 1e-9 and [(x["b"], round(x["p1"], 2), x["why"]) for x in r_wkh["rects"]][:1] == [(3, 118.75, "stop")], str(r_wkh["cols"]["stop"]) + str(r_wkh["rects"]))
    wk3 = [dict(b) for b in wk]; wk3[3] = {"o": 105, "h": 122, "l": 104, "c": 119}   # bar 3 opens at 105, through the stop (114.95) AND the rule's level (108.9): both fill at the open
    r_wk3 = family("swturntrailpct", [10, 5], wk3)
    chk("a gap through the stop and the rule's level at once: one price, the open 105, named the rule's own exit", [(x["b"], x["p1"], x["why"]) for x in r_wk3["rects"]][:1] == [(3, 105, "signal")], str(r_wk3["rects"]))
    r_fx = family("swturnfixedpct", [10, 5], dc)
    chk("fixed stop 5 %: 104.5 from the 110 entry fill, never hit - the rule's own resting exit at bar 5 fills at the high's level 112.5 (125 x 0.9)", r_fx["cols"]["sig"] == [0, 1, 1, 1, 1, 0] and abs(r_fx["cols"]["stop"][4] - 104.5) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_fx["rects"]] == [(1, 5, 110, 112.5)], str(r_fx["cols"]) + str(r_fx["rects"]))
    chk("the fixed stop never hit: the rect ended by the rule's own exit, why signal", r_fx["rects"][0]["why"] == "signal", str(r_fx["rects"]))
    nv = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 92, "h": 93, "l": 90, "c": 91}, {"o": 105, "h": 106, "l": 95, "c": 96}, {"o": 97, "h": 98, "l": 96, "c": 97}]   # the 90 low confirms at bar 2 (o 105 > 99): a gap up, bought at the OPEN 105; the day then falls to 95, through a 2.5 % stop at 102.375
    r_nv = family("swturnfixedpct", [10, 2.5], nv)
    chk("the NVDA shape: bought at the open (a gap through the level), the whole bar is after the fill - the stop fills AT 102.375 that same bar, a one-bar trade of -2.5 %, not the -9.5 % of waiting a day",
        r_nv["cols"]["sig"] == [0, 0, 0, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], round(x["pct"], 2)) for x in r_nv["rects"]] == [(2, 2, 105, 102.375, "stop", -2.5)] and [(m["t"], m["dir"]) for m in r_nv["marks"]] == [(2, "up"), (2, "down")], str(r_nv["cols"]["sig"]) + str(r_nv["rects"]))
    lv = [dict(b) for b in nv]; lv[2] = {"o": 98, "h": 106, "l": 95, "c": 96}   # bought at the 99 LEVEL inside the bar; the low 95 is beyond the 96.525 stop but the close 96 is too: the close, the last print, says stopped
    r_lv = family("swturnfixedpct", [10, 2.5], lv)
    chk("a level entry judged by the close: bought at 99, the bar closes at 96 below the 96.525 stop - stopped that bar at the level", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_lv["rects"]] == [(2, 2, 99, 96.525, "stop")], str(r_lv["rects"]))
    lv2 = [dict(b) for b in nv]; lv2[2] = {"o": 98, "h": 106, "l": 95, "c": 100}   # the low 95 beyond the stop, the close 100 back above it: the bar cannot order it - left to the next bar; bar 3 (l 96 <= 96.525) then fills it
    r_lv2 = family("swturnfixedpct", [10, 2.5], lv2)
    chk("a level entry with the low beyond the stop but the close above it is left to the next bar, which fills it at the level", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_lv2["rects"]] == [(2, 3, 99, 96.525, "stop")], str(r_lv2["rects"]))
    fb = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 111, "h": 112, "l": 110, "c": 111}, {"o": 99, "h": 106, "l": 98, "c": 105}]   # long from 110 (bar 1, opened through); bar 2 gaps to 99 through the 100.8 turn level (the 112 high x 0.9): the long leaves at 99, the short opens at 99, its 5 % stop at 103.95 is reached by the 106 high the same bar
    r_fb = family("swturnbothtrailpct", [10, 5], fb)
    chk("a flip and a same-bar stop-out: the long leaves at the open 99, the short opens there and is stopped at 103.95 by the bar's high - three fills on one bar, two rects, flat at the close",
        r_fb["cols"]["sig"] == [0, 1, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fb["rects"]] == [(1, 2, 111, 99, "long", "signal"), (2, 2, 99, 103.95, "short", "stop")], str(r_fb["cols"]["sig"]) + str(r_fb["rects"]))
    r_sw = family("swturnswing", [10], dc)
    chk("last-swing-low stop: the level is the confirmed low (100), never hit here", r_sw["cols"]["sig"] == [0, 1, 1, 1, 1, 0] and r_sw["cols"]["stop"][2] == 100 and r_sw["meta"]["stop"] == "swing", str(r_sw["cols"]))
    r_tm = family("swturntime", [10, 2], dc)
    chk("time stop 2 bars: in at bar 1, out at bar 3, why time", r_tm["cols"]["sig"] == [0, 1, 1, 0, 0, 0] and [(x["a"], x["b"], x["why"]) for x in r_tm["rects"]] == [(1, 3, "time")], str(r_tm["cols"]["sig"]) + str(r_tm["rects"]))
    r_bt = family("swbreaktrailpct", [10, 5], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swing break with a trailing stop: the touch of 121 enters at bar 5 at 121, the stop is placed from the fill at 114.95 = 121 x 0.95", r_bt["cols"]["sig"][5] == 1 and abs(r_bt["cols"]["stop"][5] - 114.95) < 1e-9 and R(r_bt["rects"][0]["p0"]) == 121 and r_bt["meta"]["stopUnit"] == "pct", str(r_bt["cols"]["stop"]) + str(r_bt["rects"]))
    co = [{"c": v} for v in [100, 111, 121, 113, 125, 112]]   # a CLOSES-ONLY series (a group average): no o/h/l at all
    r_co = family("swturn", [10], co)
    chk("a closes-only series fills at the close, not at the level: in at 111 (the bar that crossed 110), out at 112 (the bar that crossed 112.5)",
        [(x["a"], x["b"], x["p0"], x["p1"], x["why"]) for x in r_co["rects"]] == [(1, 5, 111, 112, "signal")], str(r_co["rects"]))
    fd = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 95]]   # the low 108 (bar 3) is confirmed at bar 4; bar 5's 106 takes it out
    r_fd = family("swbreakboth", [10], fd); r_fl = family("swbreak", [10], fd)
    chk("swing break, bidirectional, on a tape that falls first: the short opens at bar 5 at the taken-out low 108 with no long before it; long-only takes nothing",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fd["rects"]] == [(5, 6, 108, 95, "short", "open")] and r_fd["cols"]["sig"] == [0, 0, 0, 0, 0, -1, -1] and r_fd["rects"] is not None and r_fl["rects"] == [] and r_fl["cols"]["sig"] == [0] * 7, str(r_fd["rects"]) + str(r_fd["cols"]["sig"]) + str(r_fl["rects"]))
    bb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 118, "h": 122, "l": 107, "c": 110}]
    r_bb = family("swbreakboth", [10], bb)
    chk("a flat book touching both levels on one bar: the open 118 is nearer the high 121 than the low 108 - the long fills at 121, nothing else that bar",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"]) for x in r_bb["rects"]] == [(5, 5, 121, 110, "long")] and r_bb["cols"]["sig"][5] == 1, str(r_bb["rects"]) + str(r_bb["cols"]["sig"]))
    rt_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121]] + [{"o": 112, "h": 113, "l": 109.2, "c": 110.5}, {"o": 109, "h": 112, "l": 108.95, "c": 111}, {"o": 111, "h": 115, "l": 110, "c": 114}]
    r_re = family("swturnfixedpctre", [10, 0.5], rt_); r_no = family("swturnfixedpct", [10, 0.5], rt_)
    chk("re-entry at the stricter price: bought 110, stopped 109.45 on bar 3 - a loss, so the buy rests at the BUY price 110, not the cheaper stop-out; bar 4 (opened 109, reached 112) fills it at 110; its stop may not sit below the losing buy price, so it sits AT 110 (not 109.45) and bar 5's low of 110 takes it out there - a scratch; without the option the reader stays flat until the next turn",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_re["rects"]] == [(1, 3, 110, 109.45, "stop"), (4, 5, 110, 110, "stop")] and abs(r_re["cols"]["wait"][4] - 110) < 1e-9 and r_re["cols"]["wait"][3] is None and r_re["cols"]["wait"][5] is None
        and abs(r_re["cols"]["stop"][4] - 110) < 1e-9 and r_re["meta"]["reentries"] == 1 and [x.get("re") for x in r_re["rects"]] == [None, True] and [(x["a"], x["b"]) for x in r_no["rects"]] == [(1, 3)] and r_no["cols"]["sig"] == [0, 1, 1, 0, 0, 0], str(r_re["rects"]) + str(r_re["cols"]["wait"]) + str(r_no["rects"]))
    # the buy rests at the stop-out 118.58 (the higher); bar 4 reaches 120 - in at 118.58, its trail 117.6 from the bar's close 120; bar 5 (low 116) stops it at 117.6, a LOSS: the buy rests at 118.58, the BUY price, not the cheaper 117.6; bar 6 tops at 118 - NO second attempt
    sq_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121]] + [{"o": 120, "h": 120.5, "l": 117, "c": 119}, {"o": 118, "h": 120, "l": 117.8, "c": 120}, {"o": 119, "h": 119.5, "l": 116, "c": 117}, {"o": 117, "h": 118, "l": 116.5, "c": 117.5}]
    r_sq = family("swturntrailpctre", [10, 2], sq_)
    chk("the stricter of the buy price and the stop-out price: a winner stopped above its entry rests its buy at the stop-out; the re-entry stopped at a loss rests its next buy at its own buy price - the price must reclaim it, a lower bounce does not get in",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sq["rects"]] == [(1, 3, 110, 118.58, "stop", None), (4, 5, 118.58, 117.6, "stop", True)] and abs(r_sq["cols"]["wait"][4] - 118.58) < 1e-9 and abs(r_sq["cols"]["wait"][6] - 118.58) < 1e-9 and r_sq["meta"]["reentries"] == 1,
        str(r_sq["rects"]) + str(r_sq["cols"].get("wait")))
    # through the resting 110 - re-entered at 110.4; its ordinary 0.5 % stop would be 109.848, BELOW the 110 it was bought at before: the stop is 110. Bar 5's low 109.9 takes it out AT 110 (-0.36 %, not -0.50 %)
    fq_ = rt_[:4] + [{"o": 110.4, "h": 113, "l": 110.1, "c": 112}, {"o": 111, "h": 111.5, "l": 109.9, "c": 110.5}]
    r_fq = family("swturnfixedpctre", [10, 0.5], fq_)
    chk("the floor: a re-entry after a loss never risks more than back down to the losing buy price - its stop sits at that price when the ordinary stop would be lower; a re-entry after a win has no floor (the case above)",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_fq["rects"]] == [(1, 3, 110, 109.45, "stop", None), (4, 5, 110.4, 110, "stop", True)] and abs(r_fq["cols"]["stop"][4] - 110) < 1e-9 and abs(r_fq["cols"]["stop"][5] - 110) < 1e-9,
        str(r_fq["rects"]) + str(r_fq["cols"]["stop"]))
    # during the day (the closes-only stop had held); a bar that OPENS at 103 fills at the open; a wicks reader on the same tape is the twin that always did this
    ib = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111.5, "l": 104.9, "c": 111}, {"o": 112, "h": 122, "l": 104, "c": 121}, {"o": 121, "h": 122, "l": 119, "c": 120}]
    ig = ib[:2] + [{"o": 103, "h": 122, "l": 102, "c": 121}, ib[3]]
    r_ib = family("swturnclfixedpct", [10, 5], ib); r_ig = family("swturnclfixedpct", [10, 5], ig)
    chk("stops the IBKR way in the closes view: the turn is read on closes and filled at the close (111), the stop is a resting order on the real bar - filled at 105.45 when the low reaches it though the close is 121, at the open 103 when the bar opens through it",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ib["rects"]] == [(1, 2, 111, 105.45, "stop")] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ig["rects"]] == [(1, 2, 111, 103, "stop")], str(r_ib["rects"]) + str(r_ig["rects"]))
    it = ib[:2] + [{"o": 112, "h": 130, "l": 111, "c": 112}, {"o": 113, "h": 114, "l": 112.5, "c": 113}]
    r_it = family("swturncltrailpct", [10, 5], it)
    chk("the trail follows the REAL high in the closes view, as IBKR's does: bar 2 runs to 130 and closes 112 - the trail stands at 123.5, and bar 3, opening at 113, is filled at its open",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_it["rects"]] == [(1, 3, 111, 113, "stop")] and abs(r_it["cols"]["stop"][3] - 123.5) < 1e-9, str(r_it["rects"]) + str(r_it["cols"]["stop"]))
    iy = ib[:2] + [{"o": 120, "h": 121, "l": 119, "c": 121}, {"o": 120, "h": 120.5, "l": 104, "c": 108}]
    r_iy = family("swturnclfixedpct", [10, 5], iy)
    chk("a stop that triggers during the day comes before anything decided at that day's close: bar 3 dips to 104 (the stop 105.45) and its close 108 confirms the down-turn - out at the stop, not at the close",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_iy["rects"]] == [(1, 3, 111, 105.45, "stop")], str(r_iy["rects"]))
    co2 = [{"c": v} for v in [100, 111, 112, 104.5, 105]]   # the high 112 needs 100.8 to confirm, so the 104.5 close breaks only the stop (105.45). (My first tape fell to 104 from 121: that close also confirmed the down-turn, and at one price the rule's own exit is the one named - the expectation was wrong, the code stood)
    chk("a series with no real bars (a group average) keeps its closes-only stop: nothing to rest an order on - out at the close that broke it",
        [(x["a"], x["b"], x["p1"], x["why"]) for x in family("swturnfixedpct", [10, 5], co2)["rects"]][:1] == [(1, 3, 104.5, "stop")], str(family("swturnfixedpct", [10, 5], co2)["rects"]))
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
        and len(hol_) == 2 and abs(hol_[0][1] - mz_([1.5])[-1]["c"] * 1.15) < 1e-6 and abs(hol_[1][1] - lo3 * 1.135) < 1e-6 and hol_[1][0] == lows_[2]["t"]
        and cl_m[a3] >= lo3 * 1.135 > cl_m[a3 - 1] and abs(r_m["rects"][1]["p0"] - cl_m[a3]) < 1e-9 and r_m["meta"]["memoWaited"] == 2 and r_m["meta"]["memoEntries"] == 1,
        str(mk_) + " " + str([(t_, R(l_)) for t_, l_ in hol_]) + " p0=%.4f level %.4f" % (r_m["rects"][1]["p0"], lo3 * 1.135))
    # close comes through a memo ENTRY on that leg - won or lost. Legs 1.9 (plain, lost -> memo), 1.7 (watched, lost -> joins: level low x 1.18), 2.6 (the level is reached, the entry LOSES
    # late, but a plain turn would have paid -> the memo CLOSES), 1.5 (a plain turn again, lost -> memo), 4 (a memo entry, wins)
    mt2 = mz_([1.9, 1.7, 2.6, 1.5, 4]); r_m2 = family("swturnmemo", [10], mt2); r_m20 = family("swturn", [10], mt2)
    hol2 = [(m["t"], m["lvl"]) for m in sorted(r_m2["marks"], key=lambda m: m["t"]) if m.get("hollow")]
    chk("the memo holds losing legs only, and a late-entry loss is not evidence: the memo entry on the 2.6 leg loses, but that leg would have paid a plain turn, so the memo closes and the next turn is bought plain (and loses, and the memo reopens); the level after two losing legs of 19 % and 17 % is low x 1.18",
        [(x.get("memo"), x["pct"] > 0) for x in r_m2["rects"]] == [(None, False), (True, False), (None, False), (True, True)] and len(r_m20["rects"]) == 5
        and abs(hol2[1][1] - mz_([1.9, 1.7])[-1]["c"] * 1.18) < 1e-6 and r_m2["meta"]["memoEntries"] == 2,
        str([(x["a"], x["why"], x.get("memo"), round(x["pct"], 2)) for x in r_m2["rects"]]) + " " + str([(t_, R(l_)) for t_, l_ in hol2]))
    # THE ALPHA'S ORDERS FILLED BAR BY BAR ARE THE BACKTEST (the Books foundation, 2026-09-24): a 360-bar constructed tape with gaps and real ranges; from bar 40 on, the orders placed at each close and filled against the next bar by the model's fill rule must give the family's trade boxes exactly - the same bars, the same prices - for the flagship, for the plain turn with no stop, and for a fixed stop with re-entry
    import random as _rnd
    rg_ = _rnd.Random(7); px_ = 100.0; ot_ = []
    for i_ in range(360):
        drift = 0.012 * math.sin(i_ / 9.0)
        o_ = px_ * (1 + rg_.gauss(0, 0.006)); c_ = o_ * (1 + drift + rg_.gauss(0, 0.012))
        h_ = max(o_, c_) * (1 + abs(rg_.gauss(0, 0.006))); l_ = min(o_, c_) * (1 - abs(rg_.gauss(0, 0.006)))
        ot_.append({"o": o_, "h": h_, "l": l_, "c": c_}); px_ = c_
    def replay_(name_, ps_, ed_=None):
        held_ = None; trades_ = []; open_ = None
        for i_ in range(40, len(ot_) - 1):
            ords_ = orders_after(name_, ps_, ot_[:i_ + 1], entry_day=ed_)
            fills_, held_ = fill_orders(ords_, ot_[i_ + 1], held_)
            for side_, p_, why_ in fills_:
                if side_ == "BUY":
                    open_ = (i_ + 1, p_)
                else:
                    trades_.append((open_[0], i_ + 1, R(open_[1]), R(p_))); open_ = None
        return trades_, open_
    for name_, ps_, ed_ in (("swturnwigtrailwigre", [2, 0.5], "close"), ("swturnwig", [2], "close"), ("swturnfixedpctre", [2, 1.5], "close"), ("swturnwigtrailwigre", [2, 0.5], EXECUTABLE), ("swturnfixedpctre", [2, 1.5], EXECUTABLE)):   # a reader without a stop has no entry-day reading (family reads it without apply_stop)
        fam_ = family(name_, ps_, ot_, entry_day=ed_)
        want_ = [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in fam_["rects"] if x["why"] != "open" and x["a"] > 40]
        got_, open_ = replay_(name_, ps_, ed_)
        wopen_ = [(x["a"], R(x["p0"])) for x in fam_["rects"] if x["why"] == "open"]
        chk("the alpha's orders, filled bar by bar by the model's rule, reproduce the backtest's boxes exactly under the " + ed_ + " reading: " + name_ + " (" + str(len(want_)) + " trades on the constructed tape)",
            got_ == want_ and (open_ is None or [(open_[0], R(open_[1]))] == wopen_) and len(want_) >= 5,
            "first difference: " + str(next(((a_, b_) for a_, b_ in zip(got_, want_) if a_ != b_), None)) + " got %d vs want %d" % (len(got_), len(want_)) + " open " + str(open_) + " vs " + str(wopen_))
    # CASE 2 IN ORDERS (the swing-end at the open, then the turn's buy the same bar - AAPL 2018-10-24's shape): on the exit-at-open tape (10 %, 0.5 % fixed, re-enter) the orders placed at bar 4's close are a MOO sell and a buy stop at 97.9; bar 5 opens 98.5: sold at the open, bought at the open
    xo2 = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    o4 = orders_after("swturnfixedpctre", [10, 0.5], xo2[:5], entry_day="close")
    kinds4 = sorted((od["side"], od["type"], od["why"]) for od in o4)
    held_ = None; seq_ = []
    for i_ in range(1, len(xo2) - 1):
        f_, held_ = fill_orders(orders_after("swturnfixedpctre", [10, 0.5], xo2[:i_ + 1], entry_day="close"), xo2[i_ + 1], held_)
        seq_ += [(i_ + 1, sd_, R(p_), w_) for sd_, p_, w_ in f_]
    chk("case 2 as orders: at bar 4's close a re-entered position whose swing turned down carries a MOO sell, its stop, and the next turn's buy stop at 97.9; bar 5 sells at the open 98.5 and buys at that same open; the whole tape's fills are the family's",
        kinds4 == [("BUY", "STP", "turn"), ("SELL", "MOO", "swing-end"), ("SELL", "STP", "fixed")] and abs(next(od["level"] for od in o4 if od["side"] == "BUY") - 97.9) < 1e-9
        and seq_ == [(2, "BUY", 99, "turn"), (3, "SELL", 98, "fixed"), (4, "BUY", 99, "re-entry"), (5, "SELL", 98.5, "swing-end"), (5, "BUY", 98.5, "turn")] and held_ is not None,
        str(kinds4) + " " + str(seq_))
    # at the next open 22 % above its level). Real bars, a 10 % turn. Bar 3 confirms the low 85 (a plain entry at 94); bar 5 confirms the high 96 (out at 86: a loss; the leg 85 -> 96 -> memo
    # [12.9 %]); bar 7 makes the low 78: from bar 8 the plain turn's buy rests at 85.8 and the memo's at 78 x 1.129 = 88.09; bar 8 goes to 99 - BOTH fill on it, the memo at 88.09; bar 9 confirms
    # the high 99 (level 89.1): out at 89.1, a win, and the leg paid a plain turn too: the memo CLOSES, bar 12's up-turn is bought plain at 77.5
    fb_ = lambda v: {"o": v, "h": v, "l": v, "c": v}
    ms_ = [fb_(100), fb_(90), fb_(85), fb_(94), fb_(96), fb_(86), fb_(80), fb_(78), {"o": 86, "h": 99, "l": 84, "c": 86}, {"o": 90, "h": 91, "l": 84, "c": 85}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms = family("swturnmemo", [10], ms_)
    got_ms = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms["rects"]]
    chk("the memo level rests from the running low like the turn's confirmation: the bar that confirms the low and runs on through the memo level fills the memo AT ITS LEVEL on that bar (not at the next open); the leg paid, so the memo closes and the next turn is bought plain",
        got_ms == [(3, 5, 94, 86, "signal", None), (8, 9, R(78 * 96 / 85), 89.1, "signal", True), (12, 13, 77.5, 80, "open", None)] and abs(r_ms["cols"]["wait"][8] - 78 * 96 / 85) < 1e-6 and r_ms["cols"]["wait"][9] is None, str(got_ms) + " wait8=" + str(r_ms["cols"]["wait"][8]))
    # AND IT IS A RESTING ORDER (AAPL 2020-03-03): bar 9 confirms the low 78 at 86 (plain fill) with the running high 87 - the memo level 88.09 is not reached; bar 10 OPENS at 90 through it - filled
    # at the open - and falls to 78.3, confirming the high 87 (level 78.3): the down-turn's resting sell takes the memo entry out the same day at 78.3 (a loss); the leg 78 -> 87 lost a plain turn
    # too (in 86, out 78.3): it JOINS the memo (average 12.2 %); the low 70 of bar 12 confirms at bar 13 (plain 77.5; the memo waits at 70 x 1.122 = 78.57, hollow); bar 14 opens at 80 through it
    ms2 = ms_[:8] + [{"o": 80, "h": 82, "l": 79, "c": 81}, {"o": 86, "h": 87, "l": 85, "c": 86}, {"o": 90, "h": 91, "l": 78.3, "c": 78.4}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms2 = family("swturnmemo", [10], ms2)
    got_ms2 = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms2["rects"]]
    avg2 = ((96 / 85 - 1) + (87 / 78 - 1)) / 2
    chk("the memo level is a resting order: a bar that opens through it fills the buy at the open even though its close confirms the leg's high - the down-turn's resting sell takes it out the same day; that leg lost a plain turn too, so it joins the memo and the next turn waits at the new low plus the average",
        got_ms2 == [(3, 5, 94, 86, "signal", None), (10, 10, 90, 78.3, "signal", True), (14, 14, 80, 80, "open", True)] and abs(r_ms2["cols"]["wait"][13] - 70 * (1 + avg2)) < 1e-6 and r_ms2["meta"]["memoWaited"] == 2,
        str(got_ms2) + " wait13=" + str(r_ms2["cols"]["wait"][13]) + " waited=" + str(r_ms2["meta"]["memoWaited"]))
    wcol = r_m["cols"].get("wait") or []
    chk("the memo level is served as the resting-entry column while the memo waits, and gone while a position is held", any(v is not None for v in wcol) and all(v is None for v in wcol[r_m["rects"][1]["a"] + 1:r_m["rects"][1]["b"]]) and wcol[r_m["rects"][0]["b"]] is None, str([R(v) if v is not None else None for v in wcol]))
    chk("the memo parses on the turn reader only; the plain reader's trades are untouched by the option's existence", parse("swturnwigtrailwigrememo")["memo"] is True and not in_family("swbreakmemo") and not in_family("swingsmemo")
        and [(x["a"], x["b"]) for x in r_m0["rects"]] == [(x["a"], x["b"]) for x in family("swturn", [10], mt_)["rects"]])
    rc_ = rt_[:4] + [{"o": 108, "h": 108.5, "l": 105, "c": 106}, {"o": 107, "h": 120, "l": 106, "c": 119}]
    r_rc = family("swturnfixedpctre", [10, 0.5], rc_)
    chk("re-entry cancelled by a turn: the resting entry at 110 is on the book through bar 4 (the wait level shows there; the bar's high 108.5 does not reach it) and bar 4's down-turn (105 <= 108.9) cancels it after the bar - no re-entry; bar 5's up-turn enters afresh at 115.5",
        [(x["a"], x["b"], R(x["p0"]), x["why"]) for x in r_rc["rects"]] == [(1, 3, 110, "stop"), (5, 5, 115.5, "open")] and [R(v) if v is not None else None for v in r_rc["cols"]["wait"]] == [None, None, None, None, 110, None] and r_rc["meta"]["reentries"] == 0, str(r_rc["rects"]) + str(r_rc["cols"].get("wait")))
    # at 99 (the stricter). Bar 4 OPENS at 100 through it - re-entered at 100, the stop 99.5 (floored at the losing buy 99) - and falls to 88: the stop at 99.5 is reached first on the way down (the bar-2 high 99.5 is confirmed at 89.55
    # by the same close). One same-day trade, where the old reader cancelled the order at the start of the bar and had none
    ro_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 100, "h": 101, "l": 88, "c": 89}, {"h": 85, "l": 85, "c": 85}]
    r_ro = family("swturnfixedpctre", [10, 0.5], ro_)
    chk("a resting re-entry the bar opens through fills at the open even though that bar's close confirms the down-turn: re-entered at 100 on bar 4, stopped at 99.5 the same day (reached before the turn's 89.55); one re-entry",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_ro["rects"]] == [(2, 3, 99, 98, "stop", None), (4, 4, 100, 99.5, "stop", True)] and r_ro["meta"]["reentries"] == 1 and abs(r_ro["cols"]["wait"][4] - 99) < 1e-9, str(r_ro["rects"]) + str(r_ro["cols"].get("wait")))
    # AN EXIT AT THE OPEN LEAVES THE BAR TO THE RESTING ORDERS (AAPL 2018-10-24): the re-entry at 99 fills inside bar 4 (o 97, h 99.8) whose low 89 confirms the bar-2 high 99.5 with the close 99.7 back above the level -
    # the position is held into bar 5 with the leg turned down; bar 5 opens at 98.5 through the low's confirmation level 97.9: the re-entered position leaves at that open (why turn) AND the up-turn's own buy fills at it - the
    # same price, the same moment - so the reader is long from 98.5; a hold-path bug made the exit skip the bar's entries (three of AAPL's 164 turns were lost that way)
    xo_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    r_xo = family("swturnfixedpctre", [10, 0.5], xo_); r_xo0 = family("swturnfixedpct", [10, 0.5], xo_)
    chk("an exit at the open leaves the bar to the resting orders: the re-entered position leaves at bar 5's open 98.5 and the up-turn's own buy fills at that same open - the reader is long from 98.5 like the plain reader; the re-entry from bar 4 is the one trade between",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x.get("re")) for x in r_xo["rects"]] == [(2, 3, 99, 98, None), (4, 5, 99, 98.5, True), (5, 6, 98.5, 105, None)] and [(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]] == [(2, 3, 99), (5, 6, 98.5)],
        str([(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_xo["rects"]]) + " | plain " + str([(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]]))
    # THE BREAK ORDER TOO (after a loss, enter only on a break; 10 %, no stop): in at 99 on bar 2, out at 89.55 on bar 4 (the high 99.5 confirmed) - a loss: the break order rests at 99.5. Bar 6 confirms the low 89 at 97.9 - refused (under
    # 99.5), its high 99 short of the level. Bar 7 OPENS at 101 through 99.5 - the break fills at 101 - and falls to 88.5, confirming the bar-6 high 99 (level 89.1): out at 89.1 the same day, why signal. Then, on a second tape, the
    # refused turn's OWN bar runs on to the level: bar 6 (o 96, h 100.5, c 100) confirms the low at 97.9 - refused - and reaches 99.5: the break fills at 99.5 on that bar, not the next
    bo_ = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92, 99]] + [{"o": 101, "h": 102, "l": 88, "c": 88.5}, {"h": 86, "l": 86, "c": 86}]
    r_bo = family("swturnalb", [10], bo_)
    bo2 = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92]] + [{"o": 96, "h": 100.5, "l": 95, "c": 100}, {"h": 104, "l": 104, "c": 104}]
    r_bo2 = family("swturnalb", [10], bo2)
    chk("a pending break order the bar opens through fills at the open even though that bar's close confirms the down-turn: the break at 101 on bar 7, out at the turn's 89.1 the same day; and a refused turn whose own bar runs on to the break level fills the break there, on that bar (99.5 on bar 6)",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo["rects"]] == [(2, 4, 99, 89.55, "signal", None), (7, 7, 101, 89.1, "signal", True)] and r_bo["meta"]["albBreaks"] == 1
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo2["rects"]] == [(2, 4, 99, 89.55, "signal", None), (6, 7, 99.5, 104, "open", True)] and r_bo2["meta"]["albSkipped"] == 1,
        str(r_bo["rects"]) + " | " + str(r_bo2["rects"]))
    rl_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 120, "c": 121}, {"o": 119, "h": 119.5, "l": 112, "c": 112.5}, {"o": 118, "h": 123, "l": 117, "c": 122}]
    r_rl = family("swbreakfixedpctre", [10, 0.5], rl_)
    chk("the leg rule on the re-entry: stopped on bar 6, the high confirmed on bar 7 - the resting entry lives through bar 7 and is cancelled from bar 8; bar 8 comes back through the resting buy (121, the buy price - the stricter of the two) and does not re-enter",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_rl["rects"]] == [(5, 6, 121, 120.395, "stop")] and abs(r_rl["cols"]["wait"][7] - 121) < 1e-9 and r_rl["cols"]["wait"][8] is None and r_rl["meta"]["reentries"] == 0 and r_rl["cols"]["sig"][8] == 0, str(r_rl["rects"]) + str(r_rl["cols"].get("wait")))
    # rests at the BUY price 121 and the re-entry's stop may not sit below it (2026-09-21); bar 7 opens 116 and runs to 140 - re-entered AT 121, stop 121 (floored from 114.95), the running high now 140 (its confirmation level 126);
    # bar 8 (low 125) confirms the high at 126 - the position leaves THERE (the stop 121 is below it), why "turn"
    rx_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 116, "h": 140, "l": 115.5, "c": 138}, {"o": 137, "h": 137.5, "l": 125, "c": 125.5}]
    r_rx = family("swbreakfixedpctre", [10, 5], rx_); r_rx0 = family("swbreakfixedpct", [10, 5], rx_)
    chk("the re-entered position leaves with its swing: re-entered at the buy price 121 on bar 7, out at the high's confirmation level 126 on bar 8 (why turn), the stop - floored at 121 - unreached; the plain reader has only the first trade",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_rx["rects"]] == [(5, 6, 121, 114.95, "stop", None), (7, 8, 121, 126, "turn", True)] and r_rx["meta"]["reentries"] == 1 and abs(r_rx["cols"]["stop"][8] - 121) < 1e-9
        and [(x["a"], x["b"], x["why"]) for x in r_rx0["rects"]] == [(5, 6, "stop")], str(r_rx["rects"]) + str(r_rx0["rects"]))
    ev_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 115, "h": 116, "l": 112, "c": 113}, {"o": 114, "h": 118, "l": 113, "c": 117}, {"o": 120, "h": 127, "l": 119, "c": 126}]
    r_ev = family("swbreakfixedpct", [10, 5], ev_); r_ev0 = family("swbreak", [10], ev_)
    chk("the break is an event: stopped out on bar 6, the reader enters again on bar 9 at the break of the newly confirmed high 125 (the old state machine sat it out); without a stop one position from bar 5, one mark",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ev["rects"]] == [(5, 6, 121, 114.95, "stop"), (9, 9, 125, 126, "open")] and abs(r_ev["cols"]["stop"][9] - 125 * 0.95) < 1e-9
        and [(x["a"], x["b"], x["why"]) for x in r_ev0["rects"]] == [(5, 9, "open")] and [(m["t"], m["dir"]) for m in r_ev0["marks"]] == [(5, "up")], str(r_ev["rects"]) + str(r_ev0["rects"]) + str(r_ev0["marks"]))
    al_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 99.5, 96, 92, 88, 97, 99, 102, 106]]
    r_al = family("swturnfixedpctrealb", [10, 2], al_); r_al0 = family("swturnfixedpctre", [10, 2], al_); r_an = family("swturnalb", [10], al_); r_an0 = family("swturn", [10], al_)
    chk("after a loss, enter only on a break: the plain reader buys the bar-7 turn at 96.8; with the rule the losing stop-out rests no re-entry, the break order rests at 100 then 99.5, the bar-7 turn is refused (hollow, stem to 99.5) and bar 9 enters at 102 as a break; with no stop the same (the bar-6 exit at 89.55 is the loss); the first entry, before any loss, is the plain turn",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_al0["rects"]] == [(3, 4, 99, 96, "stop"), (7, 10, 96.8, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_al["rects"]] == [(3, 4, 99, 96, "stop", None), (9, 10, 102, 106, "open", True)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_al["marks"] if m.get("hollow")] == [(7, "skipped: after a loss, waiting for a break", 99.5)]
        and [R(v) if v is not None else None for v in r_al["cols"]["wait"]] == [None, None, None, None, None, 100, 100, 99.5, 99.5, 99.5, None] and r_al["meta"]["albSkipped"] == 1 and r_al["meta"]["albBreaks"] == 1
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_an0["rects"]] == [(3, 6, 99, 89.55, "signal"), (7, 10, 96.8, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_an["rects"]] == [(3, 6, 99, 89.55, "signal", None), (9, 10, 102, 106, "open", True)] and "stop" not in r_an["cols"]
        and parse("swbreakwigtrailwigresmesmralb")["alb"] is True and not in_family("swingsalb"),
        str(r_al0["rects"]) + str(r_al["rects"]) + str(r_al["cols"].get("wait")) + str(r_an["rects"]) + str(r_an0["rects"]))
    se_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 101, 97, 96, 99.5, 104, 108]]
    r_se = family("swturnsme", [10, 3], se_); r_se0 = family("swturn", [10], se_)
    chk("the small swing times the entry: the plain reader buys the big turn at 99 on bar 4; with the rule the event waits (hollow), no order rests while the small swing runs up (bars 5-6), the order rests at 99.91 then 98.88 once it runs down, and bar 8 fills it at 99.5",
        [(x["a"], R(x["p0"])) for x in r_se0["rects"]] == [(4, 99)] and [(x["a"], R(x["p0"])) for x in r_se["rects"]] == [(8, 99.5)] and [(m["t"], m["note"]) for m in r_se["marks"] if m.get("hollow")] == [(4, "waiting for the small turn")]
        and r_se["cols"]["wait"][5] is None and r_se["cols"]["wait"][6] is None and abs(r_se["cols"]["wait"][7] - 97 * 1.03) < 1e-9 and abs(r_se["cols"]["wait"][8] - 96 * 1.03) < 1e-9
        and r_se["meta"]["small"] == 3.0 and r_se["meta"]["smallWaited"] == 1 and r_se["meta"]["smallArmed"] == 1,
        str(r_se0["rects"]) + str(r_se["rects"]) + str(r_se["cols"].get("wait")) + str([(m["t"], m.get("note")) for m in r_se["marks"]]))
    # THE SMALL SWING GUARDS THE RE-ENTRY (big 10 %, small 3 %, a 2 % fixed stop): in at 99 on bar 4, stop 97.02; the small high 104 is confirmed on bar 6 (100.5 <= 100.88) - the small leg is DOWN from bar 7; bar 7 (96.5) is through the stop: out at 96.5, a re-entry rests there; the buy rests at the BUY price 99 (2026-09-21: the stricter of the two) - bar 8 (98) does not reach it, bar 9 (103) opens through it: the plain re-enter buys 103, the guarded one does not (the small leg known at bar 7's close is down and cancels the resting buy; the big leg is still up)
    sr_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 104, 100.5, 96.5, 98, 103, 106]]
    r_sr = family("swturnfixedpctresmr", [10, 2, 3], sr_); r_sr0 = family("swturnfixedpctre", [10, 2], sr_)
    chk("the small swing guards the re-entry: stopped at 96.5 on bar 7 with the small swing already turned down (its high confirmed on bar 6) - the plain re-enter buys bar 9 at the open 103, once the price has reclaimed the 99 it was bought at; the guarded one takes nothing more; smr without re-enter is not a name",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sr0["rects"]] == [(4, 7, 99, 96.5, "stop", None), (9, 10, 103, 106, "open", True)]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_sr["rects"]] == [(4, 7, 99, 96.5, "stop")] and r_sr["meta"]["small"] == 3.0 and r_sr["meta"]["reentries"] == 0
        and parse("swturnwigtrailwigresmesmr")["sme"] is True and parse("swturnwigtrailwigresmesmr")["smr"] is True and not in_family("swturnsmr") and not in_family("swingssme") and in_family("swbreakwigsme"),
        str(r_sr0["rects"]) + str(r_sr["rects"]))
    vb_ = [{"o": c, "h": h, "l": c, "c": c} for c, h in zip([100, 105, 106, 104, 105, 94], [100, 105, 120, 104, 105, 94])]
    r_vw = _sw.chip("swings", [10], vb_); r_vc = _sw.chip("swingscl", [10], vb_)
    long_ = [{"o": 100 + (i % 7), "h": 103 + (i % 7), "l": 98 + (i % 7), "c": 100 + (i % 7)} for i in range(80)]
    chk("the swings follow the view: on the wicks the spike to 120 makes a high (low 100 confirmed on bar 2, high 120 on bar 3); on closes the spike is not there - one pivot, the 106 close, confirmed on bar 5; the unit is measured from the real ranges in both (the same threshold)",
        [(m["t"], m["v"], m["dir"]) for m in r_vw["marks"]] == [(2, 100, "up"), (3, 120, "down")] and [(m["t"], m["v"], m["dir"]) for m in r_vc["marks"]] == [(5, 106, "down")] and r_vc["meta"].get("closes") is True and "closes" not in r_vw["meta"]
        and _sw.chip("swingsclwig", [2], long_)["meta"]["thrLast"] == _sw.chip("swingswig", [2], long_)["meta"]["thrLast"] and parse("swturnbothclwigtrailwigre")["basis"] == "cl" and parse("swturnbothclwigtrailwigre")["side"] == "both",
        str(r_vw["marks"]) + str(r_vc["marks"]))
    rq_ = [{"h": v, "l": v, "c": v} for v in [100, 115, 100, 114, 100, 113, 100.5, 112, 99, 105, 111, 118, 126, 140, 155, 170, 150, 171, 150, 172, 150, 160]]
    r_q = family("swbreakrng", [10, 1.5, 4], rq_); r_q0 = family("swbreak", [10], rq_)
    chk("skip ranges: the plain reader buys the break of 112 (bar 11) and the upper range's break of 171 (bar 19); with the gate the bar-11 break is refused (leg 13.1 % against waves 13.0 %, under the 1.5 x margin), the armed buy at 118.305 fills on bar 12 at 126, the position leaves at the 150 low on bar 18, and the bar-19 break is refused against the long leg's 71.7 %",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q0["rects"]] == [(11, 18, 112, 150), (19, 20, 171, 150)] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q["rects"]] == [(12, 18, 126, 150)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_q["marks"] if m.get("hollow")] == [(11, "skipped: leg 13.1%, waves 13.0%", R(99 * 1.195)), (19, "skipped: leg 14.0%, waves 71.7%", R(150 * (1 + 1.5 * 71 / 99)))]
        and abs(r_q["cols"]["wait"][12] - 99 * 1.195) < 1e-9 and r_q["meta"]["rng"] == [1.5, 4] and r_q["meta"]["rngSkipped"] == 2 and r_q["meta"]["rngArmed"] == 1
        and parse("swturnwigtrailwigrebbrng")["rng"] is True and not in_family("swingsrng"),
        str(r_q0["rects"]) + str(r_q["rects"]) + str([(m["t"], m["note"], m.get("lvl")) for m in r_q["marks"] if m.get("hollow")]) + str(r_q["meta"]))
    tt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 104, 115, 103, 114, 106, 117]]
    r_tt = family("swturntrend", [10], tt); r_tt0 = family("swturn", [10], tt); r_ts = family("swturnshorttrend", [10], tt)
    chk("the higher-turn gate: the first low (no last low) and the lower lows 104 and 103 are refused, hollow with a stem to the last low; only the higher low 108 enters (bar 4); the plain reader enters on all four; the short mirror refuses the first high and takes the lower highs 119 and 115",
        [x["a"] for x in r_tt["rects"]] == [4] and [x["a"] for x in r_tt0["rects"]] == [1, 4, 6, 8] and r_tt["meta"]["trendSkipped"] == 3
        and [(m["t"], m["note"], m.get("lvl")) for m in r_tt["marks"] if m.get("hollow")] == [(1, "skipped: no last low", 100), (6, "skipped: low not above the last low", 108), (8, "skipped: low not above the last low", 104)]
        and [x["a"] for x in r_ts["rects"]] == [5, 7] and r_ts["meta"]["trendSkipped"] == 1 and [(m["t"], m["note"]) for m in r_ts["marks"] if m.get("hollow")] == [(3, "skipped: no last high")]
        and parse("swturnwigtrailwigretrendlateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "wig", "re": True, "bb": False, "late": "lateday", "trend": True, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and not in_family("swbreaktrend") and not in_family("swturntrendleg"),
        str(r_tt["rects"]) + str(r_tt0["rects"]) + str([m for m in r_tt["marks"] if m.get("hollow")]) + str(r_ts["rects"]) + str([m for m in r_ts["marks"] if m.get("hollow")]))
    # the 10 % tape of the gates' rigs: turns at bars 1 (up), 3 (down), 4 (up), 5 (down), 6 (up)
    lt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 125]]
    # session index bars 6-9 sit in sessions 5, 5, 5, 6 so the same confirmation is one session late
    lt2 = [{"h": v, "l": v, "c": v, "di": di} for v, di in zip([100, 111, 121, 108, 119, 106, 107, 108, 110, 125], [0, 1, 2, 3, 4, 5, 5, 5, 5, 6])]
    r_t2 = family("swturnlate", [10, 2], lt2); r_t4 = family("swturnlate", [10, 4], lt2); r_td = family("swturnlateday", [10, 2], lt2)
    chk("max delay 2 bars: the bar-1 and bar-4 turns (confirmed one bar after their lows) are taken, the bar-9 turn (four bars after) is refused, hollow with the delay; at 4 bars it is taken; in DAYS the same turn is one session late and taken at 2",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_t2["rects"]] == [(1, 3, 110, 108.9, "signal"), (4, 5, 118.8, 107.1, "signal")] and r_t2["meta"]["late"] == 2 and r_t2["meta"]["lateUnit"] == "b" and r_t2["meta"]["lateSkipped"] == 1
        and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_t2["marks"])
        and [(x["a"], x["b"]) for x in r_t4["rects"]] == [(1, 3), (4, 5), (9, 9)] and r_t4["meta"]["lateSkipped"] == 0
        and [(x["a"], x["b"]) for x in r_td["rects"]] == [(1, 3), (4, 5), (9, 9)] and r_td["meta"]["lateUnit"] == "d" and r_td["meta"]["lateSkipped"] == 0, str(r_t2["rects"]) + str(r_t2["marks"]) + str(r_t4["rects"]) + str(r_td["rects"]))
    lb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 117, 115, 116, 125]]
    r_b2 = family("swbreaklate", [10, 3], lb); r_b3 = family("swbreaklate", [10, 4], lb); r_b0 = family("swbreak", [10], lb)
    chk("the break's max delay: the bar-9 up-break came four bars after the turn itself (the low on bar 5) - refused at 3 (hollow, stem to the low), taken at 4, taken with no gate",
        r_b2["meta"]["lateSkipped"] == 1 and [(x["a"], x["b"]) for x in r_b2["rects"]] == [] and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_b2["marks"])
        and r_b3["meta"]["lateSkipped"] == 0 and [(x["a"], R(x["p0"])) for x in r_b3["rects"]] == [(9, 119)] and [(x["a"], R(x["p0"])) for x in r_b0["rects"]] == [(9, 119)] and parse("swbreakshortlateday") == {"entry": "swbreak", "side": "short", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and not in_family("swbreaklateroom"),
        str(r_b2["rects"]) + str(r_b2["marks"]) + str(r_b3["rects"]) + str(r_b0["rects"]))
    r_tl = family("swturnfixedpctlate", [10, 5, 2], lt)
    chk("params order with a stop and the max delay: fixed 5 %, late 2 parse as (10, 5, 2); the leg gate and room are gone from the grammar",
        r_tl["meta"]["stopK"] == 5.0 and r_tl["meta"]["late"] == 2 and "leg" not in r_tl["meta"] and "room" not in r_tl["meta"] and parse("swturnwiglateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and not in_family("swturnleg") and not in_family("swturnlateroom"), str(r_tl["meta"]))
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
    chk("a refused event in the direction already held leaves the position alone; one the other way closes it and opens none",
        position([0, 1, 1, 1], {1: 10, 3: 12}, 1, {3}) == ([0, 1, 1, 1], [(1, "in", 10, "entry")]) and position([0, 1, 1, -1], {1: 10, 3: 9}, 0, {3}) == ([0, 1, 1, 0], [(1, "in", 10, "entry"), (3, "out", 9, "signal")]), str(position([0, 1, 1, 1], {1: 10, 3: 12}, 1, {3})))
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
    r_bo = family("swturnboth", [10], dc)
    chk("bidirectional turn on the dip tape: long from the 110 level at bar 1, reversed to short at 112.5 on bar 5 (the high's level), the short open; one mark per flip; the short's gain is the fall",
        r_bo["cols"]["sig"] == [0, 1, 1, 1, 1, -1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bo["rects"]] == [(1, 5, 110, 112.5, "long", "signal"), (5, 5, 112.5, 112, "short", "open")]
        and [(m["t"], m["dir"], R(m["v"])) for m in r_bo["marks"]] == [(1, "up", 110), (5, "down", 112.5)] and abs(r_bo["rects"][1]["pct"] - (1 - 112 / 112.5) * 100) < 1e-9 and r_bo["meta"]["side"] == "both", str(r_bo["cols"]["sig"]) + str(r_bo["rects"]) + str(r_bo["marks"]))
    r_sh = family("swturnshort", [10], dc)
    chk("short-only turn: flat through the up-leg, short from 112.5 at bar 5", r_sh["cols"]["sig"] == [0, 0, 0, 0, 0, -1] and [(x["a"], R(x["p0"]), x["side"], x["why"]) for x in r_sh["rects"]] == [(5, 112.5, "short", "open")], str(r_sh["rects"]))
    r_bt2 = family("swturnbothtrailpct", [10, 5], dc)
    chk("bidirectional with a trailing stop: the long stopped at bar 3 (113 at the open, through 114.95), flat until the down-turn, then short from 112.5 with its stop ABOVE at 118.125",
        r_bt2["cols"]["sig"] == [0, 1, 1, 0, 0, -1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bt2["rects"]] == [(1, 3, 110, 113, "long", "stop"), (5, 5, 112.5, 112, "short", "open")] and abs(r_bt2["cols"]["stop"][5] - 118.125) < 1e-9, str(r_bt2["cols"]) + str(r_bt2["rects"]))
    dn = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 95, "h": 95, "l": 89, "c": 89}, {"o": 85, "h": 88, "l": 82, "c": 82}, {"o": 84, "h": 90, "l": 83, "c": 86}, {"o": 86, "h": 87, "l": 85, "c": 86}]   # the 100 high confirms at bar 1 (89 <= 90): short at the 90 level; the trough close 82 sets a 5 % trail at 86.1 for bar 3; bar 3's high 90 touches it
    r_st = family("swturnshorttrailpct", [10, 5], dn)
    chk("a short's trailing stop is above and trails the running low: 94.5 from the 90 entry, 93.45 after the entry bar's 89 close, 86.1 after the 82 low, filled AT 86.1 when bar 3's high reaches it; the short gained 4.33 %",
        r_st["cols"]["sig"] == [0, -1, -1, 0, 0] and abs(r_st["cols"]["stop"][1] - 94.5) < 1e-9 and abs(r_st["cols"]["stop"][2] - 93.45) < 1e-9 and abs(r_st["cols"]["stop"][3] - 86.1) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"], round(x["pct"], 2)) for x in r_st["rects"]] == [(1, 3, 90, 86.1, "short", "stop", 4.33)], str(r_st["cols"]) + str(r_st["rects"]))
    dn2 = [dict(b) for b in dn]; dn2[3] = {"o": 84, "h": 91, "l": 83, "c": 86}   # bar 3 also reaches the up-turn's level 90.2 (the 82 low x 1.1): the LOWER level fills first on the way up
    r_s8 = family("swturnshorttrailpct", [10, 8], dn2); r_s12 = family("swturnshorttrailpct", [10, 12], dn2)
    chk("a short's stop against the rule's own exit on one bar - the lower fills first on the way up: trail 8 % (88.56) beats the 90.2 turn level; trail 12 % (91.84) loses to it, why signal",
        [(x["b"], R(x["p1"]), x["why"]) for x in r_s8["rects"]] == [(3, 88.56, "stop")] and [(x["b"], R(x["p1"]), x["why"]) for x in r_s12["rects"]] == [(3, 90.2, "signal")], str(r_s8["rects"]) + str(r_s12["rects"]))
    own = [10, 12, 11.5, 13, 14, 15, 13, 13.2, 12, 11]                # swbreak(5%, wicks ±0.5): HI@12.5 confirms at bar 2 -> close 13 buys at 3; LO@12.5 confirms at 7 -> close 12 sells at 8
    r2 = family("swbreak", [5], [{"h": o + 0.5, "l": o - 0.5, "c": o} for o in own])
    chk("swbreak 5%: the rig's one trade is bars 3 -> 8", [(x["a"], x["b"]) for x in r2["rects"]] == [(3, 8)], str(r2["rects"]))
    chk("rect metrics from the fills: in on the touch of 12.5, out on the touch of 12.5 -> pct 0; dd = peak close 15 -> the 12.5 exit fill = 16.67 %; cl = entry fill -> worst = 0", abs(r2["rects"][0]["pct"]) < 1e-9 and abs(r2["rects"][0]["dd"] - (1 - 12.5 / 15) * 100) < 1e-9 and abs(r2["rects"][0]["cl"]) < 1e-9, str(r2["rects"]))
    # the browser selftest's swing property rigs (15c ratchet / 15i identity+causality), moved here with the client swing functions
    ownR = [100, 111, 101, 96, 113, 126, 141, 161, 181, 201, 186, 176, 161, 151]; losR = [99, 109, 95, 94, 105, 124, 139, 159, 179, 199, 183, 173, 158, 148]
    pxR = [100, 110, 100, 95, 112, 125, 140, 160, 180, 200, 185, 175, 160, 150]
    sbR = break_state(ownR, losR, pxR, 0.10); trR = trail_state(ownR, losR, pxR, 0.10)
    ratchet = all(trR["stop"][i] is not None and (i == 4 or trR["stop"][i] >= trR["stop"][i - 1] - 1e-9) for i in range(4, 11))
    chk("swing break+trail: same entry on the 111 break, the trail exits at 175 < 180 while the break rides to 150, the ratchet is monotone and sits at 200x0.9 at the peak",
        sbR[4] == 1 and trR["sig"][4] == 1 and sbR[13] == 1 and trR["sig"][10] == 1 and trR["sig"][11] == -1 and ratchet and abs(trR["stop"][9] - 180) < 1e-9)
    chk("break vs trail identical on the crash path (both the floor and the trail break on the same bar)", break_state(highs, los, px, 0.10) == trail_state(highs, los, px, 0.10)["sig"])
    # THE ENTRY DAY WITHOUT THE BEND (2026-09-30): a level fill judged by the low (the pessimistic bound of the stop live from the fill) vs the close (the study's convention)
    rawE = [0, 0, 1, 1, 1, 1]; clE = [99.0, 99.0, 101.0, 101.0, 101.0, 101.0]; opE = [99.0, 99.0, 98.0, 101.0, 101.0, 101.0]; hiE = [99.5, 99.5, 102.0, 101.5, 101.5, 101.5]; loE = [98.5, 98.5, 96.0, 100.0, 100.0, 100.0]
    _pE, _sE, flC, _rE = apply_stop(rawE, clE, "trail", 0.03, None, None, opens=opE, lows=loE, rule_fills={2: 100.0}, side=1, highs=hiE)
    _pE, _sE, flL, _rE = apply_stop(rawE, clE, "trail", 0.03, None, None, opens=opE, lows=loE, rule_fills={2: 100.0}, side=1, highs=hiE, entry_day="low")
    chk("the study's convention: bought at the level 100 inside a bar whose low 96 went under the stop 97 but which closed 101 - held (the close judges)", [(f[1], f[2], f[3]) for f in flC] == [("in", 100.0, "entry")], str(flC))
    chk("without the bend, the pessimistic bound: the same bar judged by its low - out at the stop 97 the same day", [(f[1], round(f[2], 2), f[3]) for f in flL] == [("in", 100.0, "entry"), ("out", 97.0, "stop")], str(flL))
    askedO = []
    def oracle_no(i, pe, lvl): askedO.append((i, pe, round(lvl, 2))); return False
    def oracle_yes(i, pe, lvl): return True
    def oracle_unknown(i, pe, lvl): return None
    flN = apply_stop(rawE, clE, "trail", 0.03, None, None, opens=opE, lows=loE, rule_fills={2: 100.0}, side=1, highs=hiE, entry_day=oracle_no)[2]
    flY = apply_stop(rawE, clE, "trail", 0.03, None, None, opens=opE, lows=loE, rule_fills={2: 100.0}, side=1, highs=hiE, entry_day=oracle_yes)[2]
    flU = apply_stop(rawE, clE, "trail", 0.03, None, None, opens=opE, lows=loE, rule_fills={2: 100.0}, side=1, highs=hiE, entry_day=oracle_unknown)[2]
    chk("the exact entry day through an oracle over the minutes: asked once for the level fill (bar 2, fill 100, stop 97); 'the dip came before the fill' holds, 'after' sells at the stop, unknown falls to the close (held)",
        askedO == [(2, 100.0, 97.0)] and [f[1] for f in flN] == ["in"] and [(f[1], round(f[2], 2)) for f in flY] == [("in", 100.0), ("out", 97.0)] and [f[1] for f in flU] == ["in"], str((askedO, flN, flY, flU)))
    # THE TRADABLE READINGS (2026-09-30): the level fill's bar closes under the stop (96.5 < 97)
    cl2 = [99.0, 99.0, 96.5, 96.0, 96.0, 96.0]; op2 = [99.0, 99.0, 98.0, 95.0, 96.0, 96.0]; hi2 = [99.5, 99.5, 102.0, 96.5, 96.5, 96.5]; lo2 = [98.5, 98.5, 96.0, 94.5, 95.5, 95.5]
    fS = apply_stop(rawE, cl2, "trail", 0.03, None, None, opens=op2, lows=lo2, rule_fills={2: 100.0}, side=1, highs=hi2)[2]
    fC = apply_stop(rawE, cl2, "trail", 0.03, None, None, opens=op2, lows=lo2, rule_fills={2: 100.0}, side=1, highs=hi2, entry_day="close-price")[2]
    fO = apply_stop(rawE, cl2, "trail", 0.03, None, None, opens=op2, lows=lo2, rule_fills={2: 100.0}, side=1, highs=hi2, entry_day="next-open")[2]
    chk("the same level fill on a bar that closes under the stop: the study books the sale at the stop's level 97 that bar; at-the-close books the close 96.5; next-open books the next bar's open 95.0 on the next bar",
        [(f[0], f[1], round(f[2], 2)) for f in fS] == [(2, "in", 100.0), (2, "out", 97.0)] and [(f[0], f[1], round(f[2], 2)) for f in fC] == [(2, "in", 100.0), (2, "out", 96.5)] and [(f[0], f[1], round(f[2], 2)) for f in fO] == [(2, "in", 100.0), (3, "out", 95.0)], str((fS, fC, fO)))
    # THE OPEN READINGS OF THE ENTRY (2026-09-30): a level fill is skipped, or taken at the next open
    opL = [99.0, 99.0, 98.0, 101.5, 102.0, 102.0]; hiL = [99.5, 99.5, 102.0, 103.0, 102.5, 102.5]; loL = [98.5, 98.5, 97.5, 101.0, 101.5, 101.5]; clL = [99.0, 99.0, 101.0, 102.5, 102.0, 102.0]
    fOO = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opL, lows=loL, rule_fills={2: 100.0}, side=1, highs=hiL, entry_day="open-only")[2]
    fEN = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opL, lows=loL, rule_fills={2: 100.0}, side=1, highs=hiL, entry_day="entry-next-open")[2]
    fST = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opL, lows=loL, rule_fills={2: 100.0}, side=1, highs=hiL)[2]
    chk("the level 100 reached inside bar 2 (open 98): the study buys at 100 that bar; open-only takes nothing; entry-next-open buys at bar 3's open 101.5 as an open fill",
        [(f[0], f[1], f[2]) for f in fST] == [(2, "in", 100.0)] and fOO == [] and [(f[0], f[1], round(f[2], 2), f[3]) for f in fEN] == [(3, "in", 101.5, "entry")], str((fST, fOO, fEN)))
    opG = [99.0, 99.0, 100.5, 101.5, 102.0, 102.0]
    fOG = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opG, lows=loL, rule_fills={2: 100.5}, side=1, highs=hiL, entry_day="open-only")[2]
    chk("a bar that opens through the level (100.5 over 100): open-only buys at the open like every reading", [(f[0], f[1], round(f[2], 2)) for f in fOG] == [(2, "in", 100.5)], str(fOG))
    fGA = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opG, lows=loL, rule_fills={2: 100.5}, side=1, highs=hiL, entry_day="entry-next-open-all")[2]
    fLA = apply_stop(rawE, clL, "trail", 0.03, None, None, opens=opL, lows=loL, rule_fills={2: 100.0}, side=1, highs=hiL, entry_day="entry-next-open-all")[2]
    chk("entry-next-open-all: the gap-open day and the level day alike buy at the NEXT bar's open (101.5) - every entry a market-on-open, none deferred twice", [(f[0], f[1], round(f[2], 2)) for f in fGA] == [(3, "in", 101.5)] and [(f[0], f[1], round(f[2], 2)) for f in fLA] == [(3, "in", 101.5)], str((fGA, fLA)))
    tailA = []
    apply_stop([0, 0, 1], [99.0, 99.0, 101.0], "trail", 0.03, None, None, opens=[99.0, 99.0, 98.0], lows=[98.5, 98.5, 97.5], rule_fills={2: 100.0}, side=1, highs=[99.5, 99.5, 102.0], entry_day="entry-next-open-all", tail=tailA)
    chk("the level reached on the last bar: the entry is pending in the tail (in_next_open = entry) - what orders_after turns into a market-on-open", tailA and tailA[0].get("in_next_open") == "entry" and not tailA[0]["inpos"], str(tailA))
    # THE DEFERRED SALE IS THE OPEN'S: the rule's own exit rests at 97.5 on the bar after, the bar opens at 95 and never trades above 96.5 - the sale is the open, not a level the bar never reached
    raw3 = [0, 0, 1, 0, 0, 0]
    fD = apply_stop(raw3, cl2, "trail", 0.03, None, None, opens=op2, lows=lo2, rule_fills={2: 100.0, 3: 97.5}, side=1, highs=hi2, entry_day="next-open")[2]
    chk("next-open: the sale deferred from the entry bar fills at the next bar's open (95.0) even when another exit's level (97.5) sits above that open", [(f[0], f[1], round(f[2], 2), f[3]) for f in fD] == [(2, "in", 100.0, "entry"), (3, "out", 95.0, "stop")], str(fD))
    # EVERY EXIT OF A LEVEL-FILL ENTRY BAR FOLLOWS THE READING, not the stop alone: a re-entry fills at 106.7 inside bar 6, the bar that confirms its swing's end at 105.0, and closes at 104.5 - above its stop (103.5), under the swing's end
    opT = [99.0, 99.0, 99.0, 101.0, 109.0, 106.0, 106.0, 104.0, 104.0]; hiT = [99.5, 99.5, 101.0, 110.0, 109.5, 106.5, 107.0, 104.5, 104.5]
    loT = [98.5, 98.5, 98.8, 100.5, 105.0, 105.5, 104.2, 103.8, 103.8]; clT = [99.0, 99.0, 100.5, 109.0, 106.0, 106.0, 104.5, 104.0, 104.0]
    rawT = [0, 0, 1, 1, 1, 1, 1, 1, 1]
    swT = {"piv": [{"conf": 1, "hi": False, "lvl": 99.0, "px": 98.5}, {"conf": 6, "hi": True, "lvl": 105.0, "px": 110.0}], "ph": [None] * 9, "pl": [None] * 9}
    runT = lambda mode: [(f[0], f[1], round(f[2], 2), f[3]) for f in apply_stop(rawT, clT, "trail", 0.03, swT, None, opens=opT, lows=loT, rule_fills={2: 100.0}, side=1, highs=hiT, reenter=True, entry_day=mode)[2]][-2:]
    chk("the swing's end on a re-entry's own entry bar: the study books its level 105.0 that bar (a price passed before the close decided); at-the-close books the close 104.5; next-open books the next bar's open 104.0 - named the turn in all three",
        runT("close") == [(6, "in", 106.7, "re-entry"), (6, "out", 105.0, "turn")] and runT("close-price") == [(6, "in", 106.7, "re-entry"), (6, "out", 104.5, "turn")] and runT("next-open") == [(6, "in", 106.7, "re-entry"), (7, "out", 104.0, "turn")],
        str((runT("close"), runT("close-price"), runT("next-open"))))
    # THE CHART'S READER: family under the executable reading, said in the meta
    import random as _rnd
    g_ = _rnd.Random(7); tapeC = []; px_ = 100.0
    for j_ in range(400):
        o_ = px_ * (1 + g_.uniform(-0.01, 0.01)); c_ = o_ * (1 + g_.uniform(-0.03, 0.03))
        tapeC.append({"date": "d%03d" % j_, "o": o_, "h": max(o_, c_) * (1 + g_.uniform(0, 0.015)), "l": min(o_, c_) * (1 - g_.uniform(0, 0.015)), "c": c_}); px_ = c_
    key_ = lambda rs: [(x["a"], x["b"], round(x["p0"], 6), round(x["p1"], 6), x["why"]) for x in rs]
    rc_ = chart("swturnwigtrailwigre", [2, 0.5], tapeC); rn_ = family("swturnwigtrailwigre", [2, 0.5], tapeC, entry_day="entry-next-open-all"); rs_ = family("swturnwigtrailwigre", [2, 0.5], tapeC)
    chk("the chart's reader is the family under the executable reading (entry-next-open-all), its meta says so, and it differs from the study's reading on this tape (%d boxes against %d)" % (len(rc_["rects"]), len(rs_["rects"])),
        EXECUTABLE == "entry-next-open-all" and key_(rc_["rects"]) == key_(rn_["rects"]) and rc_["meta"].get("entryDay") == "entry-next-open-all" and "entryDay" not in rs_["meta"] and key_(rc_["rects"]) != key_(rs_["rects"]))
    # THE MODEL'S ORDERS UNDER THE ONE READING (2026-09-30): no buy ever rests; a day that reached its level -> a market-on-open with the stop attached
    kinds = set(); moo = None
    for k_ in range(80, len(tapeC), 3):
        for o_ in orders_after("swturnwigtrailwigre", [2, 0.5], tapeC[:k_]):
            if o_["side"] == "BUY":
                kinds.add(o_["type"])
                if moo is None and o_["why"] == "turn":
                    moo = o_
    chk("orders_after under entry-next-open-all: every buy it ever places on this tape is a market-on-open (no resting stop), and a turn's buy carries the trail child",
        kinds == {"MOO"} and moo is not None and [c["why"] for c in moo["children"]][:1] == ["trail"] and moo["children"][0]["pct"] is not None, str((kinds, moo)))
    fm, hm = fill_orders([{"side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "turn", "coid": "m", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}]}], {"o": 101.0, "h": 103.0, "l": 100.0, "c": 102.0}, None)
    fm2, hm2 = fill_orders([{"side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "turn", "coid": "m", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail", "qty": 10}]}], {"o": 101.0, "h": 103.0, "l": 98.0, "c": 102.0}, None)
    chk("the daily fill rule buys a market-on-open at the open (101) with the stop live from it: a low of 100 holds, a low of 98 (under 98.98) sells at the stop the same day",
        [(f[0], f[1]) for f in fm] == [("BUY", 101.0)] and hm == {"entry": 101.0} and [(f[0], round(f[1], 2), f[2]) for f in fm2] == [("BUY", 101.0, "turn"), ("SELL", 98.98, "trail")] and hm2 is None, str((fm, fm2)))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
