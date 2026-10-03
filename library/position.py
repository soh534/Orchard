"""THE POSITION ENGINE (2026-09-30): the orders for candle i are a function of the state at candle i-1's close and the
structure known through i-1, at any resolution; candle i only fills them; the state at candle i's close follows from the fills and
candle i. Nothing that places an order ever sees the candle it fills on, so a price that was not available cannot be booked - not
checked for afterwards, impossible.

Three pure functions and the fold over them:

  orders(state)                 -> the rows resting on the book during the next candle (the trader's shape: side / type / level / pct /
                                   floor / why / children). THE ONE READING: every entry is a MARKET-ON-OPEN the
                                   candle after the one that reached its trigger (the turn's confirmation, a re-entry level, a break
                                   level, the memo level); the stop is attached to it and live from the fill; every exit is a resting
                                   order at a level set at the previous close (the stop, the swing's confirmation level), a market-on-
                                   open when the swing turned at the close with the position still held, a market-on-close for the
                                   time stop.
  execute(orders, bar, held)    -> the fills on one candle by THE ONE PRICE LAW: a market-on-open is the open; a market-on-close the
                                   close; a level is the open when the candle opened through it, the level when the candle reached it,
                                   nothing otherwise. An exit at the open leaves the candle to the entries; an exit inside the candle
                                   ends it; of several exits the one reached first fills (the higher, for a long); an entry at the open
                                   has its children live from the fill, judged by the whole candle after it. The sim broker's daily
                                   fill rule IS this function (readers.fill_orders), so the mirror, the chart and the trader's model
                                   are one machine.
  advance(state, fills, bar, known) -> the state at this candle's close: the position, the trail's peak and the level for the next
                                   candle, the re-entry / break / memo triggers this candle reached (an entry pending for the next
                                   open), the leg rule, the memo's verdicts, the structure as of this close.
  walk(...)                     -> the fold, in the shape the reader family draws from (the position per candle, the stop's level in
                                   force, the fills in time order, the trigger level in force).
"""
import math

ENTRY_WHY = {"entry": "turn", "re-entry": "re-entry", "break": "break", "memo": "memo"}      # the engine's pending kind -> the order's why
FILL_WHY = {"turn": "entry", "re-entry": "re-entry", "break": "break", "memo": "memo",       # the order's why -> the chart's fill why
            "trail": "stop", "fixed": "stop", "swing": "stop", "time": "time", "turn-exit": "signal", "swing-end": "turn", "event": "signal"}


def fill_price(exit_side, level, o, h, l):
    """THE ONE PRICE LAW for a level resting from the previous close: the open when the candle opened through it, the level when the
    candle reached it, else None. `exit_side` +1 = a sell (reached from above: the low), -1 = a buy (the high)."""
    if level is None or o is None:
        return None
    if exit_side > 0:
        if o <= level:
            return o
        return level if (l is not None and l <= level) else None
    if o >= level:
        return o
    return level if (h is not None and h >= level) else None


def orders(st):
    """The rows on the book during the candle after the state's close (see the module head). Long: sgn +1; the short side mirrors."""
    sgn = st.get("sgn", 1)
    entry_side, exit_side = ("BUY", "SELL") if sgn > 0 else ("SELL", "BUY")
    d, hiP, loP = st.get("run") or (0, None, None)
    thr = st.get("thr"); dist = st.get("dist"); kind = st.get("stop") or ""
    end_px = None                                                  # THE SWING'S CONFIRMATION LEVEL against the side: the running extreme as of this close, the unit as of this close
    if thr is not None:
        if sgn > 0 and d >= 0 and hiP is not None:
            end_px = hiP * (1 - thr)
        elif sgn < 0 and d <= 0 and loP is not None:
            end_px = loP * (1 + thr)
    out = []
    if st.get("inpos"):
        if kind in ("trail", "fixed") and st.get("lvl") is not None:
            out.append({"side": exit_side, "type": "TRAIL" if kind == "trail" else "STP", "level": st["lvl"], "pct": dist if kind == "trail" else None, "floor": st.get("floor"), "why": kind})
        elif kind == "swing" and st.get("lvl") is not None:
            out.append({"side": exit_side, "type": "STP", "level": st["lvl"], "pct": None, "floor": None, "why": "swing"})
        elif kind == "time" and st.get("bars") and st.get("entry_i") is not None and (st["i"] + 1) - st["entry_i"] >= st["bars"]:
            out.append({"side": exit_side, "type": "MOC", "level": None, "pct": None, "floor": None, "why": "time"})
        if st.get("re_pos") and st.get("leg") == -sgn:
            out.append({"side": exit_side, "type": "MOO", "level": None, "pct": None, "floor": None, "why": "swing-end"})   # held past the swing's end: out at the open
        elif end_px is not None and (not st.get("brk") or st.get("re_pos")):   # the swing's confirmation level is the TURN reader's own exit, and a re-entered position's under either reader; the break reader's exit is its own event
            out.append({"side": exit_side, "type": "STP", "level": end_px, "pct": None, "floor": None, "why": "swing-end" if st.get("re_pos") else "turn-exit"})
        return out
    pend = st.get("in_next_open")
    if pend and st.get("status", "running") == "running":
        ch = []
        floor = st.get("prev_buy") if pend == "re-entry" else None   # only a re-entry after a LOSS carries the floor
        if kind == "trail" and dist is not None:
            ch.append({"side": exit_side, "type": "TRAIL", "level": None, "pct": dist, "floor": floor, "why": "trail"})
        elif kind == "fixed" and dist is not None:
            ch.append({"side": exit_side, "type": "STP", "level": None, "pct": dist, "floor": floor, "why": "fixed"})
        elif kind == "swing" and st.get("swing_lvl") is not None:
            ch.append({"side": exit_side, "type": "STP", "level": st["swing_lvl"], "pct": None, "floor": None, "why": "swing"})
        if end_px is not None and (not st.get("brk") or pend == "re-entry"):
            ch.append({"side": exit_side, "type": "STP", "level": end_px, "pct": None, "floor": None, "why": "swing-end" if pend == "re-entry" else "turn-exit"})
        out.append({"side": entry_side, "type": "MOO", "level": None, "pct": None, "floor": None, "why": ENTRY_WHY[pend], "children": ch})
    return out


def execute(rows, bar, held, sgn=1, stop_bar=None):
    """The fills of one candle's rows by the one price law (see the module head). `held` = None when flat, else {"entry": the fill}.
    `stop_bar`, when given, is the candle the STOP rows see (the closes view: events on closes, the stop on the real range) - a stop
    that fills there comes before anything decided at the close. Returns (fills [(side, price, why)] in the candle's own order,
    held_after)."""
    c = bar.get("c")
    if c is None:
        return [], held
    o = bar.get("o"); h = bar.get("h"); l = bar.get("l")
    o = c if o is None else o; h = c if h is None else h; l = c if l is None else l
    so, sh, sl = o, h, l
    if stop_bar is not None:
        so = stop_bar.get("o") if stop_bar.get("o") is not None else o
        sh = stop_bar.get("h") if stop_bar.get("h") is not None else h
        sl = stop_bar.get("l") if stop_bar.get("l") is not None else l
    entry_side, exit_side = ("BUY", "SELL") if sgn > 0 else ("SELL", "BUY")
    first = (lambda xs: max(xs, key=lambda x: x[0])) if sgn > 0 else (lambda xs: min(xs, key=lambda x: x[0]))   # the exit reached first: the higher on the way down, the lower on the way up
    STOPS = ("trail", "fixed", "swing")
    fills = []

    def exits_of(rows_, entry_px):
        """(price, why, at_open, is_stop) for every exit row the candle fills; a child's level from the parent's fill."""
        out = []
        for od in rows_:
            if od["side"] != exit_side:
                continue
            why = od["why"]
            if od["type"] == "MOO":
                out.append((o, why, True, False)); continue
            if od["type"] == "MOC":
                out.append((c, why, False, False)); continue
            lvl = od.get("level")
            if lvl is None and od.get("pct") is not None and entry_px is not None:
                lvl = entry_px * (1 - sgn * od["pct"])
                if od.get("floor") is not None:
                    lvl = max(lvl, od["floor"]) if sgn > 0 else min(lvl, od["floor"])
            if lvl is None:
                continue
            is_stop = why in STOPS
            px = fill_price(1 if sgn > 0 else -1, lvl, so if is_stop else o, sh if is_stop else h, sl if is_stop else l)
            if px is not None:
                out.append((px, why, abs(px - (so if is_stop else o)) < 1e-12, is_stop))
        return out

    def choose(cands):
        if stop_bar is not None and any(x[3] for x in cands):
            cands = [x for x in cands if x[3]]
        at_open = [x for x in cands if x[2]]
        if at_open:
            named = [x for x in at_open if x[1] in ("swing-end", "turn-exit", "event")]   # at one price the swing's own exit is the one named
            return (named or at_open)[0]
        best = first(cands)
        same = [x for x in cands if abs(x[0] - best[0]) < 1e-12]
        named = [x for x in same if x[1] in ("swing-end", "turn-exit", "event")]
        return (named or same)[0]

    if held is not None:
        cands = exits_of(rows, held.get("entry"))
        if cands:
            px, why, at_open, _ = choose(cands)
            fills.append((exit_side, px, why)); held = None
            if not at_open:
                return fills, held                                # an exit inside the candle: nothing else fills today
    if held is None:
        for od in rows:
            if od["side"] != entry_side or od["type"] != "MOO":
                continue                                          # THE ONE READING: an entry is a market-on-open; a level is a trigger the candle before, never a resting buy
            pe = o
            fills.append((entry_side, pe, od["why"])); held = {"entry": pe}
            ec = exits_of(od.get("children") or [], pe) if stop_bar is None else []   # the children live from the fill: the whole candle after an open fill judges them; in the closes view the fill is the close - nothing of the candle is after it
            if ec:
                px, why, _, _ = choose(ec)
                fills.append((exit_side, px, why)); held = None
            break
    return fills, held


def _legs(sw, N):
    """The leg as known at each close: +1 from the bar a low was confirmed on, -1 from a high's, 0 before the first pivot."""
    leg = [0] * N
    for v in (sw["piv"] if sw else []):
        for j in range(v["conf"], N):
            leg[j] = -1 if v["hi"] else 1
    return leg


def walk(raw, closes, kind, dist, sw, bars, opens=None, lows=None, rule_fills=None, side=1, highs=None, gated=None, reenter=False, small_leg=None,
         after_loss=False, events_break=False, refused=None, real=None, memo=False, memo_ref=None, thr=None, tail=None):
    """THE FOLD over one side's candles (see the module head). Returns (pos per bar: side while in at the close, 0 otherwise; the stop's
    level in force per bar; the fills [(bar, "in" | "out", price, why)] in the chart's words; the trigger level in force per bar while
    an entry waits). `tail`, a list, receives the state at the last close - what orders() places from."""
    N = len(closes); pos = [0] * N; stopA = [None] * N; restA = [None] * N; fl = []
    rule_fills = rule_fills or {}; gated = gated or set()
    sgn = 1 if side > 0 else -1
    reach = (lambda lvl, o, h, l: o is not None and lvl is not None and ((o >= lvl or (h is not None and h >= lvl)) if sgn > 0 else (o <= lvl or (l is not None and l <= lvl))))   # the candle reached an entry trigger
    thr_at = (lambda i: thr[i] if isinstance(thr, list) else thr)
    dist_at = (lambda i: dist[i] if isinstance(dist, list) else dist)
    run = (sw.get("run") if sw else None) or []
    leg = _legs(sw, N)
    ph = (sw["ph"] if sw else [None] * N); pl = (sw["pl"] if sw else [None] * N)
    leg_end = {}
    if sw and memo:
        pv = sorted(sw["piv"], key=lambda v: v["conf"])
        for k_, v in enumerate(pv):
            if (v["hi"] and sgn > 0) or (not v["hi"] and sgn < 0):
                prev_ = next((u for u in reversed(pv[:k_]) if u["hi"] != v["hi"]), None)
                if prev_ is not None and prev_["px"]:
                    fin, fout = rule_fills.get(prev_["conf"]), rule_fills.get(v["conf"])
                    paid = (fin is not None and fout is not None and (fout - fin) * sgn > 0)
                    leg_end[v["conf"]] = (abs(v["px"] / prev_["px"] - 1), paid)
    st = {"sgn": sgn, "stop": kind or "", "bars": bars, "brk": bool(events_break), "inpos": False, "entry_px": None, "entry_i": None, "best": None, "lvl": None, "fixed_lvl": None, "swing_lvl": None,
          "re_pos": False, "floor": None, "prev_buy": None, "rest": None, "armed": False, "lost": False, "memo_on": False, "memo_legs": [], "memo_lvl": None,
          "in_next_open": None, "run": (0, None, None), "thr": None, "dist": None, "leg": 0, "bl": None, "i": -1}
    fl_ = lambda v, floor: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
    for i in range(N):
        p = closes[i]; r = raw[i] if raw is not None and i < len(raw) else None
        st_prev = st
        if p is None:
            pos[i] = side if st["inpos"] else 0
            st = dict(st, i=i)
            continue
        o = opens[i] if (opens is not None and opens[i] is not None) else p
        h = highs[i] if (highs is not None and highs[i] is not None) else p
        l = lows[i] if (lows is not None and lows[i] is not None) else p
        bar = {"o": o, "h": h, "l": l, "c": p}
        stop_bar = None
        if real is not None:
            ro, rh, rl = real[0][i], real[1][i], real[2][i]
            stop_bar = {"o": ro if ro is not None else o, "h": rh if rh is not None else h, "l": rl if rl is not None else l, "c": p}
        # ---- the book during this candle: placed at the previous close
        rows = orders(st_prev)
        if r is not None and r != side and i in rule_fills:       # the rule's own exit is a resting order at the level known at the previous close: its event says the candle reached it, at the law's price
            ev_row = {"side": "SELL" if sgn > 0 else "BUY", "type": "STP", "level": rule_fills[i], "pct": None, "floor": None, "why": "event"}
            if st_prev["inpos"]:
                rows = rows + [ev_row]
            elif st_prev["in_next_open"] is not None:              # the position exists from this candle's open: the exit rests as a child of the market-on-open
                rows = [dict(od, children=list(od.get("children") or []) + [ev_row]) if od["type"] == "MOO" and od["side"] == ("BUY" if sgn > 0 else "SELL") else od for od in rows]
        trig = None                                                # the entry trigger resting during this candle (the wait column)
        if not st_prev["inpos"] and st_prev["in_next_open"] is None:
            if st_prev["memo_on"] and st_prev["memo_lvl"] is not None:
                trig = st_prev["memo_lvl"]
            elif st_prev["armed"] and st_prev["bl"] is not None:
                trig = st_prev["bl"]
            elif st_prev["rest"] is not None:
                trig = st_prev["rest"]
        restA[i] = trig
        if st_prev["inpos"] and kind in ("trail", "fixed", "swing"):
            stopA[i] = st_prev["lvl"]
        # ---- the fills
        held = {"entry": st_prev["entry_px"]} if st_prev["inpos"] else None
        fills, held_after = execute(rows, bar, held, sgn=sgn, stop_bar=stop_bar)
        st = dict(st_prev, i=i, in_next_open=None)
        entered = None
        for sd, px, why in fills:
            if (sd == "BUY") == (sgn > 0):                         # an entry
                pend = st_prev["in_next_open"]
                fl.append((i, "in", px, FILL_WHY.get(why, why)))
                st.update(inpos=True, entry_px=px, entry_i=i, best=px, re_pos=(pend == "re-entry"), floor=(st_prev["prev_buy"] if pend == "re-entry" else None), armed=False, rest=None)
                d0 = dist_at(i - 1) if i >= 1 else None           # the stop's distance placed with the order: the unit as of the previous close
                if kind in ("trail", "fixed") and d0 is not None:
                    st["lvl"] = fl_(px * (1 - sgn * d0), st["floor"]); st["fixed_lvl"] = st["lvl"] if kind == "fixed" else None
                elif kind == "swing":
                    st["lvl"] = st_prev["swing_lvl"]
                else:
                    st["lvl"] = None
                if kind in ("trail", "fixed", "swing"):
                    stopA[i] = st["lvl"]
                entered = px
            else:                                                  # an exit
                cw = FILL_WHY.get(why, why)
                fl.append((i, "out", px, cw))
                epx = st["entry_px"]
                lost = (px - epx) * sgn <= 0 if epx is not None else True
                st.update(inpos=False, lost=lost, entry_px=None, entry_i=None, best=None, lvl=None, fixed_lvl=None)
                if memo:
                    if i in leg_end:                               # the trade's leg completed with its exit: a losing LEG joins the memo, a paying leg closes it - whatever this trade's own result
                        if leg_end[i][1]:
                            st.update(memo_on=False, memo_legs=[])
                        else:
                            st.update(memo_on=True, memo_legs=st["memo_legs"] + [leg_end[i][0]])
                    elif lost:
                        st["memo_on"] = True
                    else:
                        st.update(memo_on=False, memo_legs=[])
                    st["memo_judged"] = True
                if after_loss and lost:
                    st["armed"] = True                             # AFTER A LOSS (any exit): the break order rests at the last confirmed high until an entry
                if reenter and cw == "stop" and not (memo and lost) and not (after_loss and lost):
                    st["prev_buy"] = epx if lost else None
                    st["rest"] = (max(px, epx) if sgn > 0 else min(px, epx))
                st["re_pos"] = False; st["floor"] = None
        # ---- the close: the trail, the structure, the triggers this candle reached, the memo while watching
        if st["inpos"] and kind == "trail":
            ext = ((stop_bar["h"] if stop_bar else h) if sgn > 0 else (stop_bar["l"] if stop_bar else l))   # the whole candle came after an open fill: the extreme
            if entered is not None and stop_bar is not None:
                ext = entered                                      # the closes view fills at the close: nothing of the entry candle came after it
            if st["best"] is None or ((ext > st["best"]) if sgn > 0 else (ext < st["best"])):
                st["best"] = ext
            dnow = dist_at(i)
            if dnow is not None:
                st["lvl"] = fl_(st["best"] * (1 - sgn * dnow), st["floor"])
        elif st["inpos"] and kind == "swing":
            st["lvl"] = fl_(pl[i] if sgn > 0 else ph[i], st["floor"])
        st["run"] = run[i] if i < len(run) else (0, None, None)
        st["thr"] = thr_at(i); st["dist"] = dist_at(i); st["leg"] = leg[i]; st["bl"] = ph[i] if sgn > 0 else pl[i]
        st["swing_lvl"] = pl[i] if sgn > 0 else ph[i]
        if st["rest"] is not None and (leg[i] != sgn or (small_leg is not None and small_leg[i] != sgn) or (r == side and i in rule_fills)):
            st["rest"] = None                                      # THE LEG RULE: the swing runs against the side - the resting re-entry is cancelled; the rule's own event cancels it too
        memo_judged = st.pop("memo_judged", False)
        if memo and st["memo_on"] and not st["inpos"] and i in leg_end and not memo_judged:   # a leg with the side ended while the memo WATCHED: a losing leg joins it, a paying leg closes it
            if leg_end[i][1]:
                st.update(memo_on=False, memo_legs=[])
            else:
                st["memo_legs"] = st["memo_legs"] + [leg_end[i][0]]
        st["memo_lvl"] = None
        if memo and st["memo_on"] and st["memo_legs"] and i < len(run):     # the memo level for the next candle: the running extreme as of this close, plus the losing legs' average
            base = run[i][2] if sgn > 0 else run[i][1]
            if base is not None:
                st["memo_lvl"] = base * (1 + sgn * sum(st["memo_legs"]) / len(st["memo_legs"]))
        if not st["inpos"] and entered is None:                    # THE TRIGGERS this candle reached, seen from its close: the entry is the next candle's open
            pend = None
            if st_prev["memo_on"] and st_prev["memo_lvl"] is not None and reach(st_prev["memo_lvl"], o, h, l):
                pend = "memo"
            if pend is None and st_prev["memo_on"] and r == side and i in rule_fills and memo_ref is not None:
                memo_ref.append((i, st_prev["memo_lvl"], side))   # under the memo a turn is not bought: the entry waits at the level
            if pend is None and not st_prev["memo_on"] and r == side and i in rule_fills and i not in gated:
                bl = st_prev["bl"]
                if after_loss and st_prev["lost"] and not events_break and not (bl is not None and ((rule_fills[i] >= bl) if sgn > 0 else (rule_fills[i] <= bl))):
                    st["armed"] = True                             # AFTER A LOSS: a turn is not enough - the entry waits for the break
                    if refused is not None:
                        refused.append((i, bl, side))
                    if st_prev["armed"] and bl is not None and reach(bl, o, h, l):
                        pend = "break"                             # the refused turn's own candle ran on to the break level
                else:
                    pend = "break" if (st_prev["armed"] and bl is not None) else "entry"
            if pend is None and st_prev["armed"] and st_prev["bl"] is not None and reach(st_prev["bl"], o, h, l):
                pend = "break"
            if pend is None and st_prev["rest"] is not None and reach(st_prev["rest"], o, h, l) and (small_leg is None or small_leg[i] == sgn):
                pend = "re-entry"
            if pend is not None and pend != "entry" and leg[i] != sgn:
                pend = None                                        # THE LEG RULE REACHES EVERY DEFERRED ENTRY (2026-09-30): the candle that reached the level turned the swing against the side - no order for the next open; the trigger stays (the re-entry level, the break order, the memo) for a later candle
            if pend is not None:
                st["in_next_open"] = pend
                if pend != "re-entry":
                    st["rest"] = None
                if pend == "break":
                    st["armed"] = False
        pos[i] = side if st["inpos"] else 0
    if tail is not None:
        tail.append(dict(st, leg_next=st["leg"]))
    return pos, stopA, fl, restA


def _selftest():
    """The law, case by case, with answers known by construction. Run: python position.py"""
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    # the price law
    chk("a sell level the candle opened through fills at the open", fill_price(1, 100.0, 98.0, 103.0, 97.0) == 98.0)
    chk("a sell level the candle reached from above fills at the level", fill_price(1, 100.0, 102.0, 103.0, 99.0) == 100.0)
    chk("a sell level the candle never reached does not fill", fill_price(1, 100.0, 102.0, 103.0, 100.5) is None)
    chk("a buy level: the open through it, the level when reached, nothing otherwise", (fill_price(-1, 100.0, 101.0, 102.0, 99.0), fill_price(-1, 100.0, 99.0, 101.0, 98.0), fill_price(-1, 100.0, 99.0, 99.5, 98.0)) == (101.0, 100.0, None))
    # a market-on-open entry with its stop live from the fill
    moo = [{"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn", "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.02, "floor": None, "why": "trail"}, {"side": "SELL", "type": "STP", "level": 95.0, "pct": None, "floor": None, "why": "turn-exit"}]}]
    f1, h1 = execute(moo, {"o": 100.0, "h": 103.0, "l": 98.5, "c": 102.0}, None)
    chk("a market-on-open buys the open (100) with the stop at 98 live from it; a low of 98.5 holds", f1 == [("BUY", 100.0, "turn")] and h1 == {"entry": 100.0}, str(f1))
    f2, h2 = execute(moo, {"o": 100.0, "h": 103.0, "l": 97.0, "c": 102.0}, None)
    chk("the same candle with a low of 97 stops the position at 98 the same candle", f2 == [("BUY", 100.0, "turn"), ("SELL", 98.0, "trail")] and h2 is None, str(f2))
    fl_ = [dict(moo[0], children=[dict(moo[0]["children"][0], floor=101.0)])]
    f3, h3 = execute(fl_, {"o": 100.0, "h": 103.0, "l": 99.0, "c": 102.0}, None)
    chk("THE FLOOR ABOVE THE OPEN (the case that inflated the study): bought at the open 100, the stop's floor 101 is already through - sold at the OPEN, 100, a zero trade, never at 101",
        f3 == [("BUY", 100.0, "turn"), ("SELL", 100.0, "trail")] and h3 is None, str(f3))
    # exits while held
    held = {"entry": 100.0}
    rows = [{"side": "SELL", "type": "TRAIL", "level": 97.0, "pct": 0.03, "floor": None, "why": "trail"}, {"side": "SELL", "type": "STP", "level": 98.0, "pct": None, "floor": None, "why": "turn-exit"}]
    chk("two exits on one candle: the higher (the swing's 98) fills first on the way down", execute(rows, {"o": 101.0, "h": 101.5, "l": 96.0, "c": 96.5}, held)[0] == [("SELL", 98.0, "turn-exit")])
    chk("a candle that opens through both exits: the open, named the swing's own exit", execute(rows, {"o": 95.0, "h": 96.0, "l": 94.0, "c": 95.5}, held)[0] == [("SELL", 95.0, "turn-exit")])
    chk("an exit at the open leaves the candle to the entries: stopped at the open 95, the market-on-open pending for the same candle buys that open",
        execute(rows + [{"side": "BUY", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "turn", "children": []}], {"o": 95.0, "h": 97.0, "l": 94.0, "c": 96.5}, held)[0] == [("SELL", 95.0, "turn-exit"), ("BUY", 95.0, "turn")])
    chk("an exit inside the candle ends it: stopped at 97 inside the candle, nothing else fills that candle; a level buy is no order the engine speaks",
        execute([rows[0], {"side": "BUY", "type": "STP", "level": 98.0, "pct": None, "floor": None, "why": "turn", "children": []}], {"o": 99.0, "h": 99.5, "l": 96.0, "c": 98.5}, held)[0] == [("SELL", 97.0, "trail")] and execute([{"side": "BUY", "type": "STP", "level": 98.0, "pct": None, "floor": None, "why": "turn", "children": []}], {"o": 99.0, "h": 99.5, "l": 96.0, "c": 98.5}, None)[0] == [])
    chk("a market-on-close (the time stop) fills at the close", execute([{"side": "SELL", "type": "MOC", "level": None, "pct": None, "floor": None, "why": "time"}], {"o": 101.0, "h": 102.0, "l": 100.0, "c": 101.5}, held)[0] == [("SELL", 101.5, "time")])
    chk("a closes-only candle (no open, high or low) fills every level at the close", execute(rows, {"c": 96.0}, held)[0] == [("SELL", 96.0, "turn-exit")])
    chk("the closes view: the stop sees the real range and comes before anything decided at the close - the real low 96 through 97 fills the stop at 97, not the swing exit the closes-only candle would name",
        execute(rows, {"c": 96.5}, held, stop_bar={"o": 101.0, "h": 101.5, "l": 96.0, "c": 96.5})[0] == [("SELL", 97.0, "trail")])
    # the short side mirrors
    srows = [{"side": "BUY", "type": "TRAIL", "level": 103.0, "pct": 0.03, "floor": None, "why": "trail"}]
    chk("a short's stop is above and fills at the level when the high reaches it", execute(srows, {"o": 101.0, "h": 104.0, "l": 100.0, "c": 102.0}, {"entry": 100.0}, sgn=-1)[0] == [("BUY", 103.0, "trail")])
    # the fold: a tape with a low confirmed on bar 2 -> the entry is bar 3's OPEN, the stop live from it; the swing's end confirmed on bar 6 -> out at its level
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import swings as _sw
    hs = [100, 96, 101, 103, 106, 108, 104, 105]; ls = [99, 94, 99, 101.5, 104, 106, 100, 103]; op = [99.5, 95.5, 99.5, 102, 105, 107, 103, 104]; cs = [99.2, 95, 100.5, 102.5, 105.5, 107.5, 101, 104.5]
    sw = _sw.lines(hs, ls, 0.05); raw, rf = _sw.turn_events(sw, cs, op)
    posn, stp, fl, rest = walk(raw, cs, "trail", 0.03, sw, None, opens=op, lows=ls, highs=hs, rule_fills=rf, side=1, thr=0.05)
    lo_conf = next(v["conf"] for v in sw["piv"] if not v["hi"])
    chk("the fold: the low 94 confirms on bar %d (the level 98.7 reached); the entry is the NEXT candle's open, not the level" % lo_conf,
        fl[:1] == [(lo_conf + 1, "in", op[lo_conf + 1], "entry")], str((sw["piv"], fl)))
    hi = [v for v in sw["piv"] if v["hi"]]
    chk("the fold: bar 6 opens at 103, through the stop in force (peak 108 x 0.97 = 104.76, set at bar 5's close): stopped at the OPEN, 103 - never at the level the candle never traded; the swing's own level 102.6 sat below",
        fl[1:2] == [(6, "out", 103, "stop")] and abs(stp[6] - 104.76) < 1e-9, str((fl, stp, [(v["conf"], v["lvl"]) for v in hi])))
    chk("the stop's level in force per candle is set at the previous close from the running high: bar 4 = 103 x 0.97 (the high of bar 3, the entry's own candle)", abs(stp[4] - 103 * 0.97) < 1e-9, str(stp))
    # BY CONSTRUCTION: orders() at each close, executed on the next candle, ARE the fold's fills
    import random
    rg = random.Random(5); px = 50.0; tape = []
    for i in range(400):
        o = px * (1 + rg.gauss(0, 0.008)); c = o * (1 + 0.01 * math.sin(i / 9.0) + rg.gauss(0, 0.015))
        tape.append({"o": o, "h": max(o, c) * (1 + abs(rg.gauss(0, 0.006))), "l": min(o, c) * (1 - abs(rg.gauss(0, 0.006))), "c": c}); px = c
    H = [b["h"] for b in tape]; L = [b["l"] for b in tape]; O = [b["o"] for b in tape]; C = [b["c"] for b in tape]
    thrv = 0.04; sw2 = _sw.lines(H, L, thrv); raw2, rf2 = _sw.turn_events(sw2, C, O)
    tails = []
    ok = True; n_in = 0; first_bad = None
    for i in range(30, 399):
        t_ = []
        walk(raw2[:i + 1], C[:i + 1], "trail", 0.03, {"piv": [v for v in sw2["piv"] if v["conf"] <= i], "ph": sw2["ph"], "pl": sw2["pl"], "run": sw2["run"]}, None, opens=O[:i + 1], lows=L[:i + 1], highs=H[:i + 1], rule_fills={k: v for k, v in rf2.items() if k <= i}, side=1, reenter=True, thr=thrv, tail=t_)
        rows = orders(t_[0])
        held = {"entry": t_[0]["entry_px"]} if t_[0]["inpos"] else None
        got, _ = execute(rows, tape[i + 1], held)
        posf, stpf, flf, restf = walk(raw2[:i + 2], C[:i + 2], "trail", 0.03, {"piv": [v for v in sw2["piv"] if v["conf"] <= i + 1], "ph": sw2["ph"], "pl": sw2["pl"], "run": sw2["run"]}, None, opens=O[:i + 2], lows=L[:i + 2], highs=H[:i + 2], rule_fills={k: v for k, v in rf2.items() if k <= i + 1}, side=1, reenter=True, thr=thrv)
        want = [(("BUY" if a == "in" else "SELL"), p_) for (b_, a, p_, w_) in flf if b_ == i + 1]
        if [(s_, p_) for s_, p_, _w in got] != want:
            ok = False; first_bad = first_bad or (i + 1, got, want)
        n_in += len(want)
    chk("BY CONSTRUCTION over a 400-candle tape with re-entry: orders() at every close, executed on the next candle, give exactly the fold's fills on that candle (%d fills)" % n_in, ok and n_in > 20, str(first_bad))
    # the invariant: every fill inside its candle
    posA, stpA, flA, restA = walk(raw2, C, "trail", 0.03, sw2, None, opens=O, lows=L, highs=H, rule_fills=rf2, side=1, reenter=True, thr=thrv)
    inside = all(L[b] - 1e-9 <= p_ <= H[b] + 1e-9 for (b, a, p_, w) in flA)
    chk("every fill of the fold lies inside its own candle's range (%d fills)" % len(flA), inside and len(flA) > 20)
    chk("every entry of the fold is the candle's open (%d entries)" % sum(1 for f in flA if f[1] == "in"), all(abs(p_ - O[b]) < 1e-12 for (b, a, p_, w) in flA if a == "in"))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
