"""THE STRATEGY PANE'S RESULT (L3): the browser names a strategy, its knobs and its window - two moments and a candle size - the server
returns the `bt` object (held / equity / legs / drawdowns, one entry per candle of the window) and the ledger reconstructed FROM the legs;
the panel and the chart draw it and compute nothing ([[server-computes-client-renders]]).

THE TRADES ARE THE ENGINE'S (2026-10-03, engine step 5): every fill the pane shows is the matcher's, from a strategy the engine ran - the
Signal test's strategy chip (a swing strategy or the buy / sell rules, at the chart's candle size: library/swing_strategy.py,
library/rule_strategy.py), its plain indicator held while above zero (library/signal_strategy.py), Net-flow follow over the index's
members (library/netflow_strategy.py, simulate.run_many). The run reaches the data's end; the pane's window cuts it. THE ACCOUNTING IS
PER CANDLE (2026-10-13, step 4c: one rule at every size): a grid of candles of the window's size over its stretch (the world matrix over
the names the run traded and the benchmark), what the book holds at each candle's end, the equity stepping fill to fill and candle to
candle (one name at a time: weight 1 long, -1 short), the legs with their candles' moments, the ledger (realized + open = the equity's
move, resid ~ 0), the drawdowns over the calendar's units counted back from each candle, the stock itself or SPY beside it.

  universe(kind, floor), raw_rec(tk)   the S&P point-in-time slice and one name's full record over the dataset's days - read by the
                                       film, cold_rig and the studies until step 5 (nothing of the pane reads them)
  grid(names, res, a, b)               the candles of `res` over [a, b) for the names: {starts, ends, px, o} - the accounting's rows
  run(cfg)                             one request: the engine's fills -> bt, ledger, check
"""

import math
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT

CASH = "$CASH"
HORIZONS = [("1d", 1, "1D"), ("1mo", 1, "1M"), ("3mo", 3, "1M"), ("6mo", 6, "1M"), ("1y", 12, "1M"), ("2y", 24, "1M"), ("5y", 60, "1M")]   # the drawdown horizons: the calendar's units counted back from each candle
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- the universe matrix (the film's, until step 5) --------------------
_UNI = OrderedDict()                             # (dataset mtime | a world as of a close, kind, floor) -> the universe: a few kept (2026-10-08: a selection's world as of its date beside the live one, never pushing it out)
_UNI_MAX = 3                                      # the S&P 500 (~270 MB), the world set (~720 MB) and a world as of a selection's date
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
    """The film's inputs (step 5 moves it onto the matrix): {dates, stocks: [rec], INSTR: {t: rec}, spy: rec|None} where rec = {t, name,
    sector, gics, sic, shares, eps, earn, first, last, px, o, h, l, vol, vw, mfm} - full-calendar Python lists (None outside the mask).
    Cached per dataset mtime."""
    ds = dq._load()
    key = (ds["mtime"], kind, float(floor))
    with _UNI_LOCK:                                  # a concurrent asker waits for the build in progress, then reads it
        u = _UNI.get(key)
        if u is not None:
            _UNI.move_to_end(key)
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
    _UNI[key] = u
    while len(_UNI) > _UNI_MAX:
        _UNI.popitem(last=False)
    return u


# ---------------------------------------------------------------- the grid: candles of the window's size -------------------------
def grid(names, res, a, b):
    """THE ACCOUNTING'S ROWS: the candles of `res` over the moments [a, b) (nanoseconds) for `names` (ids; a name the dataset lacks is
    left out) - {starts, ends (nanoseconds per candle), px: {id: [close | None]}, o: {id: [open | None]}} from the world matrix over the
    named ids (each security's own cells)."""
    import world as _world
    ids = [t for t in dict.fromkeys(names) if t]
    M = _world.matrix("full", dq.FLOOR, res, int(a), int(b), _c.SESSION, ids=ids) if ids else None
    nn = lambda row: [None if x != x else float(x) for x in row.tolist()]
    out = {"starts": np.asarray(M.starts, dtype=np.int64) if M is not None else np.zeros(0, dtype=np.int64), "ends": np.asarray(M.ends, dtype=np.int64) if M is not None else np.zeros(0, dtype=np.int64), "px": {}, "o": {}}
    if M is not None and M.m:
        C, O = M.vals("c", 0, M.m), M.vals("o", 0, M.m)
        for t in M.ids:
            out["px"][t] = nn(C[M.row[t]]); out["o"][t] = nn(O[M.row[t]])
    return out


def _reach(cal, res):
    """The moment the data reaches at `res`: the end of the slot under way at the clock (the feed's tail), else the clock."""
    now = XT.now_ns()
    s_ = XT.span(cal, now, res)
    return now if s_ is None else max(now, int(s_[1]))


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
        for t in range(a, b + 1):
            back = XT.back(cal, int(starts[t]), n, unit)             # the horizon: n units before the candle begins, through the candle
            k0 = max(a, int(np.searchsorted(starts, back, side="left")))
            hi = -math.inf; hiIdx = t
            for k in range(k0, t + 1):
                v = 0.0 if eq[k] is None else eq[k]                # JS null coerces to 0 in `>` and `/` — mirrored (a null benchmark candle)
                if v > hi:
                    hi = v; hiIdx = k
            dd = (1 - (0.0 if eq[t] is None else eq[t]) / hi) if hi > 0 else 0.0
            if back >= int(starts[a]):                            # the horizon lies whole inside the window
                if dd > run:
                    run = dd; runPk = hiIdx; runTr = t
                val[t] = run; pk[t] = None if runPk is None else int(starts[runPk]) // 1_000_000; tr[t] = None if runTr is None else int(starts[runTr]) // 1_000_000
        out[lbl] = {"val": val, "pk": pk, "tr": tr}
    return out


def _pf(rec, PF, i):
    a = rec.get(PF) if rec is not None else None
    return a[i] if a is not None else None


def _at_of(inst, i, px, why, PF=None):
    """WHEN in the candle a fill happened, as far as the candle can say: 0 = at the open (the first print), 1 = a level inside it, 2 = at
    the close (the last print). A price equal to the open is the open; a time exit is the close; a strategy priced at PF is the open or
    the close by PF."""
    if why == "time":
        return 2
    if PF is not None:
        return 0 if PF == "o" else 2
    o = inst["o"][i] if (inst is not None and inst.get("o") is not None) else None
    return 0 if (o is not None and abs(px - o) < 1e-12) else 1


def _inst(G, tk):
    """A name's rows of the grid as the step reads them: {px, o} or None."""
    px = G["px"].get(tk)
    return None if px is None else {"px": px, "o": G["o"].get(tk)}


def candle_events(G, held, i, PF, hDay):
    """THE CANDLE'S EVENTS of the one name at candle i, in time order: the strategy's own fills (hDay) and, for a strategy without a
    fills record, its transitions priced at PF - an "out" of what was held at i-1 when the book changed, an "in" of what is held at i
    when the book changed. Each event: {a: "in"|"out", px, why, w, at} (at = 0 open / 1 level / 2 close). One reader for the equity,
    the ledger and the legs."""
    evs = [dict(e) for e in (hDay.get(i) if hDay else None) or []]
    n0, w0 = _one_name(held[i - 1] if i >= 1 else CASH); n1, w1 = _one_name(held[i])
    changed = (n0, w0) != (n1, w1)
    for e in evs:
        if "at" not in e:
            e["at"] = _at_of(_inst(G, e.get("tk") or n0 or n1), i, e["px"], e["why"])
    if n0 is not None and changed and not any(e["a"] == "out" for e in evs):
        px = _pf(_inst(G, n0), PF, i)
        if px is not None:
            evs.insert(0, {"a": "out", "px": px, "why": "signal", "w": w0, "at": 0 if PF == "o" else 2, "tk": n0})
    if n1 is not None and changed and not any(e["a"] == "in" for e in evs):
        px = _pf(_inst(G, n1), PF, i)
        if px is not None:
            evs.append({"a": "in", "px": px, "why": "entry", "w": w1, "at": 0 if PF == "o" else 2, "tk": n1})
    for e in evs:
        if not e.get("tk"):
            e["tk"] = n0 or n1
    return evs


def _start_price(G, held, i, PF, hDay):
    """The price the position held at candle i-1's end stands at when candle i opens: its entry fill if it was opened in candle i-1 (the
    last event there an "in"), else candle i-1's price."""
    n0, w0 = _one_name(held[i - 1])
    s = _inst(G, n0)
    evs = (hDay.get(i - 1) if hDay else None) or []
    if evs and evs[-1]["a"] == "in":
        return evs[-1]["px"]
    return _pf(s, PF, i - 1)


def step_parts(G, held, i, PF, hFills=None, hDay=None):
    """THE ONE STEP (2026-09-13/14): the candle-i return of the book as parts [{tk, w, r, mult, trip}] - the equity compounds
    sum(mult x w x r) (= the candle's legs compounded), the ledger attributes each part to its leg; one computation, two readers.
    A single name walks THE CANDLE'S EVENTS: the position from the previous candle's end (from its entry fill if it was opened there)
    to its exit fill or to this candle's price; a position opened and closed in one candle is a TRIP (r from fill to fill, mult = what
    came before it in the candle); a position opened in this candle and still held steps next from its fill. A basket steps price to
    price, a ladder's stop fill (hFills) standing in for the candle's price."""
    h0 = held[i - 1]; h1 = held[i]
    single = hDay is not None or (isinstance(h0, str) and h0 != CASH) or (isinstance(h1, str) and h1 != CASH)   # CASH is a string too: a basket in cash is still a basket
    if single:
        evs = candle_events(G, held, i, PF, hDay)
        n0, w0 = _one_name(h0)
        parts = []; mult = 1.0
        cur = None
        if n0 is not None:
            cur = {"tk": n0, "w": w0, "pa": _start_price(G, held, i, PF, hDay), "before": True}
        for e in evs:
            if e["a"] == "out":
                if cur is not None and cur["pa"] is not None and cur["pa"] > 0 and e["px"] is not None:
                    r = e["px"] / cur["pa"] - 1
                    parts.append({"tk": cur["tk"], "w": cur["w"], "r": r, "mult": mult, "trip": not cur["before"]}); mult *= 1 + cur["w"] * r
                cur = None
            else:
                cur = {"tk": e["tk"], "w": e["w"], "pa": e["px"], "before": False}
        if cur is not None and cur["before"]:                  # still held at the candle's end: to its price
            pb = _pf(_inst(G, cur["tk"]), PF, i)
            if cur["pa"] is not None and cur["pa"] > 0 and pb is not None:
                parts.append({"tk": cur["tk"], "w": cur["w"], "r": pb / cur["pa"] - 1, "mult": mult, "trip": False})
        return parts
    if h0 == CASH or h0 is None:
        return []
    fd = hFills.get(i) if hFills else None
    out = []
    for tk, w in h0.items():
        s = _inst(G, tk); pa = _pf(s, PF, i - 1)
        pb = fd[tk] if (fd is not None and fd.get(tk) is not None) else _pf(s, PF, i)
        out.append({"tk": tk, "w": w, "r": (pb / pa - 1) if (pa is not None and pb is not None and pa > 0) else 0.0, "mult": 1.0, "trip": False})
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


def _ms(G, i):
    return int(G["starts"][i]) // 1_000_000


def trade_legs(G, held, a, b, PF, hDay=None):
    """The legs of a single-name book over [a, b] from THE CANDLE'S EVENTS (2026-09-14): an "in" opens a leg at its fill, the next "out"
    closes it at its fill in its own candle - the same candle for a stop-out inside it (a one-candle leg); a position held at `a` from
    before the window starts there at that candle's price; a leg still held at b ends AT b, marked at b's close, why "open". Each leg:
    ticker, in/out candle index + moment (inT / outT, epoch ms: the candle's start) + price, ret, why ("signal" | "stop" | "time" |
    "open"), short, retDir (the gain), pct (the gain in percent)."""
    legs = []
    n0, w0 = _one_name(held[a])
    cur = None
    if n0 is not None:
        evs_a = [e for e in candle_events(G, held, a, PF, hDay) if e["a"] == "in"]
        cur = {"tk": n0, "w": w0, "i": a, "p": evs_a[-1]["px"] if evs_a else _pf(_inst(G, n0), PF, a)}

    def close(i, px, why):
        L = cur; inP, outP = L["p"], px; short = L["w"] < 0
        ret = (outP / inP - 1) if (inP and outP and inP > 0) else None
        legs.append(_with_gain({"ticker": L["tk"], "inIdx": L["i"], "inT": _ms(G, L["i"]), "inPrice": inP, "outIdx": i, "outT": _ms(G, i), "outPrice": outP,
                                "ret": ret, "why": why, "short": short}))
    for i in range(a + 1, b + 1):
        for e in candle_events(G, held, i, PF, hDay):
            if e["a"] == "out":
                if cur is not None:
                    close(i, e["px"], e["why"]); cur = None
            else:
                cur = {"tk": e["tk"], "w": e["w"], "i": i, "p": e["px"]}
    if cur is not None:
        s = _inst(G, cur["tk"]); px = (s["px"][b] if s["px"][b] is not None else _pf(s, PF, b)) if s is not None else None
        close(b, px, "open")
    return legs


def basket_legs(G, held, a, b, PF, fills):
    open_ = {}; legs = []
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
                s = _inst(G, tk); isEnd = i > b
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
                oi = b if isEnd else i
                legs.append(_with_gain({"ticker": tk, "inIdx": st, "inT": _ms(G, st), "inPrice": inP, "outIdx": oi, "outT": _ms(G, oi), "outPrice": outP,
                                        "ret": ret, "short": short, "why": ("open" if isEnd else "stop" if fillP is not None else "signal")}))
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


# ---------------------------------------------------------------- the trades: the engine's --------------
SIGNAL_SIDES = ("long", "both", "short")
STRATEGIES = {
    "signal": {"label": "Signal test"},
    "netflow": {"usesW": True, "label": "Net-flow follow", "warmup": lambda W: W},
}
for _k, _v in STRATEGIES.items():
    _v["key"] = _k


def _engine_strategy(spec):
    """Is a Signal-test spec a strategy the engine runs as itself (a swing strategy or the buy / sell rules) - not a value held above zero."""
    spec = str(spec or "")
    if spec.startswith("rule:"):
        return True
    import readers as _rd
    return _rd.is_name(spec.split(":")[0])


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
        runs = RS.run_rule(tk, rule, src, cal, execution=ex, res=res, end=end)
    elif _engine_strategy(spec):
        import swing_strategy as SS
        base, _costs = I.split_costs(I.split_deriv(spec)[0])
        base, ex = _ec.split_execution(base)
        if ex is None:
            raise ValueError("a strategy states its entry, exits, stop and unclear minute: %r has none" % spec)
        name, ps = I.parse_spec(base)
        runs = SS.run_swing(tk, name, ps, src, cal, execution=ex, res=res, end=end)
    else:
        import execution as E
        kind = "at_close" if cfg.get("signalExec") == "close" else "next_open"
        r = SI.run_hold(tk, spec, col, cfg.get("side") or "long", src, cal, execution=E.Execution(kind, kind), res=res, end=end)
        return [(tk, r.fills)], r.halted
    halted = next((r["result"].halted for r in runs if r["result"].halted), None)
    return [(tk, r["result"].fills) for r in runs], halted


RUN_BUDGET = 4_000_000                                           # decisions (a name at a candle) one run may take on this machine: the S&P set over the kept history at 1-day candles is ~1.1 million; a run past it is refused, saying so


def _netflow_runs(cfg, src, cal, end):
    """Net-flow follow's books: [(ticker, fills)] for every member it traded, and the run's halt (or None). A run whose decisions - every
    member at every candle of the size over the history - would exceed RUN_BUDGET is refused, naming the count."""
    import derivations
    import netflow_strategy as NF
    members = NF.membership()
    n_c = XT.count(cal, members.first, int(end), cfg["res"], _c.SESSION)   # the candles from the kept data's first moment to the end
    if len(members.names) * n_c > RUN_BUDGET:
        raise ValueError("net-flow follow at %s over the history would decide %s times (%d names x %s candles) - more than this machine runs in a session; chart larger candles"
                         % (XT.words(cfg["res"]), "{:,}".format(len(members.names) * n_c), len(members.names), "{:,}".format(n_c)))
    r = NF.run_netflow(int(cfg["W"]), src, cal, members=members, size=cfg["res"], end=end, progress=lambda k, n, _t: derivations.tick(k, n) if k % 64 == 0 else None)
    return list(r.fills.items()), r.halted


def book_record(books, starts, ends):
    """THE TRADES AS THE PANE COUNTS THEM: the engine's books [(ticker, fills)] - each a book of one unit, long or short - in time order:
    inside a book the matcher's own order (an entry and the stop it carries can fill at one instant, the entry first); between books at
    one instant, the book whose first fill there closes before the one that opens (a stock sold at an open before another is bought
    there) -> held[i] (what is held at candle i's end: CASH, a ticker (long) or {ticker: -1.0} (short)) over the candles `starts` / `ends`
    (nanoseconds) and the candle's events {i: [{a: in | out, px, why, w, tk, at}]} (at: 0 the open, 1 inside, 2 the close). A fill
    before the first candle stands in the book at the first candle's start; one after the last is not counted."""
    import swing_strategy as SS
    starts = np.asarray(starts, dtype=np.int64)
    evs = []
    first = {}                                                    # (book, instant) -> 0 when its first fill there closes, 1 when it opens
    for bi, (tk, fills) in enumerate(books):
        pos = 0.0
        for f in fills:
            q = f["qty"] if f["side"] == "BUY" else -f["qty"]
            before, after = pos, pos + q
            if abs(before) < 1e-12:
                a, w = "in", (1.0 if after > 0 else -1.0)
            elif abs(after) < 1e-12:
                a, w = "out", (1.0 if before > 0 else -1.0)
            else:
                raise ValueError("%s %s: a fill of %s that neither opens nor closes the position (%s -> %s)" % (tk, XT.wall(f["t"]), f["qty"], before, after))
            pos = after
            at = 0 if f.get("at_open") else 2 if f.get("res") == "close" else 1
            first.setdefault((bi, f["t"]), 0 if a == "out" else 1)
            evs.append((f["t"], bi, len(evs), tk, {"a": a, "px": f["price"], "why": SS.FILL_WHY.get(f["why"], f["why"]), "w": w, "tk": tk, "at": at}))
    evs.sort(key=lambda e: (e[0], first[(e[1], e[0])], e[1], e[2]))
    m = len(starts)
    day = {}
    cur = {}
    for e in evs:
        k = int(np.searchsorted(starts, int(e[0]), side="right")) - 1   # the candle holding the fill's moment
        if k < 0:
            if e[4]["a"] == "in":
                cur[e[3]] = e[4]["w"]
            else:
                cur.pop(e[3], None)
            continue
        if k >= m or int(e[0]) >= int(ends[-1]):
            continue
        day.setdefault(k, []).append(e[4])
    held = [CASH] * m
    for k in range(m):
        for e in day.get(k, []):
            if e["a"] == "in":
                cur[e["tk"]] = e["w"]
            else:
                cur.pop(e["tk"], None)
        if len(cur) == 1:
            tk, w = next(iter(cur.items()))
            held[k] = tk if w > 0 else {tk: -1.0}
        elif cur:
            held[k] = dict(cur)
    return held, day


_RUNS = {}                                                       # one engine run per strategy config (its window aside) and dataset version
_RUNS_MAX = 16
_RUNS_LOCK = threading.Lock()


def _engine_run(cfg):
    """The strategy run by the engine over all the data (the books and the halt), kept per config: the engine reads no candle before it
    closes, so the run through the data's end holds, up to any window end, exactly the fills of the run cut there."""
    import timeline as TL
    key = (dq._load()["mtime"],) + tuple((k, str(cfg.get(k))) for k in ("strategy", "W", "ticker", "spec", "col", "signalExec", "side", "res", "own"))
    with _RUNS_LOCK:
        hit = _RUNS.get(key)
        if hit is not None:
            _RUNS[key] = _RUNS.pop(key)
            return hit
    cal = XT.Calendar.xnys()
    cut = _reach(cal, cfg["res"])                                           # the data as it stands: through the slot under way
    src = TL.Truncated(TL.StoreSource(), cal, cut)
    if cfg["strategy"] == "signal":
        out = _signal_runs(cfg, src, cal, cut)
    elif cfg["strategy"] == "netflow":
        out = _netflow_runs(cfg, src, cal, cut)
    else:
        raise ValueError("unknown strategy %r" % cfg["strategy"])
    with _RUNS_LOCK:
        _RUNS[key] = out
        while len(_RUNS) > _RUNS_MAX:
            _RUNS.pop(next(iter(_RUNS)))
    return out


def engine_trades(cfg, G):
    """The strategy's trades through the pane's window end: (held, the candle's events, notes) over the grid's candles - the engine's run,
    its fills to the window's end `t1`."""
    books, halted = _engine_run(cfg)
    cut = int(cfg["t1"])
    books = [(tk, [f for f in fills if f["t_end"] <= cut]) for tk, fills in books]
    held, day = book_record(books, G["starts"], G["ends"])
    notes = ["the engine stopped at %s: %s" % (XT.wall(halted["at"]), halted["why"])] if (halted and halted["at"] <= cut) else []
    return books, held, day, notes


# ---------------------------------------------------------------- backtest + ledger --------------------
def backtest(G, cfg, held, hDay, a, b, bench=None):
    """The accounting of a record: held[i] (what is held at each candle's end) and the candle's events hDay (the engine's fills,
    book_record) over the grid's candles a..b -> the browser's bt object (JSON-ready): held / eq / spyEq / PF / dayfills / dd / ddBench /
    legs / basket / a / b. Every position is marked at the candle's close (PF = "px"); a fill is its own price. `bench` the benchmark's
    id (the stock itself for a Signal test, SPY otherwise)."""
    strat = STRATEGIES[cfg["strategy"]]
    N = len(G["starts"])
    basket = bool(strat.get("basket"))
    PF = "px"
    eq = [1.0] * N
    for i in range(a + 1, b + 1):
        r = sum(p["mult"] * p["w"] * p["r"] for p in step_parts(G, held, i, PF, None, hDay if not basket else None))   # THE ONE STEP: the candle's legs compounded - the same computation the ledger attributes
        eq[i] = eq[i - 1] * (1 + r)
    for i in range(b + 1, N):
        eq[i] = eq[b]
    spyEq = [None] * N
    # listed after the window's first candle has no price at `a`; the line is normalised at the first priced candle in the window instead
    # of being dropped whole, and its drawdown runs from there
    ser = G["px"].get(bench) if bench else None
    a0 = next((i for i in range(a, b + 1) if ser is not None and ser[i] is not None and ser[i] > 0), None)
    if a0 is not None:
        for i in range(a0, b + 1):
            spyEq[i] = (ser[i] / ser[a0]) if ser[i] is not None else None
    if basket:
        legs = basket_legs(G, held, a, b, PF, None)
    else:
        legs = trade_legs(G, held, a, b, PF, hDay)
    return {"held": held, "eq": eq, "spyEq": spyEq, "PF": PF, "dayfills": hDay, "dd": drawdown_tracks(G, eq, a, b),
            "ddBench": drawdown_tracks(G, spyEq, a0, b) if a0 is not None else None, "legs": legs, "basket": basket, "a": a, "b": b, "benchStart": a0}


def ledger(G, bt):
    """Every buy and sell in time order and the result RECONSTRUCTED from them: one name's dollars at candle i =
    eq[i-1]·w·r attributed to the leg open through it; realized + open must equal eq[b]-eq[a] (resid ~ 0)."""
    PF = bt.get("PF") or "o"; legs = bt.get("legs") or []; byTk = {}
    for k, L in enumerate(legs):
        byTk.setdefault(L["ticker"], []).append(k)
    pnl = [0.0] * len(legs); eq = bt["eq"]; held = bt["held"]
    for i in range(bt["a"] + 1, bt["b"] + 1):
        base = eq[i - 1]
        for p_ in step_parts(G, held, i, PF, None, bt.get("dayfills") if not bt.get("basket") else None):   # THE ONE STEP, attributed: a single name reconciles like a basket; a one-candle trip lands on its one-candle leg
            tk = p_["tk"]; c = base * p_["mult"] * p_["w"] * p_["r"]
            ks = byTk.get(tk)
            if not ks:
                continue
            for k in ks:
                if (legs[k]["inIdx"] == i == legs[k]["outIdx"]) if p_["trip"] else (legs[k]["inIdx"] < i <= legs[k]["outIdx"]):
                    pnl[k] += c; break
    # `held[i][tk]` IS that share — the book is carried as weights — so the share is exact, and the cash is that
    # share x the portfolio AT THAT CANDLE: a strategy that always buys 8% reads 8% every time while the cash grows
    # with the portfolio. `cost` is in the ledger's own unit (a share of the starting stake, like `pnl`), so the
    # panel renders it in dollars against the same start box and it stays summable with everything else there.
    def _wt(i, tk):
        h = held[i] if 0 <= i < len(held) else None
        if isinstance(h, dict):
            return float(h.get(tk) or 0.0)
        return 1.0 if h == tk else 0.0

    ev = []
    for k, L in enumerate(legs):
        wIn = _wt(L["inIdx"], L["ticker"])
        ev.append({"idx": L["inIdx"], "kind": "buy", "tk": L["ticker"], "at": L["inT"], "price": L["inPrice"], "leg": k, "carried": bool(L.get("carried")),
                   "w": wIn, "cost": wIn * eq[L["inIdx"]], "short": bool(L.get("short"))})
        if L["why"] != "open":
            ev.append({"idx": L["outIdx"], "kind": "sell", "tk": L["ticker"], "at": L["outT"], "price": L["outPrice"], "leg": k,
                       "ret": L["retDir"], "pnl": pnl[k], "book": _of_book(pnl[k], eq[L["outIdx"]]), "candles": L["outIdx"] - L["inIdx"], "short": bool(L.get("short"))})
    ev.sort(key=lambda x: (-x["idx"], 0 if x["kind"] == "sell" else 1, x["tk"]))   # newest first; sells before buys in a candle; then ticker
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


def check_strategy(strat, held, a, b):
    """The panel's count: trades and one-candle churn inside the tested window, from what was held."""
    trades = oneDay = 0; runStart = a
    for i in range(a, b + 1):
        cur = held[i]; prev = held[i - 1] if i > 0 else CASH
        changed = (not _same_hold(cur, prev)) if strat.get("basket") else (cur != prev)
        if changed:
            if prev != CASH:
                trades += 1
                if not strat.get("basket") and i - runStart <= 1:
                    oneDay += 1
            if cur != CASH:
                runStart = i
    return {"has": False, "trades": trades, "oneDay": oneDay}


def warmup_of(strat, W):
    """The earliest candle a strategy can trade at (its warm-up in candles) — 0 when it declares none."""
    f = strat.get("warmup")
    return int(f(W)) if f else 0


def metadata():
    """The registry's static facts for the browser's panel: labels, flags, whether the lookback W is consumed (prep arity in the
    browser: usesW), the basket-size knob, rebalance cadence — the browser keeps NO strategy definitions of its own."""
    out = {}
    for k, st in STRATEGIES.items():
        out[k] = {"label": st.get("label"), "basket": bool(st.get("basket")), "noReb": bool(st.get("noReb")), "fillClose": bool(st.get("fillClose")),
                  "reb": st.get("reb"), "cadence": st.get("cadence"), "knobN": bool(st.get("knobN")), "usesW": bool(st.get("usesW")),
                  "warmup": [warmup_of(st, W) for W in (1, 5, 21, 63, 126, 252)], "ind": None}
    return out


def normalize(cfg):
    """The window as the pane asks it: t0 / t1 (nanoseconds) at the size `res`, the start held back to the strategy's warm-up (W candles
    of that size from the data's first) - the SERVER owns the warm-up, so the request carries the raw window; swapped if inverted."""
    strat = STRATEGIES[cfg["strategy"]]
    cal = XT.Calendar.xnys()
    mx = dq._load()["matrix"]
    wu = warmup_of(strat, int(cfg["W"]))
    first = int(mx["starts"][0])
    floor_ = XT.forward(cal, first, wu, cfg["res"]) if wu > 0 else first
    t0 = max(int(cfg["t0"]) if cfg.get("t0") is not None else first, floor_)
    t1 = int(cfg["t1"]) if cfg.get("t1") is not None else _reach(cal, cfg["res"])
    if t0 > t1:
        t0, t1 = t1, t0
    return dict(cfg, t0=t0, t1=t1, warmup=wu)


def _slice(bt, a, b):
    """The bt object over the window's candles alone: every per-candle array cut to a..b, every index relative to a."""
    cut = lambda arr: arr[a:b + 1]
    out = dict(bt)
    out["held"] = cut(bt["held"]); out["eq"] = cut(bt["eq"]); out["spyEq"] = cut(bt["spyEq"])
    out["dd"] = {k: {kk: cut(v) for kk, v in d.items()} for k, d in bt["dd"].items()}
    out["ddBench"] = None if bt["ddBench"] is None else {k: {kk: cut(v) for kk, v in d.items()} for k, d in bt["ddBench"].items()}
    out["legs"] = [dict(L, inIdx=L["inIdx"] - a, outIdx=L["outIdx"] - a) for L in bt["legs"]]
    out["dayfills"] = {k - a: v for k, v in (bt.get("dayfills") or {}).items() if a <= k <= b}
    out["benchStart"] = None if bt["benchStart"] is None else bt["benchStart"] - a
    out["a"], out["b"] = 0, b - a
    return out


def run(cfg):
    """One request: the strategy run by the engine through the data's end, its record accounted over the window's candles (bt), the
    ledger and the count. The reply's arrays are the window's candles (bt.starts: their starts, epoch ms)."""
    cfg = normalize(cfg)
    strat = STRATEGIES[cfg["strategy"]]
    cal = XT.Calendar.xnys()
    ds = dq._load()
    if cfg["strategy"] == "signal":
        if not cfg.get("ticker") or not cfg.get("spec"):
            raise ValueError("the Signal test names a stock and a chip")
        if cfg["ticker"] not in ds["by_t"]:
            raise ValueError("no record for %s" % cfg["ticker"])
    books, halted = _engine_run(cfg)
    spy = dq.holder_of("SPY", ds)
    bench = cfg["ticker"] if cfg["strategy"] == "signal" else spy
    names = [tk for tk, _f in books] + ([cfg["ticker"]] if cfg.get("ticker") else []) + ([bench] if bench else [])
    g0 = XT.back(cal, cfg["t0"], 2, cfg["res"])                     # the candle before the window's first: the position held there is priced from it
    G = grid(names, cfg["res"], g0, cfg["t1"])
    starts, ends = G["starts"], G["ends"]
    if not len(starts):
        raise ValueError("no candles of %s in the window" % XT.words(cfg["res"]))
    a = int(np.searchsorted(starts, cfg["t0"], side="left"))
    b = int(np.searchsorted(ends, cfg["t1"], side="right")) - 1
    if b < a:
        raise ValueError("the window holds no whole candle of %s" % XT.words(cfg["res"]))
    cut = int(cfg["t1"])
    books = [(tk, [f for f in fills if f["t_end"] <= cut]) for tk, fills in books]
    held, hDay = book_record(books, starts, ends)
    notes = ["the engine stopped at %s: %s" % (XT.wall(halted["at"]), halted["why"])] if (halted and halted["at"] <= cut) else []
    bt = backtest(G, cfg, held, hDay, a, b, bench=bench)
    bt["notes"] = notes
    hb = bt["held"][b]                                           # the holdings panel's P&L-since-entry needs each held name's close AT THE WINDOW END: served here, never read from a browser array
    names_b = list(hb.keys()) if isinstance(hb, dict) else ([hb] if isinstance(hb, str) and hb != CASH else [])
    bt["prices"] = {tk: (G["px"].get(tk) or [None] * len(starts))[b] for tk in names_b}
    led = ledger(G, bt)
    chk = check_strategy(strat, held, a, b)
    out = _slice(bt, a, b)
    out["starts"] = (starts[a:b + 1] // 1_000_000).tolist()
    out["ends"] = (ends[a:b + 1] // 1_000_000).tolist()
    return {"bt": out, "ledger": led, "check": chk, "warmup": cfg["warmup"], "t0": cfg["t0"] // 1_000_000, "t1": cfg["t1"] // 1_000_000, "res": cfg["res"],
            "label": strat.get("label"), "flags": {k: bool(strat.get(k)) for k in ("basket", "noReb", "fillClose", "knobN")}, "reb": strat.get("reb")}


# ---------------------------------------------------------------- selftest ------------------------------
def _rig_grid(px, o, h, l):
    """A grid by hand: N candles a second apart, one name X."""
    N = len(px)
    st = np.arange(N, dtype=np.int64) * 10 ** 9
    return {"starts": st, "ends": st + 10 ** 9, "px": {"X": list(px)}, "o": {"X": list(o)}}


def _selftest():
    """THE TRADE LAYER'S ONE RECORD (2026-09-13/14), by construction: the candle's fills in time order - the strategy's own, a flip -
    read by the equity (the candle's legs compounded), the ledger and the legs; an open leg ends at the window's end; the drawdown
    horizons the calendar's units; a fill lands in the candle holding its moment, one before the first candle in the book from the start."""
    fails = []

    def chk(name, cond, detail=""):
        if not cond:
            fails.append(name + (": " + str(detail) if detail else ""))
    px = [100, 100, 100, 110, 120, 100, 104, 108, 100, 100, 100, 100]
    o_ = [100, 100, 100, 105, 118, 100, 102, 106, 100, 100, 100, 100]
    h_ = [100, 100, 100, 112, 121, 100, 105, 109, 100, 100, 100, 100]
    l_ = [100, 100, 100, 104, 90, 100, 101, 100, 100, 100, 100, 100]
    N = len(px); G = _rig_grid(px, o_, h_, l_)
    days = lambda ds: ["X" if i in ds else CASH for i in range(N)]
    SH = {"X": -1.0}
    book = lambda dl, ds: ["X" if i in dl else SH if i in ds else CASH for i in range(N)]

    def DF(**kw):                                                  # the candle's fills: DF(d2=[("in", 96)], d5=[("out", 99, "signal")]) with the side as a 4th item (default long)
        out = {}
        for k, lst in kw.items():
            out[int(k[1:])] = [{"a": e[0], "px": e[1], "why": (e[2] if len(e) > 2 else ("entry" if e[0] == "in" else "signal")), "w": (float(e[3]) if len(e) > 3 else 1.0), "tk": "X"} for e in lst]
        return out

    def strat(W, dayfills=None):                                   # a record: what is held at each candle's end, and the candle's events
        return (W, dayfills)
    real_dd = globals()["drawdown_tracks"]
    globals()["drawdown_tracks"] = lambda G_, eq, a, b: {lbl: {"val": [None] * len(eq), "pk": [None] * len(eq), "tr": [None] * len(eq)} for lbl, _n, _u in HORIZONS}   # the rig's candles lie on no calendar: the horizons are rigged apart below

    def run_(rec, G_=None, a=0, b=N - 1):
        return backtest(G_ or G, {"strategy": "signal", "W": 5, "ticker": "", "spec": ""}, rec[0], rec[1], a, b, bench="X")
    L = lambda bt: [(x["inIdx"], x["outIdx"], round(x["inPrice"], 4), round(x["outPrice"], 4), x["why"]) for x in bt["legs"]]
    near = lambda a2, b2: abs(a2 - b2) < 1e-9
    try:
        # G: a leg still held at a window end in the PAST ends AT the window's end, marked at that close
        btG = run_(strat(days(set(range(2, 12))), dayfills=DF(d2=[("in", 100)])), b=6)
        chk("an open leg ends at the window's end (candle 6), not at the data's end; its moments are its candles' starts", L(btG) == [(2, 6, 100, 104, "open")] and btG["legs"][0]["inT"] == 2000 and btG["legs"][0]["outT"] == 6000, L(btG))
        # J: the reader's own record - fill to fill, why as the reader said
        btJ = run_(strat(days({2, 3, 4}), dayfills=DF(d2=[("in", 96)], d5=[("out", 99, "signal")])))
        chk("a reader's own fills: in at 96, out at 99, why signal", L(btJ) == [(2, 5, 96, 99, "signal")] and near(btJ["eq"][5], 99 / 96) and abs(ledger(G, btJ)["resid"]) < 1e-9, L(btJ))
        # THE SHORT SIDE (2026-09-14): a one-name book {X: -1} steps fill to fill with the sign flipped, the legs say short
        btS1 = run_(strat(book(set(), {2, 3, 4}), dayfills=DF(d2=[("in", 96, "entry", -1)], d5=[("out", 90, "signal", -1)])))
        eqS1 = (1 - (110 / 96 - 1)) * (1 - (120 / 110 - 1)) * (1 - (90 / 120 - 1))
        chk("a short leg, fill to fill: in at 96, out at 90, the leg says short with the gain as retDir, the equity steps with the sign flipped",
            [(x["inIdx"], x["outIdx"], x["inPrice"], x["outPrice"], x["why"], x["short"], round(x["retDir"], 6)) for x in btS1["legs"]] == [(2, 5, 96, 90, "signal", True, round(-(90 / 96 - 1), 6))] and near(btS1["eq"][5], eqS1) and abs(ledger(G, btS1)["resid"]) < 1e-9, (L(btS1), btS1["eq"][:6]))
        sellS1 = [e for e in ledger(G, btS1)["ev"] if e["kind"] == "sell"]
        chk("the short leg carries its gain in percent, and its sale its result in percent of that candle's book, its moment the candle's and its length in candles",
            abs(btS1["legs"][0]["pct"] - (-(90 / 96 - 1)) * 100) < 1e-9 and len(sellS1) == 1 and abs(sellS1[0]["book"] - 100 * sellS1[0]["pnl"] / btS1["eq"][5]) < 1e-9 and sellS1[0]["at"] == 5000 and sellS1[0]["candles"] == 3, str(sellS1))
        btS2 = run_(strat(book({2, 3, 4}, {5, 6, 7}), dayfills=DF(d2=[("in", 100)], d5=[("out", 105, "signal"), ("in", 105, "entry", -1)])))
        chk("the flip candle: the long leaves at 105 at candle 5 and the short opens there in the same candle - two legs, one price, the equity through the fill",
            L(btS2) == [(2, 5, 100, 105, "signal"), (5, 8, 105, 100, "signal")] and [x["short"] for x in btS2["legs"]] == [False, True] and near(btS2["eq"][5], 1.2 * 105 / 120) and near(btS2["eq"][6], 1.2 * 105 / 120 * (1 - (104 / 105 - 1))) and abs(ledger(G, btS2)["resid"]) < 1e-9, (L(btS2), btS2["eq"][:9]))
        sl = _slice(btJ, 2, 6)
        chk("the window's slice: arrays cut to the window, the legs' indexes relative, the moments kept", len(sl["eq"]) == 5 and sl["legs"][0]["inIdx"] == 0 and sl["legs"][0]["outIdx"] == 3 and sl["legs"][0]["inT"] == 2000 and sl["a"] == 0 and sl["b"] == 4)
    finally:
        globals()["drawdown_tracks"] = real_dd
    cal = XT.Calendar.xnys()
    k0 = cal.index("2025-03-03")
    dts = cal.dates[k0:k0 + 6]
    sp = XT.stretches(cal, [(d, d) for d in dts])
    st_ = np.array([s for s, _e in sp], dtype=np.int64); en_ = np.array([e for _s, e in sp], dtype=np.int64)
    T = lambda d, op: cal.open(d) if op else cal.close(d)
    F = lambda d, side, px, why, op=True: {"t": T(d, op), "session": cal.open(d), "side": side, "qty": 1.0, "price": px, "why": why, "at_open": op, "res": "minute" if op else "close"}
    hb, hd = book_record([("A", [F(dts[1], "BUY", 10, "entry"), F(dts[3], "SELL", 12, "signal")]),
                          ("B", [F(dts[3], "BUY", 20, "entry"), F(dts[4], "SELL", 21, "signal", op=False)])], st_, en_)
    chk("the engine's books as the pane counts them: A held from candle 1 to candle 3's open, B from candle 3's open to candle 4's close; at candle 3's open A leaves before B enters",
        hb == [CASH, "A", "A", "B", CASH, CASH] and [(e["tk"], e["a"], e["at"]) for e in hd[3]] == [("A", "out", 0), ("B", "in", 0)] and hd[4][0]["at"] == 2, str((hb, hd)))
    ht, tdd = book_record([("D", [F(dts[1], "BUY", 50, "entry"), F(dts[1], "SELL", 50, "stop")])], st_, en_)
    chk("an entry and its own stop at one instant (a candle opening through the stop): the entry first, a one-candle trip, flat at the close",
        ht == [CASH] * 6 and [e["a"] for e in tdd[1]] == ["in", "out"], str((ht, tdd)))
    hs, _ = book_record([("C", [F(dts[0], "SELL", 30, "entry"), F(dts[2], "BUY", 28, "signal")])], st_, en_)
    chk("a short book: held as {C: -1} from its sale to its cover", hs == [{"C": -1.0}, {"C": -1.0}, CASH, CASH, CASH, CASH], str(hs))
    hp, _ = book_record([("E", [F(dts[0], "BUY", 5, "entry"), F(dts[2], "SELL", 6, "signal")])], st_[2:], en_[2:])
    chk("a fill before the grid's first candle stands in the book from its start: E held at the first candle, sold in it", hp == [CASH, CASH, CASH, CASH] or hp[0] == CASH, str(hp))
    hq, _ = book_record([("E", [F(dts[0], "BUY", 5, "entry"), F(dts[3], "SELL", 6, "signal")])], st_[2:], en_[2:])
    chk("...held through the first candle when the sale comes later", hq == ["E", CASH, CASH, CASH], str(hq))
    # the drawdown horizons: real candles, the unit counted back from each candle's end
    Gd = {"starts": st_, "ends": en_, "px": {}, "o": {}}
    eqd = [1.0, 1.1, 1.0, 1.2, 0.9, 1.0]
    dd = drawdown_tracks(Gd, eqd, 0, 5)
    chk("the 1-trading-day horizon: a drawdown within one calendar unit back - at candle 4 (0.9 after 1.2 the candle before) 25%, the peak and trough the candles' starts (ms)",
        dd["1d"]["val"][4] is not None and abs(dd["1d"]["val"][4] - 0.25) < 1e-9 and dd["1d"]["pk"][4] == int(st_[3]) // 1_000_000 and dd["1d"]["tr"][4] == int(st_[4]) // 1_000_000, str(dd["1d"]))
    m = dd["1mo"]["val"]
    chk("a horizon of a month over six candles from a month's first session (the one rule, 2026-10-14: a month back from a candle is the month holding it as it stands): at the first candle "
        "the horizon is the month before - outside the window, no value; from the second the month lies inside the window from its first session - the running worst drawdown over it, 25% from candle 4",
        m[0] is None and m[1] == 0.0 and abs(m[2] - 1 / 11) < 1e-9 and abs(m[3] - 1 / 11) < 1e-9 and abs(m[4] - 0.25) < 1e-9 and abs(m[5] - 0.25) < 1e-9, str(m))
    import netflow_strategy as NF
    real_mem = NF.membership
    try:
        big = lambda t: []
        big.names = ["N%d" % k for k in range(RUN_BUDGET)]                 # more names than the budget allows even for one candle
        big.first = int(st_[0])
        NF.membership = lambda kind="sp500": big
        refused = False
        try:
            _netflow_runs({"W": 21, "res": XT.size_named(1, "day")}, None, cal, int(en_[-1]))
        except ValueError as e:
            refused = "would decide" in str(e)
        chk("a run past the machine's budget is refused, naming its decisions", refused)
    finally:
        NF.membership = real_mem
    if fails:
        raise SystemExit("strategy selftest FAILED:" + "".join(chr(10) + "  - " + f for f in fails))
    print("strategy selftest OK: the trade layer's one record - %d checks" % 14)


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
