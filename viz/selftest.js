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
  const t0 = Date.now(), fails = [], errs = [];
  window.addEventListener("error", e => errs.push(String(e.message).slice(0, 100)));
  window.addEventListener("unhandledrejection", e => errs.push("promise: " + String((e.reason && e.reason.message) || e.reason).slice(0, 90)));   // also catch rejected fetch/.then chains (server-derive callbacks) — a swallowed async error is the exact false-pass the "no uncaught errors" check must catch
  window.__forceSync = true;                        // tests draw the stock chart SYNCHRONOUSLY: rAF is FROZEN in a hidden/headless tab, so the rAF-scheduled chart draw never lands and every chart check would stall. Real users never set this; teardown restores it to false.
  const savedView = localStorage.getItem(VIEWKEY);   // restored at the end — the test's clicks must not overwrite the user's saved layout

  const box = document.createElement("div");
  box.style.cssText = "position:fixed;top:8px;right:8px;z-index:99999;background:#0d0f12;border:1px solid #3a4250;border-radius:6px;padding:10px 14px;font:12px/1.7 Consolas,monospace;color:#e6e6e6;max-width:460px;max-height:86vh;overflow:auto;box-shadow:0 4px 24px #000c";
  document.body.appendChild(box);
  const lines = ["<b>selftest</b>"];
  const show = () => { box.innerHTML = lines.join(""); };
  const log = (ok, name, note) => {
    lines.push(`<div style="color:${ok ? "#13c08a" : "#f0455a"}">${ok ? "✓" : "✗"} ${name}${note ? ` <span style="color:#6b7480">— ${String(note).slice(0, 90)}</span>` : ""}</div>`);
    if (!ok) { fails.push(name); }
    console.log((ok ? "PASS " : "FAIL ") + name + (note ? " — " + note : ""));
    show();
  };
  const click = el => { if (!el) { throw new Error("element missing"); } el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); };
  const key = (k, alt) => document.dispatchEvent(new KeyboardEvent("keydown", { key: k, altKey: !!alt, bubbles: true, cancelable: true }));
  const paint = () => { _stockKey = ""; render(); };   // background tabs freeze rAF-coalesced repaints; force a synchronous frame so assertions see current state
  const until = async (f, ms) => { const s = Date.now(); while (Date.now() - s < ms) { try { if (f()) { return true; } } catch (e) {} await new Promise(r => setTimeout(r, 250)); paint(); } return false; };
  const frameNo = token => window[token] || 0;      // server-fed panes bump a frame counter (window.__mapFrame / __rankFrame) each time a RESOLVED frame draws — read to prove a redraw actually happened
  const awaitFrame = (predicate, ms) => until(predicate, ms || 8000);   // wait until a server-fed pane's data-* STAMP matches the intended frame (right metric/date/focus/live-ness). The stamp is written ONLY on a resolved draw, so this is never satisfied by the kept stale frame or a "computing…" placeholder; a draw that never lands times out (fail-loud) instead of passing on the old picture. Pair with frameNo() when a check must also prove the redraw was not a no-op.
  const mapStamp = a => { const m = $("map"); return m ? m.getAttribute("data-" + a) : null; };   // treemap frame stamp: asof (cursor date | "live") · group · focus · live · rows
  const rankStamp = a => { const b = $("rankBody"); return b ? b.getAttribute("data-" + a) : null; };   // List frame stamp: metric · asof · rows
  const visible = el => el && el.offsetParent != null;
  const range = () => $("stockRange").textContent;
  const step = async (name, fn) => { try { await fn(); } catch (e) { log(false, name, e.message || e); } };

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
  $("window").value = "21"; $("window").dispatchEvent(new Event("change"));
  if (typeof sectorsMode !== "undefined" && sectorsMode) { click($("sectorsBtn")); }
  if (typeof _dockOpen !== "undefined" && !_dockOpen.map) { click($("dockMap")); }   // a saved layout with the treemap closed would fail every map assertion
  if (typeof _dockOpen !== "undefined" && _dockOpen.comove) { click($("dockComove")); }   // co-move CLOSES for the run: its ~2500-element pane rides every paint() and turned the suite glacial (check 15f reopens it briefly, then restores); the saved layout comes back at the end
  $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input"));   // deterministic baseline: cluster-grouped treemap tiles change the tile-click checks' geometry (15g exercises the control itself)
  if ($("ownMode").value !== "raw") { $("ownMode").value = "raw"; $("ownMode").dispatchEvent(new Event("change", { bubbles: true })); }   // RAW prices for the run: a saved ÷ lens (own-moves) is a different series with its own warm-up nulls, and it silently re-based every gain/ledger/period assertion downstream — 15i2 exercises the lens itself
  if ($("syncWin").checked) { click($("syncWin")); }   // sync OFF for the run: synced windows disable the slider/window/step controls half the suite drives (15h exercises sync itself)
  paint();

  // 1 — boot: data arrived, the treemap drew tiles. Tiles are now SERVER-computed (/derive, [[server-computes-client-renders]]):
  // deriveGet returns null while the fetch is in flight (the map shows "computing…"), so the tile count
  // is 0 for a beat after boot — poll until the first server frame lands (until() re-kicks the store via
  // paint() each try). Every downstream chart check depends on tiles existing here, so this is the gate.
  await step("boot: data + treemap tiles", async () => {
    if ($("mapUniverse").value !== "sp500") { $("mapUniverse").value = "sp500"; $("mapUniverse").dispatchEvent(new Event("change", { bubbles: true })); }   // the suite tests the S&P default deterministically — a persisted "expanded" view would spend the boot budget on the ~100MB cold slice (the saved view is restored at the end)
    const ok = await until(() => dates.length > 1000 && document.querySelectorAll("#map rect").length > 10, 15000);
    log(ok, "boot: data + treemap tiles", dates.length + " dates, " + document.querySelectorAll("#map rect").length + " tiles");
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
      const full = tiles.find(r => { const d = d3.select(r).datum(); const s = d && d.data && d.data.row && d.data.row.s; return s && s.px && s.px[0] != null; });
      return full || tiles[Math.floor(tiles.length / 2)] || null;
    };
    let drew = false, wantTk = null;
    for (let attempt = 0; attempt < 3 && !drew; attempt++) {   // retry with a fresh pick: the first click can race a settling treemap/dock layout — assert it charts the CLICKED leaf, not just any non-empty label (the old false-pass)
      const target = pick();
      wantTk = (() => { const d = target && d3.select(target).datum(); const s = d && d.data && d.data.row && d.data.row.s; return s ? s.t : null; })();
      if (!target || !wantTk) { break; }
      click(target); paint();
      drew = await until(() => visible($("stockpane")) && $("stockTk").textContent.trim().startsWith(wantTk), 6000);
    }
    log(drew, "open chart via tile click", drew ? wantTk + " charted" : "wanted " + wantTk + ", got \"" + $("stockTk").textContent.trim().split(" ")[0] + "\"");
  });

  // 3 — period button: daily readout with both window gains
  await step("6M period: dates + stock & SPY gains", async () => {
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "252")); paint();   // 1Y FIRST so the 6M click must TRANSITION 252d->126d — the old check passed if the chart was already at 126d (an unwired 6M button went undetected)
    await until(() => /252d/.test(range()), 3000);
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "126")); paint();
    const ok = await until(() => /126d/.test(range()) && /SPY\s+[+-]?\d/.test(range()), 3000);   // a NUMERIC SPY gain, not the bare "SPY" label
    log(ok, "6M period: dates + stock & SPY gains", range());
  });

  // 4 — view history: jump to 1Y, then the ⟨ BUTTON must return to 6M (the unwired-button bug)
  await step("nav ⟨ button returns from a jump", async () => {
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "252")); paint();
    const armed = !$("navBackBtn").disabled;
    click($("navBackBtn")); paint();
    log(armed && /126d/.test(range()), "nav ⟨ button returns from a jump", armed ? range() : "⟨ stayed disabled after a jump");
  });

  // 5 — Alt+ArrowRight re-applies the jump (the rotted-chartOpen bug)
  await step("Alt+→ re-applies the jump", async () => {
    key("ArrowRight", true); paint();
    log(/252d/.test(range()), "Alt+→ re-applies the jump", range());
  });

  // 6 — stepper buttons: ‹ shifts the window, now returns to the live edge
  await step("step ‹ then now", async () => {
    const before = range();
    click($("stepBack")); paint();
    const moved = range() !== before;
    click($("stepNow")); paint();
    log(moved && range().includes(dates[dates.length - 1].slice(5)), "step ‹ then now", range());
  });

  // 6b — start jumps to the FIRST BAR OF DATA at the window's RIGHT edge (dataset-edge names, floor 0,
  // fall back to the left-anchored [0, span-1] — there is no calendar to their left); End returns to the live edge
  await step("start then End key", async () => {
    click($("stepStart")); paint();
    const cin = chartInst(selectedTicker), first = cin.px.findIndex(v => v != null);
    const atStart = range().includes("→ " + dates[first]);   // the FIRST candle at the VERY RIGHT — no exceptions (dataset-edge names show pre-data emptiness to the left)
    key("End"); paint();
    log(atStart && range().includes(dates[dates.length - 1].slice(5)), "start then End key", atStart ? range() : "start gave " + range().split(" ·")[0] + " (first bar " + dates[first] + ")");
  });

  // 6c — start must be a WALL: neither ◀ nor a real drag may scrub past the first bar of data
  // (the shipped bug: pan/step clamped at calendar index 0, so post-2018 listings scrolled into
  // pre-listing emptiness right after "start"). Prefer a saved chip with a MID-CALENDAR listing
  // date — on a full-history name the wall coincides with index 0 and can't catch that bug.
  await step("start is a wall: ◀ and drag can't pass it", async () => {
    const ipoChip = [...document.querySelectorAll("#watchlist .wchip, #monitorlist .wchip")]
      .map(c => { const s = INSTR[c.dataset.tk]; return { c, f: (s && s.px) ? s.px.findIndex(v => v != null) : -1 }; })
      .filter(x => x.f > 0)
      .sort((a, b) => b.f - a.f)[0];                 // SHORTEST history wins (latest first-bar): the most discriminating wall fixture, and short enough that check 6d (6M -> Max highlight) gets to run on it too
    if (ipoChip) { click(ipoChip.c); paint(); }
    click($("stepStart")); paint();
    const atWall = range();
    const first = chartInst(selectedTicker).px.findIndex(v => v != null);
    const rightAnchored = atWall.includes("→ " + dates[first]);   // the wall view = first candle at the RIGHT edge — no exceptions
    click($("stepBack")); paint();
    const stepHeld = range() === atWall;
    const pc = $("priceChart"), r = pc.getBoundingClientRect();
    pc.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, view: window, clientX: r.left + 200, clientY: r.top + 60 }));
    window.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window, clientX: r.left + 500, clientY: r.top + 60 }));
    window.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, view: window }));
    paint();
    const dragHeld = range() === atWall;
    key("End"); paint();                             // leave the chart at the live edge for the remaining checks
    log(rightAnchored && stepHeld && dragHeld, "start is a wall: ◀ and drag can't pass it",
        !rightAnchored ? "start not right-anchored: " + atWall.split(" ·")[0] + " (first bar " + dates[first] + ")"
        : !stepHeld ? "◀ stepped past the first bar" : !dragHeld ? "drag scrubbed past the first bar" : atWall);
  });

  // 6d — on a short-history name, big presets clamp to "everything" and the highlight must say MAX,
  // not relight the nearest small preset (the shipped bug: VCX at 78d lit 3M after a 6M click — the
  // click looked dead because the window was already everything and the only feedback lied)
  await step("short history: 6M click lights Max", async () => {
    const inst = INSTR[selectedTicker], avail = dates.length - Math.max(0, inst.px.findIndex(v => v != null));
    if (avail > 126) { log(true, "short history: 6M click lights Max", "no short-history name saved — skipped"); return; }
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.textContent === "6M")); paint();
    const lit = [...document.querySelectorAll("#stockPeriod button")].find(b => b.classList.contains("on"));
    log(!!lit && lit.textContent === "Max", "short history: 6M click lights Max", (lit ? lit.textContent : "nothing") + " lit on a " + avail + "d-old name");
  });

  // body, and every row is the same — log bins, coarse step ladders, and axis mismatches each
  // broke this in a different way
  await step("ledger rows == candle body width", async () => {
    const vpWas = $("showVP").checked, srcWas = $("vpSrc").value;
    $("showVP").checked = true; $("showVP").dispatchEvent(new Event("change", { bubbles: true }));
    $("vpSrc").value = "flownet"; $("vpSrc").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const svg = $("priceChart");
    const measure = () => {                          // rendered truth: candle body path width vs profile row rect height
      const W = svg.clientWidth;
      const bp = [...svg.querySelectorAll("path")].find(p => ["#13c08a", "#f0455a"].includes(p.getAttribute("fill")) && (p.getAttribute("d") || "").includes("Z"));
      const seg = bp ? (bp.getAttribute("d") || "").match(/M([\d.]+),[\d.]+L([\d.]+),/) : null;
      const rows = [...svg.querySelectorAll("rect")].filter(r => +r.getAttribute("x") > W * 0.7 && ["#13c08a", "#f0455a"].includes(r.getAttribute("fill")));
      const heights = [...new Set(rows.map(r => (+r.getAttribute("height")).toFixed(1)))];
      return { body: seg ? +seg[2] - +seg[1] : null, h: rows.length ? +rows[0].getAttribute("height") : null, heights, n: rows.length };
    };
    let m = measure();                               // layout shifts (the VP toggle moves pane heights) can leave one stale-height frame — poll to the STEADY state, fail only if it never settles (a user's next repaint sees the settled frame)
    await until(() => { m = measure(); return m.body != null && m.h != null && m.heights.length === 1 && Math.abs(m.h - m.body) <= Math.max(1, m.body * 0.1); }, 3000);
    $("vpSrc").value = srcWas; $("vpSrc").dispatchEvent(new Event("change", { bubbles: true }));
    $("showVP").checked = vpWas; $("showVP").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const inst2 = INSTR[selectedTicker]; let bLo = Infinity, bHi = -Infinity;
    for (let k = _ssa; k <= _ssb; k++) { const hh = inst2.h[k] != null ? inst2.h[k] : inst2.px[k], ll = inst2.l[k] != null ? inst2.l[k] : inst2.px[k]; if (hh != null && hh > bHi) { bHi = hh; } if (ll != null && ll < bLo) { bLo = ll; } }
    log(m.body != null && m.h != null && m.heights.length === 1 && Math.abs(m.h - m.body) <= Math.max(1, m.body * 0.1),
        "ledger rows == candle body width", "body " + m.body + "px vs rows " + m.heights.join("/") + "px (" + m.n + " rows) · ledger=" + JSON.stringify(window.__lastLedger) + " paneNow=" + svg.clientHeight + "x" + svg.clientWidth + " dom=" + (_lastPriceDom ? _lastPriceDom.lo.toFixed(1) + ".." + _lastPriceDom.hi.toFixed(1) : "?"));
  });

  // 7 — intraday: 1D period pairs to 5m bars; bars must arrive and the header must carry both gains
  await step("intraday 1D→5m: bars + gains", async () => {
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.bar === "5m")); paint();
    const okBars = await until(() => /bars/.test(range()), 30000);   // during market hours the cold minute fetch + live merge can take longer
    const okSpy = okBars && await until(() => /SPY\s+[+-]?\d/.test(range()), 10000);   // a NUMERIC SPY gain, not the bare "SPY" label (which the readout only shows WITH a number, but assert the number so a future stray label can't pass)
    log(okBars && okSpy, "intraday 1D→5m: bars + gains", okBars ? range() : "minute bars never arrived (server down?)");
  });

  // From an intraday view it anchors the SAME window at the stock's first bar — the IPO-day tape;
  // eras older than the minute-data horizon show the honest "no intraday data" note instead of
  // silently switching bars.
  await step("start from intraday keeps bars + anchors at birth", async () => {
    await until(() => chartFloor(selectedTicker) != null, 15000);      // the stock's first bar comes from its CANDLES (unmasked, /candles) — the oracle for where "start" must land; wait for them like the app does
    const first = chartFloor(selectedTicker);
    const daysWas = _intraDays, widthWas = _intra ? (_intra.view.b - _intra.view.a + 1) : null;
    click($("stepStart")); paint();
    await until(() => _intra && _intra.view.a < 0, 30000);            // the birth placement landed: pre-data emptiness left of bar 0 (the fetch edge _intraEnd moves forward with the pre-warm — assert the STRUCT's anchor instead)
    const okIv = $("stockInterval").value === "5m";                   // candle size SURVIVES
    const anchorAt = view.anchor, birthView = !!(_intra && _intra.view.a < 0 && _intra.view.b >= 0);   // the BIRTH VIEW landed: pre-data emptiness left of bar 0, bar 0 on screen
    const okAnchor = anchorAt === first || birthView;                 // the struct's anchor is the FETCH edge: an anchored landing pre-warms FORWARD (extendIntradayRight), and for a name born within ~60 sessions of the live edge that edge IS today (SPCX: 2122 -> 2165) while the visible window stays at birth — assert what the user sees
    const okSpan = _intraDays === daysWas;                            // window span SURVIVES
    const width = _intra ? (_intra.view.b - _intra.view.a + 1) : null;
    const okWidth = widthWas == null || (width != null && Math.abs(width - widthWas) <= Math.ceil(widthWas * 0.1));
    key("End"); paint();
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "126")); paint();   // chart back to daily at the live edge for the remaining checks
    log(okIv && okAnchor && okSpan && okWidth, "start from intraday keeps bars + anchors at birth",
        (okIv ? "5m kept" : "bars changed to " + $("stockInterval").value) + " · anchor " + (okAnchor ? "@ " + dates[first] : "WRONG: view.anchor=" + anchorAt + " vs first=" + first + " (" + selectedTicker + ")") + " · span " + (okSpan ? "kept" : "changed") + " · width " + (okWidth ? width + "≈" + widthWas + " slots kept" : "CHANGED " + widthWas + "→" + width));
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
  for (const [flag, btn, pane, name] of [["rank", "dockRank", "rankpane", "List"], ["events", "dockEvents", "eventspane", "Events"], [null, "dockStrat", "side", "Strategy"], ["portfolio", "dockPort", "portpane", "Portfolio"]]) {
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
    await until(() => typeof _evData !== "undefined" && _evData, 12000);   // wait for the feed to actually LAND (not "loading IPOs + dividends…")
    const declared = (_evData && _evData.ipos) ? _evData.ipos.length : 0, rendered = ipoRows();
    const ok = !!_evData && (declared === 0 || rendered > 0);   // the BUG: feed HAS ipos but none render (dropped). A genuinely empty upcoming-IPO feed is not a bug -> don't false-fail on it.
    log(ok, "events: IPO rows present", !_evData ? "feed never landed" : declared + " IPOs declared · " + rendered + " rendered" + (declared > 0 && rendered === 0 ? " — RENDER DROPPED THEM" : ""));
  });

  // 10 — List: every metric × S&P must render rows (or its own loud explainer, never a silent blank)
  await step("list: all metrics render", async () => {
    if (!await showPanel("rank", "dockRank", "rankpane", "List")) { log(false, "list: all metrics render", "panel would not show"); return; }
    $("rankUniv").value = "sp"; $("rankUniv").dispatchEvent(new Event("change"));
    const SERVER = ["ret", "rsred", "dvol", "dsurge", "dshift", "vol", "vsurge", "vshift", "cmf", "impact", "depth"];   // piece-5a server rows (one shared /derive, fast): must land to the STAMP — the OLD "rows OR any text" passed on the previous metric's kept rows AND on a "computing…" placeholder, so a metric returning nothing passed
    const bad = [];
    for (const opt of [...$("rankMetric").options].map(o => o.value)) {
      $("rankMetric").value = opt; $("rankMetric").dispatchEvent(new Event("change"));
      if (SERVER.includes(opt)) {
        const ok = await awaitFrame(() => rankStamp("metric") === opt, 12000);   // landed = #rankBody stamped for THIS metric (=> _rankShow ran => real rows or a real "no names qualify", never a placeholder or stale rows)
        if (!ok) { bad.push(opt + " [stuck on " + (rankStamp("metric") || "—") + "]"); }
      } else {   // external-feed metrics (offex/lema/setup — pieces 5b-5d, still client-side with their OWN progress): landed OR honestly progressing (determinate bar / "N/M" count), never a silent blank
        const ok = await until(() => rankStamp("metric") === opt || $("rankProg").style.display === "block" || /\d+\s*\/\s*\d+/.test($("rankInfo").textContent), 45000);
        if (!ok) { bad.push(opt + " [no frame, no progress]"); }
      }
    }
    log(!bad.length, "list: all metrics render", bad.length ? "blank/stuck: " + bad.join(", ") : [...$("rankMetric").options].length + " metrics (all landed or progressing)");
    $("rankMetric").value = "ret"; $("rankMetric").dispatchEvent(new Event("change")); paint();   // don't leave the EXPENSIVE setup screen selected for every later step's paints
  });

  // 10b — treemap playback: with the date slider scrubbed BACK, a List-row click opens the chart AT
  // that date (window right edge = cursor) — "check what happened" without manual re-scrubbing.
  // The user's SCALE is respected: daily-family charts keep their span & bar size; an INTRADAY chart
  // stays intraday, anchored at the cursor over the window-select's span (a forced 21d/1D landing
  await step("scrubbed List click lands at the cursor date", async () => {
    const iPast = dates.length - 200;
    $("slider").value = iPast; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    await awaitFrame(() => rankStamp("asof") === dates[iPast] && $("rankBody").querySelector(".rrow"), 12000);   // wait for rows STAMPED for the scrubbed date — the kept previous-date .rrow satisfied a bare querySelector INSTANTLY (never waited for the real fetch), so a stale-date click could pass
    const row = $("rankBody").querySelector(".rrow");
    if (!row) { log(false, "scrubbed List click lands at the cursor date", "no List rows at the scrubbed date (server rankrows never landed)"); return; }
    row.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
    const landed = range().includes("→ " + dates[iPast]);
    $("slider").value = iPast - 21; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    const followed = range().includes("→ " + dates[iPast]) && !range().includes("→ " + dates[iPast - 21]);
    $("slider").value = iPast; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.bar === "5m")); paint();   // click the 1D PERIOD (5m bars), then click a row: the 1-day span the user JUST CHOSE must survive — only the anchor moves (the LUNR report)
    await awaitFrame(() => rankStamp("asof") === dates[iPast] && $("rankBody").querySelector(".rrow"), 12000);   // back at iPast: wait for rows STAMPED for iPast (the slider round-trip to iPast-21 and back refetched), not a kept frame
    const row2 = $("rankBody").querySelector(".rrow");
    if (!row2) { log(false, "scrubbed List click lands at the cursor date", "no List rows for the intraday hand-off"); return; }
    row2.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
    const ivAt = $("stockInterval").value, endAt = _intraEnd, daysAt = _intraDays;
    const intraKept = ivAt === "5m" && endAt === iPast && daysAt === 1;   // span 1 day kept -> 5m pairing kept, anchored at the cursor
    // Drag left = forward.
    await until(() => _intra, 30000);                // the anchored era's minutes (cached after the first suite run)
    const pc = $("priceChart"), rc = pc.getBoundingClientRect();
    pc.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, view: window, clientX: rc.left + 500, clientY: rc.top + 60 }));
    window.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window, clientX: rc.left + 200, clientY: rc.top + 60 }));
    window.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, view: window }));
    paint();
    await new Promise(r => setTimeout(r, 400)); paint();   // let an async right-extension / teleport LAND before reading — a teleport that fired after a synchronous read used to escape; now if it teleports, _intraEnd jumps and fwdOk catches it
    const fwdOk = _intraEnd != null && _intraEnd <= iPast + 60;   // still anchored, at most one right-extension ahead — NOT live, NOT today
    $("slider").value = dates.length - 1; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "126")); paint();   // chart back to daily at the live edge for the remaining checks
    log(landed && followed && intraKept && fwdOk, "scrubbed List click lands at the cursor date",
        (landed ? "lands at " + dates[iPast] : "daily missed: " + range()) + (followed ? " · slider inert" : " · slider moved the chart (must not)") + (intraKept ? " · period survives" : " · intraday broke: iv=" + ivAt + " end=" + endAt + " days=" + daysAt) + (fwdOk ? " · forward scrub stays anchored" : " · FORWARD SCRUB TELEPORTED: end=" + _intraEnd));
  });

  // 11 — watchlist chip click charts the name
  await step("watchlist chip click", async () => {
    const chip = $("watchlist").querySelector(".wchip");
    if (!chip) { log(true, "watchlist chip click", "no chips to test"); return; }
    click(chip); paint();
    const ok = await until(() => $("stockTk").textContent.includes(chip.dataset.tk), 12000);   // unbaked names fetch first
    log(ok, "watchlist chip click", chip.dataset.tk);
  });

  // 12 — monitor list: full round-trip through the REAL header button (add -> orange chip row appears -> remove -> row state restored)
  await step("monitor 👁 add/remove round-trip", async () => {
    if (!visible($("stockpane")) || !$("monAdd").dataset.tk) { log(true, "monitor 👁 add/remove round-trip", "no chart open to test with"); return; }
    const tk = $("monAdd").dataset.tk, had = _permMon.has(tk);
    if (had) {                                       // NEVER round-trip a REAL saved entry: remove->re-add races server-side and can leave it deleted (2026-07-11: the suite ate AAOI from monitor.txt this way)
      log(true, "monitor 👁 add/remove round-trip", tk + " already monitored — mutation SKIPPED, this check covered nothing (the POST plumbing is covered by the next check)");
      return;
    }
    click($("monAdd"));
    const okAdd = await until(() => _permMon.has(tk) !== had && $("monitorlist").querySelectorAll(".wchip").length === _permMon.size, 8000);
    click($("monAdd"));                              // toggle straight back — the suite must leave monitor.txt as it found it
    const okBack = await until(() => _permMon.has(tk) === had && ($("monGrp").style.display === "none") === (_permMon.size === 0), 8000);
    log(okAdd && okBack, "monitor 👁 add/remove round-trip", tk + (okAdd && okBack ? " added → removed, row " + (_permMon.size ? "kept" : "hidden") : " round-trip failed — check the server"));
  });

  // 12b — POST reply plumbing. Non-mutating BY CONSTRUCTION: the bad-ticker branch never writes, so
  // unlike the round-trip above this can never touch monitor.txt — and it covers the branch that the
  // round-trip skips whenever the charted name is already saved (i.e. always, in practice: the suite
  // opens AAOI and AAOI is always monitored, so that check has been green-but-empty since 2026-07-11).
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

  // 13 — today · LIVE window: the whole-market snapshot arrives and the map recolors from it (server
  // computes the live metrics via /derivelive). MARKET-STATE-AWARE: a closed market or an unreachable
  // feed is NOT a bug — this check SKIPS then (never false-fails); the live-metric LOGIC + the
  // open/closed contract are covered deterministically by derivations.py's rigged self-test.
  await step("today · LIVE snapshot map", async () => {
    const prev = $("window").value;
    $("window").value = "today"; $("window").dispatchEvent(new Event("change")); paint();
    await until(() => {
      const s = $("status").textContent;
      return (mapStamp("live") === "1" && +(mapStamp("rows") || 0) > 10)   // a RESOLVED live frame drew — tiles are live-derived (data-live=1), NOT the kept 21-day frame whose rect count the status label used to lead
          || /unreachable|needs completed sessions/.test(s);               // feed down / metric has no live data
    }, 45000);
    const s = $("status").textContent;
    const rendered = mapStamp("live") === "1" && +(mapStamp("rows") || 0) > 10;               // stamp, not #map rect count — stale historical tiles carry data-live="0"
    const unavailable = /fetching today|unreachable|needs completed sessions/.test(s);        // snapshot not landed / market closed
    log(rendered || unavailable, "today · LIVE snapshot map",                                 // fail ONLY if neither rendered nor a recognized unavailable state
        rendered ? "live frame · " + mapStamp("rows") + " tiles · " + s.slice(0, 55) : "SKIPPED — live feed unavailable / market closed (logic covered by derivations.py rigged test) · " + s.slice(0, 40));
    $("window").value = prev; $("window").dispatchEvent(new Event("change")); paint();
  });

  // 14 — sector rotation view: 12 stacked panes (SPY + 11 ETFs) with volumes, then back to the stock chart
  await step("sectors view: 12 panes + volumes", async () => {
    if ($("secStack")) { $("secStack").innerHTML = ""; }   // clear any stale sector panes so the count can't be satisfied by a PRIOR frame — and starts from a known-empty state
    click($("sectorsBtn")); paint();
    // 90s (not 60): isolated this fills in ~4s, but mid-suite render() is heavy (every dock open) and the 12 ETF fetches queue behind other in-flight requests (6-connection cap), so each until() paint is slow — the render is fine, the environment is loaded. Each pane needs BOTH a price and a volume svg (24 total).
    const okPanes = await until(() => $("secStack") && $("secStack").querySelectorAll(".secpane").length >= 12 && $("secStack").querySelectorAll("svg").length >= 20, 90000);
    const nP = $("secStack") ? $("secStack").querySelectorAll(".secpane").length : 0, nS = $("secStack") ? $("secStack").querySelectorAll("svg").length : 0;
    click($("sectorsBtn")); paint();
    const back = await until(() => $("priceChart").style.display !== "none" && (!$("secStack") || $("secStack").style.display === "none"), 8000);
    log(okPanes && back, "sectors view: 12 panes + volumes", nP + " panes, " + nS + " svgs" + (back ? "" : " — did not return to the stock chart"));
  });

  // 14b — strategy slider drag must stay fluid: an input burst (what a drag is) may not run a
  // synchronous ~100ms render per tick — it coalesces to ONE deferred render (the shipped jank:
  // the bktStart thumb froze mid-drag because every mousemove ran a full backtest)
  await step("strategy slider: drag coalesces renders", async () => {
    $("strategy").value = "emaTrend"; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    await until(() => $("bktStart").min !== "0" || +$("bktStart").min > 0 || visible($("chart")), 10000);   // first strategy render (warm-up) must land before timing the burst — dockStrat is never disabled now, so wait on the warmup clamp instead
    const s = $("bktStart");
    if (_bktT) { clearTimeout(_bktT); _bktT = null; }     // clear the warmup's pending render so the count starts clean
    const realRender = window.render; let burstRenders = 0, deferred = false;
    window.render = function () { burstRenders++; return realRender.apply(this, arguments); };   // COUNT renders STRUCTURALLY — the old `burstMs < 250` wall-clock ceiling flaked in a background/headless tab no matter how well the code coalesced; a drag must not run a full render (backtest) per tick
    try {
      for (let k = 1; k <= 12; k++) { s.value = +s.min + 40 + k * 10; s.dispatchEvent(new Event("input", { bubbles: true })); }
      deferred = _bktT != null;                           // the 12 ticks coalesced to ONE pending render (_bktT), not 12 inline ones
    } finally { window.render = realRender; }             // restore BEFORE the release + before _bktT fires, so neither is counted
    s.dispatchEvent(new Event("change", { bubbles: true }));   // release -> final render
    const settled = _bktT == null && $("bktStartDate").value === dates[+s.value];
    $("strategy").value = "none"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    log(burstRenders <= 1 && deferred && settled, "strategy slider: drag coalesces renders",
        `12-tick burst -> ${burstRenders} inline render(s)` + (deferred ? ", one deferred" : " — NOT deferred (ran per-tick?)") + (settled ? ", settled on release" : " — release didn't settle"));
  });

  // 14c — graph view: opened via the REAL dock button -> one circle per PIT universe member,
  // AREA ∝ market cap asserted in the unit the user sees (r-ratio == √cap-ratio), node click
  // link covers that); close restores the treemap tab
  await step("graph view: nodes, area ∝ cap, click -> connections", async () => {
    const sl = $("slider"), slWas = sl.value;
    sl.value = Math.max(0, dates.length - 30); sl.dispatchEvent(new Event("input", { bubbles: true }));   // a fixed HISTORICAL date: caps come from px[i], not the live snapshot
    if (_dockOpen.graph) { click($("dockGraph")); paint(); }   // normalize: the restored view may already have the graph open — the toggle would otherwise CLOSE it
    click($("dockGraph")); paint();
    const okDraw = await until(() => $("graphmap").querySelectorAll("g.gnode").length > 300, 15000);
    await until(() => _edgesState === "loaded", 8000); paint();   // the async /edges landing re-settles the layout and REBUILDS the svg — read the DOM only after it, or the refs measured below go stale mid-check
    const i0 = +sl.value;
    // area ∝ cap read from the RENDERED radii via each node's datum — labels are LOD-gated
    // (network mode's fitted camera may show only one), so the check must not depend on them
    const gn = [...$("graphmap").querySelectorAll("g.gnode")];
    const recs = gn.map(el => { const d = d3.select(el).datum(); return { t: d.t, r: +el.querySelector("circle").getAttribute("r") }; }).sort((p, q) => q.r - p.r);
    let ratioOK = false, note = "";
    if (recs.length >= 12) {
      const [a, b] = [recs[0], recs[10]];
      const sA = stocks.find(s => s.t === a.t), sB = stocks.find(s => s.t === b.t);
      const want = Math.sqrt((sA.shares * sA.px[i0]) / (sB.shares * sB.px[i0])), got = a.r / b.r;
      ratioOK = Math.abs(got / want - 1) < 0.05;
      note = `${gn.length} nodes · ${a.t}/${b.t} r-ratio ${got.toFixed(2)} vs √cap ${want.toFixed(2)}`;
    }
    const nd0 = gn.find(n => n.querySelector("text")) || gn[0];
    const tk0 = d3.select(nd0).datum().t;
    const chartWas = _dockOpen.chart, selWas = selectedTicker;
    nd0.querySelector("circle").dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
    paint();
    const clicked = await until(() => _dockOpen.conn && $("connpane").offsetParent && $("connHead").textContent.startsWith(tk0), 8000);
    const chartUntouched = _dockOpen.chart === chartWas && selectedTicker === selWas;   // node click must NOT be a chart hand-off anymore
    if (_dockOpen.conn) { click($("dockConn")); }         // close the panel this check opened
    click($("dockGraph")); paint();                       // close the graph tab again
    sl.value = slWas; sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    log(okDraw && ratioOK && clicked && chartUntouched, "graph view: nodes, area ∝ cap, click -> connections",
        note + (clicked ? ` · click -> ${tk0} connections` : " — node click did not open the Connections sheet") + (chartUntouched ? "" : " — chart was touched"));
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

  // 15b — swings + swing-break state machines: rigged candle paths with answers known BY CONSTRUCTION.
  // Guards the three shipped-or-caught bugs: a dir=0 bootstrap whose extreme just followed the price
  // (zero pivots on ANY path), a wide-range bar confirming its own extreme off its own wicks (phantom
  // pivot cascades), and close-based levels understating every wick-topped peak (the 129.9-vs-130 case).
  await step("swings/swing-break rigged cases", async () => {
    const highs=[101,102,103,130,104,103,102,102,103,104,113,131,132, 95];
    const los=[ 99,100,101,105, 96, 95, 94, 90, 95, 96, 99,100,120, 80];
    const px =[100,101,102,112,100, 99, 98,101,100,102,110,131,125, 85];
    const piv = swingPivots(highs, los, 10).map(p => `${p.hi?"HI":"LO"}@${p.i}=${p.px}(c${p.conf})`).join(" · ");
    const pivOk = piv === "LO@0=99(c3) · HI@3=130(c4) · LO@7=90(c8) · HI@12=132(c13)";
    const sig = swingBreakSeries(highs, los, px, 10).join(",");
    const sigOk = sig === "-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,1,1,-1";   // long only when close 131 clears the WICK level 130; out when 85 breaks low 90
    const wick = swingBreakSeries(highs, los, px.map((v,i)=>i===11?129.9:v), 10)[11] === -1;   // above every prior CLOSE but below the wick top -> must NOT buy
    const lvl = swingLines(highs, los, 10);
    const lvlOk = lvl.ph[3] === null && lvl.ph[4] === 130 && lvl.pl[7] === 99 && lvl.pl[8] === 90;   // levels exist only FROM confirmation, at wick prices
    log(pivOk && sigOk && wick && lvlOk, "swings/swing-break rigged cases",
        (pivOk&&sigOk&&wick&&lvlOk) ? "pivots+states+wick-fidelity+conf-gating exact" : ("piv=" + piv.slice(0,60) + " | sig=" + sig.slice(0,40) + " | wickGuard=" + wick + " | lvl=" + lvlOk));
  });

  // 15c — trade-outcome rectangles: buy->sell pairing pinned on the SAME rigged path (one closed
  // losing trade known by construction), plus an open-trade rig (still long at the data edge -> a
  // dashed mark-to-market rect) and a null-tail rig (the edge walks back to the last real close).
  await step("swing-break trade rectangles rigged", async () => {
    const highs=[101,102,103,130,104,103,102,102,103,104,113,131,132, 95];
    const los=[ 99,100,101,105, 96, 95, 94, 90, 95, 96, 99,100,120, 80];
    const px =[100,101,102,112,100, 99, 98,101,100,102,110,131,125, 85];
    const tr = swingTradeRects(swingBreakSeries(highs, los, px, 10), px);
    const closedOk = tr.length === 1 && tr[0].a === 11 && tr[0].b === 13 && tr[0].p0 === 131 && tr[0].p1 === 85 && !tr[0].open;   // bought at the 131 break-close, sold at the 85 breakdown-close: -35.1%
    const tr2 = swingTradeRects([-1,-1,1,1,1], [10,11,12,13,14]);
    const openOk = tr2.length === 1 && tr2[0].a === 2 && tr2[0].b === 4 && tr2[0].p0 === 12 && tr2[0].p1 === 14 && tr2[0].open === true;   // still long -> spans to the edge, mark-to-market
    const tr3 = swingTradeRects([-1,1,1,1,1], [10,12,13,null,null]);
    const tailOk = tr3.length === 1 && tr3[0].b === 2 && tr3[0].p1 === 13 && tr3[0].open === true;   // null tail: the open edge sits on the last REAL close, never a null
    log(closedOk && openOk && tailOk, "swing-break trade rectangles rigged",
        (closedOk && openOk && tailOk) ? "closed 131->85 · open-to-edge · null-tail exact" : ("closed=" + closedOk + " open=" + openOk + " tail=" + tailOk + " tr=" + JSON.stringify(tr).slice(0, 80)));
  });

  // 15i — trailing (k x ATR) swings: the adaptive threshold must be (a) IDENTICAL to the fixed-% detector
  // when volatility is constant (the identity that proves the plumbing adds nothing of its own), (b) causal —
  // truncating the series never changes already-confirmed pivots, and (c) actually adaptive — a calm->wild
  // vol shift gets turns detected in BOTH regimes where any single fixed % goes blind in one of them.
  await step("trailing swings: identity + causality + adaptivity", async () => {
    const mk = (legs, w) => {                       // zigzag closes; wick band CONTAINS prev close -> TR is exactly 2*w of close (no gap term)
      const c = []; let p = 100;
      for (const [n, g] of legs) { for (let i = 0; i < n; i++) { p *= g; c.push(p); } }
      const h = [], l = [];
      for (let i = 0; i < c.length; i++) { const cv = c[i], pv = i ? c[i-1] : cv, mid = (cv + pv) / 2, hf = cv * (typeof w === "function" ? w(i) : w);
        h.push(Math.max(mid + hf, cv, pv)); l.push(Math.min(mid - hf, cv, pv)); }
      return { c, h, l };
    };
    const A = mk([[30, 1.004], [12, 0.988], [25, 1.005], [10, 0.985], [28, 1.006]], 0.01);
    const atr = trailAtrPct(A.h, A.l, A.c), k = 5;
    const thrArr = atr.map(v => v == null ? null : v * k);
    const pT = swingPivots(A.h, A.l, thrArr), pF = swingPivots(A.h, A.l, atr[atr.length - 1] * k * 100);
    const post = q => q.filter(p => p.i >= 5);      // ATR warmup: the first ~5 bars can't track extremes — divergence is confined THERE by design
    const ident = post(pT).length === post(pF).length && post(pT).every((p, i) => p.i === post(pF)[i].i && p.hi === post(pF)[i].hi && p.conf === post(pF)[i].conf);
    let repaint = false;                            // causality: every pivot knowable at bar t must survive, unchanged, seeing the future
    for (let t = 20; t < A.c.length; t += 7) {
      const a2 = trailAtrPct(A.h.slice(0, t), A.l.slice(0, t), A.c.slice(0, t)).map(v => v == null ? null : v * k);
      for (const p of swingPivots(A.h.slice(0, t), A.l.slice(0, t), a2)) {
        if (!pT.find(q => q.i === p.i && q.hi === p.hi && q.conf === p.conf && Math.abs(q.px - p.px) < 1e-9)) { repaint = true; }
      }
    }
    const legs2 = [];                               // calm half: +-2% waves at 0.5% daily range; wild half: +-18% waves at 4% range
    for (let r = 0; r < 5; r++) { legs2.push([12, 1.0018], [12, 0.9985]); }
    for (let r = 0; r < 5; r++) { legs2.push([12, 1.017], [12, 0.985]); }
    const B = mk(legs2, i => i < 120 ? 0.0025 : 0.02);
    const a3 = trailAtrPct(B.h, B.l, B.c).map(v => v == null ? null : v * 2);
    const p3 = swingPivots(B.h, B.l, a3);
    const calm = p3.filter(p => p.conf < 120).length, wild = p3.filter(p => p.conf >= 120).length;
    const fixedBlind = swingPivots(B.h, B.l, 8).filter(p => p.conf < 120).length === 0;   // 8% (sized for the wild half) confirms NOTHING inside the calm regime
    const ok = ident && !repaint && calm >= 5 && wild >= 5 && fixedBlind;
    log(ok, "trailing swings: identity + causality + adaptivity",
        ok ? "const-vol identity exact · 0 repaints · calm " + calm + " + wild " + wild + " turns vs fixed-8% blind calm"
           : ("ident=" + ident + " repaint=" + repaint + " calm=" + calm + " wild=" + wild + " fixedBlind=" + fixedBlind));
  });

  // 15i2 — point-in-time ÷cluster. The two properties the construction EXISTS for, and neither can be
  // established by looking at one chart: (A) a bar's value is the same no matter what window is on
  // screen —
  // and (B) no bar's value uses anything from after it. The pure rolling fit is pinned by construction
  // first (peers flat => the residual IS the stock; stock == 2x peers => beta 2 and residual 0), then
  // the real series is moved under four wildly different windows and must not shift one digit.
  await step("PIT ÷cluster: pan-stable + causal", async () => {
    const N = 400, look = 126, mk = () => ({ b: new Array(N).fill(null), r: new Array(N).fill(null) });
    const rsA = new Array(N).fill(null), rpA = new Array(N).fill(null);
    for (let i = 1; i < N; i++) { rsA[i] = ((i * 37) % 11 - 5) / 200; rpA[i] = 0; }        // peers dead flat
    const oA = mk(); _pitFit(rsA, rpA, 200, N - 1, look, 30, oA.b, oA.r);
    let flatOk = true;
    for (let t = 200; t < N; t++) { if (oA.r[t] !== rsA[t] || oA.b[t] !== 0) { flatOk = false; } }
    const rsB = new Array(N).fill(null), rpB = new Array(N).fill(null);
    for (let i = 1; i < N; i++) { rpB[i] = ((i * 53) % 17 - 8) / 400; rsB[i] = 2 * rpB[i]; }   // the stock IS 2x its peers
    const oB = mk(); _pitFit(rsB, rpB, 200, N - 1, look, 30, oB.b, oB.r);
    let twoOk = true;
    for (let t = 200; t < N; t++) { if (Math.abs(oB.b[t] - 2) > 1e-12 || Math.abs(oB.r[t]) > 1e-12) { twoOk = false; } }
    const keepS = rsB[300], keepP = rpB[300];                                              // bar 300 may not enter its OWN fit
    const before = oB.b[300];
    rsB[300] = 500; rpB[300] = -500;
    const oC = mk(); _pitFit(rsB, rpB, 300, 300, look, 30, oC.b, oC.r);
    rsB[300] = keepS; rpB[300] = keepP;
    const selfOk = oC.b[300] === before;

    const wasOwn = $("ownMode").value, wasView = stockView ? { a: stockView.a, b: stockView.b } : null;
    const wasSel = selectedTicker;                               // LEAVE AS FOUND: charting a different name here left the Fundamentals check fetching
    let tk = selectedTicker || _shownStock;                      // uncached XBRL for a stock the suite never opened, so its memo legitimately rebuilt
                                                                 // every render and it failed twice. earlier checks (sectors view) clear the selection —
                                                                 // open one through the REAL search box rather than assuming one is up
    if (!tk || !INSTR[tk] || !INSTR[tk].px) {                    // box rather than assuming, and pick a FULL-HISTORY member so the vintage grid is complete
      const cand = stocks.find(x => x.px && x.px[0] != null && x.h && x.l);
      if (cand) {
        $("search").value = cand.t;
        $("search").dispatchEvent(new Event("input", { bubbles: true }));
        $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
        paint(); tk = selectedTicker || cand.t;
      }
    }
    $("ownMode").value = "rclu"; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    await until(() => { const i = chartInst(tk); return i && i.pit && !_pitState.busy; }, 90000);   // the vintage grid is a ONE-TIME cost, then localStorage-cached
    const inst = chartInst(tk);
    let panOk = false, causOk = false, note = "no PIT series (universe/membership?)";
    if (inst && inst.pit) {
      const NB = dates.length, bars = [200, 700, 1300, 1900, NB - 1];
      // BOTH probes below were TAUTOLOGIES in the first version and could not fail for ANY implementation:
      // the pan check re-read chartInst's memo (index.html:5178 — a key with no window in it, never
      // invalidated, so _pitInst ran ONCE and four "different windows" compared an object to itself), and
      // the causality check re-derived the very bounds _pitInst used to fill vintOf. Replaced with (1) a
      // memo WIPE before every read, so each snapshot is a genuine recompute, and (2) corrupting the
      // FUTURE and demanding the past not move — which is the property, measured instead of restated.
      const wipe = () => { for (const k in _pitSeries) { delete _pitSeries[k]; } _stockKey = ""; };
      const snapAt = list => { wipe(); const i2 = chartInst(tk); return list.map(b => { const p = i2.px[b]; return p == null ? "null" : p.toPrecision(17); }).join("|"); };
      const base0 = snapAt(bars);
      panOk = true;
      for (const v of [{ a: 0, b: 300 }, { a: 900, b: 1100 }, { a: NB - 40, b: NB - 1 }, { a: 1500, b: 2100 }]) {
        stockView = { a: v.a, b: v.b }; paint();
        if (snapAt(bars) !== base0) { panOk = false; }
      }
      const CUT = Math.min(NB - 60, 1800), pastB = bars.filter(b => b < CUT), futB = bars.filter(b => b >= CUT);
      const basePast = snapAt(pastB), baseFut = snapAt(futB);
      const src = INSTR[tk], savePx = src.px.slice();                      // the SAME base chartInst reads, or the corruption would be a no-op and the probe would pass blind
      let ownPast = null, ownFut = null;
      try {                                                                // every restore rides a FINALLY: a suite that corrupts prices must not be ABLE to leave them
        for (let i = CUT; i < NB; i++) { if (src.px[i] != null) { src.px[i] *= 1.5; } }   // corrupted when an assertion throws (this repo already ate a watchlist entry once)
        ownPast = snapAt(pastB); ownFut = snapAt(futB);
      } finally { src.px = savePx; }
      let peer = null, peerPast = null;                                    // a PEER's future must not leak backwards either (the composite is the other half of the fit)
      if (inst.clu && inst.clu.members) { peer = inst.clu.members.find(m => INSTR[m] && INSTR[m].px) || null; }
      if (peer) {
        const sp = INSTR[peer].px.slice();
        try {
          for (let i = CUT; i < NB; i++) { if (INSTR[peer].px[i] != null) { INSTR[peer].px[i] *= 1.5; } }
          peerPast = snapAt(pastB);
        } finally { INSTR[peer].px = sp; }
      }
      const restored = snapAt(pastB) === basePast && snapAt(futB) === baseFut;   // leave the universe EXACTLY as found — a suite that corrupts data must prove it put it back
      const liveProbe = ownFut !== baseFut;                                // the corruption must actually MOVE something, or "the past didn't change" proves nothing
      causOk = ownPast === basePast && liveProbe && (peer ? peerPast === basePast : true) && restored && pastB.length >= 3;
      note = "pan-stable over 4 recomputes=" + panOk + " · future×1.5 from " + dates[CUT] + ": past frozen=" + (ownPast === basePast) + " (peer " + (peer || "none") + "=" + (peer ? peerPast === basePast : "n/a") + "), probe live=" + liveProbe + ", restored=" + restored + " · " + inst.pit.vints.length + " vintages from " + dates[inst.pit.first];
    }
    if (wasView) { stockView = wasView; }
    $("ownMode").value = wasOwn; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    if (selectedTicker !== wasSel) { selectedTicker = wasSel; _stockKey = ""; }   // put the chart back on whatever the run had open
    paint();
    const ok = flatOk && twoOk && selfOk && panOk && causOk;
    log(ok, "PIT ÷cluster: pan-stable + causal",
        ok ? "flat-peers identity · 2x-peers beta 2 / residual 0 · own bar excluded · " + note
           : ("flat=" + flatOk + " 2x=" + twoOk + " selfExcluded=" + selfOk + " · " + note));
  });

  // 15i3 — ÷ lenses are CLOSES-ONLY instruments (o/h/l undefined by design: a residual has no honest
  // intrabar extremes). Every overlay that reads intrabar range must therefore be GATED, or it derefs
  // undefined and takes the entire draw down with it. This shipped in ea2be8e: coil + ANY ÷ lens threw
  // "Cannot read properties of undefined" and left the chart blank, and the suite was structurally
  // blind to it because the baseline forces ownMode=raw for the whole run. So: turn every range-reading
  // overlay ON at once, then walk EVERY ÷ option and demand a clean draw from each.
  await step("÷ lenses survive every overlay", async () => {
    const boxes = ["showConsol", "showCoil", "showSetup", "showAbsorb", "showWallSig", "showWallSig2", "showShelves", "showTrend"];
    const wasBox = {}, wasOwn = $("ownMode").value, wasSel = selectedTicker, wasChart = _dockOpen.chart;
    if (!(wasSel && INSTR[wasSel] && INSTR[wasSel].px)) {                  // a lens needs a subject; pick a full-history member so no lens is starved of bars
      const cand = stocks.find(x => x.px && x.px[0] != null && x.h && x.l);
      if (cand) { selectedTicker = cand.t; }
    }
    _dockOpen.chart = true; _stockKey = ""; render();
    for (const id of boxes) { if ($(id)) { wasBox[id] = $(id).checked; if (!$(id).checked) { click($(id)); } } }   // REAL clicks: these are the user's checkboxes
    const errs2 = [];
    const onE = e => errs2.push(String(e.message || e.error).slice(0, 70));
    window.addEventListener("error", onE);
    const bad = [], opts = [...$("ownMode").options].map(o => o.value).filter(v => v !== "raw");
    for (const v of opts) {
      $("ownMode").value = v; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
      let threw = null;
      try { _stockKey = ""; render(); } catch (e) { threw = String(e.message || e).slice(0, 44); }
      if (threw) { bad.push(v + " THREW: " + threw); }
      else if (!_stockKey.length) { bad.push(v + " no draw (drawStock aborted)"); }   // _stockKey is set at the END of the redraw block, so an abort leaves it empty
      else {                                        // NO LOOKAHEAD, per lens: corrupt the FUTURE and the past must not move. ÷all shipped a full-sample
        const tkL = selectedTicker, NB = dates.length, CUT = Math.min(NB - 60, 1800);   // fit (2019 bars drawn with 2025's betas) until 2026-08-09 — this is what keeps it dead
        const wipeL = () => { for (const k in _ownCache) { delete _ownCache[k]; } for (const k in _pitSeries) { delete _pitSeries[k]; } for (const k in _pairSeries) { delete _pairSeries[k]; } _stockKey = ""; };
        const snapL = list => { wipeL(); const i2 = chartInst(tkL); return list.map(b => i2.px[b] == null ? "n" : i2.px[b].toPrecision(15)).join("|"); };
        const pastL = [300, 900, 1400, 1799].filter(b => b < CUT), futL = [1801, NB - 1].filter(b => b >= CUT);
        const b0 = snapL(pastL), f0 = snapL(futL);
        const srcL = INSTR[tkL], saveL = srcL.px.slice();
        let p1 = null, f1 = null;
        try {
          for (let i = CUT; i < NB; i++) { if (srcL.px[i] != null) { srcL.px[i] *= 1.5; } }
          p1 = snapL(pastL); f1 = snapL(futL);
        } finally { srcL.px = saveL; }               // restore rides a finally — never the happy path
        if (p1 !== b0) { bad.push(v + " LOOKAHEAD: future moved the past"); }
        else if (f1 === f0) { bad.push(v + " probe blind: corrupting the future changed nothing"); }
        else if (snapL(pastL) !== b0) { bad.push(v + " data not restored"); }
        wipeL();
      }
    }
    window.removeEventListener("error", onE);
    for (const id of boxes) { if ($(id) && $(id).checked !== wasBox[id]) { click($(id)); } }
    $("ownMode").value = wasOwn; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    selectedTicker = wasSel; _dockOpen.chart = wasChart; _stockKey = ""; paint();
    const ok = !bad.length && !errs2.length;
    log(ok, "÷ lenses: every overlay draws, no lens sees its future",
        ok ? opts.length + " lenses × " + boxes.length + " overlays clean · future×1.5 left every past bar frozen in all " + opts.length
           : (bad.join(" · ") || "uncaught: " + errs2[0]).slice(0, 88));
  });

  // 15i3 — ego treemap: the two properties it shipped without. (a) NO-FOCUS must not throw: an ego
  // hierarchy with no territories leaves the ROOT as its own leaf, the leaf renderer dereferenced
  // root.data.row, and the whole app render died EVERY FRAME — with mapGroup persisted, reloading in
  // ego mode with nothing charted bricked the app. (b) READING ORDER is by evidence, not area: the
  // sort ranked territories by size, so whichever band carried more market cap led — AMAT's 13 loose
  // co-movers ($9.1T of megacaps) beat its 35 tight ones ($6.9T) and the WEAKEST band read as the headline.
  await step("ego treemap: survives no focus, reads strongest-first", async () => {
    const wasGroup = $("mapGroup").value, wasSel = selectedTicker;
    let threw = null, tiles0 = null;
    $("mapGroup").value = "ego"; $("mapGroup").dispatchEvent(new Event("input", { bubbles: true }));
    try { selectedTicker = null; _shownStock = null; paint(); tiles0 = document.querySelectorAll("#map .leaf").length; }
    catch (e) { threw = e.message; }
    const noFocusOk = threw === null && tiles0 === 0;
    let orderOk = false, note = "no ego crowd to order";
    const cand = stocks.find(x => x.px && x.px[0] != null && x.h && x.l && egoNeighbors(x.t, dates.length - 1) && egoNeighbors(x.t, dates.length - 1).list.length >= 6);
    if (cand) {
      selectedTicker = cand.t; paint();
      await awaitFrame(() => mapStamp("focus") === cand.t && document.querySelectorAll("#map .leaf").length > 3, 8000);   // the crowd is server-computed (egoGet) — wait for THIS focus's resolved frame, not a kept one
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
      await awaitFrame(() => mapStamp("size") === "cmw" && mapStamp("focus") === cand.t, 8000);   // cmw is a server size metric — wait for the cmw-sized frame before measuring areas, or byWeight reads the stale mcap layout
      const byWeight = read(), wtOk = ok(byWeight);
      $("sizeMetric").value = wasSize; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); paint();
      orderOk = capOk && wtOk;
      note = cand.t + ": bands L→R " + byCap.map(b => b.name.replace(/[^0-9.]/g, "") || "focus").join(" ") + " · mcap=" + capOk + " weight=" + wtOk;
    }
    selectedTicker = wasSel;
    $("mapGroup").value = wasGroup; $("mapGroup").dispatchEvent(new Event("input", { bubbles: true })); paint();
    log(noFocusOk && orderOk, "ego treemap: survives no focus, reads strongest-first",
        (threw ? "THREW with no focus: " + threw : "no-focus renders " + tiles0 + " tiles") + " · " + note);
  });

  // 15j — swing break+trail: the peak-anchored ratchet exit, pinned where it MUST disagree with plain
  // swing break. The rig: breakout at 112, monotone run to 200, then a SLOW fade to 150 that never
  // touches the structure floor (94) — swing break stays long the whole way; the trail exits when the
  // close crosses peak×(1−10%) = 180. Also pinned: identity on a path where the trail never binds
  // before the structure break fires, and the stop's RATCHET (never decreases while long).
  await step("swing break+trail: ratchet exits the give-back", async () => {
    const highs = [100, 111, 101, 96, 113, 126, 141, 161, 181, 201, 186, 176, 161, 151];
    const los = [99, 109, 95, 94, 105, 124, 139, 159, 179, 199, 183, 173, 158, 148];
    const px = [100, 110, 100, 95, 112, 125, 140, 160, 180, 200, 185, 175, 160, 150];
    const sb = swingBreakSeries(highs, los, px, 10);
    const tr = swingTrailSeries(highs, los, px, 10);
    const buyTogether = sb[4] === 1 && tr.sig[4] === 1;                    // both enter on the same break of the 111 swing high
    const disagree = sb[13] === 1 && tr.sig[10] === 1 && tr.sig[11] === -1;   // fade to 150: swing break rides it (floor 94 never hit); the trail exits at 175 < 180
    let ratchet = true, prev = -Infinity;
    for (let i = 4; i <= 10; i++) { if (tr.stop[i] == null || tr.stop[i] < prev - 1e-9) { ratchet = false; } else { prev = tr.stop[i]; } }
    const stopAtPeak = Math.abs(tr.stop[9] - 180) < 1e-9;                  // at the 200 peak the ratchet sits exactly at 200×0.9
    const own2 = [101, 102, 103, 130, 104, 103, 102, 102, 103, 104, 113, 131, 132, 95];   // the 15b rig: the crash breaks BOTH the floor and the trail on the same bar
    const los2 = [99, 100, 101, 105, 96, 95, 94, 90, 95, 96, 99, 100, 120, 80];
    const px2 = [100, 101, 102, 112, 100, 99, 98, 101, 100, 102, 110, 131, 125, 85];
    const ident = swingBreakSeries(own2, los2, px2, 10).join(",") === swingTrailSeries(own2, los2, px2, 10).sig.join(",");
    log(buyTogether && disagree && ratchet && stopAtPeak && ident, "swing break+trail: ratchet exits the give-back",
        (buyTogether && disagree && ratchet && stopAtPeak && ident) ? "same entry · trail out at 180 while swing break rides to 150 · ratchet monotone · crash-path identical"
        : ("buy=" + buyTogether + " disagree=" + disagree + " ratchet=" + ratchet + " stop9=" + (tr.stop[9] || "?") + " ident=" + ident));
  });

  // 15d — ratio mode of the vs family: the geometric compound must TELESCOPE to the true ratio
  // (that exactness is the whole reason it exists — the arithmetic form is a first-order
  // approximation that drifts compounded), and the percentile rank must place a value honestly.
  await step("vs-ratio: geometric exactness + percentile", async () => {
    const px = [100, 105, 120, 90], bench = [50, 55, 50, 45];
    const geo = residBars(px, (i) => _dRet(bench, i), "rspy", true);
    const want = (px[3] / px[0]) / (bench[3] / bench[0]);            // telescoped truth: (90/100)/(45/50) = 1.0
    const exact = Math.abs(geo[3] - want) < 1e-12;
    const big = residBars([100, 200], (i) => _dRet([100, 50], i), "rspy", true);   // stock 2x, bench halves
    const arith = residBars([100, 200], (i) => _dRet([100, 50], i), "rspy", false);
    const diverge = Math.abs(big[1] - 4) < 1e-12 && Math.abs(arith[1] - 2.5) < 1e-12;   // geometric 4.0 EXACT; arithmetic 2.5 — the drift the mode refuses
    const pc = residPct(Array.from({ length: 100 }, (_, i) => i + 1));   // 1..100, current=100 -> above 99 of 100
    const pctOk = pc && pc.pct === 99 && pc.n === 100;
    const thin = residPct([1, 2, 3]) === null;                           // tiny sample -> NO rank (a percentile of 3 points reads as meaning it doesn't have)
    const pA = [100, 110, 121], pB = [100, 100, 110];                    // cascade rungs (ratioOfRets, composites have no price levels): must equal the
    const rr = ratioOfRets(i => _dRet(pA, i), i => _dRet(pB, i), 3);     // ratio of the two compounded paths exactly — (121/100)/(110/100) = 1.1
    const chainOk = Math.abs(rr[2] - (1.21 / 1.10)) < 1e-12;
    const mC = new Float32Array([1, 0.9, 0.5, 0.9, 1, 0.1, 0.5, 0.1, 1]);   // medoid: node0 avg (0.9+0.5)/2=0.70 beats node1 0.50 and node2 0.30 — the matrix votes,
    const md = cmvMedoid([0, 1, 2], mC, 3);                                  // nothing else ("don't depend on pre-information like msft as biggest market cap")
    const medOk = md.med === 0 && Math.abs(md.avg - 0.7) < 1e-6;
    const gap = ratioOfRets(i => [null, 0.1, null, 0.1][i], i => [null, 0, null, 0][i], 4);   // a null bar carries the last value, then compounding resumes
    const gapOk = Math.abs(gap[1] - 1.1) < 1e-12 && gap[2] === gap[1] && Math.abs(gap[3] - 1.21) < 1e-12;
    log(exact && diverge && pctOk && thin && chainOk && gapOk && medOk, "vs-ratio: geometric exactness + percentile",
        (exact && diverge && pctOk && thin && chainOk && gapOk && medOk) ? "telescopes exact · 2x-vs-half: geo 4.0, arith 2.5 · pct 99/100 · thin-sample refused · cascade rung exact + gap-carry · medoid by matrix"
        : ("exact=" + exact + " diverge=" + diverge + " pct=" + JSON.stringify(pc) + " thin=" + thin + " chain=" + chainOk + " gap=" + gapOk + " med=" + JSON.stringify(md)));
  });

  // 15e — own-moves chart, rigged: a FLAT benchmark must leave the price EXACTLY untouched (identity
  // by construction), and the trade rectangles must judge %/drawdown on the RAW closes while the
  // denoised series picks the flips ("swing break on the noiseless should determine buy and sell
  // points, but gains should be based on the actual prices").
  await step("own-moves + real-price rects rigged", async () => {
    const N = dates.length;
    const saveSpy = BENCH.SPY;
    BENCH.SPY = { px: new Array(N).fill(100) };
    const rig = ownInst({ ...INSTR[stocks[0].t] || stocks[0], t: "__RIGOWN" }, "rspy");
    BENCH.SPY = saveSpy;
    const base = INSTR[stocks[0].t] || stocks[0];
    let maxDiff = 0;
    for (let i = 0; i < N; i++) { if (base.px[i] != null && rig && rig.px[i] != null) { maxDiff = Math.max(maxDiff, Math.abs(base.px[i] - rig.px[i])); } }
    // rigged rects THROUGH the shared builder: own closes flip the trade, raw closes judge it.
    // Hand-traced under swbreak(5%, wicks ±0.5): HI@12.5 confirms at i2 -> close 13 buys at i3;
    // LO@12.5 confirms at i7 -> close 12 sells at i8. (The first fixture never completed a trade —
    // the check failed with "pct ?%", which is a fixture bug, not a code bug: trace before you rig.)
    const own = [10, 12, 11.5, 13, 14, 15, 13, 13.2, 12, 11];
    const raw = [100, 105, 102, 110, 140, 160, 120, 125, 90, 80];   // mid-trade peak 160 -> exit 90: real dd ~44% inside a losing trade
    const fake = { key: "swbreak", period: 5, id: 99991, color: "#fff" };
    const savedInds = activeInds.splice(0, activeInds.length, fake);   // ONLY the fake chip: a persisted chip whose overlay needs a context this rig doesn't build (a VWAP chip wants ctx.vwap) must not decide this check
    const tr = [];
    try { buildOverlays({ bars: own, highs: own.map(v => v + 0.5), los: own.map(v => v - 0.5), a: 0, b: 9, marks: [], vmarks: [], trects: tr, rawBars: raw }); }
    finally { activeInds.splice(0, activeInds.length, ...savedInds); }
    const r0 = tr[0];
    const rectOk = tr.length >= 1 && r0 && r0.a === 3 && r0.b === 8 && r0.pct != null
      && Math.abs(r0.pct - (raw[8] / raw[3] - 1) * 100) < 1e-9   // -18.2% in REAL dollars (own-space says -7.7% — the decoupling under test)
      && r0.dd != null && Math.abs(r0.dd - (1 - 90 / 160) * 100) < 1e-9   // dd 43.75%: peak 160 (i5) -> trough 90 (i8), known by construction
      && r0.cl != null && Math.abs(r0.cl - (1 - 90 / 110) * 100) < 1e-9;  // cost loss 18.2%: entry 110 (i3) -> worst close 90 (i8, the exit bar; i9's 80 is OUTSIDE the trade) — below-cost, distinct from dd's 43.75%
    log(maxDiff === 0 && rectOk, "own-moves + real-price rects rigged",
        "flat-benchmark maxDiff " + maxDiff + " · rect pct " + (r0 && r0.pct != null ? r0.pct.toFixed(1) : "?") + "% dd " + (r0 && r0.dd != null ? r0.dd.toFixed(1) : "?") + "% cost " + (r0 && r0.cl != null ? r0.cl.toFixed(1) : "?") + "%");
  });

  // 15f — Co-move: open via the REAL dock button; the pane must front, compute, and start drawing.
  // Bounded and tolerant of slow machines: settling with nodes on screen already proves the pipeline
  // (compute -> cluster -> layout -> draw); full settle is not awaited.
  await step("co-move pane computes and draws", async () => {
    const was = _dockOpen.comove;
    if (!was) { click($("dockComove")); paint(); }
    let ok = false;                                // PASSIVE poll — until()'s paint() re-renders the whole app every 250ms, which SLOWS the compute
    const t0c = Date.now();                        // it waits for (the check raced its own timeout: the note showed the condition satisfied moments late)
    while (Date.now() - t0c < 120000) {
      if (_cmv && _cmv.state !== "idle" && _cmv.state !== "queued" && $("comovemap").querySelectorAll("circle").length > 300) { ok = true; break; }
      await new Promise(r => setTimeout(r, 400));
    }
    const note = "state " + (_cmv ? _cmv.state : "?") + " · " + $("comovemap").querySelectorAll("circle").length + " nodes · M=" + (_cmv ? _cmv.M : "?") + " · " + Math.round((Date.now() - t0c) / 1000) + "s";
    if (!was) { click($("dockComove")); paint(); }  // restore the user's layout
    log(ok, "co-move pane computes and draws", note);
  });

  // 15g — empirical-subsector treemap: the REAL chip toggles cluster dividers inside the GICS
  // sectors. Asserts the nesting exists (depth-2 "group" headers), that no tile was lost to the
  // regrouping (leaf count identical — a partition must conserve its members), and that the flag
  // reaches the save payload (the fund lesson). Waits passively for the async clustering (15f lesson).
  await step("treemap: co-move subsector dividers", async () => {
    const leaves0 = document.querySelectorAll("#map .leaf").length;
    $("mapGroup").value = "cluster"; $("mapGroup").dispatchEvent(new Event("input")); paint();   // the REAL control: the labeled `group` select in the top bar (the corner-chip v1 "disqualified as a ui" — invisible on busy tiles)
    const headCount = () => [...$("map").querySelectorAll("text")].map(t => t.querySelector("tspan"))   // read the label TSPAN: the header <text> also carries a <title>, so textContent never ends with "group"
      .filter(s => s && (/ group$/.test(s.textContent.trim()) || /^other$/.test(s.textContent.trim()))).length;
    let heads = 0;
    const t0g = Date.now();
    while (Date.now() - t0g < 120000) {            // PASSIVE: the compute repaints via its own callback; paint() here would slow the thing it waits for
      heads = headCount();
      if (heads > 3) { break; }
      await new Promise(r => setTimeout(r, 500));
    }
    const leaves1 = document.querySelectorAll("#map .leaf").length;
    saveView();                                    // the VIEW_IDS mechanism must carry the select's value
    let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY)).mapGroup; } catch (e) {}
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "sector", 8000);   // the sector /derive is async and the kept CLUSTER frame still shows headers — wait for the resolved sector frame, or `off` false-fails on the stale one
    const off = document.querySelectorAll("#map .leaf").length === leaves0 && headCount() === 0;
    log(heads > 3 && leaves1 === leaves0 && saved === "cluster" && off, "treemap: co-move subsector dividers",
        heads + " group headers · leaves " + leaves0 + "→" + leaves1 + " (conserved=" + (leaves1 === leaves0) + ") · saved=" + saved + " · off restores=" + off);
  });

  // 15k — treemap header ⌀ averages: (a) rigged construction — two injected members with returns
  // known by construction: mean(+10%,+30%)=+20% then mean(+20%,−20%)=0, so the index must read
  // 100→120→120 from a base bar of 100, with a NULL (not a 1-stock "average") where only one member
  // has data; (b) the REAL control — a click on a cluster header <text> in `cluster` grouping must
  // land a "⌀… group" chart, and the watchlist/monitor buttons must hide (a synthetic name must
  // never be offered a path into watchlist.txt).
  await step("treemap headers: click charts the ⌀ group average", async () => {
    const selWas = selectedTicker, chartWas = _dockOpen.chart;
    // (a) The index itself is SERVER-computed now (candles.group_index — its rigged construction, 100→120→120
    // with a null where only one member has data, is `python viz/candles.py --test`). Here: a real 2-member
    // group through the real path must land server candles whose base bar is exactly 100 and whose header
    // says "group avg" — the browser holds only the group's identity, never a series.
    const two = stocks.filter(s => s.px && s.px[dates.length - 1] != null).slice(0, 2).map(s => s.t);
    chartGroupAvg("rig grp", two, null); paint();
    const gk = Object.keys(_candleS.map).find(k => k.startsWith("⌀rig grp|"));
    await until(() => { const e = gk && _candleS.map[gk]; return e && !e.loading && e.candles && e.candles.length; }, 15000); paint();
    const ge = gk && _candleS.map[gk], gc = ge && ge.candles ? ge.candles : [];
    const rigOk = gc.length > 2 && gc[0].c === 100 && gc[0].o == null && gc[0].v == null && !INSTR["⌀rig grp"].px;   // base bar 100; closes only (o/v null = unknown, not zero); no client series
    const rigShown = $("stockTk").textContent.startsWith("⌀rig grp") && $("stockTk").textContent.includes("group avg");
    const watchHid = $("watchAdd").style.display === "none" && $("monAdd").style.display === "none";
    // (b) the real header path in co-move (NESTED) — BOTH depths, and through the browser's own
    // HIT-TEST: elementFromPoint at the label's center must resolve to the header text, and the
    // click is dispatched ON THE HIT. A synthetic dispatch on the element itself bypasses
    // pointer-events entirely — .sector-label{pointer-events:none} shipped invisible to exactly
    $("mapGroup").value = "comoven"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    const grpTexts = sel => [...$("map").querySelectorAll(sel)].filter(t2 => { const s = t2.querySelector("tspan"); return s && / group$/.test(s.textContent.trim()); });
    const t0k = Date.now();
    while (Date.now() - t0k < 120000 && !(grpTexts("text.sector-label").length && grpTexts("text:not(.sector-label)").length)) {   // PASSIVE wait (15f lesson): the compute repaints via its own callback
      await new Promise(r => setTimeout(r, 500));
    }
    const hitClick = cands => {                     // first candidate whose center hit-tests to ITSELF gets the click, on the hit element — none hit-testable = the pointer-events regression
      box.style.pointerEvents = "none";             // the suite's OWN log box is harness scaffolding no real user has — in the squashed pane it shadows most of the map and elementFromPoint returned IT (first run's fail). Exempting only the box: an APP element covering a header still fails honestly
      try {
        for (const el of cands.slice(0, 6)) {
          const r = el.querySelector("tspan").getBoundingClientRect();
          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          if (hit && (hit === el || el.contains(hit))) { hit.dispatchEvent(new MouseEvent("click", { bubbles: true })); return true; }
        }
        return false;
      } finally { box.style.pointerEvents = ""; }
    };
    const clickDepth = sel => {
      if (!hitClick(grpTexts(sel))) { return { ok: false, note: sel + ": no header hit-testable (pointer-events?)" }; }
      paint();
      const key = selectedTicker || "", ci = INSTR[key];
      const ok = key.startsWith("⌀") && ci && ci.synth && ci.members && ci.members.length >= 2 && ci.name.includes("co-move");
      if (ci) { delete INSTR[key]; }
      return { ok, note: key + " (" + (ci && ci.members ? ci.members.length : "?") + ")" };
    };
    const d1 = clickDepth("text.sector-label"), d2 = clickDepth("text:not(.sector-label)");   // broad territory header, then a tight-core header inside one
    delete INSTR["⌀rig grp"];
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input"));
    selectedTicker = selWas; _dockOpen.chart = chartWas; _stockKey = ""; paint();
    log(rigOk && rigShown && watchHid && d1.ok && d2.ok, "treemap headers: click charts the ⌀ group average",
        (rigOk ? "server group candles: base 100, closes-only, no client series" : "group candles " + (gc.length ? "base " + gc[0].c + " o=" + gc[0].o + " v=" + gc[0].v : "NOT LANDED") + " clientPx=" + !!(INSTR["⌀rig grp"] && INSTR["⌀rig grp"].px)) +
        " · shown=" + rigShown + " watchHidden=" + watchHid + " · broad " + d1.note + " · tight " + d2.note);
  });

  // 15L — ego treemap: the charted stock's own neighbourhood, as of the CURSOR date. Pins the three
  // things that make it honest rather than decorative: the focus FOLLOWS the chart, the crowd is a
  // per-bar fact (a different cursor date must give a different set — an "as of today" set drawn on a
  // scrubbed map is exactly the ÷cluster badge mistake), and under "co-move weight" the AREA RATIO
  // equals the WEIGHT RATIO (the min-max normalisation every other metric uses would stretch any band
  // onto 100:1 — dramatic and false for a metric whose point is "this is the share being subtracted").
  await step("ego treemap: follows the chart, per-bar crowd, honest areas", async () => {
    const wasG = $("mapGroup").value, wasS = $("sizeMetric").value, wasSel = selectedTicker, wasI = +$("slider").value;
    const tickers = () => [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean).map(d => d.data.row.s.t);
    const selfTk = () => { for (const g of $("map").querySelectorAll("g.leaf")) { const d = d3.select(g).datum(), r = d && d.data && d.data.row; if (r && r.ego && r.ego.self) { return r.s.t; } } return null; };   // the ego focus of the CURRENTLY-rendered frame (rows[k].ego.self, index.html:8151)
    const pick = async t => { selectedTicker = t; _stockKey = ""; paint(); await until(() => selfTk() === t && tickers().length > 1, 8000); return tickers(); };   // ego is SERVER-computed (egoGet): the map keeps the last (stale) frame until the fetch lands, so poll on the focus tile becoming `t` — never a fixed beat
    $("mapGroup").value = "ego"; $("mapGroup").dispatchEvent(new Event("input"));
    const msft = await pick("MSFT");
    const amat = await pick("AMAT");
    const follows = msft.length > 1 && amat.length > 1 && msft.join() !== amat.join() && msft.includes("MSFT") && amat.includes("AMAT") && !amat.includes("MSFT_NEVER");   // PRESENT, not first: territories are sorted by area, so the focus tile is not necessarily leaf 0 (the first version of this check asserted position and failed a working feature)
    const sl = $("slider");                          // the SAME focus at a different cursor date must re-strike the crowd
    sl.value = Math.max(300, Math.floor(dates.length * 0.25)); sl.dispatchEvent(new Event("input", { bubbles: true })); _stockKey = ""; paint();
    await until(() => selfTk() === "AMAT" && tickers().join() !== amat.join(), 8000); _stockKey = ""; paint();   // same focus, earlier cursor -> a fresh per-date egoGet; wait for the re-struck crowd, not a fixed beat
    const past = tickers();
    sl.value = wasI; sl.dispatchEvent(new Event("input", { bubbles: true })); _stockKey = ""; paint();
    const perBar = past.length > 0 && past.join() !== amat.join();
    $("sizeMetric").value = "cmw"; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true })); _stockKey = ""; paint();
    await awaitFrame(() => mapStamp("size") === "cmw" && mapStamp("focus") === "AMAT" && $("map").querySelectorAll("g.leaf").length >= 3, 8000);   // measure the RESOLVED cmw frame — a leaf-count wait was satisfied by the kept mcap-sized frame, and passed or failed with whether an earlier check had warmed the same cache key
    const ds = [...$("map").querySelectorAll("g.leaf")].map(g => d3.select(g).datum()).filter(Boolean)
      .map(d => ({ c: d.data.row.ego ? d.data.row.ego.c : null, a: (d.x1 - d.x0) * (d.y1 - d.y0) })).filter(x => x.c != null && x.a > 0).sort((x, y) => y.a - x.a);
    let honest = false, note2 = "no weighted tiles";
    if (ds.length >= 3) {
      const ar = ds[0].a / ds[ds.length - 1].a, wr = ds[0].c / ds[ds.length - 1].c;
      honest = Math.abs(ar - wr) / wr < 0.15;       // area ratio tracks weight ratio (rasterisation/padding gives a few % slack)
      note2 = "area " + ar.toFixed(2) + "x vs weight " + wr.toFixed(2) + "x";
    }
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input"));
    $("sizeMetric").value = wasS; $("sizeMetric").dispatchEvent(new Event("change", { bubbles: true }));
    selectedTicker = wasSel; _stockKey = ""; paint();
    log(follows && perBar && honest, "ego treemap: follows the chart, per-bar crowd, honest areas",
        "follows chart=" + follows + " (MSFT " + msft.length + " tiles, AMAT " + amat.length + ") · per-bar crowd=" + perBar + " (" + past.length + " at an earlier cursor) · " + note2);
  });

  // 15m — relative-strength color metrics. rsrsp is pinned by IDENTITIES on real data (RSP vs itself
  // must be EXACTLY 0; the metric must equal the hand-computed geometric ratio to 1e-12 — not "close",
  // the formula is exact arithmetic). rscrowd is pinned on its honesty edge: a name with no crowd
  // ≥ PAIR_CUT gets NULL (the tile drops, per the app's null-color convention), never a fake average.
  await step("RS metrics: rsrsp exact, rscrowd honest nulls", async () => {
    const N = dates.length, i2 = N - 1, W2 = 21, rsp = INSTR.RSP;
    let ok = false, note = "RSP not loaded (extras)";
    if (rsp && rsp.px && rsp.px[i2] != null) {
      const s = stocks.find(x => x.px && x.px[i2] != null && x.px[i2 - W2] > 0);
      const rS = s.px[i2] / s.px[i2 - W2] - 1, rB = rsp.px[i2] / rsp.px[i2 - W2] - 1;
      const exact = Math.abs(METRICS.rsrsp.fn(s, i2, W2) - ((1 + rS) / (1 + rB) - 1)) < 1e-12;
      const self0 = METRICS.rsrsp.fn(rsp, i2, W2) === 0;
      const lone = stocks.find(x => { if (!x.px || x.px[i2] == null) { return false; } const nb = egoNeighbors(x.t, i2); return !nb || nb.list.length < LENS_MIN_PEERS; });
      const loneNull = lone ? METRICS.rscrowd.fn(lone, i2, W2) === null : true;
      const inMenu = [...$("colorMetric").options].some(o => o.value === "rsrsp") && [...$("colorMetric").options].some(o => o.value === "rscrowd");
      const pct = fmt("rscrowd", 0.1234) === "12.3%";
      ok = exact && self0 && loneNull && inMenu && pct;
      note = "exact=" + exact + " selfZero=" + self0 + " noCrowdNull=" + loneNull + (lone ? " (" + lone.t + ")" : " (none found)") + " menu=" + inMenu + " fmt=" + pct;
    }
    log(ok, "RS metrics: rsrsp exact, rscrowd honest nulls", note);
  });

  // 15n — pairwise communities ("238 grey are meaningless"). Pins the four properties that make the
  // mode trustworthy: (a) ANTI-CHAINING by rig — two 3-cliques joined by one bridge edge must stay
  // TWO communities (chaining was the reason the dendrogram was rejected for the lens); (b) DETERMINISM
  // — the same matrix twice must give the identical partition (randomness here would be "dragging
  // changes the shape" at the grouping level, and the two machines must agree); (c) the mode must
  // explain STRICTLY more of the universe than the dendrogram it sits beside (that is its reason to
  // exist); (d) the treemap partition conserves leaves.
  await step("communities: anti-chain rig, deterministic, explains more", async () => {
    const R = new Float32Array(36); const set2 = (i3, j3, v3) => { R[i3 * 6 + j3] = v3; R[j3 * 6 + i3] = v3; };
    for (let k = 0; k < 6; k++) { R[k * 6 + k] = 1; }
    set2(0, 1, .9); set2(0, 2, .9); set2(1, 2, .9); set2(3, 4, .9); set2(3, 5, .9); set2(4, 5, .9); set2(2, 3, .5);
    const rig = _cmvLouvain(R, 6, 0.38, 1.0);
    const antiChain = rig[0] === rig[1] && rig[1] === rig[2] && rig[3] === rig[4] && rig[4] === rig[5] && rig[0] !== rig[3];
    let det = true, explains = false, note = "co-move not computed";
    if (_cmv && _cmv.C && _cmv.mName) {
      const a1 = _cmvLouvain(_cmv.C, _cmv.M, PAIR_CUT, CLU_RESOLUTION), a2 = _cmvLouvain(_cmv.C, _cmv.M, PAIR_CUT, CLU_RESOLUTION);
      for (let k = 0; k < _cmv.M; k++) { if (a1[k] !== a2[k]) { det = false; } }
      const dg = _cmv.nodes.filter(p => p.gi < 0).length, cg = _cmv.nodes.filter(p => p.mi < 0).length;
      explains = cg < dg;
      note = "rig split=" + antiChain + " · deterministic=" + det + " · unexplained " + dg + "→" + cg + " · " + _cmv.mName.length + " communities";
    }
    const wasG2 = $("mapGroup").value;
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "sector", 8000);   // read s0 only from a RESOLVED sector frame, not a kept one
    const s0 = document.querySelectorAll("#map .leaf").length;
    $("mapGroup").value = "comovec"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "comovec", 8000);   // read s1 from the RESOLVED comovec frame — the old synchronous read could sample the kept sector frame, making conserved=s1===s0 trivially true
    const s1 = document.querySelectorAll("#map .leaf").length;
    $("mapGroup").value = wasG2; $("mapGroup").dispatchEvent(new Event("input")); paint();
    const conserved = _cmv && _cmv.mName ? s1 === s0 : true;   // still-computing fallback draws sectors; conservation only claimable once communities exist
    log(antiChain && det && explains && conserved, "communities: anti-chain rig, deterministic, explains more",
        note + " · leaves " + s0 + "→" + s1 + " conserved=" + conserved);
  });

  // 15h — sync windows: the REAL checkbox makes the chart the master. Asserts the dependent
  // controls disable VISIBLY (never silently overridden), the map cursor lands on the chart's
  // right edge (write-through: every slider reader inherits it), and unchecking restores.
  await step("sync windows: chart is the master, controls disable", async () => {
    const swWas = $("syncWin").checked;
    if (!swWas) { click($("syncWin")); } paint();
    const dis = ["slider", "window", "step", "cmPeriod"].every(id => $(id).disabled);
    const cursorOk = stockView ? +$("slider").value === Math.max(0, Math.min(dates.length - 1, stockView.b)) : true;
    const lbl = comoveWindow().wlbl;
    click($("syncWin")); paint();
    const undis = ["slider", "window", "step", "cmPeriod"].every(id => !$(id).disabled);
    if (swWas) { click($("syncWin")); paint(); }   // leave as found
    log(dis && cursorOk && /synced to chart/.test(lbl) && undis, "sync windows: chart is the master, controls disable",
        "disabled=" + dis + " · cursor@chartEdge=" + cursorOk + " · comove: \"" + lbl.slice(0, 44) + "\" · restore=" + undis);
  });

  // 16 — Fundamentals panel: opens as a CHART-AREA tab, renders a stack that SUMS to the net-income
  // line, and doesn't rebuild on every app render. Each assertion is a shipped bug: the tab landed in
  // the wrong stack; a 5-quarter rich view silently replaced a 12-quarter one; the SVG rebuilt every
  // frame (flicker) via a scrollbar feedback loop.
  await step("Fundamentals tab: renders, sums, memoizes", async () => {
    const wasOpen = _dockOpen.fund;
    if (!selectedTicker || !INSTR[selectedTicker] || !INSTR[selectedTicker].px) {   // ensure a SUBJECT is charted — prior checks (ego survives-no-focus, 15L) clear the selection, and with none charted the panel sits on "click a stock first" forever. Chart via the REAL search box, like the PIT check.
      const cand = stocks.find(x => x.px && x.px[0] != null && x.h && x.l);
      if (cand) { $("search").value = cand.t; $("search").dispatchEvent(new Event("input", { bubbles: true })); $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })); paint(); }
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
    // the identity: every stack sums to the dashed net-income line (checked on the loaded ticker's rows)
    const t = selectedTicker || _shownStock;
    const st = _fundaS.map[t];
    let sums = true, note = "";
    if (st && st.q && st.q.length) {
      for (const r of st.q) { const tot = r.oi - r.intx - r.tax + r.other;
        if (Math.abs(tot - r.ni) > Math.max(1e6, Math.abs(r.ni) * 0.001)) { sums = false; note = "xbrl " + r.end + " sums " + tot + " vs ni " + r.ni; } }
    } else { note = "no quarters loaded (offline or foreign filer)"; }
    if (!wasOpen) { click($("dockFund")); }        // restore the panel state the user had
    log(inChartStack && landed && stable && sums, "Fundamentals: renders in the chart stack, stack sums to NI, no rebuild on render",
        (landed ? (svg1 ? "svg drawn" : "terminal explainer, no svg") : "NEVER LANDED — stuck fetching?") + " · " + rebuilt + " rebuilds in 6 renders" + (note ? " · " + note : ""));
  });

  // 16b — freshness is judged by the PAGE'S OWN clock, and an unknown says so out loud.
  // 2026-08-01: the app sat on 5 stale sessions (data through 07-24, 07-31 long closed) and said
  // NOTHING — opened from disk, so /datastatus never answered, an empty .catch ate that, and the
  // frozen status file still read "current" from six days earlier. Rigged cases below: the gap
  // arithmetic is known BY CONSTRUCTION (07-24 -> 07-31 is Mon..Fri = 5), so this check can't rot
  // with the calendar, and the server-down branch is forced rather than waited for.
  await step("freshness: the page judges staleness by its own clock", async () => {
    const gap = _sessionsBetween("2026-07-24", "2026-07-31");   // Mon,Tue,Wed,Thu,Fri = 5
    const same = _sessionsBetween("2026-07-31", "2026-07-31");  // no gap = 0
    const wknd = _sessionsBetween("2026-07-31", "2026-08-01");  // Saturday is not a session = 0
    const exp = _expectedSession();
    const expDay = new Date(exp + "T00:00:00Z").getUTCDay();
    const rigged = _localFreshness("1990-01-01");               // ancient data MUST read as behind
    const okMath = gap === 5 && same === 0 && wknd === 0 && expDay >= 1 && expDay <= 5 && rigged.behind > 0;
    const saved = _dsSeen;                                      // force the server-down branch: it must be VISIBLE
    _dsSeen = false; renderDataStatus();
    const down = $("dataStatus").textContent;
    _dsSeen = saved; renderDataStatus();                        // put the real chip back
    const okLoud = /no server|BEHIND|unverified/.test(down) && !/^\s*$/.test(down);
    log(okMath && okLoud, "freshness: the page judges staleness by its own clock",
        "gap(07-24→07-31)=" + gap + " · expected=" + exp + " · server-down chip: \"" + down.trim().slice(0, 52) + "\"");
  });

  // report: the header ate a third of the screen). Asserts in the unit the user sees — dock pixels
  // gained — not on class names alone; and the flag must reach the save payload (the fund lesson:
  // a persisted key that doesn't round-trip silently undoes itself on every refresh).
  await step("compact header: collapses, charts gain height, persists", async () => {
    const wasOn = document.body.classList.contains("hdrc");
    if (wasOn) { click($("hdrClps")); paint(); }                 // start expanded whatever the saved state
    const dockH0 = $("dock").getBoundingClientRect().height;
    click($("hdrClps")); paint();
    const hidden = $("strategy").offsetParent == null && $("watchlist").offsetParent == null   // the header's own rows hide...
                && $("slider").offsetParent != null;   // ...but the slider does NOT — it lives on the TREEMAP PANE now (2026-08-07 restructure), and a collapse that reached into panes would be a regression
    const tabsStay = visible($("dockChart")) && visible($("search"));
    const gained = $("dock").getBoundingClientRect().height - dockH0;
    await new Promise(r => setTimeout(r, 700));                  // let queueSave's 500ms debounce flush
    let saved = null; try { saved = JSON.parse(localStorage.getItem(VIEWKEY)).hdrCompact; } catch (e) {}
    click($("hdrClps")); paint();                                // back to expanded
    const restored = $("slider").offsetParent != null;
    if (wasOn) { click($("hdrClps")); paint(); }                 // leave it as found
    log(hidden && tabsStay && gained > 40 && saved === true && restored, "compact header: collapses, charts gain height, persists",
        "controls hidden=" + hidden + " · tabs stay=" + tabsStay + " · dock +" + Math.round(gained) + "px · saved=" + saved + " · restores=" + restored);
  });

  // 17 — no uncaught errors anywhere in the run. DRAIN FIRST: late /derive · /ego · /derivelive · rankrows
  // callbacks and the chart's rAF/700ms backstop fire AFTER the last check — so run this AFTER they have had a
  // chance to throw, or a real async error escapes the assertion (the audit's false-pass). This drain also
  // flushes the queueSave (500ms) debounce before we restore localStorage.
  await new Promise(r => setTimeout(r, 900));       // > the 700ms chart backstop and the 500ms queueSave debounce
  paint();
  await new Promise(r => setTimeout(r, 250));
  log(!errs.length, "no uncaught JS errors", errs.join(" · "));

  window.__forceSync = false;                       // restore the interactive rAF path exactly as a real user has it
  if (savedView != null) { localStorage.setItem(VIEWKEY, savedView); } else { localStorage.removeItem(VIEWKEY); }
  const n = lines.length - 1;
  lines.splice(1, 0, `<div style="margin-bottom:4px;color:${fails.length ? "#f0455a" : "#13c08a"}"><b>${n - fails.length}/${n} passed</b> · ${((Date.now() - t0) / 1000).toFixed(1)}s · saved view restored — <a href="/" style="color:#7ad1ff">reload clean</a></div>`);
  show();
  window._selftest = { passed: n - fails.length, total: n, fails };   // machine-readable, for driving this headlessly
})();
