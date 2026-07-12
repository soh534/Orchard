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
  const visible = el => el && el.offsetParent != null;
  const range = () => $("stockRange").textContent;
  const step = async (name, fn) => { try { await fn(); } catch (e) { log(false, name, e.message || e); } };

  // 0 — deterministic baseline: a restored "today · LIVE" window boots to an EMPTY map until the
  // snapshot lands, and a restored SECTORS view makes every chart step assert against the wrong
  // pane. Start from 1M, sectors off; the saved view (whatever it was) is restored at the end.
  $("window").value = "21"; $("window").dispatchEvent(new Event("change"));
  if (typeof sectorsMode !== "undefined" && sectorsMode) { click($("sectorsBtn")); }
  if (typeof _dockOpen !== "undefined" && !_dockOpen.map) { click($("dockMap")); }   // a saved layout with the treemap closed would fail every map assertion
  paint();

  // 1 — boot: data arrived, the treemap drew tiles
  await step("boot: data + treemap tiles", async () => {
    log(dates.length > 1000 && document.querySelectorAll("#map rect").length > 10, "boot: data + treemap tiles", dates.length + " dates, " + document.querySelectorAll("#map rect").length + " tiles");
  });

  // 2 — open the chart THROUGH the UI: dock tab if parked, then a real tile click
  await step("open chart via tile click", async () => {
    if (!visible($("stockpane"))) { click($("dockChart")); paint(); }
    const tiles = [...document.querySelectorAll("#map rect")].filter(r => (+r.getAttribute("width") || 0) > 20);
    click(tiles[Math.floor(tiles.length / 2)]); paint();
    log(visible($("stockpane")) && $("stockTk").textContent.trim().length > 0, "open chart via tile click", $("stockTk").textContent.trim().split(" ")[0]);
  });

  // 3 — period button: daily readout with both window gains
  await step("6M period: dates + stock & SPY gains", async () => {
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.d === "126")); paint();
    log(/126d/.test(range()) && /SPY/.test(range()), "6M period: dates + stock & SPY gains", range());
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

  // 7 — intraday: 1D period pairs to 5m bars; bars must arrive and the header must carry both gains
  await step("intraday 1D→5m: bars + gains", async () => {
    click([...document.querySelectorAll("#stockPeriod button")].find(b => b.dataset.bar === "5m")); paint();
    const okBars = await until(() => /bars/.test(range()), 30000);   // during market hours the cold minute fetch + live merge can take longer
    const okSpy = okBars && await until(() => /SPY/.test(range()), 10000);   // SPY minutes fetch fills in after the stock's
    log(okBars && okSpy, "intraday 1D→5m: bars + gains", okBars ? range() : "minute bars never arrived (server down?)");
    click($("navBackBtn")); paint();                 // leave the chart daily for the remaining checks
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
      if (btn === "dockStrat") {
        if ($(btn).disabled) { log(true, "dock tab: " + name, "disabled by design — no strategy active"); return; }
        click($(btn)); paint(); log(visible($(pane)), "dock tab: " + name); return;
      }
      log(await showPanel(flag, btn, pane, name), "dock tab: " + name);
    });
  }

  // 9 — Events content: the IPO section must be non-empty (the SK-hynix pagination bug).
  // showPanel first: asserting on a PARKED pane would read stale DOM — a false pass.
  await step("events: IPO rows present", async () => {
    if (!await showPanel("events", "dockEvents", "eventspane", "Events")) { log(false, "events: IPO rows present", "panel would not show"); return; }
    const ok = await until(() => /IPO/.test($("eventspane").textContent), 10000);
    log(ok, "events: IPO rows present", ok ? "" : "no IPO badge — feed empty or unreachable");
  });

  // 10 — List: every metric × S&P must render rows (or its own loud explainer, never a silent blank)
  await step("list: all metrics render", async () => {
    if (!await showPanel("rank", "dockRank", "rankpane", "List")) { log(false, "list: all metrics render", "panel would not show"); return; }
    $("rankUniv").value = "sp"; $("rankUniv").dispatchEvent(new Event("change"));
    const bad = [];
    for (const opt of [...$("rankMetric").options].map(o => o.value)) {
      $("rankMetric").value = opt; $("rankMetric").dispatchEvent(new Event("change")); paint();
      const rows = $("rankBody").querySelectorAll(".rrow").length, text = ($("rankBody").textContent + $("rankInfo").textContent).trim();
      if (!rows && !text) { bad.push(opt); }
    }
    log(!bad.length, "list: all metrics render", bad.length ? "blank: " + bad.join(", ") : [...$("rankMetric").options].length + " metrics");
    $("rankMetric").value = "ret"; $("rankMetric").dispatchEvent(new Event("change")); paint();   // don't leave the EXPENSIVE setup screen selected for every later step's paints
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
      log(true, "monitor 👁 add/remove round-trip", tk + " already monitored — mutation skipped to protect the saved list");
      return;
    }
    click($("monAdd"));
    const okAdd = await until(() => _permMon.has(tk) !== had && $("monitorlist").querySelectorAll(".wchip").length === _permMon.size, 8000);
    click($("monAdd"));                              // toggle straight back — the suite must leave monitor.txt as it found it
    const okBack = await until(() => _permMon.has(tk) === had && ($("monGrp").style.display === "none") === (_permMon.size === 0), 8000);
    log(okAdd && okBack, "monitor 👁 add/remove round-trip", tk + (okAdd && okBack ? " added → removed, row " + (_permMon.size ? "kept" : "hidden") : " round-trip failed — check the server"));
  });

  // 13 — today · LIVE window: the whole-market snapshot arrives and the map recolors from it
  await step("today · LIVE snapshot map", async () => {
    const prev = $("window").value;
    $("window").value = "today"; $("window").dispatchEvent(new Event("change")); paint();
    const ok = await until(() => /today LIVE/.test($("status").textContent) && document.querySelectorAll("#map rect").length > 10, 45000);   // a restored sectors/intraday layout can have 12 minute-fetches competing with the snapshot at boot
    log(ok, "today · LIVE snapshot map", $("status").textContent.slice(0, 80));
    $("window").value = prev; $("window").dispatchEvent(new Event("change")); paint();
  });

  // 14 — sector rotation view: 12 stacked panes (SPY + 11 ETFs) with volumes, then back to the stock chart
  await step("sectors view: 12 panes + volumes", async () => {
    click($("sectorsBtn")); paint();
    const okPanes = await until(() => $("secStack") && $("secStack").querySelectorAll(".secpane").length >= 12 && $("secStack").querySelectorAll("svg").length >= 20, 60000);   // first ever run fetches 12 ETFs from Polygon
    const nP = $("secStack") ? $("secStack").querySelectorAll(".secpane").length : 0, nS = $("secStack") ? $("secStack").querySelectorAll("svg").length : 0;
    click($("sectorsBtn")); paint();
    const back = await until(() => $("priceChart").style.display !== "none" && (!$("secStack") || $("secStack").style.display === "none"), 5000);
    log(okPanes && back, "sectors view: 12 panes + volumes", nP + " panes, " + nS + " svgs" + (back ? "" : " — did not return to the stock chart"));
  });

  // 15 — no uncaught errors anywhere in the run
  log(!errs.length, "no uncaught JS errors", errs.join(" · "));

  await new Promise(r => setTimeout(r, 700));       // let any pending queueSave debounce (500ms) flush BEFORE restoring, or it would overwrite the restore
  if (savedView != null) { localStorage.setItem(VIEWKEY, savedView); } else { localStorage.removeItem(VIEWKEY); }
  const n = lines.length - 1;
  lines.splice(1, 0, `<div style="margin-bottom:4px;color:${fails.length ? "#f0455a" : "#13c08a"}"><b>${n - fails.length}/${n} passed</b> · ${((Date.now() - t0) / 1000).toFixed(1)}s · saved view restored — <a href="/" style="color:#7ad1ff">reload clean</a></div>`);
  show();
  window._selftest = { passed: n - fails.length, total: n, fails };   // machine-readable, for driving this headlessly
})();
