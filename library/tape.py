"""The TAPE overlays (L2): the chart's window-relative detectors — consolidation / coil / breakout-setup shades,
absorption bars and the wall signals (v1 confirmation, v2 reversal) with their defended-level rays, heavy-volume
VWAP shelves, and the Hull trend ribbon — computed ON THE SERVER over the candles the chart draws, for the bar
range the client displays (every one of these is scale-RELATIVE: its window is a fraction of what is on
screen, so `a..b` = the visible bars is part of the definition, not a fetch detail).

Ported verbatim from the browser's consolSpansView / coilSpansView / setupSignals / absorbBarsView /
wallSignals / wallSignals2 / shelfRays (+ effortSeries) / trendRibbonView — the parity targets. Pure functions
over column lists (bar space): o, c, h, l, v, vw; the results are shapes in bar space (spans {a,b}, marks
{t,v,dir}, rays {a,b,p}, ribbon {t,up}) that plotPane draws unchanged. [[server-computes-client-renders]]:
the browser draws, computes nothing; the same functions serve the setup screen and the wall-case die.
"""

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import math


def _jsround(x):
    """Math.round: halves round UP (Python's round() is banker's; a 36-bar view must give K=5, not 4)."""
    return int(math.floor(x + 0.5))


def _med(arr):
    """The browser's median: sorted[floor(n/2)] (upper median on even n) — kept exactly, it is what was measured."""
    if not arr:
        return None
    s = sorted(arr)
    return s[len(s) // 2]


def _med_lo(arr):
    """The absorption detector's median: sorted[(n-1)>>1] (lower median on even n)."""
    if not arr:
        return None
    s = sorted(arr)
    return s[(len(s) - 1) >> 1]


def _v(arr, k, alt=None):
    if arr is None:
        return alt
    x = arr[k]
    return alt if x is None else x


# ---------------------------------------------------------------- shades ------------------------------
def consol_spans(c, h, l, a, b):
    """Scale-relative consolidations: the quietest stretches OF THE CURRENT VIEW at the current bar size —
    K = ~1/8 of the view; a K-window is "tight" if its range/close is in the bottom third of THIS view's
    windows and it went nowhere (net move under half its range); qualifying window-ends merge into spans."""
    K = max(5, _jsround((b - a + 1) / 8))
    rng, vals = {}, []
    for t in range(a + K - 1, b + 1):
        hi, lo, ok = -math.inf, math.inf, 0
        for k in range(t - K + 1, t + 1):
            hv = _v(h, k, _v(c, k)); lv = _v(l, k, _v(c, k))
            if hv is not None and lv is not None:
                if hv > hi:
                    hi = hv
                if lv < lo:
                    lo = lv
                ok += 1
        if ok >= K - 2 and c[t] is not None and c[t] > 0 and hi > lo:
            rng[t] = (hi - lo) / c[t]; vals.append(rng[t])
    if len(vals) < 12:
        return []
    q33 = sorted(vals)[len(vals) // 3]
    mark = {}
    for t, r in rng.items():
        if r > q33:
            continue
        if c[t - K + 1] is None or abs(c[t] / c[t - K + 1] - 1) > 0.5 * r:
            continue
        mark[t] = True
    return _merge_spans(mark, a, b, K)


def _merge_spans(mark, a, b, K, extra=None):
    """Qualifying window-ends -> stretches covering their full windows (the browser's merge loop)."""
    spans, t = [], a + K - 1
    while t <= b:
        if not mark.get(t):
            t += 1; continue
        j = t
        while j + 1 <= b and mark.get(j + 1):
            j += 1
        s0 = max(a, t - K + 1)
        if spans and s0 <= spans[-1]["b"] + 1:
            spans[-1]["b"] = j
        else:
            sp = {"a": s0, "b": j}
            if extra:
                sp.update(extra)
            spans.append(sp)
        t = j + 1
    return spans


def coil_spans(c, h, l, v, a, b):
    """The VCP contraction: over a K = ~1/8-of-view window, the median range AND median volume of the last
    third are both <= 0.7x the first third's."""
    K = max(9, _jsround((b - a + 1) / 8))
    third = max(3, K // 3); mark = {}
    for t in range(a + K - 1, b + 1):
        rF, rL, vF, vL = [], [], [], []
        for k in range(t - K + 1, t + 1):
            if c[k] is None or h[k] is None or l[k] is None or v[k] is None:
                continue
            r = h[k] - l[k]
            if k <= t - K + third:
                rF.append(r); vF.append(v[k])
            elif k > t - third:
                rL.append(r); vL.append(v[k])
        if len(rF) < 2 or len(rL) < 2:
            continue
        rf, vf = _med(rF), _med(vF)
        if rf > 0 and vf > 0 and _med(rL) <= 0.7 * rf and _med(vL) <= 0.7 * vf:
            mark[t] = True
    return _merge_spans(mark, a, b, K, {"color": "#e0a52e", "op": 0.10})


def setup_signals(o, c, h, l, v, a, b):
    """Breakout-SETUP detector v1: a bounded base (trimmed height <= 1.2·rmed·√K) + lows not worse + closing
    against a PRE-EXISTING ceiling (not through it) + up-bars owning the last third's volume -> cyan shade
    over the pressing stretch; the arrow lands on the bar AFTER a close through the ceiling on >= 1.5x
    volume (zero lookahead). `live` = the state at the last bar (the setup screen's press / broke)."""
    K = max(12, _jsround((b - a + 1) / 6))
    third = max(4, K // 3); mark, capAt, marks = {}, {}, []
    for t in range(max(a + K - 1, 2), b + 1):
        rngs, lowsF, lowsL = [], [], []; hiCap = -math.inf; vUp = vAll = 0.0; bad = False
        hi1 = hi2 = -math.inf; lo1 = lo2 = math.inf
        for k in range(t - K + 1, t + 1):
            if c[k] is None or h[k] is None or l[k] is None or v[k] is None:
                bad = True; break
            rngs.append(h[k] - l[k])
            if h[k] > hi1:
                hi2 = hi1; hi1 = h[k]
            elif h[k] > hi2:
                hi2 = h[k]
            if l[k] < lo1:
                lo2 = lo1; lo1 = l[k]
            elif l[k] < lo2:
                lo2 = l[k]
            if k <= t - 2 and h[k] > hiCap:
                hiCap = h[k]
            if k <= t - K + third:
                lowsF.append(l[k])
            elif k > t - third:
                lowsL.append(l[k]); vAll += v[k]
                if o[k] is not None and c[k] >= o[k]:
                    vUp += v[k]
        if bad or not math.isfinite(hiCap) or not rngs:
            continue
        rmed = _med(rngs)
        if not (rmed > 0):
            continue
        contained = (min(hi2, hi1) - max(lo2, lo1)) <= 1.2 * rmed * math.sqrt(K)
        pressing = c[t] >= hiCap - 1.2 * rmed and c[t] <= hiCap + 0.3 * rmed
        notWorseLows = _med(lowsL) >= _med(lowsF) - 0.15 * rmed
        buyers = vAll > 0 and vUp / vAll >= 0.52
        if contained and pressing and notWorseLows and buyers:
            mark[t] = True; capAt[t] = hiCap
    for t in range(a + 1, b + 1):
        if not mark.get(t - 1) or c[t] is None or v[t] is None:
            continue
        w20 = [v[k] for k in range(max(0, t - 20), t) if v[k] is not None]
        if len(w20) < 8:
            continue
        if c[t] > capAt[t - 1] and v[t] >= 1.5 * _med(w20):
            ta = t + 1
            if ta <= b and l[ta] is not None:
                marks.append({"t": ta, "v": l[ta], "dir": "up", "color": "#22d3ee", "dy": 15, "r": 5, "outline": "#e6e6e6"})
    spans, t = [], a
    while t <= b:
        if not mark.get(t):
            t += 1; continue
        j = t
        while j + 1 <= b and mark.get(j + 1):
            j += 1
        spans.append({"a": max(a, t - third + 1), "b": j, "color": "#22d3ee", "op": 0.10})
        t = j + 1
    wl = [v[k] for k in range(max(0, b - 20), b) if v[k] is not None]
    live = {"press": bool(mark.get(b)),
            "broke": bool(mark.get(b - 1) and c[b] is not None and capAt.get(b - 1) is not None and c[b] > capAt[b - 1] and len(wl) >= 8 and v[b] >= 1.5 * _med(wl))}
    if live["press"]:
        rl = [h[k] - l[k] for k in range(max(a, b - K + 1), b + 1) if h[k] is not None and l[k] is not None]
        rm = _med(rl) if rl else None
        live["dist"] = ((capAt[b] - c[b]) / rm) if (rm is not None and rm > 0) else None
    return {"spans": spans, "marks": marks, "live": live}


# ---------------------------------------------------------------- absorption / walls -------------------
def absorb_bars(o, c, h, l, v, a, b):
    """The core absorption detector -> [{t, side}]: >= 2x the trailing-20 median volume on a small body
    (<= 0.4 rmed), beating its immediate 5-bar neighbourhood (1.5x), the effort PEAK of the last 3, after a
    clear press (5-bar drift >= 0.5 rmed) and standing at the press's FRONT LINE. side -1 = pressed DOWN into
    the bar (buyer wall), +1 = pressed UP (seller wall)."""
    out = []
    for t in range(max(a, 1), b + 1):
        if v[t] is None or o[t] is None or c[t] is None:
            continue
        vw, rw = [], []
        for k in range(max(0, t - 20), t):
            if v[k] is not None and v[k] > 0:
                vw.append(v[k])
            hh = _v(h, k); ll = _v(l, k)
            if hh is not None and ll is not None and hh > ll:
                rw.append(hh - ll)
        vmed, rmed = _med_lo(vw), _med_lo(rw)
        if not vmed or not rmed or len(vw) < 10:
            continue
        if not (v[t] >= 2 * vmed and abs(c[t] - o[t]) <= 0.4 * rmed):
            continue
        v5 = [v[k] for k in range(max(0, t - 5), t) if v[k] is not None and v[k] > 0]
        vmed5 = _med_lo(v5)
        if not vmed5 or len(v5) < 3 or v[t] < 1.5 * vmed5:
            continue
        peak = True
        for k in range(max(0, t - 3), t):
            if v[k] is not None and v[k] > v[t]:
                peak = False; break
        if not peak:
            continue
        k0 = max(0, t - 5)
        drift = (c[t - 1] - c[k0]) if (c[t - 1] is not None and c[k0] is not None) else 0
        if abs(drift) < 0.5 * rmed:
            continue
        side = -1 if drift < 0 else 1
        if side > 0:
            mx = -math.inf
            for k in range(max(0, t - 5), t):
                hh = _v(h, k, c[k])
                if hh is not None and hh > mx:
                    mx = hh
            front = _v(h, t, max(o[t], c[t])) >= mx - 0.5 * rmed
        else:
            mn = math.inf
            for k in range(max(0, t - 5), t):
                ll = _v(l, k, c[k])
                if ll is not None and ll < mn:
                    mn = ll
            front = _v(l, t, min(o[t], c[t])) <= mn + 0.5 * rmed
        if not front:
            continue
        out.append({"t": t, "side": side})
    return out


def absorb_spans(o, c, h, l, v, a, b):
    """Absorption bars as shaded columns: green = buyer wall candidate, red = seller wall."""
    return [{"a": x["t"], "b": x["t"], "color": "#13c08a" if x["side"] < 0 else "#f0455a", "op": 0.16} for x in absorb_bars(o, c, h, l, v, a, b)]


def _ray_end(c, t_from, ac, sig, b):
    """The wall ray runs from the level until a close crosses back through it (cap 15 bars)."""
    end = min(b, t_from + 15)
    for k in range(t_from + 1, min(b, t_from + 15) + 1):
        if c[k] is None:
            continue
        if (sig > 0 and c[k] < ac) or (sig < 0 and c[k] > ac):
            end = k; break
    return end


def wall_signals(o, c, h, l, v, a, b):
    """v1 — next-candle-or-nothing CONFIRMATION: the candle after the absorption must clear the bar's whole
    range with its whole body and close in the right half of its own range, else the wall is disqualified.
    Hollow = it broke the defending side (breakout) vs confirmed it (bounce). The arrow lands on the ACTION
    bar (t+2, enter at its open); the ray holds the absorption close until a close crosses back (cap 15)."""
    marks, rays = [], []
    for x in absorb_bars(o, c, h, l, v, max(0, a - 2), b):
        t = x["t"]; ac = c[t]; t1 = t + 1
        if t1 > b or o[t1] is None or c[t1] is None:
            continue
        zTop = _v(h, t, max(o[t], c[t])); zBot = _v(l, t, min(o[t], c[t]))
        sig = 0
        if min(o[t1], c[t1]) > zTop:
            sig = 1
        elif max(o[t1], c[t1]) < zBot:
            sig = -1
        if not sig:
            continue
        hi = _v(h, t1, max(o[t1], c[t1])); lo2 = _v(l, t1, min(o[t1], c[t1]))
        if hi > lo2:
            pos = (c[t1] - lo2) / (hi - lo2)
            if sig > 0 and pos < 0.5:
                continue
            if sig < 0 and pos > 0.5:
                continue
        hollow = (x["side"] > 0) if sig > 0 else (x["side"] < 0)
        rays.append({"a": t, "b": _ray_end(c, t1, ac, sig, b), "p": ac, "color": "#13c08a" if sig > 0 else "#f0455a"})
        t2 = t1 + 1
        if t2 > b or c[t2] is None:
            continue
        if sig > 0:
            marks.append({"t": t2, "abs": t, "v": _v(l, t2, c[t2]), "dir": "up", "color": "#13c08a", "hollow": hollow, "dy": 15, "r": 5.5, "outline": "#e6e6e6"})
        else:
            marks.append({"t": t2, "abs": t, "v": _v(h, t2, c[t2]), "dir": "down", "color": "#f0455a", "hollow": hollow, "dy": -15, "r": 5.5, "outline": "#e6e6e6"})
    return {"marks": marks, "rays": rays}


def wall_signals2(o, c, h, l, v, a, b):
    """v2 — REVERSAL: the absorption bar itself decides; its colour must OPPOSE the press (green against a
    down-press, red against an up-press); trade the bar's colour at the next open."""
    marks, rays = [], []
    for x in absorb_bars(o, c, h, l, v, max(0, a - 1), b):
        t = x["t"]
        if o[t] is None or c[t] is None or c[t] == o[t]:
            continue
        green = c[t] > o[t]
        if green != (x["side"] < 0):
            continue
        sig = 1 if green else -1; ac = c[t]
        rays.append({"a": t, "b": _ray_end(c, t, ac, sig, b), "p": ac, "color": "#13c08a" if sig > 0 else "#f0455a"})
        t2 = t + 1
        if t2 > b or c[t2] is None:
            continue
        if sig > 0:
            marks.append({"t": t2, "abs": t, "v": _v(l, t2, c[t2]), "dir": "up", "color": "#13c08a", "dy": 15, "r": 5.5, "outline": "#ffd24a"})
        else:
            marks.append({"t": t2, "abs": t, "v": _v(h, t2, c[t2]), "dir": "down", "color": "#f0455a", "dy": -15, "r": 5.5, "outline": "#ffd24a"})
    return {"marks": marks, "rays": rays}


# ---------------------------------------------------------------- shelves / ribbon ---------------------
def effort_series(arr, a, b):
    """Volume vs the median of the prior 20 bars (bar space); null until 8 bars of sample and before `a`."""
    out, buf = [None] * len(arr), []
    for t in range(0, b + 1):
        x = arr[t]
        if x is None:
            continue
        if len(buf) >= 8 and t >= a:
            m = sorted(buf)[len(buf) // 2]
            if m > 0:
                out[t] = x / m
        buf.append(x)
        if len(buf) > 20:
            buf.pop(0)
    return out


def _col_up(C, O, t, net):
    """The chart's candle colour for bar t: net (close vs previous close) in hollow/gapless views, else session."""
    if net:
        for k in range(t - 1, -1, -1):
            if C[k] is not None:
                return C[t] >= C[k]
        return (C[t] >= O[t]) if (O is not None and O[t] is not None) else True
    return (C[t] >= O[t]) if (O is not None and O[t] is not None) else True


def shelf_rays(o, c, vw, vol, a, b, net=False):
    """Heavy-volume VWAP shelves: a ray at each >= 3x-effort bar's VWAP (cohort cost basis) to the right edge,
    green if that bar closed up (per the chart's colour rule), red if down; only the 8 heaviest in view;
    opacity ~ how unusual."""
    eff = effort_series(vol, a, b); cand = []
    for t in range(a, b + 1):
        e = eff[t]
        if e is None or e < 3:
            continue
        p = vw[t] if (vw is not None and vw[t] is not None) else c[t]
        if p is None:
            continue
        cand.append({"t": t, "e": e, "p": p, "up": _col_up(c, o, t, net)})
    cand.sort(key=lambda k: -k["e"])                                # heaviest first (a stable sort, like the browser's)
    keep = cand[:8]; emax = keep[0]["e"] if keep else 3; span = (emax - 3) or 1
    return [{"a": k["t"], "b": b, "p": k["p"], "color": "#13c08a" if k["up"] else "#f0455a",
             "op": min(0.85, 0.35 + 0.5 * min(1, (k["e"] - 3) / span))} for k in keep]


def trend_ribbon(c, hull, a, b):
    """The Hull trend ribbon over the visible bars: `hull` = the ~span/8 Hull MA series (computed by the
    caller's HULL machine over the whole candle series); green = rising over 3 bars by more than half the
    typical bar move, red = falling, blank = flat."""
    out = []
    for t in range(max(a, 3), b + 1):
        if c[t] is None or hull[t] is None or hull[t - 3] is None:
            continue
        mv = [abs(c[k] - c[k - 1]) for k in range(max(1, t - 20), t) if c[k] is not None and c[k - 1] is not None]
        if len(mv) < 10:
            continue
        S = sorted(mv)[(len(mv) - 1) >> 1]
        sl = hull[t] - hull[t - 3]
        if abs(sl) < 0.5 * S:
            continue
        out.append({"t": t, "up": sl > 0})
    return out


def ribbon_period(a, b):
    """The ribbon's Hull length: ~1/8 of the view, at least 5 (the browser's trendRibbonView)."""
    return max(5, _jsround((b - a + 1) / 8))


# ---------------------------------------------------------------- the screens (cross-sectional) ---------
SPANS = ((126, "6M"), (63, "3M"))                   # the breakout detector's two evaluation spans, in candles of whatever size the screen runs at (K = a sixth of the span)


def columns(M, j, name=None):
    """A matrix's row as the detectors' column lists over its slots 0..j: {o, c, h, l, v, vw}, None where there is no candle (the
    matrix masked: outside the set too). `name` the id, else every name - {id: columns}."""
    rows = [M.row[name]] if name is not None else list(range(M.n))
    fields = {k: M.vals(f, 0, j + 1) for k, f in (("o", "o"), ("c", "c"), ("h", "h"), ("l", "l"), ("v", "v"), ("vw", "vw"))}
    nn = lambda a: [None if x != x else float(x) for x in a.tolist()]
    out = {M.ids[r]: {k: nn(a[r]) for k, a in fields.items()} for r in rows}
    return out[name] if name is not None else out


def setup_screen(M, j0, i, names=None):
    """The SETUP SCREEN (the browser's rank metric "setup", on the world matrix 2026-10-13): the names where the breakout detector is
    live at the matrix's candle i - "broke" (act at the next open) above "press" (actionable now, imminence-sorted) - over the two
    evaluation spans (SPANS, candles back from i), the return and the mean $-volume per candle over the window beginning at candle j0
    (from the candle before it). `names` an explicit pool (the watchlist's ids - the matrix built over them) else the matrix's names
    priced at i (the set's members then). rows [{t, tag, pr, span, ret, dvol}]."""
    cols = columns(M, i)
    pool = [t for t in (names if names is not None else M.ids) if t in cols and cols[t]["c"][i] is not None]
    seen = set(); res = []
    for t in pool:
        if t in seen:
            continue
        seen.add(t)
        s = cols[t]
        hit = None
        for span, lbl in SPANS:
            a0 = max(0, i - span + 1)
            if i - a0 < 40:
                break
            r = setup_signals(s["o"], s["c"], s["h"], s["l"], s["v"], a0, i)
            if r["live"]["broke"]:
                hit = {"tag": "BROKE · " + lbl + " · buy next open?", "pr": 0, "span": span}; break
            if r["live"]["press"] and hit is None:
                d = max(-0.3, r["live"]["dist"]) if r["live"].get("dist") is not None else 1.2
                hit = {"tag": "press · " + lbl + " · " + f"{d:.1f}" + " bar to break", "pr": 1 + min(3, max(0, d)) / 10, "span": span}
        if hit is None:
            continue
        aW = max(0, j0 - 1); dv = 0.0; nv = 0
        for k in range(aW + 1, i + 1):
            v = s["v"][k]; c = s["c"][k]
            if v is not None and c is not None:
                dv += (s["vw"][k] if s["vw"][k] is not None else c) * v; nv += 1
        res.append({"t": t, "tag": hit["tag"], "pr": hit["pr"], "span": hit["span"],
                    "ret": (s["c"][i] / s["c"][aW] - 1) if (s["c"][aW] is not None and s["c"][aW] > 0) else 0, "dvol": (dv / nv) if nv else 0})
    return res


def wall_cases(s):
    """Every wall-signal firing of one name over its candles (`s` its columns {o, c, h, l, v}; the wall-case die's deck): v1
    confirmation marks (centered on the absorption candle `abs`, hollow = breakout) and v2 reversal marks, each `t` a candle index."""
    N = len(s["c"])
    w1 = wall_signals(s["o"], s["c"], s["h"], s["l"], s["v"], 21, N - 1)
    w2 = wall_signals2(s["o"], s["c"], s["h"], s["l"], s["v"], 21, N - 1)
    return {"v1": [{"t": m["abs"], "dir": m["dir"], "hollow": m.get("hollow", False), "ver": 1} for m in w1["marks"]],
            "v2": [{"t": m["abs"], "dir": m["dir"], "ver": 2} for m in w2["marks"]]}


# ---------------------------------------------------------------- rigged ground truth ------------------
def _selftest():
    """Cases whose answers are known by construction (hand-derived, pinned): `python viz/tape.py`."""
    fails = []
    def check(name, ok):
        if not ok:
            fails.append(name)
        print(("ok   " if ok else "FAIL ") + name)
    # 1. consol: a 1/bar trend (goes somewhere) around a flat stretch at bars 30..45 (h/l ±0.1): only the
    #    windows fully inside the flat stretch (ends 37..45, K=8) qualify -> one span 30..45
    n = 64; c = [None] * n; h = [None] * n; l = [None] * n
    for t in range(n):
        if 30 <= t <= 45:
            c[t], h[t], l[t] = 100.0, 100.1, 99.9
        else:
            c[t] = 50.0 + t if t < 30 else 100.0 + (t - 45); h[t] = c[t] + 0.5; l[t] = c[t] - 0.5
    check("consol: one span covering the flat stretch", consol_spans(c, h, l, 0, n - 1) == [{"a": 30, "b": 45}])
    # 2. coil: range 2 / vol 10 for bars 0..39 then range 1 / vol 5 (K=9, thirds of 3): the last third must be
    #    all in the small regime's median (ends 41..46) -> span 33..46, amber
    c2 = [100.0] * n; r = [2.0 if t < 40 else 1.0 for t in range(n)]; v2 = [10.0 if t < 40 else 5.0 for t in range(n)]
    h2 = [100 + x / 2 for x in r]; l2 = [100 - x / 2 for x in r]
    check("coil: the contraction window", coil_spans(c2, h2, l2, v2, 0, n - 1) == [{"a": 33, "b": 46, "color": "#e0a52e", "op": 0.10}])
    # 3. absorption + walls: baseline vol 10 / range 2, a 1/bar down-press over bars 25..34, bar 35 = 3x volume
    #    on a 0.2 body at the front line (l 89.5 <= min low 90 + 1) -> a buyer wall (side -1) at 35
    m = 40; o = [None] * m; c3 = [None] * m; h3 = [None] * m; l3 = [None] * m; v3 = [10.0] * m; vw = [None] * m
    for t in range(m):
        base = 100.0 if t < 25 else 100.0 - (t - 25)
        c3[t] = base; o[t] = base - 0.2; h3[t] = base + 1; l3[t] = base - 1; vw[t] = base
    c3[35], o[35], h3[35], l3[35], v3[35], vw[35] = 90.5, 90.7, 91.5, 89.5, 30.0, 90.6
    for t in range(36, m):                                           # the next candle clears the whole zone (91.5) with its whole body, closes in its upper half; then flat
        c3[t], o[t], h3[t], l3[t] = 93.0, 92.0, 93.5, 91.8
    check("absorb: exactly the wall bar, green", absorb_spans(o, c3, h3, l3, v3, 0, m - 1) == [{"a": 35, "b": 35, "color": "#13c08a", "op": 0.16}])
    w1 = wall_signals(o, c3, h3, l3, v3, 0, m - 1)
    check("wallsig v1: confirmed bounce -> solid ▲ on the action bar 37, ray at the absorption close",
          w1["rays"] == [{"a": 35, "b": 39, "p": 90.5, "color": "#13c08a"}] and len(w1["marks"]) == 1 and w1["marks"][0]["t"] == 37 and w1["marks"][0]["abs"] == 35 and w1["marks"][0]["dir"] == "up" and w1["marks"][0]["hollow"] is False and w1["marks"][0]["v"] == 91.8)
    check("wallrev v2: a red bar against a down-press has no vote", wall_signals2(o, c3, h3, l3, v3, 0, m - 1) == {"marks": [], "rays": []})
    c3[35] = 90.9                                                    # the same wall bar painted GREEN (close 90.9 > open 90.7): v2 fires -> act at 36
    w2 = wall_signals2(o, c3, h3, l3, v3, 0, m - 1)
    check("wallrev v2: green against the down-press -> ▲ on bar 36, ray from 35",
          w2["rays"] == [{"a": 35, "b": 39, "p": 90.9, "color": "#13c08a"}] and len(w2["marks"]) == 1 and w2["marks"][0]["t"] == 36 and w2["marks"][0]["outline"] == "#ffd24a")
    check("wallsig v1 unchanged by the bar's colour", wall_signals(o, c3, h3, l3, v3, 0, m - 1)["rays"] == [{"a": 35, "b": 39, "p": 90.9, "color": "#13c08a"}])
    check("wall ray stops at the first close back through the level", _ray_end([None] * 10 + [5.0, 6.0, 4.9, 7.0], 10, 5.0, 1, 13) == 12)
    # 4. shelves: the 3x bar is the only >= 3x-effort bar -> one ray at its VWAP to the right edge, opacity 0.35
    sh = shelf_rays(o, c3, vw, v3, 0, m - 1)
    check("shelves: one ray at the heavy bar's VWAP", sh == [{"a": 35, "b": 39, "p": 90.6, "color": "#13c08a", "op": 0.35}])
    check("shelves: the net rule colours by close vs previous close (90.9 < 91 -> red)", shelf_rays(o, c3, vw, v3, 0, m - 1, net=True)[0]["color"] == "#f0455a")
    # 5. ribbon: a straight 1/bar rise -> every decidable bar is UP (needs 10 prior moves -> from bar 11)
    import indicators as I
    cl = [100.0 + t for t in range(40)]; hull = I._run("hull:%d" % ribbon_period(0, 39), [{"c": x} for x in cl])
    rb = trend_ribbon(cl, hull, 0, 39)
    check("ribbon: all up from bar 11", [x["t"] for x in rb] == list(range(11, 40)) and all(x["up"] for x in rb))
    check("ribbon period = view/8, floor 5 (Math.round: 36 bars -> 5, 44 -> 6)", ribbon_period(0, 39) == 5 and ribbon_period(0, 35) == 5 and ribbon_period(0, 43) == 6 and _jsround(2.5) == 3)
    # 6. THE SETUP SCREEN ON A MATRIX (2026-10-13): three names over 60 candles; the detector rigged to say "broke" for A, "press" (1.2 candles) for B, nothing for C;
    #    C has no candle at the last one; the window begins at candle 50: the return from candle 49's close, the mean $-volume over 50..59 at the VWAP
    import numpy as np
    import world as _world
    cube = np.full((3, 60, len(_world.FIELDS)), np.nan)
    for r_, base in enumerate((10.0, 20.0, 30.0)):
        for k in range(60):
            cube[r_, k, _world.FIELDS.index("o")] = base; cube[r_, k, _world.FIELDS.index("h")] = base + 1; cube[r_, k, _world.FIELDS.index("l")] = base - 1
            cube[r_, k, _world.FIELDS.index("c")] = base + k * 0.1; cube[r_, k, _world.FIELDS.index("v")] = 100.0 + k; cube[r_, k, _world.FIELDS.index("vw")] = base + k * 0.1 + 0.05
    cube[2, 59, :] = np.nan
    st = np.arange(60, dtype=np.int64) * 10 ** 9
    M_ = _world.Matrix("rig", 0.0, "1s", (True, True, True), 0, 60 * 10 ** 9, ["A", "B", "C"], st, st + 10 ** 9, _world.FIELDS, cube, None, 0, np.ones((3, 60), dtype=bool), np.arange(60), False)
    real = setup_signals
    try:
        globals()["setup_signals"] = lambda o, c, h, l, v, a, b: {"live": {"broke": o[0] == 10.0, "press": o[0] == 20.0, "dist": 1.2}}
        rows = setup_screen(M_, 50, 59)
    finally:
        globals()["setup_signals"] = real
    wantA = sum((10 + k * 0.1 + 0.05) * (100 + k) for k in range(50, 60)) / 10
    check("the setup screen on a matrix: A broke (pr 0) above B pressing (pr 1.12), C unpriced at the last candle left out; A's return from candle 49's close and its mean $-volume at the VWAP over the window",
          [(r["t"], r["pr"], r["span"]) for r in rows] == [("A", 0, 126), ("B", 1.12, 126)] and abs(rows[0]["ret"] - ((10 + 5.9) / (10 + 4.9) - 1)) < 1e-12 and abs(rows[0]["dvol"] - wantA) < 1e-9)
    cs = columns(M_, 59, "C")
    check("a row as the detectors' columns: C's last candle None, its first close 30.0", cs["c"][59] is None and cs["c"][0] == 30.0 and len(cs["v"]) == 60)
    print("FAILS" if fails else "ALL OK", fails)
    return not fails


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(0 if _selftest() else 1)
