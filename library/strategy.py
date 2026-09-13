"""The STRATEGY ENGINE (L3) — the browser's decision layer + backtest + ledger, ported to the server line for
line ([[server-computes-client-renders]]): the browser names a strategy and its knobs, the server returns the
`bt` object (held / equity / legs / adds / fills / drawdowns) and the ledger reconstructed FROM the legs; the
panel and the chart draw it and compute nothing.

The DECISION LAYER stays pure (Garden's rule): every strategy is prep(cfg, U) -> decide(i) over the universe
matrix U (the SAME S&P point-in-time slice the browser decodes from /universe?set=sp500 — dataset.bin through
the umask, mirrored value for value: int/scale in double, NULL -> None, mfm from h/l/c). No I/O in a strategy.

Parity target: viz/index.html's engine block (decisions / backtest / applyExits / holdRet / atrSeries /
drawdownTracks / tradeLegs / basketLegs / ledger / STRATEGIES) — the in-page
parity check (/?parity=1, "engine") runs the JS on the identical inputs and asserts eq/legs/ledger agree to
machine epsilon; ledger.resid == 0 is the built-in reconciliation invariant.
"""

import datetime as dt
import json
import math
import threading
from pathlib import Path

import candles as _c
import dataset_query as dq

CASH = "$CASH"
HORIZONS = [("1d", 1), ("1mo", 21), ("3mo", 63), ("6mo", 126), ("1y", 252), ("2y", 504), ("5y", 1260)]
MOM_TVOL, MOM_VOLWIN = 0.12, 126
HERE = Path(__file__).resolve().parent


def _jsround(x):
    return int(math.floor(x + 0.5))


# ---------------------------------------------------------------- the universe matrix -------------------
_UNI = {}
_UNI_LOCK = threading.Lock()                     # ONE BUILD (2026-09-06, measured: two requests missing together each built the same universe, 11 s apiece, interleaved on one GIL)


def _rec_of(ds, m, mask):
    """One INSTR-shaped record from a dataset member: the browser's _decodeSlice, value for value (int/scale in
    double, NULL -> None, mask -> None), + mfm from h/l/c. mask None = the RAW full-history record."""
    N = len(ds["dates"]); NULL = ds["null"]; SC = ds["scales"]
    rec = {k: m.get(k) for k in ("t", "name", "sector", "sector_src", "gics", "sic", "cik", "issuer_primary", "type", "kind", "shares", "class_shares", "eps", "first", "last")}
    rec["earn"] = m.get("earn") or []
    first = m["first"]
    for fld in ds["fields"]:
        a = dq._ints(ds, m, fld).tolist(); sc = SC[fld]
        full = [None] * N
        for j, x in enumerate(a):
            if x != NULL and (mask is None or mask[j]):
                full[first + j] = x / sc
        rec[fld] = full
    h, l, c = rec["h"], rec["l"], rec["px"]
    rec["mfm"] = [(((c[i] - l[i]) - (h[i] - c[i])) / (h[i] - l[i]) if (h[i] is not None and l[i] is not None and c[i] is not None and h[i] > l[i]) else None) for i in range(N)]
    return rec


def raw_rec(tk):
    """The RAW (unmasked, full-history) record of one ticker — what the chart draws; None if unknown."""
    ds = dq._load()
    m = _c._rec(ds, tk)
    return _rec_of(ds, m, None) if m is not None else None


def universe(kind="sp500", floor=50e6):
    """The engine's inputs, mirroring the browser's _decodeSlice of /universe?set=<kind> + /series?tickers=SPY,RSP:
    {dates, stocks: [rec], INSTR: {t: rec}, spy: rec|None} where rec = {t, name, sector, gics, sic, shares, eps,
    earn, first, last, px, o, h, l, vol, vw, mfm} — full-calendar Python lists (None outside the mask), values
    = stored int / scale (the same double the browser gets). Cached per dataset mtime."""
    ds = dq._load()
    key = (ds["mtime"], kind, float(floor))
    if _UNI.get("key") == key:
        return _UNI["u"]
    with _UNI_LOCK:                                  # a concurrent asker waits for the build in progress, then reads it
        if _UNI.get("key") == key:
            return _UNI["u"]
        return _universe_build(ds, key, kind, floor)


def _universe_build(ds, key, kind, floor):
    rec_of = lambda m, mask: _rec_of(ds, m, mask)
    stocks = []
    for m in ds["recs"]:
        mask = dq.umask(ds, m, kind, floor)
        if mask.any():
            stocks.append(rec_of(m, mask))
    INSTR = {r["t"]: r for r in stocks}
    spy = rsp = None
    for m in ds["recs"]:
        if m["t"] == "SPY":
            spy = rec_of(m, None)
        elif m["t"] == "RSP":
            rsp = rec_of(m, None)
    if spy is not None:
        INSTR["SPY"] = {"t": "SPY", "o": spy["o"], "px": spy["px"]}   # the browser's BENCH.SPY: open + close ONLY (no h/l — an ATR stop on SPY uses close-to-close ranges there, so here too)
    if rsp is not None:
        INSTR["RSP"] = rsp
    u = {"dates": ds["dates"], "stocks": stocks, "INSTR": INSTR, "spy": INSTR.get("SPY"), "kind": kind, "floor": float(floor)}   # identity for downstream caches (strategy_wild core)
    _UNI.clear(); _UNI.update(key=key, u=u)
    return u


# ---------------------------------------------------------------- series helpers ----------------------
def hist_rolled_over(h, i):
    return i >= 2 and h[i] is not None and h[i - 1] is not None and h[i - 2] is not None and h[i] < h[i - 1] and h[i - 1] < h[i - 2]


def hist_rising(h, i):
    return i >= 1 and h[i] is not None and h[i - 1] is not None and h[i] >= 0 and h[i] > h[i - 1]


def ema_series(arr, period):
    """EMA seeded with the SMA of the first `period` values, None during warm-up; a None carries the last value."""
    k = 2 / (period + 1); out = [None] * len(arr)
    e = None; run = 0.0; n = 0
    for i, v in enumerate(arr):
        if v is None:
            out[i] = e; continue
        if e is None:
            run += v; n += 1
            if n == period:
                e = run / period; out[i] = e
            continue
        e = v * k + e * (1 - k); out[i] = e
    return out


def macd_series(arr, fast=12, slow=26, sig_n=9):
    f = ema_series(arr, fast); s = ema_series(arr, slow)
    line = [(f[i] - s[i]) if (f[i] is not None and s[i] is not None) else None for i in range(len(arr))]
    sig = ema_series(line, sig_n)
    hist = [(line[i] - sig[i]) if (line[i] is not None and sig[i] is not None) else None for i in range(len(arr))]
    return {"line": line, "sig": sig, "hist": hist}


def drawdown_tracks(eq, a, b):
    N = len(eq); out = {}
    for lbl, H in HORIZONS:
        val = [None] * N; pk = [None] * N; tr = [None] * N
        run = 0.0; runPk = None; runTr = None
        for t in range(a, b + 1):
            hi = -math.inf; hiIdx = t
            for k in range(max(a, t - H), t + 1):
                v = 0.0 if eq[k] is None else eq[k]                # JS null coerces to 0 in `>` and `/` — mirrored (a null benchmark day)
                if v > hi:
                    hi = v; hiIdx = k
            dd = (1 - (0.0 if eq[t] is None else eq[t]) / hi) if hi > 0 else 0.0
            if t - a >= H:
                if dd > run:
                    run = dd; runPk = hiIdx; runTr = t
                val[t] = run; pk[t] = runPk; tr[t] = runTr
        out[lbl] = {"val": val, "pk": pk, "tr": tr}
    return out


def _pf(rec, PF, i):
    a = rec.get(PF) if rec is not None else None
    return a[i] if a is not None else None


def step_parts(INSTR, held, i, PF, hFills=None, hExits=None, hEntries=None):
    """THE ONE STEP (2026-09-13): the day-i return (i-1 -> i) of every name on the book at day i-1's close, as {tk: (w, r)} -
    the equity compounds the sum of w x r, the ledger attributes each name's part to its leg; one computation, two readers. A
    single name is the book with weight 1, stepping FILL TO FILL: bought on day i-1 at its entry fill (else that day's price),
    left on day i at its exit fill (else that day's price) - a stop's day steps to the stop's fill, never through a close the
    position did not see. A basket steps price to price, a ladder's stop fill (hFills) standing in for the day's price."""
    h = held[i - 1]
    if h == CASH or h is None:
        return {}
    one, w = _one_name(h, channels=bool(hExits or hEntries))
    if one is not None:                                          # one name, long or short: the side is the sign of the weight (a short gains when the price falls)
        s = INSTR.get(one); fresh = (i - 1 == 0) or held[i - 2] != h
        pa = hEntries[i - 1] if (fresh and hEntries and hEntries.get(i - 1) is not None) else _pf(s, PF, i - 1)
        X = hExits.get(i) if (hExits and held[i] != h) else None
        pb = X["px"] if X is not None else _pf(s, PF, i)
        return {one: (w, (pb / pa - 1) if (pa is not None and pb is not None and pa > 0) else 0.0)}
    fd = hFills.get(i) if hFills else None
    out = {}
    for tk, w in h.items():
        s = INSTR.get(tk); pa = _pf(s, PF, i - 1)
        pb = fd[tk] if (fd is not None and fd.get(tk) is not None) else _pf(s, PF, i)
        out[tk] = (w, (pb / pa - 1) if (pa is not None and pb is not None and pa > 0) else 0.0)
    return out


def hold_ret(INSTR, h, i, PF, fills_day=None):
    """Day-i return (i-1 -> i) of holding h: CASH | ticker | {ticker: weight}, price to price (the momentum sheets)."""
    if h == CASH or h is None:
        return 0.0
    if isinstance(h, str):
        s = INSTR.get(h); pa = _pf(s, PF, i - 1); pb = _pf(s, PF, i)
        return (pb / pa - 1) if (pa is not None and pb is not None and pa > 0) else 0.0
    r = 0.0
    for tk, w in h.items():
        s = INSTR.get(tk); pa = _pf(s, PF, i - 1)
        pb = fills_day[tk] if (fills_day is not None and fills_day.get(tk) is not None) else _pf(s, PF, i)
        if pa is not None and pb is not None and pa > 0:
            r += w * (pb / pa - 1)
    return r


def atr_series(inst):
    """Wilder ATR(14) from daily H/L/C (a closes-only series uses the close as the bar)."""
    px = inst["px"]; H = inst.get("h"); L = inst.get("l"); n = len(px)
    out = [None] * n; atr = None; seed = []
    for i in range(1, n):
        h = H[i] if (H is not None and H[i] is not None) else px[i]
        l = L[i] if (L is not None and L[i] is not None) else px[i]
        pc = px[i - 1]
        if h is None or l is None or pc is None:
            out[i] = atr; continue
        tr = max(h - l, abs(h - pc), abs(pc - l))
        if atr is None:
            seed.append(tr)
            if len(seed) == 14:
                atr = sum(seed) / 14
        else:
            atr = (atr * 13 + tr) / 14
        out[i] = atr
    return out


# ---------------------------------------------------------------- the one-name book ------------------
def _one_name(h, channels=True):
    """A ONE-NAME BOOK (2026-09-14): a single-name strategy holds a ticker string (long) or {ticker: w} with the side in the sign
    of w (a reader short). Returns (name, w) or (None, 0) for cash / a basket. With channels=False a one-name dict book is not
    taken as single (the baskets' price-to-price step)."""
    if isinstance(h, str) and h != CASH:
        return h, 1.0
    if channels and isinstance(h, dict) and len(h) == 1:
        tk = next(iter(h))
        return tk, float(h[tk])
    return None, 0.0


# ---------------------------------------------------------------- the exit layer ---------------------
def apply_exits(U, held, cfg, PF, exits=None, entries=None):
    """The EXIT LAYER on top of a single-name strategy - a stop (fixed / ATR / trailing) and a time exit - as RESTING ORDERS, in
    THE ONE CONVENTION of the trade layer (2026-09-13): a position leaves ON the day of its fill, at the fill, for a reason, and
    held[i] is the book at day i's close. The stop is placed from the ENTRY FILL (the strategy's own, else its price that day)
    and is in force from the NEXT day, whatever the fill - a daily book cannot hold a same-day round trip, and the reader's own
    stop speaks the same law. It fills at the level when the low touches it, at the open when the day opens through it. The time exit is judged at
    the close (not profitable after N days) and fills at the next day's open. When the strategy's own exit falls on a stop's
    day the FIRST FILL IN TIME wins: an exit at the open is the first print; a resting level (a reader's) against the stop's
    level - the higher fills, being reached first on the way down; an exit at the close is the last, after any stop touched
    during the day; at one price the strategy's own exit is the one named. Both write ONE channel, exits = {day: {px, why}},
    why = "signal" (the strategy's own) | "stop" | "time". Cooldown: days after a stop or time exit before the same name may be
    re-taken. A ONE-NAME BOOK may be short ({name: -1}, a reader's side, 2026-09-14): everything mirrors - the stop above, from
    the trough close, the high touching it, the lower of two levels first on the way up, the time exit on "not below the entry".
    cfg = {s: ""|"f7"|"a2"|"t10"..., t: int, cool: int}. Returns {held, exits, nStops, nTime, nWhip}."""
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    s_, t_, cool = cfg["s"], cfg["t"], cfg["cool"]
    exits = exits or {}; entries = entries or {}
    heldX = [CASH] * N; out = {}; lastStop = {}
    st = {"cur": CASH, "name": None, "sd": 1, "s0": -1, "E": None, "hiC": None, "stop": None, "timeDue": False, "nStops": 0, "nTime": 0, "nWhip": 0}   # hiC = the best close since the entry: the peak for a long, the trough for a short
    atr_cache = {}
    PREF = {"signal": 0, "stop": 1, "time": 2}

    def atr_of(inst):
        k = inst["t"]
        if k not in atr_cache:
            atr_cache[k] = atr_series(inst)
        return atr_cache[k]

    def bar(inst, i):
        return (inst["o"][i] if inst.get("o") is not None else None, inst["h"][i] if inst.get("h") is not None else None, inst["l"][i] if inst.get("l") is not None else None, inst["px"][i])

    def stop_cands(inst, i):                                       # (when, price, why): when 0 = at the open, 1 = a level touched during the day, 2 = at the close; mirrored for a short (the level above, the high touching it)
        stop = st["stop"]; sd = st["sd"]
        if stop is None:
            return []
        o, h, l, c = bar(inst, i)
        if stop.get("pct") is not None and st["hiC"] is not None:
            stop["lvl"] = (max(stop["lvl"], st["hiC"] * (1 - stop["pct"])) if sd > 0 else min(stop["lvl"], st["hiC"] * (1 + stop["pct"])))   # trailing: the best close BEFORE this day less (long) / plus (short) the distance
        x = l if sd > 0 else h
        hit = (lambda v: v <= stop["lvl"]) if sd > 0 else (lambda v: v >= stop["lvl"])
        if o is not None and hit(o):
            return [(0, o, "stop")]
        if x is not None and hit(x):
            return [(1, stop["lvl"], "stop")]
        if x is None and c is not None and hit(c):
            return [(2, c, "stop")]
        return []

    def leave(i, cands):
        sd = st["sd"]
        when, px, why = min(cands, key=lambda cd: (cd[0], -cd[1] * sd, PREF[cd[2]]))   # the first fill in time; among levels the one reached first (the higher on the way down, the lower on the way up); at one price the strategy's own
        out[i] = {"px": px, "why": why}
        if why in ("stop", "time"):
            st["nStops" if why == "stop" else "nTime"] += 1; lastStop[st["name"]] = {"day": i, "fill": px, "sd": sd}
        st["cur"] = CASH; st["name"] = None; st["stop"] = None; st["timeDue"] = False

    def wanted(i):
        nm, w = _one_name(held[i])
        if nm is None:
            return CASH, None, 1
        if lastStop.get(nm) and i - lastStop[nm]["day"] <= cool:   # the cooldown: days after a stop or time exit before the same name may be taken again, either side
            return CASH, None, 1
        return held[i], nm, (1 if w > 0 else -1)

    for i in range(N):
        want, wname, wsd = wanted(i)
        cur = st["cur"]
        if cur != CASH:
            inst = INSTR[st["name"]]; sd = st["sd"]; o, h, l, c = bar(inst, i)
            cands = []
            if st["timeDue"]:                                      # the time exit rests as a market-on-open order
                fo = o if o is not None else c
                if fo is not None:
                    cands.append((0, fo, "time"))
            else:
                cands += stop_cands(inst, i)
            if want != cur:                                        # the strategy leaves today (or switches), at its own fill
                X = exits.get(i)
                if X is not None:
                    cands.append((2 if X["why"] == "time" else 0 if (o is not None and X["px"] == o) else 1, X["px"], X["why"]))
                else:
                    p = _pf(inst, PF, i)
                    if p is not None:
                        cands.append((0 if PF == "o" else 2, p, "signal"))
            if cands:
                leave(i, cands)
                want, wname, wsd = wanted(i)                       # the cooldown counts from this fill
            else:
                if t_ and (i - st["s0"] + 1) >= t_ and c is not None and st["E"] is not None and ((c <= st["E"]) if sd > 0 else (c >= st["E"])):
                    st["timeDue"] = True                           # judged at this close (not profitable after N days): fills at the next open
                if c is not None and (st["hiC"] is None or ((c > st["hiC"]) if sd > 0 else (c < st["hiC"]))):
                    st["hiC"] = c
        if st["cur"] == CASH and want != CASH:
            inst = INSTR.get(wname); sd = wsd
            E = entries.get(i) if entries.get(i) is not None else _pf(inst, PF, i)
            st.update(cur=want, name=wname, sd=sd, s0=i, E=E, hiC=E, stop=None, timeDue=False)
            ls = lastStop.get(wname)
            if ls and E is not None and i - ls["day"] <= 21 and ((E > ls["fill"]) if sd > 0 else (E < ls["fill"])):
                st["nWhip"] += 1                                   # re-taken worse within a month of the stop
            if E is not None and s_:
                if s_[0] == "f":
                    st["stop"] = {"lvl": E * (1 - sd * float(s_[1:]) / 100)}
                elif s_[0] == "a":
                    a0 = atr_of(inst)[i - 1] if i > 0 else None
                    if a0 is not None:
                        st["stop"] = {"lvl": E - sd * float(s_[1:]) * a0}
                elif s_[0] == "t":
                    st["stop"] = {"pct": float(s_[1:]) / 100, "lvl": E * (1 - sd * float(s_[1:]) / 100)}
        heldX[i] = st["cur"]
    return {"held": heldX, "exits": out, "nStops": st["nStops"], "nTime": st["nTime"], "nWhip": st["nWhip"]}


# ---------------------------------------------------------------- decisions / backtest -----------------
class Decide:
    """A prep's product: decide(i) -> CASH | ticker | {tk: w}, plus the optional per-day side channels the
    ladders / resting stops attach (fills, adds, buyF)."""
    def __init__(self, fn, fills=None, adds=None, buyF=None, exits=None, entries=None):
        self.fn, self.fills, self.adds, self.buyF, self.exits, self.entries = fn, fills, adds, buyF, exits, entries   # exits / entries = {day: price}: a swing reader's own fills (resting orders' levels, 2026-09-13) - the position left ON that day at the price / was bought ON that day at the price

    def __call__(self, i):
        return self.fn(i)


def decisions(U, strat, cfg):
    """held[] over the whole history for a strategy: decide(i - lag), lag 0 for close-executed / fillClose
    strategies else 1 (next open); noReb strategies replay the prep's target SETS as a SHARE BOOK."""
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    decide = strat["prep"](cfg, U) if strat.get("prep") else None
    lag = 0 if ((strat["key"] == "signal" and (cfg.get("signalExec") == "close" or _reader_spec(cfg.get("spec")))) or strat.get("fillClose")) else 1   # a swing reader fills at the close by its own definition
    held = [CASH] * N
    for i in range(1, N):
        held[i] = decide(i - lag) if decide is not None else CASH
    fills = decide.fills if (decide is not None and decide.fills) else None
    exits = decide.exits if (decide is not None and decide.exits) else None
    entries = decide.entries if (decide is not None and decide.entries) else None
    adds = decide.adds if (decide is not None and decide.adds) else None
    buyF = decide.buyF if (decide is not None and decide.buyF) else None
    if strat.get("noReb"):
        P = lambda tk2: INSTR[tk2]["px"] if tk2 in INSTR else None
        cash = 1.0; sh = {}; lp = {}
        def at(tk2, i2):
            px2 = P(tk2); v = px2[i2] if px2 is not None else None
            if v is not None and v > 0:
                lp[tk2] = v; return v
            return lp.get(tk2)
        for i in range(N):
            tgt = held[i] if isinstance(held[i], dict) else None
            for tk in list(sh.keys()):
                if tgt is not None and tk in tgt:
                    continue
                f = fills[i][tk] if (fills is not None and fills.get(i) is not None and fills[i].get(tk) is not None) else at(tk, i)
                if f is not None and f > 0:
                    cash += sh[tk] * f
                del sh[tk]; lp.pop(tk, None)
            val = 0.0
            for tk in sh:
                v = at(tk, i)
                if v is not None and v > 0:
                    val += sh[tk] * v
            eqNow = cash + val
            if tgt is not None:
                entr = []; need = 0.0
                for tk, w2 in tgt.items():
                    if tk not in sh:
                        px2 = P(tk)
                        if px2 is not None and px2[i] is not None and px2[i] > 0:
                            entr.append((tk, w2, px2[i])); need += w2 * eqNow
                scale = min(1.0, max(0.0, cash) / need) if need > 0 else 0.0
                for tk, w2, p2 in entr:
                    D = w2 * eqNow * scale
                    if D > 0:
                        cash -= D; sh[tk] = sh.get(tk, 0.0) + D / p2; lp[tk] = p2
            val2 = 0.0; w3 = {}
            for tk in sh:
                v = at(tk, i)
                if v is not None and v > 0:
                    v2 = sh[tk] * v; val2 += v2; w3[tk] = v2
            eq2 = cash + val2
            if eq2 > 0 and w3:
                for tk in w3:
                    w3[tk] /= eq2
                held[i] = w3
            else:
                held[i] = CASH
    return {"held": held, "fills": fills, "adds": adds, "buyF": buyF, "exits": exits, "entries": entries}


def trade_legs(U, held, a, b, PF, exits=None, entries=None):
    """The legs of a single-name book over [a, b], in THE ONE CONVENTION (2026-09-13): a leg runs from its entry fill (the
    strategy's own, else the price of its first day) to its exit fill on the day it left - the exits channel says the price and
    WHY ("signal": the strategy's own exit, "stop", "time"); a day it left without a fill in the channel is priced at that day's
    price, why "signal"; a leg still held at b ends AT b, marked at b's close, why "open"."""
    dates, INSTR = U["dates"], U["INSTR"]; legs = []; s0 = a
    for i in range(a + 1, b + 2):
        if i > b or held[i] != held[i - 1]:
            t, w = _one_name(held[i - 1])
            if t is not None:
                short = w < 0
                s = INSTR.get(t); inP = entries[s0] if (entries and entries.get(s0) is not None) else _pf(s, PF, s0)
                X = exits.get(i) if (exits and i <= b) else None
                if X is not None:
                    outP, outIdx, why = X["px"], i, X["why"]
                elif i > b:
                    outP = (s["px"][b] if s["px"][b] is not None else _pf(s, PF, b)) if s is not None else None; outIdx = b; why = "open"
                else:
                    outP = _pf(s, PF, i); outIdx = i; why = "signal"
                ret = (outP / inP - 1) if (inP and outP and inP > 0) else None
                legs.append({"ticker": t, "inIdx": s0, "inDate": dates[s0], "inPrice": inP, "outIdx": outIdx, "outDate": dates[outIdx], "outPrice": outP,
                             "ret": ret, "why": why, "short": short, "retDir": (-ret if (short and ret is not None) else ret)})
            s0 = i
    return legs


def basket_legs(U, held, a, b, PF, fills):
    dates, INSTR = U["dates"], U["INSTR"]; open_ = {}; legs = []
    keys = lambda h: h if isinstance(h, dict) else None
    for i in range(a, b + 2):
        cur = None if i > b else keys(held[i]); prev = keys(held[i - 1]) if i > a else None
        if prev is not None:
            for tk in prev:
                if cur is not None and tk in cur and ((prev.get(tk) or 0) >= 0) == ((cur.get(tk) or 0) >= 0):
                    continue                      # still held on the SAME SIDE; a sign flip closes the leg and reopens below (legacy all-positive books: identical path)
                st = open_.get(tk)
                if st is None:
                    continue
                s = INSTR.get(tk); isEnd = i > b
                inP = _pf(s, PF, st)
                fillP = fills[i][tk] if (not isEnd and fills and fills.get(i) is not None and fills[i].get(tk) is not None) else None
                if fillP is not None:
                    outP = fillP
                elif s is None:
                    outP = None
                elif isEnd:
                    outP = s["px"][b] if s["px"][b] is not None else _pf(s, PF, b)
                else:
                    outP = _pf(s, PF, i)
                ret = (outP / inP - 1) if (inP and outP and inP > 0) else None
                short = bool(isinstance(held[st], dict) and (held[st].get(tk) or 0) < 0)   # bool(): ladder books hold numpy floats, and a numpy bool poisons json.dumps
                legs.append({"ticker": tk, "inIdx": st, "inDate": dates[st], "inPrice": inP, "outIdx": b if isEnd else i, "outDate": dates[b if isEnd else i], "outPrice": outP,
                             "ret": ret, "short": short, "retDir": (-ret if (short and ret is not None) else ret), "why": ("open" if isEnd else "stop" if fillP is not None else "signal")})
                del open_[tk]
        if cur is not None:
            for tk in cur:
                if open_.get(tk) is None:
                    open_[tk] = i
    pre = keys(held[a - 1]) if a > 0 else None
    for L in legs:
        if L["inIdx"] == a and pre is not None and L["ticker"] in pre:
            L["carried"] = True
    legs.sort(key=lambda x: x["inIdx"])
    return legs


# ---------------------------------------------------------------- the strategies -----------------------
def _flow_prefix(s):
    """Prefix sums of mfm*vol*px (0 where any is missing) — the O(1) window net flow."""
    n = len(s["px"]); P = [0.0] * (n + 1)
    m_, v_, p_ = s["mfm"], s["vol"], s["px"]
    for k in range(n):
        m, v, p = m_[k], v_[k], p_[k]
        P[k + 1] = P[k] + (m * v * p if (m is not None and v is not None and p is not None) else 0.0)
    return P


def _top_flow(stocks, pre, i, W):
    """The most-green name over the window ending at i, its index, and the most-red total."""
    g = None; gi = -1; G = -math.inf; R = math.inf
    for si, s in enumerate(stocks):
        if s["px"][i] is None:
            continue
        nf = pre[si][i + 1] - pre[si][max(0, i - W + 1)]
        if nf > G:
            G = nf; g = s["t"]; gi = si
        if nf < R:
            R = nf
    return g, gi, G, R


def prep_sp500bh(cfg, U):
    return Decide(lambda i: "SPY" if U["spy"] is not None else CASH)


def prep_netflow(cfg, U):
    W = cfg["W"]; stocks = U["stocks"]; pre = [_flow_prefix(s) for s in stocks]
    def decide(i):
        if i < W - 1:
            return CASH
        g, gi, G, R = _top_flow(stocks, pre, i, W)
        return g if (g is not None and G > abs(R)) else CASH
    return Decide(decide)


def prep_netflow_macd(cfg, U):
    W = cfg["W"]; stocks = U["stocks"]; pre = [_flow_prefix(s) for s in stocks]
    macds = [macd_series(s["px"]) for s in stocks]
    def decide(i):
        if i < W - 1:
            return CASH
        g, gi, G, R = _top_flow(stocks, pre, i, W)
        if g is None or G <= abs(R):
            return CASH
        m = macds[gi]
        if m["line"][i] is None or m["sig"][i] is None or m["line"][i] < m["sig"][i]:
            return CASH
        return g
    return Decide(decide)


def _flow_osc_prep(cfg, U, daily):
    W = cfg["W"]; stocks = U["stocks"]
    slow = max(2, _jsround(W / 3)); fast = max(1, _jsround(W / 8)); sigN = max(1, _jsround(W / 10))
    pre = []; hist = []
    for s in stocks:
        n = len(s["px"]); P = [0.0] * (n + 1); f = [0.0] * n
        for k in range(n):
            m, v, p = s["mfm"][k], s["vol"][k], s["px"][k]
            flow = m * v * p if (m is not None and v is not None and p is not None) else 0.0
            f[k] = flow; P[k + 1] = P[k] + flow
        pre.append(P)
        line = f if daily else P[1:]
        fe = ema_series(line, fast); se = ema_series(line, slow)
        macd = [(fe[t] - se[t]) if (fe[t] is not None and se[t] is not None) else None for t in range(n)]
        sig = ema_series(macd, sigN)
        hist.append([(macd[t] - sig[t]) if (macd[t] is not None and sig[t] is not None) else None for t in range(n)])
    st = {"cur": CASH, "ci": -1}
    def decide(i):
        if i < W - 1:
            return CASH
        g, gi, G, R = _top_flow(stocks, pre, i, W)
        if st["cur"] == CASH:
            if g is not None and G > abs(R) and hist_rising(hist[gi], i):
                st["cur"] = g; st["ci"] = gi
        elif hist_rolled_over(hist[st["ci"]], i):
            st["cur"] = CASH; st["ci"] = -1
        return st["cur"]
    return Decide(decide)


def prep_netflow_osc(cfg, U):
    return _flow_osc_prep(cfg, U, daily=False)


def prep_flow_macd_rate(cfg, U):
    return _flow_osc_prep(cfg, U, daily=True)


def prep_topcap(cfg, U):
    stocks = U["stocks"]
    known = [s for s in stocks if s.get("shares") is not None]     # ranked by COMPANY cap: a name without a share count is EXCLUDED and said so; a sibling class of a multi-class issuer is not a second company — its primary carries the cap on the days the primary trades
    sib = sum(1 for s in stocks if s.get("issuer_primary") and s["issuer_primary"] != s["t"])
    noshares = len(stocks) - len(known)
    U["_notes"] = U.get("_notes", []) + ([f"largest market cap: {noshares} of {len(stocks)} names have no share count and are excluded"] if noshares else []) + ([f"{sib} sibling share class(es) ranked through their primary listing"] if sib else [])
    by_t = U["INSTR"]
    def decide(i):
        g = None; G = -math.inf
        for s in known:
            if s["px"][i] is None:
                continue
            ip = s.get("issuer_primary")
            if ip and ip != s["t"] and ip in by_t and by_t[ip]["px"][i] is not None:
                continue                                           # the primary trades today: it carries the company's cap
            mc = s["shares"] * s["px"][i]
            if mc > G:
                G = mc; g = s["t"]
        return CASH if g is None else g
    return Decide(decide)


def prep_topret(cfg, U):
    W = cfg["W"]; stocks = U["stocks"]
    def decide(i):
        g = None; G = -math.inf
        for s in stocks:
            px = s["px"]
            if i - W < 0 or px[i] is None or px[i - W] is None or px[i - W] <= 0:
                continue
            r = px[i] / px[i - W] - 1
            if r > G:
                G = r; g = s["t"]
        return CASH if g is None else g
    return Decide(decide)


def _rolling_vol_fn(px, VOLW):
    """Prefix sums of daily returns -> O(1) trailing VOLW-day realized daily vol (needs 40 valid returns)."""
    n = len(px); P1 = [0.0] * (n + 1); P2 = [0.0] * (n + 1); CNT = [0] * (n + 1)
    for k in range(n):
        a = px[k - 1] if k > 0 else None; b2 = px[k]
        r = (b2 / a - 1) if (a is not None and b2 is not None and a > 0) else None
        P1[k + 1] = P1[k] + (r if r is not None else 0.0); P2[k + 1] = P2[k] + (r * r if r is not None else 0.0); CNT[k + 1] = CNT[k] + (1 if r is not None else 0)
    def vol(i):
        k0 = max(0, i - VOLW + 1); cnt = CNT[i + 1] - CNT[k0]
        if cnt < 40:
            return None
        m = (P1[i + 1] - P1[k0]) / cnt; v2 = (P2[i + 1] - P2[k0]) / cnt - m * m
        return math.sqrt(v2) if v2 > 0 else None
    return vol


def _vol_target(U, wts, N):
    """Portfolio-level 12% vol target, long-only cap at 1x (de-risk only), over the schedule's own returns."""
    INSTR = U["INSTR"]
    ret = [0.0] * N
    for i in range(1, N):
        ret[i] = hold_ret(INSTR, wts[i - 1], i, "px")
    scaled = [None] * N
    for i in range(N):
        w = wts[i]
        if w is None:
            continue
        sc = 1.0
        if i >= MOM_VOLWIN:
            m = 0.0
            for k in range(i - MOM_VOLWIN + 1, i + 1):
                m += ret[k]
            m /= MOM_VOLWIN
            v = 0.0
            for k in range(i - MOM_VOLWIN + 1, i + 1):
                d = ret[k] - m; v += d * d
            v /= (MOM_VOLWIN - 1)
            rv = math.sqrt(v * 252)
            if rv > 0:
                sc = min(1.0, MOM_TVOL / rv)
        scaled[i] = {t: x * sc for t, x in w.items()}
    return scaled


def _week_ids(dates):
    epoch = dt.date(1970, 1, 1)
    return [int(math.floor(((dt.date.fromisoformat(d) - epoch).days + 3) / 7)) for d in dates]


def prep_ema_trend(cfg, U):
    W = cfg["W"]; dates, stocks = U["dates"], U["stocks"]; N = len(dates); sz = cfg["momN"]; vt = cfg["momVol"]
    fastN = max(3, _jsround(W / 3)); slopeN = max(5, _jsround(W / 5))
    THR = 0.005 * (slopeN / 10); DEVMAX = 3; VOLW = 60
    wk = _week_ids(dates)
    S = [{"s": s, "slow": ema_series(s["px"], W), "fast": ema_series(s["px"], fastN), "vol": _rolling_vol_fn(s["px"], VOLW)} for s in stocks]
    wts = [None] * N; cur = None
    for i in range(N):
        weekEnd = (i == N - 1) or (wk[i + 1] != wk[i])
        if i >= W + VOLW and weekEnd:
            cand = []
            for X in S:
                px = X["s"]["px"][i]
                if px is None:
                    continue
                sl = X["slow"][i]; sl0 = X["slow"][i - slopeN]; f = X["fast"][i]; v = X["vol"](i)
                if sl is None or sl0 is None or sl0 <= 0 or f is None or v is None or v <= 0:
                    continue
                slope = sl / sl0 - 1
                if slope <= THR:
                    continue
                if f <= sl:
                    continue
                stretched = (px - sl) / (v * sl) > DEVMAX
                if stretched and not (cur is not None and cur.get(X["s"]["t"]) is not None):
                    continue
                cand.append((slope, X["s"]["t"], v))
            cand.sort(key=lambda c: c[0], reverse=True)
            k = min(sz, len(cand))
            if k == 0:
                cur = None
            else:
                top = cand[:k]; sInv = 0.0
                for c in top:
                    sInv += 1 / c[2]
                cur = {}
                for c in top:
                    cur[c[1]] = (1 / c[2]) / sInv
        wts[i] = cur
    if not vt:
        return Decide(lambda i: wts[i] if wts[i] is not None else CASH)
    scaled = _vol_target(U, wts, N)
    return Decide(lambda i: scaled[i] if scaled[i] is not None else CASH)


def prep_xover(cfg, U):
    W = cfg["W"]; dates, stocks = U["dates"], U["stocks"]; N = len(dates); K = cfg["momN"]; vt = cfg["momVol"]
    fastN = max(3, _jsround(W / 3)); THRUST = 0.15; TLOOK = 5
    S = []
    for s in stocks:
        fast = ema_series(s["px"], fastN); slow = ema_series(s["px"], W); n = len(s["px"])
        spread = [None] * n
        for k in range(n):
            if fast[k] is not None and slow[k] is not None and slow[k] > 0:
                spread[k] = (fast[k] - slow[k]) / slow[k]
        S.append({"s": s, "fast": fast, "slow": slow, "spread": spread, "sm": ema_series(spread, 3), "vol": _rolling_vol_fn(s["px"], 60)})
    wts = [None] * N; active = {}; count = 0
    for i in range(N):
        if i >= W + 60:
            for X in S:
                tk = X["s"]["t"]
                if not active.get(tk):
                    continue
                gone = X["s"]["px"][i] is None
                crossDown = X["fast"][i] is not None and X["slow"][i] is not None and X["fast"][i] <= X["slow"][i]
                if gone or crossDown or hist_rolled_over(X["sm"], i):
                    del active[tk]; count -= 1
            cands = []
            for X in S:
                tk = X["s"]["t"]
                if active.get(tk) or X["s"]["px"][i] is None:
                    continue
                f0, s0, f1, s1 = X["fast"][i - 1], X["slow"][i - 1], X["fast"][i], X["slow"][i]
                if f0 is None or s0 is None or f1 is None or s1 is None or not (f0 <= s0 and f1 > s1):
                    continue
                sp1 = X["spread"][i]; sp0 = X["spread"][i - TLOOK]; v = X["vol"](i)
                if sp1 is None or sp0 is None or v is None or v <= 0:
                    continue
                thrust = (sp1 - sp0) / TLOOK / v
                if thrust < THRUST:
                    continue
                if X["slow"][i] < X["slow"][i - TLOOK]:
                    continue
                cands.append((thrust, tk))
            cands.sort(key=lambda c: c[0], reverse=True)
            for c in cands:
                if count >= K:
                    break
                active[c[1]] = True; count += 1
        if count:
            wts[i] = {tk: 1 / K for tk in active}
    if not vt:
        return Decide(lambda i: wts[i] if wts[i] is not None else CASH)
    scaled = _vol_target(U, wts, N)
    return Decide(lambda i: scaled[i] if scaled[i] is not None else CASH)


def _reader_spec(spec):
    """True when a Signal-test spec is a swing READER (swing break / swing turn, any unit, any stop): its fills are its own."""
    try:
        import indicators as I
        name = str(spec or "").split(":")[0]
        return name in I.SERIES_FN and I._swing_parse(name)["entry"] in I.SWING_ENTRIES
    except Exception:
        return False


def prep_signal(cfg, U):
    """The Signal test: long the ticker while the chip's series is > 0. The series is the SERVER's own
    indicator (viz/indicators.py, the same spec the chart draws) over the ticker's daily candles — the
    chart's series (what the user sees): raw, or under the chart's own-moves lens when cfg.own names one
    (candles.candles(own=) — "the signal reads what the chart shows"; the P&L still prices the REAL stock).
    cfg: ticker, spec (e.g. "swtrail:2b"), col (the response column, e.g. "swtrail:2b:sig"), i0/i1 (the
    visible bar range, for window-relative specs), own (rspy|rall|rclu|rpair or None)."""
    tk = cfg.get("ticker"); spec = cfg.get("spec"); col = cfg.get("col") or spec; own = cfg.get("own") or None
    if not tk or not spec or tk not in U["INSTR"]:
        return Decide(lambda i: CASH)
    import indicators as I
    cands = _c.candles(tk, "1D", own=own)
    r = I.indicators([spec], ticker=tk, res="1D", i0=cfg.get("i0"), i1=cfg.get("i1"), own=own)
    vals = r["cols"].get(col)
    if vals is None:
        raise ValueError(f"signal column {col!r} not in {sorted(r['cols'])}")
    exits = entries = None
    if _reader_spec(spec):
        exits = {}; entries = {}                      # ONE CONVENTION with the exit layer: the day the position left, its fill and why (its own turn / break = "signal", its own stop, its own time stop)
        for rc in (r.get("rects") or {}).get(spec) or []:
            ba = cands[rc["a"]] if rc["a"] < len(cands) else None
            if ba is not None and ba.get("di") is not None:
                entries[ba["di"]] = rc["p0"]
            bar = cands[rc["b"]] if (rc["why"] != "open" and rc["b"] < len(cands)) else None
            if bar is not None and bar.get("di") is not None:
                exits[bar["di"]] = {"px": rc["p1"], "why": rc["why"]}
    N = len(U["dates"]); sig = [None] * N
    for c, v in zip(cands, vals):
        if c.get("di") is None:                       # the FORMING bar (today, still trading): the engine consumes SETTLED sessions only — a backtest may never read a bar that is still changing (the chart may show it; the strategy layer must not)
            continue
        sig[c["di"]] = v
    def decide(i):                                    # the reader's POSITION (2026-09-14): +1 = the name long, -1 = the name short (a one-name book with weight -1), 0 = cash
        v = sig[i] if 0 <= i < N else None
        return CASH if (v is None or v == 0) else (tk if v > 0 else {tk: -1.0})
    return Decide(decide, exits=exits, entries=entries)


STRATEGIES = {
    "signal": {"label": "Signal test", "prep": prep_signal},
    "sp500bh": {"label": "S&P 500 buy & hold", "prep": prep_sp500bh},
    "netflow": {"usesW": True, "label": "Net-flow follow", "prep": prep_netflow, "warmup": lambda W: W},
    "netflowMacd": {"usesW": True, "label": "Net-flow + price-MACD", "prep": prep_netflow_macd, "warmup": lambda W: max(W, 35)},
    "netflowOsc": {"usesW": True, "label": "Net-flow + flow-MACD", "prep": prep_netflow_osc, "warmup": lambda W: W},
    "flowMacdRate": {"usesW": True, "label": "Net-flow + flow-MACD (rate)", "prep": prep_flow_macd_rate, "warmup": lambda W: W},
    "topcap": {"label": "Largest market cap", "prep": prep_topcap},
    "topret": {"usesW": True, "label": "Highest return (window)", "prep": prep_topret, "warmup": lambda W: W},
    "emaTrend": {"usesW": True, "label": "EMA trend basket", "basket": True, "knobN": True, "reb": "weekly", "prep": prep_ema_trend, "warmup": lambda W: W + 60},
    "xover": {"usesW": True, "label": "Aggressive EMA crossover", "basket": True, "reb": "event-driven", "prep": prep_xover, "warmup": lambda W: W + 60},
}
for _k, _v in STRATEGIES.items():
    _v["key"] = _k


def register(key, strat):
    """The wild composites / leaderPair / swtrailAll / signal register from their own modules (strategy_wild.py,
    engine_signal.py) — one registry, one engine."""
    strat["key"] = key
    STRATEGIES[key] = strat


# ---------------------------------------------------------------- backtest + ledger --------------------
def backtest(U, cfg):
    """cfg: {strategy, W, a, b, momN, momVol, exitStop, exitTime, exitCool, ticker, spec, signalExec}.
    -> the browser's bt object (JSON-ready) — held / eq / spyEq / PF / fills / adds / buyF / dd / ddBench /
    legs / exit / basket / a / b."""
    strat = STRATEGIES[cfg["strategy"]]
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    a, b = int(cfg["a"]), int(cfg["b"])
    basket = bool(strat.get("basket"))
    xcfg = {"s": cfg.get("exitStop") or "", "t": int(cfg.get("exitTime") or 0), "cool": int(cfg.get("exitCool") or 0)}
    xOn = bool(xcfg["s"] or xcfg["t"]) and not basket
    D = decisions(U, strat, cfg)
    held = D["held"]; hFills, hAdds, hBuyF, hExits, hEntries = D["fills"], D["adds"], D["buyF"], D.get("exits"), D.get("entries")
    PF = "px" if ((cfg["strategy"] == "signal" and (cfg.get("signalExec") == "close" or _reader_spec(cfg.get("spec")))) or strat.get("fillClose")) else "o"
    exit_ = None
    if xOn:                                                      # the exit layer writes into the SAME channel as the strategy's own fills: one convention, one reader of it below
        X = apply_exits(U, held, xcfg, PF, hExits, hEntries); held = X["held"]; hExits = X["exits"]; exit_ = {"stops": X["nStops"], "time": X["nTime"], "whip": X["nWhip"]}
    eq = [1.0] * N
    for i in range(a + 1, b + 1):
        r = sum(w * rr for w, rr in step_parts(INSTR, held, i, PF, hFills, hExits, hEntries).values())   # THE ONE STEP: the same computation the ledger attributes
        if hBuyF and hBuyF.get(i):
            for tk, trs in hBuyF[i].items():
                s2 = INSTR.get(tk); pc = _pf(s2, PF, i)
                if pc is None:
                    continue
                for tr in trs:
                    if tr["fill"] > 0:
                        r += tr["dw"] * (pc / tr["fill"] - 1)
        eq[i] = eq[i - 1] * (1 + r)
    for i in range(b + 1, N):
        eq[i] = eq[b]
    spyEq = [None] * N
    # listed after the window's first day has no price at `a`; the line is normalised at the first priced day in the window instead
    # of being dropped whole, and its drawdown runs from there
    if cfg["strategy"] == "signal":
        s = INSTR.get(cfg.get("ticker") or "")
        ser = s.get(PF) if s is not None else None
    elif U["spy"] is not None:
        ser = U["spy"]["o"]
    else:
        ser = None
    a0 = next((i for i in range(a, b + 1) if ser is not None and ser[i] is not None and ser[i] > 0), None)
    if a0 is not None:
        for i in range(a0, b + 1):
            spyEq[i] = (ser[i] / ser[a0]) if ser[i] is not None else None
    if basket:
        legs = basket_legs(U, held, a, b, PF, hFills)
    else:
        legs = trade_legs(U, held, a, b, PF, hExits, hEntries)
    return {"held": held, "eq": eq, "spyEq": spyEq, "PF": PF, "fills": hFills, "exits": hExits, "entries": hEntries, "adds": hAdds, "buyF": hBuyF, "dd": drawdown_tracks(eq, a, b),
            "ddBench": drawdown_tracks(spyEq, a0, b) if a0 is not None else None, "legs": legs, "exit": exit_, "basket": basket, "a": a, "b": b, "benchStart": a0}


def ledger(U, bt):
    """Every buy/sell/add in time order and the result RECONSTRUCTED from them: one name's dollars on day i =
    eq[i-1]·w·r attributed to the leg open through it; realized + open must equal eq[b]-eq[a] (resid ~ 0)."""
    dates, INSTR = U["dates"], U["INSTR"]
    PF = bt.get("PF") or "o"; legs = bt.get("legs") or []; byTk = {}
    for k, L in enumerate(legs):
        byTk.setdefault(L["ticker"], []).append(k)
    pnl = [0.0] * len(legs); eq = bt["eq"]; held = bt["held"]
    for i in range(bt["a"] + 1, bt["b"] + 1):
        base = eq[i - 1]
        if bt.get("buyF") and bt["buyF"].get(i):
            for tk, trs in bt["buyF"][i].items():
                s = INSTR.get(tk); pc = _pf(s, PF, i)
                if pc is None:
                    continue
                c2 = 0.0
                for tr in trs:
                    if tr["fill"] > 0:
                        c2 += base * tr["dw"] * (pc / tr["fill"] - 1)
                ks = byTk.get(tk)
                if not ks or not c2:
                    continue
                for k in ks:
                    if legs[k]["inIdx"] < i <= legs[k]["outIdx"]:
                        pnl[k] += c2; break
        for tk, (w, rr) in step_parts(INSTR, held, i, PF, bt.get("fills"), bt.get("exits"), bt.get("entries")).items():   # THE ONE STEP, attributed: a single name reconciles like a basket
            c = base * w * rr
            ks = byTk.get(tk)
            if not ks:
                continue
            for k in ks:
                if legs[k]["inIdx"] < i <= legs[k]["outIdx"]:
                    pnl[k] += c; break
    # `held[i][tk]` IS that share — the book is carried as weights — so the share is exact, and the cash is that
    # share x the portfolio ON THAT DAY: a strategy that always buys 8% reads 8% every time while the cash grows
    # with the portfolio. `cost` is in the ledger's own unit (a share of the starting stake, like `pnl`), so the
    # panel renders it in dollars against the same start box and it stays summable with everything else there.
    def _wt(i, tk):
        h = held[i] if 0 <= i < len(held) else None
        if isinstance(h, dict):
            return float(h.get(tk) or 0.0)
        return 1.0 if h == tk else 0.0

    ev = []
    if bt.get("adds"):
        for di, lst in bt["adds"].items():
            i2 = int(di); nth = {}
            if not (bt["a"] < i2 <= bt["b"]):     # the WINDOW's ledger holds the WINDOW's events: an add past b belongs to no leg here and its buyF was never consumed by this eq path — unclipped, a pinned parity window drifted by one event the day a new session landed an add (2026-08-25)
                continue
            for a2 in lst:
                tk = a2["tk"]; k = nth.get(tk, 0); nth[tk] = k + 1
                dw = bt["buyF"][i2][tk][k]["dw"]   # the engine's own record of this add: dollars spent / the book at the last close (strategy_wild writes adds and buyF together, same order) — NOT held[i]-held[i-1], which carries the touch day's drift (measured: +3.1% median / +12.5% mean overstatement over 558 adds)
                ev.append({"idx": i2, "kind": "add", "tk": tk, "date": dates[i2], "price": a2["price"], "frac": a2["frac"], "stage": a2["stage"],
                           "w": dw, "cost": dw * eq[i2 - 1]})
    for k, L in enumerate(legs):
        wIn = _wt(L["inIdx"], L["ticker"])
        ev.append({"idx": L["inIdx"], "kind": "buy", "tk": L["ticker"], "date": L["inDate"], "price": L["inPrice"], "leg": k, "carried": bool(L.get("carried")),
                   "w": wIn, "cost": wIn * eq[L["inIdx"]], "short": bool(L.get("short"))})
        if L["why"] != "open":
            ev.append({"idx": L["outIdx"], "kind": "sell", "tk": L["ticker"], "date": L["outDate"], "price": L["outPrice"], "leg": k,
                       "ret": (L.get("retDir") if L.get("retDir") is not None else L["ret"]), "pnl": pnl[k], "days": L["outIdx"] - L["inIdx"], "short": bool(L.get("short"))})
    ev.sort(key=lambda x: (-x["idx"], 0 if x["kind"] == "sell" else 1, x["tk"]))   # newest first; sells before buys on a day; then ticker
    realized = 0.0; openPnl = 0.0
    for k, L in enumerate(legs):
        if L["why"] == "open":
            openPnl += pnl[k]
        else:
            realized += pnl[k]
    curve = eq[bt["b"]] - eq[bt["a"]]
    return {"ev": ev, "pnl": pnl, "realized": realized, "openPnl": openPnl, "curve": curve, "resid": realized + openPnl - curve, "nLegs": len(legs), "nOpen": sum(1 for L in legs if L["why"] == "open")}


def _same_hold(a, b):
    """Membership-equal (ignores weight drift): the browser's sameHold."""
    if a is b or a == b:
        return True
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return set(a.keys()) == set(b.keys())


def _strat_lens(desc, W):
    if desc.get("mode") == "strat":
        return [max(1, _jsround(W / 8)), max(2, _jsround(W / 3)), max(1, _jsround(W / 10))]
    return [12, 26, 9]


def _strat_hist(desc, stock, W):
    """The histogram series a flow/price-MACD strategy decides on (the browser's stratHist)."""
    f, s_, sg = _strat_lens(desc, W)
    if desc["key"] == "macd":
        return macd_series(stock["px"], f, s_, sg)["hist"]
    n = len(stock["px"]); P = [0.0] * (n + 1); fl = [0.0] * n
    for k in range(n):
        m, v, p = stock["mfm"][k], stock["vol"][k], stock["px"][k]
        flow = m * v * p if (m is not None and v is not None and p is not None) else 0.0
        fl[k] = flow; P[k + 1] = P[k] + flow
    line = P[1:] if desc["key"] == "fmacd" else fl
    return macd_series(line, f, s_, sg)["hist"] if desc["key"] in ("fmacd", "frate") else None


CHECK_IND = {                                                   # strategies with a self-audit: (the signal they decide on, holdOk(hist, k))
    "netflowMacd": ({"key": "macd", "mode": "classic"}, lambda h, k: h[k] is not None and h[k] >= 0),
    "netflowOsc": ({"key": "fmacd", "mode": "strat"}, lambda h, k: not hist_rolled_over(h, k)),
    "flowMacdRate": ({"key": "frate", "mode": "strat"}, lambda h, k: not hist_rolled_over(h, k)),
}


def check_strategy(U, strat, cfg, held):
    """The panel's self-audit (the browser's checkStrategy): held days vs the strategy's own signal, trade
    count, one-day churn — counted inside the tested window."""
    INSTR = U["INSTR"]; N = len(U["dates"]); W = cfg["W"]
    ind = CHECK_IND.get(strat["key"]); has = ind is not None
    desc, holdOk = ind if has else (None, None)
    wA = max(0, int(cfg["a"])); wB = min(N - 1, int(cfg["b"]))
    heldDays = viol = trades = oneDay = 0; runStart = wA; cache = {}
    for i in range(wA, wB + 1):
        cur = held[i]; prev = held[i - 1] if i > 0 else CASH
        changed = (not _same_hold(cur, prev)) if strat.get("basket") else (cur != prev)
        if changed:
            if prev != CASH:
                trades += 1
                if not strat.get("basket") and i - runStart <= 1:
                    oneDay += 1
            if cur != CASH:
                runStart = i
        if has and i >= 1 and cur and cur != CASH:
            heldDays += 1
            if cur not in cache:
                cache[cur] = _strat_hist(desc, INSTR[cur], W) if cur in INSTR else None
            hist = cache[cur]
            if hist is None or not holdOk(hist, i - 1):
                viol += 1
    return {"has": has, "heldDays": heldDays, "viol": viol, "trades": trades, "oneDay": oneDay, "desc": desc, "lens": _strat_lens(desc, W) if has else None}


def ensure_registry():
    """The wild composites / leaderPair / swtrailAll live in strategy_wild.py, which imports THIS module — so
    they are pulled in lazily (once), never at import time; after this the registry is whole."""
    if "wildLeader" not in STRATEGIES:
        import strategy_wild  # noqa: F401 — registers its seven keys on import
    if "governed" not in STRATEGIES:
        import strategy_sleeves  # noqa: F401 — the two report strategies (daily weight books; one holds shorts)
    if "belowctl" not in STRATEGIES:
        import strategy_belowctl  # noqa: F401 — the below-control weekly flagship (weekly basket, stop fills in the Decide channel)


def warmup_of(strat, W):
    """The earliest day a strategy can trade (its warm-up in sessions) — 0 when it declares none."""
    f = strat.get("warmup")
    return int(f(W)) if f else 0


def metadata():
    """The registry's static facts for the browser's panel: labels, flags, whether the lookback W is consumed
    (prep arity in the browser: usesW), the basket-size knob, rebalance cadence — the browser keeps NO
    strategy definitions of its own."""
    ensure_registry()
    out = {}
    for k, st in STRATEGIES.items():
        out[k] = {"label": st.get("label"), "basket": bool(st.get("basket")), "noReb": bool(st.get("noReb")), "fillClose": bool(st.get("fillClose")),
                  "reb": st.get("reb"), "cadence": st.get("cadence"), "knobN": bool(st.get("knobN")), "usesW": bool(st.get("usesW")),
                  "warmup": [warmup_of(st, W) for W in (1, 5, 21, 63, 126, 252)],
                  "ind": CHECK_IND[k][0] if k in CHECK_IND else None}
    return out


def normalize(cfg):
    """The browser's window rule: a = max(warmup, bktStart), b = max(warmup, bktEnd), swapped if inverted, both
    within the calendar — the SERVER owns the warm-up, so the request carries the raw slider values."""
    ensure_registry()
    strat = STRATEGIES[cfg["strategy"]]
    N = len(dq._load()["dates"])
    wu = warmup_of(strat, int(cfg["W"]))
    a = max(wu, int(cfg["a"])); b = max(wu, int(cfg["b"]))
    a = min(a, N - 1); b = min(b, N - 1)
    if a > b:
        a, b = b, a
    return dict(cfg, a=a, b=b, warmup=wu)


def run(cfg):
    """One call = decisions + backtest + ledger + the self-audit for the browser's request (JSON-ready). The
    check counts on the PRE-exit held[] (the strategy's own decisions), as the browser did."""
    cfg = normalize(cfg)
    U = universe()
    strat = STRATEGIES[cfg["strategy"]]
    if cfg["strategy"] == "signal" and cfg.get("ticker"):          # the tested name is priced on its RAW record (the chart's series), member or not
        rr = raw_rec(cfg["ticker"])
        if rr is not None:
            U = dict(U, INSTR=dict(U["INSTR"], **{cfg["ticker"]: rr}))
    U = dict(U, _notes=[])                                          # per-run notes a prep may append (exclusions said out loud); the universe cache itself stays untouched
    bt = backtest(U, cfg)
    bt["notes"] = list(U.get("_notes") or [])
    hb = bt["held"][cfg["b"]]                                    # the holdings panel's P&L-since-entry needs each held name's close AT THE WINDOW END: served here (the engine's own matrix), never read from a browser array
    names = list(hb.keys()) if isinstance(hb, dict) else ([hb] if isinstance(hb, str) and hb != CASH else [])
    bt["prices"] = {tk: ((U["INSTR"].get(tk) or {}).get("px") or [None] * len(U["dates"]))[cfg["b"]] for tk in names}
    led = ledger(U, bt)
    chk = check_strategy(U, strat, cfg, decisions(U, strat, cfg)["held"])
    return {"bt": bt, "ledger": led, "check": chk, "warmup": cfg["warmup"], "a": cfg["a"], "b": cfg["b"], "label": strat.get("label"),
            "flags": {k: bool(strat.get(k)) for k in ("basket", "noReb", "fillClose", "knobN")}, "reb": strat.get("reb")}


# ---------------------------------------------------------------- selftest ------------------------------
def _rig_universe(px, o, h, l):
    N = len(px); rec = {"t": "X", "px": list(px), "o": list(o), "h": list(h), "l": list(l)}
    return {"dates": ["d%02d" % i for i in range(N)], "stocks": [rec], "INSTR": {"X": rec}, "spy": None, "kind": "rig", "floor": 0.0}


def _selftest():
    """THE ONE CONVENTION OF THE TRADE LAYER (2026-09-13), by construction: a position leaves on the day of its fill, at the fill,
    for a reason - the exit layer's stops and time exits, a reader's own resting exits and the window's end all speak it; the
    equity steps fill to fill with no phantom close on a stop's day; the first fill in time wins a day; an open leg ends at the
    window's end."""
    fails = []

    def chk(name, cond, detail=""):
        if not cond:
            fails.append(name + (": " + str(detail) if detail else ""))
    px = [100, 100, 100, 110, 120, 100, 104, 108, 100, 100, 100, 100]
    o_ = [100, 100, 100, 105, 118, 100, 102, 106, 100, 100, 100, 100]
    h_ = [100, 100, 100, 112, 121, 100, 105, 109, 100, 100, 100, 100]
    l_ = [100, 100, 100, 104, 90, 100, 101, 100, 100, 100, 100, 100]
    N = len(px); U = _rig_universe(px, o_, h_, l_)
    days = lambda ds: ["X" if i in ds else CASH for i in range(N)]
    keys = []

    def strat(W, fill_close=True, exits=None, entries=None):     # the rig strategy's decisions ARE the wanted book; decisions() lags a next-open strategy by one day, so its fn answers for the day after
        key = "_rig%d" % len(keys); keys.append(key)
        fn = (lambda i: W[i] if 0 <= i < N else CASH) if fill_close else (lambda i: W[i + 1] if 0 <= i + 1 < N else CASH)
        STRATEGIES[key] = {"key": key, "label": key, "prep": lambda cfg, U2: Decide(fn, exits=exits, entries=entries), "fillClose": fill_close}
        return key

    def run_(key, a=0, b=N - 1, s="", t=0, cool=0):
        return backtest(U, {"strategy": key, "W": 5, "a": a, "b": b, "momN": 20, "momVol": True, "exitStop": s, "exitTime": t, "exitCool": cool, "ticker": "", "spec": "", "signalExec": "open"})
    L = lambda bt: [(x["inIdx"], x["outIdx"], round(x["inPrice"], 4), round(x["outPrice"], 4), x["why"]) for x in bt["legs"]]
    near = lambda a2, b2: abs(a2 - b2) < 1e-9
    # A: a fixed 7 % stop from the entry fill (100 -> 93); day 4 lows to 90 with the open above the stop: filled AT 93 ON day 4 - the book is flat at day 4's close, the equity steps 110 -> 93 (no phantom 120), the leg says stop; the strategy still wants the name, so it re-enters the next day (cool 0) and leaves by its own rule at day 7's close
    btA = run_(strat(days({2, 3, 4, 5, 6})), s="f7")
    chk("stop: fills on its own day at the level, the leg says stop, the book is flat that day", L(btA) == [(2, 4, 100, 93, "stop"), (5, 7, 100, 108, "signal")] and btA["held"][4] == CASH and btA["exit"]["stops"] == 1, L(btA))
    chk("stop: the equity steps to the fill, never through the close the position did not see", near(btA["eq"][3], 1.1) and near(btA["eq"][4], 1.1 * 93 / 110) and near(btA["eq"][5], 1.1 * 93 / 110) and near(btA["eq"][7], 1.1 * 93 / 110 * 1.08), btA["eq"][:8])
    ledA = ledger(U, btA)
    chk("the ledger reconciles a single name's legs to the curve: -7 % on the stopped leg, +8 % x 0.93 on the second, no residual", abs(ledA["resid"]) < 1e-9 and near(ledA["pnl"][0], 1.1 * 93 / 110 - 1.0) and near(ledA["pnl"][1], 1.1 * 93 / 110 * 0.08), (ledA["resid"], ledA["pnl"]))
    btA5 = run_(strat(days({2, 3, 4, 5, 6})), s="f7", cool=5)
    chk("cooldown counts from the fill day: cool 5 blocks days 4..9, the strategy's wish on 5 and 6 buys nothing", L(btA5) == [(2, 4, 100, 93, "stop")], L(btA5))
    btA1 = run_(strat(days({2, 3, 4, 5, 6, 7})), s="f7", cool=1)
    chk("cool 1: day 5 blocked, re-entry on day 6", L(btA1) == [(2, 4, 100, 93, "stop"), (6, 8, 104, 100, "signal")], L(btA1))
    # B: the day opens through the stop: filled at the open
    U2 = _rig_universe(px, [100, 100, 100, 105, 88, 100, 102, 106, 100, 100, 100, 100], h_, l_)
    btB = backtest(U2, {"strategy": keys[0], "W": 5, "a": 0, "b": N - 1, "momN": 20, "momVol": True, "exitStop": "f7", "exitTime": 0, "exitCool": 5, "ticker": "", "spec": "", "signalExec": "open"})
    chk("a gap through the stop fills at the open", L(btB) == [(2, 4, 100, 88, "stop")], L(btB))
    # C: the reader's own exit falls the day AFTER the stop: the stop took the position on day 4, the reader's day-5 fill never happens
    btC = run_(strat(days({2, 3, 4}), exits={5: {"px": 99, "why": "signal"}}), s="f7")
    chk("a reader's exit the day after a stop: the stop's fill stands, the reader's is never used, the equity is flat after", L(btC) == [(2, 4, 100, 93, "stop")] and near(btC["eq"][5], 1.1 * 93 / 110), L(btC))
    # D: the same day, two resting levels - the higher fills first on the way down
    btD1 = run_(strat(days({2, 3}), exits={4: {"px": 95, "why": "signal"}}), s="f7")
    btD2 = run_(strat(days({2, 3}), exits={4: {"px": 95, "why": "signal"}}), s="f3")
    chk("same day, the reader's level 95 above the stop's 93: the reader's exit fills", L(btD1) == [(2, 4, 100, 95, "signal")], L(btD1))
    chk("same day, the stop's 97 above the reader's 95: the stop fills", L(btD2) == [(2, 4, 100, 97, "stop")], L(btD2))
    # E: an exit at the close is the last print of the day - a stop touched during the day comes first; an exit at the open is the first print and beats it
    btE1 = run_(strat(days({2, 3}), exits={4: {"px": 120, "why": "time"}}), s="f7")
    chk("a reader's time exit at the close against a stop touched intraday: the stop, at 93", L(btE1) == [(2, 4, 100, 93, "stop")], L(btE1))
    btE2 = run_(strat(days({2, 3})), s="f7")
    chk("a close-executed strategy's own exit against a stop touched intraday: the stop, at 93", L(btE2) == [(2, 4, 100, 93, "stop")], L(btE2))
    btE3 = run_(strat(days({2, 3}), fill_close=False), s="f7")
    chk("a next-open strategy's own exit at the open beats a stop touched later that day: signal, at the open 118", L(btE3) == [(2, 4, 100, 118, "signal")], L(btE3))
    btE4 = backtest(U2, {"strategy": keys[-1], "W": 5, "a": 0, "b": N - 1, "momN": 20, "momVol": True, "exitStop": "f7", "exitTime": 0, "exitCool": 0, "ticker": "", "spec": "", "signalExec": "open"})
    chk("both at the open (a gap through the stop on the strategy's own exit day): one price 88, named the strategy's own", L(btE4) == [(2, 4, 100, 88, "signal")], L(btE4))
    # F: the time exit - judged at the close (not above the entry after N days), filled at the NEXT OPEN, why time; for a close-executed strategy too
    btF = run_(strat(days(set(range(2, 9)))), t=2, cool=10)
    chk("time exit: judged at day 5's close (100 <= 100 after 2 days), filled at day 6's open 102, why time", L(btF) == [(2, 6, 100, 102, "time")] and btF["exit"]["time"] == 1 and near(btF["eq"][6], 1.02), L(btF))
    # G: a leg still held at a window end in the PAST ends AT the window's end, marked at that close
    btG = run_(strat(days(set(range(2, 12)))), b=6)
    chk("an open leg ends at the window's end (day 6), not at the data's end", L(btG) == [(2, 6, 100, 104, "open")], L(btG))
    # H: the stop is placed from the READER'S ENTRY FILL (96, its level), not the close: 96 x 0.93 = 89.28 is never touched (day 4's low 90)
    btH = run_(strat(days({2, 3, 4, 5, 6}), entries={2: 96}), s="f7")
    chk("the stop from the reader's entry fill: 89.28 never touched, the leg runs to its own exit from 96", L(btH) == [(2, 7, 96, 108, "signal")] and near(btH["eq"][3], 110 / 96), L(btH))
    # I: the stop is in force from the day AFTER the entry, whatever the fill (a daily book holds no same-day round trip): bought at day 2's open with day 2's low at 92, the 93 stop waits for day 4
    U3 = _rig_universe(px, o_, h_, [100, 100, 92, 104, 90, 100, 101, 100, 100, 100, 100, 100])
    btI = backtest(U3, {"strategy": strat(days({2, 3, 4}), fill_close=False), "W": 5, "a": 0, "b": N - 1, "momN": 20, "momVol": True, "exitStop": "f7", "exitTime": 0, "exitCool": 5, "ticker": "", "spec": "", "signalExec": "open"})
    chk("the stop is in force from the day after the entry: day 2's low 92 does not fill the 93 stop placed that day; day 4's 90 does", L(btI) == [(2, 4, 100, 93, "stop")], L(btI))
    # J: the reader's own channel with no exit layer - fill to fill, why as the reader said
    btJ = run_(strat(days({2, 3, 4}), exits={5: {"px": 99, "why": "signal"}}, entries={2: 96}))
    chk("a reader's own fills, no exit layer: in at 96, out at 99, why signal", L(btJ) == [(2, 5, 96, 99, "signal")] and near(btJ["eq"][5], 99 / 96), L(btJ))
    # K: the channel and the book agree - every fill day is a transition of the exit layer's held
    X = apply_exits(U, days({2, 3, 4, 5, 6}), {"s": "f7", "t": 0, "cool": 0}, "px")
    chk("every day in the channel is a day the book changed", all(X["held"][i] == CASH and X["held"][i - 1] != CASH for i in X["exits"]) and sorted(X["exits"]) == [4, 7], (X["exits"], X["held"]))
    # THE SHORT SIDE (2026-09-14): a one-name book {X: -1} steps fill to fill with the sign flipped, the legs say short, the exit layer mirrors
    SH = {"X": -1.0}
    def book(ds_long, ds_short):
        return ["X" if i in ds_long else SH if i in ds_short else CASH for i in range(N)]
    btS1 = run_(strat(book(set(), {2, 3, 4}), exits={5: {"px": 90, "why": "signal"}}, entries={2: 96}))
    eqS1 = (1 - (110 / 96 - 1)) * (1 - (120 / 110 - 1)) * (1 - (90 / 120 - 1))
    chk("a short leg, fill to fill: in at 96, out at 90, the leg says short with the gain as retDir, the equity steps with the sign flipped",
        [(x["inIdx"], x["outIdx"], x["inPrice"], x["outPrice"], x["why"], x["short"], round(x["retDir"], 6)) for x in btS1["legs"]] == [(2, 5, 96, 90, "signal", True, round(-(90 / 96 - 1), 6))] and near(btS1["eq"][5], eqS1) and abs(ledger(U, btS1)["resid"]) < 1e-9, (L(btS1), btS1["eq"][:6]))
    btS2 = run_(strat(book({2, 3, 4}, {5, 6, 7}), exits={5: {"px": 105, "why": "signal"}}, entries={2: 100, 5: 105}))
    chk("the flip day: the long leaves at 105 on day 5 and the short opens there the same day - two legs, one price, the equity through the fill",
        L(btS2) == [(2, 5, 100, 105, "signal"), (5, 8, 105, 100, "signal")] and [x["short"] for x in btS2["legs"]] == [False, True] and near(btS2["eq"][5], 1.2 * 105 / 120) and near(btS2["eq"][6], 1.2 * 105 / 120 * (1 - (104 / 105 - 1))) and abs(ledger(U, btS2)["resid"]) < 1e-9, (L(btS2), btS2["eq"][:9]))
    U4 = _rig_universe(px, [100, 100, 100, 105, 118, 100, 102, 106, 100, 100, 100, 100], [100, 100, 100, 112, 121, 100, 105, 109, 100, 100, 100, 100], l_)
    btS3 = backtest(U4, {"strategy": strat(book(set(), {2, 3, 4, 5, 6})), "W": 5, "a": 0, "b": N - 1, "momN": 20, "momVol": True, "exitStop": "f7", "exitTime": 0, "exitCool": 5, "ticker": "", "spec": "", "signalExec": "open"})
    chk("a short's fixed stop sits above (107 from 100): day 3's high 112 touches it with the open 105 below - filled AT 107, why stop, the leg a loss",
        L(btS3) == [(2, 3, 100, 107, "stop")] and btS3["legs"][0]["short"] and near(btS3["legs"][0]["retDir"], -0.07) and btS3["exit"]["stops"] == 1, L(btS3))
    btS4 = run_(strat(book(set(), set(range(2, 9)))), t=2, cool=10)
    chk("a short's time exit: not below the entry after 2 days (110 >= 100 at day 3's close), filled at day 4's open 118, why time", L(btS4) == [(2, 4, 100, 118, "time")] and btS4["exit"]["time"] == 1, L(btS4))
    btS5a = run_(strat(book(set(), {2}), exits={3: {"px": 104, "why": "signal"}}), s="f7")
    btS5b = run_(strat(book(set(), {2}), exits={3: {"px": 108, "why": "signal"}}), s="f6")
    btS5c = run_(strat(book(set(), {2}), exits={3: {"px": 104, "why": "signal"}}), s="f3")
    chk("same day, a short's resting exit against its stop above - the LOWER fills first on the way up: the reader's 104 beats the stop's 107; the stop's 106 beats the reader's 108; a stop the day opens through (103 under the 105 open) fills at the open, the first print",
        L(btS5a) == [(2, 3, 100, 104, "signal")] and L(btS5b) == [(2, 3, 100, 106, "stop")] and L(btS5c) == [(2, 3, 100, 105, "stop")], (L(btS5a), L(btS5b), L(btS5c)))
    for k in keys:
        STRATEGIES.pop(k, None)
    if fails:
        raise SystemExit("strategy selftest FAILED:" + "".join(chr(10) + "  - " + f for f in fails))
    print("strategy selftest OK: the trade layer's one convention, both sides - %d checks" % 23)


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
