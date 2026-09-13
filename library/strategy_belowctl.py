"""BELOW CONTROL WEEKLY — the 2026-08 below-control flagship as a REAL engine strategy, so the
panel shows its equity / drawdowns / trades ledger like any other (reports/2018-2026_below_control_weekly_audit.html
is the study; this module is the living object).

THE RULE (registered, unchanged from the audit): at a week boundary (every 5 sessions), score every
S&P 500 member by log(close / point of control) where the point of control is the heaviest 2.5%-log-bin
of the trailing W-session DOLLAR-volume profile (vol x vwap; >=3 profiled days and >=3 valid returns
required — derivations._m_pocpct, the treemap's own arithmetic). Buy the BOTTOM 5% equal-weight at the
close; per name a fixed stop at 0.95 x entry (a gap through fills at the open, a touch fills AT the
stop); survivors exit at the fifth close, and the book reforms.

Engine expression: a WEEKLY WEIGHT BOOK with intra-week drifted weights (w = shares x last close /
book value — the buy-and-hold identity, so daily weight arithmetic compounds to exactly the mean of
per-name week returns) and the Decide FILLS side channel carrying stop fills (hold_ret prices the
fill day at the fill; basket_legs stamps the leg). No exit-layer involvement — the stop is the
strategy.

CAUSALITY vs the audit pipeline: the research calc required a name's closes to exist over the whole
[i, i+5] week BEFORE selection — a peek at future data availability the engine rightly cannot
express. Measured 2026-08-29 (scratchpad conv_study.py, 429 weeks, 10,574 positions): the peek
touched 14 positions; published 6.765x vs causal-freeze 6.773x vs causal-raw 6.761x, CAGR / maxDD /
Sharpe identical to the printed digit. This module is CAUSAL-FREEZE: selection sees day i only, and
a name whose member series ends mid-week freezes at its last member close (the engine's native
masked-INSTR arithmetic; a resumed gap re-bases shares so the engine's gap-day-earns-0 convention
holds exactly).
"""

import math

import numpy as np

import dataset_query as dq
import derivations as _dv
import strategy as E

BIN = math.log(1.025)
BAND = 0.95                                   # the bottom 5% by score (cut at int(n*0.95+0.5), the audit's convention)
STOP = 0.95                                   # fixed stop at 0.95 x entry close
WEEK = 5                                      # sessions per holding period / reform cadence

_BOOK = {}                                    # (dataset mtime, W) -> {"held": {i: {tk: w}}, "fills": {i: {tk: fill}}}


def _arrs(U):
    """Per-member numpy arrays (NaN outside membership) + the profile precomputes, cached per
    dataset AND universe (the engine's run() passes sp500 today, but the book must never collide
    with a study or a future panel knob running another universe)."""
    key = (dq._load()["mtime"], U.get("kind"), U.get("floor"))
    if _BOOK.get("_arrs_key") == key:
        return _BOOK["_arrs"]
    A = {}
    for rec in U["stocks"]:
        a = {f: np.array([np.nan if v is None else v for v in rec[f]], dtype=float) for f in ("px", "o", "l", "vol", "vw")}
        ok = np.isfinite(a["vol"]) & np.isfinite(a["vw"]) & (a["vol"] > 0) & (a["vw"] > 0)
        b = np.where(ok, np.floor(np.log(np.where(ok, a["vw"], 1.0)) / BIN), 0).astype(np.int64)
        a.update(ok=ok, b=b, dv=np.where(ok, a["vol"] * a["vw"], 0.0))
        A[rec["t"]] = a
    _BOOK["_arrs_key"] = key; _BOOK["_arrs"] = A
    return A


def _score(a, i, w):
    """log(close / point of control) — derivations._m_pocpct value for value: >=3 profiled days,
    heaviest 2.5%-log-bin, ties broken like the metric's dict (first-seen max wins), and the exact
    float path (node = exp((bin+0.5)*BIN), score = log(px/node))."""
    px = a["px"]
    if not np.isfinite(px[i]) or px[i] <= 0:
        return None
    lo = max(0, i - w + 1)
    m = a["ok"][lo:i + 1]
    if int(m.sum()) < 3:
        return None
    bs = a["b"][lo:i + 1][m]; ws = a["dv"][lo:i + 1][m]
    bmin = int(bs.min())
    cnt = np.bincount(bs - bmin, weights=ws)
    tie = np.flatnonzero(cnt == cnt.max())
    if len(tie) > 1:                          # exact-float tie: replay the metric's dict order (first-seen max wins)
        seen = {}
        for b2, w2 in zip(bs.tolist(), ws.tolist()):
            seen[b2] = seen.get(b2, 0.0) + w2
        node_bin = max(seen.items(), key=lambda kv: kv[1])[0]
    else:
        node_bin = bmin + int(tie[0])
    node = float(np.exp((node_bin + 0.5) * BIN))
    return float(np.log(px[i] / node))


def _build(U, W):
    """The whole-history weekly book + stop fills for one profile window W. Boundaries at W + 5k."""
    key = (dq._load()["mtime"], U.get("kind"), U.get("floor"), int(W))
    if key in _BOOK:
        return _BOOK[key]
    A = _arrs(U); N = len(U["dates"])
    order = [rec["t"] for rec in U["stocks"]]
    held = {}; fills = {}
    i0 = int(W)
    while i0 <= N - 1:
        rows = []
        for tk in order:
            s = _score(A[tk], i0, int(W))
            if s is not None:
                rows.append((tk, s))
        k = int(len(rows) * BAND + 0.5)
        cohort = [tk for tk, _ in sorted(rows, key=lambda r: -r[1])[k:]]
        if cohort:
            n = len(cohort)
            sh = {}; stop = {}; pxbar = {}; prev = {}
            for tk in cohort:
                e = A[tk]["px"][i0]
                sh[tk] = (1.0 / n) / e; stop[tk] = STOP * e; pxbar[tk] = e; prev[tk] = e
            held[i0] = {tk: 1.0 / n for tk in cohort}
            cash = 0.0
            for j in range(i0 + 1, min(i0 + WEEK, N - 1) + 1):
                for tk in list(sh.keys()):
                    a = A[tk]; pj = a["px"][j]
                    if not np.isfinite(prev[tk]):
                        # engine pa = px[j-1] is null -> this day earns 0 whatever happens; a resume
                        # re-bases shares so value stays continuous (the jump is forfeited, engine-exact)
                        if np.isfinite(pj):
                            sh[tk] *= pxbar[tk] / pj; pxbar[tk] = pj
                    else:
                        o = a["o"][j]; l = a["l"][j]
                        F = None
                        if np.isfinite(o) and o <= stop[tk]:
                            F = float(o)
                        elif np.isfinite(l) and l <= stop[tk]:
                            F = stop[tk]
                        if F is not None:
                            fills.setdefault(j, {})[tk] = F
                            cash += sh[tk] * F
                            del sh[tk]; del pxbar[tk]; del prev[tk]
                            continue
                        if np.isfinite(pj):
                            pxbar[tk] = pj
                    prev[tk] = pj
                V = cash + sum(sh[tk] * pxbar[tk] for tk in sh)
                held[j] = {tk: sh[tk] * pxbar[tk] / V for tk in sh} if (V > 0 and sh) else E.CASH
        i0 += WEEK
    out = {"held": held, "fills": fills}
    _BOOK[key] = out
    return out


def prep_belowctl(cfg, U):
    bk = _build(U, cfg["W"])
    held, fills = bk["held"], bk["fills"]
    return E.Decide(lambda i: held.get(i, E.CASH), fills=fills)


E.register("belowctl", {"usesW": True, "label": "Below control weekly (bottom 5%, 5% stop)", "basket": True,
                        "fillClose": True, "reb": "weekly", "cadence": "re-formed weekly, untouched in between",
                        "prep": prep_belowctl, "warmup": lambda W: W})


# ---------------------------------------------------------------- selftest ------------------------------
def _selftest():
    """(1) score parity vs derivations._m_pocpct (the treemap's function) on sampled member-days;
    (2) engine equity == the independent weekly-mean chain (the audit's arithmetic) on the audit window;
    (3) no-lookahead: the book's prefix is unchanged when history is truncated;
    (4) ledger reconciliation + every stop leg's fill obeys the stop arithmetic."""
    U = E.universe()
    ds = dq._load(); N = len(ds["dates"])
    W = 21
    bk = _build(U, W)

    # (1) score parity against the treemap's own metric
    pool = {m["t"]: (m, mask) for m, mask in _dv._pool(ds, "sp500", 50e6, None)}
    A = _arrs(U)
    import random
    rng = random.Random(7)
    days = [W + WEEK * k for k in range((N - 1 - W) // WEEK + 1)]
    checked = 0
    for _ in range(300):
        tk = rng.choice(list(A.keys())); i = rng.choice(days)
        if tk not in pool:
            continue
        m, mask = pool[tk]
        want = _dv._m_pocpct(ds, m, mask, i, W)
        got = _score(A[tk], i, W)
        if want is None or got is None:
            assert want is None and got is None, f"validity split {tk}@{i}: metric {want} vs engine {got}"
        else:
            assert abs(want - got) < 1e-12, f"score mismatch {tk}@{i}: {want} vs {got}"
        checked += 1
    assert checked >= 200, f"only {checked} score checks landed"

    # (2) engine equity vs the independent weekly-mean chain (audit arithmetic) over the audit window
    a, b = 26, N - 1
    b = a + ((b - a) // WEEK) * WEEK
    cfg = {"strategy": "belowctl", "W": W, "a": a, "b": b, "momN": 20, "momVol": True,
           "exitStop": "", "exitTime": 0, "exitCool": 0, "ticker": "", "spec": "", "signalExec": "open"}
    bt = E.backtest(U, cfg)
    chain = 1.0
    for i0 in range(a, b, WEEK):
        h = bk["held"].get(i0)
        if not isinstance(h, dict):
            continue
        rets = []
        for tk in h:
            # one unit-entry walk with the build's own conventions: a fill ends the week at s x fill,
            # a survivor ends at s x last close, a gap re-bases shares (the engine forfeits the jump)
            arr = A[tk]; e = arr["px"][i0]
            s2 = 1.0 / e; pb2 = e; pv = e; r = None
            for j in range(i0 + 1, i0 + WEEK + 1):
                f = bk["fills"].get(j, {}).get(tk)
                if f is not None:
                    r = s2 * f - 1.0; break
                pj = arr["px"][j]
                if not np.isfinite(pv):
                    if np.isfinite(pj):
                        s2 *= pb2 / pj; pb2 = pj
                elif np.isfinite(pj):
                    pb2 = pj
                pv = pj
            rets.append(s2 * pb2 - 1.0 if r is None else r)
        chain *= 1.0 + (sum(rets) / len(rets) if rets else 0.0)
    eng = bt["eq"][b] / bt["eq"][a]
    assert abs(eng / chain - 1.0) < 1e-9, f"engine {eng} vs weekly-mean chain {chain}"

    # (3) no-lookahead: truncate history, prefix boundaries unchanged
    T = N - 260
    stocks_t = []
    for rec in U["stocks"]:
        r2 = dict(rec)
        for f in ("px", "o", "h", "l", "vol", "vw", "mfm"):
            r2[f] = rec[f][:T + 1]
        stocks_t.append(r2)
    U_t = dict(U, dates=U["dates"][:T + 1], stocks=stocks_t)
    saved = dict(_BOOK); _BOOK.clear()
    try:
        bk_t = _build(U_t, W)
        for i0 in range(W, T - WEEK, WEEK):
            assert bk["held"].get(i0) == bk_t["held"].get(i0), f"lookahead: boundary {i0} cohort changed by truncation"
    finally:
        _BOOK.clear(); _BOOK.update(saved)

    # (4) ledger reconciliation + stop-fill arithmetic on the legs
    out = E.run({"strategy": "belowctl", "W": W, "a": a, "b": b, "momN": 20, "momVol": True,
                 "exitStop": "", "exitTime": 0, "exitCool": 0, "ticker": "", "spec": "", "signalExec": "open"})
    assert abs(out["ledger"]["resid"]) < 1e-6, f"ledger resid {out['ledger']['resid']}"
    nstop = 0
    for L in out["bt"]["legs"]:
        f = bk["fills"].get(L["outIdx"], {}).get(L["ticker"])
        if f is not None and L["why"] != "open":
            assert abs(L["outPrice"] - f) < 1e-12, f"leg fill mismatch {L['ticker']}@{L['outIdx']}"
            # the stop is armed at the LATEST week boundary before the fill (a carried leg's inPrice
            # is an earlier week's entry — the leg persists while the name stays selected)
            j = L["outIdx"]; i0 = W + ((j - 1 - W) // WEEK) * WEEK
            e = A[L["ticker"]]["px"][i0]; o = A[L["ticker"]]["o"][j]
            assert (np.isfinite(o) and o <= STOP * e and abs(f - o) < 1e-12) or abs(f - STOP * e) < 1e-9, \
                f"stop arithmetic {L['ticker']}@{j}: fill {f}, boundary entry {e}, open {o}"
            nstop += 1
    assert nstop > 500, f"only {nstop} stop legs priced at fills"
    yrs = (b - a) / 252.0
    print(f"belowctl selftest OK: {checked} score parities, engine==chain to {abs(eng/chain-1.0):.1e}, "
          f"{nstop} stop legs verified, eq {eng:.3f}x ({(eng ** (1/yrs) - 1) * 100:.1f}%/yr), resid {out['ledger']['resid']:.1e}")


if __name__ == "__main__":
    _selftest()
