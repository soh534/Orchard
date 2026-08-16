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
  // the app's global effortSeries + dates. spy = dataset.bin SPY (so it matches the server, not data.js).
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
    { name: "cmw", cursors: [[2165, 0]] },                        // placeholder metric (always 1)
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
  } catch (e) {
    log(false, "harness", String(e && e.message || e).slice(0, 120));
  }

  const pass = results.filter(r => r.ok).length;
  box.insertBefore(Object.assign(document.createElement("div"),
    { style: "margin-top:6px;font-weight:600;color:" + (pass === results.length ? "#13c08a" : "#f0455a"),
      textContent: `${pass}/${results.length} parity checks passed` }), null);
  window._parity = { passed: pass, total: results.length, results };
})();
