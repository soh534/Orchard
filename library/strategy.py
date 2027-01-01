"""THE STRATEGY PANE'S RESULT (L3): the browser names a strategy, its knobs and its window - two moments and a candle size - the server
returns the `bt` object (held / equity / legs / drawdowns, one entry per candle of the window) and the ledger reconstructed FROM the legs;
the panel and the chart draw it and compute nothing ([[server-computes-client-renders]]).

THE TRADES ARE THE ENGINE'S (2026-10-03, engine step 5): every fill the pane shows is the matcher's, from a strategy the engine ran - the
Signal test's strategy chip (the buy / sell rules: library/rule_strategy.py), its plain indicator held while above zero (library/signal_strategy.py), a saved
mix (library/mix.py). NO STRATEGY LIVES IN THE CODE (2026-12-17): every strategy is one a person makes, reads, changes and saves in the
rule editor; the registry holds only how a saved thing is run. The run reaches the data's end; the pane's window cuts it. THE ACCOUNTING IS
PER CANDLE (2026-10-13, step 4c: one rule at every size): a grid of candles of the window's size over its stretch (the world matrix over
the names the run traded and the benchmark). THE TRADES ARE THE BOOK'S (one source for every pane: library/trades.py,
the chart's boxes read the same): the engine's fills make the trades, the book's value at each close (every trade made with all it is worth,
one position at a time; a part given back leaves its cash beside what is held), what it holds there, the legs with their candles' moments,
the ledger (each part its own sale; realized + open = the equity's move, resid ~ 0), the drawdowns over the calendar's units counted back
from each candle, the stock itself or SPY beside it.

  universe(kind, floor), raw_rec(tk)   the S&P point-in-time slice and one name's full record over the dataset's days - read by the
                                       trees' timings, cold_rig and the dataset reader (nothing of the pane reads them)
  grid(names, res, a, b)               the candles of `res` over [a, b) for the names: {starts, ends, px, o} - the accounting's rows
  run(cfg)                             one request: the engine's fills -> bt, ledger, check
"""

import math
import threading
import time
from memo import Memo
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import answered
import asking
import candles as _c
import dataset_query as dq
import exchange_time as XT
import fileio
import collections
import hashlib
import json
import paths
import trades as T

CASH = "$CASH"
HORIZONS = [("1d", 1, "1D"), ("1mo", 1, "1M"), ("3mo", 3, "1M"), ("6mo", 6, "1M"), ("1y", 12, "1M"), ("2y", 24, "1M"), ("5y", 60, "1M"), ("the whole run", None, None)]   # the drawdown horizons: the calendar's units counted back from each candle
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- the universe matrix ---------------------------------------------
_UNI = Memo(3)                                    # (dataset mtime | a world as of a close, kind, floor) -> the universe: a few kept (2026-10-08: a selection's world as of its date beside the live one, never pushing it out) (memo.py: the request threads share it) - three: the S&P 500 (~270 MB), the world set (~720 MB) and a world as of a selection's date
_UNI_LOCK = threading.Lock()                     # ONE BUILD (2026-09-06, measured: two requests missing together each built the same universe, 11 s apiece, interleaved on one GIL)


def _rec_of(ds, m, mask):
    """One INSTR-shaped record from a dataset member: the dataset's one read (dq.series: real units, the security's splits
    applied), no value -> None, mask -> None, + mfm from h/l/c. mask None = the full-history record."""
    N = len(ds["dates"])
    rec = {k: m.get(k) for k in ("t", "name", "sector", "sector_src", "gics", "sic", "cik", "issuer_primary", "type", "kind", "shares", "class_shares", "eps", "first", "last")}
    rec["earn"] = m.get("earn") or []
    first = m["first"]
    for fld in ds["fields"]:
        a = dq.series(ds, m, fld).tolist()
        full = [None] * N
        for j, x in enumerate(a):
            if not math.isnan(x) and (mask is None or mask[j]):
                full[first + j] = x
        rec[fld] = full
    h, l, c = rec["h"], rec["l"], rec["px"]
    rec["mfm"] = [(((c[i] - l[i]) - (h[i] - c[i])) / (h[i] - l[i]) if (h[i] is not None and l[i] is not None and c[i] is not None and h[i] > l[i]) else None) for i in range(N)]
    return rec


def raw_rec(tk):
    """The RAW (unmasked, full-history) record of one ticker over the dataset's days; None if unknown."""
    ds = dq._load()
    m = _c._rec(ds, tk)
    return _rec_of(ds, m, None) if m is not None else None


def universe(kind="sp500", floor=dq.FLOOR):
    """The universe as records: {dates, stocks: [rec], INSTR: {t: rec}, spy: rec|None} where rec = {t, name,
    sector, gics, sic, shares, eps, earn, first, last, px, o, h, l, vol, vw, mfm} - full-calendar Python lists (None outside the mask).
    Cached per dataset mtime."""
    ds = dq._load()
    key = (ds["mtime"], kind, float(floor))
    u = _UNI.get(key)
    if u is not None:
        return u
    import derivations as _dv
    with _dv.named(_UNI_LOCK, "the universe's build"):   # a concurrent asker waits for the build in progress, then reads it
        u = _UNI.get(key)
        if u is not None:
            return u
        return _universe_build(ds, key, kind, floor)


def _universe_build(ds, key, kind, floor):
    rec_of = lambda m, mask: _rec_of(ds, m, mask)
    stocks = []
    for m in ds["recs"]:
        mask = dq.umask(ds, m, kind, floor)
        if mask.any():
            stocks.append(rec_of(m, mask))
    INSTR = {r["t"]: r for r in stocks}
    spy_m = ds["by_t"].get(dq.holder_of("SPY", ds))              # the benchmarks: the securities holding SPY and RSP today (an edge - the code names them); their slots below keep the role's name
    rsp_m = ds["by_t"].get(dq.holder_of("RSP", ds))
    spy = rec_of(spy_m, None) if spy_m is not None else None
    rsp = rec_of(rsp_m, None) if rsp_m is not None else None
    if spy is not None:
        INSTR["SPY"] = {"t": "SPY", "o": spy["o"], "px": spy["px"]}   # the browser's BENCH.SPY: open + close ONLY (no h/l — an ATR stop on SPY uses close-to-close ranges there, so here too)
    if rsp is not None:
        INSTR["RSP"] = rsp
    u = {"dates": ds["dates"], "stocks": stocks, "INSTR": INSTR, "spy": INSTR.get("SPY"), "kind": kind, "floor": float(floor)}
    return _UNI.put(key, u)


# ---------------------------------------------------------------- the grid: candles of the window's size -------------------------
def grid(names, res, a, b, lines=None):
    """THE ACCOUNTING'S ROWS: the candles of `res` over the moments [a, b) (nanoseconds) for `names` (ids; a name the dataset lacks is
    left out) - {starts, ends (nanoseconds per candle), px: {id: its closes}, o: {id: its opens}} from the world matrix over the named ids
    (each security's own cells), each an array as the world holds it, NaN where the candle has none."""
    import world as _world
    ids = [t for t in dict.fromkeys(names) if t]
    M = _world.matrix(dq._load(), "full", dq.FLOOR, res, int(a), int(b), _c.SESSION, ids=ids) if ids else None   # the engine's candles in the world as it stands (its door says what each moment may read)
    out = {"starts": np.asarray(M.starts, dtype=np.int64), "ends": np.asarray(M.ends, dtype=np.int64), "px": {}, "o": {}} if M is not None else chart_candles(res, a, b)   # no name asked: the calendar's candles
    if M is not None and M.m:
        C, O = M.vals("c", 0, M.m), M.vals("o", 0, M.m)
        for t in M.ids:
            out["px"][t] = np.asarray(C[M.row[t]], dtype=float); out["o"][t] = np.asarray(O[M.row[t]], dtype=float)
    named = set(names)
    for t, (st, op, cl) in (lines or {}).items():                     # A LIFELONG CLUSTER'S OWN CANDLES (2026-11-02): its open and close at the grid's candles that are its own - those the book read, not every one of the 869 (2026-11-05)
        if t not in named:
            continue
        k = np.searchsorted(st, out["starts"])
        hit = (k < len(st)) & (st[np.minimum(k, len(st) - 1)] == out["starts"]) if len(st) else np.zeros(len(out["starts"]), dtype=bool)
        at = np.minimum(k, len(st) - 1) if len(st) else k
        out["px"][t] = np.where(hit, np.asarray(cl, dtype=float)[at], np.nan) if len(st) else np.full(len(k), np.nan)
        out["o"][t] = np.where(hit, np.asarray(op, dtype=float)[at], np.nan) if len(st) else np.full(len(k), np.nan)
    return out


def book_res(cal, chart_res, owns):
    """THE CHART'S BOOK'S CANDLES (a strategy's result is one at any chart size; since 2026-11-07 the chart's trades alone - the
    Strategy pane's run is valued at its own closes). A strategy decides at its own candles - the
    engine's walk, the finest its rows read, the chart's when they name none (rule_strategy.decision_res) - and its book is worth
    something at every close the chart can see: the book is kept at the finer of its own candles and the chart's (a mix: the finest of
    all its sleeves' and the chart's), so a coarser chart never hides a decision close and a finer chart only sees the same book between
    them; every other size must be made of that one (exchange_time.nests), else the chart cannot show this book."""
    import candle_strategy as CS
    sizes = CS.finer_first(cal, set(owns) | {chart_res})
    for r in sizes[1:]:
        if not XT.nests(cal, sizes[0], r):
            raise ValueError("this strategy decides at %s candles and the chart shows %s candles: %s candles are not made of %s ones - chart a size the strategy's candles lie inside"
                             % (XT.words(sizes[0]), XT.words(chart_res), XT.words(r), XT.words(sizes[0])))
    return sizes[0]


def own_res(cal, owns):
    """THE STRATEGY'S OWN CANDLES: the finest size its rows decide at (a mix: any of its sleeves' rows); every other must be made of it."""
    import candle_strategy as CS
    sizes = CS.finer_first(cal, set(owns))
    for r in sizes[1:]:
        if not XT.nests(cal, sizes[0], r):
            raise ValueError("the sleeves decide at %s and %s candles: %s candles are not made of %s ones - sleeves whose candles lie inside each other"
                             % (XT.words(sizes[0]), XT.words(r), XT.words(r), XT.words(sizes[0])))
    return sizes[0]


def concat_grids(A, B):
    """Two grids over adjoining spans as one candle sequence (A's candles, then B's): the names the union, a name's prices NaN where a
    part lacks it."""
    nA, nB = len(A["starts"]), len(B["starts"])
    names = list(dict.fromkeys(list(A["px"]) + list(B["px"])))
    out = {"starts": np.concatenate([np.asarray(A["starts"], dtype=np.int64), np.asarray(B["starts"], dtype=np.int64)]),
           "ends": np.concatenate([np.asarray(A["ends"], dtype=np.int64), np.asarray(B["ends"], dtype=np.int64)]), "px": {}, "o": {}}
    for key in ("px", "o"):
        for t in names:
            out[key][t] = np.concatenate([_prices(A[key].get(t), nA), _prices(B[key].get(t), nB)])
    return out


def _prices(ser, n):
    """A name's prices on a grid as an array, NaN where none (a grid's arrays, or a rig's list with None), n of NaN for a name it lacks."""
    return np.full(n, np.nan) if ser is None else np.asarray([np.nan if x is None else x for x in ser] if isinstance(ser, list) else ser, dtype=float)


def close_at(G, name, k):
    """A name's close at the grid's candle k: a number, None where it has none."""
    ser = G["px"].get(name)
    x = None if ser is None else ser[k]
    return None if (x is None or x != x) else float(x)


def chart_candles(res, a, b):
    """The chart's candles over [a, b) as a grid with no name's prices: the calendar's slots."""
    s = XT.slots(XT.Calendar.xnys(), int(a), int(b), res, _c.SESSION)
    return {"starts": np.asarray([x for x, _y in s], dtype=np.int64), "ends": np.asarray([y for _x, y in s], dtype=np.int64), "px": {}, "o": {}}


def names_read(books, beside, g0):
    """WHAT A BOOK READS (2026-11-04: a kept universe book on a 6M pane at 4-hour candles, 161 s: 672 names asked, 104 ever
    traded, 48 held in the pane's span): over its history the securities it traded, inside the span (from g0) the ones it holds there
    (trades.held_from); `beside` (the benchmark, the chart's own stock) both. A trade reads its closes only while it stands, so a name
    outside these is None there and no number moves. -> (the history's names, the span's)."""
    return [tk for tk, f in books if len(f)] + list(beside), [tk for tk, f in books if T.held_from(f, g0)] + list(beside)


def grids(whole, inside, chart_res, own, res_b, g0, first, t1, lines=None):
    """The chart's candles over the pane's span (g0, the candle before the window's first, through t1) and THE BOOK'S CANDLES, one
    sequence (`whole`, `inside`: the names each part reads, names_read): its own size over the whole history before the span (from the data's first moment - the book's state at the span's start
    is every trade since the data began, sized at its own candles; trades need the whole history, 2026-10-09) and the finer of its own
    and the chart's inside the span (the valuation the pane can see: the chart's own grid itself when the sizes are the same, built
    once - at a 4-hour chart the 4-hour matrix over the history was fifteen minutes of minute data, twice). g0 is a chart candle's start,
    so a start at both sizes."""
    span = grid(inside, res_b, g0, t1, lines)
    G = span if res_b == chart_res else chart_candles(chart_res, g0, t1)   # A COARSER CHART READS NO NAME AT ITS SIZE (2026-11-04: 676 names counted again, 8 minutes, for the same run): the book is valued on its own candles, the record read at the chart's by their moments alone
    return G, concat_grids(grid(whole, own, first, g0, lines), span)


def window_on(Gb, s, e):
    """The book's candles inside the chart's window: from the one starting at the window's first candle's start to the last ended by its
    last candle's end (the chart's candles are made of the book's: both moments are candle edges of the book too)."""
    return int(np.searchsorted(Gb["starts"], s, side="left")), int(np.searchsorted(Gb["ends"], e, side="right")) - 1


def view(bt, Gb, G, led=None):
    """THE BOOK READ AT THE CHART'S CANDLES: the record kept on the book's candles (Gb) read at the chart's (G) by
    the one rule every sourced line is drawn by (candles.known_index: each chart candle carries what the book had completed by its end);
    a trade's candle is the chart candle its book candle completed in; the moments (a leg's, an event's) stay the book's own; a book candle that
    ended before the chart began is before the chart (-1, candles.known_before). The same candles over the same span: the identity.
    -> (bt at the chart's candles, the ledger with its candles mapped)."""
    bc = [{"t": int(s_), "tEnd": int(e)} for s_, e in zip(Gb["starts"], Gb["ends"])]
    cc = [{"t": int(s_), "tEnd": int(e)} for s_, e in zip(G["starts"], G["ends"])]
    K = _c.known_index(bc, cc)
    before = _c.known_before(bc, cc)                              # the book's candles that ended before the chart began: before the chart (-1), as a sourced line's marks are
    first, nxt = {}, before + 1
    for i, k in enumerate(K):
        while k is not None and nxt <= k:
            first[nxt] = i
            nxt += 1
    at = lambda k: k if k is None or k < 0 else (-1 if k <= before else first[k])
    per = lambda arr: [arr[k] if k is not None and k < len(arr) else None for k in K]
    out = dict(bt)
    for key in ("held", "eq", "benchEq"):
        if bt.get(key) is not None:
            out[key] = per(bt[key])
    for key in ("dd", "ddBench"):
        if bt.get(key):
            out[key] = {lbl: {kk: per(v) for kk, v in d.items()} for lbl, d in bt[key].items()}
    out["legs"] = [dict(L, inIdx=at(L["inIdx"]), outIdx=at(L["outIdx"]), **({"parts": [dict(q, outIdx=at(q["outIdx"])) for q in L["parts"]]} if "parts" in L else {}))
                   for L in bt["legs"]]
    if bt.get("sleeves"):
        out["sleeves"] = [dict(q, eq=per(q["eq"]), money=per(q["money"])) for q in bt["sleeves"]]
    if bt.get("benchStart") is not None:
        out["benchStart"] = at(bt["benchStart"])
    out["a"], out["b"] = at(bt["a"]), at(bt["b"])
    led_v = None if led is None else dict(led, ev=[dict(e, idx=at(e["idx"])) for e in led["ev"]])
    return out, led_v


def year_months(ends, eq, held, legs, a, b):
    """THE YEARS x MONTHS GRID (the return of every year and month): the book's value at each month's last candle over the window [a, b] of the book's own candles, so no chart's size moves it: {years: [{year, months: 12 x (share or None), total}], gainYr, fall, medianMonth, worstMonth, upShare, trades, heldMax, heldMean, atWork}. A candle belongs to the month its end falls in, as a label for a person; an unknown value is no month and no fall; the first month is from the window's first known value. Its trades are those the values reach: entered by candle b (a trade the list holds that was opened after the values' last close is none of them - THE TRADES OF A WINDOW ARE THE FILLS BY ITS END)."""
    last, start, t0, t1, peak, fall, n, work, hmax, hsum = {}, None, None, None, None, 0.0, 0, 0, 0, 0
    for i in range(a, b + 1):
        v = eq[i]
        if v is None or v != v:
            continue
        if start is None:
            start, t0 = v, int(ends[i])
        t1 = int(ends[i])
        last[XT.wall(t1 - 1)[:7]] = v
        peak = v if peak is None or v > peak else peak
        fall = min(fall, v / peak - 1.0) if peak else fall
        h = held[i]
        k = len(h) if isinstance(h, dict) else (1 if isinstance(h, str) and h != CASH else 0)
        n, work, hmax, hsum = n + 1, work + (1 if k else 0), max(hmax, k), hsum + k
    if start is None:
        return None
    years, rets, prev = {}, [], start
    for ym in sorted(last):
        r = last[ym] / prev - 1.0 if prev else None
        prev = last[ym]
        y = years.setdefault(int(ym[:4]), {"year": int(ym[:4]), "months": [None] * 12, "total": 1.0})
        y["months"][int(ym[5:7]) - 1] = r
        if r is not None:
            y["total"] *= 1.0 + r
            rets.append(r)
    for y in years.values():
        y["total"] -= 1.0
    span = (t1 - t0) / (365.25 * 86400 * 10 ** 9)
    final = eq[b] if eq[b] is not None and eq[b] == eq[b] else prev
    return {"years": [years[k] for k in sorted(years)], "gainYr": (final / start) ** (1.0 / span) - 1.0 if span > 0 and start > 0 and final > 0 else None, "fall": fall, "medianMonth": float(np.median(rets)) if rets else None,
            "worstMonth": min(rets) if rets else None, "upShare": sum(1 for r in rets if r > 0) / len(rets) if rets else None, "trades": sum(1 for L in legs if L["inIdx"] <= b), "heldMax": hmax, "heldMean": hsum / n if n else 0.0, "atWork": work / n if n else 0.0}


# ---------------------------------------------------------------- series helpers ----------------------
def drawdown_tracks(G, eq, a, b):
    """The running worst drawdown of `eq` at each candle a..b over each horizon - the calendar's unit counted back from the candle's end
    (exchange_time.back; a horizon not yet whole inside the window: no value) - {label: {val, pk, tr}} with the peak and trough as the
    candles' starts (epoch ms)."""
    cal = XT.Calendar.xnys()
    starts, ends = G["starts"], G["ends"]
    N = len(eq); out = {}
    for lbl, n, unit in HORIZONS:
        val = [None] * N; pk = [None] * N; tr = [None] * N
        run = 0.0; runPk = None; runTr = None
        if n is None:                                                 # THE WHOLE RUN (2026-11-03, R7: on an 8.8-year run the deepest fall was missing, the curve -52.8 %, the table's longest horizon -50.8 %; the report asks for the run's deepest): one pass, its running peak
            hi = -math.inf; hiIdx = a
            for t in range(a, b + 1):
                v = eq[t]
                if v is not None and v > hi:
                    hi = v; hiIdx = t
                dd = (1 - v / hi) if (v is not None and hi > 0) else 0.0
                if dd > run:
                    run = dd; runPk = hiIdx; runTr = t
                val[t] = run; pk[t] = None if runPk is None else int(starts[runPk]) // 1_000_000; tr[t] = None if runTr is None else int(starts[runTr]) // 1_000_000
            out[lbl] = {"val": val, "pk": pk, "tr": tr}
            continue
        backs = XT.backs(cal, np.asarray(starts[a:b + 1], dtype=np.int64), n, unit) if b >= a else []   # the horizon: n units before the candle begins, through the candle
        k0s = np.searchsorted(np.asarray(starts, dtype=np.int64), backs, side="left").tolist() if b >= a else []
        highs = collections.deque()                                   # the horizon's high as it moves, each candle in and out once: the candles still able to be its high, the earliest of the highest first
        for t in range(a, b + 1):
            back = int(backs[t - a])
            k0 = max(a, k0s[t - a])
            v = eq[t]
            if v is not None:
                while highs and eq[highs[-1]] < v:
                    highs.pop()
                highs.append(t)
            while highs and highs[0] < k0:
                highs.popleft()
            hi, hiIdx = (eq[highs[0]], highs[0]) if highs else (-math.inf, t)
            dd = (1 - eq[t] / hi) if (eq[t] is not None and hi > 0) else 0.0   # UNKNOWN IS NOT ZERO (2026-11-03: buy & hold -100.0% at every horizon: the candle under way has no benchmark value yet, and a null was read as a total loss): an unknown candle is no fall
            if back >= int(starts[a]):                            # the horizon lies whole inside the window
                if dd > run:
                    run = dd; runPk = hiIdx; runTr = t
                val[t] = run; pk[t] = None if runPk is None else int(starts[runPk]) // 1_000_000; tr[t] = None if runTr is None else int(starts[runTr]) // 1_000_000
        out[lbl] = {"val": val, "pk": pk, "tr": tr}
    return out


STRATEGIES = {
    "signal": {"label": "Signal test"},
    "mix": {"label": "a saved mix", "basket": True},                 # THE MIX (2026-10-24): several saved strategies with allocations - library/mix.py runs it; the page lists the saved mixes under this entry
}
for _k, _v in STRATEGIES.items():
    _v["key"] = _k

WRITTEN = ("rule", "board", "spec")              # what a person writes in the app and a strategy is made from: a rule, a board, a chip's line
COMPOSED = ("of", "inner")                       # a strategy made of other strategies (simulate.Each's names, a basket's member rule)


def strategies_in_code(also=()):
    """NO STRATEGY LIVES IN THE CODE (2026-12-17): every class that decides trades (simulate.Strategy) a run can reach from the doors a
    person's run comes through - the Strategy pane's and a chart's (served), a universe strategy's book (book_fills), a mix through them -
    walked by the code identity's own walk (kept._walk, follow), is made from what a person wrote (WRITTEN: a parameter of its constructor),
    of other strategies (COMPOSED), or is a base another such class stands on. -> the names of the classes that are none of these (empty:
    every strategy a run can reach is one a person made). `also`: more roots - a rig's planted door."""
    import importlib
    import inspect
    import kept as KP
    import simulate as S_
    _fns, names = KP._walk([served, book_fills] + list(also), True)
    found = {}
    for k in names:
        mod, _, q = k.partition(".")
        try:
            obj = importlib.import_module(mod)
            for part in q.split("."):
                obj = getattr(obj, part)
        except (ImportError, AttributeError):
            continue
        if inspect.isclass(obj) and issubclass(obj, S_.Strategy):
            found[k] = obj
    bases = {b for c in found.values() for b in c.__mro__[1:]}
    out = []
    for k, c in sorted(found.items()):
        if c in bases:
            continue
        made_of = set(inspect.signature(c).parameters)
        if not made_of & set(WRITTEN + COMPOSED):
            out.append(k)
    return out


def _lineage_universe(rule):
    """The lifelong clusters a rule trades: (the clustering, the averaging) - refused by name when it names none."""
    import group_line as _gl
    import lineage as _ln
    u = rule.get("universe") or {}
    if "lineages" not in u:
        raise ValueError("a rule trades the lifelong clusters of a clustering: its universe names none")
    return _ln.check(u["lineages"]), _gl.check_avg(u["avg"])


def _lineage_runs(rule, src, cal, res, end):
    """THE RULE ON EVERY LIFELONG CLUSTER (2026-11-02): each lineage an instrument (lineage.Instruments: its open and close - following its
    line - from its birth), its own book; a rank among them read per instrument. (books, halt)."""
    import derivations
    import lineage as _ln
    import rule_strategy as RS
    g, avg = _lineage_universe(rule)
    if res != g["res"]:
        raise ValueError("a lifelong cluster trades at its clustering's candles (%s): this rule decides at %s - write its rows at %s candles" % (XT.words(g["res"]), XT.words(res), XT.words(g["res"])))
    S_ = _ln.Instruments(src, g, avg, cal)
    books, halted = [], None
    reads = RS.Reads(rule, S_.keys, res)
    for k, key in enumerate(S_.keys):
        derivations.count(k, len(S_.keys))
        for r in RS.run_piece(key, rule, reads, S_, cal, res, end):
            books.append((key, r["result"].fills))
            if r["result"].halted and halted is None:
                halted = r["result"].halted
    return books, halted


def _lineage_lines(cfg):
    """The lifelong clusters' own candles a grid prices them by: {instrument: (starts, opens, closes)} - None for a rule that trades none."""
    spec = str(cfg.get("spec") or "")
    if cfg.get("strategy") != "signal" or not spec.startswith("rule:"):
        return None
    import indicators as I
    import lineage as _ln
    import rules as RL
    rule = RL.decode(I.split_costs(spec)[0])
    if "lineages" not in (rule.get("universe") or {}):
        return None
    g, avg = _lineage_universe(rule)
    X = _ln.lines(g, avg)
    return {_ln.KEY + lid: (X["starts"], X["Lo"][i], X["L"][i]) for i, lid in enumerate(X["ids"])}


def _signal_runs(cfg, src, cal, end):
    """The Signal test's books: [(ticker, fills)], one per matcher book the engine ran, and the run's halt (or None)."""
    import indicators as I
    import engine_chart as _ec
    import signal_strategy as SI
    tk, spec, col = cfg["ticker"], cfg["spec"], cfg.get("col") or cfg["spec"]
    if cfg.get("own"):
        raise ValueError("the engine trades a security's own prices - a signal read through an own-moves lens is not written for it yet")
    res = cfg["res"]                                                    # the chart's candle size
    if spec.startswith("rule:"):
        import rule_strategy as RS
        rule, ex = _ec.split_rule(spec, res)
        own = RS.decision_res(rule, res)                                # THE CANDLES THE ENGINE DECIDES AT (2026-10-24): the finest the rule's rows read, the chart's when they name none
        if rule.get("holding"):                                         # A HOLDING: each subject of its pool its own run over its members' books (library/holding.py)
            import holding as _hd
            return _hd.runs(rule, src, cal, end, own) + (own,)
        if rule.get("board"):                                           # A BOARD (2026-11-05): one run over its names, the heights of all of them in each decision
            import board as _bd
            return _bd.runs(rule, src, cal, end) + (own,)
        if rule.get("universe") and "lineages" in rule["universe"]:     # A RULE THAT TRADES THE LIFELONG CLUSTERS (2026-11-02): every lineage that ever lived an instrument, the rule on each from its birth
            return _lineage_runs(rule, src, cal, own, end) + (own,)   # at the rule's own candles (the finest its rows read): the chart's size is a view, never the book's
        if rule.get("universe"):                                        # A STRATEGY OVER ITS UNIVERSE (2026-10-20): the rule on every name of it over the run, each its own book
            import derivations
            import selection as SEL
            names = SEL.universe_names(rule["universe"])
            if not names:
                raise ValueError("the universe holds no name the world knows")
            n_c = XT.count(cal, int(dq._load()["matrix"]["starts"][0]), int(end), res, _c.SESSION)
            if len(names) * n_c > RUN_BUDGET:
                raise ValueError("this strategy over %d names at %s would decide %s times - more than this machine runs in a session; chart larger candles or a smaller universe" % (len(names), XT.words(res), "{:,}".format(len(names) * n_c)))
            books, halted = [], None
            reads = RS.Reads(rule, names, res)
            import timeline as TL
            for k, nm in enumerate(names):
                derivations.count(k, len(names))
                for r in RS.run_piece(nm, rule, reads, TL.Truncated(TL.StoreSource(), cal, end), cal, res, end):   # each name its own source: what it read is its own
                    books.append((nm, r["result"].fills))
                    if r["result"].halted and halted is None:
                        halted = r["result"].halted
            return books, halted, own
        runs = RS.run_piece(tk, rule, _one_reads(cfg), src, cal, res, end)  # ONE CHART'S RUN IS A PIECE LIKE A UNIVERSE'S (2026-11-04): a new slot or a memory miss costs a read and what is new, never the whole run again
    else:
        import execution as E
        import rule_strategy as RS
        kind = "at_close" if cfg.get("signalExec") == "close" else "next_open"
        side = cfg.get("side") or "long"
        r = RS.kept_piece(("hold-piece", spec, str(col), side, kind, str(tk), str(res)), lambda: SI.hold_run(tk, spec, col, side, cal, E.Execution(kind, kind), res), tk, _one_reads(cfg), src, end).result()
        return [(tk, r.fills)], r.halted, res                         # a signal hold decides at the chart's candles
    halted = next((r["result"].halted for r in runs if r["result"].halted), None)
    return [(tk, r["result"].fills) for r in runs], halted, own


RUN_BUDGET = 4_000_000                                           # decisions (a name at a candle) one run may take on this machine: the S&P set over the kept history at 1-day candles is ~1.1 million; a run past it is refused, saying so


RUNS_FILLS = 2_000_000                                           # the engine's runs kept in memory, by the fills they hold: about a gigabyte at most


def _run_fills(out):
    """A run's weight in the memory that keeps it: the fills its books hold (one for a run with none)."""
    return 1 + sum(len(fills) for _tk, fills in out[0])


_RUNS = Memo(budget=RUNS_FILLS, weigh=_run_fills)                # one engine run per strategy config (its window aside) and what it read (memo.py: the request threads share it). A RUN MEMO IS BOUNDED BY ITS RUNS' SIZE, NEVER THEIR COUNT: kept as 16, a pairs mix's 55 sleeves evicted their own runs at every ask and read them from disk again, 0.8 s an ask
_BOOKS = Memo(16)                                                # THE BOOK'S FILLS per strategy and data version (book_fills): read by every chart that draws the book's trades
_FLIGHT = {}                                                     # the books being made now: key -> an Event the other asks of it wait on (book_fills)
_FLIGHT_LOCK = threading.Lock()
_RUN_FLIGHT = {}                                                 # the runs over a universe being made now: key -> _Making (_shared_run)
RUN_LEFT_S = 30.0                                                # how long a run no ask is waiting on goes on: a new window's ask, a pane opened again
BOOK_FROM = None                                                 # THE BOOK IS THE ENGINE'S (2026-11-03): in a compute child of another family serve.py sets this to a callable (spec, chart_res) -> the book as the engine's child made it, so a chart's child never computes a book under its own lock


def reads_key(cfg):
    """THE CANDLE SIZES A RUN READS, as the key its kept run is found by (2026-10-24): a rule's are its rows' own, the chart's only where a
    row says 'as the chart' (rule_strategy.read_sizes) - so a rule whose rows all name their candles has one run for every chart size,
    as its fills are one; any other strategy walks at the chart's candles, so the chart's."""
    spec = str(cfg.get("spec") or "")
    if cfg.get("strategy") == "signal" and spec.startswith("rule:"):
        import indicators as I
        import rule_strategy as RS
        import rules as RL
        return "|".join(RS.read_sizes(RL.decode(I.split_costs(spec)[0]), cfg["res"]))
    return str(cfg["res"])


def _one_run(cfg):
    """A BOOK OVER ITS UNIVERSE IS ONE RUN (2026-11-03: a mix's sleeve at 85 of 672 names, making again a book the server keeps): at its own candles (the
    finest its rows read, the chart's when they name none) and through their reach, whatever chart, pane or mix asks: the chart's size, its name, its column and its
    side are nothing to it."""
    import engine_chart as _ec
    import rule_strategy as RS
    rule, _ex = _ec.split_rule(cfg["spec"], cfg["res"])
    return dict(cfg, res=RS.decision_res(rule, cfg["res"]), W=21, ticker="", col=cfg["spec"], signalExec="open", side="")


class _HeldRun(tuple):
    """A run as its memo keeps it - (books, halted, own) - holding the kept entries its making read and kept (kept.holding): the stage
    memo keeps them while this run is kept, and lets them go with it."""

    def __new__(cls, out, held):
        r = super().__new__(cls, out)
        r.held = held
        return r


class _Making:
    """A run being made: its own job (its count, and how it is stopped), who is waiting on it, and how it ended."""

    def __init__(self, job):
        self.job, self.askers, self.out, self.err = job, 0, None, None
        self.queued = False                                      # waiting for its turn among the makings on the machine (_turn)
        self.done = threading.Event()


# ---------------------------------------------------------------- the makings' one count on the machine ----------------------------
def recorded(was, measured):
    """THE MACHINE'S RECORD AFTER A MAKING (paths.MAKING: {peak: bytes, born: "measure" | "seed"}): a measure is never lowered by a later
    measure; a seed is never kept over one. -> the record to keep, or None when nothing was measured."""
    if not measured:
        return None
    if was is not None and was.get("born") == "measure":
        return {"peak": max(int(was["peak"]), int(measured)), "born": "measure"}
    return {"peak": int(measured), "born": "measure"}


def _record():
    """The machine's record of the largest peak private memory a process making a run has held, or None before any making measured and no seed."""
    try:
        return fileio.read_json(paths.MAKING)
    except FileNotFoundError:
        return None


def may_begin(making, free, peak, still):
    """THE MAKINGS THE MACHINE'S MEMORY HOLDS AT ONCE: as many as the free memory holds of one making's largest measured peak, never fewer
    than one. A making begins when none is in flight, or when the free memory, less what the makings in flight may still take on their way
    to that peak (`still`), holds one more; with no record (nothing measured, no seed) one at a time."""
    if making == 0:
        return True
    if peak is None:
        return False
    return int(free) - int(still) >= int(peak)


def _remove_turn(p):
    """A TURN'S FILE REMOVED, under the taking lock (_taking) by whoever holds it: the turn's own process at its end, or whoever counts and finds
    the lock of a turn file free. Windows refuses to remove a file another handle holds open (a sharing or lock violation): that file is a
    turn in flight, or one a reader has open this instant, and is left - never an error. Any other failure travels up."""
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    except PermissionError as e:
        if getattr(e, "winerror", None) not in (32, 33):
            raise


def _counted():
    """THE MAKINGS IN FLIGHT, counted by whoever holds the taking lock (_taking): {a turn's name: what its maker says - {"by": "pid@born", and
    while it counts "done", "total", "at"}} for every turn whose lock is held. A process that ended let its lock go with it (the system's own
    lock), so a turn whose process no longer lives is never counted: its file, found with its lock free, is removed here - a turn's file lives
    as long as its turn (_Turn.end removes it), and what a process that died left lasts until the next count."""
    out = {}
    for p in paths.MAKINGS.glob("*.turn"):
        if fileio.held(p):
            try:
                out[p.name] = json.loads(fileio.said(p) or "{}")
            except ValueError:
                out[p.name] = {}                                 # met mid-write: its maker, unread this once
        else:
            _remove_turn(p)
    return out


def makings():
    """THE MAKINGS IN FLIGHT ON THE MACHINE (paths.MAKINGS): the count (_counted) read under the taking lock, as a turn is taken under it."""
    paths.MAKINGS.mkdir(parents=True, exist_ok=True)
    with _taking():
        return _counted()


def making_procs():
    """The processes making a run on the machine now (procs' pids) - the pool keeps a member among them out of every other ask (serve.py)."""
    import procs
    return {p.pid for p in (procs.heard(w.get("by")) for w in makings().values()) if p is not None}


def _held_by(w):
    """What the process a turn names holds now (private memory, bytes); 0 before it has said who it is."""
    import procs
    p = procs.heard(w.get("by"))
    return procs.held([p]) if p is not None else 0


def _taking():
    return fileio.FileLock(paths.MAKINGS / "taking.lock")      # every turn is taken and every record kept under it: the count read and a turn taken as one


class _Turn:
    """A MAKING'S TURN, HELD: its lock in the machine's one count, saying who makes it and how far it is (a process waiting for the same run
    reads it); its end measures the making process's peak into the machine's record (recorded) and lets the turn go."""

    def __init__(self, lk, job):
        import procs
        self.lk, self.job, self.by = lk, job, procs.said(procs.me())
        self.lk.say(json.dumps({"by": self.by}))
        self.over = threading.Event()
        self.th = threading.Thread(target=self._say, name="a making's turn", daemon=True)
        self.th.start()

    def _say(self):
        import derivations as D
        import kept as KP
        while not self.over.wait(fileio.COUNT_EVERY):
            p = D._PROGRESS.get(self.job)
            self.lk.say(json.dumps(dict({"by": self.by}, **({"done": p[0], "total": p[1], "at": p[2]} if p else {}))))
            if _above_waits():
                D.cancel_job(self.job)                           # THE MACHINE'S WORK GIVES WAY: a process above this one waits in the count (for this run, or for memory this making holds) - the making stops at its next count, its names' stages crossed kept, and the one above makes on from them

    def end(self):
        import procs
        self.over.set()
        self.th.join()
        gone = False
        try:
            with _taking():
                try:
                    kept = recorded(_record(), procs.peak_private(procs.me()))
                    if kept is not None:
                        fileio.write_json(paths.MAKING, dict(kept, at=time.strftime("%Y-%m-%d %H:%M:%S")))
                finally:
                    self.lk.__exit__(None, None, None)           # the turn let go, and its file removed under the lock every turn is taken and counted under:
                    gone = True                                  # no process is between making a turn's file and locking it while it goes
                    _remove_turn(self.lk.path)
        finally:
            if not gone:
                self.lk.__exit__(None, None, None)               # the taking lock was not had: the turn is let go, its file left for the next count


def _above_waits():
    """A PROCESS STANDING ABOVE THIS ONE WAITS IN THE MAKINGS' COUNT (2026-12-16): its want held on the
    turn it waits for (kept.wanting) - for the same run, being made, or for a turn the machine's memory does not hold yet. While one does, a
    making below lets go at its next count (_Turn._say) and none below takes a turn (_turn): one rule for both reasons of a wait."""
    import kept as KP
    return KP.above(paths.kept_wants_in(paths.MAKINGS))          # the wants of the count's turns, where only wants live (paths.kept_want)


class _Want:
    """AN ASK'S WANT OF ITS RUN'S TURN, held from the moment it has to wait until its turn is taken or its run is found (_make_run), without
    a gap between two looks at the count: on the run's own turn file, so one process's two runs are two wants. Held only once the ask has to
    wait - a want held for an instant by an ask that never waits stops nobody."""

    def __init__(self, tp):
        self.tp, self.held = tp, None

    def hold(self):
        import kept as KP
        if self.held is None:
            self.held = KP.wanting(self.tp)
            self.held.__enter__()

    def end(self):
        if self.held is not None:
            held, self.held = self.held, None
            held.__exit__(None, None, None)


def _turn(path, m, want):
    """THE MAKING TAKES ITS TURN IN THE MACHINE'S ONE COUNT before it makes (_make_run: the run neither in memory nor kept): with the count
    and a turn taken as one (_taking), it begins when the machine's memory holds one more (may_begin) and no process above it waits in the
    count (_above_waits); else it waits, its want held (want: _Want), its askers told what it waits for. A turn is the run's own file's
    name: the same run being made by another process is waited for, its count said here, never made twice. -> the turn held (_Turn), or
    None when the other process's making has ended (its kept file is read again). Its job's cancel (no ask wants it) stops the wait."""
    import derivations as D
    import procs
    name = path.name + ".turn"
    tp = paths.MAKINGS / name
    paths.MAKINGS.mkdir(parents=True, exist_ok=True)
    while True:
        with _taking():
            now = _counted()
            above = _above_waits()
            if name not in now and not above:
                rec = _record()
                peak = int(rec["peak"]) if rec is not None else None
                still = 0 if peak is None else sum(max(0, peak - _held_by(w)) for w in now.values())
                if may_begin(len(now), procs.free_memory() if now else 0, peak, still):
                    lk = fileio.FileLock(tp, wait=None)          # free: no process holds it (makings), and every turn is taken under _taking
                    lk.__enter__()
                    m.queued = False
                    D._SAID.pop(m.job, None)
                    return _Turn(lk, m.job)
        want.hold()                                              # this ask has to wait: its want held until its turn is taken or its run found
        if name in now:
            m.queued = False
            D._SAID.pop(m.job, None)
            while fileio.held(tp):
                w = makings().get(name) or {}
                if "total" in w:
                    D.note(m.job, w["done"], w["total"], w.get("at"))
                D.check()
                time.sleep(0.5)
            return None
        m.queued = True
        D._SAID[m.job] = "waiting for an ask above it" if above and not now else "waiting for %d %s being made before it" % (len(now), "strategy" if len(now) == 1 else "strategies")
        D.check()
        time.sleep(0.5)


def _make_run(key, m, path, make):
    """The making's own thread, bound to the making's job: its ticks are its count, and only a cancel of that job stops it. Its line in the log
    says what it did (2026-11-13: an ask that waited 8.8 s on a making could not be told a run continued from one begun again): found on disk,
    or made - how many of its names continued from their kept stages, how many were made from their first candle - and its seconds."""
    import sys
    import derivations as D
    import kept as KP
    D.bind(m.job)
    t0 = time.perf_counter()
    n_ = KP.tally()
    to_keep = turn = None
    try:
        kept = _run_kept(path, key)
        want = _Want(paths.MAKINGS / (path.name + ".turn"))
        try:
            while kept is None and turn is None:                 # NOT FOUND: A MAKING, WHICH TAKES ITS TURN AMONG THE MAKINGS ON THE MACHINE (_turn) - or finds the run another process made meanwhile
                turn = _turn(path, m, want)
                kept = _run_kept(path, key)                      # read again with the turn in hand: a run another process kept before this turn began is found, never made twice
        finally:
            want.end()                                           # its turn taken or its run found: it waits no more
        if kept is not None:
            if turn is not None:
                turn.end()
                turn = None
            m.out = kept
        else:
            with KP.holding() as held:
                m.out = to_keep = _HeldRun(make(), held)
        _RUNS.put(key, m.out)
        said = "found on disk" if kept is not None else "made: %d names continued from their kept stages, %d made from their first candle, %d decisions stepped, %d kept files waiting for the writer at most; %d series read as built, %d built from their first candle; kept stages passed over: %s" % (n_["continued"], n_["made"], n_["decisions stepped"], n_["files waiting at most"], n_["series read"], n_["series built"], ", ".join("%s %d" % (w_, c_) for w_, c_ in sorted(n_["stages fell"].items())) or "none")
        sys.stderr.write("%s [run] %s %s in %.1f s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), path.stem, said, time.perf_counter() - t0))
    except BaseException as e:
        m.err = e
    finally:
        D._progdone(m.job)
        with _FLIGHT_LOCK:
            _RUN_FLIGHT.pop(key, None)
            if to_keep is not None:
                writing = _KEEPING[str(path)] = threading.Event()
        m.done.set()
    try:
        if to_keep is not None:                                 # KEPT ON DISK FOR EVERY PROCESS ONCE ITS ASKERS HAVE IT: no reply waits on the copy (a failure here is this thread's, in the log); a read here waits for it
            try:
                _run_keep(path, key, to_keep)
            finally:
                with _FLIGHT_LOCK:
                    if _KEEPING.get(str(path)) is writing:
                        _KEEPING.pop(str(path))
                writing.set()
    finally:
        if turn is not None:                                    # the turn let go once the run is kept: a process waiting for the same run reads it then
            turn.end()


def _run_left(m):
    """No ask has wanted this making for RUN_LEFT_S: it stops at its next count."""
    import derivations as D
    with _FLIGHT_LOCK:
        if m.askers == 0 and not m.done.is_set():
            D.cancel_job(m.job)


def _shared_run(key, path, make):
    """A RUN SHARED BY WHOEVER ASKS (2026-11-03: a drag of the window's handle cancelled the run and began it again, though the new window needs the same run):
    one thread per key makes it, under its own job; every ask waits on it and is told its count, and an ask's cancel stops that ask's wait alone - an input that moves on
    makes the ASK pointless, never the run the next ask reads. When no ask has wanted it for RUN_LEFT_S the making stops. Kept in memory and on disk, read whole by every process."""
    import derivations as D
    job = D.current()
    with _FLIGHT_LOCK:
        hit = _RUNS.get(key)
        if hit is not None:
            return hit
        m = _RUN_FLIGHT.get(key)
        if m is None:
            m = _RUN_FLIGHT[key] = _Making("run-" + hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:12])
            threading.Thread(target=asking.carried(_make_run), args=(key, m, path, make), daemon=True).start()
        m.askers += 1
    t_wait = t_last = time.perf_counter()
    queued = 0.0
    try:
        while not m.done.wait(0.25):
            t_now = time.perf_counter()
            if m.queued:
                queued += t_now - t_last
            t_last = t_now
            p = D._PROGRESS.get(m.job)
            D._prog(job, p[0] if p else 0, p[1] if p else 1)      # this ask's own job cancelled: it stops waiting, the making goes on
            said = D._SAID.get(m.job)
            if job:                                               # what the making waits on, said to whoever waits on it
                if said:
                    D._SAID[job] = said
                else:
                    D._SAID.pop(job, None)
    finally:
        D.waited(D.RUN_TURN, queued)                              # its turn among the makings on the machine
        D.waited(D.RUN_MADE, time.perf_counter() - t_wait - queued)   # A WAIT ON ANOTHER'S MAKING IS NAMED: in the ask's line, never its unexplained rest
        with _FLIGHT_LOCK:
            m.askers -= 1
            if m.askers == 0 and not m.done.is_set():
                threading.Timer(RUN_LEFT_S, _run_left, args=(m,)).start()
    if isinstance(m.err, D.JobCancelled):
        return _shared_run(key, path, make)                       # the making stopped as this ask arrived: not this ask's cancel, so it is made again for it
    if isinstance(m.err, asking.NotRead) and asking.allowed():
        return _shared_run(key, path, make)                       # begun by an ask that may not ask for what is not held: this one may, and it is made again for it
    if m.err is not None:
        raise m.err
    return m.out


KEPT_HOME = "universe_books"                                       # where the runs over a universe and their books are kept (2026-11-13, a format change is a new location: kept by what they read through the moment their data reaches)


def _run_path(kept_as, reads, code):
    """One file per strategy and the code that makes it: the newest run is all that is ever read (its key says what it was made from); another code's stands beside it, so two versions serving at once never touch each other's."""
    return paths.kept_dir(KEPT_HOME) / ("run_" + hashlib.sha1((kept_as + "|" + reads + "|" + code).encode()).hexdigest()[:16] + ".json")


def _rule_of(cfg):
    """The rule a book over a universe runs."""
    import engine_chart as _ec
    return _ec.split_rule(cfg["spec"], cfg["res"])[0]


RUN_READ = None                                                  # a rig's hand identity of what a run read


def run_read_id(rule, res, cut):
    """THE IDENTITY OF WHAT A RUN OVER A UNIVERSE READ THROUGH THE MOMENT cut (rule_strategy.Reads.whole): what its book is kept by, never the world's version."""
    if RUN_READ is not None:
        return RUN_READ(rule, res, cut)
    import rule_strategy as RS
    import selection as SEL
    if rule.get("holding"):
        import holding as _hd
        return _hd.reads(rule, res).whole(cut)
    u = rule.get("universe") or {}
    return RS.Reads(rule, [] if "lineages" in u else SEL.universe_names(u), res).whole(cut)


def own_size(cfg):
    """THE CANDLES A RUN DECIDES AT (2026-10-24; one definition for its cut and its window, 2026-11-07): a book over a universe, its rule's
    (rule_strategy.decision_res - the finest its rows read, the chart's when they name none); a run on one chart, the finest it reads; a mix,
    the finest of its sleeves' (mix.own_size)."""
    if cfg["strategy"] == "mix":
        import mix as _mix
        return _mix.own_size(cfg)
    if cfg["strategy"] == "signal" and not cfg.get("spec"):
        raise ValueError("the Signal test names a chip")
    if _shares_of(cfg) != "one":
        return _one_run(cfg)["res"]
    return _one_reads(cfg).sizes[0]


def _one_reads(cfg):
    """WHAT A RUN ON ONE CHART READS, as rule_strategy.Reads says it: a rule by its rows; a value held above zero, that line at the chart's candles."""
    import indicators as I
    import rule_strategy as RS
    spec, res = str(cfg.get("spec") or ""), cfg["res"]
    if spec.startswith("rule:"):
        return RS.Reads(_rule_of(cfg), [cfg["ticker"]], res)
    return RS.Reads({"buy": [{"while": [{"src": I.split_deriv(spec)[0]}]}], "sell": []}, [cfg["ticker"]], res)


def one_read_id(cfg, cut):
    """THE IDENTITY OF WHAT A RUN ON ONE CHART READ THROUGH THE MOMENT cut (Reads.whole): what its run is held by in memory, never the world's version: a rebuild that moved no cell it read keeps it."""
    if RUN_READ is not None:
        return RUN_READ(cfg, cfg["res"], cut)
    return _one_reads(cfg).whole(cut)


_KEEPING = {}                                                    # str(path) -> an Event: a run's disk copy being written after its askers have it (_make_run)


def _run_kept(path, key):
    """The run kept on disk under `path`, made from exactly `key`; None when there is none or it was made from something else. Read the one
    way (fileio, 2026-11-09): a read meeting another process's replace is tried again, never taken for no run; a file that cannot be read raises.
    A copy this process is writing is waited for, never missed."""
    ev = _KEEPING.get(str(path))
    if ev is not None:
        ev.wait()
    try:
        d = fileio.read_json(path)
    except FileNotFoundError:
        return None
    if d.get("key") != json.loads(json.dumps(key, default=str)):
        return None
    return [(tk, fills) for tk, fills in d["books"]], d["halted"], d["own"]


def _run_keep(path, key, out):
    body = {"key": json.loads(json.dumps(key, default=str)), "books": [[tk, list(fills)] for tk, fills in out[0]], "halted": out[1], "own": out[2]}   # a book's fills are matcher.Fills, a sequence: as a list, and nothing stringified on its way (a wrong type stops here, never comes back as text)
    fileio.write_json(path, body, default=lambda o: o.item())   # the one way: the replace tried again while another process reads the file


def _engine_run(cfg, cut):
    """The strategy run by the engine over all the data through the moment `cut` (reads_through: what asks it says how far) - the books,
    the halt and the candle size it decided at (the finest its rows read, the chart's when they name none; 2026-10-24): the engine reads no
    candle before it closes, so the run through that moment holds, up to any window end before it, exactly the fills of the run cut there."""
    return _keyed_run(cfg, cut)[1]


def _run_cfg(cfg):
    """The config a run is made from: a book over a universe is one run (_one_run), any other the config as asked."""
    return _one_run(cfg) if _shares_of(cfg) != "one" else cfg


def _run_reads(cfg):
    """WHAT A RUN READS (rule_strategy.Reads), from the config it is made from (_run_cfg): a book over a universe, its rule over the
    universe's names; a run on one chart, _one_reads - what the reply beside it reads is said against this (served)."""
    if _shares_of(cfg) != "one":
        import rule_strategy as RS
        import selection as SEL
        rule_ = _rule_of(cfg)
        if rule_.get("holding"):
            import holding as _hd
            return _hd.reads(rule_, cfg["res"])
        u = rule_.get("universe") or {}
        return RS.Reads(rule_, [] if "lineages" in u else SEL.universe_names(u), cfg["res"])
    return _one_reads(cfg)


def run_name(cfg):
    """WHICH RUN A CONFIG ASKS FOR, WHATEVER IT WILL READ: what its key says beside the identity of its read (_keyed_run) - a book over a
    universe by its rule and the sizes it reads, its slots the book's accounting, no part of what each name did, and nothing of the chart
    that asks; a run on one chart by its strategy, its subject and its candles."""
    if _shares_of(cfg) != "one":
        cfg = _run_cfg(cfg)
        kept_as = json.dumps({k_: v_ for k_, v_ in _rule_of(cfg).items() if k_ != "slots"}, sort_keys=True, default=str)
        return ("reads", reads_key(cfg)), kept_as, str(cfg.get("own"))
    return (("reads", reads_key(cfg)),) + tuple((k, str(cfg.get(k))) for k in ("strategy", "spec", "own", "ticker", "col", "signalExec", "side"))


def _keyed_run(cfg, cut):
    """THE RUN THROUGH `cut` AND THE KEY IT IS KEPT BY - what it read through that moment (Reads.whole), never the world's version: ->
    (key, (books, halted, own))."""
    import kept as KP
    import timeline as TL
    cal = XT.Calendar.xnys()
    cut = int(cut)
    uni = _shares_of(cfg) != "one"                                                          # A BOOK OVER A UNIVERSE IS ONE RUN (2026-11-03): the chart's ticker, column and side name nothing of it - the Strategy pane and every chart's chip read the same run
    name = run_name(cfg)
    cfg = _run_cfg(cfg)
    if uni:                                                                                # A RUN IS KEPT BY WHAT IT READ (2026-11-04): a rebuild of the world that moved no candle moves nothing; its slots are the book's accounting, no part of what each name did
        rule_ = _rule_of(cfg)
        key = (KP.run_code(), KP.KEPT_AS, run_read_id(rule_, cfg["res"], cut)) + name   # KEPT BY WHAT IT READ THROUGH THAT MOMENT (2026-11-13): a slot begun with nothing in it moves nothing, a candle it read moving moves it   # A KEPT RUN NAMES THE CODE THAT MADE IT (2026-11-05, proved red: a changed engine read 136 fills its own making has as 1,349, until the next candle moved the cut, and on the frozen world until the world moved)
    else:
        key = (one_read_id(cfg, cut),) + name
    answered.kept(key)                                                                     # THE RUN ANSWERS BY ITS KEY (answered.py): what it read is that key's, never the reader's own
    hit = _RUNS.get(key)
    if hit is not None:
        return key, hit

    def make():
        src = TL.Truncated(TL.StoreSource(), cal, cut)
        if cfg["strategy"] == "signal":
            return _signal_runs(cfg, src, cal, cut)
        raise ValueError("unknown strategy %r" % cfg["strategy"])
    if uni:
        return key, _shared_run(key, _run_path(name[1], reads_key(cfg), KP.run_code() + KP.KEPT_AS), make)
    with KP.holding() as held:
        out = _HeldRun(make(), held)
    return key, _RUNS.put(key, out)


def _book_path(key):
    return paths.kept_dir(KEPT_HOME) / ("book_" + hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:16] + ".json")


def _book_kept(path, key):
    """THE BOOK KEPT ON DISK (2026-11-03): under `path`, made from exactly `key` (the data version, the sizes read, the reach, the
    strategy) - read whole by every process of this machine (the engine's child after a restart, live and every proving instance alike);
    None when there is none or it was made from something else. Read the one way (fileio): a read meeting another process's replace is tried
    again, never taken for no book; a file that cannot be read raises."""
    try:
        d = fileio.read_json(path)
    except FileNotFoundError:
        return None
    if d.get("key") != json.loads(json.dumps(key, default=str)):
        return None
    d["instruments"] = set(d["instruments"])
    return d


def _book_keep(path, key, out):
    fileio.write_json(path, dict(out, key=key, instruments=sorted(out["instruments"])), default=str)   # the one way: the replace tried again while another process reads the file


def book_fills(spec, chart_res):
    """THE BOOK'S TRADES, AS THE FILLS THAT MADE THEM, PER INSTRUMENT (every trade that happened -
    a chart's boxes are the strategy's trades, never a signal it did not take). A strategy over a universe is ONE book: the rule
    run on every instrument of it (_engine_run) and the slot account over them all (account / trades.value_slots: a signal with no free slot
    not taken), through the data's end, at the strategy's own candles (rule_strategy.decision_res - the finest its rows read, the chart's
    when they name none - so a rule whose rows name their candles has one book for every chart size). -> {instruments: every name the rule
    ran on; fills: {instrument: the fills of the trades the book took on it}; notTaken: {instrument: how many of its signals found no free
    slot}; own: the book's candle size; slots; universe; halted}. Kept per strategy, data version and reach (made when it is asked for; the server's
    /book and the backup's drill read it; a chart draws no book: a strategy is the stack of the names it traded)."""
    import engine_chart as _ec
    import kept as KP
    import rule_strategy as RS
    cal = XT.Calendar.xnys()
    import indicators as I
    spec = I.resolve(spec)                                           # kept by what it reads: a rule naming a changed saved line is another book
    rule, _ex = _ec.split_rule(spec, chart_res)
    if not rule.get("universe"):
        raise ValueError("a book is a strategy over a universe: this strategy trades the chart alone")
    own = RS.decision_res(rule, chart_res)
    cfg = {"strategy": "signal", "ticker": "", "spec": spec, "col": spec, "signalExec": "open", "side": "", "res": own, "own": None}
    ds = dq._load()
    cut = reads_through(own, XT.now_ns())                           # the moment its data reaches, as every run's
    key = (KP.run_code(), KP.KEPT_AS, run_read_id(rule, own, cut), ("reads", reads_key(cfg)), spec)   # kept by what it read through that moment
    answered.kept(key)                                               # THE BOOK ANSWERS BY ITS KEY (answered.py)
    hit = _BOOKS.get(key)
    if hit is not None:
        return hit
    import derivations as D
    job = D.current()
    while True:                                                      # ONE BOOK AT A TIME PER KEY (2026-11-03: five asks of one book, each made anew in the engine's child): the first ask makes it, the others wait on it, then read it
        with _FLIGHT_LOCK:
            hit = _BOOKS.get(key)
            if hit is not None:
                return hit
            fl = _FLIGHT.get(key)
            if fl is None:
                fl = _FLIGHT[key] = threading.Event()
                break
        t_wait = time.perf_counter()
        try:
            while not fl.wait(0.25):
                D._prog(job, 0, 1)                                   # a waiting ask's own job cancelled: it stops waiting (the making goes on under the first ask's job)
        finally:
            D.waited(D.BOOK_ELSEWHERE, time.perf_counter() - t_wait)
    try:
        return _book_make(key, spec, chart_res, cfg, own, rule, ds, cut)
    finally:
        with _FLIGHT_LOCK:
            _FLIGHT.pop(key, None)
        fl.set()


def _book_make(key, spec, chart_res, cfg, own, rule, ds, cut):
    """The book under `key`, made: the hook's (a chart's child asks the engine's child), the copy kept on disk, or the engine run here - kept in memory and on disk."""
    if BOOK_FROM is not None:                                        # a chart's child: the engine's child makes it (never under this child's lock); the reply kept here by the same key
        got = BOOK_FROM(spec, chart_res)
        if got is not None:
            got["instruments"] = set(got["instruments"])
            return _BOOKS.put(key, got)
    path = _book_path(key)
    kept = _book_kept(path, key)
    if kept is not None:
        return _BOOKS.put(key, kept)
    books, halted, _own = _engine_run(cfg, cut)
    names = [tk for tk, _f in books]
    Gb = grid(names_read(books, [], cut)[0], own, int(ds["matrix"]["starts"][0]), cut, _lineage_lines(cfg))   # the book's candles: its own size over the whole history, the names it traded
    acct = account(Gb, books, len(Gb["starts"]) - 1, _shares_of(cfg))
    fills, not_taken = {}, {}
    for t_ in acct["trades"]:
        fills.setdefault(t_["key"], []).extend([t_["fill0"]] + [p["fill"] for p in t_["parts"]])
    for t_ in acct["notTaken"]:
        not_taken[t_["key"]] = not_taken.get(t_["key"], 0) + 1
    out = {"instruments": set(names), "fills": fills, "notTaken": not_taken, "own": own, "slots": acct.get("slots"), "universe": rule["universe"], "halted": halted, "board": bool(rule.get("board"))}
    _book_keep(path, key, out)
    return _BOOKS.put(key, out)


# ---------------------------------------------------------------- the book: its trades, its value, its ledger (library/trades.py) ----
def _ms(G, i):
    return int(G["starts"][i]) // 1_000_000


def _with_gain(leg):
    """A leg's gain, served (2026-10-03 - the page picked and scaled it): retDir = the price move signed by the side (a short gains
    when the price falls), pct = the same in percent; None when the move is unknown."""
    r = leg["ret"]
    leg["retDir"] = None if r is None else (-r if leg["short"] else r)
    leg["pct"] = None if r is None else leg["retDir"] * 100
    return leg


def _of_book(pnl, eq):
    """A sale's result in percent of the book it was made from (the equity that candle), served (2026-10-03 - the page divided it); None
    without a book."""
    return (100 * pnl / eq) if (eq is not None and eq > 0) else None


def account(G, books, b, shares="one"):
    """THE BOOK AS THE PANE COUNTS IT (library/trades.py, the one source of trades): the engine's books [(ticker, fills)] on the grid's
    candles through b -> {trades (trades.on_candles, each with its worth when it opened), value (the book's value at each close), held
    (what it holds there), closes (the prices it is marked at), skipped (the signals the book did not take)}. `shares`: "one" - one book,
    one position at a time (a rotation among names is one book); ("slots", N) - one book over a universe holding up to N names, 1/N of its
    value per position, a signal with no free slot not taken (trades.value_slots); "chosen" - one book holding every name at the share its order was decided at (trades.value_shares, the board)."""
    n = b + 1
    closes = T.closes_of({tk: G["px"].get(tk) for tk, _f in books}, n)   # each name's closes on the grid, read once as its Closes: the trades, the valuation and the window's results read them
    oc = T.on_candles(books, G["starts"][:n], G["ends"][:n], closes)
    if isinstance(shares, tuple) and shares[0] == "slots":
        val, held, taken, skipped = T.value_slots(oc["trades"], closes, n, shares[1])
        return {"trades": taken, "value": val, "held": held, "closes": closes, "skipped": len({t_.get("position", id(t_)) for t_ in skipped}), "notTaken": skipped, "slots": int(shares[1])}
    val, held = T.value_shares(oc["trades"], closes, n) if shares == "chosen" else T.value(oc["trades"], closes, n)
    return {"trades": oc["trades"], "value": val, "held": held, "closes": closes, "skipped": 0, "notTaken": []}


def _held_of(h):
    """What the book holds at a close as the page reads it: CASH; the ticker while it holds all a long trade bought; else {ticker: the
    stock's share of the value, signed} (a short; a long after a part was given back)."""
    if h is None:
        return CASH
    if "side" not in h:
        return h                                                      # many books, equal shares (2026-10-20): already {ticker: its share of the whole}
    if h["side"] > 0 and h["held"] == 1.0:
        return h["key"]
    return {h["key"]: h["w"]}


def _leg(G, t_, a):
    """A trade as the pane lists it: its candles and their moments (a trade entered before the grid its fill's), its entry, its closing
    price (its mark at the window's end while held), its gain (each part for its share), why it ended, whether it was entered by the
    window's start (carried), its parts when sold in parts."""
    held = t_["why"] == "open"                                     # A FILL KEEPS ITS OWN MOMENT (2026-11-07, two readers of one book - the pane's run at its own candles, a chart's at the chart's): a leg's moments are its fills', on any grid; an open leg ends where it is marked, the window's last candle - AT THE MOMENT ITS MARK IS KNOWN: the close of that candle, known at the candle's end (never its start: a mark shown before the entry it marks)
    leg = {"ticker": t_["key"], "inIdx": t_["a"], "inT": t_["t0"] // 1_000_000, "inPrice": t_["p0"], "outIdx": t_["end"],
           "outT": (int(G["ends"][t_["end"]]) // 1_000_000 if t_["p1"] is not None else t_["t0"] // 1_000_000) if held else t_["parts"][-1]["t"] // 1_000_000, "outPrice": t_["p1"],   # a held leg with no mark (opened after the values' last close) has no moment it is marked at: its entry's
           "ret": None if t_["gain"] is None else t_["gain"] * t_["side"], "why": t_["why"], "short": t_["side"] < 0}
    if t_["a"] <= a:
        leg["carried"] = True
    if len(t_["parts"]) > 1 or (t_["held"] > 0 and t_["parts"]):
        leg["parts"] = [{"outIdx": p["b"], "outT": p["t"] // 1_000_000, "price": p["p"], "share": p["share"], "why": p["why"]} for p in t_["parts"]]
    return _with_gain(leg)


def _shares_of(cfg):
    """How a run's books share the money: a board's by its heights ("chosen"), a fixed slot over a universe (a rule carrying one: ("slots", its N)), else one book."""
    spec = str(cfg.get("spec") or "")
    if cfg.get("strategy") == "signal" and spec.startswith("rule:"):
        import indicators as I
        import rules as RL
        rule = RL.decode(I.split_costs(spec)[0])
        if rule.get("board"):
            return "chosen"
        return ("slots", int(rule["slots"])) if (rule.get("universe") or rule.get("holding")) else "one"
    return "one"


def backtest(G, cfg, books, a, b, bench=None):
    """The accounting of the engine's books over the grid's candles: the values over a..b, the trades every fill on the grid (window_legs)
    -> (the browser's bt object (JSON-ready): held / eq / benchEq / PF / dd / ddBench / legs / basket / a / b, the book's account). The
    equity is the book's value relative to its value at a's close; every position is marked at the candle's close, a fill at its own price.
    `bench` the benchmark's id (the stock itself for a Signal test, SPY otherwise). The account runs through the grid's last candle: what
    it holds at a close is made of the fills by that close alone, so the values through b are those of an account cut at b."""
    strat = STRATEGIES[cfg["strategy"]]
    N = len(G["starts"])
    acct = account(G, books, N - 1, _shares_of(cfg))
    val = acct["value"]
    eq = [1.0] * N
    for i in range(a, b + 1):
        eq[i] = val[i] / val[a]
    for i in range(b + 1, N):
        eq[i] = eq[b]
    held = [_held_of(acct["held"][i]) for i in range(b + 1)] + [None] * (N - b - 1)
    for i in range(b + 1, N):
        held[i] = held[b]
    benchEq, a0 = held_outright(G, bench, a, b) if bench else ([None] * N, None)
    legs = window_legs(G, acct, a, b, _shares_of(cfg))
    bt = {"held": held, "eq": eq, "benchEq": benchEq, "PF": "px", "dd": drawdown_tracks(G, eq, a, b), "ddBench": drawdown_tracks(G, benchEq, a0, b) if a0 is not None else None,
          "legs": legs, "basket": bool(strat.get("basket")), "a": a, "b": b, "benchStart": a0}
    return bt, acct


def window_legs(G, acct, a, b, shares):
    """THE TRADES OF A WINDOW ARE THE FILLS BY ITS END (2026-12-15): every trade of the account held from candle a's close through the
    grid's last candle - the account is the engine's fills cut at the window's end (_reply's one cut), so the Strategy pane's list and a
    chart's boxes are one list - each as the pane and a chart list it (_leg). A trade still held at the end is marked where the VALUES end,
    candle b's close (a mark is a value: A RUN VALUES AT ITS OWN CLOSES); one opened after b has no mark yet. A book at chosen shares adds
    each row's number: what the trade added to the whole over the values' window, in points of the book's gain there
    (the ledger's own reckoning; nothing for a trade the values do not reach), and the share it held."""
    win = listed(acct, a)
    legs = [_leg(G, _marked_at(x["trade"], acct, b) if x["trade"]["held"] > 0 else x["trade"], a) for x in win]
    valued = int(G["ends"][b]) // 1_000_000                          # the values' last close: the reply's `valued` (the same candle b)
    for leg in legs:
        leg["after"] = _filled_after(leg, valued)                     # each row says whether a fill of it lies after the values' end: the head's count is of these (filled_after)
    if shares == "chosen":
        valued = {id(x["trade"]): x for x in T.in_window(acct["trades"], acct["closes"], acct["value"], a, b)}
        for leg, x in zip(legs, win):
            v = valued.get(id(x["trade"]))
            leg.update(share=x["trade"]["share"], added=100 * (sum(r_ for _p, r_ in v["parts"]) + (v["open"] or 0.0)) if v is not None else 0.0)
    return legs


def listed(acct, a):
    """THE TRADES A WINDOW LISTS, IN THE LIST'S ORDER: every trade of the account held from candle a's close through its last candle
    (trades.in_window) - the one list window_legs makes its rows of and the ledger finds each row in, by the row's own position."""
    return T.in_window(acct["trades"], acct["closes"], acct["value"], a, len(acct["value"]) - 1)


def holdings(G, held_k, holders, k):
    """THE HOLDINGS AT THE VALUES' LAST CLOSE, SERVED (2026-12-15: the page decided which legs were held by their candle indexes and counted
    a leg sold at the open of the last candle as held): each name the book holds at candle k's close - its weight the book's own word
    (`held_k`: CASH, a ticker held whole, or {name: signed weight}) - with its close there and its holders, each the trade that holds it at
    that close (trades.held_share) with its entry and the move from it to that close. `holders` [(the holder's name - a mix's sleeve - or
    None for the book itself, its account, the names its own value says it holds there)].
    Where an account's value and held_share say two things, or one account holds a name in two trades at once, or a held name has no
    holder, it is refused (raise): what is held at a close is said once. -> [{t, w, short, price, ret, holders: [{sleeve, inT, inPrice,
    ret, short}]}] the heaviest first, then by gain (a name with several holders has no one gain)."""
    weights = {} if (held_k is None or held_k == CASH) else ({held_k: 1.0} if isinstance(held_k, str) else dict(held_k))
    by = {}
    for name, acct, says in holders:
        mine = {}
        for t_ in acct["trades"]:
            if T.held_share(t_, k) > 0:
                if t_["key"] in mine:
                    raise ValueError("%s holds %s in two trades at once at %s" % (name or "the book", t_["key"], XT.wall(int(G["ends"][k]))))
                mine[t_["key"]] = t_
        if set(says) != set(mine):
            raise ValueError("what %s holds at %s: its value says %s, its trades %s" % (name or "the book", XT.wall(int(G["ends"][k])), sorted(says), sorted(mine)))
        for key, t_ in mine.items():
            by.setdefault(key, []).append((name, t_))
    rows = []
    for key, w in weights.items():
        if key not in by:
            raise ValueError("the book holds %s at %s and no trade of it does" % (key, XT.wall(int(G["ends"][k]))))
        px = close_at(G, key, k)
        each = [{"sleeve": nm, "inT": t_["t0"] // 1_000_000, "inPrice": t_["p0"], "short": t_["side"] < 0,
                 "ret": t_["side"] * (px / t_["p0"] - 1) if (px is not None and t_["p0"]) else None} for nm, t_ in by[key]]
        rows.append({"t": key, "w": float(w), "short": w < 0, "price": px, "ret": each[0]["ret"] if len(each) == 1 else None, "holders": each})
    rows.sort(key=lambda r: (-abs(r["w"]), -(r["ret"] if r["ret"] is not None else -9)))
    return rows


def _filled_after(L, valued):
    """A LISTED TRADE WITH A FILL AFTER THE VALUES' LAST CLOSE (2026-12-15), one definition: its entry, a part or its exit after `valued`
    (epoch ms) - a fill the list holds (every fill by the window's end) that the equity, the head's figures and the ledger's sums do not
    reach yet. A held trade's mark is no fill. Said on each row as it is made (window_legs: L["after"]); the head's count is of the rows."""
    return max([L["inT"]] + ([L["outT"]] if L["why"] != "open" else []) + [p["outT"] for p in L.get("parts", [])]) > int(valued)


def filled_after(legs):
    """THE LISTED TRADES THE VALUES DO NOT REACH: the count of rows that say they have a fill after the values' last close (their `after`,
    _filled_after) - served beside the two moments; the page says it where it says them, and marks the rows that make it."""
    return sum(1 for L in legs if L["after"])


def _marked_at(t_, acct, b):
    """A trade still held, marked at candle b's close (trades.mark) - its gain its parts given back and what it holds at that mark; a trade
    opened after b has no mark (p1 and gain None)."""
    if t_["a"] > b:
        return dict(t_, end=t_["a"], p1=None, gain=None)
    cl = T.closes_of({t_["key"]: acct["closes"].get(t_["key"])}, len(acct["value"]))[t_["key"]]
    p1 = T.mark(t_, cl, b)
    return dict(t_, end=b, p1=p1, gain=T.gain({"side": t_["side"], "entry": t_["p0"], "parts": [{"price": p["p"], "share": p["share"]} for p in t_["parts"]], "held": t_["held"]}, p1))


def by_moments(legs):
    """A CHART'S LEGS ARE THEIR MOMENTS: a leg as a chart draws it - its fills' moments and prices, never an index into the book's candles,
    which no chart holds."""
    return [{k: (v if k != "parts" else [{kk: vv for kk, vv in p.items() if kk != "outIdx"} for p in v]) for k, v in L.items() if k not in ("inIdx", "outIdx", "after")} for L in legs]   # nor whether a fill lies after the pane's values' end: a chart has no values' end, and draws every fill


def ledger(G, bt, acct):
    """Every buy and sell in time order - each part given back its own sale - and the result RECONSTRUCTED from them (trades.in_window): a
    sale's result in units of the book's value at the window's start; realized + open must equal eq[b] - eq[a] (resid ~ 0). Each trade's
    row is the list's own position of that trade (listed: the list runs through the window's end, the ledger through the values'), never
    a key two trades could share."""
    a, b, eq = bt["a"], bt["b"], bt["eq"]
    win = T.in_window(acct["trades"], acct["closes"], acct["value"], a, b)
    row = {id(x["trade"]): k for k, x in enumerate(listed(acct, a))}
    if len(row) != len(bt["legs"]):
        raise ValueError("the ledger's list holds %d trades and the pane's %d: one list read twice must be one" % (len(row), len(bt["legs"])))
    ev, pnl, realized, openPnl = [], [0.0] * len(bt["legs"]), 0.0, 0.0
    for x in win:
        t_, side = x["trade"], x["trade"]["side"]
        k = row[id(t_)]                                                # a trade the values reach is in the list (in_window over a..b inside a..its end): a miss raises
        L = bt["legs"][k]
        # WHAT A BUY COMMITTED: all the book was worth when it opened - its share of the portfolio (1, a short -1) and
        # the value that came to, in the ledger's own unit (a share of the starting stake, like `pnl`)
        ev.append({"idx": t_["a"], "kind": "buy", "tk": t_["key"], "at": L["inT"], "price": t_["p0"], "leg": k, "carried": bool(L.get("carried")),
                   "w": float(side), "cost": side * x["e0"], "short": side < 0})
        tot = 0.0
        for p, r in x["parts"]:
            ev.append({"idx": p["b"], "kind": "sell", "tk": t_["key"], "at": _ms(G, p["b"]), "price": p["p"], "leg": k, "share": p["share"],
                       "ret": side * (p["p"] / t_["p0"] - 1), "pnl": r, "book": _of_book(r, eq[p["b"]]), "candles": p["b"] - t_["a"], "short": side < 0})
            realized += r
            tot += r
        if x["open"] is not None:
            openPnl += x["open"]
            tot += x["open"]
        pnl[k] = tot
    ev.sort(key=lambda e: (-e["idx"], 0 if e["kind"] == "sell" else 1, e["tk"]))   # newest first; sells before buys in a candle; then ticker
    curve = eq[b] - eq[a]
    return {"ev": ev, "pnl": pnl, "realized": realized, "openPnl": openPnl, "curve": curve, "resid": realized + openPnl - curve, **ledger_counts([x["trade"] for x in win], b)}


def ledger_counts(trades, b):
    """A LEDGER'S COUNTS ARE OF THE TRADES ITS SUMS ARE MADE OF (2026-12-15: the mix's counted the list through the window's end while its
    sums end at the values' last close): `trades` those the values reach, open meaning held at candle b's close (trades.held_share) - a
    trade sold after it is open there, one opened after it is none of them. The book's ledger and the mix's both say their counts here.
    -> {nLegs, nOpen}."""
    return {"nLegs": len(trades), "nOpen": sum(1 for t_ in trades if T.held_share(t_, b) > 0)}


def count(bt, Gb, own):
    """The panel's count: the trades closed inside the window, and the ones that lasted a candle or less of the run's OWN candles, entry to end: a trade's own fact, by its moments, never the
    chart's size (2026-11-04: 1304 at 1D, 13 at 4h, for the same trades) and never the window's (2026-11-05: a board's month-long trades read 'one-candle' when a window opened just before their re-set)."""
    shut = [L for L in bt["legs"] if L["why"] != "open"]
    st = np.asarray([x for x, _y in XT.slots(XT.Calendar.xnys(), int(Gb["starts"][0]), int(Gb["ends"][-1]), own, _c.SESSION)], dtype=np.int64)
    at = lambda ms: int(np.searchsorted(st, int(ms) * 1_000_000, side="right")) - 1
    return {"has": False, "trades": len(shut), "oneDay": sum(1 for L in shut if at(L["outT"]) - at(L["inT"]) <= 1)}


def metadata():
    """The registry's static facts for the browser's panel: each entry's label and whether it is a mix of several books (basket) - the
    browser keeps NO strategy definitions of its own."""
    return {k: {"label": st.get("label"), "basket": bool(st.get("basket"))} for k, st in STRATEGIES.items()}


def run_end(cal, t1, own):
    """A RUN'S WINDOW ENDS AT ITS OWN LAST CLOSE: the end of the last candle of `own` (the size it decides at) ended
    by t1 - by the moment the market's data reaches, when t1 lies past it (candles.under_way: a candle whose end the data has not reached is
    under way) - never the chart's candles, never the candle under way."""
    e = XT.ended_by(cal, min(int(t1), int(_c.known_by(XT.now_ns())[0])), own)
    if e is None:
        raise ValueError("no candle of %s has ended by the window's end" % XT.words(own))
    return int(e[1])


def reads_through(own, t):
    """THE MOMENT A RUN READS THROUGH: the moment its data reaches (candles.run_reach) - a fill at the open of the candle under way is in it.
    One moment for every reader of a run (THE TRADES OF A WINDOW ARE THE FILLS BY ITS END, 2026-12-15): the Strategy pane's list and a
    chart's boxes read one run, so a fill one holds the other holds; what the pane VALUES ends at its own last close (normalize: valued)."""
    return _c.run_reach(own, _c.SESSION, t)


def run_start(cal, t0, own):
    """THE PANE'S WINDOW BEGINS AT ITS OWN CLOSE (2026-11-07, the mirror of run_end): the latest close of `own` at or before t0 - the last value
    known when the window begins; before any of them has ended, the first close after t0, the first value there is."""
    e = XT.ended_by(cal, int(t0), own)
    if e is not None:
        return int(e[1])
    s = XT.span(cal, int(t0), own) or XT.begun_from(cal, int(t0), own)
    if s is None:
        raise ValueError("no candle of %s closes in the window" % XT.words(own))
    return int(s[1])


def normalize(cfg):
    """The window as the pane asks it: t0 / t1 (nanoseconds) at the size `res`, never before the data's first moment; swapped if inverted."""
    cal = XT.Calendar.xnys()
    first = int(dq._load()["matrix"]["starts"][0])
    t0 = max(int(cfg["t0"]) if cfg.get("t0") is not None else first, first)
    t1 = int(cfg["t1"]) if cfg.get("t1") is not None else XT.reach(cal, XT.now_ns(), cfg["res"])
    if t0 > t1:
        t0, t1 = t1, t0
    import indicators as I
    named = {k: f(cfg[k]) for k, f in (("spec", I.resolve), ("col", I._named)) if k in cfg}
    if cfg.get("view", "pane") not in ("pane", "chart"):
        raise ValueError("a run is the Strategy pane's (view=pane) or a chart's trades (view=chart), not %r" % cfg.get("view"))
    if cfg.get("view") == "chart":                                # THE CHART'S TRADES (on 1-minute candles the boxes may keep updating): through the data as it stands, the book at the chart's closes (book_res) - its boxes as they were, its values (each box's mark) at the chart's closes through the window's end
        return dict(cfg, t0=t0, t1=t1, valued=t1, view="chart", **named)
    own = own_size(dict(cfg, **named))                         # A RUN VALUES AT ITS OWN CLOSES (2026-11-07: the Strategy pane's equity moved more often than its run decides): its values end at the close of the last candle it decides at ended by the window's end (by now, at the live edge) - never the chart's candles, never the candle under way
    t0, valued = run_start(cal, t0, own), run_end(cal, t1, own)   # ...and start at the close of the last of them ended by its start, the mirror of its end (2026-11-07): the pane measures from the last value known when the window begins
    if t0 > valued:
        raise ValueError("the window ends before the first close of the %s candles it decides at" % XT.words(own))   # A RUN IS KEPT BY WHAT IT READS (2026-11-04): a saved line's name expanded here, where every key of a run is made from (a column is a line's or a rule's: the rule's own is the spec's)
    return dict(cfg, t0=t0, t1=t1, valued=valued, view="pane", **named)   # THE TRADES OF A WINDOW ARE THE FILLS BY ITS END (2026-12-15): t1 the window's end, the one cut every reader's trades are made through (_reply); valued where its values end


def _slice(bt, a, b):
    """The bt object over the window's candles alone: every per-candle array cut to a..b, every index relative to a."""
    cut = lambda arr: arr[a:b + 1]
    out = dict(bt)
    out["held"] = cut(bt["held"]); out["eq"] = cut(bt["eq"]); out["benchEq"] = cut(bt["benchEq"])
    out["dd"] = {k: {kk: cut(v) for kk, v in d.items()} for k, d in bt["dd"].items()}
    out["ddBench"] = None if bt["ddBench"] is None else {k: {kk: cut(v) for kk, v in d.items()} for k, d in bt["ddBench"].items()}
    out["legs"] = [dict(L, inIdx=L["inIdx"] - a, outIdx=L["outIdx"] - a, **({"parts": [dict(p, outIdx=p["outIdx"] - a) for p in L["parts"]]} if "parts" in L else {}))
                   for L in bt["legs"]]
    out["benchStart"] = None if bt["benchStart"] is None else bt["benchStart"] - a
    out["a"], out["b"] = 0, b - a
    return out


def run(cfg):
    """One request's reply, made (served)."""
    return served(cfg)[1]()


def beside_read(reads, names, sizes, through):
    """WHAT A REPLY READS BESIDE ITS RUNS: the securities it prices (`names`) at the candle sizes its grids read (`sizes`), through the
    window's end - each one a run read itself at that size (`reads`: the runs' rule_strategy.Reads, their names and every security a row
    names, at the sizes their rows read) left out - by the identity a run is kept by (rule_strategy.Reads.whole). An instrument that is no
    security (a lifelong cluster) is its run's to say (a run over the clusters is kept by the world's version)."""
    import rule_strategy as RS
    by_t = dq._load()["by_t"]
    ids = sorted({n for n in names if n in by_t})
    out = []
    for size in sorted(sizes, key=str):
        left = [n for n in ids if not any(size in R_.sizes and (n in R_.names or n in R_.others) for R_ in reads)]
        if left:
            out.append((str(size), RS.Reads({"buy": [], "sell": []}, left, size).whole(int(through))))
    return tuple(out)


def asked(q):
    """A /backtest ASK AS THE RUN READS IT: its parsed query ({name: [values]}) -> the config served() is made from. The one reading of the
    ask, the server's route's: two asks of one run reach it by one key."""
    g1 = lambda k, d=None: (q.get(k) or [d])[0]
    t0, t1 = XT.window_asked(q)                                     # THE PANE'S WINDOW IS TWO MOMENTS (step 4c): t0= / t1= epoch ms, at the candle size res=
    if not g1("res"):
        raise ValueError("the strategy pane runs at a candle size: res=<size>")
    cfg = {"strategy": g1("strategy", "none"), "t0": t0, "t1": t1,
           "ticker": g1("ticker", "") or "", "spec": g1("spec", ""), "col": g1("col", ""), "signalExec": g1("exec", "open"), "side": g1("side", ""),
           "res": g1("res"),                                         # the chart's candle size
           "own": g1("own") or None, "name": g1("name", "") or "",  # name: a saved mix's (strategy=mix, 2026-10-24)
           "benchmark": g1("benchmark") or None,                     # THE BENCHMARK: a security by its id, named when a line is wanted (bench_of)
           "view": g1("view", "pane")}                               # the Strategy pane's run, or a chart's trades (view=chart, 2026-11-07)
    if cfg["strategy"] not in STRATEGIES:
        raise RuntimeError("unknown strategy " + cfg["strategy"])
    return cfg


def served(cfg):
    """THE REPLY AND THE KEY IT IS KEPT BY (A KEPT DERIVATION IS KEYED BY WHAT IT READ): one request - the strategy run by the engine
    through the moment its asker reads (reads_through: the Strategy pane's last own close, a chart's trades' reach), its record accounted
    over the window's candles (bt), the ledger and the count; the reply's arrays are the window's candles (bt.starts: their starts, epoch
    ms). A reply is a derivation of its run: kept by the ask as normalized (the window, the view, the strategy), the run's own key, and what
    it reads beside the run (beside_read) - never the world file's version or a clamped end, so a reply stands exactly while what it read
    stands. -> (key, make): make() builds the reply. A mix (several saved strategies with allocations, 2026-10-24) is library/mix.py's,
    the same shape."""
    import engine_chart as _ec
    with _ec.decoding():                                            # each rule read once for the ask, whatever reads it again
        return _served(cfg)


def _run_asked(cfg):
    """A normalized ask of one strategy as the config its run is made from, refused in words where no run can be."""
    ds = dq._load()
    if cfg["strategy"] == "signal":
        if not cfg.get("spec"):
            raise ValueError("the Signal test names a chip")
        if _shares_of(cfg) != "one":
            cfg["ticker"] = ""                                         # A BOOK OVER ITS OWN UNIVERSE IS TESTED AS ITSELF (2026-11-03): the chart's name is not its subject, its benchmark the chosen one
        elif not cfg.get("ticker"):
            raise ValueError("the Signal test of an indicator trades one stock: pin one")
        elif cfg["ticker"].startswith("\u2300"):
            raise ValueError("the Signal test of an indicator trades one stock, and %s is a group's line" % cfg["ticker"].lstrip("\u2300"))
        elif cfg["ticker"] not in ds["by_t"]:
            raise dq.NoSuchSecurity(cfg["ticker"])
    return cfg


def run_reached(cfg, now):
    """THE RUN OF A CONFIG AS A REPLY READS IT: through the moment its data reaches by `now` (reads_through) -> (key, (books, halted, own))."""
    return _keyed_run(cfg, reads_through(own_size(cfg), now))


def _served(cfg):
    cfg = normalize(cfg)
    if cfg["strategy"] == "mix":
        import mix as _mix
        return _mix.served(cfg)
    strat = STRATEGIES[cfg["strategy"]]
    cal = XT.Calendar.xnys()
    ds = dq._load()
    cfg = _run_asked(cfg)
    rkey, (books, halted, own) = run_reached(cfg, XT.now_ns())
    bench_id = bench_of(cfg, ds)
    bench = cfg["ticker"] if cfg["strategy"] == "signal" and cfg["ticker"] else bench_id
    beside = ([cfg["ticker"]] if cfg.get("ticker") else []) + ([bench] if bench else [])
    g0 = XT.back(cal, cfg["t0"], 2, cfg["res"] if cfg["view"] == "chart" else own)   # the candle before the window's first: the position held there is priced from it - the pane's at its own candles, so no candle of its own is cut where the history meets the span
    res_b = book_res(cal, cfg["res"], [own]) if cfg["view"] == "chart" else own   # THE BOOK'S CANDLES: the Strategy pane's its own (valued at its own closes, read at the chart's candles by view - flat between them); a chart's trades the finer of its own and the chart's (2026-10-24), its boxes following the chart's candles
    whole, inside = names_read(books, beside, g0)
    key = ("reply", json.dumps(cfg, sort_keys=True, default=str), rkey,
           beside_read([_run_reads(_run_cfg(cfg))], set(whole) | set(inside) | set(beside), {res_b} if cfg["view"] == "pane" else {cfg["res"], res_b}, cfg["t1"]))
    return key, lambda: _reply(cfg, strat, cal, ds, books, halted, own, bench, g0, res_b, whole, inside)


def _reply(cfg, strat, cal, ds, books, halted, own, bench, g0, res_b, whole, inside):
    """The reply served() keeps, made from its run (served)."""
    G, Gb = grids(whole, inside, cfg["res"], own, res_b, g0, int(ds["matrix"]["starts"][0]), cfg["t1"], _lineage_lines(cfg))   # the chart's candles (the view, the pane's span) and the book's (its own over the history, the finer inside the span)
    if cfg["view"] == "pane":
        G = Gb                                                      # THE PANE'S RUN LIVES IN ITS OWN CANDLES: its record at its own closes, read at no chart's - a chart's candles never complete its last
    starts, ends = G["starts"], G["ends"]
    if not len(starts):
        raise ValueError("no candles of %s in the window" % XT.words(cfg["res"]))
    a = int(np.searchsorted(starts, cfg["t0"], side="left")) if cfg["view"] == "chart" else int(np.searchsorted(ends, cfg["t0"], side="left"))   # the pane: from its own candle closing at t0
    b = int(np.searchsorted(ends, cfg["valued"], side="right")) - 1   # the values' last candle: the window's end for a chart, the pane's own last close by it (normalize)
    if b < a:
        raise ValueError("the window holds no whole candle of %s" % XT.words(cfg["res"]))
    if cfg["view"] == "chart":
        ab, bb = window_on(Gb, int(starts[a]), int(ends[b]))
    else:                                                           # THE PANE'S WINDOW, FROM ITS OWN CLOSE TO ITS OWN CLOSE (2026-11-07): the book's candle ending at t0, the last ending by the window's end
        ab, bb = int(np.searchsorted(Gb["ends"], cfg["t0"], side="left")), int(np.searchsorted(Gb["ends"], cfg["valued"], side="right")) - 1
    cut = int(cfg["t1"])                                            # THE ONE CUT (THE TRADES OF A WINDOW ARE THE FILLS BY ITS END, 2026-12-15): every reader's trades are the fills by the window's end - the pane's list, its ledger, a chart's boxes - and the book's grid runs through it (grids)
    books = [(tk, [f for f in fills if f["t_end"] <= cut]) for tk, fills in books]
    lifelong = _lineage_lines(cfg) is not None
    if cfg["view"] == "chart":                                     # A CHART'S RUN CARRIES WHAT A CHART DRAWS: its trades by their moments and what names them - the record per candle is the pane's
        legs = by_moments(window_legs(Gb, account(Gb, books, len(Gb["starts"]) - 1, _shares_of(cfg)), ab, bb, _shares_of(cfg)))
        out = {"bt": {"legs": legs}, "res": cfg["res"], "t0": cfg["t0"] // 1_000_000, "t1": cfg["t1"] // 1_000_000,
               "names": run_names(legs, instrument_words(cfg, books) if lifelong else None, [bench] if bench else ())}
        if lifelong:
            out["clustering"] = _lineage_clustering(cfg, legs)       # a lifelong cluster's chart is named by its clustering: the fact is in every reply of the run
        return out
    notes = ["the engine stopped at %s: %s" % (XT.wall(halted["at"]), halted["why"])] if (halted and halted["at"] <= cut) else []
    bt, acct = backtest(Gb, cfg, books, ab, bb, bench=bench)
    if acct.get("skipped"):
        notes.append("%d signals not taken: no free slot (the book holds up to %d names, 1/%d each)" % (acct["skipped"], acct["slots"], acct["slots"]))
    ended = sum(1 for L_ in bt["legs"] if L_["why"] == T.words("ended"))
    if ended:
        notes.append("%d trades ended where what they held stopped trading: cash at its last close" % ended)
    bt["notes"] = notes
    bt["months"] = year_months(Gb["ends"], bt["eq"], bt["held"], bt["legs"], ab, bb)
    hb = bt["held"][bb]
    bt["holdings"] = holdings(Gb, hb, [(None, acct, [] if (hb is None or hb == CASH) else [hb] if isinstance(hb, str) else list(hb))], bb)   # WHAT IS HELD WHERE THE VALUES END, served: the page renders it
    bt["bookRes"] = res_b
    led = ledger(Gb, bt, acct)
    chk = count(bt, Gb, own)
    bt, led = view(bt, Gb, G, led)                               # the record read at the chart's candles
    out = _slice(bt, a, b)
    out["starts"] = (starts[a:b + 1] // 1_000_000).tolist()
    out["ends"] = (ends[a:b + 1] // 1_000_000).tolist()
    valued = int(ends[b]) // 1_000_000                              # THE PANE HAS TWO MOMENTS (2026-12-15): t1 the window's end, through which its trades are listed; valued the close its values end at - the last equity point's
    reply = {"bt": out, "ledger": led, "check": chk, "t0": cfg["t0"] // 1_000_000, "t1": cfg["t1"] // 1_000_000, "valued": valued,
             "filledAfter": filled_after(out["legs"]), "res": cfg["res"], "label": strat.get("label")}
    reply["instruments"] = by_instrument(out["legs"], led["pnl"])
    reply["names"] = run_names(out["legs"], instrument_words(cfg, books) if lifelong else None, [bench] if bench else ())
    if lifelong:
        reply["clustering"] = _lineage_clustering(cfg, out["legs"])
    return reply


def by_instrument(legs, pnl):
    """EVERY NAME THE WINDOW'S TRADES HELD (2026-11-04: the stack shows the clusters alive now, while 266 of the 818 were
    ever held): per instrument its trades, those still open, those closed with a gain, its trades' gains compounded (%) and what they added
    to the book (% of its value at the window's start: the ledger's own figures, summed), largest first. A trade with no known gain counts
    as a trade and moves neither figure."""
    out = {}
    for L, p in zip(legs, pnl):
        r = out.setdefault(L["ticker"], {"t": L["ticker"], "trades": 0, "open": 0, "wins": 0, "gain": 1.0, "book": 0.0})
        r["trades"] += 1
        r["book"] += 100.0 * float(p)
        if L["why"] == "open":
            r["open"] += 1
        if L["pct"] is not None:
            r["gain"] *= 1.0 + L["pct"] / 100.0
            if L["why"] != "open" and L["pct"] > 0:
                r["wins"] += 1
    rows = sorted(out.values(), key=lambda r: -r["book"])
    for r in rows:
        r["gain"] = 100.0 * (r["gain"] - 1.0)
    return rows


def _lineage_clustering(cfg, legs):
    """The clustering a run over the lifelong clusters trades, ONE MAKER FOR EVERY REPLY OF THE RUN: what the page charts one of its
    instruments by, and "at" - for each cluster a leg names, the last moment (ms) at or before the run's end that it lived (lineage.in_force_to:
    a cluster that ended before the run's end is charted as of the last moment it lived)."""
    import indicators as I
    import lineage as _ln
    import rules as RL
    g, _avg = _lineage_universe(RL.decode(I.split_costs(cfg["spec"])[0]))
    lids = sorted({L["ticker"][len(_ln.KEY):] for L in legs if L["ticker"].startswith(_ln.KEY)})
    return {**{k: g[k] for k in ("set", "window", "res", "cadence")}, "at": _ln.in_force_to(g, lids, int(cfg["t1"]) // 1_000_000)}


def bench_of(cfg, ds):
    """THE BENCHMARK IS A SECURITY, BY ITS ID (SPY, QQQ or a name
    the strategy trades): the security the ask names (benchmark=<its id>), held outright over the run's window (held_outright); an ask naming
    none has no benchmark line. A ticker names whoever holds it today - a mix held APC, whose ticker is another security's since
    2026-02-12, and VIAC, whose ticker nobody holds - so the ask carries the id the run's own names are; the page names SPY and QQQ through
    the ids holding them, as every chart. A FIELD NEVER CHANGES WHAT IT MEANS: the id is a field of its own, and the old one (bench=<a
    ticker>) is read by no release from this one on - an ask an older page made is answered without the line, never read as another."""
    b = cfg.get("benchmark")
    if b is None:
        return None
    if b not in ds["by_t"]:
        raise dq.NoSuchSecurity(b, ds)
    return b


def held_outright(G, name, a, b):
    """THE BENCHMARK, A SECURITY HELD OUTRIGHT OVER THE WINDOW (2026-10-25; one line for every run, 2026-11-10): its value per candle of G
    from the first candle in a..b with its price (a name listed after the window began starts there - 2026-09-13: buy and hold was
    sometimes missing), each candle's close over that one; a candle beginning once its life has ended stands at its last
    close (cash at the last close: the closing auction the matcher closes a position at, matcher.last_close); a candle
    of its life with no close is not known. -> (the values, the first candle) - (all None, None) when no candle of the window has its price."""
    eq = [None] * len(G["starts"])
    ser = G["px"].get(name)
    ser = None if ser is None else [None if (x is None or x != x) else float(x) for x in (ser.tolist() if hasattr(ser, "tolist") else ser)]
    a0 = next((i for i in range(a, b + 1) if ser is not None and ser[i] is not None and ser[i] > 0), None)
    if a0 is None:
        return eq, None
    ended = None                                   # (its life's end, its last close): asked at the first candle with no price - only there is it a question whether its life had ended
    for i in range(a0, b + 1):
        if ser[i] is not None:
            eq[i] = ser[i] / ser[a0]
            continue
        if ended is None:
            ended = _ended(name, int(G["starts"][b]))
        e, last = ended
        if last is not None and int(G["starts"][i]) >= e:
            eq[i] = last / ser[a0]
    return eq, a0


def _ended(name, t):
    """(the end of `name`'s life, its last close) when its life ended by t - the close read where the matcher closes a position held at a
    life's end (matcher.last_close); (its end or None, None) when its life goes on past t."""
    import matcher as M_
    import timeline as TL
    e = _c.life_end(name)
    if e is None or t < e:
        return e, None
    got = M_.last_close(TL.StoreSource(), name, e, XT.Calendar.xnys())
    if got is None:
        raise ValueError("%s: its life ended at %s, and no session of it has a close" % (name, XT.wall(e)))
    return e, got[0]


def run_names(legs, words=None, beside=()):
    """WHAT A RUN'S NAMES ARE SHOWN BY, served with the run (2026-11-05: a mix's holdings read 'XLP@2018-01-02'; the page holds records only of the names it charted): the ticker of every security its trades hold and of its benchmark beside them (2026-11-10: the menu offers it by its ticker whatever run is shown); an instrument that is no security by the words the run has for it."""
    shown = dq.tickers_of({L["ticker"] for L in legs} | set(beside))
    return {**{t: w for t, w in shown.items() if w}, **(words or {})}


def instrument_words(cfg, books):
    """A LIFELONG CLUSTER'S TRADE IS NAMED BY ITS CLUSTER (2026-11-03): the words for every instrument a run over the lifelong clusters traded, served with the run."""
    import indicators as I
    import lineage as _ln
    import rules as RL
    g, _avg = _lineage_universe(RL.decode(I.split_costs(cfg["spec"])[0]))
    T = _ln.table(g)
    return {tk: _ln.label_in(T, tk[len(_ln.KEY):]) for tk, _f in books if tk.startswith(_ln.KEY)}


# ---------------------------------------------------------------- selftest ------------------------------
def _rig_run_names(chk):
    """A run's names by hand: a security by its record's label, an instrument that is none by its words, a name twice once."""
    was = dq.tickers_of
    dq.tickers_of = lambda ids, ds=None: {t: {"A@1": "B"}.get(t) for t in ids}
    try:
        got = run_names([{"ticker": "A@1"}, {"ticker": "A@1"}, {"ticker": "~7"}], {"~7": "its cluster"})
    finally:
        dq.tickers_of = was
    chk("A RUN'S NAMES ARE SERVED WITH IT: a security by its record's label, which need not be the ticker in its id; an instrument that is none by its words", got == {"A@1": "B", "~7": "its cluster"}, got)


def _rig_held_outright(chk):
    """The benchmark held outright, by hand: A listed at candle 1 of a 0..7 window, no close at candle 3 (inside its life), its life ended at
    candle 6's start, its last close 65 (the session's auction, not the last candle's 66); B lives on (its last close never read); C never
    priced; a window ending before A's life ended reads no last close. And the ask's benchmark: an id stands, a ticker or nothing is refused."""
    import matcher as M_
    st = np.arange(8, dtype=np.int64) * 10 ** 9
    G = {"starts": st, "ends": st + 10 ** 9, "o": {}, "px": {"A": [None, 50.0, 55.0, None, 60.0, 66.0, None, None], "B": [20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0], "C": [None] * 8}}
    was = (_c.life_end, M_.last_close)
    asked, lived = [], []
    try:
        _c.life_end = lambda n, ds=None: (lived.append(n), {"A": int(st[6])}.get(n))[1]
        M_.last_close = lambda src, n, e, cal: (asked.append((n, e)), (65.0, int(st[5]), int(st[6])))[1]
        A, aA = held_outright(G, "A", 0, 7)
        B, aB = held_outright(G, "B", 0, 7)
        C, aC = held_outright(G, "C", 0, 7)
        A5, a5 = held_outright(G, "A", 0, 5)
    finally:
        _c.life_end, M_.last_close = was
    chk("THE BENCHMARK HELD OUTRIGHT: A from its first price (candle 1), each close over it, not known at candle 3 inside its life, and from candle 6 - its life ended - at its last close 65 / 50; B over its own first close, its whole priced line never asking whether its life ended; C never priced: no line; a window ending before A's life ended reads no last close",
        aA == 1 and A == [None, 1.0, 55.0 / 50.0, None, 60.0 / 50.0, 66.0 / 50.0, 65.0 / 50.0, 65.0 / 50.0] and aB == 0 and B[-1] == 27.0 / 20.0 and aC is None and C == [None] * 8
        and asked == [("A", int(st[6]))] and "B" not in lived and a5 == 1 and A5[:6] == A[:6] and A5[6] is None, (A, B, aC, asked, lived, A5))
    ds = {"by_t": {"S@1": {"t": "S@1"}}, "recs": [{"t": "S@1"}]}
    def said(cfg):
        try:
            return bench_of(cfg, ds)
        except LookupError:
            return "no such security"
        except ValueError:
            return "named none"
    got = (said({"benchmark": "S@1"}), said({"benchmark": "S"}), said({}), said({"bench": "S@1"}))
    chk("THE BENCHMARK IS A SECURITY BY ITS ID, IN A FIELD OF ITS OWN: an id stands; a ticker is refused (it names whoever holds it today); an ask naming none has no line, and the old field (bench) is read by nothing",
        got == ("S@1", "no such security", None, None), got)


def _rig_by_instrument(chk):
    """Every name the trades held, by hand: X two trades, one open; Y one, a loss; Z one with no known gain."""
    L = lambda t, pct, why: {"ticker": t, "pct": pct, "why": why}
    rows = by_instrument([L("X", 10.0, "signal"), L("Y", -5.0, "stop"), L("X", 20.0, "open"), L("Z", None, "signal")], [0.02, -0.01, 0.03, 0.0])
    x = next(r for r in rows if r["t"] == "X")
    y = next(r for r in rows if r["t"] == "Y")
    z = next(r for r in rows if r["t"] == "Z")
    chk("EVERY NAME THE TRADES HELD: X two trades, one open, one won, its gains compounded +32 %, +5 % of the book, first; Y one trade, no win, -5 %, -1 % of the book, last; Z a trade with no known gain moves neither figure",
        [r["t"] for r in rows] == ["X", "Z", "Y"] and (x["trades"], x["open"], x["wins"]) == (2, 1, 1) and abs(x["gain"] - 32.0) < 1e-9 and abs(x["book"] - 5.0) < 1e-9
        and (y["trades"], y["open"], y["wins"]) == (1, 0, 0) and abs(y["gain"] + 5.0) < 1e-9 and abs(y["book"] + 1.0) < 1e-9 and (z["trades"], z["wins"], z["gain"], z["book"]) == (1, 0, 0.0, 0.0), rows)


def _rig_year_months(chk):
    """The grid by hand: two years, a gap in the value, a month with no candle."""
    cal = XT.Calendar.xnys()
    ends = [int(XT.parts_ns(cal, d)[3]) for d in ("2023-11-29", "2023-12-28", "2024-01-30", "2024-01-31", "2024-03-27")]
    eq = [1.0, 1.1, None, 0.99, 1.188]
    held = ["AAA", {"AAA": 1, "BBB": 1}, None, CASH, {"AAA": 1, "BBB": 1, "CCC": 1}]
    G = year_months(ends, eq, held, [{"why": "x", "inIdx": -1}, {"why": "y", "inIdx": 4}, {"why": "open", "inIdx": 5}], 0, 4)   # the third opened after the values' last candle: no trade of theirs
    y23, y24 = G["years"]
    ok = (y23["year"], y24["year"]) == (2023, 2024) and y23["months"][10] == 0.0 and abs(y23["months"][11] - 0.1) < 1e-12 and abs(y23["total"] - 0.1) < 1e-12
    ok = ok and abs(y24["months"][0] - (0.99 / 1.1 - 1)) < 1e-12 and y24["months"][1] is None and abs(y24["months"][2] - 0.2) < 1e-12 and abs((1 + y23["total"]) * (1 + y24["total"]) - 1.188) < 1e-12
    ok = ok and abs(G["fall"] - (0.99 / 1.1 - 1)) < 1e-12 and abs(G["worstMonth"] - (0.99 / 1.1 - 1)) < 1e-12 and G["upShare"] == 0.5 and abs(G["medianMonth"] - 0.05) < 1e-12 and G["trades"] == 2 and G["heldMax"] == 3 and G["atWork"] == 0.75 and abs(G["heldMean"] - 1.5) < 1e-12
    chk("THE YEARS x MONTHS GRID: each month from the last value of the month before, a month with no candle no number, an unknown value no fall, each year's total the compound of its months, the years' product the whole gain; deepest fall, median and worst month, months up, trades (those entered by its last candle), names held at once, time at work, by hand", ok, G)
    chk("...nothing known: no grid", year_months(ends, [None] * 5, held, [], 0, 4) is None)


def _rig_grid(px):
    """A grid by hand: N candles a second apart, one name X."""
    N = len(px)
    st = np.arange(N, dtype=np.int64) * 10 ** 9
    return {"starts": st, "ends": st + 10 ** 9, "px": {"X": list(px)}, "o": {"X": list(px)}}


def _selftest():
    """THE PANE'S ACCOUNTING OF THE ENGINE'S BOOKS (library/trades.py, the one source - 2026-10-18), by construction: the equity the book's
    value at each close, the legs, what is held, the ledger reconstructed from each sale (resid 0), the window's slice; the drawdown horizons
    the calendar's units; the seam - the chart's boxes and the pane's legs the same trades."""
    fails = []

    def chk(name, cond, detail=""):
        if not cond:
            fails.append(name + (": " + str(detail) if detail else ""))
    paths.stand_rig("orchard-strategy-rig-")   # A RIG IS A PROOF ON HAND-MADE THINGS: its makings stand on hand things of its own, never the computer's record
    _rig_year_months(chk)
    _rig_by_instrument(chk)
    _rig_held_outright(chk)
    _rig_run_names(chk)
    px = [100, 100, 100, 110, 120, 100, 104, 108, 100, 100, 100, 100]
    N = len(px)
    G = _rig_grid(px)
    F = lambda k, side, p, why="", q=1.0: {"t": k * 10 ** 9, "t_end": k * 10 ** 9, "side": side, "qty": q, "price": p, "why": why, "res": None}
    real_dd = globals()["drawdown_tracks"]
    globals()["drawdown_tracks"] = lambda G_, eq, a, b: {lbl: {"val": [None] * len(eq), "pk": [None] * len(eq), "tr": [None] * len(eq)} for lbl, _n, _u in HORIZONS}   # the rig's candles lie on no calendar: the horizons are rigged apart below

    # THE SEAM OF THE TWO READERS (the pane's run at its own candles, a chart's trades at the chart's - one engine's fills): every leg the coarse book closed equals the fine book's in its moments, prices and parts; an open leg in its entry
    Gc = {"starts": G["starts"][0::2], "ends": G["ends"][1::2], "px": {"X": list(px[1::2])}, "o": {"X": list(px[0::2])}}   # the coarse candles: two fine ones each
    seam_f = [F(3, "BUY", 110.0, "turn"), F(7, "SELL", 108.0, "turn-exit"), F(9, "BUY", 100.0, "turn")]   # each inside a coarse candle
    cfg_s = {"strategy": "signal", "ticker": "", "spec": ""}
    btF, _af = backtest(G, cfg_s, [("X", seam_f)], 0, N - 1, bench="X")
    btC, _ac = backtest(Gc, cfg_s, [("X", seam_f)], 0, len(Gc["starts"]) - 1, bench="X")
    same = lambda L_: (L_["ticker"], L_["inT"], L_["inPrice"], L_["outT"], L_["outPrice"], [(q["outT"], q["price"], q["share"]) for q in L_.get("parts") or []])
    shut = lambda bt_: [same(L_) for L_ in bt_["legs"] if L_["why"] != "open"]
    opened = lambda bt_: [(L_["ticker"], L_["inT"], L_["inPrice"]) for L_ in bt_["legs"] if L_["why"] == "open"]
    chk("THE SEAM OF THE TWO READERS: one engine's fills booked at coarse candles (the pane's own) and at fine ones (a chart's) - each closed leg the same in its moments (its fills' own), prices and parts; the open leg the same in its entry",
        len(shut(btC)) == 1 and shut(btC) == shut(btF) and opened(btC) == opened(btF) == [("X", 9000, 100.0)] and shut(btC)[0][1:3] == (3000, 110.0), (shut(btC), shut(btF), opened(btC), opened(btF)))

    def run_(fills, a=0, b=N - 1):
        bt, acct = backtest(G, {"strategy": "signal", "ticker": "", "spec": ""}, [("X", fills)], a, b, bench="X")
        return bt, ledger(G, bt, acct)
    L = lambda bt: [(x["inIdx"], x["outIdx"], round(x["inPrice"], 4), round(x["outPrice"], 4), x["why"]) for x in bt["legs"]]
    near = lambda a2, b2: abs(a2 - b2) < 1e-9
    try:
        G2 = {"starts": G["starts"], "ends": G["ends"], "px": {"X": list(px), "Y": [50.0] * N}, "o": {"X": list(px), "Y": [50.0] * N}}
        acctE = account(G2, [("X", [F(2, "BUY", 100.0, "turn")]), ("Y", [F(3, "BUY", 50.0, "turn")])], 6, ("slots", 2))
        vx2 = 0.5 + 0.5 * px[2] / 100.0                               # the book at candle 2's close: X's half slot marked, half cash
        sY = min(vx2 / 2, 0.5)                                       # Y's slot at candle 3: half the book's value at the close before, never more than the cash
        want4 = (0.5 - sY) + 0.5 * px[4] / 100.0 + sY
        acct1 = account(G2, [("X", [F(2, "BUY", 100.0, "turn")]), ("Y", [F(3, "BUY", 50.0, "turn")])], 6, ("slots", 1))
        import base64 as _b64, json as _json
        spec_u = "rule:" + _b64.urlsafe_b64encode(_json.dumps({"buy": [{"exec": "next_open", "while": [{"src": "close", "what": "above", "obj": {"num": 0}}]}], "sell": [{"exec": "next_open", "while": [{"src": "close", "what": "below", "obj": {"num": 0}}]}], "slots": 2, "universe": {"list": ["X", "Y"]}}).encode()).decode().rstrip("=")
        btE, _a = backtest(G2, {"strategy": "signal", "ticker": "X", "spec": spec_u}, [("X", [F(2, "BUY", 100.0, "turn")]), ("Y", [F(3, "BUY", 50.0, "turn")])], 0, 6, bench="X")
        chk("THE FIXED SLOT OVER A UNIVERSE (2026-10-24): X bought at 100 (candle 2) takes half the book, Y at 50 (candle 3) half the book's value at candle 2's close - the whole at candle 4 by hand, both names held, their shares of the whole; the pane's record (the rule's slots) the same, two legs; with one slot Y is not taken",
            abs(acctE["value"][4] - want4) < 1e-12 and set(acctE["held"][4]) == {"X", "Y"} and abs(sum(acctE["held"][4].values()) - (0.5 * px[4] / 100.0 + sY) / want4) < 1e-12
            and abs(btE["eq"][4] - want4) < 1e-12 and set(btE["held"][4]) == {"X", "Y"} and len(btE["legs"]) == 2 and acct1["skipped"] == 1 and len(acct1["trades"]) == 1,
            (acctE["value"], acctE["held"][4], btE["eq"][4], btE["held"][4], acct1["skipped"]))
        # THE BOOK'S OWN CANDLES, READ AT THE CHART'S, by hand
        DAY_, WK_, MO_ = XT.size_named(1, "day"), XT.size_named(1, "week"), XT.size_named(1, "month")
        cal_ = XT.Calendar.xnys()
        refused_b = False
        try:
            book_res(cal_, MO_, [WK_])
        except ValueError as e:
            refused_b = "not made of" in str(e)
        chk("THE BOOK'S CANDLES: a strategy deciding at 1-day candles keeps them on a 1-month chart; one deciding at 1-week candles is valued at a 1-day chart's closes; a mix of both at the day; weeks on a month chart refused",
            book_res(cal_, MO_, [DAY_]) == DAY_ and book_res(cal_, DAY_, [WK_]) == DAY_ and book_res(cal_, MO_, [DAY_, WK_]) == DAY_ and refused_b,
            (book_res(cal_, MO_, [DAY_]), book_res(cal_, DAY_, [WK_]), refused_b))
        # A RUN VALUES AT ITS OWN CLOSES: the Strategy pane's run; the chart's trades keep the book above
        import rules as RL_v
        cal_ = XT.Calendar.xnys()
        DAY_, WK_, MO_ = XT.size_named(1, "day"), XT.size_named(1, "week"), XT.size_named(1, "month")
        sp_v = RL_v.encode({"buy": [{"while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}], "sell": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}]})
        t_in = 1792000800000000000                                   # Wednesday 2026-10-14 14:00 New York: inside its session
        own_v = lambda res_: own_size({"strategy": "signal", "ticker": "", "spec": sp_v, "col": sp_v, "signalExec": "open", "side": "", "res": res_, "own": None})
        e_v = XT.ended_by(cal_, t_in, DAY_)
        chk("A RUN VALUES AT ITS OWN CLOSES: a rule reading 1-day candles decides at them on a 1-hour chart and on a 1-day chart; asked to a moment inside a session its window ends at the close of the last 1-day candle ended by it (the calendar's, by hand), and asked to that close, there",
            own_v("1h") == DAY_ == own_v("1D") and run_end(cal_, t_in, DAY_) == int(e_v[1]) and run_end(cal_, int(e_v[1]), DAY_) == int(e_v[1]) and int(e_v[1]) <= t_in < int(e_v[1]) + 86400 * 10 ** 9,
            (own_v("1h"), own_v("1D"), run_end(cal_, t_in, DAY_), e_v))
        refused_o = False
        try:
            own_res(cal_, [WK_, MO_])
        except ValueError as e:
            refused_o = "not made of" in str(e)
        chk("THE STRATEGY'S OWN CANDLES: of sleeves deciding at 1-day and 1-week candles, the day; weeks and months together refused", own_res(cal_, [WK_, DAY_]) == DAY_ and own_res(cal_, [MO_]) == MO_ and refused_o)
        gA, gB = _rig_grid(px[:6]), _rig_grid(px[6:])
        gB["starts"] = gB["starts"] + 6 * 10 ** 9; gB["ends"] = gB["ends"] + 6 * 10 ** 9; gB["px"]["Y"] = [1.0] * 6; gB["o"]["Y"] = [1.0] * 6
        gC = concat_grids(gA, gB)
        chk("TWO GRIDS AS ONE SEQUENCE: A's six candles then B's six, X's closes joined, Y (only in B) none (NaN) over A's candles",
            gC["starts"].tolist() == [k * 10 ** 9 for k in range(N)] and gC["ends"].tolist() == [(k + 1) * 10 ** 9 for k in range(N)] and gC["px"]["X"].tolist() == [float(x) for x in px]
            and np.isnan(gC["px"]["Y"][:6]).all() and gC["px"]["Y"][6:].tolist() == [1.0] * 6, (gC["starts"].tolist()[:3], gC["px"]["Y"]))
        booksR = [("X", [F(1, "BUY", 96.0, "turn"), F(3, "SELL", 99.0, "turn-exit")]), ("Y", [F(4, "BUY", 100.0, "turn"), F(8, "SELL", 104.0, "tp1", 0.5), F(9, "SELL", 105.0, "turn-exit", 0.5)]), ("Z", [F(9, "BUY", 105.0, "turn")]), ("W", [])]
        wholeR, insideR = names_read(booksR, ["B"], 6 * 10 ** 9)
        chk("WHAT A BOOK READS: over its history what it traded (not W, never traded), inside the span what it holds there (not X, wholly before it; Y, carried across it; Z, opened in it), the benchmark in both",
            wholeR == ["X", "Y", "Z", "B"] and insideR == ["Y", "Z", "B"], (wholeR, insideR))
        full_g = lambda: {"starts": G["starts"], "ends": G["ends"], "px": {t: list(px) for t in "XYZWB"}, "o": {t: list(px) for t in "XYZWB"}}
        read_g = lambda inner: {"starts": G["starts"], "ends": G["ends"], "o": {}, "px": {t: [px[k] if (k < 6 or t in inner) else None for k in range(N)] for t in wholeR}}
        said_a = lambda ac_: (ac_["value"], [repr(h_) for h_ in ac_["held"]], [(t_["key"], t_["a"], t_["end"], t_["p0"], t_["p1"], t_["gain"], T.path_numbers(t_, ac_["closes"][t_["key"]]), t_["why"]) for t_ in ac_["trades"]])
        chk("A BOOK READ BY WHAT IT HOLDS IS THE BOOK READ WHOLE, trade for trade and value for value, one book and slots",
            all(said_a(account(full_g(), booksR, N - 1, sh_)) == said_a(account(read_g(insideR), booksR, N - 1, sh_)) for sh_ in ("one", ("slots", 3))), said_a(account(read_g(insideR), booksR, N - 1, "one"))[0])
        chk("THE RIG CATCHES A FALSE READ: Y, held across the span, left out of its names, and the book's value differs",
            said_a(account(full_g(), booksR, N - 1, "one"))[0] != said_a(account(read_g(["Z", "B"]), booksR, N - 1, "one"))[0])
        st3 = np.arange(0, N, 3, dtype=np.int64) * 10 ** 9
        Gv_ = {"starts": st3, "ends": st3 + 3 * 10 ** 9, "px": {"X": [px[k + 2] for k in range(0, N, 3)]}, "o": {"X": [px[k] for k in range(0, N, 3)]}}   # 4 chart candles, each made of 3 book candles
        btB, acB = backtest(G, {"strategy": "signal", "ticker": "", "spec": ""}, [("X", [F(2, "BUY", 96.0, "turn"), F(5, "SELL", 99.0, "turn-exit"), F(7, "BUY", 100.0, "turn"), F(8, "SELL", 108.0, "turn-exit")])], 0, N - 1, bench="X")
        ldB = ledger(G, btB, acB)
        btV, ldV = view(btB, G, Gv_, ldB)
        want_eq = [btB["eq"][k] for k in (2, 5, 8, 11)]
        chk("THE BOOK READ AT THE CHART'S CANDLES: four chart candles of three book candles each - the equity and what is held at each chart close are the book's at its last candle ended by it; "
            "the trade bought at book candle 2 and sold at 5 is the chart's 0..1, the one inside book candles 7..8 the chart's 2..2 (its moments its own); the window 0..3; the ledger's candles mapped, its moments kept",
            btV["eq"] == want_eq and btV["held"] == [btB["held"][k] for k in (2, 5, 8, 11)] and [(L_["inIdx"], L_["outIdx"]) for L_ in btV["legs"]] == [(0, 1), (2, 2)]
            and [(L_["inT"], L_["outT"]) for L_ in btV["legs"]] == [(L_["inT"], L_["outT"]) for L_ in btB["legs"]] and (btV["a"], btV["b"]) == (0, 3)
            and sorted((e["kind"], e["idx"]) for e in ldV["ev"]) == sorted([("buy", 0), ("sell", 1), ("buy", 2), ("sell", 2)]) and [e["at"] for e in ldV["ev"]] == [e["at"] for e in ldB["ev"]],
            (btV["eq"], want_eq, [(L_["inIdx"], L_["outIdx"]) for L_ in btV["legs"]], [(e["kind"], e["idx"]) for e in ldV["ev"]]))
        import base64 as _b64b, json as _jsonb
        spec_d = "rule:" + _b64b.urlsafe_b64encode(_jsonb.dumps({"buy": [{"exec": "next_open", "while": [{"src": "close~s/" + DAY_, "what": "above", "obj": {"num": 0}}]}], "sell": [{"exec": "next_open", "while": [{"src": "close~s/" + DAY_, "what": "below", "obj": {"num": 0}}]}]}).encode()).decode()
        rk = lambda sp, r_: reads_key({"strategy": "signal", "spec": sp, "res": r_})
        chk("THE RUN'S KEY IS WHAT IT READS: a rule whose rows name 1-day candles has one key on a 1-day and on a 1-month chart; a rule reading 'as the chart' has the chart's; a value held above zero the chart's",
            rk(spec_d, DAY_) == rk(spec_d, MO_) and rk(spec_u, DAY_) != rk(spec_u, MO_) and reads_key({"strategy": "signal", "spec": "close", "res": MO_}) == MO_, (rk(spec_d, DAY_), rk(spec_d, MO_), rk(spec_u, DAY_), rk(spec_u, MO_)))
        btI, _l = view(btB, G, G, None)
        chk("the same candles over the same span: the view is the record itself", btI["eq"] == btB["eq"] and btI["legs"] == btB["legs"] and (btI["a"], btI["b"]) == (btB["a"], btB["b"]))
        books_c = [("X", [F(2, "BUY", 96.0, "turn"), F(5, "SELL", 99.0, "turn-exit"), F(7, "BUY", 100.0, "turn"), F(8, "SELL", 108.0, "turn-exit")])]
        chart_l = {sh_: by_moments(window_legs(G, account(G, books_c, N - 1, sh_), 0, N - 1, sh_)) for sh_ in ("one", ("slots", 2))}
        pane_l = {sh_: by_moments(view(backtest(G, {"strategy": "signal", "ticker": "", "spec": "r" if sh_ != "one" else ""}, books_c, 0, N - 1, bench="X")[0], G, Gv_, None)[0]["legs"]) for sh_ in ("one",)}
        chk("A CHART'S RUN CARRIES WHAT A CHART DRAWS: the legs a chart is answered with are the pane's record's legs read at the chart's candles, by their moments - fills, prices, gains, why - "
            "and carry no index into the book's candles, which no chart holds; one book and a book of slots alike",
            chart_l["one"] == pane_l["one"] and len(chart_l["one"]) == 2 and chart_l[("slots", 2)] == chart_l["one"]
            and not any(k_ in L_ for L_ in chart_l["one"] for k_ in ("inIdx", "outIdx")), (chart_l["one"], pane_l["one"]))
        st2 = np.arange(6, N, 3, dtype=np.int64) * 10 ** 9
        Gv2 = {"starts": st2, "ends": st2 + 3 * 10 ** 9, "px": {"X": [px[k + 2] for k in range(6, N, 3)]}, "o": {"X": [px[k] for k in range(6, N, 3)]}}   # a chart of two candles over the book's last six
        btH, acH = backtest(G, {"strategy": "signal", "ticker": "", "spec": ""}, [("X", [F(4, "BUY", 100.0, "turn"), F(8, "SELL", 108.0, "turn-exit")])], 6, N - 1, bench="X")
        btW, ldW = view(btH, G, Gv2, ledger(G, btH, acH))
        chk("THE BOOK BEGINS BEFORE THE CHART (the whole history): its candles before the chart's first are before the chart (-1) - the trade bought at book candle 4 and sold at 8 is "
            "carried in, its entry before the chart, its exit the chart's first candle; the equity at the chart's two closes the book's at candles 8 and 11; the window 0..1; the ledger's buy before the chart",
            btW["eq"] == [btH["eq"][8], btH["eq"][11]] and [(L_["inIdx"], L_["outIdx"], bool(L_.get("carried"))) for L_ in btW["legs"]] == [(-1, 0, True)] and (btW["a"], btW["b"]) == (0, 1)
            and sorted((e["kind"], e["idx"]) for e in ldW["ev"]) == [("buy", -1), ("sell", 0)],
            (btW["eq"], [(L_["inIdx"], L_["outIdx"]) for L_ in btW["legs"]], (btW["a"], btW["b"]), [(e["kind"], e["idx"]) for e in ldW["ev"]]))
        btT, ldT = run_([F(2, "BUY", 96.0, "turn"), F(2, "SELL", 97.0, "turn-exit"), F(2, "BUY", 98.0, "turn"), F(5, "SELL", 99.0, "turn-exit")])
        rowsT = [(L_["inT"], L_["inPrice"]) for L_ in btT["legs"]]
        chk("THE LEDGER FINDS EACH ROW BY ITS LIST'S OWN POSITION: two trades of one name entered at one moment (bought, sold and bought again at candle 2) are two rows, each with its own result - never one row two trades share",
            len(rowsT) == 2 and rowsT[0][0] == rowsT[1][0] and [e["leg"] for e in ldT["ev"] if e["kind"] == "buy"] == [0, 1]
            and near(ldT["pnl"][0], 97 / 96 - 1) and near(ldT["pnl"][1], (97 / 96) * (99 / 98 - 1)) and abs(ldT["resid"]) < 1e-12, (rowsT, ldT["pnl"], [(e["kind"], e["leg"]) for e in ldT["ev"]]))
        acO = account(G2, [("X", [F(2, "BUY", 96.0, "turn"), F(6, "SELL", 99.0, "turn-exit")]), ("Y", [F(6, "BUY", 50.0, "turn")])], N - 1, ("slots", 2))
        hO = _held_of(acO["held"][6])
        rowsO = holdings(G2, hO, [(None, acO, list(hO))], 6)
        chk("THE HOLDINGS AT A CLOSE ARE held_share's: X sold at the open of candle 6, Y bought there - at 6's close the book holds Y alone, its one holder bought at 50; X, gone at that open, is no holding",
            [(r_["t"], [(x["inT"], x["inPrice"]) for x in r_["holders"]]) for r_ in rowsO] == [("Y", [(6000, 50.0)])], rowsO)
        btG, _ = run_([F(2, "BUY", 100.0, "turn")], b=6)
        chk("an open leg ends at the window's end (candle 6), marked at its close: its entry at its fill's moment, its mark at the moment the close is known - candle 6's end, never its start (a mark shown before what it marks)",
            L(btG) == [(2, 6, 100, 104, "open")] and btG["legs"][0]["inT"] == 2000 and btG["legs"][0]["outT"] == 7000, (L(btG), btG["legs"][0]["outT"]))
        btJ, ldJ = run_([F(2, "BUY", 96.0, "turn"), F(5, "SELL", 99.0, "turn-exit")])
        chk("a trade fill to fill: in at 96, out at 99, why signal; the book worth 100/96 at candle 2's close (marked there), 99/96 once sold; the ledger reconstructs it",
            L(btJ) == [(2, 5, 96, 99, "signal")] and near(btJ["eq"][2], 100 / 96) and near(btJ["eq"][5], 99 / 96) and near(btJ["eq"][11], 99 / 96) and abs(ldJ["resid"]) < 1e-12, (L(btJ), btJ["eq"][:6]))
        btS, ldS = run_([F(2, "SELL", 96.0, "turn"), F(5, "BUY", 90.0, "turn-exit")])
        sellS = [e for e in ldS["ev"] if e["kind"] == "sell"]
        chk("A SHORT HELD FROM 96 TO 90 gains (96 - 90) / 96: the book worth 1 + (96 - P) / 96 at each close (0.75 at 120), +6.25% once covered; the leg says short with that gain; its sale's result the same",
            near(btS["eq"][4], 0.75) and near(btS["eq"][5], 1.0625) and btS["legs"][0]["short"] and near(btS["legs"][0]["pct"], 6.25) and len(sellS) == 1 and near(sellS[0]["pnl"], 0.0625)
            and near(sellS[0]["book"], 100 * 0.0625 / 1.0625) and sellS[0]["at"] == 5000 and sellS[0]["candles"] == 3 and abs(ldS["resid"]) < 1e-12 and btS["held"][3] == {"X": btS["held"][3]["X"]} and btS["held"][3]["X"] < 0, (btS["eq"][:6], sellS))
        btP, ldP = run_([F(1, "BUY", 100.0, "turn"), F(3, "SELL", 110.0, "tp1", 0.5), F(5, "SELL", 95.0, "trail", 0.5)])
        sellP = [(e["idx"], e["price"], e["share"], round(e["pnl"], 12)) for e in ldP["ev"] if e["kind"] == "sell"]
        chk("SOLD IN PARTS: one leg, its parts half at 110 and half at 95, its gain +2.5%; two sales in the ledger, +5% and -2.5% of the book; held whole, then half (its share of the value), then cash",
            L(btP) == [(1, 5, 100, 95, "stop")] and near(btP["legs"][0]["pct"], 2.5) and [(p["outIdx"], p["price"], p["share"]) for p in btP["legs"][0]["parts"]] == [(3, 110.0, 0.5), (5, 95.0, 0.5)]
            and sellP == [(5, 95.0, 0.5, -0.025), (3, 110.0, 0.5, 0.05)] and abs(ldP["resid"]) < 1e-12 and btP["held"][2] == "X" and isinstance(btP["held"][4], dict) and btP["held"][5] == CASH
            and near(btP["eq"][4], 0.5 * 1.1 + 0.5 * 1.2), (L(btP), sellP, btP["held"][:6], btP["eq"][:6]))
        btC, ldC = run_([F(1, "BUY", 100.0, "turn"), F(3, "SELL", 110.0, "tp1", 0.5), F(5, "SELL", 95.0, "trail", 0.5)], a=3)
        sellC = [(e["idx"], round(e["pnl"], 12)) for e in ldC["ev"] if e["kind"] == "sell"]
        chk("CARRIED INTO THE WINDOW (from candle 3's close): the leg keeps its own entry (100, candle 1) and says carried; only the part sold inside the window is its sale - half from 110 (where the window found it) to 95, in the window's units: -0.15 x 0.5 / 1.1",
            L(btC) == [(1, 5, 100, 95, "stop")] and btC["legs"][0].get("carried") is True and sellC == [(5, round(-0.15 * 0.5 / 1.1, 12))] and abs(ldC["resid"]) < 1e-12 and near(btC["eq"][5], 1.025 / 1.1), (L(btC), sellC))
        G["px"]["Y"] = list(px)
        btF2, acF2 = backtest(G, {"strategy": "signal", "ticker": "", "spec": ""}, [("X", [F(2, "BUY", 100.0, "turn"), F(5, "SELL", 105.0, "turn-exit")]), ("Y", [F(5, "SELL", 105.0, "turn"), F(8, "BUY", 100.0, "turn-exit")])], 0, N - 1, bench="X")
        ldF2 = ledger(G, btF2, acF2)
        chk("THE FLIP: the long leaves at 105 at candle 5 and the short opens there with all of it - two legs, one price, the book 1.05 x (1 + (105 - P) / 105) from there",
            L(btF2) == [(2, 5, 100, 105, "signal"), (5, 8, 105, 100, "signal")] and [x["short"] for x in btF2["legs"]] == [False, True] and near(btF2["eq"][5], 1.05 * (1 + 5 / 105))
            and near(btF2["eq"][6], 1.05 * (1 + 1 / 105)) and abs(ldF2["resid"]) < 1e-12, (L(btF2), btF2["eq"][:9]))
        sl = _slice(btJ, 2, 6)
        chk("the window's slice: arrays cut to the window, the legs' indexes relative, the moments kept", len(sl["eq"]) == 5 and sl["legs"][0]["inIdx"] == 0 and sl["legs"][0]["outIdx"] == 3 and sl["legs"][0]["inT"] == 2000 and sl["a"] == 0 and sl["b"] == 4)
        # THE SEAM: the chart's boxes and the pane's legs are the same trades - the one source read by both
        import engine_chart as _ec
        acP = account(G, [("X", [F(1, "BUY", 100.0, "turn"), F(3, "SELL", 110.0, "tp1", 0.5), F(5, "SELL", 95.0, "trail", 0.5)])], N - 1)
        box = [_ec.rect_of(t, acP["closes"][t["key"]]) for t in acP["trades"]]
        chk("THE SEAM: the chart's box and the pane's leg of the same trade - its candles, entry, exit, gain, parts - the same",
            [(r["a"], r["b"], r["p0"], r["p1"], round(r["pct"], 9), [(p["b"], p["p"], p["share"]) for p in r["parts"]]) for r in box]
            == [(x["inIdx"], x["outIdx"], x["inPrice"], x["outPrice"], round(x["pct"], 9), [(p["outIdx"], p["price"], p["share"]) for p in x["parts"]]) for x in btP["legs"]], (box, btP["legs"]))
    finally:
        globals()["drawdown_tracks"] = real_dd
    cal = XT.Calendar.xnys()
    k0 = cal.index("2025-03-03")
    dts = cal.dates[k0:k0 + 6]
    sp = XT.stretches(cal, [(d, d) for d in dts])
    st_ = np.array([s for s, _e in sp], dtype=np.int64); en_ = np.array([e for _s, e in sp], dtype=np.int64)
    # the drawdown horizons: real candles, the unit counted back from each candle's end
    Gd = {"starts": st_, "ends": en_, "px": {}, "o": {}}
    eqd = [1.0, 1.1, 1.0, 1.2, 0.9, 1.0]
    def tracks_by_walking(G_, eq_, a_, b_, n_, unit_):
        """The definition, read the long way: at each candle the horizon's candles walked for their first highest."""
        run_, runPk_, runTr_, cal_, st_, out_ = 0.0, None, None, XT.Calendar.xnys(), G_["starts"], []
        for t_ in range(a_, b_ + 1):
            bk = XT.back(cal_, int(st_[t_]), n_, unit_)
            k_ = max(a_, int(np.searchsorted(st_, bk, side="left")))
            hi_, hk_ = -math.inf, t_
            for j_ in range(k_, t_ + 1):
                if eq_[j_] is not None and eq_[j_] > hi_:
                    hi_, hk_ = eq_[j_], j_
            d_ = (1 - eq_[t_] / hi_) if (eq_[t_] is not None and hi_ > 0) else 0.0
            if bk >= int(st_[a_]):
                if d_ > run_:
                    run_, runPk_, runTr_ = d_, hk_, t_
                out_.append((t_, run_, runPk_, runTr_))
        return out_
    size_w = XT.size_named(1, "day")
    sl_w = XT.slots(XT.Calendar.xnys(), XT.et("2023-01-03", "00:00"), XT.et("2024-06-28", "00:00"), size_w, XT.EVERY_PART)
    st_w = np.array([a_ for a_, _b in sl_w], dtype=np.int64)
    G_w = {"starts": st_w, "ends": np.array([b_ for _a, b_ in sl_w], dtype=np.int64)}
    rng_w, level = np.random.default_rng(7), 100.0
    eq_w = []
    for k_w in range(len(sl_w)):
        level *= 1 + float(rng_w.normal(0, 0.02))
        eq_w.append(None if k_w % 17 == 3 else round(level, 1))   # gaps, and ties by the rounding: the first of equal highs is the peak
    got_w = drawdown_tracks(G_w, eq_w, 0, len(eq_w) - 1)
    same_w = True
    for lbl_w, n_w, unit_w in HORIZONS:
        if n_w is None:
            continue
        T_w = got_w[lbl_w]
        for t_w, r_w, pk_w, tr_w in tracks_by_walking(G_w, eq_w, 0, len(eq_w) - 1, n_w, unit_w):
            same_w = same_w and T_w["val"][t_w] == r_w and T_w["pk"][t_w] == (None if pk_w is None else int(st_w[pk_w]) // 1_000_000) and T_w["tr"][t_w] == (None if tr_w is None else int(st_w[tr_w]) // 1_000_000)
    chk("THE TRACKS, EACH HORIZON'S HIGH MOVING WITH THE CANDLE: value, peak and trough equal to the definition read the long way at every candle of every horizon, over gaps and ties, on real calendar months", same_w)
    dd = drawdown_tracks(Gd, eqd, 0, 5)
    chk("the 1-trading-day horizon: a drawdown within one calendar unit back - at candle 4 (0.9 after 1.2 the candle before) 25%, the peak and trough the candles' starts (ms)",
        dd["1d"]["val"][4] is not None and abs(dd["1d"]["val"][4] - 0.25) < 1e-9 and dd["1d"]["pk"][4] == int(st_[3]) // 1_000_000 and dd["1d"]["tr"][4] == int(st_[4]) // 1_000_000, str(dd["1d"]))
    m = dd["1mo"]["val"]
    chk("a horizon of a month over six candles from a month's first session (the one rule, 2026-10-14: a month back from a candle is the month holding it as it stands): at the first candle "
        "the horizon is the month before - outside the window, no value; from the second the month lies inside the window from its first session - the running worst drawdown over it, 25% from candle 4",
        m[0] is None and m[1] == 0.0 and abs(m[2] - 1 / 11) < 1e-9 and abs(m[3] - 1 / 11) < 1e-9 and abs(m[4] - 0.25) < 1e-9 and abs(m[5] - 0.25) < 1e-9, str(m))
    import rules as RL_b
    import selection as SEL_b
    real_names, real_load = SEL_b.universe_names, dq._load
    spec_b = RL_b.encode({"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": [{"while": [{"src": "close", "what": "below", "obj": {"num": 0}}], "exec": "next_open"}], "universe": {"kind": "sp500"}, "slots": 1})
    try:
        SEL_b.universe_names = lambda u: ["N%d" % k for k in range(RUN_BUDGET)]   # more names than the budget allows even for one candle
        dq._load = lambda: {"matrix": {"starts": np.asarray([int(st_[0])], dtype=np.int64)}}
        refused = False
        try:
            _signal_runs({"ticker": "", "spec": spec_b, "res": XT.size_named(1, "day")}, None, cal, int(en_[-1]))
        except ValueError as e:
            refused = "would decide" in str(e)
        chk("a run past the machine's budget is refused, naming its decisions", refused)
    finally:
        SEL_b.universe_names, dq._load = real_names, real_load
    # THE BOOK IS KEPT, AND RUNS IN THE ENGINE'S CHILD (2026-11-03): a book kept on disk is read back whole under its key and not under
    # another; a child of another family takes the book its hook gives (the engine's child's) and keeps it by the same key, computing nothing
    import scratch
    _td = Path(scratch.folder(prefix="orchard-book-"))
    try:
        key_ = (["rig", 1.0], ("reads", "1D"), 1234567890, "rule:x")
        out_ = {"instruments": {"B", "A"}, "fills": {"A": [{"t": 1, "t_end": 1, "side": "BUY", "qty": 1.0, "price": 10.0, "why": "turn", "order": 3}]}, "notTaken": {"B": 2}, "own": "1D", "slots": 2, "universe": {"list": ["A", "B"]}, "halted": None}
        pth = _td / "book_rig.json"
        _book_keep(pth, key_, out_)
        back = _book_kept(pth, key_)
        other = _book_kept(pth, (["rig", 2.0], ("reads", "1D"), 1234567890, "rule:x"))
        chk("a book kept on disk is read back whole under its key - instruments, fills, the signals not taken, slots - and not under another key",
            back is not None and back["instruments"] == {"A", "B"} and back["fills"] == out_["fills"] and back["notTaken"] == {"B": 2} and back["slots"] == 2 and other is None, (back, other))
        seen_, refused_, stop_ = [], [], threading.Event()      # A KEPT BOOK READ WHILE ANOTHER PROCESS WRITES IT (2026-11-09): every process of the machine reads and writes these files

        def keeper_():
            while not stop_.is_set():
                try:
                    _book_keep(pth, key_, out_)
                except Exception as ex:
                    refused_.append("%s: %s" % (type(ex).__name__, ex))

        def asker_():
            while not stop_.is_set():
                try:
                    seen_.append(_book_kept(pth, key_) is not None)
                except Exception as ex:
                    refused_.append("%s: %s" % (type(ex).__name__, ex))
        ths_ = [threading.Thread(target=keeper_), threading.Thread(target=asker_)]
        for x_ in ths_:
            x_.start()
        import time as _tw
        _tw.sleep(2)
        stop_.set()
        for x_ in ths_:
            x_.join()
        chk("A KEPT BOOK READ WHILE ANOTHER WRITES IT: a reader beside a writer for two seconds finds the book every time, and the writer is never refused",
            len(seen_) > 50 and all(seen_) and not refused_, "%d reads, %d found nothing | refused: %s" % (len(seen_), seen_.count(False), refused_[:2]))
        one_ = lambda spec_, res_=DAY_: _one_reads({"strategy": "signal", "spec": spec_, "col": spec_, "ticker": "A", "res": res_})
        chk("WHAT A RUN ON ONE CHART READS: a value held reads its line at the chart's candles, its own name's and any a word names; a rule its rows' sizes",
            one_("ret:21").sizes == [DAY_] and one_("ret:21").names == ["A"] and one_("ret:21").others == [] and one_("ret:21", MO_).sizes == [MO_] and one_("close~sB").others == ["B"]
            and one_("ret:21~d").names == ["A"] and one_(spec_d).sizes == [DAY_] and one_(spec_d, MO_).sizes == [DAY_], (one_("ret:21").sizes, one_("close~sB").others))
        global BOOK_FROM, RUN_READ
        asked = []
        real_load, real_from = dq._load, BOOK_FROM
        RUN_READ = lambda rule_, res_, cut_: "a hand read"
        dq._load = lambda: {"mtime": ("rig", 3.0), "matrix": {"starts": np.asarray([0], dtype=np.int64)}}   # a hand world: the key needs its version alone
        BOOK_FROM = lambda spec, res: (asked.append((spec, res)), dict(out_, instruments=["A", "B"]))[1]
        try:
            import rules as RL
            sp = RL.encode({"buy": [{"while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}], "sell": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}], "slots": 2, "universe": {"list": ["A", "B"]}})
            _BOOKS.clear()
            got = book_fills(sp, "1D")
            again = book_fills(sp, "1D")
            chk("a child of another family takes the book from its hook (the engine's child's), once per key - asked once, the second ask the kept reply, instruments a set",
                len(asked) == 1 and asked[0] == (sp, "1D") and got["instruments"] == {"A", "B"} and again is got, (asked, got.get("instruments")))
            import time as _tm
            asked.clear(); _BOOKS.clear()
            BOOK_FROM = lambda spec, res: (asked.append((spec, res)), _tm.sleep(0.4), dict(out_, instruments=["A", "B"]))[2]
            import derivations as D
            got3, waits3 = [None] * 3, [{} for _ in range(3)]
            ths = [threading.Thread(target=lambda i_=i_: (D.waits_into(waits3[i_]), got3.__setitem__(i_, book_fills(sp, "1D")))) for i_ in range(3)]
            for t_ in ths:
                t_.start()
            for t_ in ths:
                t_.join()
            chk("ONE BOOK AT A TIME PER KEY: three asks of one book at once - the hook asked once, the other two waited and read the same book",
                len(asked) == 1 and all(g_ is got3[0] for g_ in got3) and got3[0] is not None and got3[0]["instruments"] == {"A", "B"}, (len(asked), [g_ is got3[0] for g_ in got3]))
            chk("...and the two that waited each say so in their line - a book another ask is making - the one that made it says no such wait",
                sorted(w_.get("a book another ask is making", 0) >= 0.2 for w_ in waits3) == [False, True, True], waits3)
            import kept as KP_                                       # A KEPT RUN NAMES THE CODE THAT MADE IT (2026-11-05, proved red on the real engine: a changed engine read 136 fills its own making would have had as 1,349): the same reads, the same cut, another code
            run_was, kept_was, made_c, code_c = KP_.run_code, paths.KEPT, [], ["code A"]
            KP_.run_code = lambda: code_c[0]                         # the code a run is made by, stood in for: two versions of it
            signal_was = globals()["_signal_runs"]
            paths.KEPT = _td / "by_code"
            globals()["_signal_runs"] = lambda cfg_, src_, cal_, end_: (made_c.append(KP_.run_code()), ([("X", [{"t": 1, "by": KP_.run_code()}])], None, "1D"))[1]
            try:
                cfg_c = normalize({"strategy": "signal", "t0": None, "t1": None, "ticker": "", "spec": sp, "col": sp, "signalExec": "open", "side": "", "res": "1D", "own": None, "name": "", "benchmark": "X"})
                at_c = reads_through(own_size(cfg_c), XT.now_ns())
                code_c[0] = "code A"
                _RUNS.clear()
                a1 = _engine_run(cfg_c, at_c)
                _RUNS.clear()
                a2 = _engine_run(cfg_c, at_c)
                code_c[0] = "code B"
                _RUNS.clear()
                b1 = _engine_run(cfg_c, at_c)
                code_c[0] = "code A"
                _RUNS.clear()
                a3 = _engine_run(cfg_c, at_c)
                chk("A KEPT RUN NAMES THE CODE THAT MADE IT: read back under its own code, made again under another with the same reads and cut, and both stand side by side, so two versions serving at once never touch each other's",
                    made_c == ["code A", "code B"] and a2[0][0][1][0]["by"] == "code A" and b1[0][0][1][0]["by"] == "code B" and a3[0][0][1][0]["by"] == "code A", (made_c, a2[0][0][1], b1[0][0][1], a3[0][0][1]))
                asked.clear(); _BOOKS.clear()
                BOOK_FROM = lambda spec, res: (asked.append((spec, res)), dict(out_, instruments=["A", "B"]))[1]
                book_fills(sp, "1D")
                code_c[0] = "code B"
                book_fills(sp, "1D")
                chk("a book's key names its code too: another code asks for its own book", len(asked) == 2, asked)
            finally:
                globals()["_signal_runs"] = signal_was
                paths.KEPT = kept_was
                _RUNS.clear()
                KP_.run_code = run_was
        finally:
            dq._load, BOOK_FROM = real_load, real_from
            _BOOKS.clear()
    finally:
        import shutil as _sh
        _sh.rmtree(_td, ignore_errors=True)
    _cal = XT.Calendar.xnys()
    _st = [XT.stretch(_cal, d_, d_) for d_ in [d0 for d0 in _cal.dates if d0 >= "2025-01-28"][:6]]
    _ddG = {"starts": np.array([x for x, _y in _st], dtype=np.int64), "ends": np.array([y for _x, y in _st], dtype=np.int64)}
    _ddT = drawdown_tracks(_ddG, [1.0, 1.0, 0.9, 1.0, 1.0, None], 0, 5)["1d"]["val"]
    _ddW = drawdown_tracks(_ddG, [1.0, 2.0, 1.0, 1.5, 0.8, None], 0, 5)["the whole run"]
    chk("THE WHOLE RUN: its deepest fall, from its running peak, however long ago: 60 %, its peak and trough named, the unknown last candle no fall", abs(_ddW["val"][5] - 0.6) < 1e-12 and _ddW["pk"][5] == int(_ddG["starts"][1]) // 1_000_000 and _ddW["tr"][5] == int(_ddG["starts"][4]) // 1_000_000, _ddW)
    chk("UNKNOWN IS NOT ZERO: a candle with no value yet is no fall - the worst stays what the known candles fell (10%), never a total loss", _ddT[-1] is not None and abs(_ddT[-1] - 0.1) < 1e-12, _ddT)
    # A RUN SHARED BY WHOEVER ASKS: two asks, one making; one ask cancelled, the making goes on and the other has it; asked again, no making; a new process reads it from disk; no ask left, it stops
    import derivations as D
    import scratch
    import time as _t
    with scratch.block() as tmp_:
        path_ = Path(tmp_) / "r.json"
        made, gate, stop_seen = [], threading.Event(), []

        def make_():
            made.append(1)
            for k in range(2000):
                D.tick(k, 2000)
                if gate.is_set():
                    break
                _t.sleep(0.005)
            import matcher as _m
            return ([("X", _m.Fills([{"t": 1, "t_end": 1, "side": "BUY", "qty": 1.0, "price": np.float64(2.5), "why": "w", "res": None}]))], None, "1D")   # the engine's own container, and a number as numpy leaves it
        got = {}

        waits_ = {}

        def ask_(name, job):
            D.bind(job)
            D.waits_into(waits_.setdefault(name, {}))
            try:
                got[name] = _shared_run(("k", 1), path_, make_)
            except D.JobCancelled:
                got[name] = "cancelled"
            finally:
                D._progdone(job)
        th = [threading.Thread(target=ask_, args=(nm, "job-" + nm)) for nm in ("a", "b")]
        for t_ in th:
            t_.start()
        _t.sleep(0.4)
        count_seen = D._PROGRESS.get("job-b")
        D.cancel_job("job-a")
        th[0].join(5)
        cancelled_alone = got.get("a") == "cancelled" and "b" not in got and len(made) == 1
        gate.set()
        th[1].join(5)
        chk("A RUN SHARED BY WHOEVER ASKS: two asks make it once, each told the making's count; one ask's cancel stops that ask alone and the other has the run",
            cancelled_alone and got.get("b") is not None and got["b"][0][0][0] == "X" and len(made) == 1 and bool(count_seen and count_seen[1] == 2000), (got, made, count_seen))
        chk("...A WAIT ON ANOTHER'S MAKING IS NAMED: the ask that waited for the run says so in its line - the engine's run being made, as long as it waited",
            waits_.get("b", {}).get("the engine's run being made", 0) >= 0.4, waits_)
        again = _shared_run(("k", 1), path_, make_)
        _RUNS.clear()
        fresh = _shared_run(("k", 1), path_, make_)
        RUN_READ = None
        chk("a run asked again is not made again, and with the memory gone (another process) it is read from the disk, the same", again is got["b"] and len(made) == 1 and fresh[0][0][0] == "X" and fresh[0][0][1][0]["t_end"] == 1 and fresh[0][0][1][0]["price"] == 2.5 and len(fresh[0][0][1]) == 1, (made, fresh))
        _RUNS.clear()
        for i_ in range(64):
            _RUNS.put(("many", i_), ([("X", [None] * 10)], None, "1D"))
        kept64 = sum(1 for i_ in range(64) if _RUNS.get(("many", i_)) is not None)
        _RUNS.put(("big", 0), ([("X", [None] * (RUNS_FILLS - 64 * 11 + 1))], None, "1D"))
        chk("A RUN MEMO IS BOUNDED BY ITS RUNS' SIZE, NEVER THEIR COUNT: sixty-four small runs - more than any count an ask might pass - all kept; one that fills the budget sends the oldest out",
            kept64 == 64 and _RUNS.get(("many", 0)) is None and _RUNS.get(("big", 0)) is not None, (kept64, _RUNS.get(("many", 0)) is None))
        _RUNS.clear()
        was_left = globals()["RUN_LEFT_S"]
        globals()["RUN_LEFT_S"] = 0.05
        gate.clear()
        made.clear()
        writing_ = _KEEPING.get(str(path_))
        if writing_ is not None:
            writing_.wait()                                       # its copy written after its askers had it (_make_run)
        path_.unlink()
        _RUNS.clear()
        th2 = threading.Thread(target=ask_, args=("c", "job-c"))
        th2.start()
        _t.sleep(0.3)
        D.cancel_job("job-c")
        th2.join(5)
        t0_ = _t.time()
        while _RUN_FLIGHT and _t.time() - t0_ < 5:
            _t.sleep(0.02)
        globals()["RUN_LEFT_S"] = was_left
        let_, begun_, met_ = threading.Event(), threading.Event(), {}

        def asks_more_():                                         # a run that reaches what is not held: where it may ask, it has it
            begun_.set()
            let_.wait(20)
            if not asking.allowed():
                raise asking.NotRead("a rig's candles")
            return got["b"]

        def as_(who, may):
            with asking.within(may):
                try:
                    met_[who] = _shared_run(("more", 1), path_.with_name("run_more.json"), asks_more_)
                except asking.NotRead as ex:
                    met_[who] = str(ex)
        pair_ = [threading.Thread(target=as_, args=("a device's", False)), threading.Thread(target=as_, args=("this computer's", True))]
        pair_[0].start()
        begun_.wait(20)
        pair_[1].start()
        t0_ = _t.time()
        while _RUN_FLIGHT[("more", 1)].askers < 2 and _t.time() - t0_ < 20:
            _t.sleep(0.02)
        let_.set()
        for t_ in pair_:
            t_.join(20)
        writing_ = _KEEPING.get(str(path_.with_name("run_more.json")))
        if writing_ is not None:
            writing_.wait()
        chk("A RUN IS ALLOWED WHAT ITS ASKER IS, on its own thread: one a device began stops at what is not held, in words, for the device alone - this computer's ask that joined it has it made again, whole",
            met_.get("a device's") == str(asking.NotRead("a rig's candles")) and isinstance(met_.get("this computer's"), tuple), met_)
        chk("no ask left: the making stops, nothing kept", not _RUN_FLIGHT and not path_.exists() and _RUNS.get(("k", 1)) is None, (_RUN_FLIGHT, path_.exists()))
    _rig_no_strategy_in_code(chk)
    _rig_one_rule_one_key(chk)
    _rig_run_reach(chk)
    _rig_one_cut(chk)
    _rig_kept_after(chk)
    _rig_made_when_asked(chk)
    _rig_makings(chk)
    _rig_gives_way(chk)
    _rig_turn_files(chk)
    if fails:
        raise SystemExit("strategy selftest FAILED:" + "".join(chr(10) + "  - " + f for f in fails))
    print("strategy selftest OK: the pane's accounting of the engine's books - %d checks" % 15)


def _rig_kept_after(chk):
    """A RUN'S DISK COPY IS WRITTEN ONCE ITS ASKERS HAVE IT: the copy's write held back, the ask returns with the run; a read of its path in
    this process waits for the copy and finds it."""
    import scratch
    td = Path(scratch.folder(prefix="orchard-keptafter-"))
    gate_ = threading.Event()
    keep_was = globals()["_run_keep"]
    globals()["_run_keep"] = lambda path_, key_, out_: (gate_.wait(10), keep_was(path_, key_, out_))[1]
    path_ = td / "run_after.json"
    try:
        _RUNS.pop(("after", 1))
        t0 = time.perf_counter()
        got = _shared_run(("after", 1), path_, lambda: ([("X", [{"t_end": 1}])], None, "1D"))
        returned = time.perf_counter() - t0 < 5 and got[0][0][0] == "X" and not path_.exists()
        found = []
        th = threading.Thread(target=lambda: found.append(_run_kept(path_, ("after", 1))))
        th.start()
        time.sleep(0.3)
        waited = th.is_alive()                                      # the read waits for the copy being written
        gate_.set()
        th.join(10)
        read_back = bool(found) and found[0] is not None and found[0][0][0][0] == "X"
    finally:
        gate_.set()
        globals()["_run_keep"] = keep_was
        _RUNS.pop(("after", 1))
        time.sleep(0.2)
        import shutil as _sh
        _sh.rmtree(td, ignore_errors=True)
    chk("A RUN'S DISK COPY IS WRITTEN ONCE ITS ASKERS HAVE IT: its write held back, the ask returns with the run and no copy yet; a read of its path in this process waits for the copy, then reads it",
        returned and waited and read_back, (returned, waited, read_back))


def _rig_made_when_asked(chk):
    """A RUN IS MADE WHEN IT IS ASKED FOR, WITH ITS PROGRESS, AND KEPT WHILE WHAT IT READ HAS NOT MOVED: a book over a universe asked on charts of
    three sizes and in the Strategy pane, and a mix of two books, one of them the same - each ask through served(), as the server's route makes it,
    the makings in memory gone between two rounds as in another process; the run's engine a hand's, counting as the real one counts."""
    import scratch
    import derivations as D
    import mix as MX
    import rules as RL
    global RUN_READ
    cal = XT.Calendar.xnys()
    day = XT.size_named(1, "day")
    P = [cal.parts(d) for d in [d for d in cal.dates if d.startswith("2026-06-")][:4]]
    rows = lambda n: [{"while": [{"src": "close~s/%s" % day, "what": "above", "obj": {"src": "sma:%d~s/%s" % (n, day)}}], "exec": "next_open"}]
    spec = lambda n: RL.encode({"buy": rows(n), "sell": rows(n), "universe": {"list": ["A@2018-01-02"]}, "slots": 1})
    one, two = spec(3), spec(4)
    made, cells, held, go = [], ["as they stand"], threading.Event(), threading.Event()
    go.set()

    def engine(cfg_, src_, cal_, end_):
        made.append(cfg_["spec"])
        D.count(40, 500)                                              # as the run over a universe counts its names
        held.set()
        go.wait(20)
        return [("A@2018-01-02", [])], None, day
    saved = (XT.now_ns, _c.known_by, dq._load, RUN_READ, globals()["_signal_runs"], paths.KEPT, MX.every, MX.sleeves_of, MX.reads)
    M = {"sleeves": [{"name": "one", "allocation": 0.5}, {"name": "two", "allocation": 0.5}], "reset": MX.NEVER, "borrowing": 0.0}
    ask = lambda view, res, sp=one, **k: dict({"strategy": "signal", "t0": int(P[0][1]), "t1": int(P[3][2]), "ticker": "", "spec": sp, "col": sp, "signalExec": "open", "side": "", "res": res, "own": None, "name": "", "benchmark": None, "view": view}, **k)
    asks = [ask("chart", XT.size_named(n, u)) for n, u in ((1, "hour"), (4, "hour"), (1, "day"))] + [ask("pane", day), ask("pane", day, "", strategy="mix", name="both")]

    def another_process():
        t0 = time.time()
        while makings() and time.time() - t0 < 10:                      # a turn is let go once its run is on disk and its peak recorded
            time.sleep(0.05)
        _RUNS.clear()
        del made[:]
    try:
        XT.now_ns = lambda: int(P[3][3])
        _c.known_by = lambda t: (int(P[3][3]), None)
        dq._load = lambda: {"mtime": ("rig", 1.0), "matrix": {"starts": np.asarray([P[0][0]], dtype=np.int64)}, "by_t": {}, "recs": []}
        RUN_READ = lambda rule_, res_, cut_: "the cells %s through %d" % (cells[0], cut_)
        globals()["_signal_runs"] = engine
        paths.KEPT = Path(scratch.folder(prefix="orchard-whenasked-"))
        MX.every = lambda path=None: {"both": M}
        MX.sleeves_of = lambda M_: [{"name": n, "allocation": 0.5, "specs": [sp], "shares": None} for n, sp in (("one", one), ("two", two))]
        MX.reads = lambda name: name
        _RUNS.clear()
        go.clear()                                                     # the first ask, its making held where it has counted 40 of 500 names
        first = []

        def first_ask():
            D.bind("the rig's ask")
            first.append(served(dict(asks[0]))[0])
        th = threading.Thread(target=first_ask, daemon=True)
        th.start()
        held.wait(20)
        seen, t0 = None, time.time()
        while time.time() - t0 < 10 and not (seen and seen["total"] == 500):
            seen = D.get_progress("the rig's ask")
            time.sleep(0.02)
        waiting = th.is_alive() and not first
        go.set()
        th.join(20)
        D._progdone("the rig's ask")
        for q in asks:
            served(dict(q))
        by_asks = list(made)
        another_process()
        replies = [served(dict(q)) for q in asks]                      # asked again, nothing moved
        again = list(made)
        reply_was, MX._reply = MX._reply, lambda cfg_, M_, name_, of_mix, runs, *a, **k: [len([r for r in runs if r[0] is sl]) for sl in of_mix]
        try:
            by_sleeve = replies[-1][1]()
        finally:
            MX._reply = reply_was
        another_process()
        cells[0] = "moved"                                             # what the runs read moves: nothing happens until the next ask
        time.sleep(0.5)
        unasked = list(made)
        moved_key = served(dict(asks[3]))[0]
        at_next = list(made)
        another_process()
    finally:
        go.set()
        XT.now_ns, _c.known_by, dq._load, RUN_READ, globals()["_signal_runs"], paths.KEPT, MX.every, MX.sleeves_of, MX.reads = saved
        _RUNS.clear()
    chk("AN ASK MAKES THE RUN, AND SAYS HOW FAR IT IS: while it is made the ask waits and its own job says 40 of 500 (what the pane's bar is drawn from), then it is answered",
        waiting and seen is not None and (seen["done"], seen["total"]) == (40, 500) and len(first) == 1, (waiting, seen, first))
    chk("...EACH RUN ONCE, WHOEVER ASKS: one book on three charts' candles, in its pane and in a mix beside another - five asks, two runs made", sorted(by_asks) == sorted([one, two]), len(by_asks))
    chk("...ASKED AGAIN WITH NOTHING MOVED, NONE IS MADE: every one of those asks, in a process that holds nothing in memory, reads the run that was kept", again == [] and len(replies) == len(asks), len(again))
    chk("...AND A MIX'S REPLY FINDS EACH SLEEVE'S RUN: the runs handed to it name the very sleeves it accounts, one run each here", by_sleeve == [1, 1], by_sleeve)
    chk("WHAT A RUN READ HAS MOVED: nothing is made until someone asks; the next ask makes it again, once, and its reply is another (its key moved)",
        unasked == [] and at_next == [one] and moved_key != replies[3][0], (len(unasked), len(at_next), moved_key == replies[3][0]))


def _rig_one_cut(chk):
    """THE TRADES OF A WINDOW ARE THE FILLS BY ITS END (2026-12-15), on a hand world over a real week laid through Thursday, a rule deciding at
    1-day candles asked at 4-hour candles: bought at Tuesday's open, sold at Thursday's. The window ends at the end of the chart's last
    4-hour candle, inside Thursday's day candle (the calendar's, never assumed), so the Strategy pane's values end at Wednesday's close - and
    its list and a chart's boxes are one list all the same: the trade closed at Thursday's open in both, the pane saying its values end
    before it (red before: the pane's list cut where its values end, the trade open there and closed on the chart). A SECOND SCENE on the
    same week, a book of two slots: B bought at Thursday's open and still held at the window's end - the live edge's every session (a buy
    at the open of the rule's candle under way). The pane lists it with no mark (no price, no gain: its moment its entry's), a chart draws
    it as an open box marked at the chart's own last close - the two one trade, differing only in that mark, by design (the pane marks
    where its values end, and none of them reaches it); the head counts it among the fills after the values' close; the ledger leaves its
    row at 0 and still adds up to the curve; the equity and the years x months are those of the book without it."""
    import rules as RL
    cal = XT.Calendar.xnys()
    day, h4 = XT.size_named(1, "day"), XT.size_named(4, "hour")
    days = [d for d in cal.dates if d.startswith("2026-06-")][:4]
    P = [cal.parts(d) for d in days]                                     # (the day's start, the session's open, its close, the day's end)
    nm = "A@2018-01-02"
    rows = lambda what: [{"while": [{"src": "close~s/%s" % day, "what": what, "obj": {"src": "sma:3~s/%s" % day}}], "exec": "next_open"}]
    sp = RL.encode({"buy": rows("above"), "sell": rows("below"), "universe": {"list": [nm]}, "slots": 1})
    fill = lambda t, side, p: {"t": int(t), "t_end": int(t), "side": side, "qty": 1.0, "price": p, "why": "", "res": None}
    books = [(nm, [fill(P[1][1], "BUY", 101.0), fill(P[3][1], "SELL", 110.0)])]

    nb = "B@2018-01-02"
    sp2 = RL.encode({"buy": rows("above"), "sell": rows("below"), "universe": {"list": [nm, nb]}, "slots": 2})
    books_b = books + [(nb, [fill(P[3][1], "BUY", 50.0)])]              # B bought at Thursday's open, held through the window's end

    def hand_grid(names, res, a, b, lines=None):
        sl = XT.slots(cal, int(a), int(b), res, _c.SESSION)
        st = np.asarray([x for x, _y in sl], dtype=np.int64)
        px = np.asarray([100.0 + k for k in range(len(sl))], dtype=float)
        return {"starts": st, "ends": np.asarray([y for _x, y in sl], dtype=np.int64), "px": {n_: px.copy() for n_ in (nm, nb) if n_ in names}, "o": {n_: px.copy() for n_ in (nm, nb) if n_ in names}}
    saved = (XT.now_ns, _c.known_by, dq._load, dq.tickers_of, globals()["grid"])

    def both(spec_, books_):
        """The Strategy pane's reply and a chart's for one book: {view: reply}."""
        got = {}
        for view_ in ("pane", "chart"):
            cfg = normalize({"strategy": "signal", "t0": int(P[0][1]), "t1": int(P[3][2]), "ticker": "", "spec": spec_, "col": spec_, "signalExec": "open", "side": "", "res": h4, "own": None, "name": "", "benchmark": None, "view": view_})
            g0 = XT.back(cal, cfg["t0"], 2, h4 if view_ == "chart" else day)
            res_b = book_res(cal, h4, [day]) if view_ == "chart" else day
            whole, inside = names_read(books_, [], g0)
            got[view_] = _reply(cfg, STRATEGIES["signal"], cal, ds, books_, None, day, None, g0, res_b, whole, inside)
        return got
    try:
        XT.now_ns = lambda: int(P[3][3])                                 # the world laid through Thursday: its day candle's end
        _c.known_by = lambda t: (int(P[3][3]), None)
        ds = {"mtime": ("rig", 1.0), "matrix": {"starts": np.asarray([P[0][0]], dtype=np.int64)}, "by_t": {}, "recs": []}
        dq._load = lambda: ds
        dq.tickers_of = lambda ids, ds_=None: {i: i.split("@")[0] for i in ids}
        globals()["grid"] = hand_grid
        out = both(sp, books)
        two = both(sp2, books_b)                                          # the second scene: B still held at the window's end
        alone = both(sp2, books)                                          # ...and the same book of two slots without it
    finally:
        XT.now_ns, _c.known_by, dq._load, dq.tickers_of, globals()["grid"] = saved
    shut = lambda r_: [(L["ticker"], L["inT"], L["outT"], L["inPrice"], L["outPrice"]) for L in r_["bt"]["legs"] if L["why"] != "open"]
    want = [(nm, int(P[1][1]) // 1_000_000, int(P[3][1]) // 1_000_000, 101.0, 110.0)]
    chk("THE TRADES OF A WINDOW ARE THE FILLS BY ITS END: a rule at 1-day candles on a 4-hour chart, the window ending inside Thursday's day candle - the Strategy pane's list and a chart's boxes one list, the trade sold at Thursday's open closed in both",
        shut(out["pane"]) == shut(out["chart"]) == want and not [L for L in out["pane"]["bt"]["legs"] if L["why"] == "open"], (shut(out["pane"]), shut(out["chart"]), want))
    chk("...THE VALUES END AT THE RUN'S LAST OWN CLOSE BY THEN: the pane's record ends at Wednesday's close, the reply names that close as its values' end (valued) beside the window's end (t1), and counts the one row with a fill after it; nothing of it in the notes",
        out["pane"]["bt"]["ends"][-1] == out["pane"]["valued"] == int(P[2][3]) // 1_000_000 and out["pane"]["t1"] == int(P[3][2]) // 1_000_000 and out["pane"]["filledAfter"] == 1 and not out["pane"]["bt"].get("notes"),
        (out["pane"]["bt"]["ends"][-1:], out["pane"].get("valued"), out["pane"].get("t1"), out["pane"].get("filledAfter"), int(P[2][3]) // 1_000_000, out["pane"]["bt"].get("notes")))
    says = lambda r_: [(L["ticker"], L["after"]) for L in r_["bt"]["legs"]]
    chk("...EACH ROW SAYS WHETHER A FILL OF IT LIES AFTER THE VALUES' END, AND THE HEAD'S COUNT IS OF THOSE ROWS: A's sale at Thursday's open is after Wednesday's close (its row says so); in the second scene A's and B's rows both, and the count 2; a chart's legs say nothing of it (a chart has no values' end)",
        says(out["pane"]) == [(nm, True)] and sorted(says(two["pane"])) == [(nm, True), (nb, True)] and two["pane"]["filledAfter"] == sum(1 for L in two["pane"]["bt"]["legs"] if L["after"]) == 2
        and not any("after" in L for r_ in (out, two) for L in r_["chart"]["bt"]["legs"]), (says(out["pane"]), says(two["pane"])))
    hold1 = [(r_["t"], r_["w"], [(x["sleeve"], x["inT"], x["inPrice"]) for x in r_["holders"]]) for r_ in out["pane"]["bt"]["holdings"]]
    hold2 = [r_["t"] for r_ in two["pane"]["bt"]["holdings"]]
    chk("WHAT IS HELD WHERE THE VALUES END, SERVED: at Wednesday's close the book holds A, bought at Tuesday's open (its sale at Thursday's open is after that close), whole, its one holder the book; B, bought at Thursday's open after the values' close, is held by none of the values' holdings",
        hold1 == [(nm, 1.0, [(None, int(P[1][1]) // 1_000_000, 101.0)])] and hold2 == [nm], (hold1, hold2))
    of_b = lambda r_: [L for L in r_["bt"]["legs"] if L["ticker"] == nb]
    pb, cb = of_b(two["pane"]), of_b(two["chart"])
    k_b = [k for k, L in enumerate(two["pane"]["bt"]["legs"]) if L["ticker"] == nb]
    led = two["pane"]["ledger"]
    t_b = int(P[3][1]) // 1_000_000
    chk("A TRADE OPENED AFTER THE VALUES' LAST CLOSE: B bought at Thursday's open, still held at the window's end - the Strategy pane lists it with no mark (no price, no gain, its moment its entry's), a chart draws it as an open box marked at its own last close (the end of its last 4-hour candle); one trade, differing only in that mark",
        len(pb) == len(cb) == 1 and pb[0]["why"] == cb[0]["why"] == "open" and (pb[0]["inT"], pb[0]["inPrice"]) == (cb[0]["inT"], cb[0]["inPrice"]) == (t_b, 50.0)
        and pb[0]["outPrice"] is None and pb[0]["ret"] is None and pb[0]["pct"] is None and pb[0]["outT"] == t_b
        and cb[0]["outPrice"] is not None and cb[0]["outT"] == int(P[3][2]) // 1_000_000, (pb, cb))
    chk("...THE HEAD COUNTS IT, THE LEDGER LEAVES IT OUT: the reply counts 2 rows with a fill after the values' close (A's sale, B's buy); the ledger's realized + open is the curve, B's row 0; the equity and the years x months are the book's without B",
        two["pane"]["filledAfter"] == 2 and two["pane"]["valued"] == int(P[2][3]) // 1_000_000
        and len(k_b) == 1 and led["pnl"][k_b[0]] == 0.0 and abs(led["resid"]) < 1e-12
        and two["pane"]["bt"]["eq"] == alone["pane"]["bt"]["eq"] and two["pane"]["bt"]["months"] == alone["pane"]["bt"]["months"],
        (two["pane"].get("filledAfter"), k_b, led["pnl"], led["resid"], two["pane"]["bt"]["months"] == alone["pane"]["bt"]["months"]))


def _rig_run_reach(chk):
    """A RUN IS READ THROUGH THE MOMENT ITS DATA REACHES, AND KEPT BY WHAT IT READ (2026-11-13), on a hand world over a real week: the market's
    reach and the clock stubbed, what a run reads stubbed by the cells through its moment; a run and a book over a universe asked through one
    trading day - what the run's source is cut at, and when each is made again."""
    import scratch
    import rules as RL
    global RUN_READ, BOOK_FROM
    cal = XT.Calendar.xnys()
    day = XT.size_named(1, "day")
    hour = 3_600 * XT.NS
    days = [d for d in cal.dates if d.startswith("2026-06-")][:5]
    p2, p3 = cal.parts(days[2]), cal.parts(days[3])
    wed, thu = XT.span(cal, p2[1], day), XT.span(cal, p3[1], day)
    rows = lambda what: [{"while": [{"src": "close~s/%s" % day, "what": what, "obj": {"src": "sma:3~s/%s" % day}}], "exec": "next_open"}]
    sp = RL.encode({"buy": rows("above"), "sell": rows("below"), "universe": {"list": ["A@2018-01-02"]}, "slots": 1})
    world = {int(wed[0]): 1.0}                                        # the cells: a slot's start -> what its candle says
    made, asked, cuts = [], [], []
    saved = (XT.now_ns, _c.known_by, dq._load, RUN_READ, BOOK_FROM, globals()["_signal_runs"], paths.KEPT)
    td = Path(scratch.folder(prefix="orchard-reach-"))

    def at(now, reach):
        """The Strategy pane's run, a chart's trades and a chart's book asked at `now` with the market's data reaching `reach`: -> (the pane's made,
        the chart's made, the book made), the moment each made run's source was cut at in `made`."""
        XT.now_ns = lambda: int(now)
        _c.known_by = lambda t: (int(reach), None)
        ask = lambda view: normalize({"strategy": "signal", "t0": None, "t1": None, "ticker": "", "spec": sp, "col": sp, "signalExec": "open", "side": "", "res": day, "own": None, "name": "", "benchmark": "X", "view": view})
        n0 = len(made)
        cfg_p = ask("pane")
        _engine_run(cfg_p, reads_through(own_size(cfg_p), now))
        n1 = len(made)
        cfg_c = ask("chart")
        _engine_run(cfg_c, reads_through(own_size(cfg_c), now))
        b0 = len(asked)
        book_fills(sp, day)
        return n1 > n0, len(made) > n1, len(asked) > b0
    try:
        dq._load = lambda: {"mtime": ("rig", 4.0), "matrix": {"starts": np.asarray([0], dtype=np.int64)}, "by_t": {}, "recs": []}
        RUN_READ = lambda rule_, res_, cut_: repr(sorted((s_, v_) for s_, v_ in world.items() if s_ < int(cut_)))   # what it read: the cells of the slots begun before its moment
        BOOK_FROM = lambda spec_, res_: (asked.append(spec_), {"instruments": ["A@2018-01-02"], "fills": {}, "notTaken": {}, "own": day})[1]
        globals()["_signal_runs"] = lambda cfg_, src_, cal_, end_: (made.append(int(end_)), cuts.append(src_.latest()), ([("A@2018-01-02", [])], None, day))[2]
        paths.KEPT = td
        _RUNS.clear()
        _BOOKS.clear()
        a = at(thu[0] + 2 * hour, thu[0])                            # two hours after midnight: the day before seen whole, nothing of this one
        cut_a = made[-1]
        b = at(p3[0] + hour, p3[0] + hour)                            # the pre-market seen: the day begun holds no trade in the session's parts
        world[int(thu[0])] = 2.0                                      # the session's first candles: the day under way holds a trade
        c = at(p3[1] + hour, p3[1] + hour)
        cut_c = made[-1]
        world[int(thu[0])] = 3.0                                      # a record changed under an unchanged reach
        d = at(p3[1] + hour, p3[1] + hour)
        e = at(p3[1] + hour, p3[1] + hour)                            # asked again, nothing moved
        world[int(thu[0])] = 4.0                                      # the day ended, its candle whole; the data reaches past its end
        f = at(thu[1] + 2 * hour, thu[1])
        cut_f = made[-1]
        world[int(thu[0])] = 5.0                                      # a record changed under the pane's last close, after it ended
        g = at(thu[1] + 2 * hour, thu[1])
        # THE REPLY IS KEPT BY WHAT IT READ: served's key against its run's - the run's key stubbed, the world file rewritten under it
        rk = ["run A"]
        keyed_was = globals()["_keyed_run"]
        globals()["_keyed_run"] = lambda cfg_, cut_: (rk[0], ([("A@2018-01-02", [])], None, day))
        try:
            XT.now_ns = lambda: int(thu[1] + 2 * hour)
            _c.known_by = lambda t: (int(thu[1]), None)
            q_ = {"strategy": "signal", "t0": None, "t1": None, "ticker": "", "spec": sp, "col": sp, "signalExec": "open", "side": "", "res": day, "own": None, "name": "", "benchmark": None, "view": "pane"}
            k1 = served(dict(q_))[0]
            dq._load = lambda: {"mtime": ("rig", 5.0), "matrix": {"starts": np.asarray([0], dtype=np.int64)}, "by_t": {}, "recs": []}   # the world file rewritten, nothing it read moved
            k2 = served(dict(q_))[0]
            rk[0] = "run B"                                           # what the run read moved
            k3 = served(dict(q_))[0]
        finally:
            globals()["_keyed_run"] = keyed_was
    finally:
        XT.now_ns, _c.known_by, dq._load, RUN_READ, BOOK_FROM, globals()["_signal_runs"], paths.KEPT = saved
        _RUNS.clear()
        _BOOKS.clear()
        import shutil as _sh
        _sh.rmtree(td, ignore_errors=True)
    chk("A RUN IS READ THROUGH THE MOMENT ITS DATA REACHES: two hours after midnight, the day before seen whole, its source is cut at that day's end - never the end of the day begun (the calendar's slot end it read through before, a day's data past a frozen clock); the pane's run and the chart's read one moment there, so they are one run",
        a == (True, False, True) and cut_a == int(wed[1]) and cuts[0] == int(wed[1]) and int(XT.reach(cal, thu[0] + 2 * hour, day)) == int(thu[1]), (a, cut_a, int(wed[1]), cuts[:1]))
    chk("...AND KEPT BY WHAT IT READ: the pre-market seen, a day begun with no trade in it is nothing read - the pane's run, the chart's and the book found, not made",
        b == (False, False, False), b)
    chk("...THE RUN FOLLOWS THE SESSION: its first candles make the run and the book again, read through what the data has seen; a record changed under an unchanged reach makes them again; asked again with nothing moved, found",
        c[0] is True and c[2] is True and cut_c == int(p3[1] + hour) and d[0] is True and d[2] is True and e == (False, False, False), (c, cut_c, d, e))
    chk("...ONE RUN FOR THE STRATEGY PANE AND A CHART (THE TRADES OF A WINDOW ARE THE FILLS BY ITS END, 2026-12-15): read through one moment, the chart's asked after the pane's is found, never made - at every moment",
        c[1] is False and d[1] is False and a[1] is False, (a, c, d))
    chk("...and moves at its own candle's end: the day ended and the data past it, the pane's run made again through that end (the chart's, reading the same moment, the same run); a record changed under that close after it ended makes it again - a pane can never stand past its own candle's end on what it no longer reads",
        f[:2] == (True, False) and cut_f == int(thu[1]) and g[0] is True, (f, cut_f, g))
    chk("THE REPLY IS KEPT BY WHAT IT READ: the world file rewritten with nothing the run read moved, the reply's key stands; the run's key moved, the reply's moves - its key is its run's, never the world file's version",
        k1 == k2 and k3 != k2, (k1 == k2, k3 != k2))

def _rig_no_strategy_in_code(chk):
    """NO STRATEGY LIVES IN THE CODE: every class deciding trades that a person's run can reach is made of what a person wrote - and a class
    written as a strategy of its own, planted where a run reaches it, is found by name."""
    import simulate as S_
    got = strategies_in_code()

    class Planted(S_.Strategy):                                  # a strategy written in code: its window and its members are the code's
        def __init__(self, W, members, size):
            self.W, self.members, self.size = W, members, size
    Planted.__module__, Planted.__qualname__ = "simulate", "Planted"
    S_.Planted = Planted

    def planted_door(cfg):                                       # a door that runs it, as a registry entry's run path did
        return S_.Planted(21, [], cfg["res"])
    try:
        red = strategies_in_code(also=[planted_door])
    finally:
        del S_.Planted
    chk("NO STRATEGY LIVES IN THE CODE: every class deciding trades that the Strategy pane, a chart or a book can reach is made of a rule, a board or a chip's line, or of other strategies",
        got == [], got)
    chk("...RED for a strategy written in code where a run reaches it: the planted class is named", red == ["simulate.Planted"], red)


def _rig_one_rule_one_key(chk):
    """ONE RULE, ONE KEPT BOOK (THE WRITER WRITES EVERY FACT ONE WAY): a rule sent in the page's key order and in another, its numbers written two
    ways and a line with a parenthesis that groups nothing, is one text a book is kept by (book_fills keys it by the resolver's text of the rule
    read) and one rule a run is kept by (_one_run keys it by the rule decoded) - neither spelling reaches a key."""
    import base64
    import indicators as I
    as_sent = lambda r: "rule:" + base64.urlsafe_b64encode(json.dumps(r).encode("utf-8")).decode("ascii").rstrip("=")
    day = XT.size_named(1, "day")
    a = {"buy": [{"exec": "next_open", "while": [{"src": "ibs~s/" + day, "what": "below", "obj": {"num": 0.2}}]}], "sell": [{"exec": "next_open", "while": [{"src": "ibs~s/" + day, "what": "above", "obj": {"num": 0.8}}]}],
         "universe": {"list": ["XLK@2018-01-02", "XLF@2018-01-02"]}, "slots": 1}
    b = {"slots": 1.0, "universe": {"list": ["XLK@2018-01-02", "XLF@2018-01-02"]}, "sell": [{"while": [{"obj": {"num": 0.8}, "what": "above", "src": "(ibs)~s/" + day}], "exec": "next_open"}],
         "buy": [{"while": [{"obj": {"num": 0.20}, "what": "below", "src": "ibs~s/" + day}], "exec": "next_open"}]}
    ka, kb = I.resolve(as_sent(a)), I.resolve(as_sent(b))
    ra = json.dumps(_rule_of({"spec": as_sent(a), "res": day}), sort_keys=True)
    rb = json.dumps(_rule_of({"spec": as_sent(b), "res": day}), sort_keys=True)
    chk("ONE RULE, ONE KEPT BOOK: a rule sent in two key orders, its numbers and a line written two ways, is one text a book is kept by and one rule a run is kept by",
        as_sent(a) != as_sent(b) and ka == kb and ra == rb, (ka[:60], kb[:60]))


def _rig_makings(chk):
    """THE MAKINGS' ONE COUNT ON THE MACHINE, by construction: hand makings that block until told, the machine's record and its free memory
    rigged to hold one making, then two; a turn left by a process that no longer lives; the same run asked from two processes."""
    import derivations as D
    import procs
    import subprocess
    import sys
    import scratch
    G = 2 ** 30
    td = Path(scratch.folder(prefix="orchard-makings-"))
    free_was = procs.free_memory

    def ask_two(free):
        procs.free_memory = lambda: free
        gates, began, got, said, waits = {}, [], {}, {}, {}

        def make_of(nm):
            def make_():
                began.append(nm)
                gates[nm].wait(20)
                return ([(nm, [{"t_end": 1}])], None, "1D")
            return make_

        def ask_(nm):
            D.bind("job-mk-" + nm)
            D.waits_into(waits.setdefault(nm, {}))
            try:
                got[nm] = _shared_run(("mk", nm, free), td / ("run_%s_%d.json" % (nm, free // G)), make_of(nm))
            finally:
                D._progdone("job-mk-" + nm)
        for nm in ("one", "two"):
            gates[nm] = threading.Event()
        th = {nm: threading.Thread(target=ask_, args=(nm,)) for nm in ("one", "two")}
        th["one"].start()
        t0 = time.time()
        while not began and time.time() - t0 < 10:
            time.sleep(0.05)
        th["two"].start()
        time.sleep(1.5)
        said["while one"] = D._SAID.get("job-mk-two")
        both = sorted(began)
        gates["one"].set()
        th["one"].join(20)
        t0 = time.time()
        while len(began) < 2 and time.time() - t0 < 10:
            time.sleep(0.05)
        gates["two"].set()
        th["two"].join(20)
        t0 = time.time()
        while makings() and time.time() - t0 < 10:              # a turn is let go once its run is kept, after its askers have it
            time.sleep(0.05)
        procs.free_memory = free_was
        return both, sorted(began), sorted(got), said, waits
    try:
        paths.stand_rig("orchard-makings-cold-")                         # the computer as a cold machine starts it: no record of a making's peak yet
        cold_was = _record()
        both0, after0, got0, said0, _w0 = ask_two(1000 * G)
        cold_rec = _record()
        chk("A COLD COMPUTER MAKES ALONE, THEN MEASURES: with no record of a making's peak (a new home, a cold machine) and memory for a thousand, two different runs asked - the first is "
            "made alone, the other's ask says it waits for it; once the first ends its peak is the computer's record, measured, and the second is made",
            cold_was is None and both0 == ["one"] and after0 == ["one", "two"] and got0 == ["one", "two"] and said0["while one"] == "waiting for 1 strategy being made before it"
            and cold_rec is not None and cold_rec["born"] == "measure" and cold_rec["peak"] > 0, (cold_was, both0, after0, said0, cold_rec))
        fileio.write_json(paths.MAKING, {"peak": 10 * G, "born": "measure"})
        both1, after1, got1, said1, waits1 = ask_two(15 * G)
        chk("THE MAKINGS' ONE COUNT: with the machine's record (10 GB a making) and its free memory (15 GB) holding one making, two different runs asked - one is made, the other's "
            "ask says 'waiting for 1 strategy being made before it' and its line names the wait; the first told to end, the second is made",
            both1 == ["one"] and after1 == ["one", "two"] and got1 == ["one", "two"] and said1["while one"] == "waiting for 1 strategy being made before it"
            and waits1["two"].get(D.RUN_TURN, 0) >= 1.0 and not makings(), (both1, after1, got1, said1, waits1, makings()))
        both2, _a2, got2, said2, _w2 = ask_two(25 * G)
        chk("...with the free memory holding two, both are made at once, and nothing waits for a turn", both2 == ["one", "two"] and got2 == ["one", "two"] and said2["while one"] is None, (both2, said2))
        rec = fileio.read_json(paths.MAKING)
        chk("...each making's peak is measured where it is made: a measure is never lowered by a later one", rec["peak"] == 10 * G and rec["born"] == "measure", rec)
        chk("...THE RECORD'S RULE: a measure never lowered by a later measure, a seed never kept over a measure, nothing measured keeps nothing",
            recorded({"peak": 9, "born": "measure"}, 5) == {"peak": 9, "born": "measure"} and recorded({"peak": 9, "born": "seed"}, 5) == {"peak": 5, "born": "measure"} and recorded(None, 0) is None)
        chk("...THE RULE: none in flight begins whatever the memory; no record, one at a time; else the free memory less what those in flight may still take holds one more",
            may_begin(0, 0, None, 0) and not may_begin(1, 99, None, 0) and may_begin(2, 30, 10, 20) and not may_begin(2, 29, 10, 20))
        lib = str(HERE)
        dead = subprocess.Popen([sys.executable, "-c", "import sys, os, json; sys.path.insert(0, sys.argv[1]); import fileio, procs; lk = fileio.FileLock(sys.argv[2], wait=None); lk.__enter__(); "
                                 "lk.say(json.dumps({'by': procs.said(procs.me())})); print('held', flush=True); sys.stdin.readline(); os._exit(0)", lib, str(paths.MAKINGS / "left.json.turn")],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        dead.stdout.readline()
        while_alive = sorted(makings())
        dead.stdin.write("end\n")
        dead.stdin.flush()
        dead.wait(20)
        chk("A TURN LEFT BY A PROCESS THAT NO LONGER LIVES IS NOT COUNTED: a process holding a turn is counted; ended without letting it go, its turn is not",
            while_alive == ["left.json.turn"] and not makings() and not (paths.MAKINGS / "left.json.turn").exists(), (while_alive, makings()))
        two = ("import sys, time; sys.path.insert(0, sys.argv[1]); import strategy as S, procs; from pathlib import Path\n"
               "def make():\n    open(sys.argv[2], 'a').write('made\\n'); time.sleep(3.0); return ([('X', [{'t_end': 1}])], None, '1D')\n"
               "print(S._shared_run(('two', 1), Path(sys.argv[3]), make)[0][0][0], flush=True)\n"
               "while any(w.get('by') == procs.said(procs.me()) for w in S.makings().values()):\n    time.sleep(0.1)\n")   # a process that lives on (a server) keeps its run and lets its turn go after its askers have the run
        made_ = td / "made.txt"
        ps = [subprocess.Popen([sys.executable, "-c", two, lib, str(made_), str(td / "run_two.json")], stdout=subprocess.PIPE, text=True) for _k in range(2)]
        outs = [p_.communicate(timeout=120)[0].strip() for p_ in ps]
        chk("THE SAME RUN ASKED FROM TWO PROCESSES IS MADE ONCE: one makes it under its turn, the other waits for that turn and reads the run it kept",
            outs == ["X", "X"] and made_.read_text().count("made") == 1, (outs, made_.read_text() if made_.exists() else None))
    finally:
        procs.free_memory = free_was


_GIVE_CHILD = r"""
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import derivations as D
import strategy as S
nm, dt, log, d, N, go = sys.argv[2], float(sys.argv[3]), sys.argv[4], Path(sys.argv[5]), int(sys.argv[6]), Path(sys.argv[7])
def make():
    for i in range(N):
        D.count(i, N)
        time.sleep(dt)
        with open(log, "a") as f:
            f.write("%d %d %.4f\n" % (os.getpid(), i, time.time()))
    return ([(nm, [{"t_end": 1}])], None, "1D")
while not go.exists():
    time.sleep(0.01)                                   # started beside the others, it asks when told: its process's start is off its clock
D.bind("job-give-%d" % os.getpid())
t0 = time.perf_counter()
S._shared_run(("give", nm), d / ("run_give_%s.json" % nm), make)
secs = time.perf_counter() - t0
while not (d / ("run_give_%s.json" % nm)).exists() and time.perf_counter() - t0 < 60:
    time.sleep(0.01)                                   # the run kept on disk after its askers have it (_make_run): this process lives until it is, as a server does
print("OUT " + json.dumps({"secs": secs, "end": time.time(), "pid": os.getpid()}), flush=True)
"""


def _rig_gives_way(chk):
    """THE MACHINE'S WORK GIVES WAY IN THE MAKINGS' COUNT (2026-12-16), two real processes a try, every try
    at once, each on a hand computer of its own (its count, its record, its runs): a making standing below (a session's own, 0.25 s a step)
    caught with steps left when a process above it (the user's) asks - (a) the same run, (b) another run with the count full (a record whose peak
    no free memory holds) - lets go at its next count, takes no turn while the one above waits, and the one above is answered no later than
    alone (beside the same load) plus one COUNT_EVERY, one poll and the one below's step; (c) of equal standing, nobody gives way."""
    import os
    import subprocess
    import sys
    import env
    home = paths.stand_rig("orchard-gives-way-")
    lib = str(Path(__file__).resolve().parent)
    slow, fast, poll, n_, tries_ = 0.25, 0.02, 0.5, 12, 5

    def computer(tag):
        c_ = home / tag
        (c_ / "computer" / "makings").mkdir(parents=True)
        (c_ / "runs").mkdir()
        fileio.write_json(c_ / "computer" / "making.json", {"peak": 10 ** 18, "born": "measure"})   # the count full: no free memory holds a second making
        return c_

    def child(c_, nm, standing, dt, go):
        return subprocess.Popen([sys.executable, "-c", _GIVE_CHILD, lib, nm, str(dt), str(c_ / "log.txt"), str(c_ / "runs"), str(n_), str(go)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=dict(os.environ, ORCHARD_PRIORITY=standing, ORCHARD_COMPUTER=str(c_ / "computer")))

    def out_of(p_):
        o, e = p_.communicate(timeout=120)
        got = [ln_ for ln_ in o.splitlines() if ln_.startswith("OUT ")]
        return json.loads(got[-1][4:]) if got else {"error": (e or o)[-400:], "secs": 99, "end": 0, "pid": -1}

    def steps(c_):
        f_ = c_ / "log.txt"
        return [(int(a_), int(i_), float(t_)) for a_, i_, t_ in (ln_.split() for ln_ in f_.read_text().splitlines())] if f_.exists() else []
    tries = []
    for case, k in [("a", k) for k in range(tries_)] + [("b", k) for k in range(tries_)] + [("c", 0)]:
        c_ = computer("%s%d" % (case, k))
        low = child(c_, "run", env.SESSION, slow, c_ / "go_low")
        high = child(c_, "run" if case != "b" else "other", env.SESSION if case == "c" else env.FOREGROUND, fast, c_ / "go_high")
        (c_ / "go_low").write_text("")
        tries.append((case, c_, low, high))
    alones = []
    for k in range(3):
        c_ = computer("alone%d" % k)
        alones.append(child(c_, "alone", env.FOREGROUND, fast, home / "go_alone"))
    t0 = time.time()
    waiting = list(tries)
    while waiting and time.time() - t0 < 90:                 # each one above asks once the one below has made its second step: caught with steps left
        for t_ in list(waiting):
            if len(steps(t_[1])) >= 2:
                (t_[1] / "go_high").write_text("")
                waiting.remove(t_)
        time.sleep(0.01)
    (home / "go_alone").write_text("")                        # alone, beside the same load
    alone = max(out_of(p_)["secs"] for p_ in alones)
    bound = alone + fileio.COUNT_EVERY + poll + slow
    done = []
    for case, c_, low, high in tries:
        a_, b_ = out_of(high), out_of(low)
        st = steps(c_)
        mine = [t_ for p_, _i, t_ in st if p_ == a_["pid"]]
        between = [t_ for p_, _i, t_ in st if p_ == b_["pid"] and mine and min(mine) < t_ < a_["end"]]
        done.append((case, a_, b_, len(mine), len(between), len([1 for p_, _i, _t in st if p_ == b_["pid"]])))
    for case, what in (("a", "the same run"), ("b", "another run, the count full")):
        ts = [t_ for t_ in done if t_[0] == case]
        chk("THE MACHINE'S WORK GIVES WAY IN THE COUNT, (%s) %s: at each of %d tries at once the one above is answered in %s s - no later than alone beside them (%.2f s) "
            "plus one COUNT_EVERY, one poll and the one below's step (%.2f s) - and the one below steps %s times between the one above's first step and its end (none)"
            % (case, what, len(ts), [round(a_["secs"], 2) for _c, a_, *_r in ts], alone, bound, [n_b for *_r, n_b, _all in ts]),
            not waiting and all(a_["secs"] <= bound and n_b == 0 and mine_ == n_ and "error" not in b_ for _c, a_, b_, mine_, n_b, _all in ts), ts)
    _c, a_, b_, mine_, _n, all_ = [t_ for t_ in done if t_[0] == "c"][0]
    chk("...(c) OF EQUAL STANDING NOBODY GIVES WAY: the second asker of the same run waits for the first's making whole (%d of %d steps the first's, %d its own)" % (all_, n_, mine_),
        all_ == n_ and mine_ == 0 and "error" not in a_ and "error" not in b_, (a_, b_, mine_, all_))


def _rig_turn_files(chk):
    """A TURN'S FILE LIVES AS LONG AS ITS TURN, by construction, in a folder of its own: turns taken and ended one after another leave no file and
    the count reads none; a hand process ended without ending its turn leaves its file, which the next count does not count and removes; a
    turn in flight in another process is counted and its file stays; the count after many past makings costs what it costs after none."""
    import subprocess
    import sys
    import scratch
    import types
    folder_was, held_was = paths.MAKINGS, fileio.held
    paths.MAKINGS = Path(scratch.folder(prefix="orchard-turn-files-"))
    lib = str(HERE)
    hand = ("import sys, os, json; sys.path.insert(0, sys.argv[1]); import fileio, procs; lk = fileio.FileLock(sys.argv[2], wait=None); lk.__enter__(); "
            "lk.say(json.dumps({'by': procs.said(procs.me())})); print('held', flush=True); sys.stdin.readline(); os._exit(0)")

    def start(name):
        pr = subprocess.Popen([sys.executable, "-c", hand, lib, str(paths.MAKINGS / name)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        pr.stdout.readline()
        return pr

    def stop(pr):
        pr.stdin.write("end\n")
        pr.stdin.flush()
        pr.wait(20)

    def past(n):
        for k in range(n):
            _turn(Path("past_%d.json" % k), types.SimpleNamespace(job="job-turn-file-%d" % k, queued=False), _Want(None)).end()

    def listing():
        return sorted(f.name for f in paths.MAKINGS.iterdir())

    def count_time():
        best = None
        for _k in range(20):
            t0 = time.perf_counter()
            makings()
            took = time.perf_counter() - t0
            best = took if best is None else min(best, took)
        return best
    try:
        n = 50
        reads = []

        def held_(path):
            reads.append(Path(path).name)
            return held_was(path)
        past(n)
        fileio.held = held_
        try:
            counted = makings()
        finally:
            fileio.held = held_was
        chk("A TURN'S FILE ENDS WITH ITS TURN: %d turns taken and ended one after another leave no file but the lock's own, and the count after them reads no file" % n,
            listing() == ["taking.lock"] and counted == {} and reads == [], (len(listing()), counted, reads))
        gone = start("gone.turn")
        stop(gone)
        before = listing()
        counted = makings()
        chk("...A LEFTOVER OF A PROCESS THAT DIED: its file is there, the next count does not count it and removes it, and no other file goes",
            "gone.turn" in before and counted == {} and listing() == ["taking.lock"], (before, counted, listing()))
        live = start("live.turn")
        counted = makings()
        again = listing()
        chk("...A TURN IN FLIGHT IN ANOTHER PROCESS is counted by the count, and its file is still there after it",
            sorted(counted) == ["live.turn"] and "live.turn" in again, (counted, again))
        stop(live)
        counted = makings()
        chk("...and once that process has ended without ending its turn, its file is a leftover the next count removes",
            counted == {} and listing() == ["taking.lock"], (counted, listing()))
        t_none = count_time()
        past(10 * n)
        t_many = count_time()
        chk("...THE COUNT'S COST FOLLOWS THE MAKINGS IN FLIGHT: after %d past makings one count takes %.4f s, after none %.4f s - within a factor of two" % (10 * n, t_many, t_none),
            listing() == ["taking.lock"] and t_many <= 2 * t_none, (t_none, t_many, len(listing())))
    finally:
        fileio.held = held_was
        paths.MAKINGS = folder_was


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        import strategy as one_                                         # the one module mix and every other reader import (the entry of world.py says why): what a rig stands in is theirs too
        one_._selftest()
