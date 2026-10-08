"""THE STRATEGY PANE'S RESULT (L3): the browser names a strategy and its knobs, the server returns the `bt` object (held / equity /
legs / drawdowns) and the ledger reconstructed FROM the legs; the panel and the chart draw it and compute nothing
([[server-computes-client-renders]]).

THE TRADES ARE THE ENGINE'S (2026-10-03, engine step 5): every fill the pane shows is the matcher's, from a strategy the engine ran - the
Signal test's strategy chip (a swing strategy or the buy / sell rules, at the chart's candle size: library/swing_strategy.py,
library/rule_strategy.py), its plain indicator held while above zero (library/signal_strategy.py), Net-flow follow over the index's
members (library/netflow_strategy.py, simulate.run_many). The run reaches the pane's window end and no further (the data cut there).
Everything after is accounting from those fills: what the book holds at each close, the equity stepping fill to fill and close to
close (one name at a time: weight 1 long, -1 short), the legs, the ledger (realized + open = the equity's move, resid ~ 0), the
drawdowns, the stock itself or SPY beside it.

  universe(kind, floor), raw_rec(tk)   the S&P point-in-time slice and one name's full record (also read by comove, film, the studies)
  run(cfg)                             one request: the engine's fills -> bt, ledger, check
"""

import math
import threading
from collections import OrderedDict
from pathlib import Path

import candles as _c
import dataset_query as dq

CASH = "$CASH"
HORIZONS = [("1d", 1), ("1mo", 21), ("3mo", 63), ("6mo", 126), ("1y", 252), ("2y", 504), ("5y", 1260)]
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- the universe matrix -------------------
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
    """The RAW (unmasked, full-history) record of one ticker — what the chart draws; None if unknown."""
    ds = dq._load()
    m = _c._rec(ds, tk)
    return _rec_of(ds, m, None) if m is not None else None


def universe(kind="sp500", floor=dq.FLOOR):
    """The engine's inputs, mirroring the browser's _decodeSlice of /universe?set=<kind> + /series?tickers=SPY,RSP:
    {dates, stocks: [rec], INSTR: {t: rec}, spy: rec|None} where rec = {t, name, sector, gics, sic, shares, eps,
    earn, first, last, px, o, h, l, vol, vw, mfm} — full-calendar Python lists (None outside the mask), values
    = stored int / scale (the same double the browser gets). Cached per dataset mtime."""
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


# ---------------------------------------------------------------- series helpers ----------------------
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


def _at_of(inst, i, px, why, PF=None):
    """WHEN in the day a fill happened, as far as a daily bar can say: 0 = at the open (the first print), 1 = a level inside the
    day, 2 = at the close (the last print). A price equal to the open is the open; a time exit is the close; a strategy priced at
    PF is the open or the close by PF."""
    if why == "time":
        return 2
    if PF is not None:
        return 0 if PF == "o" else 2
    o = inst["o"][i] if (inst is not None and inst.get("o") is not None) else None
    return 0 if (o is not None and abs(px - o) < 1e-12) else 1


def day_events(INSTR, held, i, PF, hDay):
    """THE DAY'S EVENTS of the one name on day i, in time order: the strategy's own fills (hDay) and, for a strategy without a
    fills record, its transitions priced at PF - an "out" of what was held at i-1 when the book changed, an "in" of what is held
    at i when the book changed. Each event: {a: "in"|"out", px, why, w, at} (at = 0 open / 1 level / 2 close). One reader for
    the equity, the ledger and the legs."""
    evs = [dict(e) for e in (hDay.get(i) if hDay else None) or []]
    n0, w0 = _one_name(held[i - 1] if i >= 1 else CASH); n1, w1 = _one_name(held[i])
    changed = (n0, w0) != (n1, w1)
    for e in evs:
        if "at" not in e:
            e["at"] = _at_of(INSTR.get(e.get("tk") or n0 or n1), i, e["px"], e["why"])
    if n0 is not None and changed and not any(e["a"] == "out" for e in evs):
        s = INSTR.get(n0); px = _pf(s, PF, i)
        if px is not None:
            evs.insert(0, {"a": "out", "px": px, "why": "signal", "w": w0, "at": 0 if PF == "o" else 2, "tk": n0})
    if n1 is not None and changed and not any(e["a"] == "in" for e in evs):
        s = INSTR.get(n1); px = _pf(s, PF, i)
        if px is not None:
            evs.append({"a": "in", "px": px, "why": "entry", "w": w1, "at": 0 if PF == "o" else 2, "tk": n1})
    for e in evs:
        if not e.get("tk"):
            e["tk"] = n0 or n1
    return evs


def _start_price(INSTR, held, i, PF, hDay):
    """The price the position held at day i-1's close stands at when day i opens: its entry fill if it was opened on day i-1
    (the last event of that day an "in"), else day i-1's price."""
    n0, w0 = _one_name(held[i - 1])
    s = INSTR.get(n0)
    evs = (hDay.get(i - 1) if hDay else None) or []
    if evs and evs[-1]["a"] == "in":
        return evs[-1]["px"]
    if i - 1 >= 0 and (i - 1 == 0 or _one_name(held[i - 2]) != (n0, w0)):   # opened on day i-1 without a fills record: at that day's price
        return _pf(s, PF, i - 1)
    return _pf(s, PF, i - 1)


def step_parts(INSTR, held, i, PF, hFills=None, hDay=None):
    """THE ONE STEP (2026-09-13/14): the day-i return of the book as parts [{tk, w, r, mult, trip}] - the equity compounds
    sum(mult x w x r) (= the day's legs compounded), the ledger attributes each part to its leg; one computation, two readers.
    A single name walks THE DAY'S EVENTS: the position from the previous close (from its entry fill if it was opened yesterday)
    to its exit fill or to today's price; a position opened and closed today is a TRIP (r from fill to fill, mult = what came
    before it that day); a position opened today and still held steps tomorrow from its fill. A basket steps price to price, a
    ladder's stop fill (hFills) standing in for the day's price."""
    h0 = held[i - 1]; h1 = held[i]
    single = hDay is not None or (isinstance(h0, str) and h0 != CASH) or (isinstance(h1, str) and h1 != CASH)   # CASH is a string too: a basket in cash is still a basket
    if single:
        evs = day_events(INSTR, held, i, PF, hDay)
        n0, w0 = _one_name(h0)
        parts = []; mult = 1.0
        cur = None
        if n0 is not None:
            cur = {"tk": n0, "w": w0, "pa": _start_price(INSTR, held, i, PF, hDay), "before": True}
        for e in evs:
            if e["a"] == "out":
                if cur is not None and cur["pa"] is not None and cur["pa"] > 0 and e["px"] is not None:
                    r = e["px"] / cur["pa"] - 1
                    parts.append({"tk": cur["tk"], "w": cur["w"], "r": r, "mult": mult, "trip": not cur["before"]}); mult *= 1 + cur["w"] * r
                cur = None
            else:
                cur = {"tk": e["tk"], "w": e["w"], "pa": e["px"], "before": False}
        if cur is not None and cur["before"]:                  # still held at the close: to today's price
            s = INSTR.get(cur["tk"]); pb = _pf(s, PF, i)
            if cur["pa"] is not None and cur["pa"] > 0 and pb is not None:
                parts.append({"tk": cur["tk"], "w": cur["w"], "r": pb / cur["pa"] - 1, "mult": mult, "trip": False})
        return parts
    if h0 == CASH or h0 is None:
        return []
    fd = hFills.get(i) if hFills else None
    out = []
    for tk, w in h0.items():
        s = INSTR.get(tk); pa = _pf(s, PF, i - 1)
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
    """A sale's result in percent of the book it was made from (the equity that day), served (2026-10-03 - the page divided it); None
    without a book."""
    return (100 * pnl / eq) if (eq is not None and eq > 0) else None


def trade_legs(U, held, a, b, PF, hDay=None):
    """The legs of a single-name book over [a, b] from THE DAY'S EVENTS (2026-09-14): an "in" opens a leg at its fill, the next
    "out" closes it at its fill on its own day - the same day for a same-day stop-out (a one-day leg); a position held at `a`
    from before the window starts there at that day's price; a leg still held at b ends AT b, marked at b's close, why "open".
    Each leg: ticker, in/out day + date + price, ret, why ("signal" | "stop" | "time" | "open"), short, retDir (the gain), pct (the gain in percent)."""
    dates, INSTR = U["dates"], U["INSTR"]; legs = []
    n0, w0 = _one_name(held[a])
    cur = None
    if n0 is not None:
        evs_a = [e for e in day_events(INSTR, held, a, PF, hDay) if e["a"] == "in"]
        cur = {"tk": n0, "w": w0, "i": a, "p": evs_a[-1]["px"] if evs_a else _pf(INSTR.get(n0), PF, a)}
    def close(i, px, why):
        L = cur; inP, outP = L["p"], px; short = L["w"] < 0
        ret = (outP / inP - 1) if (inP and outP and inP > 0) else None
        legs.append(_with_gain({"ticker": L["tk"], "inIdx": L["i"], "inDate": dates[L["i"]], "inPrice": inP, "outIdx": i, "outDate": dates[i], "outPrice": outP,
                                "ret": ret, "why": why, "short": short}))
    for i in range(a + 1, b + 1):
        for e in day_events(INSTR, held, i, PF, hDay):
            if e["a"] == "out":
                if cur is not None:
                    close(i, e["px"], e["why"]); cur = None
            else:
                cur = {"tk": e["tk"], "w": e["w"], "i": i, "p": e["px"]}
    if cur is not None:
        s = INSTR.get(cur["tk"]); px = (s["px"][b] if s["px"][b] is not None else _pf(s, PF, b)) if s is not None else None
        close(b, px, "open")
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
                legs.append(_with_gain({"ticker": tk, "inIdx": st, "inDate": dates[st], "inPrice": inP, "outIdx": b if isEnd else i, "outDate": dates[b if isEnd else i], "outPrice": outP,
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


def _res_of(res):
    """The pane's candle size as the engine names it: 1D, 1W, 1M or <n>m (the chart's 1h is 60m)."""
    import candle_strategy as _cs
    return _cs.engine_res(res or "1D")


def _signal_runs(cfg, src, cal, end):
    """The Signal test's books: [(ticker, fills)], one per matcher book the engine ran, and the run's halt (or None)."""
    import indicators as I
    import engine_chart as _ec
    import signal_strategy as SI
    tk, spec, col = cfg["ticker"], cfg["spec"], cfg.get("col") or cfg["spec"]
    if cfg.get("own"):
        raise ValueError("the engine trades a security's own prices - a signal read through an own-moves lens is not written for it yet")
    res = _res_of(cfg.get("res"))
    since = cfg.get("since") if res not in ("1D", "1W", "1M") else None      # an intraday run starts where the chart's series starts
    if res not in ("1D", "1W", "1M") and not since:
        raise ValueError("an intraday Signal test starts where the chart's series starts - none was named")
    if spec.startswith("rule:"):
        import rule_strategy as RS
        rule, ex = _ec.split_rule(spec, res)
        runs = RS.run_rule(tk, rule, src, cal, execution=ex, res=res, start=since, end=end, since=since)
    elif _engine_strategy(spec):
        import swing_strategy as SS
        base, _costs = I.split_costs(I.split_deriv(spec)[0])
        base, ex = _ec.split_execution(base)
        if ex is None:
            raise ValueError("a strategy states its entry, exits, stop and unclear minute: %r has none" % spec)
        name, ps, _unit = I.parse_spec(base)
        runs = SS.run_swing(tk, name, ps, src, cal, execution=ex, res=res, start=since, end=end, since=since)
    else:
        import execution as E
        kind = "at_close" if cfg.get("signalExec") == "close" else "next_open"
        r = SI.run_hold(tk, spec, col, cfg.get("side") or "long", src, cal, execution=E.Execution(kind, kind), res=res, start=since, end=end, since=since)
        return [(tk, r.fills)], r.halted
    halted = next((r["result"].halted for r in runs if r["result"].halted), None)
    return [(tk, r["result"].fills) for r in runs], halted


def _netflow_runs(cfg, src, cal, end):
    """Net-flow follow's books: [(ticker, fills)] for every member it traded, and the run's halt (or None)."""
    import derivations
    import netflow_strategy as NF
    r = NF.run_netflow(int(cfg["W"]), src, cal, end=end, progress=lambda k, n: derivations.tick(k, n) if k % 64 == 0 else None)
    return list(r.fills.items()), r.halted


def book_record(books, dates, cal):
    """THE TRADES AS THE PANE COUNTS THEM: the engine's books [(ticker, fills)] - each a book of one unit, long or short - in time order:
    inside a book the matcher's own order (an entry and the stop it carries can fill at one instant, the entry first); between books at
    one instant, the book whose first fill there closes before the one that opens (a stock sold at an open before another is bought
    there) -> held[i] (what is held at day i's close: CASH, a ticker (long) or {ticker: -1.0} (short)) and the day's events
    {i: [{a: in | out, px, why, w, tk, at}]} (at: 0 the open, 1 inside the day, 2 the close)."""
    import swing_strategy as SS
    k_of = {d: k for k, d in enumerate(dates)}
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
                raise ValueError("%s %s: a fill of %s that neither opens nor closes the position (%s -> %s)" % (tk, f["session"], f["qty"], before, after))
            pos = after
            at = 0 if f.get("at_open") else 2 if f.get("res") == "close" else 1
            first.setdefault((bi, f["t"]), 0 if a == "out" else 1)
            evs.append((f["t"], bi, len(evs), tk, {"a": a, "px": f["price"], "why": SS.FILL_WHY.get(f["why"], f["why"]), "w": w, "tk": tk, "at": at}, f["session"]))
    evs.sort(key=lambda e: (e[0], first[(e[1], e[0])], e[1], e[2]))
    day = {}
    for e in evs:
        if e[5] not in k_of:
            raise ValueError("%s: a fill on %s, a session the history does not hold" % (e[3], e[5]))
        day.setdefault(k_of[e[5]], []).append(e[4])
    held = [CASH] * len(dates)
    cur = {}
    for k in range(len(dates)):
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


def _engine_run(cfg, dates):
    """The strategy run by the engine over all the data (the books and the halt), kept per config: the engine reads no candle before it
    closes, so the run through the data's end holds, up to any window end, exactly the fills of the run cut there."""
    import exchange_time as XT
    import timeline as TL
    key = (dq._load()["mtime"],) + tuple((k, str(cfg.get(k))) for k in ("strategy", "W", "ticker", "spec", "col", "signalExec", "side", "res", "since", "own"))
    with _RUNS_LOCK:
        hit = _RUNS.get(key)
        if hit is not None:
            _RUNS[key] = _RUNS.pop(key)
            return hit
    cal = XT.Calendar.xnys()
    end = dates[-1]
    src = TL.Truncated(TL.StoreSource(), cal, cal.close(end))
    if cfg["strategy"] == "signal":
        out = _signal_runs(cfg, src, cal, end)
    elif cfg["strategy"] == "netflow":
        out = _netflow_runs(cfg, src, cal, end)
    else:
        raise ValueError("unknown strategy %r" % cfg["strategy"])
    with _RUNS_LOCK:
        _RUNS[key] = out
        while len(_RUNS) > _RUNS_MAX:
            _RUNS.pop(next(iter(_RUNS)))
    return out


def engine_trades(cfg, U):
    """The strategy's trades through the pane's window end: (held, the day's events, notes) - the engine's run, its fills to that close."""
    import exchange_time as XT
    cal = XT.Calendar.xnys()
    dates = U["dates"]
    end = dates[int(cfg["b"])]
    books, halted = _engine_run(cfg, dates)
    cut = cal.close(end)
    books = [(tk, [f for f in fills if f["t_end"] <= cut]) for tk, fills in books]
    held, day = book_record(books, dates, cal)
    notes = ["the engine stopped at %s: %s" % (XT.wall(halted["at"]), halted["why"])] if (halted and halted["at"] <= cut) else []
    return held, day, notes


# ---------------------------------------------------------------- backtest + ledger --------------------
def backtest(U, cfg, held, hDay):
    """The accounting of a record: held[i] (what is held at each close) and the day's events hDay (the engine's fills, book_record) over
    the window cfg a..b -> the browser's bt object (JSON-ready): held / eq / spyEq / PF / dayfills / dd / ddBench / legs / basket / a / b.
    Every position is marked at the close (PF = "px"); a fill is its own price."""
    strat = STRATEGIES[cfg["strategy"]]
    dates, INSTR = U["dates"], U["INSTR"]; N = len(dates)
    a, b = int(cfg["a"]), int(cfg["b"])
    basket = bool(strat.get("basket"))
    PF = "px"
    eq = [1.0] * N
    for i in range(a + 1, b + 1):
        r = sum(p["mult"] * p["w"] * p["r"] for p in step_parts(INSTR, held, i, PF, None, hDay if not basket else None))   # THE ONE STEP: the day's legs compounded - the same computation the ledger attributes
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
        ser = U["spy"][PF]
    else:
        ser = None
    a0 = next((i for i in range(a, b + 1) if ser is not None and ser[i] is not None and ser[i] > 0), None)
    if a0 is not None:
        for i in range(a0, b + 1):
            spyEq[i] = (ser[i] / ser[a0]) if ser[i] is not None else None
    if basket:
        legs = basket_legs(U, held, a, b, PF, None)
    else:
        legs = trade_legs(U, held, a, b, PF, hDay)
    return {"held": held, "eq": eq, "spyEq": spyEq, "PF": PF, "dayfills": hDay, "dd": drawdown_tracks(eq, a, b),
            "ddBench": drawdown_tracks(spyEq, a0, b) if a0 is not None else None, "legs": legs, "basket": basket, "a": a, "b": b, "benchStart": a0}


def ledger(U, bt):
    """Every buy and sell in time order and the result RECONSTRUCTED from them: one name's dollars on day i =
    eq[i-1]·w·r attributed to the leg open through it; realized + open must equal eq[b]-eq[a] (resid ~ 0)."""
    INSTR = U["INSTR"]
    PF = bt.get("PF") or "o"; legs = bt.get("legs") or []; byTk = {}
    for k, L in enumerate(legs):
        byTk.setdefault(L["ticker"], []).append(k)
    pnl = [0.0] * len(legs); eq = bt["eq"]; held = bt["held"]
    for i in range(bt["a"] + 1, bt["b"] + 1):
        base = eq[i - 1]
        for p_ in step_parts(INSTR, held, i, PF, None, bt.get("dayfills") if not bt.get("basket") else None):   # THE ONE STEP, attributed: a single name reconciles like a basket; a same-day trip lands on its one-day leg
            tk = p_["tk"]; c = base * p_["mult"] * p_["w"] * p_["r"]
            ks = byTk.get(tk)
            if not ks:
                continue
            for k in ks:
                if (legs[k]["inIdx"] == i == legs[k]["outIdx"]) if p_["trip"] else (legs[k]["inIdx"] < i <= legs[k]["outIdx"]):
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
    for k, L in enumerate(legs):
        wIn = _wt(L["inIdx"], L["ticker"])
        ev.append({"idx": L["inIdx"], "kind": "buy", "tk": L["ticker"], "date": L["inDate"], "price": L["inPrice"], "leg": k, "carried": bool(L.get("carried")),
                   "w": wIn, "cost": wIn * eq[L["inIdx"]], "short": bool(L.get("short"))})
        if L["why"] != "open":
            ev.append({"idx": L["outIdx"], "kind": "sell", "tk": L["ticker"], "date": L["outDate"], "price": L["outPrice"], "leg": k,
                       "ret": L["retDir"], "pnl": pnl[k], "book": _of_book(pnl[k], eq[L["outIdx"]]), "days": L["outIdx"] - L["inIdx"], "short": bool(L.get("short"))})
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


def check_strategy(U, strat, cfg, held):
    """The panel's count: trades and one-day churn inside the tested window, from what was held."""
    N = len(U["dates"])
    wA = max(0, int(cfg["a"])); wB = min(N - 1, int(cfg["b"]))
    trades = oneDay = 0; runStart = wA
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
    return {"has": False, "trades": trades, "oneDay": oneDay}


def warmup_of(strat, W):
    """The earliest day a strategy can trade (its warm-up in sessions) — 0 when it declares none."""
    f = strat.get("warmup")
    return int(f(W)) if f else 0


def metadata():
    """The registry's static facts for the browser's panel: labels, flags, whether the lookback W is consumed
    (prep arity in the browser: usesW), the basket-size knob, rebalance cadence — the browser keeps NO
    strategy definitions of its own."""
    out = {}
    for k, st in STRATEGIES.items():
        out[k] = {"label": st.get("label"), "basket": bool(st.get("basket")), "noReb": bool(st.get("noReb")), "fillClose": bool(st.get("fillClose")),
                  "reb": st.get("reb"), "cadence": st.get("cadence"), "knobN": bool(st.get("knobN")), "usesW": bool(st.get("usesW")),
                  "warmup": [warmup_of(st, W) for W in (1, 5, 21, 63, 126, 252)], "ind": None}
    return out


def normalize(cfg):
    """The browser's window rule: a = max(warmup, bktStart), b = max(warmup, bktEnd), swapped if inverted, both
    within the calendar — the SERVER owns the warm-up, so the request carries the raw slider values."""
    strat = STRATEGIES[cfg["strategy"]]
    N = len(dq._load()["dates"])
    wu = warmup_of(strat, int(cfg["W"]))
    a = max(wu, int(cfg["a"])); b = max(wu, int(cfg["b"]))
    a = min(a, N - 1); b = min(b, N - 1)
    if a > b:
        a, b = b, a
    return dict(cfg, a=a, b=b, warmup=wu)


def run(cfg):
    """One request: the strategy run by the engine through the window end, its record accounted (bt), the ledger and the count."""
    cfg = normalize(cfg)
    U = universe()
    strat = STRATEGIES[cfg["strategy"]]
    if cfg["strategy"] == "signal":
        if not cfg.get("ticker") or not cfg.get("spec"):
            raise ValueError("the Signal test names a stock and a chip")
        rr = raw_rec(cfg["ticker"])                                 # the tested name is priced on its RAW record (the chart's series), member or not
        if rr is None:
            raise ValueError("no record for %s" % cfg["ticker"])
        U = dict(U, INSTR=dict(U["INSTR"], **{cfg["ticker"]: rr}))
    held, hDay, notes = engine_trades(cfg, U)
    bt = backtest(U, cfg, held, hDay)
    bt["notes"] = notes
    hb = bt["held"][cfg["b"]]                                    # the holdings panel's P&L-since-entry needs each held name's close AT THE WINDOW END: served here (the engine's own matrix), never read from a browser array
    names = list(hb.keys()) if isinstance(hb, dict) else ([hb] if isinstance(hb, str) and hb != CASH else [])
    bt["prices"] = {tk: ((U["INSTR"].get(tk) or {}).get("px") or [None] * len(U["dates"]))[cfg["b"]] for tk in names}
    led = ledger(U, bt)
    chk = check_strategy(U, strat, cfg, held)
    return {"bt": bt, "ledger": led, "check": chk, "warmup": cfg["warmup"], "a": cfg["a"], "b": cfg["b"], "label": strat.get("label"),
            "flags": {k: bool(strat.get(k)) for k in ("basket", "noReb", "fillClose", "knobN")}, "reb": strat.get("reb")}


# ---------------------------------------------------------------- selftest ------------------------------
def _rig_universe(px, o, h, l):
    N = len(px); rec = {"t": "X", "px": list(px), "o": list(o), "h": list(h), "l": list(l)}
    return {"dates": ["d%02d" % i for i in range(N)], "stocks": [rec], "INSTR": {"X": rec}, "spy": None, "kind": "rig", "floor": 0.0}


def _selftest():
    """THE TRADE LAYER'S ONE RECORD (2026-09-13/14), by construction: the day's fills in time order - the strategy's own, a flip -
    read by the equity (the day's legs compounded), the ledger and the legs; an open leg ends at the window's end."""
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
    SH = {"X": -1.0}
    book = lambda dl, ds: ["X" if i in dl else SH if i in ds else CASH for i in range(N)]
    def DF(**kw):                                                  # the day's fills: DF(d2=[("in", 96)], d5=[("out", 99, "signal")]) with the side as a 4th item (default long)
        out = {}
        for k, lst in kw.items():
            out[int(k[1:])] = [{"a": e[0], "px": e[1], "why": (e[2] if len(e) > 2 else ("entry" if e[0] == "in" else "signal")), "w": (float(e[3]) if len(e) > 3 else 1.0), "tk": "X"} for e in lst]
        return out

    def strat(W, dayfills=None):                                   # a record: what is held at each close, and the day's events
        return (W, dayfills)

    def run_(rec, U_=None, a=0, b=N - 1):
        return backtest(U_ or U, {"strategy": "signal", "W": 5, "a": a, "b": b, "ticker": "", "spec": ""}, rec[0], rec[1])
    L = lambda bt: [(x["inIdx"], x["outIdx"], round(x["inPrice"], 4), round(x["outPrice"], 4), x["why"]) for x in bt["legs"]]
    near = lambda a2, b2: abs(a2 - b2) < 1e-9
    # G: a leg still held at a window end in the PAST ends AT the window's end, marked at that close
    btG = run_(strat(days(set(range(2, 12))), dayfills=DF(d2=[("in", 100)])), b=6)
    chk("an open leg ends at the window's end (day 6), not at the data's end", L(btG) == [(2, 6, 100, 104, "open")], L(btG))
    # J: the reader's own record - fill to fill, why as the reader said
    btJ = run_(strat(days({2, 3, 4}), dayfills=DF(d2=[("in", 96)], d5=[("out", 99, "signal")])))
    chk("a reader's own fills: in at 96, out at 99, why signal", L(btJ) == [(2, 5, 96, 99, "signal")] and near(btJ["eq"][5], 99 / 96) and abs(ledger(U, btJ)["resid"]) < 1e-9, L(btJ))
    # THE SHORT SIDE (2026-09-14): a one-name book {X: -1} steps fill to fill with the sign flipped, the legs say short
    btS1 = run_(strat(book(set(), {2, 3, 4}), dayfills=DF(d2=[("in", 96, "entry", -1)], d5=[("out", 90, "signal", -1)])))
    eqS1 = (1 - (110 / 96 - 1)) * (1 - (120 / 110 - 1)) * (1 - (90 / 120 - 1))
    chk("a short leg, fill to fill: in at 96, out at 90, the leg says short with the gain as retDir, the equity steps with the sign flipped",
        [(x["inIdx"], x["outIdx"], x["inPrice"], x["outPrice"], x["why"], x["short"], round(x["retDir"], 6)) for x in btS1["legs"]] == [(2, 5, 96, 90, "signal", True, round(-(90 / 96 - 1), 6))] and near(btS1["eq"][5], eqS1) and abs(ledger(U, btS1)["resid"]) < 1e-9, (L(btS1), btS1["eq"][:6]))
    sellS1 = [e for e in ledger(U, btS1)["ev"] if e["kind"] == "sell"]
    chk("the short leg carries its gain in percent, and its sale its result in percent of that day's book",
        abs(btS1["legs"][0]["pct"] - (-(90 / 96 - 1)) * 100) < 1e-9 and len(sellS1) == 1 and abs(sellS1[0]["book"] - 100 * sellS1[0]["pnl"] / btS1["eq"][5]) < 1e-9, str(sellS1))
    btS2 = run_(strat(book({2, 3, 4}, {5, 6, 7}), dayfills=DF(d2=[("in", 100)], d5=[("out", 105, "signal"), ("in", 105, "entry", -1)])))
    chk("the flip day: the long leaves at 105 on day 5 and the short opens there the same day - two legs, one price, the equity through the fill",
        L(btS2) == [(2, 5, 100, 105, "signal"), (5, 8, 105, 100, "signal")] and [x["short"] for x in btS2["legs"]] == [False, True] and near(btS2["eq"][5], 1.2 * 105 / 120) and near(btS2["eq"][6], 1.2 * 105 / 120 * (1 - (104 / 105 - 1))) and abs(ledger(U, btS2)["resid"]) < 1e-9, (L(btS2), btS2["eq"][:9]))
    import exchange_time as XT
    cal = XT.Calendar.xnys()
    k0 = cal.index("2025-03-03")
    dts = cal.dates[k0:k0 + 6]
    T = lambda d, op: cal.open(d) if op else cal.close(d)
    F = lambda d, side, px, why, op=True: {"t": T(d, op), "session": d, "side": side, "qty": 1.0, "price": px, "why": why, "at_open": op, "res": "minute" if op else "close"}
    hb, hd = book_record([("A", [F(dts[1], "BUY", 10, "entry"), F(dts[3], "SELL", 12, "signal")]),
                          ("B", [F(dts[3], "BUY", 20, "entry"), F(dts[4], "SELL", 21, "signal", op=False)])], dts, cal)
    chk("the engine's books as the pane counts them: A held from day 1 to day 3's open, B from day 3's open to day 4's close; at day 3's open A leaves before B enters",
        hb == [CASH, "A", "A", "B", CASH, CASH] and [(e["tk"], e["a"], e["at"]) for e in hd[3]] == [("A", "out", 0), ("B", "in", 0)] and hd[4][0]["at"] == 2, str((hb, hd)))
    ht, tdd = book_record([("D", [F(dts[1], "BUY", 50, "entry"), F(dts[1], "SELL", 50, "stop")])], dts, cal)
    chk("an entry and its own stop at one instant (a day opening through the stop): the entry first, a one-day trip, flat at the close",
        ht == [CASH] * 6 and [e["a"] for e in tdd[1]] == ["in", "out"], str((ht, tdd)))
    hs, _ = book_record([("C", [F(dts[0], "SELL", 30, "entry"), F(dts[2], "BUY", 28, "signal")])], dts, cal)
    chk("a short book: held as {C: -1} from its sale to its cover", hs == [{"C": -1.0}, {"C": -1.0}, CASH, CASH, CASH, CASH], str(hs))
    if fails:
        raise SystemExit("strategy selftest FAILED:" + "".join(chr(10) + "  - " + f for f in fails))
    print("strategy selftest OK: the trade layer's one record - %d checks" % 8)


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
