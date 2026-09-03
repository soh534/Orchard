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
    (window.__selftestLog = window.__selftestLog || []).push({ ok, name, note: String(note || "") });   // the FULL record, readable by a probe — the page line is capped for the eye, and a failing sub-assert cut off mid-word is undiagnosable (2026-09-02)
    lines.push(`<div style="color:${ok ? "#13c08a" : "#f0455a"}" title="${String(note || "").replace(/"/g, "&quot;")}">${ok ? "✓" : "✗"} ${name}${note ? ` <span style="color:#6b7480">— ${String(note).slice(0, 90)}</span>` : ""}</div>`);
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
  $("tileWindow").value = "21"; $("tileWindow").dispatchEvent(new Event("change"));
  if (typeof sectorsMode !== "undefined" && sectorsMode) { click($("sectorsBtn")); }
  if (typeof _dockOpen !== "undefined" && !_dockOpen.map) { click($("dockMap")); }   // a saved layout with the treemap closed would fail every map assertion
  if (typeof _dockOpen !== "undefined" && _dockOpen.comove) { click($("dockComove")); }   // co-move CLOSES for the run: its ~2500-element pane rides every paint() and turned the suite glacial (check 15f reopens it briefly, then restores); the saved layout comes back at the end
  $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input"));   // deterministic baseline: cluster-grouped treemap tiles change the tile-click checks' geometry (15g exercises the control itself)
  $("colorOffset").value = "-21"; $("colorOffset").dispatchEvent(new Event("change", { bubbles: true }));   // deterministic baseline: a persisted FUTURE offset shifts every map color to cursor+offset values, so map-color waits can never settle (the 2026-08-26 hang); −21 trailing evaluates AT the cursor ("now" is gone — color owns its window)
  if ($("sizeEven").checked) { click($("sizeEven")); }   // deterministic baseline: persisted EVEN sizing flattens tile geometry (the biggest-tile picks and area expectations assume metric-sized tiles)
  if (!$("markBands").checked) { click($("markBands")); }   // deterministic baseline: check 2b asserts the veil marks against the readout, so the veils must be ON for the run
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

  // 1b — a POSITIVE (lead-lag) color offset must render without throwing. The gap this closes
  // (2026-08-30): a TDZ read of the render cursor hid behind the positive-offset branch — every
  // view was the first boot in any environment to take the branch (black page, named by the banner).
  // A code path only reachable by a control value the suite never sets is an UNTESTED code path.
  await step("positive color offset renders (lead-lag branch)", async () => {
    const was = $("colorOffset").value;
    $("colorOffset").value = "5"; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); paint();
    const drew = await until(() => $("legAt").style.display !== "none" && /color @ \+5d|\+5d past/.test($("legAt").textContent), 10000);
    const noBanner = !document.getElementById("bootErr");
    $("colorOffset").value = was; $("colorOffset").dispatchEvent(new Event("input", { bubbles: true })); paint();
    log(drew && noBanner, "positive color offset renders (lead-lag branch)",
        "legAt: \"" + $("legAt").textContent.slice(0, 40) + "\" · no error banner: " + noBanner);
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
      const full = tiles.find(r => { const d = d3.select(r).datum(); const s = d && d.data && d.data.row && d.data.row.s; return s && s.first === 0; });   // first = the record's first day (metadata; the page holds no price arrays): 0 = listed since the calendar start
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

  // 2b — the rank-bands readout and its on-map highlight are ONE computation: five means in the
  // legend (four "·" separators), and the solid-outlined (top 20%) / dashed (bottom 20%) tile
  // counts must equal the readout's own rounded band boundaries over the drawn tiles exactly.
  await step("rank-band readout == on-map cohort marks", async () => {
    paint();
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
    const first = chartFloor(selectedTicker);   // the stock's FIRST BAR per the app's own law: the candle store's first candle (never INSTR's membership-masked series)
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
      .map(c => { const s = INSTR[c.dataset.tk]; return { c, f: (s && s.first != null) ? s.first : -1 }; })   // first = the record's first day (metadata) — the same fact chartFloor reads
      .filter(x => x.f > 0)
      .sort((a, b) => b.f - a.f)[0];                 // SHORTEST history wins (latest first-bar): the most discriminating wall fixture, and short enough that check 6d (6M -> Max highlight) gets to run on it too
    if (ipoChip) { click(ipoChip.c); paint(); }
    click($("stepStart")); paint();
    const atWall = range();
    const first = chartFloor(selectedTicker);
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
    const inst = INSTR[selectedTicker], avail = dates.length - Math.max(0, inst.first || 0);   // sessions since the record's first day (metadata)
    if (avail > 126) { log(true, "short history: 6M click lights Max", "no short-history name saved — skipped"); return; }
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.textContent === "6M")); paint();
    const lit = [...document.querySelectorAll("#stockPeriod button")].find(b => b.classList.contains("on"));
    log(!!lit && lit.textContent === "Max", "short history: 6M click lights Max", (lit ? lit.textContent : "nothing") + " lit on a " + avail + "d-old name");
  });

  // body, and every row is the same — log bins, coarse step ladders, and axis mismatches each
  // broke this in a different way
  await step("ledger rows == candle body width", async () => {
    const vpWas = $("showVP").checked, srcWas = $("vpSrc").value;
    const tapeWas = TAPE_BOXES.map(([box]) => [box, $(box).checked]);   // the measure counts green/red rects in the right gutter as LEDGER ROWS — the trend ribbon / absorb shades paint the same colours across the pane, so a persisted tape toggle would fail the geometry check for the wrong reason: park them, restore after
    for (const [box, on] of tapeWas) { if (on) { $(box).checked = false; $(box).dispatchEvent(new Event("change", { bubbles: true })); } }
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
    $("showVP").checked = vpWas; $("showVP").dispatchEvent(new Event("change", { bubbles: true }));
    for (const [box, on] of tapeWas) { if (on) { $(box).checked = true; $(box).dispatchEvent(new Event("change", { bubbles: true })); } }
    paint();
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
      } else {   // external-feed metrics (offex / setup — served too, but a cold one is a real minute backfill on the server): landed OR honestly progressing (the server's "N/M" job bar in #rankInfo), never a silent blank
        const ok = await until(() => rankStamp("metric") === opt || /\d+\s*\/\s*\d+/.test($("rankInfo").textContent), 45000);
        if (!ok) { bad.push(opt + " [no frame, no progress]"); }
      }
    }
    log(!bad.length, "list: all metrics render", bad.length ? "blank/stuck: " + bad.join(", ") : [...$("rankMetric").options].length + " metrics (all landed or progressing)");
    $("rankMetric").value = "ret"; $("rankMetric").dispatchEvent(new Event("change")); paint();   // don't leave the EXPENSIVE setup screen selected for every later step's paints
  });

  // 10b — treemap playback: with the date slider scrubbed BACK, a List-row click opens the chart AT
  // that date (window right edge = cursor) — "check what happened" without manual re-scrubbing.
  // month but the candle is 1 day" — chartAtCursor's plain form now passes res "auto"). A small
  // leftover span therefore lands INTRADAY, and a cold historical month fetches minutes for a while
  // — so the landing is asserted on the VIEW STRUCT (anchor + ticker + paired size), with the drawn
  // text awaited only in the daily family; the row2 sub-check below still proves a full intraday
  // landing draws. (The old contract — bar size always kept — died with the 1M/1D report; span
  // stomps are still the crime: a chosen Max/monthly view keeps span AND, via the ladder, its bars.)
  await step("scrubbed List click lands at the cursor date", async () => {
    const iPast = dates.length - 200;
    $("slider").value = iPast; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    await awaitFrame(() => rankStamp("asof") === dates[iPast] && $("rankBody").querySelector(".rrow"), 12000);   // wait for rows STAMPED for the scrubbed date — the kept previous-date .rrow satisfied a bare querySelector INSTANTLY (never waited for the real fetch), so a stale-date click could pass
    const row = $("rankBody").querySelector(".rrow");
    if (!row) { log(false, "scrubbed List click lands at the cursor date", "no List rows at the scrubbed date (server rankrows never landed)"); return; }
    const tkc = row.dataset.tk, inInstr = !!INSTR[tkc], univc = $("rankUniv").value, spanc = row.dataset.span || "";   // failure forensics: WHICH row, was it chartable, which universe (a market-universe row fetches async and the read below would be too early)
    const sldc = $("slider").value, syncc = $("syncWin").checked;                              // more forensics: the slider AT CLICK TIME (a synced/reset slider makes chartAtCursor see the live edge) + sync state
    row.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window })); paint();
    const viewc = JSON.stringify(view) + " tk=" + selectedTicker;                              // the view struct right after the click
    const intraLand = isIntraday();                                                           // a small kept span re-pairs into intraday bars — the drawn text then waits on a cold minute fetch, so assert the struct
    const landed = view.anchor === iPast && selectedTicker === tkc
                && (intraLand ? _intraEnd === iPast : await until(() => range().includes("→ " + dates[iPast]), 12000));
    $("slider").value = iPast - 21; $("slider").dispatchEvent(new Event("input", { bubbles: true })); paint();
    const followed = intraLand ? (_intraEnd === iPast) : (range().includes("→ " + dates[iPast]) && !range().includes("→ " + dates[iPast - 21]));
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
        (landed ? "lands at " + dates[iPast] : "daily missed: " + range() + " · row=" + tkc + " inINSTR=" + inInstr + " univ=" + univc + " rowSpan=" + spanc + " slider@click=" + sldc + " sync=" + syncc + " after=" + viewc) + (followed ? " · slider inert" : " · slider moved the chart (must not)") + (intraKept ? " · period survives" : " · intraday broke: iv=" + ivAt + " end=" + endAt + " days=" + daysAt) + (fwdOk ? " · forward scrub stays anchored" : " · FORWARD SCRUB TELEPORTED: end=" + _intraEnd));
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
    const prev = $("tileWindow").value;
    $("tileWindow").value = "today"; $("tileWindow").dispatchEvent(new Event("change")); paint();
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
    $("tileWindow").value = prev; $("tileWindow").dispatchEvent(new Event("change")); paint();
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

  // 1 month but the candle is 1 day" — a setup row's forced daily bars or a restored view's concrete res
  // stuck to every later treemap click; chartAtCursor's plain form now passes res "auto"). Manufactures the
  // stuck state at the live edge, clicks a stock the way a tile does, asserts 1D -> 2h with the span kept.
  await step("tile click: bar size re-pairs from the span", async () => {
    const keepTk = selectedTicker, keepSlider = $("slider").value; _syncView(); const keepView = { ...view };
    $("slider").value = dates.length - 1;
    setView({ anchor: "live", span: 21, res: "1D" });
    const stuck = $("stockInterval").value === "1D";
    chartAtCursor("AAPL");                                   // the map leaf's own handler call
    paint();
    const ok = stuck && $("stockInterval").value === "2h" && view.span === 21 && selectedTicker === "AAPL";
    log(ok, "tile click: bar size re-pairs from the span",
        ok ? "1M window: 1D -> 2h on a plain stock click, span kept" : `stuck=${stuck} interval=${$("stockInterval").value} span=${view.span} tk=${selectedTicker}`);
    $("slider").value = keepSlider; selectedTicker = keepTk; view = { ...keepView }; _viewSig = ""; _applyView(); _stockKey = ""; render(); paint();
  });

  // 14b2 — THE PANEL'S STATE IS SINGLE-OWNER: changing the window must never blank the panel, and must never
  // read "no strategy" while a run is in flight. The shipped bug (2026-08-19, traced live): three overlapping
  // ifs wrote the same nodes, so the honest "computing on the server…" line was CLOBBERED by a dangling `else`
  // in the SAME render pass — a scrub showed "no strategy — pick one above" with the chart wiped, for seconds.
  // Asserts the invariant in BOTH outcomes (a fresh config still computing, or an instant cache hit), so it
  // cannot flake: the previous result stays on screen, and while it is stale it SAYS it is stale.
  await step("strategy panel: a window change keeps the result, marked stale", async () => {
    const wasSk = $("strategy").value, s = $("bktStart"), wasV = s.value, wasOpen = panelOpen;
    if (!panelOpen) { click($("dockStrat")); paint(); }
    $("strategy").value = "emaTrend"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const settled = () => $("chart").childElementCount > 0 && !/computing on the server/.test($("sideHead").textContent);
    const ok0 = await until(settled, 90000);                      // the first run of this config may be a real server compute
    const chart0 = $("chart").childElementCount, trades0 = $("tradesList").childElementCount;
    s.value = Math.max(+s.min, Math.min(+s.max - 200, +wasV + 60 + (Date.now() % 37)));   // an offset unlikely to be already cached -> exercises the in-flight path
    s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const head = $("sideHead").textContent, busy = ($("sideBusy") || {}).textContent || "", dim = $("side").classList.contains("recomputing");   // null-safe: a page without the marker node must FAIL on the lie, not on a TypeError
    const lied = /no strategy/.test(head), blanked = $("chart").childElementCount === 0;
    const marked = /recomputing/.test(busy) && /→/.test(busy);   // names the window being computed
    const inflight = dim || marked;
    const ok1 = await until(() => (($("sideBusy") || {}).textContent || "") === "" && !$("side").classList.contains("recomputing") && settled(), 90000);
    s.value = wasV; s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true }));
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    if (!wasOpen && panelOpen) { click($("dockStrat")); }
    paint();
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
    const parked = sl.value, fullRange = sl.min === "0" && +sl.max === dates.length - 1;
    $("strategy").value = "emaTrend"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterPick = sl.value, rangeAfterPick = sl.min === "0" && +sl.max === dates.length - 1;
    bs.value = Math.min(+bs.max - 300, +bs.value + 300); bs.dispatchEvent(new Event("input", { bubbles: true })); bs.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterStart = sl.value;
    be.value = Math.max(+be.min + 50, +be.value - 700); be.dispatchEvent(new Event("input", { bubbles: true })); be.dispatchEvent(new Event("change", { bubbles: true })); paint();
    const afterEnd = sl.value, rangeAfterEnd = sl.min === "0" && +sl.max === dates.length - 1;
    // the reverse direction, pinned in the same breath: moving the MAP must not move the panel's window
    const bsBefore = bs.value, beBefore = be.value;
    sl.value = Math.max(0, +sl.value - 40); sl.dispatchEvent(new Event("input", { bubbles: true })); paint();
    const panelHeld = bs.value === bsBefore && be.value === beBefore;
    bs.value = wasBs; bs.dispatchEvent(new Event("change", { bubbles: true }));
    be.value = wasBe; be.dispatchEvent(new Event("change", { bubbles: true }));
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    sl.value = wasI; sl.dispatchEvent(new Event("input", { bubbles: true }));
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
    const fresh = stocks.length ? stocks[stocks.length - 1].t : "SPY";   // a name nothing else in the suite charts: its candles are certain to be fetched
    let during = "", bar = false, cleared = false, asked = false, stuck = "";
    try {
      window.fetch = function (u) {                                       // hold the candle replies: the wait exists by construction. Armed BEFORE the first paint, so the fresh name's very first candle request is the held one — the rig must not depend on which bar size the previous check left behind (armed after the pick, it only bit when the period click changed the resolution)
        const pr = realFetch.apply(this, arguments);
        return (typeof u === "string" && u.indexOf("/candles") === 0) ? pr.then(r => new Promise(res => setTimeout(() => res(r), 2500))) : pr;
      };
      selectedTicker = fresh; _dockOpen.chart = true; _stockKey = ""; paint();
      const btn = [...document.querySelectorAll("#stockPeriod button")].find(b => b.textContent.trim() === "2Y");
      if (btn) { btn.click(); }
      asked = await until(() => !!($("stockBusy") && $("stockBusy").querySelector(".pbar")), 4000);
      bar = !!($("stockBusy") && $("stockBusy").querySelector(".pbar"));
      during = $("stockBusy") ? $("stockBusy").textContent.trim() : "";
      cleared = await until(() => $("stockBusy").textContent.trim() === "", 60000);   // the held bars + whatever chips ride on them (the off-exchange chip is a real ~10s compute cold; a worker mid-reload reads the store for up to ~40s before answering) — a slow server must fail THIS line's reading, never masquerade as a bar that does not clear
      stuck = cleared ? "" : $("stockBusy").textContent.trim();                       // on failure the message NAMES the dependency it was still waiting on
    } finally {
      window.fetch = realFetch;
      selectedTicker = wasTk; _stockKey = ""; paint();
    }
    log(asked && bar && /waiting/.test(during) && cleared, "any wait shows a bar: the chart names what it is waiting on",
        (bar ? `bar up during the rigged wait: "${during.slice(0, 46)}"` : "NO bar while the chart waited")
        + (cleared ? " · cleared when it landed" : ` · NEVER cleared — still "${stuck.slice(0, 70)}"`));
  });

  // and the price pane down 26px, so every wait began and ended with a jolt). Every busy host is a RESERVED
  // one-line slot and the bar is one line, so the content below sits at the same pixel idle, busy and after.
  await step("a wait does not move the UI: the bar fills a reserved line", async () => {
    const wasTk = selectedTicker, wasSide = $("sideBusy").textContent;
    selectedTicker = stocks.length ? stocks[0].t : "SPY"; _dockOpen.chart = true; _stockKey = ""; paint();
    const top = el => el ? Math.round(el.getBoundingClientRect().top) : null;
    const hrow = $("stockHead").querySelector(".hrow"), price = $("priceChart"), head = $("sideHead");
    const idle = [top(hrow), top(price), top(head)];
    setBar($("stockBusy"), { label: "waiting: bars", since: performance.now() });
    $("sideBusy").textContent = "recomputing — the numbers below are still the previous window";
    const busy = [top(hrow), top(price), top(head)];
    setBar($("stockBusy"), null); $("sideBusy").textContent = wasSide;
    const after = [top(hrow), top(price), top(head)];
    selectedTicker = wasTk; _stockKey = ""; paint();
    const still = idle.join() === busy.join() && busy.join() === after.join();
    log(still, "a wait does not move the UI: the bar fills a reserved line",
        still ? `header row / price pane / strategy HUD at ${idle.join("/")}px idle, busy and after` : `MOVED: idle ${idle.join("/")} · busy ${busy.join("/")} · after ${after.join("/")}`);
  });

  // result is KEPT on screen (dimmed, and the reserved line names BOTH strategies) while the new one computes —
  // no blank-and-refill; and the panel's skeleton is fixed (the readout block reserves the tallest HUD, the knob
  // rows keep their space when a strategy ignores them), so the equity chart / drawdowns / trades sit at the
  // same pixel before, during and after the switch, whatever each strategy's readout looks like.
  await step("strategy switch: the panel keeps its result and its pixels", async () => {
    const wasSk = $("strategy").value, wasRight = _dockActiveRight;
    if (!panelOpen) { click($("dockStrat")); }
    _dockFocusPanel = "strategy"; _dockKey = ""; paint();
    const top = id => $(id).getBoundingClientRect().top;
    const pos = () => [top("chart"), top("sideDD"), top("sideTrades")];
    const same = (p, q) => p.every((v, k) => Math.abs(v - q[k]) <= 1);             // within a pixel: the flex split of the two lists rounds a fraction either way (the jolt this pins was 40-100px)
    const fmt = p => p.map(v => Math.round(v)).join("/");
    const settled = () => $("chart").childElementCount > 0 && !$("side").classList.contains("recomputing") && !/computing on the server/.test($("sideHead").textContent);
    $("strategy").value = "emaTrend"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const ok0 = await until(settled, 90000);
    const p0 = pos(), nodes0 = $("chart").childElementCount;
    $("strategy").value = "topcap"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const busy = $("sideBusy").textContent, kept = $("chart").childElementCount === nodes0 && !/computing on the server/.test($("sideHead").textContent);
    const inflight = $("side").classList.contains("recomputing");
    const named = /computing .*Largest market cap.*still .*EMA trend/.test(busy);            // names what is computing AND whose numbers still show
    const p1 = pos();
    const ok1 = await until(settled, 90000);
    const p2 = pos();
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    if (wasRight) { _dockFocusPanel = wasRight; _dockKey = ""; }
    paint();
    const still = same(p0, p1) && same(p1, p2);
    log(ok0 && ok1 && still && (inflight ? (kept && named) : true), "strategy switch: the panel keeps its result and its pixels",
        (still ? `chart/drawdowns/trades at ${fmt(p0)}px before, during and after` : `MOVED: ${fmt(p0)} -> ${fmt(p1)} -> ${fmt(p2)}`)
        + (inflight ? (kept ? " · previous result kept" : " · previous result WIPED") + (named ? ` · named: "${busy.slice(0, 60)}…"` : ` · NOT named: "${busy.slice(0, 60)}"`) : " · (landed from cache: no in-flight state to read)"));
  });

  // closed opened the chart, the dock rebuilt by parking and re-homing every panel, and the ledger jumped to the
  // top). A dock rebuild must give every scrolled box its position back.
  await step("a dock rebuild keeps every panel's scroll", async () => {
    const sc = $("sideTrades"), wasSk = $("strategy").value, wasList = _panelList, wasRight = _dockActiveRight; let before = 0, after = 0, rebuilt = false, rows = 0;
    if (!panelOpen) { click($("dockStrat")); }
    $("strategy").value = "emaTrend"; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));   // a REAL served ledger on screen (tall enough to scroll, and durable across renders — a filler div would be wiped by the panel's own blank states)
    _panelList = "ledger"; _listKey = ""; _dockFocusPanel = "strategy"; _dockKey = ""; paint();          // the strategy tab active in the right stack, so the ledger box is laid out
    await until(() => document.querySelectorAll("#tradesList .trow").length > 50, 30000);
    rows = document.querySelectorAll("#tradesList .trow").length;
    sc.scrollTop = 300; before = sc.scrollTop;
    const key0 = _dockKey; _dockOpen.events = !_dockOpen.events; paint();            // any open-set change -> dockSync rebuilds the tree
    rebuilt = _dockKey !== key0; after = sc.scrollTop;
    _dockOpen.events = !_dockOpen.events; _panelList = wasList; _listKey = "";
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    if (wasRight) { _dockFocusPanel = wasRight; _dockKey = ""; }                     // leave the right stack on the tab it was on (a later check reads the strategy panel's visibility)
    paint();
    log(rebuilt && before > 0 && after === before, "a dock rebuild keeps every panel's scroll",
        (rebuilt ? "dock rebuilt" : "dock did NOT rebuild (check inconclusive)") + ` · ${rows} ledger rows · scroll ${before} -> ${after}`);
  });


  // state, the strategy the PANEL's — the old handler nulled selectedTicker on every non-signal pick, so
  // the chart blanked to SPY. Window/period were already kept; now the NAME is too.
  await step("strategy pick: the charted stock stays charted", async () => {
    const wasTk = selectedTicker, wasSk = $("strategy").value;
    exitSectors(); selectedTicker = stocks.length ? stocks[0].t : "SPY"; _dockOpen.chart = true; paint();
    const pinned = selectedTicker;
    if (!panelOpen) { click($("dockStrat")); paint(); }
    $("strategy").value = "topcap"; $("strategy").dispatchEvent(new Event("change", { bubbles: true })); paint();
    const kept = selectedTicker === pinned;
    $("strategy").value = wasSk; $("strategy").dispatchEvent(new Event("change", { bubbles: true }));
    selectedTicker = wasTk; _stockKey = ""; paint();
    log(kept, "strategy pick: the charted stock stays charted",
        kept ? `${pinned} stayed pinned through a strategy change` : `PIN CLEARED: ${pinned} -> ${selectedTicker}`);
  });

  // bound (the server answers through the latest bar it has — today's 15-min-delayed minutes included), and
  // a bar past the settled calendar belongs to NO global day: day-indexed overlays stop at the settled
  // prefix instead of borrowing the last settled day's facts (dateIdx's clamp would have painted yesterday's
  // markers onto today's bars), and the range line SAYS the window is live. Rigged: the fetch is intercepted
  // and three fake bars dated past the calendar are appended, so the check is market-state-independent.
  await step("live edge: unbounded ask, day-blind tail, said out loud", async () => {
    const wasTk = selectedTicker, realFetch = window.fetch;
    const fresh = stocks.length ? stocks[Math.floor(stocks.length / 2)].t : "SPY";
    const urls = []; let bv = null, range = "";
    try {
      window.fetch = function (u) {
        if (typeof u === "string" && u.indexOf("/candles?") === 0 && u.indexOf("ticker=" + fresh) > 0 && u.indexOf("res=5m") > 0) {
          urls.push(u);
          return realFetch.apply(this, arguments).then(r => r.json()).then(d => {
            if (d && d.candles && d.candles.length) {
              const last = d.candles[d.candles.length - 1];
              for (let k = 1; k <= 3; k++) {                                   // three bars dated past the settled calendar (ET date of t decides: +k days)
                d.candles.push({ ...last, key: "2099-01-0" + k + "#42", t: last.t + k * 86400000, label: "liveRig " + k });
              }
            }
            return { json: async () => d };                                    // duck: lazyStore only calls r.json()
          });
        }
        return realFetch.apply(this, arguments);
      };
      exitSectors(); selectedTicker = fresh; _dockOpen.chart = true; _stockKey = ""; paint();
      const btn = [...$("stockPeriod").querySelectorAll("button")].find(b => b.textContent.trim() === "1D");
      click(btn); paint();                                                     // the real control: 1D period = live anchor, 5m bars
      await until(() => _intra && _intra.bv && _intra.bv.dateIndexOf(_intra.bv.n - 1) == null, 20000);
      paint();
      bv = _intra && _intra.bv; range = $("stockRange").textContent;
    } finally {
      window.fetch = realFetch;
      for (const k in _candleS.map) { if (k.indexOf(fresh + "|5m|") === 0 || k.indexOf("SPY|5m|") === 0) { delete _candleS.map[k]; } }   // purge the poisoned entries
      _intra = null; selectedTicker = wasTk; _stockKey = ""; setView({ anchor: "live", span: 251, res: "1D" });
    }
    const askedLive = urls.length > 0 && urls.every(u => u.indexOf("end=") < 0);
    const tailBlind = !!bv && bv.dateIndexOf(bv.n - 1) == null && bv.dateIndexOf(0) != null;
    const settledLast = !!bv && barIndexOf(bv, dates.length - 1, false) < bv.n - 3;   // no day query can land on the 3 rigged live bars
    const said = /today LIVE \(15-min delayed\)/.test(range);
    log(askedLive && tailBlind && settledLast && said, "live edge: unbounded ask, day-blind tail, said out loud",
        (askedLive ? "asked with no end bound" : "URL STILL BOUNDED: " + (urls[0] || "no request seen").slice(0, 90))
        + (tailBlind ? " · rigged tail carries no day index" : " · TAIL HAS A DAY INDEX (would borrow settled facts)")
        + (settledLast ? " · day queries stop at the settled prefix" : " · A DAY QUERY LANDED ON A LIVE BAR")
        + (said ? " · range says LIVE" : " · range SILENT about live: \"" + range.slice(-60) + "\""));
  });

  // rolled up from its minutes to the daily family, marked forming with NO day index. The client: a window
  // whose right edge is the live edge SHOWS it (and says LIVE with today's date); an anchored window never
  // sees it; day queries (markers, the map cursor) stop at the settled prefix. Rigged fetch tail again —
  // market-state-independent.
  await step("forming daily bar: shown at the live edge, invisible to day queries", async () => {
    const wasTk = selectedTicker, realFetch = window.fetch;
    const fresh = INSTR["ADBE"] ? "ADBE" : "SPY";   // a CURRENT member: the day-query assert compares against the calendar's last day, which a delisted name's series never reaches (the first draw picked ESRX, dead since 2018)
    const be = $("bktEnd"), wasBe = be.value;       // AND the check owns its WINDOW: "shown at the live edge" is only
    be.value = dates.length - 1;                    // meaningful when the window ENDS at the live edge, and an earlier
    be.dispatchEvent(new Event("change", { bubbles: true }));   // check may have left the panel's end short (it did — this
    paint();                                        // failed on a Sunday, when no REAL forming bar was masking the gap)
    let bv = null, range = "", rangeAnch = "";
    try {
      window.fetch = function (u) {
        if (typeof u === "string" && u.indexOf("/candles?") === 0 && u.indexOf("ticker=" + fresh) > 0 && u.indexOf("res=1D") > 0 && u.indexOf("start=") < 0) {
          return realFetch.apply(this, arguments).then(r => r.json()).then(d => {
            if (d && d.candles && d.candles.length) {
              const last = d.candles[d.candles.length - 1];
              d.candles.push({ date: "2099-01-02", o: last.c, h: last.c * 1.02, l: last.c * 0.99, c: last.c * 1.01, v: 1.5, vw: last.c, forming: true });
            }
            return { json: async () => d };
          });
        }
        return realFetch.apply(this, arguments);
      };
      exitSectors(); selectedTicker = fresh; _dockOpen.chart = true; stockView = null; _stockKey = ""; paint();
      const btn = [...$("stockPeriod").querySelectorAll("button")].find(b => b.textContent.trim() === "6M");   // the real control: 6M pairs daily bars, live anchor
      click(btn); paint();
      await until(() => _shownBv && _shownBv.t === fresh && _shownBv.n > 10 && _shownBv.dateIndexOf(_shownBv.n - 1) == null, 20000);
      paint();
      bv = _shownBv; range = $("stockRange").textContent;
      stockView = { a: dates.length - 300, b: dates.length - 40 }; _stockKey = ""; paint();   // an ANCHORED window: sb < the live edge — the forming bar must vanish
      rangeAnch = $("stockRange").textContent;
      stockView = null;
    } finally {
      window.fetch = realFetch;
      for (const k in _candleS.map) { if (k.indexOf(fresh + "|1D") === 0) { delete _candleS.map[k]; } }
      _shownBv = null; selectedTicker = wasTk; stockView = null; _stockKey = "";
      be.value = wasBe; be.dispatchEvent(new Event("change", { bubbles: true }));
      setView({ anchor: "live", span: 251, res: "1D" });
    }
    const tailShown = !!bv && windowToBars(bv, Math.max(0, dates.length - 126), dates.length - 1).b === bv.n - 1;
    const bi = bv ? barIndexOf(bv, dates.length - 1, false) : -1, bc = bv ? barContaining(bv, dates.length - 1) : -1;   // mid-session the REAL server appends its own forming bar under the rigged one — assert the PROPERTY (a day query lands on the settled day), not a hard position
    const dayBlind = !!bv && bi >= 0 && bv.dateIndexOf(bi) === dates.length - 1 && bc >= 0 && bv.dateIndexOf(bc) === dates.length - 1;
    const said = /today LIVE \(15-min delayed\)/.test(range) && range.indexOf("2099-01-02") >= 0;
    const anchClean = !/today LIVE/.test(rangeAnch);
    log(tailShown && dayBlind && said && anchClean, "forming daily bar: shown at the live edge, invisible to day queries",
        (tailShown ? "live window includes the forming bar" : "FORMING BAR NOT SHOWN at the live edge")
        + (dayBlind ? " · day queries stop at the settled prefix" : " · A DAY QUERY LANDED ON THE FORMING BAR")
        + (said ? " · range says LIVE + today's date" : " · range SILENT: \"" + range.slice(-70) + "\"")
        + (anchClean ? " · an anchored window never sees it" : " · ANCHORED WINDOW SHOWED THE FORMING BAR"));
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

  // 15i — ÷ cluster (PIT) through the REAL select: the SERVED own series lands and draws as a closes-only LINE
  // (never candles: a residual has no intrabar truth), the header badge names the lens with its facts (β · peers
  // @ vintage date), the crosshair discloses the peer vintage in force at the hovered bar, and PANNING cannot
  // change a value: the browser holds ONE served series per (ticker, res, lens) — moving the window re-reads the
  // same entry (same object, same numbers), it never re-asks per window. (Causality — no bar sees its future, the
  // rolling fit strictly past — is the SERVER's property now, pinned by construction in `python viz/comove.py`:
  // peers flat => the residual IS the stock; stock == 2x peers => beta 2 / residual 0; the flat-path rigs.)
  await step("÷cluster (PIT): served line, badge, crosshair, pan-stable", async () => {
    const wasOwn = $("ownMode").value, wasView = stockView ? { a: stockView.a, b: stockView.b } : null;
    const wasSel = selectedTicker;                               // LEAVE AS FOUND: charting a different name here left the Fundamentals check fetching
    let tk = selectedTicker || _shownStock;                      // uncached XBRL for a stock the suite never opened, so its memo legitimately rebuilt
    if (!tk || !INSTR[tk] || INSTR[tk].synth || INSTR[tk].extra) {   // every render and it failed twice. earlier checks (sectors view) clear the selection — and a WATCHLIST EXTRA (a non-S&P name like AAOI) inherited from a chip-click check has no ÷cluster lens: the check owns its subject, an S&P member —
      const cand = stocks.find(x => x.first === 0);            // open one through the REAL search box rather than assuming, and pick a FULL-HISTORY member (first = the record's first day, metadata)
      if (cand) {
        $("search").value = cand.t;
        $("search").dispatchEvent(new Event("input", { bubbles: true }));
        $("search").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
        paint(); tk = selectedTicker || cand.t;
      }
    }
    if ($("stockInterval").value !== "1D") { $("stockInterval").value = "1D"; $("stockInterval").dispatchEvent(new Event("change", { bubbles: true })); paint(); }   // a daily-family view: the lens applies (intraday parks it, by design)
    $("ownMode").value = "rclu"; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    const ekey = () => _candleS.key(tk, "1D", undefined, undefined, undefined, "rclu");
    await until(() => { const e = _candleS.map[ekey()]; return e && !e.loading; }, 90000);   // the vintage grid is a one-time server cost (disk-cached), then the lens is ~0.2s
    paint();
    const e0 = _candleS.map[ekey()];
    let ok = false, note = "no served entry";
    if (e0 && e0.err) { note = "server: " + e0.err; }
    else if (e0 && e0.own && e0.own.none) { note = "lens undefined for " + tk + ": " + e0.own.none; }
    else if (e0 && e0.candles && e0.candles.length) {
      const bv = _shownBv, isLine = !!(bv && bv.src === e0 && bv.h.every(v => v == null) && bv.c.some(v => v != null));   // the pane draws THIS entry, closes only
      const badge = $("stockTk").textContent, badgeOk = /cluster \(PIT/.test(badge) && /peers @/.test(badge) && /own moves/.test(badge);
      const pc = $("priceChart"), r = pc.getBoundingClientRect();
      pc.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window, clientX: r.left + r.width * 0.6, clientY: r.top + r.height * 0.5 }));
      const hov = ($("tip").innerHTML || ""), hovOk = /peers @/.test(hov) && /β/.test(hov);   // the crosshair names the vintage in force + the beta fitted from its past
      pc.dispatchEvent(new MouseEvent("mouseleave", { bubbles: true, view: window }));
      const dis = e0.candles.filter(c => c.di % 400 === 0).map(c => c.di), snap0 = dis.map(di => e0.candles.find(c => c.di === di).c.toPrecision(17)).join("|");
      let panOk = true;
      for (const v of [{ a: 0, b: 300 }, { a: 900, b: 1100 }, { a: dates.length - 40, b: dates.length - 1 }, { a: 1500, b: 2100 }]) {
        stockView = { a: v.a, b: v.b }; _stockKey = ""; paint();
        const e1 = _candleS.map[ekey()];
        const snap1 = e1 && e1.candles ? dis.map(di => { const c = e1.candles.find(x => x.di === di); return c ? c.c.toPrecision(17) : "n"; }).join("|") : "gone";
        if (e1 !== e0 || snap1 !== snap0 || !_shownBv || _shownBv.src !== e0) { panOk = false; }
      }
      ok = isLine && badgeOk && hovOk && panOk;
      note = "line=" + isLine + " · badge=" + badgeOk + " (" + (badge.match(/÷ [^·]*·[^·]*/) || [""])[0].trim().slice(0, 40) + ") · crosshair=" + hovOk + " · pan-stable over 4 windows=" + panOk + " · " + e0.candles.length + " served bars, " + (e0.own.pit ? e0.own.pit.vints.length + " vintages from " + dates[e0.own.pit.first] : "");
    }
    if (wasView) { stockView = wasView; }
    $("ownMode").value = wasOwn; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    if (selectedTicker !== wasSel) { selectedTicker = wasSel; _stockKey = ""; }   // put the chart back on whatever the run had open
    paint();
    log(ok, "÷cluster (PIT): served line, badge, crosshair, pan-stable", note);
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
      const cand = stocks.find(x => x.first === 0);
      if (cand) { selectedTicker = cand.t; }
    }
    _dockOpen.chart = true; _stockKey = ""; render();
    for (const id of boxes) { if ($(id)) { wasBox[id] = $(id).checked; if (!$(id).checked) { click($(id)); } } }   // REAL clicks: these are the user's checkboxes
    const errs2 = [];
    const onE = e => errs2.push(String(e.message || e.error).slice(0, 70));
    window.addEventListener("error", onE);
    const bad = [], opts = [...$("ownMode").options].map(o => o.value).filter(v => v !== "raw"), tkL = selectedTicker, resL = $("stockInterval").value;
    let served = 0;
    for (const v of opts) {
      $("ownMode").value = v; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
      let threw = null;
      try { _stockKey = ""; render(); } catch (e) { threw = String(e.message || e).slice(0, 44); }
      if (threw) { bad.push(v + " THREW: " + threw); continue; }
      const k = _candleS.key(tkL, resL, undefined, undefined, undefined, v);
      await until(() => { const e = _candleS.map[k]; return e && !e.loading; }, 60000);
      const e = _candleS.map[k];
      if (!e) { bad.push(v + " never asked the server"); continue; }
      if (e.err) { bad.push(v + " server error: " + e.err); continue; }
      try { _stockKey = ""; render(); } catch (e2) { threw = String(e2.message || e2).slice(0, 44); }
      if (threw) { bad.push(v + " THREW on the landed series: " + threw); continue; }
      if (!_stockKey.length) { bad.push(v + " no draw (drawStock aborted)"); continue; }   // _stockKey is set at the END of the redraw block, so an abort leaves it empty
      const badge = $("stockTk").textContent;
      if (!badge.includes("÷ " + ownLabel(v).split(" ")[0])) { bad.push(v + " badge missing (" + badge.slice(-40) + ")"); continue; }
      if (e.own && e.own.none) { if (!badge.includes("undefined")) { bad.push(v + " undefined but the badge does not say so"); } continue; }
      if (!(e.candles && e.candles.length && _shownBv && _shownBv.src === e)) { bad.push(v + " served " + (e.candles || []).length + " bars but the pane draws another entry"); continue; }
      served++;
    }
    window.removeEventListener("error", onE);
    for (const id of boxes) { if ($(id) && $(id).checked !== wasBox[id]) { click($(id)); } }
    $("ownMode").value = wasOwn; $("ownMode").dispatchEvent(new Event("change", { bubbles: true }));
    selectedTicker = wasSel; _dockOpen.chart = wasChart; _stockKey = ""; paint();
    const ok = !bad.length && !errs2.length && served >= 3;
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
    const wasGroup = $("mapGroup").value, wasSel = selectedTicker;
    let threw = null, tiles0 = null;
    $("mapGroup").value = "ego"; $("mapGroup").dispatchEvent(new Event("input", { bubbles: true }));
    try { selectedTicker = null; _shownStock = null; paint(); tiles0 = document.querySelectorAll("#map .leaf").length; }
    catch (e) { threw = e.message; }
    const noFocusOk = threw === null && tiles0 === 0;
    let orderOk = false, note = "no ego crowd to order";
    const cand = INSTR.AMAT ? INSTR.AMAT : stocks.find(x => x.first === 0);   // a name with a rich crowd (AMAT: ~13 loose + ~35 tight co-movers); the crowd itself is SERVER-computed (egoGet) — awaited below, never re-derived here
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

  // 15f — Co-move: open via the REAL dock button; the pane must front, compute, and start drawing.
  // Bounded and tolerant of slow machines: settling with nodes on screen already proves the pipeline
  // (compute -> cluster -> layout -> draw); full settle is not awaited.
  await step("co-move pane: the S&P 500 universe lands and draws under the one method", async () => {
    const was = _dockOpen.comove, wasU = $("cmUniverse").value;
    if (!was) { click($("dockComove")); paint(); }
    $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input"));
    let ok = false;                                // PASSIVE poll: the tree computes on the server; each land repaints and re-enters the gate
    const t0c = Date.now();
    while (Date.now() - t0c < 120000) {
      drawComoveView();
      if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w4|sp500|") === 0 && _cmw.lay && _cmw.vis && $("comovemap").querySelectorAll("circle.wnode").length > 0) { ok = true; break; }
      await new Promise(r => setTimeout(r, 400));
    }
    let structOk = false, note = "no frame";
    if (ok) {
      const root = _cmw.tree.root, n = _cmwCnt(root);
      const kids = root.children || [];
      const lvl1 = kids.length === 1 ? (kids[0].children || []) : kids;   // one mass -> its residual children; a split root -> its masses
      let medOk = 0;
      for (const c2 of lvl1) { if (c2.medoid && _cmwMembers(c2).indexOf(c2.medoid) >= 0) { medOk += 1; } }   // the medoid law at every node: the name IS a member (the server picks the most central by correlation)
      structOk = n >= 400 && n <= 520 && lvl1.length >= 3 && medOk === lvl1.length && _cmw.vis.accounted === n;
      note = n + " S&P atoms measured · root " + (kids.length === 1 ? "one mass -> " + lvl1.length + " residual clusters" : kids.length + " raw masses") + " · medoid in members " + medOk + "/" + lvl1.length + " · camera partition " + _cmw.vis.accounted + "=" + n + " · " + Math.round((Date.now() - t0c) / 1000) + "s";
    }
    $("cmUniverse").value = wasU; $("cmUniverse").dispatchEvent(new Event("input"));
    if (!was) { click($("dockComove")); paint(); }  // restore the user's layout
    log(ok && structOk, "co-move pane: the S&P 500 universe lands and draws under the one method", note);
  });

  // the co-move pane should naturally control the level of detail"). Asserts: the camera's cut PARTITIONS
  // the measured atoms at two zoom levels (closed masses account their whole counts; open masses account
  // through their children - the tiling law at world grain); deeper zoom opens MORE rings; the S&P-only
  // controls hide (cut/name/colour-metric) while the colour window stays; scene ownership holds both
  // directions; and switching back restores the S&P strategy untouched.
  await step("co-move pane: world strategy — camera cut partitions, conjured controls", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, zWas = { ..._cmwZ }, mWas = $("cmNode").value, lWas = $("cmLayout").value;
    if (!was) { click($("dockComove")); paint(); }
    $("cmNode").value = "zoom";                    // the ring-growth law below assumes "one node until zoomed"; a saved view may carry another cluster-node mode (first run after the checkbox shipped: rings 0→0 under a persisted probe state)
    $("cmLayout").value = "nested";                // and the "positions identical across modes" law is a FIXED-GEOMETRY law (nested, radial): the tidy left->right tree re-lays as masses open BY DESIGN - a saved view carrying it read 111/111 moved (2026-09-03)
    $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input"));
    _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0;
    let ok = false;                                // PASSIVE poll (15f lesson): the world tree computes on the server; each land repaints and re-enters the gate
    const t0w = Date.now();
    while (Date.now() - t0w < 180000) {
      drawComoveView();
      if (_cmw.uni === "world" && _cmvShown && String(_cmvShown.sig).indexOf("w4|world|nested|") === 0 && _cmw.lay && _cmw.lay.kind === "nested" && window.__worldVis && window.__worldVis.k === 1 && $("comovemap").querySelectorAll("circle.wnode").length > 0) { ok = true; break; }   // the NESTED frame it declared, painted - the saved view's tidy frame satisfied the looser check and read as "rings 1→1" (2026-09-03)   // the WORLD universe's frame has painted (one renderer: the previous universe's frame satisfies every other test of "a frame" - 2026-09-03, read 500 S&P atoms as the world)
      await new Promise(r => setTimeout(r, 400));
    }
    let notes = [];
    let lawOk = false, cjOk = false, gateOk = false, backOk = false;
    if (ok) {
      const v1 = { ...window.__worldVis };
      _cmwZ.k = 8; _cursorQueue({ pane: true, scrub: true }); _cursorFlush(); paint();   // the WHEEL's path (a scrub-flagged coalesced paint): a direct draw inside the 420ms strategy-switch tween is suppressed by the same-frame guard, exactly as the app intends - the test must zoom the way a hand does
      const v8 = { ...window.__worldVis };
      lawOk = v1.accounted === v1.root && v8.accounted === v8.root && v8.k === 8 && v8.rings > v1.rings;
      notes.push("partition " + v1.accounted + "=" + v8.accounted + "=" + v1.root + " atoms @ k=1,8 · rings " + v1.rings + "→" + v8.rings + " · edges " + v8.edges);
      // CARRY, SERVER-SIDE: step the pane one week back; the next tree must arrive with a lineage against the shown window and most masses must continue
      const cur = +$("cmSlider").value, want = Math.max(0, cur - 5);
      $("cmSlider").value = want; $("cmSlider").dispatchEvent(new Event("input"));
      const t2 = Date.now();
      while (Date.now() - t2 < 120000) { drawComoveView(); if (_cmvShown && _cmvShown.date === dates[want] && _cmw.tree && _cmw.tree.prevWb === cur) break; await new Promise(r => setTimeout(r, 400)); }
      const v3 = { ...window.__worldVis };
      const linOk = v3.prevWb === cur && v3.continued >= 3;
      lawOk = lawOk && linOk;
      notes.push("carry: " + v3.continued + " nodes continue the shown window (server lineage vs wb " + cur + ")" + (linOk ? "" : " WRONG"));
      $("cmSlider").value = cur; $("cmSlider").dispatchEvent(new Event("input"));
      {
        const t3 = Date.now();
        while (Date.now() - t3 < 120000) { drawComoveView(); if (_cmvShown && _cmvShown.date === dates[cur] && window.__worldVis && window.__worldVis.prevWb === want) break; await new Promise(r => setTimeout(r, 400)); }
        await new Promise(r => setTimeout(r, 500));   // let the step's 380ms tween settle: positions read mid-flight would be a false "moved"
        const settle = () => { d3.select($("comovemap")).selectAll("*").interrupt("cmtw"); _cmvTweenLive = 0; drawComoveView(); };   // the frame's FINAL positions: a background tab advances d3 transitions at Chrome's throttled pace, so a fixed sleep reads a tween mid-flight (the laptop's "651/651 moved" and the desktop's "1312/1315" on the verification tab - base same, layout same, no drift: two tweens caught at different points, not a layout fact). Interrupt the tween, then a same-frame paint places every element at its target at once
        const posAt = () => { settle(); const m = new Map(); document.querySelectorAll("#comovemap circle.wnode").forEach(c2 => { if (c2.__data__ && c2.__data__.atom) { m.set(c2.__data__.it.lkey, [+c2.getAttribute("cx"), +c2.getAttribute("cy")]); } }); return m; };
        const before = posAt(), vZ = { ...window.__worldVis }, baseB = _cmw.base && _cmw.base.key, layB = _cmw.lay;   // identities at the snapshot: a uniform "everything moved" can only be the BASE (pane size) or a relayout — the note must say which (2026-09-02, laptop: 651/651 moved in the suite, 0 in isolation)
        const tryMode = async (md) => {
          $("cmNode").value = md; $("cmNode").dispatchEvent(new Event("input"));
          const t4 = Date.now(); let vA = null;
          while (Date.now() - t4 < 120000) { drawComoveView(); vA = { ...window.__worldVis }; if (vA.mode === md && vA.atoms === vA.root && !(_cmwColor(_cmw.vis.ids).loading)) break; await new Promise(r => setTimeout(r, 400)); }
          await new Promise(r => setTimeout(r, 500));
          const after = posAt(), baseA = _cmw.base && _cmw.base.key, layA = _cmw.lay; let moved = 0, seen = 0;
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
        $("cmNode").value = "zoom"; $("cmNode").dispatchEvent(new Event("input"));
      }
      cjOk = $("cmColorWin").style.display !== "none" && $("cmNode").style.display !== "none" && !!$("cmUniverse");   // one method: the controls are always the world's (return window, cluster node, macro marks, universe)
      const ghosts = $("comovemap").querySelectorAll("g.cm-ng circle:not(.wnode)").length + $("comovemap").querySelectorAll("g.cm-lg text:not(.wlbl)").length + $("comovemap").querySelectorAll("circle.hull").length;
      cjOk = cjOk && ghosts === 0;                 // SCENE OWNERSHIP: the S&P frame's dots/labels/hulls must be swept by the world paint
      notes.push("conjured+ghosts " + (cjOk ? "ok" : "WRONG (" + ghosts + " foreign)"));
      gateOk = typeof paneFrameReady === "function";
      const hdr = (document.querySelector("#comovemap text.cmvhdr") || { textContent: "" }).textContent;
      notes.push(hdr.indexOf("world") === 0 || hdr.indexOf("⏳") === 0 ? "header speaks" : "header WRONG: " + hdr.slice(0, 40));
    }
    $("cmNode").value = mWas; $("cmLayout").value = lWas;   // the user's ink rule and layout come back with the user's universe
    $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input"));
    Object.assign(_cmwZ, zWas);
    await new Promise(r => setTimeout(r, 600));
    { const t1 = Date.now();                     // the universe the user had comes back and PAINTS (one renderer - nothing to sweep)
      while (Date.now() - t1 < 120000) { drawComoveView(); if (_cmw.uni === was2 && _cmw.vis && $("comovemap").querySelectorAll("circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      backOk = _cmw.uni === was2 && $("comovemap").querySelectorAll("circle.wnode").length > 0;
      notes.push("back to " + was2 + ": " + (backOk ? "painted" : "NO FRAME")); }
    if (!was) { click($("dockComove")); paint(); }  // restore the user's layout
    log(ok && lawOk && cjOk && gateOk && backOk, "co-move pane: world strategy — camera cut partitions, conjured controls",
        (ok ? "" : "no world frame in 180s · ") + notes.join(" · ") + " · " + Math.round((Date.now() - t0w) / 1000) + "s");
  });

  // co-move pane; under the world strategy the pane ZOOMS TO REVEAL (camera in until the name's family is
  // open, centred on the atom) and pulses the atom; a pane click charts the name and pulses its tile back.
  // Asserts: the zoom reached the reveal threshold, the atom is centred, the atom circle wears the pulse
  // stroke immediately, the reverse click charted the name and its tile wears the pulse, and the S&P
  // strategy pulses too. Pulse strokes are read SYNCHRONOUSLY after the call (set before the fade starts).
  await step("point-at: search/chip pulses the pane (zoom-to-reveal), a pane click pulses the tile", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, zWas = { ..._cmwZ }, selWas = selectedTicker, chartWas = _dockOpen.chart, mWas = $("cmNode").value;
    const t0p = Date.now(); let ready = false;
    let notes = [], okW = false, okR = false, okS = false;
    try {                                          // RESTORE ON EVERY EXIT: a throw mid-step must not poison the steps after it (2026-09-02: the pane was left in world mode at 18x zoom and two unrelated feeds "never landed")
    if (!was) { click($("dockComove")); paint(); }
    $("cmNode").value = "zoom";                    // the collapsed case exists only under "one node until zoomed": a saved view in "circle only" collapses nothing and this step found "no closed nested atom" (desktop, 2026-09-02, after a probe left the select on ring)
    $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input"));
    while (Date.now() - t0p < 180000) { if (_cmw.lay && _cmw.base && _cmw.vis && $("comovemap").querySelectorAll("circle.wnode").length) { ready = true; break; } await new Promise(r => setTimeout(r, 400)); }
    if (ready) {
      const el = $("comovemap");
      const onMap = t => !svg.selectAll("g.leaf").filter(d => d.data.row.s.t === t).empty();
      // CAMERA AT REST (k=1): pick a name whose family is CLOSED at this zoom — the collapsed case — with a tile on the treemap (for the reverse case)
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0; drawComoveView();
      const shown0 = new Set(_cmw.vis.ids);
      const atom = [..._cmw.lay.items.values()].find(it => it.t && it.par && it.par !== "r" && INSTR[it.t] && onMap(it.t) && !shown0.has(it.t));
      if (!atom) { notes.push("no closed nested atom with a treemap tile at this window"); }
      else {
        const par = _cmw.lay.items.get(atom.par);
        let vid0 = atom.t, hop = atom;             // the object the camera draws for this name right now = the first ancestor in the visible set
        while (!shown0.has(vid0) && hop && hop.par != null) { hop = _cmw.lay.items.get(hop.par); vid0 = hop ? hop.id : vid0; }
        const cam0 = { ..._cmwZ };
        pointAt(atom.t);
        const cM = d3.select(el).selectAll("circle.wnode").filter(d => d && d.vid === vid0);
        const still0 = _cmwZ.k === cam0.k && _cmwZ.tx === cam0.tx && _cmwZ.ty === cam0.ty;
        const pulsedM = !cM.empty() && cM.attr("stroke") === "#fff";
        notes.push("collapsed: " + atom.t + " → its mass " + vid0 + " pulsed=" + pulsedM + " · camera still=" + still0 + " · status=" + ($("status").textContent.indexOf("collapsed at this zoom") >= 0));
        // THE USER ZOOMS IN until the family is open (the reveal threshold) — then pointAt flickers the atom itself, and still moves nothing
        const need = (WT_R2 * 1.1) / (par.R * _cmw.base.F);
        _cmwZ.k = Math.min(800, need); _cmwZ.tx = el.clientWidth / 2 - _cmwZ.k * (_cmw.base.cx + atom.x * _cmw.base.F); _cmwZ.ty = el.clientHeight / 2 - _cmwZ.k * (_cmw.base.cy + atom.y * _cmw.base.F);
        _cmvTweenLive = 0; drawComoveView();
        const cam1 = { ..._cmwZ };
        pointAt(atom.t);
        const c = d3.select(el).selectAll("circle.wnode").filter(d => d && d.vid === atom.t);
        const still1 = _cmwZ.k === cam1.k && _cmwZ.tx === cam1.tx && _cmwZ.ty === cam1.ty;
        const pulsedW = !c.empty() && c.attr("stroke") === "#fff";
        okW = vid0 !== atom.t && pulsedM && still0 && pulsedW && still1;
        notes.push("open: " + atom.t + " inside " + (par.nd && par.nd.medoid) + " at zoom " + _cmwZ.k.toFixed(2) + " · circle=" + !c.empty() + " · pulsed=" + pulsedW + " · camera still=" + still1);
        // REVERSE: a still click on that atom (mousedown + mouseup at its screen point) charts it and pulses its tile
        const sx = _cmwZ.tx + _cmwZ.k * (_cmw.base.cx + atom.x * _cmw.base.F), sy = _cmwZ.ty + _cmwZ.k * (_cmw.base.cy + atom.y * _cmw.base.F);
        const r0 = el.getBoundingClientRect();
        const mev = ty => new MouseEvent(ty, { bubbles: true, clientX: r0.left + sx, clientY: r0.top + sy });
        el.dispatchEvent(mev("mousedown")); el.dispatchEvent(mev("mouseup"));
        const tile = svg.selectAll("g.leaf").filter(d => d.data.row.s.t === atom.t).select("rect");
        okR = selectedTicker === atom.t && !tile.empty() && tile.attr("stroke") === "#fff";
        notes.push("reverse: charted=" + (selectedTicker === atom.t) + " · tile pulsed=" + (!tile.empty() && tile.attr("stroke") === "#fff"));
      }
    } else { notes.push("no world frame in 180s"); }
    $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input"));
    const t1p = Date.now();
    while (Date.now() - t1p < 120000) { drawComoveView(); if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w4|sp500|") === 0 && _cmw.lay && _cmw.vis && $("comovemap").querySelectorAll("circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 400)); }
    if (_cmw.uni === "sp500" && _cmw.lay && _cmw.vis) {
      const shownS = new Set(_cmw.vis.ids);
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
      $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input"));
      if (!was) { click($("dockComove")); paint(); }
      render();
    }
    log(okW && okR && okS, "point-at: search/chip pulses the pane (zoom-to-reveal), a pane click pulses the tile", notes.join(" · ") + " · " + Math.round((Date.now() - t0p) / 1000) + "s");
  });

  // In "circle only" mode at k=1 every atom is drawn, so every macro atom the tree holds must wear its
  // family stroke (and no plain atom may), every open ring holding macro atoms carries exactly one tick
  // per family present, the checkbox off removes both, and the S&P paint sweeps the ticks (scene ownership).
  await step("macro marks: family strokes on the macro atoms, ticks on the masses that hold them, swept under S&P", async () => {
    const was = _dockOpen.comove, was2 = $("cmUniverse").value, mWas = $("cmMacro").checked, nWas = $("cmNode").value, zWas = { ..._cmwZ };
    let notes = [], okA = false, okT = false, okOff = false, okSp = false;
    const t0m = Date.now();
    try {
      if (!was) { click($("dockComove")); paint(); }
      $("cmUniverse").value = "world"; $("cmUniverse").dispatchEvent(new Event("input"));
      $("cmNode").value = "ring"; $("cmMacro").checked = true;
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0;
      $("cmNode").dispatchEvent(new Event("input"));
      while (Date.now() - t0m < 180000) { drawComoveView(); const v = window.__worldVis; if (_cmw.lay && _cmw.vis && v && v.mode === "ring" && v.atoms === v.root && !(_cmwColor(_cmw.vis.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      const fam = (_cmw.tree && _cmw.tree.macro) || {};
      const atoms = [...document.querySelectorAll("#comovemap circle.wnode")].filter(c2 => c2.__data__ && c2.__data__.atom);
      const macro = atoms.filter(c2 => fam[c2.__data__.vid]);
      const strokeOk = macro.length > 0 && macro.every(c2 => c2.getAttribute("stroke") === WT_FAMC[fam[c2.__data__.vid]]);
      const plainOk = atoms.filter(c2 => !fam[c2.__data__.vid]).every(c2 => c2.getAttribute("stroke") === "#1c2027" || c2.getAttribute("stroke") === "#fff");
      okA = strokeOk && plainOk;
      notes.push(macro.length + " macro atoms drawn (roster " + Object.keys(fam).length + "), family strokes " + (strokeOk ? "ok" : "WRONG") + ", plain atoms untouched " + (plainOk ? "ok" : "WRONG"));
      const ticks = document.querySelectorAll("#comovemap circle.wmark").length;
      let expect = 0;
      for (const d of _cmw.vis.rings) { if (d.alpha > 0.35 && d.it.nd) { const s3 = new Set(); for (const t2 of _cmwMembers(d.it.nd)) { if (fam[t2]) { s3.add(fam[t2]); } } expect += s3.size; } }
      for (const d of _cmw.vis.dots) { if (!d.atom && d.alpha > 0.05 && d.it.nd) { const s3 = new Set(); for (const t2 of _cmwMembers(d.it.nd)) { if (fam[t2]) { s3.add(fam[t2]); } } expect += s3.size; } }
      okT = ticks === expect && expect > 0;
      notes.push("ticks " + ticks + " = one per family per holding mass " + expect);
      $("cmMacro").checked = false; $("cmMacro").dispatchEvent(new Event("input"));
      const ticksOff = document.querySelectorAll("#comovemap circle.wmark").length, strokeOff = macro.every(c2 => c2.getAttribute("stroke") !== WT_FAMC[fam[c2.__data__.vid]]);
      okOff = ticksOff === 0 && strokeOff;
      notes.push("off: ticks " + ticksOff + ", strokes back " + strokeOff);
      $("cmMacro").checked = true; $("cmMacro").dispatchEvent(new Event("input"));
      $("cmUniverse").value = "sp500"; $("cmUniverse").dispatchEvent(new Event("input"));
      const t1m = Date.now();
      while (Date.now() - t1m < 120000) { drawComoveView(); if (_cmw.uni === "sp500" && _cmvShown && String(_cmvShown.sig).indexOf("w4|sp500|") === 0 && _cmw.vis && document.querySelectorAll("#comovemap circle.wnode").length > 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      const under = document.querySelectorAll("#comovemap circle.wmark").length;
      okSp = under === 0 && _cmw.uni === "sp500" && document.querySelectorAll("#comovemap circle.wnode").length > 0;
      notes.push("S&P universe: " + under + " marks (the index holds no macro atoms)");
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmMacro").checked = mWas; $("cmNode").value = nWas; Object.assign(_cmwZ, zWas);
      $("cmUniverse").value = was2; $("cmUniverse").dispatchEvent(new Event("input"));
      if (!was) { click($("dockComove")); paint(); }
      render();
    }
    log(okA && okT && okOff && okSp, "macro marks: family strokes on the macro atoms, ticks on the masses that hold them, swept under S&P", notes.join(" · ") + " · " + Math.round((Date.now() - t0m) / 1000) + "s");
  });

  // their parent's wedge, branches parent -> child. Asserts the geometry law on every item (further out than
  // its parent, inside its parent's wedge), the partition, one branch per revealed child under "circle only",
  // no glue chords, the three modes' meaning ("none" = no ink; "zoom" at rest = closed dots, partition kept),
  // and that nested comes back branch-free.
  await step("tree layout: children outward inside their parent's wedge, branches when open, modes keep their meaning", async () => {
    const was = _dockOpen.comove, wasU = $("cmUniverse").value, wasL = $("cmLayout").value, wasN = $("cmNode").value, zWas = { ..._cmwZ };
    let notes = [], okG = false, okB = false, okM = false, okBack = false;
    const t0t = Date.now();
    try {
      if (!was) { click($("dockComove")); paint(); }
      $("cmUniverse").value = "world"; $("cmLayout").value = "tree"; $("cmNode").value = "ring";
      _cmwZ.k = 1; _cmwZ.tx = 0; _cmwZ.ty = 0; _cmvTweenLive = 0;
      $("cmLayout").dispatchEvent(new Event("input"));
      while (Date.now() - t0t < 180000) { drawComoveView(); const v = window.__worldVis; if (_cmw.uni === "world" && _cmw.lay && _cmw.lay.kind === "tree" && _cmvShown && String(_cmvShown.sig).indexOf("w4|world|tree|") === 0 && v && v.mode === "ring" && v.atoms === v.root && !(_cmwColor(_cmw.vis.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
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
      okG = n > 0 && bad === 0 && ovR === 0 && _cmw.vis.accounted === _cmwCnt(_cmw.tree.root);
      notes.push("geometry: " + n + " items outward-in-wedge, " + bad + " violations · sibling overlaps " + ovR + " · partition " + _cmw.vis.accounted + "=" + _cmwCnt(_cmw.tree.root));
      const linksDom = document.querySelectorAll("#comovemap line.wlink").length, rings = _cmw.vis.rings.length, atoms = _cmw.vis.dots.filter(d => d.atom).length, glue = document.querySelectorAll("#comovemap line.wedge").length;   // rings from the FRAME, not the DOM: the previous frame's rings are still in their 200ms exit fade when this reads (2026-09-03: 247 in the DOM vs 245 in the frame)
      okB = linksDom > 0 && linksDom === (_cmw.vis.links || []).length && linksDom === atoms + rings - 1 && glue === 0;   // everything open: one branch per revealed child = every atom + every mass but the root; no glue chords in the tree
      notes.push("branches " + linksDom + " = atoms " + atoms + " + masses " + (rings - 1) + " · glue " + glue);
      $("cmNode").value = "none"; $("cmNode").dispatchEvent(new Event("input")); await new Promise(r => setTimeout(r, 300)); _cmvTweenLive = 0; drawComoveView();
      const noneOk = document.querySelectorAll("#comovemap line.wlink").length === 0 && document.querySelectorAll("#comovemap circle.wring").length === 0 && window.__worldVis.atoms === window.__worldVis.root;
      $("cmNode").value = "zoom"; $("cmNode").dispatchEvent(new Event("input")); await new Promise(r => setTimeout(r, 300)); _cmvTweenLive = 0; drawComoveView();
      const v2 = window.__worldVis;
      const zoomOk = v2.accounted === v2.root && document.querySelectorAll("#comovemap line.wlink").length === v2.links && v2.links <= atoms + rings - 1;
      okM = noneOk && zoomOk;
      notes.push("none: " + (noneOk ? "atoms only" : "INK LEFT") + " · zoom@k=1: partition " + v2.accounted + "=" + v2.root + ", " + v2.rings + " open, " + v2.links + " branches");
      // LEFT -> RIGHT: the same tree, depth -> x, wedge -> y. The law in its coordinate: every item to the RIGHT of its parent, inside the parent's y-span; branches exact under "circle only"
      $("cmNode").value = "ring"; $("cmLayout").value = "ltr"; $("cmLayout").dispatchEvent(new Event("input"));
      const t2 = Date.now();
      while (Date.now() - t2 < 120000) { drawComoveView(); const v3 = window.__worldVis; if (_cmw.lay && _cmw.lay.kind === "ltr" && _cmvShown && String(_cmvShown.sig).indexOf("w4|world|ltr|") === 0 && v3 && v3.mode === "ring" && v3.atoms === v3.root && !(_cmwColor(_cmw.vis.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      let nT = 0, badT = 0;
      for (const it of _cmw.lay.items.values()) {
        if (it.par == null) { continue; }
        const p3 = _cmw.lay.items.get(it.par); if (!p3) { continue; }
        nT += 1;
        if (it.t) { if (Math.hypot(it.x - p3.x, it.y - p3.y) > p3.Rr + 1e-6) { badT += 1; } continue; }   // an atom lives INSIDE its mass's blob
        const inS = p3.par == null ? true : (it.y >= p3.a0 - 1e-9 && it.y <= p3.a1 + 1e-9);
        if (!(it.x > p3.x + 1e-6) || !inS) { badT += 1; }
      }
      const linksT = document.querySelectorAll("#comovemap line.wlink").length, ringsT = _cmw.vis.rings.length, atomsT = _cmw.vis.dots.filter(d => d.atom).length;
      const ovT = overlaps(_cmw.lay);
      const okT = nT > 0 && badT === 0 && ovT === 0 && _cmw.vis.accounted === _cmwCnt(_cmw.tree.root) && linksT === ringsT - 1;   // branches = one per child MASS (atoms sit in their mass's blob)
      notes.push("left→right sibling overlaps " + ovT);
      okG = okG && okT;
      notes.push("left→right: " + nT + " items (masses right-of-parent-in-span, atoms inside their blob), " + badT + " violations · branches " + linksT + " = masses " + (ringsT - 1));
      const inBox = () => { const W2 = $("comovemap").clientWidth, H2 = $("comovemap").clientHeight, Z2 = _cmwZ, v4 = _cmw.vis; let out = 0; for (const d of v4.dots) { const sx = Z2.tx + Z2.k * v4.px(d.it), sy = Z2.ty + Z2.k * v4.py(d.it); if (sx < 0 || sx > W2 || sy < 44 || sy > H2) { out += 1; } } return { out, n: v4.dots.length, k: Z2.k, cam: "k=" + +Z2.k.toFixed(3) + " t=" + Math.round(Z2.tx) + "," + Math.round(Z2.ty) + " pane " + W2 + "x" + H2 + " base " + (_cmw.base ? _cmw.base.W + "x" + _cmw.base.H : "?") }; };   // the camera and both pane sizes in the note: a base change that moves the camera, or a pane resized after the paint, must be diagnosable from the line (2026-09-03)
      const fitL = inBox();
      $("cmLayout").value = "ttb"; $("cmLayout").dispatchEvent(new Event("input"));
      const t3 = Date.now();
      while (Date.now() - t3 < 120000) { drawComoveView(); const v5 = window.__worldVis; if (_cmw.lay && _cmw.lay.kind === "ttb" && _cmvShown && String(_cmvShown.sig).indexOf("w4|world|ttb|") === 0 && v5 && v5.mode === "ring" && v5.atoms === v5.root && !(_cmwColor(_cmw.vis.ids).loading)) { break; } await new Promise(r => setTimeout(r, 400)); }
      let nB = 0, badB = 0;
      for (const it of _cmw.lay.items.values()) {
        if (it.par == null) { continue; }
        const p4 = _cmw.lay.items.get(it.par); if (!p4) { continue; }
        nB += 1;
        if (it.t) { if (Math.hypot(it.x - p4.x, it.y - p4.y) > p4.Rr + 1e-6) { badB += 1; } continue; }
        const inS2 = p4.par == null ? true : (it.x >= p4.a0 - 1e-9 && it.x <= p4.a1 + 1e-9);
        if (!(it.y > p4.y + 1e-6) || !inS2) { badB += 1; }
      }
      const fitB = inBox(), ovB = overlaps(_cmw.lay), clouds = [..._cmw.lay.items.values()].filter(it => it.cloud && it.kids.length > 1).length, linksB = document.querySelectorAll("#comovemap line.wlink").length, ringsB = _cmw.vis.rings.length;
      const okB2 = nB > 0 && badB === 0 && ovB === 0 && _cmw.vis.accounted === _cmwCnt(_cmw.tree.root) && linksB === ringsB - 1;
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
      $("cmLayout").value = "nested"; $("cmLayout").dispatchEvent(new Event("input"));
      const t1 = Date.now();
      while (Date.now() - t1 < 90000) { drawComoveView(); if (_cmw.lay && _cmw.lay.kind === "nested" && _cmvShown && String(_cmvShown.sig).indexOf("w4|world|nested|") === 0) { break; } await new Promise(r => setTimeout(r, 300)); }
      okBack = !!_cmw.lay && _cmw.lay.kind === "nested" && document.querySelectorAll("#comovemap line.wlink").length === 0;
      notes.push("back to nested: " + document.querySelectorAll("#comovemap line.wlink").length + " branches");
    } catch (e) { notes.push("THREW: " + (e && e.message || e)); }
    finally {
      $("cmUniverse").value = wasU; $("cmLayout").value = wasL; $("cmNode").value = wasN; Object.assign(_cmwZ, zWas);
      $("cmLayout").dispatchEvent(new Event("input"));
      if (!was) { click($("dockComove")); paint(); }
      render();
    }
    log(okG && okB && okM && okBack, "tree layout: children outward inside their parent's wedge, branches when open, modes keep their meaning", notes.join(" · ") + " · " + Math.round((Date.now() - t0t) / 1000) + "s");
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
    const two = stocks.filter(s => s.first === 0 && s.last === dates.length - 1).slice(0, 2).map(s => s.t);   // two whole-calendar records (metadata): the server masks each by the universe and bases the average where both are members
    chartGroupAvg("rig grp", two, null); paint();
    const gk = Object.keys(_candleS.map).find(k => k.startsWith("⌀rig grp|"));
    await until(() => { const e = gk && _candleS.map[gk]; return e && !e.loading && e.candles && e.candles.length; }, 15000); paint();
    const ge = gk && _candleS.map[gk], gc = ge && ge.candles ? ge.candles : [];
    const noSeries = ["px", "c", "o", "h", "l", "vol", "vw", "mfm"].every(k => !(k in (INSTR["⌀rig grp"] || {})));   // the group is IDENTITY only in the browser (name, members, universe): no series key of any kind
    const rigOk = gc.length > 2 && gc[0].c === 100 && gc[0].o == null && gc[0].v == null && noSeries;   // base bar 100; closes only (o/v null = unknown, not zero); no client series
    const rigShown = $("stockTk").textContent.startsWith("⌀rig grp") && $("stockTk").textContent.includes("group avg");
    const watchHid = $("watchAdd").style.display === "none" && $("monAdd").style.display === "none";
    // (b) the real header path in co-move (NESTED) — BOTH depths, and through the browser's own
    // HIT-TEST: elementFromPoint at the label's center must resolve to the header text, and the
    // click is dispatched ON THE HIT. A synthetic dispatch on the element itself bypasses
    // pointer-events entirely — .sector-label{pointer-events:none} shipped invisible to exactly
    $("mapGroup").value = "comoven"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    // LAYOUT NORMALIZATION (2026-08-29): this check asserts header CLICKABILITY, but its pass rode on the
    // INHERITED dock splits — with enough panels open the map narrows until every tight-core block is under
    // the 52px label floor and the tspans are legitimately empty (labels hide when there is no room; that is
    // presentation, not the regression this check exists for). Same precedent as exempting the suite's own
    // log box: give the map its room for the measurement, restore the user's layout after.
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false;                             // the strategy side panel eats map WIDTH too — it is the difference between labeled and label-less tight cores
    _dockKey = ""; paint();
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
    Object.assign(_dockOpen, dockWas); panelOpen = panelWas; _dockKey = "";   // the user's dock layout back exactly as inherited
    selectedTicker = selWas; _dockOpen.chart = chartWas; _stockKey = ""; paint();
    log(rigOk && rigShown && watchHid && d1.ok && d2.ok, "treemap headers: click charts the ⌀ group average",
        (rigOk ? "server group candles: base 100, closes-only, no client series" : "group candles " + (gc.length ? "base " + gc[0].c + " o=" + gc[0].o + " v=" + gc[0].v : "NOT LANDED") + " clientSeries=" + !noSeries) +
        " · shown=" + rigShown + " watchHidden=" + watchHid + " · broad " + d1.note + " · tight " + d2.note);
  });

  // 15L — ego treemap: the charted stock's own neighbourhood, as of the CURSOR date. Pins the three
  // things that make it honest rather than decorative: the focus FOLLOWS the chart, the crowd is a
  // per-bar fact (a different cursor date must give a different set — an "as of today" set drawn on a
  // scrubbed map is exactly the ÷cluster badge mistake), and under "co-move weight" the AREA RATIO
  // equals the WEIGHT RATIO (the min-max normalisation every other metric uses would stretch any band
  // onto 100:1 — dramatic and false for a metric whose point is "this is the share being subtracted").
  // by the SAME metric as its tiles — comove.group_scores over composites, /gderive). Checks through the
  // REAL layout: (a) drawn per-sector pixel shares match the score-derived budget targets (min-max remap,
  // scored siblings divide the scored budget) within padding slack; (b) the undef path is HONEST — a
  // metric with no territory-level meaning falls back to member-sum areas AND the status SAYS so.
  await step("territory instruments: areas = scored budget shares, undef says so", async () => {
    const wasG2 = $("mapGroup").value, wasS2 = $("sizeMetric").value;
    const dockWas2 = { ..._dockOpen }, panelWas2 = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; _dockKey = ""; paint();
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input"));
    $("sizeMetric").value = "dollarvol"; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true })); _stockKey = ""; paint();
    const iNow = Math.max(0, Math.min(dates.length - 1, +$("slider").value));
    await until(() => { const e = _gsS.map[_gsS.key("sector", -1, -1, "dollarvol", iNow, mapWinDays())]; return e && !e.loading && !e.err && $("map").clientWidth > 0; }, 20000); paint();
    let maxDiff = 99, n2 = 0;
    try {
      const e = _gsS.map[_gsS.key("sector", -1, -1, "dollarvol", iNow, mapWinDays())];
      const px2 = {};
      for (const g of $("map").querySelectorAll("g.leaf")) {
        const d = d3.select(g).datum(); if (!d || !d.data.row) { continue; }
        const sec = d.data.row.s.sector; px2[sec] = (px2[sec] || 0) + Math.max(0, d.x1 - d.x0) * Math.max(0, d.y1 - d.y0);
      }
      const secs = Object.keys(px2).filter(k => e.values[k] != null);
      const sv2 = secs.map(k => e.values[k]);
      const mn2 = Math.min(...sv2), rg2 = (Math.max(...sv2) - mn2) || 1;
      const rem = sv2.map(v => 1 + 99 * (v - mn2) / rg2);
      const tot = rem.reduce((a2, b2) => a2 + b2, 0), totPx = secs.reduce((s2, k) => s2 + px2[k], 0);
      maxDiff = Math.max(...secs.map((k, x) => Math.abs(px2[k] / totPx * 100 - rem[x] / tot * 100)));
      n2 = secs.length;
    } catch (e2) {}
    $("sizeMetric").value = "rscrowd"; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true })); _stockKey = ""; paint();
    const undefOk = await until(() => /territory areas = member sum/.test($("status").textContent), 15000);
    $("mapGroup").value = wasG2; $("mapGroup").dispatchEvent(new Event("input"));
    $("sizeMetric").value = wasS2; $("sizeMetric").dispatchEvent(new Event("input", { bubbles: true }));
    Object.assign(_dockOpen, dockWas2); panelOpen = panelWas2; _dockKey = ""; _stockKey = ""; paint();
    log(n2 >= 8 && maxDiff < 6 && undefOk, "territory instruments: areas = scored budget shares, undef says so",   // 6pts: fixed-px headers/padding eat a bigger SHARE of small territories in a narrow pane (measured 0.34pts at 1279px, 3.9 at 736px); real breakage (legacy areas wearing scored clothes) reads 20+ pts — the threshold separates geometry slack from lies
        n2 + " sectors scored · max pixel-vs-target share diff " + maxDiff.toFixed(2) + " pts · undef metric said so: " + undefOk);
  });

  // view... i prefer the treemap's old way but i want the tiles to be the same size more or less").
  // Nested squarify territories, each block an internal grid, a feedback pass bending block weights until
  // cell areas agree map-wide. The contract: EXACTLY uniform within each block, uniform ACROSS blocks
  // within a bounded area ratio, and the naming law (a silenced header is said out loud in the status).
  await step("EVEN keeps the mosaic: block grids agree on a cell size", async () => {
    const wasG = $("mapGroup").value, wasE = $("sizeEven").checked;
    const dockWas = { ..._dockOpen }, panelWas = panelOpen;
    for (const dk of Object.keys(_dockOpen)) { if (dk !== "map") { _dockOpen[dk] = false; } }
    panelOpen = false; _dockKey = ""; paint();
    const f0 = window.__mapFrame || 0;
    $("mapGroup").value = "cluster"; $("mapGroup").dispatchEvent(new Event("input"));
    if (!$("sizeEven").checked) { $("sizeEven").click(); }
    _stockKey = ""; paint();
    await until(() => (window.__mapFrame || 0) > f0 && window.__evenCell > 0 && /co-move subsectors/.test($("legClu").textContent) && $("map").querySelectorAll("g.leaf").length > 50, 25000); paint();   // the ADOPTED clustering frame (the legend is the frame fact) - not the sectors-while-clustering fallback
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
    $("mapGroup").value = wasG; $("mapGroup").dispatchEvent(new Event("input"));
    if ($("sizeEven").checked !== wasE) { $("sizeEven").click(); }
    Object.assign(_dockOpen, dockWas); panelOpen = panelWas; _dockKey = ""; _stockKey = ""; paint();
    log(ls.length > 50 && byBlock.size > 1 && blockUniform && spread <= 3.0 && owned, "EVEN keeps the mosaic: block grids agree on a cell size",
        ls.length + " cells in " + byBlock.size + " blocks \u00b7 uniform within every block: " + blockUniform + " \u00b7 cross-block cell-area spread " + spread.toFixed(2) + "x (bound 3.0) \u00b7 " +
        (hdrs.length - bare) + "/" + hdrs.length + " territories speak" + (noName ? " (" + noName + " number-only)" : "") + (bare ? " \u00b7 " + bare + " silent, said out loud: " + owned : ""));
  });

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

  // 15m — relative-strength colour metrics are SERVED (/derive rsrsp / rscrowd — bit-exact vs the legacy JS in
  // /?parity=1). Here: the controls offer them, the format is a percent, and the served rscrowd frame is HONEST at
  // its edge — a name with no crowd ≥ PAIR_CUT is NULL in the frame (the tile drops, per the null-colour
  // convention), never a fake average; and every served value is a finite ratio.
  await step("RS metrics: served, offered, honest nulls", async () => {
    const N = dates.length, i2 = N - 1, W2 = 21;
    const inMenu = [...$("colorMetric").options].some(o => o.value === "rsrsp") && [...$("colorMetric").options].some(o => o.value === "rscrowd");
    const pct = fmt("rscrowd", 0.1234) === "12.3%";
    const cr = (await fetch(`/derive?name=rscrowd&set=sp500&i=${i2}&w=${W2}`).then(r => r.json())).values || {};
    const rr = (await fetch(`/derive?name=rsrsp&set=sp500&i=${i2}&w=${W2}`).then(r => r.json())).values || {};
    const vals = Object.values(cr), nulls = vals.filter(v => v == null).length, fin = vals.every(v => v == null || (Number.isFinite(v) && v > -1));
    const rvals = Object.values(rr).filter(v => v != null), rfin = rvals.length > 100 && rvals.every(v => Number.isFinite(v) && v > -1);
    const ok = inMenu && pct && vals.length > 100 && nulls > 0 && fin && rfin;
    log(ok, "RS metrics: served, offered, honest nulls", "menu=" + inMenu + " fmt=" + pct + " · rscrowd " + vals.length + " names, " + nulls + " with no crowd (null) · rsrsp " + rvals.length + " values, finite=" + rfin);
  });

  // 15n — pairwise communities ("238 grey are meaningless"). Pins the four properties that make the
  // mode trustworthy: (a) ANTI-CHAINING by rig — two 3-cliques joined by one bridge edge must stay
  // TWO communities (chaining was the reason the dendrogram was rejected for the lens); (b) DETERMINISM
  // — the same matrix twice must give the identical partition (randomness here would be "dragging
  // changes the shape" at the grouping level, and the two machines must agree); (c) the mode must
  // explain STRICTLY more of the universe than the dendrogram it sits beside (that is its reason to
  // exist); (d) the treemap partition conserves leaves.
  await step("communities: deterministic, explains more, conserves leaves", async () => {
    // (the anti-chain rig — two 3-cliques joined by one bridge stay TWO communities — is pinned where the Louvain
    // lives now: `python viz/comove.py`; determinism is checked HERE on the served structure: the same window
    // asked twice must come back identical — the pane's window and a fresh fetch of it)
    let det = false, explains = false, note = "co-move not computed", stc = null;
    const wasG2 = $("mapGroup").value;
    $("mapGroup").value = "sector"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "sector", 8000);   // read s0 only from a RESOLVED sector frame, not a kept one
    const s0 = document.querySelectorAll("#map .leaf").length;
    $("mapGroup").value = "comovec"; $("mapGroup").dispatchEvent(new Event("input")); paint();
    await awaitFrame(() => mapStamp("group") === "comovec", 8000);   // read s1 from the RESOLVED comovec frame — the old synchronous read could sample the kept sector frame, making conserved=s1===s0 trivially true
    const s1 = document.querySelectorAll("#map .leaf").length;
    { const wm = comoveWindow("map"); stc = _cmvS.map[wm.wa + "|" + wm.wb];   // the TREEMAP's served structure for its own window (the pane no longer holds an S&P matrix - one method, 2026-09-03)
      if (stc && !stc.loading && stc.mName && stc.nodes) {
        const again = await fetch(`/comove?wa=${wm.wa}&wb=${wm.wb}`).then(r => r.json());
        det = !again.error && again.M === stc.M && again.nodes.every((n, k) => n.mi === stc.nodes[k].mi && n.gi === stc.nodes[k].gi) && again.mName.join("|") === stc.mName.join("|");
        const dg = stc.nodes.filter(p2 => p2.gi < 0).length, cg = stc.nodes.filter(p2 => p2.mi < 0).length;
        explains = cg < dg;
        note = "deterministic (served twice)=" + det + " · unexplained " + dg + "→" + cg + " · " + stc.mName.length + " communities";
      } }
    $("mapGroup").value = wasG2; $("mapGroup").dispatchEvent(new Event("input")); paint();
    const conserved = (stc && stc.mName) ? s1 === s0 : true;   // still-computing fallback draws sectors; conservation only claimable once communities exist
    log(det && explains && conserved, "communities: deterministic, explains more, conserves leaves",
        note + " · leaves " + s0 + "→" + s1 + " conserved=" + conserved);
  });

  // the chart and disabled their controls; the new one shares only the cursor DATE - last writer wins,
  // both directions, nothing disables, windows stay owned per pane). Asserts: checking adopts the
  // last-touched cursor into the other pane; either slider mirrors to the other while on; the timeline
  // marker follows the last writer; unchecking decouples; no control disabled at any point.
  await step("sync cursor dates: last writer wins, both directions", async () => {
    const swWas = $("syncWin").checked, sldWas = $("slider").value, cmWas = $("cmSlider").value;
    if (swWas) { click($("syncWin")); } paint();                   // start decoupled
    $("slider").value = 100; $("slider").dispatchEvent(new Event("input")); paint();   // last touch = the map
    click($("syncWin")); paint();                                  // ON -> adopts the map's cursor
    const adopted = +$("cmSlider").value === 100;
    $("cmSlider").value = 200; $("cmSlider").dispatchEvent(new Event("input")); paint();
    const mirrored = +$("slider").value === 200;
    const mkOk = Math.abs(parseFloat(($("tlmarker") && $("tlmarker").style.left) || "-1") - 200 / (dates.length - 1) * 100) < 0.5;
    const enabled = ["slider", "tileWindow", "step", "cmWindow", "cmPeriod", "cmSlider"].every(id => !$(id).disabled);
    click($("syncWin")); paint();                                  // OFF
    $("slider").value = 300; $("slider").dispatchEvent(new Event("input")); paint();
    const decoupled = +$("cmSlider").value === 200;
    $("slider").value = sldWas; $("slider").dispatchEvent(new Event("input"));
    $("cmSlider").value = cmWas; $("cmSlider").dispatchEvent(new Event("input")); paint();
    if (swWas) { click($("syncWin")); } paint();                   // leave as found
    log(adopted && mirrored && mkOk && enabled && decoupled, "sync cursor dates: last writer wins, both directions",
        "check adopts last-touched=" + adopted + " \u00b7 pane->map mirror=" + mirrored + " \u00b7 timeline marker follows=" + mkOk + " \u00b7 nothing disabled=" + enabled + " \u00b7 uncheck decouples=" + decoupled);
  });

  // 16 — Fundamentals panel: opens as a CHART-AREA tab, renders a stack that SUMS to the net-income
  // line, and doesn't rebuild on every app render. Each assertion is a shipped bug: the tab landed in
  // the wrong stack; a 5-quarter rich view silently replaced a 12-quarter one; the SVG rebuilt every
  // frame (flicker) via a scrollbar feedback loop.
  await step("Fundamentals tab: renders, sums, memoizes", async () => {
    const wasOpen = _dockOpen.fund;
    if (!selectedTicker || !INSTR[selectedTicker] || INSTR[selectedTicker].synth) {   // ensure a SUBJECT is charted — prior checks (ego survives-no-focus, 15L) clear the selection, and with none charted the panel sits on "click a stock first" forever. Chart via the REAL search box, like the PIT check.
      const cand = stocks.find(x => x.first === 0);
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
    const hidden = $("timeline").offsetParent == null && $("watchlist").offsetParent == null   // the header's OWN rows hide (timeline strip, watch chips — what the hdrc CSS actually promises; the old $("strategy") leg tested the strategy PANEL's select, which moved out of the header in the 2026-08-07 restructure and made the leg pass or fail with whether that panel happened to be open)...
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

  // 16e — the data chip renders the DERIVED status shapes honestly (refresh.status()): first-time setup with real
  // counts, building, current, failed-with-why (never "rebuilding" after a failure), and the live /datastatus
  // answer itself must be one of those states. Rigged through the same renderer the poll feeds (_dsSeen), then
  // the real status is restored.
  await step("data chip: setup / building / current / failed states render from the status shape", async () => {
    const el = $("dataStatus"), saved = _dsSeen, bad = [];
    const now = new Date().toISOString().slice(0, 19), last = dates[dates.length - 1];
    const base = { target: last, checked: now, retry_s: 300, error: null, progress: null, audit: null };
    const render = d => { _dsSeen = d; renderDataStatus(); return el.textContent; };
    let t = render(Object.assign({}, base, { state: "syncing", through: null, progress: { done: 1234, total: 2167 }, store: { expected: 2167, present: 1234, missing: 933, through: "2022-11-01" } }));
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
    const live = await fetch("/datastatus").then(r => r.json()).catch(() => null);
    const okLive = live && ["current", "waiting", "syncing", "building", "behind", "failed"].includes(live.state) && live.store && typeof live.store.expected === "number" && live.facts && typeof live.facts.expected === "number";
    if (!okLive) { bad.push("live /datastatus not a derived status: " + JSON.stringify(live).slice(0, 80)); }
    _dsSeen = live || saved; renderDataStatus();
    log(!bad.length, "data chip: setup / building / current / failed states render from the status shape", bad.length ? bad.join(" | ") : "live=" + (live && live.state) + " store " + (live && live.store && live.store.present) + "/" + (live && live.store && live.store.expected));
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
