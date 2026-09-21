"""THE IDENTITY LEDGER - a ticker is not a security.

THE FAULT. Every price record in the app is keyed by TICKER, and a ticker is a label that securities pass around: GPOR's old
shares were cancelled in November 2020 and a new company's shares took the letters in May 2021; AI was Arlington Asset until
C3.ai listed; AXON was Axovant until Axon Enterprise (until then AAXN) took it; WLL's shares were swapped for new ones overnight
in a bankruptcy. Read as one series these are +44,433 % trades, x528 "returns", and zigzags drawn through two companies.
Found 2026-09-22 through the monster trades of a universe study; measured: 216 discontinuities in the 2,401 world names, 83 of
them a different security.

THE SOURCE OF TRUTH. Polygon answers WHO A TICKER WAS ON A DATE (v3/reference/tickers/{T}?date=): the security's id (composite
figi), the company number (cik), the name. The id changes at every artifact and is unchanged across a real move (KODK x4 on
285M shares is one security). So identity is asked, never inferred from the price.

THE METHOD. For one ticker and its priced sessions: ask who it was on the first and the last; the same security -> one segment,
two calls. Different -> bisect to the session where it changed (a label does not go A -> B -> A, so a span whose two ends agree
is one security), about 2 x log2(n) calls per change. Every answer is kept: a re-run asks nothing twice.

SAME OR NOT (the id Polygon reports; where it has none, the company number, then the name):
  both sides carry an id            -> the ids decide
  else both carry a company number  -> the numbers decide (an id Polygon only assigned later is not a change)
  else both carry a name            -> the names decide (case, punctuation and the share-class boilerplate set aside)
  one side unknown to the source    -> UNDECIDED: recorded, reported, never cut - a guess is not a fact
  both sides unknown                -> one stretch of not-knowing (no cut can be placed inside it).

A CHANGE OF ID INSIDE ONE COMPANY with no absence is its own class (`same_company`): a reverse split Polygon's split feed lacks
(TRXC 1-for-13: a holder's wealth did not change - a note on splits) or a bankruptcy exchange (WLL, WOLF: old shares swapped for new at a ratio). The id cannot tell them apart and
the ratio is not in our data: cut by default, to be JOINED WITH AN ADJUSTMENT once the ratio is a confirmed fact.

THIS MODULE CHANGES NO PRICE DATA. It owns the ledger (.local/cache/ident, the fact-store contract) and the report of every
cut it would make. Cutting the dataset's records by it is the next increment, after the list has been looked at.
Run the rigs: python library/identity.py --selftest      The report: python library/identity.py --report [world|full]
"""
import json
import math
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import factstore as fs
from paths import CACHE_ROOT

IDENT = CACHE_ROOT / "ident"                       # who each ticker was, per asked date, and the segments that follow - one fact file per ticker
FIELDS = ("figi", "cik", "name", "type")
PARALLEL = 8
_BOILER = re.compile(r"\b(common stock|common shares|ordinary shares|class [a-z]|american depositary shares?|inc|corp|corporation|company|co|ltd|limited|plc|holdings?|the)\b")


def answer(raw):
    """Polygon's detail record -> the identity facts we keep ({} = the source does not know this ticker on that date)."""
    if not raw:
        return {}
    return {"figi": raw.get("composite_figi") or None, "cik": raw.get("cik") or None, "name": raw.get("name") or None, "type": raw.get("type") or None}


def _norm(name):
    s = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())
    return " ".join(_BOILER.sub(" ", s).split())


def same(a, b):
    """True = one security, False = another, None = undecided (see the module's rule)."""
    bare = lambda x: not (x and (x.get("figi") or x.get("cik") or _norm(x.get("name"))))
    if bare(a) and bare(b):
        return True                                               # two days the source knows nothing about are one stretch of not-knowing: no cut runs through it, and the search does not crawl it day by day
    if bare(a) or bare(b):
        return None
    if a.get("figi") and b.get("figi"):
        return a["figi"] == b["figi"]
    if a.get("cik") and b.get("cik"):
        return a["cik"] == b["cik"]
    if _norm(a.get("name")) and _norm(b.get("name")):
        return _norm(a["name"]) == _norm(b["name"])
    return None


def segments(days, ask):
    """The ticker's priced sessions (ascending dates) -> (segments, boundaries). ask(date) -> an answer (memoized by the caller).
    segments = [{"from", "to", "id": the answer at its first asked day}]; boundaries = [{"last", "first", "kind"}] between two
    adjacent priced sessions, kind = "different" | "same_company" (another id, one company number) | "undecided" (never a cut)."""
    if not days:
        return [], []
    bounds = []

    def walk(lo, hi):
        if lo >= hi:
            return
        v = same(ask(days[lo]), ask(days[hi]))
        if v is True:
            return
        if hi - lo == 1:
            a, b = ask(days[lo]), ask(days[hi])
            kind = "undecided" if v is None else ("same_company" if (a.get("cik") and a.get("cik") == b.get("cik")) else "different")
            bounds.append({"last": days[lo], "first": days[hi], "kind": kind, "before": a, "after": b})
            return
        mid = (lo + hi) // 2
        walk(lo, mid); walk(mid, hi)

    walk(0, len(days) - 1)
    bounds.sort(key=lambda x: x["last"])
    cuts = [x for x in bounds if x["kind"] != "undecided"]
    segs = []; start = days[0]
    for x in cuts:
        segs.append({"from": start, "to": x["last"], "id": ask(start)}); start = x["first"]
    segs.append({"from": start, "to": days[-1], "id": ask(start)})
    return segs, bounds


def resolve(ticker, days, fetch, root=None, now=None):
    """One ticker through the ledger: the stored answers are reused, the new ones fetched, the record written only if it moved."""
    folder = root or IDENT
    rec = fs.read(folder, ticker) or {}
    asked = dict(rec.get("asked") or {})

    def ask(d):
        if d not in asked:
            asked[d] = answer(fetch.identity(ticker, d))
        return asked[d]

    prev = rec.get("last")
    if rec.get("segments") and rec.get("first") == days[0] and prev and prev < days[-1] and prev in days:
        tsegs, tb = segments(days[days.index(prev):], ask)       # THE RECORD GREW: only the new stretch is searched, from the last session already answered - the settled past is not bisected again at other midpoints
        segs = [dict(x) for x in rec["segments"]]; segs[-1]["to"] = tsegs[0]["to"]; segs += tsegs[1:]
        bounds = list(rec.get("boundaries") or []) + tb
    else:
        segs, bounds = segments(days, ask)
    fs.write(folder, ticker, {"asked": asked, "segments": segs, "boundaries": bounds, "first": days[0] if days else None, "last": days[-1] if days else None}, now)
    return segs, bounds


def sync(tickers_days, fetch, root=None, progress=None, now=None):
    """{ticker: [priced dates]} -> {ticker: (segments, boundaries)}; a ticker whose ledger already covers these first and last
    days is read, not asked. A transient failure leaves that ticker for the next pass (the fact-store contract)."""
    folder = root or IDENT
    out = {}; todo = []
    for t, days in tickers_days.items():
        rec = fs.read(folder, t)
        if rec and days and rec.get("first") == days[0] and rec.get("last") == days[-1]:
            out[t] = (rec["segments"], rec["boundaries"])
        elif days:
            todo.append(t)
    done = 0; errors = []; lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
        futs = {ex.submit(resolve, t, tickers_days[t], fetch, folder, now): t for t in todo}
        for f in as_completed(futs):
            t = futs[f]
            try:
                out[t] = f.result()
            except Exception as e:                                # transient or not, nothing was written: the next pass asks again
                errors.append((t, repr(e)[:120]))
            with lock:
                done += 1
                if progress and (done % 50 == 0 or done == len(todo)):
                    progress(done, len(todo))
    fs.flush_checked(folder)
    return out, errors


# ---------------------------------------------------------------- the report ---
def _priced_days(kind):
    """{ticker: [dates]} from the dataset - a READER of the built view, used only to know which sessions each ticker has a price on."""
    import numpy as np
    import dataset_query as dq
    import derivations as dv
    ds = dq._load(); dates = ds["dates"]
    recs = [m for m, _ in dv._pool(ds, "world", 50e6)] if kind == "world" else ds["recs"]
    out = {}; px_of = {}
    for m in recs:
        ints = dq._ints(ds, m, "px")
        idx = np.nonzero(ints != ds["null"])[0]
        if len(idx) >= 2:
            out[m["t"]] = [dates[m["first"] + int(i)] for i in idx]
            px_of[m["t"]] = {dates[m["first"] + int(i)]: float(ints[int(i)]) / ds["scales"]["px"] for i in idx}
    return out, px_of, dates


def report(kind="world"):
    import ingest
    td, px, dates = _priced_days(kind)
    di = {d: i for i, d in enumerate(dates)}
    print("tickers: %d" % len(td), flush=True)
    res, errors = sync(td, ingest.Polygon(), progress=lambda d, n: print("  asked %d of %d tickers" % (d, n), flush=True))
    rows = []
    for t, (segs, bounds) in res.items():
        for b in bounds:
            rows.append((t, b, px[t][b["first"]] / px[t][b["last"]], di[b["first"]] - di[b["last"]]))
    n_cut = sum(1 for r in rows if r[1]["kind"] != "undecided")
    print("\ntickers asked %d, errors %d | tickers holding more than one security: %d | boundaries: %d different company, %d same company new id, %d undecided" % (
        len(res), len(errors), sum(1 for t, (s, _b) in res.items() if len(s) > 1), sum(1 for r in rows if r[1]["kind"] == "different"),
        sum(1 for r in rows if r[1]["kind"] == "same_company"), sum(1 for r in rows if r[1]["kind"] == "undecided")))
    for kind_, title in (("different", "ANOTHER COMPANY TOOK THE TICKER - cut"), ("same_company", "ONE COMPANY, A NEW SECURITY ID - a reverse split or an exchange: cut by default, joined once its ratio is confirmed"), ("undecided", "UNDECIDED - never cut")):
        g = sorted([r for r in rows if r[1]["kind"] == kind_], key=lambda r: -abs(math.log(r[2])))
        print("\n%s (%d)" % (title, len(g)))
        for t, b, x, sess in g[:60]:
            print("  %-6s %s -> %s  %4d sessions  x%-9.3f %-32s -> %s" % (t, b["last"], b["first"], sess, x, (b["before"].get("name") or "?")[:32], (b["after"].get("name") or "?")[:40]))
        if len(g) > 60:
            print("  ... and %d more" % (len(g) - 60))
    if errors:
        print("\nerrors (left for the next pass):", errors[:8])
    return res


# ---------------------------------------------------------------- the rigs ---
class _FakeIdentity:
    """A scripted history: {ticker: [(first date it applies from, answer)]}; counts the calls."""
    def __init__(self, hist):
        self.hist, self.calls = hist, 0

    def identity(self, ticker, date):
        self.calls += 1
        cur = {}
        for since, ans in self.hist[ticker]:
            if date >= since:
                cur = ans
        return {"composite_figi": cur.get("figi"), "cik": cur.get("cik"), "name": cur.get("name"), "type": "CS"} if cur else {}


def _selftest():
    import datetime as dt
    import tempfile
    from pathlib import Path
    fails = []
    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    d0 = dt.date(2020, 1, 1); days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range(1000)]
    A = {"figi": "F-A", "cik": "1", "name": "Alpha Corp"}; B = {"figi": "F-B", "cik": "2", "name": "Beta Inc"}; C = {"figi": "F-C", "cik": "3", "name": "Gamma Ltd"}
    def run(hist, dd=days):
        f = _FakeIdentity({"T": hist}); memo = {}
        def ask(d):
            if d not in memo:
                memo[d] = answer(f.identity("T", d))
            return memo[d]
        s, b = segments(dd, ask)
        return s, b, f.calls
    s, b, n = run([(days[0], A)])
    chk("one security: one segment over the whole record, two calls", len(s) == 1 and (s[0]["from"], s[0]["to"]) == (days[0], days[-1]) and b == [] and n == 2, (s, n))
    s, b, n = run([(days[0], A), (days[613], B)])
    chk("another company takes the ticker on day 613: the cut falls exactly between day 612 and 613, kind different, within 2 + 2 x log2(n) calls",
        [(x["from"], x["to"]) for x in s] == [(days[0], days[612]), (days[613], days[-1])] and b[0]["kind"] == "different" and n <= 2 + 2 * 11, (b, n))
    s, b, n = run([(days[0], A), (days[200], B), (days[777], C)])
    chk("three securities in a row: both cuts found at their exact sessions", [(x["from"], x["to"]) for x in s] == [(days[0], days[199]), (days[200], days[776]), (days[777], days[-1])] and [x["id"]["figi"] for x in s] == ["F-A", "F-B", "F-C"], [(x["from"], x["to"]) for x in s])
    gap = days[:400] + days[650:]
    s, b, n = run([(days[0], A), (days[500], B)], gap)
    chk("the change falls inside an absence: the cut sits between the last session before it and the first after", [(x["last"], x["first"]) for x in b] == [(days[399], days[650])], b)
    late = dict(A, figi=None)
    s, b, n = run([(days[0], late), (days[300], A)])
    chk("an id Polygon only assigned later is not a change: one company number, one segment", len(s) == 1 and b == [], (s, b))
    A2 = dict(A, figi="F-A2")
    s, b, n = run([(days[0], A), (days[450], A2)])
    chk("a new id inside ONE company (a reverse split, a bankruptcy exchange): its own kind, same_company - cut by default, joinable once the ratio is a fact",
        len(s) == 2 and b[0]["kind"] == "same_company" and (b[0]["last"], b[0]["first"]) == (days[449], days[450]), b)
    s, b, n = run([(days[0], {}), (days[120], A)])
    chk("the source does not know the ticker for its first 120 sessions: ONE undecided boundary where the knowing begins - recorded, never a cut, one segment, and the search does not crawl the unknown stretch (calls stay logarithmic)",
        len(s) == 1 and len(b) == 1 and b[0]["kind"] == "undecided" and (b[0]["last"], b[0]["first"]) == (days[119], days[120]) and n <= 2 + 2 * 11, (b, n))
    chk("same(): ids decide; without an id on one side the company number; without that the name, boilerplate set aside; nothing to compare = undecided",
        same(A, dict(A)) is True and same(A, B) is False and same(late, A) is True and same({"name": "Whiting Petroleum Corporation"}, {"name": "WHITING PETROLEUM CORP."}) is True
        and same({"name": "Alpha"}, {"name": "Beta"}) is False and same({}, A) is None and same({"type": "CS"}, {}) is True)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); f = _FakeIdentity({"T": [(days[0], A), (days[613], B)], "U": [(days[0], C)]})
        r1, e1 = sync({"T": days, "U": days[:300]}, f, root=root); c1 = f.calls
        r2, e2 = sync({"T": days, "U": days[:300]}, f, root=root); c2 = f.calls
        r3, e3 = sync({"T": days + ["2030-01-01"], "U": days[:300]}, f, root=root); c3 = f.calls
        chk("the ledger: a second pass over the same sessions asks nothing; a new last session asks only about it (every earlier answer is kept)",
            not e1 and c2 == c1 and r2["T"][0] == r1["T"][0] and c3 == c1 + 1 and len(r3["T"][0]) == 2 and r3["T"][0][1]["to"] == "2030-01-01", (c1, c2, c3))
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--report" in sys.argv:
        k = sys.argv[sys.argv.index("--report") + 1] if len(sys.argv) > sys.argv.index("--report") + 1 else "world"
        report(k)
