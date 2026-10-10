"""The ONE candle service: OHLCV+VWAP at any resolution, computed on the server.

[[server-computes-client-renders]] applied to candles. The browser asks for (ticker, window,
resolution) and receives bars already bucketed at that resolution; it renders whatever it gets and
aggregates NOTHING. This replaces the browser's four render forks (intraday / daily / weekly-monthly
/ sectors), each of which re-sourced and re-bucketed candles differently — the divergence that let
bugs live in one fork while another looked fine.

ONE ACCESSOR FOR EVERY SIZE (2026-10-11: a candle is one concept; its size is only a parameter value): rows() builds a
security's candles of any size from the candle store (every stored candle the same row: its start and end in nanoseconds, its numbers)
- each candle from the largest stored candles that lie inside it and are held for its days, the session under way from the feed - and
candles() hands them on as the same dict at every size. The group lines (group_candles, closes_candles, period_candles) and the
engine's minute assembler (assemble) are still their own until steps 4 and 8 move them onto it.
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


SESSION = (False, True, False)                       # the parts of a trading day a candle may lie in (pre-market, session, after-hours)
EVERY_PART = (True, True, True)
FLOW_SIZE = "1m"                                     # money flow is a minute's (each minute's money-flow multiplier x its volume): the candles it is summed from


def parts_of_eth(eth):
    """The page's extended-hours switch as (the parts of a trading day a candle may lie in, pooled): "0" the session alone; "1" every
    part; "collapse" every part, the pre-market and the after-hours each one candle a day."""
    if eth == "collapse":
        return EVERY_PART, True
    return (EVERY_PART if eth == "1" else SESSION), False


def _order(cal, size, held):
    """The stored sizes whose candles lie inside candles of `size` (exchange_time.nests), the largest first: a size the others lie
    inside comes before them."""
    inside = [r for r in held if XT.nests(cal, r, size)]
    return sorted(inside, key=lambda r: sum(1 for q in inside if q != r and XT.nests(cal, q, r)), reverse=True)


_MARKET_DAYS = {}                                    # size -> (the whole-market state's held sessions, their calendar indexes)


def _held_days(size, scope, cal):
    """The calendar indexes of the sessions the store's record of `size` holds for `scope`: a record kept as whole-market replies holds
    a session for every security once its reply is held (one that did not trade then has no candle in it)."""
    import candle_store as cs
    if cs.market(size):
        held = cs.market_state(size)["held"]                  # the store's state, the same object while its file is unchanged
        got = _MARKET_DAYS.get(size)
        if got is None or got[0] is not held:
            got = _MARKET_DAYS[size] = (held, frozenset(cal.index(d) for d in held if cal.has(d)))
        return got[1]
    held = arc.held(cs.archive_size(size), scope)
    return {cal.index(d) for d in held if cal.has(d)}


def _empty_rows(flow=False):
    out = {"start": np.empty(0, dtype=np.int64), "end": np.empty(0, dtype=np.int64), "fed": np.empty(0, dtype=bool)}
    for f in ("o", "h", "l", "c", "v", "vw", "n") + (("mfv", "lit") if flow else ()):
        out[f] = np.empty(0)
    return out


def _gather(sid, size, k0, k1, live, cal, ds, progress=None):
    """A security's stored candles for the trading days k0..k1 (calendar indexes), the best that exists for each day: the candles of the
    largest stored size that lie inside candles of `size` where that record holds the day, a smaller one's where it does not; the
    session under way from the feed (`live`, a security that carries its ticker today). Under the names it carried (label_stretches), as
    traded. Columns {start, end, o h l c v vw n, fed}, in time order."""
    import candle_store as cs
    order = _order(cal, size, cs.sizes())
    parts = []
    m = _rec(ds, sid)
    today = XT.today()
    for lab, a, b in label_stretches(sid, cal.dates[k0], cal.dates[k1], ds):
        scope = lab.replace("-", ".")
        lo = k0 if a is None else max(k0, bisect.bisect_left(cal.dates, a))
        hi = k1 if b is None else min(k1, bisect.bisect_right(cal.dates, b) - 1)
        days = set(range(lo, hi + 1))
        for r in order:
            if not days:
                break
            if not cs.market(r):
                _held(cs.archive_size(r), scope, cal.dates[min(days)], cal.dates[max(days)], progress)   # ask only what the archive lacks
            cs.refresh(r, scope)
            have = _held_days(r, scope, cal) & days
            if not have:
                continue
            pre, _op, _cl, post = XT.day_parts(cal)
            got = cs.read(r, scope, int(pre[min(have)]), int(post[max(have)]))
            keep = np.isin(XT.days_of(cal, got["start"]), np.fromiter(have, dtype=np.int64))
            parts.append(dict({k: v[keep] for k, v in got.items()}, fed=np.zeros(int(keep.sum()), dtype=bool)))
            days -= have
        if live and days and cal.has(today) and cal.index(today) in days and m is not None and dq.ticker_now(m) == lab:
            feed = _forming_rows(lab)
            if feed:
                got = cs.columns(cs.encode(feed, FLOW_SIZE, "the feed %s" % lab, cal))
                keep = XT.days_of(cal, got["start"]) == cal.index(today)
                parts.append(dict({k: v[keep] for k, v in got.items()}, fed=np.ones(int(keep.sum()), dtype=bool)))
    parts = [p for p in parts if len(p["start"])]
    if not parts:
        return _empty_rows()
    out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    order_ = np.argsort(out["start"], kind="stable")
    return {k: v[order_] for k, v in out.items()}


def _keys(cal, start, end, size, parts, pool):
    """Each stored candle's place: (the candle of `size` it lies in - start, end - and whether it is kept). A stored candle that lies
    inside one part of its trading day is kept only when that part is; one spanning parts (a whole trading day) always. `pool`: a
    stored candle inside the pre-market or the after-hours belongs to that part's one candle of the day."""
    pre, op, cl, post = XT.day_parts(cal)
    k = np.clip(XT.days_of(cal, start), 0, None)
    in_pre, in_post = end <= op[k], start >= cl[k]
    in_ses = (start >= op[k]) & (end <= cl[k])
    keep = np.where(in_pre, parts[0], np.where(in_post, parts[2], np.where(in_ses, parts[1], True)))
    s, e = XT.span_many(cal, start, size)
    if pool:
        s = np.where(in_pre, pre[k], np.where(in_post, cl[k], s))
        e = np.where(in_pre, op[k], np.where(in_post, post[k], e))
    return s, e, keep & (s >= 0)


def rows(sid, size, t0=None, t1=None, parts=SESSION, pool=False, flow=False, live=True, progress=None):
    """THE ONE ACCESSOR (2026-10-11: a candle is one concept at every size; its size is only a parameter value): a security's
    candles of `size` overlapping the moments [t0, t1) (nanoseconds; None = open), each built whole from the stored candles that lie
    inside it - the largest stored size whose record holds the day first (a week from its 1-day candles, today from its minutes while no
    1-day candle of it is held), the session under way from the feed (`live`) - under the names the security carried, its splits applied
    (before a split's first session prices x factor, volume / factor), the parts of the trading day `parts` allows (`pool`: the
    pre-market and the after-hours one candle each a day). Each candle by THE ONE REDUCER's rule: the first open, the highest high, the
    lowest low, the last close, the volume and trades summed, the VWAP weighted by volume over the candles that carry one (none when none
    does); a stored candle with no open, high, low or close is passed over. Columns {start, end (nanoseconds), o h l c, v (shares), vw,
    n, fed (a candle holding the feed's minutes)}; `flow`: also mfv, lit (shares) - the money-flow volume and the volume of the candle's
    own minutes (FLOW_SIZE) with a range, NaN where it has none."""
    cal = _cal()
    ds = dq._load()
    if _rec(ds, sid) is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    pre, op, cl, post = XT.day_parts(cal)
    t0 = 0 if t0 is None else int(t0)
    t1 = int(post[-1]) if t1 is None else int(t1)
    k0 = int(np.searchsorted(post, t0, side="right"))
    k1 = int(np.searchsorted(pre, t1, side="left")) - 1
    if k1 < k0:
        return _empty_rows(flow)
    a = XT.span(cal, max(t0, int(pre[k0])), size)            # the candles overlapping the stretch, each read whole
    z = XT.span(cal, min(t1, int(post[k1])) - 1, size)
    if a is not None:
        k0 = min(k0, int(XT.days_of(cal, [a[0]])[0]))
    if z is not None:
        k1 = max(k1, int(XT.days_of(cal, [z[1] - 1])[0]))
    k1 = min(k1, bisect.bisect_right(cal.dates, XT.today()) - 1)   # no candle exists after today
    if k1 < k0:
        return _empty_rows(flow)
    got = _gather(sid, size, k0, k1, live, cal, ds, progress)
    if not len(got["start"]):
        return _empty_rows(flow)
    marks = _split_marks(sid, ds)
    if marks:
        f = np.ones(len(got["start"]))
        for tm, fac in marks:
            f[got["start"] < tm] *= fac
        for k in ("o", "h", "l", "c", "vw"):
            got[k] = got[k] * f
        got["v"] = got["v"] / f
    broken = ~np.isnan(got["c"]) & (np.isnan(got["o"]) | np.isnan(got["h"]) | np.isnan(got["l"]))
    if broken.any():                                         # THE DATA'S OWN LAW at every size: a close comes with its open, high and low (0 of 488 million stored rows break it)
        k = int(np.flatnonzero(broken)[0])
        raise ValueError("%s %s: a close without its open, high or low - never a flat candle" % (sid, XT.wall_ns(int(got["start"][k]))))
    s, e, keep = _keys(cal, got["start"], got["end"], size, parts, pool)
    keep &= ~np.isnan(got["c"])                              # a stored candle with no close is no candle
    keep &= (e > t0) & (s < t1)
    idx = np.flatnonzero(keep)
    if not len(idx):
        return _empty_rows(flow)
    S, E = s[idx], e[idx]
    first = np.flatnonzero(np.r_[True, S[1:] != S[:-1]])
    last = np.r_[first[1:], len(idx)] - 1
    v = np.nan_to_num(got["v"][idx], nan=0.0)
    vw = got["vw"][idx]
    hasw = ~np.isnan(vw) & (v > 0)
    wsum = np.add.reduceat(np.where(hasw, vw * v, 0.0), first)
    wvol = np.add.reduceat(np.where(hasw, v, 0.0), first)
    out = {"start": S[first], "end": E[first], "o": got["o"][idx][first], "c": got["c"][idx][last],
           "h": np.maximum.reduceat(got["h"][idx], first), "l": np.minimum.reduceat(got["l"][idx], first),
           "v": np.add.reduceat(v, first), "vw": np.where(wvol > 0, wsum / np.where(wvol > 0, wvol, 1.0), np.nan),
           "n": np.add.reduceat(np.nan_to_num(got["n"][idx], nan=0.0), first), "fed": np.maximum.reduceat(got["fed"][idx].astype(np.int8), first) > 0}
    if flow:
        fl = _gather(sid, FLOW_SIZE, k0, k1, live, cal, ds, progress)   # the candle's own minutes, whichever stored candles built its prices
        if marks and len(fl["start"]):
            f = np.ones(len(fl["start"]))
            for tm, fac in marks:
                f[fl["start"] < tm] *= fac
            for k in ("o", "h", "l", "c"):
                fl[k] = fl[k] * f
            fl["v"] = fl["v"] / f
        fs, _fe, fkeep = _keys(cal, fl["start"], fl["end"], size, parts, pool)
        h_, l_, c_, v_ = fl["h"], fl["l"], fl["c"], fl["v"]
        fm = fkeep & ~(np.isnan(h_) | np.isnan(l_) | np.isnan(c_) | np.isnan(v_)) & (v_ > 0) & (h_ > l_)
        at = np.searchsorted(out["start"], fs[fm])
        ok = (at < len(out["start"])) & (out["start"][np.clip(at, 0, len(out["start"]) - 1)] == fs[fm])
        mfm = ((c_[fm] - l_[fm]) - (h_[fm] - c_[fm])) / (h_[fm] - l_[fm]) * v_[fm]
        n_ = len(out["start"])
        mfv = np.bincount(at[ok], weights=mfm[ok], minlength=n_)
        lit = np.bincount(at[ok], weights=v_[fm][ok], minlength=n_)
        has = np.bincount(at[ok], minlength=n_) > 0
        out["mfv"], out["lit"] = np.where(has, mfv, np.nan), np.where(has, lit, np.nan)
    return out


def candles(ticker, res="1D", t0=None, t1=None, eth="0", flow=False, progress=None, own=None, forming=True):
    """A SECURITY'S CANDLES OF ANY SIZE for the chart, the indicators, the engine (2026-10-11: one path for every size): the one
    accessor's candles over the moments [t0, t1) (nanoseconds; None = open) as dicts, the same at every size - t, tEnd (start and end,
    the chart's epoch-ms), key (its start), date / dateStart (the trading day it ends / starts in), di / diStart (their index in the
    dataset's calendar, None where it has none), o h l c, v (millions of shares - the candle service's one unit), vw, n, label, forming
    (a candle holding the session under way's minutes from the feed); `flow`: mfv, lit (millions) and offExchFrac (1 - lit / v: the
    off-exchange share). eth: the parts of the trading day (parts_of_eth). forming=False: THE SETTLED READ - never the feed, and only the
    candles whose last trading day the dataset's calendar holds (the engine, the trader and the picks decide on these alone).
    own=rspy|rall|rclu|rpair: the security's OWN-MOVES path under that lens (comove.py) - closes-only candles carrying its raw volume."""
    cal = _cal()
    if own is not None:
        import comove                                          # (comove imports this module: resolved lazily, never at import time)
        d0 = cal.dates[int(XT.days_of(cal, [t0])[0])] if t0 is not None else None
        d1 = cal.dates[int(XT.days_of(cal, [t1 - 1])[0])] if t1 is not None else None
        out = comove.own_candles(ticker, own, res, d0, d1, progress)
        if flow and out:
            raw = {c["date"]: c for c in candles(ticker, res, t0, t1, eth, True, progress, forming=False)}
            for c in out:
                r = raw.get(c["date"]) or {}
                c["mfv"], c["lit"], c["offExchFrac"] = r.get("mfv"), r.get("lit"), r.get("offExchFrac")
        return out
    parts, pool = parts_of_eth(eth)
    cols = rows(ticker, res, t0, t1, parts, pool, flow, live=forming, progress=progress)
    di = _day_index()
    ks_ = XT.days_of(cal, cols["start"])
    ke_ = XT.days_of(cal, cols["end"] - 1)
    pre, _op, _cl, post = XT.day_parts(cal)
    whole = ((cols["start"] == pre[ks_]) & (cols["end"] == post[ke_])).tolist()   # a candle of whole trading days is named by its last day's date
    ks, ke = ks_.tolist(), ke_.tolist()
    st_ns, t_, te_ = cols["start"].tolist(), (cols["start"] // 1_000_000).tolist(), (cols["end"] // 1_000_000).tolist()
    o_, h_, l_, c_, vw_ = (cols[k].tolist() for k in ("o", "h", "l", "c", "vw"))
    v_, n_, fed = (cols["v"] / 1e6).tolist(), cols["n"].astype(np.int64).tolist(), cols["fed"].tolist()
    if flow:
        mf_, li_ = cols["mfv"].tolist(), cols["lit"].tolist()
    dates = cal.dates
    out = []
    for j in range(len(t_)):
        d0, d1 = dates[ks[j]], dates[ke[j]]
        vw = vw_[j]
        c = {"t": t_[j], "tEnd": te_[j], "key": t_[j], "date": d1, "dateStart": d0, "di": di.get(d1), "diStart": di.get(d0),
             "o": o_[j], "h": h_[j], "l": l_[j], "c": c_[j], "v": v_[j], "vw": None if vw != vw else vw, "n": n_[j],
             "label": d1 if whole[j] else XT.wall_ns(st_ns[j])[5:16]}   # one inside a trading day: the moment it starts (month-day hour:minute)
        if fed[j]:
            c["forming"] = True
        if flow:
            mf, li = mf_[j], li_[j]
            c["mfv"], c["lit"] = (None, None) if li != li else (mf / 1e6, li / 1e6)
            c["offExchFrac"] = None if (li != li or not c["v"]) else max(0.0, 1.0 - min(1.0, (li / 1e6) / c["v"]))
        out.append(c)
    if not forming:
        out = [c for c in out if c["di"] is not None]
    return out


def session_flow(ticker, start, end, rth=True, progress=None):
    """A SECURITY's money flow per trading day over the dates [start, end]: [{d, mfv, vol}] - each day's candle's flow (rows() with flow:
    the money-flow volume and the volume of its own minutes), the security's splits applied. Dates come in (the treemap's measures)."""
    t0, t1 = XT.stretch(_cal(), start, end)
    out = []
    for c in candles(ticker, "1D", t0, t1, "0" if rth else "1", True, progress, forming=False):
        if c.get("lit") is not None:
            out.append({"d": c["date"], "mfv": c["mfv"] * 1e6, "vol": c["lit"] * 1e6})
    return out


def _split_marks(sid, ds=None):
    """The security's splits as [(the moment its first session's trading day begins - nanoseconds, factor)] - from its dataset record
    (build_dataset). An id the dataset lacks is refused (label_stretches)."""
    m = (ds or dq._load())["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    cal = _cal()
    return [(XT.stretch(cal, first, None)[0], float(f)) for first, f in (m.get("splits") or [])]


def _cal():
    return XT.Calendar.xnys()


_DI = {}


def _day_index():
    """{date: its index in the dataset's calendar}, kept while the dataset is the same object."""
    dates = dq._load()["dates"]
    if _DI.get("of") is not dates:
        _DI["of"], _DI["map"] = dates, {d: k for k, d in enumerate(dates)}
    return _DI["map"]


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
        a_, b_ = XT.stretch(cal, sess[0], sess[-1])
        cols = rows(t, "1m", a_, b_, SESSION)                    # the regular session's: every minute is inside one
        m_ = cols["start"] // (60 * XT.NS)                       # STEP 8 OWES THIS: the basket line still counts in whole minutes (basket_session)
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
    cal = _cal()
    out = [_stamp(b, cal) for b in bars] if res == "1D" else period_candles(bars, res, closes_only=True)   # THE ONE PERIOD ASSEMBLER, for a closes-only series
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
            c["t"], c["tEnd"] = c["t"] * 60000, c.pop("t_end") * 60000   # STEP 8 OWES THIS: the group line still counts in whole minutes (counted marks)
            c["key"] = c["t"]
            c["label"] = XT.wall_ns(c["t"] * 1_000_000)[5:16]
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


def label_stretches(sid, start, end, ds=None):
    """A security (its permanent id) + a date range -> [(the ticker Polygon knows it by, from, to)], in time order: the record's
    `labels` (build_dataset: the ticker the security carried, and when) clipped to the range. A security's candles begin on its first day
    in the data (2026-10-11: nothing before it exists in our world - a read with no start asked Polygon for every day back to 2000); the
    last label of a security that HOLDS its ticker runs on past the dataset's last session (today's candles are its own); one whose
    ticker another took does not. An id the dataset lacks is refused - a ticker is never read in its place (2026-10-08)."""
    ds = ds or dq._load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    out = []
    labels = m["labels"]; holds = bool(m.get("holder"))
    for k, (lab, a, b) in enumerate(labels):
        hi = None if (holds and k == len(labels) - 1) else b     # the holder's last label is open to the right
        s_ = start if (start is not None and start > a) else a
        e_ = end if (hi is None or (end is not None and end < hi)) else hi
        if s_ is not None and e_ is not None and s_ > e_:
            continue
        out.append((lab, s_, e_))
    return out


# ---------------------------------------------------------------- A SECURITY'S MINUTES - the one door (2026-10-02)


FIELDS = ("o", "h", "l", "c", "v", "vw", "n")
_ASKING = {}                                    # (size, scope) -> the lock its on-demand asks are made under: two requests for one cold name ask once
_ASKING_GUARD = threading.Lock()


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
    cal = _cal()
    for c in out:
        sp = spans[c["key"]]
        c["dateStart"], c["date"], c["diStart"], c["di"] = sp[0], sp[1], sp[2], sp[3]
        _stamp(c, cal)
        if closes_only:
            c["o"] = c["h"] = c["l"] = c["v"] = c["vw"] = None
    return out


def _stamp(c, cal):
    """A candle named by its trading days (dateStart .. date) given the one shape every candle has: t, tEnd (its start and end - the
    chart's epoch-ms) and key (its start)."""
    t0, t1 = XT.stretch(cal, c.get("dateStart") or c["date"], c["date"])
    c["t"], c["tEnd"] = t0 // 1_000_000, t1 // 1_000_000
    c["key"] = c["t"]
    return c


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


def _accessor_selftest(chk):
    """THE ONE ACCESSOR on a world built by hand (2026-10-11): a temporary archive and store, Polygon's replies written as it sends
    them, the dataset faked - rows() and candles() read it through every real step. Answers worked out by hand."""
    import json
    import tempfile
    import candle_store as cs
    import paths as _p
    cal = _cal()
    td = Path(tempfile.mkdtemp(prefix="orchard-accessor-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.today, XT.now, globals()["_forming_rows"])
    week = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]
    one = XT.span(cal, XT.parts_ns(cal, week[0])[1], "1m")
    M1 = one[1] - one[0]                                      # a minute, as the one cut measures it
    MS = 1_000_000

    def session(day, base, scope_rows=None):                  # a session's minutes: a cent up a minute from base, volume 100 + k, VWAP inside
        _pre, op, cl, _post = XT.parts_ns(cal, day)
        out, k, t = [], 0, op
        while t < cl:
            o = round(base + 0.01 * k, 6)
            out.append({"t": t // MS, "o": o, "h": round(o + 0.02, 6), "l": round(o - 0.02, 6), "c": round(o + 0.01, 6), "v": 100.0 + k, "vw": round(o + 0.005, 6), "n": 2})
            t += M1
            k += 1
        return out

    def bar(day, hhmm, c, h=None):                           # one minute at a wall-clock time
        return {"t": XT.ns_et(day, hhmm) // MS, "o": c, "h": (c + 0.5) if h is None else h, "l": c - 0.5, "c": c, "v": 10.0, "vw": c, "n": 1}

    def rep(size, scope, frm, to, results):
        t = (arc.settled_at(XT.session_on_or_before(to, cal), cal) + 1) * 60 + 7 * 24 * 3600   # asked a week after its last session: every one it covers settled
        return {"size": size, "scope": scope, "url": "rig", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": results}).encode()]}

    def official(T, day, i):                                   # Polygon's day record: numbers of its own (the auctions, the full volume)
        return {"T": T, "t": XT.parts_ns(cal, day)[2] // MS, "o": 50.0 + i, "h": 60.0 + i, "l": 40.0 + i, "c": 55.0 + i, "v": 1_000_000.0 + i, "vw": 52.0 + i, "n": 1000}

    def by_hand(rs):                                           # the reducer's rule over Polygon dicts
        v = sum(r["v"] for r in rs)
        return (rs[0]["o"], max(r["h"] for r in rs), min(r["l"] for r in rs), rs[-1]["c"], v / 1e6, sum(r["vw"] * r["v"] for r in rs) / v)

    def vals(c):
        return (c["o"], c["h"], c["l"], c["c"], c["v"], c["vw"])

    def near(a, b):
        return len(a) == len(b) and all(abs(x - y) <= 1e-9 * max(1.0, abs(y)) for x, y in zip(a, b))
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        globals()["_held"] = lambda size, scope, a, b, progress=None: None     # nothing asked of Polygon: the world is what was written
        fri = session(week[4], 70.0)
        days_t = [session(d, 30.0 + 2 * i) for i, d in enumerate(week[:4])]
        early_late = [bar(week[0], "03:59", 29.0), bar(week[0], "20:05", 31.0)]   # inside the trading day, outside the session
        arc.add(rep("1minute", "T", "2024-03-01", "2024-03-31", sorted(sum(days_t, []) + fri + early_late, key=lambda r: r["t"])))
        for i, d in enumerate(week[:4]):                       # the whole market's day records Monday to Thursday; Friday's not yet held
            arc.add(rep("1day", pf.MARKET, d, d, [official("T", d, i), official("CPN", d, 100 + i), official("CpN", d, 200 + i)]))
        rec = {"t": "T", "label": "T", "holder": False, "labels": [["T", week[0], week[4]]], "first": 0, "last": 3, "splits": []}
        recs = {"T": rec,
                "CPN@x": {"t": "CPN@x", "label": "CPN", "holder": False, "labels": [["CPN", week[0], week[3]]], "first": 0, "last": 3, "splits": []},
                "CpN@x": {"t": "CpN@x", "label": "CpN", "holder": False, "labels": [["CpN", week[0], week[3]]], "first": 0, "last": 3, "splits": []}}
        dq._load = lambda: {"dates": week[:4], "by_t": recs, "recs": list(recs.values())}
        wk = XT.stretch(cal, week[0], week[4])
        d1 = candles("T", "1D", *wk)
        stretch_of = [(XT.parts_ns(cal, d)[0] // MS, XT.parts_ns(cal, d)[3] // MS) for d in week]
        chk("THE ONE ACCESSOR, a trading day: Monday to Thursday Polygon's own day records (numbers of their own), Friday - no day record held - "
            "its session's minutes by the reducer's rule; each candle its whole date (00:00 to the next 00:00); volume in millions",
            [c["date"] for c in d1] == week and all(near(vals(d1[i]), (50.0 + i, 60.0 + i, 40.0 + i, 55.0 + i, (1_000_000.0 + i) / 1e6, 52.0 + i)) for i in range(4))
            and near(vals(d1[4]), by_hand(fri)) and [(c["t"], c["tEnd"]) for c in d1] == stretch_of and [c["di"] for c in d1] == [0, 1, 2, 3, None])
        w1 = candles("T", "1W", *wk)
        want_w = (50.0, max(63.0, max(r["h"] for r in fri)), min(40.0, min(r["l"] for r in fri)), fri[-1]["c"])
        part = candles("T", "1W", XT.ns_et(week[2], "12:00"), XT.ns_et(week[2], "13:00"))
        chk("a week from the largest stored candles that lie inside it: Monday to Thursday's day records and Friday's minutes - one candle, "
            "Monday 00:00 to Saturday 00:00; asked from Wednesday noon it is the same whole week, never the part asked",
            len(w1) == 1 and near(vals(w1[0])[:4], want_w) and abs(w1[0]["v"] - (sum(1_000_000.0 + i for i in range(4)) + sum(r["v"] for r in fri)) / 1e6) < 1e-9
            and (w1[0]["t"], w1[0]["tEnd"]) == (stretch_of[0][0], stretch_of[4][1]) and part == w1)
        q = candles("T", "15m", *XT.stretch(cal, week[0], week[0]))
        mon = days_t[0]
        chk("15-minute candles from the minutes, counted from the open: 26 in the session, each the reducer's rule over its 15 minutes (by hand)",
            len(q) == 26 and all(near(vals(q[j]), by_hand(mon[15 * j:15 * j + 15])) for j in range(26))
            and (q[0]["t"], q[0]["tEnd"]) == (XT.parts_ns(cal, week[0])[1] // MS, XT.parts_ns(cal, week[0])[1] // MS + 15 * M1 // MS)
            and q[-1]["tEnd"] == XT.parts_ns(cal, week[0])[2] // MS)
        qa = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), eth="1")
        qp = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), eth="collapse")
        chk("extended hours: the 03:59 and the 20:05 minutes their own 15-minute candles (03:45, 20:00) beside the session's; pooled, the "
            "pre-market one candle from midnight to the open and the after-hours one from the close to the next midnight",
            len(qa) == 28 and XT.wall_ns(qa[0]["t"] * MS)[11:16] == "03:45" and XT.wall_ns(qa[-1]["t"] * MS)[11:16] == "20:00"
            and len(qp) == 28 and (qp[0]["t"], qp[0]["tEnd"]) == (XT.parts_ns(cal, week[0])[0] // MS, XT.parts_ns(cal, week[0])[1] // MS)
            and (qp[-1]["t"], qp[-1]["tEnd"]) == (XT.parts_ns(cal, week[0])[2] // MS, XT.parts_ns(cal, week[0])[3] // MS))
        chk("every candle the same shape at every size", len({tuple(sorted(c)) for c in (d1[0], w1[0], q[0], qa[0])}) == 1)
        fl1 = candles("T", "1D", *XT.stretch(cal, week[0], week[0]), flow=True)[0]
        flq = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), flow=True)[0]
        mfm = lambda rs: sum(((r["c"] - r["l"]) - (r["h"] - r["c"])) / (r["h"] - r["l"]) * r["v"] for r in rs)
        chk("money flow from a candle's own minutes at every size: Monday's (a day record's prices) and its first 15 minutes - mfv and lit by hand",
            abs(fl1["lit"] - sum(r["v"] for r in mon) / 1e6) < 1e-12 and abs(fl1["mfv"] - mfm(mon) / 1e6) < 1e-12
            and abs(flq["lit"] - sum(r["v"] for r in mon[:15]) / 1e6) < 1e-12 and abs(flq["mfv"] - mfm(mon[:15]) / 1e6) < 1e-12)
        recs["T"] = dict(rec, splits=[[week[2], 2.0]])
        ds_ = candles("T", "1D", *wk)
        qs = candles("T", "15m", *XT.stretch(cal, week[0], week[0]))
        chk("a split applied on the read at every size: before its first session prices x 2 and volume / 2, from it nothing moves",
            near(vals(ds_[0])[:4], (100.0, 120.0, 80.0, 110.0)) and abs(ds_[0]["v"] - 1_000_000.0 / 2e6) < 1e-12 and near(vals(ds_[2])[:4], (52.0, 62.0, 42.0, 57.0))
            and abs(qs[0]["o"] - 2 * mon[0]["o"]) < 1e-9)
        recs["T"] = rec
        chk("a ticker is exact: CpN reads Citigroup's preferred N, CPN Calpine - never one for the other",
            [c["c"] for c in candles("CpN@x", "1D", *wk)] == [255.0, 256.0, 257.0, 258.0] and [c["c"] for c in candles("CPN@x", "1D", *wk)] == [155.0, 156.0, 157.0, 158.0])
        arc.add(rep("1minute", "B", "2024-03-01", "2024-03-31", [bar(week[4], "10:00", 5.0), dict(bar(week[4], "10:01", 5.0), h=None)]))
        recs["B"] = {"t": "B", "label": "B", "holder": False, "labels": [["B", week[0], week[4]]], "first": 0, "last": 3, "splits": []}
        said = []
        for size in ("15m", "1D"):
            try:
                candles("B", size, *wk)
            except ValueError as ex:
                said.append(str(ex))
        chk("THE DATA'S OWN LAW at every size: a stored close without its high is refused naming the security and the moment, at 15 minutes and at a day (Friday from its minutes)",
            len(said) == 2 and all("B 2024-03-08 10:01" in x for x in said), said)
        late = "2025-11-28"
        arc.add(rep("1minute", "E", "2025-11-01", "2025-11-30", [bar(late, "12:59", 1.0), bar(late, "13:00", 2.0), bar(late, "15:30", 3.0)]))
        recs["E"] = {"t": "E", "label": "E", "holder": False, "labels": [["E", late, late]], "first": 0, "last": 0, "splits": []}
        ses = [c["c"] for c in candles("E", "1m", *XT.stretch(cal, late, late))]
        allp = [c["c"] for c in candles("E", "1m", *XT.stretch(cal, late, late), eth="1")]
        chk("the session is the calendar's: on the early close of 2025-11-28 the 12:59 minute is the session's, 13:00 and 15:30 the after-hours'", ses == [1.0] and allp == [1.0, 2.0, 3.0])
        # THE SESSION UNDER WAY: F's day records Monday to Thursday, its minutes asked to Thursday; "now" Friday 11:00 - Friday from the feed
        arc.add(rep("1minute", "F", "2024-03-01", week[3], sum([session(d, 20.0) for d in week[:4]], [])))
        for i, d in enumerate(week[:4]):
            arc.add(rep("1day", pf.MARKET, d, d, [official("T", d, i), official("CPN", d, 100 + i), official("CpN", d, 200 + i), official("F", d, 300 + i)]))
        recs["F"] = {"t": "F", "label": "F", "holder": True, "labels": [["F", week[0], week[3]]], "first": 0, "last": 3, "splits": []}
        XT.today = lambda: week[4]
        XT.now = lambda: XT.moment(XT.et(week[4], "11:00"))
        asked = []
        feed = [bar(week[4], "08:00", 99.0)] + session(week[4], 80.0)[:90]      # a pre-market minute, then the session to 10:59
        globals()["_forming_rows"] = lambda lab: asked.append(lab) or feed
        live = candles("F", "1D", *XT.stretch(cal, week[0], week[4]))
        n_live = len(asked)
        sett = candles("F", "1D", *XT.stretch(cal, week[0], week[4]), forming=False)
        lw = candles("F", "1W", *XT.stretch(cal, week[0], week[4]))
        chk("the session under way from the feed: Friday's candle its session minutes so far (the pre-market minute is not the session's), marked forming; the week takes them in; "
            "the settled read asks the feed nothing and returns the days the dataset holds",
            n_live == 1 and live[-1]["date"] == week[4] and live[-1].get("forming") is True and near(vals(live[-1]), by_hand(feed[1:]))
            and [c["date"] for c in sett] == week[:4] and len(asked) == 2 and lw[-1]["c"] == feed[-1]["c"] and lw[-1].get("forming") is True)
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load = real[0], real[1], real[2]
        globals()["_held"], XT.today, XT.now, globals()["_forming_rows"] = real[3], real[4], real[5], real[6]


def _selftest():
    """Rigged group-index construction (answers known by construction; no dataset needed): two
    members with returns mean(+10%,+30%)=+20% then mean(+20%,-20%)=0 -> the index reads 100->120->120
    from a base bar of 100, and a NULL (never a 1-stock 'average') where only one member has data;
    plus a late joiner and a mid-history null. Run: python candles.py --test"""
    import numpy as np
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, "" if cond else "  -- %s" % (note,))
    # LABEL STRETCHES (2026-09-22): a joined record asks each stretch under the label it carried; an ended one stops at its end
    fake = {"by_t": {"AA": {"t": "AA", "label": "AA", "holder": True, "labels": [["AX0", "2019-01-02", "2021-01-25"], ["AA", "2021-01-26", "2026-09-18"]]},
                     "GP~2020": {"t": "GP~2020", "label": "GP", "holder": False, "labels": [["GP", "2018-01-02", "2020-11-25"]]}}}
    chk("label stretches: a range across a rename is asked in two parts, each under its own label", label_stretches("AA", "2021-01-20", "2021-02-01", fake) == [("AX0", "2021-01-20", "2021-01-25"), ("AA", "2021-01-26", "2021-02-01")])
    chk("label stretches: a security's candles begin on its first day in the data - a range from before it, or with no start, begins there",
        label_stretches("AA", "2018-06-01", "2019-03-01", fake) == [("AX0", "2019-01-02", "2019-03-01")] and label_stretches("AA", None, "2019-03-01", fake) == [("AX0", "2019-01-02", "2019-03-01")]
        and label_stretches("AA", "2018-06-01", "2018-12-31", fake) == [])
    chk("label stretches: the last label of a security that holds its ticker runs past the dataset's last session (today's bars are its own)", label_stretches("AA", "2026-09-01", "2026-12-31", fake) == [("AA", "2026-09-01", "2026-12-31")])
    chk("label stretches: a security whose ticker another took is asked under its old label and never past its end; a range after its end asks nothing", label_stretches("GP~2020", "2020-11-01", "2021-06-01", fake) == [("GP", "2020-11-01", "2020-11-25")] and label_stretches("GP~2020", "2021-01-01", "2021-06-01", fake) == [])
    _accessor_selftest(chk)                                 # THE ONE ACCESSOR (2026-10-11): candles of every size, one path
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
    dly_ = [{"date": "2024-03-04", "di": 0, "o": 10, "h": 11, "l": 9, "c": 10, "v": 2.0, "vw": 10.2}, {"date": "2024-03-05", "di": 1, "o": 10, "h": 10, "l": 10, "c": 10, "v": 0.0, "vw": None},
            {"date": "2024-03-06", "di": 2, "o": 10, "h": 12, "l": 10, "c": 11, "v": 6.0, "vw": 11.4}]
    wk_ = period_candles(dly_, "1W")
    chk("A WEEK'S VWAP = its days' VWAPs weighted by their volume; a day with no trades (no VWAP, no volume) counts for nothing",
        len(wk_) == 1 and abs(wk_[0]["vw"] - (10.2 * 2 + 11.4 * 6) / 8) < 1e-12)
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
