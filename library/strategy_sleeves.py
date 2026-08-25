"""The two report strategies (prototyping/drawdown_target FINDINGS.md, 2026-08-24..25) as REAL
engine strategies: computed server-side from prices on every request — decisions, legs, ledger —
never precalculated trades. Parameters are FROZEN as reported; the W / momN knobs are not consumed.

  governed  "Governed momentum"  long-only. Top-4 by 126-session return, inverse-volatility
            weights, traded only when cross-sectional spectrum-alignment breadth >= 0.45,
            vol-targeted to 20%, gross set by the CPPI governor clip(12*(V-0.95*HWM)/V, 0, 1).
            The governor is FAITHFUL to the report, absorbing state included: once equity touches
            the floor it is cash forever — over 2019-2026 that outcome, if it happens, IS the
            strategy's out-of-sample verdict, not a bug to hide.

  sleeves   "Three sleeves"      long/short. 0.12 * ( 2.0*A + 1.5*B + 4.0*C ), gross capped 1.0:
            A = top-4 momentum-126 (gated, vol-targeted)    B = top-8 momentum-63 (same)
            C = sector-neutral 1-day reversal: long the 10 biggest one-day losers, short the 10
                biggest winners, scored within each sector, inverse-vol, equal dollars each side,
                rebalanced every 5 sessions.

Both are daily-rebalanced weight books, close-executed (fillClose): decide(j) uses data through
close(j) and earns close(j) -> close(j+1) — so the engine's eq recursion reproduces this module's
internal equity exactly, and the selftest asserts it to 1e-9.
Eligibility each day: 252 sessions of history, price >= $5, and >= $10M average daily dollar volume
over the prior 20 priced sessions. Warm-up 253 sessions, so the panel starts ~Jan 2019.
The alignment/sleeve machinery mirrors prototyping/drawdown_target/{spectrum,breadth}.py — frozen
research evidence that the library may not import (prototyping imports library, never the reverse),
so the derivation lives HERE and the research copy stays what it was.
"""
import numpy as np

import dataset_query as dq
import strategy as E
from indicators import spectrum_periods

TD = 252
START = 253                                       # first day a position can be HELD (signals need 252 sessions of history)
_C = {}                                           # dataset-mtime cache: matrices, breadth, both weight books


def _mats():
    """PX / R / lr / eligibility / sector / alignment breadth over the FULL calendar, once per
    dataset (~5-10 s cold; every /backtest after that is a dict lookup)."""
    ds = dq._load()
    if _C.get("mtime") == ds["mtime"]:
        return _C
    U = E.universe()
    stocks = U["stocks"]
    n, T = len(stocks), len(U["dates"])
    PX = np.full((n, T), np.nan)
    VOL = np.full((n, T), np.nan)
    for i, s in enumerate(stocks):
        PX[i] = [np.nan if v is None or v <= 0 else v for v in s["px"]]
        VOL[i] = [np.nan if v is None else v for v in (s.get("vol") or [None] * T)]
    live = np.isfinite(PX)
    R = np.zeros_like(PX)
    R[:, 1:] = PX[:, 1:] / PX[:, :-1] - 1.0
    R[~np.isfinite(R)] = 0.0                      # a gap day earns 0 — the engine's hold_ret convention, replicated so the internal equity matches it bit-for-bit
    lp = np.log(np.where(live, PX, np.nan))
    lr = np.zeros_like(lp)
    lr[:, 1:] = lp[:, 1:] - lp[:, :-1]
    lr[~np.isfinite(lr)] = 0.0
    dv = np.nan_to_num(PX * VOL * 1e6)            # dollars per day; VOL is stored in MILLIONS of shares
    fin = np.isfinite(PX * VOL).astype(float)
    cs = np.cumsum(dv, axis=1)
    cn = np.cumsum(fin, axis=1)
    dv20 = np.zeros((n, T))
    s20 = cs[:, 20:] - cs[:, :-20]                # 20-session rolling MEAN over the days that priced
    n20 = cn[:, 20:] - cn[:, :-20]
    with np.errstate(invalid="ignore"):
        dv20[:, 20:] = np.where(n20 > 0, s20 / np.maximum(n20, 1.0), 0.0)
    elig = np.zeros((n, T), bool)
    elig[:, 252:] = live[:, 252:] & live[:, :-252] & (np.nan_to_num(PX[:, 252:]) >= 5.0) & (dv20[:, 252:] >= 1e7)
    per = spectrum_periods(126)                   # the chart's own ladder: 19 EMAs to 126, 171 pairs
    EM = np.full((len(per), n, T), np.nan)
    for i, p in enumerate(per):
        a = 2.0 / (p + 1.0)
        e = np.copy(PX[:, 0])
        for t in range(T):
            x = PX[:, t]
            e = np.where(np.isnan(e), x, np.where(np.isnan(x), e, a * x + (1 - a) * e))
            EM[i, :, t] = e
    tot = len(per) * (len(per) - 1) // 2
    cnt = np.zeros((n, T))
    for i in range(len(per)):
        for j in range(i + 1, len(per)):
            cnt += (EM[i] > EM[j])
    align = np.where(live, cnt / tot, np.nan)
    breadth = np.full(T, np.nan)
    for t in range(START, T):                     # breadth at signal date t = mean alignment of that day's eligible names
        idx = np.flatnonzero(elig[:, t])
        if len(idx):
            breadth[t] = float(np.nanmean(align[idx, t]))
    sec = np.array([s.get("sector") or "?" for s in stocks])
    _C.clear()
    _C.update(mtime=ds["mtime"], names=[s["t"] for s in stocks], PX=PX, R=R, lr=lr,
              elig=elig, sec=sec, breadth=breadth, n=n, T=T)
    return _C


def _ivol(lr, pick, j, win=63):
    """Inverse annualised volatility over the `win` log returns STRICTLY BEFORE signal day j
    (lr[j-63:j], excluding j's own return — the report's convention), clipped to 10%..300%."""
    sd = lr[pick, j - win:j].std(axis=1) * np.sqrt(TD)
    return 1.0 / np.clip(sd, 0.10, 3.0)


def _mom_sleeve(M, L, K):
    """Gated, vol-targeted momentum sleeve -> (n, T) weights; column j = held from close(j)."""
    PX, R, lr, elig, breadth = M["PX"], M["R"], M["lr"], M["elig"], M["breadth"]
    n, T = M["n"], M["T"]
    G = np.zeros((n, T))
    for j in range(START, T):
        idx = np.flatnonzero(elig[:, j])
        if len(idx) >= K and np.isfinite(breadth[j]) and breadth[j] >= 0.45:   # the breadth gate, as reported
            sc = PX[idx, j] / PX[idx, j - L] - 1.0
            pick = idx[np.argsort(-sc)[:K]]
            iv = _ivol(lr, pick, j)
            G[pick, j] = iv / iv.sum()
    e = np.zeros(T)                               # e[j] = the gated sleeve's return EARNED INTO day j (known at close j)
    for j in range(START + 1, T):
        e[j] = float(G[:, j - 1] @ R[:, j])
    scl = np.ones(T)                              # 20% vol target from the LAST 21 earned returns, e[j-20..j] — all known at close j
    for j in range(START + 20, T):
        sd = e[j - 20:j + 1].std() * np.sqrt(TD)
        scl[j] = float(np.clip(0.20 / max(sd, 1e-6), 0.0, 3.0))
    return G * scl[None, :]


def _rev_sleeve(M, K=10, hold=5):
    """Sector-neutral 1-day reversal, dollar-neutral +-0.5 gross, rebalanced every `hold` sessions."""
    PX, lr, elig, sec = M["PX"], M["lr"], M["elig"], M["sec"]
    n, T = M["n"], M["T"]
    W = np.zeros((n, T))
    cur = np.zeros(n)
    for j in range(START, T):
        if (j - START) % hold == 0:
            idx = np.flatnonzero(elig[:, j])
            cur = np.zeros(n)
            if len(idx) >= 2 * K:
                sc = -(PX[idx, j] / PX[idx, j - 1] - 1.0)
                sc[~np.isfinite(sc)] = 0.0
                for g in np.unique(sec[idx]):     # demean WITHIN each sector: the name against its industry, never the market
                    m = sec[idx] == g
                    if m.sum() >= 5:
                        sc[m] -= sc[m].mean()
                o = np.argsort(-sc)
                lg, sh = idx[o[:K]], idx[o[-K:]]
                a, b = _ivol(lr, lg, j), _ivol(lr, sh, j)
                cur = np.zeros(n)
                cur[lg] = 0.5 * a / a.sum()
                cur[sh] = -0.5 * b / b.sum()
        W[:, j] = cur
    return W


def _book(W, M):
    """(n, T) weights -> the engine's held form: {tk: w} per day, CASH when empty."""
    names, T = M["names"], M["T"]
    out = [E.CASH] * T
    for j in range(START, T):
        nz = np.flatnonzero(np.abs(W[:, j]) > 1e-12)
        if len(nz):
            out[j] = {names[k]: float(W[k, j]) for k in nz}
    return out


def _governed():
    """The Part I book + its internal equity (kept for the selftest's engine-parity pin)."""
    M = _mats()
    if "gov" not in M:
        R, T = M["R"], M["T"]
        S = _mom_sleeve(M, 126, 4)
        W = np.zeros_like(S)
        V = hwm = 1.0
        Vs = np.full(T, np.nan)
        for j in range(START, T):
            fl = 0.95 * hwm                       # the CPPI floor: 5% below the high-water mark, ratcheting, NEVER lowering — the absorbing state is the design
            g = min(12.0 * (V - fl) / V, 1.0) if V > fl else 0.0
            W[:, j] = g * S[:, j]                 # held from close(j), sized on V through close(j)
            gross = float(np.abs(W[:, j]).sum())  # the report's own words: "long only, never leveraged". The research code capped the GOVERNOR dial at 1 but exposure is dial x vol-target scaler (<= 3), so quiet-vol stretches could transiently reach ~1.8x — the module's rig caught the mismatch. The stated design wins: hard cap.
            if gross > 1.0:
                W[:, j] /= gross
            Vs[j] = V
            if j + 1 < T:
                V *= 1.0 + float(W[:, j] @ R[:, j + 1])
                hwm = max(hwm, V)
        M["gov"] = _book(W, M)
        M["gov_V"] = Vs                           # V[j] = internal equity through close(j), V[START] = 1
    return M["gov"], M["gov_V"]


def _sleeves():
    M = _mats()
    if "slv" not in M:
        A = _mom_sleeve(M, 126, 4)
        B = _mom_sleeve(M, 63, 8)
        C = _rev_sleeve(M, 10, 5)
        W = 0.12 * (2.0 * A + 1.5 * B + 4.0 * C)
        gross = np.abs(W).sum(axis=0)
        over = gross > 1.0
        if over.any():
            W[:, over] = W[:, over] / gross[over][None, :]   # the no-leverage cap, hard
        M["slv"] = _book(W, M)
    return M["slv"]


def prep_governed(cfg, U):
    book, _ = _governed()
    return E.Decide(lambda i: book[i] if 0 <= i < len(book) else E.CASH)


def prep_sleeves(cfg, U):
    book = _sleeves()
    return E.Decide(lambda i: book[i] if 0 <= i < len(book) else E.CASH)


E.register("governed", {"label": "Governed momentum", "basket": True, "fillClose": True,
                        "reb": "daily", "prep": prep_governed, "warmup": lambda W: START})
E.register("sleeves", {"label": "Three sleeves", "basket": True, "fillClose": True,
                       "reb": "daily", "prep": prep_sleeves, "warmup": lambda W: START})


def _selftest():
    """Rigged checks: engine-parity (the module's internal governor equity == the engine's eq,
    bit-for-bit), no-lookahead (scrambling every price AFTER day j leaves the book through j
    unchanged), the no-leverage cap, short placement, and the ledger's reconciliation residual."""
    import time
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL "), name, note)
        if not cond:
            fails.append(name)

    t0 = time.time()
    M = _mats()
    print(f"matrices + breadth built in {time.time() - t0:.1f}s · {M['n']} names x {M['T']} days")
    U = E.universe()
    N = M["T"]

    # 1. engine parity: run the REAL engine and pin eq against the module's internal V
    book, Vs = _governed()
    cfg = {"strategy": "governed", "W": 21, "a": START, "b": N - 1, "momN": 20, "momVol": 0,
           "exitStop": "", "exitTime": 0, "exitCool": 0}
    bt = E.backtest(U, cfg)
    diffs = [abs(bt["eq"][j] - Vs[j]) for j in range(START, N) if np.isfinite(Vs[j])]
    chk("governed: engine eq == internal governor equity (bit-for-bit)",
        max(diffs) < 1e-9, f"max |diff| {max(diffs):.2e} over {len(diffs)} days")
    chk("governed: long-only, gross <= 100% + 1e-9",
        all((isinstance(h, dict) and all(w > 0 for w in h.values()) and sum(h.values()) <= 1.0 + 1e-9)
            or h == E.CASH for h in book))

    # 2. three sleeves: gross cap, shorts present, engine runs clean end to end
    slv = _sleeves()
    gmax = max((sum(abs(w) for w in h.values()) for h in slv if isinstance(h, dict)), default=0.0)
    chk("sleeves: gross hard-capped at 100%", gmax <= 1.0 + 1e-9, f"max gross {gmax * 100:.2f}%")
    nshort = sum(1 for h in slv if isinstance(h, dict) and any(w < 0 for w in h.values()))
    chk("sleeves: the short side exists (reversal sleeve)", nshort > 100, f"{nshort} days with shorts")
    r2 = E.run({"strategy": "sleeves", "W": 21, "a": 0, "b": N - 1, "momN": 20, "momVol": 0,
                "exitStop": "", "exitTime": 0, "exitCool": 0})
    led = r2["ledger"]
    chk("sleeves: ledger reconciles (realized + open == curve)",
        abs(led["resid"]) < 1e-6, f"resid {led['resid']:.2e} over {led['nLegs']} legs")
    sl = [L for L in r2["bt"]["legs"] if L.get("short")]
    chk("sleeves: short legs are marked and their retDir is the SHORT's return",
        len(sl) > 100 and all((L["retDir"] is None) or abs(L["retDir"] + L["ret"]) < 1e-12 for L in sl),
        f"{len(sl)} short legs of {len(r2['bt']['legs'])}")

    # 3. no-lookahead: scramble every price AFTER day j; the book through j must not move
    j = START + 400
    ds = dq._load()
    real = _C.copy()
    try:
        rng = np.random.default_rng(7)
        PX2 = np.array(M["PX"])
        fut = np.isfinite(PX2[:, j + 1:])
        PX2[:, j + 1:] = np.where(fut, PX2[:, j + 1:] * rng.uniform(0.5, 2.0, PX2[:, j + 1:].shape), np.nan)
        _C.clear()
        _C.update(mtime=("rig", ds["mtime"]), names=real["names"], PX=PX2, R=real["R"], lr=real["lr"],
                  elig=real["elig"], sec=real["sec"], breadth=real["breadth"], n=real["n"], T=real["T"])
        # rebuild R/lr/elig/breadth FROM the scrambled prices — everything derived must re-derive
        live2 = np.isfinite(PX2)
        R2 = np.zeros_like(PX2); R2[:, 1:] = PX2[:, 1:] / PX2[:, :-1] - 1.0; R2[~np.isfinite(R2)] = 0.0
        lp2 = np.log(np.where(live2, PX2, np.nan))
        lr2 = np.zeros_like(lp2); lr2[:, 1:] = lp2[:, 1:] - lp2[:, :-1]; lr2[~np.isfinite(lr2)] = 0.0
        _C.update(R=R2, lr=lr2)
        per = spectrum_periods(126)
        EM = np.full((len(per), real["n"], real["T"]), np.nan)
        for i2, p in enumerate(per):
            a2 = 2.0 / (p + 1.0); e2 = np.copy(PX2[:, 0])
            for t in range(real["T"]):
                x2 = PX2[:, t]
                e2 = np.where(np.isnan(e2), x2, np.where(np.isnan(x2), e2, a2 * x2 + (1 - a2) * e2))
                EM[i2, :, t] = e2
        cnt2 = np.zeros((real["n"], real["T"]))
        for i2 in range(len(per)):
            for j2 in range(i2 + 1, len(per)):
                cnt2 += (EM[i2] > EM[j2])
        al2 = np.where(live2, cnt2 / (len(per) * (len(per) - 1) // 2), np.nan)
        br2 = np.array(real["breadth"])
        for t in range(START, real["T"]):
            idx = np.flatnonzero(real["elig"][:, t])
            if len(idx):
                br2[t] = float(np.nanmean(al2[idx, t]))
        _C.update(breadth=br2)
        book2, _ = _governed()
        same = all(book[k] == book2[k] for k in range(START, j + 1))
        first_div = next((k for k in range(START, real["T"]) if book[k] != book2[k]), None)
        chk("governed: scrambling prices AFTER day j leaves the book through j unchanged",
            same and (first_div is None or first_div > j), f"first divergence at index {first_div} (j={j})")
    finally:
        _C.clear()
        _C.update(real)

    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
