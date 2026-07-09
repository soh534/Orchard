"""Local server that auto-syncs the market-explorer data on every page load.

Open via launch.bat (or run `python viz/serve.py --open`). Each load/refresh of
http://localhost:8765 runs refresh.py's staleness check FIRST — instant when the
data is current, ~1-2 min only when there's a genuinely new session to pull —
then serves index.html with a fresh data.js. This is what makes opening OR
hitting F5 always show current data; a plain file:// page can't run Python.
"""

import http.server
import json
import os
import sys
import time
import webbrowser
from functools import partial
from pathlib import Path
from threading import Lock, Thread, Timer

import refresh   # same directory

HERE = Path(__file__).resolve().parent
PORT = int(next((a for a in sys.argv[1:] if a.isdigit()), None) or os.environ.get("PORT") or 8765)   # port from argv (launch.json) > PORT env > default 8765
_refresh_lock = Lock()   # serialize: concurrent page loads must not refetch in parallel
_min_locks, _min_locks_guard = {}, Lock()   # per-ticker /minutes locks (see _minute_lock)
_caps_lock = Lock()                         # /caps: one market-cap sweep at a time
_ib_lock = Lock()                           # /portfolio: one TWS session at a time (clientId collision otherwise)


def _ibkr_snapshot():
    """Positions + open stop orders + account summary, LIVE from a locally-running
    TWS / IB Gateway. Read-only API session (cannot place or modify orders), NO
    credentials anywhere (you log into TWS yourself), NO caching (fresh per call,
    nothing written to disk). Optional config: .local/ibkr.json
    {"host": "127.0.0.1", "port": 7496, "clientId": 17} — gitignored."""
    import asyncio
    from ib_async import IB
    cfgf = HERE.parent / ".local" / "ibkr.json"
    cfg = {}
    if cfgf.exists():
        try:
            cfg = json.loads(cfgf.read_text(encoding="utf-8"))
        except Exception:
            pass
    host = cfg.get("host", "127.0.0.1")
    ports = [int(cfg["port"])] if cfg.get("port") else [7496, 7497, 4001, 4002]   # TWS live/paper, Gateway live/paper
    cid = int(cfg.get("clientId", 17))
    asyncio.set_event_loop(asyncio.new_event_loop())   # handler threads have no event loop
    ib = IB()
    err = None
    for p in ports:
        try:
            ib.connect(host, p, clientId=cid, timeout=4, readonly=True)
            break
        except Exception as e:
            err = e
    if not ib.isConnected():
        return {"error": "TWS / IB Gateway not reachable on " + host + ":" + "/".join(map(str, ports)),
                "hint": "Start TWS (or IB Gateway) and enable the API: Configure → API → Settings → Enable ActiveX and Socket Clients. Read-only here — this app can never place or change orders. (" + str(err)[:120] + ")"}
    try:
        UNSET = 1e300                                # IB uses UNSET_DOUBLE sentinels for absent numeric fields

        def _num(v):
            return v if (v is not None and v == v and abs(v) < UNSET) else None

        positions = ib.positions()
        trades = ib.reqAllOpenOrders()
        acct = positions[0].account if positions else (ib.managedAccounts() or [""])[0]
        summ = {}
        try:
            for row in ib.accountSummary():
                if row.tag in ("NetLiquidation", "TotalCashValue"):
                    summ[row.tag] = float(row.value)
        except Exception:
            pass
        pos = [{"t": p.contract.symbol, "sec": p.contract.secType, "cur": p.contract.currency,
                "qty": float(p.position), "avgCost": round(float(p.avgCost), 4)}
               for p in positions if p.position]
        stops = []
        for tr in trades:
            o = tr.order
            if o.orderType in ("STP", "STP LMT", "TRAIL", "TRAIL LIMIT"):
                lvl = _num(o.auxPrice) or _num(getattr(o, "trailStopPrice", None))   # STP: auxPrice = the stop; TRAIL: trailStopPrice = the current trigger
                stops.append({"t": tr.contract.symbol, "action": o.action, "type": o.orderType,
                              "qty": float(o.totalQuantity), "stop": lvl, "status": tr.orderStatus.status})
        return {"account": acct, "netLiq": summ.get("NetLiquidation"), "cash": summ.get("TotalCashValue"),
                "positions": pos, "stops": stops}
    finally:
        ib.disconnect()


def _minute_lock(tk):
    """One minute-fetch per ticker at a time: month caches are the shared resource, so a
    duplicate request should WAIT and then read from cache, not redo the same downloads."""
    with _min_locks_guard:
        if tk not in _min_locks:
            _min_locks[tk] = Lock()
        return _min_locks[tk]

# Browser-liveness state for the auto-exit watchdog (launch.bat mode): the page
# heartbeats /ping every 10s and beacons /bye when a tab closes, so the server can
# shut itself down instead of dangling after the browser is gone.
_hb = {"last": time.time(), "seen": False, "bye": None, "active": 0, "started": time.time()}
_hb_lock = Lock()


def _daily_payload(tk):
    """Everything the viz needs to chart ANY ticker on demand: daily OHLCV rows, name/
    sector/mcap, and earnings reaction-session dates. Cache-first on the shared
    cache -- fetches from Polygon/EDGAR only what's missing, so repeats are instant."""
    import bisect
    import json as _json
    import pandas as pd
    import polygon_fetch as pf
    import polygon_ref as pr
    import polygon_build as pb
    import earnings as ea
    import watchlist as wl
    from paths import AGGS, REF, EARN

    key = None
    af = AGGS / f"{tk}.json"
    if not af.exists():
        key = pf._key()
        af.write_text(_json.dumps(pf.fetch_one(tk, key)))
    rows = _json.loads(af.read_text())
    if rows:                                     # cache-first must not mean STALE-forever: if the tail is behind the latest expected session, refetch the full adjusted series (one request; also picks up splits)
        last = pd.to_datetime(max(r["t"] for r in rows), unit="ms").date()
        if last < pf.latest_expected_session():
            try:
                key = key or pf._key()
                fresh = pf.fetch_one(tk, key)
                if fresh and len(fresh) >= len(rows):   # a delisted name comes back unchanged-or-shorter — keep the cache and stop re-asking
                    af.write_text(_json.dumps(fresh))
                    rows = fresh
            except Exception:
                pass                             # offline -> serve the cache
    if not rows or len(rows) < 5:                # 0-1 bar shell records = not a real US listing (Polygon covers US symbols only)
        raise RuntimeError(f"no usable US daily history for {tk} (Polygon covers US-listed symbols)")

    rf = REF / f"{tk}.json"
    if not rf.exists():
        key = key or pf._key()
        rf.write_text(_json.dumps(pr.fetch_one(tk, key)))
    ref = _json.loads(rf.read_text())

    earn_dates = []
    try:                                     # earnings are a nice-to-have; the chart must not fail on an EDGAR hiccup
        if not ea._is_current(tk):
            cik = wl._sec_cik(tk)            # non-S&P CIKs via SEC's full ticker map
            if cik:
                ea.fetch(tk, cik)
        ef = EARN / f"{tk}.json"
        if ef.exists():
            spy = _json.loads((AGGS / "SPY.json").read_text())
            cal = sorted({pd.to_datetime(r["t"], unit="ms").strftime("%Y-%m-%d") for r in spy})
            cal = [d for d in cal if d >= pb.START]
            for ev in _json.loads(ef.read_text()).get("events", []):
                d, amc = pb._reaction_anchor(ev)             # UTC acceptance -> ET, 4pm cutoff
                i = bisect.bisect_right(cal, d) if amc else bisect.bisect_left(cal, d)
                if 0 <= i < len(cal):
                    earn_dates.append(cal[i])                # the session that opens on the news
    except Exception as e:
        print(f"earnings for {tk} skipped: {e}")

    dts = [pd.to_datetime(r["t"], unit="ms").strftime("%Y-%m-%d") for r in rows]
    return {"t": tk, "name": ref.get("name") or tk, "sector": pb._sic_sector(ref.get("sic")),
            "shares": ref.get("shares"), "mcap": ref.get("mcap"), "dates": dts,
            "o": [r.get("o") for r in rows], "h": [r.get("h") for r in rows],
            "l": [r.get("l") for r in rows], "c": [r.get("c") for r in rows],
            "v": [r.get("v") for r in rows], "vw": [r.get("vw") for r in rows], "earnDates": sorted(set(earn_dates))}


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        # Any request means the browser is alive: refresh the heartbeat, cancel a
        # pending /bye fuse, and track in-flight work so the watchdog never exits
        # mid-refresh or mid-fetch (a killed data.js/cache write would corrupt it).
        with _hb_lock:
            _hb["active"] += 1; _hb["last"] = time.time(); _hb["seen"] = True; _hb["bye"] = None
        try:
            if self.path.startswith("/ping"):    # page heartbeat (see watchdog)
                self.send_response(204)
                self.end_headers()
                return
            self._get()
        finally:
            with _hb_lock:
                _hb["active"] -= 1

    def do_POST(self):
        # Persist a searched ticker to the permanent watchlist (researchv2/watchlist.txt) so it
        # survives across sessions; a later data.js rebuild picks it up (its bars are already cached
        # from the /daily search). Appended, deduped, one per line.
        if self.path.startswith("/watchlist"):
            import re
            from urllib.parse import urlparse, parse_qs
            with _hb_lock:                                    # active user action -> keep the watchdog off
                _hb["last"] = time.time(); _hb["seen"] = True; _hb["bye"] = None
            q = parse_qs(urlparse(self.path).query)
            tk = (q.get("add") or [""])[0].strip().upper()
            rm = (q.get("remove") or [""])[0].strip().upper()
            wf = HERE.parent / "researchv2" / "watchlist.txt"
            if rm and re.match(r"^[A-Z][A-Z0-9.\-]{0,9}$", rm):     # remove: rewrite without that name (comments kept)
                lines = wf.read_text(encoding="utf-8").splitlines() if wf.exists() else []
                kept = [l for l in lines if l.split("#", 1)[0].strip().upper() != rm]
                wf.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
                have = {l.split("#", 1)[0].strip().upper() for l in kept if l.split("#", 1)[0].strip()}
                body = json.dumps({"ok": True, "removed": rm, "watchlist": sorted(have)}).encode()
                self.send_response(200)
            elif not re.match(r"^[A-Z][A-Z0-9.\-]{0,9}$", tk):
                body = json.dumps({"error": "bad ticker"}).encode()
                self.send_response(400)
            else:
                lines = wf.read_text(encoding="utf-8").splitlines() if wf.exists() else []
                have = {l.strip().upper() for l in lines if l.strip() and not l.strip().startswith("#")}
                if tk not in have:
                    with wf.open("a", encoding="utf-8") as f:
                        f.write(tk + "\n")
                    have.add(tk)
                body = json.dumps({"ok": True, "added": tk, "watchlist": sorted(have)}).encode()
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        # pagehide beacon: the (last) tab is closing -> arm a short exit fuse.
        # A reload or a surviving tab cancels it with its next request/heartbeat.
        if self.path.startswith("/bye"):
            with _hb_lock:
                _hb["bye"] = time.time() + 25
            self.send_response(204)
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def _get(self):
        # The live watchlist (researchv2/watchlist.txt) — the ONE store for every watched
        # name. The viz syncs from this at load so a just-added name shows without a rebuild.
        if self.path.startswith("/watchlist"):
            wf = HERE.parent / "researchv2" / "watchlist.txt"
            names = []
            if wf.exists():
                for l in wf.read_text(encoding="utf-8").splitlines():
                    s = l.split("#", 1)[0].strip().upper()
                    if s:
                        names.append(s)
            body = json.dumps({"watchlist": sorted(set(names))}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        # Market-cap map for the whole market (ticker -> market_cap). Polygon only exposes
        # market_cap on the PER-TICKER detail endpoint, so this sweeps ~13k names on 16
        # threads once (~2-3 min) and caches to disk for 30 days. Powers the cap-tier lists.
        if self.path.startswith("/caps"):
            import polygon_fetch as pf
            from paths import AGGS
            from concurrent.futures import ThreadPoolExecutor
            f = AGGS.parent / "market_caps.json"
            try:
                with _caps_lock:                     # one builder at a time; late requests wait, then read the file
                    if not (f.exists() and (time.time() - f.stat().st_mtime) < 30 * 86400):
                        key = pf._key()
                        names, url = [], "https://api.polygon.io/v3/reference/tickers?market=stocks&active=true&limit=1000"
                        while url:
                            d = pf._get(url, key)
                            names += [r["ticker"] for r in (d.get("results") or []) if r.get("type") in ("CS", "ADRC")]
                            url = d.get("next_url")
                        def one(tk):
                            try:
                                r = pf._get(f"https://api.polygon.io/v3/reference/tickers/{tk}", key).get("results") or {}
                                return (tk, r.get("market_cap"))
                            except Exception:
                                return (tk, None)
                        with ThreadPoolExecutor(max_workers=16) as ex:
                            caps = {tk: mc for tk, mc in ex.map(one, names) if mc}
                        f.write_text(json.dumps({"n": len(caps), "caps": caps}))
                body = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # Whole-market daily bars for ONE session (grouped aggregates, ~12k names) — powers
        # the Rank panel's market universe over the CHOSEN window: fixed completed sessions,
        # not a live feed. Completed sessions cache to disk permanently.
        if self.path.startswith("/grouped"):
            import re as _re
            import datetime as _dt
            from urllib.parse import urlparse, parse_qs
            import polygon_fetch as pf
            from paths import AGGS
            ds = (parse_qs(urlparse(self.path).query).get("date") or [""])[0]
            try:
                if not _re.match(r"^\d{4}-\d{2}-\d{2}$", ds):
                    raise RuntimeError("bad date")
                gdir = AGGS.parent / "grouped"
                gdir.mkdir(exist_ok=True)
                f = gdir / f"{ds}.json"
                if f.exists():
                    body = f.read_bytes()
                else:
                    rows = pf._grouped(ds, pf._key())
                    out = [{"t": r.get("T"), "c": r.get("c"), "v": r.get("v"), "vw": r.get("vw")}
                           for r in rows if r.get("T") and r.get("c")]
                    body = json.dumps({"date": ds, "rows": out}).encode()
                    today = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=4)).date().isoformat()
                    if ds < today:                   # a completed session never changes -> permanent cache
                        f.write_bytes(body)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # Upcoming-events feed: IPO calendar + future dividend ex-dates for the watchlist,
        # from Polygon; cached for the calendar day (the viz adds macro + earnings estimates).
        # Live IBKR portfolio snapshot (positions + stop orders) from a locally-running
        # TWS / IB Gateway. Fresh on every call — deliberately NO caching of account data.
        if self.path.startswith("/portfolio"):
            with _ib_lock:
                try:
                    data = _ibkr_snapshot()
                except Exception as e:
                    data = {"error": "portfolio fetch failed: " + str(e)[:200]}
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/events"):
            import datetime as _dt
            import polygon_fetch as pf
            cf = HERE / ".events_cache.json"
            today = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=4)).date().isoformat()
            try:
                cached = json.loads(cf.read_text()) if cf.exists() else None
                if not cached or cached.get("date") != today:
                    key = pf._key()
                    ipos = []
                    d = pf._get("https://api.polygon.io/vX/reference/ipos?limit=250", key)
                    for r in d.get("results", []) or []:
                        ld, stat = r.get("listing_date"), (r.get("ipo_status") or "").lower()
                        if (ld and ld >= today) or stat in ("pending", "rumor"):
                            ipos.append({"t": r.get("ticker"), "name": (r.get("issuer_name") or "")[:48], "date": ld,
                                         "status": stat, "lo": r.get("lowest_offer_price"), "hi": r.get("highest_offer_price")})
                    wf = HERE.parent / "researchv2" / "watchlist.txt"
                    names = sorted({l.split("#", 1)[0].strip().upper() for l in wf.read_text(encoding="utf-8").splitlines()
                                    if l.split("#", 1)[0].strip()}) if wf.exists() else []
                    divs = []
                    for tk in names:                 # one small call per name, once per day
                        try:
                            dd = pf._get(f"https://api.polygon.io/v3/reference/dividends?ticker={tk.replace('-', '.')}"
                                         f"&ex_dividend_date.gte={today}&limit=2&sort=ex_dividend_date&order=asc", key)
                            for r in dd.get("results", []) or []:
                                divs.append({"t": tk, "date": r.get("ex_dividend_date"), "amt": r.get("cash_amount"), "pay": r.get("pay_date")})
                        except Exception:
                            pass
                    cached = {"date": today, "ipos": ipos, "divs": divs}
                    cf.write_text(json.dumps(cached))
                body = json.dumps(cached).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # TODAY's minute bars, straight from Polygon on every call (NO cache — today is
        # a moving target). The Starter plan delays intraday 15 min, so the newest bar
        # is ~15 min old; the viz polls this to grow the last candles during the session.
        if self.path.startswith("/live"):
            from urllib.parse import urlparse, parse_qs
            import datetime as _dt
            import polygon_fetch as pf
            tk = (parse_qs(urlparse(self.path).query).get("ticker") or [""])[0].upper().replace(".", "-").strip()
            try:
                if not tk:
                    raise RuntimeError("no ticker")
                today = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=4)).date().isoformat()
                poly = tk.replace("-", ".")
                url = (f"https://api.polygon.io/v2/aggs/ticker/{poly}/range/1/minute/{today}/{today}"
                       f"?adjusted=true&sort=asc&limit=50000")
                rows = []
                key = pf._key()
                while url:
                    d = pf._get(url, key)
                    rows += d.get("results", [])
                    url = d.get("next_url")
                body = json.dumps({"ticker": tk, "date": today, "n": len(rows),
                                   "t": [r["t"] for r in rows], "o": [r.get("o") for r in rows],
                                   "h": [r.get("h") for r in rows], "l": [r.get("l") for r in rows],
                                   "c": [r.get("c") for r in rows], "v": [r.get("v") for r in rows],
                                   "vw": [r.get("vw") for r in rows]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # On-demand ANY-symbol chart data: daily bars + ref + earnings for a ticker the
        # viz doesn't have loaded (search box beyond the S&P universe).
        if self.path.startswith("/daily"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            tk = (q.get("ticker") or [""])[0].upper().replace(".", "-").strip()
            try:
                if not tk:
                    raise RuntimeError("no ticker")
                body = json.dumps(_daily_payload(tk)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # On-demand intraday: minute bars for a ticker+range, for the volume profile
        # (and future intraday candles). Fetched/cached by researchv2/polygon_minute.
        if self.path.startswith("/minutes"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            tk = (q.get("ticker") or [""])[0].upper()
            a, b = (q.get("start") or [""])[0], (q.get("end") or [""])[0]
            eth = (q.get("eth") or ["0"])[0] == "1"   # extended hours: pre/post-market minutes too (the month cache stores RAW rows, so this is a read-time filter — no refetch)
            try:
                import polygon_minute   # researchv2 is on sys.path via `import refresh`
                with _minute_lock(tk):  # serialize minute-fetches PER TICKER: a duplicate request (retry, or bars+profile racing) waits for the first, then reads the months it just cached — instead of both stampeding Polygon for the same uncached months
                    bars = polygon_minute.bars_range(tk, a, b, rth=not eth)
                body = json.dumps({"ticker": tk, "start": a, "end": b, "n": len(bars),
                                   "t": [x["t"] for x in bars], "o": [x.get("o") for x in bars],
                                   "h": [x.get("h") for x in bars], "l": [x.get("l") for x in bars],
                                   "c": [x.get("c") for x in bars], "v": [x.get("v") for x in bars]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            return
        # Redirect the bare entry URL to a uniquely-versioned one so the browser can
        # NEVER serve a cached index.html (earlier preview-server loads cached it
        # without no-store, and no-store alone wasn't dislodging it). The unique ?v=
        # busts index.html; index.html in turn busts data.js the same way.
        if self.path in ("/", "/index.html"):
            self.send_response(302)
            self.send_header("Location", "/index.html?v=" + str(int(time.time() * 1000)))
            self.end_headers()
            return
        # The actual versioned page load triggers a sync; asset requests (data.js,
        # favicon) are served straight. refresh() is cheap when data is current; the
        # lock serializes concurrent loads during a genuine refetch.
        if self.path.startswith("/index.html"):
            with _refresh_lock:
                try:
                    refresh.main()
                except Exception as e:
                    print("refresh failed, serving existing data:", e)
        super().do_GET()

    def end_headers(self):
        # Never let the browser cache index.html or data.js, so a plain F5 always
        # shows the freshly-synced data instead of a stale cached copy.
        self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def log_message(self, *args):   # quiet
        pass


def _free_port(port):
    """Kill anything already listening on `port` so launch.bat ALWAYS starts ONE
    fresh server running the current code. Stale instances can otherwise stack
    (SO_REUSEADDR) and silently serve old data. Windows; best-effort, never fatal."""
    import subprocess
    try:
        out = subprocess.check_output(["netstat", "-ano", "-p", "tcp"], text=True)
    except Exception:
        return
    pids = set()
    for ln in out.splitlines():
        p = ln.split()
        if len(p) >= 5 and p[0] == "TCP" and p[3] == "LISTENING" and p[1].endswith(f":{port}"):
            pids.add(p[4])
    for pid in pids:
        if pid.isdigit() and pid != "0":
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)


def _open_browser(url):
    """Open in a PRIVATE/incognito window so the page is NEVER served from a stale
    cache (the original 'still shows the 26th' headache). Edge InPrivate first (the
    user's browser), then Chrome incognito; else the default browser — the ?v=
    cache-bust still protects that fallback path."""
    import subprocess
    for exe, flag in (
        (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--inprivate"),
        (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "--inprivate"),
        (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "--incognito"),
        (r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "--incognito"),
    ):
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, flag, url])
                return
            except Exception:
                pass
    webbrowser.open(url)


def _watchdog(server):
    """Auto-exit when the browser is gone, so launch.bat leaves nothing dangling.
    Exit when the /bye fuse expires (tab closed) or on prolonged heartbeat silence
    (150s — safely above Chrome/Edge's 1-per-minute background-tab timer throttle),
    or if the browser never connects at all within 5 min. Never exits while a
    request/refresh is in flight (a killed write would corrupt data.js/cache).
    A big gap between loop ticks means the machine slept — grace, not exit."""
    prev = time.time()
    while True:
        time.sleep(5)
        now = time.time()
        with _hb_lock:
            if now - prev > 30:                  # woke from sleep: let the browser resume its timers
                _hb["last"] = now
                _hb["bye"] = None
            prev = now
            busy = _hb["active"] > 0 or _refresh_lock.locked()
            gone = ((_hb["bye"] is not None and now > _hb["bye"])
                    or (_hb["seen"] and now - _hb["last"] > 150)
                    or (not _hb["seen"] and now - _hb["started"] > 300))
        if gone and not busy:
            print("browser closed - shutting down.")
            server.shutdown()
            return


def main():
    _free_port(PORT)        # take over cleanly: kill any stale predecessor first
    handler = partial(Handler, directory=str(HERE))
    server = http.server.ThreadingHTTPServer(("", PORT), handler)
    if "--watchdog" in sys.argv:   # OPT-IN only. Edge puts idle tabs to SLEEP (timers fully suspended -> heartbeat dies), so the --open auto-exit killed the server overnight and the morning refresh hit a dead server. _free_port already prevents stacking; the default is: stay up until replaced.
        Thread(target=_watchdog, args=(server,), daemon=True).start()
    # Open a UNIQUELY-versioned URL, not the bare "/", so the browser can't serve a
    # cached page without contacting the server (it caches "/" hard and won't even
    # ask). Every launch gets a fresh ?v=, guaranteeing current data.
    open_url = f"http://localhost:{PORT}/index.html?v={int(time.time() * 1000)}"
    if "--open" in sys.argv:
        Timer(0.6, lambda: _open_browser(open_url)).start()
    auto = "auto-exits when the browser closes; " if "--watchdog" in sys.argv else ""
    print(f"Market Explorer at http://localhost:{PORT}/  ({auto}Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()
