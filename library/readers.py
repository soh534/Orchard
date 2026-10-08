# -*- coding: utf-8 -*-
"""THE SWING STRATEGIES' NAMES AND THEIR TRADES' NUMBERS: the grammar of swing turn and swing break (a side, the swings' input and unit,
a stop and its unit, re-entry, the options in their fixed order) - parse / is_name, read by the engine's swing strategy
(library/swing_strategy.py), the chart and the books - and the trade rectangles a list of fills makes, with their numbers (the gain,
the deepest give-back, the worst cost), and the trade strip's streaks and totals. The strategies themselves run on the engine (the
old fold that read them as a position walk was removed 2026-10-03, engine step 5); the options the engine refuses by name until they
are written as step-by-step strategy logic still parse here, so a chip that carries one says so instead of failing to read.

Pure: no I/O, no clock.
"""
import swings as _sw

ENTRIES = ("swbreak", "swturn")                    # the readers of the swings
SIDES = ("", "both", "short")
STOP_KINDS = ("trail", "fixed", "swing", "time")
STOP_UNITS = ("atr", "wig", "pct")
GRAMMAR = "sw(break|turn)[both|short][cl|vw][atr|wig[N]][swing|time|(trail|fixed)(atr|wig[N]|pct)][re][trend][late][bb][rng][sme][smr][alb][sit][memo]"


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
    for tk in ("late",):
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


def _selftest():
    """Rigged cases with answers known by construction: the grammar, the trade rectangles and their numbers, the strip. Run: python readers.py"""
    fails = []

    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    in_family = lambda n: _sw.is_name(n) or is_name(n)        # a name the chart accepts: the structure's grammar or the strategies'
    base = {"entry": "swturn", "side": "", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "",
            "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None}
    chk("swing spec names: entry + the swing's unit + the stop + the stop's unit; the old break+trail name is no spec",
        parse("swturnwig63trailwig20re")["swin"] == 63 and parse("swturnwig63trailwig20re")["stwin"] == 20 and parse("swturnwig63trailwig20re")["re"] is True
        and parse("swturnwigtrailwig")["swin"] is None and parse("swturnwigtrailwig")["stwin"] is None
        and parse("swturnwigtrailatr") == dict(base, sunit="wig", stop="trail", stunit="atr") and parse("swbreak") == dict(base, entry="swbreak")
        and not in_family("swbreaktrail") and not in_family("swturnwigtrail")
        and parse("swturnatrswing") == dict(base, sunit="atr", stop="swing") and _sw.parse("swingswig")["entry"] == "swings"
        and parse("swturnbothwigtrailatr")["side"] == "both" and parse("swbreakshort") == dict(base, entry="swbreak", side="short"))
    chk("the options parse in their order and only where they belong: the max delay (a count of candles - no unit), the band, ranges, the small swing, after a loss, sitting out, the memo on the turn only",
        parse("swbreakshortlate") == dict(base, entry="swbreak", side="short", late="late") and parse("swturnwiglate") == dict(base, sunit="wig", late="late")
        and not in_family("swturnwiglateday") and parse("swturnwigtrailwigretrendlate")["trend"] is True and parse("swbreakbb")["bb"] is True and parse("swturnwigtrailwigrebbrng")["rng"] is True
        and parse("swturnwigtrailwigresmesmr")["sme"] is True and parse("swturnwigtrailwigresmesmr")["smr"] is True and parse("swbreakwigtrailwigresmesmralb")["alb"] is True
        and parse("swturnwigtrailwigrealbsit")["sit"] is True and parse("swturnwigtrailwigrememo")["memo"] is True
        and not in_family("swbreakmemo") and not in_family("swingsmemo") and not in_family("swingsbb") and not in_family("swbreaklateroom")
        and not in_family("swturnleg") and not in_family("swturnlateroom"))
    chk("the ground token is the measure's only: a strategy never carries it", not is_name("swturngwig") and not is_name("sweffbothwig") and not is_name("swefftrailpct"))
    tr = trade_rects([100, 101, 102, 112, 100, 99, 98, 101, 100, 102, 110, 131, 125, 85], [(11, "in", 131, "entry"), (13, "out", 85, "signal")])
    chk("swing rects: one CLOSED losing trade - bought at 131 (bar 11), sold at 85 (bar 13)", tr == [{"a": 11, "b": 13, "p0": 131, "p1": 85, "side": "long", "why": "signal"}], str(tr))
    chk("swing rects: still long -> an OPEN rect to the edge, mark-to-market", trade_rects([10, 11, 12, 13, 14], [(2, "in", 12, "entry")]) == [{"a": 2, "b": 4, "p0": 12, "p1": 14, "side": "long", "why": "open"}])
    chk("swing rects: a null tail walks the open edge back to the last REAL close", trade_rects([10, 12, 13, None, None], [(1, "in", 12, "entry")]) == [{"a": 1, "b": 2, "p0": 12, "p1": 13, "side": "long", "why": "open"}])
    chk("swing rects: a short rect from its fills, in at 12.5 on bar 1 and out at 11.2 on bar 3", trade_rects([10, 12, 13, 11, 11], [(1, "in", 12.5, "entry"), (3, "out", 11.2, "signal")], {0: -1}) == [{"a": 1, "b": 3, "p0": 12.5, "p1": 11.2, "side": "short", "why": "signal"}])
    chk("swing rects: a same-bar round trip is a one-bar rect", trade_rects([10, 12, 13], [(1, "in", 12.5, "entry"), (1, "out", 12.0, "stop"), (2, "in", 13, "entry")])
        == [{"a": 1, "b": 1, "p0": 12.5, "p1": 12.0, "side": "long", "why": "stop"}, {"a": 2, "b": 2, "p0": 13, "p1": 13, "side": "long", "why": "open"}])
    own = [10, 12, 11.5, 13, 14, 15, 13, 13.2, 12, 11]
    rm = rects_metrics(own, [(4, "in", 14, "entry"), (8, "out", 12, "signal")])
    chk("rect metrics from the fills: 14 -> 12 = -14.29 %; dd = the peak close 15 -> the 12 exit = 20 %; cl = the entry 14 -> the worst 12 = 14.29 %",
        abs(rm[0]["pct"] - (12 / 14 - 1) * 100) < 1e-9 and abs(rm[0]["dd"] - (1 - 12 / 15) * 100) < 1e-9 and abs(rm[0]["cl"] - (1 - 12 / 14) * 100) < 1e-9, str(rm))
    rs = rects_metrics([100, 95, 90, 99, 80], [(1, "in", 95, "entry"), (4, "out", 80, "signal")], {0: -1})
    chk("a short's numbers: sold at 95, covered at 80 = +15.79 %; the give-back from the best close 90 up to 99 = 10 %; the worst cost against 95 = the 99 close, 4.21 %",
        abs(rs[0]["pct"] - (1 - 80 / 95) * 100) < 1e-9 and abs(rs[0]["dd"] - (99 / 90 - 1) * 100) < 1e-9 and abs(rs[0]["cl"] - (99 / 95 - 1) * 100) < 1e-9, str(rs))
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
