"""EVENTS on the chart (L2): the earnings markers with their EPS bars, and the market-wide macro lines (FOMC /
CPI / jobs from viz/macro.json; OpEx, quad witching, month-end and Russell days from calendar math over the
trading calendar) — LANDED ON THE CANDLES SERVER-SIDE. The browser asks for `earn:b` / `macro:b` on the same
series address as /candles and draws lines/letters/bars at the bar positions it gets; it joins nothing.

Bar positions are FRACTIONAL where the event sits in a gap: a pre-open release (08:30 ET) or an earnings
reaction (the first session that trades on the news) is `k - 0.5` = the gap before candle k; a mid-session
event (FOMC 14:00 ET) and the all-day calendar events sit ON their candle. On W/M candles an event inside a
bucket sits ON the bucket (k) unless it is the bucket's first session (k - 0.5) — the same rule the daily
markers follow. Intraday: 14:00 ET → the candle containing 14:00; 08:30 ET → the candle containing it when
extended hours are shown, else the gap before the day's first candle; all-day → the gap before the day.

EPS bars (the browser's earnBarsFor, moved here): each marker claims the latest UNCLAIMED fiscal quarter that
ended before the reaction day (≤ 140 days), and reports eps / ni / rev / fiscal label / TTM P/E at the
reaction day's DAILY close (four real consecutive quarters, positive TTM, no split-mixed share bases) / the
guidance stated in that release (fundq.guidance) / the reason there is no EPS bar. Unknown ≠ zero throughout.
"""

import datetime as dt
import json
import math
from pathlib import Path

import candles as _c
import dataset_query as dq
import fundq
import polygon_minute as pm

MACRO_JSON = Path(__file__).resolve().parent / "data" / "macro.json"


def _et_ms(d, hh, mm):
    """Epoch-ms of hh:mm ET on ISO date d (the minute store's own DST rule)."""
    day = dt.date.fromisoformat(d)
    local = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=dt.timezone(dt.timedelta(hours=pm._et_offset(day))))
    return int(local.timestamp() * 1000)


def _macro_data():
    return json.loads(MACRO_JSON.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the calendar events ------------------
def _session_on_or_before(dates_set, y, m, day):
    """That calendar day, or the prior trading day if it is a weekend / market holiday (up to 5 back)."""
    for back in range(0, 6):
        try:
            d = dt.date(y, m, day) - dt.timedelta(days=back)
        except ValueError:
            return None
        s = d.isoformat()
        if s in dates_set:
            return s
    return None


def macro_days(dates):
    """Every macro event as (date, kind, color, letter, label): kind mid|pre|day. dates = the trading calendar
    (chronological ISO). FOMC/CPI/jobs from macro.json (a weekend/holiday date maps to the next session, in
    its gap); OpEx (3rd Friday; Mar/Jun/Sep/Dec = quad witching W), month-end rebalance M, Russell R from
    calendar math, each on the session on-or-before the calendar day."""
    M = _macro_data(); ds = set(dates); out = []
    def next_session(d):
        for s in dates:                                # first session >= d (dates chronological)
            if s >= d:
                return s
        return None
    for key, color, letter, kind, label in [("fomc", "#ffb454", "F", "mid", "FOMC decision"), ("cpi", "#7ad1ff", "C", "pre", "CPI release"), ("jobs", "#ff7ac8", "J", "pre", "jobs report")]:
        for d in M.get(key) or []:
            if d in ds:
                out.append((d, kind, color, letter, label))
            else:
                s = next_session(d)
                if s is not None and s != dates[0]:
                    out.append((s, "pre", color, letter, label))   # weekend/holiday (FOMC 2020-03-15, a Sunday) -> the gap before the next session
    y0, y1 = int(dates[0][:4]), int(dates[-1][:4])
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            wd1 = dt.date(y, m, 1).weekday()             # Monday=0 .. Friday=4
            third_fri = 15 + ((4 - wd1) % 7)
            s = _session_on_or_before(ds, y, m, third_fri)
            if s is not None:
                if m in (3, 6, 9, 12):
                    out.append((s, "day", "#c08cff", "W", "quad witching + S&P quarterly rebalance"))
                else:
                    out.append((s, "day", "#8a93a0", "X", "monthly options expiration"))
            last_day = (dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)).day
            s = _session_on_or_before(ds, y, m, last_day)
            if s is not None:
                lb = ("year-end rebalance" if m == 12 else "month-end + MSCI semi-annual rebalance" if m in (5, 11)
                      else "quarter-end rebalance" if m in (3, 6, 9) else "month-end + MSCI quarterly rebalance" if m in (2, 8) else "month-end rebalance")
                out.append((s, "day", "#56b6c2", "M", lb))
        jun30 = dt.date(y, 6, 30).weekday()
        s = _session_on_or_before(ds, y, 6, 30 - ((jun30 - 4) % 7))
        if s is not None:
            out.append((s, "day", "#22d3ee", "R", "Russell reconstitution"))
    return out


# ---------------------------------------------------------------- landing on candles -------------------
def _land(cands, res, eth):
    """Closures that place a (date, kind) on this candle series: -> fractional bar position or None."""
    if res in _c.DAILY_RES:
        by_date = {c["date"]: i for i, c in enumerate(cands)}
        starts = [(c.get("dateStart") or c["date"]) for c in cands]
        def at(d, kind):
            k = by_date.get(d)
            if k is None:                                  # inside a W/M bucket
                for i in range(len(cands) - 1, -1, -1):
                    if starts[i] <= d <= cands[i]["date"]:
                        k = i; break
                if k is None:
                    return None
                return float(k)                            # inside the bucket: on the candle
            if res != "1D" and starts[k] != d:
                return float(k)
            return k - 0.5 if kind == "pre" else float(k)
        return at
    im = _c.INTRA_IM[res]; collapse = (eth == "collapse")
    by_key = {c["key"]: i for i, c in enumerate(cands)}
    first_of_day = {}
    for i, c in enumerate(cands):
        d = c["key"].split("#")[0]
        if d not in first_of_day:
            first_of_day[d] = i
    def at(d, kind):
        f = first_of_day.get(d)
        if f is None:
            return None
        if kind == "day":
            return f - 0.5
        hh, mm = (14, 0) if kind == "mid" else (8, 30)
        t_ms = _et_ms(d, hh, mm)
        k = by_key.get(_c._intra_key(t_ms, im, collapse))
        if k is not None:
            return float(k)
        if kind == "pre":
            return f - 0.5                                 # RTH-only candles: the gap before the day's first bar
        # mid-session on a day without that bucket (half day): the last candle of that day
        last = f
        for i in range(f, len(cands)):
            if cands[i]["key"].split("#")[0] == d:
                last = i
            else:
                break
        return float(last)
    return at


def macro_lines(cands, res, eth="0"):
    """[{t, color, letter, label}] on this candle series (bar space, fractional t in gaps), sorted."""
    if not cands:
        return []
    ds = dq._load()
    at = _land(cands, res, eth)
    out = []
    for d, kind, color, letter, label in macro_days(ds["dates"]):
        t = at(d, kind)
        if t is not None:
            out.append({"t": t, "color": color, "letter": letter, "label": label})
    out.sort(key=lambda e: e["t"])
    return out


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


def earn_events(ticker, cands, res, eth="0"):
    """{earn: [t...], bars: [{t, eps, ni, rev, fq, pe, ttm, mix, guid, gap}]} for this candle series."""
    if not cands:
        return {"earn": [], "bars": []}
    ds = dq._load()
    m = _c._rec(ds, ticker)
    if m is None or not m.get("earn"):
        return {"earn": [], "bars": []}
    dates = ds["dates"]
    at = _land(cands, res, eth)
    react_dates = []
    for pos in m["earn"]:                                  # r - 0.5 in the dataset's day space: the reaction session is dates[r]
        r = int(math.ceil(pos))
        if 0 <= r < len(dates):
            react_dates.append(dates[r])
    earn = []; tpos = {}
    for d in sorted(set(react_dates)):
        t = at(d, "pre")
        if t is not None:
            earn.append(t); tpos[d] = t
    bars = []
    if tpos:
        try:
            q = (fundq.quarters(ticker) or {}).get("q") or []
        except Exception:
            q = []
        g = fundq.guidance(ticker)
        close_of = {c["date"]: c["c"] for c in _c.candles(ticker, "1D")}   # the reaction day's RAW daily close, whatever the shown resolution or lens — a P/E is a real-price fact (on an own-moves chart the drawn closes are residual dollars; a P/E off them would be a fake multiple)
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
            bars.append({"t": tpos[d], "eps": best.get("eps"), "ni": best.get("ni"), "rev": best.get("rev"),
                         "fq": (best["fp"] + (" FY" + str(best["fy"]) if best.get("fy") else "")) if best.get("fp") else None,
                         "pe": pe, "ttm": ttm, "mix": mix, "guid": gd,
                         "gap": None if best.get("eps") is not None else "no commensurable filed EPS — filings straddle a split"})
    return {"earn": earn, "bars": bars}


# ---------------------------------------------------------------- the schedule (Events panel) ----------
def macro_schedule(today, past7, end):
    """Upcoming (and the last week's, dimmed) macro events for the Events panel: FOMC decisions + minutes
    (decision + 21 days), CPI, jobs, OpEx — [{date, badge, color, label, past}]."""
    M = _macro_data(); ev = []
    for k, col, lbl in [("fomc", "#e0a52e", "FOMC decision (14:00 ET)"), ("cpi", "#7ad1ff", "CPI release (08:30 ET)"), ("jobs", "#7ad1ff", "jobs report (08:30 ET)")]:
        for d in M.get(k) or []:
            if past7 <= d <= end:
                ev.append({"date": d, "badge": k.upper(), "color": col, "label": lbl, "past": d < today})
    for d in M.get("fomc") or []:
        md = (dt.date.fromisoformat(d) + dt.timedelta(days=21)).isoformat()
        if past7 <= md <= end:
            ev.append({"date": md, "badge": "MIN", "color": "#c9a227", "label": "FOMC minutes (14:00 ET) — from the " + d + " meeting", "past": md < today})
    t0 = dt.date.fromisoformat(today)
    for mo in range(0, 3):
        y, mth = t0.year + (t0.month - 1 + mo) // 12, (t0.month - 1 + mo) % 12 + 1
        wd1 = dt.date(y, mth, 1).weekday()
        ds = dt.date(y, mth, 1 + ((4 - wd1) % 7) + 14).isoformat()
        if today <= ds <= end:
            ev.append({"date": ds, "badge": "OPEX", "color": "#8a93a0", "label": "monthly options expiration"})
    return ev
