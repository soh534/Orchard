"""THE CHART'S STRATEGIES FROM THE ENGINE (2026-10-01, step 3): what a swing strategy chip draws on the price chart is the engine's run of
that strategy - its entry, exits, and where they apply the trailing stop's form and the unclear minute, stated in its spec
(`~x<entry>/<exit>[/<form>][/<unclear>]`, execution.py: a strategy states only the choices that apply to it), the orders
filled by the matcher on real minutes, the swings read only through the door. The chart shows the run AS OF THE VISIBLE END (the 2026-09-12
law): the engine is causal (proven: the full and the cut run agree up to the cut), so the run as of any bar IS the full run's beginning -
one run per chart, never a second computation. ONE CUT FOR EVERY CHART READER: the moment a reader reads a chart candle through is
candles.through's (its end; a candle under way, what its data has seen), the one owner the chart's indicators ask too - the run is carried
through the chart's newest candle's moment, and everything said of it (the drawing, the fills, the unit, the stop, a halt) is read as of
the visible candle's.

  split_execution(spec)   'swturnwigtrailwig:2,1~xresting/resting/trailing/hit' -> ('swturnwigtrailwig:2,1', Execution checked against the
                          strategy's own facts: its stop trails, its swings read a price known at the candle's end); no suffix -> (spec, None)
  text(execution)         the suffix
  chart(ticker, name, ps, execution, cands, res, i1)  -> {cols, marks, vlines, rects, meta} in the chart's bar space, like every chip

Run: python engine_chart.py"""
import sys
import threading
from memo import Memo

import candle_strategy as CS
import candles as _c
import execution as E
import readers as _rd
import swing_strategy as SS
import exchange_time as XT
import timeline as TL
import trades as T
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

SUFFIX = "~x"
_CACHE = Memo(32)                                             # one engine run per chart: (ticker, spec, execution, res, since, last bar, data end) -> (runs, the kept entries they hold: kept.holding) (memo.py: the request threads share it)


def split_execution(spec):
    import indicators as I
    base, tail = I.tag(spec, "x")                                     # the execution is a tag, read wherever it stands (indicators.tag, the one reader)
    if tail is None:
        return spec, None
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
    name, ps = I.parse_spec(base)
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


def _holder(cands, hi):
    """THE CHART'S CANDLE HOLDING A MOMENT (one rule at every size, 2026-10-11): (moment -> the index of the chart candle k <= hi whose
    stretch [t, tEnd) holds it; -1 for a moment before the chart's first candle - a run starts at the series' first candle, so its fills
    can come before what the chart shows; None otherwise). Every chart candle carries its start and end (epoch-ms); moments are
    nanoseconds."""
    import bisect as _b
    starts = [c["t"] * 1_000_000 for c in cands[:hi + 1]]
    ends = [c["tEnd"] * 1_000_000 for c in cands[:hi + 1]]

    def at(t):
        if starts and t < starts[0]:
            return -1
        k = _b.bisect_right(starts, t) - 1
        return k if k >= 0 and t < ends[k] else None
    return at


def _go(kkey, make, src, end, live):
    """The runs make() builds, carried to the data's end: on the store's data (live) through the kept runs (library/kept.py: continued
    from where they were kept while the data they read holds), on a source a caller gave (a rig's tape) run whole."""
    import kept as KP
    if live:
        return KP.go(kkey, make, src, end)
    runs = make()
    for r in runs:
        r.go(src, end)
    return runs


def _runs(ticker, key, runner, cands, res, i1, source, cal, run_res=None):
    """THE RUN OF A CHART, READ AS OF ITS VISIBLE END, one per chart (see the module head): the strategy run by `runner(source cut where the
    chart's newest candle is read through, cal, its candle size, end)` - candles.through: its end, or for a candle under way what its data
    has seen, so a decision at a candle ended inside it is made and a fill at an open that has happened is in it - cached by `key` with that
    moment. `run_res` (2026-10-06): the strategy decides at its own candle size (a weekly swing turn on a 1-day chart), drawn on the
    chart's. Returns (runs, hi - the visible candle, at - the moment it is read through: what every reader of the run reads it as of), or
    None for a chart with no candles."""
    rres = run_res or res
    N = len(cands)
    if not N:
        return None
    hi = N - 1 if i1 is None else max(0, min(N - 1, int(i1)))
    src = source or TL.StoreSource()
    cut = _c.through(cands[-1]) * 1_000_000                      # the run as of the moment the chart's newest candle is read through
    reached = int(src.reached(ticker, cut))                       # THE RUN IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): a run made before the data reached its cut is another run
    ck = (ticker,) + tuple(key) + (rres, res, cut, reached, id(source) if source is not None else None)
    hit = _CACHE.get(ck)
    if hit is None:
        import kept as KP
        with KP.holding() as held:                                # the kept entries its making read and kept, held while the runs are (kept.holding)
            hit = _CACHE.put(ck, (runner(TL.Truncated(src, cal, cut), cal, rres, cut), held))
    runs = hit[0]
    return runs, hi, _c.through(cands[hi]) * 1_000_000


def _said_at(runs, at):
    """What a run says as of the moment `at`, from the records of its decisions ended by then (the last one's): -> that record {column:
    value} or None before its first. A run is carried past the visible end; nothing said of it is read past it."""
    import bisect as _b
    cols = runs[-1]["cols"]
    j = _b.bisect_right(cols["t_end"], at) - 1
    return {k: v[j] for k, v in cols.items()} if j >= 0 else None


def _halts(runs, at):
    """The halts of the runs known as of `at`, in words."""
    return [{"at": XT.wall(h["at"]), "why": h["why"]} for h in (r["result"].halted for r in runs) if h and h["at"] <= at]


def _draw(runs, cands, hi, ex, cl=None, by_fills=False):
    """A run's fills and columns on the chart's bars: (pos, stop, wait - per bar, marks, rects, the fills tagged). A strategy deciding on
    larger candles than the chart's (`by_fills`) holds its stop and waiting entry through the chart's candles between its decisions, its
    fills land on their real sessions, and its position at each chart candle is what its fills made it - held from the session it bought,
    flat from the one it sold. `cl` = the traded series' closes on the chart's candles (another ticker's), the chart's own when None - a
    trade's path is its own prices."""
    N = len(cands)
    seen = [False] * N
    at = _holder(cands, hi)
    pos, stopA, wait = [None] * N, [None] * N, [None] * N
    for k in range(hi + 1):
        pos[k] = 0
    for r in runs:
        for j in range(len(r["cols"]["t"])):
            cols = r["cols"]
            k = at(cols["t_end"][j] - 1)                          # a run's candle lands on the chart's candle in which it ended: its decision is known there (an hour on its last 15-minute candle)
            if k is None or k < 0:
                continue
            seen[k] = True
            if cols["pos"][j]:
                pos[k] = cols["pos"][j]
            if cols.get("stop") and cols["stop"][j] is not None:
                stopA[k] = cols["stop"][j]
            if cols.get("wait") and cols["wait"][j] is not None:
                wait[k] = cols["wait"][j]
    last = (0, None, None)
    for k in range(hi + 1):                                   # between a larger candle's decisions the chart's candles hold what it decided
        if seen[k]:
            last = (pos[k], stopA[k], wait[k])
        else:
            pos[k], stopA[k], wait[k] = last
    oc, marks, rects, tagged = _boxes([(j, r["result"].fills) for j, r in enumerate(runs)], cands, hi, ex, cl)
    if by_fills:                                              # the position each chart candle closes with, from the fills themselves - held while any of it is
        for k in range(hi + 1):
            pos[k] = oc["pos"][k]
    return pos, stopA, wait, marks, rects, tagged


def _boxes(books, cands, hi, ex, cl=None):
    """THE TRADES OF FILLS ON THE CHART'S CANDLES (library/trades.py - the one source for every pane): `books` [(key, fills)] through the
    chart's candle hi, `cl` the traded series' closes on the chart's candles (the chart's own when None) -> (trades.on_candles' record,
    the marks - a fill per mark, a sale and the entry after it at one price one mark -, the boxes, the fills tagged in time order)."""
    cl = list(cl[:hi + 1]) if cl is not None else [c.get("c") for c in cands[:hi + 1]]
    cs = T.closes_of({k: cl for k, _f in books}, hi + 1)
    oc = T.on_candles(books, [c["t"] * 1_000_000 for c in cands[:hi + 1]], [c["tEnd"] * 1_000_000 for c in cands[:hi + 1]], cs)
    rects = [rect_of(t, cs[t["key"]]) for t in oc["trades"] if t["end"] >= 0]   # a trade wholly before the chart's first candle is not on it; one entered before begins at -1, its entry price its own
    tagged = sorted([(t["fill0"]["t"], t["fill0"].get("order"), t["a"], "in", t["p0"], t["why0"], t["side"], t["fill0"].get("assumed"), T.moment(t["fill0"]), t["t0"], 0) for t in oc["trades"]]
                    + [(p["fill"]["t"], p["fill"].get("order"), p["b"], "out", p["p"], p["why"], t["side"], p["fill"].get("assumed"), T.moment(p["fill"]), t["t0"], q + 1)
                       for t in oc["trades"] for q, p in enumerate(t["parts"])], key=lambda x: (x[2], x[8], x[9], x[10]))   # in time order; at one moment the older trade's sale before the newer's entry
    marks = []
    j = 0
    while j < len(tagged):
        t, _o, k, act, px, why, sd, asm = tagged[j][:8]
        if k < 0:                                             # a fill before the chart's first candle has no candle to mark
            j += 1
            continue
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
    return oc, marks, rects, tagged


def rect_of(t, C):
    """A trade on the chart (trades.on_candles) as its box: {a, b, p0, p1, side, why, pct, dd, cl (percent)}, its parts when sold in parts
    (each {b, p, share}, the share still held marked at its last close when open), re / brk / memo when that opened it. `C` its series'
    Closes on the chart's candles, its path numbers read from them here (trades.path_numbers)."""
    dd, cl = T.path_numbers(t, C)
    r = {"a": t["a"], "b": t["end"], "p0": t["p0"], "p1": t["p1"], "side": "long" if t["side"] > 0 else "short", "why": t["why"],
         "pct": None if t["gain"] is None else t["gain"] * 100, "dd": dd * 100, "cl": cl * 100}
    if len(t["parts"]) > 1 or (t["held"] > 0 and t["parts"]):
        r["parts"] = [{"b": p["b"], "p": p["p"], "share": p["share"]} for p in t["parts"]] + ([{"b": t["end"], "p": t["p1"], "share": t["held"]}] if t["held"] > 0 else [])
    for flag, why in (("re", "re-entry"), ("brk", "break"), ("memo", "memo")):
        if t["why0"] == why:
            r[flag] = True
    return r


def _empty(meta):
    return {"cols": {}, "marks": [], "vlines": [], "rects": [], "meta": meta}


def chart(ticker, name, ps, ex, cands, res, i1, source=None, cal=None, run_res=None, cl=None):
    """The swing strategy's run on the chart's candles, as of the visible end i1 (see the module head) - on `ticker`, the chart's or
    another (2026-10-06: its closes on the chart's candles as `cl`), deciding at `run_res` (its own candle size) or the chart's."""
    cal = cal or XT.Calendar.xnys()
    q = _rd.parse(name)
    got = _runs(ticker, (name, tuple(ps), text(ex)), lambda src, cal_, eres, end: [CS.said(r, src, end) for r in _go(("swing", ticker, name, tuple(ps), text(ex), eres), lambda: SS.swing_runs(ticker, name, ps, ex, eres, cal_), src, end, source is None)],
                cands, res, i1, source, cal, run_res)
    if got is None:
        return _empty({"engine": True})
    runs, hi, at = got
    pos, stopA, wait, marks, rects, tagged = _draw(runs, cands, hi, ex, cl, by_fills=bool(run_res) and run_res != res)
    stg = runs[-1]["strategy"]
    now = _said_at(runs, at)                                  # the unit and the stop as of the visible candle's moment: its last decision ended by then
    st_k = stg.k2 if stg.stop else None
    size = {"thr": now["size"], "at": now["size_at"] // 1_000_000} if (now and now["size"] is not None) else None   # the open swing's turn size and the moment it was read, its extreme's close (swings.said_size: the chip's words)
    meta = {"engine": True, "k": stg.k, "size": size, "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "side": q["side"],
            "execution": ex.words(), "reads": ex.reads(), "assumed": sum(1 for x in tagged if x[7]), "halted": _halts(runs, at)}
    if q["basis"] == "cl":
        meta["closes"] = True
    if q["basis"] == "vw":
        meta["vwap"] = True
    if stg.stop:
        meta.update({"stop": stg.stop, "stopUnit": q["stunit"], "stopK": st_k, "stopLast": now["dist"] if now else None})   # the stop's distance its last decision placed (k x its unit, or k %)
    if q["re"]:
        meta["re"] = True
        meta["reentries"] = sum(1 for x in tagged if x[3] == "in" and x[5] == "re-entry")
    out_cols = {"sig": pos, "stop": stopA if stg.stop in SS.STOPS else None, "wait": wait if any(v is not None for v in wait) else None}   # no waiting entry, no column (the chart's own convention)
    return {"cols": {k: v for k, v in out_cols.items() if v is not None}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


def chart_rule(ticker, rule, ex, cands, res, i1, source=None, cal=None, cl=None, group=None, view=None):
    """THE RULE'S RUN on the chart's candles (2026-10-03, library/rule_strategy.py), as of the visible end - drawn as a swing
    strategy's is: the position at each close, a mark per fill, the trades. It decides at the closes of the candles its words read
    (rule_strategy.decision_res, 2026-10-07): finer than the chart's, it is drawn by its fills' real moments. A RULE OF THE MEMBER (a row
    reading each(L), the line the group's chart draws for each member) on a group's chart (`group`, its view [t0, t1) in `view`) is this
    rule over every member the chart shows in one run, every entry taken - no slots, no money: _members."""
    import json as _json
    import rule_strategy as RS
    import rules as RL
    cal = cal or XT.Calendar.xnys()
    if RS.member_specs(rule):
        if group is None:
            raise ValueError(RS.NO_MEMBER)
        return _members(group, rule, ex, cands, res, i1, source, cal, view or (None, None))
    run_res = RS.decision_res(rule, res)
    got = _runs(ticker, ("rule", _json.dumps(rule, sort_keys=True), text(ex)), lambda src, cal_, _rres, end: [CS.said(r, src, end) for r in _go(("rule", ticker, _json.dumps(rule, sort_keys=True), text(ex), res), lambda: RS.rule_runs(ticker, rule, res, cal_), src, end, source is None)],
                cands, res, i1, source, cal, run_res)
    if got is None:
        return _empty({"engine": True, "rule": True})
    runs, hi, at = got
    pos, _stop, _wait, marks, rects, tagged = _draw(runs, cands, hi, ex, cl, by_fills=run_res != res)
    note = RS.checks_note(rule, res)
    meta = {"engine": True, "rule": True, "execution": ex.words(), "reads": ex.reads(), "assumed": sum(1 for x in tagged if x[7]),
            "trades": sum(1 for x in rects if x["why"] != "open"), "halted": _halts(runs, at),
            "decides": run_res, "notes": [note] if note else []}
    cols = {"sig": pos}
    w_ = runs[-1]["strategy"]._worth
    return {"cols": cols, "marks": marks, "vlines": [], "rects": rects, "meta": meta, "stretches": _stretches(w_.ends, w_.stretches, cands, hi)}


_MEMBER_SRC = Memo(16)                                         # a group's members' lines as a rule reads them: one served source per (group, lines, members, data), so a run's key holds it


def _members_source(group, specs, members, res, cut, source, cal):
    """THE DOOR A RULE OF THE MEMBER READS THROUGH, for every member at once: the source with each member's line it names served beside it
    under rule_strategy.member_series (the member's name in the series' name: no member reads another's) - its value at each of the
    group's candles of its size, as the group's chart draws it (group_line.each: a candle's value from what was known at its close; a place
    among the members the group holds at that close), the whole history."""
    import basket_strategy as BS
    import group_line as GL
    import indicators as I
    import rule_strategy as RS
    import selection as _sel
    key = (_sel.encode(group["recipe"]), group["avg"], GL.read_id(group["recipe"]), tuple(specs), tuple(members), res, cut, id(source) if source is not None else None)   # kept by what it read: the group's set identity (group_line.read_id), as _LINES
    hit = _MEMBER_SRC.get(key)
    if hit is not None:
        return hit
    lines = {}
    for spec, col in specs:
        base, _tk, sres = I.split_source(spec)
        size = sres or res
        E = _member_each(group, I.split_of(base)[1], size, col)
        across = I.extreme_of(spec) is not None                  # THE HIGHEST OR THE LOWEST AMONG THE MEMBERS: one fact of the group, one series under one key, the same for every member's rule
        for member in (E["members"][:1] if across else members):
            if member not in E["members"]:
                continue
            vals = E["m"][E["members"].index(member)]
            rows = [{"t": int(st), "o": None, "h": None, "l": None, "c": v, "v": None, "vw": None, "n": None} for st, v in zip(E["start"], vals) if v is not None]
            lines[RS.member_series(spec, member, col)] = [_c.Rows.of(size, rows, cal)]
    return _MEMBER_SRC.put(key, BS.Served(source or TL.StoreSource(), lines))


_EACHES = Memo(8)                                              # a member's line for every member over the whole history, per (group, line, size, end, world)


def _member_each(group, line, size, end):
    """`line` read for every member over the group's whole history at `size` (group_line.each), with its candles' starts (columns on the
    same arguments: aligned by construction)."""
    import group_line as GL
    import selection as _sel
    key = (_sel.encode(group["recipe"]), group["avg"], GL.read_id(group["recipe"]), line, size, end)   # kept by what it read (group_line.read_id), never the world's file time
    hit = _EACHES.get(key)
    if hit is None:
        E = GL.each(group["recipe"], group["avg"], size, line, end=end)
        cols = GL.columns(group["recipe"], group["avg"], size, None, None, _c.SESSION)
        if len(cols["end"]) != len(E["m"][0] if E["m"] else cols["end"]):
            raise ValueError("a member's line and the group's candles disagree")
        hit = _EACHES.put(key, dict(E, start=[int(x) for x in cols["start"]]))
    return hit


def _members(group, rule, ex, cands, res, i1, source, cal, view):
    """A RULE OF THE MEMBER ON A GROUP'S CHART: the rule over every member the chart shows (group_line.member_lines over the view: the
    members drawn on it) in ONE run (rule_strategy.Members: each member's Rule on its own book and its own candles, reading its own value
    of each member's line, at its own moments; the value of all the rule holds of the group beside them), EVERY ENTRY TAKEN (no slots, no
    money, no membership asked - the rule's rows say what they read). Each member's trades are drawn on its line on the chart: the boxes
    and marks in the line's units (its level over its close, one factor for a member: group_line.member_base), each tagged with the
    member."""
    import json as _json
    import group_line as GL
    import indicators as I
    import rule_strategy as RS
    import rules as RL
    N = len(cands)
    meta = {"engine": True, "rule": True, "members": [], "execution": ex.words(), "reads": ex.reads()}
    if not N:
        return _empty(meta)
    specs = RS.member_specs(rule)
    hi = N - 1 if i1 is None else max(0, min(N - 1, int(i1)))
    cut = _c.through(cands[-1]) * 1_000_000
    at = _c.through(cands[hi]) * 1_000_000                       # as of the moment the visible candle is read through, as every reader on a chart
    t0, t1 = view
    shown = GL.member_lines(group["recipe"], group["avg"], res, t0, t1)
    if len(shown["m"]) and len(shown["m"][0]) != N:
        raise ValueError("the members' lines and the chart's candles disagree")
    members = list(shown["members"])
    run_res = RS.decision_res(rule, res)
    note = RS.checks_note(rule, res)
    rects, marks, held, trades, assumed, halted, notes = [], [], [0] * (hi + 1), 0, 0, [], [note] if note else []
    said, worth = {}, None
    if members:
        src = _members_source(group, specs, members, res, cut, _line_source(group, source), cal)   # the members' data with the group's line beside them under its key: a row of the cluster's candle is spelled with it
        ck = ("members", _json.dumps(rule, sort_keys=True), text(ex), tuple(members), res, cut, tuple(int(src.reached(m, cut)) for m in members), id(src))
        said = _CACHE.get(ck)
        if said is None:
            trunc = TL.Truncated(src, cal, cut)                      # the run as of the moment the chart's newest candle is read through
            runs = RS.member_runs(members, rule, res, cal)
            for r in runs:
                r.go(trunc, cut)
            many = runs[0].result(trunc, cut)
            g_ = runs[0].strategy.group
            said = _CACHE.put(ck, {"members": {m: RS.member_said(runs[0], m, many) for m in members}, "value": (list(g_.ends), [dict(x_) for x_ in g_.stretches])})
        said, worth = said["members"], said["value"]
    for mi, m in enumerate(members):
        scands = I.series_candles(m, None, res, None, t1, "0", None)   # its candles cut where the view ends, as every reader of a view's candles
        mcl = [scands[k]["c"] if k is not None else None for k in _c.known_index(scands, cands)]   # its own closes on the chart's candles
        pos, _stop, _wait, mmarks, mrects, tagged = _draw([said[m]], cands, hi, ex, mcl, by_fills=run_res != res)
        lev = shown["m"][mi]
        f = next((lev[k] / mcl[k] for k in range(hi + 1) if lev[k] is not None and mcl[k] not in (None, 0)), None)   # the member's line over its close: one factor (member_base)
        if f is None:
            notes.append("%s has no line on this chart: its trades are not drawn" % str(m).split("@")[0])
            continue
        for x in mrects:
            y = dict(x, p0=x["p0"] * f, p1=x["p1"] * f, member=m)
            if "parts" in x:
                y["parts"] = [dict(q, p=q["p"] * f) for q in x["parts"]]
            rects.append(y)
        marks += [dict(q, v=q["v"] * f, member=m) for q in mmarks]
        for k in range(hi + 1):
            held[k] += 1 if pos[k] else 0
        trades += sum(1 for x in mrects if x["why"] != "open")
        assumed += sum(1 for x in tagged if x[7])
        halted += [dict(h, member=m) for h in _halts([said[m]], at)]
        meta["members"].append(m)
    meta.update({"trades": trades, "assumed": assumed, "halted": halted, "notes": notes, "decides": run_res})
    cols = {"sig": held + [None] * (N - hi - 1)}
    stretched = _stretches(worth[0], worth[1], cands, hi) if worth is not None else []
    return {"cols": cols, "marks": marks, "vlines": [], "rects": rects, "meta": meta, "stretches": stretched}


def _stretches(ends, stretches, cands, hi):
    """WHAT THE RULE HELD TOGETHER, as stretches on the chart's candles (rule_strategy.Worth.stretches, made where the value is made): what is
    held changes at a fill's moment, so a stretch lies where its boxes do - from the candle of the moment it began (t0) to the one before the
    candle of the moment it ended (t1; to the chart's last while held), placed by the one owner of a moment's candle (trades.candle_of), never
    by the rule's steps. a / b are its first and last candle (as a box's, at least one), `vals` one for each, its own value from 100 at the last
    of ITS steps known at the moment the candle is read through (None while none is), `legs` [ticker, "long" | "short"], `result` its percentage
    (the value at the leaving fills where all was closed), `open` while it is still held at the run's end, `cut` where it began before the
    chart's first candle (the values in view are kept). One wholly before the first candle or after the last is not served."""
    import bisect
    cs = cands[:hi + 1]
    starts, cend = [c["t"] * 1_000_000 for c in cs], [c["tEnd"] * 1_000_000 for c in cs]
    known = [bisect.bisect_right(ends, _c.through(c) * 1_000_000) - 1 for c in cs]      # at each candle, the last step known when it is read through
    out = []
    for x in stretches:
        a = T.candle_of(x["t0"], starts, cend)
        if a > hi:
            continue
        if x["t1"] is None:
            b = hi
        else:
            e = T.candle_of(x["t1"], starts, cend)
            if e < 0:
                continue
            b = max(e - 1, a, 0)
        cut = a < 0
        a = max(a, 0)
        vals = []
        for k in range(a, b + 1):
            j = min(known[k], x["b"])
            vals.append(x["vals"][j - x["a"]] if j >= x["a"] else None)
        out.append({"a": a, "b": b, "legs": [[str(l_[0]).split("@")[0], l_[1]] for l_ in x["legs"]], "vals": vals,
                    "result": x["result"], "open": x["open"], "cut": cut})
    return out


def book_subject(ticker, group):
    """WHAT THIS CHART IS, AS A BOOK NAMES ITS INSTRUMENTS (2026-11-03): a security by its id; a lifelong cluster by its clustering and its
    id (lineage.Instruments: the book's KEY + id, of ITS clustering - the same id in another clustering is another cluster); any other
    group by its kind alone (no book trades it). -> (("security", id) | ("lineage", the clustering, id) | ("group", kind), its words)."""
    import selection as _sel
    if group is None:
        return ("security", ticker), str(ticker).split("@")[0]
    r = _sel.check(group["recipe"])
    if r["kind"] == "lineage":
        import lineage as _ln
        return ("lineage", _ln._grouping(r), r["id"]), "this lifelong cluster"
    return ("group", r["kind"]), "this " + {"super": "supercluster"}.get(r["kind"], r["kind"])


def universe_words(u):
    """A strategy's universe in words (what its book runs on)."""
    import dataset_query as dq
    if "lineages" in u:
        g = u["lineages"]
        return "the lifelong clusters of %s (%s candles over %s, re-formed each %s)" % (dq.UNIVERSE_WORDS.get(g.get("set"), g.get("set")), XT.words(g.get("res")), "all history" if g.get("window") == "all" else "%s candles" % g.get("window"), XT.words(g.get("cadence")))
    if "list" in u:
        return "a list of %d names" % len(u["list"])
    return dq.UNIVERSE_WORDS.get(u.get("kind"), str(u.get("kind")))


def _instrument(subject, B):
    """The book's instrument this chart's subject is, or None: a security by its id among the names the rule ran on; a lifelong cluster by
    its id among them when the book's clustering is the chart's (lineage.check: the same grouping) - never by the id alone."""
    if subject[0] == "security":
        return subject[1] if subject[1] in B["instruments"] else None
    if subject[0] == "lineage":
        import lineage as _ln
        u = B["universe"]
        if "lineages" not in u or _ln.check(u["lineages"]) != _ln.check(subject[1]):
            return None
        key = _ln.KEY + subject[2]
        return key if key in B["instruments"] else None
    return None


def chart_book(subject, words, spec, ex, cands, res, i1, cal=None, cl=None, book=None):
    """THE BOOK'S TRADES ON THIS CHART (2026-11-03: the trades on the
    clusters). A strategy that trades a universe is ONE book (strategy.book_fills, shared by every chart): on a chart whose subject is one
    of the book's instruments the chip's marks and boxes are THE TRADES THE BOOK TOOK on it - the same trades the Strategy pane lists - as
    of the visible end (a fill after it not yet made; a trade held there open), each box's path the chart's own closes (`cl` another
    series' on the chart's candles); a subject the book never ran on (SPY above a stack of lifelong clusters, a cluster of another
    clustering, a sector) draws nothing and says so. Before: a chart ran the rule on its subject alone - every signal, the slots ignored -
    boxes that were never the strategy's trades. `book`: a rig's hand book in place of strategy.book_fills."""
    import strategy as _eng
    cal = cal or XT.Calendar.xnys()
    N = len(cands)
    meta = {"engine": True, "rule": True, "book": True, "execution": ex.words(), "reads": ex.reads()}
    if not N:
        return _empty(meta)
    hi = N - 1 if i1 is None else max(0, min(N - 1, int(i1)))
    at = _c.through(cands[hi]) * 1_000_000                       # as of the moment the visible candle is read through, as every reader on a chart
    B = book if book is not None else _eng.book_fills(spec, res)
    meta.update({"decides": B["own"], "slots": B["slots"], "halted": [{"at": XT.wall(B["halted"]["at"]), "why": B["halted"]["why"]}] if B["halted"] and B["halted"]["at"] <= at else []})
    key = _instrument(subject, B)
    if key is None:
        return _empty(dict(meta, trades=0, notes=["%s is not one the strategy trades: its book runs on %s" % (words, universe_words(B["universe"]))]))
    fills = [f for f in B["fills"].get(key, []) if f["t_end"] <= at]
    oc, marks, rects, tagged = _boxes([(key, fills)], cands, hi, ex, cl)
    if B.get("board"):                                           # a board's trade says the share it held (2026-11-05): its opening fill's money
        for r_, t_ in zip(rects, [t for t in oc["trades"] if t["end"] >= 0]):
            r_["share"] = t_["fill0"]["qty"] * t_["fill0"]["price"]
    pos = [oc["pos"][k] for k in range(hi + 1)] + [None] * (N - hi - 1)
    n_not = B["notTaken"].get(key, 0)
    meta.update({"trades": sum(1 for x in rects if x["why"] != "open"), "assumed": sum(1 for x in tagged if x[7]),
                 "notes": ["the book's trades on %s: %d%s" % (words, len(rects), (" \u00b7 %d signals found no free slot" % n_not) if n_not else "")]})
    return {"cols": {"sig": pos}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


_LINES = Memo(8)                                               # a cluster's line beside its members: one data source per cluster (a run's cache key holds it; memo.py: the request threads share it)


def _line_source(group, source):
    """The members' data with the group's line beside them - the line the chart draws (group_line.records: the world matrix, one rule at
    every size), its closes alone."""
    import basket_strategy as BS
    import group_line as GL
    import selection as _sel
    key = (_sel.encode(group["recipe"]), group["avg"], group.get("born"), GL.read_id(group["recipe"]), id(source) if source is not None else None)
    ls = _LINES.get(key)
    if ls is None:
        ls = _LINES.put(key, BS.LineSource(source or TL.StoreSource(), BS.LINE, GL.records(group["recipe"], group["avg"]),
                                           born=group.get("born"), ended=GL.membership(group["recipe"])[1]))   # the line exists from the moment its members were chosen (selection.born): the engine refuses it before
    return ls


def _with_places(src, group, rule, cal):
    """THE LIFELONG CLUSTERS' PLACES A RULE READS (2026-11-02): each rank~l(line) the rule names, served as this lifelong cluster's own
    series of places (lineage.rank_table at its clustering's candles) - the source as it is when the rule names none."""
    import basket_strategy as BS
    import candles as _c
    import indicators as I
    import lineage as _ln
    import rule_strategy as RS
    import selection as _sel
    import group_facts as _gf
    names = set()
    for c in RS._clauses(rule):
        for sp, col in RS._value_keys(c):
            ul = I.universe_line(sp) if I.LINEAGE_RANK in str(sp) else None
            if ul is not None:
                names.add((ul[1], col or "top"))                        # a place read from either end (group_facts.end_series)
    if not names:
        return src
    r = _sel.check(group["recipe"])
    if r["kind"] != "lineage":
        raise ValueError("a rank among the lifelong clusters belongs to a lifelong cluster: this group is a %s" % r["kind"])
    lines = {}
    for nm, end in names:
        T = _ln.rank_table(_ln._grouping(r), group["avg"], nm[len(I.LINEAGE_RANK):-1])
        row = T["row"].get(r["id"])
        if row is None:
            raise ValueError("no lineage %s in its clustering's table" % r["id"])
        rows = [{"t": int(t), "o": None, "h": None, "l": None, "c": (None if v != v else float(v)), "v": None, "vw": None, "n": None} for t, v in zip(T["starts"].tolist(), T["rank" if end == "top" else "bottom"][row].tolist())]
        lines[_gf.end_series(nm + "~s" + BS.LINE, end)] = [_c.Rows.of(r["res"], rows, cal)]   # read for the name the run trades: the cluster's line
    return BS.Served(src, lines)


def chart_basket(group, what, ex, cands, res, i1, source=None, cal=None, run_res=None):
    """A STRATEGY ON A CLUSTER CHART (2026-10-06, library/basket_strategy.py) - `what` = ("rule", the rule) or ("swing", its name, its
    parameters): the members bought and sold together at the next open, the run cut at the visible end like any strategy's, drawn on the
    line - a mark at each entry (at the line's close it was decided on) and exit, a box per trade whose numbers are the members' real
    fills (its value path, worth 1 at the entry, scaled to the line there)."""
    import json as _json
    import basket_strategy as BS
    import candles as _c
    import group_line as GL
    cal = cal or XT.Calendar.xnys()
    start = group.get("bought")                       # the moment the group is bought at the open of (selection.bought): the run's key holds it
    src = _line_source(group, source)
    if what[0] == "rule":
        src = _with_places(src, group, what[1], cal)                # a lifelong cluster's place among its clustering's, under the name the rule reads it by
    MB = BS.Membership(*GL.membership(group["recipe"]))     # THE GROUP'S MEMBERS OVER TIME (2026-11-02): the trade holds them as the line does
    members = list(MB.names)
    notes = []
    if what[0] == "rule":
        import rule_strategy as RS
        if run_res:
            raise ValueError(RS.NO_RULE_SIZE)
        run_res = RS.decision_res(what[1], res)                   # it decides at the closes of the candles its words read
        wkey = ("rule", _json.dumps(what[1], sort_keys=True))
        make = lambda _rres: BS.rule_basket(BS.LINE, MB, what[1], res, follow=group["avg"])
        note = RS.checks_note(what[1], res)
        if note:
            notes.append(note)
    else:
        wkey = ("swing", what[1], tuple(what[2]))
        make = lambda eres: BS.swing_basket(BS.LINE, MB, what[1], list(what[2]), ex, eres, follow=group["avg"])
        if _rd.parse(what[1])["side"] == "both":
            notes.append(BS.SHORT_NOT_BUILT)
    got = _runs(BS.LINE, ("basket",) + wkey + (text(ex), tuple(members), tuple(MB.births), group["set"], float(group["floor"]), group["avg"], start),
                lambda src_, cal_, eres, end: BS.said(_go(("basket",) + wkey + (text(ex), tuple(members), tuple(MB.births), group["set"], float(group["floor"]), group["avg"], start, group.get("born"), eres, res),
                                                          lambda: BS.basket_runs(make(eres), cal_), src_, end, source is None)[0]),
                cands, res, i1, src, cal, run_res)
    if got is None:
        return _empty({"engine": True, "rule": True, "basket": len(members)})
    out, hi, at = got
    N = len(cands)
    keys = [c["t"] for c in cands[:hi + 1]]
    starts_, ends_ = [c["t"] * 1_000_000 for c in cands[:hi + 1]], [c["tEnd"] * 1_000_000 for c in cands[:hi + 1]]
    shown = []                                                 # the trades on the chart: (trade, its entry candle - -1 before the first, its exit candle or None)
    for t in list(out["trades"]) + ([out["open"]] if out["open"] else []):
        a = T.candle_of(t["entry_t"], starts_, ends_)          # the one rule (library/trades.py) - the line's own fills are stamped at these moments
        b = T.candle_of(t["exit_t"], starts_, ends_) if t.get("exit_t") is not None else None
        b = None if b is not None and b > hi else b            # an exit after the visible end: held there
        if a > hi or (b is not None and b < 0):
            continue                                           # entered after the visible end, or wholly before the first candle
        shown.append((t, a, b))
    line = [c.get("c") for c in cands[:hi + 1]]
    cl = list(line)
    door = TL.Door(TL.Clock(at), src, cal)                     # the members' candles as of the visible candle's moment
    since = min([cands[0]["t"] * 1_000_000] + [t["entry_t"] for t, a, _b in shown if a < 0])   # from the first shown trade's entry: a member's last close before the chart counts
    closes, endof = {}, {}
    for n in members:                                          # the members' closes, by their candles' start; each candle's end (a trade's segment is in force from its fills' moment)
        closes[n] = {}
        for c in door.candles(n, res, since):
            closes[n][c["t"] // 1_000_000] = c["c"]
            endof[c["t"] // 1_000_000] = c["t_end"]
    endof.update({c["t"]: c["tEnd"] * 1_000_000 for c in cands[:hi + 1]})
    marks, stopped = [], 0
    for t, a, b in shown:
        L0 = t["L0"]                                           # the line's close the entry was decided on
        end_k = b if b is not None else hi
        before = sorted(k for k in set().union(*[set(v) for v in closes.values()]) if k < keys[0]) if a < 0 else []   # a trade entered before the chart: its members' closes since the entry
        ses = keys[max(a, 0):end_k + 1]
        pv = dict(zip(before + ses, BS.trade_path(t, closes, before + ses, [endof[k] for k in before + ses])))
        for k in range(a + 1, end_k):
            cl[k] = L0 * pv[keys[k]]                           # the trade's path: the members' real value at each close, on the line's scale
        if a >= 0:
            marks.append({"t": a, "v": L0, "dir": "up"})
        if b is not None:
            marks.append({"t": b, "v": (L0 * t["value"]) if t.get("at_close") else (line[b - 1] if b > 0 and line[b - 1] is not None else line[b]), "dir": "down"})   # an exit at a close (its cluster ended) marked at that close
            stopped += 1 if t["stopped"] else 0
        else:
            cl[hi] = L0 * pv[keys[hi]]                         # still held: marked at the last visible close
    cs = T.closes_of({BS.LINE: cl}, len(starts_))
    oc = T.on_candles([(BS.LINE, out["fills"])], starts_, ends_, cs)   # THE TRADES (library/trades.py): the line's own fills, marked on its path
    rects = [rect_of(t, cs[BS.LINE]) for t in oc["trades"] if t["end"] >= 0]
    pos = oc["pos"] + [None] * (N - hi - 1)                    # held from the candle the members were bought, flat from the one they were sold
    halted = out["result"].halted
    meta = {"engine": True, "rule": what[0] == "rule", "basket": len(members), "execution": ex.words(), "reads": ex.reads(),
            "trades": sum(1 for x in rects if x["why"] != "open"), "stopped": stopped, "notes": notes,
            "halted": [{"at": XT.wall(halted["at"]), "why": halted["why"]}] if halted and halted["at"] <= at else []}
    return {"cols": {"sig": pos}, "marks": marks, "vlines": [], "rects": rects, "meta": meta}


_ASK = threading.local()                                          # this thread's ask: the rules it has decoded (decoding)


class decoding:
    """ONE DECODE OF A RULE PER ASK: inside `with decoding():` a rule's text is read and checked once (split_rule), whatever reads it again
    on this thread - an ask over a mix reads each sleeve's rule for its size, its run, its key and its reads. Nothing outlives the ask: the
    next one reads the rule as it is then. Asks nest: the outer one's decodes serve the inner."""

    def __enter__(self):
        self._was = getattr(_ASK, "rules", None)
        if self._was is None:
            _ASK.rules = {}
        return self

    def __exit__(self, *exc):
        if self._was is None:
            _ASK.rules = None
        return False


def split_rule(spec, chart_res):
    """'rule:<base64>' -> (the rule, its execution - each line's own (2026-10-17), checked against the rule's facts on a chart of `chart_res`
    candles: rule_strategy.lines_of). A chip made before its lines stated their execution (a ~x suffix beside the rule) is not converted -
    it says to add it again. Read once per ask (decoding): each reader its own copy of the rule."""
    import copy
    import indicators as I
    import rules as RL
    import rule_strategy as RS
    seen = getattr(_ASK, "rules", None)
    hit = seen.get((spec, chart_res)) if seen is not None else None
    if hit is not None:
        return copy.deepcopy(hit[0]), hit[1]
    if I.tag(spec, "x")[1] is not None:
        raise ValueError("this strategy chip was made before each of its lines stated its execution (2026-10-17) - remove it and add it again")
    rule = RL.decode(I.split_costs(spec)[0])
    lines = RS.lines_of(rule, chart_res)
    if seen is not None:
        seen[(spec, chart_res)] = (copy.deepcopy(rule), lines)
    return rule, lines


def _selftest():
    import random
    import simulate as S
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = XT.Calendar.xnys()
    b, ex = split_execution("swturnwigtrailwigre:2,0.5~xnext_open/resting/replaced")
    b2, ex2_ = split_execution("swturnwigfixedwig:2,1~xresting/resting/hit")
    chk("the spec carries its execution, only what applies: split and written back (the books' flagship: no unclear minute; a fixed stop: no form)",
        b == "swturnwigtrailwigre:2,0.5" and (ex.entry, ex.exit, ex.stop, ex.unclear) == ("next_open", "resting", "replaced", None) and text(ex) == "~xnext_open/resting/replaced"
        and (ex2_.stop, ex2_.unclear) == (None, "hit") and text(ex2_) == "~xresting/resting/hit" and split_execution("swturnwig:2") == ("swturnwig:2", None))
    bad = []
    for spec_ in ("swturnwig:2~xnext_open/at_close", "swturnwigtrailwig:2,1~xresting/next_open/trailing", "swturnwig:2~xresting/resting",
                  "swturnwigtrailwig:2,1~xnext_open/resting/replaced/hit", "swturnwig:2~xnext_open/resting/replaced", "swturnwigtrailwig:2,1~xnext_open/resting",
                  "swturnclwig:2~xnext_open/resting"):
        try:
            split_execution(spec_)
            bad.append(False)
        except ValueError:
            bad.append(True)
    chk("an execution that cannot be is refused in the spec: two moments, IBKR's trail not resting, a missing or a needless unclear minute, a form on a stop that does not trail or none on one that does, the closes not at the next open", all(bad), str(bad))
    chk("a strategy's spec in words, as a book's row says it",
        describe("swturnwigtrailwigre:2,0.5~xnext_open/resting/replaced") == "swing turn 2\u00d7wiggle \u00b7 trailing 0.5\u00d7wiggle \u2192 re-enter \u00b7 buy at the next open \u00b7 exits resting at their levels \u00b7 stop replaced at each decision",
        describe("swturnwigtrailwigre:2,0.5~xnext_open/resting/replaced"))
    rng = random.Random(7)
    k0 = cal.index("2019-01-02")
    px, cands = 50.0, []
    for d in cal.dates[k0:k0 + 500]:
        o = px * (1 + rng.gauss(0, 0.008)); c = o * (1 + rng.gauss(0, 0.02))
        cands.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, 0.008))), "l": min(o, c) * (1 - abs(rng.gauss(0, 0.008))), "c": c, "v": 1})
        px = c
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")
    src = TL.TapeSource({"T": [(DAY, cands), (FINE, [{"t": cal.open(c["date"]), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": 1} for c in cands])]})
    span_ms = lambda d: [x // 1_000_000 for x in XT.stretch(cal, d, d)]
    cands = [dict(c, dateStart=c["date"], t=span_ms(c["date"])[0], tEnd=span_ms(c["date"])[1]) for c in cands]   # the chart's candles: each its start and end
    ex2 = E.Execution("resting", "resting", "trailing", "hit")
    full = chart("T", "swturnwigtrailwigre", [2, 0.5], ex2, cands, "1D", None, source=src, cal=cal)
    i1 = 300
    part = chart("T", "swturnwigtrailwigre", [2, 0.5], ex2, cands, "1D", i1, source=src, cal=cal)
    _CACHE.clear()
    fresh = S.run(SS.Swing("T", "swturnwigtrailwigre", [2, 0.5], 1, ex2, "1D"), "T", TL.Truncated(src, cal, cands[i1]["tEnd"] * 1_000_000), cal, unclear="stopped")
    closed = [(x["a"], x["b"], round(x["p0"], 9), round(x["p1"], 9)) for x in part["rects"] if x["why"] != "open"]
    fresh_tr = []
    ent = None
    for f in fresh.fills:
        k = next(j for j, c in enumerate(cands) if cal.open(c["date"]) == f["session"])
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
    q = [{"t": a // 1_000_000, "tEnd": b // 1_000_000, "c": 10.0} for a, b in XT.spans(cal, cal.open(day), XT.et(day, "11:30"), "15m", TL.SESSION)]   # 09:30 .. 11:15, fifteen minutes each
    h1, h2 = XT.span(cal, cal.open(day), "1h"), XT.span(cal, XT.et(day, "10:30"), "1h")
    run = {"side": 1, "result": _types.SimpleNamespace(fills=[]),
           "cols": {"date": [day, day], "t": [h1[0], h2[0]], "t_end": [h1[1], h2[1]], "pos": [0, 0], "stop": [9.0, 9.5], "wait": [None, None]}}
    _p, stp, _w, _m, _r, _t = _draw([run], q, 7, ex)
    chk("a run's candle lands on the chart's candle in which it ended: the 09:30 hour's stop from the 10:15 candle, the 10:30 hour's from 11:15 - never before the hour is over",
        stp == [None, None, None, 9.0, 9.0, 9.0, 9.0, 9.5], stp)
    # THE RUN IS KEPT WITH HOW FAR ITS DATA REACHED (2026-10-31): the same chart and end asked twice, the data's reach moved between - run again
    class _Reach(TL.Source):
        def __init__(self):
            self.at = 0
        def records(self, name):
            return []
        def reached(self, name, t):
            return min(int(t), self.at)
    rsrc, calls = _Reach(), []
    runner = lambda src_, cal_, rres_, cut_: (calls.append(cut_), ["run %d" % len(calls)])[1]
    cands_r = [{"t": 1, "tEnd": 1_000, "forming": False}, {"t": 2, "tEnd": 2_000, "forming": False}]
    rsrc.at = 1_500_000_000                                          # the data short of the cut (2_000 ms)
    r1 = _runs("RIGT", ("k",), runner, cands_r, "1D", None, rsrc, cal)
    r2 = _runs("RIGT", ("k",), runner, cands_r, "1D", None, rsrc, cal)
    rsrc.at = 2_000_000_000                                          # the data reached the cut
    r3 = _runs("RIGT", ("k",), runner, cands_r, "1D", None, rsrc, cal)
    chk("THE RUN IS KEPT WITH HOW FAR ITS DATA REACHED: asked again with the data as it was, the kept run; the data reached the cut since, run again - never the run made short of it",
        len(calls) == 2 and r1[0] == r2[0] == ["run 1"] and r3[0] == ["run 2"], (calls, r1, r2, r3))
    # THE BOOK'S TRADES ON THIS CHART (2026-11-03): a hand book whose fills on T are the swing run's own (the run cut at bar 300: `fresh`) -
    # T's chart draws exactly those boxes as of bar 300 (the drawing is chart()'s own), the one held there open, nothing past it, and says
    # how many of T's signals found no free slot; a security the book never ran on draws nothing and says so; a lifelong cluster is the
    # book's instrument only in the book's own clustering - the same id in a clustering of another cadence is another cluster
    B = {"instruments": {"T", "U"}, "fills": {"T": list(fresh.fills)}, "notTaken": {"T": 2}, "own": "1D", "slots": 1, "universe": {"list": ["T", "U"]}, "halted": None}
    bk = chart_book(("security", "T"), "T", "rule:x", ex2, cands, "1D", i1, cal=cal, book=B)
    bk_closed = [(x["a"], x["b"], round(x["p0"], 9), round(x["p1"], 9)) for x in bk["rects"] if x["why"] != "open"]
    bk_open = [x for x in bk["rects"] if x["why"] == "open"]
    none = chart_book(("security", "X"), "X", "rule:x", ex2, cands, "1D", i1, cal=cal, book=B)
    g1 = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}
    B2 = dict(B, instruments={"\u2300x"}, fills={"\u2300x": list(fresh.fills)}, notTaken={}, universe={"lineages": g1, "avg": "members"})
    own_cl = chart_book(("lineage", dict(g1), "x"), "this lifelong cluster", "rule:x", ex2, cands, "1D", i1, cal=cal, book=B2)
    other = chart_book(("lineage", dict(g1, cadence="1M"), "x"), "this lifelong cluster", "rule:x", ex2, cands, "1D", i1, cal=cal, book=B2)
    chk("THE BOOK'S TRADES ON THIS CHART: the book's fills on T drawn as T's chart draws its own run - the same %d closed boxes as of bar 300, the open one at bar 300, nothing past it, the signals not taken said; a name the book never ran on draws nothing and says so; a lifelong cluster is the book's in its own clustering alone" % len(closed),
        bk_closed == closed and len(bk_open) <= 1 and all(x["b"] <= i1 for x in bk["rects"]) and bk["cols"]["sig"][i1 + 1:] == [None] * (len(cands) - i1 - 1) and bk["meta"]["trades"] == len(closed)
        and bk["meta"]["book"] is True and "2 signals found no free slot" in bk["meta"]["notes"][0]
        and none["rects"] == [] and none["meta"]["trades"] == 0 and "X is not one the strategy trades" in none["meta"]["notes"][0] and "a list of 2 names" in none["meta"]["notes"][0]
        and [(x["a"], x["b"]) for x in own_cl["rects"]] == [(x["a"], x["b"]) for x in bk["rects"]] and other["rects"] == [] and "this lifelong cluster is not one the strategy trades" in other["meta"]["notes"][0] and "re-formed each" in other["meta"]["notes"][0],
        (bk_closed[:3], closed[:3], bk["meta"].get("notes"), none["meta"].get("notes"), other["meta"].get("notes")))
    # ONE CUT FOR EVERY CHART READER; A STRUCTURE IS MADE OF ENDED CANDLES: a swing structure and a swing turn, on the chart's own candles
    # and on another series' larger candles, asked at a moment inside a candle under way, the series' candle before it ended after the
    # chart's last ended one - one unit and one next level, the turn's fill at the open of the candle under way in its reply; scrolled
    # back, one unit again. The structure is read as the chart reads it (indicators._series_asof: placed by the one cut on another series)
    import indicators as IND
    import swings as SW
    rng3 = random.Random(5)
    k3 = cal.index("2024-01-02")
    days3 = cal.dates[k3:k3 + 161]                                   # the last one under way
    px, rows3 = 40.0, []
    for j, d in enumerate(days3):
        drift = rng3.gauss(0, 0.02) if j < 150 else (-0.03 if j < 159 else 0.30)   # a fall that turns the swing down, then the jump that turns it up
        o = px * (1 + rng3.gauss(0, 0.004)); c = px * (1 + drift)
        rows3.append({"date": d, "o": o, "h": max(o, c) * (1 + abs(rng3.gauss(0, 0.006))), "l": min(o, c) * (1 - abs(rng3.gauss(0, 0.006))), "c": c, "v": 1})
        px = c
    under = days3[-1]
    seen_ms = (cal.open(under) + 1_800 * XT.NS) // 1_000_000           # half an hour into the session under way: what its data has seen
    src3 = TL.TapeSource({"S": [(DAY, rows3[:-1]), (FINE, [{"t": cal.open(r_["date"]), "o": r_["o"], "h": r_["o"], "l": r_["o"], "c": r_["o"], "v": 1} for r_ in rows3])]})
    scands3 = [{"t": span_ms(r_["date"])[0], "tEnd": span_ms(r_["date"])[1], "o": r_["o"], "h": r_["h"], "l": r_["l"], "c": r_["c"]} for r_ in rows3[:-1]]
    scands3.append({"t": span_ms(under)[0], "tEnd": span_ms(under)[1], "o": rows3[-1]["o"], "h": rows3[-1]["o"] * 1.08, "l": rows3[-1]["o"] * 0.95, "c": rows3[-1]["o"] * 1.01, "forming": True, "seen": seen_ms})   # as the chart serves it: its first half hour
    wide = XT.size_named(4, "hour")
    cands3 = []
    for d in days3[-8:]:
        for a_, b_ in XT.spans(cal, cal.open(d), cal.close(d), wide, TL.SESSION):
            cands3.append({"t": a_ // 1_000_000, "tEnd": b_ // 1_000_000, "c": None})
    cands3 = [c_ for c_ in cands3 if c_["t"] <= seen_ms][:-1] + [dict([c_ for c_ in cands3 if c_["t"] <= seen_ms][-1], forming=True, seen=seen_ms)]
    _b3, ex3 = split_execution("swturnclwig20:4~xnext_open/next_open")

    def both(chart_, size_, i1_):
        """(the structure, the turn) on a chart of `chart_` candles: the series' own, or another's larger ones placed by the one cut."""
        own_ = chart_ is scands3
        hi_ = len(chart_) - 1 if i1_ is None else i1_
        sw_ = IND._series_asof(SW.chip, "swingsclwig20", [4], scands3, hi_ if own_ else _c.known_index(scands3, chart_)[hi_])
        _CACHE.clear()
        tr_ = chart("S", "swturnclwig20", [4], ex3, chart_, size_, i1_, source=src3, cal=cal, run_res=None if own_ else DAY)
        return sw_, tr_
    said3 = []
    for chart_, size_ in ((scands3, DAY), (cands3, wide)):
        last_ = len(chart_) - 1
        sw_, tr_ = both(chart_, size_, None)
        swb, trb = both(chart_, size_, last_ - 5)
        tail_ = [v for v in sw_["cols"]["tail"] if v is not None]
        lvl = lambda m_: tail_[-1] * ((1 - m_["size"]["thr"]) if sw_["marks"][-1]["dir"] == "up" else (1 + m_["size"]["thr"]))   # the next turn's level from the running extreme, at its own size
        same = lambda a_, b_: a_ is not None and b_ is not None and abs(a_["thr"] - b_["thr"]) < 1e-12 and a_["at"] == b_["at"]
        buy_ = [m_ for m_ in tr_["marks"] if m_["t"] == last_ and m_["dir"] == "up"]
        said3.append((sw_["meta"]["size"], tr_["meta"]["size"], swb["meta"]["size"], trb["meta"]["size"]))
        chk("ONE CUT FOR EVERY CHART READER - %s: inside the candle under way the structure and the turn say one size read at one moment (%s) and one next level (%s), the up-turn at the series' candle that ended before it is the structure's last mark, the turn's buy at the open of the candle under way is in the reply; scrolled back 5 candles, one size again, another swing's"
            % ("on the chart's own candles" if chart_ is scands3 else "on another series' candles", sw_["meta"]["size"], round(lvl(sw_["meta"]), 4)),
            same(sw_["meta"]["size"], tr_["meta"]["size"]) and abs(lvl(sw_["meta"]) - lvl(tr_["meta"])) < 1e-9
            and sw_["marks"][-1]["dir"] == "up" and len(buy_) == 1 and abs(buy_[0]["v"] - rows3[-1]["o"]) < 1e-9 and any(r_["a"] == last_ and r_["why"] == "open" for r_ in tr_["rects"])
            and same(swb["meta"]["size"], trb["meta"]["size"]) and not same(swb["meta"]["size"], sw_["meta"]["size"]),
            (sw_["meta"]["size"], tr_["meta"]["size"], swb["meta"]["size"], trb["meta"]["size"], sw_["marks"][-1:], tr_["marks"][-2:]))
    chk("...one structure, however it is asked: the chart's own candles and another series' say the same size inside the candle under way", said3[0][0] == said3[1][0], said3)
    # ONE DECODE OF A RULE PER ASK: inside an ask a rule is read and checked once, each reader its own copy; outside, every read reads it
    import rules as RL_d
    import rule_strategy as RS_d
    spec_d = RL_d.encode({"buy": [{"while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}],
                          "sell": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}]})
    checked, lines_was, D_d = [], RS_d.lines_of, RS_d.own_res(RL_d.decode(spec_d))   # the size the real path reads the rule at: its own
    RS_d.lines_of = lambda rule_, res_="1D", chart_=None: (checked.append(1), lines_was(rule_, res_, chart_))[1]
    try:
        with decoding():
            r1, x1 = split_rule(spec_d, D_d)
            r1["slots"] = 99                                            # a reader changing its copy
            r2, x2 = split_rule(spec_d, D_d)
        inside = len(checked)
        split_rule(spec_d, D_d)
        split_rule(spec_d, D_d)
        outside = len(checked) - inside
    finally:
        RS_d.lines_of = lines_was
    chk("ONE DECODE OF A RULE PER ASK: read twice inside an ask, checked once and each reader its own copy (one's change is not the other's); outside an ask, each read checks it",
        inside == 1 and outside == 2 and "slots" not in r2 and x1 is x2, (inside, outside, r2.get("slots")))
    # A RULE OF THE MEMBER WITH BOTH SIDES: each member's run on its own candles, every box tagged with its member and its side - a long
    # where its buy line entered, a short where its sell line entered - drawn on its line (its level over its close, one factor a member),
    # a short box's % the mirror of the member's own move between its fills; by hand on two members of a hand group (closes ->
    # A 100 100 100 106 109 99 97 104 108 103 98 97, B 50 50 50 48 46 47 49 48 45 44 46 47, each candle opening at the close before)
    import group_line as GL_m
    k_m = cal.index("2025-03-03")
    days_m = cal.dates[k_m:k_m + 12]
    cl_m = {"A": [100, 100, 100, 106, 109, 99, 97, 104, 108, 103, 98, 97], "B": [50, 50, 50, 48, 46, 47, 49, 48, 45, 44, 46, 47]}
    rows_m = {n: [{"date": d, "o": float(c_[max(i - 1, 0)]), "h": float(max(c_[max(i - 1, 0)], c_[i])), "l": float(min(c_[max(i - 1, 0)], c_[i])), "c": float(c_[i]), "v": 1, "vw": float(c_[i])} for i, d in enumerate(days_m)] for n, c_ in cl_m.items()}
    src_m = TL.TapeSource({n: [(DAY, rs_), (FINE, [{"t": cal.open(r_["date"]), "o": r_["o"], "h": r_["h"], "l": r_["l"], "c": r_["c"], "v": 1} for r_ in rs_])] for n, rs_ in rows_m.items()})
    cands_m = [{"date": d, "dateStart": d, "t": span_ms(d)[0], "tEnd": span_ms(d)[1], "c": 1.0} for d in days_m]
    fac = {"A": 2.0, "B": 0.5}                                                # each member's line over its close
    import rules as RL_m
    import rule_strategy as RS_m
    ab, bl = {"src": "close", "what": "above", "obj": {"src": "sma:3"}}, {"src": "close", "what": "below", "obj": {"src": "sma:3"}}
    rule_m = {"buy": [{"while": [ab], "exec": "next_open"}, {"while": [ab], "exec": "next_open", "act": "leave"}],
              "sell": [{"while": [bl], "exec": "next_open"}, {"while": [bl], "exec": "next_open", "act": "enter"}]}
    RL_m.check(rule_m)
    was_m = (GL_m.member_lines, globals()["_members_source"], __import__("indicators").series_candles, globals()["_line_source"])
    globals()["_line_source"] = lambda group, source: source                   # the rig's tape holds the line itself
    GL_m.member_lines = lambda recipe, avg, res, t0, t1: {"members": ["A", "B"], "m": [[fac[n] * c_ for c_ in cl_m[n]] for n in ("A", "B")]}
    globals()["_members_source"] = lambda group, specs, ms, res, cut, source, cal_: src_m
    __import__("indicators").series_candles = lambda m, *a_, **k_: [{"t": span_ms(d)[0], "tEnd": span_ms(d)[1], "c": float(c_)} for d, c_ in zip(days_m, cl_m[m])]
    try:
        _CACHE.clear()
        got_m = _members({"recipe": None, "avg": None}, rule_m, RS_m.lines_of(rule_m, DAY), cands_m, DAY, None, None, cal, (None, None))
        each_v = {"src": "each(close~/~othersgeo)", "what": "above", "obj": {"num": 0}}   # a rule of the member: the member's line read (served 1 at every candle)
        rule_v = dict(rule_m, sell=rule_m["sell"] + [{"while": [each_v, {"src": "group:value", "what": "below", "obj": {"num": 0}}], "exec": "next_open"}])   # the same trades, the group's value read (never below 0)
        RL_m.check(rule_v)
        import basket_strategy as BS_v
        lines_v = {RS_m.member_series(sp_, m_, col_): [_c.Rows.of(DAY, [{"t": span_ms(d)[0] * 1_000_000, "o": None, "h": None, "l": None, "c": 1.0, "v": None, "vw": None, "n": None} for d in days_m], cal)] for sp_, col_ in RS_m.member_specs(rule_v) for m_ in ("A", "B")}
        globals()["_members_source"] = lambda group, specs, ms, res, cut, source, cal_: BS_v.Served(src_m, lines_v)
        got_v = _members({"recipe": None, "avg": None}, rule_v, RS_m.lines_of(rule_v, DAY), cands_m, DAY, None, None, cal, (None, None))
        import basket_strategy as BS_k                                                           # THE CLUSTER'S OWN CANDLE IN A RULE OF THE MEMBER: spelled with the line's key, the run reads the line (the cluster's level 212 where A closes 106), never the member's close
        rows_l = [{"date": d, "o": float(2 * cl_m["A"][max(i, 0)]), "h": float(2 * cl_m["A"][i]), "l": float(2 * cl_m["A"][i]), "c": float(2 * cl_m["A"][i]), "v": 1, "vw": float(2 * cl_m["A"][i])} for i, d in enumerate(days_m)]
        src_ml = TL.TapeSource({n: [(DAY, rs_), (FINE, [{"t": cal.open(r_["date"]), "o": r_["o"], "h": r_["h"], "l": r_["l"], "c": r_["c"], "v": 1} for r_ in rs_])] for n, rs_ in dict(rows_m, **{BS_k.LINE: rows_l}).items()})
        over150 = lambda key_: [each_v, {"src": key_, "what": "above", "obj": {"num": 150}}]
        rule_key = {"buy": [{"while": over150("close~s" + BS_k.LINE), "exec": "next_open"}], "sell": [{"while": [{"src": "close~s" + BS_k.LINE, "what": "below", "obj": {"num": 150}}], "exec": "next_open"}]}
        rule_bare = {"buy": [{"while": over150("close"), "exec": "next_open"}], "sell": [{"while": [{"src": "close", "what": "below", "obj": {"num": 150}}], "exec": "next_open"}]}
        got_k = {}
        for nm_, rl_ in (("key", rule_key), ("bare", rule_bare)):
            RL_m.check(rl_)
            lines_k = {RS_m.member_series(sp_, m_, col_): [_c.Rows.of(DAY, [{"t": span_ms(d)[0] * 1_000_000, "o": None, "h": None, "l": None, "c": 1.0, "v": None, "vw": None, "n": None} for d in days_m], cal)] for sp_, col_ in RS_m.member_specs(rl_) for m_ in ("A", "B")}
            globals()["_members_source"] = lambda group, specs, ms, res, cut, source, cal_, lines_k=lines_k: BS_v.Served(src_ml, lines_k)
            _CACHE.clear()
            got_k[nm_] = _members({"recipe": None, "avg": None}, rl_, RS_m.lines_of(rl_, DAY), cands_m, DAY, None, None, cal, (None, None))
        gb_n = {"src": "position:value", "what": "below", "obj": {"num": 0}}                       # a name's rule reading its position's value (never below 0)
        rule_n = {"buy": [{"while": [ab], "exec": "next_open"}], "sell": [{"while": [bl], "exec": "next_open"}, {"while": [gb_n], "exec": "next_open"}]}
        RL_m.check(rule_n)
        _CACHE.clear()
        got_n = chart_rule("A", rule_n, RS_m.lines_of(rule_n, DAY), cands_m, DAY, None, source=src_m, cal=cal)
        rule_n0 = {"buy": rule_n["buy"], "sell": rule_n["sell"][:1]}
        _CACHE.clear()
        got_n0 = chart_rule("A", rule_n0, RS_m.lines_of(rule_n0, DAY), cands_m, DAY, None, source=src_m, cal=cal)
        rows_h = [dict(r_, o=93.0, l=min(r_["l"], 93.0), h=max(r_["h"], 93.0)) if i == 6 else r_ for i, r_ in enumerate(rows_m["A"])]   # A's candle 6 opens at 93, not at the close before it (99): the leaving fill is not the last close
        src_h = TL.TapeSource({"A": [(DAY, rows_h), (FINE, [{"t": cal.open(r_["date"]), "o": r_["o"], "h": r_["h"], "l": r_["l"], "c": r_["c"], "v": 1} for r_ in rows_h])]})
        half = XT.size_named(4, "hour")
        cands_h = [{"date": d, "dateStart": d, "t": a_ // 1_000_000, "tEnd": b_ // 1_000_000, "c": 1.0} for d in days_m for a_, b_ in XT.spans(cal, cal.open(d), cal.close(d), half, TL.SESSION)]   # two chart candles to a day
        rule_h = {"buy": [{"while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}],
                  "sell": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "sma:3~s/1D"}}], "exec": "next_open"}]}   # a rule that decides once a day, drawn on a chart of half-day candles
        RL_m.check(rule_h)
        _CACHE.clear()
        got_h1 = chart_rule("A", rule_h, RS_m.lines_of(rule_h, DAY), cands_m, DAY, None, source=src_h, cal=cal)
        _CACHE.clear()
        got_h2 = chart_rule("A", rule_h, RS_m.lines_of(rule_h, half), cands_h, half, None, source=src_h, cal=cal)
    finally:
        GL_m.member_lines, globals()["_members_source"], __import__("indicators").series_candles, globals()["_line_source"] = was_m
    boxes = sorted((x["member"], x["side"], x["a"], x["b"], round(x["p0"], 9), round(x["p1"], 9), x["why"] == "open") for x in got_m["rects"])
    hand_b = sorted([("A", "long", 4, 6, 212.0, 198.0, False), ("A", "short", 7, 8, 194.0, 208.0, False), ("A", "long", 9, 10, 216.0, 206.0, False), ("A", "short", 11, 11, 196.0, 194.0, True),
                     ("B", "short", 4, 7, 24.0, 24.5, False), ("B", "short", 9, 11, 22.5, 23.0, False)])
    pct_m = {(x["member"], x["a"]): x["pct"] for x in got_m["rects"]}
    chk("A RULE OF THE MEMBER WITH BOTH SIDES, by hand: A bought at 4 (106 > SMA 102), sold at 6 (99 < 104.7), short at 7 (97 < 101.7, flat: two opens), bought back at 8 (104 > 100), bought at 9, sold at 10, "
        "short at 11 and held; B short at 4 (48 < 49.3), bought back at 7 (49 > 47.3), short at 9, bought back at 11 - every box tagged with its member and its side, drawn at the member's factor (A x 2, B x 0.5); "
        "a short box's %% the mirror of its member's own opens: A 97 -> 104 is %.4f %%, B 48 -> 49 %.4f %%" % (-(104 / 97 - 1) * 100, -(49 / 48 - 1) * 100),
        boxes == hand_b and abs(pct_m[("A", 7)] + (104 / 97 - 1) * 100) < 1e-9 and abs(pct_m[("B", 4)] + (49 / 48 - 1) * 100) < 1e-9 and abs(pct_m[("B", 9)] + (46 / 45 - 1) * 100) < 1e-9
        and got_m["meta"]["members"] == ["A", "B"] and got_m["meta"]["trades"] == 5, (boxes, pct_m, got_m["meta"]))
    eqA = lambda c_, p0_, s_: 1 + s_ * (c_ / p0_ - 1)                          # a leg's equity: 1 at its fill, 1 + sign x (close / fill - 1) after
    hv = {}                                                                    # the hand: each stretch's values and result, from the served boxes' fills and the members' closes (never the reply's stretches)
    hv[1] = [100 * (eqA(109, 106, 1) + eqA(46, 48, -1)) / 2, 100 * (eqA(99, 106, 1) + eqA(47, 48, -1)) / 2]                       # A long from 106, B short from 48: candles 4 and 5, 100 at the entry
    hv[2] = [100 * (eqA(99, 106, 1) + eqA(49, 48, -1)) / (eqA(99, 106, 1) + eqA(47, 48, -1))]                                      # A leaves at the open of 6 (99): its leaving fill's equity stays in; B alone from here
    hv[3] = [100 * eqA(104, 97, -1)]                                                                                               # B out at 49 as A short enters at 97: nothing held between them, so a new position - 100 at A's fill
    hv[4] = [100 * (eqA(103, 108, 1) + eqA(44, 45, -1)) / 2]                                                                       # a new position at 9: A long from 108, B short from 45
    hv[5] = [100 * (eqA(103, 108, 1) + eqA(46, 45, -1)) / (eqA(103, 108, 1) + eqA(44, 45, -1))]
    hv[6] = [100 * eqA(97, 98, -1)]                                                                                                # B out at 46 as A short enters at 98: a new position again; still held at the end
    res_h = {1: hv[1][-1] - 100, 2: hv[2][-1] - 100, 3: hv[3][-1] - 100, 4: hv[4][-1] - 100, 5: hv[5][-1] - 100, 6: hv[6][-1] - 100}        # 3: all closed at the open of 8, A out at 104 - the value at the leaving fill is the close of 7 itself (104), so the same as its last value
    hand_s = [(4, 5, [["A", "long"], ["B", "short"]], hv[1], res_h[1], False), (6, 6, [["B", "short"]], hv[2], res_h[2], False), (7, 7, [["A", "short"]], hv[3], res_h[3], False),
              (9, 9, [["A", "long"], ["B", "short"]], hv[4], res_h[4], False), (10, 10, [["B", "short"]], hv[5], res_h[5], False), (11, 11, [["A", "short"]], hv[6], res_h[6], True)]
    same = lambda got_, hand_: len(got_) == len(hand_) and all((x_["a"], x_["b"], x_["legs"], x_["open"]) == (h_[0], h_[1], h_[2], h_[5]) and len(x_["vals"]) == len(h_[3]) and all(abs(u_ - w_) < 1e-9 for u_, w_ in zip(x_["vals"], h_[3])) and abs(x_["result"] - h_[4]) < 1e-9 and not x_["cut"] for x_, h_ in zip(got_, hand_))
    prod_a = (1 + res_h[1] / 100) * (1 + res_h[2] / 100)                                                                            # the first position (4 to 6) as its stretches multiply
    pair = lambda a_, b_: eqA(a_[0], a_[1], 1) + eqA(b_[0], b_[1], -1)                                                              # A long and B short, as the chain of closes steps them
    chain_a = (pair((109, 106), (46, 48)) / 2) * (pair((99, 106), (47, 48)) / pair((109, 106), (46, 48))) * ((eqA(99, 106, 1) + eqA(49, 48, -1)) / pair((99, 106), (47, 48)))   # 100 at 4, each close times (equities now / equities before)
    chk("WHAT IS HELD TOGETHER IS A STRETCH, a rule of the member on a group's chart: by hand from the served boxes' fills and the members' closes - the candle in which what is held changes belongs to the stretch that follows (6: A out at 99, B stays; 7: B out at 49 as A short comes in at 97, nothing held between them: a new position from 100; 9: another, A long 108 and B short 45; 10: A out; 11: B out as A short comes in at 98: a new one), each stretch from 100 over the close before its first candle (or 100 at an entry), its result its last value less 100, the leaving fill's where all is closed (8); the first position's two stretches multiply to its own chain of closes (the third is a position of its own); a rule that reads no value serves the same, and none serves the value column",
        same(got_v["stretches"], hand_s) and same(got_m["stretches"], hand_s) and abs(prod_a - chain_a) < 1e-9 and "value" not in got_v["cols"] and "value" not in got_v["meta"], (got_v["stretches"], got_m["stretches"]))
    chk("THE CLUSTER'S CANDLE IN A RULE OF THE MEMBER IS THE CLUSTER'S LINE: a row spelled with the line's key (close over 150) reads the line (212 where A closes 106) - both members enter at the open after the first close and stay held; the same row spelled bare reads each member's own close (106, 48), never over 150 - no entry",
        got_k["key"]["cols"]["sig"][0] == 0 and all(x == 2 for x in got_k["key"]["cols"]["sig"][1:]) and got_k["bare"]["rects"] == [] and sorted(x["member"] for x in got_k["key"]["rects"]) == ["A", "B"],
        (got_k["key"]["cols"]["sig"], got_k["bare"]["rects"]))
    hand_n1 = [100 * 109 / 106, 100 * 99 / 106]                                                # A long from 106 at candle 4 (closes 109, 99), out at the open of 6 (99)
    chk("A NAME'S RULE SERVES ITS STRETCHES TOO, one for each trade it holds alone: A long from 106 over candles 4 and 5 (100 x close / the fill: %.6f, %.6f), its result the leaving fill's (99 / 106 - 1); the next from 8, 100 at its fill (104): 108; each a single leg; the column of the value is gone" % tuple(hand_n1),
        len(got_n["stretches"]) >= 2 and (got_n["stretches"][0]["a"], got_n["stretches"][0]["b"], got_n["stretches"][0]["legs"], got_n["stretches"][0]["open"]) == (4, 5, [["A", "long"]], False)
        and all(abs(u_ - w_) < 1e-9 for u_, w_ in zip(got_n["stretches"][0]["vals"], hand_n1)) and abs(got_n["stretches"][0]["result"] - (99 / 106 - 1) * 100) < 1e-9 and got_n["stretches"][1]["a"] == 8
        and abs(got_n["stretches"][1]["vals"][0] - 100 * 108 / 104) < 1e-9 and all(len(x_["legs"]) == 1 for x_ in got_n["stretches"]) and "value" not in got_n["cols"] and "value" not in got_n["meta"], got_n["stretches"])
    # A STRETCH IS PLACED BY THE MOMENTS WHAT IS HELD CHANGED, AS ITS BOXES ARE, AT EVERY CANDLE SIZE: a rule that decides once a day (buys at the open of
    # day 4, sells at the open of day 6: the leaving fill 93, not the close before it 99; again from 8 to 10), drawn on the day's own candles and on candles
    # of half a day - each stretch lies from its box's first candle to the one before its box's last (the candle of the leaving fill is the next stretch's or none),
    # its values by its own steps known at the moment each candle is read through, its result by the leaving fill
    day_end = [c_["tEnd"] for c_ in cands_m]                                                 # a step (a day's close) is known at its candle's end
    cl_a = cl_m["A"]
    steps_h = [(4, 5, 106.0, 93.0), (8, 9, 104.0, 103.0)]                                    # each position: its steps, its fill, its leaving fill
    def hand_frames(got_):
        boxes_ = sorted((x_["a"], x_["b"]) for x_ in got_["rects"] if x_["why"] != "open")
        return [(a_, b_ - 1) for a_, b_ in boxes_]
    def hand_vals(chart_, frame_, steps_):
        out_ = []
        for k_ in range(frame_[0], frame_[1] + 1):
            known_ = [j_ for j_ in range(steps_[0], steps_[1] + 1) if day_end[j_] <= _c.through(chart_[k_])]
            out_.append(None if not known_ else 100 * cl_a[known_[-1]] / steps_[2])
        return out_
    def placed(got_, chart_, frames_):
        st_ = got_["stretches"]
        return len(st_) == len(frames_) == len(steps_h) and all(
            (x_["a"], x_["b"], x_["legs"], x_["open"], x_["cut"]) == (f_[0], f_[1], [["A", "long"]], False, False) and len(x_["vals"]) == len(hand_vals(chart_, f_, s_))
            and all((u_ is None and w_ is None) or (u_ is not None and w_ is not None and abs(u_ - w_) < 1e-9) for u_, w_ in zip(x_["vals"], hand_vals(chart_, f_, s_)))
            and abs(x_["result"] - (s_[3] / s_[2] - 1) * 100) < 1e-9 for x_, f_, s_ in zip(st_, frames_, steps_h))
    fr1, fr2 = hand_frames(got_h1), hand_frames(got_h2)
    chk("A STRETCH LIES UNDER ITS BOXES AT THE RULE'S OWN SIZE: bought at the open of 4 (106), sold at the open of 6 at 93 (the close before it is 99), again 8 to 10 - the stretches (4, 5) and (8, 9), the values 100 x close / the fill, the first's result the leaving fill's (93 / 106 - 1 = %.4f %%, not the last close's)" % ((93 / 106 - 1) * 100),
        fr1 == [(4, 5), (8, 9)] and placed(got_h1, cands_m, fr1), (fr1, got_h1["stretches"]))
    chk("...AND AT CANDLES OF HALF A STEP: the same boxes on two candles to a day are (8, 12) and (16, 20) - the stretches (8, 11) and (16, 19), not a step late; each candle holds its stretch's value at the last step known when it is read through (None before the first step's close is known: on the day's two candles it is not yet), the result as before",
        fr2 == [(8, 11), (16, 19)] and placed(got_h2, cands_h, fr2) and got_h2["stretches"][0]["vals"][0] is None, (fr2, got_h2["stretches"]))
    ms_ = lambda x_: x_ * 1_000_000
    cs_ = [{"t": 50 * k_, "tEnd": 50 * (k_ + 1), "c": 1.0} for k_ in range(7)]               # candles 50 ms each; the steps are read at 110, 210, 310 - later than the two candles of the step's span
    ends_s = [ms_(110), ms_(210), ms_(310)]
    sx = lambda a_, b_, t0_, t1_, vals_, open_=False: {"a": a_, "b": b_, "legs": [["A@x", "long"]], "vals": vals_, "result": vals_[-1] - 100, "open": open_, "t0": None if t0_ is None else ms_(t0_), "t1": None if t1_ is None else ms_(t1_)}
    got_s = _stretches(ends_s, [sx(0, 1, 10, 210, [101.0, 102.0]), sx(2, 2, 210, None, [103.0], True)], cs_, 6)
    got_c = _stretches(ends_s, [sx(0, 1, -5, 60, [101.0, 102.0]), sx(2, 2, -9, -1, [103.0]), sx(2, 2, 60, 60, [104.0]), sx(2, 2, 400, None, [105.0], True)], cs_, 6)
    chk("A STRETCH IS PLACED BY THE MOMENTS OF ITS FILLS ON THE CHART'S CANDLES (trades.candle_of): fills at 10 and 210 ms on candles of 50 ms are candles 0 to 3 (the end's candle is the next's), the open one from 4 to the last; the values are the last of its own steps known at the moment each is read through (steps known at 110, 210, 310: candle 2 and 3 read the first step, candle 6 the third) - None before; a stretch begun before the first candle is cut at 0, one wholly before it is not served, one inside one candle keeps it, one after the chart is not served",
        [(x_["a"], x_["b"], x_["vals"], x_["cut"], x_["open"], x_["result"]) for x_ in got_s] == [(0, 3, [None, None, 101.0, 101.0], False, False, 102.0 - 100), (4, 6, [None, None, 103.0], False, True, 3.0)]
        and [(x_["a"], x_["b"], x_["cut"]) for x_ in got_c] == [(0, 0, True), (1, 1, False)], (got_s, got_c))
    def by_steps(ends, stretches, cands, hi):                                                  # the break: placed by the step indexes (the last step at or before the moment read through lies in it)
        import bisect
        out_ = {}
        for k_ in range(hi + 1):
            j_ = bisect.bisect_right(ends, _c.through(cands[k_]) * 1_000_000) - 1
            for n_, x_ in enumerate(stretches):
                if x_["a"] <= j_ <= x_["b"]:
                    y_ = out_.setdefault(n_, {"a": k_, "b": k_, "vals": []})
                    y_["b"] = k_
                    y_["vals"].append(x_["vals"][j_ - x_["a"]])
                    break
        return [(y_["a"], y_["b"]) for n_, y_ in sorted(out_.items())]
    chk("...PLACED BY THE STEPS (the landed way) IS RED: the same case lies later than its fills (steps known at 110 and 210 put the first stretch at 2 to 5 on the half-step candles)",
        by_steps(ends_s, [sx(0, 1, 10, 210, [101.0, 102.0]), sx(2, 2, 210, None, [103.0], True)], cs_, 6) != [(x_["a"], x_["b"]) for x_ in got_s], by_steps(ends_s, [sx(0, 1, 10, 210, [101.0, 102.0]), sx(2, 2, 210, None, [103.0], True)], cs_, 6))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
