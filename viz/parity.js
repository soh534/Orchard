// Parity harness — /?parity=1
//
// Proves each SERVER derivation (viz/derivations.py, served by /derive) reproduces the JS it
// replaces, BIT-EXACT, on IDENTICAL inputs. The inputs are the decoded dataset.bin universe
// slice (not data.js), so the only thing under test is the ported math — not the raw-data
// rounding path. This is the safety net every JS→Python port rides on ([[server-computes-client-renders]]):
// a port ships only when its parity check is green here.
//
// Each check: decode a /universe slice -> run the ACTUAL legacy JS fn on it -> fetch the server
// /derive result -> assert agreement to ~machine epsilon (null-pattern exact, values ≤ 1e-9).
(async function () {
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;right:10px;top:10px;z-index:99999;background:#0d0f12;border:1px solid #2b3138;" +
    "border-radius:8px;padding:10px 12px;font:12px/1.5 ui-monospace,monospace;color:#e6e6e6;max-width:640px;box-shadow:0 6px 24px #000a";
  box.innerHTML = '<div style="font-weight:600;margin-bottom:4px">parity: server derivations vs the JS they replace</div>';
  document.body.appendChild(box);
  const results = [];
  const log = (ok, name, note) => {
    results.push({ ok, name, note });
    const d = document.createElement("div");
    d.style.color = ok ? "#13c08a" : "#f0455a";
    d.innerHTML = (ok ? "✓ " : "✗ ") + name + (note ? ` <span style="color:#6b7480">— ${note}</span>` : "");
    box.appendChild(d);
    console.log((ok ? "PARITY PASS " : "PARITY FAIL ") + name + " — " + (note || ""));
  };

  // Decode the compact wire (/universe or /series) into INSTR-shaped objects with full-date-axis
  // arrays (null outside the window / universe) — the canonical raw decoder (reused by Phase C).
  function decodeWire(buf) {
    const dv = new DataView(buf), mlen = dv.getUint32(0, true);
    const man = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, mlen)));
    const base = 4 + mlen, N = man.dates.length, NULL = man.null, SC = man.scales, inst = {};
    for (const m of man.members) {
      const rec = { t: m.t, name: m.name, sector: m.sector, shares: m.shares, mcap: m.mcap, eps: m.eps, first: m.first, last: m.last };
      for (const fld of man.fields) {
        const o = m.off[fld], a = new Int32Array(buf, base + o[0], o[1]), full = new Array(N).fill(null), sc = SC[fld];
        for (let j = 0; j < o[1]; j++) { if (a[j] !== NULL) { full[m.first + j] = a[j] / sc; } }
        rec[fld] = full;
      }
      inst[m.t] = rec;
    }
    return { man, inst };
  }
  async function decodeURL(url) { return decodeWire(await fetch(url).then(r => r.arrayBuffer())); }

  // Compare {ticker: value|null} maps: null-pattern must match exactly, values within a RELATIVE
  // tolerance (floored at 1) so the check is scale-robust — marketcap (trillions) and return
  // (~1) are judged on the same footing. Bit-identical ports report maxRel 0.
  function compare(jsVals, pyVals, tol) {
    tol = tol || 1e-9;
    let nullMis = 0, valDiff = 0, maxRel = 0; const ex = [];
    const keys = new Set([...Object.keys(jsVals), ...Object.keys(pyVals)]);
    for (const k of keys) {
      const j = jsVals[k], p = pyVals[k], jn = (j == null), pn = (p == null);
      if (jn !== pn) { nullMis++; if (ex.length < 5) { ex.push(k + ":nullmis(js=" + j + ",py=" + p + ")"); } continue; }
      if (jn) { continue; }
      const rel = Math.abs(j - p) / Math.max(1, Math.abs(j), Math.abs(p));
      if (rel > maxRel) { maxRel = rel; }
      if (rel > tol) { valDiff++; if (ex.length < 5) { ex.push(k + ":" + j + "vs" + p); } }
    }
    return { n: keys.size, nullMis, valDiff, maxRel, ex };
  }

  // Faithful copy of renderRankPanel's per-name general-path row (viz/index.html ~6670-6740),
  // run on the decoded dataset.bin slice, to parity-check the server's rankrows derivation. Reuses
  // its own effortSeries copy (the app's moved to the server: indicators.EFFORT) + dates. spy = dataset.bin SPY (so it matches the server, not data.js).
  function effortSeries(arr, a, b) {                 // volume vs the MEDIAN of the prior 20 bars — the legacy JS, kept HERE as the oracle
    const out = new Array(arr.length).fill(null), buf = [];
    for (let t = 0; t <= b; t++) {
      const v = arr[t]; if (v == null) { continue; }
      if (buf.length >= 8 && t >= a) { const s = [...buf].sort((x, y) => x - y), m = s[Math.floor(s.length / 2)]; if (m > 0) { out[t] = v / m; } }
      buf.push(v); if (buf.length > 20) { buf.shift(); }
    }
    return out;
  }
  function jsRankRow(s, spy, a, i, W) {
    const pa = s.px[a], pb = s.px[i];
    if (pa == null || pb == null || pa <= 0) { return null; }
    let dv = 0, sv = 0, nv = 0, mfS = 0, mfV = 0; const imps = [];
    for (let t = a + 1; t <= i; t++) {
      const v = s.vol[t], c = s.px[t];
      if (v == null || v <= 0 || c == null) { continue; }
      const vw = (s.vw[t] != null) ? s.vw[t] : c;
      dv += vw * v; sv += v; nv++;
      const o = s.o[t];
      if (o != null && o > 0 && vw * v > 0) { imps.push(Math.abs(c / o - 1) / (vw * v)); }
      const hh = s.h[t], ll = s.l[t];
      if (hh != null && ll != null && hh > ll) { mfS += (((c - ll) - (hh - c)) / (hh - ll)) * v; mfV += v; }
    }
    if (!nv) { return null; }
    imps.sort((x, y) => x - y);
    const impact = imps.length >= 3 ? imps[Math.floor(imps.length / 2)] * 1e6 : null;
    const spikeOf = dollar => {
      const x = dollar ? dv / nv : sv / nv, t0 = Math.max(0, a - 250 - W + 1), m = a - t0 + 1;
      if (m < W + 30) { return null; }
      const cs = new Float64Array(m + 1), ck = new Int32Array(m + 1);
      for (let t = t0; t <= a; t++) {
        const v = s.vol[t], c = s.px[t], good = v != null && v > 0 && c != null;
        cs[t - t0 + 1] = cs[t - t0] + (good ? (dollar ? ((s.vw[t] != null) ? s.vw[t] : c) * v : v) : 0);
        ck[t - t0 + 1] = ck[t - t0] + (good ? 1 : 0);
      }
      const pool = [];
      for (let e = W; e <= m; e++) { if (ck[e] - ck[e - W] === W) { pool.push((cs[e] - cs[e - W]) / W); } }
      if (pool.length < 30) { return null; }
      pool.sort((p, q) => p - q);
      const med = pool[pool.length >> 1]; let below = 0; for (const y of pool) { if (y <= x) { below++; } }
      return { pct: below / pool.length * 100, ratio: med > 0 ? x / med : null };
    };
    const shiftVal = sp => sp ? sp.pct + Math.min(sp.ratio || 0, 999) / 1e5 : null;
    const peakOf = arr => {
      const eff = effortSeries(arr, a + 1, i); let pk = null, pkT = null;
      for (let t = a + 1; t <= i; t++) { if (eff[t] != null && (pk == null || eff[t] > pk)) { pk = eff[t]; pkT = t; } }
      return pk == null ? null : { r: pk, d: dates[pkT].slice(5), v: arr[pkT] };
    };
    const dser = s.vol.map((x, k) => x == null ? null : x * ((s.vw[k] != null) ? s.vw[k] : (s.px[k] != null ? s.px[k] : 0)));
    let dnS = 0, dnN = 0, upS = 0, upN = 0;
    for (let t = a + 1; t <= i; t++) {
      const sp0 = spy[t - 1], sp1 = spy[t], p0 = s.px[t - 1], p1 = s.px[t];
      if (sp0 == null || sp1 == null || p0 == null || p1 == null || sp0 <= 0 || p0 <= 0) { continue; }
      const sr = sp1 / sp0 - 1, ex = (p1 / p0 - 1) - sr;
      if (sr <= -0.005) { dnS += ex; dnN++; } else if (sr >= 0.005) { upS += ex; upN++; }
    }
    return {
      ret: pb / pa - 1, dvol: dv / nv, vol: sv / nv, impact,
      depth: (impact != null && impact > 0) ? 1 / impact : null, cmf: mfV > 0 ? mfS / mfV : null,
      rsred: dnN >= 3 ? dnS / dnN : null, rsup: upN >= 3 ? upS / upN : null,
      dshift: shiftVal(spikeOf(true)), vshift: shiftVal(spikeOf(false)),
      dsurge: peakOf(dser), vsurge: peakOf(s.vol),
    };
  }

  // ---- checks (one per ported derivation) --------------------------------------------------
  // Each: run the ACTUAL METRICS.<name>.fn on the decoded dataset.bin slice, compare to /derive.
  const CASES = [
    { name: "return", cursors: [[2165, 126], [2165, 21], [1500, 252]] },
    { name: "marketcap", cursors: [[2165, 126], [1000, 126]] },   // winFree — w irrelevant, cursor varies
    { name: "price", cursors: [[2165, 126], [500, 21]] },         // winFree
    { name: "dollarvol", cursors: [[2165, 126], [2165, 21], [1500, 252]] },
    { name: "cmf", cursors: [[2165, 126], [2165, 21], [1500, 252]] },
    { name: "netflow", cursors: [[2165, 126], [1500, 252]] },
    { name: "rsdown", cursors: [[2165, 126], [2165, 252], [1500, 252]] },
    { name: "rsrsp", cursors: [[2165, 126], [2165, 21], [1500, 252]] },
    { name: "pe", cursors: [[2165, 0], [1000, 0]] },              // cross-sectional; winFree (cursor i only)
    { name: "rscrowd", cursors: [[2165, 126], [1500, 252]] },     // the crowd/correlation engine
  ];
  try {
    const set = "sp500";
    const { inst } = await decodeURL("/universe?set=" + set);      // one decode reused across metrics/cursors
    // flow metrics need s.mfm — the harness reconstructs it (same formula) to feed the legacy JS fn;
    // the SERVER derives mfm independently from the same raw h/l/px, so agreement proves the port.
    const mfmOf = s => s.h.map((h, k) => { const l = s.l[k], c = s.px[k]; return (h != null && l != null && c != null && h > l) ? ((c - l) - (h - c)) / (h - l) : null; });
    const withMfm = {}; for (const t in inst) { withMfm[t] = Object.assign({}, inst[t], { mfm: mfmOf(inst[t]) }); }
    // benchmarks: feed the JS the dataset.bin SPY/RSP (not data.js's differently-rounded copies) so
    // benchmark-relative metrics stay bit-exact vs the server. INSTR/D are mutated then restored.
    const bench = (await decodeURL("/series?tickers=SPY,RSP")).inst;
    const spyPx = (bench.SPY || {}).px || null, rspPx = (bench.RSP || {}).px || null;

    for (const c of CASES) {
      for (const [I, W] of c.cursors) {
        if (c.name === "pe") {                                     // cross-sectional: value via the real JS fn; color via a decoded-slice reimplementation of _peSecMed (colorFn is bound to the global `stocks`)
          const bySec = {};
          for (const t in inst) { const s = inst[t]; if (!(s.eps > 0)) { continue; } const p = s.px[I]; if (p == null || p <= 0) { continue; } (bySec[s.sector] = bySec[s.sector] || []).push(p / s.eps); }
          const med = {}; for (const k in bySec) { const a = bySec[k].slice().sort((x, y) => x - y); if (a.length >= 5) { med[k] = a[a.length >> 1]; } }
          const jsV = {}, jsC = {};
          for (const t in inst) { const s = inst[t], p = s.px[I];
            jsV[t] = METRICS.pe.fn(s, I, W);
            jsC[t] = (s.eps > 0 && p != null && med[s.sector] > 0) ? Math.log2((p / s.eps) / med[s.sector]) : null; }
          const py = (await fetch(`/derive?name=pe&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
          const pyV = {}, pyC = {}; for (const t in py) { const o = py[t]; pyV[t] = o ? o.v : null; pyC[t] = o ? o.c : null; }
          const rv = compare(jsV, pyV), rc = compare(jsC, pyC);
          log(rv.nullMis === 0 && rv.valDiff === 0, `pe:value (${set} i=${I})`, `${rv.n} · nullMis ${rv.nullMis} · valDiff ${rv.valDiff} · maxRel ${rv.maxRel.toExponential(1)}`);
          log(rc.nullMis === 0 && rc.valDiff === 0, `pe:color (${set} i=${I})`, `${rc.n} · nullMis ${rc.nullMis} · valDiff ${rc.valDiff} · maxRel ${rc.maxRel.toExponential(1)}`);
          continue;
        }
        if (c.name === "rscrowd") {                               // run the ACTUAL crowd engine on dataset.bin px: swap each stock's px to the decoded slice (INSTR shares the objects), clear the ego/crowd caches, run, restore
          const saved = {};
          for (const s of stocks) { saved[s.t] = s.px; if (inst[s.t]) { s.px = inst[s.t].px; } }
          for (const k in _egoCache) { delete _egoCache[k]; } _rsCrowdCache.key = "";
          const jv = {}; for (const t in inst) { jv[t] = METRICS.rscrowd.fn(inst[t], I, W); }
          for (const s of stocks) { s.px = saved[s.t]; }
          for (const k in _egoCache) { delete _egoCache[k]; } _rsCrowdCache.key = "";
          const py2 = (await fetch(`/derive?name=rscrowd&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
          const r2 = compare(jv, py2);
          log(r2.nullMis === 0 && r2.valDiff === 0, `rscrowd (${set} i=${I} w=${W})`,
            `${r2.n} names · nullMis ${r2.nullMis} · valDiff ${r2.valDiff} · maxRel ${r2.maxRel.toExponential(1)}`);
          continue;
        }
        const src = (c.name === "cmf" || c.name === "netflow") ? withMfm : inst;
        let savedSpy, savedRsp;
        if (c.name === "rsdown") { savedSpy = D.spy; D.spy = spyPx; }
        if (c.name === "rsrsp") { savedRsp = INSTR.RSP; INSTR.RSP = { px: rspPx }; }
        const jsVals = {}; for (const t in src) { jsVals[t] = METRICS[c.name].fn(src[t], I, W); }
        if (c.name === "rsdown") { D.spy = savedSpy; }
        if (c.name === "rsrsp") { INSTR.RSP = savedRsp; }
        const py = (await fetch(`/derive?name=${c.name}&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
        const r = compare(jsVals, py);
        log(r.nullMis === 0 && r.valDiff === 0, `${c.name} (${set} i=${I} w=${W})`,
          `${r.n} names · nullMis ${r.nullMis} · valDiff ${r.valDiff} · maxRel ${r.maxRel.toExponential(1)}`);
      }
    }
    // rank/List panel: server rankrows vs the faithful JS copy on the decoded slice, field by field
    {
      const I = 2165, W = 21, a = Math.max(0, I - W);
      const jsRows = {}; for (const t in inst) { jsRows[t] = jsRankRow(inst[t], spyPx, a, I, W); }
      const py = (await fetch(`/derive?name=rankrows&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
      for (const f of ["ret", "dvol", "vol", "impact", "depth", "cmf", "rsred", "rsup", "dshift", "vshift"]) {
        const jv = {}, pv = {};
        for (const t in inst) { jv[t] = jsRows[t] ? jsRows[t][f] : null; pv[t] = py[t] ? py[t][f] : null; }
        const r = compare(jv, pv);
        log(r.nullMis === 0 && r.valDiff === 0, `rank:${f} (i=${I} w=${W})`, `${r.n} · nullMis ${r.nullMis} · valDiff ${r.valDiff} · maxRel ${r.maxRel.toExponential(1)}`);
      }
      for (const f of ["dsurge", "vsurge"]) {                  // surge returns {r,d,v}; compare the peak ratio r
        const jv = {}, pv = {};
        for (const t in inst) { jv[t] = (jsRows[t] && jsRows[t][f]) ? jsRows[t][f].r : null; pv[t] = (py[t] && py[t][f]) ? py[t][f].r : null; }
        const r = compare(jv, pv);
        log(r.nullMis === 0 && r.valDiff === 0, `rank:${f}.r (i=${I} w=${W})`, `${r.n} · nullMis ${r.nullMis} · valDiff ${r.valDiff} · maxRel ${r.maxRel.toExponential(1)}`);
      }
    }
    // THE STRATEGY ENGINE (L3): the page's own backtest()/ledger() (the legacy JS, on INSTR) vs /backtest
    // (viz/engine.py on the same universe slice) — equity curve, held[], legs, ledger events + pnl,
    // reconciliation residual, drawdown tracks. Knobs are set through the same DOM the JS reads.
    if (typeof backtest === "function" && typeof ledger === "function") {
      const N = dates.length;
      const cases = [
        ["sp500bh", 21, 0, N - 1, {}], ["topcap", 21, 0, N - 1, {}], ["topret", 21, 0, N - 1, {}], ["topret", 63, 300, 1900, { exitStop: "a2", exitTime: "10", exitCool: "3" }],
        ["netflow", 21, 0, N - 1, {}], ["netflowMacd", 21, 0, N - 1, {}], ["netflowOsc", 21, 0, N - 1, {}], ["flowMacdRate", 63, 0, N - 1, {}],
        ["breakoutReplay", 21, 0, N - 1, {}], ["dvolGreenReplay", 21, 0, N - 1, {}], ["emaTrend", 21, 0, N - 1, {}], ["emaTrend", 63, 500, N - 1, { momN: "10", momVol: false }], ["xover", 21, 0, N - 1, {}],
        ["swtrailAll", 21, 0, N - 1, {}], ["wildLeader", 21, 0, N - 1, {}], ["wildPlain", 21, 0, N - 1, {}], ["wildLadder", 21, 0, N - 1, {}], ["wildLadder10", 21, 0, N - 1, {}], ["wildStop", 21, 0, N - 1, {}], ["wildStop", 21, 400, 1800, {}], ["leaderPair", 21, 0, N - 1, {}],
      ];
      if (typeof _wildCoreEnsure === "function") {         // the JS wild core grinds asynchronously (~40s+ of crowd correlations): wait for it once, so the wild cases run against the finished JS
        _wildCoreEnsure();
        const t0w = performance.now();
        while (_wildCore.state !== "done" && performance.now() - t0w < 240000) { await new Promise(r => setTimeout(r, 500)); }
        log(_wildCore.state === "done", "engine: JS wild core ready", _wildCore.done + "/" + _wildCore.total + " names · " + ((performance.now() - t0w) / 1000).toFixed(0) + "s");
      }
      const dom = { strategy: $("strategy").value, momN: $("momN").value, momVol: $("momVol").checked, exitStop: $("exitStop").value, exitTime: $("exitTime").value, exitCool: $("exitCool").value, bktStart: $("bktStart").value, bktEnd: $("bktEnd").value };
      const arrEq = (x, y, tol) => { if (!x || !y || x.length !== y.length) { return { ok: false, why: "len " + (x && x.length) + " vs " + (y && y.length) }; } let mx = 0; for (let i = 0; i < x.length; i++) { const jn = x[i] == null, pn = y[i] == null; if (jn !== pn) { return { ok: false, why: "null@" + i + " js=" + x[i] + " py=" + y[i] }; } if (jn) { continue; } const r = Math.abs(x[i] - y[i]) / Math.max(1, Math.abs(x[i]), Math.abs(y[i])); if (r > mx) { mx = r; } if (r > tol) { return { ok: false, why: "@" + i + " js=" + x[i] + " py=" + y[i] }; } } return { ok: true, mx }; };
      const heldEq = (hj, hp) => { for (let i = 0; i < hj.length; i++) { const a = hj[i], b = hp[i]; if (typeof a === "string" || a == null) { if (a !== b) { return "held@" + i + " js=" + JSON.stringify(a) + " py=" + JSON.stringify(b); } continue; } if (typeof b !== "object" || !b) { return "held@" + i + " py not a basket"; } const ka = Object.keys(a), kb = Object.keys(b); if (ka.length !== kb.length) { return "held@" + i + " size " + ka.length + " vs " + kb.length; } for (const k of ka) { if (!(k in b) || Math.abs(a[k] - b[k]) > 1e-12 * Math.max(1, Math.abs(a[k]))) { return "held@" + i + " " + k + " js=" + a[k] + " py=" + b[k]; } } } return null; };
      const legEq = (lj, lp) => { if (lj.length !== lp.length) { return "legs " + lj.length + " vs " + lp.length; } for (let k = 0; k < lj.length; k++) { const A = lj[k], B = lp[k]; for (const f of ["ticker", "inIdx", "inDate", "outIdx", "outDate", "open", "stopped", "carried"]) { const av = A[f] === undefined ? (f === "carried" || f === "stopped" ? false : undefined) : A[f], bv = B[f] === undefined ? (f === "carried" || f === "stopped" ? false : undefined) : B[f]; if (av !== bv && !(av == null && bv == null)) { return "leg " + k + " " + f + " js=" + av + " py=" + bv; } } for (const f of ["inPrice", "outPrice", "ret"]) { const av = A[f], bv = B[f]; if ((av == null) !== (bv == null)) { return "leg " + k + " " + f + " js=" + av + " py=" + bv; } if (av != null && Math.abs(av - bv) > 1e-9 * Math.max(1, Math.abs(av))) { return "leg " + k + " " + f + " js=" + av + " py=" + bv; } } } return null; };
      try {
        for (const [sk, W, a, b, knobs] of cases) {
          const kn = Object.assign({ momN: "20", momVol: true, exitStop: "", exitTime: "0", exitCool: "0" }, knobs);
          $("momN").value = kn.momN; $("momVol").checked = kn.momVol; $("exitStop").value = kn.exitStop; $("exitTime").value = kn.exitTime; $("exitCool").value = kn.exitCool;
          _btKey = ""; _decKey = ""; _ledKey = ""; _checkKey = "";
          $("bktStart").value = a; $("bktEnd").value = b;   // checkStrategy counts inside the tested window it reads from these
          const t0 = performance.now();
          const bt = backtest(sk, W, a, b), led = ledger(bt), chk = (typeof checkStrategy === "function") ? checkStrategy(sk, W) : null;
          const tj = performance.now() - t0;
          const url = `/backtest?strategy=${sk}&W=${W}&a=${a}&b=${b}&momN=${kn.momN}&momVol=${kn.momVol ? 1 : 0}&exitStop=${kn.exitStop}&exitTime=${kn.exitTime}&exitCool=${kn.exitCool}`;
          const t1 = performance.now();
          const py = await fetch(url).then(r => r.json());
          const tp = performance.now() - t1;
          if (py.error) { log(false, `engine:${sk} W${W} [${a},${b}]`, py.error); continue; }
          const P = py.bt, L = py.ledger;
          const e1 = arrEq(bt.eq, P.eq, 1e-12), e2 = arrEq(bt.spyEq, P.spyEq, 1e-12);
          const h = heldEq(bt.held, P.held), lg = legEq(bt.legs, P.legs);
          const pn = arrEq(Array.from(led.pnl), L.pnl, 1e-9);
          const evOk = led.ev.length === L.ev.length && led.ev.every((e, k) => e.idx === L.ev[k].idx && e.kind === L.ev[k].kind && e.tk === L.ev[k].tk && (e.leg == null || e.leg === L.ev[k].leg));
          const dd1 = bt.dd["1y"], dd2 = P.dd["1y"], ddOk = arrEq(dd1.val, dd2.val, 1e-12).ok && arrEq(dd1.pk, dd2.pk, 0).ok;
          const ex = JSON.stringify(bt.exit || null) === JSON.stringify(P.exit || null);
          const resid = Math.abs(led.resid - L.resid) <= 1e-9 * Math.max(1, Math.abs(led.resid));
          const ckOk = !chk || !py.check || ["has", "heldDays", "viol", "trades", "oneDay"].every(f => chk[f] === py.check[f]);
          const ok = e1.ok && e2.ok && !h && !lg && pn.ok && evOk && ddOk && ex && resid && bt.PF === P.PF && ckOk;
          log(ok, `engine:${sk} W${W} [${a},${b}]${Object.keys(knobs).length ? " " + JSON.stringify(knobs) : ""}`,
              ok ? `eq[b] ${bt.eq[b].toFixed(4)} · ${bt.legs.length} legs · resid ${led.resid.toExponential(1)} · maxRel eq ${e1.mx.toExponential(1)} · js ${tj.toFixed(0)}ms py ${tp.toFixed(0)}ms`
                 : [e1.ok ? "" : "eq " + e1.why, e2.ok ? "" : "spyEq " + e2.why, h || "", lg || "", pn.ok ? "" : "pnl " + pn.why, evOk ? "" : "ev order/count", ddOk ? "" : "dd", ex ? "" : "exit", resid ? "" : "resid " + led.resid + " vs " + L.resid, bt.PF === P.PF ? "" : "PF", ckOk ? "" : "check js=" + JSON.stringify(chk) + " py=" + JSON.stringify(py.check)].filter(Boolean).join(" · ").slice(0, 300));
        }
      } finally {
        $("strategy").value = dom.strategy; $("momN").value = dom.momN; $("momVol").checked = dom.momVol; $("exitStop").value = dom.exitStop; $("exitTime").value = dom.exitTime; $("exitCool").value = dom.exitCool; $("bktStart").value = dom.bktStart; $("bktEnd").value = dom.bktEnd;
        _btKey = ""; _decKey = ""; _ledKey = ""; _checkKey = "";
      }
    }
  } catch (e) {
    log(false, "harness", String(e && e.message || e).slice(0, 120));
  }

  const pass = results.filter(r => r.ok).length;
  box.insertBefore(Object.assign(document.createElement("div"),
    { style: "margin-top:6px;font-weight:600;color:" + (pass === results.length ? "#13c08a" : "#f0455a"),
      textContent: `${pass}/${results.length} parity checks passed` }), null);
  window._parity = { passed: pass, total: results.length, results };
})();
