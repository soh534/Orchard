"""THE SAME-AT-EVERY-SIZE RIG (2026-10-11: a candle is one concept at every size; its size is only a parameter value).

One sequence of 60 candles made by a fixed recipe (sequence(): no vendor's numbers - each open gapped from the last close, each range uneven, the volume moving with the price)
- is handed to the app unchanged as candles of every size: laid out by THE ONE CUT (exchange_time.spans) from 2019-01-02, one made-up
security per size, and written as Polygon would send it (each candle's session minutes and each session's whole-market day, the two
records agreeing) into an archive of the rig's own; the app prepares its store from that archive and reads it as it always does. The
numbers are the same, so every answer counted in candles must be the same at every size, and the same as the answer worked out on the
sequence alone: the candles' values, each indicator's value at each candle, the strategy's trades (entry and exit candle, prices).

Today's failures are listed in app/size_rig_known.txt; the run is red when a check fails that the list does not name, or passes that it
does (the list only shrinks: `--shrink`). The rebuild to one candle at every size is done when the list is empty.

  python app/size_rig.py            the checks against the list (the gate's command)
  python app/size_rig.py --first    write the first list (refused once it exists)
  python app/size_rig.py --shrink   drop the checks that pass from the list (refused when a check fails that it does not name)
"""
import datetime as dt
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))
import scratch                                            # noqa: E402

WORLD = Path(scratch.folder(prefix="orchard-sizes-"))
os.environ["ORCHARD_LOCAL"] = str(WORLD)                 # the rig's own world, before any library module reads where the data lives
os.environ["ORCHARD_STATE"] = str(WORLD / "state")

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np                                        # noqa: E402
import exchange_time as XT                                # noqa: E402
import candles_archive as arc                             # noqa: E402
import candle_store as cs                                 # noqa: E402
import dataset_query as dq                                # noqa: E402
import polygon_fetch as pf                                # noqa: E402
import candles as C                                       # noqa: E402
import indicators as I                                    # noqa: E402
import rules                                              # noqa: E402

KNOWN = HERE / "size_rig_known.txt"
SIZES = ("1m", "15m", "1h", "4h", "1D", "1W", "1M")       # the sizes the sequence is handed over as
START = "2019-01-02"
SPECS = ("sma:3", "ema:5", "rsi:3", "atr:3", "macd:3,6,3", "cmf:5")
NS = XT.NS
MS = 1_000_000                                            # nanoseconds in a millisecond (Polygon stamps in milliseconds)
SESSION = (False, True, False)                            # the parts of the day the sequence's candles lie in: the session alone


def first_n(cal, size, n):
    """The first n candles of `size` from START's 04:00, in the session: [(start, end)] nanoseconds - the one cut lays them out."""
    t0 = XT.et(START, "04:00")
    reach = 10 * 24 * 3600 * NS
    while True:
        got = XT.spans(cal, t0, t0 + reach, size, parts=SESSION)
        if len(got) >= n:
            return got[:n]
        reach *= 2


def split_int(total, k):
    """`total` (an integer) in k integer parts summing to it exactly."""
    q, r = divmod(int(total), k)
    return [q + 1 if j < r else q for j in range(k)]


def finest_rows(cal, a, b, c):
    """One candle of the sequence (values c) over [a, b) as the session's 1-minute candles inside it, Polygon's dicts: the first opens at
    its open, each opens at the last one's close, the closes walk straight to its close, the first holds its high and the last its low;
    volume and trade count split exactly; every one priced at its VWAP."""
    units = XT.spans(cal, a, b, "1m", parts=SESSION)
    k = len(units)
    closes = [c["o"] + (c["c"] - c["o"]) * (j + 1) / k for j in range(k)]
    closes[-1] = c["c"]
    vols = split_int(round(c["v"] * 1_000_000), k)
    trades = split_int(c["n"], k)
    out, prev = [], c["o"]
    for j, (s, _e) in enumerate(units):
        o, cl = prev, closes[j]
        hi, lo = max(o, cl), min(o, cl)
        if j == 0:
            hi = c["h"]
        if j == k - 1:
            lo = c["l"]
        out.append({"t": s // MS, "o": o, "h": hi, "l": lo, "c": cl, "v": vols[j] / 1_000_000, "vw": c["vw"], "n": trades[j]})
        prev = cl
    return out


def assemble(rows):
    """Rows of candles as one candle: the first's open, the highest high, the lowest low, the last's close, volumes and trades added,
    the VWAP weighted by volume."""
    v = sum(r["v"] for r in rows)
    return {"o": rows[0]["o"], "h": max(r["h"] for r in rows), "l": min(r["l"] for r in rows), "c": rows[-1]["c"], "v": v,
            "vw": sum(r["vw"] * r["v"] for r in rows) / v, "n": sum(r["n"] for r in rows)}


def reply(size, scope, frm, to, results):
    body = json.dumps({"results": results, "status": "OK"}).encode("utf-8")
    now = time.time()
    return {"size": size, "scope": scope, "url": "rig://%s/%s/%s/%s" % (size, scope, frm, to), "asked": {"from": frm, "to": to},
            "asked_at": now, "got_at": now, "pages": [body]}


def build_world(cal, seq):
    """The made-up securities (one per size) and their records, written as Polygon would send them, prepared as the app prepares
    them; returns {size: (the security's id, its first session, its last session)} and the in-memory dataset."""
    n = len(seq)
    by_month, by_session, made = {}, {}, {}
    for j, size in enumerate(SIZES):
        ticker = "SZ" + "ABCDEFGHIJ"[j]
        lay = first_n(cal, size, n)
        world_lay[size] = lay
        rows = []
        for (a, b), c in zip(lay, seq):
            rows += finest_rows(cal, a, b, c)
        for r in rows:
            d = XT.label_at(cal, r["t"] * 1_000_000)
            by_month.setdefault((ticker, d[:7]), []).append(r)
            by_session.setdefault(d, {}).setdefault(ticker, []).append(r)
        d0, d1 = XT.label_at(cal, lay[0][0]), XT.label_at(cal, lay[-1][1] - 1)
        made[size] = (ticker + "@" + d0, ticker, d0, d1)
    for (ticker, month), rows in sorted(by_month.items()):
        y, m = map(int, month.split("-"))
        last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()
        arc.add(reply("1minute", ticker, month + "-01", last, rows), cal=cal)
    for d, per in sorted(by_session.items()):
        close_ms = XT.parts_ns(cal, d)[2] // MS
        arc.add(reply("1day", pf.MARKET, d, d, [dict(assemble(rows), T=ticker, t=close_ms) for ticker, rows in sorted(per.items())]), cal=cal)
    for _sid, ticker, _d0, _d1 in made.values():
        cs.refresh("1m", ticker)
    cs.refresh_market("1D")
    dates = [d for d in cal.dates if min(v[2] for v in made.values()) <= d <= max(v[3] for v in made.values())]   # a candle holding START may begin before it (its week)
    recs = []
    for sid, ticker, d0, d1 in made.values():
        recs.append({"t": sid, "label": ticker, "holder": False, "labels": [[ticker, d0, d1]], "stretches": [[ticker, *XT.stretch(cal, d0, d1)]], "split_moments": [], "first": dates.index(d0), "last": dates.index(d1),
                     "splits": [], "sector": None, "kind": "stock", "type": "CS", "off": {}, "life": [0, None]})   # alive (world.facts life: open to the right)
    full = {"mtime": 1.0, "dates": dates, "buf": b"", "cell": np.dtype("<i8"), "scales": {}, "null": -2 ** 63, "fields": [], "recs": recs,
            "by_t": {m["t"]: m for m in recs}, "coverage": {}, "matrix": None}
    return {size: (v[0], v[2], v[3]) for size, v in made.items()}, full


def close(a, b):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, dict) or isinstance(b, dict):
        return isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)


def truth_trades(seq):
    """The strategy worked out on the sequence alone: buy at the next candle's open after SMA 3 crosses above SMA 5, sell at the next
    candle's open after it crosses below (a cross: at or below at the candle before, above at the candle); an open trade runs to the
    last candle's close. From the first candle: whether it holds at a candle depends on every signal before it (2026-10-11, one rule)."""
    s3, s5 = I._run("sma:3", seq), I._run("sma:5", seq)
    out, held = [], None
    for i in range(1, len(seq) - 1):
        if None in (s3[i - 1], s5[i - 1], s3[i], s5[i]):
            continue
        if held is None and s3[i - 1] <= s5[i - 1] and s3[i] > s5[i]:
            held = i + 1
        elif held is not None and s3[i - 1] >= s5[i - 1] and s3[i] < s5[i]:
            out.append((held, i + 1, seq[held]["o"], seq[i + 1]["o"], "signal"))
            held = None
    if held is not None:
        out.append((held, len(seq) - 1, seq[held]["o"], seq[-1]["c"], "open"))
    return out


RULE = {"buy": [{"when": {"src": "sma:3", "what": "cross_up", "obj": {"src": "sma:5"}}}],
        "sell": [{"when": {"src": "sma:3", "what": "cross_down", "obj": {"src": "sma:5"}}}]}


def checks(world, seq):
    """[(name, passed, note)] - every check at every size."""
    out = []
    want_ind = {s: I._runs(s, seq) for s in SPECS}                    # every output of each machine, by name
    want_tr = truth_trades(seq)
    rule_spec = rules.encode({side: [dict(ln, exec="next_open") for ln in RULE[side]] for side in ("buy", "sell")})   # each line acts at the next open
    for size in SIZES:
        sid, d0, d1 = world[size]
        try:
            got = C.candles(sid, size, *XT.stretch(C._cal(), d0, d1), forming=False)
        except Exception as ex:
            got, note = [], "refused: %r" % (ex,)
        else:
            note = ""
        vals = [(g.get("o"), g.get("h"), g.get("l"), g.get("c"), g.get("v"), g.get("vw")) for g in got]
        want = [(c["o"], c["h"], c["l"], c["c"], c["v"] / 1e6, c["vw"]) for c in seq]
        ok = len(vals) == len(want) and all(close(x, y) for gv, wv in zip(vals, want) for x, y in zip(gv, wv))
        bad = next((j for j, (gv, wv) in enumerate(zip(vals, want)) if not all(close(x, y) for x, y in zip(gv, wv))), None)
        out.append(("the candles at %s: the sequence's values (volume in millions of shares)" % size, ok,
                    note or "%d candles; first wrong #%s got %s want %s" % (len(vals), bad, vals[bad] if bad is not None else None, want[bad] if bad is not None else None)))
        try:
            res = I.indicators(list(SPECS) + [rule_spec], ticker=sid, res=size, t0=XT.stretch(C._cal(), d0, d1)[0], t1=XT.stretch(C._cal(), d0, d1)[1])
        except Exception as ex:
            for s in SPECS:
                out.append(("%s at %s: its value at every candle" % (s, size), False, "refused: %r" % (ex,)))
            out.append(("the trades at %s: SMA 3 crossing SMA 5, next open" % size, False, "refused: %r" % (ex,)))
            continue
        cols = res.get("cols") or {}
        for s in SPECS:
            w = want_ind[s]
            named = {k: cols.get(I.fact_text(s, k)) for k in w[-1]}          # each output's column, by the one spelling of its fact
            col = None if any(c_ is None for c_ in named.values()) else [{k: named[k][j] for k in named} for j in range(len(w))]
            ok = col is not None and len(col) == len(w) and all(close(a, b) for a, b in zip(col, w))
            bad = None if ok or col is None else next((j for j, (a, b) in enumerate(zip(col, w)) if not close(a, b)), len(w))
            out.append(("%s at %s: its value at every candle" % (s, size), ok,
                        "no column (%s)" % sorted(cols)[:8] if col is None else "%d values; first wrong #%s got %s want %s" % (len(col), bad, col[bad] if bad is not None and bad < len(col) else None, w[bad] if bad is not None and bad < len(w) else None)))
        rects = (res.get("rects") or {}).get(rule_spec)
        meta = (res.get("meta") or {}).get(rule_spec) or {}
        got_tr = [(r.get("a"), r.get("b"), r.get("p0"), r.get("p1"), r.get("why")) for r in (rects or [])]
        ok = same_trades(got_tr, want_tr)
        out.append(("the trades at %s: SMA 3 crossing SMA 5, next open" % size, ok, meta.get("error") or "got %s want %s" % (got_tr, want_tr)))
        # EVERY CANDLE CARRIES ITS OWN START AND END, as the one cut lays it out (milliseconds, Polygon's unit, until the store moves to
        # nanoseconds) - a candle named by a date alone has neither
        lay = world_lay[size]
        se = [(g.get("t"), g.get("tEnd")) for g in got]
        want_se = [(a // MS, b // MS) for a, b in lay]
        ok = se == want_se
        bad = next((j for j, (x, y) in enumerate(zip(se, want_se)) if x != y), None)
        out.append(("the candles at %s carry their start and end as the one cut lays them out" % size, ok,
                    "first wrong #%s got %s want %s" % (bad, se[bad] if bad is not None else None, want_se[bad] if bad is not None else None)))
        # A LOAD FROM PARTWAY: the candles from candle 30's start (the request names moments, 2026-10-11 step 7) - each value the one
        # the whole history gives (an indicator reads as much as it needs), the trades the whole history's that reach into them (a strategy
        # starts at the series' first candle - one rule, 2026-10-11): one entered before them begins at -1, its entry price its own
        k0 = 30
        name_i = "the indicators at %s loaded from partway: each value the whole history's" % size
        name_t = "the trades at %s loaded from partway: the whole history's trades that reach into them" % size
        try:
            part = I.indicators(list(SPECS) + [rule_spec], ticker=sid, res=size, t0=lay[k0][0], t1=XT.stretch(C._cal(), d0, d1)[1])
        except Exception as ex:
            out.append((name_i, False, "refused: %r" % (ex,)))
            out.append((name_t, False, "refused: %r" % (ex,)))
            continue
        pc = part.get("cols") or {}
        wrong = []
        for s in SPECS:
            w = want_ind[s][k0:]
            named = {k: pc.get(I.fact_text(s, k)) for k in want_ind[s][-1]}
            col = None if any(c_ is None for c_ in named.values()) else [{k: named[k][j] for k in named} for j in range(len(w))]
            if col is None or len(col) != len(w) or not all(close(a, b) for a, b in zip(col, w)):
                j = None if col is None else next((j for j, (a, b) in enumerate(zip(col, w)) if not close(a, b)), None)
                wrong.append("%s #%s got %s want %s" % (s, j, None if col is None or j is None else col[j], None if j is None else w[j]))
        out.append((name_i, not wrong, "from candle %d: %s" % (k0, "; ".join(wrong))))
        prects = (part.get("rects") or {}).get(rule_spec) or []
        got_p = [(r.get("a") + k0, r.get("b") + k0, r.get("p0"), r.get("p1"), r.get("why")) for r in prects]
        want_p = [(max(w[0], k0 - 1),) + tuple(w[1:]) for w in truth_trades(seq) if w[1] >= k0]   # a trade entered before the load begins at -1 there
        out.append((name_t, same_trades(got_p, want_p), "from candle %d: got %s want %s" % (k0, got_p, want_p)))
    return out


def same_trades(got, want):
    return len(got) == len(want) and all(g[0] == w[0] and g[1] == w[1] and close(g[2], w[2]) and close(g[3], w[3]) and g[4] == w[4] for g, w in zip(got, want))


world_lay = {}


def read_known():
    if not KNOWN.exists():
        return None
    return {line.strip() for line in KNOWN.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")}


HEAD = """# THE SAME-AT-EVERY-SIZE RIG'S LIST (app/size_rig.py): the checks that fail today - one sequence of candles handed to the app as
# candles of every size must give the same answer counted in candles everywhere. The run is red when a check fails that this list does
# not name, or passes that it does; `python app/size_rig.py --shrink` drops the passing ones. Done when this list is empty.
"""


def sequence():
    """THE SEQUENCE THE RIG HANDS THE APP, MADE BY A FIXED RECIPE: 60 candles whose move is two waves (a slow one, so SMA 3 and SMA 5 cross
    six times, every trade closed by its signal, and a fast one), each open gapped from the last close, its range reaching unevenly past the open and the close, its volume
    and trade count moving with the size of the move. The same numbers on every run and every machine (rounded to 4 places)."""
    out, last = [], 100.0
    for i in range(60):
        o = round(last * (1 + 0.004 * math.sin(i * 2.3)), 4)
        move = 0.02 * math.sin(i * 0.75 + 1) + 0.008 * math.sin(i * 1.7 + 1)
        c = round(o * (1 + move), 4)
        h = round(max(o, c) * (1.004 + 0.006 * abs(math.sin(i * 0.9))), 4)
        lo = round(min(o, c) * (0.997 - 0.007 * abs(math.cos(i * 1.3))), 4)
        v = float(round(40e6 + 30e6 * abs(move) / 0.027 + 10e6 * math.sin(i * 0.7)))
        out.append({"o": o, "h": h, "l": lo, "c": c, "v": v, "vw": round((h + lo + c) / 3, 4), "n": int(v // 75)})
        last = c
    return out


def main():
    args = sys.argv[1:]
    cal = XT.Calendar.xnys()
    seq = sequence()
    world, full = build_world(cal, seq)
    dq._load_full = lambda: full
    got = checks(world, seq)
    failing = {name for name, ok, _n in got if not ok}
    known = read_known()
    if "--first" in args:
        if known is not None:
            print("refused: the list exists - it only shrinks (--shrink)")
            return 1
        KNOWN.write_text(HEAD + "".join(n + "\n" for n in sorted(failing)), encoding="utf-8")
        print("the first list: %d of %d checks fail" % (len(failing), len(got)))
        return 0
    known = known or set()
    new = sorted(failing - known)
    if "--shrink" in args:
        if new:
            print("refused: checks fail that the list does not name:\n  " + "\n  ".join(new))
            return 1
        KNOWN.write_text(HEAD + "".join(n + "\n" for n in sorted(failing)), encoding="utf-8")
        print("the list shrunk to %d failing checks (was %d)" % (len(failing), len(known)))
        return 0
    for name, ok, note in got:
        tag = "PASS " if ok else ("KNOWN" if name in known else "FAIL ")
        print("%s %s%s" % (tag, name, "" if ok else "  -- " + str(note)[:300]))
    now_pass = sorted(n for n in known if n not in failing and n in {g[0] for g in got})
    for n in now_pass:
        print("NOW PASSES (drop it: --shrink): %s" % n)
    print("SIZE RIG: %d of %d checks pass, %d on the list%s" % (len(got) - len(failing), len(got), len(known & failing),
                                                               "" if not (new or now_pass) else " - the list differs (above)"))
    return 1 if (new or now_pass) else 0


if __name__ == "__main__":
    sys.exit(main())
