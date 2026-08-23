"""The STRATEGY ENGINE (L3) — the browser's decision layer + backtest + ledger, ported to the server line for
line ([[server-computes-client-renders]]): the browser names a strategy and its knobs, the server returns the
`bt` object (held / equity / legs / adds / fills / drawdowns) and the ledger reconstructed FROM the legs; the
panel and the chart draw it and compute nothing.

The DECISION LAYER stays pure (Garden's rule): every strategy is prep(cfg, U) -> decide(i) over the universe
matrix U (the SAME S&P point-in-time slice the browser decodes from /universe?set=sp500 — dataset.bin through
the umask, mirrored value for value: int/scale in double, NULL -> None, mfm from h/l/c). No I/O in a strategy.

Parity target: viz/index.html's engine block (decisions / backtest / applyExits / holdRet / atrSeries /
drawdownTracks / tradeLegs / basketLegs / replayWeights / replayLegs / ledger / STRATEGIES) — the in-page
parity check (/?parity=1, "engine") runs the JS on the identical inputs and asserts eq/legs/ledger agree to
machine epsilon; ledger.resid == 0 is the built-in reconciliation invariant.
"""

import datetime as dt
import json
import math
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


def hold_ret(INSTR, h, i, PF, fills_day=None):
    """Day-i return (i-1 -> i) of holding h: CASH | ticker | {ticker: weight}."""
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


# ---------------------------------------------------------------- the exit layer ---------------------
def apply_exits(U, held, cfg):
    """Stop-loss / time exits ON TOP of a single-name strategy: fills like real stop orders (intraday at the
    stop, at the open when the day gaps through). cfg = {s: ""|"f7"|"a2"|"t10"..., t: int, cool: int}."""
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    s_, t_, cool = cfg["s"], cfg["t"], cfg["cool"]
    heldX = [CASH] * N; fills = {}; lastStop = {}
    cur = CASH; s0 = -1; E = None; hiC = None; stop = None
    nStops = nTime = nWhip = 0
    atr_cache = {}
    def atr_of(inst):
        k = inst["t"]
        if k not in atr_cache:
            atr_cache[k] = atr_series(inst)
        return atr_cache[k]
    for i in range(N):
        want = held[i] if isinstance(held[i], str) else CASH
        if want != CASH and lastStop.get(want) and i - lastStop[want]["day"] <= cool:
            want = CASH
        if cur != CASH and want != cur:
            cur = CASH
        if cur == CASH and want != CASH:
            inst = INSTR.get(want)
            cur = want; s0 = i; E = inst["o"][i] if (inst is not None and inst.get("o") is not None) else None; hiC = E; stop = None
            ls = lastStop.get(want)
            if ls and E is not None and i - ls["day"] <= 21 and E > ls["fill"]:
                nWhip += 1
            if E is not None and s_:
                if s_[0] == "f":
                    stop = {"lvl": E * (1 - float(s_[1:]) / 100)}
                elif s_[0] == "a":
                    a0 = atr_of(inst)[i - 1] if i > 0 else None
                    if a0 is not None:
                        stop = {"lvl": E - float(s_[1:]) * a0}
                elif s_[0] == "t":
                    stop = {"pct": float(s_[1:]) / 100, "lvl": E * (1 - float(s_[1:]) / 100)}
        if cur == CASH:
            continue
        heldX[i] = cur
        inst = INSTR[cur]; o = inst["o"][i] if inst.get("o") is not None else None; l = inst["l"][i] if inst.get("l") is not None else None; c = inst["px"][i]
        if stop is not None:
            if stop.get("pct") is not None and hiC is not None:
                stop["lvl"] = max(stop["lvl"], hiC * (1 - stop["pct"]))
            F = None
            if o is not None and o <= stop["lvl"]:
                F = o
            elif l is not None and l <= stop["lvl"]:
                F = stop["lvl"]
            elif l is None and c is not None and c <= stop["lvl"]:
                F = c
            if F is not None:
                fills[i] = F; nStops += 1; lastStop[cur] = {"day": i, "fill": F}
                cur = CASH; stop = None; continue
        if t_ and (i - s0 + 1) >= t_ and c is not None and E is not None and c <= E:
            nTime += 1; lastStop[cur] = {"day": i, "fill": c}
            cur = CASH; stop = None; continue
        if c is not None and (hiC is None or c > hiC):
            hiC = c
    return {"held": heldX, "fills": fills, "nStops": nStops, "nTime": nTime, "nWhip": nWhip}


# ---------------------------------------------------------------- decisions / backtest -----------------
class Decide:
    """A prep's product: decide(i) -> CASH | ticker | {tk: w}, plus the optional per-day side channels the
    ladders / resting stops attach (fills, adds, buyF)."""
    def __init__(self, fn, fills=None, adds=None, buyF=None):
        self.fn, self.fills, self.adds, self.buyF = fn, fills, adds, buyF

    def __call__(self, i):
        return self.fn(i)


def decisions(U, strat, cfg):
    """held[] over the whole history for a strategy: decide(i - lag), lag 0 for close-executed / fillClose
    strategies else 1 (next open); noReb strategies replay the prep's target SETS as a SHARE BOOK."""
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    decide = strat["prep"](cfg, U) if strat.get("prep") else None
    lag = 0 if ((strat["key"] == "signal" and cfg.get("signalExec") == "close") or strat.get("fillClose")) else 1
    held = [CASH] * N
    for i in range(1, N):
        held[i] = decide(i - lag) if decide is not None else CASH
    fills = decide.fills if (decide is not None and decide.fills) else None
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
    return {"held": held, "fills": fills, "adds": adds, "buyF": buyF}


def trade_legs(U, held, a, b, PF, fills):
    dates, INSTR = U["dates"], U["INSTR"]; legs = []; s0 = a
    for i in range(a + 1, b + 2):
        if i > b or held[i] != held[i - 1]:
            t = held[i - 1]
            if t != CASH:
                s = INSTR.get(t); inP = _pf(s, PF, s0)
                stopF = fills.get(i - 1) if fills else None
                isOpen = (i > b) and stopF is None
                if stopF is not None:
                    outP = stopF; outIdx = i - 1
                elif isOpen:
                    outP = (s["px"][b] if s["px"][b] is not None else _pf(s, PF, b)) if s is not None else None; outIdx = b
                else:
                    outP = _pf(s, PF, i); outIdx = i
                legs.append({"ticker": t, "inIdx": s0, "inDate": dates[s0], "inPrice": inP, "outIdx": outIdx, "outDate": dates[outIdx], "outPrice": outP,
                             "ret": (outP / inP - 1) if (inP and outP and inP > 0) else None, "open": isOpen, "stopped": stopF is not None})
            s0 = i
    return legs


def basket_legs(U, held, a, b, PF, fills):
    dates, INSTR = U["dates"], U["INSTR"]; open_ = {}; legs = []
    keys = lambda h: h if isinstance(h, dict) else None
    for i in range(a, b + 2):
        cur = None if i > b else keys(held[i]); prev = keys(held[i - 1]) if i > a else None
        if prev is not None:
            for tk in prev:
                if cur is not None and tk in cur:
                    continue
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
                legs.append({"ticker": tk, "inIdx": st, "inDate": dates[st], "inPrice": inP, "outIdx": b if isEnd else i, "outDate": dates[b if isEnd else i], "outPrice": outP,
                             "ret": (outP / inP - 1) if (inP and outP and inP > 0) else None, "open": isEnd})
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


# ---------------------------------------------------------------- study replays ------------------------
_BLOB = {}


def replay_blob(name):
    """A study's replay blob (`window.X = {...}`) beside this module: read the JSON out of it.

    A MISSING BLOB IS SAID OUT LOUD, not rendered as a flat line. These strategies are replays of
    concluded studies — without the study's trade list there is no strategy, and returning None made
    the panel draw equity 1.0 forever, which reads as "this strategy earned nothing" rather than
    "this strategy's data is absent" (unknown is not zero — the standing law).
    2026-08-23: breakout_trades.js was lost when the old viz/ folder was deleted during the
    app/library split; it was gitignored, never tracked, and nothing in the repo regenerates it.
    dvolspike_green_trades.js is regenerable: prototyping/dvolspike_green_study.py --emit-trades."""
    if name in _BLOB:
        return _BLOB[name]
    f = HERE / name
    if not f.exists():
        raise FileNotFoundError(
            f"the replay blob {name} is not beside library/strategy.py. This strategy replays a "
            f"concluded study and cannot run without that study's trade list.")
    txt = f.read_text(encoding="utf-8")
    obj = json.loads(txt[txt.index("=") + 1:].strip().rstrip(";"))
    _BLOB[name] = obj
    return obj


def replay_weights(U, BT):
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    if not BT or not BT.get("trades"):
        return Decide(lambda i: CASH)
    DI = {d: i for i, d in enumerate(dates)}
    wts = [None] * N; entriesAt = {}; exitsAt = {}
    for tr in BT["trades"]:
        e = DI.get(tr["entryDate"])
        if e is None:
            continue
        x = DI.get(tr["exitDate"]) if tr.get("exitDate") is not None else None
        entriesAt.setdefault(e, []).append(tr)
        exitsAt.setdefault(N - 1 if x is None else x, []).append(tr)
    cash = 1.0; eq = 1.0; pos = {}
    for j in range(N):
        for tr in exitsAt.get(j, []):
            key = tr["ticker"] + "|" + tr["entryDate"]; p = pos.get(key)
            if p is not None:
                cash += p["shares"] * tr["exitPx"]; del pos[key]
        for tr in entriesAt.get(j, []):
            dollars = tr["weight"] * eq
            pos[tr["ticker"] + "|" + tr["entryDate"]] = {"tk": tr["ticker"], "shares": dollars / tr["entryPx"]}
            cash -= dollars
        mv = 0.0; w = {}
        for p in pos.values():
            inst = INSTR.get(p["tk"]); px = inst["px"][j] if (inst is not None and inst.get("px") is not None) else None
            if px is not None:
                v = p["shares"] * px; mv += v; w[p["tk"]] = w.get(p["tk"], 0.0) + v
        eq = cash + mv
        if mv > 0 and eq > 0:
            for tk in w:
                w[tk] /= eq
            wts[j] = w
    return Decide(lambda i: wts[i] if wts[i] is not None else CASH)


def replay_legs(U, BT, a, b):
    dates, INSTR = U["dates"], U["INSTR"]
    if not BT or not BT.get("trades"):
        return []
    DI = {d: i for i, d in enumerate(dates)}; legs = []
    for tr in BT["trades"]:
        e = DI.get(tr["entryDate"])
        if e is None or e < a or e > b:
            continue
        xi = DI.get(tr["exitDate"]) if tr.get("exitDate") is not None else None
        isOpen = xi is None or xi > b
        outIdx = b if isOpen else xi
        s = INSTR.get(tr["ticker"])
        outPrice = (s["px"][b] if (s is not None and s.get("px") is not None) else None) if isOpen else tr["exitPx"]
        legs.append({"ticker": tr["ticker"], "inIdx": e, "inDate": tr["entryDate"], "inPrice": tr["entryPx"], "outIdx": outIdx, "outDate": dates[outIdx], "outPrice": outPrice,
                     "ret": ((outPrice / tr["entryPx"] - 1) if (tr["entryPx"] > 0 and outPrice is not None) else None) if isOpen else tr.get("ret"), "open": isOpen})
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
    N = len(U["dates"]); sig = [None] * N
    for c, v in zip(cands, vals):
        if c.get("di") is None:                       # the FORMING bar (today, still trading): the engine consumes SETTLED sessions only — a backtest may never read a bar that is still changing (the chart may show it; the strategy layer must not)
            continue
        sig[c["di"]] = v
    return Decide(lambda i: tk if (0 <= i < N and sig[i] is not None and sig[i] > 0) else CASH)


STRATEGIES = {
    "signal": {"label": "Signal test", "prep": prep_signal},
    "sp500bh": {"label": "S&P 500 buy & hold", "prep": prep_sp500bh},
    "netflow": {"usesW": True, "label": "Net-flow follow", "prep": prep_netflow, "warmup": lambda W: W},
    "netflowMacd": {"usesW": True, "label": "Net-flow + price-MACD", "prep": prep_netflow_macd, "warmup": lambda W: max(W, 35)},
    "netflowOsc": {"usesW": True, "label": "Net-flow + flow-MACD", "prep": prep_netflow_osc, "warmup": lambda W: W},
    "flowMacdRate": {"usesW": True, "label": "Net-flow + flow-MACD (rate)", "prep": prep_flow_macd_rate, "warmup": lambda W: W},
    "topcap": {"label": "Largest market cap", "prep": prep_topcap},
    "topret": {"usesW": True, "label": "Highest return (window)", "prep": prep_topret, "warmup": lambda W: W},
    "breakoutReplay": {"label": "breakout study · replay", "basket": True, "replay": "breakout_trades.js", "warmup": lambda W: 0,
                       "prep": lambda cfg, U: replay_weights(U, replay_blob("breakout_trades.js"))},
    "dvolGreenReplay": {"label": "green $vol spike · replay", "basket": True, "replay": "dvolspike_green_trades.js", "warmup": lambda W: 0,
                        "prep": lambda cfg, U: replay_weights(U, replay_blob("dvolspike_green_trades.js"))},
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
    held = D["held"]; hFills, hAdds, hBuyF = D["fills"], D["adds"], D["buyF"]
    fills = None; exit_ = None
    if xOn:
        X = apply_exits(U, held, xcfg); held = X["held"]; fills = X["fills"]; exit_ = {"stops": X["nStops"], "time": X["nTime"], "whip": X["nWhip"]}
    PF = "px" if ((cfg["strategy"] == "signal" and cfg.get("signalExec") == "close") or strat.get("fillClose")) else "o"
    eq = [1.0] * N
    for i in range(a + 1, b + 1):
        if fills and fills.get(i - 1) is not None and isinstance(held[i - 1], str) and held[i - 1] != CASH:
            s = INSTR.get(held[i - 1]); pa = _pf(s, PF, i - 1)
            r = (fills[i - 1] / pa - 1) if (pa is not None and pa > 0) else 0.0
        else:
            r = hold_ret(INSTR, held[i - 1], i, PF, hFills.get(i) if hFills else None)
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
    if cfg["strategy"] == "signal":
        s = INSTR.get(cfg.get("ticker") or "")
        if s is not None and s.get(PF) is not None and s[PF][a] is not None and s[PF][a] > 0:
            for i in range(a, b + 1):
                spyEq[i] = (s[PF][i] / s[PF][a]) if s[PF][i] is not None else None
    elif U["spy"] is not None:
        so = U["spy"]["o"]
        if so[a] is not None and so[a] > 0:
            for i in range(a, b + 1):
                spyEq[i] = (so[i] / so[a]) if so[i] is not None else None
    if basket:
        legs = replay_legs(U, replay_blob(strat["replay"]), a, b) if strat.get("replay") else basket_legs(U, held, a, b, PF, hFills)
    else:
        legs = trade_legs(U, held, a, b, PF, fills)
    return {"held": held, "eq": eq, "spyEq": spyEq, "PF": PF, "fills": hFills, "adds": hAdds, "buyF": hBuyF, "dd": drawdown_tracks(eq, a, b),
            "ddBench": drawdown_tracks(spyEq, a, b) if spyEq[a] is not None else None, "legs": legs, "exit": exit_, "basket": basket, "a": a, "b": b}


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
        h = held[i - 1]
        if not isinstance(h, dict):
            continue
        for tk, w in h.items():
            s = INSTR.get(tk); pa = _pf(s, PF, i - 1)
            pb = bt["fills"][i][tk] if (bt.get("fills") and bt["fills"].get(i) is not None and bt["fills"][i].get(tk) is not None) else _pf(s, PF, i)
            if not (pa is not None and pa > 0) or pb is None:
                continue
            c = base * w * (pb / pa - 1)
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
            for a2 in lst:
                tk = a2["tk"]; k = nth.get(tk, 0); nth[tk] = k + 1
                dw = bt["buyF"][i2][tk][k]["dw"]   # the engine's own record of this add: dollars spent / the book at the last close (strategy_wild writes adds and buyF together, same order) — NOT held[i]-held[i-1], which carries the touch day's drift (measured: +3.1% median / +12.5% mean overstatement over 558 adds)
                ev.append({"idx": i2, "kind": "add", "tk": tk, "date": dates[i2], "price": a2["price"], "frac": a2["frac"], "stage": a2["stage"],
                           "w": dw, "cost": dw * eq[i2 - 1]})
    for k, L in enumerate(legs):
        wIn = _wt(L["inIdx"], L["ticker"])
        ev.append({"idx": L["inIdx"], "kind": "buy", "tk": L["ticker"], "date": L["inDate"], "price": L["inPrice"], "leg": k, "carried": bool(L.get("carried")),
                   "w": wIn, "cost": wIn * eq[L["inIdx"]]})
        if not L["open"]:
            ev.append({"idx": L["outIdx"], "kind": "sell", "tk": L["ticker"], "date": L["outDate"], "price": L["outPrice"], "leg": k, "ret": L["ret"], "pnl": pnl[k], "days": L["outIdx"] - L["inIdx"]})
    ev.sort(key=lambda x: (-x["idx"], 0 if x["kind"] == "sell" else 1, x["tk"]))   # newest first; sells before buys on a day; then ticker
    realized = 0.0; openPnl = 0.0
    for k, L in enumerate(legs):
        if L["open"]:
            openPnl += pnl[k]
        else:
            realized += pnl[k]
    curve = eq[bt["b"]] - eq[bt["a"]]
    return {"ev": ev, "pnl": pnl, "realized": realized, "openPnl": openPnl, "curve": curve, "resid": realized + openPnl - curve, "nLegs": len(legs), "nOpen": sum(1 for L in legs if L["open"])}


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
                  "replay": bool(st.get("replay")), "reb": st.get("reb"), "knobN": bool(st.get("knobN")), "usesW": bool(st.get("usesW")),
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
    study = None
    if strat.get("replay"):                                        # a study replay's headline is the STUDY's own verdict — the blob's metadata (stats / windows / judge / sizing), never re-derived from the curve
        blob = replay_blob(strat["replay"]) or {}
        trs = blob.get("trades") or []
        study = {k: v for k, v in blob.items() if k != "trades"}
        study.update(nTrades=len(trs), firstEntry=trs[0]["entryDate"] if trs else None, lastEntry=trs[-1]["entryDate"] if trs else None)
    return {"bt": bt, "ledger": led, "check": chk, "study": study, "warmup": cfg["warmup"], "a": cfg["a"], "b": cfg["b"], "label": strat.get("label"),
            "flags": {k: bool(strat.get(k)) for k in ("basket", "noReb", "fillClose", "replay", "knobN")}, "reb": strat.get("reb")}
