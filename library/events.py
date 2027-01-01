"""EVENTS on the chart (L2): the earnings markers with their EPS bars, and the market-wide macro lines (FOMC /
CPI / jobs from viz/macro.json; OpEx, quad witching, month-end and Russell days from the calendar). The browser asks for `earn` /
`macro` on the same series address as /candles.

AN EVENT IS A MOMENT (shown where it happened, not snapped to a candle): each one is derived as a moment where its source speaks - a release at its published date and
clock time (CPI and jobs 08:30, the FOMC statement 14:00 - the source names the date, the schedule the hour), an expiration, a
rebalance or a reconstitution at the close of the session it trades in (the closing auction), an earnings release by the open of the
first session that trades on it (the source names that session, not the minute) - and goes out as that moment (`at`, epoch ms);
the page places it where it is, by the cursor line's rule: on the candle whose time holds it, at its spot, or in the gap between two
candles. No event is ever a date inside the app.

EPS bars (the browser's earnBarsFor, moved here): each marker claims the latest UNCLAIMED fiscal quarter that
ended before the reaction day (≤ 140 days), and reports eps / ni / rev / fiscal label / TTM P/E at the
reaction day's close (four real consecutive quarters, positive TTM, no split-mixed share bases) / the
guidance stated in that release (fundq.guidance) / the reason there is no EPS bar. Unknown ≠ zero throughout.
"""

import paths
import datetime as dt
import json
import math

import asking
import candles as _c
import dataset_query as dq
import exchange_time as XT
import fundq
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

MACRO_JSON = paths.MACRO

_RELEASES = (("fomc", "F", "14:00", "FOMC decision"), ("cpi", "C", "08:30", "CPI release"), ("jobs", "J", "08:30", "jobs report"))   # the published schedules' clock times


def _macro_data():
    return json.loads(MACRO_JSON.read_text(encoding="utf-8"))


def _close_on_or_before(cal, date):
    """The close of the last session at or before a calendar date (ISO) - where an expiration, a rebalance or a reconstitution trades: the
    closing auction. Walked back a calendar day at a time over holidays (the date is the source's, the moment the calendar's)."""
    d = dt.date.fromisoformat(date)
    for _k in range(10):
        got = XT.parts_at(cal, XT.et(d.isoformat(), "12:00"))
        if got is not None:
            return got[2]
        d -= dt.timedelta(days=1)
    return None


def macro_moments(lo, hi):
    """EVERY MACRO EVENT AS A MOMENT (nanoseconds) in [lo, hi): [(at, kind, letter, label)] in time order (the kind is what the event is -
    fomc, cpi, jobs, witching, opex, rebalance, russell; its colour is the page's, by its scheme) - the releases at their
    published date and hour (a weekend decision - 2020-03-15, a Sunday - at its own moment, in the gap before Monday's candles), OpEx
    (the third Friday, or the session before it on a holiday; Mar / Jun / Sep / Dec quad witching + the S&P rebalance), each month's
    last session (the rebalance), the last Friday of June (Russell), each at the session's close."""
    M = _macro_data()
    cal = XT.Calendar.xnys()
    out = []
    for key, letter, hhmm, label in _RELEASES:
        for d in M.get(key) or []:
            out.append((XT.et(d, hhmm), key, letter, label))
    y0, y1 = int(XT.wall(int(lo))[:4]), int(XT.wall(int(hi) - 1)[:4])
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            at = _close_on_or_before(cal, XT.monthly_expiration(y, m, cal))
            if at is not None:
                if m in (3, 6, 9, 12):
                    out.append((at, "witching", "W", "quad witching + S&P quarterly rebalance"))
                else:
                    out.append((at, "opex", "X", "monthly options expiration"))
            at = _close_on_or_before(cal, (dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)).isoformat())   # the month's last session
            if at is not None:
                lb = ("year-end rebalance" if m == 12 else "month-end + MSCI semi-annual rebalance" if m in (5, 11)
                      else "quarter-end rebalance" if m in (3, 6, 9) else "month-end + MSCI quarterly rebalance" if m in (2, 8) else "month-end rebalance")
                out.append((at, "rebalance", "M", lb))
        jun30 = dt.date(y, 6, 30).weekday()
        at = _close_on_or_before(cal, dt.date(y, 6, 30 - ((jun30 - 4) % 7)).isoformat())
        if at is not None:
            out.append((at, "russell", "R", "Russell reconstitution"))
    out = [e for e in out if int(lo) <= e[0] < int(hi)]
    out.sort(key=lambda e: e[0])
    return out


def macro_lines(cands):
    """[{at, kind, letter, label}] - every macro event whose moment lies in this candle series' time (epoch ms), in order."""
    if not cands:
        return []
    lo, hi = cands[0]["t"] * 1_000_000, cands[-1]["tEnd"] * 1_000_000
    return [{"at": at // 1_000_000, "kind": kind, "letter": letter, "label": label} for at, kind, letter, label in macro_moments(lo, hi)]


def _guid_for(g, react_date):
    """The guidance stated at THIS announcement: filed the reaction day or up to 4 days before it."""
    best = None
    for k, rec in (g or {}).items():
        try:
            dd = (dt.date.fromisoformat(react_date) - dt.date.fromisoformat(k)).days
        except ValueError:
            continue
        if 0 <= dd <= 4 and rec is not None and (best is None or k > best["k"]):
            best = {"k": k, **rec}
    if best is not None and not best.get("action"):
        return {"none": True}                              # the release was read and contains no company-level guidance — say so
    if best is not None and best.get("verified") is False:
        return None
    return best


def earn_events(ticker, cands):
    """{earn: [at...], bars: [{at, eps, ni, rev, fq, pe, ttm, mix, guid, gap}]} for this candle series - each release at its moment
    (epoch ms: by the open of the first session that trades on it); `unread`: the words of the filings a read may not ask for (asking.NotRead)."""
    if not cands:
        return {"earn": [], "bars": []}
    ds = dq._load()
    m = _c._rec(ds, ticker)
    if m is None or not m.get("earn"):
        return {"earn": [], "bars": []}
    lo, hi = cands[0]["t"], cands[-1]["tEnd"]
    earn = []; tpos = {}
    for t in sorted(set(m["earn"])):                       # each release a MOMENT (world.py): the open of the first session that trades on the news
        at = int(t) // 1_000_000
        if lo <= at < hi:
            earn.append(at); tpos[XT.Calendar.xnys().session_of(int(t))[0]] = at   # the session the release's moment falls in (the calendar's one rule)
    bars, unread = [], {}
    if tpos:
        try:
            q = (fundq.quarters(dq.ticker_now(m)) or {}).get("q") or []   # the filings are keyed by the ticker the security carries today (it has earnings only while it holds it)
        except asking.NotRead as ex:
            q, unread = [], {"unread": str(ex)}
        except Exception:
            q = []
        g = fundq.guidance(dq.ticker_now(m))
        close_of = {XT.label_at(XT.Calendar.xnys(), c["t"] * 1_000_000): c["c"] for c in _c.candles(ticker, dq.SIZE)}   # the reaction day's RAW close, whatever the shown size or lens — a P/E is a real-price fact (on an own-moves chart the drawn closes are residual dollars; a P/E off them would be a fake multiple)
        claimed = set(); MAXLAG = 140
        for d in sorted(tpos):
            best = None
            for r in q:
                if r.get("end") and r["end"] < d and (r.get("eps") is not None or r.get("ni") is not None) and r["end"] not in claimed and (best is None or r["end"] > best["end"]):
                    best = r
            if best is None or (dt.date.fromisoformat(d) - dt.date.fromisoformat(best["end"])).days > MAXLAG:
                continue
            claimed.add(best["end"])
            pe = ttm = None; mix = False
            four = [] if best.get("eps") is None else sorted([r for r in q if r.get("end") and r["end"] <= best["end"] and r.get("eps") is not None], key=lambda r: r["end"], reverse=True)[:4]
            if len(four) == 4 and (dt.date.fromisoformat(four[0]["end"]) - dt.date.fromisoformat(four[3]["end"])).days < 300:
                sh = [r["ni"] / r["eps"] for r in four if r.get("ni") is not None and abs(r["eps"]) > 0.02]
                mix = len(sh) >= 2 and (max(sh) / min(sh) > 2 or min(sh) <= 0)
                if not mix:
                    ttm = sum(r["eps"] for r in four)
                    px = close_of.get(d)
                    if ttm > 0 and px is not None and px > 0:
                        pe = px / ttm
            gd = _guid_for(g, d)
            bars.append({"at": tpos[d], "eps": best.get("eps"), "ni": best.get("ni"), "rev": best.get("rev"),
                         "fq": (best["fp"] + (" FY" + str(best["fy"]) if best.get("fy") else "")) if best.get("fp") else None,
                         "pe": pe, "ttm": ttm, "mix": mix, "guid": gd,
                         "gap": None if best.get("eps") is not None else "no commensurable filed EPS — filings straddle a split"})
    return {"earn": earn, "bars": bars, **unread}


# ---------------------------------------------------------------- the schedule (Events panel) ----------
WEEK = 7 * 24 * 3600 * XT.NS                                # a calendar week; the panel's window is a stretch of the clock, not of sessions


def macro_schedule(now):
    """The Events panel's macro rows around the moment `now` (nanoseconds): the last week's (dimmed: `past`) and the next 45 days'
    FOMC decisions + minutes (the decision + 21 days, 14:00), CPI, jobs, OpEx - [{at (epoch ms), badge, kind, label, past}] (the colour of a kind
    is the page's, by its scheme)."""
    M = _macro_data(); ev = []
    lo, hi = int(now) - WEEK, int(now) + 45 * 24 * 3600 * XT.NS
    for k, lbl in [("fomc", "FOMC decision (14:00 ET)"), ("cpi", "CPI release (08:30 ET)"), ("jobs", "jobs report (08:30 ET)")]:
        hhmm = next(h for key, _l, h, _lb in _RELEASES if key == k)
        for d in M.get(k) or []:
            at = XT.et(d, hhmm)
            if lo <= at <= hi:
                ev.append({"at": at // 1_000_000, "badge": k.upper(), "kind": k, "label": lbl, "past": at < now})
    for d in M.get("fomc") or []:
        at = XT.et((dt.date.fromisoformat(d) + dt.timedelta(days=21)).isoformat(), "14:00")
        if lo <= at <= hi:
            ev.append({"at": at // 1_000_000, "badge": "MIN", "kind": "minutes", "label": "FOMC minutes (14:00 ET) — from the " + d + " meeting", "past": at < now})
    cal = XT.Calendar.xnys()
    t0 = XT.moment(int(now))
    for mo in range(0, 3):
        y, mth = t0.year + (t0.month - 1 + mo) // 12, (t0.month - 1 + mo) % 12 + 1
        at = _close_on_or_before(cal, XT.monthly_expiration(y, mth, cal))    # the third Friday, or the session before it on a holiday (exchange_time)
        if at is not None and now <= at <= hi:
            ev.append({"at": at // 1_000_000, "badge": "OPEX", "kind": "opex", "label": "monthly options expiration", "past": False})
    return ev


# ---------------------------------------------------------------- the feed's sources (Events panel) ----------
# THE FEED IS THE ASKS, EACH KEPT WITH ITS MOMENT (2026-12-23): a source of the panel's feed (the vendor's IPO calendar, the vendor's
# dividends of the watched names, the public earnings calendar) answers in PARTS - a page, a name, a date - and each ask of a part is its
# own fact: the list, or the refusal, it met at its moment. A later ask is added beside it, never put in its place, and nothing kept is
# removed: what the machine knew of a source at any moment is what its asks up to that moment say (held), the newest of each part, and a
# refusal when the newest ask of the source met one. Three rules, each defined here once and asked by the server, the cache, the page's
# reply and the rigs:
#   A KEPT LIST MAY BE AS OLD AS WHAT IT IS ABOUT IS FAR (due): asked when none is held, or when its age has reached the distance left to
#     its date, and never twice under one calendar label. A list about now (a name's dividends, an IPO page) is at distance 0.
#   A SOURCE THAT REFUSES IS ASKED NO FURTHER UNDER THAT LABEL (refresh): the asking stops at its first refused part; every held list stays.
#   A SOURCE'S ANSWER IS ITS ROWS AND WHAT THEY LACK (answer): {"rows"} when every part is held and as fresh as the rule asks; {"rows",
#     "error": why, "missing": [the parts not known], "stale": [the held parts due and not refreshed], "since": the moment (epoch ms) none
#     of those was refreshed since} when not; {"error": why} alone when nothing is held. "error" is said.KEY: the reason is a refusal
#     inside a reply, in the source's own words. Where no source refused and the machine's asker is on its way, the reason is "waits" in
#     its place: what is lacking has not been asked yet, and nothing failed.
# THE MACHINE ASKS, A READER READS (2026-12-24): asking a source for what is due is the machine's work at a moment, whoever looks. One asker
# does it (ask_due: the refresh's process, beside the vendor's candles); every instance's /events answers from what is held and asks nothing.

import contextlib
import time
import urllib.error
from typing import NamedTuple
from urllib.parse import urlsplit

import fileio
import said as _said

# WHERE THE ASKS ARE KEPT, in the machine's cache folder: one file per source and calendar label, <source>/<label>.json - written while that
# label lasts and never after: {"asks": [{"part", "at": the moment asked (ns), "rows", ...} or {"part", "at", "why"}, in the order made],
# "before": {part: the label its newest list was asked under}, for every part the source still wanted and held when the file was begun}. So
# a file names every older one a reader needs: what is read is bounded by the parts the source wants, whatever the years kept.
FEED = "events_asks"
SOURCES = ("ipos", "divs", "earnings")                     # the feed's sources, by the key each answers under
UNASKED = "this world stands still and asks no source: it holds only what this machine kept by its moment"
FETCHING = "the machine is fetching what is due"          # what a live instance's lists wait on while no source refused and the asker's rounds pass


class Part(NamedTuple):
    """One part of a source: the key its list is kept under, how many calendar dates ahead what it is about lies, the words it is asked
    for by, and the ask: () -> {"rows": [...]} and whatever else of the reply the source needs kept (a page: the address of the next)."""
    key: str
    far: int
    words: str
    ask: object


class Source(NamedTuple):
    """A source: parts(lists, now) -> its parts at a moment, in the order they are asked (a generator: a page is known by the list of the
    page before it); rows(lists' rows, now) -> the one list the panel reads; pause: seconds between two asks of it."""
    parts: object
    rows: object
    pause: float = 0


def feed_path():
    """The folder the machine keeps the feed in (paths.CACHE_ROOT, asked at the call: a rig moves it)."""
    return paths.CACHE_ROOT / FEED


def _asks_path(s, label):
    """The file of a source's asks made under a calendar label."""
    return feed_path() / s / (label + ".json")


class Refused(Exception):
    """An ask a source refused, in words already said."""


class NotTheAsker(Exception):
    """A process that does not keep what the outside sources say (paths.holds) reached for one: nothing was asked, so nothing is learned or kept."""


def why(ex):
    """The source's own words for a failed ask: the host and the HTTP status it answered, or why it could not be asked."""
    if isinstance(ex, Refused):
        return str(ex)
    if isinstance(ex, urllib.error.HTTPError):
        return "%s answered HTTP %s %s" % (urlsplit(ex.url or "").netloc or "the source", ex.code, ex.reason or "")
    if isinstance(ex, urllib.error.URLError):
        return "the source could not be reached: %s" % (ex.reason,)
    return "%s: %s" % (type(ex).__name__, str(ex)[:200])


def label_of(t):
    """The exchange-time calendar label of a moment (ns): the sources' own word for a date."""
    return XT.wall(t)[:10]


def between(t0, t1):
    """The calendar dates from the label of the moment t0 to the label of t1."""
    return XT.moment(t1).toordinal() - XT.moment(t0).toordinal()


def due(at, now, far):
    """A KEPT LIST MAY BE AS OLD AS WHAT IT IS ABOUT IS FAR: is a list asked at the moment `at` to be asked again at `now`, what it is
    about lying `far` calendar dates ahead of now? Never twice under one label."""
    age = between(at, now)
    return age >= 1 and age >= far


def nothing():
    """What is held of a source never asked: {"lists": {part: {"at", "rows", ...}}, "refused": {"at", "why"} or None}."""
    return {"lists": {}, "refused": None}


def learn(k, ask):
    """One more ask in what is held of a source (k, changed in place): a list is its part's newest and ends a refusal; a refusal stands
    beside the lists until the source answers again."""
    said_ = {x: v for x, v in ask.items() if x != "part"}
    if "why" in ask:
        k["refused"] = said_
    else:
        k["lists"][ask["part"]], k["refused"] = said_, None


def keep(s, src, k, now, ask):
    """AN ASK IS ADDED TO THE FILE OF THE LABEL IT WAS MADE UNDER, beside the asks there; no other file is touched. The label's first ask
    begins the file, with where the newest list of each part still wanted at `now` stands (k: what is held before this ask)."""
    f = _asks_path(s, label_of(ask["at"]))
    kept = fileio.read_json(f) if f.exists() else {"before": {p.key: label_of(k["lists"][p.key]["at"]) for p in src.parts(k["lists"], now) if p.key in k["lists"]}, "asks": []}
    kept["asks"].append(ask)
    fileio.write_json(f, kept)


def _held(s, now):
    """What the machine held of one source at the moment `now`: the newest file with an ask made by then, and the files it names."""
    k = nothing()
    for label in sorted((f.stem for f in (feed_path() / s).glob("*.json")), reverse=True):
        if label > label_of(now):
            continue
        kept = fileio.read_json(_asks_path(s, label))
        asks = [a for a in kept["asks"] if a["at"] <= now]
        if not asks:                                       # the label's first ask was made after now: the file before it is the newest known
            continue
        for older in sorted(set(kept["before"].values())):
            for a in fileio.read_json(_asks_path(s, older))["asks"]:
                if kept["before"].get(a["part"]) == older and "why" not in a:
                    learn(k, a)
        for a in asks:
            learn(k, a)
        break
    return k


def held(now):
    """What the machine holds of each source, as known at the moment `now`, the clock's or a frozen world's: THE INSTANCE'S MOMENT BOUNDS
    EVERY READ, ask by ask - of each part the newest list asked by then, and the refusal met by then if no list was answered after it."""
    return {s: _held(s, now) for s in SOURCES}


def learned(feed):
    """Every moment something in what is held (held) was learned: each list's, each refusal's."""
    return [x["at"] for k in feed.values() for x in [*k["lists"].values(), *([k["refused"]] if k["refused"] else [])]]


def newest(feed):
    """The moment the newest thing in what is held (held) was learned, None when nothing is: THE FEED'S OWN MOMENT. A later one says the machine
    has learned more since, so a page holding an answer of an earlier one reads the feed again (serve.py: /events and /datastatus)."""
    return max(learned(feed), default=None)


def wanted(src, k, now):
    """The parts of a source to be asked at `now`, in their order (a generator: a page is known once the page before it is learned in k): those
    not held or due again (due), and none under a label in which the source refused."""
    if k["refused"] is not None and between(k["refused"]["at"], now) < 1:
        return
    for p in src.parts(k["lists"], now):
        have = k["lists"].get(p.key)
        if have is None or due(have["at"], now, p.far):
            yield p


def refresh(src, k, now, clock, keep):
    """ASK A SOURCE FOR WHAT IS DUE at the moment `now` (wanted), and nothing else; each ask is kept (keep(ask)) as it is answered and then learned
    in `k` (one source of held, changed in place), so no ask is made again for a pass that was cut short. clock: () -> the moment an ask is
    made. The first part refused ends the asking of this source for the label of now: its held lists stand, the refusal beside them."""
    asked = 0
    for p in wanted(src, k, now):
        if asked:
            time.sleep(src.pause)
        asked += 1
        ask = {"part": p.key, "at": clock()}
        try:
            got = p.ask()
            if not isinstance(got["rows"], list):
                raise Refused("the source answered %s, not a list of rows" % type(got["rows"]).__name__)
            ask.update(got)
        except NotTheAsker:
            raise
        except Exception as ex:
            ask["why"] = "%s (asked for %s)" % (why(ex), p.words)
        keep(ask)
        learn(k, ask)
        if "why" in ask:
            return


def _unsaid(work, step=None):
    """An ask nobody keeps a list of (a rig's)."""
    return contextlib.nullcontext()


def ask_due(srcs, owed, clock=XT.now_ns, piece=_unsaid, log=lambda line: None):
    """ONE LOOK OF THE MACHINE'S ASKER: each source of srcs (sources) asked for what is due now (refresh), each ask kept as it is answered (keep),
    one asker at a time on the machine. A look that finds nothing due asks nothing and is no work (piece: the asker's work under way, begun
    where a source is asked). A SOURCE THAT CANNOT BE LOOKED AT HOLDS UP NO OTHER: its failure is raised once every source had its look.
    AN ASK MADE IS NEVER MADE AGAIN BECAUSE IT COULD NOT BE WRITTEN: owed, the asker's own list, holds each ask from its answer until it lies in
    its file; what is owed is written first, and while any is owed no source is asked."""
    failed = []
    with fileio.FileLock(feed_path().with_suffix(".lock"), wait=None):
        while owed:
            s, ask = owed[0]
            keep(s, srcs[s], _held(s, ask["at"]), ask["at"], ask)
            owed.pop(0)
        now = clock()
        for s in SOURCES:
            asks = []

            def kept(ask):
                asks.append(ask)
                owed.append((s, ask))
                keep(s, srcs[s], k, now, ask)
                owed.pop()
            try:
                k = _held(s, now)
                if next(wanted(srcs[s], k, now), None) is not None:
                    with piece("the events feed", s):
                        refresh(srcs[s], k, now, clock, kept)
            except Exception as ex:
                failed.append("%s: %s" % (s, why(ex)))
            if asks:
                log("the events feed: %s: %d asked%s" % (s, len(asks), "; refused: " + asks[-1]["why"] if "why" in asks[-1] else ""))
            if owed:
                break
    if failed:
        raise RuntimeError("; ".join(failed))


def answer(src, k, now, waits=None):
    """A SOURCE'S ANSWER IS ITS ROWS AND WHAT THEY LACK, from what is held of it (k) at the moment `now`: the shapes at the head of this part.
    waits: what a list not asked yet waits on, in words (a live instance's: FETCHING); None for a world that stands still, which asks nothing."""
    rows, missing, stale = [], [], {}
    for p in src.parts(k["lists"], now):
        have = k["lists"].get(p.key)
        if have is None:
            missing.append(p.key)
            continue
        rows.append(have["rows"])
        if due(have["at"], now, p.far):
            stale[p.key] = have["at"]
    if not missing and not stale:
        return {"rows": src.rows(rows, now)}
    reason = _said.refused(k["refused"]["why"]) if k["refused"] else _said.refused(UNASKED) if waits is None else {"waits": waits}
    if not rows:
        return reason
    return {"rows": src.rows(rows, now), **reason, "missing": missing, "stale": list(stale), "since": max(stale.values()) // 1_000_000 if stale else None}


def refusal(a):
    """The refusal by which a source's answer lacks something (all of it, or some parts), or None: complete, or not asked yet."""
    return a.get(_said.KEY)


def with_rows(a, fn):
    """The same answer with fn over each of its rows; what it lacks travels untouched."""
    return {**a, "rows": [fn(r) for r in a["rows"]]} if "rows" in a else a


def _the_asker():
    """THE SOURCES ARE ASKED ONLY BY THE PROCESS THAT KEEPS WHAT THEY SAY: the one holding the machine's cache (paths.holds). A server, a frozen
    instance, a rig and a session's process hold it not, and none of them can send an ask."""
    if not paths.holds("cache"):
        raise NotTheAsker("this process does not keep what the events' sources say, so it asks none of them")


def _vendor_get(url):
    _the_asker()
    import polygon_fetch as pf
    return pf.get(url, pf.key())


def _calendar_get(url):
    _the_asker()
    import urllib.request
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}), timeout=20).read())


def _watched():
    import watchlist
    return watchlist.names()


def sources(vendor_get=_vendor_get, calendar_get=_calendar_get, names=_watched, pause=0.25):
    """THE EVENTS PANEL'S SOURCES (Source), by the key each answers under: the parts each is asked in - the IPO calendar's pages, a watched
    name's dividends, a weekday's earnings - and the address of each. How often a part is asked, what is kept of it and what the source answers
    are the rules above (due, refresh, answer). vendor_get / calendar_get: url -> the parsed reply; names: () -> the watched names, the
    watchlist's own (a rig gives its own three: no ask leaves the machine)."""
    flat = lambda lists, now: [r for rows in lists for r in rows]

    def _ipo_page(url, undated):         # undated: a page of the pipeline - its offers with no listing date yet, each with its size (a dated one is the listed pages' own)
        d = vendor_get(url)
        rows = []
        for r in d.get("results", []) or []:
            tk = (r.get("ticker") or "").split(" ")[0]              # "SKHY V" -> SKHY (when-issued suffix)
            if tk and not (undated and r.get("listing_date")):
                rows.append({"t": tk, "name": (r.get("issuer_name") or "")[:48], "date": r.get("listing_date"), "status": (r.get("ipo_status") or "").lower(),
                             "lo": r.get("lowest_offer_price"), "hi": r.get("highest_offer_price"), **({"size": r.get("total_offer_size") or 0} if undated else {})})
        return {"rows": rows, "next": d.get("next_url")}

    def _ipo_parts(lists, now):          # the calendar is PAGINATED — a single page misses dated listings (the SK-hynix bug: default order front-loads hundreds of undated SPAC pendings): each page names the next, four at most
        base = "https://api.polygon.io/vX/reference/ipos?"
        for asked, url, undated in (("listed", base + "listing_date.gte=" + label_of(now) + "&order=asc&sort=listing_date&limit=250", False),
                                    ("pending", base + "ipo_status=pending&limit=250", True), ("rumored", base + "ipo_status=rumor&limit=250", True)):
            for page in range(1, 5):
                key = "%s, page %d" % (asked, page)
                yield Part(key, 0, "the IPO calendar: " + key, lambda url=url, undated=undated: _ipo_page(url, undated))
                url = (lists.get(key) or {}).get("next")
                if not url:
                    break

    def _ipo_rows(lists, now):
        first = {}
        for r in sorted(flat(lists, now), key=lambda r: ("size" in r, -r.get("size", 0))):   # the listed pages in their order, then the undated pipeline, biggest offers first — the viz caps the TBA tail, so the SK-hynix-sized ones must lead
            first.setdefault(r["t"], {k: v for k, v in r.items() if k != "size"})
        return list(first.values())

    def _div_list(tk, now):              # one small call per name
        d = vendor_get(f"https://api.polygon.io/v3/reference/dividends?ticker={tk.replace('-', '.')}&ex_dividend_date.gte={label_of(now)}&limit=2&sort=ex_dividend_date&order=asc")
        return {"rows": [{"t": tk, "date": r.get("ex_dividend_date"), "amt": r.get("cash_amount"), "pay": r.get("pay_date")} for r in d.get("results", []) or []]}

    def _div_parts(lists, now):
        for tk in names():
            yield Part(tk, 0, "the dividends of " + tk, lambda tk=tk: _div_list(tk, now))

    def _earnings_list(label):           # CONFIRMED upcoming earnings from Nasdaq's public calendar (no key): the companies reporting on one date. Real announced dates only — no estimation.
        rows = []
        for r in ((calendar_get(f"https://api.nasdaq.com/api/calendar/earnings?date={label}") or {}).get("data") or {}).get("rows") or []:
            sym = (r.get("symbol") or "").upper().replace(".", "-").replace("/", "-")   # BRK.B -> BRK-B to match our universe
            t = r.get("time") or ""
            if sym:
                rows.append({"t": sym, "date": label, "time": "bmo" if "pre-market" in t else ("amc" if "after-hours" in t else "")})
        return {"rows": rows}

    def _earnings_parts(lists, now):     # one part per weekday over the panel's window
        for far in range(45):
            m = XT.moment(now) + dt.timedelta(far)      # the wall clock moved on by whole calendar steps (aware arithmetic keeps the wall clock across a clock change)
            if m.weekday() >= 5:                        # skip weekends — the market's closed, no reports
                continue
            label = m.strftime("%Y-%m-%d")
            yield Part(label, far, "the calendar of " + label, lambda label=label: _earnings_list(label))
    return {"ipos": Source(_ipo_parts, _ipo_rows), "divs": Source(_div_parts, flat), "earnings": Source(_earnings_parts, flat, pause)}


def _sources_selftest(chk):
    """The rules on a hand source, in a folder of the rig's own: no ask leaves the machine."""
    import io
    import shutil
    import scratch
    t0, step = XT.et("2026-12-22", "10:00"), 24 * 3600 * XT.NS

    def refusing():
        raise urllib.error.HTTPError("https://api.nasdaq.com/api/calendar/earnings?x=1", 403, "Forbidden", {}, io.BytesIO(b""))
    chk("a refusing source's words are its host and status", why(urllib.error.HTTPError("https://api.nasdaq.com/x", 403, "Forbidden", {}, None)) == "api.nasdaq.com answered HTTP 403 Forbidden")
    chk("A KEPT LIST MAY BE AS OLD AS WHAT IT IS ABOUT IS FAR: never twice under one label; about now or the next date, at every label; 4 ahead at age 4, not 3; the distance is read at now",
        not due(t0, t0 + step // 24, 0) and due(t0, t0 + step, 0) and due(t0, t0 + step, 1) and due(t0, t0 + 4 * step, 4) and not due(t0, t0 + 3 * step, 4))
    chk("...an age is counted in calendar labels, not in hours: asked at 23:50, a quarter of an hour later is the next label", due(XT.et("2026-12-22", "23:50"), XT.et("2026-12-23", "00:05"), 1))
    asked = []

    def hand(answers, far=0):
        def one(n):
            asked.append(n)
            a = answers[n]
            return a() if callable(a) else {"rows": a}
        return Source(lambda lists, now: (Part(n, far, "the list of " + n, lambda n=n: one(n)) for n in answers), lambda lists, now: [r for rows in lists for r in rows])

    def passed(src, k, now):
        del asked[:]
        refresh(src, k, now, lambda: now, lambda ask: None)
        return answer(src, k, now)
    k = nothing()
    said_ = {"error": "api.nasdaq.com answered HTTP 403 Forbidden (asked for the list of a)"}
    chk("nothing held and the first part refused: the refusal alone, and no later part asked", passed(hand({"a": refusing, "b": ["B"]}), k, t0) == said_ and asked == ["a"], (k, asked))
    chk("...under the same label it is not asked again", passed(hand({"a": ["A"], "b": ["B"]}), k, t0 + 1) == said_ and asked == [], asked)
    chk("...under the next label it is, and a complete answer is its rows alone", passed(hand({"a": ["A"], "b": ["B"]}), k, t0 + step) == {"rows": ["A", "B"]} and asked == ["a", "b"] and k["refused"] is None, (k, asked))
    got = passed(hand({"a": ["A2"], "b": refusing, "c": ["C"]}), k, t0 + 2 * step)
    chk("A REFUSED REFRESH KEEPS THE HELD LIST: the rows of the parts that answered and the held one stand, the part never known is missing, the held one is not refreshed since its moment, and why",
        got == {"rows": ["A2", "B"], "error": "api.nasdaq.com answered HTTP 403 Forbidden (asked for the list of b)", "missing": ["c"], "stale": ["b"], "since": (t0 + step) // 1_000_000} and asked == ["a", "b"], (got, asked))
    chk("a part no longer of the source is not in its answer", passed(hand({"a": ["A3"]}), k, t0 + 3 * step) == {"rows": ["A3"]}, k)
    chk("a source with nothing scheduled answers no rows, complete; so does one with no parts", passed(hand({"a": []}), nothing(), t0) == {"rows": []} == passed(hand({}), nothing(), t0))
    chk("an answer that is no list of rows is refused, never kept as nothing", refusal(passed(hand({"a": None}), nothing(), t0)) == "the source answered NoneType, not a list of rows (asked for the list of a)")
    chk("with_rows changes the rows alone", with_rows(got, str.lower) == {**got, "rows": ["a2", "b"]} and with_rows(said_, str.lower) == said_)
    was, td = paths.CACHE_ROOT, scratch.folder(prefix="orchard-events-lists-")
    try:
        import pathlib
        paths.CACHE_ROOT = pathlib.Path(td)
        empty = {s: nothing() for s in SOURCES}
        chk("a machine that kept nothing holds nothing, and its feed has no moment", held(t0) == empty and learned(held(t0)) == [] and newest(held(t0)) is None)
        chk("WHAT IS NOT ASKED YET WAITS, AND IS NO REFUSAL: nothing held in a live world is what it waits on, alone; in one that stands still it is the refusal that says so",
            answer(hand({"a": ["A"]}), nothing(), t0, FETCHING) == {"waits": FETCHING} and refusal({"waits": FETCHING}) is None and answer(hand({"a": ["A"]}), nothing(), t0) == {"error": UNASKED})
        works, lines, owed = [], [], []

        def piece(work, step=None):
            works.append(step)
            return contextlib.nullcontext()

        def look(now, **srcs):                             # one look of the asker, every ask counted; -> what it raised, or None
            del asked[:], works[:], lines[:]
            try:
                ask_due({**{s: hand({}) for s in SOURCES}, **srcs}, owed, lambda: now, piece, lines.append)
            except Exception as ex:
                return str(ex)

        def bent(lists, now):
            raise ValueError("the watched names could not be read")
        three = {"ipos": hand({"a": refusing}), "divs": Source(bent, None), "earnings": hand({"b": ["B"], "c": ["C"]})}
        raised = look(t0, **three)
        chk("THE ASKER'S LOOK: a source that refuses and one that cannot be looked at hold up no other - each is said, the third's lists are kept, and a source with nothing due is no work",
            raised == "divs: ValueError: the watched names could not be read" and asked == ["a", "b", "c"] and works == ["ipos", "earnings"] and len(lines) == 2 and "ipos: 1 asked; refused: api.nasdaq.com answered HTTP 403 Forbidden" in lines[0]
            and held(t0)["earnings"]["lists"] == {"b": {"at": t0, "rows": ["B"]}, "c": {"at": t0, "rows": ["C"]}} and held(t0)["ipos"]["refused"] is not None, (raised, asked, works, lines, held(t0)))
        three["divs"] = hand({})
        again = [(look(t0 + n * step // 200, **three), list(asked), list(works), list(lines)) for n in range(1, 100)]
        chk("...looked at a hundred times under one label, a refusing source and a held one are asked no more: no ask, no work, no line", all(x == (None, [], [], []) for x in again), [x for x in again if x != (None, [], [], [])][:3])
        write, t1_ = fileio.write_json, t0 + step
        try:
            def full(f, d):
                raise OSError("no room on the disk")
            fileio.write_json = full
            first_full = look(t1_, ipos=hand({"a": ["A"], "d": ["D"]}), earnings=three["earnings"]), list(asked)
            later_full = [(look(t1_ + n, ipos=hand({"a": ["A"], "d": ["D"]}), earnings=three["earnings"]), list(asked)) for n in range(1, 20)]
        finally:
            fileio.write_json = write
        nothing_kept = held(t1_ + 20)["ipos"]["lists"]
        room = look(t1_ + 30, ipos=hand({"a": ["A"], "d": ["D"]}), earnings=three["earnings"]), list(asked)
        chk("AN ASK MADE IS NEVER MADE AGAIN BECAUSE IT COULD NOT BE WRITTEN: the disk full, one ask is made and owed, and twenty looks make no other; with room again it is written at its own moment and the rest is asked",
            first_full[1] == ["a"] and "no room on the disk" in first_full[0] and all(a == [] and "no room on the disk" in r for r, a in later_full) and nothing_kept == {}
            and room == (None, ["d", "b", "c"]) and owed == [] and held(t1_ + 40)["ipos"]["lists"] == {"a": {"at": t1_, "rows": ["A"]}, "d": {"at": t1_ + 30, "rows": ["D"]}} and newest(held(t1_ + 40)) == t1_ + 30, (first_full, later_full[:2], nothing_kept, room, held(t1_ + 40)))
        shutil.rmtree(feed_path())

        def kept_pass(s, src, now, clock=None):            # one pass of a source as the asker makes it: what is held read back, what is due asked, each ask kept
            k_ = held(now)[s]
            refresh(src, k_, now, clock or (lambda: now), lambda ask: keep(s, src, k_, now, ask))
            return answer(src, k_, now)
        ticks = iter((t0, t0 + 10, t0 + 20))
        src = hand({"a": ["A"], "b": ["B"], "c": refusing})
        kept_pass("divs", src, t0, lambda: next(ticks))
        chk("THE INSTANCE'S MOMENT BOUNDS EVERY ASK: at a moment between two of one pass the earlier is known, the later and the refusal after it are not",
            answer(src, held(t0 + 5)["divs"], t0 + 5) == {"rows": ["A"], "error": UNASKED, "missing": ["b", "c"], "stale": [], "since": None} and learned(held(t0 + 5)) == [t0] and max(learned(held(t0 + 20))) == t0 + 20 and held(t0 + 20)["divs"]["refused"] is not None, held(t0 + 5))
        chk("...before them all nothing is held, and it says so", held(t0 - 1) == empty and answer(src, held(t0 - 1)["divs"], t0 - 1) == {"error": UNASKED})
        t1, t3 = t0, t0 + step
        t2 = t1 + step // 2
        kept_pass("ipos", hand({"a": ["first"], "b": ["B"]}), t1)
        first = held(t2)["ipos"]
        begun = {f: f.read_bytes() for f in feed_path().glob("*/*.json")}
        kept_pass("ipos", hand({"a": ["second"], "b": refusing}), t3)
        chk("A LATER ASK NEVER TAKES AN EARLIER ONE'S PLACE: a list asked at t1 and again at t3 is t1's at every moment before t3 and t3's from t3; none before t1",
            held(t2)["ipos"] == first == held(t3 - 1)["ipos"] == {"lists": {"a": {"at": t1, "rows": ["first"]}, "b": {"at": t1, "rows": ["B"]}}, "refused": None}
            and held(t3)["ipos"]["lists"] == {"a": {"at": t3, "rows": ["second"]}, "b": {"at": t1, "rows": ["B"]}} and held(t1 - 1)["ipos"] == nothing(), (held(t2)["ipos"], held(t3)["ipos"]))
        chk("...and so a refusal: met at t3 after a clean pass at t1, it stands from t3 and not before",
            held(t3 - 1)["ipos"]["refused"] is None and held(t3)["ipos"]["refused"] == {"at": t3, "why": "api.nasdaq.com answered HTTP 403 Forbidden (asked for the list of b)"}, held(t3)["ipos"])
        chk("...an ask under a later label leaves every earlier label's file as it was, byte for byte", begun and all(f.exists() and f.read_bytes() == b for f, b in begun.items()) and len(list(feed_path().glob("*/*.json"))) == len(begun) + 1)
        kept_pass("ipos", hand({"a": ["third"], "b": ["B3"]}), t3 + step)
        chk("...the source answering again ends the refusal from that moment, and the refusal still stands at its own", held(t3 + step)["ipos"]["refused"] is None and held(t3 + step - 1)["ipos"]["refused"]["at"] == t3)
        for n in range(3, 63):                             # sixty labels in which b is refused
            kept_pass("ipos", hand({"a": ["A%d" % n], "b": refusing}), t0 + n * step)
        chk("A REFUSED SOURCE'S HELD LIST STANDS HOWEVER LONG: b refused at sixty labels running is still the list it last answered", held(t0 + 62 * step)["ipos"]["lists"]["b"] == {"at": t3 + step, "rows": ["B3"]}, held(t0 + 62 * step)["ipos"])
        shutil.rmtree(feed_path())

        def dated(lists, now):                             # one part per date, the next twelve; each list says the label it was asked under
            for far in range(12):
                name = (XT.moment(now) + dt.timedelta(far)).strftime("%Y-%m-%d")
                yield Part(name, far, name, lambda: {"rows": [label_of(now)]})
        src = Source(dated, lambda lists, now: [r for rows in lists for r in rows])
        said_then = {t: kept_pass("earnings", src, t) for t in (t0 + n * step for n in range(60))}
        opened, read = [], fileio.read_json
        try:
            fileio.read_json = lambda f: (opened.append(pathlib.Path(f).stem), read(f))[1]
            counts = []
            for t, then in said_then.items():
                del opened[:]
                k = _held("earnings", t + 1)
                counts.append(len(opened))
                if answer(src, k, t + 1) != then or min(opened) < label_of(t - 12 * step) or max(opened) > label_of(t):
                    counts.append("%s: %s, opened %s" % (label_of(t), answer(src, k, t + 1), opened))
        finally:
            fileio.read_json = read
        chk("WHAT IS READ IS BOUNDED BY WHAT THE SOURCE WANTS, NOT BY THE YEARS KEPT: sixty labels of a twelve-date source, each moment read back: every answer the one given then, no file older than the window opened, never more files than its parts and one",
            all(isinstance(c, int) and c <= 13 for c in counts) and len(counts) == 60, counts)
    finally:
        paths.CACHE_ROOT = was
        shutil.rmtree(td, ignore_errors=True)


def _selftest():
    """The macro moments by hand: a release at its published hour, a Sunday decision at its own moment, an expiration at the session's
    close (the third Friday; the session before it when that Friday is a holiday), a month's last session, Russell's Friday; the lines
    of a candle series hold exactly the moments inside its time."""
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    lo, hi = XT.et("2020-03-01", "00:00"), XT.et("2020-04-01", "00:00")
    got = {(XT.wall(at), letter): label for at, _c_, letter, label in macro_moments(lo, hi)}
    chk("the Sunday decision of 2020-03-15 is at its own moment, 14:00 that Sunday - in the gap before Monday's candles", ("2020-03-15 14:00", "F") in got, sorted(got))
    chk("CPI 2020-03-11 at 08:30, jobs 2020-03-06 at 08:30", ("2020-03-11 08:30", "C") in got and ("2020-03-06 08:30", "J") in got, sorted(got))
    chk("quad witching 2020-03-20 at the close (16:00); the month's last session 2020-03-31 at its close", ("2020-03-20 16:00", "W") in got and ("2020-03-31 16:00", "M") in got, sorted(got))
    lo2, hi2 = XT.et("2019-04-01", "00:00"), XT.et("2019-07-01", "00:00")
    got2 = {(XT.wall(at), letter) for at, _c_, letter, _l in macro_moments(lo2, hi2)}
    chk("Good Friday 2019-04-19: the April expiration trades the session before, 04-18, at its close", ("2019-04-18 16:00", "X") in got2 and ("2019-04-19 16:00", "X") not in got2, sorted(got2))
    chk("Russell 2019: the last Friday of June, 06-28, at the close", ("2019-06-28 16:00", "R") in got2, sorted(got2))
    cands = [{"t": XT.et("2020-03-16", "09:30") // 1_000_000, "tEnd": XT.et("2020-03-16", "09:45") // 1_000_000}]
    chk("a candle series' lines: only the moments inside its time (a quarter-hour of Monday holds no event)", macro_lines(cands) == [])
    cands = [{"t": XT.et("2020-03-15", "00:00") // 1_000_000, "tEnd": XT.et("2020-03-16", "00:00") // 1_000_000}]
    chk("...a stretch holding Sunday 14:00 holds the decision, as a moment (epoch ms)", [(e["letter"], XT.wall(e["at"] * 1_000_000)) for e in macro_lines(cands)] == [("F", "2020-03-15 14:00")], macro_lines(cands))
    sch = macro_schedule(XT.et("2020-03-10", "12:00"))
    chk("the schedule around a moment: the last week's rows past, the coming ones not; OpEx 03-20 at the close",
        any(r["badge"] == "JOBS" and r["past"] and XT.wall(r["at"] * 1_000_000) == "2020-03-06 08:30" for r in sch)
        and any(r["badge"] == "CPI" and not r["past"] and XT.wall(r["at"] * 1_000_000) == "2020-03-11 08:30" for r in sch)
        and any(r["badge"] == "OPEX" and XT.wall(r["at"] * 1_000_000) == "2020-03-20 16:00" for r in sch), [(r["badge"], XT.wall(r["at"] * 1_000_000), r["past"]) for r in sch])
    kinds = {"fomc", "cpi", "jobs", "witching", "opex", "rebalance", "russell", "minutes"}
    lines = macro_lines([{"t": XT.et("2020-03-01", "00:00") // 1_000_000, "tEnd": XT.et("2020-07-01", "00:00") // 1_000_000}])
    chk("an event says what it is, never how it is drawn: every line and every row names its kind, none a colour (the page's, by its scheme)",
        lines and all(set(e) == {"at", "kind", "letter", "label"} and e["kind"] in kinds for e in lines)
        and sch and all("color" not in r and r["kind"] in kinds for r in sch), (lines[:2], sch[:2]))
    _sources_selftest(chk)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
