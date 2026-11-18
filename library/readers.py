# -*- coding: utf-8 -*-
"""THE SWING STRATEGIES' NAMES AND THEIR TRADES' NUMBERS: the grammar of swing turn and swing break (a side, the swings' input and unit,
a stop and its unit, re-entry, the options in their fixed order) - parse / is_name, read by the engine's swing strategy
(library/swing_strategy.py), the chart and the books - and the trade strip's streaks and totals. The trades themselves - their boxes and
their numbers - are the book's (library/trades.py, the one source for every pane, 2026-10-18). The strategies themselves run on the engine (the
old fold that read them as a position walk was removed 2026-10-03, engine step 5); the options the engine refuses by name until they
are written as step-by-step strategy logic still parse here, so a chip that carries one says so instead of failing to read.

Pure: no I/O, no clock.
"""
import swings as _sw
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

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


def strip(bands, merge=True):
    """THE TRADE STRIP'S NUMBERS (2026-10-03, served - the page compounded them): `bands` = one source's trades on screen as
    (a, b, pct) - the visible part of each trade and its whole gain in percent. merge: consecutive bands of one sign become one
    streak spanning the run, its percentage the run's compounded result. -> {"streaks": [[a, b, pct, n]] in order of start,
    "total": every band's percentage compounded (the same merged or not), None with no bands, "atOnce": the most positions held at once}.
    A ROW WHOSE TRADES OVERLAP HAS NO SUM (2026-11-04, a name held by several pairs of a mix read 'Σ +730.8%' against a whole of x2.15): compounding is one position after
    another; several at once multiply into a number that means nothing, so such a row gives no streaks and no total, only how many it holds. One that ends at the open another begins at is no overlap.
    WHAT A ROW ADDED TO THE WHOLE (2026-11-05, the board): a band may carry a fourth number, what its trade added to the book in points (strategy.backtest, the ledger's own): -> "added", their sum. Compounding such a row's boxes would only give the fund's own gain."""
    added = [x[3] for x in bands if len(x) > 3]
    bands = [x[:3] for x in bands]
    said = {"added": sum(added)} if added else {}
    open_ends, at_once = [], 0
    for a, b, _p in sorted(bands, key=lambda x: x[0]):
        open_ends = [e for e in open_ends if e > a]
        open_ends.append(b)
        at_once = max(at_once, len(open_ends))
    if at_once > 1:
        return dict(said, streaks=[], total=None, atOnce=at_once)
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
    return dict(said, streaks=out, total=total, atOnce=at_once)


def _selftest():
    """Rigged cases with answers known by construction: the grammar, the trade rectangles and their numbers, the strip. Run: python readers.py"""
    fails = []

    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    in_family = lambda n: _sw.is_name(n) or is_name(n)        # a name the chart accepts: the structure's grammar or the strategies'
    base = {"entry": "swturn", "side": "", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "",
            "sme": False, "smr": False, "alb": False, "sit": False, "memo": False, "swin": None, "stwin": None}
    bd = strip([(0, 5, 10.0, 1.25), (5, 8, -20.0, -0.5)], False)
    chk("a row whose bands carry what they added says their sum, and its boxes still make their streaks", bd["added"] == 0.75 and len(bd["streaks"]) == 2 and bd["atOnce"] == 1 and "added" not in strip([(0, 5, 10.0)]), bd)
    ov = strip([(0, 5, 10.0), (3, 8, 20.0), (4, 9, 5.0)])
    chk("A ROW WHOSE TRADES OVERLAP HAS NO SUM: three at once, no streaks, no total, how many said; one that ends where the next begins is one position after another, compounded", ov == {"streaks": [], "total": None, "atOnce": 3} and strip([(0, 5, 10.0), (5, 8, 10.0)])["atOnce"] == 1 and abs(strip([(0, 5, 10.0), (5, 8, 10.0)])["total"] - 21.0) < 1e-9, ov)
    sb = strip([(0, 3, 19.6), (4, 9, -7.1), (10, 10, -0.3), (11, 20, -8.9), (21, 30, 8.5)], merge=False)
    sm = strip([(0, 3, 19.6), (4, 9, -7.1), (10, 10, -0.3), (11, 20, -8.9), (21, 30, 8.5)])
    ow = strip([(0, 3, 19.6), (2, 9, -7.1)])
    chk("A SOURCE WHOSE TRADES ARE HELD TOGETHER GIVES ITS STRETCHES AS BANDS: stretches follow one another (one's last candle, the next's first after it), so the row is one position after another - one band each with merging off, the total their product (the money's growth: 1.196 x 0.929 x 0.997 x 0.911 x 1.085), the losses of three in a row one streak with merging on; trades that still overlap (another source) give no sum, as before",
        sb["atOnce"] == 1 and len(sb["streaks"]) == 5 and abs(sb["total"] - ((1.196 * 0.929 * 0.997 * 0.911 * 1.085) - 1) * 100) < 1e-9 and [s_[:2] for s_ in sm["streaks"]] == [[0, 3], [4, 20], [21, 30]] and sm["streaks"][1][3] == 3
        and abs(sm["total"] - sb["total"]) < 1e-9 and ow == {"streaks": [], "total": None, "atOnce": 2}, (sb, sm, ow))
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
    s1 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0), (8, 9, -5.0), (10, 12, 4.0)])
    chk("the strip merged: in order of start, +10 and +10 make one +21 streak over 0..4 (two trades), -2 and -5 one -6.9 over 5..9, +4 alone; the total compounds every band",
        [[a, b, round(p, 6), n] for a, b, p, n in s1["streaks"]] == [[0, 4, 21.0, 2], [5, 9, -6.9, 2], [10, 12, 4.0, 1]] and abs(s1["total"] - (1.1 * 1.1 * 0.98 * 0.95 * 1.04 - 1) * 100) < 1e-9, str(s1))
    s2 = strip([(5, 7, -2.0), (0, 2, 10.0), (3, 4, 10.0)], merge=False)
    chk("the strip unmerged: every trade its own band, the same total; no bands = no total",
        [[a, b, p, n] for a, b, p, n in s2["streaks"]] == [[0, 2, 10.0, 1], [3, 4, 10.0, 1], [5, 7, -2.0, 1]] and abs(s2["total"] - (1.1 * 1.1 * 0.98 - 1) * 100) < 1e-9 and strip([]) == {"streaks": [], "total": None, "atOnce": 0}, str(s2))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
