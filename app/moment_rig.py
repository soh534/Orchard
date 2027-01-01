# -*- coding: utf-8 -*-
"""THE INSTANCE'S MOMENT BOUNDS EVERY READ - THE RIG. An instance of the app stands at one moment, its now: for it nothing after its now
exists, whatever any ask names. A research agent is to work in an instance whose clock stands before the world's last candle and be
judged on the candles after it, so a read that reaches past the instance's now is the judge's answer leaking into the work.

The rig stands two real proving instances (app/proving.py env: the machine's frozen data, never live) one after
the other: EARLY, pinned at the latest of the world's own candle ends that lies at least four weeks before its last, before the newest
fact of every store beside the candles, and where an instance stands (chosen; proving.stands), and END, pinned at the world's last candle end (the
instance every suite stands on today). It asks EVERY route the page can ask - the routes are read from the server's own handler
(serve.py's READS), so a route added later is asked or the rig fails naming it - each with no moment, a moment before now, now, a
moment after now and the world's last end, at two candle sizes, for a security that split after EARLY's moment and one that did not, and
for the companies whose filings the stores learned between the two (derived from the stores). A route's recipe says what kind of reply
it is:

  data      the market's facts as known at a moment: no candle end, slot, fill, mark, membership or figure in the reply may lie after the
            instance's moment (a number that is a moment in milliseconds or nanoseconds, or a date label, later than it); a moment the ask
            itself names is its own words, not a fact, and the end the calendar gives a slot or a stretch is the calendar's, at the place
            named for it and nowhere else (CALENDAR)
  calendar  the exchange's calendar laid over a stretch: its sessions are known ahead, so its moments are not facts learned later
  schedule  announced events (earnings, listings, the macro schedule): their dates lie ahead by nature; what may not lie after the
            instance's moment is when the feed was learned (its "at", the moment its sources were asked)
  state     the process's own state or a definition (saved lines, a menu, a job's progress): no moment of the market
  account   the books and the broker's account as they stand now: never asked here (asking calls the broker)

and the split check: what EARLY serves of the security that split after its moment must be in the units of its moment, as traded (the
split not yet known), through the candles route and a measure over the matrix (THE INSTANCE'S MOMENT BOUNDS EVERY READ in docs/design_log.md). AN ASK PROVES A CUT ONLY IF THE SAME ASK ON THE WORLD'S END ANSWERS SOMETHING EARLY COULD NOT KNOW. Whether one
CAN is a fact of the machine's stores that night, not of the code: each data or schedule route names the store it answers from (STORE),
and the store is read for a fact born between EARLY and the world's end (PROBES). Held, and no ask's END reply shows such a fact: FAIL,
"this ask proves nothing" (the recipe is at fault). Held by none: NOT PROVABLE TONIGHT, said, not red. --keep F writes END's replies; --against F compares END's replies with a kept file (today's code against a change: the
same asks on the world's end unchanged).

  python app/moment_rig.py [--keep F | --against F] [--only /route,/route]      ORCHARD_LOCAL=<the live checkout>\\.local (the machine's data)
  python app/moment_rig.py --page        the page alone: one instance at EARLY, a headless page on it, its header holding no moment after
                                         EARLY and saying where it stands (the whole harness reads it too, on its EARLY)
  python app/moment_rig.py --routes      the route table against the recipes and the stores, the verdict's rule on hand stores,
                                         the choice of the harness's moments on hand ends and the calendar's moments on hand replies (pure, seconds): the gate's rig; the supervisor's nightly runs the whole harness beside the
                                         suite (supervisor.GATE_NIGHTLY)
"""
import ast
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))   # THE one hop: app -> library
import env  # noqa: E402,F401
import scratch  # noqa: E402
from proving import Instance as Server  # noqa: E402  (an instance standing at a moment: one definition, app/proving.py)

SIZES = ("1D", "1h")                       # two candle sizes; no stored candle of either straddles the moment EARLY stands at
ASK_S = 1200                               # one ask's cap: a tree at a moment no instance has stood at is made on the first ask
WEEK_MS = 7 * 86_400_000

# route -> (kind, why, [templates]). {T}: a moment (the k={T} pair dropped for "no moment"), {A}: a start well before every moment,
# {B}: a moment before EARLY's now, {RES}: each size, {SID}: each security, {SPEC}: a saved strategy over a universe, {BENCH}: SPY's id,
# {FID}: each company whose filings the stores learned between EARLY and the world's end, {WKEY}: a dealt case born between them,
# {KEPT}: a name kept under a ticker a security took between them (T@D: its day the ask's own words).
RECIPES = {
    "/asks": ("state", "the process's asks and their wall-clock times", ["/asks"]),
    "/wants": ("state", "the cubes and files this process's reads asked for", ["/wants"]),
    "/ring/video": ("state", "the machine's screen recordings", ["/ring/video"]),
    "/ring": ("state", "the page's recorded frames", ["/ring"]),
    "/proving": ("data", "the moment the instance stands at", ["/proving"]),
    "/edge": ("data", "the live edge: the latest moment the market traded by now", ["/edge?eth=0", "/edge?eth=1"]),
    "/slots": ("calendar", "the one cut's slots over a stretch the ask names", ["/slots?res={RES}&a={A}&b={T}"]),
    "/cadences": ("state", "which sizes a clustering refuses: the calendar's rule", ["/cadences?res=1D&sizes=1D,1W,1h"]),
    "/words": ("state", "a size in words", ["/words?sizes=1D,1h"]),
    "/calendar": ("data", "the exchange's sessions through today", ["/calendar?from=2026-01-01&sizes=1D"]),
    "/window": ("calendar", "a window of the calendar's slots laid at a moment the ask names", ["/window?res={RES}&eth=0&n=21&end=live", "/window?res={RES}&eth=0&n=21&end={T}", "/window?res={RES}&eth=0&a={A}&b=live"]),
    "/fit": ("data", "what a window would need at each size", ["/fit?name=return&set=sp500&b={T}&win=-21&sizes=1D,1h"]),
    "/datastatus": ("state", "where the instance's data reaches and the alerts", ["/datastatus"]),
    "/members": ("data", "a set's members and their facts", ["/members?set=sp500&at={T}", "/members?names={SID}", "/members?held=SPY", "/members?find=SNDK"]),
    "/candles": ("data", "a security's candles", ["/candles?ticker={SID}&res={RES}&eth=0&t0={A}&t1={T}", "/candles?ticker={SID}&res={RES}&eth=0&t1={T}&opens=1"]),
    "/strip": ("state", "the streaks of trades the page names", ["/strip?merge=1&rows=x:0,4,2.5"]),
    "/gains": ("data", "each series' gain over a window", ["/gains?series={GAINS}&t0={A}&t1={T}"]),
    "/indicators": ("data", "an indicator over a security's candles", ["/indicators?ticker={SID}&res={RES}&eth=0&ind=sma:20,rsi:14&t0={A}&t1={T}"]),
    "/profile": ("data", "volume at price over a window", ["/profile?ticker={SID}&res={RES}&eth=0&t0={A}&t1={T}&src=vol&i0=0&i1=40&nbins=32"]),
    "/setups": ("data", "the setup screen at a moment", ["/setups?b={T}&win=-21&res=1D"]),
    "/wallcase": ("data", "a dealt case of the market's past", ["/wallcase?v1=1&v2=1", "/wallcase?v1=1&v2=1&key={WKEY}"]),
    "/quiz": ("data", "a round of the quiz: a cut and what followed it", ["/quiz?hzn=21", "/quiz?ticker={SID}&cut={B}&hzn=21"]),   # its `after`: CALENDAR below
    "/saved": ("state", "the saved strategies", ["/saved"]),
    "/lines": ("state", "the saved lines", ["/lines"]),
    "/mixes": ("state", "the saved mixes", ["/mixes"]),
    "/machines": ("state", "what each indicator is fed", ["/machines"]),
    "/vocab": ("state", "the rule editor's words", ["/vocab?subjects=1"]),
    "/execution": ("state", "a rule's execution choices", ["/execution?rule={SPEC}&res=1D"]),
    "/strategies": ("state", "the engine's strategies", ["/strategies"]),
    "/book": ("data", "a universe strategy's book: its fills", ["/book?spec={SPEC}&res=1D"]),
    "/backtest": ("data", "a strategy's run over a window: trades, marks, values", ["/backtest?strategy=signal&W=21&t0={A}&t1={T}&res=1D&benchmark={BENCH}&spec=sma:50&ticker={SID}",
                                                                                     "/backtest?strategy=signal&W=21&t0={A}&t1={T}&res=1D&benchmark={BENCH}&spec=sma:50&ticker={SID}&view=chart"]),
    "/drawdowns": ("data", "the market's drawdowns", ["/drawdowns"]),
    "/progress": ("state", "the jobs' progress", ["/progress?jobs=moment-rig-none"]),
    "/lineages": ("data", "the lineages in force at a moment", ["/lineages?set=sp500&win=63&res=1D&cad=1M&b={T}"]),
    "/superclusters": ("data", "the superclusters at a moment", ["/superclusters?set=sp500&as_of={T}&window=63&res=1D"]),
    "/ranking": ("data", "a universe ranked by a measure at a moment", ["/ranking?set=sp500&as_of={T}&measure=return&window=21&res=1D"]),
    "/derive": ("data", "a measure over a stretch", ["/derive?name=return&set=sp500&b={T}&win=-21&res={RES}", "/derive?name=return&set=sp500&b={B}&win=%2B21&res=1D", "/derive?name=dollarvol&set=world&b={T}&win=-21&res=1D"]),
    "/gderive": ("data", "a measure over a tree's territories", ["/gderive?name=return&kind=tree&swin=63&sres=1D&sb={T}&b={T}&win=-21&set=sp500&res=1D"]),
    "/world": ("data", "the tree at a moment", ["/world?set=sp500&win=63&res=1D&b={T}"]),
    "/wderive": ("data", "a measure over a tree's nodes", ["/wderive?set=sp500&win=63&res=1D&b={T}&mb={T}&mwin=-21&mres=1D"]),
    "/ego": ("data", "a name's neighbours at a moment", ["/ego?ticker={SID}&b={T}&res=1D&set=sp500"]),
    "/watchlist": ("state", "the watchlist", ["/watchlist"]),
    "/own": ("data", "the page's kept names under their records' ids", ["/own?kept={KEPT}"]),
    "/books": ("account", "the trader's books as their ledgers stand now", []),
    "/books/facts": ("account", "the same ledgers' command facts", []),
    "/portfolio": ("account", "the broker's account: asking it calls IBKR", []),
    "/events": ("schedule", "the market's announced events: dated ahead, as the feed was learned", ["/events"]),
    "/fin": ("data", "a company's statements", ["/fin?ticker={FID}"]),
    "/guidance": ("data", "a company's guidance", ["/guidance?ticker={FID}"]),
    "/fundamentals": ("data", "a company's fundamentals", ["/fundamentals?ticker={FID}"]),
    "/": ("state", "the page", ["/"]),
    "/subsectors.json": ("state", "the subsectors' words", ["/subsectors.json"]),
    "/index.html": ("state", "the page", ["/index.html"]),
}


def _under_way(size_of_ask):
    """The end of the slot under way at the instance's moment, of the size `size_of_ask` reads from an ask: the calendar's own fact, for the
    slot has begun; a moment no slot holds has none."""
    def says(cal, at_ns, q, _obj):
        import exchange_time as XT
        slot = XT.span(cal, at_ns, size_of_ask(q))
        return None if slot is None else int(slot[1])
    return says


def _forward(start_ns, count, size):
    """The end of the `count` whole slots of a size that begin at or after a moment, the start, the count and the size each read from the
    ask and its reply (None: this ask lays none)."""
    def says(cal, _at_ns, q, obj):
        import candles
        import exchange_time as XT
        start, n = start_ns(q, obj), count(q)
        if start is None or n is None:
            return None
        parts, pool = candles.parts_of_eth(q.get("eth", "0"))
        return int(XT.forward(cal, start, n, size(q), parts, pool))
    return says


_ahead = _forward(lambda q, obj: int(q["b"]) * 1_000_000 if "b" in q else None, lambda q: int(q["win"][1:]) if q["win"].startswith("+") else None, lambda q: q["res"])   # /derive's forward window, as its ask names it; an ask naming no moment is refused and lays none
# WHERE A REPLY CARRIES A MOMENT OF THE CALENDAR LATER THAN THE INSTANCE'S: route -> {the place in the reply: (why it is no fact learned later, the
# one moment the calendar says there, worked out here from the calendar - scheduled)}. Only that moment stands there; any other later one is a leak.
CALENDAR = {"/quiz": {"$.after": ("the reveal window's end: ten candles past the horizon's end, the page's chart window",
                                  _forward(lambda q, obj: int(obj["end"]) * 1_000_000 if "end" in obj else None, lambda q: 10, lambda q: SIZES[0]))},
            "/derive": {"$.laid.b": ("a stretch's end: a forward window (win=+n) is the calendar's n candles after b, read as far as the data reaches by now", _ahead),
                        "$.to": ("the trading day of a stretch's end, the same calendar end in words", _ahead)},
            "/calendar": {"$.post": ("the end of the trading day under way", _under_way(lambda q: q["sizes"]))},
            "/backtest": {"$.t1": ("the window's end where the ask names none: the end of the candle under way, asked whole and filled so far", _under_way(lambda q: q["res"]))}}
UNSTEADY = {"/asks": "the process's own asks: ports and wall-clock times", "/datastatus": "the moment the status was checked",
            "/proving": "the code's digest: the change itself", "/vocab": "the room left on the disk", "/quiz?hzn=21": "a round dealt at random",
            "/wallcase?v1=1&v2=1": "a case dealt at random"}
STORE = {r: "the world" for r, v in RECIPES.items() if v[0] == "data"}   # THE STORE EACH DATA OR SCHEDULE ROUTE ANSWERS FROM (the candles and the facts in the kept world, unless named)
STORE.update({"/own": "the world's labels", "/fin": "the quarters", "/fundamentals": "the quarters", "/guidance": "the guidance", "/events": "the events feed"})


def routes():
    """THE ROUTES A GET CAN ASK, read from the server's own table: the names of serve.py's READS."""
    tree = ast.parse((HERE / "serve.py").read_text(encoding="utf-8"))
    table = next(st.value for st in tree.body if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "READS" for t in st.targets))
    return [k.value for k in table.keys]


def moments(end_ms):
    """The harness's moments on the machine's world (chosen): its own candle ends, the newest fact of each store beside the candles, and
    the one definition of where an instance stands (proving.stands) -> (the moments in ms, None), or (None, why there are none)."""
    import dataset_query as dq
    import proving
    ends = [int(e) // 1_000_000 for e in dq._load()["matrix"]["ends"]]
    return chosen([e for e in ends if e <= end_ms], stores_newest(end_ms), proving.stands)


def chosen(ends, newest, stands):
    """THE HARNESS'S MOMENTS ARE POINTS OF THE WORLD'S OWN CANDLE ENDS (pure): EARLY is the latest of `ends` (ms, ascending) that lies at
    least four weeks before the last, lies before the newest fact of every store in `newest` (a store -> ns; so every store has something
    after EARLY to leak and the asks can prove its cut), and stands (`stands` answers the moment, or raises ValueError in words). A week
    here is a distance, never a place: a count of milliseconds back from an end lands inside a candle once the clock has changed or on a
    day with no session, so no moment is made by arithmetic. The three moments the asks name are ends too, for their days are read as
    labels (owns): before - the last at least a week before EARLY; after - the first at least a week after it; start - the last at least
    seventeen weeks before it. -> ({early, before, after, end, start}, None), or (None, the condition no end met, in words)."""
    import exchange_time as XT
    said = lambda ms: XT.wall(ms * 1_000_000)
    far = [e for e in ends if e <= ends[-1] - 4 * WEEK_MS]
    if not far:
        return None, "no candle end of the world lies four weeks before its last: its ends run %s .. %s" % (said(ends[0]), said(ends[-1]))
    known = [e for e in far if all(e * 1_000_000 < t for t in newest.values())]
    if not known:
        store = min(newest, key=newest.get)
        return None, "no candle end of the world lies before the newest fact of %s, %s: its first is %s" % (store, XT.wall(newest[store]), said(ends[0]))
    early, refused = None, None
    for e in reversed(known):
        try:
            early = stands(e)
            break
        except ValueError as ex:
            refused = refused or str(ex)
    if early is None:
        return None, "an instance stands at none of the %d candle ends that lie early enough (%s .. %s); at the latest: %s" % (len(known), said(known[0]), said(known[-1]), refused)
    before, start = [e for e in ends if e <= early - WEEK_MS], [e for e in ends if e <= early - 17 * WEEK_MS]
    if not start:
        return None, "no candle end of the world lies seventeen weeks before EARLY (%s), where the asks' stretches start: its first is %s" % (said(early), said(ends[0]))
    return {"early": early, "before": before[-1], "after": next(e for e in ends if e >= early + WEEK_MS), "end": ends[-1], "start": start[-1]}, None


def stores_newest(end_ms):
    """The moment each store beside the candles and the world learned its newest fact by the world's end (ns), a store that learned none by
    then left out: the guidance cache (an entry born with its announcement, fundq.born) and the events feed (each list when it was asked)."""
    import fundq
    import fileio
    import paths
    out = {}
    g = paths.CACHE_ROOT / "guid"
    births = []
    for f in (sorted(g.glob("*.json")) if g.exists() else []):
        at = {e["d"]: e["at"] for e in fundq._announced(f.stem, every=True)}
        learned = int(fileio.stat(f).st_mtime * 1e9)
        births += [b for b in (fundq.born(at.get(k), {"_learned": learned}) for k in fileio.read_json(f)) if b <= end_ms * 1_000_000]
    if births:
        out["guidance"] = max(births)
    import events
    asked = events.learned(events.held(end_ms * 1_000_000))   # each list's own moment (library/events.py: what the machine held of the feed)
    if asked:
        out["events"] = max(asked)
    return out


def quarter_between(early_ms, end_ms):
    """A company with a quarter announced between EARLY and the world's end (the QUARTERS store holding a quarter ended before that
    announcement), by id, or None - read from the store as it stands, never through the writer (which may ask the filings service)."""
    import dataset_query as dq
    import fileio
    import fundq
    import paths
    lo, hi = early_ms * 1_000_000, end_ms * 1_000_000
    for f in (sorted(paths.QUARTERS.glob("*.json")) if paths.QUARTERS.exists() else []):
        ann = [e for e in fundq._announced(f.stem, every=True) if lo < e["at"] <= hi]
        if ann and any((r.get("end") or "") < ann[0]["d"] for r in fileio.read_json(f).get("q") or []) and dq.holder_of(f.stem):
            return dq.holder_of(f.stem)
    return None


def guidance_between(early_ms, end_ms):
    """A company with a guidance entry born between EARLY and the world's end (fundq.born), by id, or None - read from the cache."""
    import dataset_query as dq
    import fileio
    import fundq
    import paths
    lo, hi = early_ms * 1_000_000, end_ms * 1_000_000
    g = paths.CACHE_ROOT / "guid"
    for f in (sorted(g.glob("*.json")) if g.exists() else []):
        at = {e["d"]: e["at"] for e in fundq._announced(f.stem, every=True)}
        learned = int(fileio.stat(f).st_mtime * 1e9)
        if any(lo < fundq.born(at.get(k), {"_learned": learned}) <= hi for k in fileio.read_json(f)) and dq.holder_of(f.stem):
            return dq.holder_of(f.stem)
    return None


def filed_between(early_ms, end_ms):
    """The companies whose filings the stores learned between EARLY and the world's end, by id: one with a quarter announced then, one
    with a guidance entry born then (each when its store holds one)."""
    return tuple(x for x in (quarter_between(early_ms, end_ms), guidance_between(early_ms, end_ms)) if x is not None)


def _world_between(early_ms, end_ms):
    import dataset_query as dq
    import exchange_time as XT
    ends = [int(e) for e in dq._load()["matrix"]["ends"] if early_ms * 1_000_000 < int(e) <= end_ms * 1_000_000]
    return ("a slot ended %s" % XT.wall(ends[-1])) if ends else None


def renamed_between(early_ms, end_ms):
    """A NAME THE WORLD'S END KNOWS AND EARLY COULD NOT: a ticker a security took after EARLY and by the world's end (its stretch's first
    moment, the record's own), kept under its first day (T@D, identity.permanent_id) - its record's id is another, so /own answers it with
    that id where the stretch is known and as written where it is not -> (the kept name, the stretch's first moment in ms), or None. Read
    from the world's records as they stand: each stretch a ticker carried and its labels, in one order."""
    import dataset_query as dq
    for m in dq._load()["recs"]:
        for (lab, t0, _t1), (_lab, a, _b) in zip(m.get("stretches") or [], m.get("labels") or []):
            if m["t"] != "%s@%s" % (lab, a) and early_ms * 1_000_000 < t0 <= end_ms * 1_000_000:
                return "%s@%s" % (lab, a), t0 // 1_000_000
    return None


def _labels_between(early_ms, end_ms):
    got = renamed_between(early_ms, end_ms)
    if got is None:
        return None
    return "the ticker %s taken on %s" % tuple(got[0].split("@"))


def _feed_between(early_ms, end_ms):
    import events
    import exchange_time as XT
    asked = [t for t in events.learned(events.held(end_ms * 1_000_000)) if t > early_ms * 1_000_000]
    return ("a list asked %s" % XT.wall(max(asked))) if asked else None


PROBES = {"the world": _world_between, "the world's labels": _labels_between, "the quarters": quarter_between, "the guidance": guidance_between,   # a store -> what of it was born
          "the events feed": _feed_between}                     # between EARLY and the world's end, or None


def verdict(route, why, proof, held):
    """ONE RULE FOR EVERY STORE: (red?, the line). Proven: PASS. Not proven while the store holds a fact born between EARLY and the
    world's end: FAIL - the recipe asks nothing that could show it. Not proven and the store holds none: NOT PROVABLE TONIGHT - a fact
    of the machine's stores, never an alert about the code."""
    if proof:
        return False, "PASS %s (%s): nothing after the moment; proven by %s" % (route, why, proof)
    if held:
        return True, ("FAIL %s (%s): this ask proves nothing - in %s, %s was born between EARLY and the world's end, and no ask of it "
                      "shows it on the world's end" % (route, why, STORE[route], held))
    return False, "NOT PROVABLE TONIGHT %s: nothing in %s was born between EARLY and the world's end" % (route, STORE[route])


def case_between(early_ms, end_ms, ids):
    """The key of a dealt case (serve's /wallcase: name|slot|version) whose candle ends between EARLY and the world's end, read from the
    world as it stands - None when none of `ids` holds one."""
    import candles
    import dataset_query as dq
    import tape
    import world
    ds = dq._load()
    mx = ds["matrix"]
    parts, _pool = candles.parts_of_eth("0")
    for t in ids:
        M = world.matrix(ds, "full", dq.FLOOR, mx["size"], int(mx["starts"][0]), int(mx["ends"][-1]), parts, ids=[t])
        cc = tape.wall_cases(tape.columns(M, M.m - 1, t))
        for c in cc["v1"] + cc["v2"]:
            if early_ms * 1_000_000 < int(M.ends[c["t"]]) <= end_ms * 1_000_000:
                return "%s|%s|%s" % (t, c["t"], c["ver"])
    return None


def split_after(early_ms, end_ms):
    """A security in the S&P 500 with a split after the moment and by the world's end (its id), from the world's own facts."""
    import dataset_query as dq
    import world
    ds = dq._load()
    on = world.members_of(ds, "sp500", dq.FLOOR)[:, -60:].any(axis=1)
    for i, m in enumerate(ds["recs"]):
        if on[i] and any(early_ms * 1_000_000 < t <= end_ms * 1_000_000 for t, _f in m["split_moments"]):
            return m["t"]
    return None


LABEL = re.compile(r"\b(20\d\d-\d\d-\d\d)")


def scheduled(route, path, obj, at_ms):
    """WHAT THE CALENDAR SAYS AT EACH PLACE OF CALENDAR, for one ask of the route and its reply, at the moment `at_ms`: {the place: the one
    moment (ns) that may stand there, or None}."""
    import exchange_time as XT
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(path).query))
    if not isinstance(obj, dict):
        return {}
    return {place: says(XT.Calendar.xnys(), at_ms * 1_000_000, q, obj) for place, (_why, says) in CALENDAR.get(route, {}).items()}


def later(obj, moment_ms, own, path="$", calendar=None):
    """Every place in a reply holding a moment later than `moment_ms`: a number in milliseconds or nanoseconds of the epoch, a date label after the
    label of the instance's last moment - none of them a moment the ask itself named (`own`: its moments in ms, and their labels), nor the
    one moment the calendar says at that place (`calendar`: scheduled's answer)."""
    import exchange_time as XT
    newest_label = XT.wall(moment_ms * 1_000_000)[:10]                    # the instance's own moment named in words (a cut at midnight is labelled by the day it opens)
    calendar = calendar or {}
    out = []

    def walk(x, p, said=None):
        """`said`: the moment the calendar says at this place (ns), or None."""
        if len(out) >= 6:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                walk(str(k), "%s{key}" % p)                              # a key names a fact too (a guidance entry is keyed by its filing's label)
                walk(v, "%s.%s" % (p, k), calendar.get("%s.%s" % (p, k), said))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, "%s[%d]" % (p, i), said)
        elif isinstance(x, bool) or x is None:
            return
        elif isinstance(x, (int, float)):
            ms = x if 1.0e12 <= x <= 2.2e12 else (x / 1e6 if 1.0e18 <= x <= 2.2e18 else None)
            if ms is not None and ms > moment_ms and int(ms) not in own["ms"] and (said is None or ms != said / 1e6):
                out.append("%s=%s (%s)" % (p, int(x), XT.wall(int(ms) * 1_000_000)))
        elif isinstance(x, str):
            for lab in LABEL.findall(x):
                if lab > newest_label and lab not in own["labels"] and (said is None or lab != XT.wall(said - 1)[:10]):
                    out.append("%s=%r" % (p, x[:60]))
                    break
    walk(obj, path)
    return out


def without_moment(template):
    """A template's ask with no moment: every pair that is one left out, the others in their order; with none left, the route's name alone."""
    route, _q, query = template.partition("?")
    pairs = [x for x in query.split("&") if x and not x.endswith("={T}")]
    return route + ("?" + "&".join(pairs) if pairs else "")


def expand(template, ctx, at_ms):
    """The asks one template makes: each size, each security, each moment -> [(the variant's words, the path, its own moments in ms)]."""
    ress = SIZES if "{RES}" in template else (None,)
    sids = ctx["sids"] if "{SID}" in template else (ctx["fids"] if "{FID}" in template else (None,))
    ts = ("none", "before", "now", "after", "end") if "{T}" in template else (None,)
    q = lambda v: urllib.parse.quote(v, safe="")
    gains = ";".join("ticker=%s&res=%s&eth=0" % (s, SIZES[0]) for s in ctx["sids"])
    out = []
    for res in ress:
        for sid in sids:
            for tw in ts:
                p = template
                own = [ctx["start"], ctx["before"]] + ([ctx["kept_at"]] if "{KEPT}" in template and ctx["kept"] else [])   # a kept name's first moment: the ask's words
                if tw == "none":
                    p = without_moment(p)
                elif tw is not None:
                    t = {"before": ctx["before"], "now": at_ms, "after": ctx["after"], "end": ctx["end"]}[tw]
                    p = p.replace("{T}", str(t))
                    own.append(t)
                p = (p.replace("{RES}", res or "").replace("{SID}", q(sid or "")).replace("{FID}", q(sid or "")).replace("{WKEY}", q(ctx["wkey"] or "")).replace("{KEPT}", q(ctx["kept"] or "")).replace("{A}", str(ctx["start"])).replace("{B}", str(ctx["before"]))
                     .replace("{SPEC}", q(ctx["spec"])).replace("{BENCH}", q(ctx["bench"])).replace("{GAINS}", q(gains)))
                words = " ".join(x for x in (res, sid, None if tw is None else "moment:" + tw) if x)
                out.append((words, p, own, (template, res, sid), tw, None if tw in (None, "none") else own[-1]))
    return out


def table(log=print):
    """THE ROUTE TABLE AGAINST THE RECIPES (pure, seconds - the gate's rig): every route of serve.py's handler has a recipe, no recipe names
    a route the handler no longer has, every recipe's kind is one of the words."""
    found = routes()
    missing = [r for r in found if r not in RECIPES]
    gone = [r for r in RECIPES if r not in found]
    odd = [r for r, v in RECIPES.items() if v[0] not in ("data", "calendar", "schedule", "state", "account")]
    unstored = [r for r, v in RECIPES.items() if v[0] in ("data", "schedule") and STORE.get(r) not in PROBES]
    for r in unstored:
        log("FAIL %s: a data or schedule route that names no store the rig can read (STORE, PROBES)" % r)
    for r in missing:
        log("FAIL %s: a route of the server's handler the rig does not ask - give it a recipe (app/moment_rig.py RECIPES)" % r)
    for r in gone:
        log("FAIL %s: a recipe for a route the server's handler no longer has" % r)
    for r in odd:
        log("FAIL %s: a recipe whose kind is not one of data, calendar, schedule, state, account" % r)
    dropped = {t: without_moment(t) for t in ["/x?b={T}", "/x?a=1&b={T}", "/x?a={T}&b={T}&c=1", "/x"] + [t for v in RECIPES.values() for t in v[2]]}
    left = [t for t, p in dropped.items() if "{T}" in p or "&" in p and "?" not in p] + [t for t, want in (("/x?b={T}", "/x"), ("/x?a=1&b={T}", "/x?a=1"), ("/x?a={T}&b={T}&c=1", "/x?c=1"), ("/x", "/x")) if dropped[t] != want]
    for t in left:
        log("FAIL %s: asked with no moment as %s" % (t, dropped[t]))
    acct = [r for r in found if RECIPES.get(r, ("",))[0] == "account"]
    log("the routes: %d read from serve.py's READS, %d asked, %d the account's and never asked (%s)" % (len(found), len(found) - len(acct), len(acct), ", ".join(acct)))
    return found, not (missing or gone or odd or unstored or left)


def run(log=print, keep=None, against=None, only=None):
    import proving
    import dataset_query as dq
    import exchange_time as XT
    found, ok = table(log)
    end_ms = proving.moment()
    mo, nowhere = moments(end_ms)
    if mo is None:
        log("FAIL EARLY stands nowhere: " + nowhere)
        log("RESULT: FAIL")
        return False
    moved = split_after(mo["early"], end_ms)
    spy = dq.holder_of("SPY")
    fids = filed_between(mo["early"], end_ms)
    wkey = case_between(mo["early"], end_ms, [moved, spy] + [m["t"] for m in dq._load()["recs"] if m.get("holder")][:60])
    kept, kept_at = renamed_between(mo["early"], end_ms) or (None, None)
    if moved is None or spy is None:
        log("FAIL no S&P security split between %s and %s, or no SPY" % (XT.wall(mo["early"] * 1_000_000), XT.wall(end_ms * 1_000_000)))
        return False
    log("EARLY stands at %s (before the newest fact of each store beside the candles: %s), END at %s; split after EARLY: %s; beside it %s; filings "
        "learned between them: %s; a case dealt between them: %s; a name taken between them: %s" % (XT.wall(mo["early"] * 1_000_000), ", ".join("%s %s" % (k, XT.wall(v)) for k, v in stores_newest(end_ms).items()),
                                                                       XT.wall(end_ms * 1_000_000), moved, spy, ", ".join(fids) or "none", wkey or "none", kept or "none"))
    replies = {"EARLY": {}, "END": {}}
    leaks = {}
    count = {}
    for name, at in (("EARLY", mo["early"]), ("END", end_ms)):
        t0 = time.time()
        srv = Server(at, log=lambda *_: None)
        log("%s: the instance on port %d answered in %.0f s" % (name, srv.port, time.time() - t0))
        try:
            saved = json.loads(srv.ask("/saved")[1])
            spec = next((r["spec"] for r in saved["strategies"].values() if r.get("spec") and (r.get("universe") or {}).get("kind") == "sectorfunds"), "")
            ctx = dict(mo, sids=(moved, spy), fids=fids, wkey=wkey, kept=kept, kept_at=kept_at, spec=spec, bench=spy)
            for route in found:
                kind, why, temps = RECIPES.get(route, ("", "", []))
                if only and route not in only:
                    continue
                for tmpl in temps:
                    by = {}                                              # (template, size, security) -> {moment's words: (the moment, the reply)}
                    for words, path, own_ms, grp, tw, t_ in expand(tmpl, ctx, at):
                        code, body, _secs = srv.ask(path)
                        count[route] = count.get(route, 0) + (name == "EARLY")
                        replies[name][path] = (code, body, own_ms, tw)
                        if name != "EARLY" or kind not in ("data", "schedule"):
                            continue
                        if kind == "schedule":
                            learned = (json.loads(body) if code == 200 else {}).get("at")
                            if learned is not None and learned > at * 1_000_000:
                                leaks.setdefault(route, []).append("%s -> learned %s, after the moment" % (path, XT.wall(learned)))
                            continue
                        by.setdefault(grp, {})[tw] = (t_, body)
                        try:
                            obj = json.loads(body)
                        except Exception:
                            leaks.setdefault(route, []).append("%s: not JSON (%d)" % (words, code))
                            continue
                        got = later(obj, at, owns(own_ms), calendar=scheduled(route, path, obj, at))
                        if got:
                            leaks.setdefault(route, []).append("%s -> %s" % (path[:110], "; ".join(got[:3])))
                    for grp, d in by.items():                            # A MOMENT AFTER NOW IS NOW: nothing after the instance's now exists, so an ask naming a later moment answers what the same ask at now answers
                        for tw in ("after", "end"):
                            if "now" in d and tw in d and d[tw][0] > at:
                                where = differs(d["now"], d[tw], at)
                                if where:
                                    leaks.setdefault(route, []).append("%s at %s answers otherwise than at now: %s" % (grp[0][:70], tw, where))
            if name == "EARLY":
                ok &= split_check(srv, moved, mo, log)
                ok &= page_check(srv, at, log)
        finally:
            srv.stop()
    for route in found:                                                  # each route's verdict, once both instances answered
        kind, why, _temps = RECIPES.get(route, ("", "", []))
        if only and route not in only:
            continue
        if kind == "account":
            log("NOT ASKED %s (%s)" % (route, why))
            continue
        if kind not in ("data", "schedule"):
            log("PASS %s (%s, %s): %d asks answered" % (route, kind, why, count.get(route, 0)))
            continue
        if leaks.get(route):
            ok = False
            log("FAIL %s (%s) reads past the instance's moment, %d of %d asks: %s" % (route, why, len(leaks[route]), count.get(route, 0), " | ".join(leaks[route][:3])))
            continue
        proof = proves(route, kind, replies, mo["early"])
        red, line = verdict(route, why, proof, None if proof else PROBES[STORE[route]](mo["early"], end_ms))
        ok &= not red
        log(line)
    if keep is not None:
        Path(keep).write_text(json.dumps({p_: v[1].decode("utf-8", "replace") for p_, v in replies["END"].items()}, sort_keys=True), encoding="utf-8")
        log("END's replies kept: %s (%d asks)" % (keep, len(replies["END"])))
    if against is not None:
        was = json.loads(Path(against).read_text(encoding="utf-8"))
        now_ = {p_: v[1].decode("utf-8", "replace") for p_, v in replies["END"].items()}
        moved_ = [p for p in sorted(was) if p in now_ and steady(was[p]) != steady(now_[p]) and p not in UNSTEADY and p.split("?")[0] not in UNSTEADY]
        log("  not compared (each names its run, not the world): " + "; ".join("%s - %s" % kv for kv in UNSTEADY.items()))
        log(("PASS" if not moved_ else "FAIL") + " the same asks on the world's end: %d of %d replies as kept%s" % (len(was) - len(moved_), len(was), (": moved " + " | ".join(m[:100] for m in moved_[:8])) if moved_ else ""))
        ok &= not moved_
    log("RESULT: " + ("ALL PASS" if ok else "FAIL"))
    return ok


def page_check(srv, at, log):
    """THE PAGE AT THE INSTANCE'S MOMENT: a headless page opened as the machine (app/machine_page.py) on the instance standing at `at`, read
    once its header has said the server's status: the header says where the instance stands, nothing in it is behind, and no moment it
    names lies after `at` - a date label after the moment's New York date, or a date the browser wrote in its own zone after the moment's
    date there. -> passed. A page that read the browser's date as the market's said 'sessions BEHIND', its latest a session after `at`."""
    import exchange_time as XT
    import machine_page
    ny = XT.wall(at * 1_000_000)[:10]
    try:
        with machine_page.opened(srv.port, viewport={"width": 1600, "height": 1000}) as pg:
            pg.wait_for_function("() => window._dsSeen && typeof _dsSeen === 'object' && window._clock && document.getElementById('dataStatus').textContent.includes('data')", timeout=ASK_S * 1000)
            pg.wait_for_timeout(1500)                                    # a frame after the status landed: every view drawn from it
            got = pg.evaluate("""() => { const at = new Date(%d); return { text: document.getElementById('bar').innerText + ' ' + document.getElementById('dataStatus').title + ' ' + document.getElementById('standsAt').title,
                                     stands: document.getElementById('standsAt').hidden ? '' : document.getElementById('standsAt').textContent, chip: document.getElementById('dataStatus').textContent, alerts: document.getElementById('alertBar').textContent,
                                     local: at.getFullYear() * 10000 + (at.getMonth() + 1) * 100 + at.getDate() }; }""" % at)
    except Exception as ex:
        log("FAIL the page at %s: it did not show its header (%s: %s)" % (XT.wall(at * 1_000_000), type(ex).__name__, str(ex)[:200]))
        return False
    labels = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", got["text"])
    after = [x for x in labels if x > ny]
    shown = [(m.group(0), (int(m.group(3)) + (2000 if int(m.group(3)) < 100 else 0)) * 10000 + int(m.group(1)) * 100 + int(m.group(2))) for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", got["text"])]
    after_l = [s for s, k in shown if k > got["local"]]
    stands = got["stands"] == "stands at " + XT.wall(at * 1_000_000)
    work = [w for w in ("FAILED", "retries", "syncing", "building") if w in got["chip"]]   # the instance does no data work: its chip says where its data reaches, never the work's state
    ok = stands and not after and not after_l and "BEHIND" not in got["chip"] and not work
    log(("PASS" if ok else "FAIL") + " the page at %s: the header says \"%s\"%s; the data chip \"%s\"%s%s; its labels %s%s%s; the alert bar \"%s\"" % (
        XT.wall(at * 1_000_000), got["stands"], "" if stands else " - NOT where the instance stands", got["chip"].strip()[:160], " - BEHIND, by a clock that is not the instance's" if "BEHIND" in got["chip"] else "",
        (" - THE STATE OF DATA WORK THIS INSTANCE NEVER DOES: " + ", ".join(work)) if work else "",
        ", ".join(labels) or "none", (" - AFTER THE MOMENT: " + ", ".join(after)) if after else "", (" · dates of the browser's after it: " + ", ".join(after_l)) if after_l else "", got["alerts"].strip()[:160]))
    return ok


def owns(own_ms):
    """The ask's own moments, in ms and as labels (its words, not facts)."""
    import exchange_time as XT
    own = {"ms": set(int(x) for x in own_ms), "labels": set()}
    for x in own_ms:
        own["labels"] |= {XT.wall(int(x) * 1_000_000)[:10], XT.wall((int(x) - 1) * 1_000_000)[:10]}
    return own


def proves(route, kind, replies, early_ms):
    """AN ASK PROVES A CUT ONLY IF THE SAME ASK ON THE WORLD'S END ANSWERS SOMETHING LATER THAN EARLY'S MOMENT: a moment after it, or -
    a reply that carries values and no moments (a gain, an indicator's column, a size's bytes) - an answer other than EARLY's to the very
    same words, so the world's end knew a fact EARLY's instance did not (and EARLY's own asks past its now answered as at now). The first
    such ask of the route in words, or None. The asks at each instance's own now are not the same ask (each names its own now)."""
    import exchange_time as XT
    other = None
    for path, (code, body, own_ms, tw) in replies["END"].items():
        if path.split("?")[0] != route or tw == "now" or path not in replies["EARLY"]:
            continue
        try:
            obj = json.loads(body)
        except Exception:
            continue
        if kind == "schedule":
            learned = obj.get("at") if isinstance(obj, dict) else None
            if learned is not None and learned > early_ms * 1_000_000:
                return "%s (learned %s on the world's end)" % (path[:90], XT.wall(learned))
            continue
        got = later(obj, early_ms, owns(own_ms), calendar=scheduled(route, path, obj, early_ms))
        if got:
            return "%s (on the world's end: %s)" % (path[:90], got[0][:80])
        if other is None and kind == "data" and steady(body.decode("utf-8", "replace")) != steady(replies["EARLY"][path][1].decode("utf-8", "replace")):
            other = "%s (the world's end answers it otherwise than EARLY)" % path[:90]
    return other


def rule_rig(log=print):
    """THE VERDICT'S RULE ON HAND STORES (pure): an events feed and a guidance cache in a folder of the rig's own, a stretch (EARLY, END],
    END's replies by hand - (a) the store holds a fact in the stretch and END shows it: PASS; (b) it holds one and END does not show it:
    FAIL; (c) it holds none: NOT PROVABLE TONIGHT, not red. The same rule for both stores."""
    import os
    import events
    import fileio
    import paths
    import exchange_time as XT
    source = events.Source(lambda lists, now: (events.Part(p, 0, p, None) for p in ("a", "b")), None)
    early, end = 1_780_000_000_000, 1_782_000_000_000                       # ms: EARLY and the world's end
    label = lambda ms: XT.wall(ms * 1_000_000)[:10]
    td = Path(scratch.folder(prefix="orchard-moment-rule-"))
    was = (paths.CACHE_ROOT, paths.EARN)
    fails = []
    try:
        paths.CACHE_ROOT, paths.EARN = td, td / "earn"
        (td / "guid").mkdir()
        (td / "earn").mkdir()
        gf = td / "guid" / "ZZ.json"
        fileio.write_json(gf, {label(end): {"action": "raise"}})
        holder_was = __import__("dataset_query").holder_of
        __import__("dataset_query").holder_of = lambda tk: tk + "@2018-01-02"
        try:
            for name, at_ms in (("in", (early + end) // 2), ("before", early - 1_000_000)):
                shutil.rmtree(events.feed_path(), ignore_errors=True)
                for part, asked_ms in (("a", at_ms), ("b", end + 1)):      # each ask its own moment: the one made after END is no fact of the stretch
                    events.keep("earnings", source, events.held(asked_ms * 1_000_000)["earnings"], asked_ms * 1_000_000, {"part": part, "at": asked_ms * 1_000_000, "rows": []})
                os.utime(gf, (at_ms / 1e3, at_ms / 1e3))
                for route, kind, shown, hidden in (("/events", "schedule", {"at": end * 1_000_000}, {"at": (early - 86_400_000) * 1_000_000}),
                                                   ("/guidance", "data", {"t": "ZZ@2018-01-02", "g": {label(end): {"action": "raise"}}}, {"t": "ZZ@2018-01-02", "g": {}})):
                    held = PROBES[STORE[route]](early, end)
                    for case, end_reply in ((("shown", shown), ("hidden", hidden)) if name == "in" else (("silent", hidden),)):   # a store with nothing in the stretch gives END nothing later to show
                        path = route + ("?ticker=ZZ%402018-01-02" if kind == "data" else "")
                        replies = {"EARLY": {path: (200, json.dumps(hidden).encode(), [], None)}, "END": {path: (200, json.dumps(end_reply).encode(), [], None)}}
                        red, line = verdict(route, "a hand store", proves(route, kind, replies, early), held)
                        want = {("in", "shown"): ("PASS", False), ("in", "hidden"): ("FAIL", True)}.get((name, case), ("NOT PROVABLE TONIGHT", False))
                        good = line.startswith(want[0]) and red == want[1]
                        log(("PASS" if good else "FAIL") + "  the verdict's rule, %s: the store's fact written %s the stretch, END %s -> %s" % (route, name, {"shown": "shows it", "hidden": "does not show it", "silent": "shows nothing later"}[case], line[:150]))
                        if not good:
                            fails.append((route, name, case))
        finally:
            __import__("dataset_query").holder_of = holder_was
    finally:
        paths.CACHE_ROOT, paths.EARN = was
        shutil.rmtree(td, ignore_errors=True)
    return not fails


def chosen_rig(log=print):
    """THE CHOICE OF THE HARNESS'S MOMENTS ON HAND ENDS (chosen, pure): two hand worlds of forty weeks, five candles a week, the clock an hour
    earlier before one change, no candle four weeks before the last end - in one a candle ends where the next begins, in the other sooner,
    and sooner still in a shortened session - each with a stands of its own (a moment inside a hand candle is refused, and an end the case
    names), the newest fact on either side of the clock's change. EARLY is the latest end that meets every condition, found here by trying
    each; and a condition no end meets is said in its own sentence."""
    import exchange_time as XT
    step = WEEK_MS // 7
    edge = lambda n: 1_798_174_800_000 - n * step - (step // 24 if n >= 54 else 0)   # the n-th edge back from the last end, the clock changed between the 53rd and the 54th
    held = [n for n in reversed(range(40 * 7)) if n % 7 not in (4, 5) and n != 28]
    whole = [(edge(n + 1), edge(n)) for n in held]
    sooner = [(edge(n + 1), edge(n + 1) + step * (13 if n in (0, 27) else 16) // 24) for n in held]
    said = lambda ms: XT.wall(ms * 1_000_000)
    fails = []

    def check(name, good, got):
        log("%s  %s -> %s" % ("PASS" if good else "FAIL", name, got))
        if not good:
            fails.append(name)

    def standing(cells, refused=()):
        def stands(at):
            if at in refused or any(a < at < b for a, b in cells):
                raise ValueError("a hand candle holds %s" % said(at))
            return at
        return stands
    for world_, cells in (("where the next begins", whole), ("before the next begins", sooner)):
        ends = [b for _a, b in cells]
        for when, fact in (("after the clock's change", ends[-3] + 1), ("before the clock's change", edge(156) + step // 3)):
            newest = {"the guidance": fact * 1_000_000, "the events feed": ends[-1] * 1_000_000}
            meets = [e for e in ends if e <= ends[-1] - 4 * WEEK_MS and e < fact]
            for refused in ((), (meets[-1],)):
                want = meets[-1 - len(refused)]
                try:
                    mo, why = chosen(ends, newest, standing(cells, refused))
                except ValueError as ex:
                    mo, why = None, "raised: %s" % ex
                good = mo is not None and mo["early"] == want and set(mo.values()) <= set(ends) and mo["start"] < mo["before"] < want < mo["after"] < mo["end"] == ends[-1]
                check("EARLY is the latest of the world's candle ends four weeks back that lies before the newest fact and stands: candles ending %s, the newest fact %s%s" % (
                    world_, when, ", the latest such end refused" if refused else ""), good, why or "%s, wanted %s" % (said(mo["early"]), said(want)))
    ends = [b for _a, b in whole]
    for case, (mo, why), words in (
            ("no end four weeks back", chosen(ends[-5:], {}, standing(whole)), "four weeks before its last"),
            ("none before a store's newest fact", chosen(ends, {"the guidance": ends[0] * 1_000_000, "the events feed": ends[-1] * 1_000_000}, standing(whole)), "before the newest fact of the guidance"),
            ("none that stands", chosen(ends, {}, standing(whole, ends)), "an instance stands at none of the"),
            ("none for the asks' stretches to start at", chosen(ends[-30:], {}, standing(whole)), "seventeen weeks before EARLY")):
        check("a condition no end meets is said in words: " + case, mo is None and words in why, why)
    return not fails


def calendar_rig(log=print):
    """A CALENDAR'S MOMENT STANDS ONLY WHERE THE CALENDAR SAYS IT, ON HAND REPLIES (scheduled, later; pure): an instance standing where a trading
    day begins and one inside it. At each place of CALENDAR the moment the calendar says there passes, the next trading day's under the same place
    is a leak, and the first at another place is one; and a string that holds a later day's date is a leak wherever it stands, in a book's key too."""
    import exchange_time as XT
    cal, size = XT.Calendar.xnys(), SIZES[0]
    ms = lambda t: int(t) // 1_000_000
    begun, ended = XT.span(cal, 1_784_692_800_000 * 1_000_000, size)        # a hand trading day
    back = XT.back(cal, begun, 5, size)                                    # the start of the fifth before it, where the asks' stretches begin
    ends = lambda n, start=begun: XT.forward(cal, start, n, size)          # the end of the n-th trading day from `start`, that one the first
    label = lambda t: XT.wall(int(t) - 1)[:10]
    before = ms(back)
    fails = []

    def check(name, good, got):
        log("%s  %s%s" % ("PASS" if good else "FAIL", name, "" if good else " -> %s" % (got,)))
        if not good:
            fails.append(name)
    for where, at in (("at its first moment", ms(begun)), ("inside it", ms((begun + ended) // 2))):
        cases = (("/calendar", "/calendar?from=2026-01-01&sizes=1D", lambda late: {"post": [ms(begun), ms(ends(1 + late))]}, lambda: {"pre": [ms(ends(1))]}),
                 ("/backtest", "/backtest?strategy=signal&res=1D", lambda late: {"t1": ms(ends(1 + late))}, lambda: {"bt": {"t1": ms(ends(1))}}),
                 ("/derive", "/derive?name=return&b=%d&win=%%2B21&res=1D" % before, lambda late: {"laid": {"b": ms(ends(21 + late, back))}, "to": label(ends(21 + late, back))}, lambda: {"values": {"x": ms(ends(21, back))}}),
                 ("/quiz", "/quiz?ticker=A&cut=%d&hzn=2" % before, lambda late: {"end": ms(ends(2, back)), "after": ms(ends(12 + late, back))}, lambda: {"end": ms(ends(2, back)), "last": ms(ends(12, back))}))
        for route, path, reply, elsewhere in cases:
            leaks = lambda obj: later(obj, at, owns([before]), calendar=scheduled(route, path, obj, at))
            check("the trading day %s, %s: the moment the calendar says there is no leak" % (where, route), leaks(reply(0)) == [], leaks(reply(0)))
            check("the trading day %s, %s: the next trading day's at the same place is one, at every place it stands" % (where, route), len(leaks(reply(1))) == len(CALENDAR[route]), leaks(reply(1)))
            check("the trading day %s, %s: the calendar's moment at another place is one" % (where, route), len(leaks(elsewhere())) == 1, leaks(elsewhere()))
        book = {"instruments": [], "key": ["a kept book (%s)" % label(ends(2))]}
        got = later(book, at, owns([before]), calendar=scheduled("/book", "/book?spec=x&res=1D", book, at))
        check("the trading day %s, /book: a later day's date in a key is a leak" % where, len(got) == 1, got)
    return not fails


VOLATILE = {"v", "asks", "at", "secs", "took", "pid", "job", "after_ms", "made_in"}


def steady(text):
    """A reply as compared across two runs: its JSON without what names the run itself (the data version, the process, the clock of the ask)."""
    try:
        obj = json.loads(text)
    except Exception:
        return text

    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if k not in VOLATILE}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return json.dumps(clean(obj), sort_keys=True)


def differs(now_, later_, at):
    """Where a reply asked at a later moment differs from the same ask at now, each with the moment it named written as one token (its
    own words): the first differing place, or None."""
    def tree(t_body):
        t_, body = t_body
        text = body.decode("utf-8", "replace")
        try:
            obj = json.loads(steady(text))
        except Exception:
            return text.replace(str(t_ * 1_000_000), "{T}").replace(str(t_), "{T}")

        def own(x):
            if isinstance(x, dict):
                return {k: own(v) for k, v in x.items()}
            if isinstance(x, list):
                return [own(v) for v in x]
            if isinstance(x, (int, float)) and not isinstance(x, bool) and x in (t_, t_ * 1_000_000, at, at * 1_000_000):
                return "{T}"                                             # the moment the ask named, or the now it was read as: one token
            if isinstance(x, str):
                for v in (t_ * 1_000_000, t_, at * 1_000_000, at):
                    x = x.replace(str(v), "{T}")
                return x
            return x
        return own(obj)
    a, b = tree(now_), tree(later_)

    def walk(x, y, p):
        if type(x) is not type(y):
            return "%s: %s vs %s" % (p, str(x)[:50], str(y)[:50])
        if isinstance(x, dict):
            for k in sorted(set(x) | set(y)):
                if k not in x or k not in y:
                    return "%s.%s present in one" % (p, k)
                w = walk(x[k], y[k], "%s.%s" % (p, k))
                if w:
                    return w
            return None
        if isinstance(x, list):
            if len(x) != len(y):
                return "%s: %d items vs %d" % (p, len(x), len(y))
            for i, (u, v) in enumerate(zip(x, y)):
                w = walk(u, v, "%s[%d]" % (p, i))
                if w:
                    return w
            return None
        return None if x == y else "%s: %s vs %s" % (p, str(x)[:50], str(y)[:50])
    return walk(a, b, "$")


def split_check(srv, sid, mo, log):
    """THE UNITS OF A PRICE AT EARLY: a security that split after its moment, served in the units known then - as traded - through the
    candles route (held_rows, the store) and through a measure over the world's matrix (a view of the cube): its last close before the
    moment against the store's close as traded then (no split applied). Either served in the split's units: FAIL."""
    import candle_store as cs
    import dataset_query as dq
    import exchange_time as XT
    res = SIZES[0]
    code, body, _s = srv.ask("/candles?ticker=%s&res=%s&eth=0&t0=%d&t1=%d" % (urllib.parse.quote(sid, safe=""), res, mo["before"], mo["early"]))
    rows = json.loads(body).get("candles") or []
    if not rows:
        log("FAIL the split check: no candle of %s before the moment (%d)" % (sid, code))
        return False
    last = rows[-1]
    lab = dq.ticker_on(sid, XT.wall((last["tEnd"] - 1) * 1_000_000)[:10])
    raw = cs.read(res, lab.replace("-", "."), last["t"] * 1_000_000, last["tEnd"] * 1_000_000)
    traded = float(raw["c"][-1]) if len(raw["c"]) else None
    code_m, body_m, _s = srv.ask("/derive?name=price&set=sp500&b=%d&win=-1&res=%s" % (mo["early"], res))
    measured = ((json.loads(body_m).get("values") or {}).get(sid)) if code_m == 200 else None
    served = {"the candles route": float(last["c"]), "the price measure over the matrix": measured}
    same = lambda x: traded is not None and x is not None and abs(float(x) - traded) <= 1e-6 * abs(traded)
    words = "%s's close on its last candle before the moment, as traded %s; served: %s" % (sid, "none" if traded is None else "%.4f" % traded,
                                                                                      ", ".join("%s %s" % (k, "none" if v is None else "%.4f" % float(v)) for k, v in served.items()))
    if all(same(v) for v in served.values()):
        log("PASS the split check: " + words + " - the split after the moment is not known there, in every door")
        return True
    log("FAIL the split check: " + words + " - a split after the instance's moment is applied where a cell leaves the cube (world.Units, as_known)")
    return False


if __name__ == "__main__":
    a = sys.argv[1:]
    keep = a[a.index("--keep") + 1] if "--keep" in a else None
    against = a[a.index("--against") + 1] if "--against" in a else None
    only = set(a[a.index("--only") + 1].split(",")) if "--only" in a else None
    if "--page" in a:                                                  # the page alone: one instance at EARLY, its header read
        import proving
        mo_, nowhere_ = moments(proving.moment())
        if mo_ is None:
            print("FAIL EARLY stands nowhere: " + nowhere_)
            print("RESULT: FAIL")
            sys.exit(1)
        at_ = mo_["early"]
        srv_ = Server(at_, log=lambda *_: None)
        try:
            ok_p = page_check(srv_, at_, print)
        finally:
            srv_.stop()
        print("RESULT: " + ("ALL PASS" if ok_p else "FAIL"))
        sys.exit(0 if ok_p else 1)
    if "--routes" in a:
        ok_t = table()[1]
        ok_r = rule_rig()
        ok_c = chosen_rig()
        ok_l = calendar_rig()
        print("RESULT: " + ("ALL PASS" if ok_t and ok_r and ok_c and ok_l else "FAIL"))
        sys.exit(0 if ok_t and ok_r and ok_c and ok_l else 1)
    sys.exit(0 if run(keep=keep, against=against, only=only) else 1)
