"""THE CHART'S STRATEGIES FROM THE ENGINE (2026-10-01, step 3): what a swing strategy chip draws on the price chart is the engine's run of
that strategy - its entry, exits, and where they apply the trailing stop's form and the unclear minute, stated in its spec
(`~x<entry>/<exit>[/<form>][/<unclear>]`, execution.py: a strategy states only the choices that apply to it), the orders
filled by the matcher on real minutes, the swings read only through the door. The chart shows the run AS OF THE VISIBLE END (the 2026-09-12
law): the engine is causal (proven: the full and the cut run agree up to the cut), so the run as of any bar IS the full run's beginning -
one run per chart, cut at the visible bar, never a second computation.

  split_execution(spec)   'swturnwigtrailwig:2,1b~xresting/resting/trailing/hit' -> ('swturnwigtrailwig:2,1b', Execution checked against the
                          strategy's own facts: its stop trails, its swings read a price known at the candle's end); no suffix -> (spec, None)
  text(execution)         the suffix
  chart(ticker, name, ps, execution, cands, res, i1)  -> {cols, marks, vlines, rects, meta} in the chart's bar space, like every chip

Run: python engine_chart.py"""
import sys
from collections import OrderedDict

import candle_strategy as CS
import execution as E
import readers as _rd
import swing_strategy as SS
import exchange_time as XT
import timeline as TL

SUFFIX = "~x"
_CACHE = OrderedDict()                                        # one engine run per chart: (ticker, spec, execution, res, since, last bar, data end) -> runs
_CACHE_MAX = 32


def split_execution(spec):
    if SUFFIX not in spec:
        return spec, None
    import indicators as I
    base, _, tail = spec.rpartition(SUFFIX)
    q = _rd.parse(I.parse_spec(base)[0])
    return base, E.parse(tail).check(trail=q["stop"] == "trail", end_input=q["basis"] in ("cl", "vw"))


def text(ex):
    return SUFFIX + ex.text()


UNIT_WORDS = {"atr": "\u00d7ATR", "wig": "\u00d7wiggle", "": "%", "pct": "%"}


def describe(spec):
    """A strategy's spec in words, as the chart's label says it: 'swing turn 2\u00d7wiggle \u00b7 trailing 0.5\u00d7wiggle \u2192 re-enter \u00b7
    buy at the next open \u00b7 exits resting at their levels \u00b7 stop replaced at each decision' - the execution's words only where stated."""
    import indicators as I
    base, ex = split_execution(spec)
    name, ps, _u = I.parse_spec(base)
    q = _rd.parse(name)
    k = ps[0] if ps else (2.0 if q["sunit"] else 3.0)
    uw = lambda u, w: UNIT_WORDS[u] + ("(%d)" % w if w else "")                      # a windowed wiggle says its window: 2x wiggle(63)
    parts = ["%s %g%s" % ("swing turn" if q["entry"] == "swturn" else "swing break", k, uw(q["sunit"], q["swin"]))]
    if q["side"] == "both":
        parts.append("bidirectional")
    elif q["side"] == "short":
        parts.append("short")
    if q["basis"] == "cl":
        parts.append("on closes")
    elif q["basis"] == "vw":
        parts.append("on VWAP")
    st = q["stop"]
    if st in ("trail", "fixed"):
        k2 = ps[1] if len(ps) > 1 else (5.0 if q["stunit"] == "pct" else 2.0)
        parts.append("%s %g%s%s" % ("trailing" if st == "trail" else "fixed", k2, uw(q["stunit"], q["stwin"]), " \u2192 re-enter" if q["re"] else ""))
    elif st == "swing":
        parts.append("last swing low" + (" \u2192 re-enter" if q["re"] else ""))
    elif st == "time":
        parts.append("time %d bars" % int(ps[1] if len(ps) > 1 else 10))
    if ex is None:
        parts.append("no execution stated")
    else:
        parts += ex.words()
    return " \u00b7 ".join(parts)


def _key_of_bar(c, res, nmin):
    if nmin:
        return int(c["t"] // 60000)
    if res in ("1W", "1M"):
        return XT.period(c.get("dateStart") or c["date"], res)
    return c["date"]


def _key_of_date(date, res):
    return XT.period(date, res) if res in ("1W", "1M") else date


def _runs(ticker, key, runner, cands, res, i1, source, cal, run_res=None, whole=False):
    """THE RUN AS OF THE VISIBLE END, one per chart (see the module head): the strategy run by `runner(source cut at the last settled
    candle's end, cal, its candle size, since, end)` over the chart's settled candles, cached by `key`. `run_res` (2026-10-06): the
    strategy decides at its own candle size (a weekly swing turn on a daily chart), drawn on the chart's. Returns (runs, eres - the
    chart's candles, where it is drawn, nmin, hi) or None when nothing has settled. `whole`: the run reads its series from its start (another
    ticker's history is real before the chart begins - a strategy on QQQ beside a cluster's chart), at a session or longer."""
    eres = CS.engine_res(res)
    rres = CS.engine_res(run_res) if run_res else eres
    nmin = CS.res_minutes(eres)
    N = len(cands)
    settled = [k for k in range(N) if not cands[k].get("forming")]
    if not settled:
        return None
    hi = N - 1 if i1 is None else max(0, min(N - 1, int(i1)))
    hi = min(hi, settled[-1])
    first = cands[0]
    since = None if (whole and rres in CS.PERIODS) else (XT.wall(int(first["t"] // 60000))[:10] if nmin else (first.get("dateStart") or first["date"]))
    last_key = _key_of_bar(cands[settled[-1]], eres, nmin)
    src = source or TL.StoreSource()
    ck = (ticker,) + tuple(key) + (rres, eres, since, last_key, id(source) if source is not None else None)
    runs = _CACHE.get(ck)
    if runs is None:
        last = cands[settled[-1]]
        if nmin:
            t_end = int(last["t"] // 60000) + nmin
            d_last = XT.wall(int(last["t"] // 60000))[:10]
            cut = min(t_end, cal.close(d_last))
            end = d_last
        else:
            end = last["date"]
            cut = cal.close(end)
        runs = runner(TL.Truncated(src, cal, cut), cal, rres, since, end)
        _CACHE[ck] = runs
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(ck)
    return runs, eres, nmin, hi


def _draw(runs, cands, eres, nmin, hi, cal, ex, cl=None, by_fills=False):
    """A run's fills and columns on the chart's bars: (pos, stop, wait - per bar, marks, rects, the fills tagged). A strategy deciding on
    larger candles than the chart's (`by_fills`) holds its stop and waiting entry through the chart's candles between its decisions, its
    fills land on their real sessions, and its position at each chart candle is what its fills made it - held from the session it bought,
    flat from the one it sold. `cl` = the traded series' closes on the chart's candles (another ticker's), the chart's own when None - a
    trade's path is its own prices."""
    N = len(cands)
    seen = [False] * N
    bar_of = {}
    for k in range(hi + 1):
        bar_of[_key_of_bar(cands[k], eres, nmin)] = k
    pos, stopA, wait = [None] * N, [None] * N, [None] * N
    for k in range(hi + 1):
        pos[k] = 0
    per_side = []                                             # each side's fills in the engine's own order: (instant, order, bar, in | out, price, why, side, assumed)
    for r in runs:
        tagged = []
        sd = r["side"]
        cols = r["cols"]
        for j, d in enumerate(cols["date"]):
            key = XT.cut(cal, cols["t_end"][j] - 1, nmin)[0] if nmin else _key_of_date(d, eres)   # a run's candle lands on the chart's candle in which it ended: its decision is known there (an hour on its last 15-minute candle)
            k = bar_of.get(key)
            if k is None:
                continue
            seen[k] = True
            if cols["pos"][j]:
                pos[k] = cols["pos"][j]
            if cols.get("stop") and cols["stop"][j] is not None:
                stopA[k] = cols["stop"][j]
            if cols.get("wait") and cols["wait"][j] is not None:
                wait[k] = cols["wait"][j]
        for f in r["result"].fills:
            if nmin:
                key = XT.cut(cal, min(f["t"], cal.close(f["session"]) - 1), nmin)[0]   # THE ONE CUT: the block the fill falls in (a fill at the close belongs to the last block)
            else:
                key = _key_of_date(f["session"], eres)
            k = bar_of.get(key)
            if k is None:
                continue
            entering = (f["side"] == "BUY") == (sd > 0)
            tagged.append((f["t"], f["order"], k, "in" if entering else "out", f["price"], SS.FILL_WHY.get(f["why"], f["why"]), sd, f.get("assumed")))
        per_side.append(tagged)
    last = (0, None, None)
    for k in range(hi + 1):                                   # between a larger candle's decisions the chart's candles hold what it decided
        if seen[k]:
            last = (pos[k], stopA[k], wait[k])
        else:
            pos[k], stopA[k], wait[k] = last
    tagged = []                                               # the sides merged as the chart always has: at a bar, the side closing goes first
    for k in sorted({x[2] for L in per_side for x in L}):
        groups = [[x for x in L if x[2] == k] for L in per_side]
        groups = [g for g in groups if g]
        groups.sort(key=lambda g: 0 if g[0][3] == "out" else 1)
        for g in groups:
            tagged += g
    if by_fills:                                              # the position each chart candle closes with, from the fills themselves
        state, j = 0, 0
        for k in range(hi + 1):
            while j < len(tagged) and tagged[j][2] <= k:
                state = tagged[j][6] if tagged[j][3] == "in" else 0
                j += 1
            pos[k] = state
    fills = [(x[2], x[3], x[4], x[5]) for x in tagged]
    sideOf = {j: x[6] for j, x in enumerate(tagged) if x[3] == "in"}
    cl = list(cl[:hi + 1]) if cl is not None else [c.get("c") for c in cands[:hi + 1]]
    rects = _rd.rects_metrics(cl, fills, sideOf)
    marks = []
    j = 0
    while j < len(tagged):
        t, _o, k, act, px, why, sd, asm = tagged[j]
        if act == "out" and j + 1 < len(tagged) and tagged[j + 1][3] == "in" and tagged[j + 1][2] == k and abs(tagged[j + 1][4] - px) < 1e-12:
            nx = tagged[j + 1]
            m = {"t": k, "v": px, "dir": "up" if nx[6] > 0 else "down"}
            if asm or nx[7]:
                m["note"] = "an unclear minute: %s" % E.WORDS[("unclear", ex.unclear)].split(": ")[1]
            marks.append(m)
            j += 2
            continue
        m = {"t": k, "v": px, "dir": ("up" if sd > 0 else "down") if act == "in" else ("down" if sd > 0 else "up")}
        if asm:
            m["note"] = "an unclear minute: %s" % E.WORDS[("unclear", ex.unclear)].split(": ")[1]
        marks.append(m)
        j += 1
    return pos, stopA, wait, marks, rects, tagged


def _empty(meta):
    return {"cols": {}, "marks": [], "vlines": [], "rects": [], "meta": meta}


def chart(ticker, name, ps, ex, cands, res, i1, source=None, cal=None, run_res=None, cl=None, whole=False):
    """The swing strategy's run on the chart's candles, as of the visible end i1 (see the module head) - on `ticker`, the chart's or
    another (2026-10-06: its closes on the chart's candles as `cl`), deciding at `run_res` (its own candle size) or the chart's."""
    cal = cal or XT.Calendar.xnys()
    q = _rd.parse(name)
    got = _runs(ticker, (name, tuple(ps), text(ex)), lambda src, cal_, eres, since, end: SS.run_swing(ticker, name, ps, src, cal_, execution=ex, res=eres, start=since, end=end, since=since),
                cands, res, i1, source, cal, run_res, whole)
    if got is None:
        return _empty({"engine": True})
    runs, eres, nmin, hi = got
    pos, stopA, wait, marks, rects, tagged = _draw(runs, cands, eres, nmin, hi, cal, ex, cl, by_fills=bool(run_res) and CS.engine_res(run_res) != eres)
    stg = runs[-1]["strategy"]
    halted = [r["result"].halted for r in runs if r["result"].halted]
    st_k = stg.k2 if stg.stop else None
    meta = {"engine": True, "k": stg.k, "thrLast": stg._t_prev if q["sunit"] else None, "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "side": q["side"],
            "execution": ex.words(), "reads": ex.reads(), "assumed": sum(1 for x in tagged if x[7]),
            "halted": [{"at": XT.wall(h["at"]), "why": h["why"]} for h in halted]}
    if q["basis"] == "cl":
        meta["closes"] = True
    if q["basis"] == "vw":
        meta["vwap"] = True
    if stg.stop:
        dist_last = None
        for u, x in stg._units.items():
            if u == q["stunit"] and x.value is not None:
                dist_last = x.value * stg.k2
        if q["stunit"] == "pct":
            dist_last = stg.k2 / 100.0
        meta.update({"stop": stg.stop, "stopUnit": q["stunit"], "stopK": st_k, "stopLast": dist_last})
    if q["re"]:
        meta["re"] = True
        meta["reentries"] = sum(1 for x in tagged if x[3] == "in" and x[5] == "re-entry")
    out_cols = {"sig": pos, "stop": stopA if stg.stop in SS.STOPS else None, "wait": wait if any(v is not None for v in wait) else None}   # no waiting entry, no column (the chart's own convention)
    return {"cols": {k: v for k, v in out_cols.items() if v is not None}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


def chart_rule(ticker, rule, ex, cands, res, i1, source=None, cal=None, cl=None, whole=False):
    """THE STRATEGY CHIP'S RUN on the chart's candles (2026-10-03, library/rule_strategy.py), as of the visible end - drawn as a swing
    strategy's is: the position at each close, a mark per fill, the trades. It decides at the closes of the candles its words read
    (rule_strategy.decision_res, 2026-10-07): finer than the chart's, it is drawn by its fills' real moments."""
    import json as _json
    import rule_strategy as RS
    cal = cal or XT.Calendar.xnys()
    run_res = RS.decision_res(rule, res)
    got = _runs(ticker, ("rule", _json.dumps(rule, sort_keys=True), text(ex)), lambda src, cal_, _rres, since, end: RS.run_rule(ticker, rule, src, cal_, execution=ex, res=res, start=since, end=end, since=since),
                cands, res, i1, source, cal, run_res, whole)
    if got is None:
        return _empty({"engine": True, "rule": True})
    runs, eres, nmin, hi = got
    pos, _stop, _wait, marks, rects, tagged = _draw(runs, cands, eres, nmin, hi, cal, ex, cl, by_fills=run_res != eres)
    halted = [r["result"].halted for r in runs if r["result"].halted]
    note = RS.checks_note(rule, res)
    meta = {"engine": True, "rule": True, "execution": ex.words(), "reads": ex.reads(), "assumed": sum(1 for x in tagged if x[7]),
            "trades": sum(1 for x in rects if x["why"] != "open"), "halted": [{"at": XT.wall(h["at"]), "why": h["why"]} for h in halted],
            "decides": run_res, "notes": [note] if note else []}
    return {"cols": {"sig": pos}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


_LINES = OrderedDict()                                         # a cluster's line beside its members: one data source per cluster (a run's cache key holds it)


def _line_source(group, source):
    """The members' data with the cluster's line beside them - the line the chart draws (candles.group_candles, daily), its closes alone."""
    import candles as _c
    import dataset_query as dq
    import basket_strategy as BS
    ds = dq._load()
    start = group.get("from")
    key = (tuple(group["tickers"]), group["set"], float(group["floor"]), bool(group["hold"]), start, group.get("born"), ds["mtime"], id(source) if source is not None else None)
    ls = _LINES.get(key)
    if ls is None:
        rows = [{"date": c["date"], "o": None, "h": None, "l": None, "c": c["c"], "v": None, "vw": None}
                for c in _c.group_candles(ds, group["tickers"], group["set"], group["floor"], "1D", hold=group["hold"], base=start) if c.get("c") is not None]
        mcache = {}

        def mins(day):                                 # the line's minutes (2026-10-07): candles.group_minute_rows, a month at a time
            mk = day[:7]
            if mk not in mcache:
                import calendar as _cl
                y, mo = int(mk[:4]), int(mk[5:7])
                by = {}
                for r in _c.group_minute_rows(ds, group["tickers"], group["set"], group["floor"], start, mk + "-01", "%s-%02d" % (mk, _cl.monthrange(y, mo)[1]), group["hold"]):
                    m = int(r["t"] // 60000)
                    by.setdefault(XT.wall(m)[:10], []).append({"t": m, "o": None, "h": None, "l": None, "c": r["c"], "v": None, "vw": None})
                mcache[mk] = by
            return mcache[mk].get(day)
        ls = BS.LineSource(source or TL.StoreSource(), BS.LINE, rows, minutes_of=mins,
                           born=XT.Calendar.xnys().close(group["born"]) if group.get("born") else None)   # the line exists from the close its members were chosen at (selection.born): the engine refuses it before
        _LINES[key] = ls
        while len(_LINES) > 8:
            _LINES.popitem(last=False)
    else:
        _LINES.move_to_end(key)
    return ls


def chart_basket(group, what, ex, cands, res, i1, source=None, cal=None, run_res=None):
    """A STRATEGY ON A CLUSTER CHART (2026-10-06, library/basket_strategy.py) - `what` = ("rule", the rule) or ("swing", its name, its
    parameters): the members bought and sold together at the next open, the run cut at the visible end like any strategy's, drawn on the
    line - a mark at each entry (at the line's close it was decided on) and exit, a box per trade whose numbers are the members' real
    fills (its value path, worth 1 at the entry, scaled to the line there)."""
    import json as _json
    import basket_strategy as BS
    import candles as _c
    cal = cal or XT.Calendar.xnys()
    start = group.get("from")                         # the group's own first day: its line is bought / 100 at that close
    src = _line_source(group, source)
    members = list(group["tickers"])
    notes = []
    if what[0] == "rule":
        import rule_strategy as RS
        if run_res:
            raise ValueError(RS.NO_RULE_SIZE)
        run_res = RS.decision_res(what[1], res)                   # it decides at the closes of the candles its words read
        wkey = ("rule", _json.dumps(what[1], sort_keys=True))
        make = lambda _rres: BS.rule_basket(BS.LINE, members, what[1], ex, res)
        note = RS.checks_note(what[1], res)
        if note:
            notes.append(note)
    else:
        wkey = ("swing", what[1], tuple(what[2]))
        make = lambda eres: BS.swing_basket(BS.LINE, members, what[1], list(what[2]), ex, eres)
        if _rd.parse(what[1])["side"] == "both":
            notes.append(BS.SHORT_NOT_BUILT)
    got = _runs(BS.LINE, ("basket",) + wkey + (text(ex), tuple(members), group["set"], float(group["floor"]), bool(group["hold"]), start),
                lambda src_, cal_, eres, since, end: BS.run_basket(make(eres), src_, cal_, start=since, end=end),
                cands, res, i1, src, cal, run_res)
    if got is None:
        return _empty({"engine": True, "rule": True, "basket": len(members)})
    out, eres, nmin, hi = got
    N = len(cands)
    bar_of = {_key_of_bar(cands[k], eres, nmin): k for k in range(hi + 1)}
    keys = [_key_of_bar(cands[k], eres, nmin) for k in range(hi + 1)]
    at_bar = lambda d, t: bar_of.get(XT.cut(cal, min(t, cal.close(d) - 1), nmin)[0] if nmin else _key_of_date(d, eres))   # the chart's candle a fill falls in: its minute on an intraday chart, its session on a longer one
    pos = [None] * N
    for k in range(hi + 1):
        pos[k] = 0
    for t in list(out["trades"]) + ([out["open"]] if out["open"] else []):   # held from the candle the members were bought, flat from the one they were sold
        a = at_bar(t["entry"], t["entry_t"])
        if a is None:
            continue
        b = at_bar(t["exit"], t["exit_t"]) if t.get("exit") else None
        for k in range(a, (b if b is not None else hi + 1)):
            pos[k] = 1
    line = [c.get("c") for c in cands[:hi + 1]]
    cl = list(line)
    if nmin:                                                  # the members' closes at the chart's candles: an intraday chart's own blocks of their minutes
        closes = {n: {} for n in members}
        for dd in sorted({c["date"] for c in cands[:hi + 1]}):
            for n in members:
                bars = src.minutes(n, dd)
                for blk in (_c.assemble(bars.cols_ms(), nmin) if bars is not None else []):
                    closes[n][blk["t"]] = blk["c"]
    else:
        closes = {n: {r["date"]: r["c"] for r in src.daily(n)} for n in members}
        keys = [c["date"] for c in cands[:hi + 1]]
    fills, marks, stopped = [], [], 0
    for t in list(out["trades"]) + ([out["open"]] if out["open"] else []):
        a = at_bar(t["entry"], t["entry_t"])
        if a is None:
            continue                                           # entered after the visible end
        b = at_bar(t["exit"], t["exit_t"]) if t.get("exit") else None   # an exit after the visible end: held there
        L0 = t["L0"]                                           # the line's close the entry was decided on
        end_k = b if b is not None else hi
        ses = cal.dates[cal.index(t["entry"]):cal.index(keys[end_k]) + 1] if not nmin else keys[a:end_k + 1]
        pv = dict(zip(ses, BS.trade_path(t, closes, ses)))
        for k in range(a + 1, end_k):
            cl[k] = L0 * pv[keys[k]]
        fills.append((a, "in", L0, "entry"))
        marks.append({"t": a, "v": L0, "dir": "up"})
        if b is not None:
            fills.append((b, "out", L0 * t["value"], "signal"))
            marks.append({"t": b, "v": line[b - 1] if b > 0 and line[b - 1] is not None else line[b], "dir": "down"})
            stopped += 1 if t["stopped"] else 0
        else:
            cl[hi] = L0 * pv[keys[hi]]                         # still held: marked at the last visible close
    rects = _rd.rects_metrics(cl, fills, {})
    halted = out["result"].halted
    meta = {"engine": True, "rule": what[0] == "rule", "basket": len(members), "execution": ex.words(), "reads": ex.reads(),
            "trades": sum(1 for x in rects if x["why"] != "open"), "stopped": stopped, "notes": notes,
            "halted": [{"at": XT.wall(halted["at"]), "why": halted["why"]}] if halted else []}
    return {"cols": {"sig": pos}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


def split_rule(spec, chart_res):
    """'rule:<base64>b~xnext_open/resting' -> (the rule, its Execution checked against the rule's own facts on a chart of `chart_res`
    candles - which words it reads on its own candles decides what can rest). A strategy chip states its execution beside the rule; one made
    before (no suffix) is not converted - it says to add it again."""
    import rules as RL
    import rule_strategy as RS
    if SUFFIX not in spec:
        raise ValueError("this strategy chip was made before strategy chips stated their entry and exits - remove it and add it again")
    base, _, tail = spec.rpartition(SUFFIX)
    rule = RL.decode(base)
    end_input, rest_entry, rest_exit = RS.facts(rule, chart_res)
    return rule, E.parse(tail).check(trail=False, end_input=end_input, rest_entry=rest_entry, rest_exit=rest_exit)


def _selftest():
    import random
    import simulate as S
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = XT.Calendar.xnys()
    b, ex = split_execution("swturnwigtrailwigre:2,0.5b~xnext_open/resting/replaced")
    b2, ex2_ = split_execution("swturnwigfixedwig:2,1b~xresting/resting/hit")
    chk("the spec carries its execution, only what applies: split and written back (the books' flagship: no unclear minute; a fixed stop: no form)",
        b == "swturnwigtrailwigre:2,0.5b" and (ex.entry, ex.exit, ex.stop, ex.unclear) == ("next_open", "resting", "replaced", None) and text(ex) == "~xnext_open/resting/replaced"
        and (ex2_.stop, ex2_.unclear) == (None, "hit") and text(ex2_) == "~xresting/resting/hit" and split_execution("swturnwig:2b") == ("swturnwig:2b", None))
    bad = []
    for spec_ in ("swturnwig:2b~xnext_open/at_close", "swturnwigtrailwig:2,1b~xresting/next_open/trailing", "swturnwig:2b~xresting/resting",
                  "swturnwigtrailwig:2,1b~xnext_open/resting/replaced/hit", "swturnwig:2b~xnext_open/resting/replaced", "swturnwigtrailwig:2,1b~xnext_open/resting",
                  "swturnclwig:2b~xnext_open/resting"):
        try:
            split_execution(spec_)
            bad.append(False)
        except ValueError:
            bad.append(True)
    chk("an execution that cannot be is refused in the spec: two moments, IBKR's trail not resting, a missing or a needless unclear minute, a form on a stop that does not trail or none on one that does, the closes not at the next open", all(bad), str(bad))
    chk("a strategy's spec in words, as a book's row says it",
        describe("swturnwigtrailwigre:2,0.5b~xnext_open/resting/replaced") == "swing turn 2\u00d7wiggle \u00b7 trailing 0.5\u00d7wiggle \u2192 re-enter \u00b7 buy at the next open \u00b7 exits resting at their levels \u00b7 stop replaced at each decision",
        describe("swturnwigtrailwigre:2,0.5b~xnext_open/resting/replaced"))
    rng = random.Random(7)
    k0 = cal.index("2019-01-02")
    px, cands = 50.0, []
    for d in cal.dates[k0:k0 + 500]:
        o = px * (1 + rng.gauss(0, 0.008)); c = o * (1 + rng.gauss(0, 0.02))
        cands.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, 0.008))), "l": min(o, c) * (1 - abs(rng.gauss(0, 0.008))), "c": c, "v": 1})
        px = c
    src = TL.TapeSource({"T": cands}, {("T", c["date"]): [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1}] for c in cands})
    ex2 = E.Execution("resting", "resting", "trailing", "hit")
    full = chart("T", "swturnwigtrailwigre", [2, 0.5], ex2, cands, "1D", None, source=src, cal=cal)
    i1 = 300
    part = chart("T", "swturnwigtrailwigre", [2, 0.5], ex2, cands, "1D", i1, source=src, cal=cal)
    _CACHE.clear()
    fresh = S.run(SS.Swing("T", "swturnwigtrailwigre", [2, 0.5], 1, ex2, "1D", since=cands[0]["date"]), "T", TL.Truncated(src, cal, cal.close(cands[i1]["date"])), cal, start=cands[0]["date"], unclear="stopped")
    closed = [(x["a"], x["b"], round(x["p0"], 9), round(x["p1"], 9)) for x in part["rects"] if x["why"] != "open"]
    fresh_tr = []
    ent = None
    for f in fresh.fills:
        k = next(j for j, c in enumerate(cands) if c["date"] == f["session"])
        if f["side"] == "BUY":
            ent = (k, f["price"])
        elif ent is not None:
            fresh_tr.append((ent[0], k, round(ent[1], 9), round(f["price"], 9)))
            ent = None
    chk("AS OF THE VISIBLE END: the chart cut at bar 300 of the one run shows exactly the trades a run on the data cut at bar 300 closes (%d trades), the open one marked at bar 300; nothing past it" % len(closed),
        closed == fresh_tr and len(closed) > 5 and all(x["b"] <= i1 for x in part["rects"]) and part["cols"]["sig"][i1 + 1:] == [None] * (len(cands) - i1 - 1) and len(full["rects"]) >= len(part["rects"]), str((closed[-2:], fresh_tr[-2:])))
    # A RUN'S CANDLE IS DRAWN WHERE IT ENDED (2026-10-07): an hourly run's state on a 15-minute chart lands on the hour's last candle
    import types as _types
    day = [d for d in cal.dates if d >= "2025-03-03"][0]
    q = [{"t": (cal.open(day) + 15 * k) * 60000, "c": 10.0} for k in range(8)]          # 09:30 .. 11:15, fifteen minutes each
    run = {"side": 1, "result": _types.SimpleNamespace(fills=[]),
           "cols": {"date": [day, day], "t": [cal.open(day), cal.open(day) + 60], "t_end": [cal.open(day) + 60, cal.open(day) + 120],
                    "pos": [0, 0], "stop": [9.0, 9.5], "wait": [None, None]}}
    _p, stp, _w, _m, _r, _t = _draw([run], q, "15m", 15, 7, cal, ex)
    chk("a run's candle lands on the chart's candle in which it ended: the 09:30 hour's stop from the 10:15 candle, the 10:30 hour's from 11:15 - never before the hour is over",
        stp == [None, None, None, 9.0, 9.0, 9.0, 9.0, 9.5], stp)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
