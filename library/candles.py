"""The ONE candle service: OHLCV+VWAP at any resolution, computed on the server.

[[server-computes-client-renders]] applied to candles. The browser asks for (ticker, window,
resolution) and receives bars already bucketed at that resolution; it renders whatever it gets and
aggregates NOTHING. This replaces the browser's four render forks (intraday / daily / weekly-monthly
/ sectors), each of which re-sourced and re-bucketed candles differently — the divergence that let
bugs live in one fork while another looked fine.

Two raw sources feed one bucketer (bucket_ohlc, here):
  - DAILY facts from the dataset (viz/dataset_query) — px IS the close; the day store's exact scaled int64 cells.
    res 1D returns them straight; 1W/1M resample them through the bucketer (Monday-week / calendar
    month keys that match the browser's old aggDaily bit-for-bit, so the parity harness passes).
  - INTRADAY 1-minute candles through bars() - the candle store, built from the candle archive (2026-10-08) - res 1m..4h assembled
    from them by assemble().

Cached to dataset.bin's mtime (daily) the same way dataset_query / derivations invalidate.
"""

import bisect
import datetime as dt
import math
import sys
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

import dataset_query as dq

import candles_archive as arc
import exchange_time as XT
import polygon_fetch as pf

_EPOCH = dt.date(1970, 1, 1)

# resolution -> how many CALENDAR units the daily bucketer groups by. Only daily-sourced res here;
# intraday res (1m/5m/15m/1h/2h/4h) are added in L0.2 and bucket the minute source instead.
DAILY_RES = ("1D", "1W", "1M")
INTRA_IM = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "2h": 120, "4h": 240}   # bar size -> minutes, matches the browser's INTRA_IM
INTRA_RES = tuple(INTRA_IM)


def _rec(ds, ticker):
    """The record a ticker names - EXACTLY, as the dataset spells it (2026-10-08: Polygon's tickers are case-sensitive - CpN is
    Citigroup's preferred N, CPN was Calpine - so nothing inside re-spells one; text becomes a ticker only at the edges:
    dataset_query.resolve for what a person types, the asks and the build for Polygon's names)."""
    for m in ds["recs"]:
        if m["t"] == ticker:
            return m
    return None


def day_rows(ticker, start=None, end=None, forming=True, ds=None):
    """A SECURITY'S DAILY CANDLES FROM THE ONE READ (2026-10-08: days read the way minutes are - bars(ticker, "1day")), in real units,
    chronological, over [start, end] (inclusive ISO dates; None = its whole life), each {date, di (its index on the dataset's calendar;
    None for the session under way), o, h, l, c, v (millions of shares, the candle service's one unit), vw} - the session under way
    carrying forming=True. A day with no close yields no candle - never a fabricated zero; a priced day without its open, high, low or
    volume is not a candle and the read fails naming the name and the day. A day's VWAP is Polygon's day figure or nothing."""
    ds = ds or dq._load()
    m = _rec(ds, ticker)
    if m is None:
        return []
    dates = ds["dates"]
    a = start or dates[m["first"]]
    b = end or (XT.today() if forming else dates[m["last"]])
    if not forming:
        b = min(b, dates[-1])
    cols = bars(ticker, "1day", a, b)
    di = {d: k for k, d in enumerate(dates)}
    out = []
    for t, o, h, l, c, v, vw in zip(cols["t"].tolist(), *(cols[f].tolist() for f in ("o", "h", "l", "c", "v", "vw"))):
        if c != c:
            continue
        d = XT.at_ms(t).date().isoformat()
        if (start and d < start) or (end and d > end):
            continue
        if o != o or h != h or l != l or v != v:
            raise ValueError(f"{ticker} {d}: a close without its open, high, low or volume")
        row = {"date": d, "di": di.get(d), "o": o, "h": h, "l": l, "c": c, "v": v / 1e6, "vw": None if vw != vw else vw}
        if d not in di:
            if not forming:
                continue
            row["forming"] = True
        out.append(row)
    return out


def _cal():
    return XT.Calendar.xnys()


def candle_end(c, res, cal=None):
    """The instant a candle is complete (whole minutes since the epoch): a day at its session's close; a week or a month at the close of
    the CALENDAR's last session of it (not of its last bar - a week is not known until it is over); an intraday candle at its end."""
    if res in DAILY_RES:
        cal = cal or _cal()
        d = c["date"]
        return cal.close(cal.period_last(d, res) if res in ("1W", "1M") else d)
    return int(c["tEnd"] // 60000)


def candle_start(c, res, cal=None):
    """The instant a candle begins (whole minutes since the epoch): a day, week or month at the open of its first session; an intraday
    candle at its start."""
    if res in DAILY_RES:
        cal = cal or _cal()
        return cal.open(c.get("dateStart") or c["date"])
    return int(c["t"] // 60000)


def known_before(src, src_res, dst, dst_res):
    """The index of the last candle of `src` complete before the first candle of `dst` begins (-1: none) - what lies before the chart."""
    if not dst:
        return -1
    cal = _cal()
    t0 = candle_start(dst[0], dst_res, cal)
    j = -1
    for k, c in enumerate(src):
        if candle_end(c, src_res, cal) > t0:
            break
        j = k
    return j


def known_index(src, src_res, dst, dst_res):
    """READING ONE SERIES AT ANOTHER'S CANDLES (2026-10-06: an indicator on SPY or QQQ, or on a set candle size, drawn on the
    chart): for each candle of `dst`, the index of the last candle of `src` complete by the end of it - None while none is. The one rule:
    a weekly value is known from the close of its week's last session, never inside the week; a daily one at its close."""
    cal = _cal()
    ends = [candle_end(c, src_res, cal) for c in src]
    out, j = [], -1
    for c in dst:
        e = candle_end(c, dst_res, cal)
        while j + 1 < len(ends) and ends[j + 1] <= e:
            j += 1
        out.append(j if j >= 0 else None)
    return out


def _intra_label(t_ms):
    et = XT.at_ms(t_ms)
    return f"{et.month:02d}-{et.day:02d} {et.hour:02d}:{et.minute:02d}"


_INTRA = OrderedDict()                            # (ticker, res, start, settled end, eth) -> (the minutes' version, the candles): finished sessions' candles kept
_INTRA_MAX = 600_000                               # candles kept across the entries (a 15-minute series of eight years is ~57,000)
_INTRA_LOCK = threading.Lock()


def _intra_version(ticker, start, end):
    """What a finished window's candles are built from, as stamps: the two dataset facts its minutes read - the labels the security
    carried over the window and its splits (label_stretches, _split_marks: bars()) - and the size of each label's pack in the candle
    archive (only ever added to: a reply kept since is another version). A label changed, a split recorded, a reply kept: another version.
    (2026-10-07: the dataset FILE's write time stood for its facts, and the dataset is rebuilt several times a day - four on the 7th,
    nothing a minute reads changed - so every kept candle was thrown away and the next chart rebuilt eight years of hours.)"""
    ds = dq._load()
    stretches = label_stretches(ticker, start, end, ds)
    v = [tuple(stretches), tuple(_split_marks(ticker, ds))]
    for lab, a, b in stretches:
        try:
            v.append(os.path.getsize(arc.path_of("1minute", lab.replace("-", "."))))
        except OSError:
            v.append(None)
    return tuple(v)


def intraday_candles(ticker, res, start, end, eth="0", progress=None):
    """A security's intraday candles over [start, end]: the FINISHED sessions' candles kept between requests (2026-10-07: an hourly SPY
    read across eight years was built from 860,000 minutes on every request, twice) - rebuilt when the minutes behind them or the dataset
    changed (_intra_version) - and the session under way built fresh each time. Candles never cross a session, so the two parts join
    exactly (rigged)."""
    cal = _cal()
    k = bisect.bisect_left(cal.dates, XT.today()) - 1
    settled = min(end, cal.dates[k]) if k >= 0 else None
    out = []
    if settled is not None and start <= settled:
        key = (ticker, res, start, settled, eth)
        with _INTRA_LOCK:
            hit = _INTRA.get(key)
        if hit is not None and hit[0] == _intra_version(ticker, start, settled):
            with _INTRA_LOCK:
                if key in _INTRA:
                    _INTRA.move_to_end(key)
            built = hit[1]
        else:
            built = _intraday_build(ticker, res, start, settled, eth, progress)
            ver = _intra_version(ticker, start, settled)    # after the build: a month it fetched is part of what it was built from
            with _INTRA_LOCK:
                _INTRA[key] = (ver, built)
                while len(_INTRA) > 1 and sum(len(v[1]) for v in _INTRA.values()) > _INTRA_MAX:
                    _INTRA.popitem(last=False)
        out = [dict(c) for c in built]                     # the caller's own copies: the kept candles are never handed out to be changed
    if settled is None or end > settled:
        k2 = bisect.bisect_right(cal.dates, settled) if settled is not None else 0
        tail_start = max(start, cal.dates[k2]) if k2 < len(cal.dates) else start
        if tail_start <= end:
            out += _intraday_build(ticker, res, tail_start, end, eth, progress)
    return out


def _intraday_build(ticker, res, start, end, eth="0", progress=None):
    """im-minute session-aligned candles from the security's 1-minute candles (bars(): the candle store, its labels and splits), by THE
    ONE MINUTE ASSEMBLER. eth mirrors the browser's ethMode: "0"=RTH only, "1"=extended hours, "collapse"= extended pooled into PRE/POST
    per day. Each candle carries t (its start, epoch-ms), tEnd and its label, and the minute money flow (mfv, lit). A window reaching
    today includes the session under way (bars() appends it); there is no live "mode". v in MILLIONS of shares: the ONE unit the candle
    service speaks at every resolution (daily-family v comes from the dataset in millions; the volume pane never cares which fed it)."""
    out = assemble(bars(ticker, "1minute", start, end, rth=(eth == "0"), progress=progress), INTRA_IM[res], collapse=(eth == "collapse"), flow=True)
    for c in out:
        c["t"], c["tEnd"] = c["t"] * 60000, c.pop("t_end") * 60000   # THE CANDLE IS ITS CUT, in the browser's epoch-ms
        c["label"] = _intra_label(c["t"])
        c["v"] = c["v"] / 1e6                         # raw shares -> millions (after bucketing; vw weighting is scale-invariant)
        c["mfv"] = (c["mfv"] / 1e6) if c["mfv"] is not None else None   # minute money-flow volume (millions) - a candle with no valid minute is unknown, not zero
        c["lit"] = (c["lit"] / 1e6) if c["lit"] is not None else None   # minute (lit) volume (millions)
    return out


def vwap_of(vw, v, where=""):
    """A CANDLE'S VWAP IS ITS TRADES' OR NOTHING (one place, 2026-10-03): the value when the candle has one; None
    for a candle with no trades (it is passed over); a candle that traded and has no VWAP breaks the data's own law - raised, never
    filled in by its close (none in the dataset: 0 of 24,584 records, 2026-10-03). `where` names the reader in the message."""
    if vw is not None and not (isinstance(vw, float) and math.isnan(vw)):
        return vw
    if v is not None and not (isinstance(v, float) and math.isnan(v)) and v > 0:
        raise ValueError("a candle that traded (volume %s) has no VWAP%s - the data's own law is broken; its close never stands in" % (v, (" - " + where) if where else ""))
    return None


def group_index(ds, tickers, set_kind="sp500", floor=dq.FLOOR, hold=False, start=None):
    """The equal-weight, daily-rebalanced index of a GROUP of names (a treemap sector / co-move
    cluster header): base 100, over the dataset calendar. Each member's series is read through
    the universe mask (dq.umask — a name contributes only on days it is IN the universe: point-in-
    time, the same membership the treemap and every derivation use). Per date: the mean of member
    returns px[i]/px[i-1]-1 over members priced on both days; < 2 contributors is an honest null gap
    (compounding pauses and resumes from the held level, never a 1-stock "average"); the base bar
    (100) is the first date with >= 2 contributors. Returns [(di, level)] for dates with a level.
    Bit-for-bit the rule the old browser chartGroupAvg applied (its parity target).
    BOUGHT AND HELD (2026-10-04: the basket's actual value) when `hold`: equal dollars of every member priced and in the
    universe on the first day - `start`'s first date with >= 2 such members, else the first such date - and never a trade after:
    the level is 100 x the mean of each member's close / its close that day; a member that later leaves the universe is still held
    (its own closes), one that stops trading keeps its last close, one that lists later is not bought."""
    if hold:
        return _held_index(ds, tickers, set_kind, floor, start)
    D = len(ds["dates"])
    series = list(dq.member_closes(ds, tickers, set_kind, floor).values())
    out = []
    if len(series) < 2:
        return out
    P = np.vstack(series)                                        # members x dates
    prev, cur = P[:, :-1], P[:, 1:]
    ok = (prev > 0) & (cur > 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        rets = np.where(ok, cur / prev - 1.0, np.nan)
    cnt = ok.sum(axis=0)
    mean = np.where(cnt > 0, np.nansum(np.where(ok, rets, 0.0), axis=0) / np.maximum(cnt, 1), np.nan)
    v = None
    for i in range(1, D):
        if cnt[i - 1] >= 2:
            if v is None:
                v = 100.0
                out.append((i - 1, 100.0))                     # base bar
            v *= 1.0 + float(mean[i - 1])
            out.append((i, v))
    return out


def basket_session(names, ref, mins, m0, m1, lvl_prev=None, base=None, close_level=None):
    """ONE SESSION OF A BASKET, MINUTE BY MINUTE (pure, 2026-10-07: the cluster line at intraday sizes): [(minute, value)] over the
    session's minutes m0 .. m1 (m1 its last). A member's price at a minute is its last trade by then - `mins[member]` = [(minute, close)]
    chronological - and before its first trade of the session `ref[member]` (its last price before the session). Equal-weight (`base` None):
    `lvl_prev` (the line at the previous close) x the mean of price / ref over the members with a ref - fewer than 2: no value, the daily
    rule; bought and held (`base` = {member: its purchase price}): 100 x the mean of price / base over them. Nothing after a minute is read for
    it. The values end at the last minute a member traded (a session under way has nothing after now); `close_level` (the daily point: the
    members' official closes by the daily rule, known at the close) is the session's last minute when given."""
    names = [n for n in names if ref.get(n) is not None and ref[n] > 0]
    if (base is None and (len(names) < 2 or lvl_prev is None)) or (base is not None and not names):
        return []
    px = {n: ref[n] for n in names}
    seq = sorted((m, n, c) for n in names for (m, c) in mins.get(n, []) if m0 <= m <= m1 and c is not None and c > 0)
    top = m1 if close_level is not None else (seq[-1][0] if seq else None)
    if top is None:
        return []
    out, j = [], 0
    for m in range(m0, top + 1):
        while j < len(seq) and seq[j][0] <= m:
            px[seq[j][1]] = seq[j][2]
            j += 1
        if base is None:
            out.append((m, lvl_prev * sum(px[n] / ref[n] for n in names) / len(names)))
        else:
            out.append((m, 100.0 * sum(px[n] / base[n] for n in names) / len(names)))
    if close_level is not None:
        out[-1] = (m1, close_level)
    return out


def group_minute_rows(ds, tickers, set_kind, floor, base, start, end, hold=False):
    """THE BASKET'S VALUE EACH MINUTE (2026-10-07): [{t (epoch-ms), c}] over the regular sessions from `start` to `end` after the group's base
    close, on its daily line's own scale (group_candles from `base`): each session by basket_session - equal-weight from the previous
    close's level over the members priced (and in the universe) that close, bought and held over the members bought at the base close (each
    from its last close before the session) - every member's minutes read once (candles.minutes: the security's, its splits applied, the
    regular session), the session's last minute its daily point."""
    cal = _cal()
    dates = ds["dates"]
    daily = group_candles(ds, tickers, set_kind, floor, "1D", hold=hold, base=base)   # the daily line: its levels are the scale, its first close the base
    if not daily:
        return []
    lv = {c["date"]: c["c"] for c in daily if c.get("c") is not None}
    first = daily[0]["date"]
    sess = [d for d in cal.dates if d > first and start <= d <= end]
    if not sess:
        return []
    di = {d: k for k, d in enumerate(dates)}
    prev_di = lambda d: (lambda k: k if k >= 0 else None)(bisect.bisect_left(dates, d) - 1)   # the last dataset session before d
    mins = {t: {} for t in tickers}
    for t in tickers:
        cols = bars(t, "1minute", sess[0], sess[-1], rth=True)   # the regular session's: every minute is inside one
        m_ = cols["t"] // 60000
        k_ = XT.cut_many(cal, m_, 1)[2]
        for m, k, c in zip(m_.tolist(), k_.tolist(), cols["c"].tolist()):
            mins[t].setdefault(cal.dates[k], []).append((m, None if c != c else c))
    hb = None
    if hold:
        hb = _held_basket(ds, tickers, set_kind, floor, base)
        if hb is None:
            return []
        _t0, bought, basepx, own = hb
    inside = dq.member_closes(ds, tickers, set_kind, floor)
    out = []
    for d in sess:
        p = prev_di(d)
        if p is None:
            continue
        if hold and base and d > base:                    # held from the base close on; before it the past's equal-weight rule (group_levels)
            ref = {}
            for t in bought:
                ks = [k for k in range(p, -1, -1) if own[t][k] > 0][:1]
                ref[t] = float(own[t][ks[0]]) if ks else None
            vals = basket_session(bought, ref, {t: mins[t].get(d, []) for t in bought}, cal.open(d), cal.close(d) - 1, base=basepx, close_level=lv.get(d) if d in di else None)
        else:
            ref = {t: float(inside[t][p]) for t in tickers if inside[t][p] > 0}
            vals = basket_session(list(ref), ref, {t: mins[t].get(d, []) for t in ref}, cal.open(d), cal.close(d) - 1, lvl_prev=lv.get(dates[p]), close_level=lv.get(d) if d in di else None)
        out += [{"t": m * 60000, "c": v} for m, v in vals]
    return out


def closes_candles(dates, levels, res, start=None, end=None, vols=None):
    """CLOSES-ONLY candles for a derived daily series (a group index, an own-moves residual path): levels =
    [(di, level)] on the dataset calendar. A derived close has no open, high, low or VWAP — those are
    unknown, and unknown is not zero and not "= close": o/h/l/vw are null, so the client draws the
    series as a line instead of fabricated dojis. Volume: null for a group index (no such thing), but an
    own-moves path is ONE stock's sessions and their traded volume is a raw fact — `vols` (full-calendar
    per-di, None allowed) rides along: 1D = the day's, 1W/1M = the bucket's sum over the days that
    priced (None when none did — unknown, never 0). 1W/1M: c = the last level of the bucket, through the
    ONE bucketer with the same Monday-week / calendar-month keys every daily-family candle uses."""
    bars = []
    for di, lvl in levels:
        d = dates[di]
        if (start and d < start) or (end and d > end):
            continue
        bars.append({"date": d, "di": di, "o": None, "h": None, "l": None, "c": lvl, "v": None, "vw": None})
    out = bars if res == "1D" else period_candles(bars, res, closes_only=True)   # THE ONE PERIOD ASSEMBLER, for a closes-only series
    for c in out:
        if vols is not None:
            vs = [vols[i] for i in range(c.get("diStart", c["di"]), c["di"] + 1) if vols[i] is not None]
            c["v"] = float(sum(vs)) if vs else None
    return out


def _held_basket(ds, tickers, set_kind, floor, start):
    """THE BOUGHT-AND-HELD PURCHASE (one definition - the daily line and its minutes): (t0 - the purchase session's index, the members
    bought - priced and in the universe that day, their purchase closes, every member's own closes after it) or None."""
    D = len(ds["dates"])
    inside = dq.member_closes(ds, tickers, set_kind, floor)          # who is in the universe, priced, on the purchase day
    own = dq.member_closes(ds, tickers, "full", floor)               # every member's own closes after it (held whatever the universe does)
    k0 = 0 if start is None else next((k for k, d in enumerate(ds["dates"]) if d >= start), D)
    for k in range(k0, D):
        priced = [t for t, px in inside.items() if px[k] > 0]
        if len(priced) >= 2:
            return k, priced, {t: inside[t][k] for t in priced}, own
    return None


def _held_index(ds, tickers, set_kind, floor, start):
    """The bought-and-held basket (group_index's `hold`): [(di, level)] from its purchase day."""
    D = len(ds["dates"])
    hb = _held_basket(ds, tickers, set_kind, floor, start)
    if hb is None:
        return []
    t0, bought, base, own = hb
    last = dict(base)
    out = []
    for k in range(t0, D):
        for t in bought:
            v = own[t][k]
            if v > 0:
                last[t] = v
        out.append((k, 100.0 * sum(last[t] / base[t] for t in bought) / len(bought)))
    return out


def group_candles(ds, tickers, set_kind, floor, res, start=None, end=None, hold=False, base=None):
    """Candles for a group index, closes only. With a `base` (the group's own first day: a cluster chart begins the
    day after its clustering window, the first day the membership was knowable) the series is RE-BASED at 100 on that day's close, where the
    bought-and-held basket (`hold`) is bought; `start` / `end` are the window, as for a stock. A session or longer: closes_candles. Intraday
    (2026-10-07): the basket's value each minute (group_minute_rows) through THE ONE MINUTE ASSEMBLER, closes only - its last
    candle of a session is the daily point - from the session after the base (nothing exists before its close)."""
    if res in INTRA_RES:
        if not start:
            raise ValueError("intraday candles need an explicit start")
        rows = group_minute_rows(ds, tickers, set_kind, floor, base, start, end or XT.today(), hold)
        out = minute_candles(rows, INTRA_IM[res], closes_only=True)
        for c in out:
            c["t"], c["tEnd"] = c["t"] * 60000, c.pop("t_end") * 60000   # THE CANDLE IS ITS CUT, in the browser's epoch-ms
            c["label"] = _intra_label(c["t"])
            c["mfv"] = c["lit"] = None
        return out
    if res not in DAILY_RES:
        raise ValueError(f"group candles: unknown res {res!r}")
    out = closes_candles(ds["dates"], group_levels(ds, tickers, set_kind, floor, hold, base), res, None, end)
    if start:
        out = [c for c in out if c["date"] >= start]          # the window, after the rebase: the base close stays 100 whatever is served
    return out


def group_levels(ds, tickers, set_kind, floor, hold=False, base=None):
    """A GROUP'S DAILY LINE WITH ITS PAST (2026-10-08: the prices and swings before a basket existed are not forward-looking -
    only trading there would be): [(di, level)] over the whole calendar - the equal-weight index of the members' moves - re-based at 100
    on `base`'s close; bought and held (`hold`) from that close on, the past before it the equal-weight index meeting it at 100. Nothing
    of the past is traded: the engine refuses the group before the close its members were chosen at (timeline.Source.born)."""
    eq = group_index(ds, tickers, set_kind, floor, hold=False)
    if not base:
        return eq
    dates = ds["dates"]
    k0 = bisect.bisect_left(dates, base)
    if hold:
        held = group_index(ds, tickers, set_kind, floor, hold=True, start=base)
        if not held:
            return []
        ref = dict(eq).get(held[0][0])
        past = [(di, v * 100.0 / ref) for di, v in eq if di < held[0][0]] if ref else []
        return past + held
    at = next(((di, v) for di, v in eq if di >= k0), None)
    if at is None:
        return eq
    return [(di, 100.0 if di == at[0] else 100.0 * (v / at[1])) for di, v in eq]   # the base bar is 100 EXACTLY (x / x is 1.0; x / (x / 100) landed an ulp off, 2026-10)


def _attach_flow(candles_list, daily_bars_list, keyf, ticker, start, end, progress=None):
    """Attach the MINUTE-derived per-candle facts a daily-family candle can't know from dataset.bin, from
    session_flow (the minute store, RTH; a cold multi-month fetch reports `progress`): per session
    (mfv = Σ mfm_min·vol_min, vol = Σ lit minute shares), summed over the candle's day-span:
      lit         Σ lit minute volume (millions) — what the lit tape carried
      mfv         Σ minute money-flow volume (millions) — CMF fine's numerator (1-minute attribution)
      offExchFrac 1 − min(1, lit / consolidated): the off-exchange share of the candle's consolidated
                  volume (dark pools, block crosses, internalized) — the old client's _onExch math
    All None when the candle's days have no minute data (Polygon has none pre-2018): unknown, never zero."""
    flow = session_flow(ticker, start, end, rth=True, progress=progress)   # [{d, mfv, vol}]: the security's, its splits applied
    by_date = {r["d"]: r for r in flow}
    grp = {}                                                    # bucket key -> [litShares, mfvShares, consolidatedV(millions), any]
    for b in daily_bars_list:
        a = grp.setdefault(keyf(b["date"]), [0.0, 0.0, 0.0, False])
        a[2] += b["v"]
        r = by_date.get(b["date"])
        if r is not None:
            a[0] += r["vol"]; a[1] += r["mfv"]; a[3] = True
    for c in candles_list:
        lits, mfv, vsum, any_ = grp.get(keyf(c["date"]), (0.0, 0.0, 0.0, False))
        if any_:
            c["lit"] = lits / 1e6                               # shares -> millions, same unit as v
            c["mfv"] = mfv / 1e6
            c["offExchFrac"] = max(0.0, 1.0 - min(1.0, (lits / 1e6) / vsum)) if vsum and vsum > 0 else None
        else:
            c["lit"] = c["mfv"] = c["offExchFrac"] = None






def candles(ticker, res="1D", start=None, end=None, eth="0", offex=False, progress=None, own=None, forming=True):
    """OHLCV+vw candles for a ticker at ANY resolution — the single source the client renders. Every size from THE ONE READ (bars():
    the candle store, built from the candle archive) - the daily family from the security's 1-day candles (weeks and months assembled
    from its days), intraday from its 1-minute candles (assemble()), each from the finest candles Polygon publishes that fit its stretch
    exactly (a day keeps Polygon's official day figures: the auctions, the full volume). One response shape either way; the client asks for a res and draws what it gets, aggregating nothing.
    offex=True adds the per-candle off-exchange split (daily-family only; needs the minute fetch, so it's
    opt-in and reports `progress`). own=rspy|rall|rclu|rpair: the ticker's OWN-MOVES path under that lens
    (viz/comove.py — the tide divided out) as closes-only candles carrying the raw session volume — the
    SAME address every consumer of a series shares (/candles, /indicators, the Signal test), so an
    indicator over an own chart is computed over the own closes; daily family only (a residual has no
    intrabar truth — intraday + own is a ValueError).
    forming=False: THE SETTLED BARS ONLY (2026-10-05) - never today's session in progress, and the feed is never asked for it. The
    engine, the trader and the picks decide on settled bars alone; building the forming bar costs one feed request per name, so an
    engine run over the S&P members spent five minutes on 650 requests whose bars it then dropped, whenever a session was under way."""
    if own is not None:
        import comove                                          # (comove imports this module: resolved lazily, never at import time)
        out = comove.own_candles(ticker, own, res, start, end, progress)
        if offex and out and res in DAILY_RES:                 # the off-exchange split is a fact of the SESSIONS the own path rides on — attached from the raw daily candles, same bucket keys
            keyf = (lambda d: d) if res == "1D" else (lambda d: XT.period(d, res))
            _attach_flow(out, day_rows(ticker, start, end, forming=False), keyf, ticker, start, end, progress)
        return out
    if res in DAILY_RES:
        days = day_rows(ticker, start, end, forming=forming)   # THE ONE READ at the day's size: the session under way (forming) included - before the weeks and months are assembled, so a forming day folds into ITS OWN week / month
        if res == "1D":
            out, keyf = days, (lambda d: d)                    # each day is its own candle
        else:
            keyf = lambda d: XT.period(d, res)
            out = period_candles(days, res)
            if days and days[-1].get("forming") and out:
                out[-1]["forming"] = True                      # the last candle holds the forming day (1W/1M: its period) - its di is None, so no day-indexed consumer reads it
        if offex:
            _attach_flow(out, [d for d in days if not d.get("forming")], keyf, ticker, start, end, progress)
        return out
    if res in INTRA_RES:
        if not start:
            raise ValueError("intraday candles need an explicit start")
        if not end:
            # exists". bars_range already overlays today's not-yet-settled minutes whenever the window
            # reaches today (today_rows: 15-min-delayed feed, 30s cache, never written to the store), and
            # outside trading hours nothing new exists so the answer is simply the settled tail — no
            # market-open test anywhere. The default is today on the session's OWN clock (ET, never the
            # server's local date: from Japan the local date is already tomorrow mid-session). One default
            # HERE covers /candles, /indicators and /profile alike — they all compute over this function.
            end = XT.today()
        return intraday_candles(ticker, res, start, end, eth, progress)   # off-exchange is a per-day concept, not per intraday bar
    raise ValueError(f"candles(): unknown res {res!r}")


def label_stretches(sid, start, end, ds=None):
    """A security (its permanent id) + a date range -> [(the ticker Polygon knows it by, from, to)], in time order: the record's
    `labels` (build_dataset: the ticker the security carried, and when) clipped to the range. The last label of a security that HOLDS
    its ticker runs on past the dataset's last session (today's forming bars are its own); one whose ticker another took does not.
    An id the dataset lacks is refused - a ticker is never read in its place (2026-10-08)."""
    ds = ds or dq._load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    out = []
    labels = m["labels"]; holds = bool(m.get("holder"))
    for k, (lab, a, b) in enumerate(labels):
        lo = a if k > 0 else None                                # the first label is open to the left
        hi = None if (holds and k == len(labels) - 1) else b     # the holder's last label is open to the right
        s_ = start if (lo is None or (start is not None and start > lo)) else lo
        e_ = end if (hi is None or (end is not None and end < hi)) else hi
        if s_ is not None and e_ is not None and s_ > e_:
            continue
        out.append((lab, s_, e_))
    return out


# ---------------------------------------------------------------- A SECURITY'S MINUTES - the one door (2026-10-02)
def _split_marks(sid, ds=None):
    """The security's splits as [(the epoch-ms its first session's day begins, factor)] - from its dataset record (build_dataset).
    An id the dataset lacks is refused (label_stretches)."""
    m = (ds or dq._load())["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    return [(XT.et(first, "00:00") * 60000, float(f)) for first, f in (m.get("splits") or [])]


FIELDS = ("o", "h", "l", "c", "v", "vw", "n")
_ASKING = {}                                    # (size, scope) -> the lock its on-demand asks are made under: two requests for one cold name ask once
_ASKING_GUARD = threading.Lock()


def _empty_cols():
    return {"t": np.empty(0, dtype=np.int64), **{f: np.empty(0) for f in FIELDS}}


def _concat(parts):
    parts = [p for p in parts if len(p["t"])]
    if not parts:
        return _empty_cols()
    return {k: np.concatenate([p[k] for p in parts]) for k in ("t",) + FIELDS}


def _take(cols, mask):
    return {k: v[mask] for k, v in cols.items()}


def _held(size, scope, a, b, progress=None):
    """THE ON-DEMAND ASK (2026-10-08): the sessions a..b of `scope` the archive does not hold settled, asked of Polygon now and kept as
    sent (ingest.sync_candles - one ask per month, several at once); a name in the kept set is already there and asks nothing. Only what is
    MISSING: asking again (the periodic check) is the data worker's, never a reader's wait."""
    import ingest
    with _ASKING_GUARD:
        lk = _ASKING.setdefault((size, scope), threading.Lock())
    with lk:
        if ingest.candle_work(size, [(scope, a, b)], kinds=("missing",)):
            prog = (lambda k, n, ph: progress(k, n)) if progress is not None else None
            ingest.sync_candles(size, [(scope, a, b)], progress=prog, budget=10 ** 9, kinds=("missing",))


def _forming(label, size):
    """The session under way at `size`, as columns: its 1-minute candles so far from Polygon's feed (never kept - only a session that has
    held is a fact the archive keeps), assembled to the size - for a session-long size one candle of the regular session's minutes so far,
    stamped as Polygon stamps the day (its close); none before the session has traded."""
    rows = _forming_rows(label)
    if not rows:
        return _empty_cols()
    cols = rows_cols(rows)
    if SIZE_MINUTES[size] == 1:
        return cols
    cal = _cal()
    m_ = cols["t"] // 60000
    k_ = XT.cut_many(cal, m_, 1)[2]
    kk = np.clip(k_, 0, None)
    inside = (k_ >= 0) & (m_ >= np.asarray(cal.opens)[kk]) & (m_ < np.asarray(cal.closes)[kk])
    day = assemble(_take(cols, inside), 24 * 60)
    if not day:
        return _empty_cols()
    c = day[-1]
    out = {"t": np.array([cal.close(c["date"]) * 60000], dtype=np.int64)}
    for f in FIELDS:
        out[f] = np.array([np.nan if c.get(f) is None else c[f]], dtype=np.float64)
    return out


SIZE_MINUTES = {"1minute": 1, "1day": None}     # a size's length in minutes - None: one session (a day candle covers the session it is dated)


def bars(ticker, size, start, end, rth=True, progress=None):
    """THE ONE READ OF A SECURITY'S CANDLES (2026-10-08: a candle's size is only a parameter): its `size` candles over the
    sessions start..end (ISO dates) as columns {t: epoch-ms int64, o h l c v vw n: float64, NaN = no value} - read under the name it
    carried on each day (label_stretches), from the candle store (built from the archive), its splits applied (the dataset's rule: before
    a split's first session, prices x factor, volume / factor), the session under way appended after the last candle the store holds
    when the window reaches it (_forming: the feed's minutes, at this size). A size the archive keeps for one security at a time is asked
    for what it lacks (candles._held); a size it keeps for the whole market (the 1-day candles) is the ingest's to keep complete. rth:
    candles shorter than a session keep the regular session only (the calendar's open to its close, early closes included); a session-
    long candle is the session's. Every reader of a security's candles reads them here - the chart at every size, the engine, the paper
    book's mirror, the profiles, the money flow, the baskets."""
    import candle_store
    ds = dq._load()
    whole_market = size in arc.WHOLE_MARKET
    parts = []
    for lab, a, b in label_stretches(ticker, start, end, ds):
        scope = lab.replace("-", ".")                       # Polygon names BRK-B as BRK.B
        if not whole_market:
            _held(size, scope, a, b, progress)
        t1 = XT.et((dt.date.fromisoformat(b) + dt.timedelta(days=1)).isoformat(), "00:00") * 60000
        parts.append(candle_store.read(size, scope, XT.et(a, "00:00") * 60000, t1))
    cols = _concat(parts)
    if end >= XT.today():
        now = dq.ticker_now(ds["by_t"][ticker])
        if now is not None:                                     # the session under way is the holder's: read under the ticker it carries today (one whose ticker another took has none)
            tail = _forming(now, size)
            if len(tail["t"]):
                last = cols["t"][-1] if len(cols["t"]) else -1
                cols = _concat([cols, _take(tail, tail["t"] > last)])
    marks = _split_marks(ticker, ds)
    if marks and len(cols["t"]):
        f = np.ones(len(cols["t"]))
        for t0, fac in marks:
            f[cols["t"] < t0] *= fac
        for k in ("o", "h", "l", "c", "vw"):
            cols[k] = cols[k] * f
        cols["v"] = cols["v"] / f
    if rth and SIZE_MINUTES[size] is not None and len(cols["t"]):
        s_, e_, k_ = XT.cut_many(_cal(), cols["t"] // 60000, 1)
        op = np.asarray(_cal().opens)
        cl = np.asarray(_cal().closes)
        m_ = cols["t"] // 60000
        kk = np.clip(k_, 0, None)
        cols = _take(cols, (k_ >= 0) & (m_ >= op[kk]) & (m_ < cl[kk]))
    return cols


def assemble(cols, n, collapse=False, closes_only=False, flow=False):
    """THE ONE MINUTE ASSEMBLER (2026-10-02 the chart and the engine both; 2026-10-08 on columns): 1-minute candles (bars()'s columns,
    chronological) -> n-minute candles by THE ONE CUT (exchange_time.cut_many) and THE ONE REDUCER's rule (Running: the first open, the
    highest high, the lowest low, the last close, the volume summed, the VWAP weighted over the minutes that carry one and volume - none
    when none does; a minute with no open, high, low or close passed over), each {key, date, t, t_end (whole minutes), o, h, l, c, v, vw}.
    collapse: the pre-market and the after-hours one candle each. closes_only (a basket's minutes): each candle its last close alone.
    flow: each candle also carries (mfv, lit) - the money-flow volume and the volume of its minutes with a range and volume."""
    cal = _cal()
    t = cols["t"]
    o, h, l, c, v, vw = (cols[k] for k in ("o", "h", "l", "c", "v", "vw"))
    if closes_only:
        o = h = l = c
    good = ~(np.isnan(o) | np.isnan(h) | np.isnan(l) | np.isnan(c))
    m = t // 60000
    s, e, k = XT.cut_many(cal, m, n, pool=collapse)
    out_rows = np.flatnonzero(good & (k < 0))
    idx = np.flatnonzero(good & (k >= 0))
    out = []
    if len(idx):
        sv = s[idx]
        starts = np.flatnonzero(np.r_[True, sv[1:] != sv[:-1]])
        ends = np.r_[starts[1:], len(idx)] - 1
        vv = np.nan_to_num(v[idx], nan=0.0)
        hasw = ~np.isnan(vw[idx]) & (vv > 0)
        wsum = np.add.reduceat(np.where(hasw, vw[idx] * vv, 0.0), starts)
        wvol = np.add.reduceat(np.where(hasw, vv, 0.0), starts)
        O, C = o[idx][starts], c[idx][ends]
        H, L = np.maximum.reduceat(h[idx], starts), np.minimum.reduceat(l[idx], starts)
        V = np.add.reduceat(vv, starts)
        S, E, K = sv[starts], e[idx][starts], k[idx][starts]
        if flow:
            fm = good & (k >= 0) & ~np.isnan(v) & (v > 0) & (h > l)
            fi = np.searchsorted(S, s[fm])
            mfm = ((c[fm] - l[fm]) - (h[fm] - c[fm])) / (h[fm] - l[fm]) * v[fm]
            MFV = np.bincount(fi, weights=mfm, minlength=len(S))
            LIT = np.bincount(fi, weights=v[fm], minlength=len(S))
            HAS = np.bincount(fi, minlength=len(S)) > 0
        for j in range(len(S)):
            kj, st = int(K[j]), int(S[j])
            d = cal.dates[kj]
            if collapse and not (cal.opens[kj] <= st < cal.closes[kj]):
                key = "%s#%s" % (d, "PRE" if st < cal.opens[kj] else "POST")   # the chart's collapse: a part of the day pooled
            else:
                key = "%s#%d" % (d, st)
            cnd = {"key": key, "date": d, "t": st, "t_end": int(E[j]), "o": float(O[j]), "h": float(H[j]), "l": float(L[j]), "c": float(C[j]),
                   "v": float(V[j]), "vw": float(wsum[j] / wvol[j]) if wvol[j] > 0 else None}
            if closes_only:
                cnd["o"] = cnd["h"] = cnd["l"] = cnd["v"] = cnd["vw"] = None
            if flow:
                cnd["mfv"], cnd["lit"] = (float(MFV[j]), float(LIT[j])) if HAS[j] else (None, None)
            out.append(cnd)
    for j in out_rows:                                        # a minute outside every part of a session day: its own key, the old rule
        key = minute_key(int(m[j]), n, collapse)
        cnd = {"key": key, "date": key.split("#")[0], "t": int(m[j]), "t_end": int(m[j]) + n, "o": float(o[j]), "h": float(h[j]), "l": float(l[j]),
               "c": float(c[j]), "v": float(np.nan_to_num(v[j])), "vw": (float(vw[j]) if not np.isnan(vw[j]) and v[j] > 0 else None)}
        if closes_only:
            cnd["o"] = cnd["h"] = cnd["l"] = cnd["v"] = cnd["vw"] = None
        if flow:
            cnd["mfv"] = cnd["lit"] = None
        out.append(cnd)
    if len(out_rows):
        out.sort(key=lambda x: x["t"])
    return out


def rows_cols(rows, minute_of=lambda r: int(r["t"] // 60000)):
    """Minute dicts (the engine's day rows, a basket's {t, c}) -> bars() columns: t back in epoch-ms."""
    out = {"t": np.fromiter((minute_of(r) * 60000 for r in rows), dtype=np.int64, count=len(rows))}
    for f in FIELDS:
        out[f] = np.fromiter(((np.nan if r.get(f) is None else r[f]) for r in rows), dtype=np.float64, count=len(rows))
    return out


def session_flow(ticker, start, end, rth=True, progress=None):
    """A SECURITY's per-session 1-minute money flow over [start, end]: for each date, mfv = sum(MFM_min * vol_min) and vol = sum
    vol_min, MFM = ((c-l)-(h-c))/(h-l) - from its 1-minute candles (bars(): a renamed or split security is one security)."""
    ck = (ticker, start, end, rth)
    if ck in _FLOW:
        return _FLOW[ck]
    cols = bars(ticker, "1minute", start, end, rth=rth, progress=progress)
    h, l, c, v = cols["h"], cols["l"], cols["c"], cols["v"]
    ok = ~(np.isnan(h) | np.isnan(l) | np.isnan(c) | np.isnan(v)) & (v > 0) & (h > l)
    days = np.array([d.isoformat() for d in (XT.at_ms(int(t)).date() for t in cols["t"][ok])]) if ok.any() else np.array([], dtype=str)
    rows = []
    if len(days):
        mf = ((c[ok] - l[ok]) - (h[ok] - c[ok])) / (h[ok] - l[ok]) * v[ok]
        u, inv = np.unique(days, return_inverse=True)
        mfv, vol = np.bincount(inv, weights=mf), np.bincount(inv, weights=v[ok])
        rows = [{"d": str(d), "mfv": float(a), "vol": float(b)} for d, a, b in zip(u, mfv, vol)]
    _FLOW[ck] = rows
    return rows


_FLOW = {}   # (ticker, start, end, rth) -> per-session sums


_FORMING = {}       # label -> (fetch epoch, today, rows): the session under way, briefly kept
_FORMING_TTL = 30.0  # s - the page asks about every 60 s; 30 s stays fresh and caps the asks under concurrent requests


def _forming_rows(label):
    """THE SESSION UNDER WAY: its 1-minute candles so far, from Polygon's feed (15 minutes delayed; polygon_fetch.candles) - never kept
    (the archive holds a session once it has settled). Asked only in the hours new candles can arrive (a session day's pre-market start to
    its after-hours end plus the feed's delay), at most every 30 s per name; a feed error keeps the last good rows."""
    cal = _cal()
    today = XT.today()
    now_i = XT.inst(XT.now())
    if not cal.has(today) or not (cal.parts(today)[0] <= now_i < cal.parts(today)[3] + arc.FEED_DELAY):
        return []
    ent = _FORMING.get(label)
    now = time.time()
    if ent and ent[1] == today and (now - ent[0]) < _FORMING_TTL:
        return ent[2]
    try:
        rows = pf.results(pf.candles("1minute", label.replace("-", "."), today, today, pf.key()))
    except Exception:
        rows = ent[2] if (ent and ent[1] == today) else []
    _FORMING[label] = (now, today, rows)
    return rows


def today_minutes(sid):
    """Today's forming minutes of a security that holds its ticker, read under that ticker (one whose ticker another took has none)."""
    m = dq._load()["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    now = dq.ticker_now(m)
    return [] if now is None else _forming_rows(now)


def bucket_ohlc(bars, key_fn, keys=None):
    """THE OHLC bucketer: fold chronological raw bars (agg dicts with o/h/l/c/v/vw) into candles keyed by
    key_fn(bar) -> sortable key. Each candle = first open, max high, min low, last close, Σvol, and the
    volume-weighted vw (Σ(vw·vol)/Σvol over its bars with a VWAP and volume; None when it has none -
    a VWAP is its trades' or nothing, never the close standing in). An intraday candle's VWAP is this sum
    over its minutes; a day's is the day store's (Polygon's day figure), a week's or a month's this sum over
    its days (one VWAP per candle, the one the chart draws and the swings read). Output is ordered by
    FIRST APPEARANCE — which is chronological, because the input bars are chronological and a bucket's
    bars are contiguous. (NOT key-sorted: intraday keys like "2026-07-15#78" would misorder under string
    sort — "#100" < "#78" — and PRE/POST pool keys don't sort either. First-appearance is correct for
    every resolution.) This is the ONE candle reducer for EVERY resolution — minute→N-minute intraday
    AND daily→weekly/monthly — the OHLC analogue of session_flow's per-session sum, so candle
    aggregation lives in exactly one place instead of the browser's four render forks. Bars MUST arrive
    in chronological order (bars_range and the dataset columns already are). A bar with any null O/H/L/C
    is skipped (a survivorship gap / missing session); a bucket whose every bar is null yields no candle."""
    acc, order = {}, []
    for j, b in enumerate(bars):
        if b.get("o") is None or b.get("h") is None or b.get("l") is None or b.get("c") is None:
            continue
        k = keys[j] if keys is not None else key_fn(b)   # `keys`: the bars' keys computed once beside them
        r = acc.get(k)
        if r is None:
            r = acc[k] = Running()
            order.append(k)
        r.add(b)
    return [dict(acc[k].candle(), key=k) for k in order]      # first-appearance order = chronological (see docstring)


class Running:
    """THE ONE REDUCER's rule, a bar at a time (bucket_ohlc folds with it; a partial session or candle so far is one): the first open,
    the highest high, the lowest low, the last close, the volume summed, the VWAP volume-weighted over the bars that carry one and
    volume (None when none does - a VWAP is its trades' or nothing, never the close). A bar with a null open, high, low or close is
    passed over."""

    def __init__(self):
        self.a = None

    def add(self, b):
        o, h, l, c = b.get("o"), b.get("h"), b.get("l"), b.get("c")
        if o is None or h is None or l is None or c is None:
            return self
        a = self.a
        if a is None:
            a = self.a = {"o": o, "h": h, "l": l, "c": c, "vol": 0.0, "vwv": 0.0, "vv": 0.0}
        else:
            if h > a["h"]:
                a["h"] = h
            if l < a["l"]:
                a["l"] = l
            a["c"] = c
        v = b.get("v") or 0.0
        a["vol"] += v
        vw = b.get("vw")
        if vw is not None and v > 0:
            a["vwv"] += vw * v
            a["vv"] += v
        return self

    def candle(self):
        a = self.a
        if a is None:
            return None
        return {"o": a["o"], "h": a["h"], "l": a["l"], "c": a["c"], "v": a["vol"], "vw": (a["vwv"] / a["vv"] if a["vv"] > 0 else None)}


def period_candles(bars, res, closes_only=False):
    """THE ONE PERIOD ASSEMBLER (2026-10-02 - the chart and the engine both): daily bars (chronological, each with its date and, from
    the dataset, its index di) -> week or month candles keyed by exchange_time.period, each {key, dateStart, date (its LAST session),
    diStart, di, o, h, l, c, v, vw} through THE ONE REDUCER. `closes_only` (2026-10-06): a series that has its closes alone (a group
    average, an own-moves path - an open, a high, a low, a VWAP and a volume it does not have are unknown): each candle the last close
    of its period, everything else None."""
    if not bars:
        return []
    if closes_only:
        bars = [dict(b, o=b["c"], h=b["c"], l=b["c"]) for b in bars if b.get("c") is not None]   # the reducer groups complete bars: the close stands in for the grouping alone, blanked below
    spans = {}
    for b in bars:
        k = XT.period(b["date"], res)
        sp = spans.get(k)
        if sp is None:
            spans[k] = [b["date"], b["date"], b.get("di"), b.get("di")]
        else:
            sp[1] = b["date"]; sp[3] = b.get("di")
    out = bucket_ohlc(bars, lambda b: XT.period(b["date"], res))
    for c in out:
        sp = spans[c["key"]]
        c["dateStart"], c["date"], c["diStart"], c["di"] = sp[0], sp[1], sp[2], sp[3]
        if closes_only:
            c["o"] = c["h"] = c["l"] = c["v"] = c["vw"] = None
    return out


def minute_key(t, n, collapse=False):
    """THE ONE CUT's key for a minute (whole minutes since the epoch, UTC): its session's date + '#' + the candle's first minute; outside
    the session its day's pre-market or after-hours part, cut the same way - or, collapse (the chart's display mode), pooled into one
    PRE and one POST per day."""
    cal = _cal()
    k = cal.session_at(t)
    if k is not None:
        return f"{cal.dates[k]}#{XT.cut(cal, t, n)[0]}"
    date = XT.wall(t)[:10]
    if collapse and cal.has(date):
        return f"{date}#{'PRE' if t < cal.open(date) else 'POST'}"
    c = XT.cut(cal, t, n)
    return f"{date}#{c[0] if c else t}"


def minute_candles(rows, n, collapse=False, minute_of=lambda r: int(r["t"] // 60000), closes_only=False):
    """THE ONE MINUTE ASSEMBLER over minute dicts (the engine's day rows; `minute_of` reads a row's whole minute - Polygon's epoch-ms by
    default, the engine passes its own): assemble() on their columns - one assembler, every caller."""
    return assemble(rows_cols(rows, minute_of), n, collapse, closes_only)


def _selftest():
    """Rigged group-index construction (answers known by construction; no dataset needed): two
    members with returns mean(+10%,+30%)=+20% then mean(+20%,-20%)=0 -> the index reads 100->120->120
    from a base bar of 100, and a NULL (never a 1-stock 'average') where only one member has data;
    plus a late joiner and a mid-history null. Run: python candles.py --test"""
    import numpy as np
    fails = []
    def chk(name, cond):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name)
    # LABEL STRETCHES (2026-09-22): a joined record asks each stretch under the label it carried; an ended one stops at its end
    fake = {"by_t": {"AA": {"t": "AA", "label": "AA", "holder": True, "labels": [["AX0", "2019-01-02", "2021-01-25"], ["AA", "2021-01-26", "2026-09-18"]]},
                     "GP~2020": {"t": "GP~2020", "label": "GP", "holder": False, "labels": [["GP", "2018-01-02", "2020-11-25"]]}}}
    chk("label stretches: a range across a rename is asked in two parts, each under its own label", label_stretches("AA", "2021-01-20", "2021-02-01", fake) == [("AX0", "2021-01-20", "2021-01-25"), ("AA", "2021-01-26", "2021-02-01")])
    chk("label stretches: the last label of a security that holds its ticker runs past the dataset's last session (today's bars are its own)", label_stretches("AA", "2026-09-01", "2026-12-31", fake) == [("AA", "2026-09-01", "2026-12-31")])
    chk("label stretches: a security whose ticker another took is asked under its old label and never past its end; a range after its end asks nothing", label_stretches("GP~2020", "2020-11-01", "2021-06-01", fake) == [("GP", "2020-11-01", "2020-11-25")] and label_stretches("GP~2020", "2021-01-01", "2021-06-01", fake) == [])
    # DAILY CANDLES FROM THE ONE READ (2026-10-08; 2026-10-02's rule kept): a priced day carries its open, high, low and volume; a day
    # missing one is not a candle - the read fails naming it; a day with no close is no candle; a day with no trades has no VWAP
    import candle_store as _cs0
    calD = _cal()
    dd = [x for x in calD.dates if x >= "2025-03-03"][:3]
    rowsD = [{"t": calD.close(dd[0]) * 60000, "o": 10.0, "h": 11.0, "l": 9.9, "c": 10.5, "v": 2_500_000.0, "vw": 10.4, "n": 5},
             {"t": calD.close(dd[1]) * 60000, "o": None, "h": None, "l": None, "c": None, "v": None, "vw": None, "n": 0},
             {"t": calD.close(dd[2]) * 60000, "o": 10.9, "h": 11.2, "l": 10.8, "c": 11.0, "v": 1.0, "vw": None, "n": 1}]
    real_d = (_cs0.read, dq._load, XT.today)
    try:
        _cs0.read = lambda size, scope, t0, t1, arch=None, root=None: rows_cols([r for r in rowsD if t0 <= r["t"] < t1])
        byD = {"DD": {"t": "DD", "label": "DD", "holder": True, "labels": [["DD", dd[0], dd[2]]], "first": 0, "last": 2, "splits": []},
               "DS": {"t": "DS", "label": "DS", "holder": True, "labels": [["DS", dd[0], dd[2]]], "first": 0, "last": 2, "splits": [[dd[2], 1e12]]}}
        dq._load = lambda: {"dates": dd, "by_t": byD, "recs": list(byD.values())}
        XT.today = lambda: "2026-01-02"
        bD = day_rows("DD")
        chk("daily candles from the one read: a priced day its own open / high / low / volume (millions of shares); a day with no close is no candle; no VWAP is None",
            [x["date"] for x in bD] == [dd[0], dd[2]] and (bD[0]["o"], bD[0]["h"], bD[0]["l"], bD[0]["c"], bD[0]["v"], bD[0]["vw"]) == (10.0, 11.0, 9.9, 10.5, 2.5, 10.4)
            and bD[1]["v"] == 1e-6 and bD[1]["vw"] is None and bD[0]["di"] == 0 and bD[1]["di"] == 2)
        bS = day_rows("DS")
        chk("daily candles: the security's splits applied on the read - before the split's first session prices x factor and volume / factor (a price of trillions held), from it nothing moves",
            (bS[0]["c"], bS[0]["o"], bS[0]["vw"]) == (10.5e12, 10.0e12, 10.4e12) and abs(bS[0]["v"] / 2.5e-12 - 1) < 1e-12 and (bS[1]["c"], bS[1]["v"]) == (11.0, 1e-6))
        rowsD[2]["h"] = None
        try:
            day_rows("DD")
            chk("daily candles: a close without its high is refused naming the name and the day, never a flat candle", False)
        except ValueError as e:
            chk("daily candles: a close without its high is refused naming the name and the day, never a flat candle", ("DD " + dd[2]) in str(e))
    finally:
        _cs0.read, dq._load, XT.today = real_d
    # A TICKER IS EXACT (2026-10-08): CpN (Citigroup's preferred N) and CPN (Calpine) are two securities - the read never folds case
    real_e = (_cs0.read, dq._load, XT.today)
    try:
        byscope = {"CpN": [{"t": calD.close(dd[0]) * 60000, "o": 27.6, "h": 27.6, "l": 27.3, "c": 27.47, "v": 97125.0, "vw": 27.45, "n": 9}],
                   "CPN": [{"t": calD.close(dd[0]) * 60000, "o": 15.14, "h": 15.16, "l": 15.12, "c": 15.16, "v": 4019486.0, "vw": 15.15, "n": 9}]}
        _cs0.read = lambda size, scope, t0, t1, arch=None, root=None: rows_cols([r for r in byscope.get(scope, []) if t0 <= r["t"] < t1])
        recsE = [{"t": "CPN@" + dd[0], "label": "CPN", "holder": True, "labels": [["CPN", dd[0], dd[0]]], "first": 0, "last": 0, "splits": []},
                 {"t": "CpN@" + dd[0], "label": "CpN", "holder": True, "labels": [["CpN", dd[0], dd[2]]], "first": 0, "last": 2, "splits": []}]
        dq._load = lambda: {"dates": dd, "recs": recsE, "by_t": {m["t"]: m for m in recsE}}
        XT.today = lambda: "2026-01-02"
        chk("a security is its permanent id, its ticker exact: CpN@ reads Citigroup's preferred N and CPN@ Calpine - never one for the other",
            [x["c"] for x in day_rows("CpN@" + dd[0])] == [27.47] and [x["c"] for x in day_rows("CPN@" + dd[0])] == [15.16] and _rec(dq._load(), "CpN@" + dd[0])["label"] == "CpN")
    finally:
        _cs0.read, dq._load, XT.today = real_e
    try:
        label_stretches("ZZZ", "2020-01-01", "2020-02-01", fake)
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", False)
    except LookupError:
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", True)
    orig_ints, orig_umask = dq._ints, dq.umask
    try:
        def rec(t, first, vals):
            return {"t": t, "first": first, "last": first + len(vals) - 1, "_vals": vals, "splits": []}
        # (a) the selftest.js construction: T1 = 50,100,110,132,132 ; T2 = -,100,130,104,104
        ds = {"dates": [f"d{i}" for i in range(5)], "null": -1, "scales": {"px": 1},
              "recs": [rec("T1", 0, [50, 100, 110, 132, 132]), rec("T2", 1, [100, 130, 104, 104])]}
        dq._ints = lambda ds_, m, f: np.array(m["_vals"], dtype=np.int64)
        dq.umask = lambda ds_, m, kind, floor: np.ones(m["last"] - m["first"] + 1, dtype=bool)
        out = dict(group_index(ds, ["T1", "T2"], "sp500", 0))
        chk("d0 has ONE priced member -> no index (null, never a 1-stock average)", 0 not in out)
        chk("base 100 at d1 (first date with 2 contributors on the NEXT step), 120 at d2, 120 at d3, 120 at d4",
            out.get(1) == 100.0 and abs(out[2] - 120) < 1e-9 and abs(out[3] - 120) < 1e-9 and abs(out[4] - 120) < 1e-9)
        # (b) late joiner + a mid-history null in one member
        ds = {"dates": [f"d{i}" for i in range(6)], "null": -1, "scales": {"px": 1},
              "recs": [rec("A", 0, [10, 11, 12, 12, 13, 14]), rec("B", 0, [20, 22, 22, 24, -1, 30]), rec("C", 3, [5, 5, 6])]}
        out = dict(group_index(ds, ["A", "B", "C"], "sp500", 0))
        exp = {0: 100.0, 1: 110.0}
        exp[2] = exp[1] * (1 + (1 / 11 + 0) / 2); exp[3] = exp[2] * (1 + (0 + 2 / 22) / 2)
        exp[4] = exp[3] * (1 + (1 / 12 + 0) / 2); exp[5] = exp[4] * (1 + (1 / 13 + 1 / 5) / 2)   # d4: B null -> A,C ; d5: B's prev null -> A,C
        chk("late joiner + mid-history null: hand-computed compounding at every date", all(abs(out[k] - v) < 1e-9 for k, v in exp.items()) and len(out) == 6)
        chk("a single member -> no index at all", group_index(ds, ["A"], "sp500", 0) == [])
        cw = group_candles(ds, ["A", "B", "C"], "sp500", 0, "1D")
        chk("group candles are CLOSES ONLY: o/h/l/v/vw null, c present", all(c["o"] is None and c["h"] is None and c["v"] is None and c["c"] is not None for c in cw))
        # (c) THE BASE BAR IS EXACTLY 100 (2026-09-28): a group charted from a start date is rebased to 100 on its first served bar; these two
        # members' level on d5 (122.2061984880...) is one the old x / (x / 100) rebase returned as 99.99999999999999
        ds = {"dates": [f"d{i}" for i in range(6)], "null": -1, "scales": {"px": 1},
              "recs": [rec("A", 0, [171, 353, 328, 116, 239, 359]), rec("B", 0, [292, 370, 347, 83, 360, 56])]}
        lv = dict(group_index(ds, ["A", "B"], "sp500", 0))
        cs = group_candles(ds, ["A", "B"], "sp500", 0, "1D", base="d5")
        c3 = group_candles(ds, ["A", "B"], "sp500", 0, "1D", base="d3")
        cw4 = group_candles(ds, ["A", "B"], "sp500", 0, "1D", start="d4", base="d3")
        chk("a group's line carries its past and is 100.0 EXACTLY on its base close (2026-10-08: the past is read, never traded): based at d5 the bars d0 .. d5, d5 100.0, every bar the levels' ratio to d5's; based at d3 the same past, d3 100.0",
            lv[5] / (lv[5] / 100.0) != 100.0 and [c_["date"] for c_ in cs] == ["d0", "d1", "d2", "d3", "d4", "d5"] and cs[5]["c"] == 100.0
            and all(abs(c_["c"] - 100.0 * lv[i] / lv[5]) < 1e-9 for i, c_ in enumerate(cs))
            and [c_["date"] for c_ in c3] == ["d0", "d1", "d2", "d3", "d4", "d5"] and c3[3]["c"] == 100.0 and all(abs(c_["c"] - 100.0 * lv[i] / lv[3]) < 1e-9 for i, c_ in enumerate(c3)))
        chk("the window apart from the base: from d4 the bars of the line based at d3 - the same levels",
            [(c_["date"], c_["c"]) for c_ in cw4] == [(c_["date"], c_["c"]) for c_ in c3[4:]])
        # (d) BOUGHT AND HELD (2026-10-04): A doubles and returns, B flat, C leaves the universe on d2 and triples, D stops trading after d2
        # at half, E lists on d3 - held from d0: 100, 125, 137.5, 137.5, 137.5; the daily-rebalanced index on d2 reads 125 x (1 + (-0.5 + 0
        # - 0.5) / 3): C is out of the universe on d2, so its tripling never enters the daily average
        ds = {"dates": [f"d{i}" for i in range(5)], "null": -1, "scales": {"px": 1},
              "recs": [rec("A", 0, [10, 20, 10, 10, 10]), rec("B", 0, [50, 50, 50, 50, 50]), rec("C", 0, [10, 10, 30, 30, 30]),
                       rec("D", 0, [40, 40, 20]), rec("E", 3, [5, 6])]}
        dq.umask = lambda ds_, m, kind, floor: (np.array([True, True, False, False, False]) if (m["t"] == "C" and kind != "full")
                                                else np.ones(m["last"] - m["first"] + 1, dtype=bool))
        held = dict(group_index(ds, ["A", "B", "C", "D", "E"], "sp500", 0, hold=True))
        daily = dict(group_index(ds, ["A", "B", "C", "D", "E"], "sp500", 0))
        chk("bought and held: equal dollars on d0, then no trade - 100, 125, 137.5, 137.5, 137.5 (C held after it leaves the universe, D kept at its last close, E never bought)",
            [round(held[k], 9) for k in range(5)] == [100.0, 125.0, 137.5, 137.5, 137.5])
        chk("the daily-rebalanced index is a different line on the same members: 125 on d1, 125 x (1 + (-0.5 + 0 - 0.5) / 3) on d2",
            abs(daily[1] - 125.0) < 1e-9 and abs(daily[2] - 125.0 * (1 - 1.0 / 3)) < 1e-9)
        h1 = group_candles(ds, ["A", "B", "C", "D", "E"], "sp500", 0, "1D", base="d1", hold=True)
        chk("bought on the line's first day: from d1 the basket is bought at d1's closes - 100, 125, 125, 125; before it its past, the equal-weight index meeting it at 100 (d0: 100 x 100 / 125 = 80)",
            [(c_["date"], round(c_["c"], 9)) for c_ in h1] == [("d0", 80.0), ("d1", 100.0), ("d2", 125.0), ("d3", 125.0), ("d4", 125.0)])
    finally:
        dq._ints, dq.umask = orig_ints, orig_umask
    # ---- THE FORMING DAY, rigged ("today" faked to the day after the last settled session, the store's days and the feed's minutes faked,
    # nothing fetched or written): the session under way at the day's size, after the last day the store holds - the one read's rule
    import candle_store as _cs1
    import datetime as _dt
    calF = _cal()
    real_f = (XT.now, XT.today, globals()["_forming_rows"], dq._load, _cs1.read)
    stored = [{"t": calF.close("2026-08-18") * 60000, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.5, "v": 1e6, "vw": 10.4, "n": 1},
              {"t": calF.close("2026-08-19") * 60000, "o": 10.5, "h": 12.0, "l": 10.0, "c": 11.5, "v": 2e6, "vw": 11.2, "n": 1}]
    try:
        recF = {"t": "RIG", "label": "RIG", "holder": True, "labels": [["RIG", "2026-08-18", "2026-08-19"]], "first": 0, "last": 1, "splits": []}
        dq._load = lambda: {"dates": ["2026-08-18", "2026-08-19"], "by_t": {"RIG": recF}, "recs": [recF]}
        _cs1.read = lambda size, scope, t0, t1, arch=None, root=None: rows_cols([r for r in stored if t0 <= r["t"] < t1])
        XT.now = lambda: _dt.datetime(2026, 8, 20, 13, 0, 0, tzinfo=XT.ET)
        XT.today = lambda: "2026-08-20"
        ms = lambda k: (calF.open("2026-08-20") + 5 + 5 * k) * 60000              # 09:35, 09:40 exchange time
        globals()["_forming_rows"] = lambda t: [
            {"t": calF.open("2026-08-20") * 60000 - 60000, "o": 99.0, "h": 99.0, "l": 99.0, "c": 99.0, "v": 5e6, "vw": 99.0},   # a pre-market minute: not the session's
            {"t": ms(0), "o": 11.6, "h": 11.8, "l": 11.5, "c": 11.7, "v": 1e6, "vw": 11.65},
            {"t": ms(1), "o": 11.7, "h": 12.5, "l": 11.6, "c": 12.4, "v": 3e6, "vw": 12.10}]
        dl = day_rows("RIG")
        fb = dl[-1]
        chk("forming: the session under way rolled up from its regular-session minutes, after the store's last day (di None, forming)",
            len(dl) == 3 and fb.get("forming") is True and fb["di"] is None and fb["date"] == "2026-08-20" and fb["o"] == 11.6 and fb["h"] == 12.5 and fb["l"] == 11.5 and fb["c"] == 12.4)
        chk("forming: v in millions, vw volume-weighted", abs(fb["v"] - 4.0) < 1e-12 and abs(fb["vw"] - (11.65 * 1 + 12.10 * 3) / 4) < 1e-9)
        chk("forming: a bounded end excludes today", [x["date"] for x in day_rows("RIG", end="2026-08-19")] == ["2026-08-18", "2026-08-19"])
        stored.append({"t": calF.close("2026-08-20") * 60000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1})
        dl2 = day_rows("RIG")
        dq._load = lambda: {"dates": ["2026-08-18", "2026-08-19", "2026-08-20"], "by_t": {"RIG": dict(recF, last=2)}, "recs": [dict(recF, last=2)]}
        dl3 = day_rows("RIG")
        chk("forming: a store that already HOLDS today appends nothing - the held day is read (shown as forming until the dataset's calendar has it, then a day like any other)",
            len(dl2) == 3 and dl2[-1]["c"] == 1 and dl2[-1].get("forming") is True and len(dl3) == 3 and dl3[-1]["c"] == 1 and dl3[-1]["di"] == 2 and not dl3[-1].get("forming"))
        dq._load = lambda: {"dates": ["2026-08-18", "2026-08-19"], "by_t": {"RIG": recF}, "recs": [recF]}
        stored.pop()
        wk = period_candles(dl, "1W")
        chk("forming: folds into ITS OWN week (h = max, c = today's last, di None)", len(wk) == 1 and wk[-1]["h"] == 12.5 and wk[-1]["c"] == 12.4 and wk[-1]["di"] is None
            and wk[-1]["diStart"] == 0 and wk[-1]["date"] == "2026-08-20")
        globals()["_forming_rows"] = lambda t: []
        chk("forming: no regular-session minute yet -> no forming day (pre-market / closed)", [x["date"] for x in day_rows("RIG")] == ["2026-08-18", "2026-08-19"])
        # THE SETTLED READ (2026-10-05): forming=False never asks the feed, mid-session; the default still rolls today up
        asked = []
        globals()["_forming_rows"] = lambda t: asked.append(t) or [{"t": ms(0), "o": 11.6, "h": 11.8, "l": 11.5, "c": 11.7, "v": 1e6, "vw": 11.65}]
        live = candles("RIG", "1D")
        n_live = len(asked)
        sett = candles("RIG", "1D", forming=False)
        chk("the settled read: mid-session, forming=False asks the feed nothing and returns the settled days alone; the default asks once and appends today",
            n_live == 1 and len(asked) == 1 and [x["date"] for x in sett] == ["2026-08-18", "2026-08-19"] and live[-1].get("forming") is True)
    finally:
        XT.now, XT.today, dq._load, _cs1.read = real_f[0], real_f[1], real_f[3], real_f[4]
        globals()["_forming_rows"] = real_f[2]
    # Tue 2024-03-05), a minute's VWAP and volume varying; the chart's candles cut from the open; the swings' VWAP at 1h, 1D and 1W
    cal = _cal()
    rows_ = []
    for d in ("2024-03-04", "2024-03-05"):
        for j, t in enumerate(range(cal.open(d), cal.close(d))):
            rows_.append({"t": t * 60000, "o": 50 + j * 0.01, "h": 50.4 + j * 0.01, "l": 49.6 + j * 0.01, "c": 50.1 + j * 0.01, "v": 10 + (j % 4) * 5, "vw": 50.05 + j * 0.01})
    real_br = globals()["bars"]
    globals()["bars"] = lambda ticker, size, a, b, rth=True, progress=None: rows_cols([r for r in rows_ if a <= XT.wall(int(r["t"] // 60000))[:10] <= b])
    try:
        h1 = _intraday_build("T", "1h", "2024-03-04", "2024-03-05")   # the assembly itself (the kept candles are rigged below)
        w = lambda rs: sum(r["vw"] * r["v"] for r in rs) / sum(r["v"] for r in rs)
        day = lambda d: [r for r in rows_ if XT.wall(int(r["t"] // 60000))[:10] == d]
        chk("THE CHART'S HOUR CANDLES ARE THE ONE CUT: 7 a session, 09:30-10:30 first (t its start, tEnd its end), 15:30-16:00 last; their keys are the cut's",
            len(h1) == 14 and XT.wall(int(h1[0]["t"] // 60000))[11:] == "09:30" and XT.wall(int(h1[0]["tEnd"] // 60000))[11:] == "10:30"
            and XT.wall(int(h1[6]["t"] // 60000))[11:] == "15:30" and XT.wall(int(h1[6]["tEnd"] // 60000))[11:] == "16:00"
            and h1[0]["key"] == "2024-03-04#%d" % cal.open("2024-03-04") and minute_key(int(h1[0]["t"] // 60000) + 59, 60, False) == h1[0]["key"])
        chk("AN HOUR CANDLE'S VWAP = the volume-weighted VWAP of its 60 minutes (by hand)", abs(h1[0]["vw"] - w(day("2024-03-04")[:60])) < 1e-12)
    finally:
        globals()["bars"] = real_br
    dly_ = [{"date": "2024-03-04", "di": 0, "o": 10, "h": 11, "l": 9, "c": 10, "v": 2.0, "vw": 10.2}, {"date": "2024-03-05", "di": 1, "o": 10, "h": 10, "l": 10, "c": 10, "v": 0.0, "vw": None},
            {"date": "2024-03-06", "di": 2, "o": 10, "h": 12, "l": 10, "c": 11, "v": 6.0, "vw": 11.4}]
    wk_ = period_candles(dly_, "1W")
    chk("A WEEK'S VWAP = its days' VWAPs weighted by their volume; a day with no trades (no VWAP, no volume) counts for nothing",
        len(wk_) == 1 and abs(wk_[0]["vw"] - (10.2 * 2 + 11.4 * 6) / 8) < 1e-12)
    # THE REGULAR SESSION IS THE EXCHANGE'S: on an early close (2025-11-28, 13:00) the minutes from 13:00 are after-hours, not session -
    # through the one read (bars()), the candle store's rows given, nothing asked
    import candle_store as _cs
    real3 = (_cs.read, globals()["_held"], dq._load, XT.today)
    rows3 = [{"t": XT.et(d, hhmm) * 60000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}
             for d, hhmm in (("2025-11-26", "09:29"), ("2025-11-26", "09:30"), ("2025-11-26", "15:59"), ("2025-11-26", "16:00"), ("2025-11-28", "12:59"), ("2025-11-28", "13:00"), ("2025-11-28", "15:30"))]
    try:
        _cs.read = lambda size, scope, t0, t1, arch=None, root=None: rows_cols([r for r in rows3 if t0 <= r["t"] < t1])
        globals()["_held"] = lambda size, scope, a, b, progress=None: None
        dq._load = lambda: {"by_t": {"T": {"t": "T", "label": "T", "holder": True, "labels": [["T", "2025-11-26", "2025-11-28"]], "splits": []}}}
        XT.today = lambda: "2026-01-02"
        kept = [XT.wall(int(t // 60000)) for t in bars("T", "1minute", "2025-11-26", "2025-11-28", rth=True)["t"]]
        allk = [XT.wall(int(t // 60000)) for t in bars("T", "1minute", "2025-11-26", "2025-11-28", rth=False)["t"]]
    finally:
        _cs.read, dq._load, XT.today = real3[0], real3[2], real3[3]
        globals()["_held"] = real3[1]
    chk("THE REGULAR SESSION IS THE CALENDAR'S: 09:30 and 15:59 kept, 09:29 and 16:00 dropped; on the early close 12:59 kept, 13:00 and 15:30 (after-hours) dropped; extended hours keep all seven",
        kept == ["2025-11-26 09:30", "2025-11-26 15:59", "2025-11-28 12:59"] and len(allk) == 7)
    # A READER ASKS ONLY WHAT IS MISSING (2026-10-08): asking again is the data worker's - a chart never waits on a periodic check
    import ingest as _ing
    seen_k = []
    real_cw, real_sc = _ing.candle_work, _ing.sync_candles
    try:
        _ing.candle_work = lambda size, st, *a, **k: seen_k.append(k.get("kinds")) or [("X", "2025-01-02", "2025-01-02")]
        _ing.sync_candles = lambda size, st, **k: seen_k.append(k.get("kinds")) or {}
        _held("1minute", "X", "2025-01-02", "2025-01-03")
    finally:
        _ing.candle_work, _ing.sync_candles = real_cw, real_sc
    chk("a reader asks only what is missing: the on-demand ask names the missing kind alone, never the periodic re-check", seen_k == [("missing",), ("missing",)])
    # READING ONE SERIES AT ANOTHER'S CANDLES (2026-10-06): a week is known at its last session's close, a day at its close
    cal_ = _cal()
    wk1 = [d for d in cal_.dates if "2025-11-17" <= d <= "2025-11-21"]                  # Mon .. Fri
    wk2 = [d for d in cal_.dates if "2025-11-24" <= d <= "2025-11-28"]                  # Thanksgiving week: Mon, Tue, Wed, (Thu shut), Fri half day
    days_ = [{"date": d} for d in wk1 + wk2]
    weeks_ = [{"date": wk1[-1]}, {"date": wk2[-1]}]
    chk("known_index: a weekly value is known from its week's last close - Mon..Thu read nothing of a week not over, Friday reads its own week; the next week's days read the week before until its own last session (the half-day Friday)",
        known_index(weeks_, "1W", days_, "1D") == [None, None, None, None, 0, 0, 0, 0, 1])
    hours_ = [{"t": cal_.open(wk1[0]) * 60000, "tEnd": (cal_.open(wk1[0]) + 60) * 60000}, {"t": (cal_.close(wk1[0]) - 30) * 60000, "tEnd": cal_.close(wk1[0]) * 60000}]
    chk("known_index: an hour candle reads the day before until the session's last candle, which ends at its close and reads its own day",
        known_index(days_[:2], "1D", hours_, "60m") == [None, 0])
    # ONE SESSION OF A BASKET, MINUTE BY MINUTE (2026-10-07): minutes 0..5; A from 10, B from 20 (their last prices before the session)
    mA, mB = [(1, 11.0), (4, 9.0)], [(2, 22.0), (3, 24.0)]
    ew = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB}, 0, 5, lvl_prev=200.0)
    chk("a basket's minute, equal-weight: 200 x the mean of price / its last close - 200, 210, 220, 230, 210 - ending at the last minute a member traded (4), nothing past it",
        [(m, round(v, 9)) for m, v in ew] == [(0, 200.0), (1, 210.0), (2, 220.0), (3, 230.0), (4, 210.0)])
    ew2 = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB + [(5, 99.0)]}, 0, 5, lvl_prev=200.0)
    chk("...nothing after a minute reaches it: B's price at minute 5 changes minute 5 alone", ew2[:5] == ew and len(ew2) == 6)
    ho = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB}, 0, 5, base={"A": 5.0, "B": 40.0}, close_level=123.0)
    chk("bought and held: 100 x the mean of price / purchase price (A bought at 5, B at 40) - 125, 135, 137.5, 140, 120 - and the session's last minute the daily point, given",
        [(m, round(v, 9)) for m, v in ho] == [(0, 125.0), (1, 135.0), (2, 137.5), (3, 140.0), (4, 120.0), (5, 123.0)])
    chk("equal-weight with fewer than 2 members priced at the last close: no value (the daily rule)",
        basket_session(["A", "B"], {"A": 10.0}, {"A": mA}, 0, 5, lvl_prev=200.0) == [])
    cm = minute_candles([{"t": m * 60000, "c": float(v)} for m, v in zip(range(cal_.open(wk1[0]), cal_.open(wk1[0]) + 30), range(30))], 15, closes_only=True)
    chk("the one minute assembler, closes only: two 15-minute candles, each its last minute's close, no open, high, low or volume",
        [(c_["c"], c_["o"], c_["h"], c_["v"]) for c_ in cm] == [(14.0, None, None, None), (29.0, None, None, None)])
    # THE COLUMN ASSEMBLER KEEPS THE REDUCER'S RULE (2026-10-08 - the seam between assemble and Running): every minute from 04:00 to 20:00
    # of a full session, Thanksgiving's early close and the day before, with gaps in every field (no open, no VWAP, no volume, zero volume)
    # - at every size, with and without the pooled extended hours and closes only, assemble() equals bucket_ohlc keyed by minute_key
    days3 = ["2025-11-26", "2025-11-28", "2025-12-01"]
    rows4 = []
    for j, m in enumerate(m for d in days3 for m in range(cal_.parts(d)[0], cal_.parts(d)[3])):
        r = {"t": m * 60000, "o": 50 + (j % 17) * 0.01, "h": 50.5 + (j % 23) * 0.01, "l": 49.5 - (j % 7) * 0.01, "c": 50.1 + (j % 13) * 0.01, "v": float(j % 9), "vw": 50.0 + (j % 11) * 0.01}
        if j % 31 == 0:
            r["o"] = None
        if j % 37 == 0:
            r["vw"] = None
        if j % 41 == 0:
            r["v"] = None
        rows4.append(r)
    okk = True
    for n_ in (1, 5, 15, 60, 120, 240):
        for col_ in (False, True):
            for co_ in (False, True):
                rr = [dict(r, o=r["c"], h=r["c"], l=r["c"]) for r in rows4 if r.get("c") is not None] if co_ else rows4
                want = bucket_ohlc(rr, lambda r: minute_key(int(r["t"] // 60000), n_, col_))
                got = assemble(rows_cols(rows4), n_, collapse=col_, closes_only=co_)
                same = len(want) == len(got) and all(w_["key"] == g_["key"] and (co_ or all(
                    (w_[k] is None and g_[k] is None) or (w_[k] is not None and g_[k] is not None and abs(w_[k] - g_[k]) <= 1e-9 * max(1.0, abs(w_[k]))) for k in ("o", "h", "l", "c", "v", "vw")))
                    and (not co_ or (g_["c"] == w_["c"] and g_["o"] is None and g_["vw"] is None)) for w_, g_ in zip(want, got))
                okk = okk and same
    chk("the column assembler keeps the reducer's rule: three days pre-market to after-hours (an early close), gaps in every field, at 1, 5, 15, 60, 120 and 240 minutes, pooled or not, closes only or not - candle for candle the old reducer's", okk)
    # FINISHED SESSIONS KEPT (2026-10-07): three sessions of minutes, "today" the third - the kept part and today's joined equal one build of
    # the whole window; asked again, nothing is built for the finished part; a month written again (another version) builds it again
    real = (globals()["bars"], globals()["_intra_version"], XT.today)
    builds, ver = [], ["v1"]
    try:
        globals()["bars"] = lambda t, size, a, b, rth=True, progress=None: (builds.append((a, b)) or rows_cols([{"t": m * 60000, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10.0, "vw": 1.2}
                                                                                                          for d in days3 if a <= d <= b for m in range(cal_.open(d), cal_.close(d), 7)]))
        globals()["_intra_version"] = lambda t, a, b: (ver[0],)
        XT.today = lambda: days3[2]
        _INTRA.clear()
        whole = _intraday_build("RIG", "1h", days3[0], days3[2])
        first = intraday_candles("RIG", "1h", days3[0], days3[2])
        b1 = list(builds); builds.clear()
        again = intraday_candles("RIG", "1h", days3[0], days3[2])
        b2 = list(builds); builds.clear()
        ver[0] = "v2"
        intraday_candles("RIG", "1h", days3[0], days3[2])
        b3 = list(builds)
        chk("finished sessions kept: the kept part and today's built fresh join into one build of the whole window, candle for candle",
            first == whole and again == whole and len(whole) > 10)
        chk("...the first ask builds the finished part and today; asked again only today is built; a reply kept since (another version) builds the finished part again",
            b1[1:] == [(days3[0], days3[1]), (days3[2], days3[2])] and b2 == [(days3[2], days3[2])] and b3 == [(days3[0], days3[1]), (days3[2], days3[2])])
    finally:
        globals()["bars"], globals()["_intra_version"], XT.today = real
        _INTRA.clear()
    # THE KEPT CANDLES' STAMP IS WHAT THEY ARE BUILT FROM (2026-10-07): the dataset rebuilt with the same facts keeps it; a split recorded,
    # a label changed, a reply kept in the archive (its pack grew) each make another version
    import tempfile
    import paths as _paths
    real_v = (dq._load, _paths.ARCHIVE)
    rec_ = {"t": "RIG", "label": "RIG", "holder": True, "labels": [["RIG", "2024-01-02", "2026-12-31"]], "splits": []}
    try:
        _paths.ARCHIVE = Path(tempfile.mkdtemp(prefix="orchard-stamp-"))
        pk_ = arc.path_of("1minute", "RIG")
        pk_.parent.mkdir(parents=True, exist_ok=True)
        pk_.write_bytes(b"x" * 100)
        vs_ = []
        for mt_, r_ in ((1.0, rec_), (2.0, dict(rec_)), (3.0, dict(rec_, splits=[["2025-02-03", 2.0]])),
                        (4.0, dict(rec_, labels=[["OLD", "2024-01-02", "2025-01-31"], ["RIG", "2025-02-03", "2026-12-31"]])), (5.0, rec_)):
            dq._load = lambda r_=r_, mt_=mt_: {"by_t": {"RIG": r_}, "mtime": mt_}
            if mt_ == 5.0:
                pk_.write_bytes(b"x" * 140)
            vs_.append(_intra_version("RIG", "2025-01-02", "2025-02-28"))
    finally:
        dq._load, _paths.ARCHIVE = real_v
    chk("THE KEPT CANDLES' STAMP IS WHAT THEY ARE BUILT FROM: the dataset rebuilt with the same facts keeps it; a split recorded, a label changed, a reply kept in the archive each change it",
        vs_[0] == vs_[1] and len({vs_[0], vs_[2], vs_[3], vs_[4]}) == 4)
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":   # smoke, or --test for the rigged group-index cases
    import sys
    if "--test" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    tk = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    for r in DAILY_RES:
        cs = candles(tk, r, start="2026-01-01", end="2026-08-14")
        print(f"{tk} {r}: {len(cs)} candles" + (f"  last={cs[-1]}" if cs else ""))
