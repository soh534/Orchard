// selftest.js — smoke suite for the viz. Loads ONLY with /?selftest=1 (index.html appends this script).
//
// Discipline (why this exists): three shipped bugs — unwired nav buttons, a dock-refactor-rotted
// chartOpen flag, a single-page IPO fetch — all passed "verification" that called functions directly
// instead of driving the user's actual path. So this suite synthesizes REAL clicks and REAL key events
// on the REAL controls and asserts on what the user would see. No direct calls to app internals as
// ACTIONS (internals are read for assertions only, plus paint() to force frames in background tabs,
// where requestAnimationFrame is frozen).
//
// It saves and restores the persisted view, so running it never clobbers the saved layout.
(async () => {
  // A SECURITY IS ITS PERMANENT ID (2026-10-08): the suite keys securities by id as the page does - the tickers it names become ids once,
  // here, by the server (the page's own HELD, and the rest asked the same way)
  const ID = Object.assign({}, HELD, (await fetch("/members?held=" + ["AAPL", "MSFT", "NVDA", "VOO", "GLD", "ADBE", "AMAT", "GEV", "TLT", "IBIT", "USO", "FXE", "XLE", "QQQ", "SBUX"].join(",")).then(r => r.json())).held);
  const drawn = () => { paint(); return _drawnWin; };
  const settled = ms => until(() => { const W = drawn(); return !taskLayer().tasks.window && !!W && !W.pending && W.b >= 0; }, ms || 30000);   /* the window asked of the server has landed (2026-11-10: under load the step read the window before its click's ask landed) */   // the window's own stretch has landed and its candles are drawn (a jump asks the server for the stretch around the window)   // THE CANDLES DRAWN AND THE WINDOW OVER THEM { bv, a, b } (2026-10-11: one chart at every size; a < 0 = emptiness before the first candle)
  const drawnMidMs = () => {                        // THE MOMENT IN THE MIDDLE OF WHAT IS DRAWN - read off the drawn slots, not the view's own numbers
    const W = drawn(); if (!W || !W.bv.n || W.b < 0) { return null; }
    const a = Math.max(0, W.a), b = Math.min(W.bv.n - 1, W.b);
    return (slotMs(W.bv, a)[0] + slotMs(W.bv, b)[1]) / 2;
  };
  const days = (k0, k1, res) => ({ a: _calT.pre[Math.max(0, k0)], b: k1 >= dates.length - 1 ? "live" : _calT.post[k1], period: null, ...(res ? { res } : {}) });   // a window of trading days k0..k1 as two moments (the rig's worlds are written by their days; the newest day reads live)
  const periodBtn = name => [...$("stockPeriod").querySelectorAll("button")].find(b => b.textContent.trim() === name);
  const slots = () => { const W = drawn(); return W ? W.b - W.a + 1 : null; };   // how many slots the chart shows
  const winQ = (d0, d1) => "&t0=" + _calT.pre[_dayIdx.get(d0)] + "&t1=" + _calT.post[_dayIdx.get(d1)];   // a series' stretch in moments, from the first trading day's start to the last one's end (the page asks in moments, 2026-10-11)
  const lenIs = name => !taskLayer().tasks.window && view.period === periodBtn(name).dataset.back && /\d+ candles/.test(range());   // the period pressed (by its button's name) is the window's, its candles drawn and counted in the readout - once the press's own window ask has landed (2026-11-10: a period left by a step before met it while the press's reply was on its way, and that reply then moved a later window back)
  const lastDrawnMs = () => { const W = drawn(); return W && W.bv.n && W.b >= 0 ? slotMs(W.bv, Math.min(W.bv.n - 1, W.b))[1] : null; };   // the end of the last drawn candle, a moment
  const atClose = k => { const W = drawn(); if (!W || W.b < W.a) { return false; } const t = _calT.post[k], m = W.a + Math.floor((W.b - W.a) / 2); return slotMs(W.bv, m - 1)[1] <= t && t < slotMs(W.bv, m)[1]; };   // trading day k's end lies in the chart's middle slot, or in the gap just before it
  const t0 = Date.now(), fails = [], errs = [];
  window.addEventListener("error", e => errs.push(String(e.message).slice(0, 100)));
  window.addEventListener("unhandledrejection", e => errs.push("promise: " + String((e.reason && e.reason.message) || e.reason).slice(0, 90)));   // also catch rejected fetch/.then chains (server-derive callbacks) — a swallowed async error is the exact false-pass the "no uncaught errors" check must catch
  window.__noSlide = true;                          // the suite reads the treemap's places the moment a frame is drawn: no slide (a hidden tab's frames are frozen, a slide would never end). Real users never set this; teardown restores it to false.
  const savedView = localStorage.getItem(VIEWKEY);   // restored at the end — the test's clicks must not overwrite the user's saved layout
  if (window.__bootWindow) { await window.__bootWindow; }   // the boot's default window has landed: no step races its reply
  const _KD = (() => { const S = _slots[slotKey("1D")]; let n = S.n; while (n > 0 && S.ends[n - 1] > _life[1]) { n--; } return n; })();   // the kept trading days: the 1-day slots ended by the kept data's end - the slots themselves reach the live edge (2026-10-15), whose day is no kept day
  const dates = Array.from(_slots[slotKey("1D")].starts.subarray(0, _KD), nyDate), _calT = { pre: _slots[slotKey("1D")].starts.subarray(0, _KD), post: _slots[slotKey("1D")].ends.subarray(0, _KD) };   // THE RIG'S OWN DAY GRID: the kept trading days as the 1-day slots lay them
  const thumb = (id, k) => { $(id).value = k; $(id).dispatchEvent(new Event("input", { bubbles: true })); flush(); };   // the rig's hand on a slider: a set or a restore is a move (the cursor is a moment; the thumb alone holds nothing)
  const layerState = () => { const T = taskLayer(); return "layer{heavy " + T.heavy + ", queued " + T.queued.length + " [" + T.queued.map(t => String(t.key).slice(0, 40)).join("|") + "], tasks [" + Object.keys(T.tasks).map(k => k.slice(0, 40)).join("|") + "], candles loading " + Object.entries(_candleS.map).filter(([k2, e]) => e && e.loading).map(([k2]) => k2.slice(0, 50)).join("|") + ", drawn " + (_drawnWin ? (_drawnWin.pending ? "pending" : "ok n=" + (_drawnWin.bv && _drawnWin.bv.n)) : "none") + "}"; };   // the task layer as it stands, for a note
  const slotLabel = (kind, k) => { const S = paneSlots(kind); return S ? nyLabel(S.ends[Math.max(0, Math.min(S.n - 1, k))]) : ""; };   // a cursor set at the slider's notch k reads as the moment that slot ends (the cursor is a moment)
  const dayIx = ms => dayOf(ms);                   // a moment's kept trading day (a record's life is moments: first, last)
  const _dayIdx = new Map(dates.map((d, i) => [d, i])), _dayEndedBy = ms => slotEndedBy("1D", ms);   // the rig's date -> day index, and the last trading day ended by a moment (the page's own were deleted with its day grid)

  const box = document.createElement("div");
  box.style.cssText = "pointer-events:none;position:fixed;top:8px;right:8px;z-index:99999;background:#0d0f12;border:1px solid #3a4250;border-radius:6px;padding:10px 14px;font:12px/1.7 Consolas,monospace;color:#e6e6e6;max-width:460px;max-height:86vh;overflow:auto;box-shadow:0 4px 24px #000c";
  document.body.appendChild(box);                  // THE SUITE'S BOX TAKES NO HIT (2026-11-10, the dock step red 2 in 3 in a crowded run, green alone): it grows a line a step down over the page it tests, and a drop or a hit-test at a point under it found the box, not the app - harness scaffolding no real user has; read, never touched
  const lines = ["<b>selftest</b>"];
  const show = () => { box.innerHTML = lines.join(""); };
  const log = (ok, name, note) => {
    const stale = staleViews();                    // A VIEW-MODEL IS NEVER STALE (app/core.js): at every verdict, every live view's view-model equals one computed afresh - else a view reads something that is not state
    if (stale.length) { ok = false; note = String(note || "") + " · STALE VIEW-MODELS (a view reads something that is not state): " + stale.join(", "); }
    if (MEMORY_READS.length) { ok = false; note = String(note || "") + " · THE PAGE'S MEMORY READ WHERE STATE IS (a derivation or a need would not follow it): " + MEMORY_READS.join(", "); MEMORY_READS.length = 0; }   // THE PAGE'S MEMORY IS DECLARED (app/core.js): at every verdict, no view-model, derivation or need read it since the last
    (window.__selftestLog = window.__selftestLog || []).push({ ok, name, note: String(note || "") });   // the FULL record, readable by a probe — the page line is capped for the eye, and a failing sub-assert cut off mid-word is undiagnosable (2026-09-02)
    lines.push(`<div style="color:${ok ? "#13c08a" : "#f0455a"}" title="${String(note || "").replace(/"/g, "&quot;")}">${ok ? "✓" : "✗"} ${name}${note ? ` <span style="color:#6b7480">— ${String(note).slice(0, 90)}</span>` : ""}</div>`);
    if (!ok) { fails.push(name); }
    console.log((ok ? "PASS " : "FAIL ") + name + (note ? " — " + note : ""));
    show();
  };
  const stExec = async () => { $("indInput").value = "hl"; $("indEntry").value = "next_open"; $("indExit").value = "resting"; $("indStopForm").value = "replaced"; await execCtl(); };   // EVERY STRATEGY STATES ITS EXECUTION (2026-10-01): the steps below test what the chart drew before - bought at the next open, exits resting, a trailing stop replaced after each close; no unclear minute can happen there, so none is stated
  const click = el => { if (!el) { throw new Error("element missing"); } el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); flush(); };   // a click, and the frame it makes
  const key = (k, alt) => document.dispatchEvent(new KeyboardEvent("keydown", { key: k, altKey: !!alt, bubbles: true, cancelable: true }));
  const paint = () => { flush(); };                // the page's frame now: every need and view (app/core.js)
  const tradeDiff = (eng, hand, cs) => { let i = 0; while (i < eng.length && i < hand.length && eng[i] === hand[i]) { i++; } const lab = t => t.split(">").map(k => (cs && cs[+k] ? cs[+k].date || cs[+k].label : k)).join(">"); return "engine " + eng.length + ", by hand " + hand.length + "; they part at trade " + i + ": engine " + eng.slice(Math.max(0, i - 1), i + 3).map(t => t + " [" + lab(t) + "]") + " · by hand " + hand.slice(Math.max(0, i - 1), i + 3).map(t => t + " [" + lab(t) + "]") + " · last candle " + (cs && cs.length ? (cs[cs.length - 1].date || cs[cs.length - 1].label) + (cs[cs.length - 1].forming ? " (forming)" : "") : "-"); };   // where two trade lists part, with the candles' days
  const paneOf = id => { const c = (typeof _charts !== "undefined" && id) ? _charts.get(id) : null; return (c && c.box.isConnected) ? c.price : null; };   // THE CHART IS AN OBJECT (2026-10-31): a subject's price pane while its chart is in the list
  const paneText = id => { const p = paneOf(id); return p ? p.textContent : ""; };
  const fitShown = () => { const v = paneVis.value; return v ? v.base : null; };   // THE CLUSTERING PANE'S FIT as its picture was cut with it (the walk's output; its held fit is the walk's own)
  const leadCh = () => { const p = $("priceChart"); return p && p._ch ? p._ch : null; };   // the lead chart (the single chart's; a stack's SPY)
  const stackClear = () => { if (typeof _charts !== "undefined") { for (const c of [..._charts.values()]) { chartGone(c); } } };
  let seeSaid = "";                               // what seeEach found that did not land or did not agree (a step says it)
  const inReach = b => { const r = $("stockRoom").getBoundingClientRect(), L = $("stockBody").getBoundingClientRect(), q = b.getBoundingClientRect(), P = $("stockpane").getBoundingClientRect().height, lo = Math.min(Math.max(r.top - L.top, 0), L.height), hi = Math.max(Math.min(r.top - L.top + P, L.height), lo); return q.bottom - L.top >= lo - P && q.top - L.top <= hi + P; };   // a block in view or within a screen of it, by its own place in the list (from the room's top - the pane's one scroll - a pane's height down; a screen the pane's height)
  // step ten minutes silent at 808b663's gate): a stack is ranked by the window's gains, which land while a block is waited for - XLE, in view and
  // asked, was re-ranked 668 px up out of reach and its ask cancelled, and the wait looked a minute at where it had been. Each look scrolls to it.
  const seeEach = async (landed, ms, only) => {
    const body = $("stockBody"), blocks = only || [...body.querySelectorAll(".cpane")], tkOf = b => (b._ch ? tickerOf(b._ch.t) : "?");
    let all = blocks.length > 0;
    seeSaid = blocks.length ? "" : "no block";
    for (const b of blocks) { const look = () => { b.scrollIntoView({ block: "nearest" }); paint(); }; look(); const got = await until(() => { look(); return landed(b); }, ms || 60000); if (!got) { seeSaid += " " + tkOf(b) + " never landed;"; } all = got && all; }
    $("stockRoom").scrollTop = 0; paint();
    const agree = () => [...body.querySelectorAll(".cpane")].filter(b => b._ch && b._ch.rx.seen !== inReach(b));
    const placed = await until(() => { paint(); return !agree().length; }, 10000);   // back at its top as the page says it: what follows asks what lies in view there
    if (!placed) { const A = body.getBoundingClientRect(); seeSaid += " at the top the page's place differs from the block's: " + agree().slice(0, 4).map(b => { const q = b.getBoundingClientRect(); return tkOf(b) + " seen=" + b._ch.rx.seen + " top " + Math.round(q.top - A.top) + " bottom " + Math.round(q.bottom - A.top) + " of " + Math.round(A.height); }).join(", "); }
    return placed && all;
  };   // a known-empty chart area: no prior frame can satisfy a count
  const sgm = key => (servedGroup(key) || {});   // THE SERVED FACTS ARE THE REPLY'S (2026-10-27): a group's members / birth / purchase from the landed entry of its recipe; {} until one lands
  const groupLanded = async (key, ms) => (await until(() => !!sgm(key).members, ms || 60000)) ? sgm(key).members : null;   // a group's members, once the server's reply carried them (the entry's, never the record's)
  // A RIG BASKET (2026-10-08: a group is its RECIPE - the page never hands over names): the S&P 500's names ranked lo..hi by market cap
  // as of a close; the server computes them and its reply carries them onto the group's record (sgm(key).members, .born, .from - dates)
  const rigRecipe = (atIdx, lo, hi) => ({ kind: "rank", set: "sp500", as_of: _calT.post[atIdx], measure: "marketcap", window: 21, res: "1D", lo, hi });   // as of the END of trading day atIdx - a moment (2026-10-11): chosen from that day's candles
  const RX = (d, entry, exit) => { for (const ln of d.rule.buy) { ln.exec = entry; } for (const ln of d.rule.sell) { ln.exec = exit; } return d; };   // a strategy chip whose buy lines act `entry` and sell lines `exit` (each line states its execution, 2026-10-17)
  const specExec = sp => { const m = /^rule:([A-Za-z0-9_-]+)$/.exec(sp || ""); if (!m) { return null; } const j = JSON.parse(atob(m[1].replace(/-/g, "+").replace(/_/g, "/"))); return [...new Set(j.buy.map(l => l.exec))].join(",") + "/" + [...new Set(j.sell.map(l => l.exec))].join(","); };   // a strategy chip's spec -> its buy lines' executions / its sell lines'
  const execUI = (set, d, entry, exit) => { d.rule.buy.forEach((_ln, i) => set("buy." + i, "exec", entry)); d.rule.sell.forEach((_ln, i) => set("sell." + i, "exec", exit)); };   // the same through each line's own select in the editor
  // A WAIT SPENDS THE SERVER'S OWN TIME (2026-11-04, world's finding: every wait that ended a step was a wall-clock assertion while an ask of the page was still working, so a loaded machine reddened correctness steps; 9 of the gate's red lines were one such clock): a wait's budget counts each reply's work on the server (X-Ask-Work, its thread's CPU) and the wall only while the page has no ask in flight. A slow server cannot fail a correctness step; a page that never asks still fails; a page looping asks still ends; an ask that never answers is the suite's cap to say. How slow is the slow-ask log's and the machine's map's to show, never the suite's to redden.
  const __ask = window.__ask = window.__ask || { flying: 0, work: 0, idle: 0, last: Date.now(), credited: 0 };
  const spent = () => { const now = Date.now(); if (__ask.flying === 0) { __ask.idle += now - __ask.last; } __ask.last = now; return __ask.idle + __ask.work; };
  const until = async (f, ms) => {
    const s = spent(); let quiet = 0;
    for (;;) {
      try { if (f()) { return true; } } catch (e) {}
      const used = spent() - s;
      if (__ask.flying > 0) { quiet = 0; }
      if (used >= ms && ((__ask.flying === 0 && ++quiet > 4) || used >= 2 * ms)) { return false; }   // the budget spent: the last reply gets its frames to draw
      await new Promise(r => setTimeout(r, 250)); paint();
    }
  };
  const lands = async (p, ms) => { let done = false; p.then(() => { done = true; }, () => { done = true; }); await until(() => done, ms); return done; };   // a promise settled, within a wait's budget
  const frameNo = token => window[token] || 0;      // server-fed panes bump a frame counter (window.__mapFrame / __rankFrame) each time a RESOLVED frame draws — read to prove a redraw actually happened
  const awaitFrame = (predicate, ms) => until(predicate, ms || 8000);
  const mapFrameIs = (predicate, ms) => until(() => mapLanded() && predicate(), ms || 60000);   // THE TREEMAP'S CURRENT FRAME (2026-11-02): the frame asked is the frame drawn (no reply on its way, no job) and it is the one meant - a held frame that happens to match (the sector map sized by the measure before) is never read   // wait until a server-fed pane's data-* STAMP matches the intended frame (right metric/date/focus/live-ness). The stamp is written ONLY on a resolved draw, so this is never satisfied by the kept stale frame or a "computing…" placeholder; a draw that never lands times out (fail-loud) instead of passing on the old picture. Pair with frameNo() when a check must also prove the redraw was not a no-op.
  const mapStamp = a => { const m = $("map"); return m ? m.getAttribute("data-" + a) : null; };   // treemap frame stamp: asof (cursor date | "live") · group · focus · live · rows
  const rankStamp = a => { const b = $("rankBody"); return b ? b.getAttribute("data-" + a) : null; };   // List frame stamp: metric · asof · rows
  const visible = el => el && el.offsetParent != null;
  const range = () => $("stockRange").textContent;
  // charted (its candles drawn: the head names it and the range counts its candles), panels open - never a leftover of another step; the
  // function it returns puts back what was there before (the panes, the pick, the chart's window).
  const stage = async o => {
    const was = { dock: { ..._dockOpen }, panel: panelOpen, tk: selectedTicker, view: { ...view } };
    if (o.chart) {                                   // the name charted first (a panel sharing the chart's area - Fundamentals - would hide it)
      if (stackMode) { exitStack(); }
      _dockOpen.chart = true; selectedTicker = o.chart; paint();
      if (!(await until(() => visible($("stockpane")) && $("stockTk").textContent.trim().startsWith(tickerOf(o.chart)) && /\d+ candles/.test(range()), 30000))) { throw new Error("the stage: " + tickerOf(o.chart) + " never charted (" + range() + ")"); }
    }
    for (const p2 of o.panels || []) { if (p2 === "strategy") { panelOpen = true; } else { _dockOpen[p2] = true; } }
    paint();
    return () => { Object.assign(_dockOpen, was.dock); panelOpen = was.panel; selectedTicker = was.tk; setView(was.view, true); paint(); };   /* the one write path: a window restored by hand kept the slot count of the window before it */
  };
  const liveEdgeDate = () => (_shownBv && _shownBv.n && _shownBv.t === _shownStock) ? _shownBv.candles[_shownBv.n - 1].date : dates[dates.length - 1];   // the newest candle's trading day, as the header prints it
  const rankOn = () => $("measureAs").value === "rank", setRank = on => { $("measureAs").value = on ? "rank" : "area"; $("measureAs").dispatchEvent(new Event("input", { bubbles: true })); flush(); };   // the measure AS RANK (was the even checkbox, 2026-09-05)
  const orderIs = () => $("cluOrder").value, setOrder = v => { $("cluOrder").value = v; $("cluOrder").dispatchEvent(new Event("input", { bubbles: true })); flush(); };   // cluster order: "tree" (the clustering's own order) | "alpha" (2026-09-05; replaced sort groups)
  // THE WIRE LOG, the page's side (2026-10-02, the intermittent "Failed to fetch"): a fetch that fails at the network keeps its error, its
  // message tagged with the URL, the time it took to fail, the clock and the browser's own resource timing for it (connected? request
  // sent? a first byte?) - a step that catches it prints all that in its FAIL line - and every such failure is collected in
  // window.__wireFails, which suite.py prints after the result (information, never a step).
  window.__wireFails = window.__wireFails || [];
  if (!window.__wireWrapped) {
    window.__wireWrapped = true;
    const fetch0 = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = typeof input === "string" ? input : (input && input.url) || String(input), t0 = performance.now(), at = new Date().toISOString().slice(11, 23);
      spent(); __ask.flying++;
      const began = Date.now();
      try {
        const reply = await fetch0(input, init), work = +reply.headers.get("X-Ask-Work"), now = Date.now();
        const credit = Math.min(work, now - Math.max(__ask.credited, began));   // a wait never runs faster than the wall: five asks landing together are credited once over the time they share
        if (credit > 0) { __ask.work += credit; __ask.credited = now; }
        return reply;
      } catch (e) {
        if (e && e.name === "TypeError") {
          const ms = Math.round(performance.now() - t0);
          const rt = performance.getEntriesByType("resource").filter(x => x.name.endsWith(url) && x.startTime >= t0 - 1).pop();   // THIS request's entry: its URL, begun at or after this fetch (an older request to the same path is not it)
          const tim = rt ? `connect ${Math.round(rt.connectEnd - rt.connectStart)} ms, request sent at +${Math.round(rt.requestStart - rt.startTime)} ms, first byte ${rt.responseStart ? "+" + Math.round(rt.responseStart - rt.startTime) + " ms" : "none"}, protocol ${rt.nextHopProtocol || "?"}` : "no resource timing (no connection?)";
          const tag = `[${(init && init.method) || "GET"} ${url.slice(0, 160)} sent ${at}, failed after ${ms} ms; ${tim}]`;
          window.__wireFails.push(e.message + " " + tag);
          try { e.message = e.message + " " + tag; } catch (_) {}
        }
        throw e;
      } finally { spent(); __ask.flying--; }
    };
  }
  const only = new URLSearchParams(location.search).get("only"), from = new URLSearchParams(location.search).get("from");   // /?selftest=1&only=<text>: run the steps whose name contains it - one step under the lens (the baseline below still runs; a step that stands on an earlier step's state says so by failing alone); &from=<text>: run from the first step whose name contains it to the end (a failure that needs the steps before it)
  const to = new URLSearchParams(location.search).get("to");   // &to=<text>: stop after the first step whose name contains it (with from=, a window of steps)
  let reached = !from, past = false;
  const onlyAny = only ? only.split("||").map(x => x.trim()).filter(Boolean) : null;   // several steps at once: their names' parts joined by || (2026-10-31: a push proves the steps it touches, in one run)
  const step = async (name, fn) => { if (from && !reached && name.includes(from)) { reached = true; } if (past || !reached || (onlyAny && !onlyAny.some(x => name.includes(x)))) { return; } if (to && name.includes(to)) { past = true; } const n0 = (window.__selftestLog || []).length, t0s = Date.now(); try { await fn(); } catch (e) { log(false, name, e.message || e); } const secs = Math.round((Date.now() - t0s) / 100) / 10; for (const r of (window.__selftestLog || []).slice(n0)) { r.secs = secs; } };   // every step's seconds ride on its records: a run that outlives its budget says where the time went

  // Probe the save-list POST reply NOW, while the connection pool is still empty, and report it at
  // its narrative position (12b) later. Browsers cap ~6 connections per origin; run mid-suite it
  // competed with minute-bar / fundamentals fetches and aborted, failing for a reason that
  // had nothing to do with what it tests. WHEN a probe runs and WHERE it is reported are separate
  // concerns — coupling them made a real guard unreliable, which is how guards get ignored.
  const postProbe = (async () => {
    const attempt = async ms => {
      const ctrl = new AbortController(), kill = setTimeout(() => ctrl.abort(), ms);
      try {
        const r = await fetch("/watchlist?add=" + encodeURIComponent("@@@"), { method: "POST", signal: ctrl.signal });
        return { code: r.status, body: await r.json() };
      } catch (e) { return { code: 0, err: String(e.message || e).slice(0, 60) }; } finally { clearTimeout(kill); }
    };
    let r = await attempt(8000);
    if (r.code === 0) { await new Promise(s => setTimeout(s, 1500)); r = await attempt(20000); }
    return r;
  })();

  // 0 — deterministic baseline: a restored "today · LIVE" window boots to an EMPTY map until the
  // snapshot lands, and a restored SECTORS view makes every chart step assert against the wrong
  // pane. Start from 1M, sectors off; the saved view (whatever it was) is restored at the end.
  await until(() => _subjects, 60000);                // every row's menus are the server's set: a step run alone meets it as one run after others does, whichever ask answers first
  $("tileWindow").value = "-21"; $("tileWindow").dispatchEvent(new Event("change")); flush();
  if (typeof stackMode !== "undefined" && stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); }   // the stack steps aside: the pressed source pressed again
  if (typeof _dockOpen !== "undefined" && !_dockOpen.map) { click($("dockMap")); }   // a saved layout with the treemap closed would fail every map assertion
  if (typeof _dockOpen !== "undefined" && _dockOpen.comove) { click($("dockComove")); }   // co-move CLOSES for the run: its ~2500-element pane rides every paint() and turned the suite glacial (check 15f reopens it briefly, then restores); the saved layout comes back at the end
  if ($("mapUniverse").value !== "sp500") { $("mapUniverse").value = "sp500"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush(); }   // deterministic baseline: a saved WORLD view put 1088 names and a cold 26-frame naming under every early chart / events check (2026-09-06: five reds from one leftover view); 15g2 exercises the world universe itself
  if ($("sizeMetric").value !== "price") { $("sizeMetric").value = "price"; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true })); flush(); }   // deterministic baseline: a saved measure with zero-area tiles (spectrum alignment, 2026-09-08) starved the tile-click and veil checks
  if ($("colorMetric").value !== "return") { $("colorMetric").value = "return"; $("colorMetric").dispatchEvent(new Event("input", { bubbles: true })); flush(); }
  if ($("cmNode").value !== "zoom") { $("cmNode").value = "zoom"; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); flush(); }   // deterministic baseline: a saved "solid" node mode draws no atom dots, and the pane's landing check reads them (2026-09-08)
  if ($("clusterTile").value !== "members") { $("clusterTile").value = "members"; $("clusterTile").dispatchEvent(new Event("input", { bubbles: true })); flush(); }   // deterministic baseline: member tiles (2026-09-08)
  for (const id of ["cmPredict", "mapPredict"]) { if ($(id) && $(id).value !== "off") { $(id).value = "off"; $(id).dispatchEvent(new Event("input", { bubbles: true })); flush(); } }   // deterministic baseline: no prediction mode (2026-09-09)
  _cur = { map: null, pane: null, rank: null };      // deterministic baseline: the pane's cursor parks at the LIVE EDGE on its next paint (the pane's own init law). The view is re-saved on pagehide/beforeunload, so a storage clear before the navigation never sticks: the last probe's pane cursor (2021-03-01, the COVID year: an S&P root of two masses) became a run's start state (2026-09-08)
  $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); flush();   // deterministic baseline: cluster-grouped treemap tiles change the tile-click checks' geometry (15g exercises the control itself)
  $("colorOffset").value = "-21"; $("colorOffset").dispatchEvent(new Event("change", { bubbles: true })); flush();   // deterministic baseline: a persisted FUTURE offset shifts every map color to cursor+offset values, so map-color waits can never settle (the 2026-08-26 hang); −21 trailing evaluates AT the cursor ("now" is gone — color owns its window)
  if (rankOn()) { setRank(false); }
  if (orderIs() !== "tree") { setOrder("tree"); }    // deterministic baseline: the clustering's own order   // deterministic baseline: persisted EVEN sizing flattens tile geometry (the biggest-tile picks and area expectations assume metric-sized tiles)
  if (!$("markBands").checked) { click($("markBands")); }   // deterministic baseline: check 2b asserts the veil marks against the readout, so the veils must be ON for the run
  if ($("volOffex").checked) { $("volOffex").checked = false; $("volOffex").dispatchEvent(new Event("change")); flush(); }   // the off-exchange split off for the run: its default (2026-09-13), and a cold minute fetch would otherwise ride every chart step
  if ($("ownMode").value !== "raw") { $("ownMode").value = "raw"; $("ownMode").dispatchEvent(new Event("change", { bubbles: true })); flush(); }   // RAW prices for the run: a saved ÷ lens (own-moves) is a different series with its own warm-up nulls, and it silently re-based every gain/ledger/period assertion downstream — 15i2 exercises the lens itself
  paint();

  // 1 — boot: data arrived, the treemap drew tiles. Tiles are now SERVER-computed (/derive, [[server-computes-client-renders]]):
  // deriveGet returns null while the fetch is in flight (the map shows "computing…"), so the tile count
  // is 0 for a beat after boot — poll until the first server frame lands (until() re-kicks the store via
  // paint() each try). Every downstream chart check depends on tiles existing here, so this is the gate.
  await step("boot: data + treemap tiles", async () => {
    if ($("mapUniverse").value !== "sp500") { $("mapUniverse").value = "sp500"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush(); }   // the suite tests the S&P default deterministically — a persisted "expanded" view would spend the boot budget on the ~100MB cold slice (the saved view is restored at the end)
    const ok = await until(() => dates.length > 1000 && document.querySelectorAll("#map rect").length > 10, 60000);   // the first frame stands at the live edge: it waits for the feed's whole-market reply and the store's tails once (2026-10-15)
    log(ok, "boot: data + treemap tiles", dates.length + " dates, " + document.querySelectorAll("#map rect").length + " tiles");
  });

  // 1b — a POSITIVE (lead-lag) color offset must render without throwing. The gap this closes
  // (2026-08-30): a TDZ read of the render cursor hid behind the positive-offset branch — every
  // view was the first boot in any environment to take the branch (black page, named by the banner).
  // A code path only reachable by a control value the suite never sets is an UNTESTED code path.
  await step("positive color offset renders (lead-lag branch)", async () => {
    const was = $("colorOffset").value;
    $("colorOffset").value = "+5"; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); paint();
    const drew = await until(() => $("legAt").style.display !== "none" && /5 candles forward/.test($("legAt").textContent), 10000);   // the legend says the window as the server words it
    const noBanner = !document.getElementById("bootErr");
    const bPast = _calT.post[dates.length - 30], d = await fetch("/gderive?name=return&kind=own&swin=126&sres=1D&sb=" + bPast + "&b=" + bPast + "&win=%2B5&set=sp500&res=1D").then(r => r.json()).catch(e => ({ error: String(e) }));
    const served = !d.error && !d.undef && Object.keys(d.values || {}).length >= 5;
    $("colorOffset").value = was; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); paint();
    log(drew && noBanner && served, "positive color offset renders (lead-lag branch)",
        "legAt: \"" + $("legAt").textContent.slice(0, 40) + "\" · no error banner: " + noBanner + " · the circles' forward return at a past cursor served=" + served + (d.error ? " (" + String(d.error).slice(0, 80) + ")" : " (" + Object.keys(d.values || {}).length + " values)"));
  });

  // 2 — open the chart THROUGH the UI: dock tab if parked, then a real tile click.
  // Pick a FULL-HISTORY tile deliberately: trailing periods clamp at the listing date (dataFloor),
  // so a post-2018 listing makes "6M" correctly read <126d and the fixed-span asserts below misfire
  // (a random middle tile once landed on a 28-day-old name and failed four checks).
  await step("open chart via tile click", async () => {
    if (!visible($("stockpane"))) { click($("dockChart")); paint(); }
    await until(() => document.querySelectorAll("#map rect").length > 10, 8000);   // let the treemap SETTLE — check 2 runs right after boot; a click into a still-transitioning treemap once charted a sector composite instead of the leaf
    const pick = () => {                              // a FULL-HISTORY leaf (trailing periods clamp at the listing date, so a young name makes the fixed-span asserts below misfire)
      const tiles = [...document.querySelectorAll("#map rect")].filter(r => (+r.getAttribute("width") || 0) > 20);
      const full = tiles.find(r => { const d = d3.select(r).datum(); const s = d && d.data && d.data.row && d.data.row.s; return s && s.first === _life[0]; });   // first = the record's life's start (metadata; the page holds no price arrays): the life's start = listed since the kept data began
      return full || tiles[Math.floor(tiles.length / 2)] || null;
    };
    let drew = false, wantTk = null;
    for (let attempt = 0; attempt < 3 && !drew; attempt++) {   // retry with a fresh pick: the first click can race a settling treemap/dock layout — assert it charts the CLICKED leaf, not just any non-empty label (the old false-pass)
      const target = pick();
      wantTk = (() => { const d = target && d3.select(target).datum(); const s = d && d.data && d.data.row && d.data.row.s; return s ? s.t : null; })();
      if (!target || !wantTk) { break; }
      click(target); paint();
      drew = await until(() => visible($("stockpane")) && selectedTicker === wantTk && $("stockTk").textContent.trim().startsWith(tickerOf(wantTk)), 6000);   // the clicked security charted, its ticker in the header
    }
    log(drew, "open chart via tile click", drew ? wantTk + " charted" : "wanted " + wantTk + ", got \"" + $("stockTk").textContent.trim().split(" ")[0] + "\"");
  });

  // 2b — the rank-bands readout and its on-map highlight are ONE computation: five means in the
  // legend (four "·" separators), and the solid-outlined (top 20%) / dashed (bottom 20%) tile
  // counts must equal the readout's own rounded band boundaries over the drawn tiles exactly.
  await step("rank-band readout == on-map cohort marks", async () => {
    paint(); await mapFrameIs(() => $("map").querySelectorAll("g.leaf").length > 10);   // the current frame (a held one sized by another measure carries another ranking)
    const legT = $("legBands");
    const shown = legT.style.display !== "none" && /\((\d+)(?:[–-](\d+))? ea\)/.test(legT.textContent);
    if (!shown) { log(true, "rank-band readout == on-map cohort marks", "readout hidden this frame (too few names / ego) — nothing to mark"); return; }
    const seps = (legT.textContent.match(/·/g) || []).length;
    let solid = 0, dashed = 0, plain = 0;
    for (const g of document.querySelectorAll("#map g.leaf")) {
      const rs = g.querySelectorAll("rect");
      if (rs.length >= 2) { if (rs[1].getAttribute("stroke-dasharray")) { dashed++; } else { solid++; } }
      else { plain++; }
    }
    const T = solid + dashed + plain;              // the readout's boundary rule, re-derived: band k = ranks [round(kN/5), round((k+1)N/5))
    const expTop = Math.round(T / 5), expBot = T - Math.round(4 * T / 5);
    const ok = seps === 4 && solid === expTop && dashed === expBot;
    log(ok, "rank-band readout == on-map cohort marks", `5 means (${seps + 1} shown) · solid ${solid}/${expTop} · dashed ${dashed}/${expBot} · plain ${plain} of ${T}`);
  });

  // 3 — period button: daily readout with both window gains
  await step("the pane's window is moments: with the Strategy pane open, a period that moves the chart to a coarser size draws, the window kept, no error", async () => {
    const back = await stage({ chart: ID.AAPL, panels: ["strategy"] });
    let ok = false, note = "";
    const skWas = $("strategy").value, errs = [], onErr = e => { errs.push(e.message || String(e.reason || e)); };
    window.addEventListener("error", onErr);
    try {
      const d = chipOf({ key: "cmf", id: _indSeq++, color: pickIndColor(), period: 20 }); activeInds.push(d); flush();
      setStrategy("signal"); paint();
      $("sigPick").value = String(d.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); paint();
      click(periodBtn("6M")); paint();
      await until(() => lenIs("6M"), 15000); await until(() => { paint(); return stratFrame.value.BS === true || !!stratFrame.value.BS; }, 15000);
      const fine = $("stockInterval").value, t0Fine = stratFrame.value.la;
      click(periodBtn("Max"));                                               // the size moves when the window lands: every frame from here on, the handles are still the finer size's until they are laid again
      const moved = await until(() => { paint(); return $("stockInterval").value !== fine; }, 30000);
      paint();
      const F = stratFrame.value, res = $("stockInterval").value, S = bktSlots();
      const coarser = moved && res !== fine, slotsOk = !S || (F.BS && F.a >= 0 && F.b < S.n && F.a <= F.b && typeof F.la === "string" && !/Invalid/.test(F.la));
      await until(() => { paint(); return !!bktSlots(); }, 30000);
      const F2 = stratFrame.value, kept = F2.BS && F2.a >= 0 && F2.b < bktSlots().n;
      ok = coarser && slotsOk && kept && errs.length === 0;
      note = "from " + fine + " (" + t0Fine + ") to " + res + ": the frame's slots of the new size " + slotsOk + ", held once its slots landed " + kept + (errs.length ? " · threw " + errs[0] : " · no error");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      window.removeEventListener("error", onErr);
      setStrategy("none"); if (skWas !== "none") { setStrategy(skWas); }
      activeInds.splice(activeInds.findIndex(x => x.key === "cmf" && x.period === 20), 1); flush(); back();
    }
    log(ok, "the pane's window is moments: with the Strategy pane open, a period that moves the chart to a coarser size draws, the window kept, no error", note);
  });

  await step("a pane behind a tab asks nothing: the List behind another pane's tab asks no rows as the moment moves, its last rows stand, and its tab's click asks for the moment it shows", async () => {
    let ok = false, note = "";
    const was = { dock: { ..._dockOpen }, tree: _dockTree, cur: _cur.rank, fetch: window.fetch }, asked = [];
    try {
      _dockOpen.rank = true; _dockOpen.events = true; paint();
      const f = () => dockFind(_dockTree, "rank");
      await until(() => { paint(); return !!f(); }, 10000);
      const placed = f(), together = placed && placed.stack.panels.includes("events");
      if (!together) {
        const e = dockFind(_dockTree, "events");
        if (e) { e.stack.panels.splice(e.stack.panels.indexOf("events"), 1); }
        f().stack.panels.push("events"); _dockTree = dockNorm(_dockTree); _dockVer++; paint();
      }
      const st = f().stack, show = id => { st.active = st.panels.indexOf(id); _dockVer++; paint(); };
      show("rank");
      await until(() => { paint(); const M = listModel.value; return !!M && !M.wait; }, 120000);
      window.fetch = (u, o) => { const su = String(u); if (su.startsWith("/derive?name=rankrows")) { asked.push(su); } return was.fetch(u, o); };
      show("events");
      const hidden = !paneShows("rank");
      const R = paneRangeT("rank");
      paneSet("rank", R.hi - 7 * 86400e3); paint();
      await new Promise(r => setTimeout(r, 1500)); paint();
      const none = asked.length === 0, kept = !!listShown.value;
      show("rank");
      const back = await until(() => { paint(); return asked.length > 0; }, 15000);
      ok = hidden && none && kept && back;
      note = "behind the tab it does not show " + hidden + " · asked nothing as its moment moved " + none + " · its last rows stand " + kept + " · the tab's click asks " + back + " (" + asked.length + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { window.fetch = was.fetch; _cur.rank = was.cur; _dockTree = was.tree; Object.assign(_dockOpen, was.dock); _dockVer++; paint(); }
    log(ok, "a pane behind a tab asks nothing: the List behind another pane's tab asks no rows as the moment moves, its last rows stand, and its tab's click asks for the moment it shows", note);
  });

  await step("a kept id the world no longer has is said in words where it is asked: the chart's pick, the Signal test's stock, a candle ask; the current id offered where the ledger joined it, charted only by a click", async () => {
    let ok = false, note = "";
    const was = { tk: selectedTicker, dock: { ..._dockOpen }, stack: stackMode, fetch: window.fetch }, GONE = "GONE@2020-01-01", JOINED = "OLD@2020-01-01", NOW = ID.AAPL;
    const place = () => { const e = document.querySelector(".dplace"); return e ? e.textContent : ""; };
    try {
      const r0 = await (await fetch("/members?find=" + encodeURIComponent(GONE))).json();
      const c0 = await (await fetch("/candles?ticker=" + encodeURIComponent(GONE) + "&res=1D&eth=0")).json();
      const b0 = await (await fetch("/backtest?strategy=signal&W=21&t0=1514869200000&t1=" + _life[1] + "&res=1D&benchmark=" + encodeURIComponent(held("SPY")) + "&spec=sma:50&ticker=" + encodeURIComponent(GONE))).json();
      const words = GONE + " is not in the world", served = r0.said === words && r0.now == null && c0.error === words && b0.error === words;
      stackMode = false; _dockOpen.chart = true; selectedTicker = GONE; paint();
      const saidGone = await until(() => { paint(); return place().includes(words); }, 30000);
      const noneOffered = !document.querySelector(".dplaceGo");
      window.fetch = (u, o) => String(u).startsWith("/members?find=" + encodeURIComponent(JOINED)) ? Promise.resolve(new Response(JSON.stringify({ members: [], said: JOINED + " is now " + NOW, now: NOW }))) : was.fetch(u, o);   // the server's reply for an id the ledger joined (its own rig: dataset_query)
      _fetchErr = null; selectedTicker = JOINED; paint();
      const saidJoined = await until(() => { paint(); return place().includes(JOINED + " is now " + NOW); }, 30000);
      const stood = selectedTicker === JOINED;                                   // offered, never swapped in unasked
      const go = document.querySelector(".dplaceGo"), offered = !!go && go.textContent.includes(NOW);
      if (go) { go.click(); paint(); }
      const charted = await until(() => { paint(); return selectedTicker === NOW && chartable(NOW); }, 30000);
      ok = served && saidGone && noneOffered && saidJoined && stood && offered && charted;
      note = "the server's words the same at three asks " + served + " (" + JSON.stringify([r0.said, c0.error, b0.error]).slice(0, 120) + ") · gone: said at the pick " + saidGone + ", nothing offered " + noneOffered + " · joined: said " + saidJoined + ", the pick stood " + stood + ", offered " + offered + ", charted on the click " + charted + " · '" + place().slice(0, 80) + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { window.fetch = was.fetch; _fetchErr = null; _fetchNow = null; _fetchWant = null; selectedTicker = was.tk; stackMode = was.stack; Object.assign(_dockOpen, was.dock); paint(); }
    log(ok, "a kept id the world no longer has is said in words where it is asked: the chart's pick, the Signal test's stock, a candle ask; the current id offered where the ledger joined it, charted only by a click", note);
  });

  await step("a wait spends the server's own time: a wait with no ask in flight runs on the wall and ends; an ask in flight spends nothing until its reply says what it cost, and never faster than the wall; every reply, forwarded or not, says its work and its end", async () => {
    let ok = false, note = "";
    try {
      const w0 = Date.now(), none = await until(() => false, 1500), wIdle = Date.now() - w0;
      const idleOk = none === false && wIdle >= 1500 && wIdle < 6000;
      const own = await fetch("/edge?eth=0"), fwd = await fetch("/derive?" + new URLSearchParams({ name: "return", set: "sp500macro", b: String(lifeEnd()), win: "-21", res: "1D" }).toString());
      await own.text(); await fwd.text();
      const stamped = r => r.headers.get("X-Ask-Work") != null && +r.headers.get("X-Ask-Ended") > 1e9;
      const n = 1000 + Math.floor(Math.random() * 8000), s0 = spent(), wall0 = Date.now(), work0 = __ask.work;
      const p = fetch("/derive?" + new URLSearchParams({ name: "sum:" + n + "(dollars)", set: "sp500macro", b: String(lifeEnd()), win: "-21", res: "1D" }).toString());
      await new Promise(r => setTimeout(r, 1000));
      const during = spent() - s0;                                                  // in flight a second: the wall is not spent
      const reply = await p; await reply.text();
      const after = spent() - s0, wall = Date.now() - wall0, charged = __ask.work - work0;
      const flyingOk = during < 300, chargedOk = charged > 0 && charged <= wall + 50 && after <= wall + 50;
      ok = idleOk && stamped(own) && stamped(fwd) && flyingOk && chargedOk;
      note = "with nothing in flight it ended on the wall " + idleOk + " (" + wIdle + " ms) · both replies stamped " + stamped(own) + " " + stamped(fwd) + " · a second of an ask in flight spent " + during + " ms · on landing charged " + Math.round(charged) + " ms of its " + wall + " ms wall (its reply said " + reply.headers.get("X-Ask-Work") + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    log(ok, "a wait spends the server's own time: a wait with no ask in flight runs on the wall and ends; an ask in flight spends nothing until its reply says what it cost, and never faster than the wall; every reply, forwarded or not, says its work and its end", note);
  });

  await step("a cancel reaches the work: an ask the page drops (its connection closed, no cancel sent) stops within a member's candles by the server's own stamp, its job given by the worker; a job already cancelled is never started", async () => {
    let ok = false, note = "";
    try {
      const n = 100 + Math.floor(Math.random() * 800), name = "sum:" + n + "(ema:9(dollars))", b = lifeEnd();   // a line with no reach (indicators.reach): its whole table is the work, so there is work to stop
      const q = "/derive?" + new URLSearchParams({ name, set: "sp500macro", b: String(b), win: "-21", res: "1D" }).toString();
      const ctl = new AbortController();
      fetch(q, { signal: ctl.signal }).catch(() => {});
      await new Promise(r => setTimeout(r, 700));
      ctl.abort();
      const find = async () => { const d = await (await fetch("/asks")).json(); const C = d.clustering || {}; const key = "sum%3A" + n + "%28"; return { running: (C.asks || []).some(a => a.path.includes(key)), done: (C.done || []).filter(a => a.path.includes(key)).pop() }; };
      let seen = null, s0 = spent();
      while (spent() - s0 < 30000) { const f = await find(); if (!f.running && f.done) { seen = f.done; break; } await new Promise(r => setTimeout(r, 100)); }
      const stopped = seen && seen.stopped_ms != null && seen.stopped_ms <= 1500, gaveJob = seen && /[?&]job=ask-/.test(seen.path);
      const job = "rig-never-" + n;
      await fetch("/cancel?job=" + job);
      const t0 = performance.now();
      const reply = await (await fetch(q + "&job=" + job)).json();
      const never = reply.aborted === job, fast = performance.now() - t0 < 1500;
      ok = stopped && gaveJob && never && fast;
      note = "dropped: stopped " + (seen ? seen.stopped_ms : "?") + " ms after its cancel, after " + (seen ? seen.wall : "?") + " s, its job the worker's " + gaveJob + " · a job already cancelled: " + JSON.stringify(reply).slice(0, 60) + " in " + Math.round(performance.now() - t0) + " ms";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    log(ok, "a cancel reaches the work: an ask the page drops (its connection closed, no cancel sent) stops within a member's candles by the server's own stamp, its job given by the worker; a job already cancelled is never started", note);
  });

  await step("at the live edge a pass is superseded only by a landed newer pass or by a person's own move: a pass slower than the clock's step lands, its asks one in flight, the next pass asks where the data reaches then, a hand's move takes over at once", async () => {
    let ok = false, note = "";
    const was = { dock: _dockOpen.map, edge: _edge, fetch: window.fetch, cur: _cur.map };
    const asked = [], gate = { hold: true };
    try {
      _dockOpen.map = true; paneSet("map", null); paint();
      const settled = () => { paint(); const M = treemapModel.value; return !!M && !M.wait && !paneBusy("map"); };
      await until(settled, 240000);
      const real = paneRangeT, hi0 = real("map").hi - 300000;   // the frozen world's data never moves on: the rig's edge stands five minutes before its end and moves with the rig's own clock (the page's own tick sets _edge back to the frozen moment)
      was.range = real;
      let bump = 0;
      paneRangeT = k => { const R = real(k); void _edge; return R && k === "map" ? { ...R, hi: hi0 + bump } : R; };
      const clock = () => { bump += 60000; _edge = _edge + 1; paint(); };
      _passAt.map = hi0; paint();
      await until(settled, 240000);
      const t0 = paneT("map"), size = () => asked.filter(u => u.startsWith("/derive?"));
      window.fetch = (u, o) => {                                                // every /derive held until the step lets it go: a pass as slow as it needs
        const s = String(u);
        if (s.startsWith("/derive?")) { asked.push(s); return new Promise(res => { const go = () => { if (!gate.hold) { res(); } else { setTimeout(go, 50); } }; go(); }).then(() => was.fetch(u, o)); }
        return was.fetch(u, o);
      };
      clock();                                                                  // the clock's step, nothing on its way: a new pass, at the new moment
      const t1 = paneT("map"), moved = t1 > t0;
      await until(() => { paint(); return size().length > 0; }, 10000);
      const n1 = size().length;
      clock(); const a = paneT("map"); clock(); const b = paneT("map");   // the clock twice more while it is on its way
      const held = a === t1 && b === t1, noneNew = size().length === n1, oneMoment = size().every(u => u.includes("b=" + t1));
      gate.hold = false;                                                        // the pass may land
      const landed = await until(() => { paint(); return paneT("map") > t1; }, 60000);   // landed: the next pass asks where the data reaches now, the minutes between skipped
      const why = () => { const L = taskLayer(), M = treemapModel.value; return JSON.stringify({ at: _passAt.map, hi: paneRangeT("map").hi, t: paneT("map"), busy: paneBusy("map"), wait: M && M.wait, tasks: Object.values(L.tasks).filter(t => t.pane === "map").map(t => t.key || t.label), queued: L.queued.filter(t => t.pane === "map").map(t => t.key || t.label), jobs: Object.values(_jobs).filter(j => j.pane === "map").map(j => j.label || j.what) }).slice(0, 400); };
      const whyLanded = landed ? "" : " · why: " + why();
      const t2 = paneT("map"), skipped = t2 === paneRangeT("map").hi || t2 >= b + 120000;
      await until(settled, 240000);
      gate.hold = true;
      const t3 = paneT("map"), mine = t3 - 7 * 24 * 3600 * 1000;
      paneSet("map", mine); paint();
      const hand = paneT("map") === mine || Math.abs(paneT("map") - mine) < 1000;
      gate.hold = false;
      ok = moved && held && noneNew && oneMoment && landed && skipped && hand;
      note = "the clock with nothing on its way moves the pass " + moved + " · with the pass on its way it holds " + held + ", no new asks " + noneNew + " (" + n1 + "), all at its one moment " + oneMoment + " · landed, the next asks where the data reaches " + landed + " " + skipped + whyLanded + " · a hand's move takes over " + hand;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      gate.hold = false; window.fetch = was.fetch; if (was.range) { paneRangeT = was.range; } _edge = was.edge; _cur.map = was.cur; _passAt.map = null; _dockOpen.map = was.dock; paint();
    }
    log(ok, "at the live edge a pass is superseded only by a landed newer pass or by a person's own move: a pass slower than the clock's step lands, its asks one in flight, the next pass asks where the data reaches then, a hand's move takes over at once", note);
  });

  await step("6M period: dates + stock & SPY gains", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      click(periodBtn("1Y")); paint();   // 1Y FIRST so the 6M click must TRANSITION from it
      await until(() => lenIs("1Y"), 15000);
      click(periodBtn("6M")); paint();
      const ok = await until(() => lenIs("6M") && /SPY\s+[+-]?\d/.test(range()), 15000);   // a NUMERIC SPY gain, not the bare "SPY" label
      log(ok, "6M period: dates + stock & SPY gains", range());
    } finally { back(); }
  });

  // 4 — view history: jump to 1Y, then the ⟨ BUTTON must return to 6M (the unwired-button bug)
  await step("nav ⟨ button returns from a jump", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      click(periodBtn("6M")); paint(); await until(() => lenIs("6M"), 15000);   // its own start: 6M
      click(periodBtn("1Y")); paint(); await until(() => lenIs("1Y"), 15000);
      const armed = !$("navBackBtn").disabled;
      click($("navBackBtn")); paint();
      log(armed && await until(() => lenIs("6M"), 15000), "nav ⟨ button returns from a jump", armed ? range() : "⟨ stayed disabled after a jump");
    } finally { back(); }
  });

  // 5 — Alt+ArrowRight re-applies the jump (the rotted-chartOpen bug)
  await step("Alt+→ re-applies the jump", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      click(periodBtn("6M")); paint(); await until(() => lenIs("6M"), 15000);   // its own start: 6M
      click(periodBtn("1Y")); paint(); await until(() => lenIs("1Y"), 15000); click($("navBackBtn")); paint(); await until(() => lenIs("6M"), 15000);   // a jump, and back from it: Alt+→ has one to re-apply
      key("ArrowRight", true); paint();
      log(await until(() => lenIs("1Y"), 15000), "Alt+→ re-applies the jump", range());
    } finally { back(); }
  });

  // 6 — stepper buttons: ‹ shifts the window, now returns to the live edge
  await step("step ‹ then now", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      click(periodBtn("6M")); paint(); await until(() => lenIs("6M"), 15000);   // its own start: 6M
      const before = range();
      click($("stepBack")); paint();
      const moved = await until(() => range() !== before && /\d+ candles/.test(range()), 15000);
      click($("stepNow")); paint();
      const back = await until(() => range().includes("→ " + liveEdgeDate()), 15000);
      log(moved && back, "step ‹ then now", range());
    } finally { back(); }
  });

  // 6b — start jumps to the FIRST BAR OF DATA at the window's RIGHT edge (dataset-edge names, floor 0,
  // fall back to the left-anchored [0, span-1] — there is no calendar to their left); End returns to the live edge
  await step("start then End key", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const first = chartFloor(selectedTicker);   // the stock's FIRST BAR per the app's own law
      click($("stepStart")); paint();
      const atStart = await until(() => range().includes("→ " + nyDate(first)), 30000);   // the FIRST candle at the VERY RIGHT — no exceptions (dataset-edge names show pre-data emptiness to the left)
      key("End"); paint();
      const atEnd = await until(() => range().includes("→ " + liveEdgeDate()), 15000);
      log(atStart && atEnd, "start then End key", atStart ? range() : "start gave " + range().split(" ·")[0] + " (first bar " + nyDate(first) + ")");
    } finally { back(); }
  });

  // 6c — start must be a WALL: neither ◀ nor a real drag may scrub past the first bar of data
  // (the shipped bug: pan/step clamped at calendar index 0, so post-2018 listings scrolled into
  // pre-listing emptiness right after "start"). Prefer a saved chip with a MID-CALENDAR listing
  // date — on a full-history name the wall coincides with index 0 and can't catch that bug.
  await step("start is a wall: ◀ and drag can't pass it", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const ipoChip = [...document.querySelectorAll("#watchlist .wchip")]
        .map(c => { const s = INSTR[c.dataset.tk]; return { c, f: (s && s.first != null) ? s.first : -1 }; })   // first = the record's life's start, a moment (metadata) — the same fact chartFloor reads
        .filter(x => x.f > _life[0])
        .sort((a, b) => b.f - a.f)[0];                 // SHORTEST history wins (latest first-bar): the most discriminating wall fixture, and short enough that check 6d (6M -> Max highlight) gets to run on it too
      if (ipoChip) { click(ipoChip.c); paint(); }
      click($("stepStart")); paint(); await settled();
      const atWall = range();
      const first = chartFloor(selectedTicker);
      const rightAnchored = atWall.includes("→ " + nyDate(first));   // the wall view = first candle at the RIGHT edge — no exceptions
      const stepWas = "step " + $("stepAmt").value;
      click($("stepBack")); paint(); await settled();
      const afterStep = range(), stepHeld = afterStep === atWall;
      const pc = $("priceChart"), r = pc.getBoundingClientRect();
      pc.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, view: window, clientX: r.left + 200, clientY: r.top + 60 }));
      window.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window, clientX: r.left + 500, clientY: r.top + 60 }));
      window.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, view: window }));
      paint(); await settled();
      const dragHeld = range() === atWall;
      key("End"); paint(); await settled();            // leave the chart at the live edge for the remaining checks
      log(rightAnchored && stepHeld && dragHeld, "start is a wall: ◀ and drag can't pass it",
          !rightAnchored ? "start not right-anchored: " + atWall.split(" ·")[0] + " (first bar " + dates[first] + ") · " + layerState() + " · view " + JSON.stringify(view) + " · tk " + selectedTicker
          : !stepHeld ? "◀ stepped past the first bar: " + atWall.split(" ·")[0] + " -> " + afterStep.split(" ·")[0] + " (first bar " + dates[first] + ", " + stepWas + ")" : !dragHeld ? "drag scrubbed past the first bar" : atWall);
    } finally { back(); }
  });

  // 6d — on a short-history name, big presets clamp to "everything" and the highlight must say MAX,
  // not relight the nearest small preset (the shipped bug: VCX at 78d lit 3M after a 6M click — the
  // click looked dead because the window was already everything and the only feedback lied)
  await step("short history: 6M click lights Max", async () => {
    const young = Object.values(INSTR).filter(s2 => s2.first != null && dayIx(s2.first) > dates.length - 100 && !s2.synth).sort((p2, q2) => q2.first - p2.first)[0];   // the youngest name in the data
    if (!young) { log(true, "short history: 6M click lights Max", "no short-history name in the data — skipped"); return; }
    const avail = dates.length - dayIx(young.first), tkWas = selectedTicker, was = { ...view };
    exitStack(); selectedTicker = young.t; _dockOpen.chart = true; setView(days(dates.length - 21, dates.length - 1, "1D"), true);   // a live window on it
    click(periodBtn("6M")); paint();
    await until(() => { const l = [...document.querySelectorAll("#stockPeriod button")].find(b => b.classList.contains("on")); return !!l && l.textContent === "Max"; }, 15000);
    const lit = [...document.querySelectorAll("#stockPeriod button")].find(b => b.classList.contains("on"));
    log(!!lit && lit.textContent === "Max", "short history: 6M click lights Max", (lit ? lit.textContent : "nothing") + " lit on a " + avail + "d-old name (" + tickerOf(young.t) + ")");
    selectedTicker = tkWas; setView(was, true);
  });

  // body, and every row is the same — log bins, coarse step ladders, and axis mismatches each
  // broke this in a different way
  await step("ledger rows == candle body width", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const vpWas = $("showVP").checked, srcWas = $("vpSrc").value;
      const tapeWas = TAPE_BOXES.map(([box]) => [box, $(box).checked]);   // the measure counts green/red rects in the right gutter as LEDGER ROWS — the trend ribbon / absorb shades paint the same colours across the pane, so a persisted tape toggle would fail the geometry check for the wrong reason: park them, restore after
      for (const [box, on] of tapeWas) { if (on) { $(box).checked = false; $(box).dispatchEvent(new Event("change", { bubbles: true })); flush(); } }
      $("showVP").checked = true; $("showVP").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("vpSrc").value = "flownet"; $("vpSrc").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const svg = $("priceChart");
      const measure = () => {                          // rendered truth: candle body path width vs profile row rect height
        const W = svg.clientWidth;
        const bp = [...svg.querySelectorAll("path")].find(p => ["#13c08a", "#f0455a"].includes(p.getAttribute("fill")) && (p.getAttribute("d") || "").includes("Z"));
        const seg = bp ? (bp.getAttribute("d") || "").match(/M([\d.]+),[\d.]+L([\d.]+),/) : null;
        const rows = [...svg.querySelectorAll("rect")].filter(r => !r.classList.contains("lasttag") && +r.getAttribute("x") > W * 0.7 && ["#13c08a", "#f0455a"].includes(r.getAttribute("fill")));   // the last close's tag on the axis is no ledger row (2026-10-29)
        const heights = [...new Set(rows.map(r => (+r.getAttribute("height")).toFixed(1)))];
        return { body: seg ? +seg[2] - +seg[1] : null, h: rows.length ? +rows[0].getAttribute("height") : null, heights, n: rows.length };
      };
      let m = measure();                               // layout shifts (the VP toggle moves pane heights) can leave one stale-height frame — poll to the STEADY state, fail only if it never settles (a user's next repaint sees the settled frame)
      await until(() => { m = measure(); return m.body != null && m.h != null && m.heights.length === 1 && Math.abs(m.h - m.body) <= Math.max(1, m.body * 0.1); }, 3000);
      $("vpSrc").value = srcWas; $("vpSrc").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("showVP").checked = vpWas; $("showVP").dispatchEvent(new Event("change", { bubbles: true })); flush();
      for (const [box, on] of tapeWas) { if (on) { $(box).checked = true; $(box).dispatchEvent(new Event("change", { bubbles: true })); flush(); } }
      paint();
      log(m.body != null && m.h != null && m.heights.length === 1 && Math.abs(m.h - m.body) <= Math.max(1, m.body * 0.1),
          "ledger rows == candle body width", "body " + m.body + "px vs rows " + m.heights.join("/") + "px (" + m.n + " rows) · ledger=" + JSON.stringify(window.__lastLedger) + " paneNow=" + svg.clientHeight + "x" + svg.clientWidth + " dom=" + (_lastPriceDom ? _lastPriceDom.lo.toFixed(1) + ".." + _lastPriceDom.hi.toFixed(1) : "?"));
    } finally { back(); }
  });

  // 7 — intraday: 1D period pairs to 5m bars; bars must arrive and the header must carry both gains
  await step("the 1D period: its candles + gains", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      click(periodBtn("1D")); paint();
      const okBars = await until(() => /candles/.test(range()) && slots() > 1, 30000);   // the automatic size for a session's length: candles inside it (a cold fetch + the live merge can take a while in market hours)
      const okSpy = okBars && await until(() => /SPY\s+[+-]?\d/.test(range()), 10000);   // a NUMERIC SPY gain, not the bare "SPY" label (which the readout only shows WITH a number, but assert the number so a future stray label can't pass)
      log(okBars && okSpy, "the 1D period: its candles + gains", okBars ? range() + " · " + $("stockInterval").value : "the candles never arrived (server down?)");
    } finally { back(); }
  });

  // From an intraday view it anchors the SAME window at the stock's first bar — the IPO-day tape;
  // eras older than the minute-data horizon show the honest "no intraday data" note instead of
  // silently switching bars.
  await step("start keeps the candle size and the window's length and puts the first candle at the right edge", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      await until(() => chartFloor(selectedTicker) != null, 15000);      // the name's first session: the oracle for where "start" must land
      const first = chartFloor(selectedTicker), ivWas = $("stockInterval").value, W0 = drawn(), widthWas = W0 ? W0.b - W0.a + 1 : null;
      click($("stepStart")); paint();
      await until(() => { const W = drawn(); return !!W && !W.pending && W.b > W.a && W.bv.candleFrom(W.a) === 0 && W.b === W.bv.sk[0]; }, 30000);   // the birth view landed: the window ends with the first candle's slot, the slots left of it empty (THE PANE DRAWS THE WINDOW'S SLOTS, 2026-10-29)
      const W = drawn(), okIv = $("stockInterval").value === ivWas;     // candle size SURVIVES
      const endT = lastDrawnMs();
      const okAnchor = !!W && W.b > W.a && W.bv.candleFrom(W.a) === 0 && W.b === W.bv.sk[0] && endT != null && endT > first && endT <= _calT.post[dayIx(first)];   // the window ends with the first slot: its last drawn candle there, emptiness to its left (first = the life's start, a moment)
      const okSpan = view.b !== "live";
      const width = W ? W.b - W.a + 1 : null;
      const okWidth = widthWas == null || (width != null && Math.abs(width - widthWas) <= Math.ceil(widthWas * 0.1));   // THE PERIOD LENGTH IN SLOTS NEVER CHANGES
      key("End"); paint();
      click(periodBtn("6M")); paint(); await until(() => lenIs("6M"), 15000);   // the chart back to the 6M window at the live edge for the remaining checks
      log(okIv && okAnchor && okSpan && okWidth, "start keeps the candle size and the window's length and puts the first candle at the right edge",
          (okIv ? ivWas + " kept" : "the size changed to " + $("stockInterval").value) + " · anchor " + (okAnchor ? "@ " + nyDate(first) : "WRONG: the last drawn candle ends at T " + endT + " vs the first moment " + first + " (" + selectedTicker + ")") + " · the window's end a moment " + okSpan + " · width " + width + " vs " + widthWas);
    } finally { back(); }
  });

  // 8 — dock panels. The left stack is TABBED: a panel can be OPEN yet parked behind another tab,
  // so "not visible" must NOT be answered with a dock-button click (that would toggle it CLOSED —
  // exactly the mistake this suite made on its own first run). Open via the button only when the
  // panel is closed; when open-but-buried, focus its TAB (tabs activate on mousedown).
  const showPanel = async (flag, btn, pane, title) => {
    if (flag && !_dockOpen[flag]) { click($(btn)); paint(); }
    if (!visible($(pane))) {
      const tab = [...document.querySelectorAll(".dtab")].find(t => t.textContent.startsWith(title));
      if (tab) { tab.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true })); paint(); }
    }
    return visible($(pane));
  };
  // Strategy's contract is different by design: its tab is DISABLED until a strategy is active.
  for (const [flag, btn, pane, name] of [["rank", "dockRank", "rankpane", "List"], ["events", "dockEvents", "eventspane", "Events"], [null, "dockStrat", "side", "Strategy"], ["portfolio", "dockPort", "portpane", "Portfolio"], ["books", "dockBooks", "bookspane", "Books"]]) {
    await step("dock tab: " + name, async () => {
      if (btn === "dockStrat") {                 // ALWAYS enabled now — the strategy selector LIVES in the panel, so the tab must open it
        const was = panelOpen;                   // even (especially) with no strategy active; the empty state names the next move
        if (!was) { click($(btn)); paint(); }
        if (!visible($("strategy"))) {           // OPEN ≠ FRONTED (the audit's missing-focus finding, met in the wild: a saved view with the panel
          const tab = [...document.querySelectorAll(".dtab")].find(t => t.textContent.startsWith("Strategy"));   // open-but-BURIED made this check fail with no defect anywhere) — front the stack tab like showPanel does
          if (tab) { tab.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true })); paint(); }
        }
        const okS = visible($("strategy")) && !$(btn).disabled;
        if (!was) { click($(btn)); paint(); }    // leave as found
        log(okS, "dock tab: " + name, okS ? "opens with the selector inside" + ($("strategy").value === "none" ? " (no strategy: empty state)" : "") : "selector not visible in the panel");
        return;
      }
      log(await showPanel(flag, btn, pane, name), "dock tab: " + name);
    });
  }

  // 9 — Events content: the IPO section must be non-empty (the SK-hynix pagination bug).
  // showPanel first: asserting on a PARKED pane would read stale DOM — a false pass.
  await step("events: IPO rows present", async () => {
    if (!await showPanel("events", "dockEvents", "eventspane", "Events")) { log(false, "events: IPO rows present", "panel would not show"); return; }
    const ipoRows = () => [...$("eventspane").querySelectorAll(".erow")].filter(r => { const b = r.querySelector("span"); return b && b.textContent.trim() === "IPO"; }).length;   // COUNT real IPO .erow rows — the old /IPO/ substring matched the section label even with ZERO rows, so the empty-list bug it exists for (SK-hynix pagination) passed
    const tEv = Date.now();
    await until(() => !!evFeed(), 180000);   // wait for the feed to actually LAND (not "loading IPOs + dividends…") - three minutes: a fresh verify instance fetches it cold from Polygon (the desktop's gate; 60 s was not enough on 2026-09-28 23:08 JST with the US session open)
    const E = evFeed(), declared = (E && E.ipos) ? E.ipos.length : 0, rendered = ipoRows();
    const ok = !!E && !E.err && (declared === 0 || rendered > 0);   // the BUG: feed HAS ipos but none render (dropped). A genuinely empty upcoming-IPO feed is not a bug -> don't false-fail on it.
    log(ok, "events: IPO rows present", !E ? "feed never landed in " + Math.round((Date.now() - tEv) / 1000) + " s (still fetching=" + !!(_evS.at() && _evS.at().loading) + "; pane: '" + $("eventspane").textContent.replace(/\s+/g, " ").trim().slice(0, 100) + "')" : declared + " IPOs declared · " + rendered + " rendered" + (declared > 0 && rendered === 0 ? " — RENDER DROPPED THEM" : "") + (E.err ? " · feed error: " + E.err : ""));
  });

  // 10 — List: every metric × S&P must render rows (or its own loud explainer, never a silent blank)
  await step("list: all metrics render", async () => {
    if (!await showPanel("rank", "dockRank", "rankpane", "List")) { log(false, "list: all metrics render", "panel would not show"); return; }
    $("rankUniv").value = "sp"; $("rankUniv").dispatchEvent(new Event("change")); flush();
    const SERVER = ["ret", "rsred", "dvol", "dsurge", "dshift", "vol", "vsurge", "vshift", "cmf", "impact", "depth"];   // piece-5a server rows (one shared /derive, fast): must land to the STAMP — the OLD "rows OR any text" passed on the previous metric's kept rows AND on a "computing…" placeholder, so a metric returning nothing passed
    const bad = [];
    await awaitFrame(() => rankStamp("metric") === $("rankMetric").value, 60000);   // the List's first frame stands at the live edge: it waits once for the feed's whole-market reply and the store's tails, like boot (2026-10-15); every metric after it has the 12 s a warm frame needs
    for (const opt of [...$("rankMetric").options].map(o => o.value)) {
      $("rankMetric").value = opt; $("rankMetric").dispatchEvent(new Event("change")); flush();
      if (SERVER.includes(opt)) {
        const ok = await awaitFrame(() => rankStamp("metric") === opt, 12000);   // landed = #rankBody stamped for THIS metric (=> _rankShow ran => real rows or a real "no names qualify", never a placeholder or stale rows)
        if (!ok) { bad.push(opt + " [stuck on " + (rankStamp("metric") || "—") + "]"); }
      } else {   // external-feed metrics (offex / setup — served too, but a cold one is a real minute backfill on the server): landed OR honestly progressing (the server's "N/M" job bar in #rankInfo), never a silent blank
        const ok = await until(() => rankStamp("metric") === opt || /\d+\s*\/\s*\d+/.test($("rankInfo").textContent), 45000);
        if (!ok) { bad.push(opt + " [no frame, no progress]"); }
      }
    }
    log(!bad.length, "list: all metrics render", bad.length ? "blank/stuck: " + bad.join(", ") : [...$("rankMetric").options].length + " metrics (all landed or progressing)");
    $("rankMetric").value = "ret"; $("rankMetric").dispatchEvent(new Event("change")); paint();   // don't leave the EXPENSIVE setup screen selected for every later step's paints
  });

  // the chart or, with sync on, by the shared date): the List's own date places the chart when sync is on. A FORWARD drag on an anchored
  // presumably today"). Drag left = forward.
  await step("a List row charts its name and keeps the window; sync puts the chart at the List's date; a forward drag on a window in the past walks toward today", async () => {
    const iPast = dates.length - 200;
    let ok = false, note = "";
    const rankWas = _dockOpen.rank;
    try {
      _dockOpen.rank = true; paint();   // the step sets its own stage (2026-10-28): the List it reads rows from is open whether or not an earlier step opened it (run alone, none has)
      setView(days(dates.length - 165, dates.length - 40, "1D"), true); paint();
      const v0 = JSON.stringify(view);
      $("rankSlider").value = iPast; $("rankSlider").dispatchEvent(new Event("input", { bubbles: true })); paint();   // THE LIST'S OWN CURSOR
      await awaitFrame(() => rankStamp("asof") === slotLabel("rank", iPast) && $("rankBody").querySelector(".rrow"), 120000);   // rows STAMPED for the scrubbed slot (a date no one asked yet is computed: 12.7 s on the frozen world, 2026-11-03; this step is about the chart it opens, not how long the List takes)
      const row = $("rankBody").querySelector(".rrow");
      if (!row) { throw new Error("no List rows at the scrubbed date (server rankrows never landed) · " + layerState() + " · rankBusy [" + Object.keys(_rankSrvBusy).map(k => k.slice(0, 50)).join("|") + "] · rankInfo '" + $("rankInfo").textContent.slice(0, 80) + "'"); }
      const tkc = row.dataset.tk;
      row.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      const kept = !INSTR[tkc] || (JSON.stringify(view) === v0 && selectedTicker === tkc);   // a market-universe row fetches its record first
      $("rankSlider").value = iPast; $("rankSlider").dispatchEvent(new Event("input", { bubbles: true })); paint();
      const stayed = JSON.stringify(view) === v0;                        // a slider never moves the chart (sync is the button)
      click($("syncBtn")); paint(); await until(() => atClose(iPast), 15000); await settled();
      const placed = atClose(iPast);
      setView(days(iPast, iPast, "5m"), true); paint();
      await until(() => { const W = drawn(); return !!W && W.b >= 0; }, 30000);
      await until(() => slotsOf(view.res), 15000);   // the size's slots, asked by its first draw: what the drag moves over
      const pc = $("priceChart"), rc = pc.getBoundingClientRect(), div = +pc.dataset.vpdiv || 0, area = div || rc.width;   // the candle area ends at the profile column's divider (a press there pans nothing, by design)
      const x0 = Math.round(area * 0.8), x1 = Math.max(60, x0 - 300);   // pressed inside the candle area by construction, dragged left (= forward)
      pc.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, view: window, clientX: rc.left + x0, clientY: rc.top + 60 }));
      const panned = !!_panS;
      window.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window, clientX: rc.left + x1, clientY: rc.top + 60 }));
      window.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, view: window }));
      const movedAtOnce = view.b !== "live" && view.b > _calT.post[iPast];   // THE DRAG IS OVER THE CALENDAR'S SLOTS (2026-10-28): the window has moved the moment the hand lets go, before any candle lands
      paint(); await until(() => { paint(); const e = lastDrawnMs(); return e != null && e > _calT.post[iPast]; }, 20000); paint();   // the dragged window's candles land from the server (a fixed 400 ms lost this race once on the gate's loaded machine: the live server rebuilding its world after a promotion, 2026-10-14)
      const endT = lastDrawnMs();
      const dragAt = "pressed at " + x0 + " of " + Math.round(rc.width) + "px (profile divider " + div + "), a pan began=" + panned + ", the window moved at once=" + movedAtOnce;
      const fwdOk = view.b !== "live" && endT != null && endT > _calT.post[iPast] && endT <= _calT.post[Math.min(dates.length - 1, iPast + 60)];   // walked forward, still in the past - not today
      ok = kept && stayed && placed && movedAtOnce && fwdOk;
      note = "row " + tkc + " charted, the window the same=" + kept + " | the List's slider leaves the chart=" + stayed + " | sync puts the chart's middle at " + dates[iPast] + "'s close (off by " + Math.round((drawnMidMs() - _calT.post[iPast]) / 1000) + " s) =" + placed + " | a forward drag on the 5-minute window at " + dates[iPast] + " ends at " + (endT == null ? "none" : new Date(endT).toISOString()) + " (" + view.b + "; " + dragAt + ") =" + fwdOk;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally {
      _dockOpen.rank = rankWas; 
      $("slider").value = dates.length - 1; $("slider").dispatchEvent(new Event("input", { bubbles: true })); flush();
      setView(days(dates.length - 126, dates.length - 1, "1D"), true); paint();   // the chart back to a 6M window at the live edge for the remaining checks
    }
    log(ok, "a List row charts its name and keeps the window; sync puts the chart at the List's date; a forward drag on a window in the past walks toward today", note);
  });

  // (a) treemap showing, Chart closed -> the pick only points: the Chart dock stays closed, the status says so; (b) treemap and
  // clustering pane closed -> the pick opens the chart on the name; (c) the treemap reopened beside the open chart -> a pick charts
  // (nothing reflows) and the treemap stays. Ends with map + chart open.
  await step("pick law: a chip points while the treemap shows, charts when no view pane shows or the chart is already open", async () => {
    const chips = [...$("watchlist").querySelectorAll(".wchip")].filter(c => INSTR[c.dataset.tk]);
    if (chips.length < 2) { log(true, "pick law: a chip points while the treemap shows, charts when no view pane shows or the chart is already open", "fewer than 2 loaded chips to test"); return; }
    const mapWas = _dockOpen.map, cmWas = _dockOpen.comove;
    let notes = [], okA = false, okB = false, okC = false;
    try {
      if (!_dockOpen.map) { click($("dockMap")); }
      if (_dockOpen.comove) { click($("dockComove")); }
      if (_dockOpen.chart) { click($("dockChart")); }
      paint();
      const owned = () => mapJobsN() > 0 || _mapWaitSince > 0;   // the status line shows a bar: a server job the map waits on (its per-name poll) OR the treemap's own hold (scoring / tiling waits set no poll) - the pick writes its line only into a free status
      await until(() => !owned(), 90000);
      click(chips[0]); paint();
      const barOwned = owned();
      okA = !_dockOpen.chart && !visible($("stockpane")) && (barOwned || /chart NOT opened/.test($("status").textContent));
      notes.push("(a) map showing: chart stayed closed=" + !_dockOpen.chart + " · status '" + $("status").textContent.slice(0, 60) + "'" + (barOwned ? " (a compute bar owned the status - text not judged)" : ""));
      click($("dockMap")); paint();                  // no view pane showing
      click(chips[0]); paint();
      okB = _dockOpen.chart && await until(() => selectedTicker === chips[0].dataset.tk && $("stockTk").textContent.includes(tickerOf(chips[0].dataset.tk)), 12000);
      notes.push("(b) no view pane: chart opened on " + chips[0].dataset.tk + "=" + okB);
      click($("dockMap")); paint();                  // the treemap back, beside the open chart
      click(chips[1]); paint();
      okC = _dockOpen.map && _dockOpen.chart && await until(() => selectedTicker === chips[1].dataset.tk && $("stockTk").textContent.includes(tickerOf(chips[1].dataset.tk)), 12000);
      notes.push("(c) chart already open beside the map: charts " + chips[1].dataset.tk + ", map stays=" + okC);
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      if (_dockOpen.map !== mapWas) { click($("dockMap")); }
      if (_dockOpen.comove !== cmWas) { click($("dockComove")); }
      if (!_dockOpen.chart) { click($("dockChart")); }   // leave the chart open (as the old chip step did)
      paint();
    }
    log(okA && okB && okC, "pick law: a chip points while the treemap shows, charts when no view pane shows or the chart is already open", notes.join(" · "));
  });

  // 12b — POST reply plumbing. Non-mutating BY CONSTRUCTION: the bad-ticker branch never writes, so
  // it can never touch watchlist.txt.
  // 2026-07-22: the serve.py _reply refactor left REMOVE and BAD-TICKER calling send_response() with
  // no end_headers/write, so every save-list reply died mid-flight — watchlist.txt was rewritten on
  // disk while the UI said "NOT REMOVED — server unreachable". A 13-endpoint byte-diff could not see
  // it: all 13 were GETs, and do_POST is the only handler whose reply tail is shared across branches.
  await step("save-list POST replies are well-formed", async () => {
    const r = await postProbe;                        // fired at suite start, before the connection pool filled
    const ok = r.code === 400 && r.body && typeof r.body.error === "string";
    log(ok, "save-list POST replies are well-formed",
        ok ? "bad ticker -> 400 " + JSON.stringify(r.body)
           : r.code === 0 ? "request never completed (" + r.err + ") — connection queue, NOT a server verdict; probe /watchlist directly to judge"
           : "status " + r.code + " — a reply branch is not flushing (send_response without end_headers?)");
  });

  // is valued there (during a session the candle under way as it stands, otherwise the last session's); one step back is the end of the
  // last whole candle. No "today" option: live is the cursor at its newest, with whatever windows are set.
  // its right end stands at the newest moment anything is known - the latest traded moment (the live edge) or, past it, the end of the last
  // candle of the pane's size the clock has ended - its tiles valued as far as the data reaches by then; supersedes the 10-30 law (the panes
  // stood at the last candle ended by the clock and valued nothing under way)
  await step("the cursor at its right end stands at the newest moment anything is known - the live edge, or past it the last candle of the pane's size ended by the clock: the header says it, the tiles are valued there; one step back is the end of the last whole candle before it", async () => {
    const was = $("slider").value, NAME = "the cursor at its right end stands at the newest moment anything is known - the live edge, or past it the last candle of the pane's size ended by the clock: the header says it, the tiles are valued there; one step back is the end of the last whole candle before it";
    let note = "";
    try {
      await until(() => { const S0 = paneSlots("map"); return _edge != null && !!S0 && S0.n > 2; }, 30000);   // the edge known and the unit's slots laid
      const S = paneSlots("map"), res = paneRes("map"), ended = S.ends[slotEndedBy(res, Date.now())], newest = Math.max(_edge, ended);   // the latest traded moment, or the end of the last candle of the size the clock has ended when that is later
      const R = cursorRange("map");
      $("slider").value = R.hi; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
      note = "after the hand: cur=" + _cur.map + " paneT=" + nyLabel(paneT("map")) + " R.hiT=" + nyLabel(R.hiT) + " slider=" + $("slider").value + "/" + $("slider").max + " S.n=" + S.n + " lastEnd=" + nyLabel(S.ends[S.n - 1]) + " edge=" + nyLabel(_edge) + " · ";
      await until(() => paneT("map") === newest && mapStamp("asof") === paneLabel("map", newest) && +(mapStamp("rows") || 0) > 10, 120000); paint();
      const atNewest = paneT("map") === newest && R.hiT === newest, said = mapStamp("asof") === paneLabel("map", newest), tiles = +(mapStamp("rows") || 0);
      click($("back")); paint();
      const kB = slotEndedBy(res, newest), want = S.ends[kB] < newest ? S.ends[kB] : S.ends[Math.max(0, kB - 1)], back1 = paneT("map");   // inside a candle under way: the last whole candle's end; at a candle's end: the one before
      note += "newest " + nyLabel(newest) + " (edge " + nyLabel(_edge) + ", ended by the clock " + nyLabel(ended) + ") · header " + mapStamp("asof") + " · " + tiles + " tiles · one step back " + nyLabel(back1) + " (want " + nyLabel(want) + ")";
      log(atNewest && said && tiles > 10 && back1 === want, NAME, note);
    } catch (e) { log(false, NAME, "THREW: " + (e && e.message || e) + " · " + note); }
    finally { $("slider").value = was; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint(); }
  });

  // each ETF's gain landed, and for seconds a header showed the previous window's gain over the new window's candles). The twelve gains and
  // their order come in one reply addressed by the window; until it lands no header shows a figure and the rows stay where they were; then
  // the order and every header change at once, each gain the pane's own candles' first open -> last close.
  await step("sector rotation: a window step shows no previous figure, holds the rows, then lands order and gains at once", async () => {
    const tkWas = selectedTicker;
    if (!selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }
    stackClear();
    if (stackMode !== "sectors") { click($("sectorsBtn")); } paint();
    const hdrs = () => [...$("stockBody").querySelectorAll(".chdr")];
    const figs = h => (h.textContent.match(/[+-][0-9.]+%/g) || []);
    const order = () => hdrs().map(h => h.querySelector("b").dataset.tk);
    const range = () => $("stockRange").textContent;
    const win = () => { const m = /^(.*?) · \d+ candles/.exec(range()); return m ? m[1] : range(); };   // THE WINDOW'S OWN WORDS (its moments): the range line's counts of what is on its way move without the window (2026-11-10, the stack asks what is in view)
    const full = () => hdrs().length >= 12 && hdrs().every(h => figs(h).length >= 1) && !/ranking/.test(range());
    let ok = false, note = "";
    try {
      await until(full, 90000); paint();
      const before = order(), winBefore = win();
      click($("stepBack")); paint();                 // the window steps back by the chosen amount - laid by the server (askWindow): the page draws it when that reply lands
      let frames = 0, stale = 0, moved = 0, atOnce = null;
      const t0 = performance.now();
      while (performance.now() - t0 < 30000) {       // a tight poll: the first frame drawn with the new window, then every frame until the window's ranking lands
        await new Promise(r => setTimeout(r, 0));
        if (win() === winBefore) { continue; }  // the window has not moved yet: the frame before the click stands
        if (!atOnce) { atOnce = { blank: hdrs().every(h => figs(h).length === 0), held: order().join() === before.join(), noted: /ranking/.test(range()) }; }   // THE FIRST FRAME WITH THE NEW WINDOW: no figure of the previous window, the rows where they were, the range line says ranking
        if (full()) { break; }
        frames++;
        if (hdrs().some(h => figs(h).length)) { stale++; }
        if (order().join() !== before.join()) { moved++; }
      }
      paint();
      atOnce = atOnce || { blank: false, held: false, noted: false, never: true };
      const landed = full() && win() !== winBefore, after = order();
      const ex = h => { const m = /([+-][0-9.]+)% vs SPY/.exec(h.textContent); return m ? +m[1] : null; };   // THE GAP VS SPY READS AS A GAP (2026-10-30): the number, then what it is against
      const exs = hdrs().slice(1).map(ex);
      const orderOk = after.length === 12 && after[0] === held("SPY") && exs.every((v, k) => v != null && (k === 0 || exs[k - 1] >= v));
      const iv = $("stockInterval").value;
      const truth = tk => { const q = seriesAt(tk, iv, null); if (!q.bv || q.pending || !q.bv.n || q.vb < q.va) { return null; } const bv = q.bv; let p0 = null, p1 = null, k1 = -1; for (let k = q.va; k <= q.vb; k++) { if (bv.c[k] != null) { p0 = bv.o[k]; break; } } for (let k = q.vb; k >= q.va; k--) { if (bv.c[k] != null) { p1 = bv.c[k]; k1 = k; break; } } const lc = k1 >= 0 ? bv.candles[k1] : null; return (p0 != null && p1 != null && p0 > 0) ? { g: (p1 / p0 - 1) * 100, forming: !!(lc && lc.forming), from: bv.labelAt(q.va), to: bv.labelAt(q.vb) } : null; };
      await seeEach(b => truth(b.querySelector(".chdr b").dataset.tk) != null); paint();
      const off = hdrs().map(h => { const b = h.querySelector("b"), m = new RegExp(b.textContent + " ([+-]?[0-9.]+)%").exec(h.textContent), w = truth(b.dataset.tk); return { tk: b.textContent, shown: m ? +m[1] : null, want: w ? +w.g.toFixed(3) : null, forming: !!(w && w.forming), from: w && w.from, to: w && w.to }; })
        .filter(r => r.shown == null || r.want == null || Math.abs(r.shown - r.want) > (r.forming ? 0.5 : 0.051));   // a pane whose last drawn candle is under way: the header and the candles are two reads of a moving edge (a wider tolerance there); settled candles: the rounding alone
      const gainOk = off.length === 0;
      ok = atOnce.blank && atOnce.held && atOnce.noted && landed && orderOk && gainOk && stale === 0 && moved === 0;
      note = (atOnce.never ? "the window never moved" : "the first frame with the new window: headers blank=" + atOnce.blank + ", rows held=" + atOnce.held + ", ranking noted=" + atOnce.noted)
        + " · " + frames + " frames until the ranking landed: with a figure=" + stale + ", with the rows moved=" + moved
        + " · landed=" + landed + ": " + after.length + " rows, SPY first then by excess=" + orderOk + ", each gain = its own candles' first open -> last close (" + iv + ")=" + gainOk + (gainOk ? "" : " " + JSON.stringify(off));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally {
      const r0 = win(); click($("stepFwd")); paint();                                   // back where the window was - laid by the server: the step ends only once it has landed and the ranking with it
      await until(() => win() !== r0, 10000); await until(() => !/ranking|loading/.test(range()), 30000);
      if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); paint(); } selectedTicker = tkWas; paint();
    }
    log(ok, "sector rotation: a window step shows no previous figure, holds the rows, then lands order and gains at once", note);
  });

  // 14 — sector rotation view: 12 stacked panes (SPY + 11 ETFs) with volumes, then back to the stock chart
  await step("sectors view: 12 panes + volumes", async () => {
    if (!selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }   // the view is the chart area's and the step returns to a stock chart: a name charted when the step runs alone (2026-10-29)
    stackClear();   // clear any stale sector panes so the count can't be satisfied by a PRIOR frame — and starts from a known-empty state
    click($("sectorsBtn")); paint();
    // 90s (not 60): isolated this fills in ~4s, but mid-suite render() is heavy (every dock open) and the 12 ETF fetches queue behind other in-flight requests (6-connection cap), so each until() paint is slow — the render is fine, the environment is loaded. Each pane needs BOTH a price and a volume svg (24 total).
    const okPanes = await until(() => $("stockBody").querySelectorAll(".cpane").length >= 12 && $("stockBody").querySelectorAll("svg").length >= 20, 90000);
    const nP = $("stockBody").querySelectorAll(".cpane").length, nS = $("stockBody").querySelectorAll("svg").length;
    // THE WINDOW'S GAIN, SERVED (2026-10-03): every pane's gain against its own candles over the window (the suite's own reading of the convention, one rule at every size: the first candle's open -> the last close), each excess = its gain less SPY's, the panes in order of excess
    const hdrs = () => [...$("stockBody").querySelectorAll(".chdr")];
    const shown = (txt, lbl) => { const m = new RegExp(lbl + " ([+-]?[0-9.]+)%").exec(txt); return m ? +m[1] : null; };
    const gainUp = h => { const b = h.querySelector("b"); return !!b && shown(h.textContent, b.textContent) != null; };   // the header shows its own gain (SPY's lands with SPY's candles - the gate on 8ad4389 read before it did)
    await until(() => hdrs().length >= 12 && hdrs().every(gainUp) && hdrs().filter(h => /vs SPY/.test(h.textContent)).length >= 11, 30000); paint();
    const iv = $("stockInterval").value;
    const truth = tk => { const q = seriesAt(tk, iv, null); if (!q.bv || q.pending || !q.bv.n || q.vb < q.va) { return null; } const bv = q.bv; let p0 = null, p1 = null; for (let k = q.va; k <= q.vb; k++) { if (bv.c[k] != null) { p0 = bv.o[k]; break; } } for (let k = q.vb; k >= q.va; k--) { if (bv.c[k] != null) { p1 = bv.c[k]; break; } } return (p0 > 0 && p1 != null) ? (p1 / p0 - 1) * 100 : null; };   // the pane's own candles over the window, read through the one loader
    const forming = tk => { const q = seriesAt(tk, iv, null); if (!q.bv || !q.bv.n) { return false; } for (let k = q.vb; k >= q.va; k--) { if (q.bv.c[k] != null) { const lc = q.bv.candles[k]; return !!(lc && lc.forming); } } return false; };   // the pane's last drawn candle under way: the header and the candles are two reads of a moving edge (2026-10-29)
    const gap = txt => { const m = /([+-]?[0-9.]+)% vs SPY/.exec(txt); return m ? +m[1] : null; };   // the gap: the number, then "vs SPY" (2026-10-30)
    await seeEach(b => truth(b.querySelector(".chdr b").dataset.tk) != null);
    const rowsG = hdrs().map(h => { const b = h.querySelector("b"), sh = b.textContent, tk = b.dataset.tk; return { tk, shown: sh, g: shown(h.textContent, sh), ex: gap(h.textContent), want: truth(tk), forming: forming(tk) }; });
    const spyRow = rowsG.find(r2 => r2.shown === "SPY"), etfs = rowsG.filter(r2 => r2.shown !== "SPY");
    const gainOk = rowsG.every(r2 => r2.g != null && r2.want != null && Math.abs(r2.g - r2.want) <= (r2.forming ? 0.5 : 0.051));
    const exOk = !!spyRow && etfs.length === 11 && etfs.every(r2 => r2.ex != null && Math.abs(r2.g - spyRow.g - r2.ex) <= 0.151);
    const orderOk = etfs.every((r2, k) => k === 0 || etfs[k - 1].ex >= r2.ex);
    click($("sectorsBtn")); paint();
    const back = await until(() => !stackMode && !!$("priceChart"), 8000);
    log(okPanes && back && gainOk && exOk && orderOk, "sectors view: 12 panes + volumes", nP + " panes, " + nS + " svgs" + (back ? "" : " — did not return to the stock chart")
      + " · the served gains equal the candles' over the window (" + iv + ")=" + gainOk + ", each excess = its gain less SPY's=" + exOk + ", in order of excess=" + orderOk
      + (gainOk && exOk ? "" : " " + JSON.stringify(rowsG.filter(r2 => r2.g == null || r2.want == null || Math.abs(r2.g - r2.want) > 0.051 || (r2.shown !== "SPY" && (r2.ex == null || !spyRow || Math.abs(r2.g - spyRow.g - r2.ex) > 0.151))).slice(0, 3))));
  });

  // time asked at once): the charts in view and a screen beyond are asked - their candles and their layers - and no other; scrolled, the
  // charts it reaches are asked and those it left behind are asked no more. The reach is read from the blocks' own places.
  await step("a stack asks the charts in view and a screen beyond it, nothing more: scrolled to its end, the charts it reaches are asked and those it left behind are asked no more", async () => {
    const tkWas = selectedTicker, hWas = { ..._chartH }, keep = activeInds.slice(), viewWas = { ...view };
    let ok = false, note = "";
    try {
      if (!selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }
      setView({ res: "1D" }, true);
      activeInds.push(chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 20 }));
      stackClear();
      if (stackMode !== "sectors") { click($("sectorsBtn")); } paint();
      const body = $("stockBody"), room = $("stockRoom");
      await until(() => { paint(); return body.querySelectorAll(".cpane").length >= 12; }, 60000);
      const H = room.clientHeight, each = Math.ceil(H * 0.45) + 3, tks = [...body.querySelectorAll(".cpane")].map(b => b._ch.t);
      for (const t of tks) { _chartH[t] = each; } paint();                 // each block near half the area: the stack some six areas tall, so some lie beyond a screen
      const N = nm => [...NEEDS].find(n => n.name === nm), need = N("the chart list"), layers = N("the charts' layers");
      const asked = (n, path, t) => [...n.asks.keys()].some(ch => ch.startsWith("store:/" + path + "?ticker=" + encodeURIComponent(t) + "&"));
      const reach = () => new Set([...body.querySelectorAll(".cpane")].filter(inReach).map(b => b._ch.t));   // in view or within a screen of it, by the blocks' own places
      const agrees = () => { paint(); const R = reach(); return tks.every(t => asked(need, "candles", t) === R.has(t) && asked(layers, "indicators", t) === R.has(t)); };
      const top = await until(agrees, 15000), R0 = reach(), beyond = tks.filter(t => !R0.has(t));
      const later = beyond.filter(t => !seriesAt(t, _chartList.interval, null).bv).length, saysLater = later ? $("stockRange").textContent.includes(later + " more as they come into view") : !/more as they come into view/.test($("stockRange").textContent);   // those beyond reach holding no candles yet - an earlier look may have landed them all
      room.scrollTop = room.scrollHeight; paint();
      const end = await until(agrees, 15000), R1 = reach(), left = tks.filter(t => R0.has(t) && !R1.has(t)), reached = tks.filter(t => !R0.has(t) && R1.has(t));
      ok = top && end && beyond.length > 0 && left.length > 0 && reached.length > 0 && saysLater;
      note = tks.length + " charts, each " + each + " px in an area of " + H + " px · at the top: the asked are the ones in reach " + top + " (" + R0.size + " in reach, " + beyond.length + " beyond and unasked, " + later + " of them holding no candles), the range line says so " + saysLater
        + " · scrolled to its end: the asked are the ones in reach " + end + " (" + left.length + " left behind, asked no more; " + reached.length + " reached, asked)";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      $("stockRoom").scrollTop = 0;
      for (const k of Object.keys(_chartH)) { if (!(k in hWas)) { delete _chartH[k]; } }
      Object.assign(_chartH, hWas); activeInds = keep.slice();
      if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); }
      setView(viewWas, true); selectedTicker = tkWas; paint();
    }
    log(ok, "a stack asks the charts in view and a screen beyond it, nothing more: scrolled to its end, the charts it reaches are asked and those it left behind are asked no more", note);
  });

  // THE REACH DOES NOT MOVE WITH THE HEAD (2026-11-10, the lineage stack asked and cancelled one chart 8-23 times a second: the range line's
  // words for what is loading wrapped as the chart at the reach's edge was asked, the room shrank, the chart left the reach and was cancelled,
  // the words unwrapped, again). The head taking a third of the room more - as words wrapping or an error line do - and giving it back: no chart
  // goes in or out of reach and no ask is cancelled. The blocks are shorter than twice that growth, so under a reach measured in the room's
  // box (the growth moved its edge twice over against the blocks) one of them crosses.
  await step("the reach does not move with the head: the pane's head taking a third of the room more, and giving it back, puts no chart in or out of reach and cancels no ask", async () => {
    const tkWas = selectedTicker, hWas = { ..._chartH }, viewWas = { ...view }, un = onUnasked, pad = document.createElement("div");
    let ok = false, note = "", cut = [];
    try {
      if (!selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }
      setView({ res: "1D" }, true);
      stackClear();
      if (stackMode !== "sectors") { click($("sectorsBtn")); } paint();
      const body = $("stockBody"), room = $("stockRoom");
      await until(() => { paint(); return body.querySelectorAll(".cpane").length >= 12; }, 60000);
      const H = room.clientHeight, grow = Math.max(24, Math.floor(H / 3)), each = 2 * grow - 8, tks = [...body.querySelectorAll(".cpane")].map(b => b._ch.t);
      for (const t of tks) { _chartH[t] = each; } paint();
      const places = () => tks.map(t => (_charts.get(t) && _charts.get(t).rx.seen ? "+" : "-")).join("");
      await until(() => { paint(); return !Object.keys(taskLayer().tasks).some(k => k.includes("/candles?") || k.includes("/indicators?")); }, 30000);
      const s0 = places();
      onUnasked = ch => { if (/\/candles\?|\/indicators\?/.test(ch)) { cut.push(ch.slice(0, 60)); } return un(ch); };
      pad.style.height = grow + "px"; $("stockHead").appendChild(pad); paint(); paint();
      const H1 = room.clientHeight, s1 = places();
      pad.remove(); paint(); paint();
      const s2 = places();
      ok = H1 > 0 && H1 <= H - grow + 2 && s0.includes("+") && s0.includes("-") && s1 === s0 && s2 === s0 && !cut.length;
      note = tks.length + " charts of " + each + " px, the room " + H + " px then " + H1 + " px with the head " + grow + " px taller · in reach " + s0 + " -> " + s1 + " -> " + s2 + " · asks cancelled: " + cut.length + (cut.length ? " (" + cut.slice(0, 3).join(" ") + ")" : "");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      onUnasked = un; pad.remove();
      $("stockRoom").scrollTop = 0;
      for (const k of Object.keys(_chartH)) { if (!(k in hWas)) { delete _chartH[k]; } }
      Object.assign(_chartH, hWas);
      if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); }
      setView(viewWas, true); selectedTicker = tkWas; paint();
    }
    log(ok, "the reach does not move with the head: the pane's head taking a third of the room more, and giving it back, puts no chart in or out of reach and cancels no ask", note);
  });

  // support showing the multiple charts in a more generalized way. When we look at single charts, we are able to see the indicators and buy and sell
  // rules operate on them, and we are able to see the green and red boxes and any indicators. I believe that shouldn't change whether we are showing
  // single charts or multiple charts"): every block of a stack is the whole chart, drawn by the one path the single chart is drawn by
  await step("a frame writes, reads once, then paints: a change of a stack's look draws each chart once, no second pass for its size; a frame on the clock stops at its budget and the next goes on; the page records what it cost", async () => {
    const NAME = "a frame writes, reads once, then paints: a change of a stack's look draws each chart once, no second pass for its size; a frame on the clock stops at its budget and the next goes on; the page records what it cost";
    let ok = false, note = "";
    const modeWas = $("viewMode").value, stackWas = stackMode, keep = activeInds.slice();
    try {
      activeInds = []; _dockOpen.chart = true; paint();
      if (stackMode !== "sectors") { click($("sectorsBtn")); paint(); }
      const landed = await until(() => { paint(); return $("stockBody").querySelectorAll(".cpane").length >= 12; }, 150000) && await seeEach(b => !!b.querySelector("svg.cprice path"), 150000);
      await new Promise(r => setTimeout(r, 400)); paint();                     // the boxes settled
      const views = [..._charts.values()].filter(c => c.box.isConnected), before = views.map(c => c.view.draws), sizes0 = _sizeRedraws;
      PERF.frames.length = 0; PERF.long.length = 0;
      $("viewMode").value = modeWas === "hollow" ? "candles" : "hollow"; $("viewMode").dispatchEvent(new Event("change", { bubbles: true }));
      flush(0);                                                                // a frame on the clock with no budget left: the structure written and measured, the paints wait
      const waiting = _paints.size, measured = views.every(c => !!c.price._box && [c.price, c.vol, ...c.subs].map(p => p._box.w + "x" + p._box.h).join(",") === c._boxSig);
      flush();                                                                 // by hand: all of it
      const none = _paints.size === 0;
      await new Promise(r => setTimeout(r, 400)); paint();                     // a second pass for its size would come here
      const deltas = views.map((c, k) => c.view.draws - before[k]), onceEach = deltas.every(d => d === 1), noSecond = _sizeRedraws === sizes0;
      const recorded = "frames" in PERF && "long" in PERF && "ring" in PERF && typeof ringFrame().perf === "object";
      ok = landed && waiting >= views.length && measured && none && onceEach && noSecond && recorded;
      note = "landed " + landed + " · " + views.length + " charts: waiting after a frame with no budget " + waiting + ", measured before painted " + measured + " · all painted by hand " + none + " · each drawn once " + onceEach + " (" + deltas.join(",") + ") · no second pass for its size " + noSecond + " · the recorder in the frame " + recorded;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      activeInds = keep.slice(); $("viewMode").value = modeWas; $("viewMode").dispatchEvent(new Event("change", { bubbles: true }));
      if (stackMode !== stackWas) { if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); } if (stackWas) { click($(stackWas === "clusters" ? "clustersBtn" : "sectorsBtn")); } }
      paint();
    }
    log(ok, NAME, note);
  });
  await step("every chart of a stack is the whole chart: an SMA chip, the macro lines, a swing turn's trade boxes and the volume pane draw on every block of the sectors stack, as on the single chart", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, macWas = $("showMacro").checked, stackWas = stackMode;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); }
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      askWindow({ a: Date.now() - 400 * 864e5, b: "live" }, { auto: false });   // a window of about four hundred days at the chart's size: room for a swing turn's trades
      const s20 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 20 });
      const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig", win: 20 });
      const st = chipOf({ key: "swturn", input: "cl", unit: "wig", win: 20, period: 2, id: _indSeq++, color: pickIndColor(), exec: { entry: "next_open", exit: "next_open" } });
      activeInds.push(s20, sw, st); $("showMacro").checked = true; paint();
      const whole = b => { const pc = b.querySelector("svg.cprice"), vc = b.querySelector("svg.cvol"); return !!pc && pc.textContent.includes(indLabel(s20)) && /[+\-\u2212]\d+\.\d%/.test(pc.textContent) && pc.querySelectorAll("line.macroline").length > 0 && !!vc && vc.style.display !== "none" && vc.querySelectorAll("rect").length > 0; };   // the chip's line named in the legend, a trade's % box, a macro line, the volume pane's bars
      const single = () => $("stockBody").querySelector(".cpane.lead.shared");   // the single chart's block in its own list
      const onSingle = await until(() => { paint(); return !stackMode && !!single() && whole(single()); }, 90000);
      click($("sectorsBtn")); paint();
      const blocks = () => [...$("stockBody").querySelectorAll(".cpane")];
      const all = await until(() => { paint(); return blocks().length >= 12; }, 150000) && await seeEach(whole, 150000);
      const B = blocks(), nWhole = B.filter(whole).length, solo = B.filter(b => b.classList.contains("shared")).length;   // a stack's blocks are not the single chart's shared list
      const named = B.every(b => getComputedStyle(b.querySelector(".chdr")).display !== "none" && !!b.querySelector(".chdr b[data-tk]"));   // every stacked block names its subject
      const oneLead = B.filter(b => b.querySelector("svg#priceChart")).length === 1 && !!B[0].querySelector("svg#priceChart");   // the lead's panes carry the page's names: SPY's, first
      const volRoom = B.every(b => { const v = b.querySelector("svg.cvol"), bars = [...v.querySelectorAll("rect")].filter(r => +r.getAttribute("height") > 1); return v.getBoundingClientRect().height >= STACK_VOL - 1 && bars.length > 0; });
      ok = onSingle && all && solo === 0 && named && oneLead && volRoom;
      note = "the single chart drew the chip, a trade box and the macro lines=" + onSingle + " | " + B.length + " blocks, " + nWhole + " whole (chip + trade boxes + macro lines + volume pane) | none solo=" + (solo === 0) + " | every volume row has room and bars=" + volRoom + " | every block named=" + named + " | one lead, SPY first=" + oneLead;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); $("showMacro").checked = macWas; if (stackMode !== stackWas) { if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); } if (stackWas) { click($(stackWas === "clusters" ? "clustersBtn" : "sectorsBtn")); } } selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "every chart of a stack is the whole chart: an SMA chip, the macro lines, a swing turn's trade boxes and the volume pane draw on every block of the sectors stack, as on the single chart", note);
  });

  // at all clusters, the clusters button stacks every circle of the treemap's tree - SPY's pane first, then a pane per circle drawing
  // its line alone (no volume pane: a line has no traded volume), each header the circle's gain and its excess vs SPY from the one
  // /gains reply, the rows in order of excess; a circle's header charts it at the cursor; the button exists while the grouping is all
  // clusters and is gone under another grouping
  await step("clusters stack: every circle of the all-clusters tree as a pane of its line, ranked by excess vs SPY; the stack stays under another grouping and is the reader's to close; a header charts the circle", async () => {
    let ok = false, note = "";
    const tkWas = selectedTicker, grpWas = $("mapGroup").value, dockWas = { ..._dockOpen }, modeWas = stackMode;
    const setGroup = g => { $("mapGroup").value = g; $("mapGroup").dispatchEvent(new Event("change", { bubbles: true })); paint(); };
    const unb64 = b => JSON.parse(decodeURIComponent(escape(atob(b.replace(/-/g, "+").replace(/_/g, "/")))));
    try {
      if (!selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }   // the view is the chart area's: a name charted when the step runs alone
      setGroup("flat");
      const btnOn = $("clustersBtn").style.display !== "none";
      stackClear();
      click($("clustersBtn")); paint();
      const treeUp = await until(() => { const T2 = mapTree(); return !!(T2 && T2.tree && T2.tree.root); }, 120000); paint();
      const T = mapTree(), circles = T ? ownCircles(T.tree) : [], n = circles.length;
      const okPanes = await until(() => $("stockBody").querySelectorAll(".cpane").length === n + 1, 120000);
      const hdrs = () => [...$("stockBody").querySelectorAll(".chdr")];
      const shown = (txt, lbl) => { const m = new RegExp(lbl.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + " ([+-]?[0-9.]+)%").exec(txt); return m ? +m[1] : null; };
      const gainUp = h => { const b = h.querySelector("b"); return !!b && shown(h.textContent, b.textContent) != null; };
      const landed = await until(() => hdrs().length === n + 1 && hdrs().every(gainUp) && hdrs().filter(h => /vs SPY/.test(h.textContent)).length === n, 120000); paint();
      const iv = $("stockInterval").value;
      const truth = tk => { const q = seriesAt(tk, iv, null); if (!q.bv || q.pending || !q.bv.n || q.vb < q.va) { return null; } const bv = q.bv; let p0 = null, p1 = null; for (let k = q.va; k <= q.vb; k++) { if (bv.c[k] != null) { p0 = bv.o[k] != null ? bv.o[k] : bv.c[k]; break; } } for (let k = q.vb; k >= q.va; k--) { if (bv.c[k] != null) { p1 = bv.c[k]; break; } } return (p0 > 0 && p1 != null) ? (p1 / p0 - 1) * 100 : null; };   // THE WINDOW'S GAIN OF A LINE: the first candle's open, or its level when it has none, to the last close
      const forming = tk => { const q = seriesAt(tk, iv, null); if (!q.bv || !q.bv.n) { return false; } for (let k = q.vb; k >= q.va; k--) { if (q.bv.c[k] != null) { const lc = q.bv.candles[k]; return !!(lc && lc.forming); } } return false; };
      const gap = txt => { const m = /([+-]?[0-9.]+)% vs SPY/.exec(txt); return m ? +m[1] : null; };   // the gap: the number, then "vs SPY" (2026-10-30)
      await seeEach(b => truth(b.querySelector(".chdr b").dataset.tk) != null, 120000);
      const rowsG = hdrs().map(h => { const b = h.querySelector("b"), tk = b.dataset.tk; return { tk, shown: b.textContent, g: shown(h.textContent, b.textContent), ex: gap(h.textContent), want: truth(tk), forming: forming(tk), synth: !!(INSTR[tk] && INSTR[tk].synth), vols: [...h.parentElement.querySelectorAll("svg.cvol")].filter(s2 => s2.style.display !== "none").length, svgs: [...h.parentElement.querySelectorAll("svg")].filter(s2 => s2.style.display !== "none").length }; });   // the panes shown: a block always holds its volume pane, hidden where the series has no volume (THE CHART IS AN OBJECT)
      const spyRow = rowsG[0], cRows = rowsG.slice(1);
      const spyFirst = !!spyRow && spyRow.shown === "SPY" && !spyRow.synth && spyRow.vols === 1;
      const everyCircle = n > 0 && cRows.length === n && cRows.every(r2 => r2.synth) && new Set(cRows.map(r2 => r2.tk)).size === n;
      const names = new Set(circles.map(nd => tickerOf(cluName(nd, T.tree)))), nodes = new Set(circles.map(nd => String(nd.id)));
      const namesOk = cRows.every(r2 => names.has(r2.shown));
      const recipesOk = cRows.every(r2 => { const rc = unb64(INSTR[r2.tk].recipe); return rc.kind === "cluster" && rc.own === true && nodes.has(String(rc.node)) && rc.tree === T.tree.key && rc.as_of === T.b && rc.window === T.win && rc.res === T.res; });
      const lineAlone = cRows.every(r2 => r2.vols === 0 && r2.svgs === 1);
      const gainOk = rowsG.every(r2 => r2.g != null && r2.want != null && Math.abs(r2.g - r2.want) <= (r2.forming ? 0.5 : 0.051));
      const exOk = cRows.every(r2 => r2.ex != null && Math.abs(r2.g - spyRow.g - r2.ex) <= 0.151);
      const orderOk = cRows.every((r2, k) => k === 0 || cRows[k - 1].ex >= r2.ex);
      const titleOk = /^CLUSTERS/.test($("stockTk").textContent) && $("stockRange").textContent.includes(n + " circles") && $("stockTk").scrollWidth <= $("stockTk").clientWidth;   // the name fits its slot, its words on the window's line (A NAME IN ITS SLOT)
      // A STACK THE READER OPENED IS THEIRS TO CLOSE: another grouping on the treemap leaves the stack and its button standing
      setGroup("tree"); paint();
      const stays = stackMode === "clusters" && $("clustersBtn").style.display !== "none" && $("stockBody").querySelectorAll(".cpane").length === n + 1;
      // pressed off with nothing selected, the chart area shows SPY, never a blank under a stale title
      selectedTicker = null; click($("clustersBtn")); paint();
      const spyShown = await until(() => !stackMode && !!$("priceChart") && /^SPY\b/.test($("stockTk").textContent) && $("priceChart").querySelector("path") && $("stockBody").clientWidth > 0 && !!$("stockBody").closest("#dock"), 20000);   // SHOWN: the chart panel laid out in the dock, not drawn into a parked one (2026-11-01: the old pass drew SPY into the panel the dock had parked - the step saw the DOM, the reader the placeholder)
      const gone = $("clustersBtn").style.display === "none";   // off the stack, under the tree grouping the button is gone
      setGroup("flat"); paint(); click($("clustersBtn")); paint();
      await until(() => $("stockBody").querySelectorAll(".cpane").length === n + 1 && hdrs().every(gainUp), 120000); paint();
      // a circle's header charts it at the cursor: the stack steps aside, the circle is the chart
      const first = cRows[0];
      click($("stockBody").querySelectorAll(".chdr b")[1]); paint();
      const charted = await until(() => !!first && selectedTicker === first.tk && !stackMode && !!$("priceChart") && !stackMode, 8000);
      ok = btnOn && treeUp && okPanes && landed && spyFirst && everyCircle && namesOk && recipesOk && lineAlone && gainOk && exOk && orderOk && titleOk && stays && spyShown && gone && charted;
      note = "button under all clusters=" + btnOn + " · tree=" + treeUp + " · " + (n + 1) + " panes=" + okPanes + " · gains landed=" + landed + " · SPY first with volume=" + spyFirst + " · every circle once=" + everyCircle + " (" + n + ")"
        + " · named by its leader=" + namesOk + " · each pane the circle's recipe (tree, node, moment, window)=" + recipesOk + " · line alone, no volume=" + lineAlone
        + " · each gain = its own candles' first price -> last close (" + iv + ")=" + gainOk + " · excess = gain less SPY's=" + exOk + " · in order of excess=" + orderOk + " · title=" + titleOk
        + " · stays under another grouping=" + stays + " · pressed off with nothing selected the chart shows SPY=" + spyShown + " · off the stack, gone under the tree grouping=" + gone + " · a header charts the circle=" + charted
        + (gainOk && exOk ? "" : " " + JSON.stringify(rowsG.filter(r2 => r2.g == null || r2.want == null || Math.abs(r2.g - r2.want) > (r2.forming ? 0.5 : 0.051)).slice(0, 4)));
    } catch (e) { note = "threw: " + (e && e.message); }
    finally {
      setGroup(grpWas);
      stackMode = modeWas; selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint();
    }
    log(ok, "clusters stack: every circle of the all-clusters tree as a pane of its line, ranked by excess vs SPY; the stack stays under another grouping and is the reader's to close; a header charts the circle", note);
  });

  // live entry's refresh asks the server from its first candle under way (else from its last candle's end), keeps the head and takes the
  // reply's tail and facts; a reply of another version of the data refuses the merge and the whole stretch is asked once
  await step("a refresh asks the tail: from the first candle under way, the head kept, the reply's tail taken; another data version asks the whole", async () => {
    let ok = false, note = "";
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, fetch0 = window.fetch, stackWas = stackMode;
    const asked = [];
    try {
      exitStack();                                   // the step reads the single chart's entry: a stack left on by the step before (the clusters stack stays by design) would show no single chart and the entry would never land
      setView({ a: null, b: "live", res: "1D", period: "6M" }, true);
      _dockOpen.chart = true; selectedTicker = held("SPY"); paint();
      const landed0 = await until(() => { paint(); return !!(_shownBv && _shownBv.src && _shownBv.src._args && !_shownBv.src.loading && _shownBv.src.candles && _shownBv.src.candles.length > 20); }, 60000);
      const A = _shownBv.src._args.slice();
      delete _candleS.map[_candleS.key(...A)]; paint();   // A FRESH LANDING RIGHT BEFORE THE REFRESH: an entry landed minutes earlier in a full run is of an older data version (the version moves during the session), and its tail is rightly refused - the step proves the merge, so its head must be of the version now
      const landed = landed0 && await until(() => { paint(); const s = _shownBv && _shownBv.src; return !!(s && s._args && !s.loading && s.candles && s.candles.length > 20 && _candleS.map[_candleS.key(...s._args)] === s); }, 180000);   // THE ENTRY THE CHART SHOWS after the fresh landing - its own args: in a full run the stretch's pads stand where earlier steps left them, so the fresh ask may carry another stretch than the deleted key (the gate and three full runs waited on a key never asked)
      const A2 = landed ? _shownBv.src._args.slice() : A;
      A.length = 0; A.push(...A2);
      const old = _candleS.map[_candleS.key(...A)];
      if (!old) { throw new Error("the SPY entry did not land (landed0=" + landed0 + ", landed=" + landed + ")"); }
      const cs = old.candles, k = cs.findIndex(c => c && c.t >= old.settled), from = k >= 0 ? cs[k].t : cs[cs.length - 1].tEnd;   // the reply's settled moment: the start of the trading day the store can still write
      window.fetch = (u, o) => { const su = String(u); if (su.startsWith("/candles?")) { asked.push(su); } return fetch0(u, o); };   // the candle asks alone (the page's progress poll rides fetch too)
      _candleS.refresh(...A);
      const settled = await until(() => _candleS.map[_candleS.key(...A)] !== old && !_candleS.map[_candleS.key(...A)].loading, 30000);
      const fresh = _candleS.map[_candleS.key(...A)];
      const u1 = asked[0] || "", q1 = new URLSearchParams(u1.split("?")[1] || "");
      const tailAsked = asked.length === 1 && u1.startsWith("/candles?") && q1.get("t0") === String(from) && (A[3] == null ? !q1.has("t1") : q1.get("t1") === String(A[3]));
      const head = cs.filter(c => c.t < from), headKept = fresh.candles.length >= head.length && head.every((c, i) => fresh.candles[i].t === c.t && fresh.candles[i].c === c.c && fresh.candles[i].o === c.o);
      const tailTaken = fresh.candles.slice(head.length).every(c => c.t >= from) && fresh.candles.length - head.length <= cs.length - head.length + 2 && fresh.v === old.v && fresh.v != null && fresh._args && fresh._args.length === A.length;
      // another version of the data: the merge refused, the whole stretch asked once
      asked.length = 0;
      const fresh1 = _candleS.map[_candleS.key(...A)]; fresh1.v = "another version";
      _candleS.refresh(...A);
      const settled2 = await until(() => _candleS.map[_candleS.key(...A)] !== fresh1 && !_candleS.map[_candleS.key(...A)].loading, 30000);
      const fresh2 = _candleS.map[_candleS.key(...A)];
      const q2 = asked.map(u => new URLSearchParams(u.split("?")[1] || ""));
      const wholeAsked = asked.length === 2 && q2[0].get("t0") === String(from) && (A[2] == null ? !q2[1].has("t0") : q2[1].get("t0") === String(A[2])) && fresh2.candles.length >= cs.length - 1 && fresh2.v !== "another version" && fresh2.candles[0].t === cs[0].t;
      ok = landed && settled && tailAsked && headKept && tailTaken && settled2 && wholeAsked;
      note = "landed=" + landed + " · settled=" + old.settled + " · the refresh asked the tail alone from " + (k >= 0 ? "the first candle of the day the store can still write" : "the last end") + " (" + from + ")=" + tailAsked + " · head of " + head.length + " candles kept=" + headKept + " · the tail " + (fresh.candles.length - head.length) + " candles taken with the reply's facts, one version=" + tailTaken
        + " · another version: the tail refused and the whole stretch asked once=" + wholeAsked + (ok ? "" : " asked=" + JSON.stringify(asked.map(u => u.slice(0, 90))));
    } catch (e) { note = "threw: " + (e && e.message); }
    finally { window.fetch = fetch0; selectedTicker = tkWas; _dockOpen.chart = dockWas; stackMode = stackWas; setView(viewWas, true); paint(); }
    log(ok, "a refresh asks the tail: from the first candle under way, the head kept, the reply's tail taken; another data version asks the whole", note);
  });

  // that cadence ... scrub the cursor on the tree map, and it would give you the clusters which were generated at each alignment")
  await step("a clustering's cadence: the size select exists only while the box is checked; with a week, every cursor inside a week shows the tree born at the week's start - one key through the week, equal to the plain tree asked at that birth - and the next week's start moves it; the legend says re-formed every week; off, the cursor's own tree again", async () => {
    let ok = false, note = "";
    const grpWas = $("mapGroup").value, onWas = $("cmCadOn").checked, cadWas = $("cmCad").value, curWas = _cur.map, dockWas = { ..._dockOpen };
    try {
      _dockOpen.map = true; paint();
      $("mapGroup").value = "flat"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      $("cmCadOn").checked = false; $("cmCadOn").dispatchEvent(new Event("input")); paint();
      const hiddenOff = $("cmCad").style.display === "none";
      const sizes = [...$("cmCad").options].map(o => o.value), cad = sizes[Math.min(sizes.length - 1, sizes.indexOf(paneRes("map")) + 1)];   // the cadence one size coarser than the map's own (whatever the sizes are): several cursors of the map's size fall inside one of its slots
      $("cmCadOn").checked = true; $("cmCadOn").dispatchEvent(new Event("input")); flush(); $("cmCad").value = cad; $("cmCad").dispatchEvent(new Event("input")); paint();
      const shownOn = $("cmCad").style.display !== "none", set0 = $("mapUniverse").value;
      const S1 = paneSlots("map"), W1 = await slotsLoad(cad, ethSrv(), null);      // the cut's slots of the map's size, and of the cadence's
      const k0 = Math.max(0, S1.n - 1 - 30), seen = [];                             // eight cursors from thirty slots back: at least one cadence boundary inside them
      for (let k = k0; k < k0 + 8; k++) {
        paneSet("map", S1.ends[k]); paint();
        await until(() => { paint(); const m = mapTree(); return !!(m && m.tree && m.cad === cad && _mapTree.key === comoveWindow("map").key + "|" + set0); }, 120000);   // the cursor's own window adopted, with its birth
        const m = mapTree(); if (!m || !m.tree || _mapTree.key !== comoveWindow("map").key + "|" + set0) { break; }
        const wk = slotEndedBy(cad, S1.ends[k]);                                    // the last cadence slot ended by the cursor: its end is the birth (a cursor at that close shows the new tree)
        seen.push({ cursor: S1.ends[k], b: m.b, want: W1.ends[wk], key: m.tree.key, wlbl: m.wlbl });
      }
      const births = seen.length === 8 && seen.every(s => s.b === s.want);
      const byWeek = new Map(); for (const s of seen) { if (!byWeek.has(s.b)) { byWeek.set(s.b, new Set()); } byWeek.get(s.b).add(s.key); }
      const oneTreePerWeek = byWeek.size >= 2 && [...byWeek.values()].every(ks => ks.size === 1);
      const w0 = comoveWindow("map"), first = seen[0];   // the plain tree asked at the first birth, no cadence: the same tree
      let sameAsPlain = false;
      if (first) {
        _cmwS.ensure(w0.win, w0.res, first.b, undefined, set0);
        await until(() => { const e = _cmwS.map[_cmwS.key(w0.win, w0.res, first.b, undefined, set0)]; return !!(e && !e.loading && !e.err && e.key); }, 120000);
        const e = _cmwS.map[_cmwS.key(w0.win, w0.res, first.b, undefined, set0)];
        sameAsPlain = !!(e && e.key === first.key && e.b === first.b);
      }
      const said = "re-formed every " + sizeWords(cad);
      await until(() => { paint(); return $("legClu").textContent.includes(said); }, 60000);   // the legend is written when the frame draws, and a frame waits for its cursor's own size and colour derives
      const legendOk = $("legClu").textContent.includes(said) && seen.every(s => (s.wlbl || "").includes(said));
      $("cmCadOn").checked = false; $("cmCadOn").dispatchEvent(new Event("input")); paint();
      const hiddenAgain = $("cmCad").style.display === "none";
      await until(() => { paint(); const m = mapTree(); return !!(m && !m.cad && m.b === paneT("map")); }, 120000);
      const mOff = mapTree(), ownAgain = !!(mOff && !mOff.cad && mOff.b === paneT("map"));
      ok = hiddenOff && shownOn && births && oneTreePerWeek && sameAsPlain && legendOk && hiddenAgain && ownAgain;
      note = "cadence " + cad + " \u00b7 select hidden off=" + hiddenOff + " shown on=" + shownOn + " \u00b7 " + seen.length + " cursors: each birth = the end of the last cadence slot ended by it=" + births + " \u00b7 periods seen " + byWeek.size + ", one tree key per period=" + oneTreePerWeek
        + " \u00b7 the plain tree at the first birth has the same key and moment=" + sameAsPlain + " \u00b7 legend and titles say " + said + "=" + legendOk + " \u00b7 off: select hidden=" + hiddenAgain + ", the cursor's own tree=" + ownAgain
        + (ok ? "" : " \u00b7 legend=" + JSON.stringify($("legClu").textContent.slice(0, 160)) + " \u00b7 wlbl0=" + JSON.stringify(first ? first.wlbl : null) + " \u00b7 seen=" + JSON.stringify(seen.map(s => [nyLabel(s.cursor), nyLabel(s.b), nyLabel(s.want), s.key.slice(-16)])));
    } catch (e) { note = "threw: " + (e && e.message); }
    finally { $("cmCadOn").checked = onWas; $("cmCad").value = cadWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); paneSet("map", curWas); Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "a clustering's cadence: the size select exists only while the box is checked; with a week, every cursor inside a week shows the tree born at the week's start - one key through the week, equal to the plain tree asked at that birth - and the next week's start moves it; the legend says re-formed every week; off, the cursor's own tree again", note);
  });

  // "add them under the group area so that I can look at the results")
  await step("lifelong clusters: the group entry asks the tree over every candle known at the cursor (the window all), the window select steps aside and its words stand, the legend says lifelong clusters over all history, the clusters button exists, the grouping a rule row would name carries the window all; back to the cluster tree the select returns", async () => {
    let ok = false, note = "";
    const grpWas = $("mapGroup").value, dockWas = { ..._dockOpen };
    try {
      _dockOpen.map = true; paint();
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      const set0 = $("mapUniverse").value;
      await until(() => { paint(); const m = mapTree(); return !!(m && m.tree && m.win === "all" && _mapTree.key === comoveWindow("map").key + "|" + set0); }, 180000);   // the lifelong tree builds once on this server (seconds over thousands of candles)
      const m = mapTree();
      const treeOk = !!(m && m.tree && m.win === "all" && m.tree.win === "all" && /\|all\|/.test(m.tree.key || "") && (m.tree.root.children || []).length >= 2);
      const asked = _cmwS.key(comoveWindow("map").win, comoveWindow("map").res, comoveWindow("map").b, mapPrev(comoveWindow("map"), set0), set0, comoveWindow("map").cad), askedOk = /[?&]win=all(&|$)/.test(asked);
      const aside = $("cmWindow").style.display === "none" && $("cmWindowLbl").style.display === "none" && $("cmWinAll").style.display !== "none" && $("cmWinRes").style.display !== "none";
      await until(() => { paint(); return $("legClu").textContent.includes("lifelong clusters"); }, 60000);
      const legendOk = $("legClu").textContent.includes("lifelong clusters") && $("legClu").textContent.includes("all history to");
      const btnOk = $("clustersBtn").style.display !== "none";
      const fitKey = Object.keys(_fit).find(k => k.startsWith("cluster|" + set0 + "|") && k.split("|")[3] === "all");   // the size menu's fit asked with the lifelong window as the word all
      await until(() => !!(fitKey && _fit[fitKey]), 60000);
      const fitOk = !!(fitKey && _fit[fitKey] && !_fit[fitKey].error && Object.keys(_fit[fitKey]).length > 0);
      const grp = grpDefault("cluster"), recipeOk = !!(grp && grp.window === "all" && grpRecipe(grp) && grpRecipe(grp).window === "all" && /all history/.test(grpWords(grp)));
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      const back = $("cmWindow").style.display !== "none" && $("cmWinAll").style.display === "none" && comoveWindow("map").win !== "all";
      ok = treeOk && askedOk && aside && legendOk && btnOk && fitOk && recipeOk && back;
      note = "the size menu's fit asked with the window all and answered=" + fitOk + " \u00b7 the tree over the window all adopted=" + treeOk + " (asked " + (asked.match(/win=[^&]*/) || [""])[0] + ", " + (m && m.tree ? (m.tree.root.children || []).length : "?") + " masses at the root)=" + askedOk + " \u00b7 the window select aside, its words shown, the size still chosen=" + aside
        + " \u00b7 legend says lifelong clusters over all history=" + legendOk + " \u00b7 the clusters button exists=" + btnOk + " \u00b7 the grouping a rule row names carries window all=" + recipeOk + " \u00b7 back to the tree: the select returns=" + back
        + (ok ? "" : " \u00b7 legend=" + JSON.stringify($("legClu").textContent.slice(0, 160)) + " \u00b7 words=" + JSON.stringify(grp ? grpWords(grp) : null));
    } catch (e) { note = "threw: " + (e && e.message); }
    finally { $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "lifelong clusters: the group entry asks the tree over every candle known at the cursor (the window all), the window select steps aside and its words stand, the legend says lifelong clusters over all history, the clusters button exists, the grouping a rule row would name carries the window all; back to the cluster tree the select returns", note);
  });

  // stack's subjects are the lineages in force at the tree's birth, each a line through every re-forming
  await step("the lineages in the stack: under lifelong clusters with a cadence the clusters button stacks the lineages in force at the tree's birth - each pane a lineage's recipe with the cadence and the birth, its header saying its names and since its birth, its line's first candle before the period before (continuous through the re-formings); the title counts them", async () => {
    let ok = false, note = "";
    const grpWas = $("mapGroup").value, onWas = $("cmCadOn").checked, cadWas = $("cmCad").value, stackWas = stackMode, dockWas = { ..._dockOpen };
    try {
      _dockOpen.map = true; _dockOpen.chart = true; paint();
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      const sizes = [...$("cmCad").options].map(o => o.value), cad = sizes[Math.min(sizes.length - 1, sizes.indexOf(paneRes("map")) + 1)];
      $("cmCadOn").checked = true; $("cmCadOn").dispatchEvent(new Event("input")); flush(); $("cmCad").value = cad; $("cmCad").dispatchEvent(new Event("input")); paint();
      const set0 = $("mapUniverse").value;
      await until(() => { paint(); const m = mapTree(); return !!(m && m.tree && m.cad === cad && m.win === "all" && _mapTree.key === comoveWindow("map").key + "|" + set0); }, 180000);
      const mT = mapTree();
      stackMode = "clusters"; paint();
      const lk = [set0, mT.b, mT.win, mT.res, cad].join("|");
      const landed = await until(() => { paint(); const L = _lineCache[lk]; return !!(L && L.lineages && L.lineages.length && !L.computing); }, 900000);   // the table builds once on this server from the lifelong trees of every cadence close (kept once built)
      const L = _lineCache[lk] || { lineages: [] };
      await until(() => { paint(); return [...$("stockBody").querySelectorAll(".cpane")].length >= L.lineages.length + 1; }, 60000);
      const panes = [...$("stockBody").querySelectorAll(".cpane")], hdrs = panes.map(pn => pn.querySelector(".chdr").textContent);
      const boxesOk = await until(() => { paint(); const B = new Map(); for (const el of document.querySelectorAll("#map *")) { const x = el.__data__; if (x && x.data && x.data.L) { B.set(x.data.L.id, x.data); } } return B.size > 0 && [...B.values()].every(b => b.recipe && b.recipe.kind === "lineage" && b.recipe.id === b.L.id && b.recipe.as_of === mT.b && b.cnt === b.L.n && L.lineages.some(x => x.id === b.L.id && x.n === b.cnt)); }, 60000);
      const titleOk = /LIFELONG CLUSTERS/.test($("stockTk").textContent) && $("stockRange").textContent.includes(L.lineages.length + " lineages alive at " + nyLabel(mT.b)) && $("stockRange").textContent.includes("ranked by the gap vs SPY") && $("stockTk").scrollWidth <= $("stockTk").clientWidth;   // the name fits its slot, its words on the window's line (A NAME IN ITS SLOT)
      const tks = panes.map(pn => pn.querySelector("b[data-tk]").dataset.tk).filter(tk0 => tk0 !== held("SPY"));
      const unpack = s => { const b64 = s.replace(/-/g, "+").replace(/_/g, "/"); return JSON.parse(decodeURIComponent(escape(atob(b64 + "=".repeat((4 - b64.length % 4) % 4))))); };
      const recipes = tks.map(tk0 => INSTR[tk0] && INSTR[tk0].recipe ? unpack(INSTR[tk0].recipe) : null);
      const recipeOk = recipes.length === L.lineages.length && recipes.every(r => r && r.kind === "lineage" && r.cadence === cad && r.as_of === mT.b && r.window === "all" && L.lineages.some(x => x.id === r.id));
      const sinceOk = hdrs.length === tks.length + 1 && hdrs.slice(1).every(h => /\d+ names/.test(h) && / since /.test(h));
      const shownNames = panes.slice(1).map(pn => pn.querySelector("b[data-tk]").textContent.trim());
      const namesApart = new Set(L.lineages.map(x => x.name)).size === L.lineages.length && new Set(shownNames).size === shownNames.length && shownNames.every(x => !x.includes("\u00b7") && !/\br\.\d/.test(x));
      const W1 = await slotsLoad(cad, ethSrv(), null), wk = slotEndedBy(cad, mT.b - 1), prevBirth = W1.ends[Math.max(0, wk - 1)];   // the birth before the one in force
      const want = Math.min(10, tks.length);                                        // continuity is a fact of each line: ten landed lines prove the construction, the rest are the suite's clock (a lifelong half's line lands in seconds on a quiet worker, in a hundred on the suite's busy server)
      await seeEach(b => !!b.querySelector("svg.cprice path"), 600000, [...$("stockBody").querySelectorAll(".cpane")].slice(0, want + 1));
      const someLanded = await until(() => { paint(); const es = Object.values((chartListModel.value || { rows: {} }).rows).map(r => r.st).filter(e => e && e._args && String(e._args[0]).startsWith("\u2300") && e.candles && e.candles.length && e.first != null); return es.length >= want; }, 600000);
      const es = Object.values((chartListModel.value || { rows: {} }).rows).map(r => r.st).filter(e => e && e._args && String(e._args[0]).startsWith("\u2300") && e.candles && e.candles.length && e.first != null);
      const continuous = someLanded && es.length >= want && es.every(e => e.first < prevBirth);
      const ddShown = $("groupAvg").style.display !== "none", memOn = !$("groupAvg").querySelector('option[value="members"]').disabled;   // THE AVERAGING (2026-11-02): one dropdown for the stack, its middle choice offered where members change
      const tk1 = tks.find(t => chartSeen(t));                                    // a lineage whose chart is asked (THE STACK ASKS WHAT IS IN VIEW, 2026-11-10): the change alone re-asks every chart in reach at once; one beyond it is asked as it comes into view
      $("groupAvg").value = "members"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); flush();   // ONE FRAME, IN THIS TURN: no landing can come between - the change alone must re-ask
      const memLanded = Object.keys(_candleS.map).some(k => k.includes("group=" + encodeURIComponent(tk1) + "&") && k.includes("&avg=members"));
      const q1 = seriesQuery(tk1, mT.res), rb = await (await fetch("/candles?" + q1)).json(), mb = await (await fetch("/candles?" + q1 + "&avg=members")).json();
      const lastOf = d => (d.candles || []).filter(c => !c.forming).slice(-1)[0], lr = lastOf(rb), lm = lastOf(mb);
      const differs = !!(lr && lm && lr.t === lm.t && Math.abs(lr.c - lm.c) > 1e-9);
      $("groupAvg").value = "rebal"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); paint();
      ok = landed && titleOk && boxesOk && recipeOk && sinceOk && namesApart && continuous && ddShown && memOn && memLanded && differs;
      note = "cadence " + cad + " \u00b7 lineages landed=" + landed + " (" + L.lineages.length + ") \u00b7 the treemap's boxes count and chart them=" + boxesOk + " \u00b7 title counts them at the birth=" + titleOk + " \u00b7 every pane a lineage recipe with the cadence and the birth=" + recipeOk + " \u00b7 headers say names and since=" + sinceOk + " \u00b7 one name a circle, its own member, no id=" + namesApart
        + " \u00b7 " + es.length + " lines landed, every first candle before the period before (" + nyLabel(prevBirth) + ")=" + continuous
        + " \u00b7 the averaging beside the stack=" + ddShown + ", 'when its members change' offered=" + memOn + ", chosen: " + tk1 + "'s pane asks with it=" + memLanded + ", its last close " + (lm ? lm.c.toFixed(3) : null) + " vs rebalanced " + (lr ? lr.c.toFixed(3) : null) + " (differs " + differs + ")" + (ok ? "" : " \u00b7 title=" + JSON.stringify(($("stockTk").textContent + " | " + $("stockRange").textContent).slice(0, 220)) + " \u00b7 hdrs=" + JSON.stringify(hdrs.slice(0, 4)) + " \u00b7 firsts=" + JSON.stringify(es.slice(0, 4).map(e => e.first)));
    } catch (e) { note = "threw: " + (e && e.message); }
    finally { $("groupAvg").value = "rebal"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); stackMode = stackWas; $("cmCadOn").checked = onWas; $("cmCad").value = cadWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "the lineages in the stack: under lifelong clusters with a cadence the clusters button stacks the lineages in force at the tree's birth - each pane a lineage's recipe with the cadence and the birth, its header saying its names and since its birth, its line's first candle before the period before (continuous through the re-formings); the title counts them", note);
  });

  await step("the book's trades on every cluster's chart: the leader rule built in the editor (the close over its SMA 50 read as its rank among the lifelong clusters; buy within the top 3, sell outside it; TRADES the lifelong clusters, 3 slots) as a chip on the stack - each pane's boxes are the trades the book took on that cluster - the newest ones, those on the pane's candles - trade for trade (the fills' prices, in order) with the Strategy run's legs on it; SPY's pane draws none and says it is not one the strategy trades; the run names each cluster", async () => {
    const NAME = "the book's trades on every cluster's chart: the leader rule built in the editor (the close over its SMA 50 read as its rank among the lifelong clusters; buy within the top 3, sell outside it; TRADES the lifelong clusters, 3 slots) as a chip on the stack - each pane's boxes are the trades the book took on that cluster - the newest ones, those on the pane's candles - trade for trade (the fills' prices, in order) with the Strategy run's legs on it; SPY's pane draws none and says it is not one the strategy trades; the run names each cluster";
    let ok = false, note = "";
    const grpWas = $("mapGroup").value, onWas = $("cmCadOn").checked, cadWas = $("cmCad").value, stackWas = stackMode, dockWas = { ..._dockOpen }, n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId;
    const viewWas = { ...view };
    try {
      _dockOpen.map = true; _dockOpen.chart = true; paint();
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      const sizes = [...$("cmCad").options].map(o => o.value), cad = sizes[Math.min(sizes.length - 1, sizes.indexOf(paneRes("map")) + 2)];   // a cadence two sizes above the map's: fewer re-formings, so fewer lifelong clusters ever lived - the book over them runs in the suite's minutes (at the next size up the Strategy run outlasted the compute child's wait)
      $("cmCadOn").checked = true; $("cmCadOn").dispatchEvent(new Event("input")); flush(); $("cmCad").value = cad; $("cmCad").dispatchEvent(new Event("input")); paint();
      const set0 = $("mapUniverse").value;
      await until(() => { paint(); const m = mapTree(); return !!(m && m.tree && m.cad === cad && m.win === "all" && _mapTree.key === comoveWindow("map").key + "|" + set0); }, 180000);
      const mT = mapTree();
      stackMode = "clusters"; setView({ a: null, b: "live", res: mT.res, period: "max" }, true); paint();   // the stack at the clustering's own size over the whole history: its lines come from the one kept table (at another size each line is laid file by file - the gate's 1800 s went on 85 of them)
      const lk = [set0, mT.b, mT.win, mT.res, cad].join("|");
      await until(() => { paint(); const L = _lineCache[lk]; return !!(L && L.lineages && L.lineages.length && !L.computing); }, 900000);
      const L = _lineCache[lk];
      await until(() => { paint(); return [...$("stockBody").querySelectorAll(".cpane")].length >= L.lineages.length + 1; }, 60000);
      // THE LEADER RULE, BUILT IN THE EDITOR (2026-11-03): the close's distance above the SMA 50 (a ratio chip, as a share), read as its rank among the lifelong clusters; buy while within the top 3, sell while not; TRADES the lifelong clusters (the treemap's clustering as it stands, the stack's averaging), 3 slots
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: mT.res });
      const dist = chipOf({ key: "ratio", id: _indSeq++, color: pickIndColor(), a: "price", b: s50.id, sres: mT.res });   // the close over its SMA 50: the same order among the clusters as the distance above it
      activeInds.push(s50, dist); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab(indSpec(dist, 0, 10)) !== undefined, 15000); flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the row holds: " + [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(x => x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = !!v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 20000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      for (const [p2, word] of [["buy.0.while.0", "top"], ["sell.0.while.0", "nottop"]]) {
        set(p2, "chip", String(dist.id)); set(p2, "rank", "life"); await settle(p2);
        set(p2, "what", word); set(p2, "num", "3"); set(p2.split(".while")[0], "exec", "next_open");   // a rank row's object is a number: its box stands alone
      }
      set("rule", "universe", "lineages"); set("rule", "slots", "3");
      const spec = indSpec(d, 0, 10), rs = ruleServer(d, 0, 10);
      if (!spec) { throw new Error("the rule is unfinished: " + ruleText(d)); }
      const built = !!rs && !!rs.universe && !!rs.universe.lineages && rs.universe.lineages.cadence === cad && rs.slots === 3 && /^rank~l\(/.test(rs.buy[0].while[0].src) && rs.buy[0].while[0].src.includes("~/~") && rs.sell[0].while[0].what === "nottop";
      paint();
      const unpack = s2 => { const b64 = s2.replace(/-/g, "+").replace(/_/g, "/"); return JSON.parse(decodeURIComponent(escape(atob(b64 + "=".repeat((4 - b64.length % 4) % 4))))); };
      const spyTk = held("SPY"), paneTks = [...$("stockBody").querySelectorAll(".cpane")].map(pn => pn.querySelector("b[data-tk]").dataset.tk), lins = paneTks.filter(tk => tk !== spyTk);
      await new Promise(r => setTimeout(r, 15000));                                 // THE CANDLES KEEP FLOWING WHILE THE BOOK COMPUTES (2026-11-03): the book is the engine child's; a candles ask meanwhile answers in seconds, not behind it
      const tC = performance.now(); const cFlow = await (await fetch("/candles?ticker=" + encodeURIComponent(spyTk) + "&res=" + mT.res + "&eth=0")).json(); const candlesMs = Math.round(performance.now() - tC), flowing = !!(cFlow.candles && cFlow.candles.length) && candlesMs < 8000;
      const entryOf = frag => Object.entries(_indS.map).filter(([k, e]) => k.includes(frag) && e && !e.loading && e.rects && (spec in e.rects)).map(([k, e]) => e)[0] || null;
      const fragOf = tk => tk === spyTk ? "ticker=" + encodeURIComponent(tk) + "&" : "group=" + encodeURIComponent(tk) + "&";
      const want = Math.min(8, lins.length);                                         // the book is one run: eight panes landed prove every pane reads it (the rest are the suite's clock)
      const seen9 = await seeEach(b => !!entryOf(fragOf(b._ch.t)), 1200000, [...$("stockBody").querySelectorAll(".cpane")].slice(0, want + 1)), seenSaid = seeSaid;
      const landed = seen9 && await until(() => { paint(); return lins.filter(tk => entryOf(fragOf(tk))).length >= want && !!entryOf(fragOf(spyTk)); }, 60000);
      const spy = await (await fetch("/candles?ticker=" + encodeURIComponent(spyTk) + "&res=" + mT.res + "&eth=0")).json(), lastC = spy.candles[spy.candles.length - 1], t1 = lastC.tEnd || lastC.t + 1;   // through the END of the last candle: the panes draw through it (a window ending at its start left the last day's fills out of the run)
      const R = await (await fetch("/backtest?strategy=signal&W=21&t0=0&t1=" + t1 + "&res=" + mT.res + "&ticker=" + encodeURIComponent(spyTk) + "&spec=" + encodeURIComponent(spec) + "&col=" + encodeURIComponent(spec) + "&exec=open")).json();
      if (R.error) { throw new Error("the Strategy run: " + R.error); }
      const legs = R.bt.legs, names = R.names || {};
      const byTk = {}; for (const L_ of legs) { (byTk[L_.ticker] = byTk[L_.ticker] || []).push(L_); }
      const trade = (p0, p1, open) => (+p0).toFixed(6) + "|" + (open ? "open" : (+p1).toFixed(6));
      let compared = 0, same = 0, boxes = 0; const diffs = [];
      for (const tk of lins) {
        const e = entryOf(fragOf(tk)); if (!e) { continue; }
        const rec = INSTR[tk] && INSTR[tk].recipe ? unpack(INSTR[tk].recipe) : null, key = rec ? "\u2300" + rec.id : null;
        const chart = (e.rects[spec] || []).filter(x => x.a >= 0 && x.b >= x.a).map(x => trade(x.p0, x.p1, x.why === "open"));   // the trades by their fills' prices, in order (the pane's candles may be finer than the book's: a fill lands in the candle holding its moment)
        const legsOn = byTk[key] || [], book = legsOn.slice(Math.max(0, legsOn.length - chart.length)).map(x => trade(x.inPrice, x.outPrice, x.why === "open"));   // the pane draws the trades on its candles: the newest of the book's on this cluster (one entered before the pane's first candle is not among its boxes)
        compared++; boxes += chart.length;
        if (chart.length > legsOn.length) { diffs.push(tk + ": more boxes (" + chart.length + ") than the book's legs on it (" + legsOn.length + ")"); continue; }
        if (JSON.stringify(chart) === JSON.stringify(book)) { same++; } else if (diffs.length < 2) { const di = chart.findIndex((x, i) => x !== book[i]); diffs.push(tk + ": first difference at " + di + ": chart " + JSON.stringify(chart.slice(Math.max(0, di - 1), di + 2)) + " vs book " + JSON.stringify(book.slice(Math.max(0, di - 1), di + 2)) + " (" + chart.length + " / " + book.length + ") · the pane's reply: " + JSON.stringify({ n: e.n, meta: e.meta[spec] || null, rects: (e.rects[spec] || []).length, view: view.res }).slice(0, 400)); }
      }
      const es = entryOf(fragOf(spyTk)), spyOk = !!es && (es.rects[spec] || []).length === 0 && /is not one the strategy trades/.test(((es.meta[spec] || {}).notes || [""])[0] || "");
      if (!spyOk) { diffs.push("SPY's pane: " + (es ? JSON.stringify({ meta: es.meta[spec] || null, rects: (es.rects[spec] || []).length }).slice(0, 300) : "no reply with the chip among " + Object.keys(_indS.map).filter(k => k.includes(fragOf(spyTk))).map(k => k.slice(0, 120)).join(" | "))); }
      const traded = Object.keys(byTk), namesOk = traded.length > 0 && traded.every(k => /^\S+ cluster \u00b7 \d+ names \u00b7 since \d{4}-\d\d-\d\d$/.test(names[k] || ""));
      const panelOn = panelOpen; panelOpen = true; flush();
      $("sigPick").value = String(d.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const noStock = !!signalCfg() && signalCfg().tk === "";
      const ranS = await until(() => { paint(); const M2 = btModel.value; return M2.state === "ready" || M2.state === "failed"; }, 900000), M2 = btModel.value, testOk = ranS && M2.state === "ready" && noStock;
      const chartRun = () => testOk && M2.E._args ? _btChartS.at(...M2.E._args) : null;
      const chartIn = testOk && await until(() => { paint(); const C = chartRun(); return !!C && !C.loading; }, 900000), Cr = chartRun(), chartErr = Cr && Cr.err ? String(Cr.err) : (chartIn ? "" : "the chart's run never landed");
      const legsT = testOk ? M2.E.bt.legs : [], tradedT = lins.find(tk => { const r2 = unpack(INSTR[tk].recipe); return legsT.some(x => x.ticker === "\u2300" + r2.id); });
      const onChart = !chartErr && !!tradedT && runKeyOf(tradedT) === "\u2300" + unpack(INSTR[tradedT].recipe).id && (_btLegsBy.get(runKeyOf(tradedT)) || []).length === legsT.filter(x => x.ticker === runKeyOf(tradedT)).length;
      setStrategy("none"); panelOpen = panelOn; flush();
      const sleeve = "the suite's leader sleeve", post = (u, b2) => fetch(u, { method: "POST", body: JSON.stringify(b2) }).then(r2 => r2.json());
      const savedS = await post("/saved?do=save&name=" + encodeURIComponent(sleeve), { rule: rs, spec, key: "rule" });
      const savedM = await post("/mixes?do=save&name=" + encodeURIComponent(sleeve), { sleeves: [{ name: sleeve, allocation: 1 }], reset: "never", borrowing: 0 });
      const mixR = await fetch("/backtest?strategy=mix&name=" + encodeURIComponent(sleeve) + "&W=21&t0=0&t1=" + t1 + "&res=" + mT.res + "&benchmark=" + encodeURIComponent(held("SPY"))).then(r2 => r2.json());
      await post("/mixes?do=delete&name=" + encodeURIComponent(sleeve), {}); await post("/saved?do=delete&name=" + encodeURIComponent(sleeve), {});
      const mixOk = !savedS.error && !savedM.error && !mixR.error && !!mixR.bt && mixR.bt.legs.length > 0 && !!mixR.names && mixR.bt.legs.every(x => !!mixR.names[x.ticker]);
      const heldNames = R.instruments || [], someName = heldNames.find(r => String(r.t).startsWith("\u2300"));
      let opensCluster = false;
      if (someName) { const cq = await fetch("/candles?group=" + encodeURIComponent(someName.t) + "&recipe=" + b64url(JSON.stringify({ kind: "lineage", set: R.clustering.set, window: R.clustering.window, res: R.clustering.res, cadence: R.clustering.cadence, id: someName.t.slice(1), as_of: R.t1 })) + "&res=" + R.clustering.res + "&avg=rebal").then(x => x.json()); opensCluster = !cq.error && (cq.candles || []).length > 0; }
      ok = built && flowing && landed && compared >= want && same === compared && boxes >= 1 && spyOk && namesOk && testOk && onChart && mixOk && opensCluster;
      note = heldNames.length + " names held, one's recipe opens its candles " + opensCluster + " · its Signal test, no stock named " + testOk + ", on a circle's chart " + onChart + (chartErr ? " (" + chartErr + ")" : "") + " · a mix of it " + mixOk + " " + (mixR.error || savedS.error || savedM.error || (mixR.bt ? mixR.bt.legs.length + " trades" : "")) + " · ";
      note += (landed ? "" : "NOT LANDED: read as they came into view " + seen9 + (seenSaid ? " (" + seenSaid + ")" : "") + " · ") + "built in the editor " + built + " (" + (rs && rs.buy[0].while[0].src) + ") \u00b7 a candles ask 15 s into the book answered in " + candlesMs + " ms " + flowing + " \u00b7 " + lins.length + " panes, " + compared + " compared with the Strategy run's " + legs.length + " legs: " + same + " trade for trade, " + boxes + " boxes \u00b7 SPY's pane none and said " + spyOk + " \u00b7 every traded cluster named " + namesOk + " (" + (names[traded[0]] || "-") + ")" + (diffs.length ? " \u00b7 DIFFERS " + diffs.join(" ; ") : "");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally {
      activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush();
      stackMode = stackWas; setView(viewWas, true); $("cmCadOn").checked = onWas; $("cmCad").value = cadWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint();
    }
    log(ok, NAME, note);
  });

  await step("a lifelong cluster's rank by net flow: its place among the clustering's by the members' sum, the same number its chart draws", async () => {
    const NAME = "a lifelong cluster's rank by net flow: its place among the clustering's by the members' sum, the same number its chart draws";
    let ok = false, note = "";
    try {
      const W = await slotsLoad("1W", ethSrv(), null), b = W.ends[W.ends.length - 2], g = { kind: "lineage", set: "sp500", window: "all", res: "1D", cadence: "1W" };
      let L = null;
      for (let k = 0; k < 180; k++) { L = await (await fetch("/lineages?set=sp500&b=" + b + "&win=all&res=1D&cad=1W")).json(); if (!L.computing) { break; } await new Promise(r => setTimeout(r, 5000)); }
      const pick = (L.lineages || []).slice(0, 6), enc = o => encodeURIComponent(b64url(JSON.stringify(o)));
      const line = "sum:21(flow)", rk = "rank~l(" + line + ")";
      const got = [];
      for (const lin of pick) {
        const q = "group=" + encodeURIComponent("\u2300" + lin.id) + "&recipe=" + enc(Object.assign({}, g, { as_of: b, id: lin.id })) + "&res=1D&avg=rebal";
        const r = await (await fetch("/indicators?" + q + "&ind=" + encodeURIComponent(line) + "," + encodeURIComponent(rk))).json();
        if (r.error) { throw new Error(r.error); }
        const refused = ((r.meta || {})[rk] || {}).error;
        if (refused) { throw new Error(refused); }
        const V = (r.cols || {})[line] || [], R = (r.cols || {})[rk] || [];
        let j = V.length - 1; while (j >= 0 && (V[j] == null || R[j] == null)) { j--; }
        got.push({ id: lin.id, v: j >= 0 ? V[j] : null, rank: j >= 0 ? R[j] : null, at: j });
      }
      const known = got.filter(x => x.v != null), byV = known.slice().sort((x, y) => y.v - x.v), ordered = known.length >= 3 && byV.every((x, k) => k === 0 || x.rank > byV[k - 1].rank);
      ok = ordered;
      note = known.length + " lineages: the larger the members' net flow on its own chart, the better its place " + ordered + " · " + byV.slice(0, 4).map(x => x.rank + ":" + Math.round(x.v)).join(" ");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    log(ok, NAME, note);
  });
  await step("a lifelong cluster's place among its clustering's: rank~l by its distance above its SMA 50, 1 the largest, among those alive; a rule on its chart trading it while it is within the top 5, rebalanced when its members change", async () => {
    const NAME = "a lifelong cluster's place among its clustering's: rank~l by its distance above its SMA 50, 1 the largest, among those alive; a rule on its chart trading it while it is within the top 5, rebalanced when its members change";
    let ok = false, note = "";
    try {
      const b = _calT.post[dates.length - 1];
      const g = { kind: "lineage", set: "sp500", window: "all", res: "1D", cadence: "1W" };
      const enc = o => btoa(unescape(encodeURIComponent(canon(o)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      let L = null;
      for (let k = 0; k < 180; k++) { L = await (await fetch("/lineages?set=sp500&b=" + b + "&win=all&res=1D&cad=1W")).json(); if (!L.computing) { break; } await new Promise(r => setTimeout(r, 5000)); }   // the lineages alive at the clustering's last birth - the table is read into a cold server first (computing while it loads)
      const lin = (L.lineages || []).slice().sort((x, y) => (x.n || 0) - (y.n || 0)).find(x => (x.n || 0) >= 3) || (L.lineages || [])[0];
      if (!lin) { throw new Error("no lineage served: " + JSON.stringify(L).slice(0, 200)); }
      const rec = Object.assign({}, g, { as_of: b, id: lin.id }), q = "group=" + encodeURIComponent("\u2300" + lin.id) + "&recipe=" + enc(rec) + "&res=1D&avg=members";
      const rk = "rank~l(close~%~sma:50)";
      const r1 = await (await fetch("/indicators?" + q + "&ind=" + encodeURIComponent(rk))).json();
      const col = ((r1.cols || {})[rk] || []).filter(v => v != null), alive = (L.lineages || []).length;
      const placesOk = col.length > 100 && col.every(v => v >= 1 && v <= Math.max(alive, 1) * 4 && Math.round(v) === v) && col.some(v => v === 1 || v <= 5);
      const rule = { buy: [{ while: [{ src: rk, what: "top", obj: { num: 5 } }], exec: "next_open" }], sell: [{ while: [{ src: rk, what: "nottop", obj: { num: 5 } }], exec: "next_open" }] };
      const sp = "rule:" + b64url(JSON.stringify(rule));
      const r2 = await (await fetch("/indicators?" + q + "&ind=" + encodeURIComponent(sp))).json();
      const m2 = (r2.meta || {})[sp] || {}, R = (r2.rects || {})[sp] || [];
      const tradesOk = !m2.error && R.length >= 1 && m2.trades >= 1;
      ok = placesOk && tradesOk;
      note = "lineage " + lin.id + " (" + (lin.n || "?") + " names) of " + alive + " alive · its places served " + col.length + ", the last " + col.slice(-5).join(", ") + " (whole numbers from 1) " + placesOk
        + " · the rule within the top 5: " + (m2.error || (m2.trades + " trades, " + R.length + " boxes")) + " " + tradesOk;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    log(ok, NAME, note);
  });

  // grouping - every tile in one container whose header says what is computing, the tiles dimmed, until the boxes land
  await step("a grouping whose boxes are on their way: one waiting container saying what computes, every tile dimmed under it, the legend saying so; the sets' boxes when they land", async () => {
    let ok = false, note = "";
    const grpWas = $("mapGroup").value, dockWas = { ..._dockOpen }, fetch0 = window.fetch;
    let release = () => {}; const held = new Promise(r => { release = r; });
    const topOf = () => { const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean); const rootD = leaves.length ? leaves[0].ancestors().pop() : null; return rootD ? (rootD.children || []) : []; };
    try {
      _dockOpen.map = true; paint();
      for (const k of Object.keys(_superCache)) { delete _superCache[k]; }   // the sets asked afresh
      const countOf = () => Object.keys(_jobs).find(j => _jobs[j].pane === "map" && /^superclusters/.test(_jobs[j].label));
      const rigged = (u, o) => String(u).startsWith("/progress?") ? fetch0(u, o).then(r => r.json()).then(d => { const j = countOf(); if (j) { d.jobs = d.jobs || {}; d.jobs[j] = { done: 520, total: 521, said: "the last tree" }; } return new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } }); }) : fetch0(u, o);   // the server's count as /progress would bring it: read off the pane's own job
      window.fetch = (u, o) => String(u).startsWith("/superclusters?") ? held.then(() => fetch0(u, o)) : rigged(u, o);   // RIGGED: the sets' reply is held while this stands - the waiting frame is the only frame (the wait exists by construction)
      $("mapGroup").value = "super"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await mapFrameIs(() => mapStamp("group") === "super" && $("map").querySelectorAll("g.leaf").length > 50, 60000); paint();   // the grouping's own frame with tiles (the frame before it - the sector map - has tiles too)
      const top = topOf(), leaves = [...$("map").querySelectorAll("g.leaf")];
      const oneWaiting = top.length === 1 && !!(top[0].data && top[0].data.waiting && top[0].data.container) && /^superclusters: .*computing on the server/.test(top[0].data.name || "");
      const allUnder = leaves.length > 50 && leaves.every(g => { const d = d3.select(g).datum(); return d && d.parent === top[0]; });
      const dimmed = leaves.length > 0 && leaves.every(g => g.getAttribute("opacity") === tone("waiting-opacity"));
      const legendWaits = !!(_mapSuper && _mapSuper.landed === false) && /computing/.test($("legClu").textContent);   // the clustering statement in the legend row
      const counted = await until(() => { paint(); return $("status").textContent.includes("520/521") && /the last tree/.test($("status").textContent); }, 8000);   // THE WAIT SAYS WHERE IT STANDS: the status line reads the server's count and its words
      window.fetch = fetch0; release();             // the held reply goes on its way: the sets land
      const landed = await until(() => { paint(); return !!(_mapSuper && _mapSuper.landed && _mapSuper.sets > 0); }, 180000); paint();
      const top2 = topOf(), leaves2 = [...$("map").querySelectorAll("g.leaf")];
      const boxesLanded = landed && top2.length === _mapSuper.sets + (($("mapAlone").checked && _mapSuper.alone) ? 1 : 0) && top2.every(d => !(d.data && d.data.waiting)) && leaves2.every(g => g.getAttribute("opacity") == null);
      ok = oneWaiting && allUnder && dimmed && legendWaits && counted && boxesLanded && !countOf();
      note = "the status line counted=" + counted + " · first frame: one waiting container=" + oneWaiting + " (" + (top[0] && top[0].data ? String(top[0].data.name).slice(0, 60) : "-") + ") · every tile under it=" + allUnder + " (" + leaves.length + ") · dimmed at the token=" + dimmed + " · the legend says computing=" + legendWaits
        + " · landed=" + landed + ": " + (_mapSuper ? _mapSuper.sets : "?") + " sets as boxes, nothing waiting, tiles undimmed=" + boxesLanded;
    } catch (e) { note = "threw: " + (e && e.message); }
    finally { window.fetch = fetch0; release(); $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "a grouping whose boxes are on their way: one waiting container saying what computes, every tile dimmed under it, the legend saying so; the sets' boxes when they land", note);
  });

  // THE GROUP'S AVERAGE, BOUGHT AND HELD (2026-10-04): the switch shows beside a group average only; on "bought and held" the drawn line
  // is the basket's value - 100 x the mean of each member's close / its close on the line's first day - read here from the members'
  // own candles, and it is not the daily-rebalanced line
  await step("group average: the switch shows beside a group only, and bought and held draws the basket's value", async () => {
    let ok = false, note = "";
    const tkWas = selectedTicker, avgWas = $("groupAvg").value, dockWas = _dockOpen.chart, viewWas = { ...view };
    try {
      setView({ a: null, b: "live", res: "1D", period: "max" }, true);   // the whole history at 1-day candles: the line's past, its first day and its last
      _dockOpen.chart = true; selectedTicker = ID.AAPL; paint();
      await until(() => _shownBv && _shownBv.t === ID.AAPL, 20000); paint();
      const hiddenForStock = $("groupAvg").style.display === "none";
      const key = "⌀suite basket";
      chartGroupAvg("suite basket", rigRecipe(dates.length - 260, 1, 4), "suite");
      $("groupAvg").value = "hold"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); paint();
      await until(() => _shownBv && _shownBv.t === key && _shownBv.src && _shownBv.src._args && _shownBv.src._args[5] === "hold" && _shownBv.n > 100, 30000); paint();
      const shownForGroup = $("groupAvg").style.display !== "none", memOff = $("groupAvg").querySelector('option[value="members"]').disabled;   // a group chosen at a moment: its members never change - the middle choice is not offered
      const mem = await groupLanded(key), bv = _shownBv, bought = sgm(key).bought, born = sgm(key).born, kLast = (() => { let k = bv.n - 1; while (k > 0 && (!bv.candles[k] || bv.candles[k].forming)) { k--; } return k; })(), lastT = bv.candles[kLast].t, k0 = bv.candles.findIndex(c => c && c.t === bought);   // bought at the open of the candle beginning at the moment the server names; its past before it; checked at the last SETTLED candle (the candle under way is the feed's and moves between two reads)
      const own = {};
      for (const t of mem) { const d = await (await fetch("/candles?ticker=" + t + "&res=1D")).json(); own[t] = new Map(d.candles.map(c => [c.t, c])); }
      const birth = t => [...own[t].values()].find(c => c.tEnd === born);   // A CIRCLE IS BORN AT ITS CLOSE (2026-10-28): the member's candle ending at the moment the group was chosen - one unit of each, worth 100 there
      const want = 100 * mem.reduce((m, t) => m + own[t].get(lastT).c / birth(t).c, 0) / mem.length, got = bv.c[kLast];
      const want0 = 100 * mem.reduce((m, t) => m + own[t].get(bought).c / birth(t).c, 0) / mem.length;   // the first candle after the birth: the units' close-to-close move
      const rebal = await (await fetch("/candles?" + seriesQuery(key, "1D"))).json(), rLast = (rebal.candles.find(c => c.t === lastT) || rebal.candles[rebal.candles.length - 1]).c;
      ok = hiddenForStock && shownForGroup && memOff && mem.length === 4 && k0 > 0 && Math.abs(bv.c[k0] - want0) < 1e-9 * want0 && Math.abs(got - want) < 1e-9 * want && Math.abs(rLast - got) > 1e-6;
      note = "switch hidden on a stock=" + hiddenForStock + ", shown on the group=" + shownForGroup + ", 'when its members change' not offered=" + memOff + " · " + (mem || []).join(" ") + " bought " + nyLabel(bought) + " (" + k0 + " candles of its past before it): the drawn line ends " + nyLabel(lastT) + " at " + got.toFixed(4)
        + ", the members' own closes say " + want.toFixed(4) + " · the rebalanced line ends at " + rLast.toFixed(4);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("groupAvg").value = avgWas; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; view = viewWas; _applyView(); paint(); }
    log(ok, "group average: the switch shows beside a group only, and bought and held draws the basket's value", note);
  });

  await step("a group's line of whole candles is its members': sum 21 of money flow on a group's chart is its four members' own net flows added, IBS their mean, SMA 20 its own line's", async () => {
    const NAME = "a group's line of whole candles is its members': sum 21 of money flow on a group's chart is its four members' own net flows added, IBS their mean, SMA 20 its own line's";
    let ok = false, note = "";
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    try {
      setView({ a: null, b: "live", res: "1D", period: "max" }, true);
      _dockOpen.chart = true; paint();
      const key = "\u2300suite flow basket";
      chartGroupAvg("suite flow basket", rigRecipe(dates.length - 260, 1, 4), "suite"); paint();
      const mem = await groupLanded(key);
      const ask = async (q, spec) => { const r = await (await fetch("/indicators?" + q + "&ind=" + encodeURIComponent(spec))).json(); return { col: (r.cols || {})[spec] || [], meta: (r.meta || {})[spec] || {} }; };
      const gq = seriesQuery(key, "1D"), gc = await (await fetch("/candles?" + gq)).json();
      const G = { flow: await ask(gq, "sum:21(flow)"), ibs: await ask(gq, "ibs"), sma: await ask(gq, "sma:20") };
      const own = {};
      for (const t of mem) {
        const q = "ticker=" + encodeURIComponent(t) + "&res=1D&eth=0", cd = await (await fetch("/candles?" + q)).json();
        const f = await ask(q, "sum:21(flow)"), b = await ask(q, "ibs");
        own[t] = new Map(cd.candles.map((c, i) => [c.t, { flow: f.col[i], ibs: b.col[i] }]));
      }
      const settled = gc.candles.map((c, i) => [c, i]).filter(([c]) => !c.forming).slice(-5);
      let flowOk = settled.length === 5, ibsOk = settled.length === 5, worst = 0;
      for (const [c, i] of settled) {
        const fs = mem.map(t => (own[t].get(c.t) || {}).flow).filter(v => v != null), bs = mem.map(t => (own[t].get(c.t) || {}).ibs).filter(v => v != null);
        const wantF = fs.reduce((a, v) => a + v, 0), wantB = bs.reduce((a, v) => a + v, 0) / bs.length, gotF = G.flow.col[i], gotB = G.ibs.col[i];
        const dF = gotF == null ? Infinity : Math.abs(gotF - wantF) / Math.max(1, Math.abs(wantF)); worst = Math.max(worst, dF);
        flowOk = flowOk && fs.length === mem.length && dF < 1e-9;
        ibsOk = ibsOk && bs.length >= 2 && gotB != null && Math.abs(gotB - wantB) < 1e-9;
      }
      const lineCs = gc.candles.map(c => c.c), kL = settled.length ? settled[settled.length - 1][1] : -1, wantS = kL >= 19 ? lineCs.slice(kL - 19, kL + 1).reduce((a, v) => a + v, 0) / 20 : null;
      const smaOk = wantS != null && G.sma.col[kL] != null && Math.abs(G.sma.col[kL] - wantS) < 1e-9 * Math.abs(wantS);
      const metaOk = G.flow.meta.group === "sum" && G.ibs.meta.group === "mean" && !G.sma.meta.group;
      ok = mem.length === 4 && flowOk && ibsOk && smaOk && metaOk;
      note = (mem || []).join(" ") + " · net flow 21 the members' sum on the last five candles " + flowOk + " (worst relative difference " + worst.toExponential(1) + ", the last " + (kL >= 0 && G.flow.col[kL] != null ? G.flow.col[kL].toFixed(1) : null) + " $M)"
        + " · IBS their mean " + ibsOk + " · SMA 20 the line's own " + smaOk + " · the reply says how: " + JSON.stringify([G.flow.meta.group, G.ibs.meta.group, G.sma.meta.group || null]);
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { selectedTicker = tkWas; _dockOpen.chart = dockWas; view = viewWas; _applyView(); paint(); }
    log(ok, NAME, note);
  });

  // leader, so two cursors can open two different baskets both called ⌀AAPL. The page's stores were keyed by the name, so the second
  // basket drew the first one's SMA. The SMA the chart draws (the entry its own request reads) must be the open basket's, over its candles.
  await step("two group averages with one name: the second basket's chart draws its own SMA 20 - as long as its own candles and equal to the mean of its own last 20 closes - never the first basket's", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    const drawn = () => {                                            // the indicator entry the chart's own layer reads for the open series (indLayer's static request)
      const bv = _shownBv; if (!bv || !bv.src || !bv.src._args) { return null; }
      const A = bv.src._args;
      const e = _indS.map[_indS.key(A[0], A[1], A[2], A[3], A[4], A[5], "sma:20")];   // the SMA's own request (one per indicator, 2026-10-11)
      return e && !e.loading && e.cols && e.cols["sma:20"] ? { bv, sma: onSlots(e, bv).cols["sma:20"] } : null;   // the served array on the pane's slots, as the chart draws it (THE PANE DRAWS THE WINDOW'S SLOTS, 2026-10-29)
    };
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig same name";
      chartGroupAvg("rig same name", rigRecipe(dates.length - 900, 1, 5), "suite");
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "20"; $("indAdd").click();
      const k = 100, handOf = x => x.bv.c.slice(k - 19, k + 1).reduce((m, v) => m + v, 0) / 20, ownOf = x => Math.abs(x.sma[k] - handOf(x)) < 1e-9 * handOf(x);
      await until(() => { paint(); const x = drawn(); return x && x.bv.t === key && sgm(key).members && x.sma.length === x.bv.n && ownOf(x); }, 30000);
      const first = drawn(), nA = first.bv.n, memA = sgm(key).members.join(" ");
      chartGroupAvg("rig same name", rigRecipe(dates.length - 1300, 6, 8), "suite");   // the same name, other members, another close (its address is its recipe: the entries part by it)
      await until(() => { paint(); const x = drawn(); return x && x.bv.t === key && sgm(key).members && x.sma.length === x.bv.n && ownOf(x) && Math.abs(first.sma[k] - x.sma[k]) > 1e-6; }, 30000);
      const second = drawn(), bv = second.bv;
      const hand = handOf(second);
      const own = second.sma.length === bv.n && ownOf(second) && (sgm(key).members || []).join(" ") !== memA;
      const other = Math.abs(first.sma[k] - second.sma[k]) > 1e-6;   // the test can tell the two baskets apart
      ok = nA > 0 && own && other;
      note = "first basket (" + memA + "): " + nA + " candles · second (same name, " + (sgm(key).members || []).join(" ") + "): " + bv.n + " slots from " + (bv.entryCandles[bv.candleFrom(0)] || {}).date + ", its drawn SMA " + second.sma.length + " values, at its 100th day " + second.sma[k].toFixed(4) + " = the mean of its own 20 closes " + hand.toFixed(4) + ": " + own + " (the first basket's there: " + (first.sma[k] == null ? "none" : first.sma[k].toFixed(4)) + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "two group averages with one name: the second basket's chart draws its own SMA 20, never the first basket's", note);
  });

  // 14b — strategy slider drag must stay fluid: an input burst (what a drag is) may not run a
  // synchronous ~100ms render per tick — it coalesces to ONE deferred render (the shipped jank:
  // the bktStart thumb froze mid-drag because every mousemove ran a full backtest)
  await step("strategy slider: drag coalesces renders", async () => {
    $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
    await until(() => $("bktStart").min !== "0" || +$("bktStart").min > 0 || visible($("chart")), 10000);   // first strategy render (warm-up) must land before timing the burst — dockStrat is never disabled now, so wait on the warmup clamp instead
    const s = $("bktStart"), viewOf = nm => [...VIEWS].find(v => v.name === nm);
    flush();                                             // the warm-up's frame drawn: the count starts clean
    const asks0 = Object.keys(_btS.map).length, draws0 = viewOf("the strategy's controls").draws;
    for (let k = 1; k <= 12; k++) { s.value = +s.min + 40 + k * 10; s.dispatchEvent(new Event("input", { bubbles: true })); }   // the ticks alone: no frame between them
    const asks1 = Object.keys(_btS.map).length, draws1 = viewOf("the strategy's controls").draws;   // a tick writes the handle's field and nothing else: no run asked, nothing drawn in the event
    flush();                                             // THE FRAME: the window's run asked once (its last value), the panel drawn once
    const asks2 = Object.keys(_btS.map).length, draws2 = viewOf("the strategy's controls").draws;
    s.dispatchEvent(new Event("change", { bubbles: true })); flush();   // release
    const settled = $("bktStartDate").value === nyDate(bktSlots().starts[+s.value]);   // the handle's slot of the chart's size, named by its day
    $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    log(asks1 === asks0 && draws1 === draws0 && asks2 - asks0 <= 1 && draws2 - draws0 <= 1 && settled, "strategy slider: drag coalesces renders",
        `12-tick burst -> ${asks1 - asks0} runs asked and ${draws1 - draws0} draws in the events; the frame asked ${asks2 - asks1} and drew ${draws2 - draws1}` + (settled ? ", settled on release" : " — release didn't settle"));
  });

  await step("tile click: the bar size and the period stay", async () => {
    const keepTk = selectedTicker, keepSlider = $("slider").value; const keepView = { ...view };
    thumb("slider", dates.length - 1);
    const set = days(dates.length - 21, dates.length - 1, "1D");
    setView(set, true);
    const before = JSON.stringify(view);
    chartAtCursor(ID.AAPL);                                   // the map leaf's own handler call
    paint();
    const ok = $("stockInterval").value === set.res && JSON.stringify(view) === before && selectedTicker === ID.AAPL;
    log(ok, "tile click: the bar size and the period stay",
        ok ? "a 1-month window on daily bars: a stock click charts AAPL, 1D and the window kept" : `interval=${$("stockInterval").value} view=${JSON.stringify(view)} before=${before} tk=${selectedTicker}`);
    thumb("slider", keepSlider); selectedTicker = keepTk; view = { ...keepView }; _viewSig = ""; _applyView(); paint();
  });

  // 14b2 — THE PANEL'S STATE IS SINGLE-OWNER: changing the window must never blank the panel, and must never
  // read "no strategy" while a run is in flight. The shipped bug (2026-08-19, traced live): three overlapping
  // ifs wrote the same nodes, so the honest "computing on the server…" line was CLOBBERED by a dangling `else`
  // in the SAME render pass — a scrub showed "no strategy — pick one above" with the chart wiped, for seconds.
  // Asserts the invariant in BOTH outcomes (a fresh config still computing, or an instant cache hit), so it
  // cannot flake: the previous result stays on screen, and while it is stale it SAYS it is stale.
  await step("strategy panel: a window change keeps the result, marked stale", async () => {
    const wasSk = $("strategy").value, s = $("bktStart"), wasV = s.value, wasOpen = panelOpen, viewL = { ...view };
    setView({ res: "1D" }, true); paint();                        // the pane runs at the chart's candle size: net flow over the history fits the machine at 1-day candles
    if (!panelOpen) { click($("dockStrat")); paint(); }
    $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const settled = () => $("chart").childElementCount > 0 && !/backtesting /.test($("sideHead").textContent);
    const ok0 = await until(settled, 90000);                      // the first run of this config may be a real server compute
    const chart0 = $("chart").childElementCount, trades0 = $("tradesList").childElementCount;
    s.value = Math.max(+s.min, Math.min(+s.max - 200, +wasV + 60 + (Date.now() % 37)));   // an offset unlikely to be already cached -> exercises the in-flight path
    s.dispatchEvent(new Event("input", { bubbles: true })); flush(); s.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const head = $("sideHead").textContent, busy = ($("sideBusy") || {}).textContent || "", dim = $("side").classList.contains("recomputing");   // null-safe: a page without the marker node must FAIL on the lie, not on a TypeError
    const lied = /no strategy/.test(head), blanked = $("chart").childElementCount === 0;
    const marked = /recomputing/.test(busy) && /→/.test(busy);   // names the window being computed
    const inflight = dim || marked;
    const ok1 = await until(() => (($("sideBusy") || {}).textContent || "") === "" && !$("side").classList.contains("recomputing") && settled(), 90000);
    s.value = wasV; s.dispatchEvent(new Event("input", { bubbles: true })); flush(); s.dispatchEvent(new Event("change", { bubbles: true })); flush();
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
    if (!wasOpen && panelOpen) { click($("dockStrat")); }
    view = viewL; _applyView(); paint();
    const ok = ok0 && ok1 && !lied && !blanked && (inflight ? marked : busy === "");
    log(ok, "strategy panel: a window change keeps the result, marked stale",
        (ok0 ? "" : "first run never settled · ") + (lied ? 'said "no strategy" while computing · ' : "") + (blanked ? "chart was blanked · " : "")
        + (inflight ? `in flight: kept ${chart0} chart nodes + ${trades0} trades, marked "${busy.slice(0, 46)}…"` : "landed from cache (no stale window to mark)")
        + (ok1 ? " · marks cleared when it landed" : " · marks never cleared"));
  });

  // the PANEL's window: they may not bound the map's scrubber and may not move its cursor. Traced before the
  // fix: picking a strategy shrank the map's range to the strategy's warm-up, and moving the end handle dragged
  // the treemap's date from 2026-08-18 to 2025-06-06. The reverse direction was already law here ("the slider is
  // the MAP's cursor only" — the panel reads its own window end); this pins the mirror image, both ways.
  await step("each window owns its slider: strategy handles never move the map", async () => {
    const wasSk = $("strategy").value, sl = $("slider"), wasI = sl.value, wasOpen = panelOpen;
    const bs = $("bktStart"), be = $("bktEnd"), wasBs = bs.value, wasBe = be.value;
    if (!panelOpen) { click($("dockStrat")); paint(); }
    sl.value = Math.floor(dates.length * 0.55); sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    const ownRange = () => { const r2 = cursorRange("map"); return +sl.min === r2.lo && +sl.max === r2.hi; };   // THE MAP'S RANGE IS ITS OWN WINDOWS' (cursorRange, 2026-09-04) - never the strategy's window; before the range law it was the whole calendar
    const parked = sl.value, fullRange = ownRange();
    $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterPick = sl.value, rangeAfterPick = ownRange();
    bs.value = Math.min(+bs.max - 300, +bs.value + 300); bs.dispatchEvent(new Event("input", { bubbles: true })); flush(); bs.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterStart = sl.value;
    be.value = Math.max(+be.min + 50, +be.value - 700); be.dispatchEvent(new Event("input", { bubbles: true })); flush(); be.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterEnd = sl.value, rangeAfterEnd = ownRange();
    // the reverse direction, pinned in the same breath: moving the MAP must not move the panel's window
    const bsBefore = bs.value, beBefore = be.value;
    sl.value = Math.max(0, +sl.value - 40); sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    const panelHeld = bs.value === bsBefore && be.value === beBefore;
    bs.value = wasBs; bs.dispatchEvent(new Event("change", { bubbles: true })); flush();
    be.value = wasBe; be.dispatchEvent(new Event("change", { bubbles: true })); flush();
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
    sl.value = wasI; sl.dispatchEvent(new Event("input", { bubbles: true })); flush();
    if (!wasOpen && panelOpen) { click($("dockStrat")); }
    paint();
    const still = afterPick === parked && afterStart === parked && afterEnd === parked;
    const ranges = fullRange && rangeAfterPick && rangeAfterEnd;
    log(still && ranges && panelHeld, "each window owns its slider: strategy handles never move the map",
        (still ? `map stayed at ${dates[+parked]} through pick/start/end` : `map MOVED: ${dates[+parked]} -> pick ${dates[+afterPick]} / start ${dates[+afterStart]} / end ${dates[+afterEnd]}`)
        + (ranges ? " · full calendar reachable throughout" : " · the map's range was clamped to the strategy window")
        + (panelHeld ? " · moving the map left the panel's window alone" : " · MOVING THE MAP MOVED THE PANEL"));
  });

  // stands on several server requests (bars, every indicator chip, the profile, the own-moves lens) and only
  // the bars had a loading state, so a pending chip updated the chart silently seconds later. The wait here is
  // RIGGED — /candles replies are held 2.5s inside the page — because a wait that depends on how warm the
  // server's caches happen to be is not a test: the first run of this suite warmed them, and two "it doesn't
  // work" readings during development were measuring a warm path.
  await step("any wait shows a bar: the chart names what it is waiting on", async () => {
    const wasTk = selectedTicker, realFetch = window.fetch;
    const fresh = stocks.length ? stocks[stocks.length - 1].t : ID.SPY;   // a name nothing else in the suite charts: its candles are certain to be fetched
    let during = "", bar = false, cleared = false, asked = false, stuck = "";
    try {
      window.fetch = function (u) {                                       // hold the candle replies: the wait exists by construction. Armed BEFORE the first paint, so the fresh name's very first candle request is the held one — the rig must not depend on which bar size the previous check left behind (armed after the pick, it only bit when the period click changed the resolution)
        const pr = realFetch.apply(this, arguments);
        return (typeof u === "string" && u.indexOf("/candles") === 0) ? pr.then(r => new Promise(res => setTimeout(() => res(r), 2500))) : pr;
      };
      selectedTicker = fresh; _dockOpen.chart = true; paint();
      const btn = [...document.querySelectorAll("#stockPeriod button")].find(b => b.textContent.trim() === "2Y");
      if (btn) { btn.click(); }
      asked = await until(() => !!($("stockBusy") && $("stockBusy").querySelector(".pbar")), 4000);
      bar = !!($("stockBusy") && $("stockBusy").querySelector(".pbar"));
      during = $("stockBusy") ? $("stockBusy").textContent.trim() : "";
      cleared = await until(() => $("stockBusy").textContent.trim() === "", 60000);   // the held bars + whatever chips ride on them (the off-exchange chip is a real ~10s compute cold; a worker mid-reload reads the store for up to ~40s before answering) — a slow server must fail THIS line's reading, never masquerade as a bar that does not clear
      stuck = cleared ? "" : $("stockBusy").textContent.trim();                       // on failure the message NAMES the dependency it was still waiting on
    } finally {
      window.fetch = realFetch;
      selectedTicker = wasTk; paint();
    }
    log(asked && bar && /waiting/.test(during) && cleared, "any wait shows a bar: the chart names what it is waiting on",
        (bar ? `bar up during the rigged wait: "${during.slice(0, 46)}"` : "NO bar while the chart waited")
        + (cleared ? " · cleared when it landed" : ` · NEVER cleared — still "${stuck.slice(0, 70)}"`));
  });

  // and the price pane down 26px, so every wait began and ended with a jolt). Every busy host is a RESERVED
  // one-line slot and the bar is one line, so the content below sits at the same pixel idle, busy and after.
  await step("a wait does not move the UI: the bar fills a reserved line", async () => {
    const wasTk = selectedTicker, wasSide = $("sideBusy").textContent;
    selectedTicker = stocks.length ? stocks[0].t : ID.SPY; _dockOpen.chart = true; paint();
    const top = el => el ? Math.round(el.getBoundingClientRect().top) : null;
    const hrow = $("stockHead").querySelector(".hrow"), price = $("priceChart"), head = $("sideHead");
    const idle = [top(hrow), top(price), top(head)];
    setBar($("stockBusy"), { label: "waiting: bars", since: performance.now() });
    $("sideBusy").textContent = "recomputing — the numbers below are still the previous window";
    const busy = [top(hrow), top(price), top(head)];
    setBar($("stockBusy"), null); $("sideBusy").textContent = wasSide;
    const after = [top(hrow), top(price), top(head)];
    selectedTicker = wasTk; paint();
    const still = idle.join() === busy.join() && busy.join() === after.join();
    log(still, "a wait does not move the UI: the bar fills a reserved line",
        still ? `header row / price pane / strategy HUD at ${idle.join("/")}px idle, busy and after` : `MOVED: idle ${idle.join("/")} · busy ${busy.join("/")} · after ${after.join("/")}`);
  });

  // result is KEPT on screen (dimmed, and the reserved line names BOTH strategies) while the new one computes —
  // no blank-and-refill; and the panel's skeleton is fixed (the readout block reserves the tallest HUD, the knob
  // rows keep their space when a strategy ignores them), so the equity chart / drawdowns / trades sit at the
  // same pixel before, during and after the switch, whatever each strategy's readout looks like.
  await step("strategy switch: the panel keeps its result and its pixels", async () => {
    const wasSk = $("strategy").value, wasRight = dockActiveWith("strategy"), viewL = { ...view }, treeWas = JSON.parse(JSON.stringify(_dockTree)), openWas = { ..._dockOpen }, panelWas = panelOpen;
    setView({ res: "1D" }, true); paint();                        // the pane runs at the chart's candle size: net flow fits the machine at 1-day candles
    const S_ = (...p) => ({ t: "stack", active: 0, panels: p });  // THE NARROW PANE IS THE STEP'S OWN (2026-11-10, the nightly's one red: at the 18 % Strategy pane a Signal test's line wrapped, the head stood 142 against a reserve of 132, the chart 534 -> 544): the layout the whole suite leaves, set here
    _dockTree = { t: "row", sizes: [0.57, 0.18, 0.25], kids: [{ t: "col", sizes: [0.5, 0.5], kids: [S_("map"), S_("chart")] }, S_("strategy"), S_("rank", "events", "portfolio", "books")] };
    Object.assign(_dockOpen, { map: true, chart: true, rank: true }); panelOpen = true; _dockVer++; paint();
    _dockFocusPanel = "strategy"; paint();
    const top = id => $(id).getBoundingClientRect().top;
    const pos = () => [top("chart"), top("sideDD"), top("sideTrades")];
    const same = (p, q) => p.every((v, k) => Math.abs(v - q[k]) <= 1);             // within a pixel: the flex split of the two lists rounds a fraction either way (the jolt this pins was 40-100px)
    const fmt = p => p.map(v => Math.round(v)).join("/");
    const settled = () => $("chart").childElementCount > 0 && !$("side").classList.contains("recomputing") && !/backtesting /.test($("sideHead").textContent);
    const n0 = activeInds.length, sigWas = signalIndId, tkWas = selectedTicker;
    $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const ok0 = await until(settled, 90000);
    const p0 = pos(), nodes0 = $("chart").childElementCount, dock0 = dockShape(), sideW = Math.round($("side").getBoundingClientRect().width);
    const hs = () => ["sideHead", "sideBusy", "benchHead", "chartLegend", "ddHdr"].map(id => id + " " + ($(id) ? Math.round($(id).getBoundingClientRect().height) + ":" + ($(id).textContent || "").slice(0, 40) : "-")).join(" | "), hs0 = hs();
    const md = chipOf({ key: "macd", id: _indSeq++, color: pickIndColor() });                // the panel's other strategy: a Signal test of MACD against zero on the charted stock (the two the panel keeps, 2026-10-02)
    activeInds.push(md); signalIndId = md.id; if (!selectedTicker) { selectedTicker = ID.AAPL; }
    $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const busy = $("sideBusy").textContent, kept = $("chart").childElementCount === nodes0 && !/backtesting /.test($("sideHead").textContent);
    const inflight = $("side").classList.contains("recomputing");
    const named = /computing .*still .*Net-flow follow/.test(busy);                           // names what is computing AND whose numbers still show
    const p1 = pos();
    const ok1 = await until(settled, 90000);
    const p2 = pos(), dock2 = dockShape(), hs2 = hs();
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
    activeInds.splice(n0); signalIndId = sigWas; selectedTicker = tkWas;
    if (wasRight) { _dockFocusPanel = wasRight; }
    _dockTree = treeWas; Object.assign(_dockOpen, openWas); panelOpen = panelWas; _dockVer++;
    view = viewL; _applyView(); paint();
    const still = same(p0, p1) && same(p1, p2);
    log(ok0 && ok1 && still && (inflight ? (kept && named) : true), "strategy switch: the panel keeps its result and its pixels",
        `the pane ${sideW} px wide · ` + (still ? `chart/drawdowns/trades at ${fmt(p0)}px before, during and after` : `MOVED: ${fmt(p0)} -> ${fmt(p1)} -> ${fmt(p2)} · dock ${dock0} -> ${dock2} · heights before ${hs0} · after ${hs2}`)
        + (inflight ? (kept ? " · previous result kept" : " · previous result WIPED") + (named ? ` · named: "${busy.slice(0, 60)}…"` : ` · NOT named: "${busy.slice(0, 60)}"`) : " · (landed from cache: no in-flight state to read)"));
  });

  // closed opened the chart, the dock rebuilt by parking and re-homing every panel, and the ledger jumped to the
  // top). A dock rebuild must give every scrolled box its position back.
  await step("a dock rebuild keeps every panel's scroll", async () => {
    const back = await stage({ chart: ID.AAPL, panels: ["strategy", "events"] });   // the step's own stage (self-contained): Events placed already, so the toggle below is a rebuild with the strategy tab still in front
    try {
      const sc = $("sideTrades"), wasSk = $("strategy").value, wasList = _panelList, wasRight = dockActiveWith("strategy"), viewL = { ...view }; let before = 0, after = 0, rebuilt = false, rows = 0;
      setView(days(0, dates.length - 1, "1D"), true); paint();   // the whole history at one-day candles: a ledger long enough to scroll (its own, not an earlier step's window)                        // the pane runs at the chart's candle size: net flow fits the machine at 1-day candles
      if (!panelOpen) { click($("dockStrat")); }
      $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // a REAL served ledger on screen (tall enough to scroll, and durable across renders — a filler div would be wiped by the panel's own blank states)
      _panelList = "ledger"; _dockFocusPanel = "strategy"; paint();          // the strategy tab active in the right stack, so the ledger box is laid out
      await until(() => document.querySelectorAll("#tradesList .trow").length > 50, 30000);
      rows = document.querySelectorAll("#tradesList .trow").length;
      sc.scrollTop = 300; before = sc.scrollTop;
      const dockV = [...VIEWS].find(v => v.name === "the dock"), key0 = dockV.draws; _dockOpen.events = !_dockOpen.events; paint();   // any open-set change -> the dock drawn again
      rebuilt = dockV.draws !== key0; after = sc.scrollTop;
      _dockOpen.events = !_dockOpen.events; _panelList = wasList;
      $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
      if (wasRight) { _dockFocusPanel = wasRight; }                     // leave the right stack on the tab it was on (a later check reads the strategy panel's visibility)
      view = viewL; _applyView(); paint();
      log(rebuilt && before > 0 && after === before, "a dock rebuild keeps every panel's scroll",
          (rebuilt ? "dock rebuilt" : "dock did NOT rebuild (check inconclusive)") + ` · ${rows} ledger rows · scroll ${before} -> ${after}`);
    } finally { back(); }
  });


  // state, the strategy the PANEL's — the old handler nulled selectedTicker on every non-signal pick, so
  // the chart blanked to SPY. Window/period were already kept; now the NAME is too.
  await step("strategy pick: the charted stock stays charted", async () => {
    const wasTk = selectedTicker, wasSk = $("strategy").value;
    exitStack(); selectedTicker = stocks.length ? stocks[0].t : ID.SPY; _dockOpen.chart = true; paint();
    const pinned = selectedTicker;
    if (!panelOpen) { click($("dockStrat")); paint(); }
    $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const kept = selectedTicker === pinned;
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
    selectedTicker = wasTk; paint();
    log(kept, "strategy pick: the charted stock stays charted",
        kept ? `${pinned} stayed pinned through a strategy change` : `PIN CLEARED: ${pinned} -> ${selectedTicker}`);
  });

  // A WINDOW ASK IS FOR THE VIEW IT WAS ASKED FROM (2026-11-10, 'the session under way' red once: a 6M press's /window reply landed after
  // the step had set a past window, and moved the view back to live). Rigged: the press's reply held until after a later write of the view.
  await step("a window ask is for the view it was asked from: a later write of the view stops it, and its reply, held until after, moves nothing; a cancelled ask's reply never lands, its body read or not", async () => {
    const fetch0 = window.fetch, viewWas = { ...view };
    let ok = false, note = "", release = () => {};
    const held = new Promise(r => { release = r; });
    try {
      window.fetch = (u, o) => String(u).startsWith("/window?") ? held.then(() => fetch0(u, o)) : fetch0(u, o);   // RIGGED: the window's reply held
      const asked = askWindow({ end: "live", n: 6, res: "1M", whole: 1 }, { period: "6M" });                     // a press's ask
      const flying = !!taskLayer().tasks.window;
      setView(days(dates.length - 463, dates.length - 337)); paint();                                           // a later intent: a window in the past
      const written = view.a + "|" + view.b, stopped = !taskLayer().tasks.window;
      window.fetch = fetch0; release();
      const settled = await lands(asked, 15000); paint();
      const stays = view.a + "|" + view.b === written;
      let bodyGo = () => {};
      const body = new Promise(r => { bodyGo = r; });
      window.fetch = () => Promise.resolve({ status: 200, json: () => body });                                   // RIGGED: an ask whose body is read before its cancel
      const T = task("suite: a cancelled ask", "k", "/suite-cancelled", { heavy: false });   // quick: started at once, never queued behind heavy asks (a queued one never reads a body)
      window.fetch = fetch0;
      bodyGo({ landed: true }); taskCancel("suite: a cancelled ask");
      const got = await T.promise, neverLands = !!got && got.aborted === true;
      ok = flying && stopped && settled && stays && neverLands;
      note = "the press's ask in flight=" + flying + " · stopped by the later write=" + stopped + " · its held reply settled=" + settled + ", the view as written=" + stays + " (" + written + " -> " + view.a + "|" + view.b + ") · a cancelled ask whose body was read lands=" + !neverLands + " (" + JSON.stringify(got) + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { window.fetch = fetch0; release(); setView(viewWas, true); flush(); }
    log(ok, "a window ask is for the view it was asked from: a later write of the view stops it, and its reply, held until after, moves nothing; a cancelled ask's reply never lands, its body read or not", note);
  });

  // with NO end (it answers through the newest candle it has, the session under way included), draws that candle at the window's right
  // edge and SAYS the window is live; the candle belongs to no settled day (day-indexed overlays never borrow the last settled day's facts);
  // a window in the past asks with an end and never sees it. Rigged: the live ask's reply gets a candle of the session under way appended,
  // so the check is market-state-independent. THE CANDLE UNDER WAY IS BUILT FROM THE WORLD THE STEP RUNS ON: its slot is the first slot of
  // the drawn size's cut beginning at or after the world's moment (the life's end) and the newest candle drawn, laid by the server's own
  // cut; the page's edge stands inside it while the step runs (its slots laid again to it, as the edge's own move lays them), and the old
  // edge and slot list come back after. No real candle can begin there, so the candle under way never takes a real candle's slot or day.
  await step("the session under way: a live window asks with no end, draws it and says so; a window in the past never sees it", async () => {
    const wasTk = selectedTicker, realFetch = window.fetch, urls = [];
    const fresh = INSTR[ID.ADBE] ? ID.ADBE : ID.SPY;
    let L = null, rangeL = "", P2 = null, slot = null, from = null, realLast = null, sk = null, wasS = null;
    const wasEdge = _edge;
    const t0w = performance.now(), waits = [];                                   // WHAT IT WAITED ON (2026-11-10, red once in a family run, 22.5 s against 0.6): each wait's outcome and its second, the asks as the first ended
    const waited = (what, ok) => { const T = taskLayer(); waits.push(what + " " + ok + " @" + ((performance.now() - t0w) / 1000).toFixed(1) + "s (heavy " + T.heavy + ", queued " + T.queued.length + ", asks " + Object.keys(T.tasks).length + ")"); };
    const purge = () => { for (const k in _candleS.map) { const e = _candleS.map[k]; if (e && e._args && e._args[0] === fresh) { delete _candleS.map[k]; } } for (const k in _candleS.last) { if (k.indexOf(fresh + "|") === 0) { delete _candleS.last[k]; } } };   // its held stretch too (the store's last landed reply)
    try {
      purge();
      window.fetch = function (u) {
        if (typeof u === "string" && slot && u.indexOf("/edge") === 0) {                // while the step stands the page's edge, the edge loop hears it back
          return Promise.resolve({ ok: true, json: async () => ({ t: _edge, again: _edgeAgain }) });
        }
        if (typeof u === "string" && u.indexOf("/candles?") === 0 && u.indexOf("ticker=" + encodeURIComponent(fresh)) > 0) {
          urls.push(u);
          if (slot && u.indexOf("t1=") < 0) {
            return realFetch.apply(this, arguments).then(r => r.json()).then(d => {
              if (d && d.candles && d.candles.length) { realLast = d.candles[d.candles.length - 1]; const c0 = realLast.c; d.candles.push({ t: slot[0], tEnd: slot[1], key: slot[0], date: "2099-01-02", dateStart: "2099-01-02", di: null, diStart: null, o: c0, h: c0 * 1.02, l: c0 * 0.99, c: c0 * 1.01, v: 1.5, vw: c0, n: 1, label: "2099-01-02", forming: true }); }
              return { json: async () => d };
            });
          }
        }
        return realFetch.apply(this, arguments);
      };
      exitStack(); selectedTicker = fresh; _dockOpen.chart = true; 
      click(periodBtn("6M")); paint(); waited("the 6M window", await until(() => lenIs("6M"), 15000));
      waited("its newest candle", await until(() => { const W = drawn(); return !!W && !W.pending && W.bv.n > 10 && W.bv.lastCandle() >= 0; }, 20000));
      const W0 = drawn(), S0 = W0.bv.S;
      from = Math.max(_life[1], W0.bv.ends[W0.bv.lastCandle()]);                      // the world's moment, or past it the newest candle drawn
      const ses = (_sched || []).find(s => s.post > from);                             // the calendar's next session past it
      if (ses) {
        const all = new Float64Array(await realFetch("/slots?res=" + encodeURIComponent(S0.res) + "&a=" + from + "&b=" + ses.post + "&eth=" + (S0.eth || "0")).then(r => r.arrayBuffer()));
        if (all.length) { slot = [all[0], all[all.length / 2]]; }                       // the first slot the cut lays from there: [start, end)
      }
      if (slot) {
        sk = slotKey(S0.res, S0.eth); wasS = _slots[sk];
        _edge = slot[0] + 1;                                                           // the page's edge inside that slot: the size's slots laid again to it
        slotsRelay(S0.res, S0.eth);
        waited("its slot laid", await until(() => { const S = _slots[sk]; return !!S && S !== wasS && S.starts[S.n - 1] === slot[0]; }, 15000));
        purge(); paint();                                                              // asked again: the live reply carries the candle under way in its own slot
        waited("its live candle", await until(() => { const W = drawn(); return !!W && W.bv.n > 10 && !!(W.bv.candles[W.bv.n - 1] || {}).forming; }, 20000));
        L = drawn(); rangeL = $("stockRange").textContent;
      }
      setView(days(dates.length - 463, dates.length - 337)); paint();                // a window in the past, its stretch ending long before today
      waited("the past window", await until(() => { const W = drawn(); return !!W && !W.pending && !!W.bv.src && W.bv.src._args[3] != null; }, 20000));
      P2 = drawn();
    } finally {
      window.fetch = realFetch;
      if (wasS) { _slots[sk] = wasS; }
      _edge = wasEdge;
      purge();
      selectedTicker = wasTk; setView(days(dates.length - 126, dates.length - 1, "1D"), true);
    }
    const liveAsk = urls.some(u => u.indexOf("t1=") < 0);
    const shown = !!L && L.b === L.bv.n - 1 && !!(L.bv.candles[L.bv.n - 1] || {}).forming;
    const lastSettled = L ? (() => { for (let k = L.bv.n - 2; k >= 0; k--) { if (L.bv.candles[k] && L.bv.candles[k].date <= dates[dates.length - 1]) { return k; } } return -1; })() : -1;   // the newest candle of a settled day (the day under way may hold several candles already)
    const own = !!L && !!slot && L.bv.starts[L.bv.n - 1] === slot[0] && (L.bv.candles[L.bv.n - 1] || {}).date === "2099-01-02" && L.bv.misplaced === 0
      && !!realLast && L.bv.candles.some(c => c && c.t === realLast.t && c.date !== "2099-01-02");   // the candle under way in its own slot, the newest real candle in its own, no candle filed in a slot it did not begin in
    const dayBlind = own && slot[0] >= _life[1] && L.bv.dateIndexOf(L.bv.n - 1) === null && lastSettled >= 0 && L.bv.dateIndexOf(lastSettled) != null;   // the candle under way belongs to no kept day - never the last settled day by a clamp
    const said = !!(_dsSeen && _dsSeen.feed_behind) && rangeL.indexOf("last candle under way (the feed runs " + _dsSeen.feed_behind + " behind)") >= 0;   // the header's note on a candle under way (its end ahead of the clock), in the server's words for the feed's delay
    const pastBlind = !!P2 && !P2.bv.candles.slice(Math.max(0, P2.a), P2.b + 1).some(c => c && c.forming) && !P2.bv.candles.some(c => c && c.forming);
    log(liveAsk && shown && dayBlind && said && pastBlind, "the session under way: a live window asks with no end, draws it and says so; a window in the past never sees it",
        (liveAsk ? "asked with no end" : "EVERY ASK BOUNDED: " + (urls[0] || "no request seen").slice(0, 90))
        + (shown ? " · drawn at the right edge" : " · NOT DRAWN at the live edge")
        + (dayBlind ? " · it stands in its own slot, past the world's moment, and belongs to no settled day" : " · " + (!slot ? "NO SLOT LAID PAST THE WORLD'S MOMENT (from " + (from && nyLabel(from)) + ")" : !own ? "NOT IN ITS OWN SLOT" : "IT CARRIES A SETTLED DAY'S INDEX")
          + " (slot " + (slot ? nyLabel(slot[0]) + " - " + nyLabel(slot[1]) : "-") + ", life end " + nyLabel(_life[1]) + ", n-1 starts " + (L ? nyLabel(L.bv.starts[L.bv.n - 1]) : "-") + " di " + (L && L.bv.dateIndexOf(L.bv.n - 1)) + ", misplaced " + (L && L.bv.misplaced)
          + ", the newest real candle " + (realLast ? nyLabel(realLast.t) : "-") + ", lastSettled " + lastSettled + " di " + (L && lastSettled >= 0 ? L.bv.dateIndexOf(lastSettled) : "-") + ", last three " + (L ? L.bv.candles.slice(-3).map(c => c ? c.date + "/" + c.di + (c.forming ? "F" : "") : "none").join(" ") : "-") + ")")
        + (said ? " · the range says the last candle is under way" : " · the range is SILENT: \"" + rangeL.slice(-60) + "\"")
        + (liveAsk && shown && dayBlind && said && pastBlind ? "" : " · waits: " + waits.join(" ; ") + (P2 ? " · the past window drawn: pending " + P2.pending + ", its candles' stretch t1 " + (P2.bv.src && P2.bv.src._args ? P2.bv.src._args[3] : "-") + ", " + P2.bv.candles.filter(c => c && c.forming).length + " forming of " + P2.bv.candles.length + ", the last " + (P2.bv.candles.length ? nyLabel(P2.bv.candles[P2.bv.candles.length - 1].t) : "-") : " · no past window drawn"))
        + (pastBlind ? " · a window in the past never sees it" : " · A WINDOW IN THE PAST SHOWED IT"));
  });

  // 15 — earnLine doctrine: every absence EXPLAINED (rigged records with known-by-construction output).
  // These are the exact failure modes that shipped as real incidents: a naked marker reading as
  // "earnings missing" (NOW), a silent P/E gap on a loss-maker (BE), a split-mixed TTM (NOW/BKNG).
  await step("earnLine explains every absence", async () => {
    const gap = earnLine({ eps: null, ni: 401e6, gap: "no commensurable filed EPS — filings straddle a split", pe: null, ttm: null, mix: false }, 0.031);
    const loss = earnLine({ eps: -0.5, ni: -2e8, pe: null, ttm: -1.2, mix: false }, null);
    const mix = earnLine({ eps: 0.38, ni: 4e8, pe: null, ttm: null, mix: true }, null);
    const guid = earnLine({ eps: 1.86, ni: 5e8, pe: 20, ttm: 4, mix: false, fq: "Q2 FY2025", guid: { action: "raise", guidance_year: "2025", fcf: "$3.0-$3.5 billion", prior_fcf: "$2.0-$2.5 billion", revenue: "$36-$37 billion" } }, null);
    const none = earnLine({ eps: 2.0, ni: 1e9, pe: 20, ttm: 4, mix: false, guid: { none: true } }, null);
    const ok = gap.includes("EPS — (no commensurable") && gap.includes("net income $401M") && gap.includes("reaction +3.1%")
      && loss.includes("P/E — (loss-making") && mix.includes("P/E — (quarters on mixed share bases")
      && guid.includes("Q2 FY2025") && guid.includes("guidance FY2025 raise — FCF $3.0-$3.5 billion (was $2.0-$2.5 billion)")
      && none.includes("guidance — none stated");
    log(ok, "earnLine: gap/loss/mix/guidance/none all explained", ok ? "5 rigged records exact" : ("gap=" + gap.slice(0, 60) + " | loss=" + loss.slice(0, 40) + " | mix=" + mix.slice(0, 40) + " | guid=" + guid.slice(0, 80) + " | none=" + none.slice(0, 40)));
  });

  // 15i3 — ÷ lenses are CLOSES-ONLY series (o/h/l null by design: a residual has no honest intrabar extremes).
  // Every overlay that reads intrabar range must therefore cope, or it derefs null and takes the entire draw
  // down with it (this shipped in ea2be8e: coil + ANY ÷ lens threw and left the chart blank; the suite was
  // structurally blind to it because the baseline forces ownMode=raw for the whole run). So: turn every
  // range-reading overlay ON at once, then walk EVERY ÷ option through the REAL select and demand, for each,
  // that its served entry lands (candles or a stated `none`), the chart draws (no throw, no abort), and the
  // header badge names the lens. (No client lookahead probe any more: the lenses are computed on the server —
  // their causality is pinned there, `python viz/comove.py`.)
  await step("÷ lenses survive every overlay", async () => {
    const boxes = ["showConsol", "showCoil", "showSetup", "showAbsorb", "showWallSig", "showWallSig2", "showShelves", "showTrend"];
    const wasBox = {}, wasOwn = $("ownMode").value, wasSel = selectedTicker, wasChart = _dockOpen.chart;
    if (!(wasSel && INSTR[wasSel] && !INSTR[wasSel].synth)) {              // a lens needs a subject; pick a full-history member so no lens is starved of bars
      const cand = stocks.find(x => x.first === _life[0]);
      if (cand) { selectedTicker = cand.t; }
    }
    _dockOpen.chart = true; flush();
    for (const id of boxes) { if ($(id)) { wasBox[id] = $(id).checked; if (!$(id).checked) { click($(id)); } } }   // REAL clicks: these are the user's checkboxes
    const errs2 = [];
    const onE = e => errs2.push(String(e.message || e.error).slice(0, 70));
    window.addEventListener("error", onE);
    const viewL = { ...view }; setView({ res: "1D", a: null, b: "live" }, true); paint();   // the series' whole history: a lens may end before a recent window (no co-mover since), and a window past its end rightly says so
    const bad = [], opts = [...$("ownMode").options].map(o => o.value).filter(v => v !== "raw"), tkL = selectedTicker, resL = $("stockInterval").value;
    let served = 0;
    for (const v of opts) {
      $("ownMode").value = v; $("ownMode").dispatchEvent(new Event("change", { bubbles: true })); flush();
      let threw = null;
      try { flush(); } catch (e) { threw = String(e.message || e).slice(0, 44); }
      if (threw) { bad.push(v + " THREW: " + threw); continue; }
      const kOf = () => Object.keys(_candleS.map).find(k2 => { const e2 = _candleS.map[k2]; return !!(e2 && e2._args && e2._args[0] === tkL && e2._args[1] === resL && e2._args[5] === v); });   // the lens's entry, by what it was asked
      await until(() => { const e2 = _candleS.map[kOf()]; return e2 && !e2.loading; }, 60000);
      const e = _candleS.map[kOf()];
      if (!e) { bad.push(v + " never asked the server"); continue; }
      if (e.err) { bad.push(v + " server error: " + e.err); continue; }
      try { flush(); } catch (e2) { threw = String(e2.message || e2).slice(0, 44); }
      if (threw) { bad.push(v + " THREW on the landed series: " + threw); continue; }
      const lch = [..._charts.values()].find(c => c.lead);
      if (!lch || lch.view.err || !lch.view.draws) { bad.push(v + " no draw" + (lch && lch.view.err ? ": " + String(lch.view.err.message || lch.view.err).slice(0, 44) : "")); continue; }   // the lead chart's view drew, and its last draw did not throw
      const badge = $("stockTk").textContent;
      if (!badge.includes("÷ " + ownLabel(v).split(" ")[0])) { bad.push(v + " badge missing (" + badge.slice(-40) + ")"); continue; }
      if (e.own && e.own.none) { if (!badge.includes("undefined")) { bad.push(v + " undefined but the badge does not say so"); } continue; }
      await until(() => { paint(); return !!(_shownBv && _shownBv.src === e); }, 15000);   // the landed series is drawn at the frame after it lands
      if (!(e.candles && e.candles.length && _shownBv && _shownBv.src === e)) { bad.push(v + " served " + (e.candles || []).length + " bars but the pane draws another entry"); continue; }
      served++;
    }
    window.removeEventListener("error", onE);
    for (const id of boxes) { if ($(id) && $(id).checked !== wasBox[id]) { click($(id)); } }
    $("ownMode").value = wasOwn; $("ownMode").dispatchEvent(new Event("change", { bubbles: true })); flush();
    selectedTicker = wasSel; _dockOpen.chart = wasChart; view = viewL; _applyView(); paint();
    const ok = !bad.length && !errs2.length && served >= 2;   // the two served lenses (SPY, pairwise): the PIT cluster lens retired with the old method (2026-09-04); the tree's ÷circle lens is the next job
    log(ok, "÷ lenses: every overlay draws on every served lens",
        ok ? opts.length + " lenses × " + boxes.length + " overlays clean · " + served + " served series drawn as lines, badges named" + (served < opts.length ? " (" + (opts.length - served) + " undefined for " + tkL + ", said so)" : "")
           : (bad.join(" · ") || "uncaught: " + errs2[0]).slice(0, 96));
  });

  // 15i3 — ego treemap: the two properties it shipped without. (a) NO-FOCUS must not throw: an ego
  // hierarchy with no territories leaves the ROOT as its own leaf, the leaf renderer dereferenced
  // root.data.row, and the whole app render died EVERY FRAME — with mapGroup persisted, reloading in
  // ego mode with nothing charted bricked the app. (b) READING ORDER is by evidence, not area: the
  // sort ranked territories by size, so whichever band carried more market cap led — AMAT's 13 loose
  // co-movers ($9.1T of megacaps) beat its 35 tight ones ($6.9T) and the WEAKEST band read as the headline.
  await step("ego treemap: survives no focus, reads strongest-first", async () => {
    const wasGroup = $("mapGroup").value, wasSel = selectedTicker, dockWas = { ..._dockOpen };
    let threw = null, tiles0 = null;
    _dockOpen.map = true; paint();                   // THE PANE IT READS, SHOWN (2026-11-10): a treemap with no room draws no frame - its last one stays, stamp and tiles (a focused ego crowd, 70 tiles, met a wait on the grouping alone)
    $("mapGroup").value = "ego"; $("mapGroup").dispatchEvent(new Event("input", { bubbles: true })); flush();
    try { selectedTicker = null; paint(); await mapFrameIs(() => mapStamp("group") === "ego" && mapStamp("focus") === ""); tiles0 = document.querySelectorAll("#map .leaf").length; }
    catch (e) { threw = e.message; }
    const noFocusOk = threw === null && tiles0 === 0;
    let orderOk = false, note = "no ego crowd to order";
    const cand = INSTR[ID.AMAT];                     // AMAT by its permanent id (2026-10-18: INSTR.AMAT was gone since tickers became ids, and the fallback - the first stock listed - read Agilent's crowd, whose bands moved with the data)   // a name with a rich crowd (AMAT: ~13 loose + ~35 tight co-movers); the crowd itself is SERVER-computed (egoGet) — awaited below, never re-derived here
    if (cand) {
      selectedTicker = cand.t; paint();
      await mapFrameIs(() => mapStamp("focus") === cand.t && [...document.querySelectorAll("#map .leaf")].some(el => { const dd = d3.select(el).datum(); return !!(dd && dd.data && dd.data.row && dd.data.row.ego); }), 30000);   // the crowd is server-computed (egoGet) — wait for THIS focus's crowd itself (2026-10-18: "more than 3 tiles" was met by the frame before it, and on the gate's cold server the step read before the crowd landed)
      // NOT a left-to-right x sweep: a treemap WRAPS tiles into columns, so a 0.59 can sit directly
      // above a 0.70 at the same x. What the sort actually guarantees, and all that is honest to
      // assert: bands run strongest-first, and within a band the PLACEMENT SEQUENCE descends by
      // correlation. Both must hold under either size metric (under market cap the weak band wins on area).
      const read = () => {
        const bands = [];
        for (const el of document.querySelectorAll("#map .leaf")) {
          const d = d3.select(el).datum(), r = d && d.data && d.data.row;
          if (!r || !r.ego || !d.parent) { continue; }
          let b = bands.find(z => z.name === d.parent.data.name);
          if (!b) { b = { name: d.parent.data.name, x: Infinity, seq: [] }; bands.push(b); }
          b.x = Math.min(b.x, d.x0); b.seq.push({ c: r.ego.c, i: d.parent.children.indexOf(d) });
        }
        for (const b of bands) { b.seq.sort((p, q) => p.i - q.i); }
        return bands.sort((p, q) => p.x - q.x);
      };
      const ok = bs => {
        if (bs.length < 2) { return false; }
        const strong = bs.findIndex(b => /0\.50/.test(b.name)), weak = bs.findIndex(b => /0\.38/.test(b.name));
        if (strong < 0 || weak < 0 || strong > weak) { return false; }            // the tight band must sit LEFT of the loose one
        for (const b of bs) { for (let i = 1; i < b.seq.length; i++) { if (b.seq[i].c > b.seq[i-1].c + 1e-9) { return false; } } }   // placement descends within each band
        return true;
      };
      const byCap = read(), capOk = ok(byCap);
      const wasSize = $("sizeMetric").value;
      $("sizeMetric").value = "cmw"; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); paint();
      await mapFrameIs(() => mapStamp("size") === "cmw" && mapStamp("focus") === cand.t);   // cmw is a server size metric — wait for the cmw-sized frame before measuring areas, or byWeight reads the stale mcap layout
      const byWeight = read(), wtOk = ok(byWeight);
      $("sizeMetric").value = wasSize; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); paint();
      orderOk = capOk && wtOk;
      note = cand.t + ": bands L→R " + byCap.map(b => b.name.replace(/[^0-9.]/g, "") || "focus").join(" ") + " · mcap=" + capOk + " weight=" + wtOk;
    }
    selectedTicker = wasSel;
    $("mapGroup").value = wasGroup; $("mapGroup").dispatchEvent(new Event("input", { bubbles: true })); Object.assign(_dockOpen, dockWas); paint();
    log(noFocusOk && orderOk, "ego treemap: survives no focus, reads strongest-first",
        (threw ? "THREW with no focus: " + threw : "no-focus renders " + tiles0 + " tiles") + " · " + note);
  });

  // 15f — Co-move: open via the REAL dock button; the pane must front, compute, and start drawing.
  // Bounded and tolerant of slow machines: settling with nodes on screen already proves the pipeline
  // (compute -> cluster -> layout -> draw); full settle is not awaited.
  await step("clustering pane: the S&P 500 universe lands and draws under the one method", async () => {
    const was = _dockOpen.comove, wasU = $("cmUniverse").value;
    if (!was) { click($("dockComove")); paint(); }
    $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    let ok = false;                                // PASSIVE poll: the tree computes on the server; each land repaints and re-enters the gate
    const t0c = spent();
    while (spent() - t0c < 400000) {
      flush();
      if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w5|sp500|") === 0 && _cmw.lay && paneVis.value && $("comovemap").querySelectorAll("circle.wnode").length > 0) { ok = true; break; }
      await new Promise(r => setTimeout(r, 400));
    }
    let structOk = false, note = "no frame";
    if (ok) {
      const root = _cmw.tree.root, n = _cmwCnt(root);
      const kids = root.children || [];
      const lvl1 = kids.length === 1 ? (kids[0].children || []) : kids;   // one mass -> its residual children; a split root -> its masses
      let medOk = 0;
      for (const c2 of lvl1) { if (c2.medoid && _cmwMembers(c2).indexOf(c2.medoid) >= 0) { medOk += 1; } }   // the medoid law at every node: the name IS a member (the server picks the most central by correlation)
      structOk = n >= 400 && n <= 520 && lvl1.length >= 2 && medOk === lvl1.length && paneVis.value.accounted === n;   // >= 2: a root with one mass and no residual children is the degenerate tree worth catching; how MANY masses is the data's (the COVID year 2020-03 -> 2021-03 gives [483, 6], the live edge 13)
      note = n + " S&P atoms measured · " + _cmw.wlbl + " · root " + (kids.length === 1 ? "one mass -> " + lvl1.length + " residual clusters" : kids.length + " raw masses") + " · medoid in members " + medOk + "/" + lvl1.length + " · camera partition " + paneVis.value.accounted + "=" + n + " · " + Math.round((spent() - t0c) / 1000) + "s";
    }
    $("cmUniverse").value = wasU; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    if (!was) { click($("dockComove")); paint(); }  // restore the user's layout
    log(ok && structOk, "clustering pane: the S&P 500 universe lands and draws under the one method", note);
  });

  // the co-move pane should naturally control the level of detail"). Asserts: the camera's cut PARTITIONS
  // the measured atoms at two zoom levels (closed masses account their whole counts; open masses account
  // through their children - the tiling law at world grain); deeper zoom opens MORE rings; the S&P-only
  // controls hide (cut/name/colour-metric) while the colour window stays; scene ownership holds both
  // directions; and switching back restores the S&P strategy untouched.
  await step("clustering pane: world strategy — camera cut partitions, conjured controls", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, zWas = { ..._cmwZ }, mWas = $("cmNode").value, lWas = $("cmLayout").value;
    if (!was) { click($("dockComove")); paint(); }
    $("cmNode").value = "zoom";                    // the ring-growth law below assumes "one node until zoomed"; a saved view may carry another cluster-node mode (first run after the checkbox shipped: rings 0→0 under a persisted probe state)
    $("cmLayout").value = "nested";                // and the "positions identical across modes" law is a FIXED-GEOMETRY law (nested, radial): the tidy left->right tree re-lays as masses open BY DESIGN - a saved view carrying it read 111/111 moved (2026-09-03)
    $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0;
    let ok = false;                                // PASSIVE poll (15f lesson): the world tree computes on the server; each land repaints and re-enters the gate
    const t0w = spent();
    while (spent() - t0w < 180000) {
      flush();
      if (_cmw.uni === "world" && _cmvShown && String(_cmvShown.sig).indexOf("w5|world|nested|") === 0 && _cmw.lay && _cmw.lay.kind === "nested" && window.__worldVis && window.__worldVis.k === 1 && $("comovemap").querySelectorAll("circle.wnode").length > 0) { ok = true; break; }   // the NESTED frame it declared, painted - the saved view's tidy frame satisfied the looser check and read as "rings 1→1" (2026-09-03)   // the WORLD universe's frame has painted (one renderer: the previous universe's frame satisfies every other test of "a frame" - 2026-09-03, read 500 S&P atoms as the world)
      await new Promise(r => setTimeout(r, 400));
    }
    let notes = [];
    let lawOk = false, cjOk = false, gateOk = false, backOk = false;
    if (ok) {
      const v1 = { ...window.__worldVis };
      _cmvScrubPend = true; _cmwZ.k = 8; paint();   // the WHEEL's path (a scrub-flagged coalesced paint): a direct draw inside the 420ms strategy-switch tween is suppressed by the same-frame guard, exactly as the app intends - the test must zoom the way a hand does
      await until(() => paneFrameReady() && window.__worldVis && window.__worldVis.k === 8, 60000); flush();   // a jump of several levels reveals nodes whose colours are still in flight: the gate holds every paint until they land (2026-09-08), so the frame is read once it IS the frame
      const v8 = { ...window.__worldVis };
      lawOk = v1.accounted === v1.root && v8.accounted === v8.root && v8.k === 8 && v8.rings > v1.rings;
      notes.push("partition " + v1.accounted + "=" + v8.accounted + "=" + v1.root + " atoms @ k=1,8 · rings " + v1.rings + "→" + v8.rings + " · edges " + v8.edges);
      // CARRY, SERVER-SIDE: step the pane one week back; the next tree must arrive with a lineage against the shown window and most masses must continue
      const cur = +$("cmSlider").value, want = Math.max(0, cur - 5), b0 = comoveWindow("pane").b;
      $("cmSlider").value = want; $("cmSlider").dispatchEvent(new Event("input")); flush();
      const b1 = comoveWindow("pane").b;         // the stepped-back window's end (a slot's end, five notches back)
      const t2 = spent();
      while (spent() - t2 < 400000) { flush(); if (paneShown.value && paneShown.value.frameAt === slotLabel("pane", want) && _cmw.tree && _cmw.tree.prevB === b0) break; await new Promise(r => setTimeout(r, 400)); }
      const v3 = { ...window.__worldVis };
      const linOk = v3.prevB === b0 && v3.continued >= 3;
      lawOk = lawOk && linOk;
      notes.push("carry: " + v3.continued + " nodes continue the shown window (server lineage " + v3.prevB + " vs the shown window's end " + b0 + (b0 === _edge ? ", the live edge" : "") + ", wb " + cur + ")" + (linOk ? "" : " WRONG"));   // the moments named: a WRONG without them is undiagnosable
      $("cmSlider").value = cur; $("cmSlider").dispatchEvent(new Event("input")); flush();
      {
        const t3 = spent();
        while (spent() - t3 < 400000) { flush(); if (paneShown.value && paneShown.value.frameAt === slotLabel("pane", cur) && window.__worldVis && window.__worldVis.prevB === b1) break; await new Promise(r => setTimeout(r, 400)); }
        await new Promise(r => setTimeout(r, 500));   // let the step's 380ms tween settle: positions read mid-flight would be a false "moved"
        const settle = () => { d3.select($("comovemap")).selectAll("*").interrupt("cmtw"); _cmvTweenLive = 0; flush(); drawWorld(paneModel.value); };   // the frame's FINAL positions: a background tab advances d3 transitions at Chrome's throttled pace, so a fixed sleep reads a tween mid-flight (the laptop's "651/651 moved" and the desktop's "1312/1315" on the verification tab - base same, layout same, no drift: two tweens caught at different points, not a layout fact). Interrupt the tween, then a same-frame paint places every element at its target at once
        const posAt = () => { settle(); const m = new Map(); document.querySelectorAll("#comovemap circle.wnode").forEach(c2 => { if (c2.__data__ && c2.__data__.atom) { m.set(c2.__data__.it.lkey, [+c2.getAttribute("cx"), +c2.getAttribute("cy")]); } }); return m; };
        const before = posAt(), vZ = { ...window.__worldVis }, baseB = fitShown() && fitShown().key, layB = _cmw.lay;   // identities at the snapshot: a uniform "everything moved" can only be the BASE (pane size) or a relayout — the note must say which (2026-09-02, laptop: 651/651 moved in the suite, 0 in isolation)
        const tryMode = async (md) => {
          $("cmNode").value = md; $("cmNode").dispatchEvent(new Event("input")); flush();
          const t4 = spent(); let vA = null;
          while (spent() - t4 < 400000) { flush(); vA = { ...window.__worldVis }; if (vA.mode === md && vA.atoms === vA.root && !(_cmwColor(paneVis.value.ids).loading)) break; await new Promise(r => setTimeout(r, 400)); }
          await new Promise(r => setTimeout(r, 500));
          const after = posAt(), baseA = fitShown() && fitShown().key, layA = _cmw.lay; let moved = 0, seen = 0;
          await new Promise(r => setTimeout(r, 150));
          const after2 = posAt(); let drift = 0;   // positions still changing 150ms later = a transition in flight at the read, not a layout fact
          for (const [k3, v3b] of after) { const w3 = after2.get(k3); if (w3 && Math.hypot(w3[0] - v3b[0], w3[1] - v3b[1]) > 1e-6) { drift++; } }
          for (const [k2, v2] of before) { if (after.has(k2)) { seen += 1; const w2 = after.get(k2); if (Math.hypot(w2[0] - v2[0], w2[1] - v2[1]) > 1e-6) { moved += 1; } } }
          const ringsDom = document.querySelectorAll("#comovemap circle.wring").length, edgesDom = document.querySelectorAll("#comovemap line.wedge").length;
          const ok2 = !!vA && vA.mode === md && vA.atoms === vA.root && vA.dots === vA.root && vA.accounted === vA.root && vA.edges === 0 && edgesDom === 0 && moved === 0
            && (md === "none" ? (vA.rings === 0 && ringsDom === 0) : (vA.rings >= vZ.rings && vA.rings > 0 && ringsDom === vA.rings));
          notes.push(md + ": " + (vA ? vA.atoms + "/" + vA.root + " atoms, " + vA.rings + " circles, " + vA.edges + " glue, " + moved + "/" + seen + " moved" : "no frame") + (ok2 ? "" : " WRONG") + (moved ? " [base " + (baseA === baseB ? "same" : baseB + " → " + baseA) + ", layout " + (layA === layB ? "same" : "CHANGED") + ", pane " + $("comovemap").clientWidth + "x" + $("comovemap").clientHeight + ", drift " + drift + "/" + after.size + " in 150ms]" : ""));
          return ok2;
        };
        const okR = await tryMode("ring"), okN = await tryMode("none");
        lawOk = lawOk && okR && okN;
        $("cmNode").value = "zoom"; $("cmNode").dispatchEvent(new Event("input")); flush();
      }
      cjOk = $("cmColorWin").style.display !== "none" && $("cmNode").style.display !== "none" && !!$("cmUniverse");   // one method: the controls are always the world's (return window, cluster node, macro marks, universe)
      const ghosts = $("comovemap").querySelectorAll("g.cm-ng circle:not(.wnode)").length + $("comovemap").querySelectorAll("g.cm-lg text:not(.wlbl)").length + $("comovemap").querySelectorAll("circle.hull").length;
      cjOk = cjOk && ghosts === 0;                 // SCENE OWNERSHIP: the S&P frame's dots/labels/hulls must be swept by the world paint
      notes.push("conjured+ghosts " + (cjOk ? "ok" : "WRONG (" + ghosts + " foreign)"));
      gateOk = typeof paneFrameReady === "function";
      const hdr = (document.querySelector("#comovemap text.cmvhdr") || { textContent: "" }).textContent;
      notes.push(hdr.indexOf(uniLabel("world")) === 0 || hdr.indexOf("⏳") === 0 ? "header speaks" : "header WRONG: " + hdr.slice(0, 40));
    }
    $("cmNode").value = mWas; $("cmLayout").value = lWas;   // the user's ink rule and layout come back with the user's universe
    $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    Object.assign(_cmwZ, zWas);
    await new Promise(r => setTimeout(r, 600));
    { const t1 = spent();                     // the universe the user had comes back and PAINTS (one renderer - nothing to sweep)
      while (spent() - t1 < 400000) { flush(); if (_cmw.uni === was2 && paneVis.value && $("comovemap").querySelectorAll("circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      backOk = _cmw.uni === was2 && $("comovemap").querySelectorAll("circle.wnode").length > 0;
      notes.push("back to " + was2 + ": " + (backOk ? "painted" : "NO FRAME")); }
    if (!was) { click($("dockComove")); paint(); }  // restore the user's layout
    log(ok && lawOk && cjOk && gateOk && backOk, "clustering pane: world strategy — camera cut partitions, conjured controls",
        (ok ? "" : "no world frame in 180s · ") + notes.join(" · ") + " · " + Math.round((spent() - t0w) / 1000) + "s");
  });

  // co-move pane; under the world strategy the pane ZOOMS TO REVEAL (camera in until the name's family is
  // open, centred on the atom) and pulses the atom; a pane click charts the name and pulses its tile back.
  // Asserts: the zoom reached the reveal threshold, the atom is centred, the atom circle wears the pulse
  // stroke immediately, the reverse click charted the name and its tile wears the pulse, and the S&P
  // strategy pulses too. Pulse strokes are read SYNCHRONOUSLY after the call (set before the fade starts).
  await step("point-at: search/chip pulses the pane (zoom-to-reveal), a pane click pulses the tile", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, zWas = { ..._cmwZ }, selWas = selectedTicker, chartWas = _dockOpen.chart, mWas = $("cmNode").value;
    const t0p = spent(); let ready = false;
    let notes = [], okW = false, okR = false, okS = false;
    try {                                          // RESTORE ON EVERY EXIT: a throw mid-step must not poison the steps after it (2026-09-02: the pane was left in world mode at 18x zoom and two unrelated feeds "never landed")
    if (!was) { click($("dockComove")); paint(); }
    $("cmNode").value = "zoom";                    // the collapsed case exists only under "one node until zoomed": a saved view in "circle only" collapses nothing and this step found "no closed nested atom" (desktop, 2026-09-02, after a probe left the select on ring)
    $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    while (spent() - t0p < 180000) { if (_cmw.lay && fitShown() && paneVis.value && $("comovemap").querySelectorAll("circle.wnode").length) { ready = true; break; } await new Promise(r => setTimeout(r, 400)); }
    if (ready) {
      const el = $("comovemap");
      const onMap = t => !svg.selectAll("g.leaf").filter(d => d.data.row.s.t === t).empty();
      // CAMERA AT REST (k=1): pick a name whose family is CLOSED at this zoom — the collapsed case — with a tile on the treemap (for the reverse case)
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0; flush();
      const shown0 = new Set(paneVis.value.ids);
      const atom = [..._cmw.lay.items.values()].find(it => it.t && it.par && it.par !== "r" && INSTR[it.t] && onMap(it.t) && !shown0.has(it.t));
      if (!atom) { notes.push("no closed nested atom with a treemap tile at this window"); }
      else {
        const par = _cmw.lay.items.get(atom.par);
        let vid0 = atom.t, hop = atom;             // the object the camera draws for this name right now = the first ancestor in the visible set
        while (!shown0.has(vid0) && hop && hop.par != null) { hop = _cmw.lay.items.get(hop.par); vid0 = hop ? hop.id : vid0; }
        const cam0 = { ..._cmwZ };
        pointAt(atom.t); flush();
        const cM = d3.select(el).selectAll("circle.wnode").filter(d => d && d.vid === vid0);
        const still0 = _cmwZ.k === cam0.k && _cmwZ.tx === cam0.tx && _cmwZ.ty === cam0.ty;
        const pulsedM = !cM.empty() && cM.attr("stroke") === "#fff";
        notes.push("collapsed: " + atom.t + " → its mass " + vid0 + " pulsed=" + pulsedM + " · camera still=" + still0 + " · status=" + ($("status").textContent.indexOf("collapsed at this zoom") >= 0));
        // THE USER ZOOMS IN until the family is open (the reveal threshold) — then pointAt flickers the atom itself, and still moves nothing
        const need = (WT_R2 * 1.1) / (par.R * fitShown().F);
        _cmwZ.k = Math.min(800, need); _cmwZ.tx = el.clientWidth / 2 - _cmwZ.k * (fitShown().cx + atom.x * fitShown().F); _cmwZ.ty = el.clientHeight / 2 - _cmwZ.k * (fitShown().cy + atom.y * fitShown().F);
        _cmvTweenLive = 0; flush();
        await until(() => paneFrameReady(), 60000); flush();   // the revealed family's colours land, then the frame (the gate holds every paint, 2026-09-08) - the search finds the circle that IS drawn
        const cam1 = { ..._cmwZ };
        pointAt(atom.t);
        const c = d3.select(el).selectAll("circle.wnode").filter(d => d && d.vid === atom.t);
        const still1 = _cmwZ.k === cam1.k && _cmwZ.tx === cam1.tx && _cmwZ.ty === cam1.ty;
        const pulsedW = !c.empty() && c.attr("stroke") === "#fff";
        okW = vid0 !== atom.t && pulsedM && still0 && pulsedW && still1;
        notes.push("open: " + atom.t + " inside " + (par.nd && par.nd.medoid) + " at zoom " + _cmwZ.k.toFixed(2) + " · circle=" + !c.empty() + " · pulsed=" + pulsedW + " · camera still=" + still1);
        // REVERSE: a still click on that atom (mousedown + mouseup at its screen point) charts it and pulses its tile
        const sx = _cmwZ.tx + _cmwZ.k * (fitShown().cx + atom.x * fitShown().F), sy = _cmwZ.ty + _cmwZ.k * (fitShown().cy + atom.y * fitShown().F);
        const r0 = el.getBoundingClientRect();
        const mev = ty => new MouseEvent(ty, { bubbles: true, clientX: r0.left + sx, clientY: r0.top + sy });
        el.dispatchEvent(mev("mousedown")); el.dispatchEvent(mev("mouseup"));
        const tile = svg.selectAll("g.leaf").filter(d => d.data.row.s.t === atom.t).select("rect");
        okR = selectedTicker === atom.t && !tile.empty() && tile.attr("stroke") === "#fff";
        notes.push("reverse: charted=" + (selectedTicker === atom.t) + " · tile pulsed=" + (!tile.empty() && tile.attr("stroke") === "#fff"));
      }
    } else { notes.push("no world frame in 180s"); }
    $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
    const t1p = spent();
    while (spent() - t1p < 400000) { flush(); if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w5|sp500|") === 0 && _cmw.lay && paneVis.value && $("comovemap").querySelectorAll("circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 400)); }
    if (_cmw.uni === "sp500" && _cmw.lay && paneVis.value) {
      const shownS = new Set(paneVis.value.ids);
      const itS = [..._cmw.lay.items.values()].find(it => it.t && INSTR[it.t]);
      let vidS = itS.t, hopS = itS;
      while (!shownS.has(vidS) && hopS && hopS.par != null) { hopS = _cmw.lay.items.get(hopS.par); vidS = hopS ? hopS.id : vidS; }
      const zS = { ..._cmwZ };
      pointAt(itS.t);
      const c2 = d3.select($("comovemap")).selectAll("circle.wnode").filter(d => d && d.vid === vidS);
      const stillS = _cmwZ.k === zS.k && _cmwZ.tx === zS.tx && _cmwZ.ty === zS.ty;
      okS = !c2.empty() && c2.attr("stroke") === "#fff" && stillS;
      notes.push("S&P universe: " + itS.t + (vidS === itS.t ? "" : " (inside " + vidS + ")") + " pulsed=" + (!c2.empty() && c2.attr("stroke") === "#fff") + " · camera still=" + stillS);
    } else { notes.push("no S&P-universe frame"); }
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      Object.assign(_cmwZ, zWas); selectedTicker = selWas; _dockOpen.chart = chartWas;
      $("cmNode").value = mWas;                    // the user's ink rule comes back with the user's strategy
      $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      if (!was) { click($("dockComove")); paint(); }
      flush();
    }
    log(okW && okR && okS, "point-at: search/chip pulses the pane (zoom-to-reveal), a pane click pulses the tile", notes.join(" · ") + " · " + Math.round((spent() - t0p) / 1000) + "s");
  });

  // In "circle only" mode at k=1 every atom is drawn, so every macro atom the tree holds must wear its
  // family stroke (and no plain atom may), every open ring holding macro atoms carries exactly one tick
  // per family present, the checkbox off removes both, and the S&P paint sweeps the ticks (scene ownership).
  await step("macro marks: family strokes on the macro atoms, ticks on the masses that hold them, swept under S&P", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, mWas = $("cmMacro").checked, nWas = $("cmNode").value, zWas = { ..._cmwZ };
    let notes = [], okA = false, okT = false, okOff = false, okSp = false;
    const t0m = spent();
    try {
      if (!was) { click($("dockComove")); paint(); }
      $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      $("cmNode").value = "ring"; $("cmMacro").checked = true;
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0;
      $("cmNode").dispatchEvent(new Event("input")); flush();
      while (spent() - t0m < 180000) { flush(); const v = window.__worldVis; if (_cmw.lay && paneVis.value && v && v.mode === "ring" && v.atoms === v.root && !(_cmwColor(paneVis.value.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      const fam = (_cmw.tree && _cmw.tree.macro) || {};
      const atoms = [...document.querySelectorAll("#comovemap circle.wnode")].filter(c2 => c2.__data__ && c2.__data__.atom);
      const macro = atoms.filter(c2 => fam[c2.__data__.vid]);
      const strokeOk = macro.length > 0 && macro.every(c2 => c2.getAttribute("stroke") === famColors()[fam[c2.__data__.vid]]);
      const plainOk = atoms.filter(c2 => !fam[c2.__data__.vid]).every(c2 => c2.getAttribute("stroke") === "#1c2027" || c2.getAttribute("stroke") === "#fff");
      okA = strokeOk && plainOk;
      notes.push(macro.length + " macro atoms drawn (roster " + Object.keys(fam).length + "), family strokes " + (strokeOk ? "ok" : "WRONG") + ", plain atoms untouched " + (plainOk ? "ok" : "WRONG"));
      const ticks = document.querySelectorAll("#comovemap circle.wmark").length;
      let expect = 0;
      for (const d of paneVis.value.rings) { if (d.alpha > 0.35 && d.it.nd) { const s3 = new Set(); for (const t2 of _cmwMembers(d.it.nd)) { if (fam[t2]) { s3.add(fam[t2]); } } expect += s3.size; } }
      for (const d of paneVis.value.dots) { if (!d.atom && d.alpha > 0.05 && d.it.nd) { const s3 = new Set(); for (const t2 of _cmwMembers(d.it.nd)) { if (fam[t2]) { s3.add(fam[t2]); } } expect += s3.size; } }
      okT = ticks === expect && expect > 0;
      notes.push("ticks " + ticks + " = one per family per holding mass " + expect);
      $("cmMacro").checked = false; $("cmMacro").dispatchEvent(new Event("input")); flush();   // a view is drawn at the frame
      const ticksOff = document.querySelectorAll("#comovemap circle.wmark").length, strokeOff = macro.every(c2 => c2.getAttribute("stroke") !== famColors()[fam[c2.__data__.vid]]);
      okOff = ticksOff === 0 && strokeOff;
      notes.push("off: ticks " + ticksOff + ", strokes back " + strokeOff);
      $("cmMacro").checked = true; $("cmMacro").dispatchEvent(new Event("input")); flush();
      $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      const t1m = spent();
      while (spent() - t1m < 400000) { flush(); if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w5|sp500|") === 0 && paneVis.value && document.querySelectorAll("#comovemap circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      const under = document.querySelectorAll("#comovemap circle.wmark").length;
      okSp = under === 0 && _cmw.uni === "sp500" && document.querySelectorAll("#comovemap circle.wnode").length > 0;
      notes.push("S&P universe: " + under + " marks (the index holds no macro atoms)");
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmMacro").checked = mWas; $("cmNode").value = nWas; Object.assign(_cmwZ, zWas);
      $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      if (!was) { click($("dockComove")); paint(); }
      flush();
    }
    log(okA && okT && okOff && okSp, "macro marks: family strokes on the macro atoms, ticks on the masses that hold them, swept under S&P", notes.join(" · ") + " · " + Math.round((spent() - t0m) / 1000) + "s");
  });

  // function of its consumer's windows - N-1 sessions of history before it for a trailing window of N, M after it for a
  // forward window of M - carried by the range input's own min/max, so every mover is clamped by the control. Pane: a
  // 1-year clustering window and a +1 month return window; frozen with "since freeze": a session after the freeze date,
  // the structure no longer binding. Map: a 1-year tiling window and a +3 months colour offset (sector grouping: no
  // clustering job). Steps past either end stay put; the tooltip names both dates.
  await step("cursor bounds: each cursor's range is its consumer's windows, steps stop at the ends", async () => {
    const was = { comove: _dockOpen.comove, cmPeriod: $("cmPeriod").value, cmColorWin: $("cmColorWin").value, cmSlider: $("cmSlider").value, slider: $("slider").value, tileWindow: $("tileWindow").value, colorOffset: $("colorOffset").value, mapGroup: $("mapGroup").value, sizeMetric: $("sizeMetric").value, freeze: $("cmFreeze").checked, freezeAt: $("cmFreezeAt").value };
    let notes = [], okP = false, okF = false, okM = false;
    const t0b = Date.now(), last = dates.length - 1;
    const lastBegun = () => { const S = paneSlots("pane"); let w = S.n; while (w > 0 && S.starts[w - 1] >= _edge) { w--; } return w - 1; };   // the newest slot begun by the live edge - a forward colour window's room is counted back from it (the colour follows the live edge, the candle under way read so far); never from the kept data's last day
    try {
      if (!was.comove) { click($("dockComove")); paint(); }
      if (was.freeze) { $("cmFreeze").checked = false; $("cmFreeze").dispatchEvent(new Event("input")); flush(); }
      $("cmPeriod").value = "-252"; $("cmPeriod").dispatchEvent(new Event("input")); flush();
      $("cmColorWin").value = "+21"; $("cmColorWin").dispatchEvent(new Event("input")); flush();
      flush();
      const laid1 = () => { const f1 = winFit("-252", $("cmRes").value || "1D", "ended"), f2 = winFit("+21", $("cmColorRes").value || "1D", "edge"); return !!(f1 && f1.lo != null && f2 && f2.hi != null); };
      await until(laid1, 15000); flush();   // the windows laid by the server (the fits land asynchronously): the range reads them once they are here
      const cs = $("cmSlider"), pr = cursorRange("pane");
      cs.value = 0; cs.dispatchEvent(new Event("input")); flush();
      const lo1 = +cs.value;
      cs.value = last; cs.dispatchEvent(new Event("input")); flush();
      const hi1 = +cs.value;
      cmStepBy(1); const hi2 = +cs.value;          // a step past the end stays
      const LW = lastBegun(); okP = +cs.min === 251 && +cs.max === LW - 21 && pr.lo === 251 && pr.hi === LW - 21 && lo1 === 251 && hi1 === LW - 21 && hi2 === LW - 21 && cs.title.indexOf(nyLabel(pr.loT)) >= 0 && cs.title.indexOf(nyLabel(pr.hiT)) >= 0;   // the tooltip names the range's two moments
      notes.push("pane 1y clustering + +1 month return: range " + cs.min + ".." + cs.max + " (want 251.." + (lastBegun() - 21) + "; pr " + pr.lo + ".." + pr.hi + ", last " + last + ") · set 0 -> " + lo1 + " · set last -> " + hi1 + " · step past the end -> " + hi2 + " · tooltip " + (cs.title.indexOf(nyLabel(pr.loT)) >= 0 && cs.title.indexOf(nyLabel(pr.hiT)) >= 0 ? "names both moments" : "MISSING"));
      // frozen + since freeze: the structure no longer binds (min = the session after the freeze date), the return window is the freeze one (max = last)
      const c0 = +cs.value;
      $("cmFreeze").checked = true; $("cmFreeze").dispatchEvent(new Event("input")); flush();
      $("cmColorWin").value = "freeze"; $("cmColorWin").dispatchEvent(new Event("input")); flush();
      const fr = cursorRange("pane");
      const S_p = paneSlots("pane"), res_p = paneRes("pane"), edgeK = slotHolding(res_p, Math.max(_edge, S_p.ends[slotEndedBy(res_p, Date.now())]));   // the newest notch: the slot the newest moment anything is known stands in - the live edge, or the last candle of the pane's size ended by the clock when later (THE PANES FOLLOW THE MARKET, 2026-11-01)
      okF = fr.lo === c0 + 1 && fr.hi === edgeK && +cs.min === c0 + 1 && +cs.max === edgeK && +cs.value === c0 + 1;
      notes.push("frozen at " + dates[c0] + " with since-freeze: range " + cs.min + ".." + cs.max + " (want " + (c0 + 1) + ".." + edgeK + "), cursor " + cs.value);
      $("cmFreeze").checked = false; $("cmFreeze").dispatchEvent(new Event("input")); flush();
      // map: 1y tiling window + a +3 months colour offset under the sector grouping
      $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      $("sizeMetric").value = "return";        // a WINDOWED tiling metric: a point-in-time one (market cap, the default) consumes no tiling window, so that window cannot bind - the conjuring law, and the range law agrees
      $("tileWindow").value = "-252"; $("colorOffset").value = "+63"; paint();
      const laid2 = () => { const f1 = winFit("-252", $("tileRes").value || "1D", "ended"), f2 = winFit("+63", $("colRes").value || "1D", "edge"); return !!(f1 && f1.lo != null && f2 && f2.hi != null); };
      await until(laid2, 15000); paint();   // the map's windows laid too, at their sizes
      const sl = $("slider"), mr = cursorRange("map");
      sl.value = 0; sl.dispatchEvent(new Event("input", { bubbles: true })); flush(); const mlo = +sl.value;
      sl.value = last; sl.dispatchEvent(new Event("input", { bubbles: true })); flush(); const mhi = +sl.value;
      $("fwd").click(); const mhi2 = +sl.value;   // the map's own step button (the suite's step() is the step RUNNER)
      const LW2 = lastBegun(); okM = mr.lo >= 251 && mr.hi === LW2 - 63 && +sl.max === LW2 - 63 && mlo === +sl.min && mhi === LW2 - 63 && mhi2 === LW2 - 63;
      notes.push("map 1y tiling + +3 months colour: range " + sl.min + ".." + sl.max + " (want >=251.." + (lastBegun() - 63) + ") · set 0 -> " + mlo + " · set last -> " + mhi + " · step past the end -> " + mhi2);
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmFreeze").checked = was.freeze; $("cmFreezeAt").value = was.freezeAt; cmFreezeOption(was.freeze, was.freeze ? nyDate(+was.freezeAt - 1) : "");
      $("cmPeriod").value = was.cmPeriod; $("cmPeriod").dispatchEvent(new Event("input")); flush(); $("cmColorWin").value = was.cmColorWin;
      $("sizeMetric").value = was.sizeMetric; $("tileWindow").value = was.tileWindow; $("colorOffset").value = was.colorOffset; $("mapGroup").value = was.mapGroup; $("mapGroup").dispatchEvent(new Event("input")); flush();
      flush();                                    // ranges back to the inherited windows before the cursors are put back
      thumb("slider", was.slider); $("cmSlider").value = was.cmSlider; $("cmSlider").dispatchEvent(new Event("input")); flush();
      if (!was.comove) { click($("dockComove")); paint(); }
      flush();
    }
    log(okP && okF && okM, "cursor bounds: each cursor's range is its consumer's windows, steps stop at the ends", "pane=" + okP + " frozen=" + okF + " map=" + okM + " · " + notes.join(" · ") + " · " + Math.round((Date.now() - t0b) / 1000) + "s");
  });

  // Freeze at the landed frame, step the pane's cursor back one step: the SAME tree stays adopted, every position is
  // identical, the header says "clusters as of <date>", and the colour signature is the NEW cursor's. Unfreeze: the
  // cursor's own tree is adopted (its window ends at the cursor).
  await step("freeze clusters: the tree and every position stay while the cursor moves, colours follow the cursor; unfreeze adopts the cursor's tree", async () => {
    const was = _dockOpen.comove, wasU = $("cmUniverse").value, wasS = $("cmSlider").value, wasF = $("cmFreeze").checked, wasFa = $("cmFreezeAt").value, wasCW = $("cmColorWin").value, zWas = { ..._cmwZ };
    let notes = [], okPin = false, okPos = false, okCol = false, okHdr = false, okBack = false;
    const t0f = Date.now();
    try {
      if (!was) { click($("dockComove")); paint(); }
      if (wasF) { $("cmFreeze").checked = false; $("cmFreeze").dispatchEvent(new Event("input")); flush(); }
      $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0;
      const landed = async (wb, ms) => { const t1 = spent(); while (spent() - t1 < ms) { flush(); if (_cmw.uni === "world" && _cmw.k === wb && paneFrameReady() && _cmvShown && String(_cmvShown.sig).indexOf("|" + _calT.post[wb] + "|") > 0 && !(_cmwColor(paneVis.value.ids).loading)) { return true; } await new Promise(r => setTimeout(r, 300)); } return false; };
      const cur0 = +$("cmSlider").value;
      if (!(await landed(cur0, 400000))) { notes.push("the cursor's frame never landed"); }
      const treeKey0 = _cmw.key, snap = () => { const m2 = new Map(); for (const it of _cmw.lay.items.values()) { m2.set(it.id, [it.x, it.y]); } return m2; }, pos0 = snap(), csig0 = _cmwColor(paneVis.value.ids).sig;
      $("cmFreeze").checked = true; $("cmFreeze").dispatchEvent(new Event("input")); flush();
      const cur1 = Math.max(0, cur0 - 5);
      $("cmSlider").value = cur1; $("cmSlider").dispatchEvent(new Event("input")); flush();
      const t2 = spent(); let coloured = false;
      while (spent() - t2 < 400000) { flush(); const c2 = _cmwColor(paneVis.value.ids); if (_cmw.key === treeKey0 && paneFrameReady() && !c2.loading && c2.sig !== csig0 && _cmvShown && String(_cmvShown.sig).indexOf(c2.sig) > 0) { coloured = true; break; } await new Promise(r => setTimeout(r, 300)); }
      okPin = _cmw.key === treeKey0 && _cmw.k === cur0 && +$("cmSlider").value === cur1;   // the structure stayed at the freeze date while the cursor moved
      let moved = 0; for (const [id2, p2] of pos0) { const q2 = _cmw.lay.items.get(id2); if (!q2 || Math.hypot(q2.x - p2[0], q2.y - p2[1]) > 1e-9) { moved += 1; } }
      okPos = moved === 0 && _cmw.lay.items.size === pos0.size;
      okCol = coloured;
      const hdr = (document.querySelector("#comovemap g.cm-hdr text") || { textContent: "" }).textContent;
      okHdr = hdr.indexOf("clusters as of " + dates[cur0]) >= 0;
      notes.push("frozen at " + dates[cur0] + ", cursor to " + dates[cur1] + ": tree key " + (okPin ? "kept" : "CHANGED") + " · positions moved " + moved + "/" + pos0.size + " · colours " + (coloured ? "re-landed for the cursor" : "did NOT change") + " · header " + (okHdr ? "says the freeze date" : "MISSING: " + hdr.slice(0, 80)));
      $("cmFreeze").checked = false; $("cmFreeze").dispatchEvent(new Event("input")); flush();
      okBack = await landed(cur1, 400000);
      notes.push("unfrozen: " + (okBack ? "the cursor's own tree adopted (" + dates[cur1] + ")" : "the cursor's tree never landed"));
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmFreeze").checked = wasF; $("cmFreezeAt").value = wasFa; cmFreezeOption(wasF, wasF ? nyDate(+wasFa - 1) : ""); $("cmColorWin").value = wasCW;
      $("cmUniverse").value = wasU; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      $("cmSlider").value = wasS; $("cmSlider").dispatchEvent(new Event("input")); flush(); Object.assign(_cmwZ, zWas);
      if (!was) { click($("dockComove")); paint(); }
      flush();
    }
    log(okPin && okPos && okCol && okHdr && okBack, "freeze clusters: structure pinned, positions identical, colours follow the cursor, unfreeze re-adopts", notes.join(" · ") + " · " + Math.round((Date.now() - t0f) / 1000) + "s");
  });

  // their parent's wedge, branches parent -> child. Asserts the geometry law on every item (further out than
  // its parent, inside its parent's wedge), the partition, one branch per revealed child under "circle only",
  // no glue chords, the three modes' meaning ("none" = no ink; "zoom" at rest = closed dots, partition kept),
  // and that nested comes back branch-free.
  await step("tree layout: children outward inside their parent's wedge, branches when open, modes keep their meaning", async () => {
    const was = _dockOpen.comove, wasU = $("cmUniverse").value, wasL = $("cmLayout").value, wasN = $("cmNode").value, zWas = { ..._cmwZ };
    let notes = [], okG = false, okB = false, okM = false, okBack = false;
    const t0t = spent();
    try {
      if (!was) { click($("dockComove")); paint(); }
      $("cmUniverse").value = "world"; $("cmLayout").value = "tree"; $("cmNode").value = "ring";
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0;
      $("cmLayout").dispatchEvent(new Event("input")); flush();
      while (spent() - t0t < 180000) { flush(); const v = window.__worldVis; if (_cmw.uni === "world" && _cmw.lay && _cmw.lay.kind === "tree" && _cmvShown && String(_cmvShown.sig).indexOf("w5|world|tree|") === 0 && v && v.mode === "ring" && v.atoms === v.root && !(_cmwColor(paneVis.value.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      let n = 0, bad = 0;
      for (const it of _cmw.lay.items.values()) {
        if (it.par == null) { continue; }
        const p2 = _cmw.lay.items.get(it.par); if (!p2) { continue; }
        n += 1;
        const ri = Math.hypot(it.x, it.y), rp = Math.hypot(p2.x, p2.y), ang = Math.atan2(it.y, it.x);
        const inW = p2.par == null ? true : (ang >= p2.a0 - 1e-9 && ang <= p2.a1 + 1e-9);
        if (!(ri > rp + 1e-6) || !inW) { bad += 1; }
      }
      const overlaps = lay => {
        const byPar = new Map();
        const tidy2 = lay.kind === "ltr" || lay.kind === "ttb", rad = it => (it.Rr != null ? it.Rr : it.R);   // the tidy trees: every sibling pair, rows included, by the radius each is drawn with (its blob when open); the radial: siblings on one sub-ring
        for (const it of lay.items.values()) { if (it.par == null) { continue; } const k2 = it.par + "|" + (tidy2 ? "" : Math.round(Math.hypot(it.x, it.y))); if (!byPar.has(k2)) { byPar.set(k2, []); } byPar.get(k2).push(it); }
        let ov = 0;
        for (const row of byPar.values()) { for (let i2 = 0; i2 < row.length; i2++) { for (let j2 = i2 + 1; j2 < row.length; j2++) { if (Math.hypot(row[i2].x - row[j2].x, row[i2].y - row[j2].y) < rad(row[i2]) + rad(row[j2]) - 1e-6) { ov += 1; } } } }
        return ov;
      };
      const ovR = overlaps(_cmw.lay);
      okG = n > 0 && bad === 0 && ovR === 0 && paneVis.value.accounted === _cmwCnt(_cmw.tree.root);
      notes.push("geometry: " + n + " items outward-in-wedge, " + bad + " violations · sibling overlaps " + ovR + " · partition " + paneVis.value.accounted + "=" + _cmwCnt(_cmw.tree.root));
      const linksDom = document.querySelectorAll("#comovemap line.wlink").length, rings = paneVis.value.rings.length, atoms = paneVis.value.dots.filter(d => d.atom).length, glue = document.querySelectorAll("#comovemap line.wedge").length;   // rings from the FRAME, not the DOM: the previous frame's rings are still in their 200ms exit fade when this reads (2026-09-03: 247 in the DOM vs 245 in the frame)
      okB = linksDom > 0 && linksDom === (paneVis.value.links || []).length && linksDom === atoms + rings - 1 && glue === 0;   // everything open: one branch per revealed child = every atom + every mass but the root; no glue chords in the tree
      notes.push("branches " + linksDom + " = atoms " + atoms + " + masses " + (rings - 1) + " · glue " + glue);
      $("cmNode").value = "none"; $("cmNode").dispatchEvent(new Event("input")); flush(); await new Promise(r => setTimeout(r, 300)); _cmvTweenLive = 0; flush();
      const noneOk = document.querySelectorAll("#comovemap line.wlink").length === 0 && document.querySelectorAll("#comovemap circle.wring").length === 0 && window.__worldVis.atoms === window.__worldVis.root;
      $("cmNode").value = "zoom"; $("cmNode").dispatchEvent(new Event("input")); flush(); await new Promise(r => setTimeout(r, 300)); _cmvTweenLive = 0; flush();
      const v2 = window.__worldVis;
      const zoomOk = v2.accounted === v2.root && document.querySelectorAll("#comovemap line.wlink").length === v2.links && v2.links <= atoms + rings - 1;
      okM = noneOk && zoomOk;
      notes.push("none: " + (noneOk ? "atoms only" : "INK LEFT") + " · zoom@k=1: partition " + v2.accounted + "=" + v2.root + ", " + v2.rings + " open, " + v2.links + " branches");
      // LEFT -> RIGHT: the same tree, depth -> x, wedge -> y. The law in its coordinate: every item to the RIGHT of its parent, inside the parent's y-span; branches exact under "circle only"
      $("cmNode").value = "ring"; $("cmLayout").value = "ltr"; $("cmLayout").dispatchEvent(new Event("input")); flush();
      const t2 = spent();
      while (spent() - t2 < 400000) { flush(); const v3 = window.__worldVis; if (_cmw.lay && _cmw.lay.kind === "ltr" && _cmvShown && String(_cmvShown.sig).indexOf("w5|world|ltr|") === 0 && v3 && v3.mode === "ring" && v3.atoms === v3.root && !(_cmwColor(paneVis.value.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      let nT = 0, badT = 0;
      for (const it of _cmw.lay.items.values()) {
        if (it.par == null) { continue; }
        const p3 = _cmw.lay.items.get(it.par); if (!p3) { continue; }
        nT += 1;
        if (it.t) { if (Math.hypot(it.x - p3.x, it.y - p3.y) > p3.Rr + 1e-6) { badT += 1; } continue; }   // an atom lives INSIDE its mass's blob
        const inS = p3.par == null ? true : (it.y >= p3.a0 - 1e-9 && it.y <= p3.a1 + 1e-9);
        if (!(it.x > p3.x + 1e-6) || !inS) { badT += 1; }
      }
      const linksT = document.querySelectorAll("#comovemap line.wlink").length, ringsT = paneVis.value.rings.length, atomsT = paneVis.value.dots.filter(d => d.atom).length;
      const ovT = overlaps(_cmw.lay);
      const okT = nT > 0 && badT === 0 && ovT === 0 && paneVis.value.accounted === _cmwCnt(_cmw.tree.root) && linksT === ringsT - 1;   // branches = one per child MASS (atoms sit in their mass's blob)
      notes.push("left→right sibling overlaps " + ovT);
      okG = okG && okT;
      notes.push("left→right: " + nT + " items (masses right-of-parent-in-span, atoms inside their blob), " + badT + " violations · branches " + linksT + " = masses " + (ringsT - 1));
      const inBox = () => { const W2 = $("comovemap").clientWidth, H2 = $("comovemap").clientHeight, Z2 = _cmwZ, v4 = paneVis.value; let out = 0; for (const d of v4.dots) { const sx = Z2.tx + Z2.k * v4.px(d.it), sy = Z2.ty + Z2.k * v4.py(d.it); if (sx < 0 || sx > W2 || sy < 44 || sy > H2) { out += 1; } } return { out, n: v4.dots.length, k: Z2.k, cam: "k=" + +Z2.k.toFixed(3) + " t=" + Math.round(Z2.tx) + "," + Math.round(Z2.ty) + " pane " + W2 + "x" + H2 + " base " + (fitShown() ? fitShown().W + "x" + fitShown().H : "?") }; };   // the camera and both pane sizes in the note: a base change that moves the camera, or a pane resized after the paint, must be diagnosable from the line (2026-09-03)
      const fitL = inBox();
      $("cmLayout").value = "ttb"; $("cmLayout").dispatchEvent(new Event("input")); flush();
      const t3 = spent();
      while (spent() - t3 < 400000) { flush(); const v5 = window.__worldVis; if (_cmw.lay && _cmw.lay.kind === "ttb" && _cmvShown && String(_cmvShown.sig).indexOf("w5|world|ttb|") === 0 && v5 && v5.mode === "ring" && v5.atoms === v5.root && !(_cmwColor(paneVis.value.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      let nB = 0, badB = 0;
      for (const it of _cmw.lay.items.values()) {
        if (it.par == null) { continue; }
        const p4 = _cmw.lay.items.get(it.par); if (!p4) { continue; }
        nB += 1;
        if (it.t) { if (Math.hypot(it.x - p4.x, it.y - p4.y) > p4.Rr + 1e-6) { badB += 1; } continue; }
        const inS2 = p4.par == null ? true : (it.x >= p4.a0 - 1e-9 && it.x <= p4.a1 + 1e-9);
        if (!(it.y > p4.y + 1e-6) || !inS2) { badB += 1; }
      }
      const fitB = inBox(), ovB = overlaps(_cmw.lay), clouds = [..._cmw.lay.items.values()].filter(it => it.cloud && it.kids.length > 1).length, linksB = document.querySelectorAll("#comovemap line.wlink").length, ringsB = paneVis.value.rings.length;
      const okB2 = nB > 0 && badB === 0 && ovB === 0 && paneVis.value.accounted === _cmwCnt(_cmw.tree.root) && linksB === ringsB - 1;
      const okFit = fitL.n > 0 && fitL.out === 0 && fitB.n > 0 && fitB.out === 0 && fitL.k === 1 && fitB.k === 1;
      okG = okG && okB2 && okFit;
      notes.push("top→bottom: " + nB + " items (masses below-parent-in-breadth, atoms inside their blob), " + badB + " violations · sibling overlaps " + ovB + " · branches " + linksB + " = masses " + (ringsB - 1) + " · " + clouds + " clouds of 2+ masses");
      notes.push("fit at k=1, everything open: left→right " + fitL.out + "/" + fitL.n + " objects outside the pane (" + fitL.cam + "), top→bottom " + fitB.out + "/" + fitB.n + " (" + fitB.cam + ")");
      const lay2 = _cmw.lay, W3 = $("comovemap").clientWidth - 40, H3 = $("comovemap").clientHeight - 70;
      const snap2 = () => { const m2 = new Map(); for (const it of lay2.items.values()) { m2.set(it.id, [it.x, it.y]); } return m2; };
      lay2.place(() => 1, W3, H3); const sA = snap2(); lay2.place(() => 1, W3, H3); const sB = snap2();
      let impure = 0; for (const [id2, p2] of sA) { const p3 = sB.get(id2); if (Math.hypot(p2[0] - p3[0], p2[1] - p3[1]) > 1e-9) { impure += 1; } }
      const rootIt2 = lay2.items.get(_cmw.tree.root.id), sibs = rootIt2.kids.map(k => lay2.items.get(k)), kid2 = sibs[0];
      const spread = Math.sqrt(sibs.reduce((s2, c2) => s2 + c2.u * c2.u, 0) / Math.max(1, sibs.length)) || 1, eps = 0.02 * spread;
      kid2.u += eps; lay2.place(() => 1, W3, H3); const sC = snap2(); kid2.u -= eps; lay2.place(() => 1, W3, H3); const sD = snap2();
      const own2 = Math.hypot(sC.get(kid2.id)[0] - sA.get(kid2.id)[0], sC.get(kid2.id)[1] - sA.get(kid2.id)[1]);
      const shift2 = eps * ((kid2.tg && kid2.tg[4]) || 0) / 4;   // the nudge's TARGET shift in layout units (the coordinate step times the cloud's scale): the yardstick - the nudged mass itself may be jammed against neighbours and move less, its neighbours taking the shift instead
      let maxOther = 0, pushed = 0, restored = 0;
      for (const [id2, p2] of sA) { const p3 = sC.get(id2), p4 = sD.get(id2); if (id2 !== kid2.id) { const d2 = Math.hypot(p2[0] - p3[0], p2[1] - p3[1]); maxOther = Math.max(maxOther, d2); if (d2 > shift2 + 1e-6) { pushed += 1; } } if (Math.hypot(p2[0] - p4[0], p2[1] - p4[1]) > 1e-9) { restored += 1; } }
      const okRig = impure === 0 && restored === 0 && shift2 > 0 && own2 <= shift2 * 1.5 + 1 && maxOther <= 3 * shift2 + 1;   // LIPSCHITZ: a nudge whose target shift is S moves the mass at most 1.5 S and no other object more than 3 S (+1 unit of numerical slack): the push may hand a shift on, never amplify it past a bounded constant (measured 2026-09-04: 2.4x at the root)
      okG = okG && okRig;
      notes.push("rigged: purity " + impure + " moved · nudge 2% of the root level's spread (target shift " + shift2.toFixed(1) + " units): the mass moved " + own2.toFixed(1) + ", max other " + maxOther.toFixed(1) + " (" + (maxOther / Math.max(1e-9, shift2)).toFixed(2) + "x), " + pushed + " objects moved further than the shift, restore " + restored + " off");
      $("cmNode").value = "zoom";
      $("cmLayout").value = "nested"; $("cmLayout").dispatchEvent(new Event("input")); flush();
      const t1 = spent();
      while (spent() - t1 < 90000) { flush(); if (_cmw.lay && _cmw.lay.kind === "nested" && _cmvShown && String(_cmvShown.sig).indexOf("w5|world|nested|") === 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      okBack = !!_cmw.lay && _cmw.lay.kind === "nested" && document.querySelectorAll("#comovemap line.wlink").length === 0;
      notes.push("back to nested: " + document.querySelectorAll("#comovemap line.wlink").length + " branches");
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmUniverse").value = wasU; $("cmLayout").value = wasL; $("cmNode").value = wasN; Object.assign(_cmwZ, zWas);
      $("cmLayout").dispatchEvent(new Event("input")); flush();
      if (!was) { click($("dockComove")); paint(); }
      flush();
    }
    log(okG && okB && okM && okBack, "tree layout: children outward inside their parent's wedge, branches when open, modes keep their meaning", notes.join(" · ") + " · " + Math.round((spent() - t0t) / 1000) + "s");
  });

  // treemap"; one clustering algorithm, the treemap draws it). Through the REAL group select. Asserts:
  // (a) the partition CONSERVES the universe — every name drawn under sectors is drawn under the tree exactly once,
  //     as a tile or inside ONE collapsed mass (a mass with no room draws as one tile; its members stay in the
  //     hierarchy), and nothing is invented; a name on the day's list that the window's tree never held sits in the
  // (b) NESTING — every tile lies inside every ancestor's box, every mass's header inside its own box;
  // (c) the collapse law (AREA IS DETAIL) — an open mass is at least 22px both ways, a collapsed one is under it in one;
  // (d) "other" exists exactly when the root has loose atoms, holds exactly them, and is never scored;
  // (e) the map's adopted tree IS the pane store's entry for the same window and universe (agreement by construction);
  // (f) the cursor's legal range includes the clustering window;
  // (g) the legend counts what the frame shows; the saved view carries the select; sectors restore cleanly.
  // window so far, as they stand at the cursor's moment; a set is FIXED - standing at an earlier moment, it has the same members and the
  // same birth there; a box is named by its leader with its birth; its header charts its recipe, which the server resolves to
  // exactly the box's names; every name is drawn once, the rest in "alone"; the clustering window is the grouping's own control.
  await step("superclusters: every box a set never apart in any tree of the window so far, fixed across moments, named by its leader, its header charting its recipe, the rest alone", async () => {
    const wasG = $("mapGroup").value, wasS = $("slider").value, wasR = rankOn(), tkWas = selectedTicker, viewWas = { ...view };   // the chart's subject and view, restored after (the step charts a set; the steps after it read a stock)
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; 
    let notes = [], okCtl = false, okBoxes = false, okOnce = false, okAlone = false, okSame = false, okChart = false;
    const topOf = () => { const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean); const rootD = leaves.length ? leaves[0].ancestors().pop() : null; return rootD ? (rootD.children || []) : []; };
    const tilesN = () => [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(d => d && d.data.row).length;
    const setCur = async k => { $("slider").value = k; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint(); return until(() => mapStamp("asof") === slotLabel("map", +$("slider").value) && _mapSuper && _mapSuper.landed && !_mapSuper.err, 1500000); };
    const boxes = () => topOf().filter(c => c.data.sup).map(c => ({ name: String(c.data.name), since: String(c.data.name).split(" since ")[1], recipe: c.data.recipe, members: c.leaves().filter(L => L.data.row).map(L => L.data.row.s.t).sort() }));
    try {
      if (wasR) { setRank(false); }
      $("mapGroup").value = "super"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      okCtl = $("cmWinGrp").style.display !== "none" && $("rankNGrp").style.display === "none";
      const last = dates.length - 1, cur0 = last - 10, cur1 = cur0 - 60;
      const t0 = performance.now(); const landed0 = await setCur(cur0); paint();
      notes.push("the sets at " + dates[cur0] + " landed=" + landed0 + " in " + Math.round(performance.now() - t0) / 1000 + " s" + (_mapSuper && _mapSuper.err ? " (" + _mapSuper.err + ")" : ""));
      if ($("mapAlone").checked) { $("mapAlone").click(); paint(); }
      const B0 = boxes(), top0 = topOf(), tilesOff = tilesN();
      okBoxes = mapStamp("group") === "super" && B0.length >= 1 && B0.every(b => b.members.length >= 2 && b.recipe && b.recipe.kind === "super" && typeof b.recipe.as_of === "number" && b.recipe.window >= 2 && !!b.recipe.res
                && b.members.includes(b.recipe.name) && b.name === tickerOf(b.recipe.name) + " · " + b.members.length + " · since " + b.since && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(b.since));
      const inBoxes = B0.reduce((a, b) => a + b.members.length, 0), distinct = new Set(B0.flatMap(b => b.members)).size === inBoxes;
      const aloneCtl = $("aloneGrp").style.display !== "none" && !$("mapAlone").checked, noAlone = !top0.some(c => c.data.container), legOff = /not drawn/.test($("legClu").textContent);   // THE ALONE CHECKBOX: the grouping's own control, off by default - the sets' names alone are drawn, the legend says the alone are not drawn
      $("mapAlone").click(); paint();                                            // on: the alone names in their container, last
      const topOn = topOf(), aloneBox = topOn.find(c => c.data.container && c.data.name === "alone"), aloneN = aloneBox ? aloneBox.leaves().filter(L => L.data.row).length : 0, tilesOn = tilesN();
      okOnce = tilesOn > 50 && inBoxes + aloneN === tilesOn && distinct && tilesOff === inBoxes && noAlone;   // off: exactly the sets' names; on: every name once, in its set or alone
      okAlone = aloneCtl && legOff && !!aloneBox && topOn.slice(-1)[0] === aloneBox && aloneN > 0;
      $("mapAlone").click(); paint();                                            // off again
      notes.push(B0.length + " sets of " + inBoxes + " names, " + aloneN + " alone; the largest " + (B0[0] ? B0[0].name : "-"));
      notes.push("alone checkbox under the grouping and off=" + aloneCtl + ", the legend says not drawn=" + legOff + ", on draws the container last with " + aloneN + " tiles=" + !!aloneBox);
      const landed1 = await setCur(cur1); paint();
      const B1 = boxes(), day1 = dates[cur1], stood = B0.filter(b => b.since.slice(0, 10) < day1);   // born at or before the earlier moment: it stood there, the same set
      okSame = landed1 && stood.length >= 1 && stood.every(b => B1.some(c => c.since === b.since && c.members.join() === b.members.join()));
      notes.push(stood.length + " of them stood 60 slots earlier (" + day1 + ", " + B1.length + " sets then): the same members and birth there=" + okSame);
      const b0 = B0[0], key = "⌀" + b0.name;
      chartGroupAvg(b0.name, b0.recipe, "suite"); paint();
      const mem = await groupLanded(key, 120000);
      okChart = !!mem && mem.slice().sort().join() === b0.members.join();   // the header's recipe resolves on the server to exactly the box's names
      notes.push("the header's recipe served " + (mem ? mem.length : 0) + " members, the box's own=" + okChart);
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
      $("slider").value = wasS; $("slider").dispatchEvent(new Event("input", { bubbles: true })); flush();
      if (wasR) { setRank(true); }
      Object.assign(_dockOpen, dockWas); panelOpen = panelWas; selectedTicker = tkWas; view = viewWas; _applyView(); paint();   // the stock charted before is charted again (the group-average step's restore)
    }
    log(okCtl && okBoxes && okOnce && okAlone && okSame && okChart, "superclusters: every box a set never apart in any tree of the window so far, fixed across moments, named by its leader, its header charting its recipe, the rest alone",
        "control=" + okCtl + " · boxes=" + okBoxes + " · every name once=" + okOnce + " · alone checkbox=" + okAlone + " · fixed across moments=" + okSame + " · header charts the set=" + okChart + " · " + notes.join(" · "));
  });

  await step("treemap: the tree nests, conserves the universe, collapses by room", async () => {
    const wasG = $("mapGroup").value, wasT = orderIs(), wasE = rankOn();
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }   // the map gets its room (the 2026-08-29 precedent): the collapse law is about ROOM, so the measurement owns the pane; restored after
    panelOpen = false; 
    if (rankOn()) { setRank(false); }
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await mapFrameIs(() => mapStamp("group") === "sector" && $("map").querySelectorAll("g.leaf").length > 50);
    const tk = () => [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(d => d && d.data.row).map(d => d.data.row.s.t);
    const sec = new Set(tk());
    $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); flush(); setOrder("tree"); paint();
    await until(() => mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent) && $("map").querySelectorAll("text.sub-label").length > 0, 400000);   // PASSIVE: the tree is server-computed (disk-cached after the first ask); the land repaints
    paint();
    const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean);
    const tiles = leaves.filter(d => d.data.row), nodeTiles = leaves.filter(d => !d.data.row && d.data.nd);
    const rootD = leaves.length ? leaves[0].ancestors().pop() : null, top = rootD ? (rootD.children || []) : [];
    const shown = new Set(tiles.map(d => d.data.row.s.t));
    const inside = new Set(); for (const d of nodeTiles) { for (const L of d.leaves()) { if (L.data.row && sec.has(L.data.row.s.t)) { inside.add(L.data.row.s.t); } } }
    const twice = [...shown].filter(t => inside.has(t)).length;   // a name is drawn ONCE: as a tile or inside one collapsed mass
    const all = new Set([...shown, ...inside]);
    const eps = 0.51;
    const inBox = (d, a2) => d.x0 >= a2.x0 - eps && d.x1 <= a2.x1 + eps && d.y0 >= a2.y0 - eps && d.y1 <= a2.y1 + eps;
    let nested = true; for (const d of leaves) { for (let a2 = d.parent; a2 && a2.depth >= 1; a2 = a2.parent) { if (!inBox(d, a2)) { nested = false; } } }
    const hdrs = [...$("map").querySelectorAll("text.sector-label, text.sub-label")].map(t => ({ t, d: d3.select(t).datum() })).filter(h => h.d);
    const hdrIn = hdrs.filter(h => h.d.data.nd).every(h => +h.t.getAttribute("x") >= h.d.x0 && +h.t.getAttribute("x") <= h.d.x1 && +h.t.getAttribute("y") >= h.d.y0 && +h.t.getAttribute("y") <= h.d.y1);
    const overWide = hdrs.filter(h => h.t.textContent.trim() && h.t.getComputedTextLength() > (h.d.x1 - h.d.x0) - 7 + 0.5).length;   // THE FIT LAW (2026-09-05: the fit is computed off-DOM now): no header's rendered text is wider than its box's room - the browser's own measurement, once per header, is the judge here
    const fitOk = overWide === 0;
    const collSet = new Set(nodeTiles), underColl = d => { for (let a2 = d.parent; a2; a2 = a2.parent) { if (collSet.has(a2)) { return true; } } return false; };
    const masses = rootD ? rootD.descendants().filter(d => d.data.nd) : [], openM = masses.filter(d => !collSet.has(d) && !underColl(d));
    const openOk = openM.length > 0 && openM.every(d => (d.x1 - d.x0) >= 22 && (d.y1 - d.y0) >= 22);
    const collOk = nodeTiles.every(d => (d.x1 - d.x0) < 22 || (d.y1 - d.y0) < 22);
    const wm = comoveWindow("map"), uSet2 = $("mapUniverse").value, ent = _cmwS.map[_cmwS.key(wm.win, wm.res, wm.b, undefined, uSet2)];
    const held = new Set(); const walk = nd => { for (const t2 of (nd.atoms || [])) { held.add(t2); } for (const c2 of (nd.children || [])) { walk(c2); } }; if (ent && ent.root) { walk(ent.root); }
    const rootAtoms = ent && ent.root ? (ent.root.atoms || []).filter(t2 => sec.has(t2)) : [], notHeld = [...sec].filter(t2 => !held.has(t2));
    const contLeaves = c2 => c2.leaves().filter(L => L.data.row && sec.has(L.data.row.s.t)).length;
    const other = top.find(c2 => c2.data.name === "other"), cont = top.find(c2 => c2.data.name === "not in the tree");
    const otherOk = rootAtoms.length ? (!!other && other.data.scoreV == null && contLeaves(other) === rootAtoms.length) : !other;
    const boxOn = $("mapUnheld").checked, hiddenNow = boxOn ? [] : notHeld;   // the names the tree does not hold (a member on too few of the window's sessions) draw only with their box on; the legend counts them either way
    const conserved = sec.size > 50 && all.size === sec.size - hiddenNow.length && [...sec].every(t => all.has(t) || hiddenNow.includes(t)) && twice === 0;
    const contOk = notHeld.length && boxOn ? (!!cont && cont.data.scoreV == null && contLeaves(cont) === notHeld.length) : !cont;
    const agree = !!ent && !ent.loading && !!ent.root && _mapTree.key === wm.key + "|" + uSet2;
    const rootMasses = top.filter(c2 => c2.data.nd).length, subs = hdrs.filter(h => h.d.depth >= 2).length;
    const fW = winFit($("cmWindow").value || "-126", $("cmWinRes").value || "1D", "ended"), rangeOk = !!fW && fW.lo != null && cursorRange("map").lo >= slotEndingFrom(paneRes("map"), fW.lo);   // the clustering window as the server laid it bounds the cursor
    const leg = $("legClu").textContent, legN = +((leg.match(/(\d+) masses at the root/) || [])[1]), legC = +((leg.match(/(\d+) mass(?:es)? too small to open/) || [, 0])[1]), legH = +((leg.match(/(\d+) names? not in the tree/) || [, 0])[1]);
    const legOk = /^clusters · /.test(leg) && legN === rootMasses && legC === nodeTiles.length && legH === notHeld.length;
    // filtered every g.leaf by its row, and a collapsed mass's tile has none). Through the REAL search box: the object that SHOWS
    // the name pulses - its own tile, or the collapsed mass holding it, said in the status (the pane's "its mass flickers" law).
    const errsP = [], onErrP = e => errsP.push(String(e.message || e.error).slice(0, 80));
    window.addEventListener("error", onErrP);
    const selWasP = selectedTicker, enter = () => $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    const insideL = nodeTiles.length ? nodeTiles[0].leaves().find(L => L.data.row) : null, insideName = insideL ? insideL.data.row.s.t : "";
    let massPulse = !nodeTiles.length, massSaid = !nodeTiles.length;
    if (insideName) {
      $("search").value = insideName; enter(); flush();   // the frame: what was said is on the status line (a view drawn at the frame)
      const g2 = [...$("map").querySelectorAll("g.nodeleaf")].find(g => d3.select(g).datum().leaves().some(L => L.data.row && L.data.row.s.t === insideName));
      massPulse = !!g2 && g2.querySelector("rect").getAttribute("stroke") === "#fff";
      massSaid = new RegExp(tickerOf(insideName) + " sits inside .* collapsed at this pane size").test($("status").textContent);
    }
    const tileName = tiles.length ? tiles[0].data.row.s.t : "";
    $("search").value = tileName; enter();
    const gT = [...$("map").querySelectorAll("g.leaf")].find(g => { const d2 = d3.select(g).datum(); return d2 && d2.data.row && d2.data.row.s.t === tileName; });
    const tilePulse = !!gT && gT.querySelector("rect").getAttribute("stroke") === "#fff";
    window.removeEventListener("error", onErrP);
    $("search").value = ""; selectedTicker = selWasP; 
    const pointOk = !errsP.length && massPulse && massSaid && tilePulse;
    // under the clusters grouping AND when the drawn frame has names not in the tree; unchecked (a REAL click), the container's
    // tiles leave the map and nothing else moves, the legend still counts them and says hidden, a search for one says hidden
    // rather than "not on the map"; re-checked, they return. Under sectors the control does not exist.
    const drawnSet = () => { const d3s = new Set(); for (const g of $("map").querySelectorAll("g.leaf")) { const d2 = d3.select(g).datum(); if (!d2) { continue; } if (d2.data.row) { d3s.add(d2.data.row.s.t); } else { for (const L of d2.leaves()) { if (L.data.row) { d3s.add(L.data.row.s.t); } } } } return d3s; };
    const hasCont = () => [...$("map").querySelectorAll("g.leaf, g.nodeleaf, text.sector-label")].some(el => { const d2 = d3.select(el).datum(); return !!d2 && ((d2.data && d2.data.name === "not in the tree") || (d2.parent && d2.parent.data && d2.parent.data.name === "not in the tree")); });   // the container on the map: its header, its tiles or itself collapsed (2026-10-18: one name not in the tree leaves no room for a header)
    const boxWas = $("mapUnheld").checked, shownWith = $("unheldGrp").style.display !== "none";
    const conjured = notHeld.length ? shownWith : !shownWith;
    let hideOk = true, hiddenSaid = true, searchSaid = true, backOk = true;
    if (notHeld.length) {
      if (!$("mapUnheld").checked) { $("mapUnheld").click(); paint(); }
      $("mapUnheld").click(); paint();                                     // off
      const d0 = drawnSet();
      hideOk = d0.size === sec.size - notHeld.length && notHeld.every(t2 => !d0.has(t2)) && !hasCont() && $("unheldGrp").style.display !== "none";
      hiddenSaid = /not in the tree this window .*hidden by the checkbox/.test($("legClu").textContent);
      $("search").value = notHeld[0]; enter(); flush();
      searchSaid = /hidden by the checkbox/.test($("status").textContent);
      $("search").value = ""; selectedTicker = selWasP; 
      $("mapUnheld").click(); paint();                                     // back on
      const d1 = drawnSet();
      backOk = d1.size === sec.size && hasCont();
    }
    if ($("mapUnheld").checked !== boxWas) { $("mapUnheld").click(); paint(); }
    const boxOk = conjured && hideOk && hiddenSaid && searchSaid && backOk;
    saveView(); let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY)).mapGroup; } catch (e) {}
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "sector" && $("map").querySelectorAll("text.sub-label").length === 0, 8000);
    const off = $("map").querySelectorAll("text.sub-label").length === 0 && $("map").querySelectorAll("g.nodeleaf").length === 0 && tk().length === sec.size && $("unheldGrp").style.display === "none";   // sectors: no sub-masses, no collapsed tiles, every name a tile, and the checkbox does not exist
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush(); setOrder(wasT);
    if (rankOn() !== wasE) { setRank(wasE); }
    Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    log(conserved && nested && hdrIn && openOk && collOk && otherOk && contOk && agree && rootMasses >= 2 && subs >= 1 && rangeOk && legOk && pointOk && boxOk && fitOk && saved === "tree" && off,
        "treemap: the tree nests, conserves the universe, collapses by room",
        rootMasses + " masses at the root, " + subs + " deeper headers · " + tiles.length + " tiles + " + inside.size + " inside " + nodeTiles.length + " collapsed = " + all.size + " of " + sec.size + " (conserved=" + conserved + ")" +
        " · nested=" + nested + " headers inside=" + hdrIn + " fit=" + fitOk + (overWide ? " (" + overWide + " over-wide)" : "") + " · open≥22px=" + openOk + " (" + openM.length + ") collapsed<22px=" + collOk + " · other=" + otherOk + " (" + rootAtoms.length + " loose) · not in the tree=" + contOk + " (" + notHeld.length + ")" +
        " · pane store agrees=" + agree + " · range from " + dates[cursorRange("map").lo] + "=" + rangeOk + " · legend=" + legOk + " · checkbox: conjured=" + conjured + " hide=" + hideOk + " said=" + hiddenSaid + " search=" + searchSaid + " back=" + backOk +
        " · point-at: " + (insideName ? insideName + " inside a collapsed mass → its mass pulses=" + massPulse + " said=" + massSaid : "no collapsed mass to point into") + ", tile " + tileName + " pulses=" + tilePulse + (errsP.length ? " THREW: " + errsP[0] : "") +
        " · saved=" + saved + " · sectors restore=" + off);
  });

  // principles"): the pane's law on the map. The control lives in the clustering-window group (exists only under the clusters
  // grouping). Freeze at a cursor, move the cursor back: the SAME tree stays adopted (its key), every name keeps its top mass,
  // the colours are the new cursor's, the legend says "clusters as of <date> ... FROZEN". "since <date>" is conjured on the
  // colour window while frozen; selecting it bounds the cursor to the session after the freeze, and the colour legend says
  // "since <date> (k sessions)" further on. Unfreeze: the option goes, the cursor's own tree is adopted.
  await step("treemap freeze: the tree stays while the cursor moves, colours follow it, 'since freeze' conjured, unfreeze re-adopts", async () => {
    const wasG = $("mapGroup").value, wasS = $("slider").value, wasF = $("mapFreeze").checked, wasFa = $("mapFreezeAt").value, wasCO = $("colorOffset").value;
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; 
    let notes = [], okCtl = false, okOpt = false, okPin = false, okMem = false, okCol = false, okLeg = false, okRange = false, okSince = false, okGone = false, okBack = false;
    const setCur = async k => { $("slider").value = k; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint(); await until(() => mapStamp("asof") === slotLabel("map", +$("slider").value) && $("map").querySelectorAll("g.leaf").length > 50, 60000); paint(); };
    const member = () => { const m2 = new Map(); for (const g of $("map").querySelectorAll("g.leaf")) { const d2 = d3.select(g).datum(); if (!d2) { continue; } const top2 = d2.ancestors().find(a2 => a2.depth === 1), nm = top2 ? String(top2.data.name || "") : ""; if (d2.data.row) { m2.set(d2.data.row.s.t, nm); } else { for (const L of d2.leaves()) { if (L.data.row) { m2.set(L.data.row.s.t, nm); } } } } return m2; };
    const colSig = () => [...$("map").querySelectorAll("g.leaf rect")].slice(0, 400).map(r => r.getAttribute("fill")).join("");
    try {
      $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      okCtl = $("cmWinGrp").style.display === "none";                     // under sectors the freeze control does not exist (its group is conjured with the clustering window)
      if (wasF) { $("mapFreeze").checked = false; $("mapFreezeAt").value = ""; mapFreezeOption(false, ""); }
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      okCtl = okCtl && $("cmWinGrp").style.display !== "none";
      const last = dates.length - 1, cur0 = last - 10;
      await setCur(cur0);
      await until(() => mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent), 400000); paint();
      const key0 = _mapTree.key, mem0 = member(), sig0 = colSig();
      $("mapFreeze").click(); paint();                                     // REAL click: freeze at the cursor
      okOpt = +$("mapFreezeAt").value === _calT.post[cur0] && [...$("colorOffset").options].some(o => o.value === "freeze" && o.textContent === "since " + dates[cur0]) && $("mapFreezeLbl").textContent === "as of " + dates[cur0];
      const cur1 = cur0 - 5;
      await setCur(cur1);
      okPin = _mapTree.key === key0 && +$("slider").value === cur1;      // the structure stayed at the freeze date while the cursor moved back
      const mem1 = member(); let moved = 0, common = 0; for (const [t2, nm] of mem0) { if (mem1.has(t2)) { common += 1; if (mem1.get(t2) !== nm) { moved += 1; } } }
      okMem = moved === 0 && common >= 0.95 * mem0.size;
      okCol = colSig() !== sig0;                                           // the colours are the new cursor's
      okLeg = /^clusters · as of /.test($("legClu").textContent) && $("legClu").textContent.indexOf(dates[cur0]) >= 0 && /FROZEN/.test($("legClu").textContent);
      notes.push("frozen at " + dates[cur0] + ", cursor to " + dates[cur1] + ": tree key " + (okPin ? "kept" : "CHANGED") + " · " + moved + "/" + common + " names changed mass · colours re-landed=" + okCol + " · legend=" + okLeg);
      $("colorOffset").value = "freeze"; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); paint();   // since freeze: the cursor's legal range starts the session after the freeze
      const r2 = cursorRange("map"); okRange = r2.lo === cur0 + 1 && +$("slider").value >= cur0 + 1;
      await setCur(cur0 + 5);
      await until(() => /since /.test($("legAt").textContent) && $("legAt").style.display !== "none", 60000); paint();
      okSince = new RegExp("since " + dates[cur0] + " \\(5 candles\\)").test($("legAt").textContent) && _mapTree.key === key0;
      notes.push("since freeze: range from " + dates[r2.lo] + "=" + okRange + " · legend '" + $("legAt").textContent.slice(0, 48) + "'=" + okSince);
      $("colorOffset").value = "-21"; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); flush();
      $("mapFreeze").click(); paint();                                     // REAL click: unfreeze
      okGone = ![...$("colorOffset").options].some(o => o.value === "freeze") && $("mapFreezeAt").value === "" && $("mapFreezeLbl").textContent === "";
      await until(() => mapCluGate() === "ready" && _mapTree.key !== key0 && /into the cursor/.test($("legClu").textContent), 180000); paint();
      okBack = _mapTree.key !== key0 && /into the cursor/.test($("legClu").textContent);
      notes.push("unfrozen: option gone=" + okGone + " · the cursor's own tree adopted=" + okBack);
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("colorOffset").value = wasCO === "freeze" ? "-21" : wasCO;
      $("mapFreeze").checked = wasF; $("mapFreezeAt").value = wasFa; mapFreezeOption(wasF, wasFa);
      $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
      $("slider").value = wasS; $("slider").dispatchEvent(new Event("input", { bubbles: true })); flush();
      Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    }
    log(okCtl && okOpt && okPin && okMem && okCol && okLeg && okRange && okSince && okGone && okBack, "treemap freeze: the tree stays while the cursor moves, colours follow it, 'since freeze' conjured, unfreeze re-adopts",
        "control conjured with the clustering window=" + okCtl + " · freeze wrote the date + the option=" + okOpt + " · " + notes.join(" · "));
  });

  // sit by a property of the clustering). All clusters: every circle of the tree as a PEER box holding exactly the atoms it holds
  // directly, no nesting, every name once, containers last. Cluster order (one dropdown under GICS sectors / cluster tree / all
  // clusters, absent under none and ego): "clustering order" = the tree's own order (the server's sibling order in the tree, the
  // tree read depth-first in all clusters, GICS order for sectors); "alphabetical" = by identity name, at the grouping's scope
  // (siblings inside their box in the tree, every box in all clusters). No group's area is ever set by a score: a box is what it
  // contains. The tile toggle: "area" | "equal" (log exists only under area).
  await step("all clusters: every circle a box of its own atoms, every name once; cluster order: the tree's or alphabetical, at the grouping's scope", async () => {
    const wasG = $("mapGroup").value, wasO = orderIs(), wasR = rankOn();
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; 
    const topOf = () => { const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean); const rootD = leaves.length ? leaves[0].ancestors().pop() : null; return rootD ? (rootD.children || []) : []; };
    const nonDec = arr => arr.every((v, k) => k === 0 || v >= arr[k - 1]);
    const alphaOk = names => names.every((v, k) => k === 0 || String(names[k - 1]).localeCompare(String(v)) <= 0);
    let notes = [], okCtl = true, okFlat = false, okOwn = false, okOnce = false, okTreeOrder = false, okAlpha = false, okTreeView = false, okSec = false, okArea = false, okMeasure = false;
    try {
      setRank(false); setOrder("tree"); _chainSlot.clear();   // FIRST SIGHT from a clean slate: chains now persist across windows and rebuilds (content keys, 2026-09-09), so slots given in earlier steps' frames would rightly carry into this one - the law under test is "the tree's order at first sight, then the slot"
      for (const [g, want] of [["none", false], ["ego", false], ["sector", true], ["tree", true], ["flat", true]]) {   // the conjuring law: cluster order exists where there are clusters to place
        $("mapGroup").value = g; $("mapGroup").dispatchEvent(new Event("input")); paint();
        if (($("orderGrp").style.display !== "none") !== want) { okCtl = false; notes.push("order control under " + g + " " + (want ? "missing" : "present")); }
      }
      setRank(true); paint(); const logHid = $("sizeLog").parentElement.style.display === "none"; setRank(false); paint();
      okCtl = okCtl && logHid && $("sizeLog").parentElement.style.display !== "none";   // log exists only under "area"
      $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      const tSec = performance.now(); const secLanded = await mapFrameIs(() => mapStamp("group") === "sector" && $("map").querySelectorAll("g.leaf").length > 50, 60000); notes.push("sector frame landed=" + secLanded + " in " + Math.round(performance.now() - tSec) / 1000 + " s");   // a cold server's first sector frame (its territory scores) took longer than 8 s
      const sec = new Set([...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(d => d && d.data.row).map(d => d.data.row.s.t));
      let top = topOf();
      const gics = top.map(c => GICS_ORDER.indexOf(c.data.name)); okSec = top.length >= 8 && nonDec(gics);   // sectors in GICS order
      setOrder("alpha"); paint(); top = topOf(); okSec = okSec && alphaOk(top.map(c => c.data.name)); setOrder("tree");
      $("mapGroup").value = "flat"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await until(() => mapLanded() && mapCluGate() === "ready" && /^all clusters/.test($("legClu").textContent) && $("map").querySelectorAll("g.leaf").length > 50, 400000); paint();
      const wm = comoveWindow("map"), ent = mapTree().tree;
      const own = {}, walkOrder = []; const walk = (nd, d2) => { if (d2 >= 1) { own[nd.id] = (nd.atoms || []).filter(t2 => sec.has(t2)); if (own[nd.id].length) { walkOrder.push(nd.id); } } for (const c2 of (nd.children || [])) { walk(c2, d2 + 1); } }; if (ent && ent.root) { walk(ent.root, 0); }
      const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean);
      const drawn = new Map(); let dup = 0, deepest = 0;
      for (const d of leaves) { deepest = Math.max(deepest, d.depth); for (const t2 of (d.data.row ? [d.data.row.s.t] : d.leaves().filter(L => L.data.row).map(L => L.data.row.s.t))) { if (drawn.has(t2)) { dup += 1; } drawn.set(t2, 1); } }
      _chainSlot.clear(); paint(); top = topOf();   // clustering order across frames = a lineage's first-seen slot: seed the slots from THIS frame, so the order is the tree's own (the 2026-09-08 fold)
      const boxes = top.filter(c => c.data.own), nodesWithOwn = walkOrder.length;
      let boxOk = 0; for (const c of boxes) { const tiles = c.leaves().filter(L => L.data.row).map(L => L.data.row.s.t).sort().join(); if (tiles === (own[c.data.id] || []).slice().sort().join()) { boxOk += 1; } }
      okFlat = boxes.length === nodesWithOwn && deepest === 2 && top.slice(-1)[0].data.container;   // every circle with atoms of its own is a box, nothing nests, the containers sit last
      okOwn = boxOk === boxes.length;                                              // each box holds exactly its circle's own atoms
      const treeHolds = new Set(); const holds = nd => { for (const t2 of (nd.atoms || [])) { treeHolds.add(t2); } for (const c2 of (nd.children || [])) { holds(c2); } }; if (ent && ent.root) { holds(ent.root); }
      const hiddenNow = $("mapUnheld").checked ? [] : [...sec].filter(t2 => !treeHolds.has(t2));   // the names the tree does not hold draw only with their box on
      okOnce = drawn.size === sec.size - hiddenNow.length && dup === 0 && [...sec].every(t2 => drawn.has(t2) || hiddenNow.includes(t2));   // every name once, the universe conserved
      okTreeOrder = boxes.map(c => c.data.id).join() === walkOrder.join();         // CLUSTERING ORDER: the boxes are the tree read depth-first (at first sight; a lineage then keeps its slot)
      if (!okTreeOrder) { const bo = boxes.map(c => c.data.id); let k = 0; while (k < bo.length && bo[k] === walkOrder[k]) { k += 1; } notes.push("order diverges at " + k + ": boxes " + bo.slice(Math.max(0, k - 1), k + 3).join(",") + " (slots " + boxes.slice(Math.max(0, k - 1), k + 3).map(c => _chainSlot.get(c.data.chain)).join(",") + ") vs walk " + walkOrder.slice(Math.max(0, k - 1), k + 3).join(",")); }
      const bo1 = boxes.map(c => c.data.id).join(); paint(); const bo2 = topOf().filter(c => c.data.own).map(c => c.data.id).join(); if (bo1 !== bo2) { notes.push("a repaint moved the boxes"); }
      okTreeOrder = okTreeOrder && bo2 === walkOrder.join();   // and a repaint keeps it
      okArea = boxes.every(c => c.data.scoreV === undefined);   // a box is what it contains: no score is ever attached to a group (node.value itself is re-weighted by the padding-correction pass after layout, so it is not the law here - the 2026-09-05 lesson)
      setOrder("alpha"); paint(); top = topOf(); okAlpha = alphaOk(top.filter(c => c.data.own).map(c => c.data.name)) && /alphabetical/.test($("legClu").textContent);
      const meanOf = c => { const v = c.leaves().filter(L => L.data.row && L.data.row.sz != null).map(L => L.data.row.sz); return v.length ? d3.mean(v) : -Infinity; };
      const nonInc = arr => arr.every((v, k) => k === 0 || v <= arr[k - 1]);
      setOrder("measure"); paint(); top = topOf();
      okMeasure = nonInc(top.filter(c => c.data.own).map(meanOf)) && / · by /.test($("legClu").textContent);
      setOrder("tree");
      notes.push(boxes.length + " boxes = " + nodesWithOwn + " circles with own atoms · own atoms exact " + boxOk + "/" + boxes.length + " · " + drawn.size + " names once (dup " + dup + ", depth " + deepest + ") · clustering order = the tree read depth-first=" + okTreeOrder + " · alphabetical=" + okAlpha + " · areas = contents=" + okArea);
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await until(() => mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent) && $("map").querySelectorAll("text.sub-label").length > 0, 400000); paint();
      _chainSlot.clear(); paint(); top = topOf(); const rootKids = (ent && ent.root && ent.root.children || []).map(c2 => c2.id);
      const treeIds = top.filter(c => c.data.nd).map(c => c.data.id);
      const treeOrder = treeIds.join() === rootKids.filter(id2 => treeIds.includes(id2)).join();   // the root's masses in the server's order
      const inner = top.find(c => c.data.nd && c.children && c.children.length > 1 && c.children.some(k => k.data.flat));
      setOrder("alpha"); paint(); const top2 = topOf(); const treeAlpha = alphaOk(top2.filter(c => c.data.nd).map(c => c.data.name)); setOrder("tree"); paint();
      setOrder("measure"); paint(); const top3 = topOf();   // in the cluster tree, siblings inside each box sit by their means, the root's masses too
      const treeMeasure = nonInc(top3.filter(c => c.data.nd).map(meanOf)) && top3.filter(c => c.data.nd && c.children).every(c => nonInc(c.children.filter(k => k.data.nd && !k.data.flat && !k.data.container).map(meanOf)));
      okMeasure = okMeasure && treeMeasure; setOrder("tree"); paint();
      okTreeView = treeOrder && treeAlpha && /clustering order/.test($("legClu").textContent) && (!inner || inner.children.slice(-1)[0].data.flat === true);
      notes.push("cluster tree: the server's order=" + treeOrder + ", alphabetical=" + treeAlpha + " · sectors: GICS order then alphabetical=" + okSec);
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      setOrder(wasO); setRank(wasR); _follow = null;
      $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
      Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    }
    log(okCtl && okFlat && okOwn && okOnce && okTreeOrder && okAlpha && okArea && okTreeView && okSec && okMeasure,
        "all clusters: every circle a box of its own atoms, every name once; cluster order: the tree's or alphabetical, at the grouping's scope",
        "controls conjured=" + okCtl + " · measure order (means, largest first; siblings in the tree)=" + okMeasure + " · " + notes.join(" · "));
  });

  // the previously shown window's node keeps that name while the bearer is still inside, else its leader (the largest market cap
  // at the cursor); a newborn is named by its leader; the registry fixes a window's names at first arrival. Chains give places
  // (the continuity order), events give marks (✦ born, ⑂ split, ⋈ merged), follow outlines a chain across frames. Asserts: every
  // all-clusters box is named by one of its own atoms and by the served own name and carries a chain; mass headers = the served
  // all name, inside the box; the pane's rings; hover says the lineage; the legend says continuity; names ignore the step; across
  // one weekly step the kept chains keep their names (unless the bearer left) and their relative slots, newborns wear ✦, and the
  // followed chain is outlined or reported lost.
  await step("cluster names by continuity: kept across a step while the bearer stays, chains keep their slot, marks and follow", async () => {
    const wasG = $("mapGroup").value, wasU = $("mapUniverse").value, wasCm = _dockOpen.comove, wasCU = $("cmUniverse").value, wasRes = $("mapCurRes").value;
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; 
    let notes = [], okFlat = false, okTree = false, okPane = false, okHover = false, okLeg = false, okStep = false, okCont2 = false;
    try {
      $("mapUniverse").value = "sp500"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("mapGroup").value = "flat"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      $("mapCurRes").value = "1W"; $("mapCurRes").dispatchEvent(new Event("input", { bubbles: true })); flush(); await until(() => _slots[slotKey("1W")], 20000);   // the unit a press moves by: one week
      for (let w8 = 0; w8 < 8; w8++) { click($("back")); }   // eight weeks back first: the frame stepped INTO must be one this page has not named yet (names are fixed at first arrival - a frame first seen at the live edge keeps its leaders' names), and from the live edge nothing lies ahead
      paint();
      await until(() => mapCluGate() === "ready" && /^all clusters/.test($("legClu").textContent), 120000); paint();
      const topOf = () => { const lv = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean); const rootD = lv.length ? lv[0].ancestors().pop() : null; return rootD ? rootD.children : []; };
      const idsOf = e0 => { const s0 = new Set(); const w0 = nd => { s0.add(nd.id); for (const c2 of (nd.children || [])) { w0(c2); } }; if (e0 && e0.root) { w0(e0.root); } return s0; };
      const drawnIs = e0 => { const ids = idsOf(e0), tb = topOf(); return !!e0 && tb.length > 10 && tb.every(c => ids.has(c.data.id)); };   // THE DRAWN BOXES ARE THE ADOPTED TREE'S (2026-10-27): the paint coalesces, so right after a land the DOM can still show the frame before while mapTree() already answers the new one - read together, a box was judged against a registry it was not drawn from (84 boxes named...=false once; a TypeError once)
      await until(() => { paint(); const mt0 = mapTree(); return !!mt0 && drawnIs(mt0.tree); }, 60000);
      const wm = comoveWindow("map"), ent = mapTree().tree;   // the map's own adopted entry (it carries the prev it was matched against)
      const own = {}; const walk = (nd, d2) => { if (d2 >= 1) { own[nd.id] = nd.atoms || []; } for (const c2 of (nd.children || [])) { walk(c2, d2 + 1); } }; if (ent && ent.root) { walk(ent.root, 0); }
      const boxes = topOf().filter(c => c.data.own);
      okFlat = !!(ent && ent.names) && boxes.length > 10 && boxes.every(c => _cmwMembers(c.data.nd).includes(c.data.name) && ent.names[c.data.id] && c.data.name === ent.names[c.data.id].name && !!c.data.chain) && new Set(Object.values(ent.names).map(r => r.name)).size === Object.keys(ent.names).length;   // A CIRCLE HAS ONE NAME: the registry's, one of its members, on no other circle
      const hov = boxes.length ? cluHover(boxes[0].data.nd, ent) : "";
      okHover = /lineage since \d{4}-\d{2}-\d{2}/.test(hov);
      okLeg = /names: by continuity/.test($("legClu").textContent);
      const names0 = boxes.map(c => c.data.id + "=" + c.data.name).join();
      $("mapCurRes").value = [...$("mapCurRes").options].find(o => o.value !== wasRes).value; $("mapCurRes").dispatchEvent(new Event("input", { bubbles: true })); paint();
      okStep = topOf().filter(c => c.data.own).map(c => c.data.id + "=" + c.data.name).join() === names0;   // the scrub unit is not an input to a name (the moment stays)
      $("mapCurRes").value = wasRes; $("mapCurRes").dispatchEvent(new Event("input", { bubbles: true })); paint();
      const flatBad = boxes.filter(c => !(_cmwMembers(c.data.nd).includes(c.data.name) && ent.names[c.data.id] && c.data.name === ent.names[c.data.id].name && !!c.data.chain)).slice(0, 4).map(c => c.data.id + ":" + c.data.name + (_cmwMembers(c.data.nd).includes(c.data.name) ? "" : " not a member") + (ent.names[c.data.id] ? (c.data.name === ent.names[c.data.id].name ? "" : " registry " + ent.names[c.data.id].name) : " no registry entry") + (c.data.chain ? "" : " no chain"));   // which law each failing box breaks (a bare false is undiagnosable, 2026-10-26)
      notes.push(boxes.length + " boxes named by the registry's name, no name on two=" + okFlat + (flatBad.length ? " (failing: " + flatBad.join("; ") + ")" : "") + " · hover '" + hov.slice(0, 50) + "' · step-independent=" + okStep);
      // CONTINUITY across one weekly step: the boxes matched to the previous frame keep their name and chain; under the continuity
      // order a kept lineage keeps its slot; FOLLOW outlines the followed chain on the next frame too
      const chains0 = new Map(boxes.map(c => [c.data.chain, c.data.name]));
      const slot0 = topOf().filter(c => c.data.own).map(c => c.data.chain);
      _follow = { nodeId: boxes[0].data.id, b: wm.b, name: boxes[0].data.name }; paint();
      const okFollow0 = !!$("map").querySelector("rect.followbox") && /following /.test($("status").textContent);
      click($("fwd")); paint();                     // one week on
      await until(() => mapCluGate() === "ready" && /^all clusters/.test($("legClu").textContent) && comoveWindow("map").b > wm.b && /^\d+ stocks/.test($("status").textContent), 120000); paint();
      await until(() => { paint(); const mt1 = mapTree(); return !!mt1 && mt1.b > wm.b && drawnIs(mt1.tree); }, 60000);   // the next frame's boxes drawn from the next frame's tree (the same race, one week on)
      const ent2 = mapTree().tree, boxes2 = topOf().filter(c => c.data.own);
      const kept = boxes2.filter(c => chains0.has(c.data.chain));
      const stayed = c => _cmwMembers(c.data.nd).includes(chains0.get(c.data.chain)) && !Object.values(ent2.names).some(r => r.name === chains0.get(c.data.chain) && r.chain !== c.data.chain);   // the old bearer is still a member in THIS frame and no other circle bears it
      const reshaped = c => { const ev = cluEvent(c.data.nd, ent2); return !!(ev && (ev.split || ev.merged)); };   // a lineage reshaped this frame (a fragment born out of its predecessor, or predecessors merged) is named anew by the server's rule
      const renamed = kept.filter(c => c.data.name !== chains0.get(c.data.chain) && stayed(c) && !reshaped(c));   // a kept lineage renamed while its bearer stayed and nothing reshaped it: the law broken
      const okCont = !!(ent2 && ent2.events) && kept.length > boxes2.length / 2 && renamed.length === 0;
      if (renamed.length) { notes.push("renamed with the bearer inside (frames b0=" + wm.b + " b1=" + comoveWindow("map").b + ", set " + $("mapUniverse").value + ", win " + wm.win + " " + wm.res + "): " + renamed.slice(0, 6).map(c => chains0.get(c.data.chain) + "->" + c.data.name + "@" + c.data.id + "[own " + ((c.data.nd && c.data.nd.atoms) || []).length + ", lineage parent " + ((ent2.lineage || {})[c.data.id]) + " named " + ((ent.names[(ent2.lineage || {})[c.data.id]] || {}).own) + "]").join(" ")); }   // a kept chain keeps its name unless the bearer left (then the registry re-named it, by the rule)
      const slot1 = boxes2.map(c => c.data.chain).filter(ch => chains0.has(ch));
      const okSlots = slot1.join() === slot0.filter(ch => slot1.includes(ch)).join();   // the kept lineages sit in the same relative order
      const marks = boxes2.filter(c => c.data.mark).length, born = boxes2.filter(c => cluEvent(c.data.nd, ent2) && !cluEvent(c.data.nd, ent2).prev).length;
      const okMarks = boxes2.every(c => { const ev = cluEvent(c.data.nd, ent2); return ev && ((!ev.prev) === (c.data.mark === "\u2726")); });   // a newborn wears ✦ and only a newborn
      const okFollow1 = (!!$("map").querySelector("rect.followbox") && /following /.test($("status").textContent)) || /LOST this frame/.test($("status").textContent);
      _follow = null; click($("back")); paint();
      notes.push("continuity: " + kept.length + " of " + boxes2.length + " boxes kept their chain, names kept=" + okCont + " · slots kept=" + okSlots + " · marks " + marks + " (born " + born + ") consistent=" + okMarks + " · follow outlined=" + (okFollow0 && okFollow1));
      okCont2 = okCont && okSlots && okMarks && okFollow0 && okFollow1;
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await until(() => mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent), 120000); paint();
      const masses = topOf().filter(c => c.data.nd), entT = mapTree().tree;   // the entry adopted NOW (the step back re-fetched frame 0 against its neighbour; the registry's names are the same)
      okTree = masses.length > 3 && masses.every(c => entT.names[c.data.id] && c.data.name === entT.names[c.data.id].name && _cmwMembers(c.data.nd).includes(c.data.name));   // a mass header = the served all name, and the bearer is a MEMBER of the mass (it may sit in a sub-circle collapsed at this pane size, so membership, not the drawn leaves, is the law)
      notes.push(masses.length + " mass headers = the circle's one name, inside their box=" + okTree);
      if (!wasCm) { click($("dockComove")); paint(); }
      $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input")); paint();
      const t1 = spent();
      while (spent() - t1 < 120000) { flush(); const tr = _cmw && _cmw.tree; if (tr && tr.names && paneVis.value && paneVis.value.rings.length) { okPane = paneVis.value.rings.filter(r => r.it.nd && r.it.nd !== tr.root).every(r => tr.names[r.vid] && r.nm === tr.names[r.vid].name); break; } await new Promise(r => setTimeout(r, 500)); }
      notes.push("pane rings carry the circle's one name for their window=" + okPane);
    } catch (e3) { notes.push("THREW: " + (e3 && e3.message || e3)); }
    finally {
      if (_dockOpen.comove !== wasCm) { click($("dockComove")); }
      $("cmUniverse").value = wasCU; $("cmUniverse").dispatchEvent(new Event("input")); flush();
      $("mapUniverse").value = wasU; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
      $("mapCurRes").value = wasRes; $("mapCurRes").dispatchEvent(new Event("input", { bubbles: true })); flush();
      Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    }
    log(okFlat && okTree && okPane && okHover && okLeg && okStep && okCont2, "cluster names by continuity: kept across a step while the bearer stays, chains keep their slot, marks and follow", notes.join(" · ") + " · legend=" + okLeg);
  });

  // by its composite return, no atom dots; the header says so; switching back to circle only brings the dots back.
  await step("solid circles: every circle filled by its return, no atom dots", async () => {
    const wasCm = _dockOpen.comove, wasMode = $("cmNode").value;
    let ok = false, note = "";
    try {
      if (!wasCm) { click($("dockComove")); paint(); }
      $("cmNode").value = "solid"; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const t1 = spent(); let rings = [], dots = 0, filled = 0, valueless = 0;
      while (spent() - t1 < 120000) { flush(); rings = [...$("comovemap").querySelectorAll("circle.wring")]; dots = $("comovemap").querySelectorAll("circle.wnode").length; filled = rings.filter(r => { const f = r.getAttribute("fill") || ""; return /^(#|rgb\()/.test(f) && f !== "#3a3f47" && !/rgba\(90,100,115/.test(f); }).length; const cc = paneVis.value ? _cmwColor(paneVis.value.ids) : { loading: true }; valueless = cc.loading || !cc.vals ? 0 : rings.filter(r => { const d = r.__data__ || {}, vid = d.vid || d.id; return (r.getAttribute("fill") || "") === "#3a3f47" && (vid in cc.vals) && cc.vals[vid] == null; }).length; if (rings.length > 3 && filled + valueless === rings.length && paneVis.value && paneVis.value.mode === "solid" && !cc.loading) { break; } /* a real return colour on every circle, or the channel's own null for it (a composite needs >= 2 priced contributors every day of the window: a member under the liquidity floor on one day is a gap - HP and RIG in {HAL, HP, RIG} at 2020-08-03) - never the #3a3f47 placeholder of a colour still loading */ await new Promise(r => setTimeout(r, 400)); }
      const hdr = ($("comovemap").querySelector("text.cmvhdr") || { textContent: "" }).textContent;
      ok = rings.length > 3 && filled + valueless === rings.length && dots === 0 && /circles filled by their return, holding \d+ names/.test(hdr);
      note = rings.length + " circles, " + filled + " filled, " + valueless + " valueless (the channel served null), " + dots + " atom dots · header '" + hdr.slice(0, 70) + "'";
      $("cmNode").value = "ring"; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); paint(); flush();
      const back = await until(() => $("comovemap").querySelectorAll("circle.wnode").length > 10, 120000);   // the frame lands when its atoms' colours do (the frame law): waited for, as the solid frame was
      ok = ok && back; note += " · circle only brings the dots back=" + back;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("cmNode").value = wasMode; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); flush(); if (_dockOpen.comove !== wasCm) { click($("dockComove")); } paint(); }
    log(ok, "solid circles: every circle filled by its return, no atom dots", note);
  });

  // none of the treemap's inputs (members, derive, gderive, world, wderive) and must not put a bar on the status line; opening the
  // dock again asks for them.
  await step("a closed treemap asks for nothing: no metric, membership, score or tree request on a step", async () => {
    const wasMap = _dockOpen.map, wasCm = _dockOpen.comove, sl = +$("slider").value;
    let ok = false, note = "";
    try {
      if (_dockOpen.comove) { click($("dockComove")); }
      if (_dockOpen.map) { click($("dockMap")); }
      paint(); await new Promise(r => setTimeout(r, 400));
      const n0 = performance.getEntriesByType("resource").length;
      thumb("slider", Math.max(0, sl - 47)); paint();   // a fresh cursor: every input of a shown treemap would be a new fetch
      await new Promise(r => setTimeout(r, 1500));
      const asked = performance.getEntriesByType("resource").slice(n0).map(e => e.name.replace(/^.*?:\/\/[^/]+/, "")).filter(u => /^\/(members|derive|gderive|world|wderive)\b/.test(u) && !/name=(rankrows|marketrows|offexrows)/.test(u));   // the List's own rows are the List's business, not the treemap's
      const bar = mapJobsN() > 0 || /·\s*\d+s\b/.test($("status").textContent) || !!$("status").querySelector(".bar");
      click($("dockMap")); paint();
      const reopened = await until(() => performance.getEntriesByType("resource").slice(n0).some(e => /\/derive\?|\/members\?/.test(e.name)) || /^\d+ stocks/.test($("status").textContent), 15000);
      ok = asked.length === 0 && !bar && reopened;
      note = "closed: " + asked.length + " treemap requests" + (asked.length ? " (" + asked.slice(0, 3).join(", ") + ")" : "") + ", bar=" + bar + " · reopened asks again=" + reopened;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { thumb("slider", sl); if (_dockOpen.map !== wasMap) { click($("dockMap")); } if (_dockOpen.comove !== wasCm) { click($("dockComove")); } paint(); }
    log(ok, "a closed treemap asks for nothing: no metric, membership, score or tree request on a step", note);
  });

  // second later): with nothing painted and nothing held, a tree whose colours are in flight shows the wait line alone - never a
  // grey structure. The paint reads paneGate, the play loop's own readiness.
  await step("the pane's first frame holds until its colours land: the wait line, never a grey structure", async () => {
    const wasCm = _dockOpen.comove, wasWin = $("cmColorWin").value, wasNode = $("cmNode").value;
    let ok = false, note = "";
    try {
      if (!wasCm) { click($("dockComove")); paint(); }
      $("cmNode").value = "solid"; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); paint();   // solid: every circle wears a colour, so a grey structure is unmistakable
      await until(() => paneFrameReady(), 120000); flush();   // a complete frame first (the tree and its colours)
      d3.select($("comovemap")).selectAll("*").remove(); _cmvShown = null;   // the page's first frame: nothing painted, nothing held
      const fresh = wasWin === "-126" ? "-63" : "-126";                     // a colour key this page has not fetched: the tree is ready, the colours are in flight
      $("cmColorWin").value = fresh; $("cmColorWin").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const hdr0 = ($("comovemap").querySelector("text.cmvhdr") || { textContent: "" }).textContent;   // read SYNCHRONOUSLY: the hold is written by the paint itself
      const rings0 = $("comovemap").querySelectorAll("circle.wring").length;
      const t1 = spent(); let greyFrames = 0, samples = 0;
      while (spent() - t1 < 60000) {
        const rings = [...$("comovemap").querySelectorAll("circle.wring")];
        samples += 1;
        if (rings.length && rings.every(r => (r.getAttribute("fill") || "") === "#3a3f47")) { greyFrames += 1; }
        const h = ($("comovemap").querySelector("text.cmvhdr") || { textContent: "" }).textContent;
        if (rings.length > 3 && !/⏳/.test(h)) { break; }
        await new Promise(r => setTimeout(r, 40));
      }
      const landed = $("comovemap").querySelectorAll("circle.wring").length;
      ok = rings0 === 0 && /⏳ computing returns/.test(hdr0) && greyFrames === 0 && landed > 3;
      note = "at the paint: " + rings0 + " circles, header '" + hdr0.slice(0, 48) + "' · " + samples + " samples, all-grey frames " + greyFrames + " · landed " + landed + " circles in " + (spent() - t1) + " ms";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("cmColorWin").value = wasWin; $("cmColorWin").dispatchEvent(new Event("change", { bubbles: true })); flush(); $("cmNode").value = wasNode; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); flush(); if (_dockOpen.comove !== wasCm) { click($("dockComove")); } paint(); }
    log(ok, "the pane's first frame holds until its colours land: the wait line, never a grey structure", note);
  });
  // it, a study of two steps of the pane's own clock on the S&P 500 - each frame landed and named by its window's end, matched by the
  // server against the frame before it (its lineage's moment), its continuing masses' displacement measured; the pane as it was after.
  await step("the continuity study runs: two steps of the clustering pane's own clock, each frame named by its window's end and matched by the server against the frame before it, its continuing masses measured, the pane restored", async () => {
    let ok = false, note = "";
    const curWas = _cur.pane, uniWas = $("cmUniverse").value, nodeWas = $("cmNode").value, openWas = _dockOpen.comove;
    try {
      if (!window.__study) { await new Promise((res, rej) => { const sc = document.createElement("script"); sc.src = "study.js?v=" + Date.now(); sc.onload = res; sc.onerror = () => rej(new Error("study.js did not load")); document.body.appendChild(sc); }); }
      const rec = await __study.run(2, { universe: "sp500", timeout: 300000 });
      const restored = _cur.pane === curWas && $("cmUniverse").value === uniWas && $("cmNode").value === nodeWas && _dockOpen.comove === openWas;
      const framed = rec.frames.length === 3 && rec.frames.every((f, i) => typeof f.b === "number" && (i === 0 || f.b > rec.frames[i - 1].b));
      ok = !rec.err && framed && rec.steps.length === 2 && !!rec.summary && rec.summary.masses.n > 0 && restored;
      note = (rec.err ? "error: " + rec.err : __study.brief(rec)) + " · frames " + rec.frames.map(f => f.at).join(" -> ") + " · the pane restored " + restored + " · " + rec.secs + " s";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, "the continuity study runs: two steps of the clustering pane's own clock, each frame named by its window's end and matched by the server against the frame before it, its continuing masses measured, the pane restored", note);
  });


  // visible box (masses at every depth; every box under all clusters) wears the mean of its members' colour values through the
  // metric's own scale, children after parents; the control is conjured only for clustering groupings (GICS untouched).
  await step("cluster tile: solid colour fills every box by its members' mean, no member tiles, children over parents, conjured only for clusterings", async () => {
    const wasG = $("mapGroup").value, wasT = $("clusterTile").value, wasMap = _dockOpen.map, wasCm = _dockOpen.comove;
    let ok = false, note = "";
    try {
      if (_dockOpen.comove) { click($("dockComove")); }
      if (!_dockOpen.map) { click($("dockMap")); }
      $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      const hiddenUnderSectors = $("clusterTileGrp").style.display === "none";
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await until(() => /^\d+ stocks/.test($("status").textContent) && $("map").querySelectorAll("g.leaf").length > 10 && $("clusterTileGrp").style.display !== "none" && /clusters/.test($("legClu").textContent), 400000); paint();
      const leavesBefore = $("map").querySelectorAll("g.leaf").length;
      $("clusterTile").value = "solid"; $("clusterTile").dispatchEvent(new Event("input")); paint();
      await until(() => window.__solidTiles && window.__solidTiles.boxes > 0 && $("map").querySelectorAll("g.solidbox").length === window.__solidTiles.boxes, 60000); paint();
      const st = window.__solidTiles, rects = [...$("map").querySelectorAll("g.solidbox rect.solidfill")];
      const leavesSolid = $("map").querySelectorAll("g.leaf").length;
      const fillsOk = rects.length === st.boxes && rects.every((r, k) => r.getAttribute("fill") === st.fills[k].fill) && st.fills.every(f => (f.mean == null) === (f.fill === "#3a3f47"));
      const valued = st.fills.filter(f => f.mean != null).length;
      let orderOk = true; { const ds = [...$("map").querySelectorAll("g.solidbox")].map(g => g.__data__); for (let k = 1; k < ds.length; k++) { if (ds[k].depth < ds[k - 1].depth) { orderOk = false; } } }
      const deeper = st.fills.filter(f => f.depth >= 2).length;
      const g1 = [...$("map").querySelectorAll("g.solidbox")].find(g => g.__data__ && g.__data__.depth === 1 && g.__data__.leaves().some(L => L.data && L.data.row && L.data.row.cl != null));   // the mean law on one box, recomputed from the rows the map holds
      let lawOk = false, lawNote = "no box";
      if (g1) { const d = g1.__data__, vals = d.leaves().filter(L => L.data && L.data.row && L.data.row.cl != null && isFinite(L.data.row.cl)).map(L => L.data.row.cl); const m = d3.mean(vals); const f = st.fills.find(x => x.id === (d.data.id || d.data.name)); lawOk = !!f && Math.abs(f.mean - m) < 1e-12; lawNote = (d.data.name || "?") + ": mean of " + vals.length + " members " + (100 * m).toFixed(2) + "% · the box's " + (f ? (100 * f.mean).toFixed(2) + "%" : "?"); }
      const gOpen = [...$("map").querySelectorAll("g.solidbox")].find(g => g.__data__ && !g.__data__.data.container && g.__data__.children && g.__data__.children.length > 1 && !g.querySelector("text") && !!g.querySelector("rect.solidbg"));   // an open, headed box: its fill must be exactly its members' footprint, below the header strip (the page draws the solidbg for an open box alone - a collapsed box too narrow for its header has no text either, and the first such box in the frame is the data's to choose: found 2026-10-27, NFLX 13 px wide)
      let footOk = false, footNote = "no open box";
      if (gOpen) { const d = gOpen.__data__, r = gOpen.querySelector("rect.solidfill"); let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity; for (const c2 of d.children) { x0 = Math.min(x0, c2.x0); y0 = Math.min(y0, c2.y0); x1 = Math.max(x1, c2.x1); y1 = Math.max(y1, c2.y1); } footOk = Math.abs(+r.getAttribute("width") - (x1 - x0)) < 1e-6 && Math.abs(+r.getAttribute("height") - (y1 - y0)) < 1e-6 && Math.abs(+r.getAttribute("y") - (y0 - d.y0)) < 1e-6 && (y0 - d.y0) > 0 && !!gOpen.querySelector("rect.solidbg"); footNote = (d.data.name || "?") + ": fill " + Math.round(+r.getAttribute("width")) + "x" + Math.round(+r.getAttribute("height")) + " = its members' footprint, header strip " + Math.round(y0 - d.y0) + "px kept dark"; }
      $("mapGroup").value = "flat"; $("mapGroup").dispatchEvent(new Event("input")); paint();   // all clusters, solid: every box one tile, the "other" container included
      await until(() => window.__solidTiles && window.__solidTiles.boxes > 0 && $("map").querySelectorAll("g.solidbox").length === window.__solidTiles.boxes && /all clusters/.test($("legClu").textContent), 400000); paint();
      const flatBoxes = window.__solidTiles.boxes, flatLeaves = $("map").querySelectorAll("g.leaf").length;
      const otherG = [...$("map").querySelectorAll("g.solidbox")].find(g => g.__data__ && g.__data__.data.container), otherOk = !otherG || !!otherG.querySelector("rect.solidfill");   // the "other" container is a box like any other: one tile, never a black hole
      ok = hiddenUnderSectors && leavesBefore > 10 && leavesSolid === 0 && fillsOk && orderOk && deeper > 0 && valued > 3 && lawOk && footOk && flatBoxes > 3 && flatLeaves === 0 && otherOk;
      note = "hidden under GICS=" + hiddenUnderSectors + " · tree: " + leavesBefore + " member tiles -> " + leavesSolid + " · " + st.boxes + " solid boxes (" + valued + " valued, " + deeper + " nested), fills=" + fillsOk + ", children after parents=" + orderOk + " · " + lawNote + " · " + footNote + " · all clusters: " + flatBoxes + " boxes, " + flatLeaves + " member tiles, other filled=" + otherOk;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("clusterTile").value = wasT; $("clusterTile").dispatchEvent(new Event("input")); flush(); $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush(); if (_dockOpen.map !== wasMap) { click($("dockMap")); } if (_dockOpen.comove !== wasCm) { click($("dockComove")); } paint(); }
    log(ok, "cluster tile: solid colour fills every box by its members' mean, no member tiles, children over parents, conjured only for clusterings", note);
  });

  // pick's note wrapped the header bar, the map's canvas shrank by a row, the next full render re-laid the tiles into it and the
  // note's expiry moved them back). Rigged: a status line far longer than the header is wide; real: the search's own note.
  await step("status line: one line always - the header and the map's canvas keep their size whatever the frame says, so a search moves no tile", async () => {
    const wasG = $("mapGroup").value, dockWas = { ..._dockOpen }, selWas = selectedTicker, tileWas = $("tileWindow").value;
    let ok = false, note = "";
    try {
      for (const dk of Object.keys(_dockOpen)) { _dockOpen[dk] = dk === "map"; } selectedTicker = null;   // the treemap showing, the chart closed, nothing pinned (a pin would chart again on the next render): the pick's no-chart note
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      await until(() => mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent) && $("map").querySelectorAll("g.leaf").length > 50, 400000); paint();
      const bar0 = $("bar").clientHeight, h0 = $("map").clientHeight, w0 = $("map").clientWidth;

      say("a status line far longer than the header is wide " + "x ".repeat(600)); flush();   // said: the status line's view draws it, its title the whole of it
      const rigOk = $("bar").clientHeight === bar0 && $("map").clientHeight === h0 && $("status").title === $("status").textContent;
      say(""); flush();
      const snap = () => { const m = new Map(); for (const g of $("map").querySelectorAll("g.leaf")) { const d2 = d3.select(g).datum(); if (d2 && d2.data.row) { m.set(d2.data.row.s.t, [d2.x0, d2.y0, d2.x1, d2.y1].map(Math.round).join()); } } return m; };
      const s0 = snap(); const tk = [...s0.keys()][0], M0 = treemapShown.value, F0 = mapFrame.value, B0 = { ..._mapBox };   // what the picture was drawn from: a move names what changed
      $("search").value = tk; $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      await new Promise(r => setTimeout(r, 150));                       // the naming pass says its words after the layout
      const bar1 = $("bar").clientHeight, h1 = $("map").clientHeight, said = /chart NOT opened/.test($("status").textContent);
      const readF = "status@read: '" + $("status").textContent.slice(0, 90) + "' owned=" + mapJobsN() + " mapWait=" + _mapWaitSince + " note=" + !!_note + " mayOpen=" + chartMayOpen() + " docks=" + Object.keys(_dockOpen).filter(k => _dockOpen[k]).join("/") + " sel=" + selectedTicker + " tile=" + mapTileOf(tk).sel.size();   // forensics (2026-09-28): the line as it was read, and who held the pen
      paint();                                                          // the next full render: no tile may move
      const s1 = snap(); let moved = 0; for (const [t2, p] of s0) { if (s1.get(t2) !== p) { moved += 1; } }
      const M1 = treemapShown.value, F1 = mapFrame.value, why = moved ? " · moved because: frame " + (F0 && F1 ? Object.keys(F1).filter(k => !same(F0[k], F1[k])).join(",") || "same" : "?") + ", model " + (M0 === M1 ? "same" : Object.keys(M1 || {}).filter(k => !same(M0 && M0[k], M1[k])).join(",")) + ", box " + (B0.w === _mapBox.w && B0.h === _mapBox.h ? "same" : B0.w + "x" + B0.h + " -> " + _mapBox.w + "x" + _mapBox.h) : "";
      ok = rigOk && bar1 === bar0 && h1 === h0 && $("map").clientWidth === w0 && said && moved === 0;
      note = "rigged 600-word line: header " + bar0 + "px, canvas " + h0 + "px kept=" + rigOk + " · search " + tk + ": note said=" + said + ", header " + bar1 + "px, canvas " + h1 + "px, tiles moved on the next render " + moved + why + " · " + readF;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("search").value = ""; selectedTicker = selWas; $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush(); if ($("tileWindow").value !== tileWas) { $("tileWindow").value = tileWas; $("tileWindow").dispatchEvent(new Event("change")); flush(); } Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "status line: one line always - the header and the map's canvas keep their size whatever the frame says, so a search moves no tile", note);
  });

  // add handler floored every parameter at 2, a law for periods in bars applied to a threshold; the box said "thr %" under x ATR).
  await step("chip add: the swing family keeps its threshold - k = 1 x ATR stays 1, 1.5 % stays 1.5, 1 x wiggle stays 1, an empty box takes the server's default, the box names the unit", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    const unitTxt = () => { const u = $("indUnit"); return u.options[u.selectedIndex] ? u.options[u.selectedIndex].textContent : ""; };   // what the unit dropdown shows for the chosen unit
    let ok = false, note = "";
    try {
      $("indType").value = "swings"; $("indType").dispatchEvent(new Event("change")); flush(); $("indInput").value = "hl"; $("indInput").dispatchEvent(new Event("change")); flush();
      $("indUnit").value = "atr"; $("indUnit").dispatchEvent(new Event("change")); flush();
      const lblAtr = $("indPeriodLbl").textContent;
      $("indPeriod").value = "1"; $("indAdd").click();
      const d1 = activeInds[activeInds.length - 1];
      $("indUnit").value = "pct"; $("indUnit").dispatchEvent(new Event("change")); flush();
      const lblPct = $("indPeriodLbl").textContent;
      $("indPeriod").value = "1.5"; $("indAdd").click();
      const d2 = activeInds[activeInds.length - 1];
      $("indUnit").value = "atr"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = ""; $("indAdd").click();
      const d3 = activeInds[activeInds.length - 1];
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush();
      const lblWig = $("indPeriodLbl").textContent;
      $("indPeriod").value = "1"; $("indAdd").click();
      const d4 = activeInds[activeInds.length - 1];
      ok = activeInds.length === n0 + 4 && d1.key === "swings" && d1.unit === "atr" && d1.period === 1 && indSpec(d1, 0, 10) === "swingsatr:1"
        && d2.unit !== "atr" && d2.period === 1.5 && indSpec(d2, 0, 10) === "swings:1.5" && d3.unit === "atr" && d3.period === 2
        && d4.unit === "wig" && d4.period === 1 && indSpec(d4, 0, 10) === "swingswig:1" && /1\u00d7wiggle/.test(indLabel(d4))
        && /1\u00d7ATR/.test(indLabel(d1)) && /1\.5%/.test(indLabel(d2)) && lblAtr === "k" && lblPct === "thr" && lblWig === "k" && unitTxt() === "\u00d7wiggle";   // THE UNIT COMES FIRST (b20a5f5): the dropdown names it (\u00d7ATR / \u00d7wiggle / %), the box carries only its letter - k on a unit, thr on a percent
      note = "added " + (activeInds.length - n0) + ": " + [d1, d2, d3, d4].map(indLabel).join(" · ") + " · specs " + [indSpec(d1, 0, 10), indSpec(d2, 0, 10), indSpec(d3, 0, 10), indSpec(d4, 0, 10)].join(",") + " · box labels " + lblAtr + " / " + lblPct + " / " + lblWig;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "chip add: the swing family keeps its threshold - k = 1 x ATR stays 1, 1.5 % stays 1.5, 1 x wiggle stays 1, an empty box takes the server's default, the box names the unit", note);
  });

  // chip at its unit and k brings one; the spec composes entry + swing unit + stop + stop unit; the server answers the state and the level.
  await step("swing readers: the stop conjures with a reader, its boxes with the stop; a reader brings its swings chip; the spec composes and the server answers with the state and the stop", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indType").value = "swings"; $("indType").dispatchEvent(new Event("change")); flush(); $("indInput").value = "hl"; $("indInput").dispatchEvent(new Event("change")); flush();
      const stopHiddenUnderSwings = $("indStop").style.display === "none";
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush(); await stExec();
      const stopShown = $("indStop").style.display !== "none", boxesHiddenUnderNone = $("indStopK").style.display === "none" && $("indStopBars").style.display === "none";
      $("indStop").value = "trail"; $("indStop").dispatchEvent(new Event("change")); flush(); await execCtl();
      const distShown = $("indStopK").style.display !== "none" && $("indStopUnit").style.display !== "none" && $("indStopBars").style.display === "none";
      $("indStop").value = "time"; $("indStop").dispatchEvent(new Event("change")); flush();
      const barsShown = $("indStopBars").style.display !== "none" && $("indStopK").style.display === "none";
      $("indStop").value = "trail"; $("indStop").dispatchEvent(new Event("change")); flush(); await execCtl();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indStopUnit").value = "atr"; $("indStopUnit").dispatchEvent(new Event("change")); flush(); $("indStopK").value = "1.5";
      const swingsBefore = activeInds.filter(x => x.key === "swings" && x.unit === "wig" && x.period === 2).length;
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn");
      const brought = activeInds.filter(x => x.key === "swings" && x.unit === "wig" && x.period === 2).length === swingsBefore + 1;
      const spec = d ? indSpec(d, 0, 10) : "";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json());
      const cols = r && r.cols ? Object.keys(r.cols) : [];
      const answered = cols.includes(spec + ":sig") && cols.includes(spec + ":stop") && !!(r.meta && r.meta[spec] && r.meta[spec].stop === "trail");
      ok = stopHiddenUnderSwings && stopShown && boxesHiddenUnderNone && distShown && barsShown && !!d && spec === "swturnwigtrailatr:2,1.5~xnext_open/resting/replaced" && /swing turn 2\u00d7wiggle on highs and lows · trailing 1\.5\u00d7ATR/.test(indLabel(d)) && brought && answered;
      note = "stop conjured under a reader=" + stopShown + " (hidden under swings=" + stopHiddenUnderSwings + ") · boxes: none->" + boxesHiddenUnderNone + " trailing->" + distShown + " time->" + barsShown + " · chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + " · swings chip brought=" + brought + " · server answered=" + answered + " (" + cols.length + " cols)";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indStop").value = ""; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "swing readers: the stop conjures with a reader, its boxes with the stop; a reader brings its swings chip; the spec composes and the server answers with the state and the stop", note);
  });

  // saying why; the rule is the server's (library/execution.panel); the chart draws the engine's run (library/engine_chart.py).
  const EXEC_STEP = "the execution: only the choices that apply are asked - the closes fix the buy and the exits at the next open, greyed; options the other choices rule out are greyed; the trailing stop's form only with a trailing stop; the unclear minute greyed saying why where it cannot happen, asked where it can; a strategy is not added until what applies is chosen; the spec and the label carry only that; the chart draws the engine's run";
  await step(EXEC_STEP, async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    const was = ["indInput", "indEntry", "indExit", "indUnclear", "indStopForm", "indStop", "indStopUnit", "indStopK"].map(id => [id, $(id).value]), reWas = $("indReenter").checked;
    const uText = () => $("indUnclear").selectedOptions[0] ? $("indUnclear").selectedOptions[0].textContent : "";
    let ok = false, note = "";
    try {
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      const inputShown = $("indInput").style.display !== "none";
      for (const id of ["indEntry", "indExit", "indUnclear", "indStopForm"]) { $(id).value = ""; }
      $("indInput").value = "cl"; await execCtl();
      const closesFixed = ["indEntry", "indExit"].every(id => $(id).disabled && $(id).value === "next_open") && $("indUnclear").disabled && uText() === "unclear minute: cannot happen - no exit rests at a level";
      $("indInput").value = "hl"; $("indEntry").value = ""; $("indExit").value = "";
      $("indReenter").checked = false;
      $("indStop").value = "trail"; $("indStop").dispatchEvent(new Event("change")); flush(); await execCtl();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2"; $("indStopUnit").value = "wig"; $("indStopK").value = "0.5";
      await execCtl();
      const freed = !$("indEntry").disabled && !$("indExit").disabled && $("indEntry").value === "" && $("indStopForm").style.display !== "none";
      const waits = $("indUnclear").disabled && uText() === "unclear minute: depends on the choices before it";
      $("indAdd").click();
      const refused = activeInds.length === n0 && $("indDecides").textContent === "choose the entry, the exits, the trailing stop's form first";
      $("indEntry").value = "next_open"; await execCtl();
      const noCloseExit = [...$("indExit").options].find(o => o.value === "at_close").disabled === true && [...$("indExit").options].find(o => o.value === "resting").disabled === false;
      $("indExit").value = "next_open"; await execCtl();
      const noIbkr = [...$("indStopForm").options].find(o => o.value === "trailing").disabled === true;
      $("indExit").value = "resting"; $("indStopForm").value = "replaced"; await execCtl();
      const flagshipClear = $("indUnclear").disabled && uText() === "unclear minute: cannot happen - the buy fills at an open or a close, never inside a minute, and no stop trails";
      $("indEntry").value = "resting"; $("indStopForm").value = "trailing"; await execCtl();
      const asks = !$("indUnclear").disabled && $("indUnclear").value === "" && $("indDecides").textContent === "decides at each candle's close, on the whole candle";
      $("indAdd").click();
      const refused2 = activeInds.length === n0 && $("indDecides").textContent === "choose the unclear minute first";
      $("indUnclear").value = "hit"; await execCtl();
      $("indAdd").click();
      $("indEntry").value = "next_open"; $("indStopForm").value = "replaced"; await execCtl();
      $("indAdd").click();
      const ds = activeInds.slice(n0).filter(x => x.key === "swturn"), d = ds[0], d2 = ds[1];
      const spec = d ? indSpec(d, 0, 10) : "", spec2 = d2 ? indSpec(d2, 0, 10) : "";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D" + winQ("2025-06-02", "2026-09-30") + "&ind=" + encodeURIComponent(spec) + "," + encodeURIComponent(spec2)).then(x => x.json());
      const m = (r.meta || {})[spec] || {}, rects = (r.rects || {})[spec] || [], m2 = (r.meta || {})[spec2] || {};
      ok = inputShown && closesFixed && freed && waits && refused && noCloseExit && noIbkr && flagshipClear && asks && refused2
        && spec === "swturnwigtrailwig:2,0.5~xresting/resting/trailing/hit" && /resting buy · exits resting · IBKR trailing stop · unclear minute: stop hit/.test(indLabel(d))
        && spec2 === "swturnwigtrailwig:2,0.5~xnext_open/resting/replaced" && /buy at the next open · exits resting · stop replaced at each decision/.test(indLabel(d2)) && !/unclear/.test(indLabel(d2))
        && m.engine === true && m.reads === "decides at each candle's close, on the whole candle" && !m.error && rects.length > 0 && m2.engine === true && !m2.error;
      note = "input=" + inputShown + " closesFixed=" + closesFixed + " freed=" + freed + " waits=" + waits + " refused=" + refused + " noCloseExit=" + noCloseExit + " noIbkr=" + noIbkr + " flagshipClear=" + flagshipClear + " asks=" + asks + " refused2=" + refused2
        + " · specs " + spec + " / " + spec2 + " · labels '" + (d ? indLabel(d) : "?") + "' / '" + (d2 ? indLabel(d2) : "?") + "' · engine=" + m.engine + "/" + m2.engine + " reads '" + m.reads + "' errors=" + m.error + "/" + m2.error + " trades " + rects.length + " · unclear says '" + uText() + "' decides '" + $("indDecides").textContent + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); was.forEach(([id, v]) => { $(id).value = v; }); $("indReenter").checked = reWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, EXEC_STEP, note);
  });

  // ends, so a strategy on it acts at the next open. AND ONE CANDLE DEFINITION: the chart's candles are the engine's at every size (cut from
  // the open), so a strategy's trades sit one bar after the turns of the swings it reads - the 2026-10-01 1h case drew 1 trade for 18 turns.
  const followsTurns = (rects, marks) => {
    const ups = new Set(marks.filter(x => x.dir === "up").map(x => x.t)), downs = new Set(marks.filter(x => x.dir === "down").map(x => x.t));
    const closed = rects.filter(x => x.why !== "open");
    return { n: closed.length, ok: closed.length > 2 && closed.every(x => (x.a <= 0 || ups.has(x.a - 1)) && (x.b <= 0 || downs.has(x.b - 1))) };   // a turn before the chart's first candle has no mark on it: a run starts at the series' first candle (2026-10-11)
  };
  const VW_STEP = "the VWAP input: the add row offers swings read: VWAP; on it the buy and the exits are fixed at the next open (greyed) and no unclear minute can happen; the spec carries vw, the labels say on VWAP; the chart draws the swings on each candle's VWAP and the strategy's engine run, every trade one bar after its swing's turn";
  await step(VW_STEP, async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    const was = ["indInput", "indEntry", "indExit", "indUnclear", "indStopForm", "indStop", "indStopUnit", "indStopK"].map(id => [id, $(id).value]), reWas = $("indReenter").checked;
    let ok = false, note = "";
    try {
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      const offered = [...$("indInput").options].some(o => o.value === "vw" && /VWAP/.test(o.textContent));
      $("indReenter").checked = false;
      $("indStop").value = ""; $("indStop").dispatchEvent(new Event("change")); flush();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indInput").value = "vw"; await execCtl();
      const fixed = ["indEntry", "indExit"].every(id => $(id).disabled && $(id).value === "next_open") && $("indUnclear").disabled;
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn"), sw = activeInds.slice(n0).find(x => x.key === "swings");
      const spec = d ? indSpec(d, 0, 10) : "", specW = sw ? indSpec(sw, 0, 10) : "";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D" + winQ("2025-06-02", "2026-09-30") + "&ind=" + encodeURIComponent(spec) + "," + encodeURIComponent(specW)).then(x => x.json());
      const m = (r.meta || {})[spec] || {}, mw = (r.meta || {})[specW] || {}, f = followsTurns((r.rects || {})[spec] || [], (r.marks || {})[specW] || []);
      ok = offered && fixed && spec === "swturnvwwig:2~xnext_open/next_open" && specW === "swingsvwwig:2" && /on VWAP/.test(indLabel(d)) && /on VWAP/.test(indLabel(sw))
        && m.engine === true && m.vwap === true && mw.vwap === true && !m.error && !mw.error && m.thrLast === mw.thrLast && f.ok;
      note = "offered=" + offered + " fixed=" + fixed + " specs " + spec + " / " + specW + " · labels '" + (d ? indLabel(d) : "?") + "' / '" + (sw ? indLabel(sw) : "?") + "' · engine=" + m.engine + " vwap=" + m.vwap + "/" + mw.vwap
        + " errors=" + m.error + "/" + mw.error + " turn size " + m.thrLast + " = " + mw.thrLast + " · " + f.n + " closed trades, each one bar after its turn=" + f.ok;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); was.forEach(([id, v]) => { $(id).value = v; }); $("indReenter").checked = reWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, VW_STEP, note);
  });

  const VIEW_STEP = "the VWAP view: the view dropdown offers VWAP beside the closes; it draws the price as one line of each candle's own VWAP - the served candles' vw, the number the swings read - and the closes view the closes; the indicator list has no bar VWAP any more";
  await step(VIEW_STEP, async () => {
    const was = $("viewMode").value;
    let ok = false, note = "";
    try {
      const offered = [...$("viewMode").options].some(o => o.value === "vwap" && o.textContent === "VWAP");
      const gone = ![...$("indType").options].some(o => o.value === "vwap");
      const shown = await until(() => _shownBv && _shownBv.n > 10, 20000);
      $("viewMode").value = "vwap"; $("viewMode").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const asV = $("priceChart").getAttribute("data-price"), bodies = $("priceChart").querySelectorAll("rect").length;
      const bv = _shownBv, vwOk = !!bv && bv.vw.length === bv.n && bv.vw.some(v => v != null) && bv.vw.some((v, k) => v != null && Math.abs(v - bv.c[k]) > 1e-9);
      $("viewMode").value = "line"; $("viewMode").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const asC = $("priceChart").getAttribute("data-price");
      ok = offered && gone && shown && asV === "vwap" && asC === "closes" && vwOk;
      note = "offered=" + offered + " indicator gone=" + gone + " chart=" + (bv && bv.t) + " " + (bv && bv.res) + " · VWAP view drew '" + asV + "' (" + bodies + " rects), closes view drew '" + asC + "' · the candles carry their own VWAP, not the close=" + vwOk;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("viewMode").value = was; $("viewMode").dispatchEvent(new Event("change", { bubbles: true })); paint(); }
    log(ok, VIEW_STEP, note);
  });

  const WIN_STEP = "the wiggle's window: the window box exists only with a wiggle unit (the turn size's and the stop's, each its own), its number only while checked; a strategy with a 63-candle turn size and a 20-candle trailing stop composes wig63 / trailwig20, says 2x wiggle(63) and trailing 0.5x wiggle(20), brings swings at the same window; the server draws both with the same turn size";
  await step(WIN_STEP, async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    const was = ["indInput", "indEntry", "indExit", "indUnclear", "indStopForm", "indStop", "indStopUnit", "indStopK", "indWin", "indStopWin"].map(id => [id, $(id).value]), reWas = $("indReenter").checked, wOn = $("indWinOn").checked, swOn = $("indStopWinOn").checked;
    const vis = id => $(id).style.display !== "none";
    let ok = false, note = "";
    try {
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      $("indReenter").checked = false; $("indWinOn").checked = false; $("indStopWinOn").checked = false;
      $("indUnit").value = "atr"; $("indUnit").dispatchEvent(new Event("change")); flush();
      const hiddenAtr = !vis("indWinLbl");
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush();
      const shownWig = vis("indWinLbl") && !vis("indWin");
      $("indWinOn").checked = true; $("indWinOn").dispatchEvent(new Event("change")); flush();
      const numShown = vis("indWin");
      $("indWin").value = "63"; $("indPeriod").value = "2";
      $("indStop").value = "trail"; $("indStop").dispatchEvent(new Event("change")); flush();
      $("indStopUnit").value = "atr"; $("indStopUnit").dispatchEvent(new Event("change")); flush();
      const stopHiddenAtr = !vis("indStopWinLbl");
      $("indStopUnit").value = "wig"; $("indStopUnit").dispatchEvent(new Event("change")); flush();
      $("indStopWinOn").checked = true; $("indStopWinOn").dispatchEvent(new Event("change")); flush();
      const stopShown = vis("indStopWinLbl") && vis("indStopWin");
      $("indStopWin").value = "20"; $("indStopK").value = "0.5";
      await stExec();
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn"), sw = activeInds.slice(n0).find(x => x.key === "swings");
      const spec = d ? indSpec(d, 0, 10) : "", specW = sw ? indSpec(sw, 0, 10) : "";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D" + winQ("2024-06-03", "2026-09-30") + "&ind=" + encodeURIComponent(spec) + "," + encodeURIComponent(specW)).then(x => x.json());
      const m = (r.meta || {})[spec] || {}, mw = (r.meta || {})[specW] || {};
      ok = hiddenAtr && shownWig && numShown && stopHiddenAtr && stopShown && spec === "swturnwig63trailwig20:2,0.5~xnext_open/resting/replaced" && specW === "swingswig63:2"
        && /2\u00d7wiggle\(63\)/.test(indLabel(d)) && /trailing 0\.5\u00d7wiggle\(20\)/.test(indLabel(d)) && /2\u00d7wiggle\(63\)/.test(indLabel(sw))
        && m.engine === true && !m.error && !mw.error && m.thrLast != null && m.thrLast === mw.thrLast;
      note = "hidden under ATR=" + hiddenAtr + " shown under wiggle=" + shownWig + " number when checked=" + numShown + " stop: hidden under ATR=" + stopHiddenAtr + " shown=" + stopShown
        + " · specs " + spec + " / " + specW + " · labels '" + (d ? indLabel(d) : "?") + "' / '" + (sw ? indLabel(sw) : "?") + "' · turn size " + m.thrLast + " = " + mw.thrLast + " errors " + m.error + "/" + mw.error;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); was.forEach(([id, v]) => { $(id).value = v; }); $("indReenter").checked = reWas; $("indWinOn").checked = wOn; $("indStopWinOn").checked = swOn; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, WIN_STEP, note);
  });

  const ROW_STEP = "the add row reads as one sentence: ONE picker - indicators and strategies in two groups - then what is picked's own settings, then on / candles, then + add; a strategy picked after an indicator and an indicator picked again add what is picked";
  await step(ROW_STEP, async () => {
    const typeWas = $("indType").value, inputWas = $("indInput").value, n0 = activeInds.length;
    const before = (a, b) => !!($(a).compareDocumentPosition($(b)) & Node.DOCUMENT_POSITION_FOLLOWING);   // a comes before b in the row
    let ok = false, note = "";
    try {
      const groups = [...$("indType").querySelectorAll("optgroup")].map(g => g.label + ":" + g.querySelectorAll("option").length).join(" ");
      const grouped = /^indicators:\d+ strategies:3( saved:[1-9]\d*)?( saved mixes:[1-9]\d*)?$/.test(groups) && !document.getElementById("stratType");   // indicators, strategies, and the saved ones and saved mixes when there are any (2026-10-15; a saved mix loads from the add row, 2026-11-04)
      $("indType").value = "swings"; $("indType").dispatchEvent(new Event("change")); flush();
      const ind = before("indType", "indInput") && before("indPeriod", "indOn") && before("indOn", "indSres") && before("indSres", "indAdd") && $("indInput").style.display !== "none" && $("indOn").style.display !== "none";
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      const str = before("indType", "indEntry") && before("indStop", "indOn") && before("indOn", "indAdd") && $("indEntry").style.display !== "none";
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const addedRule = activeInds.length === n0 + 1 && activeInds[activeInds.length - 1].key === "rule";
      _ruleEdId = null; flush();
      $("indType").value = "swings"; $("indType").dispatchEvent(new Event("change")); flush(); $("indInput").value = [...$("indInput").options].find(o => o.value).value; $("indAdd").click();
      const addedSwings = activeInds.length === n0 + 2 && activeInds[activeInds.length - 1].key === "swings";
      ok = grouped && ind && str && addedRule && addedSwings;
      note = "one picker (" + groups + ")=" + grouped + " · an indicator: its settings, then on / candles, then + add=" + ind + " · a strategy likewise=" + str + " · a rule added=" + addedRule + " · then swings picked and added (not the rule again)=" + addedSwings + (addedSwings ? "" : " [n0 " + n0 + " now " + activeInds.length + ": " + activeInds.slice(-3).map(d => d.key + (d.auto ? "*" : "")).join(",") + " · strategy " + $("strategy").value + "]");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); _ruleEdId = null; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); $("indInput").value = inputWas; flush(); }
    log(ok, ROW_STEP, note);
  });

  const CUT_STEP = "one candle definition: the chart's hour candles are cut from the open (09:30-10:30 ... 15:30-16:00, each carrying its start and end); on them a strategy's trades sit one bar after the turns of the swings it reads - on the closes and on the VWAP - with the same turn size";
  await step(CUT_STEP, async () => {
    let ok = false, note = "";
    try {
      const wallHM = ms => new Date(ms).toLocaleTimeString("en-US", { timeZone: "America/New_York", hour12: false, hour: "2-digit", minute: "2-digit" });
      const cd = await fetch("/candles?ticker=" + encodeURIComponent(ID.NVDA) + "&res=1h" + winQ("2026-08-03", "2026-08-04") + "").then(x => x.json());
      const cs = cd.candles || cd;
      const cut = cs.length === 14 && wallHM(cs[0].t) === "09:30" && wallHM(cs[0].tEnd) === "10:30" && wallHM(cs[6].t) === "15:30" && wallHM(cs[6].tEnd) === "16:00";
      const res = [];
      for (const [S, W] of [["swturnclwig:2~xnext_open/next_open", "swingsclwig:2"], ["swturnvwwig:2~xnext_open/next_open", "swingsvwwig:2"]]) {
        const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.NVDA) + "&res=1h" + winQ("2026-08-03", "2026-09-30") + "&ind=" + encodeURIComponent(S) + "," + encodeURIComponent(W)).then(x => x.json());
        const m = (r.meta || {})[S] || {}, mw = (r.meta || {})[W] || {}, f = followsTurns((r.rects || {})[S] || [], (r.marks || {})[W] || []);
        res.push({ S, ok: !m.error && !mw.error && m.thrLast === mw.thrLast && f.ok, n: f.n, thr: [m.thrLast, mw.thrLast], err: m.error || mw.error });
      }
      ok = cut && res.every(x => x.ok);
      note = "cut=" + cut + " (" + cs.slice(0, 7).map(c => wallHM(c.t) + "-" + wallHM(c.tEnd)).join(", ") + ") · " + res.map(x => x.S + ": " + x.n + " closed trades, follows=" + x.ok + " turn " + x.thr.join(" = ") + (x.err ? " ERR " + x.err : "")).join(" · ");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, CUT_STEP, note);
  });

  // bidirectional = long after an up-turn, short after a down-turn; the served series is the POSITION (+1 / 0 / -1); the rects say
  // their side and carry the trade's gain (a short gains when the price falls); a short box is hatched.
  await step("swing readers: the side select conjures with a reader; bidirectional composes into the spec and the label; the server answers a position of both sides with long and short rects, a short's gain the fall; the short boxes are hatched on the chart", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value, sideWas = $("indSide").value, tkWas = selectedTicker, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      $("indType").value = "swings"; $("indType").dispatchEvent(new Event("change")); flush(); $("indInput").value = "hl"; $("indInput").dispatchEvent(new Event("change")); flush();
      const sideHiddenUnderSwings = $("indSide").style.display === "none";
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush(); await stExec();
      const sideShown = $("indSide").style.display !== "none";
      $("indSide").value = "both"; $("indStop").value = ""; $("indStop").dispatchEvent(new Event("change")); flush();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn"), spec = d ? indSpec(d, 0, 10) : "";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json());
      const sig = (r.cols || {})[spec + ":sig"] || [], rects = (r.rects || {})[spec] || [];
      const vals = new Set(sig.filter(v => v != null)), sides = new Set(rects.map(x => x.side));
      const gainOk = rects.every(x => x.pct == null || Math.abs(x.pct - (x.side === "short" ? (1 - x.p1 / x.p0) : (x.p1 / x.p0 - 1)) * 100) < 1e-6);
      const alternate = rects.every((x, i2) => i2 === 0 || x.side !== rects[i2 - 1].side) && rects.every((x, i2) => i2 === 0 || x.a === rects[i2 - 1].b + 1);   // bidirectional under the law (2026-09-30): the sides alternate and every rect opens at the open of the candle after the last one's exit (the turn that ended one side is the other side's trigger; its entry is the next open)
      paint();
      const hatched = await until(() => document.querySelector("#priceChart rect[fill^='url(#hatch-']"), 60000);
      ok = sideHiddenUnderSwings && sideShown && !!d && d.side === "both" && spec === "swturnbothwig:2~xnext_open/resting" && /swing turn 2\u00d7wiggle on highs and lows · bidirectional/.test(indLabel(d)) && vals.has(1) && vals.has(-1) && sides.has("long") && sides.has("short") && gainOk && alternate && hatched;
      note = "side conjured under a reader=" + sideShown + " (hidden under swings=" + sideHiddenUnderSwings + ") · chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + " · position values " + [...vals].join(",") + " · " + rects.length + " rects, sides " + [...sides].join(",") + ", gains right=" + gainOk + ", alternating and contiguous=" + alternate + " · short boxes hatched=" + hatched;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indSide").value = sideWas; $("indStop").value = ""; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "swing readers: the side select conjures with a reader; bidirectional composes into the spec and the label; the server answers a position of both sides with long and short rects, a short's gain the fall; the short boxes are hatched on the chart", note);
  });

  // restored on load, the indicator's boxes re-conjured for the restored choice.
  await step("the add row reopens as left: indicator, unit, k, stop and side ride with the saved layout and re-conjure on load; the unit comes before the number", async () => {
    const ids = ["indType", "indUnit", "indPeriod", "indStop", "indStopUnit", "indStopK", "indSide"], was = {};
    for (const id of ids) { was[id] = $(id).type === "checkbox" ? $(id).checked : $(id).value; }
    let ok = false, note = "";
    try {
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush(); await stExec();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "1.5";
      $("indStop").value = "trail"; $("indStop").dispatchEvent(new Event("change")); flush(); await execCtl(); $("indStopUnit").value = "pct"; $("indStopK").value = "4";
      $("indSide").value = "both";
      saveView();
      $("indType").value = "atr"; $("indType").dispatchEvent(new Event("change")); flush();   // what a fresh page shows before the layout lands: the first option, its boxes
      $("indPeriod").value = "20"; $("indStop").value = ""; $("indSide").value = "";
      const blank = $("indType").value === "atr" && $("indStop").style.display === "none";
      loadView();
      const got = { type: $("indType").value, unit: $("indUnit").value, k: $("indPeriod").value, stop: $("indStop").value, su: $("indStopUnit").value, sk: $("indStopK").value, side: $("indSide").value };
      const conjured = $("indStop").style.display !== "none" && $("indStopK").style.display !== "none" && $("indPeriodLbl").textContent === "k" && $("indUnit").compareDocumentPosition($("indPeriod")) === Node.DOCUMENT_POSITION_FOLLOWING;
      ok = blank && got.type === "swturn" && got.unit === "wig" && got.k === "1.5" && got.stop === "trail" && got.su === "pct" && got.sk === "4" && got.side === "both" && conjured;
      note = "reset to atr first=" + blank + " · after load: " + JSON.stringify(got) + " · boxes conjured for it=" + conjured;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally {
      for (const id of ids) { if ($(id).type === "checkbox") { $(id).checked = was[id]; } else { $(id).value = was[id]; } }
      $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = was.indUnit; $("indPeriod").value = was.indPeriod; swingStopCtl(); saveView();
    }
    log(ok, "the add row reopens as left: indicator, unit, k, stop and side ride with the saved layout and re-conjure on load; the unit comes before the number", note);
  });

  // A second window of the page (a tab of its own) is driven on its own controls and reloads hidden while this page - another tab -
  // has saved its own view since (the saved view is every tab's, the newest written): it comes back as itself. Its life is counted by the
  // server before and after.
  await step("a tab that reloads comes back as it left - hidden, while another tab saved its own view since: its view, the strategy's own chip hidden as it was hidden, the stack at the chart it was at, the strategy editor open with the name typed in its box, a mix's unsaved draft - and one life on the server before and after (the move to the current release is such a reload)", async () => {
    const NAME = "suite · a name typed, not saved", MIX = "suite · a mix not saved";
    let ok = false, note = "", P = null;
    const lives = () => fetch("/landing?do=page", { method: "POST" }).then(r => r.json()).then(j => j.lives);
    try {
      const l0 = await lives();
      P = window.open("/index.html?v=" + Date.now(), "orchard_tab_rig");
      const booted = () => { try { return P.document.readyState === "complete" && !!P._life && P.viewStood() && !Object.keys(P.eval("taskLayer()").tasks).length; } catch (e) { return false; } };
      if (!await until(booted, 120000)) { throw new Error("the second window did not boot"); }
      const l1 = await lives();
      const $P = id => P.document.getElementById(id), fire = (el, type) => { el.dispatchEvent(new P.Event(type, { bubbles: true })); P.flush(); };
      $P("chartLog").click(); P.flush();
      $P("indType").value = "rule"; fire($P("indType"), "change"); $P("indAdd").click(); P.flush();
      const d = P.activeInds[P.activeInds.length - 1];
      if (!d || d.key !== "rule") { throw new Error("no strategy chip was added: " + (d && d.key)); }
      const pencil = [...$P("indChips").querySelectorAll(".ce")].find(e => P.activeInds[+e.dataset.idx] === d);
      if (!pencil) { throw new Error("the chip has no pencil"); }
      const openedByAdd = P._ruleEdId === d.id;
      if (!openedByAdd) { pencil.click(); P.flush(); }                   // its editor open: the add opens it, else its pencil does
      if (!await until(() => !!$P("ruleEd").querySelector('[data-f="savename"]'), 10000)) { throw new Error("the editor did not open"); }
      const box = $P("ruleEd").querySelector('[data-f="savename"]'); box.value = NAME; fire(box, "input");
      $P("strategy").value = "mix:"; fire($P("strategy"), "change");     // a new mix, named and not saved
      if (!await until(() => { P.flush(); return !!$P("mixEd").querySelector('[data-mf="name"]'); }, 10000)) { throw new Error("the mix editor did not open"); }
      const mn = $P("mixEd").querySelector('[data-mf="name"]'); mn.value = MIX; fire(mn, "change");
      const own = P.activeInds.find(c => c.auto && c.key === "trades"), ownChip = own && [...$P("indChips").querySelectorAll(".chip")].find(e => P.activeInds[+e.dataset.idx] === own);
      if (!ownChip) { throw new Error("the strategy brought no trades chip"); }
      ownChip.click(); P.flush();
      if (!own.hide) { throw new Error("the click did not hide the strategy's chip"); }
      $P("sectorsBtn").click(); P.flush();                               // the stack, scrolled to a chart well down it
      if (!await until(() => { P.flush(); const M = P.eval("chartListModel.value"); return !!M && M.ranked && $P("stockBody").querySelectorAll(".cpane").length >= 12; }, 60000)) { throw new Error("the stack did not rank"); }
      const room = $P("stockRoom"), at = [...$P("stockBody").querySelectorAll(".cpane")][5];
      room.scrollTop += at.getBoundingClientRect().top - room.getBoundingClientRect().top + 23; P.flush();
      const read = () => JSON.parse(JSON.stringify({ view: P.viewOf(), drafts: P.draftsOf(), place: P.roomPlace() }));
      let last = "", since = Date.now();
      if (!await until(() => { const j = JSON.stringify(read()); if (j !== last) { last = j; since = Date.now(); } return booted() && Date.now() - since > 1500; }, 60000)) { throw new Error("the window's view did not settle"); }
      const before = read();
      for (const [k, v] of [["visibilityState", "hidden"], ["hidden", true]]) { Object.defineProperty(P.document, k, { configurable: true, get: () => v }); }   // its tab hidden, as the move finds it (a headless tab is never hidden)
      saveView();
      const doc0 = P.document;
      P.location.reload();
      if (!await until(() => P.document !== doc0 && booted(), 120000)) { throw new Error("the window did not come back"); }
      const shows = () => { const b2 = $P("ruleEd").querySelector('[data-f="savename"]'), m2 = $P("mixEd").querySelector('[data-mf="name"]'); return !!b2 && b2.value === NAME && $P("ruleEd").style.display !== "none" && !!m2 && m2.value === MIX && $P("chartLog").checked === before.view.chartLog; };
      const differ = () => { const a = read(); return Object.keys(before.view).filter(k => JSON.stringify(before.view[k]) !== JSON.stringify(a.view[k])).concat(JSON.stringify(before.drafts) === JSON.stringify(a.drafts) ? [] : ["(the drafts)"], JSON.stringify(before.place) === JSON.stringify(a.place) ? [] : ["(the place " + JSON.stringify(before.place) + " -> " + JSON.stringify(a.place) + ")"]); };
      const same = await until(() => { P.flush(); return shows() && !differ().length; }, 60000);
      const l2 = await lives(), diff = differ(), seen = shows(), af = read();
      P.close(); P = null;
      let l3 = await lives();
      for (let i = 0; i < 50 && l3 !== l0; i++) { await new Promise(r => setTimeout(r, 100)); l3 = await lives(); }   // its life ends with the window
      ok = same && l1 === l0 + 1 && l2 === l0 + 1 && l3 === l0 && !!before.place && before.place.t != null && before.place.off > 0 && before.drafts.ruleEd === d.id && before.drafts.saveName[d.id] === NAME && before.drafts.mixEd && before.drafts.mixEd.name === MIX;
      note = "the same after the reload=" + same + (same ? "" : " (differs: " + diff.map(k => k + " " + JSON.stringify(before.view[k] === undefined ? before.drafts : before.view[k]).slice(0, 160) + " -> " + JSON.stringify(af.view[k] === undefined ? af.drafts : af.view[k]).slice(0, 160)).join("; ") + "; a person sees the name and the mix " + seen + ")") + " · lives " + [l0, l1, l2, l3].join(" -> ") + " · before: at " + JSON.stringify(before.place) + ", the strategy's chip hidden " + !!(before.view.activeInds.find(c => c.auto && c.key === "trades") || {}).hide + ", editor " + before.drafts.ruleEd + "/" + d.id + ", typed " + JSON.stringify(before.drafts.saveName[d.id]) + ", mix " + JSON.stringify(before.drafts.mixEd && before.drafts.mixEd.name);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { if (P) { try { P.close(); } catch (e) {} } }
    log(ok, "a tab that reloads comes back as it left - hidden, while another tab saved its own view since: its view, the strategy's own chip hidden as it was hidden, the stack at the chart it was at, the strategy editor open with the name typed in its box, a mix's unsaved draft - and one life on the server before and after (the move to the current release is such a reload)", note);
  });
  // stood at the last ended candle - its first pass was laid at the kept data's end, which stood in for the edge until /edge landed, and a
  // need holding at that pass was not told when its last ask ended). A second window, its store watched from before its life is written: a
  // synchronous effect records what is known at the very write. Then the move (a reload with the tab's record), watched the same way.
  await step("a page knows its live edge before its life: each cursor following the edge has its first pass at the top of its range with the edge known, and after a move it comes back following, standing at the edge - the treemap, the clustering pane, the List", async () => {
    let ok = false, note = "", P = null;
    const kinds = ["map", "pane", "rank"], curWas = { ..._cur };
    const turn = () => new Promise(r => setTimeout(r, 0));
    const by = async (f, ms) => { for (const t0 = Date.now(); Date.now() - t0 < ms; await new Promise(r => setTimeout(r, 50))) { try { if (f()) { return true; } } catch (e) {} } return false; };   // a wait by the clock: asks that never stop flying end it too
    const watch = async doc0 => {                  // the window's new document: its store watched before its life is written
      let at = null;
      for (const t0 = Date.now(); Date.now() - t0 < 60000 && at == null; await turn()) {
        try { if (P.document !== doc0 && P.location.pathname === "/index.html") { at = P.eval("typeof S === 'object' && typeof paneRangeT === 'function' ? (S._life == null ? 'before' : 'after') : null"); } } catch (e) {}
      }
      if (at !== "before") { throw new Error("the window's store could not be watched before its life was written (" + at + ")"); }
      P.eval("window.__edgeRec = { life: undefined, first: {} }; VueReactivity.effect(() => { const L = S._life, E = S._edge, pa = S._passAt, R = window.__edgeRec; if (L != null && R.life === undefined) { R.life = { edge: E }; } for (const k of ['map', 'pane', 'rank']) { const p = pa[k]; if (p != null && !(k in R.first)) { let hi = null; try { hi = paneRangeT(k).hi; } catch (e) {} R.first[k] = { pass: p, edge: E, hi: hi, cur: S._cur[k] }; } } });");
      const booted = () => {                       // at rest: its pending work run (a window in the background draws no frame of its own), no pane's ask in flight, every cursor with a range at its pass or pinned
        try {
          if (P.document.readyState !== "complete" || !P._life || !P.viewStood()) { return false; }
          P.flush();
          return !Object.values(P.eval("taskLayer()").tasks).some(t => ["map", "comove", "rank"].includes(t.pane)) && kinds.every(k => !P.paneRangeT(k) || P._cur[k] != null || P._passAt[k] != null);
        } catch (e) { return false; }
      };
      if (!await by(booted, 120000)) { throw new Error("the window did not boot and rest"); }
      const rec = JSON.parse(JSON.stringify(P.__edgeRec)), now = {};
      for (const k of kinds) { const R = P.paneRangeT(k); now[k] = { cur: P._cur[k], t: P.paneT(k), hi: R ? R.hi : null }; }
      return { rec, now, edge: P._edge };
    };
    const good = (w, stage) => {                   // -> what is wrong, by the record
      const bad = [];
      if (!w.rec.life || !(w.rec.life.edge > 0)) { bad.push(stage + ": its life written with the edge unknown (" + JSON.stringify(w.rec.life) + ")"); }
      if (!w.rec.first.map) { bad.push(stage + ": no first pass of the treemap"); }
      for (const k of Object.keys(w.rec.first)) { const f = w.rec.first[k]; if (!(f.edge > 0) || f.pass !== f.hi || f.cur !== null) { bad.push(stage + ": " + k + "'s first pass " + JSON.stringify(f)); } }
      for (const k of kinds) { const n = w.now[k]; if (n.hi != null && (n.cur !== null || n.t !== n.hi)) { bad.push(stage + ": " + k + " at rest " + JSON.stringify(n)); } }
      return bad;
    };
    try {
      for (const k of kinds) { paneSet(k, null); }
      flush(); saveView();
      P = window.open("/index.html?v=" + Date.now(), "orchard_edge_rig");
      const A = await watch(null);
      const doc0 = P.document;
      for (const [k, v] of [["visibilityState", "hidden"], ["hidden", true]]) { Object.defineProperty(P.document, k, { configurable: true, get: () => v }); }   // its tab hidden, as the move finds it
      P.location.reload();                                               // the move
      const B = await watch(doc0);
      const bad = good(A, "loaded").concat(good(B, "moved"));
      ok = !bad.length && Object.keys(A.rec.first).length >= 1;
      note = (bad.length ? "WRONG: " + bad.join(" · ") + " · " : "") + "loaded: life with the edge " + JSON.stringify(A.rec.life) + ", first passes " + JSON.stringify(A.rec.first) + " · moved: life " + JSON.stringify(B.rec.life) + ", first passes " + JSON.stringify(B.rec.first) + ", at rest " + JSON.stringify(B.now);
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { if (P) { try { P.close(); } catch (e) {} } for (const k of kinds) { paneSet(k, curWas[k]); } flush(); saveView(); }
    log(ok, "a page knows its live edge before its life: each cursor following the edge has its first pass at the top of its range with the edge known, and after a move it comes back following, standing at the edge - the treemap, the clustering pane, the List", note);
  });
  // A PANE'S ASKS IN FLIGHT ARE STATE (2026-11-11): what waits on a cursor's pass (the live edge's passes, through paneBusy) is told the
  // moment the pane's last ask lands. Rigged: a need asks, for the pane each cursor is of, a quick ask with no job - nothing else changes.
  await step("a pane's asks in flight are state: whether a cursor's pass is still on its way is known as its pane's ask goes out and the moment it lands, nothing else changing, and the landing runs no need again - the treemap, the clustering pane (its asks are comove's), the List", async () => {
    const want = reactive({ on: false, kind: "map" }), kinds = ["map", "pane", "rank"], res = {};
    let note = "", ok = false, rig = null, asked = 0;
    const by = async (f, ms) => { for (const t0 = Date.now(); Date.now() - t0 < ms; await new Promise(r => setTimeout(r, 50))) { paint(); try { if (f()) { return true; } } catch (e) {} } return false; };   // a wait by the clock: asks that never stop flying end it too
    try {
      const rest = () => !Object.values(taskLayer().tasks).some(t => ["map", "comove", "rank"].includes(t.pane)) && !Object.values(_jobs).length && !mapWaiting(treemapModel.value);
      if (!await by(rest, 120000)) { throw new Error("the panes did not come to rest"); }
      rig = need("the suite's rig: a pane's ask", () => {
        if (!want.on) { return; }
        asking(PANES[want.kind].of);
        try { if (!taskFlying("rig:busy", "edge " + want.kind)) { asked++; } task("rig:busy", "edge " + want.kind, "/edge?eth=0", { heavy: false }); } finally { asking(null); }
      });
      for (const k of kinds) {
        const busy = derive(() => paneBusy(k));
        const before = busy.value;
        asked = 0; want.kind = k; want.on = true; flush();
        const during = busy.value;
        const landed = await by(() => !taskLayer().tasks["rig:busy"], 15000);
        const after = busy.value;
        await by(() => false, 500);                 // frames after the landing: the need that asked is not run again by it
        want.on = false; flush();
        res[k] = { before, during, landed, after, asked };
      }
      ok = kinds.every(k => res[k].before === false && res[k].during === true && res[k].landed && res[k].after === false && res[k].asked === 1);
      note = JSON.stringify(res);
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + JSON.stringify(res); }
    finally { if (rig) { rig.dispose(); } flush(); }
    log(ok, "a pane's asks in flight are state: whether a cursor's pass is still on its way is known as its pane's ask goes out and the moment it lands, nothing else changing, and the landing runs no need again - the treemap, the clustering pane (its asks are comove's), the List", note);
  });
  // A FORWARD COLOUR WINDOW REACHES THE CANDLE UNDER WAY: the colour follows the live edge, the size and the groups read ended candles.
  // Known by construction on the frozen world: the edge is the last moment traded, inside the newest candle begun by it (a candle ends at
  // its calendar end); '+1' reaches that candle.
  await step("a forward colour window reaches the candle under way: with '+1' the treemap's cursor and the clustering pane's stand at the start of the newest candle begun by the live edge, its colour asked through the edge and said under way; the size and the groups ask nothing through it", async () => {
    const was = { co: $("colorOffset").value, cw: $("cmColorWin").value, comove: _dockOpen.comove, map: _dockOpen.map, cur: { ..._cur } };
    let note = "", ok = false;
    const pick = (id, v) => { const el = $(id); el.value = v; if (el.value !== v) { throw new Error(id + " offers no " + v); } el.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
    const newestBegun = res => { const S = slotsOf(res); let k = S.n - 1; while (k > 0 && S.starts[k] >= lifeEnd()) { k--; } return S.starts[k]; };   // the newest candle begun by the edge: its start
    try {
      _dockOpen.map = true; _dockOpen.comove = true; flush();
      paneSet("map", null); paneSet("pane", null);                          // both following the edge
      pick("colorOffset", "+1"); pick("cmColorWin", "+1");
      const mapAt = () => newestBegun($("colRes").value), paneAt = () => newestBegun($("cmColorRes").value);
      const mapLanded = await until(() => { paint(); const M = treemapModel.value; return paneT("map") === mapAt() && !!M && !M.wait && /under way/.test(M.legend.at || ""); }, 120000);
      const paneLanded = await until(() => { paint(); const M = paneModel.value; return paneT("pane") === paneAt() && !!M && !!M.c && !M.c.loading && /under way/.test(M.c.label || ""); }, 180000);
      const edge = lifeEnd(), keys = Object.keys(_deriveCache).filter(k => k.includes("|through"));
      const throughColour = keys.length > 0 && keys.every(k => k.endsWith("|through" + edge) && k.startsWith(treemapModel.value.F.colorKey + "|"));   // only the colour reads through the edge: the size's and the groups' asks name none
      const paneThrough = (() => { const A = _cmwColorArgs(paneVis.value.ids); return !!A && A[9] === edge; })();
      ok = mapLanded && paneLanded && throughColour && paneThrough;
      note = "the edge " + nyLabel(edge) + " · the treemap at " + nyLabel(paneT("map")) + " (the newest candle begun by the edge starts " + nyLabel(mapAt()) + ", landed " + mapLanded + ", legend '" + (treemapModel.value ? treemapModel.value.legend.at : "") + "')"
        + " · the clustering pane at " + nyLabel(paneT("pane")) + " (" + nyLabel(paneAt()) + ", landed " + paneLanded + ", '" + (paneModel.value && paneModel.value.c ? paneModel.value.c.label : "") + "', through the edge " + paneThrough + ")"
        + " · asked through the edge: " + keys.length + " (" + keys.map(k => k.split("|")[0]).join(", ") + "), only the colour's " + throughColour;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      $("colorOffset").value = was.co; $("colorOffset").dispatchEvent(new Event("change", { bubbles: true }));
      $("cmColorWin").value = was.cw; $("cmColorWin").dispatchEvent(new Event("change", { bubbles: true }));
      _dockOpen.comove = was.comove; _dockOpen.map = was.map; for (const k of ["map", "pane", "rank"]) { paneSet(k, was.cur[k]); } flush(); paint();
    }
    log(ok, "a forward colour window reaches the candle under way: with '+1' the treemap's cursor and the clustering pane's stand at the start of the newest candle begun by the live edge, its colour asked through the edge and said under way; the size and the groups ask nothing through it", note);
  });

  await step("a click charts the name, nothing else: a basket's header, a stock, another after the treemap's date moved - the window stays; on a 2-hour chart in the past four clicks leave it where it is (each moved it 60 sessions), and a drag then a click keeps the dragged window", async () => {
    const sliderWas = $("slider").value, tkWas = selectedTicker, snap = viewSnap();
    let ok = false, note = "";
    const head = () => { const m = $("stockRange").textContent.match(/^(.+?) \u2192 (.+?) · (\d+) candles/); return m ? m[1] + " \u2192 " + m[2] : null; };   // the window's first and last candle, as the readout says them
    const landed = t => until(() => { const W = drawn(); return !!W && !W.pending && !!W.bv.src && W.bv.src._args[0] === t && !W.bv.src.loading && !!head(); }, 30000);   // THE WINDOW ASKED IS THE WINDOW DRAWN (2026-11-02: a held stretch - the window before, drawn while this one's candles come - had been read as the window set)
    try {
      selectedTicker = ID.AAPL; setView(days(dates.length - 385, dates.length - 260, "1D"), true); paint();
      const v0 = JSON.stringify(view);
      thumb("slider", dates.length - 300);
      chartGroupAvg("rig win", rigRecipe(dates.length - 300, 1, 2), "suite"); paint(); const vg = JSON.stringify(view);
      chartAtCursor(ID.AAPL); paint(); const v1 = JSON.stringify(view), t1 = selectedTicker;
      $("slider").value = dates.length - 200; $("slider").dispatchEvent(new Event("input", { bubbles: true })); flush();
      chartAtCursor(ID.MSFT); paint(); const v2 = JSON.stringify(view);
      const daily = vg === v0 && v1 === v0 && v2 === v0 && t1 === ID.AAPL && selectedTicker === ID.MSFT;
      setView(days(dates.length - 420, dates.length - 400, "2h"), true); await landed(ID.MSFT);
      const h0 = head(), hs = [];
      for (const t of [ID.AAPL, ID.NVDA, ID.MSFT, ID.AAPL]) { chartAtCursor(t); await landed(t); await new Promise(r => setTimeout(r, 400)); paint(); hs.push(head()); }
      const still = hs.every(h => h === h0);
      const pc = $("priceChart"), r = pc.getBoundingClientRect(), x0 = r.left + r.width * 0.4, y = r.top + r.height / 2;
      pc.dispatchEvent(new MouseEvent("mousedown", { clientX: x0, clientY: y, bubbles: true }));
      for (let k = 1; k <= 5; k++) { window.dispatchEvent(new MouseEvent("mousemove", { clientX: x0 - 50 * k, clientY: y, bubbles: true })); }
      window.dispatchEvent(new MouseEvent("mouseup", { clientX: x0 - 250, clientY: y, bubbles: true }));
      await new Promise(r2 => setTimeout(r2, 300)); paint(); const hd = head();
      chartAtCursor(ID.NVDA); await landed(ID.NVDA); await new Promise(r2 => setTimeout(r2, 400)); paint(); const hd2 = head();
      const dragged = hd !== h0 && hd2 === hd;
      ok = daily && still && dragged;
      note = "daily: the header, a stock, another after the date moved - the window the same=" + daily + " | 2-hour at " + dates[dates.length - 400] + ": " + h0 + ", after four clicks " + hs.join(" / ") + " =" + still + " | dragged to " + hd + ", a click: " + hd2 + " =" + dragged;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { thumb("slider", sliderWas); delete INSTR["⌀rig win"]; navApply(snap); selectedTicker = tkWas; flush(); }
    log(ok, "a click charts the name, nothing else: the window stays through a basket's header, stock clicks and a moved treemap date; on a 2-hour chart in the past four clicks leave it in place and a dragged window stays through a click", note);
  });

  // nothing else follows; pressing sync puts every pane at the date set last (a slider's close, or the chart's middle), the chart's length kept
  // loudly"): every ask that computes stops within a second of its cancel - the one flag read at the lowest call (the accessor, the
  // store read) and in every loop over data already in memory. A heavy endpoint asked fresh, cancelled after 300 ms, must answer
  // {aborted} within 1000 ms of the cancel. A loop added without a check fails here.
  await step("cancel: every heavy ask stops within a second of its cancel - the world tree, a derive, a ranking, a backtest, an indicator run, a group line, a profile", async () => {
    const results = [];
    const fresh = () => _life[0] + 400 * 86400e3 + Math.floor(Math.random() * 1200) * 86400e3;   // a moment the server has not answered for: nothing cached
    const asks = [
      ["world tree (15m)", b => `/world?set=sp500&win=5&res=15m&b=${b}`],
      ["beta derive (15m)", b => `/derive?name=beta&set=sp500&b=${b}&win=-21&res=15m`],
      ["ranking (15m)", b => `/ranking?set=sp500&as_of=${b}&measure=beta&window=21&res=15m`],
      ["net-flow backtest", b => `/backtest?strategy=netflow&W=21&t0=1500000000000&t1=${b}&res=1D`],
      ["swing turn (1m) over the history", b => `/indicators?ticker=${encodeURIComponent(ID.NVDA)}&res=1m&ind=swturn:${2 + (b % 7)}&t0=${b}&t1=${b + 5 * 86400e3}`],   // a turn size never asked before: the run over the whole history is fresh
      ["group line (15m)", b => `/candles?group=${encodeURIComponent("⌀ Energy")}&recipe=${b64url(JSON.stringify({ kind: "sector", set: "sp500", as_of: b, name: "Energy", res: "1D" }))}&res=15m&t0=${b}&t1=${b + 30 * 86400e3}`],
      ["profile (1m) over two years", b => `/profile?ticker=${encodeURIComponent(ID.AAPL)}&res=1m&t0=${b - 700 * 86400e3}&t1=${b}&src=volume`],
    ];
    for (const [what, url] of asks) {               // every ask once to completion first: the process that serves it warms (a cold load, a cold disk - neither is a loop), and the judged pass below measures the steady state
      const b = fresh(); await lands(fetch(url(b) + "&job=" + newJob("cw")).then(r => r.json()).catch(() => null), 60000);
    }
    for (const [what, url] of asks) {
      const job = newJob("cx"), b = fresh();
      let reply = null, err = null, ended = null;
      const p = fetch(url(b) + "&job=" + job).then(r => { ended = +r.headers.get("X-Ask-Ended"); return r.json(); }).then(d => { reply = d; }).catch(e => { err = String(e && e.message || e); });
      await new Promise(r => setTimeout(r, 300));
      const cancelled = await (await fetch("/cancel?job=" + job)).json();
      const done = await lands(p, 60000);
      const aborted = !!(reply && reply.aborted), finished = !!(reply && !reply.aborted && !reply.error);   // finished before the cancel landed: a quick ask, never a failure
      const srv = aborted ? reply.after_ms : (ended && cancelled.at ? Math.round((ended - cancelled.at) * 1000) : null);   // THE SERVER'S OWN STAMPS, NO SECOND CLOCK: an abort says how long after the cancel's arrival it stopped; a reply that finished or refused says when it ended, against the moment the cancel arrived. A reply with no stamp is a defect of the reply
      const dt = srv;
      const ok = done && srv != null && srv <= 1000 && (aborted || finished || (reply && reply.error));
      results.push({ what, ok, dt, how: (aborted ? "aborted" : finished ? "finished first" : reply && reply.error ? "error: " + String(reply.error).slice(0, 50) : err ? "threw: " + err.slice(0, 40) : "no answer") + (srv == null ? " (NO STAMP from the server: a defect of the reply)" : "") + (srv != null ? " (the server's own " + srv + " ms)" : "") });
    }
    log(results.every(r => r.ok), "cancel: every heavy ask stops within a second of its cancel - the world tree, a derive, a ranking, a backtest, an indicator run, a group line, a profile",
        results.map(r => r.what + ": " + r.how + " " + r.dt + " ms after the cancel" + (r.ok ? "" : " FAIL")).join(" · "));
  });

  await step("sync is a button: a slider and the chart's step move only their own pane; sync puts every pane at the date set last, the chart's length kept", async () => {
    const sliderWas = $("slider").value, rankWas = $("rankSlider").value, cmWas = $("cmSlider").value, tkWas = selectedTicker, snap = viewSnap(), stepWas = $("stepAmt").value;
    let ok = false, note = "";
    const slide = c => { $("slider").value = c; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint(); };
    try {
      selectedTicker = ID.AAPL; setView(days(dates.length - 385, dates.length - 260, "1D"), true); paint(); await settled();   // the window's candles drawn before its count is read
      const v0 = JSON.stringify(view), r0 = $("rankSlider").value, m0 = $("cmSlider").value, n0 = slots();
      const c1 = dates.length - 500; slide(c1);
      const own = JSON.stringify(view) === v0 && $("rankSlider").value === r0 && $("cmSlider").value === m0;   // the treemap's slider moved nothing else
      click($("syncBtn")); paint(); await settled();
      await until(() => atClose(c1), 15000); await settled();
      const placed = atClose(c1) && slots() === n0 && +$("rankSlider").value === c1 && +$("cmSlider").value === c1;
      const placedWhy = "atClose=" + atClose(c1) + " slots " + slots() + "/" + n0 + " rank " + $("rankSlider").value + " cm " + $("cmSlider").value + " mid " + (drawnMidMs() ? nyLabel(drawnMidMs()) : "?") + " view " + nyLabel(view.a) + ".." + (view.b === "live" ? "live" : nyLabel(view.b));
      const vS = JSON.stringify(view); $("stepAmt").value = "21D"; click($("stepBack")); paint(); await until(() => JSON.stringify(view) !== vS, 15000); await settled();   // the step asks the server for the window: wait for it
      const T = chartMomentOf(), stepOwn = +$("slider").value === c1 && +$("rankSlider").value === c1;   // the chart's step moved no slider
      click($("syncBtn")); paint(); await until(() => +$("slider").value === _dayEndedBy(T), 15000);
      const c2 = _dayEndedBy(T), follows = c2 < c1 && +$("slider").value === c2 && +$("rankSlider").value === c2 && +$("cmSlider").value === c2;   // the panes at the last close at or before the chart's middle - the date set last
      ok = own && placed && stepOwn && follows;
      note = "the slider to " + dates[c1] + ": the chart and the other sliders stay=" + own + " | sync: the chart's middle at its close (off by " + Math.round((drawnMidMs() - _calT.post[c1]) / 1000) + " s), the List and clustering there=" + placed + " (" + placedWhy + ")"
        + " | the chart stepped back a month: the sliders stay=" + stepOwn + " | sync: every slider at " + dates[c2] + " (the chart's middle)=" + follows + " (c2 " + c2 + " map " + $("slider").value + " rank " + $("rankSlider").value + " cm " + $("cmSlider").value + " T " + nyLabel(T) + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("stepAmt").value = stepWas; thumb("slider", sliderWas); thumb("rankSlider", rankWas); thumb("cmSlider", cmWas); flush(); navApply(snap); selectedTicker = tkWas; flush(); }
    log(ok, "sync is a button: a slider and the chart's step move only their own pane; sync puts every pane at the date set last, the chart's length kept", note);
  });

  // stop out; the spec carries "re"; the server counts re-entries and serves the resting level.
  await step("swing turn: re-enter conjures with a stop that can stop out; fixed 0.5 % -> re-enter composes into the spec and the label; the server re-enters after stop-outs and serves the resting level while it waits", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value, reWas = $("indReenter").checked;
    let ok = false, note = "";
    try {
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush(); await stExec();
      $("indStop").value = ""; $("indStop").dispatchEvent(new Event("change")); flush();
      const hiddenWithoutStop = $("indReenterLbl").style.display === "none";
      $("indStop").value = "time"; $("indStop").dispatchEvent(new Event("change")); flush();
      const hiddenWithTime = $("indReenterLbl").style.display === "none";
      $("indStop").value = "fixed"; $("indStop").dispatchEvent(new Event("change")); flush(); $("indStopUnit").value = "pct"; $("indStopK").value = "0.5"; await execCtl();
      const shownWithFixed = $("indReenterLbl").style.display !== "none";
      $("indReenter").checked = true; $("indSide").value = "";
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, r0] = await Promise.all([spec, "swturnwigfixedpct:2,0.5~xnext_open/resting"].map(sp => fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(sp)).then(x => x.json())));
      const n = ((r.rects || {})[spec] || []).length, nPlain = ((r0.rects || {})["swturnwigfixedpct:2,0.5~xnext_open/resting"] || []).length;
      const wait = (r.cols || {})[spec + ":wait"] || [], waiting = wait.filter(v => v != null).length, m = r.meta && r.meta[spec];
      ok = hiddenWithoutStop && hiddenWithTime && shownWithFixed && !!d && d.reenter === true && spec === "swturnwigfixedpctre:2,0.5~xnext_open/resting" && /fixed 0\.5% \u2192 re-enter/.test(indLabel(d)) && n > nPlain && waiting > 0 && !!m && m.re === true && m.reentries > 0 && n === nPlain + m.reentries;
      note = "re-enter: hidden without a stop=" + hiddenWithoutStop + ", hidden with time=" + hiddenWithTime + ", shown with fixed=" + shownWithFixed + " · chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + " · rects " + n + " = " + nPlain + " without the option + " + (m && m.reentries) + " re-entries · " + waiting + " bars with a resting level";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indReenter").checked = reWas; $("indStop").value = ""; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "swing turn: re-enter conjures with a stop that can stop out; fixed 0.5 % -> re-enter composes into the spec and the label; the server re-enters after stop-outs and serves the resting level while it waits", note);
  });

  await step("re-enter only while the swing's leg runs with the side: the break reader's resting level never sits on a bar whose last confirmed pivot is a high; re-entries still happen while the leg is up; a re-entered position leaves with its swing; the box says it is a re-entry", async () => {
    let ok = false, note = "";
    try {
      const sp = "swbreakwigtrailwigre:2,1~xnext_open/resting/replaced"   /* the leg rule on its own (2026-10-01: the max delay is an option not yet on the engine) */, sw = "swingswig:2";
      const [r, e] = await Promise.all([sp, sw].map(x => fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(x)).then(x => x.json())));
      const wait = (r.cols || {})[sp + ":wait"] || [], marks = ((e.marks || {})[sw] || []).slice().sort((a, b) => a.t - b.t), m = r.meta && r.meta[sp];
      let waiting = 0, against = 0;
      wait.forEach((v, i) => {
        if (v == null) { return; }
        waiting++;
        let last = null;
        for (const mk of marks) { if (mk.t <= i - 1) { last = mk; } else { break; } }   // the swing as known at the previous close
        if (!last || last.dir !== "up") { against++; }
      });
      const down = {}; marks.forEach(mk => { if (mk.dir === "down") { down[mk.t] = mk; } });
      const rects = (r.rects || {})[sp] || [], turns = rects.filter(x => x.why === "turn");
      const csR = await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json()), openR = i => (csR.candles[i] || {}).o;
      let atLevel = 0, atOpen = 0, atOpenThrough = 0, stray = 0;
      turns.forEach(x => { if (down[x.b] && Math.abs(x.p1 - down[x.b].lvl) < 1e-6) { atLevel++; } else if (down[x.b] && Math.abs(x.p1 - openR(x.b)) < 1e-6 && down[x.b].lvl >= openR(x.b) - 1e-9) { atOpenThrough++; } else if (down[x.b - 1]) { atOpen++; } else { stray++; } });   // THE ONE READING (2026-09-30): the entry is the open; a bar that opened through the confirmation level takes the position out at that open at once
      const flagged = rects.filter(x => x.re === true).length;
      ok = waiting > 0 && against === 0 && !!m && m.reentries > 0 && turns.length > 0 && stray === 0 && flagged === m.reentries;
      note = waiting + " bars with a resting level, " + against + " against the leg · " + (m && m.reentries) + " re-entries, " + flagged + " boxes flagged · " + turns.length + " swing-end exits: " + atLevel + " at the confirmation level, " + atOpenThrough + " at the open the bar opened through it, " + atOpen + " at the next open, " + stray + " stray";
    } catch (e) { note = "error: " + e; }
    log(ok, "re-enter only while the swing's leg runs with the side: the break reader's resting level never sits on a bar whose last confirmed pivot is a high; re-entries still happen while the leg is up; a re-entered position leaves with its swing; the box says it is a re-entry", note);
  });




  await step("the view changes no swings: a swings chip reads its own input - highs and lows or closes - and the candles / close line choice changes neither spec; the closes chip's legend says on closes, every pivot sits on a closing price, the turn size is the same as on the highs and lows; a chip made before the input asks for nothing and says so", async () => {
    const n0 = activeInds.length, viewWas = $("viewMode").value;
    let ok = false, note = "";
    try {
      const sdW = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" }), sdC = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      const old = chipOf({ key: "swings", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(sdW, sdC, old);
      $("viewMode").value = "candles"; const w1 = indSpec(sdW, 0, 10), c1 = indSpec(sdC, 0, 10);
      $("viewMode").value = "line"; const w2 = indSpec(sdW, 0, 10), c2 = indSpec(sdC, 0, 10);
      const viewFree = w1 === "swingswig:2" && w2 === w1 && c1 === "swingsclwig:2" && c2 === c1;
      const oldSays = indSpec(old, 0, 10) === null && /not drawn: made before the swings input/.test(indLabel(old)) && !indRequests(0, 10).some(r => r.d === old);
      const specC = c1, specW = w1;
      const [rc, rw, cd] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(specC)).then(x => x.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(specW)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const bars = cd.candles || cd, mc = rc.meta && rc.meta[specC], mw = rw.meta && rw.meta[specW];
      const pc = (rc.marks || {})[specC] || [], pw = (rw.marks || {})[specW] || [];
      const zc = (rc.cols || {})[specC + ":zig"] || [];
      let onClose = 0, spikes = 0;
      for (let t = 1; t + 1 < zc.length; t++) { if (zc[t] != null && zc[t - 1] != null && zc[t + 1] != null && (zc[t] - zc[t - 1]) * (zc[t + 1] - zc[t]) < 0) { spikes++; if (Math.abs(zc[t] - bars[t].c) < 1e-6) { onClose++; } } }
      ok = viewFree && oldSays && /on closes/.test(indLabel(sdC)) && /on highs and lows/.test(indLabel(sdW)) && !!mc && mc.closes === true && !!mw && mw.closes !== true && mc.thrLast === mw.thrLast && spikes > 20 && onClose === spikes && pc.length > 0 && JSON.stringify(pc.map(x => x.t)) !== JSON.stringify(pw.map(x => x.t));
      note = "specs in candles " + w1 + " / " + c1 + ", on the line " + w2 + " / " + c2 + " · a chip from before: spec " + indSpec(old, 0, 10) + ", label '" + indLabel(old) + "' · turn size " + (mw && mw.thrLast) + " = " + (mc && mc.thrLast) + " · " + spikes + " pivots on closes, " + onClose + " of them at the bar's close · turns " + pw.length + " on highs and lows, " + pc.length + " on closes";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("viewMode").value = viewWas; flush(); }
    log(ok, "the view changes no swings: a swings chip reads its own input - highs and lows or closes - and the candles / close line choice changes neither spec; the closes chip's legend says on closes, every pivot sits on a closing price, the turn size is the same as on the highs and lows; a chip made before the input asks for nothing and says so", note);
  });

  await step("S&P 500 + macro: both universe dropdowns offer it between the index and the world; on the last day its members are exactly the index's plus the macro instruments (gold, the long bond, bitcoin among them), and it names itself in the labels", async () => {
    let ok = false, note = "";
    try {
      const optsOf = id => [...$(id).options].map(o => o.value).join(",");
      const last = dates.length - 1;
      const [sp, mx, wd] = await Promise.all(["sp500", "sp500macro", "world"].map(k => fetch("/members?set=" + k + "&at=" + _calT.post[last]).then(x => x.json())));
      const S = new Set(sp.names), M = new Set(mx.names), W = new Set(wd.names), extra = [...M].filter(t => !S.has(t));
      const wordsSeam = ["mapUniverse", "cmUniverse"].every(id => [...$(id).options].every(o => !!_universeWords[o.value] && o.textContent.startsWith(_universeWords[o.value])));   // A RIG AT THE SEAM: the server's words for a universe (its lines' dataset_query.UNIVERSE_WORDS) are what the dropdowns say
      const between = id => { const o = optsOf(id).split(","), i = o.indexOf("sp500macro"); return o.indexOf("sp500") >= 0 && o.indexOf("sp500") < i && i < o.indexOf("world"); };   // its place, whatever other universes the server offers
      ok = wordsSeam && between("mapUniverse") && between("cmUniverse") && [...S].every(t => M.has(t)) && extra.length >= 20 && extra.length <= 24 && extra.every(t => W.has(t)) && ["GLD", "TLT", "IBIT", "USO", "FXE"].every(t => M.has(ID[t]) && !S.has(ID[t])) && uniLabel("sp500macro") === "S&P 500 + macro";
      note = "map options " + optsOf("mapUniverse") + " · pane options " + optsOf("cmUniverse") + " · last day: " + S.size + " index members + " + extra.length + " macro instruments = " + M.size + " (" + extra.slice(0, 6).join(" ") + " \u2026) · label '" + uniLabel("sp500macro") + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, "S&P 500 + macro: both universe dropdowns offer it between the index and the world; on the last day its members are exactly the index's plus the macro instruments (gold, the long bond, bitcoin among them), and it names itself in the labels", note);
  });



  // column narrows the bar space of every pane under the price pane, not the price pane alone.
  await step("the profile column is the frame's: with the volume profile on, the volume pane's bars sit on the candles - same divider, same first and last bar x as the price pane", async () => {
    const vpWas = $("showVP").checked, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      $("showVP").checked = true; $("showVP").dispatchEvent(new Event("change", { bubbles: true })); flush();
      selectedTicker = ID.AAPL; _dockOpen.chart = true; paint();
      await until(() => $("priceChart").dataset.vpdiv && leadCh() && leadCh().vx && leadCh().px, 20000); paint();
      const a = leadCh().a, b = leadCh().b;           // the lead chart's window in its slots (THE CHART IS AN OBJECT)
      const same = $("priceChart").dataset.vpdiv === $("volChart").dataset.vpdiv && Math.abs(leadCh().px(a) - leadCh().vx(a)) < 1e-6 && Math.abs(leadCh().px(b) - leadCh().vx(b)) < 1e-6;
      ok = !!$("priceChart").dataset.vpdiv && same;
      note = "profile column at " + $("priceChart").dataset.vpdiv + " px on the price pane, " + $("volChart").dataset.vpdiv + " on the volume pane · first bar x " + leadCh().px(a).toFixed(1) + " / " + leadCh().vx(a).toFixed(1) + " · last bar x " + leadCh().px(b).toFixed(1) + " / " + leadCh().vx(b).toFixed(1);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("showVP").checked = vpWas; $("showVP").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; paint(); }
    log(ok, "the profile column is the frame's: with the volume profile on, the volume pane's bars sit on the candles - same divider, same first and last bar x as the price pane", note);
  });

  // ranks as of its own cursor, shows the date, joins the sync, and the layout carries it.
  await step("the List's own cursor: its slider and date readout rank the rows as of its date while the treemap's cursor stays; sync puts all three at the List's date, a later treemap scrub leaves it; the layout keeps a scrubbed-back List cursor", async () => {
    const dockWas = { ..._dockOpen }, sWas = $("slider").value, cWas = $("cmSlider").value, rWas = $("rankSlider").value, curWas = _curTouch;
    let ok = false, note = "";
    try {
      _dockOpen.rank = true; paint();
      const iL = dates.length - 150;
      $("rankSlider").value = iL; $("rankSlider").dispatchEvent(new Event("input", { bubbles: true })); paint();
      await awaitFrame(() => rankStamp("asof") === slotLabel("rank", iL) && $("rankBody").querySelector(".rrow"), 60000);   // the rows for the scrubbed slot are served (a cold List at a new cursor on a busy server took longer than 15 s on the gate, 2026-10-13)
      const ranked = rankStamp("asof") === slotLabel("rank", iL), readout = $("rankAt").textContent === slotLabel("rank", iL), mapStayed = $("slider").value === sWas;
      click($("syncBtn")); paint();                                       // SYNC: every pane at the date set last - the List's
      const adopted = +$("slider").value === iL && +$("cmSlider").value === iL;
      $("slider").value = iL - 30; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
      const mirrored = +$("rankSlider").value === iL && $("rankAt").textContent.endsWith(slotLabel("rank", iL));   // a later treemap scrub leaves the List where it is (nothing mirrors)
      saveView(); const saved = JSON.parse(localStorage.getItem(VIEWKEY));
      const carried = !!saved.cur && saved.cur.rank === paneSlots("rank").ends[iL];   // the List's cursor saved as its moment
      ok = ranked && readout && mapStayed && adopted && mirrored && carried;
      note = "ranked as of " + rankStamp("asof") + " (readout " + $("rankAt").textContent + ") with the map at " + dates[+sWas] + "=" + mapStayed + " · sync puts the panes at the List's date=" + adopted + " · a later map scrub leaves the List=" + mirrored + " · layout carries the scrubbed cursor=" + carried;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { thumb("slider", sWas); thumb("cmSlider", cWas); thumb("rankSlider", rWas); flush(); _curTouch = curWas; Object.assign(_dockOpen, dockWas); paint(); saveView(); }
    log(ok, "the List's own cursor: its slider and date readout rank the rows as of its date while the treemap's cursor stays; sync puts all three at the List's date, a later treemap scrub leaves it; the layout keeps a scrubbed-back List cursor", note);
  });

  // server's columns are checked against the candles' own closes.
  await step("Bollinger bands: choosing it sets the window to 20 and conjures the sigma box at 2; the chip reads Bollinger 20 · 2σ; the server's bands equal the mean of the last 20 closes +- 2 population sd", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush();
      const hiddenForSma = $("indSigma").style.display === "none";
      $("indPeriod").value = "7";
      $("indType").value = "boll"; $("indType").dispatchEvent(new Event("change")); flush();
      const opened = $("indPeriod").value === "20" && $("indSigma").style.display !== "none" && $("indSigma").value === "2" && $("indPeriodLbl").textContent === "candles";
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "boll"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const cl = c.candles.map(k => k.c), t = cl.length - 1, w = cl.slice(t - 19, t + 1), m = w.reduce((s2, v) => s2 + v, 0) / 20, sd = Math.sqrt(w.reduce((s2, v) => s2 + (v - m) * (v - m), 0) / 20);
      const mid = r.cols[spec + ":mid"], up = r.cols[spec + ":up"], lo = r.cols[spec + ":lo"];
      const math = Math.abs(mid[t] - m) < 1e-6 && Math.abs(up[t] - (m + 2 * sd)) < 1e-6 && Math.abs(lo[t] - (m - 2 * sd)) < 1e-6 && mid[18] == null && mid[19] != null;
      ok = hiddenForSma && opened && !!d && d.sigma === 2 && spec === "boll:20,2" && indLabel(d) === "Bollinger 20 · 2\u03c3" && math;
      note = "sigma box hidden for SMA=" + hiddenForSma + ", Bollinger opens at window 20 / sigma 2=" + opened + " · chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + " · last bar mid " + mid[t].toFixed(2) + " up " + up[t].toFixed(2) + " lo " + lo[t].toFixed(2) + " = the closes' own mean +- 2 sd: " + math;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "Bollinger bands: choosing it sets the window to 20 and conjures the sigma box at 2; the chip reads Bollinger 20 · 2σ; the server's bands equal the mean of the last 20 closes +- 2 population sd", note);
  });

  await step("bar-lock holds against the period buttons: locked on 15-minute bars, pressing 1M changes only the span; unlocked, the same press returns the bar size to auto", async () => {
    const was = { ...view }, lockWas = barLock; let ok = false, note = "";
    try {
      const btn = periodBtn("6M");                                        // a period longer than the window set, whose automatic size is not the locked one
      const lockedRes = "15m";
      setView(days(dates.length - 5, dates.length - 1, lockedRes), true);
      barLock = true; $("barLockBtn").classList.add("on");
      btn.click(); await until(() => view.period === btn.dataset.back, 15000);
      const held = view.res === lockedRes && view.period === btn.dataset.back;
      barLock = false; $("barLockBtn").classList.remove("on");
      btn.click(); await until(() => view.res !== lockedRes, 15000);
      const freed = view.res !== lockedRes;                                // unlocked, the period picks the size anew
      ok = held && freed;
      note = "locked: the size stays " + lockedRes + "=" + held + " (res " + view.res + ", period " + view.period + ") · unlocked: the period picks anew=" + freed + " (" + view.res + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { barLock = lockWas; $("barLockBtn").classList.toggle("on", lockWas); setView(was, true); }
    log(ok, "bar-lock holds against the period buttons: locked, a period changes only the span; unlocked, the bar size returns to auto", note);
  });

  // stock"): the map's, the List's and the clustering pane's opening (chartAtCursor) asked for an automatic size whenever the window re-paired
  await step("bar-lock holds when a chart is opened from the map or the List: locked on daily bars over 2 years, opening another name (at the latest day and at a past cursor) keeps daily; locked weekly, a List open keeps weekly; the size dropdown still changes it; unlocked, an open keeps the size too", async () => {
    const was = { ...view }, lockWas = barLock, tkWas = selectedTicker, dockWas = _dockOpen.chart; let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      const r0 = "1D", r1 = "1W";
      setView(days(dates.length - 504, dates.length - 1, r0), true);
      $("barLockBtn").click();                                         // the real control
      const locked = barLock === true && $("barLockBtn").classList.contains("on");
      chartAtCursor(ID.MSFT); paint();
      const atLive = $("stockInterval").value === r0 && selectedTicker === ID.MSFT;
      chartAtCursor(ID.NVDA, undefined, undefined, dates.length - 300); paint();
      const atPast = $("stockInterval").value === r0 && selectedTicker === ID.NVDA;
      $("stockInterval").value = r1; $("stockInterval").dispatchEvent(new Event("change")); flush();
      const picked = $("stockInterval").value === r1 && view.res === r1;
      chartAtCursor(ID.AAPL, 126, true, dates.length - 1, true); paint();   // the List's open (a span and daily forced)
      const list = $("stockInterval").value === r1;
      $("barLockBtn").click();
      setView(days(dates.length - 504, dates.length - 1, r0), true);
      chartAtCursor(ID.MSFT); paint();
      const freed = barLock === false && view.res === r0;     // unlocked, a click keeps the chart's size as well (2026-10-09: a click never changes the chart's settings)
      ok = locked && atLive && atPast && picked && list && freed;
      note = "locked=" + locked + " · map open at the latest day keeps " + r0 + "=" + atLive + " · at a past cursor=" + atPast + " · a person's pick " + r1 + " goes through=" + picked + " · a List open keeps " + r1 + "=" + list + " · unlocked, a click keeps " + r0 + "=" + freed + " (" + view.res + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { barLock = lockWas; $("barLockBtn").classList.toggle("on", lockWas); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(was, true); }
    log(ok, "bar-lock holds when a chart is opened from the map or the List; the size dropdown still changes it; unlocked, an open keeps the size too", note);
  });

  // window at some sizes and not others): every gesture on the chart, at every size of the size menu, held to the same result - forty
  // slots on screen at each size; a drag past the newest candle and past the first keeps the forty; the arrows keep them; a wheel notch
  // scales the count by the same factor; a selection is exactly the slots selected; start ends the forty with the first candle; each label
  // is its candle's start moment; no two axis labels overlap.
  await step("every gesture at every size: a drag past the newest candle and past the first keeps the slots on screen; the arrows keep them; a wheel notch scales the count by the same factor; a selection is exactly its slots; start ends them with the first candle; each label is its candle's start; the axis labels never overlap", async () => {
    const was = { ...view }, lockWas = barLock, tkWas = selectedTicker, dockWas = _dockOpen.chart, amtWas = $("stepAmt").value;
    const bad = [];
    let ok = false, note = "";
    const N = 40;
    const ny = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", dateStyle: "short", timeStyle: "short", hourCycle: "h23" });
    const startOf = c => ny.format(new Date(c.t)).replace(", ", " ");
    const landed = () => until(() => { const W = _drawnWin; return !!W && !!W.bv.src && !W.bv.src.loading && !W.pending && W.bv.n > 0 && W.b >= W.a; }, 300000);   // a landing during the session can wait minutes behind a cold tree or the feed
    const box = () => $("priceChart").getBoundingClientRect();
    const tail = async size => {                                            // THE SLOTS THE DATA HAS NOT REACHED in a live window (the feed trails the clock): the window the server laid, less the slots after the newest candle it has - counted by the server
      const laid = await fetch("/window?res=" + size + "&n=" + N + "&end=live&eth=0").then(r => r.json());
      const end = lastDrawnMs();
      if (end == null || laid.end == null || end >= laid.end) { return 0; }
      const c = await fetch("/window?res=" + size + "&a=" + end + "&b=" + laid.end + "&eth=0&sizes=" + size).then(r => r.json());
      return (c.counts || {})[size] || 0;
    };
    const drag = async (dxs, after) => {                                 // the real handlers: a press, moves - each letting the stretch it reaches land, as a hand's motion does (the page re-anchors the drag on it) - a release
      const r = box(), x0 = r.left + r.width / 2, y = r.top + r.height / 2;
      $("priceChart").dispatchEvent(new MouseEvent("mousedown", { clientX: x0, clientY: y, bubbles: true, button: 0 }));
      for (const dx of dxs) { window.dispatchEvent(new MouseEvent("mousemove", { clientX: x0 + dx, clientY: y, bubbles: true })); await landed(); after(); }   // THE DRAG IS OVER THE CALENDAR'S SLOTS (2026-10-28): a move may outrun the loaded candles - the slots on screen are counted once its stretch has landed
      _dragAsk = null; window.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      if (_dragAsk) { await _dragAsk; }                                      // a release on a live window asks the window's slot count
    };
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; barLock = true; $("barLockBtn").classList.add("on"); $("stepAmt").value = "page";
      for (const size of SIZES()) {
        const past = async () => { view = { ...view, res: size }; _applyView(); await askWindow({ end: "live", n: N, res: size }, { auto: false }); paint(); await landed(); };   // forty slots of this size, ending with the newest candle
        await past();
        let n0 = slots(), miss = await tail(size);                                // the candles on screen: the window's slots less the ones the data has not reached (none once the session has ended)
        if (n0 !== N - miss) { bad.push(size + ": " + n0 + " slots drawn of " + N + " laid, " + miss + " not yet reached by the data"); continue; }
        const cnt = [];
        await drag([150], () => cnt.push(slots()));                             // a few slots back: the window is in the past
        const wentBack = view.b !== "live";
        await drag([-200, -800, -2000, -4000, -8000], () => cnt.push(slots()));   // and far past the newest candle: it stops there, live (during the session the stretches it crosses land as it moves)
        if (!cnt.every(x => x === n0) || !wentBack || view.b !== "live") { bad.push(size + ": a drag back then past the newest candle - " + cnt.join(",") + " slots of " + n0 + ", back=" + wentBack + ", " + (view.b === "live" ? "live" : "not live")); }
        const W = _drawnWin, lab = W.bv.candles.slice(Math.max(0, W.a), W.b + 1).filter(c => c && c.label !== startOf(c));
        if (lab.length) { bad.push(size + ": labels not the candle's start - " + lab.slice(0, 2).map(c => c.label + " for " + startOf(c)).join(", ")); }
        const ticks = [...document.querySelectorAll("#priceChart text.xtick")].map(t => t.getBBox()).sort((p, q) => p.x - q.x);   // the time axis's ticks (THE AXES AS IBKR SHOWS THEM, 2026-10-29)
        if (ticks.some((t, i) => i > 0 && t.x < ticks[i - 1].x + ticks[i - 1].width)) { bad.push(size + ": axis labels overlap"); }
        const uW = async r => fetch("/window?res=" + r + "&n=1&end=live&eth=0").then(x => x.json());   // the newest slot of a size (its start `a`) and the latest traded moment (`now`)
        const same = async (u, r) => (await uW(r)).a === u.a;                 // the newest slot is still the one it was: a forward landing is judged live only then (a minute can tick between two presses)
        const reach = async () => N - await tail(size);                       // the candles a live window of N slots draws: the slots the data has reached
        const uA = await uW(size);                                           // THE ARROWS KEEP THE WINDOW'S SLOT COUNT (2026-10-14): a page back lays N slots, all settled and drawn; a page forward lays N from there - through the newest slot again, live
        await stepChart(-1); await landed(); const l1 = slots(), w1 = _winN, p1 = view.b;
        await stepChart(1); await landed(); const l2 = slots(), w2 = _winN, s2 = await same(uA, size), r2 = await reach();
        if (p1 === "live" || w1 !== N || l1 !== N || w2 !== N || (s2 && (view.b !== "live" || l2 !== r2))) { bad.push(size + ": the arrows (a page) - back live=" + (p1 === "live") + " slots " + w1 + " drawn " + l1 + "; forward live=" + (view.b === "live") + " slots " + w2 + " drawn " + l2 + " of " + r2 + (s2 ? "" : " (the newest slot moved meanwhile)")); }
        $("stepAmt").value = "5D";                                            // A STRIDE of the calendar's units moves the window's end moment by them, keeping its place inside its slot: back then forward returns to live (while the newest slot is still the same one); a stride that ends inside the newest slot leaves the window live (five trading days back from the 13th at 1M is still October)
        const u1 = await uW("1D"), u6 = await fetch("/window?res=1D&n=6&end=live&eth=0").then(x => x.json()), uS = await uW(size);
        const S5 = u6.a + (u1.now - u1.a);                                    // the moment five trading days before the latest traded one, at the same elapsed time of its trading day
        const stays = S5 > uS.a;                                              // it lies inside the newest slot of this size: the window stays live
        await stepChart(-1); await landed(); const l3 = slots(), w3 = _winN, left = view.b !== "live", r3 = left ? N : await reach();
        await stepChart(1); await landed(); const l4 = slots(), w4 = _winN, s4 = await same(uS, size), r4 = await reach();
        if (left === stays || w3 !== N || l3 !== r3 || w4 !== N || (s4 && (view.b !== "live" || l4 !== r4))) { bad.push(size + ": a stride of five trading days back from a live window - left live=" + left + " (the rule says " + !stays + ") slots " + w3 + " drawn " + l3 + " of " + r3 + "; forward live again=" + (view.b === "live") + " slots " + w4 + " drawn " + l4 + " of " + r4 + (s4 ? "" : " (the newest slot moved meanwhile)")); }
        $("stepAmt").value = "page";
        const r = box(), want = Math.round(n0 * 0.82);
        $("priceChart").dispatchEvent(new WheelEvent("wheel", { deltaY: -100, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, bubbles: true, cancelable: true }));
        await until(() => slots() === want, 300000); await landed();
        if (slots() !== want) { bad.push(size + ": a wheel notch left " + slots() + " slots, not " + want); }
        await past();
        const S = _drawnWin, pa = Math.max(0, S.a) + 2, pb = Math.min(S.b, pa + 20), ca = S.bv.candles[pa], cb = S.bv.candles[pb];
        if (!ca || !cb || pb - pa < 5) { bad.push(size + ": too few candles to select from (" + S.a + ".." + S.b + ")"); continue; }
        applySelZoom(pa, pb); await until(() => slots() === pb - pa + 1, 300000); await landed();
        const D = _drawnWin, got = D.bv.candles.slice(Math.max(0, D.a), D.b + 1).filter(Boolean);
        if (!got.length || got[0].t !== ca.t || got[got.length - 1].t !== cb.t) { bad.push(size + ": a selection of candles " + ca.label + " .. " + cb.label + " drew " + (got.length ? got[0].label + " .. " + got[got.length - 1].label : "nothing")); }
        await past();
        n0 = slots();
        stepToStart(); await until(() => _drawnWin && !_drawnWin.pending && _drawnWin.bv.candleFrom(0) === 0 && _drawnWin.b === _drawnWin.bv.sk[0], 300000); await landed();
        if (slots() !== N || _drawnWin.b !== _drawnWin.bv.sk[0]) { bad.push(size + ": start - " + slots() + " slots of " + N + ", the last drawn slot " + _drawnWin.b + " (the first candle's slot is " + _drawnWin.bv.sk[0] + ")"); }
        const back = [];
        await drag([200, 800, 2000], () => back.push(slots()));
        if (!back.every(x => x === N) || _drawnWin.bv.candleTo(_drawnWin.b) < 0) { bad.push(size + ": a drag past the first candle - " + back.join(",") + " slots of " + N + ", the last drawn slot " + _drawnWin.b + " holds or follows no candle"); }
      }
      ok = bad.length === 0;
      note = ok ? "every size held to the same result" : bad.join(" | ");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " | " + bad.join(" | "); }
    finally { barLock = lockWas; $("barLockBtn").classList.toggle("on", lockWas); selectedTicker = tkWas; _dockOpen.chart = dockWas; $("stepAmt").value = amtWas; setView(was, true); }
    log(ok, "every gesture at every size: a drag past the newest candle and past the first keeps the slots on screen; the arrows keep them; a wheel notch scales the count by the same factor; a selection is exactly its slots; start ends them with the first candle; each label is its candle's start; the axis labels never overlap", note);
  });

  await step("$ volume: the mean day's dollar volume over a window, in $M; opens at 21 with a window box; served equal to the candles' own v x vwap; a ratio can read it", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indType").value = "dvol"; $("indType").dispatchEvent(new Event("change")); flush();
      const opens21 = $("indPeriod").value === "21" && $("indPeriodLbl").textContent === "candles" && $("indUnit").style.display === "none";   // a count of candles: no unit box
      $("indAdd").click(); const d21 = activeInds[activeInds.length - 1];
      $("indType").value = "dvol"; $("indType").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "63"; $("indAdd").click(); const d63 = activeInds[activeInds.length - 1];
      $("indType").value = "ratio"; $("indType").dispatchEvent(new Event("change")); flush();
      const listed = [...$("indRatA").options].some(o => o.value === String(d21.id));
      $("indRatA").value = String(d21.id); $("indRatB").value = String(d63.id); $("indAdd").click(); const q = activeInds[activeInds.length - 1];
      const s21 = indSpec(d21, 0, 10), s63 = indSpec(d63, 0, 10), sq = indSpec(q, 0, 10);
      const [r, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + [s21, s63, sq].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const k = c.candles, t = k.length - 1, count = +d21.period; let sum = 0, n = 0;
      for (let i = t; i > t - count; i--) { if (k[i].v != null) { sum += k[i].v * (k[i].vw != null ? k[i].vw : k[i].c); n++; } }   // the candles' own: those that traded among the chip's count of candles
      const want = sum / n, a = r.cols[s21], b = r.cols[s63], qq = r.cols[sq];   // v is served in millions of shares, so v x vwap is $M already
      const math = a[t] != null && a[t] > 100 && Math.abs(a[t] - want) < 1e-6 * want && Math.abs(qq[t] - a[t] / b[t]) < 1e-12 && a[count - 2] == null && a[count - 1] != null;   // AAPL trades billions a day: the unit is $M, not a scale slip
      const labels = indLabel(d21) === "average dollar volume 21" && indLabel(q) === "average dollar volume 21 \u00f7 average dollar volume 63" && s21 === "dvol:21" && sq === "dvol:21~/~dvol:63";
      ok = opens21 && listed && math && labels;
      note = "opens at 21 with a window box=" + opens21 + ", the ratio pickers list it=" + listed + " | AAPL last bar: $ volume 21 = " + (a[t] == null ? "null" : a[t].toFixed(1)) + " $M vs the candles' own " + want.toFixed(1) + ", 21/63 = " + (qq[t] == null ? "null" : qq[t].toFixed(3)) + "; math=" + math + " labels=" + labels;
    } catch (e) { note = "ERR " + e.message; }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = perWas; flush(); }
    log(ok, "$ volume: the mean day's dollar volume over a window, in $M, served equal to the candles' own; a ratio can read it", note);
  });
  await step("beta vs SPY: an indicator of cov / var over a window of daily returns; opens at 252 with a window box; served equal to a hand regression over the two candle series; a ratio can read it", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indType").value = "beta"; $("indType").dispatchEvent(new Event("change")); flush();
      const opens252 = $("indPeriod").value === "252" && $("indPeriodLbl").textContent === "candles" && $("indUnit").style.display === "none";
      $("indAdd").click(); const d = activeInds[activeInds.length - 1];
      $("indType").value = "ratio"; $("indType").dispatchEvent(new Event("change")); flush();
      const listed = [...$("indRatA").options].some(o => o.value === String(d.id));
      const spec = indSpec(d, 0, 10);
      const [r, c, m] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=1D").then(x => x.json())]);
      const k = c.candles, t = k.length - 1, spy = new Map(m.candles.map(x => [x.date, x.c]));
      const pairs = [];                                          // the hand regression: the last 252 return pairs by date
      for (let i = t; i >= 1 && pairs.length < 252; i--) { const a = spy.get(k[i].date), b = spy.get(k[i - 1].date); if (k[i].c != null && k[i - 1].c != null && a != null && b != null) { pairs.push([k[i].c / k[i - 1].c - 1, a / b - 1]); } }
      const n = pairs.length, mi = pairs.reduce((s, p) => s + p[0], 0) / n, mm = pairs.reduce((s, p) => s + p[1], 0) / n;
      const want = pairs.reduce((s, p) => s + (p[0] - mi) * (p[1] - mm), 0) / pairs.reduce((s, p) => s + (p[1] - mm) * (p[1] - mm), 0);
      const a = r.cols[spec];
      const math = a[t] != null && Math.abs(a[t] - want) < 1e-6 && a[10] == null && a[t] > 0.3 && a[t] < 3;   // AAPL's beta is a sane number, equal to the regression to 1e-6
      const labels = indLabel(d) === "beta 252" && spec === "beta:252";
      ok = opens252 && listed && math && labels;
      note = "opens at 252 with a window box=" + opens252 + ", the ratio pickers list it=" + listed + " | AAPL last bar: beta 252 = " + (a[t] == null ? "null" : a[t].toFixed(4)) + " vs the hand regression " + want.toFixed(4) + " over " + n + " pairs; math=" + math + " labels=" + labels;
    } catch (e) { note = "ERR " + e.message; }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = perWas; flush(); }
    log(ok, "beta vs SPY: cov / var over a window of daily returns, served equal to a hand regression over the two candle series; a ratio can read it", note);
  });
  const KEPT_STEP = "kept connections: the page's requests reuse the browser's few connections to the server (HTTP/1.1) - thirty heartbeats in a row open at most one new connection";
  await step(KEPT_STEP, async () => {
    let ok = false, note = "";
    try {
      performance.clearResourceTimings();
      for (let i = 0; i < 30; i++) { await fetch("/ping?k=" + i); }
      await new Promise(r => setTimeout(r, 300));                                   // the browser files a timing entry a moment after its request completes
      const es = performance.getEntriesByType("resource").filter(e => /\/ping\?k=/.test(e.name));
      const fresh = es.filter(e => e.connectEnd > e.connectStart).length, protos = [...new Set(es.map(e => e.nextHopProtocol))];
      ok = es.length === 30 && fresh <= 1 && protos.length === 1 && protos[0] === "http/1.1";
      note = es.length + " heartbeats, " + fresh + " on a new connection, protocol " + protos.join(", ");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, KEPT_STEP, note);
  });
  await step("the Books pane: /books serves every book with its state replayed from its ledger (name, mode, rule, list, capital, equity, positions, resting orders, status); the pane draws a row per book with pause / resume / remove; a command for a book that does not exist is refused", async () => {
    let ok = false, note = "";
    try {
      const d = await fetch("/books").then(r => r.json());
      const b = (d.books || []).find(x => !x.mirror_of && x.mode !== "sim"), bn = b ? b.name : "?";   // the repo's paper book, whichever it is (books/*.json)
      const shape = !!b && ["mode", "rule", "list", "slots", "capital", "status", "cash", "equity", "positions", "resting", "curve", "tail"].every(k => k in b) && ["sim", "ibkr-paper", "ibkr-live"].includes(b.mode);
      const bmk = (b && b.broker && b.broker.view && b.broker.view.positions) || {}, newestDay = dates[dates.length - 1];   // A POSITION'S MARK IS THE PANE'S NOW, A MARK SAYS ITS MOMENT (2026-10-31): the broker's mark where it marks, else a close between the book's last decided day and the data's newest
      const rowsNow = !!b && b.positions.every(p => p.mark == null ? p.mark_at == null : (bmk[p.ticker] && bmk[p.ticker].mark != null ? (p.mark_at === "IBKR" && Math.abs(p.mark - bmk[p.ticker].mark) < 1e-6) : (typeof p.mark_at === "number" && (!b.last_t || nyDate(p.mark_at) >= b.last_t) && nyDate(p.mark_at) <= newestDay)) && (p.mark_pct == null || Math.abs(p.mark_pct - 100 * (p.mark / p.entry - 1)) < 1e-6));
      const consistent = !!b && rowsNow && (!b.curve.length || b.equity === b.curve[b.curve.length - 1][1]) && b.resting.every(o => o.qty > 0 && ["BUY", "SELL"].includes(o.side));
      const wasOpen = _dockOpen.books; _dockOpen.books = true; _dockFocusPanel = "books"; _booksData = d; flush();
      const row = $("booksBody").querySelector(`.bookrow[data-book="${bn}"]`);
      const m = (d.books || []).find(x => x.name === bn + ".mirror"), mrow = $("booksBody").querySelector(`.bookrow[data-book="${bn}.mirror"]`);   // THE MIRROR (2026-09-29): comes with the paper book, its own row right after it
      const mirrored = !!m && m.mirror_of === bn && m.mode === "sim" && !!mrow && mrow.textContent.includes("mirror of " + bn) && !!m.gap && "equity_now" in m.gap && Array.isArray(m.gap.fills) && mrow.querySelectorAll("button").length === 0 && !mrow.querySelector("input.capbox")   // no controls of its own (2026-09-29): it takes the commands of its book
        && (d.books || []).findIndex(x => x.name === bn + ".mirror") === (d.books || []).findIndex(x => x.name === bn) + 1;
      const drawn = !!row && !!b.rule_words && row.textContent.includes(b.rule_words) && [...row.querySelectorAll("span")].some(x => x.title === b.rule) && row.textContent.includes("resting for the next bar") && [...row.querySelectorAll("button")].filter(x => ["pause", "resume", "remove"].includes(x.textContent.trim())).length === 3 && !!row.querySelector("input.capbox") && [...row.querySelectorAll("button")].some(x => x.textContent.trim() === "set");   // the three commands, and the allocation box with its set button (the capital command, 2026-09-28)
      const refused = await fetch("/books/cmd?name=nosuchbook&cmd=pause", { method: "POST" }).then(r => r.status === 400);
      const badCmd = await fetch("/books/cmd?name=" + bn + "&cmd=explode", { method: "POST" }).then(r => r.status === 400);
      const mirrorCmd = await fetch("/books/cmd?name=" + bn + ".mirror&cmd=pause", { method: "POST" }).then(r => r.status === 400);   // a mirror is not addressed: its book is
      _dockOpen.books = wasOpen; flush();
      ok = shape && consistent && drawn && refused && badCmd && mirrored && mirrorCmd;
      note = bn + " served=" + !!b + " shape=" + shape + " the equity the curve's last completed date's, every row marked now with its moment said=" + consistent + " row drawn with three commands=" + drawn + " unknown book refused=" + refused + " unknown command refused=" + badCmd + " command to a mirror refused=" + mirrorCmd + " mirror row after it with the gap, no controls of its own=" + mirrored + (b ? " | " + b.status + ", equity " + b.equity + ", " + b.resting.length + " resting, last " + b.last_t : "");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, "the Books pane: /books serves every book with its state replayed from its ledger; the pane draws a row per book with pause / resume / remove; a paper book's mirror comes right after it with the gap; unknown book or command refused", note);
  });
  await step("a book says what became of an opening order: IBKR's reason, the market order sent in its place, its fill and its slip against the official open", async () => {
    let ok = false, note = "";
    const was = { data: _booksData, open: _dockOpen.books };
    try {
      const d = await fetch("/books").then(r => r.json());
      const b = (d.books || []).find(x => !x.mirror_of && x.mode !== "sim");
      const served = !!b && Array.isArray(b.opening_ends);
      const reason = "Cancelled by System: At the open order can not be executed.";
      const hand = JSON.parse(JSON.stringify(d));
      hand.books.find(x => x.name === b.name).opening_ends = [
        { t: "2026-11-02", at: "20261102-09:30:31", ticker: "XOM", side: "BUY", qty: 13, status: "Cancelled", reason, sent: "x_XOM_1r_follow", sent_at: "20261102-09:30:33", failed: null, price: 181.8, open: 180, slip: 1 },
        { t: "2026-11-02", at: "20261102-09:30:31", ticker: "DELL", side: "BUY", qty: 5, status: "Cancelled", reason, sent: "x_DELL_1r_follow", sent_at: "20261102-09:30:33", failed: "RuntimeError: no session", price: null, open: null, slip: null },
        { t: "2026-11-02", at: "20261102-09:30:40", ticker: "V", side: "SELL", qty: 6, status: "Cancelled", reason: "" }];
      _dockOpen.books = true; _dockFocusPanel = "books"; _booksData = hand; flush();
      const row = $("booksBody").querySelector(`.bookrow[data-book="${b.name}"]`), text = row ? row.textContent : "";
      const said = text.includes("IBKR ended its opening order at 20261102-09:30:31 (" + reason + ")") && text.includes("filled 181.80, 1.00 % worse than the official open 180.00")
        && text.includes("its market order's sending failed, its state not known: RuntimeError: no session") && text.includes("sell 6 V: IBKR ended its opening order at 20261102-09:30:40 (Cancelled) · not sent again");
      ok = served && said;
      note = "served " + served + " · said " + said + (said ? "" : " · " + text.slice(0, 500));
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { _booksData = was.data; _dockOpen.books = was.open; flush(); }
    log(ok, "a book says what became of an opening order: IBKR's reason, the market order sent in its place, its fill and its slip against the official open", note);
  });
  await step("a paper book from the Strategy pane (2026-10-25): a saved mix's editor offers 'paper trade' (its capital, its mode); pressed, /books/new writes books/<slug>.json and the Books pane opens on the new book - a mix book, running, its sleeves named; pressed again it is refused (the name is taken)", async () => {
    let ok = false, note = "";
    const stratWas = $("strategy").value, wasOpen = _dockOpen.books;
    try {
      const mixes = await fetch("/mixes").then(r => r.json());
      const name = Object.keys(mixes.mixes || {}).find(n => !mixes.mixes[n].pairs);   // a mix of sleeves: every pair of a set has no paper book yet, and its editor says so
      if (!name) { throw new Error("no saved mix of sleeves on the test server"); }
      $("strategy").value = "mix:" + name; setStrategy($("strategy").value); flush();
      const modeSel = $("mixEd").querySelector('select[data-mf="bookMode"]'); modeSel.value = "sim"; modeSel.dispatchEvent(new Event("change", { bubbles: true })); flush();
      const btn = $("mixEd").querySelector('button[data-mact="trade"]');
      const offered = !!btn && !btn.disabled;
      const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
      const before = await fetch("/books").then(r => r.json());
      const had = (before.books || []).some(b => b.name === slug);
      _mixSay = ""; $("mixEd").querySelector('button[data-mact="trade"]').click();   // the button as it stands NOW (2026-10-28, the gate red at 09:12): the chart's render draws the editor again whenever anything lands, and /books was awaited in between - a click on the button taken before it lands on a detached node and reaches no handler
      for (let i = 0; i < 100 && !_mixSay; i++) { await new Promise(res => setTimeout(res, 100)); }   // the press answers (the server validates the mix's sleeves and writes the file)
      for (let i = 0; i < 100 && !$("booksBody").querySelector(`.bookrow[data-book="${slug}"]`); i++) { await new Promise(res => setTimeout(res, 100)); }   // the Books pane reads /books
      const after = await fetch("/books").then(r => r.json());
      const b = (after.books || []).find(x => x.name === slug);
      const made = !had && !!b && b.mode === "sim" && b.rule === "mix:" + name && b.mix === name && b.status === "running" && String(b.rule_words).startsWith("the mix " + name) && b.fills === 0 && b.sleeves !== null && b.list && !("names" in b.list);
      const opened = _dockOpen.books && !!$("booksBody").querySelector(`.bookrow[data-book="${slug}"]`) && $("booksBody").querySelector(`.bookrow[data-book="${slug}"]`).textContent.includes("no reset yet");
      const again = await fetch("/books/new?mix=" + encodeURIComponent(name) + "&capital=100000&mode=sim", { method: "POST" }).then(r => r.status === 400);
      const said = String(_mixSay).includes("paper book " + slug);
      ok = offered && made && opened && again && said;
      note = "mix " + name + " offered=" + offered + " book " + slug + " made, running=" + made + " Books pane opened on it=" + opened + " a second press refused=" + again + " the editor says so=" + said + (made ? "" : " | " + JSON.stringify({ had, b: b && { mode: b.mode, rule: b.rule, mix: b.mix, status: b.status, words: b.rule_words, fills: b.fills, sleeves: b.sleeves } }) + " say=" + _mixSay);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    $("strategy").value = stratWas; setStrategy(stratWas); _dockOpen.books = wasOpen; flush();
    log(ok, "a paper book from the Strategy pane: 'paper trade' on a saved mix writes the book; the Books pane opens on it; the name taken is refused", note);
  });

  await step("strategy chip: it opens as the plain swing turn of the swings indicator on the chart and its trades ARE the swing turn chip's (result, drawdown, worst cost); a condition added in the editor (the ratio above 1.6) keeps only entries whose ratio at the PREVIOUS close was that high; an OR line and NOT work; the rule reads as text; a removed indicator ends the request", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId;
    let ok = false, note = "";
    try {
      const sw = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: "#ffd166", period: 2, unit: "wig" }), r21 = chipOf({ key: "rangepct", id: _indSeq++, color: "#4cc9f0", period: 21 }), wg = chipOf({ key: "wiggle", id: _indSeq++, color: "#b07cff" });
      activeInds.push(sw, r21, wg); const q = chipOf({ key: "ratio", id: _indSeq++, color: "#ff8fab", a: r21.id, b: wg.id }); activeInds.push(q); flush();
      const selectable = !$("indType").querySelector('option[value="rule"]').disabled;   // the real control offers it (a value set in code reaches even a greyed option)
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      const sw0 = activeInds.find(x => x.key === "swings" && !x.autoK && !x.on && !x.sres);   // the first swings indicator a rule can read - the step's own, or one a restored layout holds (one on another source is not)
      const words = await until(() => [sw0, sw, q].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);   // the words are the server's: asked when the editor opens
      const opened = words && d.key === "rule" && _ruleEdId === d.id && ed.style.display !== "none" && ruleText(d) === "buy: at the moment " + ruleLabel(sw0) + " turns up   ·   sell: at the moment " + ruleLabel(sw0) + " turns down";
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      if (sw0 !== sw) { set("buy.0.when", "chip", String(sw.id)); set("sell.0.when", "chip", String(sw.id)); set("sell.0.when", "what", "downturn"); }   // the step's own swings: the turn it is held to
      const unchosen = indSpec(d, 0, 10) === null;     // THE CHIP STATES ITS EXECUTION (2026-10-03): nothing is asked of the server until its entry and exits are chosen
      execUI(set, d, "next_open", "resting");
      const plainSpec = indSpec(d, 0, 10);
      click("addc", "buy.0"); set("buy.0.while.0", "chip", String(q.id));
      const numBox = !!el("buy.0.while.0", "num") && indSpec(d, 0, 10) === null;   // a level's word takes a number: its box appears and the rule is unfinished until it is filled
      set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "num", "1.6");
      const hotSpec = indSpec(d, 0, 10), hotText = ruleText(d);
      set("buy.0.while.0", "not", true); const notSpec = indSpec(d, 0, 10); set("buy.0.while.0", "not", false);
      click("addl", "buy"); set("buy.1", "exec", "next_open"); set("buy.1.while.0", "chip", String(sw.id)); set("buy.1.while.0", "what", "breakup"); click("addc", "buy.1"); set("buy.1.while.0", "chip", "trade");   // a new line comes with a row and states its execution; its moment word makes it the line's moment
      await until(() => rowVocab(d.rule.buy[1].while[0]) !== undefined, 15000); flush();
      set("buy.1.while.0", "what", "below"); set("buy.1.while.0", "num", "0");   // the last trade's gain below 0: after a loss (2026-10-18: the last trade is a line)
      const orText = ruleText(d), orSpec = indSpec(d, 0, 10);
      const sq = indSpec(q, 0, 10);
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D&ind=" + [plainSpec, hotSpec, notSpec, orSpec, "swturnwig:2~xnext_open/resting", sq].map(encodeURIComponent).join(",")).then(x => x.json());
      if (r.error) { throw new Error(r.error); }
      const k = x => x.a + "|" + x.b + "|" + x.pct.toFixed(6) + "|" + x.dd.toFixed(6) + "|" + x.cl.toFixed(6), ratio = r.cols[sq];
      const A = r.rects[plainSpec], B = r.rects["swturnwig:2~xnext_open/resting"], H = r.rects[hotSpec], Nn = r.rects[notSpec], O = r.rects[orSpec];
      const equal = A.length > 50 && A.map(k).join() === B.map(k).join();
      const hotOk = H.length > 0 && H.length < A.length && H.every(x => ratio[x.a - 2] > 1.6) && A.filter(y => !H.some(x => x.a === y.a)).every(y => !(ratio[y.a - 2] > 1.6));   // THE LAW (2026-09-30): the condition is read at the close before the event's candle; the entry is the candle after the event - two candles after the reading
      const notOk = Nn.length > 0 && Nn.every(x => ratio[x.a - 2] != null && !(ratio[x.a - 2] > 1.6));
      const orOk = O.length >= H.length && orText.includes("  |  at the moment " + ruleLabel(sw) + " breaks up, if the last trade's gain % is below 0");
      activeInds.splice(activeInds.indexOf(q), 1); flush();
      const gone = indSpec(d, 0, 10) === null && ruleText(d).includes("(removed)") && !indRequests(0, 10).some(x => x.d === d) && ed.querySelector(".rtext").classList.contains("rbad");
      ok = selectable && opened && unchosen && numBox && specExec(plainSpec) === "next_open/resting" && equal && hotOk && notOk && orOk && gone && hotText.includes(" above 1.6");
      note = "selectable in the strategy dropdown=" + selectable + " | opens as the plain turn with its editor=" + opened + " | a number box for a level, unfinished while empty=" + numBox + " | VOO: " + A.length + " trades = the swing turn chip's " + B.length + " with their numbers: " + equal + " | ratio > 1.6: " + H.length + " trades, every one entered after a close with the ratio that high and every refused one not: " + hotOk + " | NOT: " + Nn.length + " trades, none of them after a close above 1.6: " + notOk + " | OR: " + O.length + " trades, the text " + orOk + " | removed indicator ends the request: " + gone + " | " + orText;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
    log(ok, "strategy chip: it opens as the plain swing turn of the swings indicator on the chart and its trades ARE the swing turn chip's; a condition added in the editor keeps only entries whose ratio at the PREVIOUS close was that high; an OR line and NOT work; the rule reads as text; a removed indicator ends the request", note);
  });

  // THE INDICATORS' OWN WORDS (2026-10-05): a MACD cross with the price above a moving average, built through the editor's controls, held to the chart's own served MACD, SMA and closes.
  await step("strategy chip, the indicators' own words: buy when MACD's line crosses above its signal while the price is above SMA 20, sell when it crosses below, at the next open - every entry is the open after a candle where the served MACD line went from at or below its signal to above it with the close before above the served SMA 20, every such candle has its entry, every exit follows a cross below; a moving average offers the price's words, another line's and a number; a beta (it reads a benchmark) is greyed with the engine's reason", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId;
    let ok = false, note = "";
    try {
      const mc = chipOf({ key: "macd", id: _indSeq++, color: "#4cc9f0" }), s20 = chipOf({ key: "sma", id: _indSeq++, color: "#ffd166", period: 20 });
      const rd = chipOf({ key: "beta", id: _indSeq++, color: "#b07cff", period: 63 });   // one the engine refuses: beta reads a benchmark beside the stock
      activeInds.push(mc, s20, rd); flush();
      const hasSw = activeInds.some(x => x.key === "swings" && !x.autoK && !x.on && !x.sres);   // the chart may hold other indicators (a restored layout): the step reads only its own
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      const words = await until(() => [mc, s20, rd].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const empty = hasSw ? d.rule.buy.length === 1 && d.rule.sell.length === 1 : d.rule.buy.length === 0 && d.rule.sell.length === 0;   // it opens as the swing turn of a swings indicator on the chart, or empty with none
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const opt = (sel, id) => [...el(sel, "chip").options].find(o => o.value === String(id));
      const greyed = opt("buy.0.while.0", rd.id).disabled && opt("buy.0.while.0", rd.id).textContent.includes("benchmark") && !opt("buy.0.while.0", mc.id).disabled && !opt("buy.0.while.0", s20.id).disabled;
      set("buy.0.while.0", "chip", String(mc.id)); set("buy.0.while.0", "what", "cross_up_signal");   // a moment word: the row is the line's moment
      set("sell.0.while.0", "chip", String(mc.id)); set("sell.0.while.0", "what", "cross_down_signal");
      click("addc", "buy.0"); set("buy.0.while.0", "chip", "candle");
      const noPart = !el("buy.0.while.0", "what").querySelector("optgroup");   // the candle waits for its part
      set("buy.0.while.0", "part", "close");
      await until(() => rowVocab(d.rule.buy[0].while[0]) !== undefined, 15000); flush();
      const grp = lbl => [...el("buy.0.while.0", "what").querySelectorAll('optgroup[label^="' + lbl + '"] option')];
      const whats = grp("while it").map(o => o.value).join();
      const priceOnly = noPart && whats === "above,below" && grp("the moment it").length === 2 && grp("the moment it").every(o => o.disabled && /this line has its moment/.test(o.textContent));   // the candle's close speaks the one list every line speaks (2026-10-16): its moments greyed - the line has its moment
      set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s20.id));
      execUI(set, d, "next_open", "next_open");
      const spec = indSpec(d, 0, 10), text = ruleText(d);
      const textOk = text === "buy: at the moment " + ruleLabel(mc) + " line crosses above the signal, if close · as the chart is above " + ruleLabel(s20) + " at the close before   ·   sell: at the moment " + ruleLabel(mc) + " line crosses below the signal";
      const ms = indSpec(mc, 0, 10), a20 = indSpec(s20, 0, 10);
      const [r, cj] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D&ind=" + [spec, ms, a20].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D").then(x => x.json())]);
      if (r.error) { throw new Error(r.error); }
      const L = r.cols[ms + ":line"], G = r.cols[ms + ":sig"], S = r.cols[a20], C = cj.candles.map(x => x.c), R = r.rects[spec], N = L.length;
      const known = (...v) => v.every(x => x != null);
      const up = e => known(L[e - 1], G[e - 1], L[e], G[e]) && L[e - 1] <= G[e - 1] && L[e] > G[e];
      const dn = e => known(L[e - 1], G[e - 1], L[e], G[e]) && L[e - 1] >= G[e - 1] && L[e] < G[e];
      const settled = cj.candles.findLastIndex(x => !x.forming);   // the run is cut at the last settled candle: an entry at a forming candle's open (a cross at the last close, during a session) is not in it yet
      const want = []; for (let e = 1; e < N - 1 && e + 1 <= settled; e++) { if (up(e) && known(C[e - 1], S[e - 1]) && C[e - 1] > S[e - 1]) { want.push(e); } }   // the condition is read at the close before the cross's candle
      const ins = R.map(x => x.a - 1), outsOk = R.filter(x => x.why !== "open").every(x => dn(x.b - 1));
      const insOk = C.length === N && R.length > 10 && ins.join() === want.join();
      ok = words && empty && greyed && priceOnly && textOk && specExec(spec) === "next_open/next_open" && insOk && outsOk;
      note = "words asked=" + words + " | opens as the turn or empty=" + empty + " | a beta greyed with the engine's reason=" + greyed + " | SMA 20's conditions: " + whats + " =" + priceOnly + " | text=" + textOk + " (" + text + ") | VOO: " + R.length + " trades; entries = the " + want.length + " candles with an up-cross and the close before above SMA 20: " + insOk + " | every exit after a down-cross: " + outsOk + (insOk ? "" : " | entries " + ins.slice(0, 6) + " want " + want.slice(0, 6));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
    log(ok, "strategy chip, the indicators' own words: a MACD cross with the price above SMA 20, built in the editor, enters exactly after the served MACD's up-crosses with the close before above SMA 20 and exits after its down-crosses; a moving average offers the price's words, another line's and a number; a beta (it reads a benchmark) is greyed with the engine's reason", note);
  });

  await step("a line against another line: EMA 50 crossing above / below SMA 200, built in the editor - its line menu offers only the lines that measure the same (this chart's price lines at any candle size: SMA 200, its weekly EMA 20 - never RSI 14 or SPY's EMA 50); every entry is the open after the served EMA 50 went from at or below the served SMA 200 to above it, every exit after the reverse; switched to the weekly EMA 20, the same against the served weekly line; RSI 14 offers a number and says no line on the chart measures the same", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tk0 = selectedTicker;
      let ok = false, note = "";
      try {
        const e50 = chipOf({ key: "ema", id: _indSeq++, color: "#4cc9f0", period: 50 }), s200 = chipOf({ key: "sma", id: _indSeq++, color: "#ffd166", period: 200 });
        const e20w = chipOf({ key: "ema", id: _indSeq++, color: "#13c08a", period: 20, sres: "1W" }), r14 = chipOf({ key: "rsi", id: _indSeq++, color: "#b07cff", period: 14 });
        const spyE = chipOf({ key: "ema", id: _indSeq++, color: "#f0455a", period: 50, on: ID.SPY });
        activeInds.push(e50, s200, e20w, r14, spyE); flush();
        $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
        const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
        const words = await until(() => [e50, s200, e20w, r14, spyE].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined) && _subjects.kinds.name.parts.every(q => ruleVocab(q.key) !== undefined), 15000);   // every word the menus read: the lines' and the candle's parts' (the candle is offered where a part measures what the line does)
        _ruleEdId = d.id; flush();
        const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
        const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
        const set = (p2, f, v) => { const e2 = el(p2, f); e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
        while (d.rule.buy.length) { click("dell", "buy.0"); }
        while (d.rule.sell.length) { click("dell", "sell.0"); }
        click("addl", "buy"); click("addl", "sell");
        set("buy.0.while.0", "chip", String(e50.id)); set("buy.0.while.0", "what", "cross_up");
        const offAll = [...el("buy.0.when", "obj").options].filter(o => o.value && !o.disabled && o.value !== "line").map(o => o.value);   // 'a line built here' is offered to every row (2026-10-22): not a line of the chart
        const takesNum = offAll.includes("num");
        const offIds = offAll.filter(v => v !== "num" && v !== "candle").map(v => +v), offered = offAll.join();   // the candle beside the lines (2026-10-16): its price parts measure this chart's price
        const PL = ["sma", "ema", "kama", "vwema", "wma", "hull"];   // the chart may hold other indicators (a restored layout): every one offered must be this chart's price line
        const offeredOk = takesNum && offIds.includes(s200.id) && offIds.includes(e20w.id) && !offIds.includes(r14.id) && !offIds.includes(spyE.id) && offIds.includes(e50.id) && offAll.includes("candle")
          && offIds.every(id => { const x = activeInds.find(y => y.id === id); return !!x && PL.includes(x.key) && (!x.on || x.on === tk0); });
        set("buy.0.when", "obj", String(s200.id));
        set("sell.0.while.0", "chip", String(e50.id)); set("sell.0.while.0", "what", "cross_down"); set("sell.0.when", "obj", String(s200.id));
        execUI(set, d, "next_open", "next_open");
        const text = ruleText(d), textOk = text === "buy: at the moment " + ruleLabel(e50) + " crosses above " + ruleLabel(s200) + "   ·   sell: at the moment " + ruleLabel(e50) + " crosses below " + ruleLabel(s200);
        const cj = await fetch("/candles?ticker=" + encodeURIComponent(tk0) + "&res=1D").then(x => x.json());
        const settled = cj.candles.findLastIndex(x => !x.forming);   // the run is cut at the last settled candle
        const judge = async other => {                 // the rule's trades against the served lines: entries the open after an up-cross, exits after a down-cross
          const spec = indSpec(d, 0, 10), a = indSpec(e50, 0, 10), b = indSpec(other, 0, 10);
          const r = await fetch("/indicators?ticker=" + encodeURIComponent(tk0) + "&res=1D&ind=" + [spec, a, b].map(encodeURIComponent).join(",")).then(x => x.json());
          if (r.error) { throw new Error(r.error); }
          const A = r.cols[a], B = r.cols[b], R = r.rects[spec] || [], N = A.length;
          const known = (...v) => v.every(x => x != null);
          const up = e => known(A[e - 1], B[e - 1], A[e], B[e]) && A[e - 1] <= B[e - 1] && A[e] > B[e];
          const dn = e => known(A[e - 1], B[e - 1], A[e], B[e]) && A[e - 1] >= B[e - 1] && A[e] < B[e];
          const want = []; let pos = false;
          for (let e = 1; e < N - 1 && e + 1 <= settled; e++) { if (!pos && up(e)) { want.push(e + 1); pos = true; } else if (pos && dn(e)) { pos = false; } }
          const ins = R.map(x => x.a), outsOk = R.filter(x => x.why !== "open").every(x => dn(x.b - 1));
          return { n: R.length, ok: R.length >= 3 && ins.join() === want.join() && outsOk, ins: ins.slice(0, 5), want: want.slice(0, 5), spec };
        };
        const daily = await judge(s200);
        set("buy.0.when", "obj", String(e20w.id)); set("sell.0.when", "obj", String(e20w.id));
        const weekly = await judge(e20w);
        set("buy.0.when", "chip", String(r14.id)); set("buy.0.when", "what", "cross_up");
        const ro = [...el("buy.0.when", "obj").options], rsiOk = ro[0].value === "num" && ro.filter(o => o.value && o.value !== "num" && o.value !== "line").map(o => o.value).join() === String(r14.id) && !!el("buy.0.when", "num");   // a number, or RSI 14 itself read at another offset (2026-10-16) - no other line and no candle measures RSI
        ok = words && offeredOk && textOk && daily.ok && weekly.ok && rsiOk;
        note = "words asked=" + words + " | the line menu offers SMA 200 and the weekly EMA 20, never RSI or SPY's EMA, only this chart's price lines=" + offeredOk + " (" + offered + ") | text=" + textOk + " (" + text + ") | against SMA 200: " + daily.n + " trades, entries after up-crosses, exits after down-crosses=" + daily.ok + (daily.ok ? "" : " " + daily.ins + " want " + daily.want) + " | against the weekly EMA 20: " + weekly.n + " trades=" + weekly.ok + (weekly.ok ? "" : " " + weekly.ins + " want " + weekly.want) + " | RSI 14: a number or itself, no candle, no other line=" + rsiOk;
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
      log(ok, "a line against another line: EMA 50 crossing SMA 200, built in the editor, trades exactly at the served lines' crosses; its line menu offers only this chart's price lines (SMA 200, the weekly EMA 20 - never RSI or SPY's EMA); against the weekly EMA 20 it trades at the served weekly line's crosses; RSI offers a number and says no line measures the same", note);
    } finally { back(); }
  });

  // A CLUSTER TRADED (2026-10-06, library/basket_strategy.py): a buy / sell strategy on a group average buys its members together at the next open and sells them together.
  await step("strategy chip on a group average: its members are bought together at the next open and sold together - a trade's % by hand from their own candles, bought and held (each member's share its close over its birth close at the decision); a rule reading highs and lows is refused, saying why; on a stock the same strategy trades with no refusal", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig strategy";
      const mc = chipOf({ key: "macd", id: _indSeq++, color: "#4cc9f0" }), at = chipOf({ key: "atr", id: _indSeq++, color: "#b07cff", period: 14 });
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: { chip: mc.id, what: "cross_up_signal", obj: null }, while: [] }], sell: [{ when: { chip: mc.id, what: "cross_down_signal", obj: null }, while: [] }] } }), "next_open", "next_open");
      $("groupAvg").value = "hold"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true }));   // BOUGHT AND HELD (2026-11-02): a trade buys at the line's weights since the birth and never rebalances - computable by hand
      const d2 = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: { chip: mc.id, what: "cross_up_signal", obj: null }, while: [{ chip: at.id, what: "above", obj: { num: 1 }, not: false }] }], sell: [{ when: { chip: mc.id, what: "cross_down_signal", obj: null }, while: [] }] } }), "next_open", "next_open");
      chartGroupAvg("rig strategy", rigRecipe(dates.length - 600, 1, 3), "suite");
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      activeInds.push(mc, at, d, d2); flush();
      const legend = () => $("priceChart").textContent;   // the price pane's legend: its lines are the pane's SVG text
      const refusedSaid = "not drawn: a cluster's line has its closes alone: ATR 14 reads highs, lows or volume";
      const onGroup = await until(() => { paint(); return selectedTicker === key && legend().includes(refusedSaid) && /[+\-\u2212]\d+\.\d%/.test(legend()) && !legend().includes("a strategy trades a security"); }, 30000);
      const sp = indSpec(d, 0, 10), addr = seriesQuery(key, "1D", undefined, undefined, undefined, groupLens(key));   // the chart's own address: its averaging included
      const [r, line] = await Promise.all([fetch("/indicators?" + addr + "&ind=" + encodeURIComponent(sp)).then(x => x.json()), fetch("/candles?" + addr).then(x => x.json())]);
      if (r.error || line.error) { throw new Error(r.error || line.error); }
      const R = (r.rects || {})[sp] || [], x = R.find(t => t.why !== "open"), mem = sgm(key).members || [], born = sgm(key).born;
      const afterBorn = R.length > 0 && R.every(t => line.candles[t.a].t >= born);   // every entry's candle begins at or after the moment the basket exists   // THE ENGINE REFUSES THE BASKET BEFORE IT EXISTS (2026-10-08): its line's past is drawn, never traded
      const day = {};
      for (const t of mem) { day[t] = {}; for (const c of (await fetch("/candles?ticker=" + t + "&res=1D").then(y => y.json())).candles) { day[t][c.date] = c; } }
      const L = line.candles, dec = x ? L[x.a - 1].date : null, ea = x ? L[x.a].date : null, eb = x ? L[x.b].date : null;
      const traded = x ? mem.filter(t => day[t][dec]) : [];
      const birthC = t => { let best = null; for (const c of Object.values(day[t])) { if (c.tEnd <= born && (!best || c.tEnd > best.tEnd)) { best = c; } } return best ? best.c : null; };   // each member's close at the birth
      const raw = x ? Object.fromEntries(traded.map(t => [t, day[t][dec].c / birthC(t)])) : {}, tot = Object.values(raw).reduce((a, v) => a + v, 0);   // THE LINE'S WEIGHTS at the decision: each member's close / its birth close
      const hand = x ? traded.reduce((v, t) => v + (raw[t] / tot) * day[t][eb].o / day[t][ea].o, 0) - 1 : null;
      const pctOk = !!x && R.length >= 5 && traded.length === 3 && Math.abs(hand * 100 - x.pct) < 1e-6;
      selectedTicker = ID.AAPL; flush();
      const onStock = await until(() => { paint(); const bv = _shownBv; return bv && bv.t === ID.AAPL && !legend().includes("not drawn: a strategy") && /[+\-\u2212]\d+\.\d%/.test(legend()); }, 30000);
      ok = onGroup && pctOk && afterBorn && onStock;
      note = "group average: trades drawn, the rule reading ATR refused saying why, no 'trades a security' refusal=" + onGroup + " | " + R.length + " trades; the first, decided " + dec + ": the members bought at " + ea + "'s open and sold at " + eb + "'s, by hand " + (hand == null ? "-" : (hand * 100).toFixed(4)) + " %, the box " + (x ? x.pct.toFixed(4) : "-") + " %: " + pctOk + " | AAPL: its trades drawn with no refusal=" + onStock;
      note += " | members " + mem.join(" ") + ", chosen at " + nyLabel(born) + "; the line from " + line.candles[0].date + ", every trade bought after that close=" + afterBorn;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("groupAvg").value = "rebal"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); activeInds = keep.slice(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "strategy chip on a group average: the members bought and sold together at the next open, a trade's % by hand from their own candles - bought and held, each member's share its close over its birth close at the decision, open to open; a rule reading highs and lows refused, saying why; on a stock it trades as before", note);
  });

  // A SWING STRATEGY ON A CLUSTER (2026-10-06): the swing turn trades the members together at the next open, as its buy / sell rule twin does.
  await step("strategy chip on a group average, a swing turn: bidirectional on the closes at the next open, it draws its trades and says the short side of a cluster is not built; its trades are its buy / sell rule twin's (when the swings turn up / down), trade for trade", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig swing";
      const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#ffd166", period: 2, unit: "wig", win: 20 });
      const st = chipOf({ key: "swturn", side: "both", input: "cl", unit: "wig", win: 20, period: 2, id: _indSeq++, color: "#13c08a", exec: { entry: "next_open", exit: "next_open" } });
      const tw = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: { chip: sw.id, what: "upturn", obj: null }, while: [] }], sell: [{ when: { chip: sw.id, what: "downturn", obj: null }, while: [] }] } }), "next_open", "next_open");
      chartGroupAvg("rig swing", rigRecipe(dates.length - 700, 1, 4), "suite");
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      activeInds.push(sw, st, tw); flush();
      const legend = () => $("priceChart").textContent;
      const said = await until(() => { paint(); return selectedTicker === key && legend().includes("the short side of a cluster is not built yet") && !legend().includes("not drawn") && /[+\-\u2212]\d+\.\d%/.test(legend()); }, 30000);
      const s1 = indSpec(st, 0, 10), s2 = indSpec(tw, 0, 10), addr = seriesQuery(key, "1D", undefined, undefined, undefined, groupLens(key));
      const r = await fetch("/indicators?" + addr + "&ind=" + [s1, s2].map(encodeURIComponent).join(",")).then(x => x.json());
      if (r.error) { throw new Error(r.error); }
      const k = x => x.a + "|" + x.b + "|" + x.pct.toFixed(6) + "|" + x.why, A = (r.rects || {})[s1] || [], B = (r.rects || {})[s2] || [];
      const same = A.length >= 5 && A.map(k).join() === B.map(k).join();
      ok = said && same && s1.startsWith("swturnbothclwig20:2");
      note = "legend: trades drawn, the short side said, no refusal=" + said + " | " + s1 + ": " + A.length + " trades = its rule twin's " + B.length + ", trade for trade: " + same;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "strategy chip on a group average, a swing turn: it trades the members together at the next open, says the short side of a cluster is not built, and equals its buy / sell rule twin trade for trade", note);
  });

  await step("indicator on another source: SMA 3 added on SPY at weekly candles through the add row on AAPL's daily chart - the SPY pane turns on and draws it under its name; each day carries the last COMPLETED SPY week's 3-week average (never a week not over), checked from SPY's own weekly candles; the rule editor offers it", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, spyWas = $("showSpy").checked;
    const ctl = ["indType", "indOn", "indSres", "indPeriod", "indUnit"].map(id => [id, $(id).value]);
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      $("showSpy").checked = false; $("showSpy").dispatchEvent(new Event("change")); flush();
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush();
      const shown = $("indOn").style.display !== "none" && $("indSres").style.display !== "none";
      const src = "1W";                                                   // the source's candles picked in the add row
      $("indOn").value = ID.SPY; $("indSres").value = src; $("indPeriod").value = "3"; 
      $("indAdd").click();
      const d = activeInds[activeInds.length - 1];
      const named = d.key === "sma" && d.on === ID.SPY && d.sres === src && indLabel(d).endsWith(" · SPY · 1 week") && $("showSpy").checked;
      const drawn = await until(() => { paint(); return !!paneOf(ID.SPY) && paneText(ID.SPY).includes(indLabel(d)); }, 30000);
      const sp = indSpec(d, 0, 10);
      const [r, wk, dl] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(sp)).then(x => x.json()),
                                             fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=1W").then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      if (r.error) { throw new Error(r.error); }
      const W = wk.candles, D = dl.candles, got = r.cols[sp], lastStart = W[W.length - 1].dateStart;
      let bad = 0, n = 0;
      for (let i = 0; i < D.length; i++) {
        if (D[i].date >= lastStart) { break; }                  // the last week may not be over: its days are not judged here
        let j = -1; while (j + 1 < W.length && W[j + 1].date <= D[i].date) { j++; }   // the last week whose last session has passed by this day
        const want = j >= 2 ? (W[j].c + W[j - 1].c + W[j - 2].c) / 3 : null;
        n++;
        if (!((want == null && got[i] == null) || (want != null && got[i] != null && Math.abs(got[i] - want) < 1e-9 * want))) { bad++; }
      }
      const rc = ruleChips(0, 10).find(x => x.x === d), greyed = !!rc && !rc.why;   // a rule reads it (2026-10-06): offered, not greyed
      ok = shown && named && drawn && n > 1000 && bad === 0 && greyed && sp.endsWith("~s" + ID.SPY + "/1W");
      note = "on / candles shown for an SMA=" + shown + " | " + indLabel(d) + ", the SPY pane on=" + named + " | drawn on the SPY pane=" + drawn + " | " + n + " days: each the last completed week's average, mismatches " + bad + " | offered to the rule editor=" + greyed + " (" + (rc && rc.why) + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indType").dispatchEvent(new Event("change")); flush(); $("showSpy").checked = spyWas; selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "indicator on another source: SMA 3 on SPY at weekly candles, added through the add row, drawn on the SPY pane, each day the last completed week's average, offered to the rule editor", note);
  });

  await step("strategy on another source: a swing turn on QQQ at weekly candles, added through the add row on VOO's daily chart - it brings its swings onto QQQ weekly too, draws its trades on the QQQ pane, and every trade is the same strategy's on QQQ's weekly chart: bought and sold inside the same weeks, the same %; held from its buy day to the day before its sale", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, qqqWas = $("showNdq").checked;
    const ctl = ["indType", "indOn", "indSres", "indPeriod", "indUnit", "indInput", "indStop", "indWin"].map(id => [id, $(id).value]), winOnWas = $("indWinOn").checked;
    const n0 = activeInds.length;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.VOO;
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      $("showNdq").checked = false; $("showNdq").dispatchEvent(new Event("change")); flush();
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      const shown = $("indOn").style.display !== "none" && $("indSres").style.display !== "none";
      $("indStop").value = ""; $("indStop").dispatchEvent(new Event("change")); flush();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indWinOn").checked = true; $("indWinOn").dispatchEvent(new Event("change")); flush(); $("indWin").value = "20";
      $("indInput").value = "cl"; await execCtl();
      const src = "1W";                                                   // the source's candles picked in the add row
      $("indOn").value = ID.QQQ; $("indSres").value = src;
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn");
      const sw = activeInds.find(x => x.key === "swings" && x.on === ID.QQQ && x.sres === src && x.input === "cl" && x.unit === "wig" && x.win === 20 && x.period === 2);   // brought along, or one already on the chart (a restored layout)
      const placed = !!d && d.on === ID.QQQ && d.sres === src && !!sw && sw.on === ID.QQQ && sw.sres === src && $("showNdq").checked;
      const drawn = await until(() => { paint(); return /[+\-\u2212]\d+\.\d%/.test(paneText(ID.QQQ)); }, 30000);
      const sp = indSpec(d, 0, 10), base = sp.replace("~s" + ID.QQQ + "/1W", "");
      const [r, rw, wk, dl] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D&ind=" + encodeURIComponent(sp)).then(x => x.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1W&ind=" + encodeURIComponent(base)).then(x => x.json()),
                                                 fetch("/candles?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1W").then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D").then(x => x.json())]);
      if (r.error || rw.error) { throw new Error(r.error || rw.error); }
      const D = dl.candles, W = wk.candles, A = ((r.rects || {})[sp] || []).filter(x => x.why !== "open"), B = ((rw.rects || {})[base] || []).filter(x => x.why !== "open");
      const inWeek = (date, w) => date >= W[w].dateStart && date <= W[w].date;
      const same = A.length >= 5 && A.length === B.length && A.every((x, i) => inWeek(D[x.a].date, B[i].a) && inWeek(D[x.b].date, B[i].b) && Math.abs(x.pct - B[i].pct) < 1e-9);
      const sig = (r.cols || {})[sp + ":sig"] || [], held = A.every(x => { for (let k = x.a; k < x.b; k++) { if (sig[k] !== 1) { return false; } } return sig[x.b] === 0; });
      ok = shown && placed && drawn && same && held && sp.endsWith("~s" + ID.QQQ + "/1W");
      note = "on / candles shown for a swing turn=" + shown + " | the turn and its swings on QQQ weekly, the QQQ pane on=" + placed + " | trades drawn on the QQQ pane=" + drawn + " | " + A.length + " trades = QQQ weekly chart's " + B.length + ", same weeks and %=" + same + " | held buy day .. day before the sale=" + held + " | dock " + dockShape() + " | QQQ pane " + Math.round(paneOf(ID.QQQ).getBoundingClientRect().width) + "x" + Math.round(paneOf(ID.QQQ).getBoundingClientRect().height) + " '" + paneText(ID.QQQ).slice(0, 80) + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indWinOn").checked = winOnWas; $("indType").dispatchEvent(new Event("change")); flush(); $("showNdq").checked = qqqWas; selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "strategy on another source: a swing turn on QQQ weekly added through the add row on a daily chart, drawn on the QQQ pane, its trades the QQQ weekly chart's (same weeks, same %), held from its buy day", note);
  });

  // started in 2022). Since 2026-10-08 a basket's line carries its past, so the chart that begins after its source is a young name: GE Vernova, listed 2024-04.
  await step("on another source beside a chart that begins mid-history: on GEV (listed 2024-04), QQQ's weekly swing turn reads QQQ from its start (its trades show from the chart's first months) and QQQ's weekly swings put nothing from before the chart on its first candle", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, qqqWas = $("showNdq").checked;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = ID.GEV;
      chartAtCursor(key, undefined, undefined, dates.length - 1);   // the window at the live edge: GEV's own months
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#7bd88f", period: 2, unit: "wig", win: 20, on: ID.QQQ, sres: "1W" });
      const st = chipOf({ key: "swturn", input: "cl", unit: "wig", win: 20, period: 2, id: _indSeq++, color: "#13c08a", exec: { entry: "next_open", exit: "next_open" }, on: ID.QQQ, sres: "1W" });
      activeInds.push(sw, st); $("showNdq").checked = true; flush();
      const drawn = await until(() => { paint(); return selectedTicker === key && /[+\-\u2212]\d+\.\d%/.test(paneText(ID.QQQ)); }, 30000);
      const s1 = indSpec(sw, 0, 10), s2 = indSpec(st, 0, 10), addr = seriesQuery(key, "1D", undefined, undefined, undefined, groupLens(key));
      const r = await fetch("/indicators?" + addr + "&ind=" + [s1, s2].map(encodeURIComponent).join(",")).then(x => x.json());
      if (r.error) { throw new Error(r.error); }
      const mk = (r.marks || {})[s1] || [], R = (r.rects || {})[s2] || [];
      const early = R.length > 0 && R[0].a < 63;                                  // a trade within the chart's first three months: the warm-up was QQQ's own history
      const piled = mk.filter(m => m.t === 0).length;
      ok = drawn && early && piled === 0 && mk.length > 0;
      note = "drawn on the QQQ pane=" + drawn + " | " + R.length + " trades, the first from chart candle " + (R[0] ? R[0].a : "-") + " (within the first 3 months=" + early + ") | " + mk.length + " swing marks, " + piled + " on the first candle" + " | dock " + dockShape() + " | QQQ pane " + Math.round(paneOf(ID.QQQ).getBoundingClientRect().width) + "x" + Math.round(paneOf(ID.QQQ).getBoundingClientRect().height) + " '" + paneText(ID.QQQ).slice(0, 80) + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); $("showNdq").checked = qqqWas; selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "on another source beside a chart that begins mid-history: QQQ's weekly swing turn reads QQQ from its start, and nothing from before the chart lands on its first candle", note);
  });

  await step("rule reading another source: MACD's cross on AAPL while SPY is above its own 3-week SMA (an SMA added on SPY at weekly candles), built in the editor - every entry is the open after an up-cross whose close before had SPY's last COMPLETED week above its 3-week average, checked from SPY's own weekly candles; every such cross has its entry", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, edWas = _ruleEdId;
    const ctl = ["indType", "indOn", "indSres", "indPeriod", "indUnit"].map(id => [id, $(id).value]);
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush();
      $("indOn").value = ID.SPY; $("indSres").value = "1W"; $("indPeriod").value = "3"; $("indAdd").click();
      const sm = activeInds[activeInds.length - 1];
      const mc = chipOf({ key: "macd", id: _indSeq++, color: "#4cc9f0" }); activeInds.push(mc); flush();
      $("indOn").value = ""; $("indSres").value = "";
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      const words = await until(() => [sm, mc].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const offered = !el("buy.0.while.0", "chip").querySelector('option[value="' + sm.id + '"]').disabled;
      set("buy.0.while.0", "chip", String(mc.id)); set("buy.0.while.0", "what", "cross_up_signal");
      set("sell.0.while.0", "chip", String(mc.id)); set("sell.0.while.0", "what", "cross_down_signal");
      click("addc", "buy.0"); set("buy.0.while.0", "chip", "candle"); set("buy.0.while.0", "part", "close"); set("buy.0.while.0", "sec", sm.on); set("buy.0.while.0", "res", sm.sres);   // SPY's own close at its own candles (2026-10-16: the candle's close is a line of its own)
      await until(() => rowVocab(d.rule.buy[0].while[0]) !== undefined, 15000); flush();
      set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(sm.id));
      execUI(set, d, "next_open", "next_open");
      const sp = indSpec(d, 0, 10), ms = indSpec(mc, 0, 10), text = ruleText(d);
      const [r, wk, dl] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + [sp, ms].map(encodeURIComponent).join(",")).then(x => x.json()),
                                             fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=1W").then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      if (r.error || (r.meta && r.meta[sp] && r.meta[sp].error)) { throw new Error(r.error || r.meta[sp].error); }
      const W = wk.candles, D = dl.candles, L = r.cols[ms + ":line"], G = r.cols[ms + ":sig"], R = r.rects[sp] || [], N = Math.min(D.length, L.length);
      const lastWeek = i => { let j = -1; while (j + 1 < W.length && W[j + 1].date <= D[i].date) { j++; } return j; };   // the last SPY week whose last session has passed by this day
      const spyAbove = i => { const j = lastWeek(i); return j >= 2 && W[j].c > (W[j].c + W[j - 1].c + W[j - 2].c) / 3; };
      const up = e => L[e - 1] != null && G[e - 1] != null && L[e] != null && G[e] != null && L[e - 1] <= G[e - 1] && L[e] > G[e];
      const lastStart = W[W.length - 1].dateStart, want = [];
      const settled = D.findLastIndex(x => !x.forming);   // the run is cut at the last settled candle: an entry at a forming candle's open is not in it yet
      for (let e = 2; e < N - 1 && e + 1 <= settled; e++) { if (D[e - 1].date < lastStart && up(e) && spyAbove(e - 1)) { want.push(e + 1); } }   // the condition is read at the close before the cross's candle
      const ins = R.map(x => x.a).filter(a => D[a - 2].date < lastStart);
      const same = R.length > 10 && ins.join() === want.join();
      ok = words && offered && same && text.includes(indLabel(sm)) && sp.startsWith("rule:");
      note = "the SPY weekly SMA offered to the rule=" + offered + " | " + text + " | AAPL: " + R.length + " trades; entries = the " + want.length + " up-crosses with SPY's last completed week above its 3-week SMA the close before: " + same + (same ? "" : " | entries " + ins.slice(0, 6) + " want " + want.slice(0, 6));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indType").dispatchEvent(new Event("change")); flush(); _ruleEdId = edWas; flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "rule reading another source: MACD's cross while SPY is above its own 3-week SMA, built in the editor, entries exactly where SPY's last completed week was above it", note);
  });

  await step("rule on a cluster reading QQQ: on a group average chosen at a mid-2022 close, buy when QQQ's daily swings turn up and sell when they turn down - drawn with no refusal, and its trades ARE the same rule's on QQQ's own chart entered from the session after that close (entry and exit days), none before it", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig qqq rule";
      chartGroupAvg("rig qqq rule", rigRecipe(dates.findIndex(d => d >= "2022-06-14"), 5, 8), "suite");
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();
      const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#7bd88f", period: 3, unit: "wig", win: 20, on: ID.QQQ, sres: "1D" });
      const turns = s2 => ({ buy: [{ when: { chip: s2.id, what: "upturn", obj: null }, while: [] }], sell: [{ when: { chip: s2.id, what: "downturn", obj: null }, while: [] }] });
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: turns(sw) }), "next_open", "next_open");
      activeInds.push(sw, d); flush();
      const legend = () => $("priceChart").textContent;
      const drawn = await until(() => { paint(); return selectedTicker === key && !legend().includes("not drawn") && /[+\-\u2212]\d+\.\d%/.test(legend()); }, 60000);
      const sp = indSpec(d, 0, 10), addr = seriesQuery(key, "1D", undefined, undefined, undefined, groupLens(key));
      const own = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#7bd88f", period: 3, unit: "wig", win: 20 }), d2 = RX(chipOf({ key: "rule", id: _indSeq++, color: "#13c08a", rule: turns(own) }), "next_open", "next_open");
      activeInds.push(own, d2);
      const sq = indSpec(d2, 0, 10);
      activeInds.splice(activeInds.indexOf(own), 2);
      const [r, line, rq, qq] = await Promise.all([fetch("/indicators?" + addr + "&ind=" + encodeURIComponent(sp)).then(x => x.json()), fetch("/candles?" + addr).then(x => x.json()),
                                                  fetch("/indicators?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1D&ind=" + encodeURIComponent(sq)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1D").then(x => x.json())]);
      for (const x of [r, line, rq, qq]) { if (x.error) { throw new Error(x.error); } }
      const L = line.candles, Q = qq.candles, first = line.bought;   // the moment the group is bought at the open of (the candle after the one it was chosen from): nothing is traded before it
      const A = ((r.rects || {})[sp] || []).map(x => L[x.a].date + ">" + L[x.b].date);
      const B = ((rq.rects || {})[sq] || []).filter(x => Q[x.a].t >= first).map(x => Q[x.a].date + ">" + Q[x.b].date);   // QQQ's own trades entered from the cluster's purchase candle on
      const same = A.length >= 5 && A.join() === B.join();
      ok = drawn && same && sp.startsWith("rule:");
      note = "drawn, no refusal=" + drawn + " | the cluster from " + nyLabel(first) + ": " + A.length + " trades, the first " + (A[0] || "-") + " | the same rule on QQQ's own chart: " + B.length + " entered after it, the first " + (B[0] || "-") + " | equal day for day: " + same + (same ? "" : " | cluster " + A.slice(0, 4) + " | QQQ " + B.slice(0, 4));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "rule on a cluster reading QQQ: buy when QQQ's swings turn up, sell when they turn down - drawn, and its trades are the same rule's on QQQ's own chart from the session after the close it was chosen at, day for day", note);
  });

  // each candle from its end. Judged over the last sessions before today (today's candles may still be forming).
  await step("indicator on another source at an intraday size: SMA 3 added on SPY at 1-hour candles through the add row on AAPL's 15-minute chart - offered beside daily / weekly / monthly, named, the SPY pane on; each 15-minute candle carries SPY's last COMPLETED regular-session hour's 3-hour average (never an hour not over), checked from SPY's own hourly candles; offered to the rule editor", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, spyWas = $("showSpy").checked;
    const ctl = ["indType", "indOn", "indSres", "indPeriod", "indUnit"].map(id => [id, $(id).value]);
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      setView(days(dates.length - 5, dates.length - 1, "15m"), true);
      $("showSpy").checked = false; $("showSpy").dispatchEvent(new Event("change")); flush();
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush();
      const sizes = [...$("indSres").options].map(o => o.value).join() === ",1D,1W,1M,4h,2h,1h,15m,5m,1m";
      const src = "1h";                                                   // the source's candles picked in the add row
      $("indOn").value = ID.SPY; $("indSres").value = src; $("indPeriod").value = "3"; 
      $("indAdd").click();
      const d = activeInds[activeInds.length - 1];
      const named = d.key === "sma" && d.on === ID.SPY && d.sres === src && indLabel(d).endsWith(" · SPY · 1 hour") && $("showSpy").checked;
      const drawn = await until(() => { paint(); return !!paneOf(ID.SPY) && paneText(ID.SPY).includes(indLabel(d)); }, 30000);
      const sp = indSpec(d, 0, 10), q = "&t0=" + _calT.pre[dates.length - 8] + "&eth=0", qh = "&t0=" + _calT.pre[dates.length - 10] + "&eth=0";
      const [r, hr, qd] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q + "&ind=" + encodeURIComponent(sp)).then(x => x.json()),
                                             fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=1h" + qh).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q).then(x => x.json())]);
      if (r.error) { throw new Error(r.error); }
      const H = hr.candles, D = qd.candles, got = r.cols[sp], today = D[D.length - 1].date;
      let bad = 0, n = 0, j = -1;
      for (let i = 0; i < D.length && D[i].date < today; i++) {
        while (j + 1 < H.length && H[j + 1].tEnd <= D[i].tEnd) { j++; }   // SPY's last hour over by this candle's end
        const want = j >= 2 ? (H[j].c + H[j - 1].c + H[j - 2].c) / 3 : null;
        n++;
        if (!((want == null && got[i] == null) || (want != null && got[i] != null && Math.abs(got[i] - want) < 1e-9 * want))) { bad++; }
      }
      const rc = ruleChips(0, 10).find(x => x.x === d), offered = !!rc && !rc.why;
      ok = sizes && named && drawn && n > 100 && bad === 0 && offered && sp.endsWith("~s" + ID.SPY + "/1h");
      note = "the intraday sizes offered=" + sizes + " | " + indLabel(d) + ", the SPY pane on=" + named + " | drawn on the SPY pane=" + drawn + " | " + n + " fifteen-minute candles: each SPY's last completed hour's average, mismatches " + bad + " | offered to the rule editor=" + offered + " (" + (rc && rc.why) + ")";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indType").dispatchEvent(new Event("change")); flush(); $("showSpy").checked = spyWas; $("showSpy").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "indicator on another source at an intraday size: SMA 3 on SPY at 1-hour candles on AAPL's 15-minute chart, each candle SPY's last completed hour's average", note);
  });

  await step("strategy on another source at an intraday size: a swing turn on QQQ at 1-hour candles, added through the add row on AAPL's 15-minute chart - it brings its swings onto QQQ hourly too, and every trade is the same strategy's on QQQ's 1-hour chart from the same day: bought and sold inside the same hours, the same %; held from the candle bought to the one before the sale", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, qqqWas = $("showNdq").checked;
    const ctl = ["indType", "indOn", "indSres", "indPeriod", "indUnit", "indInput", "indStop", "indWin"].map(id => [id, $(id).value]), winOnWas = $("indWinOn").checked;
    const n0 = activeInds.length;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      setView(days(dates.length - 5, dates.length - 1, "15m"), true);
      $("indType").value = "swturn"; $("indType").dispatchEvent(new Event("change")); flush();
      $("indStop").value = ""; $("indStop").dispatchEvent(new Event("change")); flush();
      $("indUnit").value = "wig"; $("indUnit").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "2";
      $("indWinOn").checked = true; $("indWinOn").dispatchEvent(new Event("change")); flush(); $("indWin").value = "20";
      $("indInput").value = "cl"; await execCtl();
      const src = "1h";                                                   // the source's candles picked in the add row
      $("indOn").value = ID.QQQ; $("indSres").value = src;
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "swturn");
      const sw = activeInds.find(x => x.key === "swings" && x.on === ID.QQQ && x.sres === src && x.input === "cl" && x.unit === "wig" && x.win === 20 && x.period === 2);
      const placed = !!d && d.on === ID.QQQ && d.sres === src && !!sw && $("showNdq").checked;
      const drawn = await until(() => { paint(); return /[+\-\u2212]\d+\.\d%/.test(paneText(ID.QQQ)); }, 60000);
      const sp = indSpec(d, 0, 10), base = sp.replace("~s" + ID.QQQ + "/1h", ""), q = "&t0=" + _calT.pre[dates.length - 15] + "&eth=0";
      const [r, rh, hr, qd] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q + "&ind=" + encodeURIComponent(sp)).then(x => x.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1h" + q + "&ind=" + encodeURIComponent(base)).then(x => x.json()),
                                                 fetch("/candles?ticker=" + encodeURIComponent(ID.QQQ) + "&res=1h" + q).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q).then(x => x.json())]);
      if (r.error || rh.error) { throw new Error(r.error || rh.error); }
      const D = qd.candles, H = hr.candles, today = D[D.length - 1].date;
      const A = ((r.rects || {})[sp] || []).filter(x => x.why !== "open" && D[x.b].date < today), B = ((rh.rects || {})[base] || []).filter(x => x.why !== "open" && H[x.b].date < today);
      const inHour = (c, h) => c.t >= H[h].t && c.t < H[h].tEnd;
      const entered = (x, y) => x.a < 0 ? y.a < 0 : (y.a >= 0 && inHour(D[x.a], y.a));   // a trade entered before the chart begins there on both (a run starts at the series' first candle)
      const same = A.length >= 3 && A.length === B.length && A.every((x, i) => entered(x, B[i]) && inHour(D[x.b], B[i].b) && Math.abs(x.pct - B[i].pct) < 1e-9);
      const sig = (r.cols || {})[sp + ":sig"] || [], held = A.every(x => { for (let k = Math.max(0, x.a); k < x.b; k++) { if (sig[k] !== 1) { return false; } } return sig[x.b] === 0; });
      ok = placed && drawn && same && held && sp.endsWith("~s" + ID.QQQ + "/1h");
      note = "the turn and its swings on QQQ hourly, the QQQ pane on=" + placed + " | trades drawn on the QQQ pane=" + drawn + " | " + A.length + " trades = QQQ's 1-hour chart's " + B.length + ", same hours and %=" + same + " | held from the candle bought to the one before the sale=" + held + " | dock " + dockShape() + " | QQQ pane " + Math.round(paneOf(ID.QQQ).getBoundingClientRect().width) + "x" + Math.round(paneOf(ID.QQQ).getBoundingClientRect().height) + " '" + paneText(ID.QQQ).slice(0, 80) + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indWinOn").checked = winOnWas; $("indType").dispatchEvent(new Event("change")); flush(); $("showNdq").checked = qqqWas; $("showNdq").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "strategy on another source at an intraday size: QQQ's hourly swing turn on AAPL's 15-minute chart has QQQ's 1-hour chart's trades, same hours and %", note);
  });

  await step("rule reading another source at an intraday size: on AAPL's 15-minute chart, in while SPY's price is above its own 3-hour SMA (an SMA on SPY at 1-hour candles), out while below, built in the editor - every trade is where SPY's last COMPLETED hour said so, checked from SPY's own hourly candles: bought on the candle after the one that saw it above, sold on the candle after the one that saw it below", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, edWas = _ruleEdId, spyWas = $("showSpy").checked;
    const ctl = ["indType", "indOn", "indSres"].map(id => [id, $(id).value]);
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      setView(days(dates.length - 5, dates.length - 1, "15m"), true);
      const sm = chipOf({ key: "sma", id: _indSeq++, color: "#4cc9f0", period: 3, unit: "b", on: ID.SPY, sres: "1h" });
      activeInds.push(sm); flush();
      $("indOn").value = ""; $("indSres").value = "";
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush();
      const noSize = $("indSres").style.display === "none" && $("indSresLbl").style.display === "none" && $("indOn").style.display !== "none";   // a rule has no candle size of its own (2026-10-07): "on" stays
      $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      const words = await until(() => ruleVocab(indSpec(sm, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      for (const p2 of ["buy.0.while.0", "sell.0.while.0"]) { set(p2, "chip", "candle"); set(p2, "part", "close"); set(p2, "sec", sm.on); set(p2, "res", sm.sres); }   // a new line comes with its row: SPY's own close at its own candles
      await until(() => rowVocab(d.rule.buy[0].while[0]) !== undefined, 15000); flush();
      set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(sm.id)); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(sm.id));
      execUI(set, d, "next_open", "next_open");
      const text = ruleText(d), legend = () => $("priceChart").textContent;
      const drawn = await until(() => { paint(); return !legend().includes("not drawn") && /[+\-\u2212]\d+\.\d%/.test(legend()); }, 60000);
      const sp = indSpec(d, 0, 10), q = "&t0=" + _calT.pre[dates.length - 8] + "&eth=0", qh = "&t0=" + _calT.pre[dates.length - 10] + "&eth=0";   // SPY's hours from two sessions before the chart: the rule's line reads as much as it needs
      const [r, hr, qd] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q + "&ind=" + encodeURIComponent(sp)).then(x => x.json()),
                                             fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=1h" + qh).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=15m" + q).then(x => x.json())]);
      if (r.error || (r.meta && r.meta[sp] && r.meta[sp].error)) { throw new Error(r.error || r.meta[sp].error); }
      const H = hr.candles, D = qd.candles, today = D[D.length - 1].date, want = [];
      let pos = 0, a0 = null, j = -1;
      while (j + 1 < H.length && H[j + 1].tEnd <= D[0].t) { j++; }   // the run starts at the series' first candle: entering the chart it holds what SPY's hours before said,
      const sma3 = k => (H[k].c + H[k - 1].c + H[k - 2].c) / 3;       // and the decision at the last hour before it fills at the chart's first open
      if (j - 1 >= 2 && H[j - 1].c > sma3(j - 1)) { pos = 1; a0 = -1; }
      if (j >= 2) { if (pos && H[j].c < sma3(j)) { pos = 0; want.push("-1>0"); } else if (!pos && H[j].c > sma3(j)) { pos = 1; a0 = 0; } }
      for (let i = 0; i + 1 < D.length && D[i + 1].date < today; i++) {
        while (j + 1 < H.length && H[j + 1].tEnd <= D[i].tEnd) { j++; }   // SPY's last hour over by this candle's end
        if (j < 2) { continue; }
        const m = (H[j].c + H[j - 1].c + H[j - 2].c) / 3;
        if (!pos && H[j].c > m) { pos = 1; a0 = i + 1; } else if (pos && H[j].c < m) { pos = 0; want.push(a0 + ">" + (i + 1)); }
      }
      const got = ((r.rects || {})[sp] || []).filter(x => x.why !== "open" && D[x.b].date < today).map(x => x.a + ">" + x.b);
      const same = want.length >= 5 && got.join() === want.join();
      const decides = r.meta[sp].decides === sm.sres && legend().includes("decides each line at the close of the candles it reads (1 hour)");   // it reads SPY's hours alone: it decides at each hour's close, and says so
      ok = words && drawn && same && sp.startsWith("rule:") && noSize && decides;
      note = text + " | no candle size of its own: " + noSize + " | decides at each hour's close, said in the legend: " + decides + " (" + r.meta[sp].decides + ") | drawn, no refusal=" + drawn + " | AAPL: " + got.length + " trades; by hand from SPY's hours " + want.length + ", the same candles: " + same + (same ? "" : " | got " + got.slice(0, 5) + " want " + want.slice(0, 5));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); for (const [id, v] of ctl) { $(id).value = v; } $("indType").dispatchEvent(new Event("change")); flush(); $("showSpy").checked = spyWas; $("showSpy").dispatchEvent(new Event("change")); flush(); _ruleEdId = edWas; flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "rule reading another source at an intraday size: in while SPY's price is above its own 3-hour SMA on AAPL's 15-minute chart, every trade where SPY's last completed hour said so - deciding at each hour's close, no candle size of its own, said in the legend", note);
  });

  // lag" - every pick redrew every chart of the stack from nothing). A chart is drawn from its picture alone and again only when its picture
  // changed (THE CHART LIST IS STATE, VIEW-MODELS AND VIEWS): a rule whose rows are not finished asks the server nothing, so no chart's
  // picture changes - its words are read when a strip row is hovered; a finished rule changes every chart's picture (its run is asked)
  await step("a pick in the rule editor redraws no chart while the rule draws nothing - each chart drawn from its picture alone, no draw reading the page besides it; a finished rule's run draws on the charts", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, stackWas = stackMode, edWas = _ruleEdId, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      if (stackMode !== "sectors") { if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); } click($("sectorsBtn")); }
      paint();
      const views = () => [..._charts.values()].map(c => c.view);
      await until(() => { paint(); return _charts.size >= 12; }, 150000);
      await seeEach(b => !!(b._ch.view.drawn && b._ch.view.drawn.kind === "candles"), 150000);
      await new Promise(r => setTimeout(r, 3000)); paint();
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: null, while: [{ chip: null, what: null, obj: null, not: false }], exec: "" }], sell: [] } }), "next_open", "next_open");
      activeInds.push(d); flush(); _ruleEdId = d.id; paint();
      await new Promise(r => setTimeout(r, 1500)); paint();
      DRAW_LEAKS.length = 0;
      const before = views().map(v => v.draws), ms = [];
      for (const v of ["candle", "trade", "candle", "trade", "candle"]) {
        const sel = $("ruleEd").querySelector('select[data-f="chip"]');
        sel.value = v;
        const t0 = performance.now(); sel.dispatchEvent(new Event("change", { bubbles: true })); flush(); ms.push(performance.now() - t0);
      }
      const after = views().map(v => v.draws), redrawn = after.filter((n, i) => n !== before[i]).length;
      const leaks = DRAW_LEAKS.slice();
      // the rule finished: the candle's close crossing above SMA... a row every chart's run can read - its run is asked of the server, every chart's picture changes
      const c = d.rule.buy[0].while[0]; c.chip = "candle"; c.part = "close"; c.what = "above"; c.obj = { num: 0 };
      d.rule.sell = [{ when: null, while: [{ chip: "candle", part: "close", what: "below", obj: { num: 0 }, not: false }], exec: "next_open" }]; paint();   // a buy line and a sell line: a rule the engine runs
      const afterOf = new Map([..._charts.values()].map((c2, i) => [c2, after[i]]));
      const drewRun = await seeEach(b => b._ch.view.draws > afterOf.get(b._ch), 60000);   // each chart as it comes into view: a chart beyond reach asks nothing (THE STACK ASKS WHAT IS IN VIEW)
      ok = redrawn === 0 && leaks.length === 0 && drewRun;   // THE STRUCTURE IS THE PROOF (2026-11-01, the gate red at a 50 ms bound: 32-51 ms a pick in the full run's loaded page) - no chart redrawn, nothing read besides a picture; the time is reported, a bound on a loaded headless browser judges the machine
      note = _charts.size + " charts · five picks: " + redrawn + " charts redrawn, each pick " + ms.map(x => x.toFixed(0)).join("/") + " ms (the change handler + the frame) · draws reading the page besides their picture: " + (leaks.length ? leaks.slice(0, 6).join(" | ") : "none")
        + " · the finished rule redrew every chart=" + drewRun;
    } catch (e) { note = "THREW: " + ((e && e.message) || e); }
    finally { activeInds = keep.slice(); _ruleEdId = edWas; flush(); if (stackMode !== stackWas) { if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); } if (stackWas) { click($(stackWas === "clusters" ? "clustersBtn" : "sectorsBtn")); } } selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "a pick in the rule editor redraws no chart while the rule draws nothing - each chart drawn from its picture alone, no draw reading the page besides it; a finished rule's run draws on the charts", note);
  });

  await step("rule rows switched off: every row of the editor has an on / off checkbox, ticked by default; unticking a condition runs the rule exactly as the rule written without it (the same spec), unticking a line's WHEN row takes the whole line out, ticking back restores it; the rows stay, greyed; the sentence says what runs; every buy line off asks nothing of the server, saying why", async () => {
    const keep = activeInds.filter(d => !d.auto), edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL;
      const mc = chipOf({ key: "macd", id: _indSeq++, color: "#4cc9f0" }), s20 = chipOf({ key: "sma", id: _indSeq++, color: "#ffd166", period: 20, unit: "b" });
      const W = (chip, what) => ({ chip, what, obj: null, not: false }), cp = x => JSON.parse(JSON.stringify(x)), P = (chip, what) => ({ chip: "candle", part: "close", what, obj: { chip }, not: false });
      const mk = rule => (RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule }), "next_open", "next_open"));
      const full = mk({ buy: [{ when: W(mc.id, "cross_up_signal"), while: [P(s20.id, "above")] }], sell: [{ when: W(mc.id, "cross_down_signal"), while: [] }, { when: null, while: [P(s20.id, "below")] }] });
      const noCond = mk({ buy: [{ when: W(mc.id, "cross_up_signal"), while: [] }], sell: cp(full.rule.sell) });
      const oneSell = mk({ buy: cp(full.rule.buy), sell: [cp(full.rule.sell[0])] });
      activeInds.push(mc, s20, full, noCond, oneSell); flush();
      await until(() => [mc, s20].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      _ruleEdId = full.id; flush();
      const ed = $("ruleEd"), onBox = p2 => ed.querySelector('input[data-p="' + p2 + '"][data-f="on"]');
      const toggle = (p2, v) => { const e2 = onBox(p2); e2.checked = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const spec0 = indSpec(full, 0, 10), rows = ["buy.0", "buy.0.while.0", "sell.0", "sell.1", "sell.1.while.0"], ticked = rows.every(p2 => onBox(p2) && onBox(p2).checked);
      toggle("buy.0.while.0", false);
      const condOff = indSpec(full, 0, 10) === indSpec(noCond, 0, 10) && onBox("buy.0.while.0").closest(".rline").classList.contains("roff") && !ruleText(full).split("sell:")[0].includes(ruleLabel(s20));
      toggle("buy.0.while.0", true);
      const back = indSpec(full, 0, 10) === spec0;
      toggle("sell.1", false);
      const lineOff = indSpec(full, 0, 10) === indSpec(oneSell, 0, 10) && onBox("sell.1").closest(".rblk").classList.contains("roff") && !!onBox("sell.1.while.0");
      toggle("sell.1", true);
      toggle("buy.0", false);
      const noneAsked = indSpec(full, 0, 10) === null && /every buy line is switched off/.test(ed.textContent) && /\(every line switched off\)/.test(ruleText(full));
      toggle("buy.0", true);
      const restored = indSpec(full, 0, 10) === spec0 && ed.querySelectorAll(".roff").length === 0;
      ok = !!spec0 && ticked && condOff && back && lineOff && noneAsked && restored;
      note = "every row ticked at first=" + ticked + " | a condition off = the rule without it, greyed, unsaid=" + condOff + " | ticked back=" + back + " | a line off = the rule without that line, greyed=" + lineOff + " | every buy line off: nothing asked, said=" + noneAsked + " | all back=" + restored;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); _ruleEdId = edWas; flush(); selectedTicker = tkWas; paint(); }
    log(ok, "rule rows switched off: a condition or a whole line off runs the rule as if it were not written; the rows stay, greyed; back on restores it", note);
  });

  // Since 2026-11-09 the editor takes nothing of the chart, so its close moves no box: the box is moved by the browser's layout alone - the
  await step("every drawing follows its box: the price pane drawn while the chart's controls stand taller, back again - drawn again at its new size by itself (with its watcher off, the same moves leave it stretched)", async () => {
    const keep = activeInds.slice(), edWas = _ruleEdId, mapWas = _dockOpen.map, tkWas = selectedTicker, typeWas = $("indType").value, padWas = $("stockHead").style.paddingBottom;
    let ok = false, note = "";
    const settle = async (f, ms) => { const s0 = spent(); while (spent() - s0 < ms) { if (f()) { return true; } await new Promise(r => setTimeout(r, 100)); } return false; };   // waits WITHOUT drawing: only the page's own redraw may fix it
    try {
      _dockOpen.map = false; _dockOpen.chart = true; selectedTicker = ID.AAPL;
      setView(days(dates.length - 147, dates.length - 22, "1D"), true);   // a window a month back: at the live edge the minute tick (candleTick, market hours) may draw the pane again inside the control's wait (2026-10-09)
      const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#ffd166", period: 4, unit: "wig", win: 20 });
      activeInds.push(sw); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], pc = $("priceChart"), vb = () => pc.viewBox.baseVal;
      await until(() => { const e = document.querySelector('#priceChart text.tstripTot[data-src="chip' + d.id + '"]'); return vb().height > 0 && e && e.textContent !== "working…" && ![_indS, _candleS].some(st => Object.values(st.map).some(x => x && x.loading)) && !Object.keys(_deriveBusy).length; }, 60000);   // the run and every other reply landed - the indicators' (one request each), the candles' and the treemap's derivations: a late one draws the pane again inside the control   // the run landed: nothing else redraws the chart while the check waits
      _ruleEdId = null; flush();
      const taller = on => { $("stockHead").style.paddingBottom = on ? "48px" : padWas; };   // the controls' box taller by the browser's layout alone
      const run = async off => {
        taller(true); await new Promise(r => setTimeout(r, 400));
        flush(); await new Promise(r => setTimeout(r, 400));
        const openH = pc.clientHeight, drawnOpen = vb().height, w0 = _sizeRedraws;
        _dockDragging = off;
        taller(false);
        const fixed = await settle(() => vb().height === pc.clientHeight && vb().width === pc.clientWidth, 3000);
        const watcher = _sizeRedraws - w0;
        _dockDragging = false;
        return { openH, drawnOpen, closedH: pc.clientHeight, drawnClosed: vb().height, fixed, watcher };
      };
      const curWas = { ..._cur }; for (const k of Object.keys(_cur)) { if (_cur[k] == null) { _cur[k] = _life[1]; } }   // every cursor off the live edge: a cursor standing there renders the page as the edge moves (each minute of a session), and the control must see no drawing but its own (2026-10-15)
      flush(); await settled(); await new Promise(r => setTimeout(r, 2000));   // the panes' frames at the parked cursors land and render before the control begins
      let c = null, f = null, tries = 0;
      for (; tries < 5; tries++) {                  // A QUIET WINDOW (2026-10-16, the gate red in a session): the page's own clock draws it too - the slots of a size laid again as the live edge passes their last one (each minute at 1 minute, once any pane laid it) - so a window another redraw fell in proves nothing either way: taken again
        c = await run(true);
        flush(); await new Promise(r => setTimeout(r, 400));
        f = await run(false);
        if (c.drawnOpen === c.openH && c.closedH !== c.openH && !c.fixed && c.drawnClosed === c.drawnOpen) { break; }
      }
      Object.assign(_cur, curWas);
      const control = c.drawnOpen === c.openH && c.closedH !== c.openH && !c.fixed && c.drawnClosed === c.drawnOpen;
      ok = tries < 5 && control && f.closedH !== f.openH && f.fixed && f.watcher > 0;
      note = "control (watcher off): box " + c.openH + " -> " + c.closedH + "px, drawing stayed " + c.drawnClosed + "px (stretched: " + control + ") | watcher on: box " + f.openH + " -> " + f.closedH + "px, drawn again at " + f.drawnClosed + "px by its watcher: " + (f.fixed && f.watcher > 0) + " | windows another redraw fell in: " + tries + (tries >= 5 ? " - never a quiet one" : "");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { _dockDragging = false; $("stockHead").style.paddingBottom = padWas; activeInds = keep.slice(); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); _dockOpen.map = mapWas; selectedTicker = tkWas; flush(); }
    log(ok, "every drawing follows its box: after the chart's controls come back to their height the price pane is drawn again at its new size by itself; with its watcher off the same moves leave it stretched", note);
  });

  // lack of scrolling" - a tall editor pressed the chart area to nothing and its own last rows ran past the pane, where nothing scrolled)
  await step("the editor takes nothing of the chart: a strategy's editor taller than the room below the controls - the room scrolls, the editor's last row scrolled into view is the row under the pointer there, the chart area keeps the height it has with the editor closed and its bottom is reached scrolled to the end; closed, the room scrolls by what the chart needs alone", async () => {
    const keep = activeInds.slice(), edWas = _ruleEdId, tkWas = selectedTicker, foldWas = !!_paneFold.chart;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; _ruleEdId = null; _paneFold.chart = false; applyFolds(); flush();
      const room = $("stockRoom"), body = $("stockBody"), ed = $("ruleEd"), hOf = e => e.getBoundingClientRect().height;
      await until(() => hOf(body) > 50, 20000);
      const mc = chipOf({ key: "macd", id: _indSeq++, color: pickIndColor() }), s20 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 20, unit: "b" }), s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, unit: "b" });
      const W = (chip, what) => ({ chip, what, obj: null, not: false }), P = (chip, what) => ({ chip: "candle", part: "close", what, obj: { chip }, not: false });
      const big = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [0, 1, 2].map(() => ({ when: W(mc.id, "cross_up_signal"), while: [P(s20.id, "above"), P(s50.id, "above")] })), sell: [0, 1, 2].map(() => ({ when: W(mc.id, "cross_down_signal"), while: [P(s20.id, "below")] })) } }), "next_open", "next_open");
      activeInds.push(mc, s20, s50, big); flush();   // the chips first: they stand in the controls, and the room is what is below them
      const range = () => room.scrollHeight - room.clientHeight, closed0 = { body: hOf(body), room: room.clientHeight, range: range() };   // ONE SCROLL FOR THE PANE (2026-11-10): the chart area as tall as its charts need, never shorter than the room; the room scrolls by what it needs beyond the room
      _ruleEdId = big.id; flush();
      const rows = ed.querySelectorAll(".rline"), last = rows[rows.length - 1], edH = hOf(ed);
      const taller = edH > hOf(room), keeps = Math.abs(hOf(body) - closed0.body) < 0.5, scrolls = range() > closed0.range + 1;
      last.scrollIntoView({ block: "end" }); flush();
      const rr = room.getBoundingClientRect(), lr = last.getBoundingClientRect(), hit = document.elementFromPoint(lr.left + 4, lr.top + lr.height / 2);
      const reached = lr.top >= rr.top - 0.5 && lr.bottom <= rr.bottom + 0.5 && !!hit && last.contains(hit);
      room.scrollTop = room.scrollHeight; flush();
      const br = body.getBoundingClientRect(), rr2 = room.getBoundingClientRect(), chartInView = Math.abs(br.bottom - (rr2.top + room.clientHeight)) < 1;   // at the room's end the chart area's last pixel stands at the room's bottom: all of it reached (within the pixel a scroll offset is whole in)
      _ruleEdId = null; flush();
      const closed1 = { body: hOf(body), range: range() };
      const back = Math.abs(closed1.body - closed0.body) < 0.5 && Math.abs(closed1.range - closed0.range) <= 1;
      const closedOk = closed0.body >= closed0.room - 0.5 && Math.abs(closed0.range - Math.max(0, closed0.body - closed0.room)) <= 1;
      ok = closedOk && taller && scrolls && keeps && reached && chartInView && back;
      note = "closed: the chart area " + closed0.body.toFixed(1) + " px in a room of " + closed0.room.toFixed(1) + ", the room's scroll " + closed0.range.toFixed(0) + " px (what the chart needs beyond it: " + closedOk + ") | the editor " + edH.toFixed(0) + " px (" + rows.length + " rows), taller than the room " + taller + "; the room scrolls further " + scrolls + "; the chart area keeps its height " + keeps + " | the last row scrolled into view is the one under the pointer " + reached + " | at the room's end the chart area's bottom at its bottom " + chartInView + " | closed again: " + closed1.body.toFixed(1) + " px, the room's scroll " + closed1.range.toFixed(0) + " px, as closed before " + back;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); _ruleEdId = edWas; _paneFold.chart = foldWas; applyFolds(); flush(); selectedTicker = tkWas; flush(); }
    log(ok, "the editor takes nothing of the chart: the room scrolls, the editor's last row is reached, the chart keeps its closed height and its bottom is reached; closed, the room scrolls by what the chart needs alone", note);
  });

  // here... one to the right seems it would suffice for the chart pane"): the room under the controls scrolls the editor and every chart; the
  // chart area is as tall as its charts need, never shorter than the room, and scrolls nothing itself.
  await step("the chart pane scrolls as one: with the editor open over a stack one element scrolls - the room under the controls - and at its end it shows the stack's last chart; the chart area keeps the height it has with the editor closed", async () => {
    const keep = activeInds.slice(), edWas = _ruleEdId, tkWas = selectedTicker, foldWas = _paneFold.chart;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; if (!selectedTicker) { selectedTicker = ID.AAPL; } _ruleEdId = null; _paneFold.chart = false; applyFolds();
      stackClear();
      if (stackMode !== "sectors") { click($("sectorsBtn")); } paint();
      const room = $("stockRoom"), body = $("stockBody"), pane = $("stockpane"), hOf = e => e.getBoundingClientRect().height;
      const laid = await until(() => { paint(); return body.querySelectorAll(".cpane").length >= 12; }, 60000) && await seeEach(b => !!b.querySelector("svg.cprice path"), 120000);
      const rule = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: null, while: [{ chip: null, what: null, obj: null, not: false }], exec: "" }], sell: [] } }), "next_open", "next_open");
      activeInds.push(rule); flush(); await new Promise(r => setTimeout(r, 300)); paint();   // the chip stands on every chart first (its pane is theirs): what follows is the editor alone
      const closedH = hOf(body), closedRoom = hOf(room);
      _ruleEdId = rule.id; flush();
      const edOpen = hOf($("ruleEd")) > 0;
      const scrollers = [pane, ...pane.querySelectorAll("*")].filter(e => { const o = getComputedStyle(e).overflowY; return (o === "auto" || o === "scroll") && e.scrollHeight > e.clientHeight + 1; });
      const one = scrollers.length === 1 && scrollers[0] === room;
      const keeps = Math.abs(hOf(body) - closedH) < 0.5 && closedH >= closedRoom - 0.5;
      room.scrollTop = room.scrollHeight; paint();
      const blocks = [...body.querySelectorAll(".cpane")], lastB = blocks[blocks.length - 1], rr = room.getBoundingClientRect(), lb = lastB.getBoundingClientRect();
      const reached = lb.bottom <= rr.bottom + 0.5 && lb.bottom > rr.top;
      ok = laid && edOpen && one && keeps && reached;
      note = "the stack laid " + laid + (laid ? "" : " (" + seeSaid.trim() + ")") + " · the editor open " + edOpen + " · scrolling elements in the pane: " + scrollers.length + " (" + scrollers.map(e => e.id || e.className).join(", ") + "), the room alone " + one
        + " · the chart area " + hOf(body).toFixed(0) + " px open, " + closedH.toFixed(0) + " closed, in a room of " + closedRoom.toFixed(0) + ": keeps its height " + keeps + " · at the room's end the last chart (" + tickerOf(lastB._ch.t) + ") in view " + reached;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { $("stockRoom").scrollTop = 0; activeInds = keep.slice(); _ruleEdId = edWas; _paneFold.chart = foldWas; applyFolds(); if (stackMode) { click($(stackMode === "clusters" ? "clustersBtn" : "sectorsBtn")); } selectedTicker = tkWas; paint(); }
    log(ok, "the chart pane scrolls as one: with the editor open over a stack one element scrolls - the room under the controls - and at its end it shows the stack's last chart; the chart area keeps the height it has with the editor closed", note);
  });

  // landed says "working..." on its row, then its total once it lands
  await step("the trade strip says working while a strategy's run is on its way, never no trades here; its total once it lands", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const keep = activeInds.slice(), edWas = _ruleEdId, tkWas = selectedTicker, typeWas = $("indType").value;
      let ok = false, note = "";
      try {
        _dockOpen.chart = true; selectedTicker = ID.AAPL;
        setView(days(dates.length - 252, dates.length - 1, "1D"), true); await settled();   // the window's candles landed: its strip is drawn the moment the rule is
        const sw = chipOf({ key: "swings", input: "cl", id: _indSeq++, color: "#ffd166", period: 3.7, unit: "wig", win: 20 });
        activeInds.push(sw); flush();
        $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
        const d = activeInds[activeInds.length - 1];
        d.rule = { buy: [{ when: { chip: sw.id, what: "upturn", obj: null }, while: [] }], sell: [{ when: { chip: sw.id, what: "downturn", obj: null }, while: [] }] }; RX(d, "next_open", "next_open");
        _ruleEdId = null; flush();
        const tot = () => { const e = document.querySelector('#priceChart text.tstripTot[data-src="chip' + d.id + '"]'); return e ? e.textContent : null; };
        const first = tot();
        const landed = await until(() => tot() && tot() !== "working\u2026" && tot() !== "\u2026", 60000);   // "..." = the window's strip on its way (NO HELD FIGURE, 2026-10-29): not landed yet
        const last = tot();
        ok = first === "working\u2026" && landed && (last.startsWith("\u03a3") || last === "no trades here");
        note = "while on its way: " + JSON.stringify(first) + " | landed: " + JSON.stringify(last);
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { activeInds = keep.slice(); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
      log(ok, "the trade strip says working while a strategy's run is on its way, never no trades here; its total once it lands", note);
    } finally { back(); }
  });

  // A SWING'S STATE (2026-10-05): in while in an up-swing, out while in a down-swing - built in the editor, held to the swing turn chip at the next open.
  await step("strategy chip, a swing's state: no event, in while the swings are in an up-swing and out while in a down-swing, at the next open - built in the editor, its trades ARE the swing turn's at the next open, trade for trade with their numbers; the swings offer exactly their two states as conditions", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId;
    let ok = false, note = "";
    try {
      const sw = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: "#ffd166", period: 2, unit: "wig" });
      activeInds.push(sw); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      const words = await until(() => ruleVocab(indSpec(sw, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      set("buy.0.while.0", "chip", String(sw.id));
      const grp = lbl => [...el("buy.0.while.0", "what").querySelectorAll('optgroup[label^="' + lbl + '"] option')];   // the word menu's two groups (2026-10-09)
      const whats = grp("while it").map(o => o.value).join(), moms = grp("the moment it").filter(o => !o.disabled).map(o => o.value).join();
      set("buy.0.while.0", "what", "up_swing");
      set("sell.0.while.0", "chip", String(sw.id)); set("sell.0.while.0", "what", "down_swing");
      execUI(set, d, "next_open", "next_open");
      const spec = indSpec(d, 0, 10), text = ruleText(d), turn = "swturnwig:2~xnext_open/next_open";
      const textOk = text === "buy: whenever " + ruleLabel(sw) + " is in an up-swing   ·   sell: whenever " + ruleLabel(sw) + " is in a down-swing";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.VOO) + "&res=1D&ind=" + [spec, turn].map(encodeURIComponent).join(",")).then(x => x.json());
      if (r.error) { throw new Error(r.error); }
      const k = x => x.a + "|" + x.b + "|" + x.pct.toFixed(6) + "|" + x.dd.toFixed(6) + "|" + x.cl.toFixed(6);
      const A = r.rects[spec], B = r.rects[turn];
      const equal = A.length > 50 && A.map(k).join() === B.map(k).join();
      ok = words && whats === "up_swing,down_swing" && moms === "upturn,downturn,breakup,breakdown" && textOk && !!spec && equal;
      note = "the swings' states: " + whats + " | its moments, offered while the line has none: " + moms + " | text=" + textOk + " (" + text + ") | VOO: " + A.length + " trades = the swing turn's at the next open " + B.length + " with their numbers: " + equal;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
    log(ok, "strategy chip, a swing's state: in while in an up-swing, out while in a down-swing, built in the editor, IS the swing turn at the next open, trade for trade", note);
  });

  await step("ratio of two chips: range % opens at 21, wiggle takes no number, the ratio's two pickers exist only for the ratio type and list the chips on the chart; the served range % equals the mean true range / close over the last 21 candles, the ratio equals its two chips divided, and a ratio whose chip was removed asks for nothing", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      const add = (type, per) => { $("indType").value = type; $("indType").dispatchEvent(new Event("change")); flush(); if (per != null) { $("indPeriod").value = String(per); } $("indAdd").click(); return activeInds[activeInds.length - 1]; };
      $("indType").value = "ema"; $("indType").dispatchEvent(new Event("change")); flush();
      const hiddenForEma = $("indRatA").style.display === "none" && $("indRatB").style.display === "none";
      $("indType").value = "rangepct"; $("indType").dispatchEvent(new Event("change")); flush();
      const opens21 = $("indPeriod").value === "21" && $("indPeriodLbl").textContent === "candles";
      const r21 = add("rangepct", 21), r63 = add("rangepct", 63);
      $("indType").value = "wiggle"; $("indType").dispatchEvent(new Event("change")); flush();
      const noBox = $("indPeriod").style.display === "none";
      const wg = add("wiggle", null);
      $("indType").value = "ratio"; $("indType").dispatchEvent(new Event("change")); flush();
      const shown = $("indRatA").style.display !== "none" && [...$("indRatA").options].some(o => o.value === String(r21.id)) && [...$("indRatB").options].some(o => o.value === String(wg.id)) && [...$("indRatA").options].some(o => o.value === "price");
      const nBefore = activeInds.length; $("indRatA").value = ""; $("indAdd").click(); const refusedEmpty = activeInds.length === nBefore;
      $("indRatA").value = String(r21.id); $("indRatB").value = String(wg.id); $("indAdd").click(); const q1 = activeInds[activeInds.length - 1];
      $("indRatA").value = String(r21.id); $("indRatB").value = String(r63.id); $("indAdd").click(); const q2 = activeInds[activeInds.length - 1];
      const s21 = indSpec(r21, 0, 10), sw = indSpec(wg, 0, 10), s1 = indSpec(q1, 0, 10), s2 = indSpec(q2, 0, 10);
      const [r, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + [s21, sw, s1, s2].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const k = c.candles, t = k.length - 1; let sum = 0;
      for (let i = t - 20; i <= t; i++) { const pc = k[i - 1].c; sum += (Math.max(k[i].h, pc) - Math.min(k[i].l, pc)) / k[i].c; }
      const want = 100 * sum / 21, a21 = r.cols[s21], aw = r.cols[sw], q = r.cols[s1];
      const math = Math.abs(a21[t] - want) < 1e-9 && Math.abs(q[t] - a21[t] / aw[t]) < 1e-12 && aw[18] == null && aw[19] != null && q[18] == null;
      const labels = indLabel(q1) === "range % 21 \u00f7 wiggle (lifetime)" && indLabel(q2) === "range % 21 \u00f7 range % 63" && s1 === "rangepct:21~/~wiggle" && s2 === "rangepct:21~/~rangepct:63";
      const hidKeeps = (() => { r21.hide = true; const v = indSpec(q1, 0, 10) === s1 && indRequests(0, 10).some(x => x.spec === s1); r21.hide = false; return v; })();   // hiding a chip the ratio reads does not hide the ratio
      activeInds.splice(activeInds.indexOf(wg), 1);
      const removed = indSpec(q1, 0, 10) === null && indLabel(q1).endsWith("(removed)") && !indRequests(0, 10).some(x => x.d === q1) && indSpec(q2, 0, 10) === s2;
      ok = hiddenForEma && opens21 && noBox && shown && refusedEmpty && math && labels && hidKeeps && removed;
      note = "pickers hidden for EMA=" + hiddenForEma + ", range % opens at 21=" + opens21 + ", wiggle has no number box=" + noBox + ", the pickers list the chips and the price=" + shown + ", an empty side adds nothing=" + refusedEmpty + " | AAPL last bar: range % 21 = " + a21[t].toFixed(4) + " vs the candles' own " + want.toFixed(4) + ", ratio " + q[t].toFixed(4) + " = the two chips divided: " + math + " | labels and specs=" + labels + ", a hidden operand keeps the ratio=" + hidKeeps + ", a removed one ends it=" + removed;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "ratio of two chips: range % opens at 21, wiggle takes no number, the ratio's two pickers exist only for the ratio type and list the chips on the chart; the served range % equals the mean true range / close over the last 21 candles, the ratio equals its two chips divided, and a ratio whose chip was removed asks for nothing", note);
  });


  await step("choppiness index: choosing it sets the window to 14; the chip reads choppiness 14; the server's value equals 100 x log10(sum of true ranges / (highest high - lowest low)) / log10(14) from the candles; the pane carries the 38.2 and 61.8 lines", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indPeriod").value = "7";
      $("indType").value = "chop"; $("indType").dispatchEvent(new Event("change")); flush();
      const opened = $("indPeriod").value === "14" && $("indPeriodLbl").textContent === "candles" && $("indPeriod").style.display !== "none";
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "chop"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const k = c.candles, t = k.length - 1; let ground = 0, hi = -Infinity, lo = Infinity;
      for (let i = t - 13; i <= t; i++) { const pc = k[i - 1].c; ground += Math.max(k[i].h - k[i].l, Math.abs(k[i].h - pc), Math.abs(pc - k[i].l)); hi = Math.max(hi, k[i].h); lo = Math.min(lo, k[i].l); }
      const want = 100 * Math.log10(ground / (hi - lo)) / Math.log10(14), got = r.cols[spec], vals = got.filter(v => v != null);
      const math = Math.abs(got[t] - want) < 1e-6 && got[12] == null && got[13] != null && vals.every(v => v > 0 && v <= 100 + 1e-9);
      ok = opened && !!d && spec === "chop:14" && indLabel(d) === "choppiness 14" && IND_SERVER.chop === "pane" && math;
      note = "opens at window 14=" + opened + ", chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + ", last bar " + got[t].toFixed(2) + " vs the candles' own " + want.toFixed(2) + ", every value in (0, 100]: " + math;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "choppiness index: choosing it sets the window to 14; the chip reads choppiness 14; the server's value equals 100 x log10(sum of true ranges / (highest high - lowest low)) / log10(14) from the candles; the pane carries the 38.2 and 61.8 lines", note);
  });

  await step("ADX: choosing it sets the period to 14; the chip reads ADX 14; the server's value equals Wilder's ADX worked from the candles at every bar, the first at the 28th", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, unitWas = $("indUnit").value, perWas = $("indPeriod").value;
    let ok = false, note = "";
    try {
      $("indPeriod").value = "7";
      $("indType").value = "adx"; $("indType").dispatchEvent(new Event("change")); flush();
      const opened = $("indPeriod").value === "14" && $("indPeriodLbl").textContent === "candles" && $("indPeriod").style.display !== "none";
      $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "adx"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const k = c.candles, n = 14;
      const wav = () => { const seed = []; let o = null; return x => { if (o === null) { seed.push(x); if (seed.length === n) { o = seed.reduce((a, b) => a + b, 0) / n; } } else { o = (o * (n - 1) + x) / n; } return o; }; };
      const T = wav(), P = wav(), Mn = wav(), A = wav(), want = [null];
      for (let i = 1; i < k.length; i++) {
        const a = k[i - 1], b = k[i], up = b.h - a.h, dn = a.l - b.l;
        const tr = T(Math.max(b.h - b.l, Math.abs(b.h - a.c), Math.abs(a.c - b.l))), pdm = P(up > dn && up > 0 ? up : 0), mdm = Mn(dn > up && dn > 0 ? dn : 0);
        if (tr === null) { want.push(null); continue; }
        const pdi = 100 * pdm / tr, mdi = 100 * mdm / tr;
        want.push(A(pdi + mdi === 0 ? 0 : 100 * Math.abs(pdi - mdi) / (pdi + mdi)));
      }
      const got = r.cols[spec], t = k.length - 1;
      let worst = 0, sameNulls = got.length === want.length;
      for (let i = 0; i < want.length; i++) { if ((got[i] == null) !== (want[i] == null)) { sameNulls = false; } else if (got[i] != null) { worst = Math.max(worst, Math.abs(got[i] - want[i])); } }
      const math = sameNulls && worst < 1e-6 && got[26] == null && got[27] != null && got.every(v => v == null || (v >= 0 && v <= 100));
      ok = opened && !!d && spec === "adx:14" && indLabel(d) === "ADX 14" && IND_SERVER.adx === "pane" && math;
      note = "opens at period 14=" + opened + ", chip '" + (d ? indLabel(d) : "?") + "' spec " + spec + ", " + k.length + " bars: the largest difference from the candles' own Wilder ADX " + worst.toExponential(2) + ", last bar " + (got[t] == null ? "none" : got[t].toFixed(2)) + ", the same bars empty=" + sameNulls;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("indUnit").value = unitWas; $("indPeriod").value = perWas; flush(); }
    log(ok, "ADX: choosing it sets the period to 14; the chip reads ADX 14; the server's value equals Wilder's ADX worked from the candles at every bar, the first at the 28th", note);
  });



  await step("swing efficiency: selecting it asks for a swings chip on the chart; the pivots-back box appears once one is chosen; the spec reads that chip's unit and size; the served series stays within -1..+1 and matches the chip's own pivots", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value;
    let ok = false, note = "";
    try {
      const sw = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" }); activeInds.push(sw); flush();
      $("indType").value = "sweff"; $("indType").dispatchEvent(new Event("change")); flush();
      const asks = $("indSwSrc").style.display !== "none" && $("indPeriod").style.display === "none" && $("indUnit").style.display === "none" && [...$("indSwSrc").options].some(o => o.value === String(sw.id));
      const boxHidden = $("indEffBack").style.display === "none";
      const nBefore = activeInds.length; $("indAdd").click(); const refusedUnchosen = activeInds.length === nBefore;
      $("indSwSrc").value = String(sw.id); $("indSwSrc").dispatchEvent(new Event("change")); flush();
      const boxShown = $("indEffBack").style.display !== "none" && $("indEffBack").value === "2";
      $("indEffBack").value = "3"; $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "sweff"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, rs, c] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent("swingswig:2")).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D").then(x => x.json())]);
      const eff = (r.cols || {})[spec + ":eff"] || [], vals = eff.filter(v => v != null), inRange = vals.length > 100 && vals.every(v => v >= -1.0000001 && v <= 1.0000001);
      const piv = (((rs.marks || {})["swingswig:2"]) || []).slice().sort((p2, q2) => p2.t - q2.t), cl = c.candles.map(k => k.c), t = cl.length - 1;
      const known = piv.filter(m => m.t <= t).map(m => m.v).slice(-5);   // the latest pivot and the four before it (an odd 3 was lifted to 4)
      let ground = Math.abs(Math.log(cl[t] / known[4])); for (let i = 0; i < 4; i++) { ground += Math.abs(Math.log(known[i + 1] / known[i])); }
      const want = Math.log(cl[t] / known[0]) / ground, matches = Math.abs(eff[t] - want) < 1e-9;
      const dockWas = { ..._dockOpen }, tkWas = selectedTicker; _dockOpen.chart = true; selectedTicker = ID.AAPL; paint();
      const paneOf = () => [...document.querySelectorAll("#stockBody svg.subpane")].find(s2 => s2.dataset.wkey === "ind" + d.id), box = () => paneOf() && [...paneOf().querySelectorAll("text")].find(t2 => t2.textContent.slice(2, 10) === "absolute");   // the legend text also holds its hover title, so match the start: the box glyph, a space, the word
      await until(() => box() && paneOf().querySelector("path"), 20000);
      const offFirst = !!box() && box().textContent.startsWith("\u2610") && !d.abs;
      box().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      const onNow = d.abs === true && !!box() && box().textContent.startsWith("\u2611") && /absolute/.test(indLabel(d)) && paneOf().querySelectorAll("line[stroke-dasharray]").length < 3;
      box().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      const offAgain = d.abs === false;
      Object.assign(_dockOpen, dockWas); selectedTicker = tkWas; 
      activeInds.splice(activeInds.indexOf(sw), 1);
      const orphan = indLabel(d).includes("(removed)") && indSpec(d, 0, 10) === null;
      ok = asks && boxHidden && refusedUnchosen && boxShown && !!d && d.back === 4 && d.src === sw.id && spec === "sweffwig:2,4" && inRange && matches && orphan && offFirst && onNow && offAgain;
      note = "asks for a swings chip=" + asks + ", the number box waits=" + boxHidden + ", add refused with none chosen=" + refusedUnchosen + ", the box appears at 2 once chosen=" + boxShown + " · spec " + spec + " (3 lifted to 4) · " + vals.length + " values within -1..+1=" + inRange + " · last " + (eff[t] != null ? eff[t].toFixed(3) : "?") + " = the chip's own pivots' progress over ground=" + matches + " · its swings chip removed: says so, asks nothing=" + orphan + " · the pane's absolute checkbox: off first=" + offFirst + ", a click turns it on and the chip says so=" + onNow + ", a click turns it off=" + offAgain;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
    log(ok, "swing efficiency: selecting it asks for a swings chip on the chart; the pivots-back box appears once one is chosen; the spec reads that chip's unit and size; the served series stays within -1..+1 and matches the chip's own pivots", note);
  });

  // the ui flickers"): while the next window's layer loads the last landed one is drawn; nothing is ever removed for a load.
  await step("the panes hold: a pane never disappears while the next window's indicators are on their way - the moment the chart window moves the pane is still there and still drawn; on another stock its frame stays so the layout does not jump", async () => {
    const n0 = activeInds.length, tkWas = selectedTicker, dockWas = { ..._dockOpen }, snap = viewSnap(), compWas = [$("showSpy").checked, $("showNdq").checked];
    $("showSpy").checked = false; $("showNdq").checked = false; exitStack();   // the single chart alone: this step is about its own panes
    let ok = false, note = "";
    try {
      const rs = chipOf({ key: "rsi", id: _indSeq++, color: pickIndColor(), period: 14 }); activeInds.push(rs);
      const rdA = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: "#b07cff", period: 2, unit: "wig", sit: true }), rdB = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: "#13c08a", period: 2, unit: "wig" }); activeInds.push(rdA, rdB); flush();   // TWO WINDOW-DEPENDENT READERS (2026-09-21): every window move puts their request in flight - the RSI alone never did, so this step never saw the hold it names
      _dockOpen.chart = true; selectedTicker = ID.AAPL; paint();
      const pane = () => [...document.querySelectorAll("#stockBody svg.subpane")].find(s2 => s2.dataset.wkey === "ind" + rs.id);
      await until(() => pane() && pane().querySelector("path"), 20000);
      await until(() => document.querySelectorAll("#priceChart rect.tstrip").length > 0, 20000);
      const landed = !!(pane() && pane().querySelector("path"));
      await until(() => document.querySelectorAll("#priceChart rect.tstrip").length > 0, 90000);   // the strategy's bands drawn before the first move: what the hold must keep
      const rowsNow = () => [...document.querySelectorAll("#priceChart text.tstripTot")].map(el => el.getAttribute("data-src") + "@" + el.getAttribute("y")).join(","), rows0 = rowsNow();
      const held = [], heldOver = [], rowsSame = [], inFlight = [], bandsBack = []; let rowsAt = "";
      for (const k of [1, 2, 3]) {
        const bvBefore = _drawnWin && _drawnWin.bv;
        setView(days(dates.length - 126 - 40 * k, dates.length - 1 - 40 * k)); paint(); held.push(!!(pane() && pane().querySelector("path")));
        inFlight.push(Object.values(_indS.map).some(e => e && e.loading));   // the harness must really have something on its way, or it proves nothing
        heldOver.push(document.querySelectorAll("#priceChart rect.tstrip").length > 0 || (!!_drawnWin && _drawnWin.bv !== bvBefore));
        const pict = [..._charts.values()].find(c => c.lead), saysInstead = !!(pict && pict.view.vmc.value && pict.view.vmc.value.kind === "message");   // a window no landed stretch reaches says its message instead of a picture (chartPicture: 'loading the candles of this window'): there are no rows to keep, whichever stretches earlier steps left
        rowsSame.push(saysInstead || rowsNow() === rows0);   // THE ROWS STAY PUT: the same sources in the same slots, whatever the window holds
        if (!saysInstead && rowsNow() !== rows0) { rowsAt = "move " + k + ": " + rows0 + " became " + rowsNow(); }
        await settled(); bandsBack.push(await until(() => document.querySelectorAll("#priceChart rect.tstrip").length > 0, 90000));   // this window's own candles and bands land before the next move
      }
      const rowOrder = (() => { const ys = [rdA, rdB].map(d2 => { const el = document.querySelector('#priceChart text.tstripTot[data-src="chip' + d2.id + '"]'); return el ? +el.getAttribute("y") : null; }); return ys[0] != null && ys[1] != null && ys[0] < ys[1]; })();   // top to bottom = the chip bar left to right   // read IMMEDIATELY after each move: the new window's request cannot have landed yet
      selectedTicker = ID.MSFT; paint();
      const frameOnAnotherStock = !!pane();
      ok = landed && held.every(Boolean) && frameOnAnotherStock && inFlight.every(Boolean) && heldOver.every(Boolean) && bandsBack.every(Boolean) && rowsSame.every(Boolean) && rowOrder;
      const askedF = (W => indRequests(W ? W.a : 0, W ? W.b : 0))(_drawnWin).filter(r => r.kind !== "flow").map(r => r.spec), hA = (_drawnWin && _drawnWin.bv.src && _drawnWin.bv.src._args) || [], heldF = askedF.filter(sp => _indS.last[_indSeriesKey(hA) + "|" + sp]);   // the drawn series' held replies (the indicator store's last landed, per spec)
      const holdF = "held replies for the drawn series: " + heldF.length + " of " + askedF.length + (heldF.length === askedF.length ? "" : " (not held: " + askedF.filter(x => !heldF.includes(x)).join(";") + ")");   // forensics (2026-09-28): what the hold had to offer at the last move, and where its spec list parted from the ask
      const loadF = Object.keys(_indS.map).filter(k => _indS.map[k] && _indS.map[k].loading).map(k => k.slice(0, 80)).join(" | ");
      note = "a request really in flight after each move=" + inFlight.join(",") + " · the readers' bands held on the same candles (or a cached stretch drawn with its chips on their way)=" + heldOver.join(",") + " / the bands back once landed=" + bandsBack.join(",") + " · the strip's rows in the same slots=" + rowsSame.join(",") + (rowsAt ? " (" + rowsAt + ")" : "") + " · rows read top to bottom as the chips left to right=" + rowOrder + " · landed=" + landed + " · still drawn the instant after each of three window moves=" + held.join(",") + " · its frame stays on another stock=" + frameOnAnotherStock + " · " + holdF + " · loading: " + loadF;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); $("showSpy").checked = compWas[0]; $("showNdq").checked = compWas[1]; setView(snap); flush(); }
    log(ok, "the panes hold: a pane never disappears while the next window's indicators are on their way - the moment the chart window moves the pane is still there and still drawn; on another stock its frame stays so the layout does not jump", note);
  });

  // span from the big swings, the ground walked along a small zigzag across it.
  await step("swing efficiency, ground from a finer zigzag: the ground picker appears with the number box and offers the other swings chips; the spec carries the second chip's unit and size; the served score is never further from 0 than the plain one", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value;
    let ok = false, note = "";
    try {
      const big = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: pickIndColor(), period: 3, unit: "wig" }), sml = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: pickIndColor(), period: 0.5, unit: "wig" }); activeInds.push(big, sml); flush();
      $("indType").value = "sweff"; $("indType").dispatchEvent(new Event("change")); flush();
      const waits = $("indSwGnd").style.display === "none";
      $("indSwSrc").value = String(big.id); $("indSwSrc").dispatchEvent(new Event("change")); flush();
      const offered = $("indSwGnd").style.display !== "none" && (o2 => o2[0] === "" && o2.includes(String(sml.id)) && !o2.includes(String(big.id)))([...$("indSwGnd").options].map(o => o.value)) && $("indEffBack").style.display !== "none";   // the same chip first, the other swings chips after it (the layout may hold more), never the chosen one itself
      $("indSwGnd").value = String(sml.id); $("indEffBack").value = "2"; $("indAdd").click();
      const d = activeInds.slice(n0).find(x => x.key === "sweff"), spec = d ? indSpec(d, 0, 10) : "";
      const [r, r0] = await Promise.all([spec, "sweffwig:3,2"].map(sp => fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(sp)).then(x => x.json())));
      const e2 = (r.cols || {})[spec + ":eff"] || [], e1 = (r0.cols || {})["sweffwig:3,2:eff"] || [];
      let both = 0, within = 0; for (let t = 0; t < e2.length; t++) { if (e2[t] != null && e1[t] != null) { both++; if (Math.abs(e2[t]) <= Math.abs(e1[t]) + 1e-9) { within++; } } }
      activeInds.splice(activeInds.indexOf(sml), 1);
      const orphan = /ground \(removed\)/.test(indLabel(d)) && indSpec(d, 0, 10) === null;
      ok = waits && offered && !!d && d.gnd === sml.id && spec === "sweffwiggwig:3,2,0.5" && both > 100 && within >= 0.97 * both && orphan;
      note = "the ground picker waits for the swings chip=" + waits + ", then offers the same chip and the other one=" + offered + " · spec " + spec + " · never further from 0 than the plain measure on " + within + " of " + both + " bars · its ground chip removed: says so, asks nothing=" + orphan;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); }
    log(ok, "swing efficiency, ground from a finer zigzag: the ground picker appears with the number box and offers the other swings chips; the spec carries the second chip's unit and size; the served score is never further from 0 than the plain one", note);
  });

  // off-exchange split at all; the volume pane's legend carries the toggle; on, the request is made and the legend says so.
  await step("volume pane: the off-exchange split is off by default - no request, no cap; its legend toggle turns it on and the request appears", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const was = $("volOffex").checked, tkWas = selectedTicker, dockWas = { ..._dockOpen };
      let ok = false, note = "";
      try {
        _dockOpen.chart = true; selectedTicker = ID.AAPL;
        $("volOffex").checked = false; $("volOffex").dispatchEvent(new Event("change")); paint();
        const offReqs = Object.keys(_indS.map).filter(k => k.includes("offex:") && k.includes("AAPL")).length;
        const legOff = [...$("volChart").querySelectorAll("text")].map(t => t.textContent).find(t => /^[☐☑] off-exchange/.test(t)) || "";
        $("volOffex").checked = true; $("volOffex").dispatchEvent(new Event("change")); paint();
        const onReqs = Object.keys(_indS.map).filter(k => k.includes("offex:") && k.includes("AAPL")).length;
        const legOn = [...$("volChart").querySelectorAll("text")].map(t => t.textContent).find(t => /^[☐☑] off-exchange/.test(t)) || "";
        ok = offReqs === 0 && /^\u2610 off-exchange/.test(legOff) && onReqs >= 1 && /^\u2611 off-exchange/.test(legOn);
        note = "off: " + offReqs + " off-exchange requests, legend '" + legOff + "' · on: " + onReqs + " request(s), legend '" + legOn + "'";
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { $("volOffex").checked = was; $("volOffex").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
      log(ok, "volume pane: the off-exchange split is off by default - no request, no cap; its legend toggle turns it on and the request appears", note);
    } finally { back(); }
  });

  // pane, SMA 20 of dollar volume on the volume pane - and the served values those of the source's own column, by hand
  await step("an indicator of another line: SMA 20 of ATR 14 and SMA 20 of dollar volume chosen from the source list, drawn where their line lives, their values the source's own column averaged by hand", async () => {
    const NAME = "an indicator of another line: SMA 20 of ATR 14 and SMA 20 of dollar volume chosen from the source list, drawn where their line lives, their values the source's own column averaged by hand";
    const n0 = activeInds.length, typeWas = $("indType").value, dlWas = $("volDollar").checked, tkWas = selectedTicker, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); await settled();
      await until(() => Object.keys(_machines).length > 0, 15000);
      const pick = type => { $("indType").value = type; $("indType").dispatchEvent(new Event("change")); flush(); };
      const add = (type, period, on) => { pick(type); $("indPeriod").value = period; $("indOn").value = on; $("indAdd").click(); return activeInds[activeInds.length - 1]; };
      const atr = add("atr", 14, "");
      pick("atr"); const atrLines = [...$("indOn").options].filter(o => /^(line|chip):/.test(o.value)).length;   // ATR reads whole candles: no line to be fed
      pick("sma"); const offers = [...$("indOn").options].map(o => o.value);
      const listOk = atrLines === 0 && offers.includes("line:volume") && offers.includes("line:dollars") && offers.includes("chip:" + atr.id);
      const sa = add("sma", 20, "chip:" + atr.id), sd = add("sma", 20, "line:dollars");
      const specA = indSpec(sa, 0, 10), specD = indSpec(sd, 0, 10), atrS = indSpec(atr, 0, 10);
      const labelsOk = indLabel(sa) === indLabelOwn(sa) + " of " + indLabelOwn(atr) && indLabel(sd) === indLabelOwn(sd) + " of dollar volume" && specA === "sma:20(" + atrS + ")" && specD === "sma:20(dollars)";
      paint();
      const texts = el => [...el.querySelectorAll("text")].map(x => (x.childNodes[0] && x.childNodes[0].nodeValue) || "");
      const onPane = await until(() => { paint(); return texts($("volChart")).some(x => x.startsWith(indLabel(sd))) && [...document.querySelectorAll("svg")].some(g => g.id !== "priceChart" && texts(g).some(x => x.startsWith(indLabel(sa)))); }, 30000);
      const notOnPrice = !texts($("priceChart")).some(x => x.startsWith(indLabel(sa)) || x.startsWith(indLabel(sd)));
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + [specA, atrS, specD, "dollars"].map(encodeURIComponent).join(",")).then(x => x.json());
      const mean20 = (col, i) => { const w = col.slice(i - 19, i + 1); return w.length === 20 && w.every(v => v != null) ? w.reduce((x, y) => x + y, 0) / 20 : null; };
      const N = r.cols[specA].length, i = N - 2;
      const near = (x, y) => x != null && y != null && Math.abs(x - y) <= 1e-9 * Math.max(1, Math.abs(y));
      const valsOk = near(r.cols[specA][i], mean20(r.cols[atrS], i)) && near(r.cols[specD][i], mean20(r.cols["dollars"], i));
      ok = listOk && labelsOk && onPane && notOnPrice && valsOk && $("volDollar").checked;
      note = "the source list: ATR offers no line=" + (atrLines === 0) + ", SMA offers volume, dollar volume and ATR=" + listOk + " | labels and specs=" + labelsOk + " (" + indLabel(sa) + ", " + specA + "; " + indLabel(sd) + ", " + specD + ") | drawn where their line lives=" + onPane + ", not on price=" + notOnPrice + " | values = the source's column averaged by hand=" + valsOk + " | the volume pane turned to dollars=" + $("volDollar").checked;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); $("volDollar").checked = dlWas; selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, NAME, note);
  });

  // brings its seven parts (the money flow among them since 2026-11-02: a part measuring dollars), its subject ("ticker" first) and its candles ("as the chart" first); every line speaks one list; a dollar-volume
  // floor in $M; a dollar-volume line's objects are a number, the candle (its parts measuring dollars - dollar volume and money flow; the price parts greyed) and dollar-volume
  // lines, never an average of price; SPY's close says SPY by its ticker; the engine runs the rule
  await step("the years x months grid: the server's months compound to the run's gain, each by hand from the served values, the same numbers at another chart size; the pane draws them", async () => {
    let ok = false, note = "";
    try {
      const sp = "rule:" + b64url(JSON.stringify({ buy: [{ while: [{ src: "close~s/1D", what: "above", obj: { src: "sma:50~s/1D" } }], exec: "next_open" }], sell: [{ while: [{ src: "close~s/1D", what: "below", obj: { src: "sma:50~s/1D" } }], exec: "next_open" }] }));
      const ask = async res => (await fetch("/backtest?" + new URLSearchParams({ strategy: "signal", W: "21", t0: String(Date.UTC(2021, 0, 1)), t1: String(Date.UTC(2023, 0, 1)), res, benchmark: held("SPY"), ticker: ID.AAPL, spec: sp }).toString())).json();
      const d = await ask("1D"), w = await ask("1W");
      if (d.error) { throw new Error(d.error); }
      const G = d.bt.months, eq = d.bt.eq.filter(v => v != null), whole = eq[eq.length - 1] / eq[0] - 1;
      const prod = G.years.reduce((p, y) => p * (1 + y.total), 1) - 1, compounds = Math.abs(prod - whole) < 1e-9;
      const months = new Map(); d.bt.ends.forEach((e, i) => { if (d.bt.eq[i] != null) { months.set(nyDate(e - 1).slice(0, 7), d.bt.eq[i]); } });
      let prev = eq[0], byHand = true;
      for (const [ym, v] of months) { const g = G.years.find(y => y.year === +ym.slice(0, 4)).months[+ym.slice(5, 7) - 1]; if (Math.abs(g - (v / prev - 1)) > 1e-9) { byHand = false; } prev = v; }
      const sameAtSize = !w.error && JSON.stringify(w.bt.months.years) === JSON.stringify(G.years);
      const html = monthGridHtml(G), box = document.createElement("div"); box.innerHTML = html;
      const draws = box.querySelectorAll("tr").length === G.years.length + 1 && box.textContent.includes(G.trades + " trades") && box.textContent.includes((G.years[0].total >= 0 ? "+" : "") + (G.years[0].total * 100).toFixed(1) + "%");
      ok = compounds && byHand && sameAtSize && draws && G.years.length >= 2;
      note = G.years.length + " years · they compound to the run's gain " + compounds + " (" + prod.toFixed(4) + ", " + whole.toFixed(4) + ") · each month by hand from the served values " + byHand + " · the same at a weekly chart " + sameAtSize + " · drawn " + draws;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    log(ok, "the years x months grid: the server's months compound to the run's gain, each by hand from the served values, the same numbers at another chart size; the pane draws them", note);
  });

  await step("a legend shows what its pane holds: sixty lines, the nearest to the pointer as many as fit, the count of the rest in words, inside the pane's height; three lines, all of them and no count", async () => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.style.cssText = "position:fixed;left:40px;top:120px;width:600px;height:200px";
    document.body.appendChild(svg);
    let ok = false, note = "";
    try {
      const T = $("tip"), N = 40, labels = Array.from({ length: N }, (_x, i) => "2026-01-" + String(i % 28 + 1).padStart(2, "0"));
      const read = count => {
        const lines = Array.from({ length: count }, (_x, k) => ({ name: "name " + k + " ", arr: Array(N).fill(100 + k), color: pickIndColor() }));
        plotPane(svg, 0, N - 1, { lines, xlabels: labels });
        const r = svg.getBoundingClientRect();
        svg.dispatchEvent(new MouseEvent("mousemove", { clientX: r.left + 280, clientY: r.top + 100, bubbles: true }));
        const rows = (T.innerHTML.match(/name \d+ :/g) || []).map(x => +x.match(/\d+/)[0]), more = /and (\d+) more/.exec(T.textContent);
        return { rows, more: more ? +more[1] : 0, h: T.offsetHeight, H: r.height };
      };
      const many = read(60), few = read(3);
      const middle = many.rows.reduce((m, k) => m + k, 0) / many.rows.length;
      ok = many.rows.length > 1 && many.rows.length + many.more === 60 && many.h <= many.H + 40 && Math.abs(middle - 29.5) < 8 && many.rows.every((k, i) => i === 0 || k === many.rows[i - 1] + 1)
        && few.rows.length === 3 && few.more === 0;
      note = "sixty: " + many.rows.length + " rows (names " + many.rows[0] + " .. " + many.rows[many.rows.length - 1] + "), " + many.more + " more, tip " + many.h + " px in a pane of " + many.H + " · three: " + few.rows.length + " rows, " + few.more + " more";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { svg.dispatchEvent(new MouseEvent("mouseleave", { bubbles: false })); svg.remove(); }
    log(ok, "a legend shows what its pane holds: sixty lines, the nearest to the pointer as many as fit, the count of the rest in words, inside the pane's height; three lines, all of them and no count", note);
  });

  await step("a ratio row takes a ratio as its side: price over SPY's price, its SMA 50, and the row dividing the one by the other, the rule's words there and the line equal to the hand ratio of the two served closes", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true;
      const SPY = ID.SPY || "SPY@2018-01-02";
      const R = chipOf({ key: "ratio", id: _indSeq++, color: pickIndColor(), a: "price", b: "price", bOn: SPY, sres: "1D" }), M = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, ofId: R.id });
      activeInds.push(R, M); flush();
      $("indType").value = "ratio"; $("indType").dispatchEvent(new Event("change")); flush();
      const offered = [...$("indRatA").options].some(o => +o.value === R.id) && [...$("indRatB").options].some(o => +o.value === M.id);
      $("indRatA").value = String(R.id); $("indRatA").dispatchEvent(new Event("change"));
      $("indRatB").value = String(M.id); $("indRatB").dispatchEvent(new Event("change"));
      flush(); $("indAdd").click();
      await until(() => { flush(); return activeInds.length === n0 + 3; }, 5000);
      const D = activeInds[activeInds.length - 1], spec = indSpec(D, 0, 10);
      const words = await fetch("/vocab?s=" + encodeURIComponent(spec) + "&chart=" + encodeURIComponent(ID.AAPL)).then(x => x.json());
      const got = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&ind=" + encodeURIComponent(spec)).then(x => x.json());
      const [ca, cs] = await Promise.all([ID.AAPL, SPY].map(t => fetch("/candles?ticker=" + encodeURIComponent(t) + "&res=1D&eth=0").then(x => x.json())));
      const spy = new Map(cs.candles.map(c => [c.tEnd, c.c])), r = ca.candles.map(c => spy.get(c.tEnd) != null && c.c != null ? c.c / spy.get(c.tEnd) : null), V = (got.cols || {})[spec] || [];
      let same = 0, checked = 0;
      for (let j = ca.candles.length - 1; j >= 49 && checked < 10; j--) {
        const w = r.slice(j - 49, j + 1);
        if (r[j] != null && w.every(x => x != null) && V[j] != null) { checked++; if (Math.abs(V[j] - r[j] / (w.reduce((m, x) => m + x, 0) / 50)) < 1e-9) { same++; } }
      }
      const wordsOk = !!(words.words && words.words.family && !words.words.refused);
      ok = offered && /^\(/.test(spec) && spec.includes("~/~") && wordsOk && checked === 10 && same === 10;
      note = "offered " + offered + " · " + spec.slice(0, 90) + " · words " + wordsOk + " · " + same + " of " + checked + " values equal the hand ratio" + (got.error ? " · " + got.error : "");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { activeInds.length = n0; $("indType").value = typeWas; selectedTicker = tkWas; flush(); }
    log(ok, "a ratio row takes a ratio as its side: price over SPY's price, its SMA 50, and the row dividing the one by the other, the rule's words there and the line equal to the hand ratio of the two served closes", note);
  });

  await step("a saved line in every menu: a fixed one asks no number and reads as its definition; a person's own turns up under saved lines, on the map's two boxes and in a rule row's source, by its name, the map's column the chart's, and leaves them when deleted", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, tkWas = selectedTicker, colorWas = $("colorMetric").value, KEY = "suite_volume_sum", edWas = _ruleEdId;
    const reload = async () => { const m = await fetch("/machines").then(x => x.json()); _language = m._language || {}; languageLanded(); flush(); };
    const menuHas = (id, group) => [...$(id).querySelectorAll(group ? 'optgroup[label="' + group + '"] option' : "option")].some(o => o.value === KEY);
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true;
      await until(() => Object.keys(_language || {}).length > 0, 15000);
      $("indType").value = "mom121"; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const noNumber = $("indPeriod").style.display === "none";
      $("indAdd").click(); await until(() => activeInds.length > n0, 5000); flush();
      const fx = activeInds[activeInds.length - 1], fxSpec = indSpec(fx, 0, 10), fxWords = indLabel(fx), fxWant = _language.mom121.words;
      const fr = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(fxSpec) + "," + encodeURIComponent("ret:231(lag:21)")).then(x => x.json());
      const fA = (fr.cols || {})[fxSpec] || [], fB = (fr.cols || {})["ret:231(lag:21)"] || [], fxSame = fA.length > 300 && fA.every((v, i) => v === fB[i]) && fA.some(v => v != null);
      const fixedOk = noNumber && fxSpec === "$mom121" && fxWords === fxWant && fxSame;
      const saved = await fetch("/lines?do=save&key=" + KEY, { method: "POST", body: JSON.stringify({ spec: "sum:{n}(volume)", words: "suite volume sum", holes: [{ hole: "n", words: "candles", usual: 5 }] }) }).then(x => x.json());
      if (saved.error) { throw new Error(saved.error); }
      await reload();
      const inMenus = await until(() => { flush(); return menuHas("indType", "saved lines") && !menuHas("indType", "indicators") && menuHas("sizeMetric") && menuHas("colorMetric"); }, 15000);   // the add row is the server's set, asked again when the language landed
      $("indType").value = KEY; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const n1 = activeInds.length, usual5 = $("indPeriod").value === "5"; $("indPeriod").value = "7"; $("indAdd").click(); await until(() => activeInds.length > n1, 5000); flush();
      const mx = activeInds[activeInds.length - 1], mxSpec = indSpec(mx, 0, 10), mxWords = indLabel(mx);
      const cj = await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json()), j = cj.candles.findLastIndex(x => !x.forming) - 8, at = cj.candles[j].tEnd;   // a candle whose window holds no newest candle: that one's version is the store's and the cube's seam, not this step's
      const cr = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(mxSpec)).then(x => x.json());
      paneSet("map", at);
      $("colorMetric").value = KEY; $("colorMetric").dispatchEvent(new Event("change")); flush();
      const num = $("colorParamN"); num.value = "7"; num.dispatchEvent(new Event("change", { bubbles: true })); flush();
      const keyOf = () => Object.keys(_deriveCache).find(k => k.startsWith("$" + KEY + ":7|"));
      await until(() => { paint(); return keyOf(); }, 60000);
      const col = _deriveCache[keyOf()] || {}, chartV = (cr.cols[mxSpec] || [])[j], mapV = col[ID.AAPL], sameMap = chartV != null && mapV != null && Math.abs(chartV - mapV) <= 1e-9 * Math.max(1, Math.abs(chartV));
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(x => x.dataset.act === act && x.dataset.p === p2).click(); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy");
      const offered = await until(() => { flush(); return !!ed.querySelector('[data-p="buy.0.while.0"][data-f="chip"] option[value="savedline:' + KEY + '"]'); }, 10000);   // every menu's set: asked again when the language landed
      const sel = ed.querySelector('[data-p="buy.0.while.0"][data-f="chip"]');
      const n2 = activeInds.length; sel.value = "savedline:" + KEY; sel.dispatchEvent(new Event("change", { bubbles: true })); flush();
      const onChart = activeInds.length === n2 + 1 ? activeInds[activeInds.length - 1] : null, rowOk = offered && !!onChart && onChart.key === KEY && onChart.period === 5 && d.rule.buy[0].while[0].chip === onChart.id;
      const gone = await fetch("/lines?do=delete&key=" + KEY, { method: "POST" }).then(x => x.json());
      if (gone.error) { throw new Error(gone.error); }
      $("colorMetric").value = colorWas; $("colorMetric").dispatchEvent(new Event("change")); flush();
      activeInds.length = n0; _ruleEdId = edWas; flush();
      await reload();
      const left = !menuHas("indType") && !menuHas("sizeMetric") && !menuHas("colorMetric");
      ok = fixedOk && inMenus && usual5 && mxSpec === "$" + KEY + ":7" && mxWords === "suite volume sum 7" && sameMap && rowOk && left;
      note = "a fixed line: no number " + noNumber + ", " + fxSpec + " '" + fxWords + "', the column its definition's " + fxSame + " · a person's own in the menus " + inMenus + ", usual 5 " + usual5 + " · " + mxSpec + " '" + mxWords + "' · AAPL on the map " + mapV + " vs its chart " + chartV + " same " + sameMap + " · the rule row " + rowOk + " · gone after the delete " + left;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally {
      await fetch("/lines?do=delete&key=" + KEY, { method: "POST" }).catch(() => {});
      $("colorMetric").value = colorWas; $("colorMetric").dispatchEvent(new Event("change")); activeInds.length = n0; $("indType").value = typeWas; selectedTicker = tkWas; _ruleEdId = edWas; await reload();
    }
    log(ok, "a saved line in every menu: a fixed one asks no number and reads as its definition; a person's own turns up under saved lines, on the map's two boxes and in a rule row's source, by its name, the map's column the chart's, and leaves them when deleted", note);
  });

  await step("an answer already held stops the ask it made pointless: back on an address already read, the ask in flight for another is cancelled at the server at once, on every channel a held answer can stand on", async () => {
    let ok = false, note = "";
    const f0 = window.fetch, cancels = [], flew = [];
    const held = (u, o) => new Promise((res, rej) => { if (o && o.signal) { o.signal.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))); } });   // RIGGED: an ask that would run for minutes
    window.fetch = (u, o) => { const su = String(u); if (su.startsWith("/cancel?")) { cancels.push(su); return Promise.resolve(new Response("{}")); } if (/^\/(superclusters|ranking|derive)\?/.test(su)) { flew.push(su); return held(u, o); } return f0(u, o); };
    const rows = [];
    try {
      const kinds = [
        ["the sets", "super", n => superKey("sp500", n, "-5", "1D"), n => superGet("sp500", n, "-5", "1D"), (k) => { _superCache[k] = markRaw({ sets: [] }); }, (k) => { delete _superCache[k]; }],
        ["a measure", "derive:size", n => deriveKey("no such measure", "sp500", n, "-5", "", "1D", ""), n => deriveGet("no such measure", "sp500", n, "-5", "size", "", "1D", ""), (k) => { _deriveCache[k] = markRaw({}); }, (k) => { delete _deriveCache[k]; }],
        ["a measure the server refused", "derive:size", n => deriveKey("no such measure", "sp500", n, "-5", "", "1D", ""), n => deriveGet("no such measure", "sp500", n, "-5", "size", "", "1D", ""), (k) => { _deriveRefused[k] = "refused"; }, (k) => { delete _deriveRefused[k]; delete _chanErr["derive:size"]; }],
        ["the ranking", "ranking", n => rankingKey("sp500", n, "beta", "-5", "", "1D", ""), n => rankingGet("sp500", n, "beta", "-5", "", "1D", ""), (k) => { _basketRankCache[k] = markRaw({ names: [], vals: {} }); }, (k) => { delete _basketRankCache[k]; }]];
      for (const [word, ch, key, get, keep, drop] of kinds) {
        const a = 111111, b = 222222, nC = cancels.length;
        get(a);
        const flying = taskFlying(ch, key(a));
        const quiet = cancels.length === nC;
        get(a);                                                                  // the same ask again: never its own cancel
        const stillOn = taskFlying(ch, key(a)) && cancels.length === nC;
        keep(key(b));
        get(b);
        const stopped = !taskFlying(ch, key(a)) && cancels.length === nC + 1;
        await new Promise(r => setTimeout(r, 20));
        drop(key(b));
        rows.push([word, flying && quiet && stillOn && stopped]);
      }
      ok = rows.every(r => r[1]) && cancels.every(c => /[?&]job=/.test(c));
      note = rows.map(r => r[0] + " " + r[1]).join(" · ") + " · cancels " + cancels.length + " of " + flew.length + " asks";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { window.fetch = f0; }
    log(ok, "an answer already held stops the ask it made pointless: back on an address already read, the ask in flight for another is cancelled at the server at once, on every channel a held answer can stand on", note);
  });
  await step("a saved rule opens whole: a row reading a saved line written out finds the chip that names it, never a hole, and the chip does not read as edited", async () => {
    let ok = false, note = "";
    const nm = "the suite's written-out rule", n0 = activeInds.length;
    const post = (u, b2) => fetch(u, { method: "POST", body: JSON.stringify(b2) }).then(r2 => r2.json());
    try {
      const SPY = ID.SPY || "SPY@2018-01-02", written = "sum:63(flow)~s/1D", there = "sum:63(flow)~s" + SPY + "/1D";
      const rows = what => [{ src: written, chipSpec: written, what, obj: { num: 0 } }, { src: there, chipSpec: written, on: SPY, what, obj: { num: 0 } }];
      const rule = { buy: [{ when: null, while: rows("above"), exec: "next_open" }], sell: [{ when: null, while: rows("below"), exec: "next_open" }] };
      const spec = "rule:" + b64url(JSON.stringify({ buy: [{ while: [{ src: written, what: "above", obj: { num: 0 } }], exec: "next_open" }], sell: [{ while: [{ src: written, what: "below", obj: { num: 0 } }], exec: "next_open" }] }));
      const said = await post("/saved?do=save&name=" + encodeURIComponent(nm), { rule, spec, key: "rule", indicators: [{ spec: written, def: { key: "netflow", color: pickIndColor(), period: 63, sres: "1D" } }] });
      await savedLoad();
      const R = _savedStrats[nm], servedNamed = !said.error && !!R && R.indicators[0].spec === "$netflow:63~s/1D";
      const d = addSaved(nm);
      flush();
      const rs = d.rule.buy[0].while, chipIs = rs.map(r2 => r2.chip != null && !!activeInds.find(x => x.id === r2.chip)), noHole = chipIs.every(Boolean) && !rs.map(r2 => ruleWords(r2, "while")).join().includes("(choose)");
      const whereKept = rs[1].on === SPY;
      await until(() => { paint(); return rs.every(r2 => rowVocab(r2) !== undefined); }, 15000);
      const notEdited = !savedEdited(d);
      ok = servedNamed && noHole && whereKept && notEdited;
      note = "served in today's names " + servedNamed + " (" + (said.error || (R && R.indicators[0].spec)) + ") · every row has its chip, no hole " + noHole + " · a row read elsewhere keeps where " + whereKept + " · the chip is not 'edited' " + notEdited;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      activeInds.length = n0; flush();
      await post("/saved?do=delete&name=" + encodeURIComponent(nm), {}).catch(() => {}); await savedLoad();
    }
    log(ok, "a saved rule opens whole: a row reading a saved line written out finds the chip that names it, never a hole, and the chip does not read as edited", note);
  });
  await step("a row offers no size its line names: a line at a set size has no size control, one with none has it, a pick carries no second size, and every saved rule opens so, unedited", async () => {
    let ok = false, note = "";
    const n0 = activeInds.length, edWas = _ruleEdId;
    const sizeCtls = (d, part, line, row) => {         // the row's own size control in the editor as drawn
      _ruleEdId = d.id; const box = document.createElement("div"); box.innerHTML = ruleEditorHtml();
      return [...box.querySelectorAll('select[data-f="res"]')].filter(s => s.dataset.p.startsWith(part + "." + line + ".while." + row)).length;
    };
    const rowsOf = d => ["buy", "sell"].flatMap(pt => d.rule[pt].flatMap((ln, li) => (ln.while || []).map((c, ri) => ({ pt, li, ri, c }))));
    try {
      const sized = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" }), bare = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 20 });
      activeInds.push(sized, bare);
      const row = chip => ({ chip, what: "above", obj: { num: 0 }, not: false });
      const d = chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: null, while: [row(sized.id), row(bare.id)], exec: "next_open" }], sell: [{ when: null, while: [row(sized.id)], exec: "next_open" }] } });
      activeInds.push(d); flush();
      await until(() => { paint(); return rowVocab(d.rule.buy[0].while[0]) !== undefined && rowVocab(d.rule.buy[0].while[1]) !== undefined; }, 15000);
      const onSized = sizeCtls(d, "buy", 0, 0), onBare = sizeCtls(d, "buy", 0, 1);
      const withOne = { chip: sized.id, res: "1W" }, sameSpec = refSpec(withOne) === refSpec({ chip: sized.id }) && refSpec({ chip: sized.id }) === indSpec(sized, 0, 10);
      const bareAt = refSpec({ chip: bare.id, res: "1W" }) === indSpecLine(bare, 0, 10) + "~s/1W";
      const saysItsOwn = !ruleWords({ chip: sized.id, res: "1W" }, "while").includes("week");
      const names = Object.keys(_savedStrats).filter(k => _savedStrats[k].rule);
      const offered = [], edited = [];
      for (const nm of names) {
        const m0 = activeInds.length, sv = addSaved(nm); flush();
        const rows = rowsOf(sv), lines = rows.filter(q => typeof q.c.chip === "number" && !rowHasOwnSize(q.c));
        await until(() => { paint(); return !savedEdited(sv); }, 4000);
        for (const q of lines) { if (sizeCtls(sv, q.pt, q.li, q.ri)) { offered.push(nm + " " + q.pt + q.ri); } }
        if (savedEdited(sv)) {
          const a = recipeKey(recipeOf(sv)), b = recipeKey(_savedStrats[nm]);
          let at = 0; while (at < a.length && a[at] === b[at]) { at++; }
          edited.push(nm + " opened " + a.slice(Math.max(0, at - 50), at + 60) + " saved " + b.slice(Math.max(0, at - 50), at + 60));
        }
        activeInds.length = m0; _ruleEdId = edWas; flush();
      }
      ok = onSized === 0 && onBare === 1 && sameSpec && bareAt && saysItsOwn && names.length > 0 && !offered.length && !edited.length;
      note = "a sized line's row has " + onSized + " size control, a bare line's " + onBare + " · a stale row size moves no spec " + sameSpec + " · a bare line reads its row's " + bareAt + " · the words are the line's " + saysItsOwn + " · " + names.length + " saved rules opened: offering a second size " + JSON.stringify(offered.slice(0, 5)) + " · reading as edited " + edited.length + " " + JSON.stringify(edited.slice(0, 3));
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.length = n0; _ruleEdId = edWas; flush(); }
    log(ok, "a row offers no size its line names: a line at a set size has no size control, one with none has it, a pick carries no second size, and every saved rule opens so, unedited", note);
  });
  await step("a saved strategy stands once on the chart, a chip is one box: adding it again shows the one there, the Strategy pane's pick reads the same one, an edited one is another; a long chip keeps one border and its cross; the page's frame carries the chips", async () => {
    let ok = false, note = "";
    const n0 = activeInds.length, typeWas = $("indType").value, nm = Object.keys(_savedStrats).find(k => _savedStrats[k].rule && !_savedStrats[k].universe) || Object.keys(_savedStrats).find(k => _savedStrats[k].rule), tkWas = selectedTicker, chartWas = _dockOpen.chart;
    const copies = () => activeInds.filter(x => x.key === "rule" && x.saved === nm).length;
    const add = () => { $("indType").value = "saved:" + nm; $("indAdd").click(); flush(); };
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      add();
      const one = copies() === 1, d = activeInds.find(x => x.key === "rule" && x.saved === nm);
      await until(() => { paint(); return !savedEdited(d); }, 4000);
      d.hide = true; flush();
      add();
      const shown = copies() === 1 && !d.hide;
      const again = savedChip(nm) === d;
      flush();
      const el = $("indChips").querySelector('.chip[data-idx="' + activeInds.indexOf(d) + '"]');
      const longName = activeInds.map(x => indLabel(x)).join(" ");
      const wasW = $("indChips").style.width; $("indChips").style.width = "240px";
      const boxes = el ? el.getClientRects().length : 0, cx = el ? el.querySelector(".cx") : null, inside = !!cx && cx.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1;
      $("indChips").style.width = wasW;
      const frame = ringFrame(), inFrame = (frame.text.chips || []).some(t => t.includes(nm.slice(0, 20)));
      ok = one && shown && again && boxes === 1 && inside && inFrame;
      note = "'" + nm + "': added once " + one + " · added while hidden: the one there, shown " + shown + " · the pick reads the same chip " + again + " · a narrow row: " + boxes + " box, its cross inside " + inside + " (" + longName.length + " chars of chips) · in the frame " + inFrame;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.length = n0; selectedTicker = tkWas; _dockOpen.chart = chartWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush(); }
    log(ok, "a saved strategy stands once on the chart, a chip is one box: adding it again shows the one there, the Strategy pane's pick reads the same one, an edited one is another; a long chip keeps one border and its cross; the page's frame carries the chips", note);
  });
  await step("the Strategy pane lists every saved strategy: one over a universe is a pick, one with none is greyed with why, a save reaches the list at once; on a lifelong chart the editor says how to test it over every one", async () => {
    let ok = false, note = "";
    const nm = "the suite's rule with no universe", n0 = activeInds.length, edWas = _ruleEdId, lifeWas = window.chartIsLifelong;
    const post = (u, b2) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b2) }).then(r2 => r2.json());
    const optOf = n => [...$("strategy").options].find(o => o.value === "saved:" + n);
    try {
      const names = Object.keys(_savedStrats).filter(k => _savedStrats[k].rule);
      const every = names.every(k => !!optOf(k)), rightGrey = names.every(k => optOf(k).disabled === !_savedStrats[k].universe);
      const c0 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" });
      activeInds.push(c0);
      const rw = what => ({ chip: c0.id, what, obj: { num: 0 }, not: false });
      const d = chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: null, while: [rw("above")], exec: "next_open" }], sell: [{ when: null, while: [rw("below")], exec: "next_open" }] } });
      activeInds.push(d); flush();
      await until(() => { paint(); return !!refSpec(d.rule.buy[0].while[0]); }, 15000);
      _saveName[d.id] = nm;
      await savedDo(d, "save");
      const o = optOf(nm), atOnce = !!o && o.disabled && o.textContent.includes("it trades the chart it is on");
      _ruleEdId = d.id;
      window.chartIsLifelong = () => true; const saysOnLife = ruleEditorHtml().includes("choose the lifelong clusters here");
      window.chartIsLifelong = () => false; const silentElse = !ruleEditorHtml().includes("choose the lifelong clusters here");
      window.chartIsLifelong = lifeWas;
      const wordWas = window.subjectWord;
      window.subjectWord = () => "this lifelong cluster (each pane's own)";
      const whose = candleWord({}) === "this lifelong cluster's candle (its prices)" && candleWord({ on: "X" }) === "candle";
      window.subjectWord = wordWas;
      ok = names.length > 0 && every && rightGrey && atOnce && saysOnLife && silentElse && whose;
      note = names.length + " saved rules: every one listed " + every + ", greyed exactly when it has no universe " + rightGrey + " · a save reaches the list at once, greyed with why " + atOnce + " · the editor says it on a lifelong chart " + saysOnLife + ", elsewhere nothing " + silentElse + " · the candle says whose it is " + whose;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      window.chartIsLifelong = lifeWas; activeInds.length = n0; _ruleEdId = edWas; flush();
      await post("/saved?do=delete&name=" + encodeURIComponent(nm), {}).catch(() => {}); await savedLoad();
    }
    log(ok, "the Strategy pane lists every saved strategy: one over a universe is a pick, one with none is greyed with why, a save reaches the list at once; on a lifelong chart the editor says how to test it over every one", note);
  });
  await step("a measure's word says what its number is at every size: no menu of the List or the map names a day", async () => {
    const said = id => [...$(id).options].map(o => o.textContent);
    const named = [...said("rankMetric"), ...said("sizeMetric"), ...said("colorMetric")].filter(w => /\bdays?\b|\bdaily\b/i.test(w));
    const units = ["rsdown", "rsup", "ownvol"].map(k => fmt(k, 0.01)).filter(w => /\bday\b/.test(w));
    log(named.length === 0 && units.length === 0, "a measure's word says what its number is at every size: no menu of the List or the map names a day", "named a day: " + JSON.stringify(named) + " · units: " + JSON.stringify(units));
  });
  await step("a refusal is an answer, a failure holds only its own ask: a measure the server refuses is said at the pane in its words and on the status line with what the tiles still show, asked once, the next input's ask goes at once, back on it nothing is asked; no reply says the server is not answering, a server's failure says it failed, each asked again and holding no other ask back", async () => {
    let ok = false, note = "";
    const KEY = "no such measure", DOWN = "no reply to this", BROKE = "a failure at this", TILES = [KEY, DOWN, BROKE];
    const was = { fetch: window.fetch, size: $("sizeMetric").value, group: $("mapGroup").value, dock: { ..._dockOpen } }, asked = [];
    const pick = k => { $("sizeMetric").value = k; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); paint(); };
    const countOf = k => asked.filter(x => x.u.startsWith("/derive?name=" + encodeURIComponent(k) + "&")).length;
    const pause = ms => new Promise(r => setTimeout(r, ms));
    const model = () => { paint(); return treemapModel.value; };
    const keyOf = k => METRICS[k].spec ? METRICS[k].spec(-metricWin("sizeMetric")) : k;
    const fresh = () => Object.keys(METRICS).filter(k => !TILES.includes(k) && k !== "cmw" && !FUND_METRICS.has(k) && !Object.keys(_deriveCache).some(a => a.startsWith(keyOf(k) + "|")));
    const goesAtOnce = (k, t) => { const key = mapFrame.value.sizeKey, hit = asked.find(x => x.u.startsWith("/derive?name=" + encodeURIComponent(key) + "&")); return !!hit && hit.at - t < 500; };
    try {
      _dockOpen.map = true; paint();
      TILES.forEach(k => { METRICS[k] = { label: "the rig's " + k, signed: false, winFree: true }; });
      metricBoxes();
      window.fetch = (u, o) => {
        const su = String(u);
        if (su.startsWith("/derive?name=")) { asked.push({ u: su, at: performance.now() }); }
        if (su.startsWith("/derive?name=" + encodeURIComponent(DOWN) + "&")) { return Promise.reject(new TypeError("rigged: no reply")); }   // RIGGED: no reply cannot be had from a server that is up
        if (su.startsWith("/derive?name=" + encodeURIComponent(BROKE) + "&")) { return Promise.resolve(new Response(JSON.stringify({ error: "rigged: the server failed" }), { status: 500 })); }
        return was.fetch(u, o);
      };
      await until(() => { const M = model(); return !!M && !M.wait; }, 120000);
      const tilesWere = treemapShown.value.F.sizeLabel;
      pick(KEY);
      const refused = await until(() => { const M = model(); return !!M && !!M.wait && !!M.wait.refused; }, 15000);
      await pause(9000); paint();                                                // the old re-ask came every 4 s
      const once = countOf(KEY) === 1, line = () => paneErrLine("map").textContent, status = $("status").textContent, saidThere = /unknown derivation/.test(line());
      const statusOk = !/not answering/.test(status) && status.includes(METRICS[KEY].label) && status.includes(tilesWere), notBusy = !paneBusy("map") && mapLanded() && treemapShown.value.F.sizeLabel === tilesWere;
      const [next, next2, next3] = fresh(), t0 = performance.now();
      pick(next);
      const nextAsked = goesAtOnce(next, t0), lineDown = !/unknown derivation/.test(line());
      pick(KEY); await pause(300); paint();
      const backQuiet = countOf(KEY) === 1 && /unknown derivation/.test(line());
      languageLanded(); paint();
      const askedAfterTable = await until(() => { paint(); return countOf(KEY) === 2; }, 5000);
      pick(DOWN);
      const downSaid = await until(() => { const M = model(); return !!M && !!M.wait && M.wait.err === "down"; }, 5000) && /not answering/.test($("status").textContent);
      const t1 = performance.now(); pick(next2);
      const notHeld = goesAtOnce(next2, t1);
      pick(BROKE);
      const failedSaid = await until(() => { const M = model(); return !!M && !!M.wait && M.wait.err === "failed"; }, 5000) && /failed/.test($("status").textContent) && /rigged: the server failed/.test(line());
      const n1 = countOf(BROKE), againBroke = await until(() => { paint(); return countOf(BROKE) > n1; }, 6000), t2 = performance.now();
      pick(next3);
      const notHeld2 = goesAtOnce(next3, t2);
      pick(DOWN); const n2 = countOf(DOWN), againDown = await until(() => { paint(); return countOf(DOWN) > n2; }, 6000);
      // the other stores: a server's failure is asked again, a refusal stands
      const rigStore = async (group, url) => {
        const hits = [], f0 = window.fetch;
        window.fetch = (u, o) => { if (String(u).startsWith(url)) { hits.push(1); return Promise.resolve(new Response(JSON.stringify({ error: "rigged: the server failed" }), { status: 500 })); } return f0(u, o); };
        try {
          pick(was.size); $("mapGroup").value = group; $("mapGroup").dispatchEvent(new Event("input")); paint();
          const first = await until(() => { paint(); return hits.length >= 1; }, 15000);
          const again = await until(() => { paint(); return hits.length >= 2; }, 7000);
          return first && again;
        } finally { window.fetch = f0; }
      };
      for (const k of Object.keys(_superCache)) { delete _superCache[k]; }
      const superAgain = await rigStore("super", "/superclusters?");
      ok = refused && once && saidThere && statusOk && notBusy && !!next && !!next3 && nextAsked && lineDown && backQuiet && askedAfterTable && downSaid && notHeld && failedSaid && againBroke && notHeld2 && againDown && superAgain;
      note = "refused " + refused + " · asked once in 9 s " + once + " (" + countOf(KEY) + ") · its words at the pane " + saidThere + " · the status line (" + status + ") " + statusOk + " · nothing waits, the last frame stands " + notBusy + " · the next input's ask at once " + nextAsked + " · the line came down " + lineDown + " · back on it nothing asked, its words again " + backQuiet + " · the table moved, asked again " + askedAfterTable
        + " · no reply: said " + downSaid + ", holds nothing back " + notHeld + ", asked again " + againDown + " · a server's failure: said " + failedSaid + ", asked again " + againBroke + ", holds nothing back " + notHeld2 + " · the sets' store asks a failure again " + superAgain;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      window.fetch = was.fetch;
      TILES.forEach(k => { delete METRICS[k]; });
      metricBoxes(); deriveRefusalsDrop();
      for (const k of Object.keys(_superCache)) { delete _superCache[k]; }
      $("mapGroup").value = was.group; $("mapGroup").dispatchEvent(new Event("input"));
      pick(was.size); Object.assign(_dockOpen, was.dock); paint();
    }
    log(ok, "a refusal is an answer, a failure holds only its own ask: a measure the server refuses is said at the pane in its words and on the status line with what the tiles still show, asked once, the next input's ask goes at once, back on it nothing is asked; no reply says the server is not answering, a server's failure says it failed, each asked again and holding no other ask back", note);
  });
  await step("a server's failure is not remembered like an answer: said, and asked again by whoever reads its address, the run landing in its place; a refusal stands until the ask changes, its words whole", async () => {
    const fetch0 = window.fetch, words = "RuntimeError: the words of a failure, longer than any line was ever cut at, whole on the pane that asked for them";
    let ok = false, note = "", asks = { fail: 0, refuse: 0 };
    try {
      window.fetch = (u, o) => {
        const su = String(u);
        if (su.startsWith("/rig-failure")) { asks.fail++; return Promise.resolve(asks.fail === 1 ? new Response(JSON.stringify({ error: words }), { status: 500 }) : new Response(JSON.stringify({ made: true }), { status: 200 })); }
        if (su.startsWith("/rig-refusal")) { asks.refuse++; return Promise.resolve(new Response(JSON.stringify({ error: words }), { status: 400 })); }
        return fetch0(u, o);
      };
      const S = lazyStore((p) => "/rig-" + p, d => d, null);
      S.ensure("failure");
      await until(() => { const e = S.at("failure"); return !!e && !e.loading; }, 5000);
      const said = S.at("failure"), failedWhole = !!said.err && said.err === words && said.transient === true;
      await until(() => { const e = S.ensure("failure"); return !!e && !e.loading && !e.err; }, 15000);
      const landed = S.at("failure").made === true && asks.fail === 2;
      S.ensure("refusal");
      await until(() => { const e = S.at("refusal"); return !!e && !e.loading; }, 5000);
      await new Promise(r => setTimeout(r, 6000));
      S.ensure("refusal");
      const stood = S.at("refusal").err === words && !S.at("refusal").transient && asks.refuse === 1;
      ok = failedWhole && landed && stood;
      note = "the failure said whole " + failedWhole + ", asked again and landed " + landed + " (" + asks.fail + " asks) · the refusal stands " + stood + " (" + asks.refuse + " ask)";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { window.fetch = fetch0; }
    log(ok, "a server's failure is not remembered like an answer: said, and asked again by whoever reads its address, the run landing in its place; a refusal stands until the ask changes, its words whole", note);
  });

  await step("a group's row offers exactly what the server takes for a group: its net flow and its IBS from its members, an SMA over its own line, an ATR refused in the server's words; 'its sector's net flow above 0' writes, is read and runs", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true;
      const lines = [["savedline:netflow", "$netflow:21"], ["machine:ibs", "ibs"], ["machine:sma", "sma:50"], ["machine:atr", "atr:14"]];
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(x => x.dataset.act === act && x.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const P = "buy.0.while.0", S = "sell.0.while.0", row = () => d.rule.buy[0].while[0];
      set(P, "sec", "grp:sector");
      const answered = await until(() => { flush(); const os = el(P, "chip"); return !!os && ![...os.options].some(o => /asking the server/.test(o.textContent)); }, 20000);
      const opts = [...el(P, "chip").options], of = key => opts.find(o => o.value === key);
      const words = await Promise.all(lines.map(([, sp]) => fetch("/vocab?group=1&s=" + encodeURIComponent(sp)).then(r => r.json()).then(j => j.group)));
      const sameAsServer = lines.every(([key], i) => { const o = of(key); return !!o && o.disabled === !!words[i].refused && (!words[i].refused || o.textContent.includes(words[i].refused)); });
      const offered = !of("savedline:netflow").disabled && !of("machine:ibs").disabled && !of("machine:sma").disabled && of("machine:atr").disabled && words[0].take === "sum" && words[1].take === "mean" && words[2].take === "line";
      const everyKind = [], kindsAll = Object.keys(_subjects.groupings);
      for (const gk of kindsAll) {                                              // the same set for every subject kind: what a group takes is the line's, whichever group
        set(P, "sec", "grp:" + gk); flush();
        const os2 = [...el(P, "chip").options];
        everyKind.push(lines.every(([key], i) => { const o = os2.find(o2 => o2.value === key); return !!o && o.disabled === !!words[i].refused; }));
      }
      set(P, "sec", "grp:sector"); flush();
      const allKinds = everyKind.length === kindsAll.length && everyKind.every(Boolean);
      const chipsBefore = activeInds.length;
      set(P, "chip", "savedline:netflow");
      await until(() => { flush(); return !!refSpec(row()) && rowVocab(row()) !== undefined; }, 20000);
      const spec = refSpec(row()), wrote = /^gvalue~g.*\(\$netflow:21\)/.test(spec), v = rowVocab(row()), readable = !!v && !v.refused;
      // WHAT IS DRAWN IS WHAT IS READ: the row adds one line to the chart, the sector's own: its spec the row's spec, asked by the chart in a pane of its own; no line of the charted name came with it
      const added = activeInds.slice(chipsBefore), ownLine = added.length === 1 && added[0].id === row().chip && !!added[0].grp && indSpec(added[0], 0, 10) === spec && !activeInds.some(x => x.key === "netflow" && !x.grp);
      const asked = indRequests(0, 10, selectedTicker).some(q => q.d === added[0] && q.spec === spec && q.kind === "pane") && homeOf(added[0]) === added[0].id, drawnIsRead = ownLine && asked;
      set(S, "sec", "grp:sector"); await until(() => { flush(); const os = el(S, "chip"); return !!os; }, 10000); set(S, "chip", "machine:sma");
      await until(() => { flush(); return !!refSpec(d.rule.sell[0].while[0]); }, 20000);
      const overLine = refSpec(d.rule.sell[0].while[0]) === "gvalue" + grpTag(row().grp) + "(sma:" + lineById(d.rule.sell[0].while[0].chip).period + ")";
      set(P, "what", "above"); await until(() => { flush(); return !!el(P, "num"); }, 10000); set(P, "num", "0"); set("buy.0", "exec", "next_open");
      set(S, "chip", "savedline:netflow");
      const sRow = () => d.rule.sell[0].while[0];
      const oneChip = sRow().chip === row().chip;   // the same line of the same group: the one chip both rows read
      await until(() => { flush(); return rowVocab(sRow()) !== undefined; }, 20000);
      set(S, "what", "below"); await until(() => { flush(); return !!el(S, "num"); }, 10000); set(S, "num", "0"); set("sell.0", "exec", "next_open");
      const full = indSpec(d, 0, 10);
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(full)).then(x => x.json());
      const said = r.error || ((r.meta || {})[full] || {}).error, trades = ((r.rects || {})[full] || []).length, runs = !said && trades > 0;
      const sentence = ruleText(d), inWords = /net flow 21/.test(sentence);
      const cj = await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json()), j = cj.candles.findLastIndex(x => !x.forming) - 8, at = cj.candles[j].tEnd;   // a candle whose window holds no newest candle: that one's version is the store's and the cube's seam
      const col = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(spec)).then(x => x.json());
      const dv = await fetch("/derive?name=" + encodeURIComponent("$netflow:21") + "&set=" + row().grp.set + "&b=" + at + "&win=-21&res=1D").then(x => x.json());
      const secOf = t => (INSTR[t] && INSTR[t].sector) || null, peers = Object.entries(dv.values || {}).filter(([t, x]) => typeof x === "number" && secOf(t) === secOf(ID.AAPL));
      const handSum = peers.reduce((m, [, x]) => m + x, 0), servedV = ((col.cols || {})[spec] || [])[j], byHand = servedV != null && peers.length > 20 && Math.abs(servedV - handSum) <= 1e-6 * Math.max(1, Math.abs(handSum));
      ok = answered && offered && allKinds && sameAsServer && wrote && readable && overLine && runs && inWords && byHand && drawnIsRead && oneChip;
      note = "what is drawn is what is read: the row added its sector's line alone, spec the row's, asked in a pane of its own " + drawnIsRead + " · both rows read the one chip " + oneChip + " · the sector's net flow on AAPL's chart " + servedV + " vs its " + peers.length + " members' sum by hand " + handSum + " " + byHand + " · every subject kind the same set " + allKinds + " · the menu answered " + answered + " · offered net flow, IBS and SMA, ATR greyed " + offered + " · every option as the server says " + sameAsServer + " (" + (words[3].refused || "").slice(0, 50) + ") · the row writes " + String(spec).slice(0, 70) + " " + wrote + " · its words " + readable + " · an SMA over the group's line " + overLine + " · it runs on the engine: " + trades + " trades " + (said || "") + " · the sentence " + sentence.slice(0, 80);
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { activeInds.length = n0; $("indType").value = typeWas; _ruleEdId = edWas; selectedTicker = tkWas; flush(); }
    log(ok, "a group's row offers exactly what the server takes for a group: its net flow and its IBS from its members, an SMA over its own line, an ATR refused in the server's words; 'its sector's net flow above 0' writes, is read and runs", note);
  });

  await step("the add row is the server's set for what the chart shows: a name, a group, a sector, a lifelong circle; each there, greyed exactly when the server says, its reason in its words; a security picked in 'on' reads as a name; a greyed pick adds nothing and says why; a refused indicator says the server's words at its pane; the sector stack is the set's", async () => {
    const NAME = "the add row is the server's set for what the chart shows: a name, a group, a sector, a lifelong circle; each there, greyed exactly when the server says, its reason in its words; a security picked in 'on' reads as a name; a greyed pick adds nothing and says why; a refused indicator says the server's words at its pane; the sector stack is the set's";
    let ok = false, note = "";
    const n0 = activeInds.length, typeWas = $("indType").value, onWas = $("indOn").value, tkWas = selectedTicker, stackWas = stackMode, grpWas = $("mapGroup").value;
    let setNow = null;                                 // the fresh set this step asks for: what it leaves behind, for a snapshot from before it landed would bring back a line since deleted
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      const S = await fetch("/vocab?subjects=1").then(r => r.json());
      setNow = S;
      await until(() => !!_subjects && _subjects.stamp === S.stamp, 15000);
      const bad = [], seen = {};
      const offers = (where, sel, items, others) => {
        const os = [...sel.options].filter(o => !(others || []).some(f => f(o)));
        for (const it of items) {
          const o = os.find(o2 => o2.value === it.key);
          if (!o) { bad.push(where + ": " + it.key + " missing"); continue; }
          if (o.disabled !== !it.taken) { bad.push(where + ": " + it.key + " greyed " + o.disabled + " against the server's " + !it.taken); }
          if (!it.taken && !o.textContent.includes(it.why)) { bad.push(where + ": " + it.key + " without its reason"); }
        }
        for (const o of os) { if (!items.some(it => it.key === o.value)) { bad.push(where + ": " + o.value + " is the page's own"); } }
      };
      const addSet = K => {                              // what the set says of a kind, as the add row offers it: a saved line that is a machine's own line is that machine's entry
        const lines = K.lines.filter(x => _language[x.key] && !_language[x.key].error && !_language[x.key].machine);
        return [...K.machines, ...lines];
      };
      const others = [o => o.value.startsWith("saved:"), o => o.value.startsWith("mix:")];
      const check = kind => {
        seen[kind] = addSet(S.kinds[kind]).filter(x => !x.taken).length;
        offers(kind, $("indType"), addSet(S.kinds[kind]), others);
        offers(kind + " swings", $("indInput"), S.kinds[kind].swings, [o => o.value === ""]);
      };
      check("name");
      const rigged = JSON.parse(JSON.stringify(S));      // a rigged set moves the menu: the page holds no list of its own
      rigged.kinds.name.machines.find(x => x.key === "ema").taken = false; rigged.kinds.name.machines.find(x => x.key === "ema").why = "rigged reason";
      _subjects = rigged; flush();
      const riggedOpt = [...$("indType").options].find(o => o.value === "ema"), riggedOk = !!riggedOpt && riggedOpt.disabled && riggedOpt.textContent.includes("rigged reason");
      _subjects = S; flush();
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      for (const [stack, kind] of [["clusters", "lifelong"], ["sectors", "sector"]]) {
        stackMode = stack; flush();
        if (chartKind() !== kind) { bad.push(stack + ": the chart reads as " + chartKind()); continue; }
        check(kind);
      }
      stackMode = stackWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush();
      // A GREYED PICK ON A GROUP'S CHART: it stays, says why, adds nothing; 'on' a security it is a name's
      chartGroupAvg("rig add row", rigRecipe(dates.length - 600, 1, 3), "suite"); flush();
      const kindGroup = chartKind() === "group";
      if (kindGroup) { check("group"); }
      const atrIt = S.kinds.group.machines.find(x => x.key === "atr");
      $("indType").value = "atr"; $("indType").dispatchEvent(new Event("change")); flush();
      const nBefore = activeInds.length; $("indAdd").click(); flush();
      const said = $("indDecides").textContent, noAdd = activeInds.length === nBefore && $("indType").value === "atr" && !atrIt.taken && said.includes(atrIt.why);
      $("indOn").value = ID.QQQ; $("indOn").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const onName = ![...$("indType").options].find(o => o.value === "atr").disabled;
      $("indOn").value = ""; $("indOn").dispatchEvent(new Event("change", { bubbles: true })); flush();
      // AN INDICATOR THE CHART ALREADY HOLDS, REFUSED: the server's words at its pane, read off the pane
      $("indDecides").textContent = ""; flush();
      const atrChip = chipOf({ key: "atr", id: _indSeq++, color: pickIndColor(), period: 14 }); activeInds.push(atrChip); flush();
      const atrWords = atrIt.why.split(": ").pop();
      await until(() => { paint(); return $("stockpane").textContent.includes(atrWords); }, 30000);
      const atPane = $("stockpane").textContent.includes(atrWords);
      activeInds.length = n0; selectedTicker = ID.AAPL; flush();
      // THE SECTOR STACK IS THE SET'S: a rigged set of two funds, two subjects
      stackMode = "sectors"; flush();
      const subjectsSay = () => JSON.stringify(chartSubjects(selectedTicker).subjects);
      const allThere = S.sector_funds.every(f => subjectsSay().includes(f.key));
      _subjects = { ...S, sector_funds: S.sector_funds.slice(1, 3) }; flush();
      const followsSet = !subjectsSay().includes(S.sector_funds[0].key) && subjectsSay().includes(S.sector_funds[1].key);
      _subjects = S; flush();
      const funds = S.sector_funds.length === 11 && S.sector_funds.every(f => f.key && f.shown && f.words) && allThere && followsSet;
      stackMode = stackWas; flush();
      ok = !bad.length && riggedOk && kindGroup && noAdd && onName && atPane && funds && seen.lifelong > 0 && seen.name === 0;
      note = (bad.length ? bad.slice(0, 6).join(" | ") + " · " : "") + "greyed per kind " + JSON.stringify(seen) + " · a rigged set moves the menu " + riggedOk + " · on a group's chart the row reads as a group " + kindGroup + " · a greyed pick adds nothing and says why " + noAdd + " (" + said.slice(0, 80) + ") · on QQQ it is a name's " + onName + " · a refused indicator's words at its pane " + atPane + " (" + atrWords.slice(0, 50) + ") · the sector stack follows the set " + funds;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { _subjects = setNow || _subjects; stackMode = stackWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); activeInds.length = n0; $("indOn").value = onWas; $("indType").value = typeWas; selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  await step("every menu of a rule's row is the server's set, one kind of subject at a time: a name, the ticker's group, the ticker's sector, a universe, a chart of a group, of a sector, of a lifelong circle; each option there, greyed exactly when the server says, its reason in its words, nothing else; a rigged set moves the menu, so the page holds no list of its own", async () => {
    const NAME = "every menu of a rule's row is the server's set, one kind of subject at a time: a name, the ticker's group, the ticker's sector, a universe, a chart of a group, of a sector, of a lifelong circle; each option there, greyed exactly when the server says, its reason in its words, nothing else; a rigged set moves the menu, so the page holds no list of its own";
    let ok = false, note = "";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, stackWas = stackMode, grpWas = $("mapGroup").value;
    let setNow = null;                                 // the fresh set this step asks for: what it leaves behind, for a snapshot from before it landed would bring back a line since deleted
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      const S = await fetch("/vocab?subjects=1").then(r => r.json());
      setNow = S;
      await until(() => !!_subjects && _subjects.stamp === S.stamp, 15000);
      const atr = chipOf({ key: "atr", id: _indSeq++, color: pickIndColor(), period: 14 });
      activeInds.push(atr); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(x => x.dataset.act === act && x.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const P = "buy.0.while.0", bad = [];
      const same = (where, sel, items, others) => {     // the select offers exactly these: each there, greyed exactly when not taken, its reason in its words, what a pick costs said; nothing but them and `others` (the empty choice, what a chart holds)
        if (!sel) { bad.push(where + ": no select"); return; }
        const os = [...sel.options], keys = new Set(items.map(it => String(it.key)));
        for (const it of items) {
          const o = os.find(o2 => o2.value === String(it.key));
          if (!o) { bad.push(where + ": " + it.key + " missing"); continue; }
          if (o.disabled !== !it.taken) { bad.push(where + ": " + it.key + " greyed " + o.disabled + " against the server's " + !it.taken); }
          if (!it.taken && !o.textContent.includes(it.why)) { bad.push(where + ": " + it.key + " without its reason"); }
          if (it.says && !o.textContent.includes(it.says)) { bad.push(where + ": " + it.key + " without what it costs"); }
        }
        for (const o of os) { if (!keys.has(o.value) && !(others || []).some(f => f(o))) { bad.push(where + ": " + o.value + " is the page's own"); } }
      };
      const line = (x, key) => ({ key, taken: x.taken && !x.not_yet && x.rule !== false, why: !x.taken ? x.why : x.not_yet || x.why_rule });
      const lineSet = K => {                            // the set's lines and machines as a row offers them: a saved line that is a machine's own line is that machine's entry
        const out = new Map();
        for (const x of K.machines) { if (x.reads !== "composite") { out.set(x.key, line(x, "machine:" + x.key)); } }
        for (const x of K.lines) { const m = (_language[x.key] || {}).machine; if (m && out.has(m)) { out.set(m, line(x, "machine:" + m)); } else { out.set(x.key, line(x, "savedline:" + x.key)); } }
        return [...out.values()];
      };
      const added = p2 => { const g = el(p2, "chip").querySelector('optgroup[label="' + S.grammar.row.added + '"]'); return { options: g ? [...g.children] : [] }; };
      const empty = o => o.value === "", isSec = o => !o.value.startsWith("uni:") && !o.value.startsWith("grp:"), held = o => /^\d+$/.test(o.value);
      const answered = async () => { await until(() => { flush(); const s2 = el(P, "chip"); return !!s2 && ![...s2.options].some(o => /asking the server/.test(o.textContent)) && ![...el(P, "sec").options].some(o => /asking the server/.test(o.textContent)); }, 20000); };
      // A NAME
      const nm = S.kinds.name; await answered();
      same("name: subject", el(P, "sec"), nm.subjects.map(it => ({ ...it, words: "" })), [isSec]);
      same("name: its lines", added(P), lineSet(nm));
      set(P, "chip", "candle");
      same("name: a part", el(P, "part"), nm.parts, [empty]); same("name: its candles", el(P, "res"), nm.sizes);
      set(P, "part", "close"); same("name: read as", el(P, "rank"), nm.read_as.map(it => it.key && it.taken ? { ...it, taken: false, why: nm.parts.find(q => q.key === "close").why_rank } : it));
      same("name: the book's position", { options: [...el(P, "chip").options].filter(o => o.value === "position") }, [{ key: "position", taken: false, why: S.grammar.reads.find(x => x.key === "entry").why_buy }]);
      same("a sell row's position", { options: [...el("sell.0.while.0", "chip").options].filter(o => o.value === "position") }, [{ key: "position", taken: true }]);
      // A NAME NO SET HOLDS: the membership a run reads, said in the menu
      selectedTicker = ID.SPY; flush();
      const facts = await fetch("/vocab?of_name=" + encodeURIComponent(ID.SPY)).then(r => r.json()); await answered();
      same("a name no set holds: subject", { options: [...el(P, "sec").options].filter(o => o.value.startsWith("grp:")) }, Object.keys(S.groupings).map(g => ({ key: "grp:" + g, ...facts.groups[g] })));
      const noneOk = Object.values(facts.groups).every(x => !x.taken && /has no/.test(x.why));
      selectedTicker = ID.AAPL; flush(); await answered();
      // THE TICKER'S GROUP AND SECTOR
      const factsA = await fetch("/vocab?of_name=" + encodeURIComponent(ID.AAPL)).then(r => r.json());
      for (const [g, kind] of [["cluster", "group"], ["basket", "group"], ["super", "group"], ["sector", "sector"]]) {
        const K = S.kinds[kind];
        set(P, "sec", "grp:" + g); await answered();
        same(g + ": its lines", added(P), lineSet(K));
        same(g + ": a part", { options: [...el(P, "chip").options].filter(o => o.value.startsWith("part:")) }, K.parts.filter(q => q.key !== "close").map(q => ({ ...q, key: "part:" + q.key })));
        same(g + ": the sets", el(P, "grp.set"), S.universes.map(it => ({ ...it, ...factsA.sets[it.key] })));
        set(P, "chip", "gline"); same(g + ": its candles", el(P, "res"), K.sizes);
        set(P, "chip", "machine:ret"); await answered(); same(g + ": read as", el(P, "rank"), K.read_as);
        set(P, "sec", ""); await answered();
      }
      const chipsU = activeInds.length;
      set(P, "sec", "uni:sp500"); await answered();
      same("a universe: its lines", added(P), lineSet(S.kinds.universe));
      same("a universe: its own", { options: [...el(P, "chip").options].filter(o => !o.parentElement.label) }, [{ key: "breadth", taken: true }], [held]);
      same("a universe: its candles", el(P, "res"), S.kinds.universe.sizes);
      const noUniChip = activeInds.length === chipsU;
      set(P, "sec", ""); await answered();
      // A CHART OF A GROUP, OF A SECTOR, OF A LIFELONG CIRCLE: no ticker, each line by the server's word; a part or an ATR it does not take greyed
      const atrWhy = (await fetch("/vocab?group=1&s=" + encodeURIComponent("atr:14")).then(r => r.json())).group.refused;
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      for (const [stack, kind] of [["sectors", "sector"], ["clusters", "lifelong"]]) {
        stackMode = stack; flush();
        const K = S.kinds[kind];
        if (chartKind() !== kind) { bad.push(stack + ": the chart reads as " + chartKind()); continue; }
        await answered();
        same(kind + " chart: subject", el(P, "sec"), K.subjects.map(it => ({ ...it, words: "" })), [isSec]);
        same(kind + " chart: its lines", added(P), lineSet(K));
        same(kind + " chart: an ATR on the chart", { options: [...el(P, "chip").options].filter(o => o.value === String(atr.id)) }, [{ key: atr.id, taken: false, why: atrWhy }]);
        set(P, "chip", "candle"); same(kind + " chart: a part", el(P, "part"), K.parts, [empty]);
        set(P, "part", "volume"); same(kind + " chart: read as", el(P, "rank"), K.read_as);
        set(P, "chip", ""); flush();
      }
      stackMode = stackWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush();
      await answered();
      // THE EXECUTION: what a line cannot take says why; until the server has said, resting needs a level
      const execOpt = v => [...el("buy.0", "exec").options].find(o => o.value === v), restWhy = S.grammar.execs.find(x => x.key === "resting").needs_level;
      const execOk = execOpt("resting").disabled && execOpt("resting").textContent.includes(restWhy) && !execOpt("next_open").disabled;
      // THE ATTACK: a rigged set moves the menu at once, so no list stands behind it
      const rig = JSON.parse(JSON.stringify(S));
      rig.kinds.name.parts = rig.kinds.name.parts.filter(q => q.key !== "dollars").map(q => q.key === "volume" ? { ...q, taken: false, why: "a rigged reason" } : q);
      rig.kinds.name.sizes = rig.kinds.name.sizes.filter(z => z.key !== "1W");
      rig.kinds.name.machines = rig.kinds.name.machines.filter(x => x.key !== "rsi");
      rig.kinds.name.subjects = rig.kinds.name.subjects.filter(x => x.key !== "grp:basket");
      _subjects = rig; flush();
      set(P, "chip", "candle");
      const pOpt = v => [...el(P, "part").options].find(o => o.value === v);
      const rigged = !pOpt("dollars") && pOpt("volume").disabled && pOpt("volume").textContent.includes("a rigged reason") && ![...el(P, "res").options].some(o => o.value === "1W") && ![...el(P, "chip").options].some(o => o.value === "machine:rsi") && ![...el(P, "sec").options].some(o => o.value === "grp:basket");
      _subjects = S; flush();
      ok = bad.length === 0 && noneOk && noUniChip && execOk && rigged;
      note = (bad.length ? "NOT THE SET: " + bad.slice(0, 8).join(" | ") + " (" + bad.length + ")" : "every select of every kind is the set") + " · a name no set holds says so " + noneOk + " (" + facts.groups.sector.why + ") · a universe's breadth adds nothing to the chart " + noUniChip + " · resting greyed with its reason until the server has said " + execOk + " · a rigged set moves the menu " + rigged;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { _subjects = setNow || _subjects; stackMode = stackWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); activeInds.length = n0; $("indType").value = typeWas; _ruleEdId = edWas; selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  await step("the waiting line says an indicator's words: while its ask is on its way the indicator's name, never its spec; an ask an edit left behind is nothing the chart waits for", async () => {
    const NAME = "the waiting line says an indicator's words: while its ask is on its way the indicator's name, never its spec; an ask an edit left behind is nothing the chart waits for";
    let ok = false, note = "";
    const n0 = activeInds.length, tkWas = selectedTicker, fetch0 = window.fetch;
    let release = null;
    const held = new Promise(res => { release = res; });
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      window.fetch = (u, o) => String(u).startsWith("/indicators?") ? held.then(() => fetch0(u, o)) : fetch0(u, o);   // RIGGED: the asks stand while this holds
      const c = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 37 });
      activeInds.push(c); flush();
      const said = () => { paint(); return $("stockBusy").textContent; };
      const first = await until(() => /indicator SMA 37/.test(said()), 15000), rawA = /sma:37/.test(said());
      c.period = 38; flush();
      const second = await until(() => /indicator SMA 38/.test(said()), 15000), text = said(), noLeftover = !/sma:3[78]/.test(text) && !/SMA 37/.test(text);
      ok = first && !rawA && second && noLeftover;
      note = "the chip's words while on its way " + first + " (" + text.slice(0, 80) + ") · after an edit the new chip's alone, the old ask not waited for, no spec " + noLeftover;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { release(); window.fetch = fetch0; activeInds.length = n0; selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  await step("picking a row's line keeps how it is read: its rank, its word and its number stay when the new line's words hold them, and a word they do not hold asks to be chosen and sends nothing", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true;
      const a = chipOf({ key: "ret", id: _indSeq++, color: pickIndColor(), period: 21 }), b = chipOf({ key: "ret", id: _indSeq++, color: pickIndColor(), period: 63 });   // lines with no scale: a rank by a price level is refused (2026-11-04)
      activeInds.push(a, b); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(x => x.dataset.act === act && x.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy");
      const row = () => d.rule.buy[0].while[0], P = "buy.0.while.0";
      set(P, "chip", String(a.id));
      set(P, "rank", "sp500");
      await until(() => { flush(); return rowVocab(row()) && !!el(P, "what"); }, 30000);
      set(P, "what", "top");
      await until(() => { flush(); return !!el(P, "num"); }, 15000);
      set(P, "num", "3");
      const before = JSON.stringify([row().rank, row().what, row().obj]);
      set(P, "chip", String(b.id));
      const kept = row().chip === b.id && row().rank === "sp500" && row().what === "top" && row().obj && row().obj.num === 3;
      await until(() => { flush(); return rowVocab(row()) !== undefined; }, 30000);
      flush();
      const stands = row().rank === "sp500" && row().what === "top" && row().obj && row().obj.num === 3 && /top|3/.test(ruleWords(row(), "while"));
      row().what = "not a word of this line"; flush();
      const notSent = ruleServer(d, null, null, null) === null;                  // a word the line does not hold: unfinished, nothing asked of the server
      ok = kept && stands && notSent;
      note = "before " + before + " · right after the pick kept " + kept + " · once its words landed it stands " + stands + " ('" + ruleWords(row(), "while").slice(0, 70) + "') · a word it does not hold sends nothing " + notSent;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.length = n0; $("indType").value = typeWas; _ruleEdId = edWas; selectedTicker = tkWas; flush(); }
    log(ok, "picking a row's line keeps how it is read: its rank, its word and its number stay when the new line's words hold them, and a word they do not hold asks to be chosen and sends nothing", note);
  });

  await step("the candle in every rule row: its seven parts, its security and its candles once a row picks it; one list of words for every line; a dollar-volume floor in $M; a dollar-volume line compared only with dollar volume; SPY's close named by its ticker; the engine runs it", async () => {
    const NAME = "the candle in every rule row: its seven parts, its security and its candles once a row picks it; one list of words for every line; a dollar-volume floor in $M; a dollar-volume line compared only with dollar volume; SPY's close named by its ticker; the engine runs it";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const sd = chipOf({ key: "sma", id: _indSeq++, color: "#ffd166", period: 20, of: "dollars" }), sp = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 50 });
      const ss = chipOf({ key: "sma", id: _indSeq++, color: "#5dd56f", period: 200, on: ID.SPY });   // an average on SPY: the candle can be read on its security
      activeInds.push(sd, sp, ss); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      await until(() => _subjects.kinds.name.parts.every(q => ruleVocab(q.key) !== undefined) && ruleVocab("dollars~s/1D") !== undefined && [sd, sp, ss].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the editor holds: " + [...ed.querySelectorAll("[data-p]")].map(x => x.dataset.p + "/" + x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const subj = [...el("buy.0.while.0", "chip").options].filter(o => !o.disabled).map(o => o.value);
      const offered = subj.includes("candle") && subj.includes(String(sd.id)) && !["close", "volume", "dollars"].some(v => subj.includes(v));   // the candle once, beside the indicators: the chart's three lines are its parts now
      set("buy.0.while.0", "chip", "candle");
      const parts = [...el("buy.0.while.0", "part").options].filter(o => o.value).map(o => o.value).join(), secSel = el("buy.0.while.0", "sec"), resSel = el("buy.0.while.0", "res");
      const firsts = parts === "open,high,low,close,volume,dollars,flow" && secSel.value === "" && secSel.options[secSel.selectedIndex].textContent === "ticker" && resSel.value === "" && resSel.options[resSel.selectedIndex].textContent === "as the chart";
      set("buy.0.while.0", "part", "dollars"); set("buy.0.while.0", "res", "1D"); flush();
      const grp = (p2, lbl) => [...el(p2, "what").querySelectorAll('optgroup[label^="' + lbl + '"] option')].map(o => o.value);
      const oneList = grp("buy.0.while.0", "the moment it").join() === "cross_up,cross_down" && grp("buy.0.while.0", "while it").join() === "above,below";
      set("buy.0.while.0", "what", "above");
      const numUnit = !!el("buy.0.while.0", "num") && el("buy.0.while.0", "num").parentElement.textContent.includes("$M");
      set("buy.0.while.0", "num", "50"); set("buy.0.while.0", "per", "1D");   // an amount over a candle's trading time: per a 1-day candle (2026-10-18)
      set("sell.0.while.0", "chip", String(sd.id)); set("sell.0.while.0", "what", "below");
      const objs = [...el("sell.0.while.0", "obj").options].map(o => o.value);
      const objOk = objs.includes("num") && objs.includes("candle") && objs.includes(String(sd.id)) && !objs.includes(String(sp.id));   // a number, the candle, a dollar-volume line (its own, read at another offset) - never an average of price
      set("sell.0.while.0", "obj", "candle"); flush();
      const live = () => [...el("sell.0.while.0", "obj.part").options].filter(o => o.value && !o.disabled).map(o => o.value).join();
      const greyOk = await until(() => { flush(); return live() === "dollars,flow"; }, 15000), liveSaw = live();   // against an average of dollar volume, the candle's parts measuring dollars: its dollar volume and its money flow (2026-11-02)
      set("sell.0.while.0", "obj", "num"); set("sell.0.while.0", "num", "50"); set("sell.0.while.0", "per", "1D");
      click("addc", "buy.0");
      const rowP = [...ed.querySelectorAll('[data-f="chip"]')].map(x => x.dataset.p).filter(p2 => /^buy\.0\.while\.\d+$/.test(p2)).pop();
      set(rowP, "chip", "candle"); set(rowP, "part", "close"); set(rowP, "sec", ID.SPY);
      const spyWords = ruleText(d), spyNamed = spyWords.includes(tickerOf(ID.SPY) + "'s close · as the chart") && !spyWords.includes("@");
      click("delc", rowP);
      execUI(set, d, "next_open", "next_open");
      const spec = indSpec(d, 0, 10);
      const r = spec ? await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(spec)).then(x => x.json()) : {};
      const err = r.error || ((r.meta || {})[spec] || {}).error || null, R = (r.rects || {})[spec] || [];
      const runs = !!spec && !err && R.length >= 1;
      const sr = JSON.stringify(ruleServer(d, 0, 10)), txt = ruleText(d);
      const sizedOk = sr.includes('"src":"dollars~s/1D"') && txt.includes("dollar volume · " + sizeWords("1D") + " is above 50 per " + sizeWords("1D") + " candle") && txt.includes(indLabel(sd) + " · as the chart");
      ok = offered && firsts && oneList && numUnit && objOk && greyOk && spyNamed && sizedOk && runs;
      note = "the candle offered once, the three lines gone=" + offered + " | its seven parts, ticker and as the chart first=" + firsts + " (" + parts + ") | one list of words=" + oneList + " | a number in $M=" + numUnit + " | a dollar-volume line's objects=" + objOk + " (" + objs.join(",") + ") | the candle's parts against it: dollar volume and money flow=" + greyOk + " (" + liveSaw + ") | SPY's close by its ticker=" + spyNamed + " | every line says its candles=" + sizedOk + " | " + (err || R.length + " trades");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  // itself 1 back, ATR 1 back below SMA 20 of ATR, the close above the high 1 back over the last 5, the volume greater by 15% than the volume 1
  // back, SMA 30 of volume above 0.5 (M shares); sold once held 5 candles - and every trade the engine makes is where the served columns say,
  // worked by hand
  await step("the ATR breakout's entry built in the editor: offsets, the last 5 highs, the volume above the volume 1 back + 0.15 x itself; the rule's words say each; every trade is where the served columns say, by hand", async () => {
    const NAME = "the ATR breakout's entry built in the editor: offsets, the last 5 highs, the volume above the volume 1 back + 0.15 x itself; the rule's words say each; every trade is where the served columns say, by hand";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const s200 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 200 }), atr = chipOf({ key: "atr", id: _indSeq++, color: "#ffb454", period: 14 });
      const sa = chipOf({ key: "sma", id: _indSeq++, color: "#ffd166", period: 20, ofId: atr.id }), sv = chipOf({ key: "sma", id: _indSeq++, color: "#5dd56f", period: 30, of: "volume" });
      activeInds.push(s200, atr, sa, sv); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      await until(() => ["close", "high", "volume"].every(q => ruleVocab(q) !== undefined) && [s200, atr, sa, sv].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the editor holds: " + [...ed.querySelectorAll("[data-p]")].map(x => x.dataset.p + "/" + x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      for (let k = 1; k < 6; k++) { click("addc", "buy.0"); }
      const R_ = k => "buy.0.while." + k;
      set(R_(0), "chip", "candle"); set(R_(0), "part", "close"); set(R_(0), "what", "above"); set(R_(0), "obj", String(s200.id));            // the close above SMA 200
      set(R_(1), "chip", String(s200.id)); set(R_(1), "what", "above"); set(R_(1), "obj", String(s200.id)); set(R_(1), "obj.offset", "-1");   // SMA 200 above itself 1 back
      set(R_(2), "chip", String(atr.id)); set(R_(2), "offset", "-1"); set(R_(2), "what", "below"); set(R_(2), "obj", String(sa.id));        // ATR 1 back below SMA 20 of ATR
      set(R_(3), "chip", "candle"); set(R_(3), "part", "close"); set(R_(3), "what", "above"); set(R_(3), "obj", "candle"); set(R_(3), "obj.part", "high");
      set(R_(3), "obj.read", "highest"); set(R_(3), "obj.n", "5"); set(R_(3), "obj.offset", "-1");                                             // the close above the highest high of the last 5, ending 1 back
      set(R_(4), "chip", "candle"); set(R_(4), "part", "volume"); set(R_(4), "what", "above"); set(R_(4), "obj", "candle"); set(R_(4), "obj.part", "volume"); set(R_(4), "obj.offset", "-1");
      set(R_(4), "obj.addOn", true); set(R_(4), "obj.addK", "0.15"); set(R_(4), "obj.addChip", "candle"); set(R_(4), "obj.add.part", "volume"); set(R_(4), "obj.add.offset", "-1");   // the volume above the volume 1 back + 0.15 x the volume 1 back
      set(R_(5), "chip", String(sv.id)); set(R_(5), "what", "above"); set(R_(5), "num", "0.5"); set(R_(5), "per", "1D");                      // SMA 30 of volume above 0.5 M shares per 1-day candle
      set("sell.0.while.0", "chip", "position"); set("sell.0.while.0", "part", "held"); set("sell.0.while.0", "res", "1D");
      await until(() => rowVocab(d.rule.sell[0].while[0]) !== undefined, 15000); flush();
      set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "num", "5"); set("sell.0.while.0", "not", true);   // held at least 5 candles of 1 day: not below 5
      execUI(set, d, "next_open", "next_open");
      const S2 = indSpec(s200, 0, 10), A = indSpec(atr, 0, 10), SA = indSpec(sa, 0, 10), SV = indSpec(sv, 0, 10);
      const want = { buy: [{ exec: "next_open", while: [{ src: "close", what: "above", obj: { src: S2 } }, { src: S2, what: "above", obj: { src: S2, offset: -1 } }, { src: A, offset: -1, what: "below", obj: { src: SA } },
        { src: "close", what: "above", obj: { src: "high", take: "highest", n: 5, offset: -1 } }, { src: "volume", what: "above", obj: { src: "volume", offset: -1, add: { k: 0.15, src: "volume", offset: -1 } } }, { src: SV, what: "above", obj: { num: 0.5, per: "1D" } }] }],
        sell: [{ exec: "next_open", while: [{ src: "position:held~s/1D", what: "below", obj: { num: 5 }, not: true }] }] };
      const asWritten = canon(ruleServer(d, 0, 10)) === canon(want);
      const txt = ruleText(d);
      const said = txt.includes("close · as the chart is above high · as the chart · the highest of the last 5 · ending 1 back") && txt.includes("volume · as the chart is above volume · as the chart · 1 back + 0.15 \u00d7 volume · as the chart · 1 back")
        && txt.includes(ruleLabel(atr) + " · 1 back is below " + ruleLabel(sa)) && txt.includes(ruleLabel(s200) + " is above " + ruleLabel(s200) + " · 1 back");
      const spec = indSpec(d, 0, 10), q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const [r, cj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, S2, A, SA, SV].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json())]);
      const err = r.error || ((r.meta || {})[spec] || {}).error || null;
      if (err) { throw new Error(err); }
      const cs = cj.candles, C = cs.map(x => x.c), H = cs.map(x => x.h), V = cs.map(x => x.v), c2 = r.cols[S2], ca = r.cols[A], csa = r.cols[SA], csv = r.cols[SV], n = cs.length;
      const k_ = (...v) => v.every(x => x != null);
      const cond = k => k >= 5 && k_(C[k], c2[k], c2[k - 1], ca[k - 1], csa[k], V[k], V[k - 1], csv[k]) && H.slice(k - 5, k).every(x => x != null)
        && C[k] > c2[k] && c2[k] > c2[k - 1] && ca[k - 1] < csa[k] && C[k] > Math.max(...H.slice(k - 5, k)) && V[k] > V[k - 1] + 0.15 * Math.abs(V[k - 1]) && csv[k] > 0.5;
      const settled = cs.findLastIndex(x => !x.forming), hand = [];
      for (let k = 0; k + 1 <= settled; k++) { if (cond(k)) { const a = k + 1; hand.push(a + ">" + (a + 5)); k = a + 4; } }   // bought at the open after the close it holds at, sold at the open after its fifth close; the close it is sold at decides again
      const got = ((r.rects || {})[spec] || []).filter(x => x.why !== "open").map(x => x.a + ">" + x.b), handIn = hand.filter(t => +t.split(">")[1] <= settled);
      const same = got.join() === handIn.join() && got.length >= 3;
      ok = asWritten && said && same;
      note = "the rows as written=" + asWritten + " | the words say each=" + said + " | " + got.length + " trades, each where the columns say by hand=" + same + (same ? "" : " (" + tradeDiff(got, handIn, cs) + ")");   // a failure's evidence is never cut: where the two lists part
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  // (resting, from the fill), the stop at the position's entry price + -1.5 x the ATR at entry (the next open), the rest under SMA 10 once some
  // is sold - every part sold at the target is at the entry + 2.25 x the ATR of the close that decided the buy (or the open past it), by hand
  await step("the ATR breakout's exits built in the editor: each line its execution, half sold resting at the entry + 2.25 x the ATR at entry, the stop and the rest at the next open; every part where the served candles say, by hand; the Signal test's trades the chart's", async () => {
    const NAME = "the ATR breakout's exits built in the editor: each line its execution, half sold resting at the entry + 2.25 x the ATR at entry, the stop and the rest at the next open; every part where the served candles say, by hand; the Signal test's trades the chart's";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const s10 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 10 }), atr = chipOf({ key: "atr", id: _indSeq++, color: "#ffb454", period: 14 });
      activeInds.push(s10, atr); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd");
      await until(() => ["close", "high", "position:entry", "position:sold"].every(q => ruleVocab(q) !== undefined) && [s10, atr].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the editor holds: " + [...ed.querySelectorAll("[data-p]")].map(x => x.dataset.p + "/" + x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell"); click("addl", "sell"); click("addl", "sell");
      const sellOpts = [...el("sell.0.while.0", "chip").options].map(o => o.value), buyOpts = [...el("buy.0.while.0", "chip").options].map(o => o.value);
      const posOpt0 = p2 => [...el(p2, "chip").options].find(o => o.value === "position"), posOffered = !posOpt0("sell.0.while.0").disabled && posOpt0("buy.0.while.0").disabled && posOpt0("buy.0.while.0").textContent.includes("a sell line's");   // the position is a sell line's: greyed on a buy line, saying so
      set("buy.0.while.0", "chip", "candle"); set("buy.0.while.0", "part", "close"); set("buy.0.while.0", "what", "cross_up"); set("buy.0.when", "obj", String(s10.id)); set("buy.0", "exec", "next_open");
      const priceVsEntry = (p2, what, k) => {                    // the candle's close / high against the position's entry price + k x the ATR at entry
        set(p2, "what", what); set(p2, "obj", "position"); set(p2, "obj.addOn", true); set(p2, "obj.addK", String(k)); set(p2, "obj.addChip", String(atr.id)); set(p2, "obj.add.read", "entry");
      };
      set("sell.0.while.0", "chip", "candle"); set("sell.0.while.0", "part", "close"); priceVsEntry("sell.0.while.0", "below", -1.5); set("sell.0", "exec", "next_open");
      set("sell.1.while.0", "chip", "candle"); set("sell.1.while.0", "part", "high"); priceVsEntry("sell.1.while.0", "above", 2.25);
      click("addc", "sell.1"); set("sell.1.while.1", "chip", "position"); set("sell.1.while.1", "part", "sold");
      await until(() => rowVocab(d.rule.sell[1].while[1]) !== undefined, 15000); flush();
      set("sell.1.while.1", "what", "above"); set("sell.1.while.1", "num", "0"); set("sell.1.while.1", "not", true);
      set("sell.1", "partOn", "share"); set("sell.1", "partPct", "50"); set("sell.1", "exec", "resting");
      set("sell.2.while.0", "chip", "candle"); set("sell.2.while.0", "part", "close"); set("sell.2.while.0", "what", "below"); set("sell.2.while.0", "obj", String(s10.id));
      click("addc", "sell.2"); set("sell.2.while.1", "chip", "position"); set("sell.2.while.1", "part", "sold");
      await until(() => rowVocab(d.rule.sell[2].while[1]) !== undefined, 15000); flush();
      set("sell.2.while.1", "what", "above"); set("sell.2.while.1", "num", "0"); set("sell.2", "exec", "next_open");
      await until(() => { const P_ = (_rulePanels[d.id] || {}).p; return P_ && !P_.error && P_.sell && P_.sell.length === 3; }, 15000);
      const P_ = (_rulePanels[d.id] || {}).p, restOffer = !!P_ && P_.sell[1].offered.resting === true && P_.sell[0].offered.resting === false;   // resting offered where a row reaches a level, not to a close against a level
      const S10 = indSpec(s10, 0, 10), A = indSpec(atr, 0, 10), add = k => ({ k, src: A, at: "entry" });
      const want = { buy: [{ exec: "next_open", when: { src: "close", what: "cross_up", obj: { src: S10 } } }],
        sell: [{ exec: "next_open", while: [{ src: "close", what: "below", obj: { src: "position:entry", add: add(-1.5) } }] },
               { exec: "resting", part: 0.5, while: [{ src: "high", what: "above", obj: { src: "position:entry", add: add(2.25) } }, { src: "position:sold", what: "above", obj: { num: 0 }, not: true }] },
               { exec: "next_open", while: [{ src: "close", what: "below", obj: { src: S10 } }, { src: "position:sold", what: "above", obj: { num: 0 } }] }] };
      const asWritten = canon(ruleServer(d, 0, 10)) === canon(want);
      const txt = ruleText(d), said = txt.includes("sells 50% of what is held") && txt.includes("the position's entry price + 2.25 \u00d7 " + ruleLabel(atr) + " · at entry") && txt.includes("not the position's share sold is above 0");
      const spec = indSpec(d, 0, 10), q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const [r, cj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, A].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json())]);
      const err = r.error || ((r.meta || {})[spec] || {}).error || null;
      if (err) { throw new Error(err); }
      const cs = cj.candles, ca = r.cols[A], R = ((r.rects || {})[spec] || []).filter(x => x.why !== "open"), parted = R.filter(x => x.parts);
      const atTarget = tr => { const pt0 = tr.parts[0], T = tr.p0 + 2.25 * ca[tr.a - 1], c = cs[pt0.b]; return pt0.share === 0.5 && ca[tr.a - 1] != null && Math.abs(pt0.p - (pt0.b > tr.a && c.o >= T ? c.o : T)) < 1e-6; };   // the ATR of the close that decided the buy (the candle before the fill)
      const whole = tr => Math.abs(tr.parts.reduce((t, x) => t + x.share, 0) - 1) < 1e-9 && Math.abs(tr.pct - 100 * tr.parts.reduce((t, x) => t + x.share * (x.p / tr.p0 - 1), 0)) < 1e-6;
      const parts = parted.length >= 3 && parted.every(atTarget) && parted.every(whole);
      const w0 = cs[Math.floor(cs.length / 3)].t, w1 = cs[cs.length - 10].tEnd;
      const bt = await fetch("/backtest?strategy=signal&W=21&t0=" + w0 + "&t1=" + w1 + "&res=1D&ticker=" + encodeURIComponent(ID.AAPL) + "&spec=" + encodeURIComponent(spec) + "&exec=open&side=").then(x => x.json());
      if (bt.error) { throw new Error("the Signal test: " + bt.error); }
      const day = ms => new Date(ms).toISOString().slice(0, 10), B = bt.bt, bEnd = B.ends[B.ends.length - 1];
      const rk = r => [day(cs[r.a].t), r.p0.toFixed(6), (r.parts || [{ b: r.b, p: r.p1, share: 1 }]).map(q2 => day(cs[q2.b].t) + "@" + q2.p.toFixed(6) + "x" + q2.share).join(","), r.pct.toFixed(9)].join("|");
      const lk = x => [day(x.inT), x.inPrice.toFixed(6), (x.parts || [{ outT: x.outT, price: x.outPrice, share: 1 }]).map(q2 => day(q2.outT) + "@" + q2.price.toFixed(6) + "x" + q2.share).join(","), x.pct.toFixed(9)].join("|");
      const legsIn = B.legs.filter(x => x.why !== "open" && !x.carried).map(lk), boxesIn = R.filter(x => x.a >= 0 && cs[x.a].t > B.starts[0] && cs[x.b].tEnd <= bEnd).map(rk);
      const seam = legsIn.length >= 3 && legsIn.join() === boxesIn.join() && B.legs.some(x => x.parts) && Math.abs(bt.ledger.resid) < 1e-9;
      ok = posOffered && restOffer && asWritten && said && parts && seam;
      note = "the position offered in sell lines only=" + posOffered + " | resting offered to the reaching row alone=" + restOffer + " | the rows as written=" + asWritten + " | the words say the share, + k x line, at entry, the guard=" + said
        + " | " + R.length + " trades, " + parted.length + " sold in parts - half at the entry + 2.25 x the deciding close's ATR, parts summing to the whole, the gain their weighted sum=" + parts
        + " | the Signal test's " + legsIn.length + " trades inside its window are the chart's " + boxesIn.length + ", part for part, its ledger reconciling=" + seam + (seam ? "" : " (Signal test " + legsIn.slice(0, 2).join(" ; ") + " · chart " + boxesIn.slice(0, 2).join(" ; ") + ")");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  // XLE's price over QQQ's as one chip (each side its own ticker); a rule reads breadth of the S&P 500 above its own SMA 50 against numbers,
  // built in its rows; the served ratio by hand, breadth's column in 0..1, the trades by hand
  await step("a ratio of two sources and a universe's line: XLE price over QQQ price, the S&P 500's breadth above its own SMA 50 - chips, a rule's words, the served columns and its trades by hand", async () => {
    const NAME = "a ratio of two sources and a universe's line: XLE price over QQQ price, the S&P 500's breadth above its own SMA 50 - chips, a rule's words, the served columns and its trades by hand";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.QQQ; _dockOpen.chart = true; 
      const rt = chipOf({ key: "ratio", id: _indSeq++, color: "#ffb454", a: "price", b: "price", aOn: ID.XLE, bOn: ID.QQQ, sres: "1D" });   // on its own candles, as the saved sleeves hold it
      activeInds.push(rt); flush();
      const RT = indSpec(rt, 0, 10), ownSpec = refSpec({ chip: rt.id }) === RT && !/~s\/1D~s\/1D$/.test(RT);   // a row that changes nothing reads the chip's own spec whole (the live sleeves' ratio rows had grown a second size, 2026-10-23)
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab(RT) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the row holds: " + [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(x => x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = !!v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");                                                      // a new line comes with one row
      const subj = [...el("buy.0.while.0", "sec").options].map(o => o.value), subjOk = subj[0] === "" && subj.includes("uni:sp500") && !subj.includes("line") && el("buy.0.while.0", "sec").options[0].textContent === "ticker";
      set("buy.0.while.0", "sec", "uni:sp500"); set("buy.0.while.0", "period", "50"); set("buy.0.while.0", "res", "1D"); await settle("buy.0.while.0"); set("buy.0.while.0", "what", "below"); set("buy.0.while.0", "num", "0.2"); set("buy.0", "exec", "next_open");
      set("sell.0.while.0", "sec", "uni:sp500"); set("sell.0.while.0", "period", "50"); set("sell.0.while.0", "res", "1D"); await settle("sell.0.while.0"); set("sell.0.while.0", "what", "above"); set("sell.0.while.0", "num", "0.5"); set("sell.0", "exec", "next_open");
      const BR = "breadth:50~usp500~s/1D";
      const want = { buy: [{ exec: "next_open", while: [{ src: BR, what: "below", obj: { num: 0.2 } }] }], sell: [{ exec: "next_open", while: [{ src: BR, what: "above", obj: { num: 0.5 } }] }] };
      const asWritten = canon(ruleServer(d, 0, 10)) === canon(want);
      const txt = ruleText(d), said = txt.includes("S&P 500's breadth above own SMA 50 · 1 day is below 0.2") && txt.includes("is above 0.5");
      const R0 = recipeOf(d), kept = subjOk && R0.rule.buy[0].while[0].uni === "sp500" && R0.rule.buy[0].while[0].period === 50 && R0.rule.buy[0].while[0].res === d.rule.buy[0].while[0].res && !(R0.indicators || []).some(x => x.def && x.def.key === "breadth");   // the recipe keeps the subject and its metric in the row, no chip beside it
      const spec = indSpec(d, 0, 10), q = "ticker=" + encodeURIComponent(ID.QQQ) + "&res=1D&eth=0";
      const [r, cj, xj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, RT, BR].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.XLE) + "&res=1D&eth=0").then(x => x.json())]);
      const err = r.error || ((r.meta || {})[spec] || {}).error || ((r.meta || {})[RT] || {}).error || ((r.meta || {})[BR] || {}).error || null;
      if (err) { throw new Error(err); }
      const cs = cj.candles, xs = xj.candles, settled = cs.findLastIndex(x => !x.forming);
      const xByT = new Map(xs.map(x => [x.t, x.c])), ratioCol = r.cols[RT], brCol = r.cols[BR];
      let ratioOk = 0, ratioN = 0;                                          // the ratio by hand: XLE's close over QQQ's at each candle both have
      for (let k = 0; k <= settled; k++) { const xc = xByT.get(cs[k].t); if (xc == null || ratioCol[k] == null) { continue; } ratioN++; if (Math.abs(ratioCol[k] - xc / cs[k].c) < 1e-9) { ratioOk++; } }
      const brVals = brCol.filter(v => v != null), brRange = brVals.length > 1000 && brVals.every(v => v >= 0 && v <= 1);
      const hand = []; let held = false, a = null;                           // the trades by hand from the served breadth column: in at the next open after a close with breadth below 0.2, out after one above 0.5
      for (let k = 0; k < settled; k++) { const v = brCol[k]; if (v == null) { continue; } if (!held && v < 0.2) { held = true; a = k + 1; } else if (held && v > 0.5) { held = false; hand.push([a, k + 1]); } }
      const got = (r.rects[spec] || []).filter(x => x.why !== "open" && x.a >= 0).map(x => [x.a, x.b]);
      const sameTrades = JSON.stringify(got) === JSON.stringify(hand) && hand.length >= 3;
      const noChipOffered = ![...$("indType").options].some(o => o.value === "breadth" || o.value === "rank");
      ok = asWritten && ownSpec && said && kept && ratioN > 1000 && ratioOk === ratioN && brRange && sameTrades && noChipOffered;
      note = "as written " + asWritten + " · the ratio chip's own spec kept whole " + ownSpec + " · said " + said + " · the subject first, the recipe keeps it " + kept + " · ratio by hand " + ratioOk + "/" + ratioN + " · breadth in 0..1 over " + brVals.length + " candles " + brRange + " · trades " + JSON.stringify(got.slice(0, 4)) + " by hand " + JSON.stringify(hand.slice(0, 4)) + " same " + sameTrades + " · no breadth / rank chip offered " + noChipOffered;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; }
    log(ok, NAME, note);
  });
  // does): colour by the close's distance above its own SMA 50 - the box, the period box after it, the window's count gone and its size
  // kept, the served values signed (centre 0 offered), AAPL's map value its chart's close~%~sma:50 at the last settled candle
  await step("distance to SMA on the treemap: a preset with its period after the box, the window's count gone and its size kept, the served values signed, AAPL's value its chart's", async () => {
    const NAME = "distance to SMA on the treemap: a preset with its period after the box, the window's count gone and its size kept, the served values signed, AAPL's value its chart's";
    const colWas = $("colorMetric").value, nWas = $("colorParamN").value, grpWas = $("mapGroup").value;
    let ok = false, note = "", curWas;
    try {
      _dockOpen.map = true; $("mapGroup").value = "none"; $("mapGroup").dispatchEvent(new Event("change")); flush();
      const cj0 = await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json());
      const settled0 = cj0.candles.findLastIndex(x => !x.forming); curWas = _cur.map;
      paneSet("map", cj0.candles[settled0].tEnd);                                                                                         // the cursor parked at the last settled candle's end
      const opts = [...$("colorMetric").options].map(o => o.value), noCustom = !opts.includes("custom") && opts.includes("smadist");
      $("colorMetric").value = "smadist"; $("colorMetric").dispatchEvent(new Event("change")); flush();
      $("colorParamN").value = "50"; $("colorParamN").dispatchEvent(new Event("change")); flush();
      const boxAfter = $("colorParam").style.display !== "none" && $("colorParam").compareDocumentPosition($("colorMetric")) & Node.DOCUMENT_POSITION_PRECEDING;   // the period box follows the measure box
      const winOk = $("colorOffset").style.display === "none" && $("colRes").style.display !== "none";                                     // the count gone (its count is the period), the size kept
      const spec = METRICS.smadist.spec(50), keyOf = () => Object.keys(_deriveCache).find(k => k.startsWith(spec + "|"));   // the name the menu asks by: a saved line is named, never copied
      await until(() => keyOf(), 120000); paint();
      const C = _deriveCache[keyOf()], cv = Object.values(C).filter(v => typeof v === "number");
      const served = cv.length > 400 && cv.some(v => v < 0) && cv.some(v => v > 0), signedOk = METRICS.smadist.signed && !$("colorZero").disabled && fmt(spec, -0.4) === "-40.0%" && measureWords(spec) === "distance to SMA 50" && /%$/.test($("legLo").textContent.trim()) && /%$/.test($("legHi").textContent.trim());   // in percent as on a pane - the legend the map really draws, asked as the map asks, by the spec - and its words where a line would show its spec
      const q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const r = await fetch("/indicators?" + q + "&ind=" + encodeURIComponent(spec)).then(x => x.json());
      const chartV = (r.cols[spec] || [])[settled0], same = chartV != null && C[ID.AAPL] != null && Math.abs(chartV - C[ID.AAPL]) < 1e-9;
      const tiles = [...document.querySelectorAll("#map rect")].length;
      ok = noCustom && !!boxAfter && winOk && served && signedOk && same && tiles > 100;
      note = "no custom, Distance to SMA offered " + noCustom + " · the period box after the measure box " + !!boxAfter + " · count gone, size kept " + winOk + " · served " + cv.length + " distances (" + cv.filter(v => v > 0).length + " above) " + served
        + " · signed, centre 0 offered " + signedOk + " · AAPL on the map " + (C[ID.AAPL] == null ? null : C[ID.AAPL].toFixed(5)) + " vs its chart " + (chartV == null ? null : chartV.toFixed(5)) + " same " + same + " · tiles " + tiles;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { $("colorMetric").value = colWas; $("colorMetric").dispatchEvent(new Event("change")); flush(); $("colorParamN").value = nWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("change")); flush(); _cur.map = curWas; flush(); }
    log(ok, NAME, note);
  });
  await step("net flow on the chart: 'net flow' in the add menu by the table's word and a sum of money flow built by hand are one chip 'net flow 21' in a pane of its own, the map's box says the same word, AAPL's value the treemap's net flow at the cursor", async () => {
    const NAME = "net flow on the chart: 'net flow' in the add menu by the table's word and a sum of money flow built by hand are one chip 'net flow 21' in a pane of its own, the map's box says the same word, AAPL's value the treemap's net flow at the cursor";
    const colWas = $("colorMetric").value, offWas = $("colorOffset").value, grpWas = $("mapGroup").value, typeWas = $("indType").value, tkWas = selectedTicker, n0 = activeInds.length;
    let ok = false, note = "", curWas, d = null, d2 = null;
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; _dockOpen.map = true; flush();
      $("indType").value = "sum"; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const offered = [...$("indOn").options].some(o => o.value === "line:flow");                                                       // the money flow among the lines a sum can read
      $("indPeriod").value = "21"; $("indOn").value = "line:flow"; $("indOn").dispatchEvent(new Event("change", { bubbles: true }));
      $("indAdd").click(); await until(() => activeInds.length > n0, 5000); flush();
      d = activeInds[activeInds.length - 1];
      const spec = d ? indSpec(d, 0, 10) : null, own = !!d && homeOf(d) === d.id && indRequests(0, 10, selectedTicker).some(r => r.d === d && r.kind === "pane");
      const words = d ? indLabel(d) : "";
      const grp = $("indType").querySelector('optgroup[label="indicators"]'), texts = [...grp.children].map(o => o.textContent);                       // ONE WORD FOR ONE FACT (2026-11-03): the menu offers the measure by the table's word, in one alphabetical list
      const menuOk = texts.includes("net flow") && texts.includes("return") && texts.includes("distance to SMA") && !texts.includes("return over n candles") && texts.every((x, i) => i === 0 || texts[i - 1].localeCompare(x) <= 0);
      $("indType").value = "netflow"; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const n1 = activeInds.length; $("indPeriod").value = "21"; $("indAdd").click(); await until(() => activeInds.length > n1, 5000); flush();
      d2 = activeInds[activeInds.length - 1]; const spec2 = d2 ? indSpec(d2, 0, 10) : null, words2 = d2 ? indLabel(d2) : "", own2 = !!d2 && homeOf(d2) === d2.id;   // the menu's net flow: the same spec, the same words, its own pane
      const mapWord = [...$("colorMetric").options].find(o => o.value === "netflow").textContent;
      const axisRe = /^-?\$[\d,]+(\.\d+)?M$/, axisTicks = () => [...$("stockBody").querySelectorAll('svg[data-wkey="ind' + d.id + '"] text.ytick')].map(x => x.textContent);   // A PANE'S AXIS SAYS WHAT ITS LINE MEASURES: millions of dollars, its unit on every tick
      const axisOk = await until(() => { paint(); const t = axisTicks(); return t.length > 0 && t.every(x => axisRe.test(x)); }, 60000);
      const cj0 = await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json());
      const settled0 = cj0.candles.findLastIndex(x => !x.forming); curWas = _cur.map;
      $("mapGroup").value = "none"; $("mapGroup").dispatchEvent(new Event("change")); flush();
      paneSet("map", cj0.candles[settled0].tEnd);                                                                                         // the cursor parked at the last settled candle's end
      $("colorMetric").value = "netflow"; $("colorMetric").dispatchEvent(new Event("change")); flush();
      $("colorOffset").value = "-21"; $("colorOffset").dispatchEvent(new Event("change")); flush();
      const keyOf = () => Object.keys(_deriveCache).find(k => k.startsWith("netflow|") && k.includes("|-21|"));
      await until(() => keyOf(), 120000); paint();
      const C = _deriveCache[keyOf()], cv = Object.values(C).filter(v => typeof v === "number");
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent("sum:21(flow)")).then(x => x.json());
      const chartV = (r.cols["sum:21(flow)"] || [])[settled0], mapV = C[ID.AAPL];
      const same = chartV != null && mapV != null && Math.abs(chartV - mapV) <= 1e-9 * Math.max(1, Math.abs(chartV));
      const signedOk = cv.some(v => v < 0) && cv.some(v => v > 0);
      ok = offered && spec === "sum:21(flow)" && own && words === "net flow 21" && menuOk && spec2 === "$netflow:21" && words2 === "net flow 21" && own2 && mapWord === "net flow" && axisOk && cv.length > 400 && signedOk && same;
      note = "money flow offered " + offered + " · the hand-built chip's spec " + spec + " · its own pane " + own + " · its words '" + words + "' · the menu alphabetical with net flow, return, distance to SMA " + menuOk + " · the menu's net flow: spec " + spec2 + " words '" + words2 + "' own pane " + own2 + " · the map's box says '" + mapWord + "' · the axis " + axisOk + " (" + axisTicks().slice(0, 2).join(", ") + ") · the map served " + cv.length + " net flows (" + cv.filter(v => v > 0).length + " in) signed " + signedOk
        + " · AAPL on the map " + (mapV == null ? null : mapV.toFixed(3)) + " $M vs its chart " + (chartV == null ? null : chartV.toFixed(3)) + " same " + same;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      for (const x of [d, d2]) { if (x) { const i = activeInds.indexOf(x); if (i >= 0) { activeInds.splice(i, 1); } } }
      $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change", { bubbles: true }));
      $("colorMetric").value = colWas; $("colorMetric").dispatchEvent(new Event("change")); $("colorOffset").value = offWas; $("colorOffset").dispatchEvent(new Event("change"));
      $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("change")); if (curWas !== undefined) { _cur.map = curWas; } selectedTicker = tkWas; flush();
    }
    log(ok, NAME, note);
  });
  await step("a typed number stands or is refused: net flow over 1 candle is 'net flow 1' ($netflow:1), SMA 1 is the close itself; choppiness's box says its least of 2 and 1 there adds nothing and says so; a blank box adds nothing; 2 stands", async () => {
    const NAME = "a typed number stands or is refused: net flow over 1 candle is 'net flow 1' ($netflow:1), SMA 1 is the close itself; choppiness's box says its least of 2 and 1 there adds nothing and says so; a blank box adds nothing; 2 stands";
    const typeWas = $("indType").value, tkWas = selectedTicker, added = [];
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      const pick = type => { $("indType").value = type; $("indType").dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const add = (type, v) => { pick(type); $("indPeriod").value = v; const n1 = activeInds.length; $("indAdd").click(); flush(); const d = activeInds.length > n1 ? activeInds[activeInds.length - 1] : null; if (d) { added.push(d); } return d; };
      const nf = add("netflow", "1"), nfOk = !!nf && indSpec(nf, 0, 10) === "$netflow:1" && indLabel(nf) === "net flow 1";
      const sm = add("sma", "1"), smOk = !!sm && indSpec(sm, 0, 10) === "sma:1" && sm.period === 1;
      pick("chop"); const least = $("indPeriod").min, usual = $("indPeriod").value;
      const low = add("chop", "1"), said = $("indDecides").style.display !== "none" ? $("indDecides").textContent : "", refused = low === null && /at least 2/.test(said);
      const blank = add("sma", ""), blankRefused = blank === null && $("indDecides").style.display !== "none" && /at least 1/.test($("indDecides").textContent);
      const two = add("chop", "2"), twoOk = !!two && indSpec(two, 0, 10) === "chop:2" && $("indDecides").style.display === "none";
      const r = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent("sum:1(flow),sma:1")).then(x => x.json());
      const served = (r.cols && Array.isArray(r.cols["sum:1(flow)"]) && r.cols["sum:1(flow)"].some(v => v != null)) && (r.cols && Array.isArray(r.cols["sma:1"]) && r.cols["sma:1"].some(v => v != null));
      ok = nfOk && smOk && least === "2" && usual === "14" && refused && blankRefused && twoOk && served;
      note = "net flow 1 " + nfOk + " (" + (nf ? indLabel(nf) + " " + indSpec(nf, 0, 10) : null) + ") · SMA 1 " + smOk + " · choppiness opens " + usual + ", least " + least + " · 1 refused " + refused + " ('" + said + "') · blank refused " + blankRefused + " · 2 stands, the refusal gone " + twoOk + " · served " + served;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      for (const x of added) { const i = activeInds.indexOf(x); if (i >= 0) { activeInds.splice(i, 1); } }
      $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change", { bubbles: true })); selectedTicker = tkWas; flush();
    }
    log(ok, NAME, note);
  });
  await step("a rank in a universe by a line: AAPL's place in the S&P 500 by dollar volume - the chip through the controls, the served column a rank, a rule's words and its trades by hand", async () => {
    const NAME = "a rank in a universe by a line: AAPL's place in the S&P 500 by dollar volume - the chip through the controls, the served column a rank, a rule's words and its trades by hand";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 50, of: "dollars" });   // the ticker's metric: a chip on the chart, SMA 50 of its dollar volume
      activeInds.push(s50); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the row holds: " + [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(x => x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = !!v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const readAs = async (p2, what, n) => { set(p2, "chip", String(s50.id)); set(p2, "res", "1D"); set(p2, "rank", "sp500"); await settle(p2); set(p2, "what", what); set(p2, "num", n); };
      await readAs("buy.0.while.0", "top", "5"); set("buy.0", "exec", "next_open");
      await readAs("sell.0.while.0", "nottop", "5"); set("sell.0", "exec", "next_open");
      const RK = "rank~usp500(sma:50(dollars))~s/1D";                                        // the chip's metric read as its rank: the spec the engine reads
      const want = { buy: [{ exec: "next_open", while: [{ src: RK, what: "top", obj: { num: 5 } }] }], sell: [{ exec: "next_open", while: [{ src: RK, what: "nottop", obj: { num: 5 } }] }] };
      const asWritten = canon(ruleServer(d, 0, 10)) === canon(want);
      const txt = ruleText(d), said = txt.includes("SMA 50 of dollar volume · rank in S&P 500 · 1 day is within the top 5") && txt.includes("is outside the top 5");
      const R1 = recipeOf(d), restored = R1.rule.buy[0].while[0].rank === "sp500" && R1.rule.buy[0].while[0].chipSpec === "sma:50(dollars)";   // the recipe keeps the read-as and the chip it reads
      const spec = indSpec(d, 0, 10), q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const [r, cj, rn, rs] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, RK].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json()),
        fetch("/indicators?ticker=" + encodeURIComponent(ID.NVDA) + "&res=1D&eth=0&ind=" + encodeURIComponent(RK)).then(x => x.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.SBUX) + "&res=1D&eth=0&ind=" + encodeURIComponent(RK)).then(x => x.json())]);
      const err = r.error || ((r.meta || {})[spec] || {}).error || ((r.meta || {})[RK] || {}).error || rn.error || rs.error || null;
      if (err) { throw new Error(err); }
      const cs = cj.candles, settled = cs.findLastIndex(x => !x.forming), col = r.cols[RK];
      const vals = col.slice(0, settled + 1).filter(v => v != null);
      const whole = vals.length > 1000 && vals.every(v => v >= 1 && v === Math.round(v));
      const last = a => { const v = a.slice(0, settled + 1).filter(x => x != null); return v[v.length - 1]; };
      const aapl = last(col), nvda = last(rn.cols[RK]), sbux = last(rs.cols[RK]);
      const places = aapl <= 10 && nvda <= 10 && sbux > 50;                                   // the largest names near the top, a small one far down
      const hand = []; let held = false, a = null;                                            // in at the next open after a close within the top 5, out after one outside
      for (let k = 0; k < settled; k++) { const v = col[k]; if (v == null) { continue; } if (!held && v <= 5) { held = true; a = k + 1; } else if (held && v > 5) { held = false; hand.push([a, k + 1]); } }
      const got = (r.rects[spec] || []).filter(x => x.why !== "open" && x.a >= 0).map(x => [x.a, x.b]);
      const sameTrades = JSON.stringify(got) === JSON.stringify(hand);
      ok = asWritten && said && restored && whole && places && sameTrades;
      note = "as written " + asWritten + " (" + RK + ") · said " + said + " · recipe keeps read-as " + restored + " · whole numbers from 1 over " + vals.length + " candles " + whole
        + " · places at the last close: AAPL " + aapl + ", NVDA " + nvda + ", SBUX " + sbux + " " + places + " · trades " + JSON.stringify(got.slice(0, 3)) + " by hand " + JSON.stringify(hand.slice(0, 3)) + " (" + got.length + " / " + hand.length + ") same " + sameTrades;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; }
    log(ok, NAME, note);
  });
  // subject may be the ticker's cluster / basket / sector, the treemap's own controls mounted after it; READ AS gains 'its rank inside its
  // sector'; the served place equals the place by hand among the sector's members at the last settled candle (the one evaluator's
  // column at the cursor, the world's sectors); the trades by hand from the served column; the recipe keeps the grouping and read-as
  await step("the ticker's group: 'ticker's cluster / basket / sector' as the subject with the treemap's controls after it, its line / an indicator over it / its breadth as the metric; 'its rank inside its sector' read-as, the served place by hand among the sector's members, trades by hand, the recipe keeps it", async () => {
    const NAME = "the ticker's group: 'ticker's cluster / basket / sector' as the subject with the treemap's controls after it, its line / an indicator over it / its breadth as the metric; 'its rank inside its sector' read-as, the served place by hand among the sector's members, trades by hand, the recipe keeps it";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      await until(() => Object.keys(_language || {}).length > 0, 15000);                                                      // the language's templates (served by /machines)
      const r21 = chipOf({ key: "ret", id: _indSeq++, color: "#4cc9f0", period: 21 });
      activeInds.push(r21); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const fields = p2 => [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(e => e.dataset.f).filter(Boolean);
      const settle = async p2 => { await until(() => { const I_ = rowInfo(ruleEdAt(d, p2)[0][ruleEdAt(d, p2)[1]]); return !I_.why || !/asking/.test(I_.why); }, 20000); };
      while (d.rule.buy.length) { click("dell", "buy.0"); } while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const P = "buy.0.while.0";
      const subj = [...el(P, "sec").options].map(o => o.value), subjOk = ["grp:cluster", "grp:basket", "grp:sector"].every(v => subj.includes(v)) && subj.indexOf("grp:cluster") > subj.indexOf("uni:sp500");
      // THE CLUSTER SUBJECT: the universe box, then the clustering window as a count and a size, then the metric list
      set(P, "sec", "grp:cluster");
      await until(() => ![...el(P, "chip").options].some(o => /asking the server/.test(o.textContent)), 20000);   // a row is greyed while the server's word for it is on its way: the menu is read once it has said, whatever an earlier step already asked
      const fC = fields(P), afterC = fC.slice(fC.indexOf("sec") + 1, fC.indexOf("chip")).join(), chipOpts = [...el(P, "chip").options].map(o => o.value + (o.disabled ? "!" : ""));
      const mountedC = afterC === "grp.set,grp.window,grp.res" && chipOpts.includes("gline") && chipOpts.includes("breadth") && chipOpts.includes("machine:sma") && chipOpts.includes("machine:atr!") && !chipOpts.includes(String(r21.id));   // an SMA may run over the cluster's line; the ATR (whole candles) is greyed; a line of the charted name is not the cluster's
      set(P, "grp.window", "63"); set(P, "chip", "machine:sma"); const g50 = lineById(ruleEdAt(d, P)[0][ruleEdAt(d, P)[1]].chip); await until(() => !!indSpec(g50, 0, 10), 20000); set(P, "chip", "gline");
      const rc = ruleEdAt(d, P)[0][ruleEdAt(d, P)[1]], specC = refSpec(rc), wordsC = refWords(rc), recC = grpRecipe(rc.grp);
      const clusterOk = mountedC && specC === "group" + grpTag(rc.grp) && recC && recC.window === 63 && recC.res === $("cmWinRes").value && recC.set === $("mapUniverse").value && /^its cluster \(S&P 500 .* 63 .* 1 day\)'s line/.test(wordsC);
      // the object of a group row: a one-series indicator over the SAME cluster's line (the ATR, whole candles, and the candle's parts are not offered)
      await settle(P); set(P, "what", "above"); await settle(P);   // the line's words from the server first: the object list follows the word
      await until(() => { flush(); return [...el(P, "obj").options].some(o => o.value === String(g50.id)); }, 20000);
      const objO = [...el(P, "obj").options].map(o => o.value), objOffered = objO.includes(String(g50.id)) && !objO.includes(String(r21.id)) && !objO.includes("candle") && !objO.includes("num");   // its bare line is its own base: no number against it
      set(P, "obj", String(g50.id));
      const rc2 = ruleEdAt(d, P)[0][ruleEdAt(d, P)[1]], objOk = objOffered && !!rc2.obj && refSpec(rc2.obj) === "gvalue" + grpTag(rc2.grp) + "(sma:" + g50.period + ")" && new RegExp("its cluster .*'s SMA " + g50.period).test(refWords(rc2.obj)) && !!recipeOf(d).rule.buy[0].while[0].obj.grp;
      set(P, "chip", String(g50.id)); await settle(P); set(P, "what", "above"); await settle(P);   // a machine over the line: a number and the line itself both say something against it
      await until(() => { flush(); return [...el(P, "obj").options].some(o => o.value === "gline"); }, 20000);
      const objM = [...el(P, "obj").options].map(o => o.value), machineOk = objM.includes("num") && objM.includes("gline");
      // THE BASKET SUBJECT: the universe, the measure (the language's), its number, its size, the box count
      set(P, "sec", "grp:basket");
      const fB = fields(P), afterB = fB.slice(fB.indexOf("sec") + 1, fB.indexOf("chip")).join();
      set(P, "grp.measure", "return"); set(P, "grp.n", "21"); set(P, "grp.per", "10"); set(P, "chip", "breadth");
      const rb = ruleEdAt(d, P)[0][ruleEdAt(d, P)[1]], recB = grpRecipe(rb.grp);
      const basketOk = afterB === "grp.set,grp.measure,grp.n,grp.res,grp.per" && recB && recB.line === "ret:21" && recB.per === 10 && refSpec(rb) === "breadth:50" + grpTag(rb.grp) && /^its basket \(S&P 500 .* return 21 .* 10 a box\)'s breadth above own SMA 50/.test(refWords(rb));
      // THE TICKER READ AS ITS RANK INSIDE ITS SECTOR by a return (a rank reads what has no scale, 2026-11-04): the group's controls after the read-as; the served place by hand
      set(P, "sec", ""); set(P, "chip", String(r21.id)); set(P, "res", "1D"); set(P, "rank", "gin:sector"); await settle(P);
      const fG = fields(P), gAfter = fG.indexOf("grp.set") === fG.indexOf("rank") + 1;
      set(P, "what", "top"); set(P, "num", "30");
      set("sell.0.while.0", "chip", String(r21.id)); set("sell.0.while.0", "res", "1D"); set("sell.0.while.0", "rank", "gin:sector"); await settle("sell.0.while.0");
      set("sell.0.while.0", "what", "nottop"); set("sell.0.while.0", "num", "30");
      execUI(set, d, "next_open", "next_open");
      const row = d.rule.buy[0].while[0], rowSpec = refSpec(row), spec = indSpec(d, 0, 10), srv = ruleServer(d, 0, 10);
      const said = /return 21 · rank inside its sector \(S&P 500\) · 1 day is within the top 30/.test(ruleText(d)) && ruleText(d).includes("is outside the top 30");
      const q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const [r, cj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, rowSpec].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json())]);
      if (r.error) { throw new Error(r.error); }
      const settled = cj.candles.findLastIndex(x => !x.forming), bEnd = cj.candles[settled].tEnd, col = r.cols[rowSpec] || [], served = col[settled];
      const dv = await fetch("/derive?name=" + encodeURIComponent("ret:21") + "&set=sp500&b=" + bEnd + "&win=-21&res=1D").then(x => x.json());
      const vals = dv.values || {}, secOf = t => (INSTR[t] && INSTR[t].sector) || null, mySec = secOf(ID.AAPL);
      const peers = Object.entries(vals).filter(([t, v]) => typeof v === "number" && secOf(t) === mySec), hand = peers.length ? 1 + peers.filter(([t, v]) => v > vals[ID.AAPL]).length : null;
      const placeOk = served != null && hand != null && served === hand && peers.length > 20;
      const want = []; let held = false, a = null;
      for (let k = 0; k < settled; k++) { const v = col[k]; if (v == null) { continue; } if (!held && v <= 30) { held = true; a = k + 1; } else if (held && v > 30) { held = false; want.push([a, k + 1]); } }
      const got = (r.rects[spec] || []).filter(x => x.why !== "open" && x.a >= 0).map(x => [x.a, x.b]), tradesOk = JSON.stringify(got) === JSON.stringify(want) && want.length >= 1;
      const R = recipeOf(d); _savedStrats["_probe"] = R; const d2 = addSaved("_probe"); delete _savedStrats["_probe"];
      const back = d2.rule.buy[0].while[0], kept = refSpec(back) === rowSpec && back.rank === "gin" && !!back.grp && back.grp.g === "sector" && !!R.rule.buy[0].while[0].grp;
      activeInds.splice(activeInds.indexOf(d2), 1);
      ok = subjOk && clusterOk && objOk && machineOk && basketOk && gAfter && !!srv && said && placeOk && tradesOk && kept;
      note = "the three group subjects offered after the universes " + subjOk + " · cluster: universe, window count, size after the subject; its line / SMA over it / breadth offered, ATR greyed " + mountedC + ", spec + words " + clusterOk + " (" + wordsC + ")" + " · its line above SMA 50 over the same cluster's line as the object, no number " + objOk + " · a machine over it takes a number and the line " + machineOk
        + " · basket: universe, measure, number, size, box count; ret:21 cut every 10 " + basketOk + " · read as its rank inside its sector: the group's controls after the read-as " + gAfter + " · as written " + !!srv + " · said " + said
        + " · AAPL's place among " + peers.length + " " + mySec + " names by a return of 21: served " + served + " by hand " + hand + " " + placeOk + " · trades " + JSON.stringify(got.slice(0, 3)) + " by hand " + JSON.stringify(want.slice(0, 3)) + " (" + got.length + ") same " + tradesOk + " · the recipe keeps the grouping " + kept;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0, activeInds.length - n0); _ruleEdId = edWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });
  // monthly, no borrowing - saved, run through the Strategy pane; the mix's equity by hand from the two sleeves' own paths (the research's rule:
  // each sleeve handed its allocation x the base at the first candle of each month, the equity = base + sum of (money - allocation x base));
  // every trade and event names its sleeve; the ledger reconciles; a line per sleeve served; the mix deleted at the end
  await step("every line on the chart carries its own word at its right end: n lines, n words and the price's, each its indicator's word in its colour, at the line's last value unless it would touch another, then stacked in the order of their ends, none hiding another; a pane's line too; a chart with no line says nothing", async () => {
    const NAME = "every line on the chart carries its own word at its right end: n lines, n words and the price's, each its indicator's word in its colour, at the line's last value unless it would touch another, then stacked in the order of their ends, none hiding another; a pane's line too; a chart with no line says nothing";
    const back = await stage({ chart: ID.AAPL });
    const wasChips = activeInds.splice(0, activeInds.length);
    let ok = false, note = "";
    try {
      flush(); await until(() => { paint(); return !!document.querySelector("#priceChart"); }, 15000);
      const none = document.querySelectorAll("#priceChart text.lineEnd").length === 0;
      const chips = [];
      for (const [key, period] of [["sma", 20], ["sma", 21], ["ema", 20], ["sma", 200]]) { const c = chipOf({ key, period, id: _indSeq++, color: pickIndColor() }); activeInds.push(c); chips.push(c); }   // pushed one by one: a colour is picked from what the chart holds
      const rsi = chipOf({ key: "rsi", period: 14, id: _indSeq++, color: pickIndColor() });
      activeInds.push(rsi); flush();
      const words = () => [...document.querySelectorAll("#priceChart text.lineEnd")];
      const landed = await until(() => { paint(); return words().length === chips.length + 1; }, 30000);
      const T = words(), wantWords = chips.map(indLabel).concat([tickerOf(ID.AAPL)]).sort(), said = T.map(e => e.textContent).sort();
      const sameWords = JSON.stringify(said) === JSON.stringify(wantWords);
      const paths = [...document.querySelectorAll("#priceChart path")].map(e => ({ color: e.getAttribute("stroke"), d: e.getAttribute("d") || "" }));
      const lastY = c => { const hit = paths.filter(q => q.color === c.color && q.d.length > 10).pop(); if (!hit) { return null; } const m = hit.d.match(/[ML]([\d.]+),([\d.]+)$/); return m ? +m[2] : null; };
      const colours = chips.every(c => { const e = T.find(x => x.textContent === indLabel(c)); return !!e && e.getAttribute("fill") === c.color; });
      const atEnds = chips.every(c => { const e = T.find(x => x.textContent === indLabel(c)), y0 = lastY(c); return !!e && y0 != null && Math.abs(+e.getAttribute("data-y0") - y0) < 0.2; });
      const ys = T.map(e => ({ y: +e.getAttribute("y"), y0: +e.getAttribute("data-y0") })).sort((p, q) => p.y0 - q.y0);
      const apart = ys.every((e, i) => i === 0 || e.y - ys[i - 1].y >= LINE_END_GAP - 1e-6), inOrder = ys.every((e, i) => i === 0 || e.y >= ys[i - 1].y);
      const lonely = ys.filter((e, i) => (i === 0 || e.y0 - ys[i - 1].y0 >= 3 * LINE_END_GAP * ys.length) && (i === ys.length - 1 || ys[i + 1].y0 - e.y0 >= 3 * LINE_END_GAP * ys.length)).every(e => Math.abs(e.y - e.y0) < 1e-6);
      const paneWord = await until(() => { paint(); return [...document.querySelectorAll("svg text.lineEnd")].some(e => e.textContent === indLabel(rsi)); }, 30000);
      // ONE RULE AT ANY COUNT, on the plot itself with lines of known ends: nine lines crowded together, every word drawn and none touching; more lines than room, those that fit drawn and the cursor naming any of them
      const host = document.createElementNS("http://www.w3.org/2000/svg", "svg"); host.style.width = "600px"; host.style.height = "200px"; document.body.appendChild(host); host._box = { w: 600, h: 200 };
      const lineSet = (n, spread) => Array.from({ length: n }, (_, i) => ({ name: "line " + i, color: tone("ink-2"), w: 1, arr: Array.from({ length: 20 }, (_2, k) => 100 + (i - n / 2) * spread + k * 0.01) }));
      const nine = lineSet(9, 0.02); plotPane(host, 0, 19, { lines: nine });
      const nineT = [...host.querySelectorAll("text.lineEnd")], nineY = nineT.map(e => +e.getAttribute("y")).sort((p, q) => p - q);
      const nineOk = nineT.length === 9 && nineY.every((v, i) => i === 0 || v - nineY[i - 1] >= LINE_END_GAP - 1e-6) && new Set(nineT.map(e => e.textContent)).size === 9;
      const many = lineSet(300, 1); plotPane(host, 0, 19, { lines: many });
      const manyT = [...host.querySelectorAll("text.lineEnd")], manyY = manyT.map(e => +e.getAttribute("y")).sort((p, q) => p - q), room = Math.floor((200 - 28) / LINE_END_GAP) + 1;
      const manyOk = manyT.length === room && manyY.every((v, i) => i === 0 || v - manyY[i - 1] >= LINE_END_GAP - 1e-6) && manyY[0] >= 14 - 1e-6 && manyY[manyY.length - 1] <= 186 + 1e-6;
      const yOf = v => 186 - (v - many[0].arr[0]) / (many[299].arr[19] - many[0].arr[0]) * 172;
      const undrawn = many.find(L => !manyT.some(e => e.textContent === L.name));
      const rect = host.getBoundingClientRect();
      host.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: rect.left + 300, clientY: rect.top + yOf(undrawn.arr[10]) }));
      const hoverWord = (host.querySelector("text.lineNear") || {}).textContent, hoverOk = !!hoverWord && many.some(L => L.name === hoverWord) && Math.abs(+hoverWord.split(" ")[1] - +undrawn.name.split(" ")[1]) <= 1;
      host.remove();
      ok = none && landed && sameWords && colours && atEnds && apart && inOrder && lonely && paneWord && nineOk && manyOk && hoverOk;
      note = "nine crowded lines, nine words apart " + nineOk + " · 300 lines, the " + room + " that fit drawn, inside the pane " + manyOk + " (" + manyT.length + ") · the cursor names a line whose word is not drawn " + hoverOk + " (" + hoverWord + " for " + undrawn.name + ") · no line, no word " + none + " · " + T.length + " words for " + chips.length + " lines and the price " + landed + ", each its indicator's " + sameWords + " (" + said.join(" | ") + ") · in its colour " + colours + " · each from its line's last point " + atEnds + (atEnds ? "" : " " + JSON.stringify(chips.map(c => { const e = T.find(x => x.textContent === indLabel(c)); return [indLabel(c), e && +e.getAttribute("data-y0"), lastY(c), (paths.filter(q => q.color === c.color && q.d.length > 10).pop() || { d: "" }).d.slice(-30)]; }))) + " · none touching " + apart + ", in the order of their ends " + inOrder + " · a word with room stands at its end " + lonely + " · a pane's line says its word " + paneWord;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(0, activeInds.length, ...wasChips); flush(); back(); }
    log(ok, NAME, note);
  });

  await step("every pair of a set: chosen in the mix's editor, its defaults stated and changeable; each pair one account, its money moving between its two names at the next open by the line against its SMA; the whole by hand from the names' own candles; each trade names its pair; the years x months read; the charted name draws its trades; the add row loads it", async () => {
    const NAME = "every pair of a set: chosen in the mix's editor, its defaults stated and changeable; each pair one account, its money moving between its two names at the next open by the line against its SMA; the whole by hand from the names' own candles; each trade names its pair; the years x months read; the charted name draws its trades; the add row loads it";
    const back = await stage({ chart: ID.AAPL, panels: ["strategy"] });
    try {
      _dockFocusPanel = "strategy"; setView(days(0, dates.length - 1, "1D"), true); paint();
      const pickWas = $("strategy").value, panelWas = panelOpen, MIX = "suite · every pair", MIX2 = "suite · a list read back", tkWas = selectedTicker;
      let ok = false, note = "";
      try {
        const h = await holders(["XLE", "QQQ", "XLK"]), ids = ["XLE", "QQQ", "XLK"].map(t => h[t]);
        await until(() => !!_subjects, 10000);
        $("strategy").value = "mix:"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        await until(() => $("mixEd").style.display !== "none" && !!$("mixEd").querySelector('[data-mf="name"]'), 5000);
        const ed = $("mixEd");
        const set = (sel, v) => { const e = ed.querySelector(sel); if (!e) { throw new Error("no control " + sel); } e.value = v; e.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
        const val = sel => (ed.querySelector(sel) || {}).value;
        set('[data-mf="name"]', MIX); set('[data-mf="kind"]', "pairs");
        const said = sel => { const e = ed.querySelector(sel); return e && e.selectedOptions[0] ? e.selectedOptions[0].textContent : ""; };   // as the person reads it
        const defaults = val('[data-mf="pairSet"]') === "sectorfunds" && val('[data-mf="pairForm"]') === "log" && val('[data-mf="pairN"]') === "50" && said('[data-mf="pairSize"]') === "1 day" && /each 1 month candle/.test(said('[data-mf="reset"]')) && +val('[data-mf="borrowing"]') === 0;
        const costWords = said('[data-mf="pairSet"]').match(/(\d+) names, (\d+) pairs/), costOk = !!costWords && +costWords[2] === +costWords[1] * (+costWords[1] - 1) / 2;   // what the set costs, stated on it
        const noSleeve = !ed.querySelector('[data-mf="sleeve"]'), noPaper = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === "trade").disabled;
        set('[data-mf="pairSet"]', "list");
        set('[data-mf="pairList"]', "XLE, QQQ, XLK");
        await until(() => { const m = _mixEd; return !!m && !!m.pairs && (m.pairs.universe.list || []).length === 3; }, 5000); flush();
        set('[data-mf="reset"]', "never");
        const save = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === "save"); save.click(); flush();
        await until(() => $("strategy").value === "mix:" + MIX && !!_savedMixes[MIX], 10000);
        const saved = _savedMixes[MIX], savedOk = !!saved && !saved.sleeves && saved.pairs.n === 50 && saved.pairs.form === "log" && saved.pairs.universe.list.join() === ids.join();
        const inAddRow = [...$("indType").options].some(o => o.value === "mix:" + MIX);
        const cand = {}; for (const id of ids) { cand[id] = (await fetch("/candles?ticker=" + encodeURIComponent(id) + "&res=1D&eth=0").then(x => x.json())).candles.filter(c => !c.forming); }
        const cs = cand[ids[0]], t0 = cs[0].t, t1 = cs[cs.length - 1].t + 1;
        const J = await fetch("/backtest?strategy=mix&W=21&t0=" + t0 + "&t1=" + t1 + "&res=1D&name=" + encodeURIComponent(MIX)).then(x => x.json());
        if (J.error) { throw new Error(J.error); }
        const M = J.bt, n = M.eq.length;
        // BY HAND: each pair's account from its names' own opens and closes: at a candle's end the log of the ratio against its SMA 50 says who holds it from the next open; 1 when the window opens; the whole their mean
        const N = 50, pairs = [[0, 1], [0, 2], [1, 2]];
        let rankAsked = 0, rankOff = 0;                 // IN THE LOG FORM EVERY PAIR IS ONE RANKING: each name's log close less its SMA of log close, the pair holding the higher of its two
        const byT = id => new Map(cand[id].map(c => [c.t, c]));
        const paths = pairs.map(([i, j]) => {
          const A = byT(ids[i]), B = byT(ids[j]), ts = cs.map(c => c.t).filter(x => A.has(x) && B.has(x)), line = ts.map(x => Math.log(A.get(x).c / B.get(x).c));
          let V = 1, hold = null, last = null; const out = new Map();
          ts.forEach((x, k) => {
            const o = { a: A.get(x).o, b: B.get(x).o }, c = { a: A.get(x).c, b: B.get(x).c };
            let want = hold;
            if (k >= N) { let s = 0; for (let q = k - N; q < k; q++) { s += line[q]; } s /= N; const v = line[k - 1]; want = v > s ? "a" : v < s ? "b" : hold;
              const above = S2 => { let m = 0; for (let q = k - N; q < k; q++) { m += Math.log(S2.get(ts[q]).c); } return Math.log(S2.get(ts[k - 1]).c) - m / N; };
              if (Math.abs(v - s) > 1e-9) { rankAsked++; if ((above(A) > above(B)) !== (v > s)) { rankOff++; } } }
            if (hold && want !== hold) { V *= o[hold] / last[hold]; hold = want; V *= c[hold] / o[hold]; }
            else if (!hold && want) { hold = want; V *= c[hold] / o[hold]; }
            else if (hold) { V *= c[hold] / last[hold]; }
            last = c; out.set(x, V);
          });
          return out;
        });
        let maxDiff = 0, compared = 0;
        M.starts.forEach((st, k) => { const vs = paths.map(p => p.get(st)); if (vs.every(v => v != null) && M.eq[k] != null) { const hand = vs.reduce((a, v) => a + v, 0) / vs.length; maxDiff = Math.max(maxDiff, Math.abs(M.eq[k] / hand - 1)); compared++; } });
        const three = M.sleeves.length === 3 && M.sleeves.map(s => s.name).join("|") === "XLE / QQQ|XLE / XLK|QQQ / XLK";
        const named = M.legs.length > 100 && M.legs.every(L => M.sleeves.some(s => s.name === L.sleeve));
        const pairFlat = M.sleeves.every(s => Math.abs(s.allocation - 1 / 3) < 1e-9);
        const months = Object.keys(M.months || {}).length > 3;
        // THE PANE AND THE CHART: loaded from the add row; the charted name draws its trades as the strategy's row of the strip
        panelOpen = false; flush();
        $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        selectedTicker = ids[0]; _dockOpen.chart = true; setView(days(0, dates.length - 1, "1D"), true); flush();
        $("indType").value = "mix:" + MIX; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click(); flush();
        const loaded = $("strategy").value === "mix:" + MIX && panelOpen;
        await until(() => { flush(); const hd = ($("sideHead") || {}).textContent || ""; return hd.includes(MIX) && !/backtesting|computing/.test(hd); }, 120000);
        const head = ($("sideHead") || {}).textContent.replace(/\s+/g, " "), headOk = /mix/.test(head) && head.includes(MIX);
        // THE HOLDINGS: every name by its ticker; in the log form the three accounts rank, so one name is held by two pairs, each listed with its own entry
        const listText = () => ($("tradesList") || {}).textContent || "";
        await until(() => { flush(); return /held by 2 pairs at once/.test(listText()); }, 10000);
        const holdingsOk = /held by 2 pairs at once/.test(listText()) && !listText().includes("@") && M.sleeves.filter(s => listText().includes(s.name)).length === 2;
        const boxes = () => [...document.querySelectorAll("#priceChart rect.tbox")];
        await until(() => { paint(); return boxes().length > 0; }, 30000);
        const drawn = boxes().length;
        await until(() => { paint(); const t = document.querySelector('#priceChart text.tstripTot[data-src="strategy"]'); return !!t && !/\u2026$/.test(t.textContent) && !/working/.test(t.textContent); }, 30000);
        const sumWords = (document.querySelector('#priceChart text.tstripTot[data-src="strategy"]') || {}).textContent || "", noSum = /^held by 2 pairs at once; the whole is in the Strategy pane$/.test(sumWords) && document.querySelectorAll('#priceChart rect.tstrip[data-src="strategy"]').length === 0;
        // THE SECTOR STACK SAYS THE SAME: the funds these pairs hold, no sum on any row, its words on the row and in the ring's frame, the boxes
        click($("sectorsBtn")); paint();
        const inStack = () => ringFrame().text.panes.chart || "";
        await until(() => { paint(); const w = inStack(); return /held by 2 pairs at once/.test(w) && !/working/.test(w); }, 60000);
        const stackWords = inStack(), stackSays = /held by 2 pairs at once/.test(stackWords) && !/\u03a3/.test(stackWords);
        click($("sectorsBtn")); paint();
        const rankOk = rankAsked > 1500 && rankOff === 0, gridHad = $("monthGrid").textContent.length > 0;
        // A SAVED LIST READS BACK IN TICKERS: a security the page holds nothing of, in a mix saved and opened as a person opens one; the id says something else
        const funds = await holders(["XLU", "XLRE", "XLP", "XLY", "XLI", "XLB", "XLC", "XLV"]), fresh = Object.keys(funds).find(t => funds[t] && !(INSTR[funds[t]] && INSTR[funds[t]].label) && !LABELS[funds[t]]);
        await fetch("/mixes?do=save&name=" + encodeURIComponent(MIX2), { method: "POST", body: JSON.stringify({ pairs: { universe: { list: [funds[fresh], ids[1]] }, n: 50, size: "1D", form: "log" }, reset: "never", borrowing: 0 }) });
        await mixesLoad();
        $("strategy").value = "mix:" + MIX2; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        const namesBox = () => (($("mixEd").querySelector('[data-mf="pairList"]') || {}).value || "");
        await until(() => { flush(); return namesBox() === fresh + ", QQQ"; }, 10000);
        const namesRead = namesBox(), namesOk = namesRead === fresh + ", QQQ" && !funds[fresh].startsWith(fresh + "!");
        // THE PANE AFTER "(none)": no run's figures stay under no run's name
        $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        await until(() => { flush(); return /no strategy/.test(($("sideHead") || {}).textContent || ""); }, 10000);
        const gridGone = gridHad && $("monthGrid").textContent === "";
        ok = defaults && costOk && noSleeve && noPaper && savedOk && inAddRow && three && pairFlat && named && months && compared > 1500 && maxDiff < 1e-9 && loaded && headOk && drawn > 0 && noSum && stackSays && namesOk && gridGone && rankOk && holdingsOk;
        note = "defaults stated " + defaults + ", no sleeve row " + noSleeve + ", no paper book yet " + noPaper + " · saved as a recipe with no sleeves " + savedOk + " · in the add row " + inAddRow + " · three pairs, equal parts " + three + " " + pairFlat + " · the whole by hand at " + compared + " candles, worst " + maxDiff.toExponential(1) + " · " + M.legs.length + " trades, each naming its pair " + named + " · years x months " + months + " · loaded from the add row " + loaded + " · the pane says it " + headOk + " (" + head.slice(0, 70) + ") · the charted name draws " + drawn + " boxes · its strip gives no sum, in words " + noSum + " (" + sumWords + ") · the set states its cost " + costOk + " (" + (costWords ? costWords[0] : "") + ") · a saved list reads back in tickers " + namesOk + " (" + namesRead + ", " + fresh + " is " + (fresh && funds[fresh]) + ") · the months' grid gone with the run " + gridGone + " · the sector stack gives no sum, its words in the ring's frame " + stackSays + " · the holdings in tickers, a name held by two pairs listing each " + holdingsOk + " · of " + rankAsked + " decisions " + rankOff + " differ from comparing each name's log close less its SMA of log close";
      } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
      finally {
        try { for (const nm of [MIX, MIX2]) { if (_savedMixes[nm]) { await fetch("/mixes?do=delete&name=" + encodeURIComponent(nm), { method: "POST" }); await mixesLoad(); } } } catch (e2) { }
        $("strategy").value = pickWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); _mixEd = null; panelOpen = panelWas; selectedTicker = tkWas; flush();
      }
      log(ok, NAME, note);
    } finally { await back(); }
  });

  await step("the mix: two saved sleeves with allocations 1 and 1 through the editor, reset at every candle of the pane's size, no borrowing - saved, run in the pane; the equity equals the rule by hand from the sleeves' own paths; trades and events name their sleeve; the ledger reconciles; deleted", async () => {
    const back = await stage({ chart: ID.AAPL, panels: ["strategy"] });   // the step's own stage (self-contained)
    try {
      _dockFocusPanel = "strategy"; setView(days(0, dates.length - 1, "1D"), true); paint();   // the strategy panel in front (the editor and the ledger are laid out in it), the whole history at one-day candles (the pane's run trades in its window)
      const NAME = "the mix: two saved sleeves with allocations 1 and 1 through the editor, reset at every candle of the pane's size, no borrowing - saved, run in the pane; the equity equals the rule by hand from the sleeves' own paths; trades and events name their sleeve; the ledger reconciles; deleted";
      const pickWas = $("strategy").value, panelWas = panelOpen, MIX = "suite · two sleeves";
      let ok = false, note = "";
      try {
        const names = Object.keys(_savedStrats).filter(n => _savedStrats[n].universe && _savedStrats[n].universe.list && _savedStrats[n].universe.list.length === 1 && _savedStrats[n].spec).slice(0, 2);
        if (names.length < 2) { throw new Error("the saved list holds fewer than two single-name sleeves with their rule as the engine reads it"); }
        $("strategy").value = "mix:"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        await until(() => $("mixEd").style.display !== "none" && !!$("mixEd").querySelector('[data-mf="name"]'), 5000);
        const ed = $("mixEd");
        const set = (sel, v) => { const e = ed.querySelector(sel); if (!e) { throw new Error("no control " + sel); } e.value = v; e.dispatchEvent(new Event("change", { bubbles: true })); flush(); };   // the editor is drawn at the frame: the next control is read after it
        const click = act => { const b = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === act); if (!b) { throw new Error("no button " + act); } b.click(); flush(); };
        const unfinished0 = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === "save").disabled;          // nothing typed: unfinished, cannot be saved
        set('[data-mf="name"]', MIX);
        for (let i = 0; i < 2; i++) { click("add"); set('[data-mf="sleeve"][data-i="' + i + '"]', names[i]); set('[data-mf="allocation"][data-i="' + i + '"]', "1"); }
        const resetPick = "1D";                                                                   // the reset at the pane's own candle size (the size every request of this step runs at): a reset at every candle, so the rule by hand needs no grouping (the month boundary is mix.py's own rig)
        if (![...ed.querySelectorAll('[data-mf="reset"] option')].some(o => o.value === resetPick)) { throw new Error("the reset select does not offer the pane's size"); }
        set('[data-mf="reset"]', resetPick); set('[data-mf="borrowing"]', "0");
        const order = [...ed.querySelectorAll("[data-mf]")].map(x => x.dataset.mf).join(), orderOk = order === "name,kind,sleeve,allocation,sleeve,allocation,reset,borrowing,bookMode,bookCapital";   // then the paper row: the book's mode (the meaning) before its capital (the number), 2026-10-25
        const rowsOne = () => [...ed.querySelectorAll('[data-mf="sleeve"]')].every(sel => { const r = sel.getBoundingClientRect(), al = sel.parentElement.querySelector('[data-mf="allocation"]').getBoundingClientRect(); return Math.abs(r.top - al.top) < 4; });
        const widthWas = ed.style.width; ed.style.width = "220px"; const oneRowNarrow = rowsOne(); ed.style.width = widthWas;   // a narrow pane too (the whole suite's stage has one): a row may wrap around the pair, never between them
        const oneRow = rowsOne() && oneRowNarrow;
        click("save");
        await until(() => $("strategy").value === "mix:" + MIX && !!_savedMixes[MIX], 10000);
        const saved = _savedMixes[MIX], savedOk = !!saved && saved.reset === resetPick && saved.borrowing === 0 && saved.sleeves.map(x => x.name + ":" + x.allocation).join("|") === names.map(n => n + ":1").join("|");
        const MIX2 = MIX + " renamed";
        set('[data-mf="name"]', MIX2);
        const renameBtn = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === "rename"), saysRename = !!renameBtn && renameBtn.textContent.trim() === "rename";
        if (renameBtn) { renameBtn.click(); }
        await until(() => _savedMixes[MIX2] && !_savedMixes[MIX] && $("strategy").value === "mix:" + MIX2, 15000);
        const moved = !!_savedMixes[MIX2] && !_savedMixes[MIX] && JSON.stringify(_savedMixes[MIX2]) === JSON.stringify(saved) && $("strategy").value === "mix:" + MIX2;
        flush(); set('[data-mf="name"]', MIX);
        const back = [...ed.querySelectorAll("button")].find(x => x.dataset.mact === "rename"); if (back) { back.click(); }
        await until(() => _savedMixes[MIX] && !_savedMixes[MIX2] && $("strategy").value === "mix:" + MIX, 15000);
        const renamedOk = saysRename && moved && !!_savedMixes[MIX] && !_savedMixes[MIX2];
        flush();
        panelOpen = true; _dockOpen.chart = true; flush();                                     // the strategy side panel open: it draws the pick's record
        await until(() => !!bktSlots(), 20000); bktLay(); $("bktStart").value = 0; $("bktEnd").value = bktSlots().n - 1; $("bktStart").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the pane's window, the whole run: it starts as the chart's, whichever an earlier step left
        const cs = (await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json())).candles;
        const t0 = cs[0].t, t1 = cs[cs.length - 1].t + 1;
        const bt = (sk, extra) => fetch("/backtest?strategy=" + sk + "&W=21&t0=" + t0 + "&t1=" + t1 + "&res=1D" + extra).then(x => x.json()).then(j => { if (j.error) { throw new Error(j.error); } return j; });
        const J = await bt("mix", "&name=" + encodeURIComponent(MIX));
        const M = J.bt, n = M.eq.length;
        const singles = await Promise.all(names.map(nm => { const R = _savedStrats[nm]; return bt("signal", "&ticker=" + encodeURIComponent(R.universe.list[0]) + "&spec=" + encodeURIComponent(R.spec) + "&col=" + encodeURIComponent(R.spec) + "&exec=open"); }));
        const sameN = singles.every(s => s.bt.eq.length === n) && M.sleeves.length === 2 && M.sleeves.every((sl, i) => sl.eq.length === n && sl.name === names[i]);
        // by hand: the research's rule over the two sleeves' own paths (the pane's served singles), reset at every candle (the reset's size is the pane's), no borrowing:
        // each candle the base is the equity before, each sleeve handed that base, so the equity = base x (1 + the sum of the sleeves' moves over the candle)
        let base = 1.0, alloc = [1.0, 1.0], kr = 0; const hand = [1.0];
        for (let k = 1; k < n; k++) {
          base = hand[k - 1]; alloc = [base, base]; kr = k - 1;
          const vals = singles.map((s, i) => alloc[i] * s.bt.eq[k] / s.bt.eq[kr]);
          hand.push(base + vals.reduce((a, v, i) => a + v - alloc[i], 0));
        }
        let maxDiff = 0, kFirst = null; for (let k = 0; k < n && sameN; k++) { const d_ = Math.abs(M.eq[k] - hand[k]); maxDiff = Math.max(maxDiff, d_); if (kFirst == null && d_ > 1e-9) { kFirst = k; } }
        const whereDiff = kFirst == null ? "" : " (first at " + kFirst + " " + nyLabel(M.starts[kFirst]) + ": served " + M.eq[kFirst].toFixed(6) + " by hand " + hand[kFirst].toFixed(6) + "; reset " + saved.reset + ")";
        const sleevesOwn = sameN && singles.every((s, i) => Math.abs(s.bt.eq[n - 1] - M.sleeves[i].eq[n - 1]) < 1e-9);   // the served per-sleeve line IS the sleeve's own run
        const legsOk = M.legs.length === singles.reduce((a, s) => a + s.bt.legs.length, 0) && M.legs.every(L => names.includes(L.sleeve)) && M.legs.length > 4;
        const Ld = J.ledger, ledgerOk = Math.abs(Ld.resid) < 1e-9 && Ld.ev.every(e => names.includes(e.sleeve)) && Ld.interest === 0 && Math.abs(Ld.realized + Ld.openPnl - (M.eq[n - 1] - 1)) < 1e-9;
        const resets = n - 1;
        // the pane itself: the pick runs, the summary names the mix
        await until(() => { flush(); const h = ($("sideHead") || {}).textContent; return /mix/.test(h) && h.includes(MIX) && !/backtesting|computing/.test(h); }, 120000);   // the pane's own run (its own window) lands
        const head = ($("sideHead") || {}).textContent.replace(/\s+/g, " "), headOk = /mix/.test(head) && head.includes(MIX) && /2 sleeves/.test(head);
        _panelList = "ledger"; paint();                                          // the panel's list as the ledger: every event with its sleeve
        const tradeRows = [...document.querySelectorAll("#tradesList .trow .tk")].map(x => x.textContent), namedRows = tradeRows.filter(x => names.some(nm => x.startsWith(nm))), rowsName = namedRows.length > 0 && namedRows.length >= tradeRows.length / 2;   // the ledger's name spans (a kind label sits in a span of its own)
        click("delete");
        await until(() => !_savedMixes[MIX], 10000);
        const deleted = !_savedMixes[MIX] && ![...$("strategy").options].some(o => o.value === "mix:" + MIX);
        ok = unfinished0 && orderOk && oneRow && savedOk && renamedOk && sameN && n > 1000 && maxDiff < 1e-9 && sleevesOwn && legsOk && ledgerOk && headOk && rowsName && deleted;
        note = "unfinished until typed " + unfinished0 + " · the editor's order (name, sleeves with allocations, reset, borrowing) " + orderOk + ", a sleeve and its allocation on one row " + oneRow + " · saved as typed " + savedOk + " · renamed and back (the button says rename, the mix moved) " + renamedOk + " · " + n + " candles, " + resets + " resets (one a candle), the mix vs the rule by hand max diff " + maxDiff.toExponential(1) + whereDiff
          + " · a line per sleeve = its own run " + sleevesOwn + " · trades " + M.legs.length + " each with its sleeve " + legsOk + " · ledger reconciles (resid " + Ld.resid.toExponential(1) + ") " + ledgerOk + " · the pane: " + headOk + " (" + head.slice(0, 80) + ") · ledger rows name their sleeve " + rowsName + " (" + tradeRows.length + " rows; first: " + JSON.stringify(tradeRows.slice(0, 2)) + "; list: " + ($("tradesHdr") || {}).textContent.replace(/\s+/g, " ").slice(0, 60) + ") · deleted " + deleted;
      } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; try { if (_savedMixes[MIX]) { await fetch("/mixes?do=delete&name=" + encodeURIComponent(MIX), { method: "POST" }); } } catch (e2) { } }
      finally { $("strategy").value = pickWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); _mixEd = null; panelOpen = panelWas; _panelList = "holdings"; flush(); }
      log(ok, NAME, note);
    } finally { back(); }
  });
  // sleeves read, each sleeve's caption in its colour, a strip row a sleeve with SPDN's stretches named in its row - and THE SEAM: the picture agrees with
  // the run, every leg of each sleeve beginning and ending at the next open after its side of the two served lines turned, no turn without its leg
  await step("a mix shows what it read: picked on SPY's chart, the spy/spdn leader draws one pane of SPDN ÷ SPY and its SMA 50 with each sleeve's caption in its colour, a strip row a sleeve and SPDN's stretches named in its row; every leg of each sleeve begins and ends at the next open after its side of the two lines turned, and no turn in the window goes without its leg", async () => {
    const back = await stage({ chart: ID.SPY, panels: ["strategy"] });   // the step's own stage (self-contained)
    try {
      _dockFocusPanel = "strategy"; setView(days(Math.max(0, dates.length - 253), dates.length - 1, "1D"), true); paint();   // a year at one-day candles
      const NAME = "a mix shows what it read: picked on SPY's chart, the spy/spdn leader draws one pane of SPDN ÷ SPY and its SMA 50 with each sleeve's caption in its colour, a strip row a sleeve and SPDN's stretches named in its row; every leg of each sleeve begins and ends at the next open after its side of the two lines turned, and no turn in the window goes without its leg";
      const MIX = "research · spy/spdn leader", pickWas = $("strategy").value;
      let ok = false, note = "";
      try {
        if (!_savedMixes[MIX]) { throw new Error("the saved mix " + MIX + " is not among the saved mixes"); }
        $("strategy").value = "mix:" + MIX; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the Strategy pane's own pick
        await until(() => { flush(); return btModel.value.state === "ready" && !!_btMix && (_btReads || []).length === 2; }, 180000);
        const textsOf = () => [...document.querySelectorAll("#stockBody svg text")].map(x => x.textContent);
        const landed = () => { const P0 = chartPicture(ID.SPY), s0 = P0 && (P0.subs || []).find(x => x.id === (_btReads || [{}])[0].id); return !!s0 && s0.opts.lines.filter(l => (l.arr || []).some(v => v != null)).length === 2; };   // the pane's two lines landed, never its waiting frame
        await until(() => { paint(); return landed() && !!document.querySelector('#priceChart text.tstripTot[data-src="sleeve1"]'); }, 90000);
        const texts = textsOf(), R = _btReads, caps = (R[0].rows || []).map(r => [r.said, r.col]);
        const P = chartPicture(ID.SPY), sub = P && (P.subs || []).find(x => x.id === R[0].id), L2 = sub ? sub.opts.lines : [], nm = L2.map(l => l.name);   // what the pane plots: the chart's picture
        const paneOk = R.map(d => d.words).join("|") === "SPDN ÷ SPY|its SMA 50" && !!sub && nm.includes("SPDN ÷ SPY") && nm.includes("its SMA 50") && L2.filter(l => (l.arr || []).some(v => v != null)).length === 2 && P.subs.filter(x => String(x.id).startsWith("read")).length === 1;
        const capOk = caps.length === 2 && caps[0][0] === "SPY: in while below · out while above" && caps[1][0] === "SPDN: in while above · out while below" && caps[0][1] === sleeveCol(0) && caps[1][1] === sleeveCol(1) && caps.every(c => L2.some(l => l.name === c[0] && l.color === c[1]));
        const rowsOk = ["sleeve0", "sleeve1"].every(k => !!document.querySelector('#priceChart text.tstripTot[data-src="' + k + '"]')) && !document.querySelector('#priceChart text.tstripTot[data-src="strategy"]');
        const tboxes = [...document.querySelectorAll("#priceChart rect.tbox")], swatch = row => document.querySelector('#priceChart rect.tstripSrc[data-src="' + row + '"]');
        const pcEl = document.querySelector("#priceChart"), yTop = 14, yLow = pcEl.clientHeight - 14 - (parseFloat(getComputedStyle(pcEl).getPropertyValue("--strip")) || 0);   // the candles' area: plotPane's 14 px above, its 14 px and the strip's rows below
        const BX = tboxes.map(e => { const [p0, p1] = (e.getAttribute("data-p") || "").split(" ").map(Number), [t0, t1] = (e.getAttribute("data-t") || "").split(" ").map(Number), y0 = +e.getAttribute("y"), h = +e.getAttribute("height"); return { e, hi: Math.max(p0, p1), lo: Math.min(p0, p1), t0, t1, y0, y1: y0 + h, h, x0: +e.getAttribute("x"), x1: +e.getAttribute("x") + +e.getAttribute("width") }; });
        const inside = y => y > yTop + 0.5 && y < yLow - 0.5, fitPts = [];
        for (const q of BX) { if (!(q.lo > 0)) { continue; } if (inside(q.y0)) { fitPts.push([q.hi, q.y0]); } if (q.h > 1.51 && inside(q.y1)) { fitPts.push([q.lo, q.y1]); } }   // the scale read from the corners inside the area (a flat box's bottom is its minimum height, not a price)
        const fitOf = f => { const n = fitPts.length, X2 = fitPts.map(q => f(q[0])), Y = fitPts.map(q => q[1]), mx = X2.reduce((t, v) => t + v, 0) / n, my = Y.reduce((t, v) => t + v, 0) / n, b = X2.reduce((t, v, k2) => t + (v - mx) * (Y[k2] - my), 0) / X2.reduce((t, v) => t + (v - mx) * (v - mx), 0); const g = v => my + b * (f(v) - mx); return { g, worst: Math.max(...fitPts.map(q => Math.abs(g(q[0]) - q[1]))) }; };
        const fits = fitPts.length >= 4 ? [fitOf(v => v), fitOf(v => Math.log(v))].sort((u, v) => u.worst - v.worst) : [], yOf = fits.length ? fits[0].g : null;
        const chL = [..._charts.values()].find(c => c.price.id === "priceChart"), X = chL && chL.px, bvL = chL && chL.bv, dom = X ? X.domain() : [0, -1];
        const atBar = ms => { const k = barHolding(bvL, ms), g = _slotBegunBy(bvL, ms); return k >= 0 || g < 0 || g + 1 >= bvL.n ? k : g + 1; };   // the bar a moment lies on (a moment between candles on the one after it)
        const how = { fit: 0, clamped: 0, flat: 0, cut: 0 }, unexplained = [];
        for (const q of BX) {
          const why = [];
          if (!yOf || !(q.lo > 0)) { why.push("no prices"); }
          else {
            const top = Math.abs(q.y0 - yTop) < 0.01 ? (yOf(q.hi) <= yTop + 1 ? "clamped" : "top clamped with its price inside") : (Math.abs(q.y0 - yOf(q.hi)) <= 1 ? "fit" : "top " + (q.y0 - yOf(q.hi)).toFixed(1) + " px off");
            const flat = Math.abs(q.h - 1.5) < 0.01;
            const bot = flat ? (Math.abs(yOf(q.lo) - yOf(q.hi)) <= 1.5 ? "flat" : "flat with its prices apart") : Math.abs(q.y1 - yLow) < 0.01 ? (yOf(q.lo) >= yLow - 1 ? "clamped" : "bottom clamped with its price inside") : (Math.abs(q.y1 - yOf(q.lo)) <= 1 ? "fit" : "bottom " + (q.y1 - yOf(q.lo)).toFixed(1) + " px off");
            for (const w of [top, bot]) { if (w in how) { how[w]++; } else { why.push(w); } }
          }
          if (!X || !(q.t0 > 0 && q.t1 > 0)) { why.push("no moments"); }
          else {
            const ai = atBar(q.t0), bi = atBar(q.t1);
            const left = ai >= dom[0] ? (Math.abs(q.x0 - X(ai)) <= 1 ? "fit" : "left " + (q.x0 - X(ai)).toFixed(1) + " px off") : (Math.abs(q.x0 - X(dom[0])) <= 1 ? "cut" : "cut off the window's edge");
            const right = bi < 0 || bi > dom[1] ? (Math.abs(q.x1 - X(dom[1])) <= 1 || q.x1 <= X(dom[1]) + 1 ? "cut" : "past the window's edge") : bi > ai ? (Math.abs(q.x1 - X(bi)) <= 1 ? "fit" : "right " + (q.x1 - X(bi)).toFixed(1) + " px off") : "fit";
            for (const w of [left, right]) { if (w in how) { how[w]++; } else { why.push(w); } }
          }
          if (why.length) { unexplained.push((q.e.getAttribute("data-p") || "?") + ": " + why.join(", ")); }
        }
        const cornered = tboxes.length > 0 && !unexplained.length, edged = tboxes.length > 0 && tboxes.every(e => { const sw = swatch(e.getAttribute("data-row")); return !!sw && e.getAttribute("stroke") === sw.getAttribute("fill"); });
        const named = [...document.querySelectorAll('#priceChart text.tstripLbl[data-src="sleeve1"]')].map(x => x.textContent), namedOk = named.length > 0 && named.every(t => /^holds SPDN [+-]?\d/.test(t));
        // THE SEAM: the turns of the served lines against the run's own legs, each sleeve in its own direction
        const E = btModel.value.E, res = E.res, sp = R.map(d => d.spec);
        const [ind, cn] = await Promise.all([fetch("/indicators?ticker=" + encodeURIComponent(ID.SPY) + "&res=" + res + "&ind=" + sp.map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.SPY) + "&res=" + res + "&opens=1").then(x => x.json())]);   // each candle with the moment its open was set (the matcher's own, 2026-11-07)
        if (ind.error) { throw new Error(ind.error); }
        const C = cn.candles, OP = cn.opens || [], A = ind.cols[sp[0]], B = ind.cols[sp[1]], t0 = E.t0, t1 = E.t1, legs = _btMix.all, after = [];
        const turns = belowIn => { let st = false; const out = []; for (let e = 0; e < C.length; e++) { if (A[e] == null || B[e] == null) { continue; } const s2 = A[e] === B[e] ? st : (belowIn ? A[e] < B[e] : A[e] > B[e]); if (s2 !== st && e + 1 < C.length && C[e + 1].t >= t0) { if (C[e + 1].t < t1 && OP[e + 1] != null) { out.push((s2 ? "in@" : "out@") + OP[e + 1]); } else if (C[e].tEnd <= t1) { after.push((s2 ? "in@" : "out@") + C[e].tEnd); } } st = s2; } return out; };
        const ends = tk => legs.filter(L => L.ticker.split("@")[0] === tk).flatMap(L => (L.inT >= t0 ? ["in@" + L.inT] : []).concat(L.why !== "open" ? ["out@" + L.outT] : []));
        const same = (a, b) => a.length === b.length && [...a].sort().join() === [...b].sort().join();
        const wS = turns(true), gS = ends("SPY"), wD = turns(false), gD = ends("SPDN");
        const seamOk = wS.length > 2 && wD.length > 2 && same(wS, gS) && same(wD, gD);
        ok = paneOk && capOk && rowsOk && namedOk && seamOk && cornered && edged;
        note = "the pane's lines " + R.map(d => d.words).join(" & ") + " " + paneOk + " (" + (sub ? L2.map(l => l.name + "/" + l.color).join(" | ") : "no read pane among " + (P ? (P.subs || []).map(x => x.id).join(",") : "no picture")) + ")" + " · captions " + caps.map(c => c[0]).join(" / ") + " " + capOk + " · strip rows a sleeve " + rowsOk + " · SPDN's stretches named (" + named.length + ": " + named.slice(0, 2).join(", ") + ") " + namedOk + " · " + tboxes.length + " boxes, every one explained " + cornered + " (a " + (fits.length ? (fits[0].g === yOf ? "scale fitted within " + fits[0].worst.toFixed(2) + " px" : "") : "no scale") + "; corners and sides: " + Object.entries(how).map(([k2, v]) => k2 + " " + v).join(", ") + (unexplained.length ? "; UNEXPLAINED " + unexplained.slice(0, 4).join(" | ") : "") + "), edged in their sleeves' colours " + edged
          + " · THE SEAM: SPY's turns " + wS.length + " = its leg ends " + gS.length + ", SPDN's " + wD.length + " = " + gD.length + " " + seamOk + " · turns whose fill lies after the window: " + (after.length ? after.join(", ") : "none") + (seamOk ? "" : " (turns not legs: " + wS.filter(x => !gS.includes(x)).concat(wD.filter(x => !gD.includes(x))).slice(0, 3).join(", ") + "; legs not turns: " + gS.filter(x => !wS.includes(x)).concat(gD.filter(x => !wD.includes(x))).slice(0, 3).join(", ") + ")");
      } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
      finally { $("strategy").value = pickWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); }
      log(ok, NAME, note);
    } finally { back(); }
  });
  // the words say it; the Signal test of the whole equals the mean of the three names' own runs from the run's start (each its own book,
  // equal shares), its trades their sum, what it holds at the end named among the three
  await step("the strategy itself: a saved strategy over its universe picked in the Strategy box, on any chart - the pick and the head say the strategy, its run is the book's, and every name the trades held is listed, each by hand from the legs, opening its chart", async () => {
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, panelWas = panelOpen, SAVED = "suite the strategy itself", savedWas = _savedStrats;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; panelOpen = true;
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" });
      activeInds.push(s50); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab("close~s/1D") !== undefined && ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s50.id)); set("buy.0", "exec", "next_open");
      await candle("sell.0.while.0", "close"); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(s50.id)); set("sell.0", "exec", "next_open");
      set("rule", "universe", "list");
      set("rule", "universeList", "AAPL, MSFT, NVDA");
      await until(() => d.universe && d.universe.list && d.universe.list.length === 3, 15000);
      flush(); set("rule", "slots", "3");
      _savedStrats = Object.assign({}, _savedStrats, { [SAVED]: recipeOf(d) });
      activeInds.splice(n0); _ruleEdId = edWas; flush();
      populateStrategySelect();
      const opt = [...$("strategy").options].find(o => o.value === "saved:" + SAVED), offered = !!opt && opt.parentElement.label === "saved strategies";
      selectedTicker = ID.NVDA; flush();
      $("strategy").value = "saved:" + SAVED; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const landed = await until(() => { paint(); const K = btShown.value; return !!(K && K.E && K.E.instruments); }, 120000);
      const E = btShown.value.E, legs = E.bt.legs, rows = E.instruments;
      const picked = $("strategy").value === "signal" && $("strategy").selectedOptions[0].textContent === SAVED;
      const head = $("side").textContent, headOk = head.includes(SAVED) && !head.includes("Signal test");
      const byHand = rows.length === new Set(legs.map(L => L.ticker)).size && rows.reduce((m, r) => m + r.trades, 0) === legs.length && rows.every(r => {
        const mine = legs.map((L, k) => [L, k]).filter(([L]) => L.ticker === r.t), gain = mine.reduce((m, [L]) => m * (L.pct == null ? 1 : 1 + L.pct / 100), 1), book = mine.reduce((m, [, k]) => m + 100 * E.ledger.pnl[k], 0);
        return mine.length === r.trades && mine.filter(([L]) => L.why === "open").length === r.open && mine.filter(([L]) => L.why !== "open" && L.pct != null && L.pct > 0).length === r.wins && Math.abs(100 * (gain - 1) - r.gain) < 1e-6 && Math.abs(book - r.book) < 1e-6;
      });
      paint();
      const namesBtn = $("tradesHdr").querySelector('button[data-by="names"]'); if (namesBtn) { namesBtn.click(); } flush(); paint();
      const shown = [...$("tradesList").querySelectorAll(".trow")], listOk = !!namesBtn && shown.length === rows.length && $("tradesHdr").textContent.includes("Names (" + rows.length + ")");
      const row = shown.find(x => x.dataset.tk === ID.MSFT); if (row) { row.click(); } flush();
      const opens = !!row && selectedTicker === ID.MSFT;
      const tradesBtn = $("tradesHdr").querySelector('button[data-by="trades"]'); if (tradesBtn) { tradesBtn.click(); } flush(); paint();
      const back = _tradesByName === false && [...$("tradesList").querySelectorAll(".trow")].length === legs.length;
      ok = offered && landed && picked && headOk && legs.length > 10 && rows.length === 3 && byHand && listOk && opens && back;
      note = "offered " + offered + " · landed " + landed + " · the pick says it " + picked + " · the head says it, no Signal test " + headOk + " · " + legs.length + " trades over " + rows.length + " names, by hand " + byHand + " · the list " + listOk + " · a row opens its chart " + opens + " · back to the trades " + back;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { setStrategy("none"); _tradesByName = false; activeInds.splice(n0); _ruleEdId = edWas; _savedStrats = savedWas; populateStrategySelect(); panelOpen = panelWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); selectedTicker = tkWas; flush(); }
    log(ok, "the strategy itself: a saved strategy over its universe picked in the Strategy box, on any chart - the pick and the head say the strategy, its run is the book's, and every name the trades held is listed, each by hand from the legs, opening its chart", note);
  });

  await step("the board strategy: built in the editor (its money the server's menu, every number a field, no buy or sell rows), saved, picked in the Strategy box; every trade says its share, each re-set's shares sum to the whole, the rows add to the book's gain, the ledger reconciles; in the sector rotation each fund's boxes say their share and its row what it added, in points", async () => {
    const NAME = "the board strategy: built in the editor (its money the server's menu, every number a field, no buy or sell rows), saved, picked in the Strategy box; every trade says its share, each re-set's shares sum to the whole, the rows add to the book's gain, the ledger reconciles; in the sector rotation each fund's boxes say their share and its row what it added, in points";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, panelWas = panelOpen, nm = "the suite's board", PICKS = [10, 2.5, 5];
    let ok = false, note = "";
    try {
      await until(() => !!_subjects, 15000);
      selectedTicker = ID.AAPL; _dockOpen.chart = true; flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click(); flush();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      const el = f => ed.querySelector('[data-p="rule"][data-f="' + f + '"]');
      const set = (f, v) => { const e2 = el(f); if (!e2) { throw new Error("no control " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      set("universe", "sectorfunds");
      const menuSays = [...el("money").options].map(o => o.value).join() === _subjects.grammar.money.map(x => x.key).join();
      set("money", "board");
      const U = _subjects.grammar.money.find(x => x.key === "board").usual;
      const usual = +el("boardN").value === U.n && el("boardSize").value === U.size && Math.abs(+el("boardD").value - U.d * 100) < 1e-9 && el("boardReset").value === U.reset;
      const noNever = ![...el("boardReset").options].some(o => o.value === "never");
      const noRows = !ed.querySelector('[data-p^="buy"]') && !ed.querySelector('[data-p^="sell"]') && !el("slots");
      set("boardN", ""); const unfinished = !ruleServer(d, 0, 10); set("boardN", "50");
      set("boardD", "5");
      const words = ruleText(d).includes("a gap of 5 % worth twice the money") && !!ruleServer(d, 0, 10) && ruleServer(d, 0, 10).board.d === 0.05;
      const named = p => nm + " " + p;
      for (const p of PICKS) { set("boardD", String(p)); _saveName[d.id] = named(p); await savedDo(d, "save"); }
      const saved = PICKS.every(p => !!_savedStrats[named(p)] && Math.abs(_savedStrats[named(p)].board.d - p / 100) < 1e-12 && _savedStrats[named(p)].universe.kind === "sectorfunds");
      activeInds.splice(n0); _ruleEdId = edWas; flush();
      $("indType").value = "saved:" + named(5); $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click(); flush();
      const back = activeInds[activeInds.length - 1], reopened = !!back.board && back.board.d === 0.05 && !!ruleServer(back, 0, 10);
      activeInds.splice(n0); flush();
      const offered = PICKS.every(p => { const opt = [...$("strategy").options].find(o => o.value === "saved:" + named(p)); return !!opt && !opt.disabled; });
      panelOpen = true; flush();
      const run = {};
      let landed = true;
      for (const p of PICKS) {                         // each of the three loads, the one asked for and never the last shown
        $("strategy").value = "saved:" + named(p); $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
        landed = landed && await until(() => { paint(); const M = btModel.value; return M.state === "ready" && !!M.E.instruments && $("strategy").selectedOptions[0].textContent === named(p); }, 120000);
        run[p] = btModel.value.E;
        if (p !== PICKS[PICKS.length - 1]) { setStrategy("none"); activeInds.splice(n0); flush(); }   // a pick's chip stays on the chart: the next must draw alone
      }
      const E = run[5], bt = E.bt, legs = bt.legs;
      // BY HAND AT ONE RE-SET, from the candles the chart serves: the height at the close before it, the share over the sum, the entry at its own open
      const newest = Math.max(...legs.map(L => L.inT));
      const funds0 = [...new Set(legs.map(L => L.ticker))], cand = {};
      for (const tk of funds0) { cand[tk] = (await fetch("/candles?ticker=" + encodeURIComponent(tk) + "&res=" + U.size + "&eth=0").then(x => x.json())).candles.filter(c => !c.forming); }
      const at = tk => cand[tk].findIndex(c => c.t <= newest && newest < c.tEnd);
      const height = tk => { const k = at(tk) - 1, cl = cand[tk].slice(k - U.n + 1, k + 1).map(c => Math.log(c.c)); return cl[cl.length - 1] - cl.reduce((m, x) => m + x, 0) / U.n; };
      const byHand = gap => { const raw = {}; let sum = 0; for (const tk of funds0) { raw[tk] = Math.pow(2, height(tk) / gap); sum += raw[tk]; } for (const tk of funds0) { raw[tk] /= sum; } return raw; };
      const sharesAt = p => run[p].bt.legs.filter(L => L.inT === newest);
      const handAgrees = PICKS.every(p => { const hand = byHand(p / 100), got = sharesAt(p); return got.length === funds0.length && got.every(L => Math.abs(L.share - hand[L.ticker]) < 1e-9); });
      const entries = sharesAt(5).every(L => Math.abs(L.inPrice - cand[L.ticker][at(L.ticker)].o) < 1e-9) && sharesAt(5).some(L => Math.abs(L.inPrice - cand[L.ticker][at(L.ticker) - 1].c) > 1e-6);
      const tops = PICKS.map(p => Math.max(...sharesAt(p).map(L => L.share))).sort((a, b) => a - b);
      const topRises = [10, 5, 2.5].map(p => Math.max(...sharesAt(p).map(L => L.share))).every((x, i, all) => i === 0 || x > all[i - 1]) && tops[0] < tops[2];
      const everyShare = legs.length > 50 && legs.every(L => L.share > 0 && L.share < 1 && L.added != null);
      const byOpen = {}; for (const L of legs) { byOpen[L.inT] = (byOpen[L.inT] || 0) + L.share; }
      const whole = Object.values(byOpen).every(x => Math.abs(x - 1) < 1e-9);
      const gain = 100 * (bt.eq[bt.b] / bt.eq.find(x => x != null) - 1), added = legs.reduce((m, L) => m + L.added, 0);
      const adds = Math.abs(gain - added) < 1e-6, resid = Math.abs(E.ledger.resid) < 1e-9;
      const fromLedger = legs.every((L, k) => Math.abs(L.added - 100 * E.ledger.pnl[k]) < 1e-9);
      const list = [...$("tradesList").querySelectorAll(".trow")].slice(0, 5).every(x => /\d %/.test(x.textContent) && x.textContent.includes("points"));
      stackClear();
      if (stackMode !== "sectors") { click($("sectorsBtn")); }
      paint();
      const hdrs = () => [...$("stockBody").querySelectorAll(".chdr")];
      const held = new Set(legs.map(L => L.ticker));
      const rowOf = h => h.parentElement.querySelector('text.tstripTot[data-src="strategy"]');
      const funds = () => hdrs().filter(h => held.has(h.querySelector("b").dataset.tk));
      const drawn = await until(() => { paint(); return hdrs().length >= 12 && funds().length === held.size; }, 120000)
        && await seeEach(b => { const h = b.querySelector(".chdr"); return !held.has(h.querySelector("b").dataset.tk) || (!!rowOf(h) && rowOf(h).textContent.includes("points")); }, 120000);
      const W0 = _drawnWin, onScreen = L => L.outT >= W0.bv.starts[W0.a] && L.inT < W0.bv.ends[W0.b];   // the pane's window may be wider than the chart's: a row sums the trades on screen
      const chartLegs = ((_btChartS.at(...E._args) || {}).bt || {}).legs || [];   // THE ROWS ARE THE CHART'S TRADES (2026-11-07): each row checked against its own source, the chart's trades reply at the same address
      const rowsSay = funds().map(h => { const tk = h.querySelector("b").dataset.tk, mine = chartLegs.filter(L => L.ticker === tk && onScreen(L)).reduce((m, L) => m + L.added, 0); return [tk, parseFloat(rowOf(h).textContent), mine]; });
      const rowsAdd = rowsSay.every(([, said, mine]) => Math.abs(said - mine) <= 0.0501);
      const outside = hdrs().filter(h => !held.has(h.querySelector("b").dataset.tk)).every(h => !rowOf(h) || rowOf(h).textContent === "no trades here");
      const labelsOf = h => [...h.parentElement.querySelectorAll("svg text")].filter(e => /^\d+(\.\d+)? %$/.test(e.textContent)).sort((a2, b2) => +a2.getAttribute("x") - +b2.getAttribute("x")).map(e => e.textContent);
      const inOrder = (said, want) => { let j = 0; for (const s of said) { while (j < want.length && want[j] !== s) { j++; } if (j === want.length) { return false; } j++; } return true; };   // each label is its own trade's share, left to right; a box too narrow for its number has none
      let labels = 0;
      const boxesSay = funds().every(h => { const tk = h.querySelector("b").dataset.tk, said = labelsOf(h), want = legs.filter(L => L.ticker === tk).sort((a2, b2) => a2.inT - b2.inT).map(L => shareWords(L.share)); labels += said.length; return said.length > 0 && inOrder(said, want); });
      ok = menuSays && usual && noNever && noRows && unfinished && words && saved && reopened && offered && landed && everyShare && whole && adds && resid && fromLedger && list && handAgrees && entries && topRises && drawn && rowsAdd && outside && boxesSay;
      note = "the menu is the server's " + menuSays + " · the usual in the fields " + usual + " · no never " + noNever + " · no rows, no slots " + noRows + " · unfinished with a field empty " + unfinished + " · the words " + words + " · saved " + saved + " · opens whole " + reopened + " · a pick " + offered + " · landed " + landed + " · " + legs.length + " trades, each its share " + everyShare + " · each re-set sums to the whole " + whole + " · the book's gain " + gain.toFixed(2) + " against the trades' " + added.toFixed(2) + " " + adds + " · the ledger's residual " + E.ledger.resid + " · its pnl " + fromLedger + " · the list says them " + list + " · at the newest re-set each share equals the hand's from the chart's candles, all three " + handAgrees + " · each entry its candle's open, not the close read " + entries + " · the top share rises as the gap falls " + topRises + " (" + [10, 5, 2.5].map(p => (100 * Math.max(...sharesAt(p).map(L => L.share))).toFixed(1)).join(" / ") + ") · the rows drawn " + drawn + ", each its fund's trades added " + rowsAdd + " (" + rowsSay.map(x => x[1] + " of " + x[2].toFixed(2)).join(" | ") + ") · a name in no book says so " + outside + " · each box says its own trade's share " + boxesSay + " (" + labels + " labels)";
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally {
      setStrategy("none"); stackClear(); if (stackMode === "sectors") { click($("sectorsBtn")); } activeInds.splice(n0); _ruleEdId = edWas; panelOpen = panelWas; $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); selectedTicker = tkWas; flush();
      for (const p of PICKS) { await fetch("/saved?do=delete&name=" + encodeURIComponent(nm + " " + p), { method: "POST" }).catch(() => {}); }
      await savedLoad();
    }
    log(ok, NAME, note);
  });

  await step("a strategy over its universe: close above / below SMA 50 on a list of AAPL, MSFT, NVDA - the control, its slots after it, the words; the whole equals the slot book by hand from the three names' own trades (three slots); one slot leaves trades not taken; AAPL's chart draws the book's trades on it - with one slot fewer than its own signals, said", async () => {
    const NAME = "a strategy over its universe: close above / below SMA 50 on a list of AAPL, MSFT, NVDA - the control, its slots after it, the words; the whole equals the slot book by hand from the three names' own trades (three slots); one slot leaves trades not taken; AAPL's chart draws the book's trades on it - with one slot fewer than its own signals, said";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 50, sres: "1D" });
      activeInds.push(s50); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab("close~s/1D") !== undefined && ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the row holds: " + [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(x => x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = !!v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s50.id)); set("buy.0", "exec", "next_open");
      await candle("sell.0.while.0", "close"); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(s50.id)); set("sell.0", "exec", "next_open");
      const spec1 = indSpec(d, 0, 10);                                                      // the rule on this chart alone
      set("rule", "universe", "sp500");
      const slotsUnfinished = ruleServer(d, 0, 10) === null && !!el("rule", "slots") && [...ed.querySelectorAll('[data-p="rule"]')].map(x => x.dataset.f).indexOf("slots") > [...ed.querySelectorAll('[data-p="rule"]')].map(x => x.dataset.f).indexOf("universe");   // THE SLOT (2026-10-24): asked after the universe, typed - unfinished until it is
      set("rule", "slots", "3");
      const kindOk = canon(ruleServer(d, 0, 10).universe) === canon({ kind: "sp500" }) && ruleServer(d, 0, 10).slots === 3 && !el("rule", "universeList") && ruleText(d).startsWith("on S&P 500 · up to 3 names, 1/3 each");
      set("rule", "universe", "list");
      const emptyUnfinished = ruleServer(d, 0, 10) === null && !!el("rule", "universeList");  // a list naming nothing is unfinished
      set("rule", "universeList", "AAPL, MSFT, NVDA, ZZZZQ");                                   // typed: the server names the holders; one no security holds
      const ids = [ID.AAPL, ID.MSFT, ID.NVDA];
      await until(() => d.universe && d.universe.list && d.universe.list.length === 3, 15000);
      const box = el("rule", "universeList"), unknownSaid = !!box && box.value.endsWith("ZZZZQ") && ed.textContent.includes("no security holds ZZZZQ now");   // the unknown name stays in the box and is said beside it
      const asWritten = canon(ruleServer(d, 0, 10).universe) === canon({ list: ids }) && ruleServer(d, 0, 10).slots === 3;
      const said = ruleText(d).startsWith("on a list: AAPL, MSFT, NVDA · up to 3 names, 1/3 each   ·   buy: ");
      const specU = indSpec(d, 0, 10);
      const cs = (await fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0").then(x => x.json())).candles;
      const t0 = cs[0].t, t1 = cs[cs.length - 1].t + 1;                                     // from the run's first candle: every book worth 1 there, so the whole is the plain mean
      const bt = (tk, spec) => fetch("/backtest?strategy=signal&W=21&t0=" + t0 + "&t1=" + t1 + "&res=1D&ticker=" + encodeURIComponent(tk) + "&spec=" + encodeURIComponent(spec) + "&col=" + encodeURIComponent(spec) + "&exec=open").then(x => x.json()).then(j => { if (j.error) { throw new Error(j.error); } return j.bt; });
      const [whole, ...singles] = await Promise.all([bt(ID.AAPL, specU), ...ids.map(tk => bt(tk, spec1))]);
      const chartOf = async sp => { const ri = await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&ind=" + encodeURIComponent(sp)).then(x => x.json()); return { err: ri.error || ((ri.meta || {})[sp] || {}).error || null, n: (ri.rects && ri.rects[sp] || []).filter(x => x.a >= 0).length, meta: (ri.meta || {})[sp] || {} }; };   // THE CHART DRAWS THE BOOK'S TRADES (2026-11-03): AAPL's chart with the universe strategy shows the trades the book took on AAPL - the same book the pane lists
      const ch3 = await chartOf(specU), legs3 = whole.legs.filter(L => L.ticker === ID.AAPL).length;
      const chartOk = !ch3.err && ch3.n === legs3 && ch3.meta.book === true && (ch3.meta.notes || []).some(x => x.startsWith("the book's trades on AAPL: " + legs3));
      const n = whole.eq.length, sameN = singles.every(s => s.eq.length === n);
      // (never more than the cash), marked at its close (the last known one), a part given back at its price; three names, one position each at a time, so no signal is ever skipped
      const closesOf = {};
      for (const tk of ids) { closesOf[tk] = (await fetch("/candles?ticker=" + encodeURIComponent(tk) + "&res=1D&eth=0").then(x => x.json())).candles.map(x => x.c); }
      const trades = [];
      singles.forEach((s, bi) => { for (const L of s.legs) { const parts = L.parts ? L.parts.map(p => ({ b: p.outIdx, p: p.price, share: p.share })) : (L.why === "open" ? [] : [{ b: L.outIdx, p: L.outPrice, share: 1 }]); trades.push({ key: ids[bi], a: L.inIdx, p0: L.inPrice, parts, bi }); } });
      trades.sort((x, y) => x.a - y.a || x.bi - y.bi);
      const hand = []; let cash = 1.0; const open_ = [];
      const hAt = (tr, k) => Math.max(0, 1 - tr.parts.filter(p => p.b <= k).reduce((a, p) => a + p.share, 0));
      const markOf = (tr, k) => { const cl = closesOf[tr.key]; for (let j = k; j >= tr.a; j--) { if (cl[j] != null) { return cl[j]; } } return tr.p0; };
      for (let k = 0; k < n; k++) {
        for (const tr of open_) { for (const p of tr.parts) { if (p.b === k) { cash += tr.e0 * p.share * (p.p / tr.p0); } } }
        for (let j = open_.length - 1; j >= 0; j--) { if (hAt(open_[j], k) <= 1e-12) { open_.splice(j, 1); } }
        const prev = k ? hand[k - 1] : 1.0;
        for (const tr of trades.filter(x => x.a === k)) { if (open_.length >= 3) { continue; } tr.e0 = Math.min(prev / 3, cash); cash -= tr.e0; open_.push(tr); }
        let pos = 0; for (const tr of open_) { pos += tr.e0 * hAt(tr, k) * (markOf(tr, k) / tr.p0); }
        hand.push(cash + pos);
      }
      let maxDiff = 0;
      for (let k = 0; k < n && sameN; k++) { maxDiff = Math.max(maxDiff, Math.abs(whole.eq[k] - hand[k])); }
      const legsSum = singles.reduce((a, s) => a + s.legs.length, 0), legsOk = whole.legs.length === legsSum && legsSum > 30;
      set("rule", "slots", "1");                                                              // ONE SLOT: a second name's signal while one is held finds no free slot
      const whole1 = await bt(ID.AAPL, indSpec(d, 0, 10));
      const oneSlot = whole1.legs.length < legsSum && (whole1.notes || []).some(x => /not taken/.test(x)) && whole1.legs.length > 10;
      const ch1 = await chartOf(indSpec(d, 0, 10)), legs1 = whole1.legs.filter(L => L.ticker === ID.AAPL).length;   // one slot: AAPL's chart shows the trades the book took on AAPL - fewer than AAPL's own signals, and says how many found no free slot
      const chartOne = !ch1.err && ch1.n === legs1 && legs1 < singles[0].legs.length && (ch1.meta.notes || []).some(x => /signals found no free slot/.test(x));
      set("rule", "slots", "3");
      const heldEnd = whole.held[n - 1], heldOk = heldEnd === null || (typeof heldEnd === "object" && Object.keys(heldEnd).every(k => ids.includes(k)));
      $("indType").value = "sma"; $("indType").dispatchEvent(new Event("change")); flush(); $("indPeriod").value = "20"; $("indOn").value = "tk:"; $("indOn").dispatchEvent(new Event("change")); flush(); $("indOnTk").value = "nvda";   // a typed ticker outside the page's own names, through the add button
      const nAdd = activeInds.length; $("indAdd").click();
      await until(() => activeInds.length > nAdd, 15000);
      const typedOn = activeInds[activeInds.length - 1].on === ID.NVDA; $("indOn").value = ""; $("indOn").dispatchEvent(new Event("change")); flush(); $("indOnTk").value = "";
      ok = slotsUnfinished && kindOk && emptyUnfinished && unknownSaid && asWritten && said && typedOn && sameN && n > 1000 && maxDiff < 1e-9 && legsOk && heldOk && chartOk && oneSlot && chartOne;
      note = "slots asked after the universe, unfinished until typed " + slotsUnfinished + " · kind " + kindOk + " · empty list unfinished " + emptyUnfinished + " · unknown said " + unknownSaid + " · as written " + asWritten + " · said " + said + " · a typed NVDA resolved through the add button " + typedOn + " · " + n + " candles, whole vs the slot book by hand max diff " + maxDiff.toExponential(1)
        + " · one slot: " + whole1.legs.length + " of " + legsSum + " trades taken, said " + oneSlot
        + " · legs " + whole.legs.length + " = " + singles.map(s => s.legs.length).join("+") + " " + legsOk + " · held at the end " + JSON.stringify(heldEnd) + " " + heldOk
        + " · AAPL's chart draws the book's trades on it: " + (ch3.err || ch3.n + " = the book's " + legs3) + " " + chartOk + " · with one slot " + (ch1.err || ch1.n + " = the book's " + legs1 + ", fewer than its own " + singles[0].legs.length) + " " + chartOne;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; }
    log(ok, NAME, note);
  });
  await step("the lifelong clusters as a strategy's universe: TRADES offers them - unfinished, and said, until the treemap names a clustering with a cadence; chosen, the rule trades every lifelong cluster of the treemap's clustering as it stands (universe, window, size, cadence) with the chart's averaging, its own averaging select after it, the slots after that, the words saying so", async () => {
    const NAME = "the lifelong clusters as a strategy's universe: TRADES offers them - unfinished, and said, until the treemap names a clustering with a cadence; chosen, the rule trades every lifelong cluster of the treemap's clustering as it stands (universe, window, size, cadence) with the chart's averaging, its own averaging select after it, the slots after that, the words saying so";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    const grpWas = $("mapGroup").value, onWas = $("cmCadOn").checked, cadWas = $("cmCad").value, avgWas = $("groupAvg").value, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; _dockOpen.map = true;
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" });
      activeInds.push(s50); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab("close~s/1D") !== undefined && ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000);
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s50.id)); set("buy.0", "exec", "next_open");
      await candle("sell.0.while.0", "close"); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(s50.id)); set("sell.0", "exec", "next_open");
      $("cmCadOn").checked = false; $("cmCadOn").dispatchEvent(new Event("input")); flush();
      set("rule", "universe", "lineages");
      set("rule", "slots", "3");
      const offered = [...el("rule", "universe").options].some(o => o.value === "lineages" && o.textContent === "the lifelong clusters");
      const unnamed = ruleServer(d, 0, 10) === null && ed.textContent.includes("set the treemap to lifelong clusters with a cadence");
      $("mapGroup").value = "life"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      const sizes = [...$("cmCad").options].map(o => o.value), cad = sizes[Math.min(sizes.length - 1, sizes.indexOf(paneRes("map")) + 1)];
      $("cmCadOn").checked = true; $("cmCadOn").dispatchEvent(new Event("input")); flush(); $("cmCad").value = cad; $("cmCad").dispatchEvent(new Event("input")); flush();
      $("groupAvg").value = "members"; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); flush();
      set("rule", "universe", ""); set("rule", "universe", "lineages"); set("rule", "slots", "3");   // chosen again: the treemap's clustering as it stands now
      const w = comoveWindow("map"), want = { lineages: { g: "cluster", set: $("mapUniverse").value, window: w.win, res: w.res, cadence: cad }, avg: "members" };
      const rs = ruleServer(d, 0, 10), fs = [...ed.querySelectorAll('[data-p="rule"]')].map(x => x.dataset.f);
      const chosen = !!rs && canon(rs.universe) === canon(want) && rs.slots === 3 && !!el("rule", "universeAvg") && el("rule", "universeAvg").value === "members"
        && fs.indexOf("universe") < fs.indexOf("universeAvg") && fs.indexOf("universeAvg") < fs.indexOf("slots");
      const words = ruleText(d).startsWith("on the lifelong clusters (") && ruleText(d).includes("up to 3 names, 1/3 each") && ed.textContent.includes("re-formed each");
      set("rule", "universeAvg", "hold");
      const rs2 = ruleServer(d, 0, 10), avgOwn = !!rs2 && rs2.universe.avg === "hold" && canon(rs2.universe.lineages) === canon(want.lineages) && $("groupAvg").value === "members";
      ok = offered && unnamed && chosen && words && avgOwn;
      note = "offered " + offered + " · without a cadence unfinished and said " + unnamed + " · chosen " + chosen + " " + JSON.stringify(rs && rs.universe) + " · words " + words + " (" + ruleText(d).slice(0, 120) + ") · its own averaging, the chart's untouched " + avgOwn;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas;
      $("groupAvg").value = avgWas; $("groupAvg").dispatchEvent(new Event("change", { bubbles: true })); $("cmCadOn").checked = onWas; $("cmCad").value = cadWas; $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint();
    }
    log(ok, NAME, note);
  });
  await step("a signal test on a group's chart: a plain chip is not offered and the box says why, the server refuses it in words; a strategy with its own universe runs as itself with no stock named, against the chosen benchmark", async () => {
    const NAME = "a signal test on a group's chart: a plain chip is not offered and the box says why, the server refuses it in words; a strategy with its own universe runs as itself with no stock named, against the chosen benchmark";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, panelWas = panelOpen, skWas = $("strategy").value, grpWas = $("mapGroup").value, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; _dockOpen.map = true; panelOpen = true;
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" }), cmf = chipOf({ key: "cmf", id: _indSeq++, color: pickIndColor(), period: 20 });
      activeInds.push(s50, cmf); flush();
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      await until(() => { paint(); const m = mapTree(); return !!(m && m.tree); }, 180000);
      const mT = mapTree();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab("close~s/1D") !== undefined && ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000); flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b2 => b2.dataset.act === act && b2.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s50.id)); set("buy.0", "exec", "next_open");
      await candle("sell.0.while.0", "close"); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(s50.id)); set("sell.0", "exec", "next_open");
      set("rule", "universe", "list"); set("rule", "universeList", "AAPL, MSFT, NVDA");
      await until(() => d.universe && d.universe.list && d.universe.list.length === 3, 15000); flush();
      set("rule", "slots", "3");
      _ruleEdId = null; flush();
      const nd = ownCircles(mT.tree)[0], tk = groupInstr(tickerOf(cluName(nd, mT.tree)), { kind: "cluster", set: mT.set, as_of: mT.b, window: mT.win, res: mT.res, node: nd.id, own: true, tree: mT.tree.key }, "clusters");
      selectedTicker = tk; paint();
      const opts = () => [...$("sigPick").options];
      await until(() => { paint(); return opts().some(o => o.disabled); }, 10000);
      const offers = opts().filter(o => o.value).map(o => +o.value), said = opts().some(o => o.disabled && /only a strategy with its own universe/.test(o.textContent));
      const plainGone = !offers.includes(cmf.id) && offers.includes(d.id);
      const cmfSpec = indSpec(cmf, 0, 10), BS = bktSlots();
      const refused = await fetch("/backtest?strategy=signal&W=21&t0=" + BS.starts[0] + "&t1=" + BS.ends[BS.n - 1] + "&res=" + bktRes() + "&ticker=" + encodeURIComponent(tk) + "&spec=" + encodeURIComponent(cmfSpec) + "&col=" + encodeURIComponent(cmfSpec) + "&exec=open").then(r => r.json());
      const words = /trades one stock/.test(refused.error || "") && !/no record/.test(refused.error || "");
      $("sigPick").value = String(d.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const noStock = !!signalCfg() && signalCfg().tk === "";
      const ran = await until(() => { paint(); const M = btModel.value; return M.state === "ready" || M.state === "failed"; }, 300000);
      const M = btModel.value, ready = ran && M.state === "ready";
      paint();
      const head = $("side").textContent, subject = /strategy/.test(head) && /a list:/.test(head) && !/no record/.test(head);
      const benchOk = $("benchPick").style.visibility !== "hidden" && $("chartLegend").textContent.includes(benchWord($("benchPick").value));
      const noNotOffered = ready && M.E.bt.legs.length > 0;
      const whole = ready && "the whole run" in M.E.bt.dd && /the whole run maxDD/.test($("ddBody").textContent) && /gross/.test($("sideGross").textContent) && /trades closed/.test($("stratCheck").textContent);   // the deepest fall of the run, its figures said gross, its count said closed
      ok = plainGone && said && words && noStock && ready && noNotOffered && subject && benchOk && whole;
      note = "on a group's chart the box offers the universe's strategy and not the chip " + plainGone + ", says why " + said + " · the server's words " + words + " (" + refused.error + ") · no stock named " + noStock + " · the run " + M.state + (M.err ? " " + M.err : "") + (ready ? " " + M.E.bt.legs.length + " trades" : "") + " · the pane names its universe " + subject + " · the chosen benchmark " + benchOk + " · the whole run's fall in the table, gross said, closed said " + whole;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      setStrategy("none"); if (skWas !== "none") { setStrategy(skWas); }
      activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; panelOpen = panelWas;
      $("mapGroup").value = grpWas; $("mapGroup").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); paint();
    }
    log(ok, NAME, note);
  });
  await step("a signed amount compares with zero: net flow 21 above 0 runs with no candle size asked, above 5 is refused in words", async () => {
    let ok = false, note = "";
    try {
      const mk = n => "rule:" + b64url(JSON.stringify({ buy: [{ while: [{ src: "sum:21(flow)", what: "above", obj: { num: n } }], exec: "next_open" }], sell: [{ while: [{ src: "sum:21(flow)", what: "below", obj: { num: 0 } }], exec: "next_open" }] }));
      const z = mk(0), f = mk(5), q = seriesQuery(ID.AAPL, "1D");
      const R = await fetch("/indicators?" + q + "&ind=" + [z, f].map(encodeURIComponent).join(",")).then(x => x.json());
      if (R.error) { throw new Error(R.error); }
      const zm = (R.meta || {})[z] || {}, fm = (R.meta || {})[f] || {}, trades = ((R.rects || {})[z] || []).length;
      ok = !zm.error && trades >= 5 && /no number converts/.test(fm.error || "") && !/ValueError/.test(fm.error || "");
      note = "above 0: " + (zm.error || trades + " trades") + " · above 5: " + fm.error;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, "a signed amount compares with zero: net flow 21 above 0 runs with no candle size asked, above 5 is refused in words", note);
  });
  await step("a rule with costs draws: its boxes the same trades as without, each net of the costs, the rule read past its suffix", async () => {
    const NAME = "a rule with costs draws: its boxes the same trades as without, each net of the costs, the rule read past its suffix";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true;
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: pickIndColor(), period: 50, sres: "1D" });
      activeInds.push(s50); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => ruleVocab("close~s/1D") !== undefined && ruleVocab(indSpec(s50, 0, 10)) !== undefined, 15000); flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b2 => b2.dataset.act === act && b2.dataset.p === p2).click(); flush(); };
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } e2.value = v; e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "obj", String(s50.id)); set("buy.0", "exec", "next_open");
      await candle("sell.0.while.0", "close"); set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "obj", String(s50.id)); set("sell.0", "exec", "next_open");
      _ruleEdId = null; flush();
      const plain = indSpec(d, 0, 10), netted = plain + "~c0.005/1/100/0", addr = seriesQuery(ID.AAPL, "1D");
      const R = await fetch("/indicators?" + addr + "&ind=" + [plain, netted].map(encodeURIComponent).join(",")).then(x => x.json());
      if (R.error) { throw new Error(R.error); }
      const A = (R.rects || {})[plain] || [], B = (R.rects || {})[netted] || [], err = ((R.meta || {})[netted] || {}).error;
      const same = A.length >= 5 && A.length === B.length && A.every((x, k) => x.a === B[k].a && x.b === B[k].b);
      const closed = A.map((x, k) => [x, B[k]]).filter(([x]) => x.why !== "open"), lower = closed.length >= 3 && closed.every(([x, y]) => y.pct < x.pct);
      ok = !err && same && lower;
      note = (err ? "refused: " + err + " · " : "") + A.length + " trades without costs, " + B.length + " with: the same trades " + same + ", every closed one net of its costs " + lower;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint();
    }
    log(ok, NAME, note);
  });
  await step("a pullback strategy built in the editor: three red candles on each of the last 3, the trailing stop since entry, the candles held - every trade where the served candles say, by hand", async () => {
    const NAME = "a pullback strategy built in the editor: three red candles on each of the last 3, the trailing stop since entry, the candles held - every trade where the served candles say, by hand";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      const s50 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 50, sres: "1D" }), atr = chipOf({ key: "atr", id: _indSeq++, color: "#ffb454", period: 14, sres: "1D" });
      activeInds.push(s50, atr); flush();
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id;
      await until(() => _subjects.kinds.name.parts.every(q => ruleVocab(q.key) !== undefined) && ["close~s/1D", "open~s/1D", "high~s/1D", "position:entry", "position:held~s/1D"].every(q => ruleVocab(q) !== undefined)
        && [s50, atr].every(x => ruleVocab(indSpec(x, 0, 10)) !== undefined), 15000);   // the candle is offered as an object once the server says what its parts measure
      flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f + " - the row holds: " + [...ed.querySelectorAll('[data-p="' + p2 + '"]')].map(x => x.dataset.f).join(" ")); } if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      const settle = async p2 => { await until(() => { const [o, k] = ruleEdAt(d, p2); return rowVocab(o[k]) !== undefined; }, 15000); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addc", "buy.0"); click("addc", "buy.0"); click("addl", "sell"); click("addl", "sell"); click("addl", "sell");
      const candle = async (p2, part) => { set(p2, "chip", "candle"); set(p2, "part", part); set(p2, "res", "1D"); await settle(p2); };
      await candle("buy.0.while.0", "close"); set("buy.0.while.0", "what", "below"); set("buy.0.while.0", "obj", "candle"); set("buy.0.while.0", "obj.part", "open"); set("buy.0.while.0", "obj.res", "1D");
      set("buy.0.while.0", "eachOn", true); set("buy.0.while.0", "each", "3");                                                   // three red candles: on each of the last 3
      await candle("buy.0.while.1", "close"); set("buy.0.while.1", "what", "above"); set("buy.0.while.1", "obj", String(s50.id));
      set("buy.0.while.2", "chip", String(s50.id)); set("buy.0.while.2", "what", "above"); set("buy.0.while.2", "obj", String(s50.id)); set("buy.0.while.2", "obj.offset", "-1");
      set("buy.0", "exec", "next_open");
      const vsEntry = async (p2, objPart, k) => {                                                                                 // the close below a price at entry + k x the ATR at entry
        await candle(p2, "close"); set(p2, "what", "below");
        if (objPart === "entry") { set(p2, "obj", "position"); }
        else { set(p2, "obj", "candle"); set(p2, "obj.part", "high"); set(p2, "obj.res", "1D"); set(p2, "obj.read", "highest"); set(p2, "obj.over", "since"); }
        set(p2, "obj.addOn", true); set(p2, "obj.addK", String(k)); set(p2, "obj.addChip", String(atr.id)); set(p2, "obj.add.read", "entry");
      };
      await vsEntry("sell.0.while.0", "entry", -2); set("sell.0", "exec", "next_open");
      await vsEntry("sell.1.while.0", "high", -2.5); set("sell.1", "exec", "next_open");                                         // the trailing stop: the highest high since entry - 2.5 x the ATR at entry
      set("sell.2.while.0", "chip", "position"); set("sell.2.while.0", "part", "held"); set("sell.2.while.0", "res", "1D"); await settle("sell.2.while.0");
      set("sell.2.while.0", "what", "below"); set("sell.2.while.0", "num", "10"); set("sell.2.while.0", "not", true); set("sell.2", "exec", "next_open");
      const S50 = indSpec(s50, 0, 10), A = indSpec(atr, 0, 10), atE = k => ({ k, src: A, at: "entry" });
      const want = { buy: [{ exec: "next_open", while: [{ src: "close~s/1D", what: "below", obj: { src: "open~s/1D" }, each: 3 }, { src: "close~s/1D", what: "above", obj: { src: S50 } }, { src: S50, what: "above", obj: { src: S50, offset: -1 } }] }],
        sell: [{ exec: "next_open", while: [{ src: "close~s/1D", what: "below", obj: { src: "position:entry", add: atE(-2) } }] },
               { exec: "next_open", while: [{ src: "close~s/1D", what: "below", obj: { src: "high~s/1D", take: "highest", since: "entry", add: atE(-2.5) } }] },
               { exec: "next_open", while: [{ src: "position:held~s/1D", what: "below", obj: { num: 10 }, not: true }] }] };
      const asWritten = canon(ruleServer(d, 0, 10)) === canon(want);
      const txt = ruleText(d), said = txt.includes("close · 1 day is below open · 1 day · on each of the last 3 candles") && txt.includes("high · 1 day · the highest since entry + -2.5 \u00d7 " + ruleLabel(atr) + " · at entry")
        && txt.includes("not the position's candles held · 1 day is below 10");
      const spec = indSpec(d, 0, 10), q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0";
      const [r, cj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + [spec, S50, A].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + q).then(x => x.json())]);
      const err = r.error || ((r.meta || {})[spec] || {}).error || null;
      if (err) { throw new Error(err); }
      const cs = cj.candles, O = cs.map(x => x.o), C = cs.map(x => x.c), H = cs.map(x => x.h), sm = r.cols[S50], at = r.cols[A];
      const settled = cs.findLastIndex(x => !x.forming), red = k => C[k] < O[k], hand = [];
      for (let k = 2; k + 1 <= settled; k++) {                // bought at the open after a close where three red candles end above a rising SMA 50
        if (!(red(k) && red(k - 1) && red(k - 2) && sm[k] != null && sm[k - 1] != null && C[k] > sm[k] && sm[k] > sm[k - 1])) { continue; }
        const a = k + 1, p0 = O[a], aE = at[k];               // the ATR at entry: as known at the close that decided the buy
        let hh = -Infinity, j = a, out = null;
        for (; j <= settled; j++) {
          hh = Math.max(hh, H[j]);                            // the highest high since entry: from the candle the buy filled in
          if (C[j] < p0 - 2 * aE || C[j] < hh - 2.5 * aE || j - a + 1 >= 10) { out = j + 1; break; }
        }
        if (out == null || out > settled) { break; }
        hand.push(a + ">" + out); k = out - 1;                // flat from the exit's open: the next decision at that candle's close
      }
      const got = ((r.rects || {})[spec] || []).filter(x => x.why !== "open").map(x => x.a + ">" + x.b);
      const same = got.length >= 3 && got.join() === hand.join();
      ok = asWritten && said && same;
      note = "the rows as written=" + asWritten + " | the words say each, since entry, the candles held=" + said + " | " + got.length + " trades, each where the served candles say by hand=" + same + (same ? "" : " (" + tradeDiff(got, hand, cs) + ")");   // a failure's evidence is never cut: where the two lists part
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  // chart it brings the indicators its rows read - reusing one the chart already has - and its lines rebuild exactly; the badge says its
  // name, an edit marks it edited until saved again; a taken name reads "replace"; delete removes it and the chip stays, unnamed
  await step("saved strategies: saved by name from the editor and listed in name order; added to a chart it reuses the indicators there, rebuilds its lines exactly, says its name, is marked edited until saved again; a taken name reads replace; delete removes it", async () => {
    const NAME = "saved strategies: saved by name from the editor and listed in name order; added to a chart it reuses the indicators there, rebuilds its lines exactly, says its name, is marked edited until saved again; a taken name reads replace; delete removes it";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker, nm1 = "suite zz saved", nm0 = "suite aa saved";
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      await until(() => _life != null, 15000);
      const r2 = chipOf({ key: "rsi", id: _indSeq++, color: "#ffb454", period: 2, sres: "1D" }), s200 = chipOf({ key: "sma", id: _indSeq++, color: "#7ad1ff", period: 200, sres: "1D" });
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: "#ff4dd2",
        rule: { buy: [{ when: null, while: [{ chip: r2.id, what: "below", obj: { num: 5 }, not: false }, { chip: "candle", part: "close", res: "1D", what: "above", obj: { chip: s200.id }, not: false }, { chip: "candle", part: "close", res: "1D", what: "above", obj: { num: 5 }, not: false, each: 3 },
                                    { chip: "candle", part: "volume", res: "1D", what: "above", obj: { chip: "candle", part: "volume", res: "1D", offset: -1, take: "highest", n: 2, add: { k: 0.15, chip: "candle", part: "volume", res: "1D", offset: -1 } }, not: false }] }],   // the 2026-10-18 forms round-trip: on each of the last 3, the highest of the last 2 ending 1 back, + k x line
                sell: [{ when: null, while: [{ chip: r2.id, what: "above", obj: { num: 70 }, not: false }] }] } }), "next_open", "next_open");
      activeInds.push(r2, s200, d); flush(); _ruleEdId = d.id; flush();
      const ed = $("ruleEd"), box = () => ed.querySelector('[data-f="savename"]'), btn = act => ed.querySelector('button[data-act="' + act + '"]');
      const type = v => { box().value = v; box().dispatchEvent(new Event("input", { bubbles: true })); flush(); };
      type(nm1); btn("save").click(); await until(() => nm1 in _savedStrats && d.saved === nm1, 15000);
      const sr0 = canon(ruleServer(d, 0, 10)), firstSaved = d.saved === nm1;
      type(nm0); const freshSays = btn("save").textContent === "save"; btn("save").click(); await until(() => nm0 in _savedStrats && d.saved === nm0, 15000);
      type(nm1); const takenSays = btn("save").textContent === "replace";
      const group = [...$("indType").querySelectorAll('optgroup[label="saved"] option')].map(o => o.textContent);
      const ordered = group.join("|") === Object.keys(_savedStrats).join("|") && group.indexOf(nm0) >= 0 && group.indexOf(nm0) < group.indexOf(nm1);
      activeInds.splice(activeInds.indexOf(d), 1); activeInds.splice(activeInds.indexOf(s200), 1); _ruleEdId = null; flush();   // the chart keeps RSI 2; SMA 200 gone
      $("indType").value = "saved:" + nm1; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d2 = activeInds[activeInds.length - 1];
      const nRsi = activeInds.filter(x => x.key !== "rule" && indSpec(x, 0, 10) === indSpec(r2, 0, 10)).length, nSma = activeInds.filter(x => x.key !== "rule" && indSpec(x, 0, 10) === "sma:200~s/1D").length;
      const rebuilt = d2.key === "rule" && d2.saved === nm1 && canon(ruleServer(d2, 0, 10)) === sr0 && nRsi === 1 && nSma === 1;
      const named = indLabel(d2).startsWith("strategy · " + nm1) && !savedEdited(d2);
      d2.rule.buy[0].while[0].obj.num = 4; flush();
      const edited = savedEdited(d2) && indLabel(d2).startsWith("strategy · " + nm1 + " · edited");
      _ruleEdId = d2.id; flush(); btn("save").click(); await until(() => !savedEdited(d2) && _savedStrats[nm1] && _savedStrats[nm1].rule.buy[0].while[0].obj.num === 4, 15000);
      const savedAgain = !savedEdited(d2);
      btn("delsaved").click(); await until(() => !(nm1 in _savedStrats), 15000);
      const deleted = !(nm1 in _savedStrats) && activeInds.includes(d2) && !d2.saved && ![...$("indType").options].some(o => o.value === "saved:" + nm1);
      ok = firstSaved && freshSays && takenSays && ordered && rebuilt && named && edited && savedAgain && deleted;
      note = "saved=" + firstSaved + " | a new name says save=" + freshSays + ", a taken one replace=" + takenSays + " | listed in name order=" + ordered + " (" + group.join(", ") + ") | added: the lines rebuilt exactly, RSI 2 reused (" + nRsi + "), SMA 200 brought back (" + nSma + ")=" + rebuilt + " | its badge says its name=" + named + " (" + indLabel(d2).slice(0, 60) + ") | an edit marks it edited=" + edited + " | saved again=" + savedAgain + " | deleted, the chip stays unnamed=" + deleted;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally {
      for (const n of [nm0, nm1]) { if (n in _savedStrats) { await fetch("/saved?do=delete&name=" + encodeURIComponent(n), { method: "POST" }).catch(() => {}); } }
      await savedLoad();
      activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush();
    }
    log(ok, NAME, note);
  });

  // least 5 candles of 1 day" - and every closed trade the engine makes is sold at the open after its fifth close
  await step("the position's candles held: offered in a sell line only; a sell line held at least 5 candles of 1 day (not below 5) sells every trade at the open after its fifth close", async () => {
    const NAME = "the position's candles held: offered in a sell line only; a sell line held at least 5 candles of 1 day (not below 5) sells every trade at the open after its fifth close";
    const n0 = activeInds.length, typeWas = $("indType").value, edWas = _ruleEdId, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      selectedTicker = ID.AAPL; _dockOpen.chart = true; 
      $("indType").value = "rule"; $("indType").dispatchEvent(new Event("change")); flush(); $("indAdd").click();
      const d = activeInds[activeInds.length - 1], ed = $("ruleEd"); _ruleEdId = d.id; flush();
      await until(() => ruleVocab("close") !== undefined, 15000); flush();
      const el = (p2, f) => ed.querySelector('[data-p="' + p2 + '"]' + (f ? '[data-f="' + f + '"]' : ""));
      const click = (act, p2) => { [...ed.querySelectorAll("button")].find(b => b.dataset.act === act && b.dataset.p === p2).click(); flush(); };   // the editor is drawn at the frame: let it happen
      const set = (p2, f, v) => { const e2 = el(p2, f); if (!e2) { throw new Error("no control " + p2 + " " + f); } if (e2.type === "checkbox") { e2.checked = v; } else { e2.value = v; } e2.dispatchEvent(new Event("change", { bubbles: true })); flush(); };
      while (d.rule.buy.length) { click("dell", "buy.0"); }
      while (d.rule.sell.length) { click("dell", "sell.0"); }
      click("addl", "buy"); click("addl", "sell");
      const posOpt = p2 => [...el(p2, "chip").options].find(o => o.value === "position");
      const greyedInBuy = posOpt("buy.0.while.0").disabled && !posOpt("sell.0.while.0").disabled;   // the position is a sell line's: a buy is decided while nothing is held
      set("buy.0.while.0", "chip", "candle"); set("buy.0.while.0", "part", "close"); set("buy.0.while.0", "res", "1D");
      await until(() => rowVocab(d.rule.buy[0].while[0]) !== undefined, 15000); flush();
      set("buy.0.while.0", "what", "above"); set("buy.0.while.0", "num", "0");
      set("sell.0.while.0", "chip", "position"); set("sell.0.while.0", "part", "held"); set("sell.0.while.0", "res", "1D");
      await until(() => rowVocab(d.rule.sell[0].while[0]) !== undefined, 15000); flush();
      set("sell.0.while.0", "what", "below"); set("sell.0.while.0", "num", "5"); set("sell.0.while.0", "not", true);
      execUI(set, d, "next_open", "next_open");
      const text = ruleText(d), said = text.includes("not the position's candles held · " + sizeWords("1D") + " is below 5");
      const spec = indSpec(d, 0, 10);
      const r = spec ? await fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&t0=" + (_life[1] - 200 * 86400000) + "&ind=" + encodeURIComponent(spec)).then(x => x.json()) : {};
      const err = r.error || ((r.meta || {})[spec] || {}).error || null, R0 = ((r.rects || {})[spec] || []).filter(x => x.why !== "open"), R = R0.filter(x => x.a > 0);   // closed trades bought inside the window (one bought before it is drawn from the window's first candle)
      const fifth = R.length >= 3 && R.every(x => x.b - x.a === 5);
      ok = greyedInBuy && said && !err && fifth;
      note = "the position offered in a sell line only=" + greyedInBuy + " | the rule says it=" + said + " | " + (err || R.length + " closed trades, each sold the open after its fifth close=" + fifth + " (" + R.slice(0, 4).map(x => x.b - x.a).join(",") + "; the first drawn from candle " + (R0[0] ? R0[0].a : "-") + ")");
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); _ruleEdId = edWas; flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, NAME, note);
  });

  // by hand from the chart's candles; a rule reads it against a number
  await step("IBS through the add row: drawn in its own pane, its values (close - low) / (high - low) of the chart's own candles by hand, none where a candle has no range; a rule reads it against a number", async () => {
    const NAME = "IBS through the add row: drawn in its own pane, its values (close - low) / (high - low) of the chart's own candles by hand, none where a candle has no range; a rule reads it against a number";
    const n0 = activeInds.length, typeWas = $("indType").value, tkWas = selectedTicker, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); await settled();
      $("indType").value = "ibs"; $("indType").dispatchEvent(new Event("change")); flush(); $("indOn").value = ""; $("indAdd").click();
      const d = activeInds[activeInds.length - 1], spec = indSpec(d, 0, 10);
      const noParam = $("indPeriod").style.display === "none";
      const texts = el => [...el.querySelectorAll("text")].map(x => (x.childNodes[0] && x.childNodes[0].nodeValue) || "");
      const drawn = await until(() => { paint(); return [...document.querySelectorAll("svg")].some(g => g.id !== "priceChart" && texts(g).some(x => x.startsWith(indLabel(d)))); }, 30000);
      const q = "ticker=" + encodeURIComponent(ID.AAPL) + "&res=1D&eth=0&t0=" + (_life[1] - 300 * 86400000);
      const [r, cj] = await Promise.all([fetch("/indicators?" + q + "&ind=" + encodeURIComponent(spec)).then(x => x.json()), fetch("/candles?" + q).then(x => x.json())]);
      const col = r.cols[spec], cs = cj.candles, hand = cs.map(c => (c.h != null && c.l != null && c.h > c.l) ? (c.c - c.l) / (c.h - c.l) : null);
      const valsOk = col.length === cs.length && col.every((v, i) => (v == null && hand[i] == null) || (v != null && hand[i] != null && Math.abs(v - hand[i]) < 1e-9)) && col.some(v => v != null);
      const v = await fetch("/vocab?s=" + encodeURIComponent(spec) + "&chart=" + encodeURIComponent(ID.AAPL)).then(x => x.json());
      const words = v.words || v, level = words.family === "line" && (words.when || []).some(w => w[0] === "cross_up" && /number/.test(w[2] || ""));
      ok = spec === "ibs" && noParam && drawn && valsOk && level;
      note = "spec " + spec + ", no parameter box=" + noParam + " | drawn in its own pane=" + drawn + " | served = (close - low) / (high - low) of the chart's candles=" + valsOk + " | a level against a number=" + level;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " · " + note; }
    finally { activeInds.splice(n0); flush(); $("indType").value = typeWas; $("indType").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, NAME, note);
  });

  // a click on its legend entry turns it on and the request appears
  await step("volume pane: the effort highlight is off by default - no request; a click on its legend entry turns it on and the request appears", async () => {
    const NAME = "volume pane: the effort highlight is off by default - no request; a click on its legend entry turns it on and the request appears";
    const was = $("volEffort").checked, tkWas = selectedTicker, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    const reqs = () => Object.keys(_indS.map).filter(k => (k.includes("effort:") || k.includes("effpct:")) && k.includes("AAPL")).length;
    const leg = () => [...$("volChart").querySelectorAll("text")].find(t => /^[☐☑] effort/.test(t.textContent));
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      for (const k of Object.keys(_indS.map)) { if ((k.includes("effort:") || k.includes("effpct:")) && k.includes("AAPL")) { delete _indS.map[k]; } }
      $("volEffort").checked = false; $("volEffort").dispatchEvent(new Event("change")); paint();
      await settled(); paint();                                              // AAPL's chart drawn, its volume pane with it
      await until(() => !!leg(), 15000); paint();
      if (!leg()) { throw new Error("no effort entry on the volume legend: " + [...$("volChart").querySelectorAll("text")].map(t => (t.childNodes[0] && t.childNodes[0].nodeValue) || "").filter(Boolean).slice(0, 6).join(" | ")); }
      const offReqs = reqs(), legOff = leg() ? leg().textContent : "";
      leg().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      await until(() => reqs() >= 1 && !!leg() && /^☑/.test(leg().textContent), 15000);
      const onReqs = reqs(), legOn = leg() ? leg().textContent : "";
      ok = offReqs === 0 && /^☐ effort/.test(legOff) && $("volEffort").checked && onReqs >= 1 && /^☑ effort/.test(legOn);
      note = "off: " + offReqs + " effort requests, legend '" + legOff + "' · after the legend click: " + onReqs + " request(s), legend '" + legOn + "'";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("volEffort").checked = was; $("volEffort").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, NAME, note);
  });

  await step("signal test: a swing reader brings its own fills - the fill box is not conjured for it, the request says close, and it stays for a chip that has no fill of its own", async () => {
    const n0 = activeInds.length, sigWas = signalIndId, tkWas = selectedTicker, skWas = $("strategy").value, dockWas = { ..._dockOpen };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; paint();   // the chart on AAPL: the test's stock is what the chart shows when the test starts (its own state, 89bc253) - a request exists for a STARTED test only
      const rd = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting", stop: "replaced" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig", stop: { kind: "trail", unit: "wig", k: 2 } });
      const md = chipOf({ key: "macd", id: _indSeq++, color: pickIndColor(), mode: "classic" });
      activeInds.push(rd, md); flush();
      signalIndId = rd.id; $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the select starts the test: its stock is the chart's, its request the reader's
      flush(); const cfgR = signalCfg(); const hiddenR = $("sigExec").style.display === "none";
      const sideHidR = $("sigSide").style.display === "none" && cfgR && cfgR.side === "";
      signalIndId = md.id; flush(); const cfgM = signalCfg(); const shownM = $("sigExec").style.display !== "none";
      const sideWas = signalSide, sideShown = $("sigSide").style.display !== "none" && $("sigSide").value === signalSide && cfgM && cfgM.side === signalSide;
      const sides = ["short", "both", "long"].map(v => { signalSide = v; const c = signalCfg(); return c && c.side === v && _btS.url(...btArgs("signal", 21, 0, 10, "1D")).includes("&side=" + v); });
      signalSide = sideWas;
      ok = hiddenR && cfgR && cfgR.ex === "close" && /^swturnwigtrailwig:2,2~/.test(cfgR.spec) && shownM && cfgM && cfgM.ex === signalExec && sideHidR && sideShown && sides.every(Boolean);
      note = "side: hidden for the reader=" + sideHidR + ", shown for MACD=" + sideShown + ", each side reaches the request=" + sides.join("/") + " | ";
      const note0 = note;
      note = note0 + "reader: box hidden=" + hiddenR + ", ex=" + (cfgR && cfgR.ex) + ", spec " + (cfgR && cfgR.spec) + " · MACD: box shown=" + shownM + ", ex=" + (cfgM && cfgM.ex);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); activeInds.splice(n0); signalIndId = sigWas; selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "signal test: a swing reader brings its own fills - the fill box is not conjured for it, the request says close, and it stays for a chip that has no fill of its own", note);
  });

  // the bars their size, the backtest window and the scrubber untouched, the list's scroll kept, no selected state, ⟨ returns.
  // 2026-08: the pin is the CHART state, the strategy is the PANEL state): the real x on the tested chip, and the picker set to none,
  // end the test and leave the charted stock where it was.
  await step("signal test: removing its chip, or picking no signal, ends the test and keeps the chart and its stock", async () => {
    const n0 = activeInds.length, tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      const rd = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(rd); flush();
      $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); signalIndId = rd.id; paint();
      const idx = activeInds.indexOf(rd);
      click(document.querySelector("#indChips .cx[data-idx=\"" + idx + "\"]"));   // the real x on the tested chip
      const a1 = selectedTicker === ID.AAPL && _dockOpen.chart === true && $("strategy").value === "none" && signalIndId === null && !activeInds.includes(rd);
      const rd2 = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(rd2); flush();
      $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); signalIndId = rd2.id; paint();
      $("sigPick").value = ""; $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the picker set to none
      const a2 = selectedTicker === ID.AAPL && _dockOpen.chart === true && $("strategy").value === "none" && signalIndId === null;
      ok = a1 && a2;
      note = "x on the tested chip: stock kept=" + (selectedTicker === ID.AAPL) + ", chart open=" + _dockOpen.chart + ", strategy none=" + ($("strategy").value === "none") + " · picker to none: " + a2;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); signalIndId = sigWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "signal test: removing its chip, or picking no signal, ends the test and keeps the chart and its stock", note);
  });

  await step("signal test takes its chip: picking a shown reader chip hides it (kept, faded) and the trades chip is on; picking another chip shows the first again and hides the second; picking none shows it again; closing the strategy pane brings the chip back and its trades row, reopening takes it again", async () => {
    const n0 = activeInds.length, tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId, panelWas = panelOpen;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL; panelOpen = true;
      const r1 = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" }), r2 = chipOf({ key: "swbreak", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(r1, r2); flush();
      $("sigPick").value = String(r1.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const a1 = r1.hide === true && r2.hide !== true && $("strategy").value === "signal" && signalIndId === r1.id && activeInds.some(x => x.key === "trades" && x.auto && !x.hide);
      panelOpen = false; sigHideApply();
      const closed = r1.hide !== true && r1.sigHid == null && signalIndId === r1.id && tradesLayer({ n: 5, c: [1, 2, 3, 4, 5] }, [{ inIdx: 0, outIdx: 1 }], []) === null;
      panelOpen = true; sigHideApply();                               // reopened: taken again
      const reopened = r1.hide === true && r1.sigHid === true;
      $("sigPick").value = String(r2.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const a2 = r1.hide !== true && r2.hide === true && signalIndId === r2.id && activeInds.some(x => x.key === "trades" && x.auto);
      $("sigPick").value = ""; $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const a3 = r1.hide !== true && r2.hide !== true && signalIndId === null && $("strategy").value === "none";
      ok = a1 && closed && reopened && a2 && a3;
      note = "pick the turn: hidden=" + (r1.hide === true) + ", trades on=" + activeInds.some(x => x.key === "trades" && x.auto && !x.hide) + " · pane closed: chip back and no trades layer=" + closed + ", reopened: taken again=" + reopened + " · pick the break: turn back=" + (r1.hide !== true) + ", break hidden=" + (r2.hide === true) + " · none: both shown=" + a3;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); signalIndId = sigWas; panelOpen = panelWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "signal test takes its chip: picking a shown reader chip hides it (kept, faded) and the trades chip is on; picking another chip shows the first again and hides the second; picking none shows it again; closing the strategy pane brings the chip back and its trades row, reopening takes it again", note);
  });

  // trades chip was made by the select alone; now the select, the picker and the tested chip x all sync the strategy auto chips.
  await step("strategy: one path for every change - the Signal test entered through the picker brings the trades chip, the tested chip x ends the test and takes it, a new pick brings it back", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId;
    const tradesChip = () => activeInds.some(d => d.key === "trades" && d.auto);
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const rd = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(rd); flush();
      $("sigPick").value = String(rd.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the picker enters the Signal test
      const a1 = $("strategy").value === "signal" && signalIndId === rd.id && tradesChip();
      const idx = activeInds.indexOf(rd);
      click(document.querySelector("#indChips .cx[data-idx=\"" + idx + "\"]"));   // the real x on the tested chip ends the test
      const a2 = $("strategy").value === "none" && signalIndId === null && !tradesChip() && selectedTicker === ID.AAPL;
      const rd2 = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(rd2); flush();
      $("sigPick").value = String(rd2.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();   // a new pick brings the trades chip back
      const a3 = $("strategy").value === "signal" && signalIndId === rd2.id && tradesChip();
      ok = a1 && a2 && a3;
      note = "picker enters: trades chip=" + a1 + " · x on the tested chip: test ended, chip gone, stock kept=" + a2 + " · new pick: chip back=" + a3;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); signalIndId = sigWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "strategy: one path for every change - the Signal test entered through the picker brings the trades chip, the tested chip x ends the test and takes it, a new pick brings it back", note);
  });

  // trades are the chart's own run of the same rule - the same engine call, held equal here trade for trade
  await step("signal test: the buy / sell rules are offered in the picker; picked, the test runs them with no fill or side choice of its own, and its trades are the chart's trades of the same rule, entry and exit day and price", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change")); flush();   // the test runs at the chart's candle size (an earlier step leaves weekly): daily here, held to the chart's daily trades
      $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();
      const sw = chipOf({ key: "swings", input: "hl", id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: { chip: sw.id, what: "upturn", obj: null }, while: [] }], sell: [{ when: { chip: sw.id, what: "breakdown", obj: null }, while: [] }] } }), "next_open", "next_open");
      activeInds.push(sw, d); flush();
      const listed = [...$("sigPick").options].some(o => o.value === String(d.id));
      $("sigPick").value = String(d.id); $("sigPick").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the picker enters the Signal test
      const entered = $("strategy").value === "signal" && signalIndId === d.id && _sigStock === ID.AAPL && $("sigExec").style.display === "none";
      const D = _slots[slotKey("1D")], a = D.starts[D.n - 400], b = D.ends[D.n - 1], cfg = signalCfg();   // the window: the last 400 one-day slots, two moments
      const specOk = !!cfg && cfg.res === $("stockInterval").value && specExec(cfg.spec) === "next_open/next_open";
      const win = "&res=1D&t0=" + a + "&t1=" + b;
      const [bt, ch, cs] = await Promise.all([fetch(_btS.url(...btArgs("signal", 21, a, b, "1D"))).then(r => r.json()), fetch("/indicators?ticker=" + encodeURIComponent(ID.AAPL) + win + "&ind=" + encodeURIComponent(cfg.spec)).then(r => r.json()), fetch("/candles?ticker=" + encodeURIComponent(ID.AAPL) + win).then(r => r.json())]);
      if (bt.error || ch.error || cs.error) { throw new Error(bt.error || ch.error || cs.error); }
      const C = cs.candles;                                                       // the chart's candles over the window: a rect's bar -> the candle's moment
      const at = t => C.findIndex(c => c.t <= t && t < c.tEnd);
      const legs = bt.bt.legs.filter(x => x.inT >= C[0].tEnd && x.why !== "open").map(x => at(x.inT) + "|" + at(x.outT) + "|" + x.inPrice.toFixed(6) + "|" + x.outPrice.toFixed(6));   // THE CLOSED TRADES begun inside the window: an open trade is no fill - the test marks it at the window's last candle, the chart draws it to the last settled one, and the two ends part once the newest day is in the data (2026-10-14) - each side says "open" itself
      const rects = ch.rects[cfg.spec].filter(x => x.a > 0 && x.why !== "open").map(x => x.a + "|" + x.b + "|" + x.p0.toFixed(6) + "|" + x.p1.toFixed(6));
      const same = legs.length > 3 && legs.join() === rects.join();   // trades begun inside the window and closed (one held into the window is booked at its first day by the test)
      ok = listed && entered && specOk && same;
      note = "offered in the picker=" + listed + " · picked: the test runs it on AAPL with no fill/side box=" + entered + " · at the test's own size, its spec stating next open both=" + specOk + " (" + (cfg ? cfg.res : "-") + ")" + " · the last 400 days: " + legs.length + " test trades, " + rects.length + " chart trades, each fill in its box's candle at the same price=" + same + (same ? "" : " (first apart: test " + (legs.find((x, i) => x !== rects[i]) || "-") + " · chart " + (rects.find((x, i) => x !== legs[i]) || "-") + ")");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); signalIndId = sigWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); setView(viewWas, true); flush(); }
    log(ok, "signal test: the buy / sell rules are offered in the picker; picked, the test runs them with no fill or side choice, and its trades are the chart's trades of the same rule", note);
  });

  // request, the readout and the chart's follow read it - never the chart's pin at request time.
  await step("signal test: its stock is its own - taken from the chart when the test starts, kept when the chart closes and shown again when it reopens, moved by a pin while the test runs, dropped when the test ends", async () => {
    const back = await stage({ chart: ID.AAPL, panels: ["strategy"] });   // the step's own stage (self-contained)
    try {
      const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId, sigStockWas = _sigStock;
      let ok = false, note = "";
      try {
        _dockOpen.chart = true; selectedTicker = ID.AAPL; paint();
        const rd = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
        activeInds.push(rd); flush(); signalIndId = rd.id;
        $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the SELECT starts the test: its stock is the chart's
        const a1 = _sigStock === ID.AAPL && signalCfg() && signalCfg().tk === ID.AAPL && /AAPL/.test($("sideHead").textContent);
        click($("dockChart"));                                                    // the real chart-close control: the pin goes, the test keeps its stock
        const a2 = selectedTicker === null && _sigStock === ID.AAPL && signalCfg() && signalCfg().tk === ID.AAPL && /AAPL/.test($("sideHead").textContent);
        click($("dockChart")); paint();                                            // reopened: the chart follows the test's stock
        const a3 = _dockOpen.chart && selectedTicker === null && _shownStock === ID.AAPL;
        selectedTicker = ID.MSFT; paint();                          // a pin while the test runs = test this
        const a4 = _sigStock === ID.MSFT && signalCfg().tk === ID.MSFT;
        $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // the test ends: its stock goes
        const a5 = _sigStock === null && signalIndId === null;
        ok = a1 && a2 && a3 && a4 && a5;
        note = "select starts on the chart's stock=" + a1 + " · chart closed, stock kept=" + a2 + " · reopened, chart follows it=" + a3 + " · a pin moves it=" + a4 + " · ended, dropped=" + a5;
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { activeInds = keep.slice(); signalIndId = sigWas; _sigStock = sigStockWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
      log(ok, "signal test: its stock is its own - taken from the chart when the test starts, kept when the chart closes and shown again when it reopens, moved by a pin while the test runs, dropped when the test ends", note);
    } finally { back(); }
  });

  await step("trade row click: the chart moves to the trade at the current span and bar size; the backtest window, the scrubber, the list's scroll stay; no back button; the ⟨ button returns", async () => {
    const sc = $("sideTrades"), wasSk = $("strategy").value, wasList = _panelList, wasRight = dockActiveWith("strategy"), tkWas = selectedTicker, chartWas = _dockOpen.chart;
    let ok = false, note = "";
    try {
      if (!panelOpen) { click($("dockStrat")); }
      if (!_dockOpen.chart || !selectedTicker) { _dockOpen.chart = true; selectedTicker = ID.AAPL; paint(); }   // a chart open at its span: the click moves ITS window (alone, the step began with no chart and no span to keep)
      setView({ res: "1D" }, true); paint();                      // the pane runs at the chart's candle size: net flow fits the machine at 1-day candles
      $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush();   // a single-name strategy: its list IS the trades (in -> out rows); a basket's list is its holdings or its ledger (event rows), never trade rows
      _panelList = "trades"; _dockFocusPanel = "strategy"; paint();
      await until(() => document.querySelectorAll("#tradesList .trow[data-t0]").length > 3, 60000);
      const rows = [...document.querySelectorAll("#tradesList .trow[data-t0]")], row = rows[rows.length - 1];
      const a0 = $("bktStart").value, b0 = $("bktEnd").value, s0 = $("slider").value, res0 = $("stockInterval").value, span0 = slots(), navTop0 = _navBack[_navBack.length - 1], vBefore = JSON.stringify(view);
      sc.scrollTop = 200; const sc0 = sc.scrollTop;
      row.dispatchEvent(new MouseEvent("click", { bubbles: true })); paint();
      await until(() => JSON.stringify(view) !== vBefore, 15000); await settled();
      const dm = (+row.dataset.t0 + +row.dataset.t1) / 2, span1 = slots(), M = drawnMidMs();   // the trade's middle moment (its legs' candles carry their moments)
      const centred = view.a <= dm && dm <= (view.b === "live" ? Date.now() : view.b) && Math.abs(M - dm) <= 4 * 86400e3;   // the trade's middle moment at the window's middle, within a few days
      const untouched = $("bktStart").value === a0 && $("bktEnd").value === b0 && $("slider").value === s0 && $("stockInterval").value === res0 && span1 === span0;
      const noBtn = !document.getElementById("zoomBack"), scrollKept = sc.scrollTop === sc0, navGrew = _navBack.length > 0 && JSON.stringify(_navBack[_navBack.length - 1].v) === vBefore;   // the back button holds the view before the click (an entry equal to the top is not pushed twice: the stack's top may be it already)
      ok = centred && untouched && noBtn && scrollKept && navGrew && selectedTicker === row.dataset.tk;
      note = "trade " + row.dataset.tk + " " + nyLabel(+row.dataset.t0) + " -> " + nyLabel(+row.dataset.t1) + ": centred=" + centred + " · slots " + span0 + " -> " + span1 + ", bars " + res0 + " -> " + $("stockInterval").value + " · untouched=" + untouched + " · no zoom-back button=" + noBtn + " · list scroll kept=" + scrollKept + " · nav grew=" + navGrew;
      if (navGrew) { navBack(); }
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { _panelList = wasList; $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); if (wasRight) { _dockFocusPanel = wasRight; } selectedTicker = tkWas; _dockOpen.chart = chartWas; paint(); }
    log(ok, "trade row click: the chart moves to the trade at the current span and bar size; the backtest window, the scrubber, the list's scroll stay; no back button; the ⟨ button returns", note);
  });

  // through the same request the panel makes, for a name whose first bar lies inside the window.
  await step("signal test: a name listed after the window's first day still gets its buy & hold line and drawdown, from its first priced day", async () => {
    let ok = false, note = "";
    try {
      const late = Object.values(INSTR).filter(s => s && !s.synth && s.first != null && dayIx(s.first) > 400 && dayIx(s.first) < dates.length - 300 && stocks.some(x => x.t === s.t)).sort((x, y) => y.first - x.first)[0];
      if (!late) { throw new Error("no late-listed name in the universe to test with"); }
      const lateK = dayIx(late.first), a = Math.max(0, lateK - 200), b = dates.length - 1, spec = "swturnwig:2~xnext_open/resting";
      const d = await fetch("/backtest?strategy=signal&W=21&t0=" + _calT.pre[a] + "&t1=" + _calT.post[b] + "&res=1D&ticker=" + encodeURIComponent(late.t) + "&spec=" + spec + "&col=" + spec + ":sig&exec=close").then(r => r.json());   // the window two moments at a size; the record comes back per candle of it
      if (d.error) { throw new Error(d.error); }
      const eq = d.bt.benchEq, first = eq.findIndex(v => v != null);
      ok = first >= 0 && d.bt.starts[first] >= late.first && Math.abs(eq[first] - 1) < 1e-9 && eq.slice(first).filter(v => v != null).length > 100 && !!d.bt.ddBench && d.bt.benchStart === first;
      note = late.t + " listed " + dates[lateK] + ", window from " + dates[a] + ": buy & hold starts " + (first >= 0 ? nyDate(d.bt.starts[first]) : "never") + " at " + (first >= 0 ? eq[first] : "-") + ", drawdown served=" + !!d.bt.ddBench;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    log(ok, "signal test: a name listed after the window's first day still gets its buy & hold line and drawdown, from its first priced day", note);
  });

  // trade rectangle, whatever drew it - two reader chips and the Signal test's own trades make three rows; the colour follows the
  // sign; the intensity is relative to each source's largest trade on screen, never below half.
  await step("trade strip: every trade rectangle lays a green or red band along the bottom, one row per source - each reader chip and the Signal test's trades - the intensity relative to the source's largest trade, its percentage above it where it fits", async () => {
    const n0 = activeInds.length, tkWas = selectedTicker, dockWas = { ..._dockOpen }, skWas = $("strategy").value, sigWas = signalIndId;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; selectedTicker = ID.AAPL;
      const r1 = chipOf({ key: "swturn", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" }), r2 = chipOf({ key: "swbreak", input: "hl", exec: { entry: "next_open", exit: "resting" }, id: _indSeq++, color: pickIndColor(), period: 2, unit: "wig" });
      activeInds.push(r1, r2); flush();
      if (!panelOpen) { click($("dockStrat")); }
      $("strategy").value = "signal"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); signalIndId = r1.id; flush(); _dockFocusPanel = "strategy"; paint();
      const rowsNow = () => new Set([...document.querySelectorAll("#priceChart rect.tstrip")].map(el => el.getAttribute("data-src"))).size;
      const rowsUp = await until(() => rowsNow() >= 3, 120000); paint();
      const runSaid = rowsUp ? "" : " [the run: " + btModel.value.state + (stratFrame.value.empty ? " (empty)" : "") + " · signal " + signalIndId + " cfg " + !!signalCfg() + " stock " + _sigStock + " · legs for " + (_btLegsBy ? [..._btLegsBy.keys()].join(",") : "none") + " · chart " + selectedTicker + " · legs " + (btModel.value.E ? btModel.value.E.bt.legs.length : "-") + " · window " + stratFrame.value.a + ".." + stratFrame.value.b + " of " + stratFrame.value.n + " (warm-up " + stratFrame.value.warmup + ") · " + String(stratFrame.value.args && _btS.key(...stratFrame.value.args)).slice(0, 200) + "]";
      const strips = [...document.querySelectorAll("#priceChart rect.tstrip")].map(el => ({ src: el.getAttribute("data-src"), pct: +el.getAttribute("data-pct"), x: +el.getAttribute("x"), w: +el.getAttribute("width"), y: +el.getAttribute("y"), op: +el.getAttribute("opacity"), fill: el.getAttribute("fill") }));
      const srcs = new Set(strips.map(st => st.src)), ys = new Set(strips.map(st => st.y));
      const colourOk = strips.every(st => st.fill === (st.pct >= 0 ? "#13c08a" : "#f0455a")), floorOk = strips.every(st => st.op >= 0.5 - 1e-9 && st.op <= 1 + 1e-9);
      const fullOk = [...srcs].every(src => { const g = strips.filter(st => st.src === src); const mx = Math.max(...g.map(st => Math.abs(st.pct))); return g.some(st => Math.abs(Math.abs(st.pct) - mx) < 1e-9 && st.op > 0.999); });   // each source's largest trade is full intensity
      const lbls = [...document.querySelectorAll("#priceChart text.tstripLbl")].map(el => ({ src: el.getAttribute("data-src"), pct: +el.getAttribute("data-pct"), x: +el.getAttribute("x"), y: +el.getAttribute("y"), fill: el.getAttribute("fill"), txt: el.textContent }));
      const fmt = v => (v >= 0 ? "+" : "") + v.toFixed(1) + "%", tw = st => fmt(st.pct).length * 5.4;
      const cxOf = st => { const c = st.x + st.w / 2, w2 = tw(st), W = $("priceChart").getBoundingClientRect().width, totOf = (strips.filter(s2 => s2.src === st.src).reduce((m, s2) => m * (1 + s2.pct / 100), 1) - 1) * 100, totW = ("\u03a3 " + fmt(totOf)).length * 6.2; return Math.min(Math.max(c, PLOT_PL + w2 / 2), W - 3 - totW - 12 - 4 - w2 / 2); };   // where the chart puts a band's number: centred on it, kept inside the pane and short of the row's sum and its 12 px source square (2026-09-21)
      const want = new Set(); { const lastR = new Map(); for (const st of [...strips].sort((p2, q2) => p2.src < q2.src ? -1 : p2.src > q2.src ? 1 : (p2.x + p2.w / 2) - (q2.x + q2.w / 2))) { const w2 = tw(st), cx = cxOf(st); if (cx - w2 / 2 < (lastR.has(st.src) ? lastR.get(st.src) : -Infinity) + 2) { continue; } lastR.set(st.src, cx + w2 / 2); want.add(st); } }   // the same greedy walk as the chart, from the bands alone
      const lblOf = st => lbls.filter(lb => lb.src === st.src && Math.abs(lb.pct - st.pct) < 1e-9 && Math.abs(lb.x - cxOf(st)) <= 1.5 && lb.y < st.y && lb.y > st.y - 14);
      const nearBand = lb => strips.filter(st => st.src === lb.src && Math.abs(lb.pct - st.pct) < 1e-9 && lb.y < st.y && lb.y > st.y - 14).sort((p2, q2) => Math.abs(lb.x - cxOf(p2)) - Math.abs(lb.x - cxOf(q2)))[0];   // a label belongs to the nearest band of its row and percentage (one-candle zero trades sit a slot apart with equal percentages, 2026-09-30)
      const perBand = strips.every(st => want.has(st) ? lblOf(st).length >= 1 : lblOf(st).every(lb => nearBand(lb) !== st)), perLbl = lbls.every(lb => !!nearBand(lb) && want.has(nearBand(lb))), txtOk = lbls.every(lb => lb.txt === fmt(lb.pct) && lb.fill === (lb.pct >= 0 ? "#13c08a" : "#f0455a")), wideOk = want.size >= strips.filter(st => st.w >= tw(st) + 4).length;
      const numOk = perBand && perLbl && txtOk && lbls.length === want.size && wideOk;
      const numWhy = numOk ? "" : " [per band=" + perBand + " per label=" + perLbl + " text=" + txtOk + " wide=" + wideOk + " first miss=" + JSON.stringify((strips.find(st => want.has(st) ? lblOf(st).length < 1 : lblOf(st).some(lb => nearBand(lb) === st)) || lbls.find(lb => !nearBand(lb) || !want.has(nearBand(lb)) || lb.txt !== fmt(lb.pct)) || null)) + "]";   // at least every band that holds its own number
      const ysSorted = [...ys].sort((p2, q2) => q2 - p2), pitchOk = ysSorted.every((v, i) => i === 0 || Math.abs(ysSorted[i - 1] - v - 14) < 1e-6);
      const tots = [...document.querySelectorAll("#priceChart text.tstripTot")].map(el => ({ src: el.getAttribute("data-src"), pct: +el.getAttribute("data-pct"), x: +el.getAttribute("x"), y: +el.getAttribute("y"), txt: el.textContent, anchor: el.getAttribute("text-anchor") }));
      const totOk = tots.filter(t2 => t2.txt !== "no trades here").length === srcs.size && [...srcs].every(src => { const want = (strips.filter(st => st.src === src).reduce((m, st) => m * (1 + st.pct / 100), 1) - 1) * 100; const t = tots.find(t2 => t2.src === src); const rowY = Math.min(...strips.filter(st => st.src === src).map(st => st.y)); return !!t && Math.abs(t.pct - want) < 1e-9 && t.txt === "\u03a3 " + fmt(want) && Math.abs(t.x - ($("priceChart").clientWidth - 3)) < 1e-6 && t.anchor === "end" && Math.abs(t.y - (rowY - 2)) < 1e-6 && lbls.filter(lb => lb.src === src).every(lb => lb.x + fmt(lb.pct).length * 5.4 / 2 <= t.x - t.txt.length * 6.2 - 4 + 1e-6); });   // END-anchored at the pane's edge, every band number of the row ends left of it
      const noRedRun = [...srcs].every(src => { const g = strips.filter(st => st.src === src).sort((p2, q2) => p2.x - q2.x); return g.every((st, i) => i === 0 || (g[i - 1].pct < 0) !== (st.pct < 0)); });   // 2026-09-21: gains merge like losses - with the switch on, neighbours in a row always differ in colour
      const tots_ = [...document.querySelectorAll("#priceChart text.tstripTot")], sq_ = [...document.querySelectorAll("#priceChart rect.tstripSrc")];
      for (const el of tots_) { el.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); }   // HOVERED (2026-11-01): a source's name is read when it is shown (sourceLabel), never baked into the drawing
      const srcOk = tots_.length > 0 && sq_.length === tots_.length && tots_.every(el => { const q2 = sq_.find(r2 => r2.getAttribute("data-src") === el.getAttribute("data-src")), key2 = el.getAttribute("data-src"), chip = activeInds.find(d2 => "chip" + d2.id === key2), ttl = el.parentNode.querySelector("title");
        return !!q2 && !!ttl && ttl.textContent.length > 0 && (!chip || (q2.getAttribute("fill") === chip.color && ttl.textContent === indLabel(chip))) && +q2.getAttribute("x") + 8 <= +el.getAttribute("x") - el.getComputedTextLength() + 2; });
      const sw_ = () => document.querySelector("#priceChart text.tstripSw");
      const totsOn = [...document.querySelectorAll("#priceChart text.tstripTot")].map(el => el.getAttribute("data-src") + el.textContent).sort().join("|"), nOn = document.querySelectorAll("#priceChart rect.tstrip").length, wasOn = _stripMerge === true && !!sw_() && sw_().textContent.startsWith("\u2611");
      sw_().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      await until(() => { const bs = [...document.querySelectorAll("#priceChart rect.tstrip")]; return bs.length > 0 && bs.every(el => +el.getAttribute("data-n") === 1); }, 20000); paint();   // the streaks are served: the switch's bands land a round trip later
      const offBands = [...document.querySelectorAll("#priceChart rect.tstrip")], totsOff = [...document.querySelectorAll("#priceChart text.tstripTot")].map(el => el.getAttribute("data-src") + el.textContent).sort().join("|");
      const nearSum = (() => { const tt = document.querySelector("#priceChart text.tstripTot"), ss = sw_(); return !!tt && !!ss && Math.abs(+ss.getAttribute("x") - +tt.getAttribute("x")) < 1 && +ss.getAttribute("y") < +tt.getAttribute("y") && +tt.getAttribute("y") - +ss.getAttribute("y") < 60; })();
      const switchOk = nearSum && wasOn && _stripMerge === false && sw_().textContent.startsWith("\u2610") && offBands.every(el => +el.getAttribute("data-n") === 1) && offBands.length >= nOn && totsOff === totsOn;
      sw_().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
      await until(() => document.querySelectorAll("#priceChart rect.tstrip").length === nOn, 20000); paint();
      const backOn = _stripMerge === true && document.querySelectorAll("#priceChart rect.tstrip").length === nOn;
      const merged = [...document.querySelectorAll("#priceChart rect.tstrip")].map(el => +el.getAttribute("data-n")), mergedOk = merged.every(n2 => n2 >= 1);   // a long-only reader rarely has touching reds: the count is checked, a streak is not demanded
      ok = srcs.size === 3 && srcs.has("strategy") && ys.size === 3 && colourOk && floorOk && fullOk && numOk && pitchOk && lbls.length > 0 && totOk && noRedRun && mergedOk && switchOk && backOn && srcOk;
      note = "every sum names its source (a square in the chip's colour, the chip's name on hover)=" + srcOk + " | the streak switch: off = one band per trade with the same totals=" + switchOk + ", back on=" + backOn + " · streaks collapsed, gains and losses alike (neighbours always differ in colour)=" + noRedRun + ", " + merged.filter(n2 => n2 > 1).length + " streak bands · totals " + tots.map(t => t.src + " " + t.txt).join(", ") + " = each row's bands multiplied through: " + totOk + " · " + strips.length + " bands, sources " + [...srcs].join(",") + " on " + ys.size + " rows · colour follows the sign=" + colourOk + " · floor 0.5=" + floorOk + " · each source's largest at full=" + fullOk + " · numbers above the bands, room permitting (" + lbls.length + " of " + strips.length + " wanted " + want.size + ")=" + numOk + numWhy + " · rows 14 px apart=" + pitchOk + runSaid;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds.splice(n0); signalIndId = sigWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); selectedTicker = tkWas; Object.assign(_dockOpen, dockWas); paint(); }
    log(ok, "trade strip: every trade rectangle lays a green or red band along the bottom, one row per source - each reader chip and the Signal test's trades - the intensity relative to the source's largest trade, its percentage above it where it fits", note);
  });

  // its fill, for a reason (signal / stop / time / open at the window's end); the chart and the list read the leg as it is.
  await step("trades layer: a box ends on the leg's own last day - an open leg at a past window end ends there, not at the chart's last bar - and carries why; the sell mark only for a closed leg", async () => {
    const back = await stage({ panels: ["strategy"] });   // the step's own stage (self-contained)
    try {
      const n0 = activeInds.length;
      let ok = false, note = "";
      try {
        const d0 = 1000000, bv = { n: 40, res: "1D", src: null, c: Array.from({ length: 40 }, (_, m) => 100 + m), candles: Array.from({ length: 40 }, (_, m) => ({ t: d0 + m * 1000, tEnd: d0 + (m + 1) * 1000 })), starts: Float64Array.from({ length: 40 }, (_, m) => d0 + m * 1000), ends: Float64Array.from({ length: 40 }, (_, m) => d0 + (m + 1) * 1000) };   // the bar space is slots: starts and ends (2026-10-29)   // forty candles a second apart; a leg lands on the candle holding its moment
        activeInds.push(chipOf({ key: "trades", id: _indSeq++, color: pickIndColor(), auto: true }));
        const legs = [
          { ticker: "X", inT: d0 + 2000, outT: d0 + 5000, inPrice: 100, outPrice: 93, ret: -0.07, why: "stop" },
          { ticker: "X", inT: d0 + 8000, outT: d0 + 12000, inPrice: 100, outPrice: 104, ret: 0.04, why: "signal" },
          { ticker: "X", inT: d0 + 20000, outT: d0 + 25000, inPrice: 100, outPrice: 101, ret: 0.01, why: "open" },   // the window ended at the 25th candle, inside the bars: the box ends there
        ];
        const T = tradesLayer(bv, legs, []);
        const tr = T.trades, downs = T.markers.filter(m => m.dir === "down").map(m => m.t);
        ok = tr.length === 3 && tr[0].a === 2 && tr[0].b === 5 && tr[0].why === "stop" && tr[1].b === 12 && tr[1].why === "signal" && tr[2].a === 20 && tr[2].b === 25 && tr[2].why === "open" && downs.length === 2 && downs[0] === 5 && downs[1] === 12;
        note = "boxes " + tr.map(t => t.a + "-" + t.b + ":" + t.why).join(" ") + " · sell marks at bars " + downs.join(",") + " (the bars end at 39)";
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { activeInds.splice(n0); }
      log(ok, "trades layer: a box ends on the leg's own last day - an open leg at a past window end ends there, not at the chart's last bar - and carries why; the sell mark only for a closed leg", note);
    } finally { back(); }
  });

  await step("trade list: the tag says why a leg ended - open, stop, time - and the strategy's own exit carries none", async () => {
    let ok = false, note = "";
    const was = { hdr: $("tradesHdr").innerHTML, list: $("tradesList").innerHTML };
    try {
      renderTradeList({ labels: {}, E: { bt: { legs: [                       // the legs as /backtest serves them (strategy._with_gain: retDir, pct)
        { ticker: "X", inIdx: 10, outIdx: 12, inT: 10000, outT: 12000, inPrice: 100, outPrice: 104, ret: 0.04, retDir: 0.04, pct: 4, why: "signal" },
        { ticker: "X", inIdx: 14, outIdx: 15, inT: 14000, outT: 15000, inPrice: 100, outPrice: 93, ret: -0.07, retDir: -0.07, pct: -7, why: "stop" },
        { ticker: "X", inIdx: 20, outIdx: 30, inT: 20000, outT: 30000, inPrice: 100, outPrice: 99, ret: -0.01, retDir: -0.01, pct: -1, why: "time" },
        { ticker: "X", inIdx: 40, outIdx: 50, inT: 40000, outT: 50000, inPrice: 100, outPrice: 101, ret: 0.01, retDir: 0.01, pct: 1, why: "open" },
      ] } } });
      const tags = [...document.querySelectorAll("#tradesList .trow .pnl")].map(el => el.textContent.trim());   // newest first
      ok = tags.length === 4 && tags[0] === "+1.0% ·open" && tags[1] === "-1.0% ·time" && tags[2] === "-7.0% ·stop" && tags[3] === "+4.0%";
      note = tags.join(" | ");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("tradesHdr").innerHTML = was.hdr; $("tradesList").innerHTML = was.list; }
    log(ok, "trade list: the tag says why a leg ended - open, stop, time - and the strategy's own exit carries none", note);
  });

  await step("prediction: the panes wear the net's answer, the split is the same frame twice, conjured only with a ledger", async () => {
    let ok = false, note = "";
    const wasCm = _dockOpen.comove, wasMap = _dockOpen.map, wasWin = $("cmColorWin").value, wasNode = $("cmNode").value, wasG = $("mapGroup").value, wasU = $("mapUniverse").value, wasOff = $("colorOffset").value, wasCmU = $("cmUniverse").value;
    try {
      if (!_predMeta || !_predMeta.runs || !_predMeta.runs.length) {
        ok = $("cmPredict").style.display === "none" && $("mapPredict").style.display === "none";
        note = "no ledger on this machine: the controls stay unconjured=" + ok + " (train and replay the net to test the rest)";
      } else {
        if (!_dockOpen.comove) { click($("dockComove")); }
        $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
        $("cmNode").value = "solid"; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); flush();
        $("cmColorWin").value = "+5"; $("cmColorWin").dispatchEvent(new Event("change", { bubbles: true })); flush();
        const run = _predMeta.runs[_predMeta.runs.length - 1];
        const mid = Math.round((dates.indexOf(run.start_date) + dates.indexOf(run.through_date)) / 2);
        thumb("cmSlider", mid); paint();
        $("cmPredict").value = "predicted"; $("cmPredict").dispatchEvent(new Event("input", { bubbles: true })); flush();
        await until(() => paneFrameReady(), 180000); flush();
        const ch = _predChannel(_cmw, _cmwCo(), _cmw.uni, "predicted");
        const vidOf = r => { const d = r.__data__; return d && (d.vid || (d.it && d.it.vid)); };
        const wearing = f => { const rs = [...$("comovemap").querySelectorAll("circle.wring")]; return rs.length > 3 && rs.every(r => r.getAttribute("fill") === f(vidOf(r))); };
        await until(() => wearing(chanFill(ch)), 8000);    // the rings' fills TWEEN into the new colour (380 ms): read them once they wear it - a fixed sleep read them mid-tween under a busy server (2026-09-28)
        const rings = [...$("comovemap").querySelectorAll("circle.wring")];
        const worn = rings.filter(r => { const d = r.__data__, vid = d && (d.vid || (d.it && d.it.vid)); return vid && r.getAttribute("fill") === chanFill(ch)(vid); }).length;   // a ring's datum carries its node under `it` (the mirror reads it the same way)
        const colLine = ([...$("comovemap").querySelectorAll("text")].find(t => /^colour:/.test(t.textContent)) || {}).textContent || "";
        $("cmPredict").value = "split"; $("cmPredict").dispatchEvent(new Event("input", { bubbles: true })); flush();
        await until(() => paneFrameReady(), 180000); flush();
        await until(() => wearing(chanFill(_cmwColor(paneVis.value.ids))), 8000); _cmvMirror();   // the actual colours back on every ring (the tween done), then the mirror of that settled frame
        const r1 = $("comovemap").querySelectorAll("circle.wring").length, r2 = $("comovemap2").querySelectorAll("circle.wring").length;
        const same = r1 > 3 && r1 === r2 && [...$("comovemap").querySelectorAll("circle.wring")].every((r, i) => { const m = $("comovemap2").querySelectorAll("circle.wring")[i]; return m && m.getAttribute("cx") === r.getAttribute("cx") && m.getAttribute("r") === r.getAttribute("r"); });
        const differs = [...$("comovemap").querySelectorAll("circle.wring")].some((r, i) => $("comovemap2").querySelectorAll("circle.wring")[i].getAttribute("fill") !== r.getAttribute("fill"));
        // the map
        if (!_dockOpen.map) { click($("dockMap")); }
        $("mapUniverse").value = "world"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
        $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); flush();
        $("colorOffset").value = "+5"; $("colorOffset").dispatchEvent(new Event("change", { bubbles: true })); flush();
        thumb("slider", mid); paint();
        await until(() => /^\d+ stocks/.test($("status").textContent) && $("mapPredict").style.display !== "none" && /clusters/.test($("legClu").textContent), 400000); paint();
        $("mapPredict").value = "predicted"; $("mapPredict").dispatchEvent(new Event("input")); paint();
        await until(() => window.__solidTiles && window.__solidTiles.pred === "predicted" && !mapJobsN() && !_mapWaitSince, 180000); paint();
        const st = window.__solidTiles, pm = _predChannel(_mapTree, "+5", "world", "predicted");
        const mapWorn = st ? st.fills.filter(f => f.fill === chanFill(pm)(f.id)).length : 0;
        $("mapPredict").value = "split"; $("mapPredict").dispatchEvent(new Event("input")); paint();
        await until(() => window.__mapMirror && window.__mapMirror.boxes > 0 && $("map2").querySelectorAll("g.solidbox").length === window.__mapMirror.boxes, 180000); paint();
        const b2 = $("map2").querySelectorAll("g.solidbox").length;
        ok = worn > 3 && worn === rings.length && /the net's answer/.test(colLine) && same && differs && st && mapWorn > 3 && mapWorn === st.boxes && b2 > 3;
        note = "pane @ " + dates[mid] + ": " + worn + "/" + rings.length + " circles wear the answer · colour line '" + colLine.slice(0, 50) + "' · split: " + r1 + " = " + r2 + " circles, same places=" + same + ", colours differ=" + differs + " · map: " + mapWorn + "/" + (st ? st.boxes : "?") + " boxes wear the answer · split mirror " + b2 + " boxes";
      }
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally {
      $("cmPredict").value = "off"; $("cmPredict").dispatchEvent(new Event("input", { bubbles: true })); flush(); $("mapPredict").value = "off"; $("mapPredict").dispatchEvent(new Event("input")); flush();
      $("cmColorWin").value = wasWin; $("cmColorWin").dispatchEvent(new Event("change", { bubbles: true })); flush(); $("cmNode").value = wasNode; $("cmNode").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("cmUniverse").value = wasCmU; $("cmUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
      $("colorOffset").value = wasOff; $("colorOffset").dispatchEvent(new Event("change", { bubbles: true })); flush(); $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush(); $("mapUniverse").value = wasU; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush();
      if (_dockOpen.map !== wasMap) { click($("dockMap")); } if (_dockOpen.comove !== wasCm) { click($("dockComove")); } paint();
    }
    log(ok, "prediction: the panes wear the net's answer, the split is the same frame twice, conjured only with a ledger", note);
  });

  // Through the REAL universe select. Asserts: (a) every row of the frame is drawn exactly once (tile, or inside a
  // collapsed mass) — the frame's rows are the day's SERVED membership less the names with no value for the
  // tiling/colour metric (the map's standing "null never draws" law), the macro atoms among them; (b) the
  // fundamentals a fund cannot have are not offered, and a size left on market cap moves to dollar volume;
  // (c) the tree drawn is the WORLD's tree (its own key); (d) restoring the S&P brings the options back.
  await step("a closed pane keeps no work in flight: the treemap's frame asked at a fresh cursor is in flight on its pane; closing the pane cancels it at once - no task of the pane, no job bar, no new treemap request afterwards", async () => {
    const wasOpen = _dockOpen.map, curWas = _cur.map, dockWas = { ..._dockOpen };
    let note = "", ok = false;
    try {
      _dockOpen.map = true; paint();
      const framesSince = t_ => performance.getEntriesByType("resource").filter(e => /\/derive\?/.test(e.name) && e.startTime > t_).length;   // the treemap's own frames (size / colour / price) STARTED after a moment: no other pane asks them; a cancelled ask lands its entry when its connection ends, so what was in flight is not counted
      const inFlight = () => Object.values(taskLayer().tasks).filter(x => x.pane === "map").length;
      let k = 2, flying = 0;
      while (k < 60 && !flying) { paneSet("map", _calT.post[_KD - k]); paint(); flying = inFlight(); k += 3; }   // a cursor whose frame is not cached yet: its size / colour derive goes out on the map's pane
      const barBefore = mapJobsN() > 0 || /tiling|color /.test($("status").textContent), tClose = performance.now();
      closePanel("map"); flush();                                           // THE INPUT: the pane closed - its work made pointless, stopped at the frame it makes
      const after = inFlight();
      await new Promise(r => setTimeout(r, 1500));
      const started = framesSince(tClose), afterWait = inFlight(), barAfter = ($("status")._jobActive || 0) > 0;   // the bar stops as the aborted asks settle (a tick later), so read it after the wait
      ok = flying > 0 && after === 0 && afterWait === 0 && !barAfter && started === 0;
      note = "in flight on the map's pane before closing=" + flying + " (cursor " + (k - 3) + " kept days back; a bar up=" + barBefore + ") · after closing: tasks of the pane=" + after + ", 1.5 s later=" + afterWait + ", a job bar then=" + barAfter + ", frame requests started since=" + started;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { Object.assign(_dockOpen, dockWas); _dockOpen.map = wasOpen; paneSet("map", curWas); paint(); }
    log(ok, "a closed pane keeps no work in flight: the treemap's frame asked at a fresh cursor is in flight on its pane; closing the pane cancels it at once - no task of the pane, no job bar, no new treemap request afterwards", note);
  });
  // A NEED OWNS ITS ASKS (2026-11-02): an ask lives while some need asks it - the need's next run without it stops it at once - and a
  // pane's error line says the server's words for the asks its needs make now. Rigged, the answers known by construction: a need asks,
  // for the treemap's pane, /fit with a floor the server cannot read (refused at once, in its own words); once the line says so it asks
  // a tree as well, and in the same turn (nothing can land in between) it asks neither.
  await step("a need owns its asks: the server's refusal of a need's ask is on its pane's error line while the need asks it and gone when it stops; an ask in flight that the need no longer asks is stopped at its next run", async () => {
    const want = reactive({ on: true, tree: false }), mapWas = _dockOpen.map;
    let note = "", ok = false, rig = null;
    try {
      if (!_dockOpen.map) { _dockOpen.map = true; paint(); }
      const S2 = paneSlots("map"), w = comoveWindow("map"), b = S2.ends[Math.floor(S2.n / 3)];   // an old moment: its tree asked by nothing else in the page
      const treeCh = "store:" + _cmwS.key(w.win, w.res, b, undefined, "sp500", w.cad);
      const line = () => { const host = DOCK_EL.map(), el = host && host.querySelector(":scope > .paneErr"); return el && el.style.display !== "none" ? el.textContent : ""; };
      rig = need("the suite's rig: a need's asks", () => {
        if (!want.on) { return; }
        asking("map");
        try { task("rig:refused", "floor-x", "/fit?set=sp500&floor=x", { heavy: false }); if (want.tree) { _cmwS.ensure(w.win, w.res, b, undefined, "sp500", w.cad); } }
        finally { asking(null); }
      });
      flush();
      await until(() => /could not convert/.test(line()), 15000);
      const said = line();
      want.tree = true; flush();
      const flying = taskLayer().tasks[treeCh], queued = !!(flying && flying.queued);   // the tree in flight (or queued behind other heavy asks), the need's
      want.on = false; flush();                      // THE INPUT, in the same turn: the need asks neither
      const after = taskLayer().tasks[treeCh], stopped = !!flying && !after && (flying.ctrl.signal.aborted || queued), cleared = line() === "";   // a queued ask is stopped by never going out
      ok = /could not convert string to float: 'x'/.test(said) && stopped && cleared;
      note = "the treemap's error line while asked: '" + said + "' · the tree in flight=" + !!flying + " (queued " + queued + "), stopped at the need's next run=" + stopped + " (aborted " + !!(flying && flying.ctrl.signal.aborted) + ", still a task " + !!after + ", asked by '" + (ASKED[treeCh] || "") + "') · the line after: " + (cleared ? "gone" : "'" + line() + "'");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { if (rig) { rig.dispose(); } _dockOpen.map = mapWas; flush(); }
    log(ok, "a need owns its asks: the server's refusal of a need's ask is on its pane's error line while the need asks it and gone when it stops; an ask in flight that the need no longer asks is stopped at its next run", note);
  });
  await step("the benchmark is a choice: QQQ picked beside 'equity vs', the benchmark line is QQQ held outright over the window (its end equals QQQ's own closes' ratio), the legend names it; SPY picked back, SPY's", async () => {
    const skWas = $("strategy").value, pickWas = benchSid, viewWas = { ...view };
    let note = "", ok = false;
    try {
      setView({ res: "1D" }, true); paint();
      if (!panelOpen) { click($("dockStrat")); }
      _dockFocusPanel = "strategy"; paint();
      $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const D = _slots[slotKey("1D")], a = D.starts[D.n - 400], b = D.ends[D.n - 1];                  // the window: the last 400 one-day slots, two moments
      const read = async word => {
        const pick = held(word);
        $("benchPick").value = pick; $("benchPick").dispatchEvent(new Event("change", { bubbles: true })); paint();
        const A = btArgs("netflow", 21, a, b, "1D"), url = _btS.url(...A);
        const d = await fetch(url).then(r => r.json());
        if (d.error) { throw new Error(d.error); }
        const eq = d.bt.benchEq, k1 = eq.length - 1;
        const cs = await fetch("/candles?ticker=" + encodeURIComponent(pick) + "&res=1D&t1=" + d.t1).then(r => r.json());   // through the window's end: its start's close is the candle ending at t0 (2026-11-07: the pane's window begins at its own close at t0)
        const C = cs.candles, c0 = [...C].reverse().find(c => c.c != null && c.tEnd <= d.t0), cN = [...C].reverse().find(c => c.c != null);   // the close ending at the reply's t0, and the last by its t1
        const said = await until(() => _benchLabel === word && $("chartLegend").textContent.includes("— " + word), 15000);
        return { pick: word, served: eq[k1], own: cN.c / c0.c, label: _benchLabel, legend: said, head: $("benchHead").textContent, url: url.includes("&benchmark=" + encodeURIComponent(pick)) };
      };
      const q = await read("QQQ"), sp = await read("SPY");
      const near = (x, y) => Math.abs(x - y) < 1e-9;
      ok = q.url && sp.url && near(q.served, q.own) && near(sp.served, sp.own) && q.legend && sp.legend && q.label === "QQQ" && sp.label === "SPY" && q.head === "equity vs" && !near(q.served, sp.served);
      note = "QQQ: served end " + q.served.toFixed(6) + " vs its closes " + q.own.toFixed(6) + " (asked with benchmark=<QQQ's id> " + q.url + ", legend names it " + q.legend + ", head '" + q.head + "') · SPY: " + sp.served.toFixed(6) + " vs " + sp.own.toFixed(6) + " (" + sp.legend + ") · the two differ " + !near(q.served, sp.served);
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { benchSid = pickWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); setView(viewWas, true); paint(); }
    log(ok, "the benchmark is a choice: QQQ picked beside 'equity vs', the benchmark line is QQQ held outright over the window (its end equals QQQ's own closes' ratio), the legend names it; SPY picked back, SPY's", note);
  });
  await step("the benchmark menu offers SPY, QQQ, then every name the run held by what each added: one of them picked is held outright over the window, named by its ticker", async () => {
    const skWas = $("strategy").value, pickWas = benchSid, viewWas = { ...view };
    let note = "", ok = false;
    try {
      setView({ res: "1D" }, true); paint();
      if (!panelOpen) { click($("dockStrat")); }
      _dockFocusPanel = "strategy"; paint();
      benchSid = null; flush();
      $("strategy").value = "netflow"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const landed = await until(() => { paint(); const K = btShown.value, M = btModel.value; return M.state === "ready" && !!(K && K.E && K.E.instruments && K.E.instruments.length); }, 600000);
      const E = btShown.value.E, fixed = [held("SPY"), held("QQQ")], want = fixed.concat(E.instruments.map(r => r.t).filter(t => !fixed.includes(t)));
      const opts = [...$("benchPick").options], offered = opts.map(o => o.value), words = opts.map(o => o.textContent);
      const inOrder = JSON.stringify(offered) === JSON.stringify(want), byTicker = opts.every(o => o.textContent === (E.names[o.value] || tickerOf(o.value)) && !o.textContent.includes("@"));
      const grouped = opts.slice(2).every(o => o.parentElement.tagName === "OPTGROUP");
      const top = want[2], word = words[2];
      $("benchPick").value = top; $("benchPick").dispatchEvent(new Event("change", { bubbles: true })); paint();
      const A = E._args.slice(0, 11).concat([top]), url = _btS.url(...A);   // the shown run's own ask, the benchmark the one thing changed
      const d = await fetch(url).then(r => r.json());
      if (d.error) { throw new Error(d.error); }
      const eq = d.bt.benchEq, kN = eq.length - 1, k0 = d.bt.benchStart;
      const cs = await fetch("/candles?ticker=" + encodeURIComponent(top) + "&res=1D&t1=" + d.t1).then(r => r.json());
      const C = cs.candles.filter(c => c.c != null), cN = C[C.length - 1], c0 = k0 === 0 ? [...C].reverse().find(c => c.tEnd <= d.t0) : C.find(c => c.tEnd > d.t0);   // its first close: the one ending at t0, or its first inside the window when it began later
      const served = eq[kN], own = cN.c / c0.c, near = Math.abs(served - own) < 1e-9;
      const said = await until(() => _benchLabel === word && $("chartLegend").textContent.includes("— " + word), 60000);
      ok = landed && inOrder && byTicker && grouped && opts.length > 3 && url.includes("&benchmark=" + encodeURIComponent(top)) && near && said;
      note = "landed " + landed + " · offered " + opts.length + " (SPY, QQQ, then " + (opts.length - 2) + " held) in the served order " + inOrder + " · by ticker " + byTicker + " ('" + words.slice(0, 5).join("', '") + "') · the held ones grouped " + grouped
        + " · " + word + " picked: served end " + (served == null ? "none" : served.toFixed(6)) + " vs its closes " + own.toFixed(6) + " (" + near + "), the legend names it " + said;
    } catch (e) { note = "THREW: " + (e && e.message || e) + " \u00b7 " + note; }
    finally { benchSid = pickWas; $("strategy").value = skWas; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); flush(); setView(viewWas, true); paint(); }
    log(ok, "the benchmark menu offers SPY, QQQ, then every name the run held by what each added: one of them picked is held outright over the window, named by its ticker", note);
  });
  await step("the page follows the colour scheme: every colour a token - the light scene lands on data-theme (ground light, ink dark, the candle colours and the treemap's ramp rebuilt) and the system's scene returns when it is removed; the stylesheet holds no colour literal outside its token blocks", async () => {
    let note = "", ok = false;
    const lum = c => { const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c); return m ? (0.299 * +m[1] + 0.587 * +m[2] + 0.114 * +m[3]) / 255 : NaN; };
    const bg = () => getComputedStyle(document.body).backgroundColor;
    try {
      const sysBg = bg(), sysUp = tone("up");                                               // the system's scene (the suite's browser gives its own; the page follows it)
      document.documentElement.dataset.theme = "dark"; themeApply(); paint();                 // the dark scene pinned: the values the light ones are compared with
      const darkUp = tone("up"), darkMid = palette()(0.5), darkBar = getComputedStyle($("bar")).backgroundColor;
      document.documentElement.dataset.theme = "light"; themeApply(); paint();
      const cs = getComputedStyle(document.body), lightBg = cs.backgroundColor, lightInk = cs.color, lightUp = tone("up"), lightMid = palette()(0.5), lightBar = getComputedStyle($("bar")).backgroundColor;
      const groundLight = lum(lightBg) > 0.85, inkDark = lum(lightInk) < 0.3, rebuilt = lightUp !== darkUp && lightMid !== darkMid && sleevePalette()[2] === lightUp;
      const barLight = lum(lightBar) > 0.85 && lum(darkBar) < 0.2;                           // a styled element repainted from its token in both scenes
      const sheets = [], LIT = /#[0-9a-f]{6}\b|#[0-9a-f]{3}\b|rgba?\(\s*\d/i;                   // the stylesheet: no literal outside the token blocks
      let literals = 0, rules = 0;
      for (const sh of document.styleSheets) {
        let rs; try { rs = sh.cssRules; } catch (e) { sheets.push("x"); continue; }
        let n = 0;
        const read = r => { if (r.selectorText && /^:root/.test(r.selectorText)) { return; } if (r instanceof CSSGroupingRule) { for (const rr of r.cssRules) { read(rr); } return; } n++; if (LIT.test((r.cssText || "").replace(/var\([^)]*\)/g, ""))) { literals++; } };   // a grouping rule (@media) holds rules; a style rule's own (empty) nested list is not one (CSS nesting gives every style rule a cssRules)
        for (const r of rs) { read(r); }
        sheets.push(n); rules += n;
      }
      delete document.documentElement.dataset.theme; themeApply(); paint();
      const back = bg() === sysBg && tone("up") === sysUp;
      ok = groundLight && inkDark && rebuilt && barLight && literals === 0 && rules > 50 && back;
      note = "light: ground " + lightBg + " ink " + lightInk + " up " + lightUp + " ramp mid " + lightMid + " (dark up " + darkUp + ", dark bar " + darkBar + ", light bar " + lightBar + ") · stylesheet rules " + rules + " (" + sheets.join("/") + "), literals outside the token blocks " + literals + " · the system's scene back=" + back;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { delete document.documentElement.dataset.theme; themeApply(); paint(); }
    log(ok, "the page follows the colour scheme: every colour a token - the light scene lands on data-theme (ground light, ink dark, the candle colours and the treemap's ramp rebuilt) and the system's scene returns when it is removed; the stylesheet holds no colour literal outside its token blocks", note);
  });
  await step("treemap: the world universe draws every served atom, funds included", async () => {
    const wasU = $("mapUniverse").value, wasG = $("mapGroup").value, wasS = $("sizeMetric").value;
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; 
    $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); flush();
    const unheldWas = $("mapUnheld").checked; if (!unheldWas) { $("mapUnheld").click(); }
    $("sizeMetric").value = "marketcap"; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); flush();
    $("mapUniverse").value = "world"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const curWasW = _cur.map; paneSet("map", _calT.post[_KD - 1]); paint();                                                                // the cursor on the last KEPT day: at the live edge during a session the day under way is not yet a kept day (found 2026-10-22 00:11 JST, the US session open)
    const i2 = +$("slider").value;
    await until(() => setMembers("world", _calT.post[i2]) && mapCluGate() === "ready" && /^clusters · /.test($("legClu").textContent) && mapStamp("rows") && +mapStamp("rows") > 600 && $("map").querySelectorAll("g.leaf").length > 600, 400000);   // the heavy steps' budget (2026-10-27): the world universe's frame is 1,400 names tiled by their masses; cold it ran 170-181 s in the gates and fell over the old 180 s   // the membership (two fetches), then the world's tree (server-computed, disk-cached after the first ask)
    const stillOn = [!setMembers("world", _calT.post[i2]) ? "the members" : "", mapCluGate() !== "ready" ? "the clustering (" + mapCluGate() + ")" : "", !/^clusters · /.test($("legClu").textContent) ? "the legend (" + $("legClu").textContent.slice(0, 60) + ")" : "", !(+mapStamp("rows") > 600) ? "the rows (" + mapStamp("rows") + ")" : "", !($("map").querySelectorAll("g.leaf").length > 600) ? "the tiles" : ""].filter(Boolean).join(", ");
    paint();
    const served = (setMembers("world", _calT.post[i2]) || []).map(r => r.t), rowsN = +mapStamp("rows");
    const leaves = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean);
    const on = new Set(); let twice = 0;
    for (const d of leaves) { if (d.data.row) { if (on.has(d.data.row.s.t)) { twice++; } on.add(d.data.row.s.t); } else { for (const L of d.leaves()) { if (L.data.row) { if (on.has(L.data.row.s.t)) { twice++; } on.add(L.data.row.s.t); } } } }
    const drawnOnce = rowsN > 600 && on.size === rowsN && twice === 0 && [...on].every(t2 => served.includes(t2));
    const macro = served.filter(t2 => INSTR[t2] && String(INSTR[t2].sector || "").startsWith("macro")), macroOn = macro.filter(t2 => on.has(t2));
    const valued = new Set(window.__frameRows || []), macroValued = macro.filter(t2 => valued.has(t2)), macroNull = macro.filter(t2 => !valued.has(t2));   // a macro atom without a value that day is under the same law as every name: null never draws (IBIT on 2023-11-02 - Polygon carries no bar for it between 2023-05 and its 2024-01 launch)
    const hidden = [...$("sizeMetric").options].filter(o => FUND_METRICS.has(o.value)).every(o => o.hidden) && [...$("colorMetric").options].filter(o => FUND_METRICS.has(o.value)).every(o => o.hidden);
    const sizeOk = $("sizeMetric").value === "dollarvol";
    const treeKey = _mapTree.key, worldTree = /\|world$/.test(treeKey);
    const legH = +(($("legClu").textContent.match(/(\d+) names? not in the tree/) || [, 0])[1]);
    $("mapUniverse").value = "sp500"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const back = [...$("sizeMetric").options].filter(o => FUND_METRICS.has(o.value)).every(o => !o.hidden);
    if ($("mapUnheld").checked !== unheldWas) { $("mapUnheld").click(); }
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush(); $("sizeMetric").value = wasS; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); flush();
    $("mapUniverse").value = wasU; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); flush(); _cur.map = curWasW;
    Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    const ok = drawnOnce && macroValued.length >= 10 && macroOn.length === macroValued.length && macroNull.every(t2 => !on.has(t2)) && hidden && sizeOk && worldTree && back;
    log(ok, "treemap: the world universe draws every served atom, funds included",
        served.length + " served on " + dates[i2] + ", " + rowsN + " with values, " + on.size + " drawn (once each=" + drawnOnce + "; " + legH + " not in the tree this window, the box on for the count) · " + macroOn.length + "/" + macroValued.length + " valued macro atoms drawn" + (macroNull.length ? " (" + macroNull.length + " without a value that day: " + macroNull.join(",") + ")" : "") + " · fundamentals hidden=" + hidden +
        " · size→dollar volume=" + sizeOk + " · world tree=" + worldTree + " · S&P restores the options=" + back + (stillOn ? " · at the budget's end still waiting on: " + stillOn : ""));
  });

  // 15k — treemap header ⌀ averages: (a) rigged construction — two injected members with returns
  // known by construction: mean(+10%,+30%)=+20% then mean(+20%,−20%)=0, so the index must read
  // 100→120→120 from a base bar of 100, with a NULL (not a 1-stock "average") where only one member
  // has data; (b) the REAL control — a click on a mass's header <text> under the `clusters` grouping must
  // land a "⌀… clusters" chart, and the watchlist button must hide (a synthetic name must
  // never be offered a path into watchlist.txt).
  await step("ranked baskets: the group option cuts the names by rank on the measure, highest first, every 20 one box (the last what is left); each box's names all rank above the next box's; the basket size box reshapes it; a header charts the basket's members", async () => {
    const gWas = $("mapGroup").value, nWas = $("rankN").value, dockWas = { ..._dockOpen }, selWas = selectedTicker, sliderWas = $("slider").value, sizeWas = $("sizeMetric").value;
    let ok = false, note = "";
    try {
      _dockOpen.map = true; thumb("slider", dates.length - 60);
      $("sizeMetric").value = "beta"; $("sizeMetric").dispatchEvent(new Event("input")); flush();
      $("mapGroup").value = "rank"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      $("rankN").value = "20"; $("rankN").dispatchEvent(new Event("input")); flush();
      const drawn = () => d3.select("#map").selectAll("text.sector-label").data().filter(d2 => d2 && d2.data && d2.data.rank);
      await until(() => { paint(); return !!_mapRanked && _mapRanked.n === 20 && drawn().length > 3; }, 60000);
      const shown = $("rankNGrp").style.display !== "none";
      const B = _mapRanked.baskets, sizes = B.map(b => b.rows.length), vals = B.map(b => b.rows.map(r => r.sz));
      const N = sizes.reduce((x, y) => x + y, 0), cut20 = sizes.slice(0, -1).every(z => z === 20) && sizes[sizes.length - 1] === (N % 20 || 20) && B.length === Math.ceil(N / 20)
        && _mapRanked.hidden === 0 && N === _mapRanked.names && B.every((b, k) => b.recipe && b.recipe.lo === 20 * k + 1 && b.recipe.hi === 20 * k + b.rows.length && b.recipe.as_of === _calT.post[dates.length - 60]);
      // THE SEAM (2026-10-08): the boxes are the server's ranking AS OF the close; the map's other groupings size the same tiles by /derive over the
      // whole dataset - for a measure not in price units (beta) both must order the day's names the same, value for value
      const iC = dates.length - 60, wC = mapWin();   // the tiling window as the page names it (a signed size the server lays)
      await until(() => !!deriveGet("beta", "sp500", _calT.post[iC], wC, "suite-seam"), 60000);   // the derive as of the moment the day ends
      await until(() => !!setMembers("sp500", _calT.post[iC]), 60000);   // THE SET AT THE MOMENT, LANDED (2026-10-29): never the boot list in its place - a name in the set during the window but gone at its end (EA: last traded 2026-08-04, out of the S&P at that close) has a beta over the window and no place in the ranking as of the close
      const dv = deriveGet("beta", "sp500", _calT.post[iC], wC, "suite-seam"), byDerive = setMembers("sp500", _calT.post[iC]).map(s2 => s2.t).filter(t => dv[t] != null).sort((x, y) => dv[y] - dv[x]);   // the day's names as the map's other groupings draw them
      const flat = B.flatMap(b => b.rows), seamOk = byDerive.length === flat.length && flat.every((r, k) => r.s.t === byDerive[k] || dv[r.s.t] === dv[byDerive[k]]) && flat.every(r => Math.abs(r.sz - dv[r.s.t]) < 1e-9);
      const ranked = vals.every((v, k) => k === 0 || Math.min(...vals[k - 1]) >= Math.max(...v));
      const named = B[0].name.startsWith("#1\u201320 ") && B[1].name.startsWith("#21\u201340 ");
      const cap = /ranked baskets · \d+ names by .*highest first/.test($("legClu").textContent);
      $("rankN").value = "50"; $("rankN").dispatchEvent(new Event("input")); flush();
      await until(() => { paint(); return !!_mapRanked && _mapRanked.n === 50; }, 30000);
      const reshaped = _mapRanked.baskets.length === Math.ceil(N / 50) && _mapRanked.baskets[0].rows.length === 50;
      const top = _mapRanked.baskets[0], mem = top.rows.map(r => r.s.t).sort().join();
      const lbl = [...$("map").querySelectorAll("text.sector-label")].find(t2 => { const d2 = d3.select(t2).datum(); return d2 && d2.data && d2.data.rank && d2.data.ord === 0; });
      lbl.dispatchEvent(new MouseEvent("click", { bubbles: true })); paint();
      const key = "⌀" + top.name, landed = await groupLanded(key), inst = INSTR[key];
      const charted = !!landed && landed.slice().sort().join() === mem && /ranked by /.test(inst.name) && sgm(key).born === _calT.post[dates.length - 60] && seriesQuery(key, "1D").includes("recipe=") && !seriesQuery(key, "1D").includes("tickers=");   // what the box holds is what its header charts: the server's members of the box's recipe
      ok = shown && cut20 && ranked && named && cap && reshaped && seamOk && charted;
      note = "the basket size box shown=" + shown + " | " + N + " names in " + B.length + " boxes of " + sizes.slice(0, 3).join(",") + " .. " + sizes[sizes.length - 1] + "=" + cut20 + " | each box above the next=" + ranked + " | named=" + named + " (" + B[0].name + ") | caption=" + cap + " | size 50 -> " + _mapRanked.baskets.length + " boxes=" + reshaped + " | the top header charts its 50 members=" + charted;
      note += " | the server's ranking as of " + dates[iC] + " = the map's own beta ordering, value for value: " + seamOk + " (" + flat.length + " / " + byDerive.length + ") | the header charted the box's own members, chosen at " + (inst && sgm(key).born) + ": " + charted;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("mapGroup").value = gWas; $("rankN").value = nWas; thumb("slider", sliderWas); $("sizeMetric").value = sizeWas; $("sizeMetric").dispatchEvent(new Event("input")); flush(); Object.assign(_dockOpen, dockWas); selectedTicker = selWas; $("mapGroup").dispatchEvent(new Event("input")); paint(); }
    log(ok, "ranked baskets: every 20 names by the measure one box, highest first, the size box reshapes it, a header charts the basket", note);
  });

  await step("basket line at intraday sizes: a group average charted at 15 minutes has its close and open alone; bought and held, every 15-minute close is 100 x the mean of each member's own 15-minute close by then / its close on the group's first day (by hand); each session's last 15-minute close is that day's daily point", async () => {
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view }, avgWas = $("groupAvg").value;
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig intraday";
      chartGroupAvg("rig intraday", rigRecipe(dates.length - 40, 1, 3), "suite");
      $("groupAvg").value = "hold"; $("groupAvg").dispatchEvent(new Event("change")); flush();
      setView(days(dates.length - 5, dates.length - 1, "15m"), true);
      const drawnOk = await until(() => { const W = drawn(); return selectedTicker === key && !!W && W.bv.n > 20; }, 60000);
      const mem = await groupLanded(key), s0 = dates[dates.length - 6], bought = sgm(key).bought, born = sgm(key).born;
      const addr = seriesQuery(key, "15m", _calT.pre[_dayIdx.get(s0)], undefined, undefined, "hold");
      const [g, gd, ...ms] = await Promise.all([fetch("/candles?" + addr).then(x => x.json()), fetch("/candles?" + seriesQuery(key, "1D", undefined, undefined, undefined, "hold")).then(x => x.json()),
        ...mem.map(t => fetch("/candles?ticker=" + t + "&res=15m&t0=" + _calT.pre[_dayIdx.get(s0)] + "&eth=0").then(x => x.json())), ...mem.map(t => fetch("/candles?ticker=" + t + "&res=1D").then(x => x.json()))]);
      if (g.error) { throw new Error(g.error); }
      const G = g.candles, today = G[G.length - 1].date, M15 = ms.slice(0, mem.length).map(x => x.candles), MD = ms.slice(mem.length).map(x => x.candles);
      const bp = MD.map(D => (D.find(c => c.tEnd === born) || {}).c);   // A CIRCLE IS BORN AT ITS CLOSE (2026-10-28): each member's 1-day close at the moment the group was chosen - one unit of each, worth 100 there
      const closesOnly = G.length > 20 && G.every(c => c.h == null && c.l == null && c.c != null && c.m === undefined) && G.some(c => c.o != null);   // a candle reply is candles: the members' lines are a layer of their own (2026-10-30)
      const ML = await fetch("/indicators?" + addr + "&ind=members").then(x => x.json());   // THE MEMBERS' LINES ARE A LAYER: on the same address as the candles, aligned by construction
      const mcol = mem.map(t2 => (ML.cols || {})["members:" + t2] || null), layerOk = !ML.error && Array.isArray(ML.members) && ML.members.length === mem.length && mem.every(t2 => ML.members.includes(t2)) && mcol.every(a2 => Array.isArray(a2) && a2.length === G.length);
      let n = 0, bad = 0, badM = 0, mSeen = 0, nO = 0, badO = 0;
      const sessions = new Set();
      for (const [kc, c] of G.entries()) {
        if (c.t >= bought && c.date < today) {
          const po = M15.map(C => { const own = C.find(x => x.t === c.t); if (own && own.o != null) { return own.o; } let v = null; for (const x of C) { if (x.t < c.t) { v = x.c; } } return v; });
          if (!po.some(v => v == null) && !bp.some(v => v == null)) { const wantO = 100 * po.reduce((acc, v, i) => acc + v / bp[i], 0) / mem.length; nO++; if (c.o == null || Math.abs(c.o - wantO) > 1e-6 * wantO) { badO++; } }
        }
        if (c.date >= today || c.t < bought) { continue; }   // every candle since the purchase, the session's last one too (2026-10-13, one rule at every size: the line's 15-minute candles say what the members' 15-minute candles say; the 1-day candle, ending at midnight, is its own record and the two are never forced equal)
        const px = M15.map(C => { let v = null; for (const x of C) { if (x.t <= c.t) { v = x.c; } } return v; });   // each member's last 15-minute close by this candle (its own close when it traded in it)
        if (px.some(v => v == null) || bp.some(v => v == null)) { continue; }
        const want = 100 * px.reduce((acc, v, i) => acc + v / bp[i], 0) / mem.length;
        n++; sessions.add(c.date);
        if (Math.abs(c.c - want) > 1e-6 * want) { bad++; }
        if (!layerOk) { badM++; continue; }   // EACH MEMBER'S OWN LINE (2026-10-27): the layer's array per member, one level per candle
        mem.forEach((_t, i) => { const own = M15[i].find(x => x.t === c.t), w = own ? 100 * own.c / bp[i] : null, v2 = mcol[i][kc]; if ((w == null) !== (v2 == null) || (w != null && Math.abs(v2 - w) > 1e-6 * w)) { badM++; } else if (w != null) { mSeen++; } });   // by hand: 100 x its own 15-minute close in this candle over its purchase open; no point where it has no candle
      }
      const dayLine = gd.candles.filter(c => c.t >= bought).length >= 3;   // the 1-day line stands over the same stretch (its own candles, by the members' 1-day closes)
      const memberLines = (() => { paint(); return $("priceChart").dataset.ylog === "1" && $("stockRange").querySelectorAll("span[data-mem]").length === mem.length; })();   // drawn: the title's coloured names, the logarithmic axis
      ok = drawnOk && closesOnly && n > 50 && bad === 0 && nO > 50 && badO === 0 && sessions.size >= 3 && dayLine && badM === 0 && mSeen > 50 && memberLines;
      note = "drawn at 15 minutes=" + drawnOk + " | its close and open alone, no high or low=" + closesOnly + " | " + n + " 15-minute closes over " + sessions.size + " sessions by hand from the members' own 15-minute closes, mismatches " + bad + " | " + nO + " 15-minute opens by hand from the members' own, mismatches " + badO + " | the 1-day line over the stretch=" + dayLine;
      note += " | each member's own line (the members layer on the same address, " + (layerOk ? "aligned" : "NOT aligned") + "): 100 x its 15-minute close / its birth close at " + mSeen + " points, none where it has no candle, by hand: " + (badM === 0) + " | drawn: coloured names in the title and a logarithmic axis=" + memberLines;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("groupAvg").value = avgWas; $("groupAvg").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "basket line at intraday sizes: its close and open alone, every 15-minute close by hand from the members' own", note);
  });

  // new record, the reply already held - THE SERVED FACTS ARE THE REPLY'S, so nothing has to land again for the title and the lines.
  await step("a group charted again from the store: the same recipe under a new record draws its served title and its members' lines", async () => {
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig again", R = rigRecipe(dates.length - 40, 1, 3);
      chartGroupAvg("rig again", R, "suite");
      const mem = await groupLanded(key);
      const first = await until(() => { paint(); const W = drawn(); return !!W && selectedTicker === key && +$("priceChart").dataset.members === (mem || []).length; }, 60000);
      chartGroupAvg("rig other", rigRecipe(dates.length - 60, 1, 3), "suite");
      await groupLanded("⌀rig other");
      await until(() => { paint(); const W = drawn(); return !!W && selectedTicker === "⌀rig other"; }, 60000);
      chartGroupAvg("rig again", R, "suite");                      // the same recipe: a new record, the entry already in the store - nothing lands again
      const again = await until(() => { paint(); const W = drawn(); return !!W && selectedTicker === key && /\d+ names, /.test($("stockRange").textContent) && +$("priceChart").dataset.members === (mem || []).length && $("stockRange").querySelectorAll("span[data-mem]").length === (mem || []).length; }, 30000);
      const strokes = [...$("priceChart").querySelectorAll("path")].map(p => p.getAttribute("stroke") || "").filter(s => s.startsWith("oklch("));   // the members' lines: the only oklch strokes on the page
      const names = [...$("stockRange").querySelectorAll("span[data-mem]")].map(sp => sp.style.color);
      const wheel = strokes.length === (mem || []).length && new Set(strokes).size === strokes.length && names.length === strokes.length && new Set(names).size === names.length;   // A MEMBER'S COLOUR IS ITS PLACE ON THE WHEEL (2026-10-28): every member its own hue, in the pane and in the title
      const paths = [...$("priceChart").querySelectorAll("path")], memIx = paths.map((p, i) => (p.getAttribute("stroke") || "").startsWith("oklch(") ? i : -1).filter(i => i >= 0);   // THE MEMBERS ARE THE CONTEXT (2026-10-28): every member's line at the token's opacity, every one drawn before the group's own line
      const veiled = memIx.length > 0 && memIx.every(i => paths[i].getAttribute("stroke-opacity") === tone("member-line-opacity"));
      const lineIx = paths.map((p, i) => p.getAttribute("stroke") === tone("ink-2") ? i : -1).filter(i => i >= 0), beneath = lineIx.length > 0 && Math.max(...memIx) < Math.max(...lineIx);
      ok = !!mem && mem.length >= 2 && first && again && wheel && veiled && beneath;
      note = (mem || []).length + " members served · first chart drew their lines=" + first + " · charted again from the store: the line says names and the averaging=" + /\d+ names, /.test($("stockRange").textContent) + ", members' lines drawn=" + $("priceChart").dataset.members + ", coloured names=" + $("stockRange").querySelectorAll("span[data-mem]").length + " · every member its own hue (pane and title)=" + wheel + " · every member's line at the token's opacity=" + veiled + ", drawn beneath the group's line=" + beneath;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); flush(); }
    log(ok, "a group charted again from the store: the same recipe under a new record draws its served title and its members' lines", note);
  });

  // wall is the series' first candle, SERVED - a ⌀ group's line has its past before its birth, so its first candle is the line's own,
  // never the birth; "start" lands on that candle.
  await step("a circle's chart scrolls back past its birth: the drag's wall is the line's served first candle, and start lands on it", async () => {
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig wall", R = rigRecipe(dates.length - 40, 1, 3);
      setView(days(dates.length - 30, dates.length - 1, "1D"), true);
      chartGroupAvg("rig wall", R, "suite");
      const mem = await groupLanded(key);
      await slotsLoad("1D");
      await until(() => { paint(); const W = drawn(); return !!W && selectedTicker === key && !W.pending && W.bv.first != null; }, 60000);
      const sg = servedGroup(key), born = sg ? sg.born : null, first = sg ? sg.first : null, W0 = drawn();
      const served = first != null && born != null && first < born;        // the reply's first candle lies before the birth: the line has its past
      const wall = !!W0 && W0.bv.first === first;                            // the drawn series' wall is the served first candle, nothing else
      const n0 = W0 ? W0.b - W0.a + 1 : 0;
      const pc = $("priceChart"), r = pc.getBoundingClientRect(), y = r.top + r.height / 2, perBar = Math.max(0.4, ((pc.clientWidth || 700) - 50) / Math.max(1, n0)), x0 = r.left + 40;
      pc.dispatchEvent(new MouseEvent("mousedown", { clientX: x0, clientY: y, bubbles: true }));
      for (let k = 1; k <= 4; k++) { window.dispatchEvent(new MouseEvent("mousemove", { clientX: x0 + Math.round(perBar * 20 * k), clientY: y, bubbles: true })); }   // 80 slots back: past the birth, 40 trading days back
      window.dispatchEvent(new MouseEvent("mouseup", { clientX: x0 + Math.round(perBar * 80), clientY: y, bubbles: true }));
      const back = await until(() => { paint(); const W = drawn(); return !!W && !W.pending && W.a >= 0 && W.b - W.a + 1 === n0 && view.b !== "live" && view.b < born; }, 30000);   // the window ended before the birth, its slots kept and drawn
      const endedAt = view.b;
      stepToStart();
      const atStart = await until(() => { paint(); const W = drawn(); return !!W && !W.pending && view.b !== "live" && view.a <= first && first < view.b; }, 60000);   // the window ends with the line's first candle
      ok = !!mem && served && wall && back && atStart;
      note = (mem || []).length + " members · served first " + (first == null ? "none" : nyLabel(first)) + " before the birth " + (born == null ? "none" : nyLabel(born)) + "=" + served + " · the drawn wall is the served first=" + wall
        + " · dragged 80 slots back: the window ends " + (endedAt === "live" ? "live" : nyLabel(endedAt)) + ", before the birth with its " + n0 + " slots drawn=" + back + " · start: the window holds the first candle=" + atStart;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { delete INSTR["⌀rig wall"]; selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); flush(); }
    log(ok, "a circle's chart scrolls back past its birth: the drag's wall is the line's served first candle, and start lands on it", note);
  });

  // slots of the size's own list across the stretch asked; a drag past the loaded stretch keeps the window's slot count on screen with
  // the slots still on their way empty, and the landing fills them without moving the axis; every drawn candle sits at its slot's start.
  await step("a window never dilates: dragged past the loaded stretch it keeps its slot count while the candles are on their way, the landing moves no axis, every candle sits at its slot", async () => {
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; exitStack(); selectedTicker = ID.AAPL;
      setView(days(dates.length - 60, dates.length - 1, "1D"), true); paint();
      await slotsLoad("1D");
      const landedHere = () => until(() => { const W = drawn(); return !!W && !W.pending && !!W.bv.src && !W.bv.src.loading && W.b >= W.a && W.bv.candleFrom(W.a) >= 0; }, 60000);
      await landedHere();
      const W0 = drawn(), n0 = W0.b - W0.a + 1, firstT0 = slotMs(W0.bv, W0.a)[0];
      const pc = $("priceChart"), r = pc.getBoundingClientRect(), y = r.top + r.height / 2, perBar = Math.max(0.4, ((pc.clientWidth || 700) - 50) / Math.max(1, n0)), x0 = r.left + 40;
      const back = n0 * 6;                                                   // six windows back: past the stretch asked for this window (its grid holds about one window on each side)
      pc.dispatchEvent(new MouseEvent("mousedown", { clientX: x0, clientY: y, bubbles: true }));
      for (let k = 1; k <= 6; k++) { window.dispatchEvent(new MouseEvent("mousemove", { clientX: x0 + Math.round(perBar * back * k / 6), clientY: y, bubbles: true })); }
      window.dispatchEvent(new MouseEvent("mouseup", { clientX: x0 + Math.round(perBar * back), clientY: y, bubbles: true }));
      paint();
      const W1 = drawn(), aMs = view.a, bMs = view.b;                        // the frame the moment after the drag: the window's slots, the candles still on their way
      const kept = !!W1 && W1.b - W1.a + 1 === n0 && slotMs(W1.bv, W1.a)[0] === aMs && slotMs(W1.bv, W1.b)[1] === bMs;   // the drawn axis IS the window asked, slot for slot
      const loading = !!W1 && W1.pending;
      const range1 = $("stockRange").textContent;
      await landedHere();
      const W2 = drawn();
      const still = !!W2 && W2.b - W2.a + 1 === n0 && slotMs(W2.bv, W2.a)[0] === aMs && slotMs(W2.bv, W2.b)[1] === bMs && view.a === aMs && view.b === bMs;   // the landing moved nothing
      let filled = 0, seated = 0;
      for (let k = W2.a; k <= W2.b; k++) { const c = W2.bv.candles[k]; if (c) { filled++; if (c.t === W2.bv.starts[k]) { seated++; } } }
      const every = filled === n0 && seated === n0 && W2.bv.misplaced === 0;
      ok = kept && loading && still && every;
      note = "window " + n0 + " slots at " + nyLabel(firstT0) + " · dragged " + back + " slots back to " + nyLabel(aMs) + ": the frame right after keeps " + (W1 ? W1.b - W1.a + 1 : "?") + " slots on the asked axis=" + kept + ", said loading=" + loading + " (range: " + range1.slice(0, 70) + ") · landed: axis unmoved=" + still + ", " + filled + " of " + n0 + " slots filled, " + seated + " seated at their slot's start, misplaced " + (W2 ? W2.bv.misplaced : "?");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); flush(); }
    log(ok, "a window never dilates: dragged past the loaded stretch it keeps its slot count while the candles are on their way, the landing moves no axis, every candle sits at its slot", note);
  });

  // decimals, the window's last close tagged on the axis with a dotted line across in the move's colour, the time axis in tiers - a tick
  // names the smallest unit that turned since the tick before - and the crosshair as tags on both axes.
  await step("the axes as IBKR shows them: price labels on the right at round steps with two decimals, the last close tagged on the axis with its line, the time axis in tiers naming the smallest unit that turned, the crosshair as tags on both axes", async () => {
    const tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; exitStack(); selectedTicker = ID.AAPL;
      setView(days(dates.length - 126, dates.length - 1, "1D"), true); paint();
      await until(() => { const W = drawn(); return !!W && !W.pending && W.bv.candleFrom(W.a) >= 0 && $("priceChart").querySelectorAll("text.xtick").length > 0 && $("priceChart").querySelectorAll("text.lasttag").length > 0; }, 60000);
      const W = drawn(), svg = $("priceChart"), Wpx = svg.clientWidth, texts = [...svg.querySelectorAll("text")];
      const yl = texts.filter(t => t.classList.contains("ytick")), vals = yl.map(t => +t.textContent.replace(/,/g, "")).sort((p, q) => p - q);
      const right = yl.length >= 3 && yl.every(t => +t.getAttribute("x") > Wpx * 0.85 && t.getAttribute("text-anchor") === "start");
      const twoDec = yl.every(t => /\.\d\d$/.test(t.textContent));
      const steps = vals.slice(1).map((v, i) => v - vals[i]), s0 = steps[0] || 0, mag = s0 > 0 ? Math.pow(10, Math.floor(Math.log10(s0))) : 1, mant = s0 / mag;
      const roundSteps = steps.length > 0 && steps.every(s => Math.abs(s - s0) < 1e-6 * Math.max(1, s0)) && [1, 2, 2.5, 5].some(k => Math.abs(mant - k) < 1e-6);
      const lk = W.bv.candleTo(W.b), lastC = lk >= 0 ? W.bv.entryCandles[lk].c : null, want = lastC == null ? "" : fmtNum(lastC, 2);
      const tag = texts.find(t => t.classList.contains("lasttag")), tagOk = !!tag && tag.textContent === want && +tag.getAttribute("x") > Wpx * 0.85;
      const line = [...svg.querySelectorAll("line.lastline")][0], lineOk = !!line && !!tag && Math.abs(+line.getAttribute("y1") - (+tag.getAttribute("y") - 3)) < 1.01 && line.getAttribute("stroke-dasharray") === "2,3";
      const xt = texts.filter(t => t.classList.contains("xtick")), MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      const forms = xt.length >= 3 && xt.every(t => /^(\d{4}|[A-Z][a-z]{2}|\d{1,2}|\d\d:\d\d)$/.test(t.textContent));
      let tiers = 0, tierBad = [];
      for (let i = 1; i < xt.length; i++) {                                   // by hand: the smallest unit that turned since the tick before, from the slots' own words
        const s = W.bv.labelAt(+xt[i].dataset.bar), p = W.bv.labelAt(+xt[i - 1].dataset.bar);
        const wantL = s.slice(0, 4) !== p.slice(0, 4) ? s.slice(0, 4) : s.slice(0, 7) !== p.slice(0, 7) ? MON[+s.slice(5, 7) - 1] : s.slice(0, 10) !== p.slice(0, 10) ? String(+s.slice(8, 10)) : s.slice(11, 16);
        if (xt[i].textContent === wantL) { tiers++; } else { tierBad.push(xt[i].textContent + "!=" + wantL); }
      }
      const boxes = xt.map(t => t.getBBox()).sort((p, q) => p.x - q.x), apart = boxes.every((bx, i) => i === 0 || bx.x >= boxes[i - 1].x + boxes[i - 1].width);
      const r = svg.getBoundingClientRect();
      svg.dispatchEvent(new MouseEvent("mousemove", { clientX: r.left + r.width * 0.45, clientY: r.top + r.height * 0.5, bubbles: true }));
      const g = svg.querySelector("g.axtags"), yt = g && g.querySelector("text.ytag"), xtg = g && g.querySelector("text.xtag");
      const labels = new Set(); for (let k = W.a; k <= W.b; k++) { labels.add(W.bv.labelAt(k)); }
      const tagsOn = !!g && g.getAttribute("opacity") === "1" && !!yt && /\d\.\d\d$/.test(yt.textContent) && !!xtg && labels.has(xtg.textContent);
      svg.dispatchEvent(new MouseEvent("mouseleave", { bubbles: false }));
      const tagsOff = !!g && g.getAttribute("opacity") === "0";
      const vl = [...$("volChart").querySelectorAll("text.ytick")], volRight = vl.length === 0 || vl.every(t => +t.getAttribute("x") > $("volChart").clientWidth * 0.85);
      ok = right && twoDec && roundSteps && tagOk && lineOk && forms && tierBad.length === 0 && tiers >= 2 && apart && tagsOn && tagsOff && volRight;
      note = yl.length + " price labels on the right=" + right + ", two decimals=" + twoDec + ", round steps of " + s0 + "=" + roundSteps + " · last close " + want + " tagged=" + tagOk + " with its dotted line=" + lineOk
        + " · " + xt.length + " time ticks " + xt.map(t => t.textContent).join(" ") + ": forms=" + forms + ", " + tiers + " named by the unit that turned" + (tierBad.length ? " (BAD " + tierBad.slice(0, 3).join(", ") + ")" : "") + ", apart=" + apart
        + " · crosshair tags " + (yt ? yt.textContent : "?") + " / " + (xtg ? xtg.textContent : "?") + " shown=" + tagsOn + ", hidden on leave=" + tagsOff + " · volume labels on the right=" + volRight;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); flush(); }
    log(ok, "the axes as IBKR shows them: price labels on the right at round steps with two decimals, the last close tagged on the axis with its line, the time axis in tiers naming the smallest unit that turned, the crosshair as tags on both axes", note);
  });

  // a plain symbol): the server stamps each earnings and dividend row with the id of the security holding its symbol today; the pane
  // filters by id, labels by the record's name and charts on click.
  await step("events: an S&P name's confirmed earnings show under S&P 500, by its security id, with its name and a chart link", async () => {
    const back = await stage({ panels: ["events"] });   // the step's own stage (self-contained)
    try {
      const univWas = $("evUniv").value;
      let ok = false, note = "";
      try {
        await until(() => !!evFeed(), 180000);   // THE PAGE'S OWN FEED (2026-11-02: the step had fetched the reply itself and handed it to the page - the page's own ask was never tested)
        const d = evFeed();
        if (!d) { throw new Error("the page's schedule never landed"); }
        if (d.err) { throw new Error(d.err); }
        const today = _nyLabel.format(Date.now()), end = new Date(Date.now() + 45 * 86400e3).toISOString().slice(0, 10);
        const ids = new Set(stocks.map(s => s.t)), rows = (d.earnings || []).filter(r => r.id && ids.has(r.id) && r.date >= today && r.date <= end);
        const stamped = (d.earnings || []).filter(r => r.id).length, total = (d.earnings || []).length;
        if (!rows.length) { ok = stamped > 0; note = total + " confirmed rows, " + stamped + " of them a security's; none of the S&P's in the window - nothing to list (the quiet weeks)"; }
        else {
          $("evUniv").value = "sp"; paint();
          const r0 = rows.sort((x, y) => x.date.localeCompare(y.date))[0], row = $("eventsBody").querySelector('.erow[data-tk="' + r0.id + '"]'), inst = INSTR[r0.id];
          const listed = !!row && !!inst && row.textContent.includes(inst.name) && row.textContent.includes(tickerOf(r0.id)) && row.textContent.includes("earnings");
          $("evUniv").value = "market"; paint();
          const rowM = $("eventsBody").querySelector('.erow[data-tk="' + r0.id + '"]'), sameUnderMarket = !!rowM && rowM.textContent.includes(inst.name);
          ok = listed && sameUnderMarket;
          note = total + " confirmed rows, " + stamped + " a security's, " + rows.length + " of the S&P's in the window · " + tickerOf(r0.id) + " on " + r0.date + " listed under S&P 500 by its id with its name and a chart link=" + listed + " · the same row under whole market=" + sameUnderMarket;
        }
      } catch (e) { note = "THREW: " + (e && e.message || e); }
      finally { $("evUniv").value = univWas; paint(); }
      log(ok, "events: an S&P name's confirmed earnings show under S&P 500, by its security id, with its name and a chart link", note);
    } finally { back(); }
  });

  await step("basket traded at an intraday size: a MACD cross rule on a group average at 15 minutes - drawn, no refusal; every entry is the candle after an up-cross of the served MACD on the line, every exit after a down-cross; a trade's % by hand from the members' own 15-minute candles: equal at the entry candle's open, back to equal at every next open it holds through (rebalanced each candle), sold at the exit candle's open", async () => {
    const keep = activeInds.filter(d => !d.auto), tkWas = selectedTicker, dockWas = _dockOpen.chart, viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.chart = true; 
      const key = "⌀rig 15m trade";
      chartGroupAvg("rig 15m trade", rigRecipe(dates.length - 30, 1, 3), "suite");
      setView(days(dates.length - 5, dates.length - 1, "15m"), true);
      const mc = chipOf({ key: "macd", id: _indSeq++, color: "#4cc9f0" });
      const d = RX(chipOf({ key: "rule", id: _indSeq++, color: pickIndColor(), rule: { buy: [{ when: { chip: mc.id, what: "cross_up_signal", obj: null }, while: [] }], sell: [{ when: { chip: mc.id, what: "cross_down_signal", obj: null }, while: [] }] } }), "next_open", "next_open");
      activeInds.push(mc, d); flush();
      const legend = () => $("priceChart").textContent;
      const drawnOk = await until(() => { paint(); return selectedTicker === key && !legend().includes("not drawn") && /[+\-\u2212]\d+\.\d%/.test(legend()); }, 90000);
      const mem = sgm(key).members || [], s0 = dates[dates.length - 11], sp = indSpec(d, 0, 10), ms = indSpec(mc, 0, 10), addr = seriesQuery(key, "15m", _calT.pre[_dayIdx.get(s0)], undefined, undefined, groupLens(key));
      const [r, line, ...mc15] = await Promise.all([fetch("/indicators?" + addr + "&ind=" + [sp, ms].map(encodeURIComponent).join(",")).then(x => x.json()), fetch("/candles?" + addr).then(x => x.json()),
        ...mem.map(t => fetch("/candles?ticker=" + t + "&res=15m&t0=" + _calT.pre[_dayIdx.get(s0)] + "&eth=0").then(x => x.json()))]);
      if (r.error || (r.meta && r.meta[sp] && r.meta[sp].error)) { throw new Error(r.error || r.meta[sp].error); }
      const Lc = line.candles, today = Lc[Lc.length - 1].date, M = r.cols[ms + ":line"], G = r.cols[ms + ":sig"], R = (r.rects || {})[sp] || [];
      const known = (...v) => v.every(x => x != null);
      const up = e => known(M[e - 1], G[e - 1], M[e], G[e]) && M[e - 1] <= G[e - 1] && M[e] > G[e];
      const dn = e => known(M[e - 1], G[e - 1], M[e], G[e]) && M[e - 1] >= G[e - 1] && M[e] < G[e];
      const done = R.filter(x => x.why !== "open" && Lc[x.b].date < today);
      const entriesOk = R.filter(x => x.a >= 2 && Lc[x.a].date < today).every(x => up(x.a - 1)), exitsOk = done.filter(x => x.b >= 2).every(x => dn(x.b - 1));   // a cross is read from two served candles (the one before it and its own): an entry on the window's second candle crossed on its first, whose predecessor lies before the window - no served value to hold it to (a run starts at the series' first candle)
      const openAt = mc15.map(x => new Map(x.candles.map(c => [c.t, c.o]))), closeAt = mc15.map(x => new Map(x.candles.map(c => [c.t, c.c])));
      let n = 0, bad = 0; const mism = [];
      for (const x of done.filter(x => x.a >= 0)) {               // entered on the chart: its members' own opens there
        const ta = Lc[x.a].t, tb = Lc[x.b].t, ea = openAt.map(m => m.get(ta)), eb = openAt.map(m => m.get(tb)), ks = [];
        for (let k = x.a; k <= x.b - 2; k++) { ks.push(k); }       // the decisions it holds through: each candle's end from its entry candle's to the one before the exit's
        if (ea.some(v => v == null) || eb.some(v => v == null) || ks.some(k => closeAt.some(m => m.get(Lc[k].t) == null) || openAt.some(m => m.get(Lc[k + 1].t) == null))) { continue; }   // a member with no trade in a candle of the trade: not this check's case
        // through, back to equal at the next open - a buy for the value short of 1/n of its worth at the decision's closes, a sale of the shares over it
        const q = ea.map(v => (1 / mem.length) / v); let cash = 0;
        for (const k of ks) {
          const c = closeAt.map(m => m.get(Lc[k].t)), o = openAt.map(m => m.get(Lc[k + 1].t)), V = cash + q.reduce((acc, qi, i) => acc + qi * c[i], 0);
          for (let i = 0; i < q.length; i++) { const dl = V / mem.length - q[i] * c[i]; if (dl > 1e-9 * V) { q[i] += dl / o[i]; cash -= dl; } else if (dl < -1e-9 * V) { const s_ = Math.min(q[i], -dl / c[i]); q[i] -= s_; cash += s_ * o[i]; } }
        }
        const want = 100 * (cash + q.reduce((acc, qi, i) => acc + qi * eb[i], 0) - 1);
        n++;
        if (Math.abs(x.pct - want) > 1e-6) { bad++; mism.push(nyLabel(ta) + "->" + nyLabel(tb) + " engine " + x.pct.toFixed(4) + " hand " + want.toFixed(4) + " (in " + ea.map(v => v.toFixed(2)).join("/") + " out " + eb.map(v => v.toFixed(2)).join("/") + ")"); }   // a failure's evidence is never cut
      }
      ok = drawnOk && R.length >= 3 && entriesOk && exitsOk && n >= 2 && bad === 0 && sp.startsWith("rule:");
      note = "drawn at 15 minutes, no refusal=" + drawnOk + " | " + R.length + " trades: every entry after an up-cross=" + entriesOk + ", every exit after a down-cross=" + exitsOk + " | " + n + " trades' % by hand from the members' own 15-minute candles (back to equal at every next open), mismatches " + bad + (mism.length ? " [" + mism.join("; ") + "]" : "");
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { activeInds = keep.slice(); selectedTicker = tkWas; _dockOpen.chart = dockWas; setView(viewWas, true); paint(); }
    log(ok, "basket traded at an intraday size: a MACD cross rule on a group average at 15 minutes, entries after up-crosses, each trade's % by hand from the members' own 15-minute candles, back to equal at every next open it holds through", note);
  });

  await step("treemap headers: click charts the ⌀ group average", async () => {
    const back = await stage({ chart: ID.AAPL });   // the step's own stage (self-contained)
    try {
      const selWas = selectedTicker, chartWas = _dockOpen.chart;
      // (a) The index itself is SERVER-computed now (candles.group_index — its rigged construction, 100→120→120
      // with a null where only one member has data, is `python viz/candles.py --test`). Here: a real 2-member
      // group through the real path must land server candles whose base bar is exactly 100 and whose header
      // says "group avg" — the browser holds only the group's identity, never a series.
      const viewWas = { ...view };                    // THE RIG READS 1-DAY CANDLES over the whole history (its past and its first day): the window set for the measurement, restored after
      setView({ a: null, b: "live", res: "1D", period: "max" }, true); paint();
      const sliderWas = $("slider").value; thumb("slider", dates.length - 300);   // THE IMPOSSIBLE PERIOD (2026-09-15): the group begins the day after the cursor, so the cursor must sit before the live edge to chart anything
      chartGroupAvg("rig grp", rigRecipe(dates.length - 300, 1, 2), "suite"); paint();
      let gk = null;                                  // the group's candle entry: asked by the chart list at the frame the pick makes - looked for at every try
      await until(() => { gk = gk || Object.keys(_candleS.map).find(k => { const e = _candleS.map[k]; return !!(e && e._args && e._args[0] === "⌀rig grp"); }); const e = gk && _candleS.map[gk]; return e && !e.loading && e.candles && e.candles.length; }, 120000); paint();
      const ge = gk && _candleS.map[gk], gc = ge && ge.candles ? ge.candles : [];
      const noSeries = ["px", "c", "o", "h", "l", "vol", "vw", "mfm"].every(k => !(k in (INSTR["⌀rig grp"] || {})));   // the group is IDENTITY only in the browser (name, members, universe): no series key of any kind
      await groupLanded("⌀rig grp");
      const fromD = dates[dates.length - 300 + 1], g0 = gc.findIndex(c => c.date === fromD);
      const rmem = sgm("⌀rig grp").members || [], rown = {};
      for (const t of rmem) { const d = await (await fetch("/candles?ticker=" + t + "&res=1D")).json(); rown[t] = new Map(d.candles.map(c => [c.date, c])); }
      const prevD = dates[dates.length - 300], mean = f => rmem.reduce((m, t) => m + f(rown[t].get(fromD), rown[t].get(prevD)), 0) / rmem.length;
      const want1 = rmem.length >= 2 ? 100 * mean((b, p) => b.c / p.c) : null;   // REBALANCED, 100 AT ITS BIRTH (A CIRCLE IS BORN AT ITS CLOSE, 2026-10-28): the close it was chosen at is 100, so its first close after reads 100 x the mean of close / birth close
      const wantO = rmem.length >= 2 ? 100 * mean((b, p) => b.o / p.c) : null;   // ITS OPEN IS ITS OWN LINE'S (2026-11-04): the level before x the mean of each member's open / its close before
      const rigOk = gc.length > 2 && g0 > 0 && want1 != null && Math.abs(gc[g0].c - want1) < 1e-9 * want1 && wantO != null && Math.abs(gc[g0].o - wantO) < 1e-9 * wantO && gc[g0].h == null && gc[g0].v == null && noSeries && gc[0].date < fromD && sgm("⌀rig grp").bought === _calT.pre[dates.length - 300 + 1]
        && seriesQuery("⌀rig grp", "1D").includes("recipe=") && !seriesQuery("⌀rig grp", "1D").includes("tickers=");   // 100 ON THE FIRST SESSION AFTER THE CLOSE IT WAS CHOSEN AT, its past before it (2026-10-08); closes only (o/v null = unknown, not zero); no client series; the address is the recipe, never the names
      thumb("slider", sliderWas);
      const rigShown = $("stockTk").textContent.startsWith("⌀rig grp") && $("stockTk").textContent.includes("group line");
      const watchHid = $("watchAdd").style.display === "none";
      // (b) the real header path on the TREE — BOTH depths (a root mass, then a sub-mass inside one), and through the browser's own
      // HIT-TEST: elementFromPoint at the label's center must resolve to the header text, and the
      // click is dispatched ON THE HIT. A synthetic dispatch on the element itself bypasses
      // pointer-events entirely — .sector-label{pointer-events:none} shipped invisible to exactly
      $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); paint();
      // LAYOUT NORMALIZATION (2026-08-29): this check asserts header CLICKABILITY, but its pass rode on the
      // INHERITED dock splits — with enough panels open the map narrows until every tight-core block is under
      // the 52px label floor and the tspans are legitimately empty (labels hide when there is no room; that is
      // presentation, not the regression this check exists for). Same precedent as exempting the suite's own
      // log box: give the map its room for the measurement, restore the user's layout after.
      const dockWas = { ..._dockOpen }, panelWas = panelOpen;
      for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
      panelOpen = false;                             // the strategy side panel eats map WIDTH too — it is the difference between labeled and label-less tight cores
      paint();
      const grpTexts = sel => [...$("map").querySelectorAll(sel)].filter(t2 => { const d2 = d3.select(t2).datum(), s = t2.querySelector("tspan"); return d2 && d2.data && d2.data.nd && s && s.textContent.trim(); });   // a MASS's header (its datum carries the node), with its name still on it
      const t0k = spent();
      while (spent() - t0k < 400000 && !(grpTexts("text.sector-label").length && grpTexts("text.sub-label").length)) {   // PASSIVE wait (15f lesson): the compute repaints via its own callback
        await new Promise(r => setTimeout(r, 500));
      }
      const hitClick = cands => {                     // first candidate whose center hit-tests to ITSELF gets the click, on the hit element — none hit-testable = the pointer-events regression (the suite's box takes no hit: an APP element covering a header fails honestly)
        for (const el of cands.slice(0, 6)) {
          const r = el.querySelector("tspan").getBoundingClientRect();
          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          if (hit && (hit === el || el.contains(hit))) { hit.dispatchEvent(new MouseEvent("click", { bubbles: true })); return el; }
        }
        return null;
      };
      const clickDepth = async sel => {
        const el = hitClick(grpTexts(sel));
        if (!el) { return { ok: false, note: sel + ": no header hit-testable (pointer-events?)" }; }
        const dat = d3.select(el).datum(), want = (function m(n) { let o = [...(n.atoms || [])]; for (const c of (n.children || [])) { o = o.concat(m(c)); } return o; })(dat.data.nd);   // THE BOX'S MEMBERS, from the tree the page drew
        paint();
        const key = selectedTicker || "";
        await groupLanded(key, 120000);                 // the members arrive with the server's reply to the group's recipe
        const ci = INSTR[key], sv = sgm(key);         // the record (its recipe) and the served facts (the reply's)
        paint();
        const served = sv.members ? sv.members.slice().sort().join(",") : "";
        const same = served.length > 0 && served === (dat.data.own ? (dat.data.nd.atoms || []) : want).slice().sort().join(",");
        const titled = /\d+ names, /.test($("stockRange").textContent);   // the title names what was served - N names and the averaging - never the box's label (the header the page drew from the reply)
        const ok = key.startsWith("⌀") && ci && ci.synth && sv.members && sv.members.length >= 2 && ci.name.includes("clusters") && same && titled;   // the mass's FULL membership, named for the window it was cut over
        if (ci) { delete INSTR[key]; }
        return { ok, note: key + " (" + (sv.members ? sv.members.length : "?") + " served, the box's " + want.length + ", the same=" + same + ", titled=" + titled + ")" };
      };
      const d1 = await clickDepth("text.sector-label"), d2 = await clickDepth("text.sub-label");   // a root mass's header, then a sub-mass's header inside one
      delete INSTR["⌀rig grp"];
      $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); flush();
      Object.assign(_dockOpen, dockWas); panelOpen = panelWas;   // the user's dock layout back exactly as inherited
      selectedTicker = selWas; _dockOpen.chart = chartWas; view = viewWas; _applyView(); paint();
      log(rigOk && rigShown && watchHid && d1.ok && d2.ok, "treemap headers: click charts the ⌀ group average",
          (rigOk ? "server group candles: 100 at its first day's open, closes-only, no client series" : "group candles " + (gc.length ? "first day " + (g0 > 0 ? gc[g0].c : "none") + " want " + want1 + " o=" + gc[0].o + " v=" + gc[0].v : "NOT LANDED") + " clientSeries=" + !noSeries) +
          " · shown=" + rigShown + " watchHidden=" + watchHid + " · root mass " + d1.note + " · sub-mass " + d2.note);
    } finally { back(); }
  });

  // THE PANE'S MASS IS A RECIPE TOO (2026-10-08): a still click on a mass of the co-move pane charts the node of the tree the pane shows, its
  // window ending at that tree's close - the server's members equal the mass's own, and the group is born at that close.
  await step("co-move pane: a click on a mass charts its recipe - the server's members equal the mass's whole membership, born at the close the pane's tree ends on", async () => {
    const dockWas = { ..._dockOpen }, selWas = selectedTicker, uniWas = cmUniverse(), viewWas = { ...view };
    let ok = false, note = "";
    try {
      _dockOpen.comove = true; 
      setView(days(dates.length - 126, dates.length - 1, "1D"), true);   // the chart at 1-day candles: the step is about the mass's members and its birth; a cluster of hundreds at candles inside the day builds its line from every member's minutes (minutes of waiting - an owed cost, not this step's)
      if (cmUniverse() !== "sp500") { $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input")); flush(); }
      const el = $("comovemap");
      const target = () => {                          // a mass whose centre hit-tests to itself (the pane's own pick rule: the nearest hit within its radius)
        const z = paneZ(), H = _cmvHit || [];
        for (const q of H.filter(q2 => q2 && q2.nd).sort((a, b) => b.cnt - a.cnt)) {
          let best = -1, bd = 1e9;
          for (const h of H) { const d = Math.hypot(q.x - h.x, q.y - h.y); if (d <= h.r + 3 / z.k && d < bd) { bd = d; best = h.k; } }
          if (best === q.k) { return q; }
        }
        return null;
      };
      await until(() => { flush(); return _cmw.uni === "sp500" && el.clientWidth > 0 && !!target(); }, 400000);
      const q = target(), z = paneZ(), r = el.getBoundingClientRect(), want = _cmwMembers(q.nd).slice().sort().join(), wb = _cmw.k, wbMs = _cmw.b;   // the pane's OWN moment: at the live edge the latest traded moment, not the day's slot end (the carry step's lesson, 2026-10-26; this step passed in full runs only because earlier steps had left the pane's cursor in the past)
      const at = { clientX: r.left + q.x * z.k + z.tx, clientY: r.top + q.y * z.k + z.ty, bubbles: true };
      el.dispatchEvent(new MouseEvent("mousedown", at)); el.dispatchEvent(new MouseEvent("mouseup", at));
      const key = selectedTicker || "", got = await groupLanded(key, 400000), inst = INSTR[key] || {};   // a cluster's members as of a past day are computed cold on the server (minutes for the whole index - the owed cost noted 2026-10-12): the wait the tree itself gets
      ok = key.startsWith("⌀") && !!got && got.slice().sort().join() === want && sgm(key).born === wbMs;
      note = "clicked the mass " + q.nm + " (" + q.cnt + ") -> " + key + " | the server's members = the mass's own " + (got ? got.length : "-") + ": " + (!!got && got.slice().sort().join() === want) + " | born " + sgm(key).born + " = the pane's tree close " + dates[wb];
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { if (cmUniverse() !== uniWas) { $("cmUniverse").value = uniWas; $("cmUniverse").dispatchEvent(new Event("input")); flush(); } Object.assign(_dockOpen, dockWas); selectedTicker = selWas; setView(viewWas, true); paint(); }
    log(ok, "co-move pane: a click on a mass charts its recipe - the server's members equal the mass's whole membership, born at the close the pane's tree ends on", note);
  });

  // 15L — ego treemap: the charted stock's own neighbourhood, as of the CURSOR date. Pins the three
  // things that make it honest rather than decorative: the focus FOLLOWS the chart, the crowd is a
  // per-bar fact (a different cursor date must give a different set — an "as of today" set drawn on a
  // scrubbed map is exactly the ÷cluster badge mistake), and under "co-move weight" the AREA RATIO
  // equals the WEIGHT RATIO (the min-max normalisation every other metric uses would stretch any band
  // onto 100:1 — dramatic and false for a metric whose point is "this is the share being subtracted").
  // lost most of their names - a 0 alignment (no EMA pair bullish, a sell-off's fact) was treated as "no tile" - and the survivors'
  // tiles ballooned). Law: under equal tiles a zero or a negative is a rank, never a missing tile; the drawn count equals the names
  // with both a measure and a colour value. Alignment also declares zero a real value, so the area mode keeps them too.
  await step("equal tiles draw every valued name: a zero measure is a rank, not a missing tile", async () => {
    const wasSize = $("sizeMetric").value, wasRank = rankOn();
    let okEq = false, okArea = false, note = "";
    try {
      $("sizeMetric").value = "align"; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true })); flush(); setRank(true); paint();
      await until(() => /^\d+ stocks/.test($("status").textContent) && $("map").querySelectorAll("g.leaf").length > 10, 60000); paint();
      const i = paneT("map"), mem = (setMembers($("mapUniverse").value, i) || stocks).map(s => s.t);   // the cursor's moment
      const uniK = $("mapUniverse").value === "sp500" ? "sp500" : $("mapUniverse").value, pick = pre => { const key = Object.keys(_deriveCache).find(k2 => k2.startsWith(pre)); return key ? (_deriveCache[key] || {}) : {}; };   // the map's OWN served values for this cursor (its windows are the metric's business - a winFree metric like alignment carries its own): read the store by prefix, never re-derive the key
      const preS = "align|" + uniK + "|" + curKey(i) + "|", colW = $("colorOffset").value || "-21", colR = $("colRes").value;   // the store is keyed by the cursor's moment; the colour read through the page's own accessor with the control's window and size (a prefix pick took the freeze step's since-freeze map at the same moment, two names short)
      await until(() => Object.keys(_deriveCache).some(k2 => k2.startsWith(preS)) && !!deriveGet($("colorMetric").value, uniK, i, colW, "color", "", colR), 60000); paint();   // the STORE says the values landed (the landing itself renders): the status text and the leaf count above were the previous measure's frame, kept while the alignment fetch was in flight - read that way the step saw an empty store ("valued 0", 2026-09-08)
      const sz = pick(preS), cl = deriveGet($("colorMetric").value, uniK, i, colW, "color", "", colR) || {};
      const has = (m, t) => { const v = m[t]; return v != null && (typeof v === "number" ? isFinite(v) : v.v != null); };
      const valued = mem.filter(t => has(sz, t) && has(cl, t)), zeros = valued.filter(t => sz[t] === 0).length;
      const drawn = +($("status").textContent.match(/^(\d+) stocks/) || [0, 0])[1];
      okEq = valued.length > 0 && drawn === valued.length;
      setRank(false); paint(); await until(() => /^\d+ stocks/.test($("status").textContent), 30000); paint();
      const drawnA = +($("status").textContent.match(/^(\d+) stocks/) || [0, 0])[1];
      okArea = drawnA === valued.length;                // zeroOk: the area mode keeps the zeros too
      note = "valued " + valued.length + " (zeros " + zeros + ") · drawn equal " + drawn + " · drawn area " + drawnA;
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { $("sizeMetric").value = wasSize; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true })); flush(); setRank(wasRank); paint(); }
    log(okEq && okArea, "equal tiles draw every valued name: a zero measure is a rank, not a missing tile", note);
  });

  // view... i prefer the treemap's old way but i want the tiles to be the same size more or less").
  // Nested squarify territories, each block an internal grid, a feedback pass bending block weights until
  // cell areas agree map-wide. The contract: EXACTLY uniform within each block, uniform ACROSS blocks
  // within a bounded area ratio, and the naming law (a silenced header is said out loud in the status).
  await step("EVEN keeps the mosaic: block grids agree on a cell size", async () => {
    const wasG = $("mapGroup").value, wasE = rankOn();
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; paint();
    const f0 = window.__mapFrame || 0;
    $("mapGroup").value = "tree"; $("mapGroup").dispatchEvent(new Event("input")); flush();
    if (!rankOn()) { setRank(true); }
    paint();
    await until(() => (window.__mapFrame || 0) > f0 && window.__evenCell > 0 && /^clusters · /.test($("legClu").textContent) && $("map").querySelectorAll("g.leaf").length > 50, 25000); paint();   // the ADOPTED clustering frame (the legend is the frame fact) - not the sectors-while-clustering fallback
    const ls = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(d => d && d.data.row);
    const byBlock = d3.group(ls, d => d.parent);
    let blockUniform = true;
    for (const [, ms] of byBlock) {
      if (new Set(ms.map(d => (d.x1 - d.x0).toFixed(2))).size !== 1 || new Set(ms.map(d => (d.y1 - d.y0).toFixed(2))).size !== 1) { blockUniform = false; }
    }
    const areas = [...byBlock.values()].map(ms => (ms[0].x1 - ms[0].x0) * (ms[0].y1 - ms[0].y0));
    const spread = Math.max(...areas) / Math.min(...areas);
    const hdrs = [...$("map").querySelectorAll("text:not(.sector-label)")].filter(tx => tx.querySelector("tspan"));
    const bare = hdrs.filter(tx => !tx.textContent.trim()).length;
    const noName = hdrs.filter(tx => !(tx.querySelector("tspan").textContent || "").trim()).length;
    const owned = bare === 0 || /too narrow to name/.test($("status").textContent);   // wholly silent is allowed ONLY when the frame says so out loud
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
    if (rankOn() !== wasE) { setRank(wasE); }
    Object.assign(_dockOpen, dockWas); panelOpen = panelWas; paint();
    log(ls.length > 50 && byBlock.size > 1 && blockUniform && spread <= 3.0 && owned, "EVEN keeps the mosaic: block grids agree on a cell size",
        ls.length + " cells in " + byBlock.size + " blocks · uniform within every block: " + blockUniform + " · cross-block cell-area spread " + spread.toFixed(2) + "x (bound 3.0) · " +
        (hdrs.length - bare) + "/" + hdrs.length + " territories speak" + (noName ? " (" + noName + " number-only)" : "") + (bare ? " · " + bare + " silent, said out loud: " + owned : ""));
  });

  await step("ego treemap: follows the chart, per-bar crowd, honest areas", async () => {
    const wasG = $("mapGroup").value, wasS = $("sizeMetric").value, wasSel = selectedTicker, wasI = +$("slider").value;
    const tickers = () => [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean).map(d => d.data.row.s.t);
    const selfTk = () => { for (const g of $("map").querySelectorAll("g.leaf")) { const d = d3.select(g).datum(), r = d && d.data && d.data.row; if (r && r.ego && r.ego.self) { return r.s.t; } } return null; };   // the ego focus of the CURRENTLY-rendered frame (rows[k].ego.self, index.html:8151)
    const pick = async t => { selectedTicker = t; paint(); await until(() => selfTk() === t && tickers().length > 1, 8000); return tickers(); };   // ego is SERVER-computed (egoGet): the map keeps the last (stale) frame until the fetch lands, so poll on the focus tile becoming `t` — never a fixed beat
    $("mapGroup").value = "ego"; $("mapGroup").dispatchEvent(new Event("input")); flush();
    const msft = await pick(ID.MSFT);
    const amat = await pick(ID.AMAT);
    const follows = msft.length > 1 && amat.length > 1 && msft.join() !== amat.join() && msft.includes(ID.MSFT) && amat.includes(ID.AMAT) && !amat.includes("MSFT_NEVER");   // PRESENT, not first: territories are sorted by area, so the focus tile is not necessarily leaf 0 (the first version of this check asserted position and failed a working feature)
    const sl = $("slider");                          // the SAME focus at a different cursor date must re-strike the crowd
    sl.value = Math.max(300, Math.floor(dates.length * 0.25)); sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    await until(() => selfTk() === ID.AMAT && tickers().join() !== amat.join(), 30000); paint();   // same focus, earlier cursor -> a fresh egoGet as of that moment; wait for the re-struck crowd, not a fixed beat
    const past = tickers();
    sl.value = wasI; sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    const perBar = past.length > 0 && past.join() !== amat.join();
    $("sizeMetric").value = "cmw"; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); paint();
    await awaitFrame(() => mapStamp("size") === "cmw" && mapStamp("focus") === ID.AMAT && $("map").querySelectorAll("g.leaf").length >= 3, 8000);   // measure the RESOLVED cmw frame — a leaf-count wait was satisfied by the kept mcap-sized frame, and passed or failed with whether an earlier check had warmed the same cache key
    const ds = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean)
      .map(d => ({ c: d.data.row.ego ? d.data.row.ego.c : null, a: (d.x1 - d.x0) * (d.y1 - d.y0) })).filter(x => x.c != null && x.a > 0).sort((x, y) => y.a - x.a);
    let honest = false, note2 = "no weighted tiles";
    if (ds.length >= 3) {
      const ar = ds[0].a / ds[ds.length - 1].a, wr = ds[0].c / ds[ds.length - 1].c;
      honest = Math.abs(ar - wr) / wr < 0.15;       // area ratio tracks weight ratio (rasterisation/padding gives a few % slack)
      note2 = "area " + ar.toFixed(2) + "x vs weight " + wr.toFixed(2) + "x";
    }
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input")); flush();
    $("sizeMetric").value = wasS; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); flush();
    selectedTicker = wasSel; paint();
    log(follows && perBar && honest, "ego treemap: follows the chart, per-bar crowd, honest areas",
        "follows chart=" + follows + " (MSFT " + msft.length + " tiles, AMAT " + amat.length + ") · per-bar crowd=" + perBar + " (" + past.length + " at an earlier cursor) · " + note2);
  });

  // 15m — relative-strength colour metrics are SERVED (/derive rsrsp / rscrowd — bit-exact vs the legacy JS in
  // /?parity=1). Here: the controls offer them, the format is a percent, and the served rscrowd frame is HONEST at
  // its edge — a name with no crowd ≥ PAIR_CUT is NULL in the frame (the tile drops, per the null-colour
  // convention), never a fake average; and every served value is a finite ratio.
  await step("RS metrics: served, offered, honest nulls", async () => {
    const N = dates.length, i2 = N - 1, W2 = 21;
    const inMenu = [...$("colorMetric").options].some(o => o.value === "rsrsp") && [...$("colorMetric").options].some(o => o.value === "rscrowd");
    const pct = fmt("rscrowd", 0.1234) === "12.3%";
    const cr = (await fetch(`/derive?name=rscrowd&set=sp500&b=${_calT.post[i2]}&win=-${W2}&res=1D`).then(r => r.json())).values || {};
    const rr = (await fetch(`/derive?name=rsrsp&set=sp500&b=${_calT.post[i2]}&win=-${W2}&res=1D`).then(r => r.json())).values || {};
    const vals = Object.values(cr), nulls = vals.filter(v => v == null).length, fin = vals.every(v => v == null || (Number.isFinite(v) && v > -1));
    const rvals = Object.values(rr).filter(v => v != null), rfin = rvals.length > 100 && rvals.every(v => Number.isFinite(v) && v > -1);
    const ok = inMenu && pct && vals.length > 100 && nulls > 0 && fin && rfin;
    log(ok, "RS metrics: served, offered, honest nulls", "menu=" + inMenu + " fmt=" + pct + " · rscrowd " + vals.length + " names, " + nulls + " with no crowd (null) · rsrsp " + rvals.length + " values, finite=" + rfin);
  });

  // other; the timeline marker follows the last pane touched; pressing sync puts every pane at the date set last; nothing disables.
  await step("sync is a button: each slider its own, sync puts every pane at the date set last", async () => {
    const sldWas = $("slider").value, cmWas = $("cmSlider").value;
    const rm = cursorRange("map"), rp = cursorRange("pane"), lo = Math.max(rm.lo, rp.lo), hi = Math.min(rm.hi, rp.hi);   // each cursor clamps to ITS legal range (2026-09-04) - so the dates this check passes across both are inside both
    const v1 = Math.min(hi, lo + 10), v2 = Math.min(hi, lo + 110);
    $("slider").value = v1; $("slider").dispatchEvent(new Event("input")); paint();
    $("cmSlider").value = v2; $("cmSlider").dispatchEvent(new Event("input")); paint();   // the last touch: the clustering pane
    const own = +$("slider").value === v1 && +$("cmSlider").value === v2;               // neither slider moved the other
    const mkOk = Math.abs(parseFloat(($("tlmarker") && $("tlmarker").style.left) || "-1") - v2 / (dates.length - 1) * 100) < 0.5;
    click($("syncBtn")); paint();
    const synced = +$("slider").value === v2 && +$("cmSlider").value === v2 && +$("rankSlider").value === v2;   // every pane at the date set last
    const enabled = ["slider", "tileWindow", "cmWindow", "cmPeriod", "cmSlider", "syncBtn"].every(id => !$(id).disabled);
    $("slider").value = sldWas; $("slider").dispatchEvent(new Event("input")); flush();
    $("cmSlider").value = cmWas; $("cmSlider").dispatchEvent(new Event("input")); paint();
    log(own && mkOk && synced && enabled, "sync is a button: each slider its own, sync puts every pane at the date set last",
        "each slider its own=" + own + " · timeline marker follows the last touched=" + mkOk + " · sync puts all three at the clustering pane's date=" + synced + " · nothing disabled=" + enabled);
  });

  // 16 — Fundamentals panel: opens as a CHART-AREA tab, renders a stack that SUMS to the net-income
  // line, and doesn't rebuild on every app render. Each assertion is a shipped bug: the tab landed in
  // the wrong stack; a 5-quarter rich view silently replaced a 12-quarter one; the SVG rebuilt every
  // frame (flicker) via a scrollbar feedback loop.
  await step("Fundamentals tab: renders, sums, memoizes", async () => {
    const back = await stage({ chart: ID.AAPL, panels: ["fund"] });   // the step's own stage (self-contained)
    try {
      const wasOpen = _dockOpen.fund;
      if (!selectedTicker || !INSTR[selectedTicker] || INSTR[selectedTicker].synth) {   // ensure a SUBJECT is charted — prior checks (ego survives-no-focus, 15L) clear the selection, and with none charted the panel sits on "click a stock first" forever. Chart via the REAL search box, like the PIT check.
        const cand = stocks.find(x => x.first === _life[0]);
        if (cand) { $("search").value = cand.t; $("search").dispatchEvent(new Event("input", { bubbles: true })); flush(); $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })); paint(); }
      }
      if (!_dockOpen.fund) { click($("dockFund")); }
      paint();
      const inChartStack = await until(() => $("fundpane").offsetParent != null || $("fundHead").textContent.length > 0, 6000);
      const landed = await until(() => $("fundBody").querySelector("svg") || /no quarterly XBRL|no decomposable/.test($("fundHead").textContent), 15000);   // "fetching" is NOT a terminal state — a stuck pipeline must FAIL here, not pass with a null svg that makes the memoize + sums sub-checks trivially true
      const svg1 = $("fundBody").querySelector("svg");
      let rebuilt = 0;
      const mo = new MutationObserver(m => { rebuilt += m.length; });
      mo.observe($("fundBody"), { childList: true });
      for (let i = 0; i < 6; i++) { paint(); await new Promise(r => setTimeout(r, 60)); }   // 6 forced renders: the memo must skip every one
      mo.disconnect();
      const stable = rebuilt === 0 && svg1 === $("fundBody").querySelector("svg");
      const uncoloured = svg1 ? [...svg1.querySelectorAll("[fill], [stroke]")].filter(el => /tone\(/.test((el.getAttribute("fill") || "") + (el.getAttribute("stroke") || ""))).length : 0;   // EVERY COLOUR A TOKEN'S VALUE: an attribute holding the call's text draws no colour (the net-income line, its dots and the grid did, 2026-10-2x..11-01)
      // the identity: every stack sums to the dashed net-income line (checked on the loaded ticker's rows)
      const t = selectedTicker || _shownStock;
      const st = _fundaS.map[_fundaS.key(t)];
      let sums = true, note = "";
      if (!svg1) { note = "no stack drawn (the terminal explainer) - the sums law has nothing to sum"; }   // a filer with no decomposable components (AJG, 2026-09-06): the explainer IS the right answer
      else if (st && st.q && st.q.length) {
        for (const r of st.q) { const tot = r.oi - r.intx - r.tax + r.other;
          if (Math.abs(tot - r.ni) > Math.max(1e6, Math.abs(r.ni) * 0.001)) { sums = false; note = "xbrl " + r.end + " sums " + tot + " vs ni " + r.ni; } }
      } else { note = "no quarters loaded (offline or foreign filer)"; }
      if (!wasOpen) { click($("dockFund")); }        // restore the panel state the user had
      log(inChartStack && landed && stable && sums && !uncoloured, "Fundamentals: renders in the chart stack, stack sums to NI, no rebuild on render, every colour a value",
          (landed ? (svg1 ? "svg drawn" : "terminal explainer, no svg") : "NEVER LANDED — stuck fetching?") + " · " + rebuilt + " rebuilds in 6 renders · " + uncoloured + " attributes holding a call's text instead of a colour" + (note ? " · " + note : ""));
    } finally { back(); }
  });

  // 16b — freshness is judged by the PAGE'S OWN clock, and an unknown says so out loud.
  // 2026-08-01: the app sat on 5 stale sessions (data through 07-24, 07-31 long closed) and said
  // NOTHING — opened from disk, so /datastatus never answered, an empty .catch ate that, and the
  // frozen status file still read "current" from six days earlier. Rigged cases below: the gap
  // arithmetic is known BY CONSTRUCTION (07-24 -> 07-31 is Mon..Fri = 5), so this check can't rot
  // with the calendar, and the server-down branch is forced rather than waited for.
  await step("freshness: the page judges staleness by its own clock", async () => {
    // THE EXCHANGE'S SESSIONS, NOT WEEKDAYS (2026-10-02): the page counts from the server's schedule - rigged here by construction
    // (Thanksgiving 2025 is not a session), then the real schedule must be sessions only
    await until(() => Array.isArray(_sched) && _sched.length > 0, 30000);   // its own stage: the exchange's sessions landed (the first /datastatus reply)
    const realSched = _sched;
    _sched = ["2025-11-24", "2025-11-25", "2025-11-26", "2025-11-28", "2025-12-01"].map(d => ({ date: d, pre: 0, open: 0, close: Date.parse(d + "T21:00:00Z"), post: 0 }));
    const gap = _sessionsBetween("2025-11-24", "2025-12-01");   // the 25th, 26th, 28th, 1st = 4 (Thanksgiving skipped)
    const same = _sessionsBetween("2025-12-01", "2025-12-01");  // no gap = 0
    const hol = _sessionsBetween("2025-11-26", "2025-11-27");   // Thanksgiving is not a session = 0
    const exp = _expectedSession();                             // every close is past: the last session
    const rigged = _localFreshness("1990-01-01");               // ancient data MUST read as behind, beyond the schedule's reach
    _sched = realSched;
    const realOk = Array.isArray(_sched) && _sched.length > 20 && _sched.every((s, i) => { const wd = new Date(s.date + "T12:00:00Z").getUTCDay(); return wd >= 1 && wd <= 5 && s.open < s.close && (i === 0 || _sched[i - 1].close < s.open); });
    const okMath = gap.n === 4 && same.n === 0 && hol.n === 0 && exp === "2025-12-01" && rigged.behind > 0 && rigged.more && realOk;
    const saved = _dsSeen;                                      // force the server-down branch: it must be VISIBLE
    _dsSeen = false; paint();
    const down = $("dataStatus").textContent;
    _dsSeen = saved; paint();                        // put the real chip back
    const okLoud = /no server|BEHIND|unverified/.test(down) && !/^\s*$/.test(down);
    log(okMath && okLoud, "freshness: the page judges staleness by its own clock",
        "gap across Thanksgiving=" + gap.n + " · on the holiday=" + hol.n + " · expected=" + exp + " · beyond the schedule: " + rigged.behind + (rigged.more ? "+" : "") + " · real schedule sessions only=" + realOk + " · server-down chip: \"" + down.trim().slice(0, 52) + "\"");
  });

  // report: the header ate a third of the screen). Asserts in the unit the user sees — dock pixels
  // gained — not on class names alone; and the flag must reach the save payload (the fund lesson:
  // a persisted key that doesn't round-trip silently undoes itself on every refresh).
  await step("dock: the layout's moves by hand (a pane beside another, at the window's edge, taken out with its home, a split of one collapsing); then the Chart tab dragged onto the treemap's right edge sits beside it, the layout saved; the chart closed and reopened comes back there; reset layout restores the treemap above the chart", async () => {
    const treeWas = JSON.parse(JSON.stringify(_dockTree)), openWas = { ..._dockOpen }, tkWas = selectedTicker;
    let ok = false, note = "";
    try {
      const S = (...p) => ({ t: "stack", active: 0, panels: p }), T = () => ({ t: "row", sizes: [0.76, 0.24], kids: [{ t: "col", sizes: [0.5, 0.5], kids: [S("map"), S("chart", "fund")] }, S("rank", "events")] });
      const shape = n => n.t === "stack" ? n.panels.join("+") : n.t + "(" + n.kids.map(shape).join(",") + ")";
      const sz = n => n.sizes.map(x => Math.round(x * 100)).join("/");
      const a1 = dockIn(T(), "books", { pid: "map", zone: "right" });
      const o1 = dockOut(dockIn(T(), "books", { pid: "map", zone: "right" }), "books");
      const a2 = dockIn(T(), "books", { edge: "left" });
      const o2 = dockOut(T(), "map");
      const o3 = dockOut(T(), "chart");
      const a3 = dockIn(T(), "books", { pid: "rank", zone: "right" });
      const C = () => ({ t: "row", sizes: [0.28, 0.5, 0.22], kids: [S("comove"), { t: "col", sizes: [0.5, 0.5], kids: [S("map"), S("chart")] }, S("rank")] });
      const O = (...p) => Object.fromEntries(p.map(x => [x, true]));
      const cv = dockVisible(C(), O("map", "chart", "rank")), cw = dockVisible(C(), O("comove", "map", "chart", "rank"));   // the clustering hidden, then shown again
      const lay = { t: "row", sizes: [0.76, 0.24], kids: [{ t: "col", sizes: [0.5, 0.5], kids: [S("map"), S("chart")] }, S("rank", "events")] };
      const v1 = dockVisible(lay, O("rank", "events")), v2 = dockVisible(lay, O("chart", "rank", "events")), v3 = dockVisible(lay, O("map", "chart", "rank", "events"));   // the chart closed, the treemap closed, the chart back, the treemap back
      const nm = dockPlace(S("rank", "events"), "chart", O("rank", "events"));   // placed for the first time, the treemap closed: where the default layout puts the chart
      const byHand = shape(a1) === "row(col(row(map,books),chart+fund),rank+events)"
        && shape(o1.tree) === shape(T()) && o1.home.pid === "map" && o1.home.zone === "right"
        && shape(a2) === "row(books,col(map,chart+fund),rank+events)" && sz(a2) === "25/57/18"
        && shape(o2.tree) === "row(chart+fund,rank+events)" && sz(o2.tree) === "76/24" && o2.home.pid === "chart" && o2.home.zone === "top"
        && shape(o3.tree) === "row(col(map,fund),rank+events)" && o3.home.pid === "fund" && o3.home.zone === "center"
        && shape(a3) === "row(col(map,chart+fund),rank+events,books)" && sz(a3) === "76/12/12"
        && shape(cv) === "row(col(map,chart),rank)" && sz(cv) === "69/31" && shape(cw) === "row(comove,col(map,chart),rank)" && sz(cw) === "28/50/22"
        && shape(v1) === "rank+events" && shape(v2) === "row(chart,rank+events)" && sz(v2) === "76/24" && shape(v3) === "row(col(map,chart),rank+events)" && sz(v3) === "76/24"
        && shape(nm) === "row(chart,rank+events)" && sz(nm) === "76/24";   // the main area beside the lists, never a strip at the window's edge   // a pane beside a whole group comes back beside the group, at its own share, however often
      // the real drag: the default layout, then the Chart tab onto the treemap's right edge
      _dockOpen.map = true; selectedTicker = ID.AAPL; _dockTree = null; _dockVer++; flush();
      await until(() => { paint(); return !!dockFind(_dockTree, "chart") && $("stockpane").offsetParent != null && $("mappane").offsetParent != null; }, 20000);
      const stacked = (() => { const f = dockFind(_dockTree, "map"); return f && f.parent && f.parent.t === "col"; })();
      const tab = [...document.querySelectorAll(".dtab")].find(t => t.textContent.startsWith("Chart")), tr = tab.getBoundingClientRect();
      const mr = $("mappane").closest(".dstack").getBoundingClientRect(), tx = mr.right - mr.width * 0.1, ty = mr.top + mr.height / 2;
      const whatAt = () => { const el = document.elementFromPoint(tx, ty), st = el && el.closest(".dstack"); return (el ? el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (el.classList.length ? "." + [...el.classList].join(".") : "") : "nothing") + " in " + (st ? "a stack of " + (st._dockPids || []).join("+") : "no stack"); };   // WHERE THE DROP LOOKS (2026-11-10, red 2 in 3 in a crowded run, green alone): the element at the point and its stack
      const atBefore = whatAt(), tabsChart = [...document.querySelectorAll(".dtab")].filter(t => t.textContent.startsWith("Chart")).length;
      tab.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0, clientX: tr.left + 10, clientY: tr.top + 5 }));
      document.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: tr.left + 40, clientY: tr.top + 30 }));
      document.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: tx, clientY: ty }));
      const ghost = $("dockGhost").style.display === "block", atDrag = whatAt();
      document.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, clientX: tx, clientY: ty }));
      paint();
      const besides = () => { const fm = dockFind(_dockTree, "map"), fc = dockFind(_dockTree, "chart"); return !!fm && !!fc && fm.parent === fc.parent && fm.parent.t === "row" && fc.i === fm.i + 1; };
      const side = besides(), m = $("mappane").getBoundingClientRect(), c = $("stockpane").getBoundingClientRect(), drawnSide = c.left > m.left + 50 && Math.abs(c.top - m.top) < 40;
      await new Promise(r => setTimeout(r, 700));                  // let the saved view's half-second wait end
      let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY))._dockTree; } catch (e) {}
      const savedOk = !!saved && JSON.stringify(saved) === JSON.stringify(_dockTree);
      [...document.querySelectorAll(".dtab")].find(t => t.textContent.startsWith("Chart")).querySelector(".dx").dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 }));
      paint();
      const closed = !!dockFind(_dockTree, "chart") && !dockPids(_dockShown).includes("chart");   // hidden in its place: still in the layout, not drawn
      selectedTicker = ID.AAPL; $("dockChart").click(); paint();
      const back = besides();
      $("dockReset").click(); paint();
      const reset = (() => { const fm = dockFind(_dockTree, "map"), fc = dockFind(_dockTree, "chart"); return !!fm && !!fc && fm.parent === fc.parent && fm.parent.t === "col" && fc.i === fm.i + 1; })();
      ok = byHand && stacked && ghost && side && drawnSide && savedOk && closed && back && reset;
      note = "by hand=" + byHand + " (" + [shape(a1), shape(o1.tree), shape(a2) + " " + sz(a2), shape(o2.tree), shape(o3.tree), shape(a3) + " " + sz(a3), "clustering hidden " + shape(cv) + " " + sz(cv) + ", shown " + shape(cw) + " " + sz(cw), "chart, treemap closed, reopened in the other order: " + shape(v2) + " " + sz(v2) + " -> " + shape(v3) + " " + sz(v3), "the chart with no home, the treemap closed: " + shape(nm) + " " + sz(nm)].join(" | ") + ") | default: treemap above chart=" + stacked
           + " | drag: the preview shown=" + ghost + ", beside in the tree=" + side + ", drawn side by side=" + drawnSide + " | saved=" + savedOk + " | closed, hidden in its place=" + closed + " | reopened there=" + back + " | reset to the default=" + reset
           + (ghost ? "" : " | WHERE IT LOOKED: (" + Math.round(tx) + ", " + Math.round(ty) + ") in the treemap's stack " + [mr.left, mr.top, mr.width, mr.height].map(Math.round).join("/") + " - before the press " + atBefore + ", in the drag " + atDrag + "; " + tabsChart + " Chart tab(s), the tab at " + Math.round(tr.left) + "/" + Math.round(tr.top));
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { _dockTree = treeWas; Object.assign(_dockOpen, openWas); selectedTicker = tkWas; _dockVer++; flush(); }
    log(ok, "dock: a pane's tab drags beside another, the layout is saved, a closed pane reopens where it was, reset restores the default", note);
  });

  await step("folded panes: the fold on the Chart tab hides the chart's second control row (its first stays) and the chart's panes gain the height; on the Treemap tab the time controls alone stay and the map gains; both persist; in a short chart QQQ's pane keeps a readable height (110 px), the body scrolling", async () => {
    const dockWas = { ..._dockOpen }, tkWas = selectedTicker, foldWas = { ..._paneFold }, qqqWas = $("showNdq").checked, treeWas = JSON.parse(JSON.stringify(_dockTree));
    let ok = false, note = "";
    try {
      _dockOpen.map = true; _dockOpen.chart = true; selectedTicker = ID.AAPL;
      for (const k in _paneFold) { _paneFold[k] = false; }
      $("showNdq").checked = false; $("showNdq").dispatchEvent(new Event("change")); flush();
      flush();
      await until(() => { paint(); return !!document.querySelector('.dfold[data-p="chart"]') && $("priceChart").getBoundingClientRect().height > 50; }, 20000);
      const row2 = $("stockHead").querySelectorAll(".hrow")[1];
      const h0 = $("stockBody").getBoundingClientRect().height, m0 = $("map").getBoundingClientRect().height, shown0 = row2.offsetParent != null && $("sizeMetric").offsetParent != null;
      document.querySelector('.dfold[data-p="chart"]').click(); paint();
      const chartFolded = row2.offsetParent == null && $("stockTk").offsetParent != null && $("stockPeriod").offsetParent != null;
      const h1 = $("stockBody").getBoundingClientRect().height;   // the chart's panes get the room (each pane's share of it is its own)
      document.querySelector('.dfold[data-p="map"]').click(); paint();
      const mapFolded = $("slider").offsetParent != null && $("sizeMetric").offsetParent == null && $("legend").offsetParent == null;
      const m1 = $("map").getBoundingClientRect().height;
      await new Promise(r => setTimeout(r, 700));                  // let the saved view's half-second wait end
      let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY))._paneFold; } catch (e) {}
      const fc = dockFind(_dockTree, "chart");                    // a short chart: its split with the treemap 80 / 20
      if (fc && fc.parent) { fc.parent.sizes = fc.parent.kids.map((k, j) => j === fc.i ? 0.2 : 0.8 / (fc.parent.kids.length - 1)); } _dockVer++;
      $("showNdq").checked = true; $("showNdq").dispatchEvent(new Event("change")); flush();
      flush();
      await until(() => { paint(); return !!paneOf(ID.QQQ); }, 20000);   // the QQQ chart in the list (THE CHART IS AN OBJECT)
      const qh = paneOf(ID.QQQ).getBoundingClientRect().height, ph = $("priceChart").getBoundingClientRect().height;
      ok = shown0 && chartFolded && h1 > h0 + 20 && mapFolded && m1 > m0 + 20 && saved && saved.chart === true && saved.map === true && qh >= 109 && ph >= 159;
      note = "unfolded at the start=" + shown0 + " | chart folded, its first row kept=" + chartFolded + ", the chart's panes " + Math.round(h0) + " -> " + Math.round(h1) + " px | treemap folded to its time controls=" + mapFolded + ", map " + Math.round(m0) + " -> " + Math.round(m1) + " px | saved=" + JSON.stringify(saved) + " | in a short chart QQQ " + Math.round(qh) + " px, price " + Math.round(ph) + " px";
    } catch (e) { note = "THREW: " + (e && e.message || e); }
    finally { Object.assign(_paneFold, foldWas); applyFolds(); _dockTree = treeWas; _dockVer++; Object.assign(_dockOpen, dockWas); $("showNdq").checked = qqqWas; $("showNdq").dispatchEvent(new Event("change")); flush(); selectedTicker = tkWas; flush(); }
    log(ok, "folded panes: the chart keeps its first row, the treemap its time controls, the pictures gain the height, it persists; QQQ keeps a readable height in a short chart", note);
  });

  await step("compact header: collapses, charts gain height, persists", async () => {
    const wasOn = document.body.classList.contains("hdrc");
    if (wasOn) { click($("hdrClps")); paint(); }                 // start expanded whatever the saved state
    const dockH0 = $("dock").getBoundingClientRect().height;
    click($("hdrClps")); paint();
    const hidden = $("timeline").offsetParent == null && $("watchlist").offsetParent == null   // the header's OWN rows hide (timeline strip, watch chips — what the hdrc CSS actually promises; the old $("strategy") leg tested the strategy PANEL's select, which moved out of the header in the 2026-08-07 restructure and made the leg pass or fail with whether that panel happened to be open)...
                && $("slider").offsetParent != null;   // ...but the slider does NOT — it lives on the TREEMAP PANE now (2026-08-07 restructure), and a collapse that reached into panes would be a regression
    const tabsStay = visible($("dockChart")) && visible($("search"));
    const gained = $("dock").getBoundingClientRect().height - dockH0;
    await new Promise(r => setTimeout(r, 700));                  // let the saved view's half-second wait end
    let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY)).hdrCompact; } catch (e) {}
    click($("hdrClps")); paint();                                // back to expanded
    const restored = $("slider").offsetParent != null;
    if (wasOn) { click($("hdrClps")); paint(); }                 // leave it as found
    log(hidden && tabsStay && gained > 40 && saved === true && restored, "compact header: collapses, charts gain height, persists",
        "controls hidden=" + hidden + " · tabs stay=" + tabsStay + " · dock +" + Math.round(gained) + "px · saved=" + saved + " · restores=" + restored);
  });

  // 16e — the data chip renders the DERIVED status shapes honestly (refresh.status()): first-time setup with real
  // counts, building, current, failed-with-why (never "rebuilding" after a failure), and the live /datastatus
  // answer itself must be one of those states. Rigged through the same renderer the poll feeds (_dsSeen), then
  // the real status is restored.
  // THE ALERT BAR (2026-10-03): the supervisor's alerts drawn above everything - what happened and what resumes it; none = hidden
  await step("alert bar: the supervisor's alerts show what happened and what resumes it; with none the bar is hidden", async () => {
    const el = $("alertBar");
    _alerts = ([{ key: "book weekly_paper halted", text: "broker: IBKR refused the order: <b>x</b>\n\nWHAT RESUMES IT: resume from the pane after the close." }]); paint();
    const shown = el && !el.hidden && el.textContent.includes("book weekly_paper halted") && el.textContent.includes("What resumes it: resume from the pane after the close") && !el.querySelector("b b") && el.textContent.includes("<b>x</b>");
    _alerts = []; paint();
    const gone = el && el.hidden && el.textContent === "";
    _alerts = (_dsSeen && _dsSeen.alerts) || []; paint();
    log(shown && gone, "alert bar: the supervisor's alerts show what happened and what resumes it; with none the bar is hidden", "shown " + shown + " · hidden after " + gone);
  });

  await step("data chip: setup / building / current / failed states render from the status shape", async () => {
    await until(() => Array.isArray(_sched) && _sched.length > 0, 30000);   // its own stage: the exchange's sessions landed (the first /datastatus reply)
    const el = $("dataStatus"), saved = _dsSeen, bad = [];
    const now = new Date().toISOString().slice(0, 19), last = dates[dates.length - 1];
    const base = { target: last, checked: now, retry_s: 300, error: null, progress: null, audit: null };
    const render = d => { _dsSeen = d; paint(); return el.textContent; };
    const _es = _expectedSession; _expectedSession = () => last;   // THE CLOCK HELD STILL (2026-09-29): the constructed statuses are judged as of the dataset's last date, whatever session the wall clock says has closed
    let t;
    try {
    t = render(Object.assign({}, base, { state: "syncing", through: null, progress: { done: 1234, total: 2167 }, store: { expected: 2167, present: 1234, missing: 933, through: "2022-11-01" } }));
    if (!/first-time setup — 1234 of 2167 sessions/.test(t)) { bad.push("setup: " + t); }
    t = render(Object.assign({}, base, { state: "syncing", through: last, progress: { done: 0, total: 1 }, store: { expected: 2168, present: 2167, missing: 1, through: last } }));
    if (!/data → .* · syncing 0 of 1 session/.test(t) || /first-time/.test(t)) { bad.push("syncing 1: " + t); }
    t = render(Object.assign({}, base, { state: "building", through: last, store: { expected: 2168, present: 2168, missing: 0, through: "2099-01-01" } }));
    if (!/building the dataset \(through 2099-01-01\)/.test(t)) { bad.push("building: " + t); }
    t = render(Object.assign({}, base, { state: "current", through: last, store: { expected: 2167, present: 2167, missing: 0, through: last } }));
    if (!t.startsWith("● data → " + last) || /rebuild|FAILED|setup/.test(t)) { bad.push("current: " + t); }
    t = render(Object.assign({}, base, { state: "failed", through: last, error: { where: "build", msg: "StoreIncomplete: missing 3 sessions", when: now }, store: { expected: 2170, present: 2167, missing: 3, through: last } }));
    if (!/FAILED: StoreIncomplete: missing 3 sessions · retries every 5 min/.test(t) || /rebuilding/.test(t)) { bad.push("failed: " + t); }
    t = render(Object.assign({}, base, { state: "syncing", through: last, progress: { done: 500, total: 24000, phase: "facts" }, store: { expected: 2168, present: 2168, missing: 0, through: last }, facts: { expected: 24000, present: 0, missing: 24000, missing_first: ["A", "AA", "AAA"] } }));
    if (!/first-time setup — 500 of 24000 reference facts/.test(t)) { bad.push("facts setup: " + t); }
    t = render(Object.assign({}, base, { state: "waiting", through: last, store: { expected: 2168, present: 2168, missing: 0, through: last }, facts: { expected: 24000, present: 23997, missing: 3, missing_first: ["SPCX", "XYZ", "ZZT"] } }));
    if (!/reference facts missing for 3 of 24000 names \(SPCX, XYZ, ZZT\)/.test(t)) { bad.push("facts missing: " + t); }
    _expectedSession = () => "2099-12-31";                          // the BEHIND branch, rigged: a session the dataset cannot have - red, the count, the latest, the server's activity
    t = render(Object.assign({}, base, { state: "building", through: last, store: { expected: 2167, present: 2167, missing: 0, through: last } }));
    if (!/BEHIND · latest 2099-12-31 · building the dataset now/.test(t)) { bad.push("behind: " + t); }
    } finally { _expectedSession = _es; }
    const live = await fetch("/datastatus").then(r => r.json()).catch(() => null);
    const okLive = live && ["current", "waiting", "syncing", "building", "behind", "failed"].includes(live.state) && live.store && typeof live.store.expected === "number" && live.facts && typeof live.facts.expected === "number";
    if (!okLive) { bad.push("live /datastatus not a derived status: " + JSON.stringify(live).slice(0, 80)); }
    _dsSeen = live || saved; paint();
    log(!bad.length, "data chip: setup / building / current / failed states render from the status shape", bad.length ? bad.join(" | ") : "live=" + (live && live.state) + " store " + (live && live.store && live.store.present) + "/" + (live && live.store && live.store.expected));
  });

  // THE RING (2026-10-27; no mark since 2026-10-28): the page posts the frame it shows once the picture settles; the server lists it for this browser and hands it back whole.
  await step("the ring: a settled picture posts itself as a frame, and the server lists it for this browser and hands it back whole", async () => {
    let ok = false, note = "";
    try {
      const drawnMap = await until(() => $("map").querySelectorAll("rect").length > 50, 180000);   // a picture worth recording: the treemap's boxes drawn (the step runs first under --only, while the boot's asks are still in flight)
      const shown = _RING_PANES.filter(id => $(id) && $(id).getClientRects().length);
      const t0r = Date.now();
      $("map").dataset.ringProbe = String(t0r);                                   // a change the page settles on (an attribute on a pane, outside the quiet set) - then no paint() for a while: the recorder's 400 ms pass and it posts
      await new Promise(r => setTimeout(r, 900));
      const rects = s => (s || "").split("<rect").length - 1;
      let fr = null, f = null, seen = "";                                        // THE PAGE'S CLOCK IS THE FROZEN MOMENT, THE SERVER'S IS THE MACHINE'S (2026-11-03): a frame is listed by the server's clock at its arrival and the probe is stamped by the page's - on a proving server they differ by hours or days - so the probe's frame is known by what it carries (the probe inside its map), never by comparing the two clocks
      for (let i = 0; i < 80 && !fr; i++) {
        const lst = ((await fetch("/ring?browser=" + _ringId).then(r => r.json())).frames || []).filter(x => x.page === _pageId);
        const newest = lst.length ? lst[lst.length - 1] : null;
        if (newest && newest.name !== seen) {
          seen = newest.name;
          const g = await fetch("/ring?browser=" + _ringId + "&frame=" + encodeURIComponent(newest.name)).then(r => r.json());
          if (((g.panes || {}).map || "").includes('data-ring-probe="' + t0r + '"')) { fr = newest; f = g; }
        }
        if (!fr) { await new Promise(r => setTimeout(r, 250)); }
      }
      const shapes = f ? shown.map(id => [id, rects((f.panes || {})[id]), $(id).querySelectorAll("rect").length]) : [];
      const panesOk = !!f && shown.length > 0 && shown.every(id => typeof f.panes[id] === "string" && f.panes[id].startsWith("<svg")) && shapes.every(([, a, b]) => a === b);
      const ctlOk = !!f && f.controls.sizeMetric === $("sizeMetric").value && Object.keys(f.controls).length > 50 && f.browser === _ringId && Array.isArray(f.asks) && Array.isArray(f.errors);
      const me = ((await fetch("/ring").then(r => r.json())).browsers || {})[_ringId];
      ok = drawnMap && panesOk && ctlOk && !!me && me.frames >= 1 && shapes.some(([, a]) => a > 50);
      note = "map drawn=" + drawnMap + " · frame " + (fr ? fr.name + " (" + fr.size + " B gz, " + (f.t - t0r) + " ms after the change by the page's clock)" : "NEVER LISTED") + " · panes " + shapes.map(([id, a, b]) => id + " rects served/now " + a + "/" + b + " (" + ((f && f.panes[id]) || "").length + " chars)").join(", ") + " · controls " + (f ? Object.keys(f.controls).length : 0) + " · asks " + (f ? f.asks.length : "-") + " · errors " + (f ? f.errors.length : "-") + " · browser record: " + JSON.stringify(me);
    } catch (e) { note = "THREW: " + ((e && e.message) || e); }
    log(ok, "the ring: a settled picture posts itself as a frame, and the server lists it for this browser and hands it back whole", note);
  });

  // THE VIDEO RING (2026-10-28): a recorder's segment posts, lists with its clock skew and reads back whole; a bad name is refused.
  await step("the video ring: a machine's segment posts, lists with its clock skew, reads back whole, and a bad name is refused", async () => {
    let ok = false, note = "";
    try {
      const start = Math.round(performance.timeOrigin + performance.now()) - 10000, name = start + "-10000.mp4";   // the machine's own clock - the wall clock (a proving run's page date stands at the frozen moment; a machine's recorder never does)
      const body = new Uint8Array(200); body.set([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6f, 0x6d]);   // an MP4 head (ftyp) and nothing else: the store checks the head, never plays
      const posted = await fetch("/ring/video?machine=suite-rig&name=" + name, { method: "POST", body, headers: { "Content-Type": "video/mp4" } }).then(r => r.json());
      const listed = await fetch("/ring/video?machine=suite-rig").then(r => r.json());
      const seg = (listed.segments || []).find(s => s.name === name);
      const back = await fetch("/ring/video?machine=suite-rig&segment=" + name);
      const bytes = new Uint8Array(await back.arrayBuffer());
      const all = await fetch("/ring/video").then(r => r.json());
      const refused = await fetch("/ring/video?machine=suite-rig&name=nope.mp4", { method: "POST", body, headers: { "Content-Type": "video/mp4" } }).then(r => r.json());
      ok = posted.name === name && !!seg && seg.start === start && seg.end === start + 10000 && seg.size === 200 && bytes.length === 200 && bytes[4] === 0x66
        && !!all.machines["suite-rig"] && typeof all.machines["suite-rig"].skew_ms === "number" && !!refused.error;
      note = "posted " + JSON.stringify(posted) + " · listed " + JSON.stringify(seg) + " · read back " + bytes.length + " B · machine " + JSON.stringify(all.machines["suite-rig"]) + " · a bad name refused: " + (refused.error || "NOT REFUSED");
    } catch (e) { note = "THREW: " + ((e && e.message) || e); }
    log(ok, "the video ring: a machine's segment posts, lists with its clock skew, reads back whole, and a bad name is refused", note);
  });

  // 17 — no uncaught errors anywhere in the run. DRAIN FIRST: late /derive · /ego · /derivelive · rankrows
  // callbacks and the chart's rAF/700ms backstop fire AFTER the last check — so run this AFTER they have had a
  // chance to throw, or a real async error escapes the assertion (the audit's false-pass). This drain also
  // lets the saved view's half-second wait end before we restore localStorage.
  await new Promise(r => setTimeout(r, 900));       // > the 700ms chart backstop and the saved view's half-second wait
  paint();
  await new Promise(r => setTimeout(r, 250));
  log(!errs.length, "no uncaught JS errors", errs.join(" · "));

  window.__noSlide = false;                       // restore the interactive rAF path exactly as a real user has it
  if (savedView != null) { localStorage.setItem(VIEWKEY, savedView); } else { localStorage.removeItem(VIEWKEY); }
  const n = lines.length - 1;
  lines.splice(1, 0, `<div style="margin-bottom:4px;color:${fails.length ? "#f0455a" : "#13c08a"}"><b>${n - fails.length}/${n} passed</b> · ${((Date.now() - t0) / 1000).toFixed(1)}s · saved view restored — <a href="/" style="color:#7ad1ff">reload clean</a></div>`);
  show();
  window._selftest = { passed: n - fails.length, total: n, fails };   // machine-readable, for driving this headlessly
})();
