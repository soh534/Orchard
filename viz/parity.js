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
      const rec = { t: m.t, name: m.name, sector: m.sector, type: m.type, shares: m.shares, mcap: m.mcap, eps: m.eps, first: m.first, last: m.last };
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

  // ---- the List's other screens: the LEGACY browser loops (renderRankPanel, index.html — ported to
  // viz/derivations.py 2026-08-17), kept HERE verbatim as oracles over the decoded dataset records ----
  const TIERS = { nano: [0, 50e6], micro: [50e6, 300e6], small: [300e6, 2e9], large: [2e9, Infinity] };
  function jsRedDays(spy, a, i) {                    // the rsred gate's SPY-down-day count (was counted client-side from D.spy)
    let red = 0;
    for (let t = a + 1; t <= i; t++) { if (spy[t - 1] > 0 && spy[t] != null && spy[t] / spy[t - 1] - 1 <= -0.005) { red++; } }
    return red;
  }
  function jsMarketRow(s, a, i, tier) {              // the whole-market / cap-tier row for ONE record: the cursor day's bar (r.c, r.v in M shares, r.vw), the window-start close (base.get), ≥$2, ≥$2M/day, cap = shares × price (CS/ADRC) in the tier band
    const c0 = s.px[a], c = s.px[i], v = s.vol[i], vw = s.vw[i];
    if (!c0 || !c || c < 2 || !v || !vw) { return null; }      // needs both endpoints; sub-$2 shells out
    const dv = v * vw;
    if (dv < 2) { return null; }                                // < $2M/day traded = pump-and-dump territory, not a signal
    if (tier) {
      if (!(s.type === "CS" || s.type === "ADRC")) { return null; }
      if (!s.shares) { return null; }
      const mc = s.shares * c, [lo, hi] = TIERS[tier];
      if (mc < lo || mc >= hi) { return null; }
    }
    const ret = c / c0 - 1;
    return { ret, dvol: dv, volD: v, impact: Math.abs(ret) / dv * 1e6, depth: Math.abs(ret) > 1e-4 ? dv / Math.abs(ret) / 1e6 : null };
  }
  function wilderRSI(cl, n) {                        // standard Wilder RSI over a chronological close series -> the LAST value (null if too short) — the app's old helper
    if (cl.length < n + 1) { return null; }
    let g = 0, l = 0;
    for (let k = 1; k <= n; k++) { const d = cl[k] - cl[k - 1]; if (d >= 0) { g += d; } else { l -= d; } }
    g /= n; l /= n;
    for (let k = n + 1; k < cl.length; k++) { const d = cl[k] - cl[k - 1]; g = (g * (n - 1) + Math.max(0, d)) / n; l = (l * (n - 1) + Math.max(0, -d)) / n; }
    return l === 0 ? 100 : 100 - 100 / (1 + g / l);
  }
  function jsLemaRow(s, i, a, MAN, weekly, noRSI, monthly) {   // the near-long-EMA screen for ONE name -> {dist, rsi, dvol, ret} | null (not qualifying) | "short" | "failed"; monthly = [{d:"YYYY-MM", c}] (the MONTHLY cache) for the monthly variant
    if (!s || !s.px || s.px[i] == null || s.px[i] <= 0) { return undefined; }   // not scanned
    let closes = null;
    const curMonth = dates[i].slice(0, 7);
    if (weekly) {                                    // weekly closes from the daily series up to the slider date (Monday-aligned weeks; the current week's value = px[i])
      const wkC = [], wkId = [];
      for (let k = 0; k <= i; k++) { if (s.px[k] == null) { continue; } const w = Math.floor((Date.parse(dates[k]) / 86400e3 + 3) / 7); if (wkId[wkId.length - 1] === w) { wkC[wkC.length - 1] = s.px[k]; } else { wkId.push(w); wkC.push(s.px[k]); } }
      if (wkC.length < MAN) { return "short"; }
      closes = wkC;
    } else {
      if (!monthly) { return "failed"; }
      const hist = monthly.filter(r => r.d < curMonth).map(r => r.c);
      if (hist.length < MAN - 1) { return "short"; }
      closes = hist.concat([s.px[i]]);              // current month = the slider date's own price
    }
    const alpha = 2 / (MAN + 1);                     // EMA: SMA seed of the first MAN closes, then the exponential recursion forward to the slider date
    let ma = 0; for (let k = 0; k < MAN; k++) { ma += closes[k]; } ma /= MAN;
    for (let k = MAN; k < closes.length; k++) { ma = alpha * closes[k] + (1 - alpha) * ma; }
    const dcl = []; for (let k = Math.max(0, i - 400); k <= i; k++) { if (s.px[k] != null) { dcl.push(s.px[k]); } }
    const rsi = dcl.length > 15 ? wilderRSI(dcl, 14) : null;
    const dist = s.px[i] / ma - 1;
    if (Math.abs(dist) > 0.05) { return null; }
    if (!noRSI && (rsi == null || rsi >= 30)) { return null; }
    let dv = 0, nv = 0;
    for (let t2 = Math.max(1, i - 20); t2 <= i; t2++) { const v = s.vol && s.vol[t2], c = s.px[t2]; if (v != null && c != null) { dv += ((s.vw && s.vw[t2] != null) ? s.vw[t2] : c) * v; nv++; } }
    return { dist, rsi, dvol: nv ? dv / nv : 0, ret: s.px[a] > 0 ? s.px[i] / s.px[a] - 1 : 0 };
  }
  function jsOffexRow(s, a, i, flowMap) {           // off-exchange share for ONE name over (a,i]: Σ max(0, daily − lit) ÷ Σ daily; flowMap = Map(date -> [mfv, litVol]) from /cmfflow (the per-session 1-minute sums)
    if (!s || !s.px || !s.vol || s.px[i] == null || s.px[a] == null || s.px[a] <= 0) { return null; }
    let offEx = 0, tot = 0, dv = 0, nv = 0;
    for (let t = a + 1; t <= i; t++) {
      const v = s.vol[t]; if (v == null || v <= 0 || s.px[t] == null) { continue; }
      const dsh = v * 1e6, vw = (s.vw && s.vw[t] != null) ? s.vw[t] : s.px[t];
      tot += dsh; dv += vw * v; nv++;
      const f = flowMap.get(dates[t]); if (f) { offEx += Math.max(0, dsh - f[1]); }
    }
    if (tot <= 0 || !nv) { return null; }
    return { offex: offEx / tot, dvol: dv / nv, ret: s.px[i] / s.px[a] - 1 };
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
    // rank/List: the RS·red-days gate — the served SPY-down-day count vs the legacy client count on the dataset SPY
    for (const [I, W] of [[2165, 21], [2165, 5], [1500, 63]]) {
      const py = await fetch(`/derive?name=rankrows&set=${set}&i=${I}&w=${W}`).then(r => r.json());
      const jr = jsRedDays(spyPx, Math.max(0, I - W), I);
      log(py.red === jr, `rank:red (i=${I} w=${W})`, `served ${py.red} · js ${jr}`);
    }
    // rank/List: WHOLE-MARKET / CAP-TIER rows (marketrows) vs the legacy loop. Two feeds of identical raw records:
    // (1) the decoded S&P slice — every name the slice can JUDGE (both window-end closes present under the mask)
    //     must agree on presence AND on ret/dvol/volD/impact/depth; (2) a sample of served market + tier names
    //     (mostly non-S&P) re-read raw through /series (unmasked, as the server reads them) — the tier bands
    //     (shares × price, CS/ADRC) and the ≥$2 / ≥$2M/day filters checked on names that actually exercise them.
    {
      const I = 2165, W = 21, a = Math.max(0, I - W);
      const served = {};
      for (const tier of [null, "nano", "micro", "small", "large"]) {
        served[tier || "market"] = await fetch(`/derive?name=marketrows&i=${I}&w=${W}` + (tier ? `&tier=${tier}` : "")).then(r => r.json());
      }
      const FIELDS = ["ret", "dvol", "volD", "impact", "depth"];
      const check = (label, recs, tier) => {         // recs: {ticker: decoded record}; judged = both endpoint closes present in the record
        const rows = new Map(served[tier || "market"].rows.map(r => [r.t, r]));
        let judged = 0, presMis = 0, valDiff = 0, maxRel = 0, nRows = 0; const ex = [];
        for (const t in recs) {
          const s = recs[t];
          if (s.px[a] == null || s.px[I] == null) { continue; }
          judged++;
          const j = jsMarketRow(s, a, I, tier), p = rows.get(t) || null;
          if (!j !== !p) { presMis++; if (ex.length < 5) { ex.push(t + (j ? ":js-only" : ":served-only")); } continue; }
          if (!j) { continue; }
          nRows++;
          for (const f of FIELDS) {
            const jn = j[f] == null, pn = p[f] == null;
            if (jn !== pn) { valDiff++; if (ex.length < 5) { ex.push(t + "." + f + ":nullmis"); } continue; }
            if (jn) { continue; }
            const rel = Math.abs(j[f] - p[f]) / Math.max(1, Math.abs(j[f]), Math.abs(p[f]));
            if (rel > maxRel) { maxRel = rel; }
            if (rel > 1e-9) { valDiff++; if (ex.length < 5) { ex.push(t + "." + f + ":" + j[f] + "vs" + p[f]); } }
          }
        }
        log(presMis === 0 && valDiff === 0, `market:${tier || "all"} ${label} (i=${I} w=${W})`, `${judged} judged · ${nRows} rows · presMis ${presMis} · valDiff ${valDiff} · maxRel ${maxRel.toExponential(1)}` + (ex.length ? " · " + ex.join(" ") : "") + ` · served ${served[tier || "market"].n}`);
      };
      for (const tier of [null, "nano", "micro", "small", "large"]) { check("S&P slice", inst, tier); }
      const pick = (rows, n) => { const out = []; for (let k = 0; k < rows.length && out.length < n; k += Math.max(1, Math.floor(rows.length / n))) { if (!inst[rows[k].t]) { out.push(rows[k].t); } } return out; };
      const sample = [...new Set([...pick(served.market.rows, 12), ...pick(served.nano.rows, 8), ...pick(served.micro.rows, 8), ...pick(served.small.rows, 8), ...pick(served.large.rows, 8)])];
      const raw = (await decodeURL("/series?tickers=" + sample.map(encodeURIComponent).join(","))).inst;
      for (const tier of [null, "nano", "micro", "small", "large"]) { check(`/series sample ×${Object.keys(raw).length}`, raw, tier); }
    }
    // rank/List: NEAR-LONG-EMA screens (lemarows) vs the legacy loop on the decoded S&P slice — all six variants;
    // the monthly variant's history read through /monthly (the same MONTHLY cache the server computes from)
    for (const I of [2165, 1122]) {                    // the live edge (a bull tape: the oversold variants are empty) and the June-2022 selloff (dozens of names sit on their long lines, oversold)
      const W = 21, a = Math.max(0, I - W);
      const monthly = (await fetch("/monthly?tickers=" + Object.keys(inst).map(encodeURIComponent).join(",")).then(r => r.json())).m || {};
      for (const base of ["lema200w", "lema100w", "lema200m"]) {
        for (const noRSI of [false, true]) {
          const MAN = base === "lema100w" ? 100 : 200, weekly = base !== "lema200m";
          const py = await fetch(`/derive?name=lemarows&set=${set}&i=${I}&w=${W}&base=${base}&rsi=${noRSI ? 0 : 1}`).then(r => r.json());
          const rows = new Map((py.rows || []).map(r => [r.t, r]));
          let scanned = 0, short = 0, failed = 0;
          const jv = {}, pv = {}, jd = {}, pd = {}, jr = {}, pr = {};
          for (const t in inst) {
            const j = jsLemaRow(inst[t], I, a, MAN, weekly, noRSI, weekly ? null : monthly[t]);
            if (j === undefined) { continue; }
            scanned++;
            if (j === "short") { short++; continue; }
            if (j === "failed") { failed++; continue; }
            const p = rows.get(t) || null;
            jv[t] = j ? (noRSI ? j.dist : j.rsi) : null; pv[t] = p ? (noRSI ? p.dist : p.rsi) : null;
            jd[t] = j ? j.dvol : null; pd[t] = p ? p.dvol : null;
            jr[t] = j ? j.ret : null; pr[t] = p ? p.ret : null;
          }
          const r1 = compare(jv, pv), r2 = compare(jd, pd), r3 = compare(jr, pr);
          const counts = scanned === py.scanned && short === py.short && failed === py.failed;
          log(r1.nullMis === 0 && r1.valDiff === 0 && r2.valDiff === 0 && r3.valDiff === 0 && counts, `lema:${base}${noRSI ? " MA-only" : " oversold"} (i=${I})`,
            `${rows.size} rows · value nullMis ${r1.nullMis} valDiff ${r1.valDiff} maxRel ${r1.maxRel.toExponential(1)} · dvol/ret diff ${r2.valDiff}/${r3.valDiff} · scanned/short/failed ${scanned}/${short}/${failed} vs ${py.scanned}/${py.short}/${py.failed}` + (r1.ex.length ? " · " + r1.ex.join(" ") : ""));
        }
      }
    }
    // rank/List: OFF-EXCHANGE share (offexrows) vs the legacy loop on a fixed names pool — raw records through
    // /series (unmasked, as the server's names pool reads them), lit minute volume through /cmfflow (the same
    // session_flow the server sums). A small pool: a cold name is a real minute fetch, warm ones are cache reads.
    {
      const I = 2165, W = 21, a = Math.max(0, I - W);
      const NAMES = ["AAPL", "MSFT", "NVDA", "AMD", "TSLA", "RKLB"];
      const py = await fetch(`/derive?name=offexrows&names=${NAMES.join(",")}&i=${I}&w=${W}`).then(r => r.json());
      const raw = (await decodeURL("/series?tickers=" + NAMES.join(","))).inst;
      const rows = new Map((py.rows || []).map(r => [r.t, r]));
      const jo = {}, po = {}, jd = {}, pd = {}, jr = {}, pr = {};
      for (const t of NAMES) {
        const fl = await fetch(`/cmfflow?ticker=${t}&start=${dates[a]}&end=${dates[I]}&eth=0`).then(r => r.json());
        const m = new Map(); for (const row of (fl.flow || [])) { m.set(row.d, [row.mfv, row.vol]); }
        const j = raw[t] ? jsOffexRow(raw[t], a, I, m) : null, p = rows.get(t) || null;
        jo[t] = j ? j.offex : null; po[t] = p ? p.offex : null;
        jd[t] = j ? j.dvol : null; pd[t] = p ? p.dvol : null;
        jr[t] = j ? j.ret : null; pr[t] = p ? p.ret : null;
      }
      const r1 = compare(jo, po), r2 = compare(jd, pd), r3 = compare(jr, pr);
      log(r1.nullMis === 0 && r1.valDiff === 0 && r2.valDiff === 0 && r3.valDiff === 0, `offex:names ×${NAMES.length} (i=${I} w=${W})`,
        `${rows.size} rows · offex nullMis ${r1.nullMis} valDiff ${r1.valDiff} maxRel ${r1.maxRel.toExponential(1)} · dvol/ret diff ${r2.valDiff}/${r3.valDiff}` + (r1.ex.length ? " · " + r1.ex.join(" ") : ""));
    }
    // rank/List: OFF-EXCHANGE on a CAP TIER (offexrows&tier=) — the pool is new-by-design (the tier's top-150 market
    // rows by cursor-day $vol), so it is pinned by construction: served n == min(150, marketrows(tier).n), every served
    // ticker ∈ marketrows(tier), and the served set IS the top-150 by dvol; the shared row math is then checked on a
    // sample of those tier names raw (/series + /cmfflow) through the same jsOffexRow oracle.
    {
      const I = 2165, W = 21, a = Math.max(0, I - W), TIER = "large", TOPN = 150;
      const mk = await fetch(`/derive?name=marketrows&i=${I}&w=${W}&tier=${TIER}`).then(r => r.json());
      const py = await fetch(`/derive?name=offexrows&tier=${TIER}&i=${I}&w=${W}`).then(r => r.json());
      const top = new Set(mk.rows.slice().sort((x, y) => y.dvol - x.dvol).slice(0, TOPN).map(r => r.t));
      const rows = new Map((py.rows || []).map(r => [r.t, r]));
      const notTop = [...rows.keys()].filter(t => !top.has(t));
      const nOK = py.n === Math.min(TOPN, mk.n);
      log(nOK && notTop.length === 0, `offex:tier ${TIER} pool (i=${I} w=${W})`, `served n ${py.n} vs min(150, ${mk.n}) · ${rows.size} rows · not-in-top-150: ${notTop.length}` + (notTop.length ? " " + notTop.slice(0, 5).join(" ") : ""));
      const sample = [...rows.keys()].filter((t, k) => k % Math.max(1, Math.floor(rows.size / 12)) === 0).slice(0, 12);
      const raw = sample.length ? (await decodeURL("/series?tickers=" + sample.map(encodeURIComponent).join(","))).inst : {};
      const jo = {}, po = {}, jd = {}, pd = {}, jr = {}, pr = {};
      for (const t of sample) {
        const fl = await fetch(`/cmfflow?ticker=${encodeURIComponent(t)}&start=${dates[a]}&end=${dates[I]}&eth=0`).then(r => r.json());
        const m = new Map(); for (const row of (fl.flow || [])) { m.set(row.d, [row.mfv, row.vol]); }
        const j = raw[t] ? jsOffexRow(raw[t], a, I, m) : null, p = rows.get(t) || null;
        jo[t] = j ? j.offex : null; po[t] = p ? p.offex : null;
        jd[t] = j ? j.dvol : null; pd[t] = p ? p.dvol : null;
        jr[t] = j ? j.ret : null; pr[t] = p ? p.ret : null;
      }
      const r1 = compare(jo, po), r2 = compare(jd, pd), r3 = compare(jr, pr);
      log(sample.length > 0 && r1.nullMis === 0 && r1.valDiff === 0 && r2.valDiff === 0 && r3.valDiff === 0, `offex:tier ${TIER} rows ×${sample.length} (i=${I} w=${W})`,
        `offex nullMis ${r1.nullMis} valDiff ${r1.valDiff} maxRel ${r1.maxRel.toExponential(1)} · dvol/ret diff ${r2.valDiff}/${r3.valDiff}` + (r1.ex.length ? " · " + r1.ex.join(" ") : ""));
    }
    // rank/List: an EMPTY names list (a watchlist with no names) is an EMPTY pool on every served List
    // derivation — never the S&P universe under the watchlist label (names= is sent blank; the server keeps blanks).
    {
      const I = 2165, W = 21;
      const rr = await fetch(`/derive?name=rankrows&names=&i=${I}&w=${W}`).then(r => r.json());
      const lr = await fetch(`/derive?name=lemarows&names=&i=${I}&w=${W}&base=lema200w&rsi=0`).then(r => r.json());
      const orr = await fetch(`/derive?name=offexrows&names=&i=${I}&w=${W}`).then(r => r.json());
      const nR = Object.keys(rr.values || {}).length;
      log(nR === 0 && !rr.error && lr.scanned === 0 && (lr.rows || []).length === 0 && orr.n === 0 && (orr.rows || []).length === 0,
        `rank:empty names= (i=${I} w=${W})`, `rankrows ${nR} rows · lemarows scanned ${lr.scanned} rows ${(lr.rows || []).length} · offexrows n ${orr.n} rows ${(orr.rows || []).length}` + (rr.error || lr.error || orr.error ? " · " + (rr.error || lr.error || orr.error) : ""));
    }
    // THE STRATEGY ENGINE (L3): /backtest against a RECORDED FIXTURE. The JS engine that used to be the oracle
    // is gone (viz/engine.py + engine_wild.py replaced it after 21 configs matched it bit-exact in this very
    // harness, 2026-08-17: eq/held/legs/ledger/drawdowns/self-audit, incl. the ladders' Math.pow == UCRT pow);
    // these numbers were recorded from that server on that day. A change here means either the engine changed
    // or dataset history was REVISED (fixed windows [a,b] never grow) — re-record deliberately, never nudge.
    {
      const FIX = {"sp500bh|21|0|2165|20|1||0|0||||":{"eqB":2.894631171921466,"legs":1,"resid":-1.894631171921466,"realized":0.0,"nEv":1,"heldB":"SPY","check":[false,0,0,0,0],"warmup":0,"a":0,"b":2165},"topcap|21|0|2165|20|1||0|0||||":{"eqB":2.4419502067451804,"legs":75,"resid":-1.4419502067451804,"realized":0.0,"nEv":149,"heldB":"NVDA","check":[false,0,0,74,18],"warmup":0,"a":0,"b":2165},"topret|21|0|2165|20|1||0|0||||":{"eqB":0.2747352827544403,"legs":717,"resid":0.7252647172455597,"realized":0.0,"nEv":1433,"heldB":"ZBRA","check":[false,0,0,716,339],"warmup":21,"a":21,"b":2165},"topret|63|300|1900|20|1|a2|10|3||||":{"eqB":0.34623686258202374,"legs":379,"resid":0.6537631374179762,"realized":0.0,"nEv":757,"heldB":"COIN","check":[false,0,0,368,150],"warmup":63,"a":300,"b":1900},"netflow|21|0|2165|20|1||0|0||||":{"eqB":4.330186562765204,"legs":333,"resid":-3.3301865627652036,"realized":0.0,"nEv":665,"heldB":"AAPL","check":[false,0,0,332,133],"warmup":21,"a":21,"b":2165},"netflowMacd|21|0|2165|20|1||0|0||||":{"eqB":5.840521783653299,"legs":245,"resid":-4.840521783653299,"realized":0.0,"nEv":490,"heldB":"$CASH","check":[true,975,0,245,101],"warmup":35,"a":35,"b":2165},"netflowOsc|21|0|2165|20|1||0|0||||":{"eqB":0.691247422382004,"legs":230,"resid":0.308752577617996,"realized":0.0,"nEv":460,"heldB":"$CASH","check":[true,1032,0,230,0],"warmup":21,"a":21,"b":2165},"flowMacdRate|63|0|2165|20|1||0|0||||":{"eqB":4.313845564917565,"legs":218,"resid":-3.313845564917565,"realized":0.0,"nEv":436,"heldB":"$CASH","check":[true,1190,0,218,0],"warmup":63,"a":63,"b":2165},"breakoutReplay|21|0|2165|20|1||0|0||||":{"eqB":2.4244554078169473,"legs":921,"resid":-0.22202922674493175,"realized":1.2024261810720156,"nEv":1842,"heldB":["MAR","MTB","ORCL"],"check":[false,0,0,833,0],"warmup":0,"a":0,"b":2165},"dvolGreenReplay|21|0|2165|20|1||0|0||||":{"eqB":1.2428996040685074,"legs":3262,"resid":-0.016965889705171572,"realized":0.22593371436333584,"nEv":6524,"heldB":"$CASH","check":[false,0,0,280,0],"warmup":0,"a":0,"b":2165},"emaTrend|21|0|2165|20|1||0|0||||":{"eqB":1.4288750348354091,"legs":4966,"resid":7.216449660063518e-16,"realized":0.3958363452836533,"nEv":9912,"heldB":["ACN","ADBE","AMZN","ANET","ARES","CHTR","CRM","CRWD","DXCM","ETN","EXPE","FSLR","HII","HPE","HPQ","IT","LITE","NOW","NTAP","WDAY"],"check":[false,0,0,431,0],"warmup":81,"a":81,"b":2165},"emaTrend|63|500|2165|10|0||0|0||||":{"eqB":1.9382223019186742,"legs":1418,"resid":6.661338147750939e-16,"realized":0.7018960153213454,"nEv":2826,"heldB":["AXON","BBY","CRWD","DDOG","DELL","FTNT","HPE","HUM","NTAP","SW"],"check":[false,0,0,336,0],"warmup":123,"a":500,"b":2165},"xover|21|0|2165|20|1||0|0||||":{"eqB":1.1982836563482464,"legs":3659,"resid":2.1649348980190553e-15,"realized":0.16520363845421804,"nEv":7299,"heldB":["ADI","COHR","CSGP","DRI","EW","HCA","HUM","JBL","KEYS","LITE","MRNA","NFLX","ORCL","PSKY","SNPS","TKO","TT","WBD","WYNN"],"check":[false,0,0,1714,0],"warmup":81,"a":81,"b":2165},"swtrailAll|21|0|2165|20|1||0|0||||":{"eqB":1.2312530024815151,"legs":18541,"resid":1.1102230246251565e-15,"realized":0.15714432139158213,"nEv":36852,"heldB":["A","ABNB","ABT","ACN","ADBE","ADP","ADSK","ALLE","AMCR","AME","AMGN","AMP","ANET","APA","APH","APO","ARES","AVGO","AVY","AXON","AZO","BA","BAC","BAX","BDX","BF-B","BKNG","BKR","BLK","BMY","BR","BRO","BSX","BX","C","CAG","CASY","CBRE","CEG","CFG","CHD","CIEN","CLX","CMCSA","CNC","COF","COHR","COO","COP","COST","CPAY","CPRT","CRL","CRM","CRWD","CSGP","CTSH","CVNA","CVX","DASH","DD","DELL","DGX","DIS","DLR","DLTR","DPZ","DRI","DXCM","EFX","EL","ELV","EME","EMR","EQIX","ERIE","ETN","EXE","EXPE","EXR","FAST","FCX","FDS","FDX","FFIV","FISV","FOX","FOXA","GD","GEHC","GEN","GILD","GIS","GM","GPC","GPN","GRMN","HAS","HCA","HD","HII","HLT","HPE","HPQ","HSIC","HSY","HUBB","HWM","ICE","IEX","IFF","IQV","IRM","ISRG","IT","ITW","IVZ","J","JBL","JCI","JKHY","JPM","KEYS","KKR","KO","LDOS","LH","LITE","LMT","LOW","LULU","LYB","LYV","MA","MDT","MET","MKC","MMM","MPC","MPWR","MRK","MSFT","MSI","MTB","MTD","NDAQ","NDSN","NEM","NOC","NOW","NTAP","NUE","NVDA","NWS","NWSA","OMC","ORLY","OXY","PANW","PAYX","PEP","PFE","PFG","PH","PHM","PKG","PLTR","PNC","PNR","PRU","PSA","PSKY","PSX","PTC","PWR","PYPL","REGN","RJF","RMD","ROP","ROST","RTX","RVTY","SBUX","SCHW","SHW","SLB","SMCI","SNPS","STE","STLD","STX","STZ","SWK","SWKS","SYF","SYY","TAP","TDY","TECH","TEL","TER","TFC","TGT","TMO","TRMB","TSCO","TTWO","TYL","UBER","UHS","USB","V","VEEV","VLO","VLTO","VRSN","VRTX","WAB","WAT","WBD","WDAY","WSM","WTW","WY","WYNN","XOM","XYZ","ZBH","ZBRA"],"check":[false,0,0,1965,0],"warmup":126,"a":126,"b":2165},"wildLeader|21|0|2165|20|1||0|0||||":{"eqB":3.8764844279177444,"legs":707,"resid":5.773159728050814e-15,"realized":2.58783125847433,"nEv":1404,"heldB":["CRL","CRWD","DELL","EXPE","FDS","HPE","KEYS","PANW","TER","XYZ"],"check":[false,0,0,650,0],"warmup":126,"a":126,"b":2165},"wildPlain|21|0|2165|20|1||0|0||||":{"eqB":1.9287728776164752,"legs":407,"resid":-2.220446049250313e-15,"realized":0.5176537864613012,"nEv":800,"heldB":["CDW","CRL","CRWD","DAL","DELL","EXPE","FDS","HPE","KEYS","LUV","PANW","SW","TER","XYZ"],"check":[false,0,0,436,0],"warmup":126,"a":126,"b":2165},"wildLadder|21|0|2165|20|1||0|0||||":{"eqB":1.5609052785546758,"legs":601,"resid":1.2212453270876722e-15,"realized":0.5224191475157447,"nEv":1750,"heldB":["CRL","CRWD","DELL","EXPE","HPE","KEYS","PANW","STX","SW","TER"],"check":[false,0,0,777,0],"warmup":126,"a":126,"b":2165},"wildLadder10|21|0|2165|20|1||0|0||||":{"eqB":1.2459425389936643,"legs":486,"resid":6.161737786669619e-15,"realized":0.21962948328161266,"nEv":1393,"heldB":["AXON","CRL","CRWD","EXPE","HPE","KEYS","PANW","STX","SW","TER"],"check":[false,0,0,638,0],"warmup":126,"a":126,"b":2165},"wildStop|21|0|2165|20|1||0|0||||":{"eqB":4.591543010212326,"legs":659,"resid":5.329070518200751e-15,"realized":3.0544023630020174,"nEv":1310,"heldB":["CRL","CRWD","DELL","EXPE","HPE","KEYS","PANW","TER"],"check":[false,0,0,597,0],"warmup":126,"a":126,"b":2165},"wildStop|21|400|1800|20|1||0|0||||":{"eqB":2.2262188564805174,"legs":440,"resid":2.220446049250313e-16,"realized":1.2109611130544657,"nEv":879,"heldB":["CVS"],"check":[false,0,0,393,0],"warmup":126,"a":400,"b":1800},"leaderPair|21|0|2165|20|1||0|0||||":{"eqB":1.254622092567653,"legs":4882,"resid":3.3306690738754696e-16,"realized":0.16698945188392325,"nEv":9688,"heldB":["ABNB","ABT","ACN","ADBE","ADSK","ALLE","AMP","AVY","AXON","BAX","BF-B","BKR","BMY","BR","CASY","CLX","COO","CPRT","CRM","CSGP","EFX","EME","ERIE","EXR","FAST","FOX","FOXA","GEN","GPN","HCA","HII","HWM","IEX","IFF","IRM","ITW","J","JBL","JPM","KEYS","KKR","KO","LMT","MA","MET","MSFT","MTD","NEM","NOW","PAYX","PH","PHM","PLTR","PRU","PSA","PTC","PYPL","REGN","RVTY","SHW","SMCI","STX","STZ","SYF","TAP","TECH","TFC","TMO","USB","V","VEEV","WAB","WAT","WTW","WY","XYZ"],"check":[false,0,0,1524,0],"warmup":252,"a":252,"b":2165},"signal|21|0|2165|20|1||0|0|MSFT|swtrail:2b|swtrail:2b:sig|close":{"eqB":1.2878746206609426,"legs":108,"resid":-0.2878746206609426,"realized":0.0,"nEv":216,"heldB":"$CASH","check":[false,0,0,108,5],"warmup":0,"a":0,"b":2165},"signal|21|0|2165|20|1||0|0|MU|macd:12,26,9b|macd:12,26,9b:hist|open":{"eqB":4.707732387425922,"legs":87,"resid":-3.7077323874259216,"realized":0.0,"nEv":173,"heldB":"MU","check":[false,0,0,86,5],"warmup":0,"a":0,"b":2165}};
      for (const key in FIX) {
        const [sk, W, a, b, momN, momVol, xs, xt, xc, tk, spec, col, ex] = key.split("|"), F = FIX[key];
        const url = `/backtest?strategy=${sk}&W=${W}&a=${a}&b=${b}&momN=${momN}&momVol=${momVol}&exitStop=${xs}&exitTime=${xt}&exitCool=${xc}` + (tk ? `&ticker=${tk}&spec=${encodeURIComponent(spec)}&col=${encodeURIComponent(col)}&exec=${ex}` : "");
        const t0 = performance.now();
        const py = await fetch(url).then(r => r.json());
        const ms = performance.now() - t0;
        if (py.error) { log(false, `engine:${sk} W${W} [${a},${b}]${tk ? " " + tk + " " + spec + " @" + ex : ""}`, py.error); continue; }
        const bt = py.bt, L = py.ledger, hb = bt.held[F.b];
        const heldB = (hb && typeof hb === "object") ? Object.keys(hb).sort() : hb;
        const rel = (x, y) => Math.abs(x - y) / Math.max(1, Math.abs(x), Math.abs(y));
        const okEq = rel(bt.eq[F.b], F.eqB) <= 1e-12, okLegs = bt.legs.length === F.legs, okRes = Math.abs(L.resid - F.resid) <= 1e-9, okReal = rel(L.realized, F.realized) <= 1e-9;
        const okEv = L.ev.length === F.nEv, okHeld = JSON.stringify(heldB) === JSON.stringify(F.heldB), okChk = JSON.stringify(["has", "heldDays", "viol", "trades", "oneDay"].map(f => py.check[f])) === JSON.stringify(F.check);
        const okWin = py.warmup === F.warmup && py.a === F.a && py.b === F.b;
        const ok = okEq && okLegs && okRes && okReal && okEv && okHeld && okChk && okWin;
        log(ok, `engine:${sk} W${W} [${a},${b}]${momN !== "20" || momVol !== "1" ? ` N${momN}${momVol === "1" ? "·vt" : ""}` : ""}${xs || xt !== "0" ? ` exit ${xs}/${xt}/${xc}` : ""}${tk ? " " + tk + " " + spec + " @" + ex : ""}`,
            ok ? `eq[b] ${bt.eq[F.b].toFixed(4)} · ${bt.legs.length} legs · resid ${L.resid.toExponential(1)} · warm-up ${py.warmup} · ${ms.toFixed(0)}ms`
               : [okEq ? "" : `eq ${bt.eq[F.b]} vs ${F.eqB}`, okLegs ? "" : `legs ${bt.legs.length} vs ${F.legs}`, okRes ? "" : "resid", okReal ? "" : "realized", okEv ? "" : "events", okHeld ? "" : "held[b]", okChk ? "" : "check", okWin ? "" : `window ${py.warmup}/${py.a}/${py.b} vs ${F.warmup}/${F.a}/${F.b}`].filter(Boolean).join(" · "));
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
