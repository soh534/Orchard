"""The profile column (L2): volume-at-price / delta / impact / $-at-VWAP profiles and the POSITIONING LEDGER
family, computed ON THE SERVER over the same candles (or the minutes beneath them) the chart draws.

[[server-computes-client-renders]]: the browser names its visible bars (or lookback), the profile kind and
the rendering parameters (nbins, the ledger's dollar step = its "row height == candle body width" pixel law,
the ⇄ inversion) and receives the finished bins; plotPane draws them unchanged (the same object shape it
always consumed as opts.profile). Ported verbatim from the browser's computeProfile / computeImpactProfile /
computeVwapDollarProfile / computeFlowLedger — the parity targets.

The contract: `src` = WHAT to compute, `gran` = OUT OF WHAT (the bars beneath the visible candles i0..i1):
  gran `minute`  = the raw 1-minute bars under those candles (intraday: the minutes of the visible buckets;
                   daily family: the minutes of the visible sessions — the minute store, cold months fetched)
  gran `session` = the daily sessions under those candles (1D: the candles themselves; W/M: the sessions of
                   those buckets; intraday: the sessions of the visible days)
  src `vol`   volume-at-price (+ buy/sell split from the tick rule; the client's profileDelta flag decides
              whether it draws the split), `dollar` values each bin at its own price
  src `walls` the impact profile (λ, or depth with `inv`), each bar anchored at its OPEN
  src `vwapd` turnover-at-VWAP (each bar's whole $-volume at its own VWAP), winner-coloured
  src `flow|flownet|flownetfar|flowboth` the LEDGER — cumulative from the FIRST BAR OF DATA through the viewing
              edge (the last visible candle's day) over DAILY history: a property of the stock's history, not
              the zoom; `dstep` = the client's dollar step (its pixel law: row height == candle body width)
  `daily2`    also return the session profile's POC / VA (the "both" overlay) as profile2
"""

import math

import numpy as np

import candles as _c
import exchange_time as XT


# ---------------------------------------------------------------- the profiles ------------------------
def compute_profile(bars, nbins, dollar):
    """volume-at-price + POC + 70% value area; with o/c arrays a buy/sell split per bin. bars = {h,l,v,o,c}
    lists (o/c may be None -> no split). dollar: value each bin's shares AT ITS OWN PRICE."""
    H, L, V, O, C = bars["h"], bars["l"], bars["v"], bars.get("o"), bars.get("c")
    n = len(H)
    split = O is not None and C is not None
    lo, hi = math.inf, -math.inf
    for i in range(n):
        if H[i] is not None and H[i] > hi:
            hi = H[i]
        if L[i] is not None and L[i] < lo:
            lo = L[i]
    if not math.isfinite(lo) or hi <= lo:
        return None
    step = (hi - lo) / nbins
    bins = [0.0] * nbins; binsB = [0.0] * nbins if split else None; binsS = [0.0] * nbins if split else None
    tot = totB = totS = 0.0
    for i in range(n):
        v = V[i]
        if v is None or H[i] is None or L[i] is None:
            continue
        b0 = int(math.floor((L[i] - lo) / step)); b1 = int(math.floor((H[i] - lo) / step))
        b0 = max(0, b0); b1 = min(nbins - 1, b1)
        w = v / (b1 - b0 + 1)
        fB = 0.5
        if split:
            if O[i] is not None and C[i] is not None and C[i] != O[i]:
                fB = 1.0 if C[i] > O[i] else 0.0
            elif i > 0 and C[i] is not None and C[i - 1] is not None and C[i] != C[i - 1]:
                fB = 1.0 if C[i] > C[i - 1] else 0.0
            totB += v * fB; totS += v * (1 - fB)
        for b in range(b0, b1 + 1):
            bins[b] += w
            if split:
                binsB[b] += w * fB; binsS[b] += w * (1 - fB)
        tot += v
    if dollar:
        tot = totB = totS = 0.0
        for b in range(nbins):
            p = lo + (b + 0.5) * step
            bins[b] *= p; tot += bins[b]
            if split:
                binsB[b] *= p; binsS[b] *= p; totB += binsB[b]; totS += binsS[b]
    poc = 0
    for b in range(1, nbins):
        if bins[b] > bins[poc]:
            poc = b
    loI = hiI = poc; acc = bins[poc]; target = tot * 0.7
    while acc < target and (loI > 0 or hiI < nbins - 1):
        dn = bins[loI - 1] if loI > 0 else -1; up = bins[hiI + 1] if hiI < nbins - 1 else -1
        if up >= dn:
            hiI += 1; acc += bins[hiI]
        else:
            loI -= 1; acc += bins[loI]
    mx = max(bins) if bins else 0.0
    return {"bins": bins, "binsB": binsB, "binsS": binsS, "totB": totB, "totS": totS, "dollar": bool(dollar),
            "lo": lo, "hi": hi, "step": step, "nbins": nbins, "poc": poc, "vaLo": loI, "vaHi": hiI, "maxV": mx,
            "pocPrice": lo + (poc + 0.5) * step, "vahPrice": lo + (hiI + 1) * step, "valPrice": lo + loI * step}


def compute_impact_profile(bars, nbins, inv):
    """impact-at-OPEN: each candle at its OPEN bin; bin value = Σ|return| / Σ$vol (λ) or the inverse (depth)."""
    H, L, V, O, C, VW = bars["h"], bars["l"], bars["v"], bars["o"], bars["c"], bars.get("vw")
    n = len(O)
    lo, hi = math.inf, -math.inf
    for i in range(n):
        h = H[i] if H[i] is not None else C[i]; l = L[i] if L[i] is not None else C[i]
        if h is not None and h > hi:
            hi = h
        if l is not None and l < lo:
            lo = l
    if not math.isfinite(lo) or hi <= lo:
        return None
    step = (hi - lo) / nbins
    mvB = [0.0] * nbins; dvB = [0.0] * nbins; buy = [0.0] * nbins; sell = [0.0] * nbins
    for i in range(n):
        v = V[i]
        if v is None or v <= 0 or O[i] is None or C[i] is None or O[i] <= 0:
            continue
        b = int(math.floor((O[i] - lo) / step)); b = max(0, min(nbins - 1, b))
        dv = ((VW[i] if (VW is not None and VW[i] is not None) else C[i])) * v
        up = C[i] > O[i] or (C[i] == O[i] and i > 0 and C[i - 1] is not None and C[i] > C[i - 1])
        dvB[b] += dv; mvB[b] += abs(C[i] / O[i] - 1)
        if up:
            buy[b] += dv
        else:
            sell[b] += dv
    bins = [0.0] * nbins; binsB = [0.0] * nbins; binsS = [0.0] * nbins
    mx, poc = 0.0, 0
    for b in range(nbins):
        if dvB[b] > 0:
            bins[b] = ((dvB[b] / mvB[b]) if mvB[b] > 0 else 0.0) if inv else (mvB[b] / dvB[b])
            binsB[b] = buy[b]; binsS[b] = sell[b]
        if bins[b] > mx:
            mx = bins[b]; poc = b
    if mx <= 0:
        return None
    return {"bins": bins, "binsB": binsB, "binsS": binsS, "lo": lo, "hi": hi, "step": step, "nbins": nbins, "poc": poc,
            "maxV": mx, "impact": True, "inv": bool(inv), "pocPrice": lo + (poc + 0.5) * step}


def compute_vwap_dollar_profile(bars, nbins):
    """turnover-at-VWAP: each candle's whole $-volume at its own VWAP bin, winner-colored; POC + 70% VA of dollars."""
    H, L, V, O, C, VW = bars["h"], bars["l"], bars["v"], bars["o"], bars["c"], bars.get("vw")
    n = len(V)
    lo, hi = math.inf, -math.inf
    for i in range(n):
        h = H[i] if H[i] is not None else C[i]; l = L[i] if L[i] is not None else C[i]
        if h is not None and h > hi:
            hi = h
        if l is not None and l < lo:
            lo = l
    if not math.isfinite(lo) or hi <= lo:
        return None
    step = (hi - lo) / nbins
    bins = [0.0] * nbins; binsB = [0.0] * nbins; binsS = [0.0] * nbins
    tot = totB = totS = 0.0
    for i in range(n):
        v = V[i]
        if v is None or v <= 0:
            continue
        p = VW[i] if (VW is not None and VW[i] is not None and VW[i] > 0) else C[i]
        if p is None or p <= 0:
            continue
        b = int(math.floor((p - lo) / step)); b = max(0, min(nbins - 1, b))
        dv = p * v
        up = (C[i] > O[i]) if (O[i] is not None and C[i] is not None and C[i] != O[i]) else ((C[i] > C[i - 1]) if (i > 0 and C[i] is not None and C[i - 1] is not None) else True)
        bins[b] += dv
        if up:
            binsB[b] += dv; totB += dv
        else:
            binsS[b] += dv; totS += dv
        tot += dv
    poc, mx = 0, 0.0
    for b in range(nbins):
        if bins[b] > mx:
            mx = bins[b]; poc = b
    if mx <= 0:
        return None
    loI = hiI = poc; acc = bins[poc]; target = tot * 0.7
    while acc < target and (loI > 0 or hiI < nbins - 1):
        dn = bins[loI - 1] if loI > 0 else -1; up2 = bins[hiI + 1] if hiI < nbins - 1 else -1
        if up2 >= dn:
            hiI += 1; acc += bins[hiI]
        else:
            loI -= 1; acc += bins[loI]
    return {"bins": bins, "binsB": binsB, "binsS": binsS, "totB": totB, "totS": totS, "dollar": True, "winner": True,
            "lo": lo, "hi": hi, "step": step, "nbins": nbins, "poc": poc, "vaLo": loI, "vaHi": hiI, "maxV": mx,
            "pocPrice": lo + (poc + 0.5) * step, "vahPrice": lo + (hiI + 1) * step, "valPrice": lo + loI * step}


def compute_flow_ledger(H, L, V, O, C, VW, sb, dstep, net, dScale):
    """The positioning-ledger family (the browser's computeFlowLedger): cumulative from the FIRST bar through sb.
    Every daily candle deposits its dollar volume (VWAP × shares × dScale) at its VWAP level, green if it
    closed up, red if down. net=False: just-adds; "path": the candle first SPENDS its budget consuming the
    opposite color along its open->extreme path (stop-sweep order); "far": max-pain (farthest opposite levels
    first); "both": half long / half short at its VWAP, no netting. dstep = the caller's DOLLAR bin step (the
    pixel law lives on the client; the grid over the FULL history keeps still while scrubbing)."""
    last = len(C) - 1
    lo, hi = math.inf, -math.inf
    for i in range(last + 1):
        h = H[i] if (H is not None and H[i] is not None) else C[i]; l = L[i] if (L is not None and L[i] is not None) else C[i]
        if h is not None and h > hi:
            hi = h
        if l is not None and l < lo:
            lo = l
    if not math.isfinite(lo) or not (lo > 0) or hi <= lo:
        return None
    step = dstep if (dstep is not None and dstep > 0) else (hi - lo) / 120
    nbins = int(math.ceil((hi - lo) / step)) + 1
    if nbins > 3000:
        nbins = 3000; step = (hi - lo) / (nbins - 1)
    if nbins < 2:
        nbins = 2; step = (hi - lo) / (nbins - 1)
    bins = [0.0] * nbins; binsB = [0.0] * nbins; binsS = [0.0] * nbins; peaks = [0.0] * nbins
    clampB = lambda b: max(0, min(nbins - 1, b))
    binOf = lambda p2: clampB(int(math.floor((p2 - lo) / step)))
    totB = totS = 0.0; snap = None
    for i in range(last + 1):
        v = V[i] if V is not None else None
        p = VW[i] if (VW is not None and VW[i] is not None and VW[i] > 0) else C[i]
        if v is not None and v > 0 and p is not None and p > 0:
            up = (C[i] > O[i]) if (O is not None and O[i] is not None and C[i] is not None and C[i] != O[i]) else ((C[i] > C[i - 1]) if (i > 0 and C[i] is not None and C[i - 1] is not None) else True)
            budget = p * v * (dScale or 1)
            if net == "both":
                bb = binOf(p); half = budget / 2
                bins[bb] += budget; binsB[bb] += half; binsS[bb] += half; totB += half; totS += half
                if bins[bb] > peaks[bb]:
                    peaks[bb] = bins[bb]
                if i == sb:
                    snap = {"bins": list(bins), "binsB": list(binsB), "binsS": list(binsS), "totB": totB, "totS": totS}
                continue
            if net == "far":
                oppo = binsS if up else binsB; bb = binOf(p)
                loB, hiB = 0, nbins - 1
                while budget > 0 and loB <= hiB:
                    while loB <= hiB and oppo[loB] <= 0:
                        loB += 1
                    while hiB >= loB and oppo[hiB] <= 0:
                        hiB -= 1
                    if loB > hiB:
                        break
                    b = loB if (bb - loB >= hiB - bb) else hiB
                    eat = min(budget, oppo[b])
                    oppo[b] -= eat; bins[b] -= eat; budget -= eat
                    if up:
                        totS -= eat
                    else:
                        totB -= eat
            elif net:
                o = O[i] if (O is not None and O[i] is not None) else p
                ext = ((H[i] if (H is not None and H[i] is not None) else max(o, p)) if up else (L[i] if (L is not None and L[i] is not None) else min(o, p)))
                b0, b1 = binOf(o), binOf(ext)
                oppo = binsS if up else binsB; d = 1 if up else -1
                b = b0
                while ((b <= b1) if up else (b >= b1)) and budget > 0:
                    eat = min(budget, oppo[b])
                    if eat > 0:
                        oppo[b] -= eat; bins[b] -= eat; budget -= eat
                        if up:
                            totS -= eat
                        else:
                            totB -= eat
                    b += d
            if budget > 0:
                bb = binOf(p)
                bins[bb] += budget
                if up:
                    binsB[bb] += budget; totB += budget
                else:
                    binsS[bb] += budget; totS += budget
                if bins[bb] > peaks[bb]:
                    peaks[bb] = bins[bb]
        if i == sb:
            snap = {"bins": list(bins), "binsB": list(binsB), "binsS": list(binsS), "totB": totB, "totS": totS}
    if not snap:
        return None
    poc, mx = 0, 0.0
    for b in range(nbins):
        if snap["bins"][b] > mx:
            mx = snap["bins"][b]; poc = b
    if mx <= 0:
        return None
    refPx = None
    k = sb
    while k >= 0 and refPx is None:
        if C[k] is not None:
            refPx = C[k]
        k -= 1
    tag = ("net·far · " if net == "far" else "2-sided losers · " if net == "both" else "net · " if net else "") + "all history"
    marks = ledger_pnl(snap["binsB"], snap["binsS"], lo, step, refPx)
    return {"bins": snap["bins"], "binsB": snap["binsB"], "binsS": snap["binsS"], "totB": snap["totB"], "totS": snap["totS"],
            "peaks": peaks, "dollar": True, "pnl": True, "both": net == "both", "refPx": refPx, "tag": tag, **marks,
            "lo": lo, "hi": hi, "step": step, "nbins": nbins, "poc": poc, "maxV": mx, "pocPrice": None}


def ledger_pnl(binsB, binsS, lo, step, refPx):
    """THE LEDGER MARKED AT THE VIEWING PRICE (2026-10-03, served - the page worked it out): each level's standing money valued at
    refPx from the level's middle - pnlB (the buy dollars: up when the price is above the level), pnlS (the sell dollars: up when
    below) - their sums netL / netS, and the dollars on the wrong side of the price: underL (buy dollars above it), underS (sell
    dollars below it). All None without a price above zero."""
    if refPx is None or refPx <= 0:
        return {"pnlB": None, "pnlS": None, "netL": None, "netS": None, "underL": None, "underS": None}
    mids = [lo + (b + 0.5) * step for b in range(len(binsB))]
    pnlB = [binsB[b] * (refPx - m) / m for b, m in enumerate(mids)]
    pnlS = [binsS[b] * (m - refPx) / m for b, m in enumerate(mids)]
    return {"pnlB": pnlB, "pnlS": pnlS, "netL": sum(pnlB), "netS": sum(pnlS),
            "underL": sum(binsB[b] for b, m in enumerate(mids) if m > refPx), "underS": sum(binsS[b] for b, m in enumerate(mids) if m < refPx)}


LEDGER_MODE = {"flow": False, "flownet": "path", "flownetfar": "far", "flowboth": "both"}


# ---------------------------------------------------------------- the service --------------------------
def _cols(rows):
    """{h,l,v,o,c,vw} column lists out of candle / minute dicts (missing keys -> None)."""
    return {k: [r.get(k) for r in rows] for k in ("h", "l", "v", "o", "c", "vw")}


def _lists(cols, mask=None):
    """{h,l,v,o,c,vw} column lists out of the one read's columns (candles.bars; NaN -> None)."""
    return {k: [None if x != x else x for x in (cols[k] if mask is None else cols[k][mask]).tolist()] for k in ("h", "l", "v", "o", "c", "vw")}


def _day_of(c):
    """The ET session date a candle belongs to (daily family carries `date`; intraday carries its epoch-ms `t`)."""
    return c["date"] if c.get("date") is not None else XT.at_ms(c["t"]).date().isoformat()


def _minutes_under(ticker, res, cands, i0, i1, eth, progress=None):
    """The raw 1-minute bars UNDER candles i0..i1: intraday -> the minutes whose bucket keys are those
    candles'; daily family -> the minutes of those sessions (the first bucket's dateStart .. the last's date)."""
    rth = (eth == "0")
    if res in _c.DAILY_RES:
        start = cands[i0].get("dateStart") or cands[i0]["date"]; end = cands[i1]["date"]
        return _lists(_c.bars(ticker, "1minute", start, end, rth=rth, progress=progress))
    im = _c.INTRA_IM[res]; collapse = (eth == "collapse")
    cols = _c.bars(ticker, "1minute", _day_of(cands[i0]), _day_of(cands[i1]), rth=rth, progress=progress)
    s_ = XT.cut_many(_c._cal(), cols["t"] // 60000, im, pool=collapse)[0]       # THE ONE CUT: each minute's candle, by its start
    return _lists(cols, np.isin(s_, [int(c["t"] // 60000) for c in cands[i0:i1 + 1]]))


def _daily(ticker, group, ds, eth):
    """The stock's (or group's) whole daily history — the ledger's substrate and the session granularity."""
    if group is not None:
        return _c.group_candles(ds, group["tickers"], group["set"], group["floor"], "1D", hold=group["hold"])
    return _c.candles(ticker, "1D", None, None, eth)


def _sessions_under(daily, res, cands, i0, i1):
    """The daily sessions under candles i0..i1: 1D -> the candles themselves; else the sessions dated within
    [the first bucket's start day, the last bucket's day]."""
    if res == "1D":
        return cands[i0:i1 + 1]
    d0 = cands[i0].get("dateStart") or _day_of(cands[i0]); d1 = _day_of(cands[i1])
    return [c for c in daily if d0 <= c["date"] <= d1]


def profile(src, gran, ticker=None, group=None, res="1D", start=None, end=None, eth="0", i0=None, i1=None,
            nbins=64, dollar=False, inv=False, dstep=None, daily2=False, progress=None, own=None):
    """{profile, profile2} for the chart's visible candles i0..i1 (the same series address as /candles, so the
    bins sit on the bars drawn). A ledger ignores gran/nbins: full daily history through the last visible
    candle's day, binned at the client's dollar step. `own` (the address's own-moves lens) is REFUSED:
    volume-at-price and the positioning ledgers are facts at RAW price levels — on a residual axis those
    levels mean nothing, and a residual path has no volume of its own to bin. Unknown is not drawn."""
    if own is not None:
        raise ValueError("no profile over an own-moves series: volume-at-price is a raw-price fact and cannot sit on a residual axis")
    ds = None
    if group is not None:
        import dataset_query as dq
        ds = dq._load()
        cands = _c.group_candles(ds, group["tickers"], group["set"], group["floor"], res, start, end, hold=group["hold"], base=group.get("from"))
    else:
        cands = _c.candles(ticker, res, start, end, eth)
    if not cands:
        return {"profile": None, "profile2": None}
    lo_i = max(0, int(i0)) if i0 is not None else 0
    hi_i = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
    if lo_i > hi_i:
        return {"profile": None, "profile2": None}
    if src in LEDGER_MODE:
        daily = cands if res == "1D" else _daily(ticker, group, ds, eth)
        edge = _day_of(cands[hi_i]); sb = -1
        for j, c in enumerate(daily):
            if c["date"] <= edge:
                sb = j
        if sb < 0:
            return {"profile": None, "profile2": None}
        k = _cols(daily)
        return {"profile": compute_flow_ledger(k["h"], k["l"], k["v"], k["o"], k["c"], k["vw"], sb, dstep, LEDGER_MODE[src], 1e6), "profile2": None}
    if gran == "minute":
        if group is not None:
            raise ValueError("a group average has no minutes")
        bars = _minutes_under(ticker, res, cands, lo_i, hi_i, eth, progress)
    else:
        bars = _cols(_sessions_under(cands if res == "1D" else _daily(ticker, group, ds, eth), res, cands, lo_i, hi_i))
    if src == "walls":
        prof = compute_impact_profile(bars, nbins, inv)
    elif src == "vwapd":
        prof = compute_vwap_dollar_profile(bars, nbins)
    else:
        prof = compute_profile(bars, nbins, dollar)
    if prof is not None and gran == "session":
        prof["tag"] = "daily"                                        # the session-granularity POC label says so, as it always did
    prof2 = None
    if daily2 and prof is not None:
        sess = _cols(_sessions_under(cands if res == "1D" else _daily(ticker, group, ds, eth), res, cands, lo_i, hi_i))
        prof2 = compute_profile({"h": sess["h"], "l": sess["l"], "v": sess["v"]}, nbins, dollar)
    return {"profile": prof, "profile2": prof2}


# ---------------------------------------------------------------- rigged ground truth ------------------
def _selftest():
    """Cases whose answers are known by construction (hand-derived, pinned): run `python viz/profiles.py`."""
    def close(a, b, tol=1e-9):
        return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(a), abs(b))
    def eqlist(xs, ys):
        return len(xs) == len(ys) and all(close(x, y) for x, y in zip(xs, ys))
    fails = []
    def check(name, ok):
        if not ok:
            fails.append(name)
        print(("ok   " if ok else "FAIL ") + name)
    # 1. volume-at-price: two overlapping bars, 4 bins of 0.75 over [10, 13]; hand-binned; POC = first max; VA grows up on ties
    p = compute_profile({"h": [12, 13], "l": [10, 11], "v": [100, 100]}, 4, False)
    check("vol bins", eqlist(p["bins"], [100 / 3, 200 / 3, 200 / 3, 100 / 3]))
    check("vol poc/va", p["poc"] == 1 and p["vaLo"] == 1 and p["vaHi"] == 3 and close(p["pocPrice"], 11.125) and close(p["vahPrice"], 13.0) and close(p["valPrice"], 10.75))
    check("vol no split", p["binsB"] is None and p["totB"] == 0)
    # 1b. the split: up bar / down bar / flat bar tie-broken on the prior close / flat with no prior -> 50:50
    p = compute_profile({"h": [11, 11, 11, 11], "l": [10, 10, 10, 10], "v": [10, 20, 30, 40], "o": [10, 11, 10.5, 10.5], "c": [11, 10, 10.5, 10.5]}, 1, False)
    check("split fractions", close(p["totB"], 10 + 0 + 30 + 20) and close(p["totS"], 0 + 20 + 0 + 20))   # bar3 flat, prior close 10 -> 10.5 > 10 = buy; bar4 flat vs equal prior -> half
    p2 = compute_profile({"h": [11, 11, 11, 11], "l": [10, 10, 10, 10], "v": [10, 20, 30, 40], "o": [10, 11, 10.5, 10.5], "c": [11, 10, 10.5, 10.5]}, 1, True)
    check("dollar values the bin at its own price", close(p2["bins"][0], 100 * 10.5) and close(p2["totB"], 60 * 10.5))
    check("unknown bar skipped, not zero", compute_profile({"h": [None, 12], "l": [None, 10], "v": [5, 10]}, 2, False)["bins"] == [5.0, 5.0])
    # 2. impact-at-open: λ = |return| / $vol per open bin; depth = the inverse; up/down colouring by close vs open
    bars = {"h": [11.2, 12.1], "l": [9.9, 11.3], "v": [100, 200], "o": [10, 12], "c": [11, 11.4], "vw": [10.5, 11.7]}
    w = compute_impact_profile(bars, 2, False)
    check("impact λ", eqlist(w["bins"], [0.1 / 1050, 0.05 / 2340]) and w["poc"] == 0 and eqlist(w["binsB"], [1050, 0]) and eqlist(w["binsS"], [0, 2340]))
    d = compute_impact_profile(bars, 2, True)
    check("depth = 1/λ", eqlist(d["bins"], [10500, 46800]) and d["poc"] == 1 and d["inv"] is True)
    # 3. turnover-at-VWAP: whole $-volume at the VWAP bin, winner-coloured, VA of dollars
    v = compute_vwap_dollar_profile(bars, 2)
    check("vwapd", eqlist(v["bins"], [1050, 2340]) and eqlist(v["binsB"], [1050, 0]) and eqlist(v["binsS"], [0, 2340]) and v["poc"] == 1 and v["vaLo"] == 0 and v["vaHi"] == 1 and v["winner"] is True)
    # 4. the ledger family on three sessions (v in millions, dScale 1e6): day0 up 1M @ 10, day1 down 2M @ 11, day2 up 1M @ 11 whose open->high path crosses bin 11
    H, L, V, O, Cc, VW = [10.5, 11.6, 11.5], [9.5, 10.8, 10.0], [1, 2, 1], [9.8, 11.4, 10.5], [10.2, 11.0, 11.2], [10, 11, 11]
    f = compute_flow_ledger(H, L, V, O, Cc, VW, 2, 1.0, False, 1e6)
    check("just-adds grid", f["nbins"] == 4 and close(f["lo"], 9.5) and close(f["step"], 1.0))
    check("just-adds bins", eqlist(f["bins"], [1e7, 3.3e7, 0, 0]) and eqlist(f["binsB"], [1e7, 1.1e7, 0, 0]) and eqlist(f["binsS"], [0, 2.2e7, 0, 0]) and close(f["totB"], 2.1e7) and close(f["totS"], 2.2e7))
    check("just-adds peaks/ref", eqlist(f["peaks"], [1e7, 3.3e7, 0, 0]) and close(f["refPx"], 11.2) and f["pocPrice"] is None and f["pnl"] is True)
    check("marked at 11.2 from the levels' middles 10, 11, 12, 13: the buys up 1.2M + 0.2M, the sells at 11 down 0.4M",
          eqlist(f["pnlB"], [1.2e6, 2e5, 0, 0]) and eqlist(f["pnlS"], [0, -4e5, 0, 0]) and close(f["netL"], 1.4e6) and close(f["netS"], -4e5) and close(f["underL"], 0) and close(f["underS"], 2.2e7))
    check("no viewing price: nothing marked", ledger_pnl([1.0], [1.0], 9.5, 1.0, None)["netL"] is None)
    n = compute_flow_ledger(H, L, V, O, Cc, VW, 2, 1.0, "path", 1e6)
    check("net path: day2 spends its budget on the sell dollars along open->high, deposits nothing", eqlist(n["bins"], [1e7, 1.1e7, 0, 0]) and eqlist(n["binsS"], [0, 1.1e7, 0, 0]) and close(n["totB"], 1e7) and close(n["totS"], 1.1e7))
    fr = compute_flow_ledger(H, L, V, O, Cc, VW, 2, 1.0, "far", 1e6)
    check("net far: day1 (down) first eats day0's buy dollars anywhere on the grid, day2 then eats the sell residue", eqlist(fr["bins"], [0, 1e6, 0, 0]) and close(fr["totB"], 0) and close(fr["totS"], 1e6))   # path mode left day0 alone: day1's open->low path (11.4 -> 10.8) never crossed bin 0
    bo = compute_flow_ledger(H, L, V, O, Cc, VW, 2, 1.0, "both", 1e6)
    check("two-sided: half long half short, no netting", eqlist(bo["bins"], [1e7, 3.3e7, 0, 0]) and eqlist(bo["binsB"], [5e6, 1.65e7, 0, 0]) and bo["both"] is True)
    check("two-sided underwater at 11.2: no buy dollars above it, the sell dollars at 10 and 11 below it (5M + 16.5M)", close(bo["underL"], 0) and close(bo["underS"], 2.15e7))
    s1 = compute_flow_ledger(H, L, V, O, Cc, VW, 1, 1.0, "path", 1e6)
    check("snapshot at an earlier viewing day; grid over the FULL history", eqlist(s1["bins"], [1e7, 2.2e7, 0, 0]) and s1["nbins"] == 4 and close(s1["refPx"], 11.0))
    check("no dstep -> 120 steps over the range", compute_flow_ledger(H, L, V, O, Cc, VW, 2, None, False, 1e6)["nbins"] == 121 and compute_flow_ledger(H, L, V, O, Cc, VW, 2, 0.01, False, 1e6)["nbins"] == 211)
    # 5. the sessions under W/M candles: dated within [the bucket's start day, its last day]
    daily = [{"date": f"2026-01-{d:02d}"} for d in range(5, 17)]
    wk = [{"date": "2026-01-09", "dateStart": "2026-01-05"}, {"date": "2026-01-16", "dateStart": "2026-01-12"}]
    check("sessions under 1W", [c["date"] for c in _sessions_under(daily, "1W", wk, 1, 1)] == [f"2026-01-{d:02d}" for d in range(12, 17)])
    check("sessions under 1D = the candles", _sessions_under(daily, "1D", daily, 2, 4) == daily[2:5])
    print("FAILS" if fails else "ALL OK", fails)
    return not fails


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(0 if _selftest() else 1)
