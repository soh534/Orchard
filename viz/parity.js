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

  // ---- LEGACY JS METRIC ORACLES (moved here from viz/index.html 2026-08-18 — the app's METRICS registry is
  // labels + flags now; every value the map / graph / List draw is served). These are the functions the
  // /derive metrics replaced, kept VERBATIM as the oracle (like effortSeries below): the window return with
  // the data-gap guard, dollar volume, the CMF / net-flow sums, RS on red days, the P/E value, RS vs RSP,
  // and RS vs the pairwise CROWD — whose egoNeighbors IS the rolling-correlation neighbourhood engine
  // (LENS_LOOK 126 sessions, CLU_MIN_OVERLAP 30, PAIR_CUT): the last correlation code alive in the browser,
  // and only inside this harness. (The live / colour variants were not oracles here and are not kept.)
  const LENS_LOOK = 126, CLU_MIN_OVERLAP = 30;      // comove.LENS_LOOK / CLU_MIN_OVERLAP (the page keeps only PAIR_CUT / LENS_MIN_PEERS, for labels)
  // The oracles' UNIVERSE is the harness's own: the decoded /universe slice + the decoded /series benchmarks
  // (set below, before the metric checks). The page holds no price arrays any more (its INSTR records are
  // metadata; every value it draws is served), so nothing here reads `stocks` / `INSTR` / `D`.
  const ORC = { list: [], byT: {}, spy: null, rsp: null };
  function nullBefore(s) {                          // s._nb[i] = index of the most recent px NULL at or before i (-1 if none); lazily cached per stock
    if (s._nb) { return s._nb; }                    // used to reject any window-return that spans a data gap (delisting/relisting/reused-ticker splice)
    const px = s.px, n = px.length, nb = new Int32Array(n);
    let last = -1;
    for (let i = 0; i < n; i++) { if (px[i] == null) { last = i; } nb[i] = last; }
    s._nb = nb; return nb;
  }
  const JSM = {
    marketcap: { fn: (s, i, W) => s.px[i] != null ? s.shares * s.px[i] : null },
    return:    { fn: (s, i, W) => (i - W >= 0 && s.px[i] != null && s.px[i-W] != null && s.px[i-W] > 0
                                   && nullBefore(s)[i] < i - W)   // no return across a data gap: a foreign/delisted leg must not splice onto the window
                                  ? s.px[i] / s.px[i-W] - 1 : null },
    price:     { fn: (s, i, W) => s.px[i] },
    dollarvol: { fn: (s, i, W) => {
                   if (!s.vol) return null;
                   let sum = 0, any = false;
                   for (let j = Math.max(0, i - W + 1); j <= i; j++) {
                     if (s.vol[j] != null && s.px[j] != null) { sum += s.vol[j] * s.px[j]; any = true; }
                   }
                   return any ? sum : null;            // $millions traded over the window
                 } },
    cmf:       { fn: (s, i, W) => {                   // sum(MFM*vol)/sum(vol) over window, -1..+1
                   if (!s.mfm || !s.vol) return null;
                   let mfv = 0, v = 0;
                   for (let j = Math.max(0, i - W + 1); j <= i; j++) {
                     if (s.mfm[j] != null && s.vol[j] != null) { mfv += s.mfm[j] * s.vol[j]; v += s.vol[j]; }
                   }
                   return v > 0 ? mfv / v : null;
                 } },
    netflow:   { fn: (s, i, W) => {                   // sum(MFM*vol*price) over window = A/D in $millions
                   if (!s.mfm || !s.vol) return null;
                   let sum = 0, any = false;
                   for (let j = Math.max(0, i - W + 1); j <= i; j++) {
                     if (s.mfm[j] != null && s.vol[j] != null && s.px[j] != null) {
                       sum += s.mfm[j] * s.vol[j] * s.px[j]; any = true;
                     }
                   }
                   return any ? sum : null;
                 } },
    rsdown:    { fn: (s, i, W) => {                   // mean EXCESS return (stock − SPY) on the window's SPY-down days (≤ −0.5%): positive = refuses to fall with the market
                   const spy = ORC.spy; if (!spy || !s.px) return null;
                   let sum = 0, n = 0;
                   for (let j = Math.max(1, i - W + 1); j <= i; j++) {
                     const sp0 = spy[j - 1], sp1 = spy[j], p0 = s.px[j - 1], p1 = s.px[j];
                     if (sp0 == null || sp1 == null || p0 == null || p1 == null || sp0 <= 0 || p0 <= 0) continue;
                     const sr = sp1 / sp0 - 1;
                     if (sr <= -0.005) { sum += (p1 / p0 - 1) - sr; n++; }
                   }
                   return n >= 3 ? sum / n : null;     // needs ≥3 red days in the window
                 } },
    pe:        { fn: (s, i, W) => (s.eps > 0 && s.px[i] != null) ? s.px[i] / s.eps : null },   // the VALUE face; the colour face (log2 vs the sector median) is re-derived in the pe check below
  };
  function _rsWinRet(px, i, W) { return (i - W >= 0 && px[i] != null && px[i - W] > 0) ? px[i] / px[i - W] - 1 : null; }
  let _rsCrowdCache = { key: "", ret: null };
  function _rsCrowdRets(i, W) {                      // ticker -> the crowd's window return (corr-weighted, leave-one-out by construction) for EVERY member at cursor i
    const key = i + "|" + W + "|" + ORC.list.length;
    if (_rsCrowdCache.key === key) { return _rsCrowdCache.ret; }
    const ret = {};
    for (const s of ORC.list) {
      if (!s.px || s.px[i] == null) { continue; }
      const nb = egoNeighbors(s.t, i);               // the SAME neighbourhood the ÷pairwise lens / ego treemap have in force at this bar — one crowd definition in the app
      if (!nb || nb.list.length < LENS_MIN_PEERS) { continue; }   // no measurable crowd -> the metric stays null (grey tile), never "average of nothing"
      let sw = 0, sr = 0;
      for (const x of nb.list) { const p = ORC.byT[x.t]; const r = p ? _rsWinRet(p.px, i, W) : null; if (r != null) { sw += x.c; sr += x.c * r; } }
      if (sw > 0) { ret[s.t] = sr / sw; }
    }
    _rsCrowdCache = { key, ret };
    return ret;
  }
  JSM.rsrsp = { fn: (s, i, W) => { const b = ORC.rsp; if (!b) { return null; }
                  const rs2 = _rsWinRet(s.px, i, W), rb = _rsWinRet(b, i, W);
                  return (rs2 != null && rb != null && rb > -1) ? (1 + rs2) / (1 + rb) - 1 : null; } };
  JSM.rscrowd = { fn: (s, i, W) => { const cr = _rsCrowdRets(i, W)[s.t];
                    const rs2 = _rsWinRet(s.px, i, W);
                    return (cr != null && rs2 != null && cr > -1) ? (1 + rs2) / (1 + cr) - 1 : null; } };
  const _egoCache = {};
  function egoNeighbors(t, at) {                     // ONE stock's neighbourhood AS OF bar `at` — the exact set ÷pairwise has in force at that bar
    const N = dates.length, W = LENS_LOOK, hi = Math.min(N - 1, at) - 1, lo = hi - W + 1;   // window ENDS AT at-1, matching the lens bar-for-bar: the map and the chart must never name different peers for the same date
    if (lo < 1) { return null; }
    const ck = t + "|" + lo + "|" + hi + "|" + ORC.list.length;
    if (_egoCache[ck]) { return _egoCache[ck]; }
    const self = ORC.byT[t];
    if (!self || !self.px) { return null; }
    const cand = ORC.list.filter(s => s.px && s.t !== t);
    const mkt = new Float64Array(N), rself = new Float64Array(N).fill(NaN), rc = [];
    for (const s of cand) { const r = new Float64Array(N).fill(NaN); for (let i = lo; i <= hi; i++) { const a = s.px[i - 1], b = s.px[i]; if (a > 0 && b > 0) { r[i] = b / a - 1; } } rc.push(r); }
    for (let i = lo; i <= hi; i++) { let s2 = 0, c = 0; for (const r of rc) { if (r[i] === r[i]) { s2 += r[i]; c++; } } mkt[i] = c ? s2 / c : 0; }
    for (let i = lo; i <= hi; i++) { const a = self.px[i - 1], b = self.px[i]; if (a > 0 && b > 0) { rself[i] = b / a - 1 - mkt[i]; } }
    const out = [];
    for (let k = 0; k < cand.length; k++) {
      let sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0, n = 0;
      for (let i = lo; i <= hi; i++) {
        const x = rself[i], v = rc[k][i];
        if (x !== x || v !== v) { continue; }
        const y = v - mkt[i];
        sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y; n++;
      }
      if (n < CLU_MIN_OVERLAP) { continue; }
      const cov = n * sxy - sx * sy, vx = n * sxx - sx * sx, vy = n * syy - sy * sy;
      const c2 = (vx > 1e-18 && vy > 1e-18) ? cov / Math.sqrt(vx * vy) : 0;
      if (c2 >= PAIR_CUT) { out.push({ t: cand[k].t, c: c2 }); }
    }
    out.sort((a, b) => b.c - a.c);
    const res = { focus: t, at: hi, lo, list: out, wlbl: dates[lo] + " → " + dates[hi] };
    _egoCache[ck] = res; return res;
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
  // Each: run the legacy JS metric (JSM.<name>.fn above — the app's METRICS holds no functions any more) on the decoded dataset.bin slice, compare to /derive.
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
    // benchmark-relative metrics stay bit-exact vs the server (the harness's own ORC universe; the page holds no arrays).
    const bench = (await decodeURL("/series?tickers=SPY,RSP")).inst;
    const spyPx = (bench.SPY || {}).px || null, rspPx = (bench.RSP || {}).px || null;
    ORC.list = Object.values(inst); ORC.byT = inst; ORC.spy = spyPx; ORC.rsp = rspPx;   // the oracles' universe = this decoded slice + the dataset.bin benchmarks (bit-exact vs the server's inputs)

    for (const c of CASES) {
      for (const [I, W] of c.cursors) {
        if (c.name === "pe") {                                     // cross-sectional: value via the legacy JS fn; color via a decoded-slice reimplementation of the old _peSecMed
          const bySec = {};
          for (const t in inst) { const s = inst[t]; if (!(s.eps > 0)) { continue; } const p = s.px[I]; if (p == null || p <= 0) { continue; } (bySec[s.sector] = bySec[s.sector] || []).push(p / s.eps); }
          const med = {}; for (const k in bySec) { const a = bySec[k].slice().sort((x, y) => x - y); if (a.length >= 5) { med[k] = a[a.length >> 1]; } }
          const jsV = {}, jsC = {};
          for (const t in inst) { const s = inst[t], p = s.px[I];
            jsV[t] = JSM.pe.fn(s, I, W);
            jsC[t] = (s.eps > 0 && p != null && med[s.sector] > 0) ? Math.log2((p / s.eps) / med[s.sector]) : null; }
          const py = (await fetch(`/derive?name=pe&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
          const pyV = {}, pyC = {}; for (const t in py) { const o = py[t]; pyV[t] = o ? o.v : null; pyC[t] = o ? o.c : null; }
          const rv = compare(jsV, pyV), rc = compare(jsC, pyC);
          log(rv.nullMis === 0 && rv.valDiff === 0, `pe:value (${set} i=${I})`, `${rv.n} · nullMis ${rv.nullMis} · valDiff ${rv.valDiff} · maxRel ${rv.maxRel.toExponential(1)}`);
          log(rc.nullMis === 0 && rc.valDiff === 0, `pe:color (${set} i=${I})`, `${rc.n} · nullMis ${rc.nullMis} · valDiff ${rc.valDiff} · maxRel ${rc.maxRel.toExponential(1)}`);
          continue;
        }
        if (c.name === "rscrowd") {                               // the legacy crowd engine on dataset.bin px (the harness's own universe, ORC)
          for (const k in _egoCache) { delete _egoCache[k]; } _rsCrowdCache.key = "";
          const jv = {}; for (const t in inst) { jv[t] = JSM.rscrowd.fn(inst[t], I, W); }
          const py2 = (await fetch(`/derive?name=rscrowd&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
          const r2 = compare(jv, py2);
          log(r2.nullMis === 0 && r2.valDiff === 0, `rscrowd (${set} i=${I} w=${W})`,
            `${r2.n} names · nullMis ${r2.nullMis} · valDiff ${r2.valDiff} · maxRel ${r2.maxRel.toExponential(1)}`);
          continue;
        }
        const src = (c.name === "cmf" || c.name === "netflow") ? withMfm : inst;
        const jsVals = {}; for (const t in src) { jsVals[t] = JSM[c.name].fn(src[t], I, W); }
        const py = (await fetch(`/derive?name=${c.name}&set=${set}&i=${I}&w=${W}`).then(r => r.json())).values;
        const r = compare(jsVals, py);
        log(r.nullMis === 0 && r.valDiff === 0, `${c.name} (${set} i=${I} w=${W})`,
          `${r.n} names · nullMis ${r.nullMis} · valDiff ${r.valDiff} · maxRel ${r.maxRel.toExponential(1)}`);
      }
    }
    // ---- THE BROWSER'S PRICE MATRIX RETIRED (2026-08-18): the page decodes no /universe or /series wire any more —
    // it boots on /members (membership + metadata) and every price fact it shows is served. The served facts that
    // replaced the last array readers, checked against the decoded arrays (this harness's own decode — the oracle
    // the page no longer holds): /members' calendar + records + per-day membership vs the slice; the expanded
    // membership per day vs the expanded slice's presence (its px offsets read directly — no full decode); the
    // legend's SPY window return beside /derive?name=return; the holdings' prices at the window end in /backtest;
    // the quiz die's deal rule + score; the portfolio's lastClose (when the IBKR feed answers).
    {
      const N = Object.values(inst)[0].px.length;                // the calendar length (every decoded record spans the full date axis)
      const mem = await fetch("/members?set=sp500").then(r => r.json());
      const man = (await fetch("/universe?set=sp500").then(r => r.arrayBuffer()));   // the slice's manifest = the record list the page used to decode
      const mv = new DataView(man), mlen = mv.getUint32(0, true), sman = JSON.parse(new TextDecoder().decode(new Uint8Array(man, 4, mlen)));
      const META = ["t", "name", "sector", "type", "kind", "shares", "mcap", "eps", "first", "last"];
      let metaMis = 0, orderMis = 0, earnMis = 0;
      const okDates = JSON.stringify(mem.dates) === JSON.stringify(sman.dates);
      for (let k = 0; k < Math.max(mem.members.length, sman.members.length); k++) {
        const a = mem.members[k], b = sman.members[k];
        if (!a || !b || a.t !== b.t) { orderMis++; continue; }
        for (const f of META) { if (JSON.stringify(a[f] == null ? null : a[f]) !== JSON.stringify(b[f] == null ? null : b[f])) { metaMis++; break; } }
        if (JSON.stringify(a.earn || []) !== JSON.stringify(b.earn || [])) { earnMis++; }
      }
      log(okDates && orderMis === 0 && metaMis === 0 && earnMis === 0, `members:sp500 records vs the slice`, `${mem.members.length} vs ${sman.members.length} · dates ${okDates ? "identical" : "DIFFER"} · order/meta/earn mismatches ${orderMis}/${metaMis}/${earnMis}`);
      for (const I of [2165, 1000, 0]) {                        // per-day membership = exactly the names whose masked px[I] is present in the slice
        const day = await fetch(`/members?set=sp500&i=${I}`).then(r => r.json());
        const js = new Set(); for (const t in inst) { if (inst[t].px[I] != null) { js.add(t); } }
        const srv = new Set(day.names || []);
        let miss = 0, extra = 0; for (const t of js) { if (!srv.has(t)) { miss++; } } for (const t of srv) { if (!js.has(t)) { extra++; } }
        log(miss === 0 && extra === 0, `members:sp500 day i=${I}`, `${srv.size} served · ${js.size} with px in the slice · missing ${miss} · extra ${extra}`);
      }
      {                                                         // expanded: presence at day I read straight off the slice's px bins (the SAME wire the page used to decode into EXP), vs /members?set=expanded&i=
        const eb = await fetch("/universe?set=expanded").then(r => r.arrayBuffer());
        const ev = new DataView(eb), el = ev.getUint32(0, true), eman = JSON.parse(new TextDecoder().decode(new Uint8Array(eb, 4, el))), ebase = 4 + el, ENULL = eman.null;
        const emeta = await fetch("/members?set=expanded").then(r => r.json());
        log(emeta.members.length === eman.members.length && emeta.members.every((m, k) => m.t === eman.members[k].t), `members:expanded records vs the slice`, `${emeta.members.length} vs ${eman.members.length} · same order`);
        for (const I of [2165, 1000]) {
          const day = await fetch(`/members?set=expanded&i=${I}`).then(r => r.json());
          const js = new Set();
          for (const m of eman.members) { const j = I - m.first; if (j < 0 || j > m.last - m.first) { continue; } const o = m.off.px, a = new Int32Array(eb, ebase + o[0], o[1]); if (a[j] !== ENULL) { js.add(m.t); } }
          const srv = new Set(day.names || []);
          let miss = 0, extra = 0; for (const t of js) { if (!srv.has(t)) { miss++; } } for (const t of srv) { if (!js.has(t)) { extra++; } }
          log(miss === 0 && extra === 0, `members:expanded day i=${I}`, `${srv.size} served · ${js.size} present in the slice · missing ${miss} · extra ${extra}`);
        }
      }
      {                                                         // /members?names= = the same identity facts the /series wire carried
        const nm = await fetch("/members?names=SPY,RSP,AAPL,NOPE_X").then(r => r.json());
        const raw = (await decodeURL("/series?tickers=SPY,RSP,AAPL")).inst;
        let bad = 0; for (const m of nm.members) { const r = raw[m.t]; if (!r) { bad++; continue; } for (const f of ["t", "name", "sector", "type", "shares", "mcap", "eps", "first", "last"]) { if (JSON.stringify(m[f] == null ? null : m[f]) !== JSON.stringify(r[f] == null ? null : r[f])) { bad++; break; } } }
        log(nm.members.length === 3 && bad === 0, `members:names SPY,RSP,AAPL`, `${nm.members.length} records (NOPE_X absent) · meta mismatches ${bad}`);
      }
      for (const [I, W] of [[2165, 21], [1500, 252], [10, 21]]) {   // the legend's SPY anchor beside the return metric = the legacy legend arithmetic on the dataset SPY (i-w<0 -> null)
        const py = await fetch(`/derive?name=return&set=${set}&i=${I}&w=${W}`).then(r => r.json());
        const js = (I - W >= 0 && spyPx[I - W] > 0 && spyPx[I] != null) ? spyPx[I] / spyPx[I - W] - 1 : null;
        const ok = (js == null) === (py.spy == null) && (js == null || Math.abs(js - py.spy) <= 1e-12);
        log(ok, `legend:spy (i=${I} w=${W})`, `served ${py.spy} · js ${js}`);
      }
      {                                                         // holdings' prices at the window end: /backtest carries px[b] for every name held at b (the engine's masked universe = this slice)
        const b = 2165, py = await fetch(`/backtest?strategy=emaTrend&W=21&a=0&b=${b}&momN=20&momVol=1&exitStop=&exitTime=0&exitCool=0`).then(r => r.json());
        const hb = py.bt && py.bt.held[py.b], names = hb && typeof hb === "object" ? Object.keys(hb) : [];
        let bad = 0, n = 0; for (const tk of names) { n++; const s = inst[tk]; const want = s ? s.px[py.b] : null; const got = py.bt.prices ? py.bt.prices[tk] : undefined; if (got === undefined || (want == null) !== (got == null) || (want != null && Math.abs(want - got) > 0)) { bad++; } }
        log(!py.error && n > 0 && bad === 0 && Object.keys(py.bt.prices || {}).length === n, `holdings:prices emaTrend b=${b}`, py.error || `${n} held · ${Object.keys(py.bt.prices || {}).length} priced · mismatches ${bad}`);
      }
      {                                                         // the quiz die: every deal satisfies the year-of-history + live-horizon rule on the slice; the score = the raw record's last close in (cut, fwd] vs the cut
        let ok = 0, tot = 0, det = "";
        for (let k = 0; k < 4; k++) {
          const hzn = [5, 21, 63, 21][k], d = await fetch(`/quiz?hzn=${hzn}`).then(r => r.json()), qz = d.quiz;
          if (!qz) { det = "no deal: " + (d.error || "?"); break; }
          tot++;
          const s = inst[qz.ticker], fwd = Math.min(N - 1, qz.cut + hzn);
          const dealOk = !!s && qz.cut >= 252 && qz.cut + hzn < N && s.px[qz.cut] != null && s.px[qz.cut - 251] != null && s.px[fwd] != null;
          const raw = (await decodeURL("/series?tickers=" + encodeURIComponent(qz.ticker))).inst[qz.ticker];
          let p1 = null, j = fwd; while (j > qz.cut && (p1 = raw.px[j]) == null) { j--; }
          const want = (p1 != null && raw.px[qz.cut] > 0) ? p1 / raw.px[qz.cut] - 1 : 0;
          const sc = await fetch(`/quiz?ticker=${qz.ticker}&cut=${qz.cut}&hzn=${hzn}`).then(r => r.json());
          const scoreOk = sc.ret != null && Math.abs(sc.ret - want) <= 1e-12 && sc.died === (j < fwd);
          if (dealOk && scoreOk) { ok++; } else { det += ` ${qz.ticker}@${qz.cut}${dealOk ? "" : ":deal"}${scoreOk ? "" : ":score(" + sc.ret + " vs " + want + ")"}`; }
        }
        log(tot === 4 && ok === tot, `quiz:deal+score ×${tot}`, `${ok}/${tot} deals within the rule and scored like the legacy client` + (det ? " ·" + det : ""));
      }
      {                                                         // the portfolio's lastClose (dataset_query.last_close) = the raw record's last non-null px — checked on the live positions when the IBKR feed answers (never a false pass when it doesn't: the outcome is then simply not logged)
        const pf = await fetch("/portfolio").then(r => r.json()).catch(() => null);
        const pos = (pf && !pf.error && pf.positions) ? pf.positions.filter(p => p.sec === "STK" && p.t) : [];
        if (pos.length) {
          const raw = (await decodeURL("/series?tickers=" + pos.map(p => encodeURIComponent(p.t)).join(","))).inst;
          let bad = 0, n = 0;
          for (const p of pos) { const r = raw[p.t]; if (!r) { continue; } n++; let want = null; for (let k = r.px.length - 1; k >= 0; k--) { if (r.px[k] != null) { want = r.px[k]; break; } } if ((want == null) !== (p.lastClose == null) || (want != null && Math.abs(want - p.lastClose) > 0)) { bad++; } }
          log(n > 0 && bad === 0, `portfolio:lastClose ×${n}`, `${n} positions in the dataset · mismatches ${bad}`);
        } else { console.log("PARITY NOTE portfolio:lastClose not checked — IBKR feed unavailable (" + ((pf && pf.error) || "no positions") + ")"); }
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
    // RE-RECORDED 2026-08-18 (data revision, deliberate): the dataset moved to the day store and the per-ticker aggs
    // precedence was retired — SPY's 30 preliminary closes since 2026-06-30 settled, MNST's unadjusted 2:1 split
    // corrected, PFSA/YYAI re-based, 15 names' preliminary 2026-07-08 bars settled (20,400 cells, every one
    // explained cell-by-cell in that session); 9 of 23 keys moved (SPY- or MNST-touching baskets), 14 unchanged.
    {
      const FIX = {"sp500bh|21|0|2165|20|1||0|0||||":{"eqB":2.894631171921466,"legs":1,"resid":-1.894631171921466,"realized":0.0,"nEv":1,"heldB":"SPY","check":[false,0,0,0,0],"warmup":0,"a":0,"b":2165},"topcap|21|0|2165|20|1||0|0||||":{"eqB":2.4419502067451804,"legs":75,"resid":-1.4419502067451804,"realized":0.0,"nEv":149,"heldB":"NVDA","check":[false,0,0,74,18],"warmup":0,"a":0,"b":2165},"topret|21|0|2165|20|1||0|0||||":{"eqB":0.2747352827544403,"legs":717,"resid":0.7252647172455597,"realized":0.0,"nEv":1433,"heldB":"ZBRA","check":[false,0,0,716,339],"warmup":21,"a":21,"b":2165},"topret|63|300|1900|20|1|a2|10|3||||":{"eqB":0.34624408261877854,"legs":379,"resid":0.6537559173812215,"realized":0.0,"nEv":757,"heldB":"COIN","check":[false,0,0,368,150],"warmup":63,"a":300,"b":1900},"netflow|21|0|2165|20|1||0|0||||":{"eqB":4.330186562765204,"legs":333,"resid":-3.3301865627652036,"realized":0.0,"nEv":665,"heldB":"AAPL","check":[false,0,0,332,133],"warmup":21,"a":21,"b":2165},"netflowMacd|21|0|2165|20|1||0|0||||":{"eqB":5.840521783653299,"legs":245,"resid":-4.840521783653299,"realized":0.0,"nEv":490,"heldB":"$CASH","check":[true,975,0,245,101],"warmup":35,"a":35,"b":2165},"netflowOsc|21|0|2165|20|1||0|0||||":{"eqB":0.691247422382004,"legs":230,"resid":0.308752577617996,"realized":0.0,"nEv":460,"heldB":"$CASH","check":[true,1032,0,230,0],"warmup":21,"a":21,"b":2165},"flowMacdRate|63|0|2165|20|1||0|0||||":{"eqB":4.313845564917565,"legs":218,"resid":-3.313845564917565,"realized":0.0,"nEv":436,"heldB":"$CASH","check":[true,1190,0,218,0],"warmup":63,"a":63,"b":2165},"breakoutReplay|21|0|2165|20|1||0|0||||":{"eqB":2.4345650700971957,"legs":921,"resid":-0.22719203956239342,"realized":1.2073730305348023,"nEv":1842,"heldB":["MAR","MTB","ORCL"],"check":[false,0,0,833,0],"warmup":0,"a":0,"b":2165},"dvolGreenReplay|21|0|2165|20|1||0|0||||":{"eqB":1.2419021629434748,"legs":3262,"resid":-0.014693507428837044,"realized":0.22720865551463773,"nEv":6524,"heldB":"$CASH","check":[false,0,0,280,0],"warmup":0,"a":0,"b":2165},"emaTrend|21|0|2165|20|1||0|0||||":{"eqB":1.4288704296794639,"legs":4966,"resid":5.495603971894525e-15,"realized":0.3958318466089053,"nEv":9912,"heldB":["ACN","ADBE","AMZN","ANET","ARES","CHTR","CRM","CRWD","DXCM","ETN","EXPE","FSLR","HII","HPE","HPQ","IT","LITE","NOW","NTAP","WDAY"],"check":[false,0,0,431,0],"warmup":81,"a":81,"b":2165},"emaTrend|63|500|2165|10|0||0|0||||":{"eqB":1.938223849861949,"legs":1418,"resid":4.440892098500626e-16,"realized":0.7018973745248218,"nEv":2826,"heldB":["AXON","BBY","CRWD","DDOG","DELL","FTNT","HPE","HUM","NTAP","SW"],"check":[false,0,0,336,0],"warmup":123,"a":500,"b":2165},"xover|21|0|2165|20|1||0|0||||":{"eqB":1.1982813909805137,"legs":3659,"resid":-2.192690473634684e-15,"realized":0.1652014356245993,"nEv":7299,"heldB":["ADI","COHR","CSGP","DRI","EW","HCA","HUM","JBL","KEYS","LITE","MRNA","NFLX","ORCL","PSKY","SNPS","TKO","TT","WBD","WYNN"],"check":[false,0,0,1714,0],"warmup":81,"a":81,"b":2165},"swtrailAll|21|0|2165|20|1||0|0||||":{"eqB":1.227675054221897,"legs":18555,"resid":-3.164135620181696e-15,"realized":0.15378172826680325,"nEv":36880,"heldB":["A","ABNB","ABT","ACN","ADBE","ADP","ADSK","ALLE","AMCR","AME","AMGN","AMP","ANET","APA","APH","APO","ARES","AVGO","AVY","AXON","AZO","BA","BAC","BAX","BDX","BF-B","BKNG","BKR","BLK","BMY","BR","BRO","BSX","BX","C","CAG","CASY","CBRE","CEG","CFG","CHD","CIEN","CLX","CMCSA","CNC","COF","COHR","COO","COP","COST","CPAY","CPRT","CRL","CRM","CRWD","CSGP","CTSH","CVNA","CVX","DASH","DD","DELL","DGX","DIS","DLR","DLTR","DPZ","DRI","DXCM","EFX","EL","ELV","EME","EMR","EQIX","ERIE","ETN","EXE","EXPE","EXR","FAST","FCX","FDS","FDX","FFIV","FISV","FOX","FOXA","GD","GEHC","GEN","GILD","GIS","GM","GPC","GPN","GRMN","HAS","HCA","HD","HII","HLT","HPE","HPQ","HSIC","HSY","HUBB","HWM","ICE","IEX","IFF","IQV","IRM","ISRG","IT","ITW","IVZ","J","JBL","JCI","JKHY","JPM","KEYS","KKR","KO","LDOS","LH","LITE","LMT","LOW","LULU","LYB","LYV","MA","MDT","MET","MKC","MMM","MPC","MPWR","MRK","MSFT","MSI","MTB","MTD","NDAQ","NDSN","NEM","NOC","NOW","NTAP","NUE","NVDA","NWS","NWSA","OMC","ORLY","OXY","PANW","PAYX","PEP","PFE","PFG","PH","PHM","PKG","PLTR","PNC","PNR","PRU","PSA","PSKY","PSX","PTC","PWR","PYPL","REGN","RJF","RMD","ROP","ROST","RTX","RVTY","SBUX","SCHW","SHW","SLB","SMCI","SNPS","STE","STLD","STX","STZ","SWK","SWKS","SYF","SYY","TAP","TDY","TECH","TEL","TER","TFC","TGT","TMO","TRMB","TSCO","TTWO","TYL","UBER","UHS","USB","V","VEEV","VLO","VLTO","VRSN","VRTX","WAB","WAT","WBD","WDAY","WSM","WTW","WY","WYNN","XOM","XYZ","ZBH","ZBRA"],"check":[false,0,0,1970,0],"warmup":126,"a":126,"b":2165},"wildLeader|21|0|2165|20|1||0|0||||":{"eqB":3.8764844279177444,"legs":707,"resid":5.773159728050814e-15,"realized":2.58783125847433,"nEv":1404,"heldB":["CRL","CRWD","DELL","EXPE","FDS","HPE","KEYS","PANW","TER","XYZ"],"check":[false,0,0,650,0],"warmup":126,"a":126,"b":2165},"wildPlain|21|0|2165|20|1||0|0||||":{"eqB":1.9287728776164752,"legs":407,"resid":-2.220446049250313e-15,"realized":0.5176537864613012,"nEv":800,"heldB":["CDW","CRL","CRWD","DAL","DELL","EXPE","FDS","HPE","KEYS","LUV","PANW","SW","TER","XYZ"],"check":[false,0,0,436,0],"warmup":126,"a":126,"b":2165},"wildLadder|21|0|2165|20|1||0|0||||":{"eqB":1.5609052785546758,"legs":601,"resid":1.2212453270876722e-15,"realized":0.5224191475157447,"nEv":1750,"heldB":["CRL","CRWD","DELL","EXPE","HPE","KEYS","PANW","STX","SW","TER"],"check":[false,0,0,777,0],"warmup":126,"a":126,"b":2165},"wildLadder10|21|0|2165|20|1||0|0||||":{"eqB":1.2459425389936643,"legs":486,"resid":6.161737786669619e-15,"realized":0.21962948328161266,"nEv":1394,"heldB":["AXON","CRL","CRWD","EXPE","HPE","KEYS","PANW","STX","SW","TER"],"check":[false,0,0,638,0],"warmup":126,"a":126,"b":2165},"wildStop|21|0|2165|20|1||0|0||||":{"eqB":4.591543010212326,"legs":659,"resid":5.329070518200751e-15,"realized":3.0544023630020174,"nEv":1310,"heldB":["CRL","CRWD","DELL","EXPE","HPE","KEYS","PANW","TER"],"check":[false,0,0,597,0],"warmup":126,"a":126,"b":2165},"wildStop|21|400|1800|20|1||0|0||||":{"eqB":2.2262188564805174,"legs":440,"resid":2.220446049250313e-16,"realized":1.2109611130544657,"nEv":879,"heldB":["CVS"],"check":[false,0,0,393,0],"warmup":126,"a":400,"b":1800},"leaderPair|21|0|2165|20|1||0|0||||":{"eqB":1.2496828565972917,"legs":4894,"resid":-3.2751579226442118e-15,"realized":0.16239580303148266,"nEv":9712,"heldB":["ABNB","ABT","ACN","ADBE","ADSK","ALLE","AMP","AVY","AXON","BAX","BF-B","BKR","BMY","BR","CASY","CLX","COO","CPRT","CRM","CSGP","EFX","EME","ERIE","EXR","FAST","FOX","FOXA","GEN","GPN","HCA","HII","HWM","IEX","IFF","IRM","ITW","J","JBL","JPM","KEYS","KKR","KO","LMT","MA","MET","MSFT","MTD","NEM","NOW","PAYX","PH","PHM","PLTR","PRU","PSA","PTC","PYPL","REGN","RVTY","SHW","SMCI","STX","STZ","SYF","TAP","TECH","TFC","TMO","USB","V","VEEV","WAB","WAT","WTW","WY","XYZ"],"check":[false,0,0,1520,0],"warmup":252,"a":252,"b":2165},"signal|21|0|2165|20|1||0|0|MSFT|swtrail:2b|swtrail:2b:sig|close":{"eqB":1.2878746206609426,"legs":108,"resid":-0.2878746206609426,"realized":0.0,"nEv":216,"heldB":"$CASH","check":[false,0,0,108,5],"warmup":0,"a":0,"b":2165},"signal|21|0|2165|20|1||0|0|MU|macd:12,26,9b|macd:12,26,9b:hist|open":{"eqB":4.707732387425922,"legs":87,"resid":-3.7077323874259216,"realized":0.0,"nEv":173,"heldB":"MU","check":[false,0,0,86,5],"warmup":0,"a":0,"b":2165}};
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
    // ---- CO-MOVE STRUCTURE + OWN-MOVES LENSES (viz/comove.py: /comove, /candles?own=) against a RECORDED
    // FIXTURE. The page's JS twins (_cmvCompute / cmvMedoid / _cmvLouvain, _clusterUniverse + the vintage grid,
    // ownInst / _ownAllFactors / _pitInst / _pairInst) were the oracle until 2026-08-18: 128/128 bit-exact in this
    // very harness (memberships and names identical, the float32 matrix and every own path equal to the last bit
    // — Math.log ported, Float32Array rounding reproduced, toFixed reproduced), then deleted from index.html.
    // These numbers were recorded from that server that day. Everything is pinned at FIXED absolute windows /
    // day indices / vintage ends (the grid is anchored at 0), so appending sessions never moves a value; a change
    // here means either comove.py changed or dataset history was REVISED — re-record deliberately, never nudge.
    // RE-RECORDED 2026-08-18 (data revision, deliberate — see the engine fixture note above): SPY is the market
    // factor of every residual, so the structure hashes and the ÷SPY / ÷all / ÷cluster / ÷pairwise own paths moved
    // with SPY's 30 settled closes; the PIT vintages (ends 125..2036) were unchanged.
    {
      const FIX = {"structure":{"2040|2165":{"lbl":"6M","M":498,"gate":100,"T":125,"ncol":8,"tk":["A","AAPL","ABBV","ABNB","ABT","ACGL","ACN","ADBE","ADI","ADM","ADP","ADSK","AEE","AEP","AES","AFL","AIG","AIZ","AJG","AKAM","ALB","ALGN","ALL","ALLE","AMAT","AMCR","AMD","AME","AMGN","AMP","AMT","AMZN","ANET","AON","AOS","APA","APD","APH","APO","APP","APTV","ARE","ARES","ATO","AVB","AVGO","AVY","AWK","AXON","AXP","AZO","BA","BAC","BALL","BAX","BBY","BDX","BEN","BF-B","BG","BIIB","BKNG","BKR","BLDR","BLK","BMY","BR","BRK-B","BRO","BSX","BX","BXP","C","CAG","CAH","CARR","CASY","CAT","CB","CBOE","CBRE","CCI","CCL","CDNS","CDW","CEG","CF","CFG","CHD","CHRW","CHTR","CI","CIEN","CINF","CL","CLX","CMCSA","CME","CMG","CMI","CMS","CNC","CNP","COF","COHR","COIN","COO","COP","COR","COST","CPAY","CPB","CPRT","CPT","CRH","CRL","CRM","CRWD","CSCO","CSGP","CSX","CTAS","CTSH","CTVA","CVNA","CVS","CVX","D","DAL","DASH","DD","DDOG","DE","DECK","DELL","DG","DGX","DHI","DHR","DIS","DLR","DLTR","DOC","DOV","DOW","DPZ","DRI","DTE","DUK","DVA","DVN","DXCM","EBAY","ECL","ED","EFX","EG","EIX","EL","ELV","EME","EMR","EOG","EQIX","EQR","EQT","ERIE","ES","ESS","ETN","ETR","EVRG","EW","EXC","EXE","EXPD","EXPE","EXR","F","FANG","FAST","FCX","FDS","FDX","FE","FFIV","FICO","FIS","FISV","FITB","FIX","FOX","FOXA","FRT","FSLR","FTNT","FTV","GD","GDDY","GE","GEHC","GEN","GEV","GILD","GIS","GL","GLW","GM","GNRC","GOOG","GOOGL","GPC","GPN","GRMN","GS","GWW","HAL","HAS","HBAN","HCA","HD","HIG","HII","HLT","HON","HOOD","HPE","HPQ","HRL","HSIC","HST","HSY","HUBB","HUM","HWM","IBKR","IBM","ICE","IDXX","IEX","IFF","INCY","INTC","INTU","INVH","IP","IQV","IR","IRM","ISRG","IT","ITW","IVZ","J","JBHT","JBL","JCI","JKHY","JNJ","JPM","KDP","KEY","KEYS","KHC","KIM","KKR","KLAC","KMB","KMI","KO","KR","KVUE","L","LDOS","LEN","LH","LHX","LII","LIN","LITE","LLY","LMT","LNT","LOW","LRCX","LULU","LUV","LVS","LYB","LYV","MA","MAA","MAR","MAS","MCD","MCHP","MCK","MCO","MDLZ","MDT","MET","META","MGM","MKC","MLM","MMM","MNST","MO","MOS","MPC","MPWR","MRK","MRNA","MRSH","MS","MSCI","MSFT","MSI","MTB","MTD","MU","NCLH","NDAQ","NDSN","NEE","NEM","NFLX","NI","NKE","NOC","NOW","NRG","NSC","NTAP","NTRS","NUE","NVDA","NVR","NWS","NWSA","NXPI","O","ODFL","OKE","OMC","ON","ORCL","ORLY","OTIS","OXY","PANW","PAYX","PCAR","PCG","PEG","PEP","PFE","PFG","PG","PGR","PH","PHM","PKG","PLD","PLTR","PM","PNC","PNR","PNW","PODD","POOL","PPG","PPL","PRU","PSA","PSKY","PSX","PTC","PWR","PYPL","Q","QCOM","RCL","REG","REGN","RF","RJF","RL","RMD","ROK","ROL","ROP","ROST","RSG","RTX","RVTY","SBAC","SBUX","SCHW","SHW","SJM","SLB","SMCI","SNA","SNDK","SNPS","SO","SOLV","SPG","SPGI","SRE","STE","STLD","STT","STX","STZ","SW","SWK","SWKS","SYF","SYK","SYY","T","TAP","TDG","TDY","TECH","TEL","TER","TFC","TGT","TJX","TKO","TMO","TMUS","TPL","TPR","TRGP","TRMB","TROW","TRV","TSCO","TSLA","TSN","TT","TTD","TTWO","TXN","TXT","TYL","UAL","UBER","UDR","UHS","ULTA","UNH","UNP","UPS","URI","USB","V","VICI","VLO","VLTO","VMC","VRSK","VRSN","VRT","VRTX","VST","VTR","VTRS","VZ","WAB","WAT","WBD","WDAY","WDC","WEC","WELL","WFC","WM","WMB","WMT","WRB","WSM","WST","WTW","WY","WYNN","XEL","XOM","XYL","XYZ","YUM","ZBH","ZBRA","ZTS"],"gi":[7,-1,-1,-1,5,-1,1,1,0,4,1,1,-1,-1,-1,-1,-1,-1,1,-1,0,-1,-1,-1,0,2,0,0,-1,3,-1,-1,0,1,2,4,4,0,3,6,-1,-1,3,-1,-1,0,2,-1,6,3,-1,2,3,-1,5,-1,5,3,-1,4,-1,-1,4,2,3,-1,1,-1,1,5,3,-1,3,-1,-1,0,4,0,-1,1,-1,-1,2,6,1,0,4,3,-1,-1,-1,-1,0,-1,-1,-1,-1,1,-1,0,-1,-1,-1,3,0,6,5,4,-1,-1,-1,-1,1,-1,2,7,1,6,-1,1,-1,1,1,4,-1,-1,4,-1,2,-1,0,6,0,-1,-1,-1,7,2,7,-1,0,-1,-1,0,4,-1,-1,-1,-1,-1,4,5,-1,2,-1,1,-1,-1,-1,-1,0,0,4,0,-1,4,-1,-1,-1,0,-1,-1,-1,-1,4,-1,-1,-1,-1,4,-1,0,1,-1,-1,-1,1,1,1,3,0,-1,-1,-1,0,6,-1,-1,1,2,5,6,0,-1,-1,-1,0,-1,0,-1,-1,-1,-1,-1,3,-1,4,-1,3,-1,2,-1,-1,-1,2,6,-1,-1,-1,-1,-1,-1,0,-1,2,3,1,1,5,0,2,-1,0,1,-1,2,7,0,0,5,1,2,3,1,-1,0,0,1,-1,3,-1,3,0,-1,-1,3,0,-1,4,-1,-1,-1,-1,-1,2,7,-1,0,4,0,-1,-1,-1,2,0,-1,2,-1,4,-1,1,-1,-1,2,-1,0,-1,1,-1,5,3,-1,-1,-1,2,-1,-1,-1,-1,4,0,-1,-1,1,3,1,6,-1,3,7,0,2,1,0,-1,0,-1,-1,-1,-1,1,0,-1,-1,3,-1,0,2,1,1,0,-1,-1,4,1,0,6,-1,2,4,6,1,0,-1,-1,-1,-1,3,-1,-1,0,2,2,-1,6,-1,3,-1,-1,5,-1,2,-1,3,-1,-1,4,1,0,-1,0,0,2,-1,-1,3,3,2,5,0,-1,1,-1,-1,-1,7,-1,-1,3,2,-1,4,0,2,0,6,-1,5,-1,1,-1,5,-1,3,0,-1,2,0,0,3,5,-1,-1,-1,2,0,7,0,0,3,-1,-1,-1,7,-1,4,-1,4,1,-1,-1,-1,-1,-1,0,1,6,0,0,1,2,-1,-1,-1,-1,-1,-1,-1,-1,3,1,-1,4,1,2,1,1,0,-1,0,-1,-1,-1,0,7,4,1,0,-1,-1,3,-1,4,-1,-1,2,-1,1,2,-1,-1,4,2,-1,-1,5,-1,-1],"ti":[10,-1,45,-1,22,4,2,2,0,46,2,2,1,1,47,4,4,-1,8,-1,-1,-1,4,-1,0,11,0,14,45,23,24,25,48,8,26,3,49,-1,17,50,-1,-1,17,1,9,48,11,1,50,27,51,-1,5,-1,-1,-1,28,29,30,46,-1,31,32,6,29,-1,2,47,8,-1,17,-1,18,15,33,52,-1,0,4,53,-1,24,12,54,55,34,3,5,13,56,57,-1,0,4,13,13,57,53,-1,0,1,58,1,27,0,59,28,3,33,35,-1,15,-1,9,36,10,2,19,-1,60,20,-1,2,-1,-1,37,3,1,12,31,-1,19,61,-1,38,62,63,6,-1,-1,39,62,-1,-1,3,-1,-1,1,1,-1,3,-1,-1,11,1,64,4,1,-1,58,0,14,3,39,9,3,-1,1,9,0,1,1,-1,1,3,56,31,65,-1,3,-1,66,2,-1,1,-1,64,2,2,5,0,67,67,7,-1,19,-1,16,60,68,-1,-1,0,-1,15,-1,0,-1,0,25,25,-1,-1,-1,18,-1,32,-1,5,69,6,4,-1,70,-1,59,38,-1,-1,-1,-1,21,71,37,68,18,-1,72,-1,-1,11,-1,0,2,9,40,10,14,39,-1,2,26,29,-1,73,0,0,2,41,5,-1,5,0,15,7,17,0,13,3,21,35,13,4,-1,6,63,16,52,49,0,41,16,1,6,0,-1,12,74,3,-1,8,9,70,6,75,0,33,42,21,22,43,-1,-1,15,36,-1,-1,76,-1,3,0,41,-1,8,18,42,77,-1,5,-1,0,12,72,14,1,66,-1,1,-1,16,2,34,20,38,78,79,-1,6,80,80,0,7,73,3,-1,0,77,51,-1,3,19,2,-1,1,1,21,-1,43,13,4,71,6,40,-1,-1,76,5,-1,1,-1,-1,11,1,43,65,-1,3,2,0,-1,0,81,12,7,-1,5,23,82,-1,-1,-1,2,83,1,16,10,24,-1,23,11,-1,32,-1,26,0,54,1,-1,7,42,1,28,79,78,0,30,40,14,81,27,22,-1,44,30,-1,-1,-1,-1,0,5,-1,83,-1,10,44,-1,-1,3,55,-1,4,-1,-1,-1,0,-1,-1,0,-1,2,12,-1,9,69,-1,37,20,-1,20,5,8,7,3,-1,36,2,-1,0,-1,34,7,-1,44,61,10,-1,2,0,1,7,5,1,3,35,4,82,-1,8,-1,74,1,3,-1,-1,75,-1,-1,-1],"mi":[2,-1,0,2,4,0,2,2,1,0,2,2,0,0,0,0,0,0,2,1,-1,1,0,1,1,1,1,1,0,3,0,2,1,2,1,0,0,1,3,2,-1,5,3,0,0,1,1,0,2,3,0,1,3,1,4,2,4,3,0,0,0,2,0,1,3,0,2,0,2,4,3,0,3,0,0,1,0,1,0,0,2,0,1,2,2,1,0,3,0,1,0,5,1,0,0,0,0,0,2,1,0,5,0,3,1,3,4,0,0,0,2,0,2,0,1,2,2,2,1,2,1,2,2,0,-1,5,0,0,1,2,1,2,1,1,1,2,2,1,2,1,1,2,5,1,0,2,-1,0,0,5,0,4,-1,1,0,2,0,0,-1,5,1,1,0,1,0,0,0,0,0,1,0,0,-1,0,0,1,2,0,1,0,-1,1,2,-1,0,2,2,2,2,3,1,2,2,0,1,2,-1,6,2,1,4,2,1,0,0,0,1,1,1,2,2,1,2,4,3,-1,0,-1,3,-1,1,0,6,7,6,3,1,2,0,-1,7,0,1,5,1,3,2,2,4,1,1,-1,1,2,0,1,2,1,1,4,2,1,3,2,1,1,1,2,0,3,0,3,1,0,0,3,1,0,0,0,0,0,0,6,1,2,6,1,0,1,0,6,0,1,1,1,1,7,0,-1,2,0,7,1,0,1,0,2,0,4,3,2,7,0,1,1,-1,0,-1,0,1,0,3,2,3,2,2,-1,3,2,1,1,2,1,0,1,3,0,-1,6,2,1,1,1,3,-1,1,1,2,2,1,0,1,0,2,1,2,0,-1,0,2,2,1,0,0,0,0,3,0,0,1,1,1,0,2,0,3,-1,0,4,1,1,0,3,0,3,0,2,1,-1,1,1,1,0,0,3,3,1,4,1,0,2,0,0,6,2,0,2,3,1,0,0,1,1,1,2,0,4,0,2,0,4,-1,3,1,0,1,1,1,3,4,-1,0,0,6,1,2,1,1,3,-1,0,-1,2,0,0,1,0,2,-1,0,-1,1,0,1,2,2,1,1,2,1,2,0,-1,-1,5,1,-1,1,3,2,0,0,2,1,2,2,1,0,1,0,-1,0,1,2,-1,2,1,0,0,3,0,0,0,0,1,1,2,1,7,0,0,1,3,0,4,-1,4],"cName":["LRCX group \u00b7 0.52 (70)","PAYX group \u00b7 0.53 (50)","AMCR group \u00b7 0.46 (39)","KEY group \u00b7 0.51 (34)","CVX group \u00b7 0.63 (31)","MDT group \u00b7 0.46 (16)","CRWD group \u00b7 0.43 (15)","TMO group \u00b7 0.55 (11)"],"tName":["LRCX group \u00b7 0.69 (34)","LNT group \u00b7 0.76 (29)","WDAY group \u00b7 0.66 (20)","CVX group \u00b7 0.76 (20)","CB group \u00b7 0.73 (12)","FITB group \u00b7 0.78 (12)","PHM group \u00b7 0.73 (8)","REG group \u00b7 0.67 (8)","AON group \u00b7 0.72 (7)","EQR group \u00b7 0.83 (7)","TMO group \u00b7 0.61 (6)","SHW group \u00b7 0.61 (6)","CCL group \u00b7 0.72 (6)","KVUE group \u00b7 0.67 (6)","EMR group \u00b7 0.60 (5)","CAG group \u00b7 0.70 (5)","NOC group \u00b7 0.68 (5)","KKR group \u00b7 0.80 (4)","MS group \u00b7 0.70 (4)","FTNT group \u00b7 0.73 (4)","NSC group \u00b7 0.76 (4)","MDLZ group \u00b7 0.59 (4)","MDT group \u00b7 0.62 (3)","RJF group \u00b7 0.76 (3)","CCI group \u00b7 0.83 (3)","GOOG group \u00b7 0.79 (3)","ITW group \u00b7 0.62 (3)","COF group \u00b7 0.73 (3)","STE group \u00b7 0.58 (3)","IVZ group \u00b7 0.59 (3)","TAP group \u00b7 0.55 (3)","BKNG group \u00b7 0.64 (3)","SLB group \u00b7 0.67 (3)","MCK group \u00b7 0.67 (3)","VST group \u00b7 0.75 (3)","COST group \u00b7 0.68 (3)","VMC group \u00b7 0.75 (3)","UNH group \u00b7 0.60 (3)","DELL group \u00b7 0.63 (3)","DLR group \u00b7 0.67 (3)","IP group \u00b7 0.77 (3)","JNJ group \u00b7 0.58 (3)","MCO group \u00b7 0.76 (3)","MET group \u00b7 0.62 (3)","T group \u00b7 0.74 (3)","ABBV group \u00b7 0.54 (2)","ADM group \u00b7 0.81 (2)","AES group \u00b7 0.51 (2)","ANET group \u00b7 0.53 (2)","APD group \u00b7 0.68 (2)","APP group \u00b7 0.50 (2)","AZO group \u00b7 0.73 (2)","CARR group \u00b7 0.61 (2)","CBOE group \u00b7 0.66 (2)","CDNS group \u00b7 0.75 (2)","CDW group \u00b7 0.51 (2)","CHRW group \u00b7 0.51 (2)","CHTR group \u00b7 0.73 (2)","CNC group \u00b7 0.51 (2)","COIN group \u00b7 0.71 (2)","CSGP group \u00b7 0.60 (2)","DE group \u00b7 0.54 (2)","DG group \u00b7 0.60 (2)","DGX group \u00b7 0.69 (2)","EFX group \u00b7 0.59 (2)","EXR group \u00b7 0.81 (2)","FCX group \u00b7 0.61 (2)","FOX group \u00b7 0.99 (2)","GE group \u00b7 0.70 (2)","HCA group \u00b7 0.65 (2)","HLT group \u00b7 0.78 (2)","HUBB group \u00b7 0.50 (2)","ICE group \u00b7 0.60 (2)","JBHT group \u00b7 0.78 (2)","LVS group \u00b7 0.54 (2)","MCD group \u00b7 0.56 (2)","MO group \u00b7 0.58 (2)","MSFT group \u00b7 0.51 (2)","NTRS group \u00b7 0.72 (2)","NUE group \u00b7 0.85 (2)","NWS group \u00b7 0.97 (2)","QCOM group \u00b7 0.63 (2)","RL group \u00b7 0.54 (2)","ROST group \u00b7 0.60 (2)"],"mName":["ED group \u00b7 0.43 (153)","CAT group \u00b7 0.33 (132)","ADSK group \u00b7 0.37 (94)","KEY group \u00b7 0.42 (40)","STE group \u00b7 0.43 (18)","CVS group \u00b7 0.40 (9)","LMT group \u00b7 0.52 (9)","WYNN group \u00b7 0.38 (6)"],"nEdges":5397,"eHash":"85b1c5260a21831f","cHash":"b37733996657486b","anchors":{"A":[304.05591591021533,-304.0559159102155],"AMCR":[2.6329906181668095e-14,430.0],"CARR":[430.0,0.0],"DVN":[-430.0,5.265981236333619e-14],"GEHC":[-304.0559159102155,-304.0559159102154],"HOOD":[-7.898971854500427e-14,-430.0],"IT":[304.05591591021545,304.05591591021545],"LH":[304.05591591021533,-304.0559159102155],"MET":[-304.0559159102154,304.05591591021545],"NEM":[430.0,0.0],"PANW":[-7.898971854500427e-14,-430.0],"TDY":[430.0,0.0],"UAL":[2.6329906181668095e-14,430.0],"WBD":[-430.0,5.265981236333619e-14]}},"1662|2165":{"lbl":"2Y","M":509,"gate":126,"T":503,"ncol":8,"tk":["A","AAPL","ABBV","ABNB","ABT","ACGL","ACN","ADBE","ADI","ADM","ADP","ADSK","AEE","AEP","AES","AFL","AIG","AIZ","AJG","AKAM","ALB","ALGN","ALL","ALLE","AMAT","AMCR","AMD","AME","AMGN","AMP","AMT","AMZN","ANET","AON","AOS","APA","APD","APH","APO","APP","APTV","ARE","ARES","ATO","AVB","AVGO","AVY","AWK","AXON","AXP","AZO","BA","BAC","BALL","BAX","BBY","BDX","BEN","BF-B","BG","BIIB","BKNG","BKR","BLDR","BLK","BMY","BR","BRK-B","BRO","BSX","BWA","BX","BXP","C","CAG","CAH","CARR","CAT","CB","CBOE","CBRE","CCI","CCL","CDNS","CDW","CE","CEG","CF","CFG","CHD","CHRW","CHTR","CI","CIEN","CINF","CL","CLX","CMCSA","CME","CMG","CMI","CMS","CNC","CNP","COF","COIN","COO","COP","COR","COST","CPAY","CPB","CPRT","CPT","CRH","CRL","CRM","CRWD","CSCO","CSGP","CSX","CTAS","CTSH","CTVA","CVNA","CVS","CVX","CZR","D","DAL","DASH","DD","DDOG","DE","DECK","DELL","DG","DGX","DHI","DHR","DIS","DLR","DLTR","DOC","DOV","DOW","DPZ","DRI","DTE","DUK","DVA","DVN","DXCM","EBAY","ECL","ED","EFX","EG","EIX","EL","ELV","EME","EMN","EMR","ENPH","EOG","EPAM","EQIX","EQR","EQT","ERIE","ES","ESS","ETN","ETR","EVRG","EW","EXC","EXE","EXPD","EXPE","EXR","F","FANG","FAST","FCX","FDS","FDX","FE","FFIV","FICO","FIS","FISV","FITB","FIX","FOX","FOXA","FRT","FSLR","FTNT","FTV","GD","GDDY","GE","GEHC","GEN","GEV","GILD","GIS","GL","GLW","GM","GNRC","GOOG","GOOGL","GPC","GPN","GRMN","GS","GWW","HAL","HAS","HBAN","HCA","HD","HIG","HII","HLT","HON","HOOD","HPE","HPQ","HRL","HSIC","HST","HSY","HUBB","HUM","HWM","IBKR","IBM","ICE","IDXX","IEX","IFF","INCY","INTC","INTU","INVH","IP","IQV","IR","IRM","ISRG","IT","ITW","IVZ","J","JBHT","JBL","JCI","JKHY","JNJ","JPM","KDP","KEY","KEYS","KHC","KIM","KKR","KLAC","KMB","KMI","KMX","KO","KR","KVUE","L","LDOS","LEN","LH","LHX","LII","LIN","LKQ","LLY","LMT","LNT","LOW","LRCX","LULU","LUV","LVS","LW","LYB","LYV","MA","MAA","MAR","MAS","MCD","MCHP","MCK","MCO","MDLZ","MDT","MET","META","MGM","MHK","MKC","MKTX","MLM","MMM","MNST","MO","MOH","MOS","MPC","MPWR","MRK","MRNA","MRSH","MS","MSCI","MSFT","MSI","MTB","MTCH","MTD","MU","NCLH","NDAQ","NDSN","NEE","NEM","NFLX","NI","NKE","NOC","NOW","NRG","NSC","NTAP","NTRS","NUE","NVDA","NVR","NWS","NWSA","NXPI","O","ODFL","OKE","OMC","ON","ORCL","ORLY","OTIS","OXY","PANW","PAYC","PAYX","PCAR","PCG","PEG","PEP","PFE","PFG","PG","PGR","PH","PHM","PKG","PLD","PLTR","PM","PNC","PNR","PNW","PODD","POOL","PPG","PPL","PRU","PSA","PSKY","PSX","PTC","PWR","PYPL","Q","QCOM","RCL","REG","REGN","RF","RJF","RL","RMD","ROK","ROL","ROP","ROST","RSG","RTX","RVTY","SBAC","SBUX","SCHW","SHW","SJM","SLB","SMCI","SNA","SNDK","SNPS","SO","SOLV","SPG","SPGI","SRE","STE","STLD","STT","STX","STZ","SW","SWK","SWKS","SYF","SYK","SYY","T","TAP","TDG","TDY","TECH","TEL","TER","TFC","TFX","TGT","TJX","TKO","TMO","TMUS","TPL","TPR","TRGP","TRMB","TROW","TRV","TSCO","TSLA","TSN","TT","TTD","TTWO","TXN","TXT","TYL","UAL","UBER","UDR","UHS","ULTA","UNH","UNP","UPS","URI","USB","V","VICI","VLO","VLTO","VMC","VRSK","VRSN","VRTX","VST","VTR","VTRS","VZ","WAB","WAT","WBD","WDAY","WDC","WEC","WELL","WFC","WM","WMB","WMT","WRB","WSM","WST","WTW","WY","WYNN","XEL","XOM","XYL","XYZ","YUM","ZBH","ZBRA","ZTS"],"gi":[-1,-1,-1,-1,-1,-1,1,1,0,3,1,1,-1,-1,-1,-1,-1,-1,-1,-1,0,-1,-1,4,0,4,0,0,-1,2,-1,-1,0,-1,4,3,-1,0,2,6,-1,5,2,-1,5,0,4,-1,6,2,-1,-1,2,4,-1,-1,-1,2,-1,3,-1,-1,3,4,2,-1,1,-1,-1,-1,-1,2,5,2,-1,-1,-1,0,-1,-1,5,-1,7,6,-1,-1,0,3,2,-1,-1,-1,-1,0,-1,-1,-1,-1,-1,-1,0,-1,-1,-1,2,6,-1,3,-1,-1,1,-1,-1,5,4,-1,1,6,-1,1,-1,-1,1,3,-1,-1,3,-1,-1,7,-1,-1,6,-1,7,-1,-1,-1,4,-1,-1,-1,-1,5,0,3,-1,-1,-1,-1,-1,3,-1,-1,-1,-1,1,-1,-1,-1,-1,0,-1,0,-1,3,1,-1,5,3,-1,-1,5,0,-1,-1,-1,-1,3,-1,-1,-1,-1,3,-1,0,1,-1,-1,-1,1,1,1,2,0,-1,-1,5,-1,6,-1,-1,1,-1,-1,1,0,-1,-1,-1,0,-1,0,-1,-1,4,1,-1,2,-1,3,-1,2,-1,4,-1,-1,7,-1,6,-1,-1,-1,-1,7,-1,0,-1,-1,6,1,-1,-1,-1,4,-1,0,1,5,4,-1,-1,-1,-1,1,4,2,-1,-1,0,0,1,-1,2,-1,2,0,-1,5,2,0,-1,3,-1,-1,-1,-1,-1,-1,4,-1,-1,-1,-1,4,-1,-1,-1,4,0,-1,7,-1,-1,3,-1,-1,5,7,4,-1,0,-1,1,-1,-1,2,-1,-1,4,-1,-1,4,-1,-1,-1,-1,3,3,0,-1,-1,-1,2,1,6,-1,2,-1,-1,0,7,1,-1,-1,0,-1,-1,-1,-1,1,0,-1,-1,2,-1,0,4,-1,-1,0,-1,-1,3,-1,0,0,-1,-1,3,6,-1,1,-1,-1,-1,-1,-1,2,-1,-1,0,4,4,5,6,-1,2,-1,-1,-1,4,4,-1,2,-1,-1,3,6,0,1,0,0,7,5,-1,2,2,7,-1,0,-1,1,-1,-1,-1,-1,-1,-1,2,4,-1,3,0,-1,0,6,-1,-1,5,1,-1,-1,-1,2,0,-1,4,-1,0,2,-1,-1,-1,-1,-1,-1,-1,0,0,2,-1,-1,-1,-1,-1,-1,3,7,3,-1,2,-1,-1,-1,-1,0,1,6,0,-1,1,7,-1,5,-1,-1,-1,-1,-1,-1,2,-1,-1,3,-1,4,1,-1,-1,0,-1,-1,-1,0,-1,-1,1,0,-1,-1,2,-1,3,-1,-1,-1,-1,-1,4,-1,-1,3,-1,1,-1,-1,-1,-1],"ti":[6,-1,-1,-1,-1,2,20,9,10,42,7,9,0,0,-1,2,2,-1,14,-1,-1,-1,2,-1,1,-1,1,-1,-1,21,22,-1,23,14,-1,4,-1,43,16,-1,-1,-1,16,0,8,23,-1,0,-1,3,44,-1,11,-1,-1,-1,-1,-1,-1,42,-1,45,24,12,-1,-1,7,-1,14,-1,-1,16,-1,11,13,25,46,1,2,26,-1,22,27,47,-1,-1,28,-1,3,5,48,49,-1,1,2,5,-1,49,26,-1,1,0,29,0,3,30,-1,4,25,50,-1,13,-1,8,31,51,9,17,-1,-1,32,-1,20,-1,-1,-1,4,52,0,33,-1,-1,17,-1,-1,34,-1,53,12,6,-1,35,-1,-1,-1,54,-1,-1,0,0,-1,4,-1,-1,-1,0,-1,2,55,-1,29,1,-1,56,57,4,-1,35,8,58,-1,0,8,1,0,0,-1,0,58,48,45,59,-1,4,-1,-1,7,-1,0,-1,-1,60,7,3,1,61,61,36,57,17,-1,15,-1,62,-1,-1,1,-1,13,-1,1,-1,-1,63,63,-1,-1,-1,11,-1,24,-1,3,64,37,2,-1,65,-1,30,34,-1,-1,-1,-1,-1,-1,66,62,30,-1,-1,-1,-1,-1,-1,-1,9,8,38,51,-1,35,-1,20,-1,-1,-1,67,1,68,60,5,11,-1,3,1,13,36,16,1,5,18,-1,5,39,-1,2,-1,12,53,15,46,-1,-1,-1,15,0,37,1,-1,33,69,-1,54,-1,70,8,65,12,71,10,25,19,5,-1,40,-1,52,-1,13,26,31,-1,-1,72,29,-1,4,10,-1,-1,14,11,19,-1,-1,3,-1,6,1,27,19,-1,0,-1,-1,0,-1,15,9,28,32,34,73,74,23,12,75,75,10,0,67,18,-1,10,-1,44,-1,4,17,-1,7,-1,55,0,5,-1,40,5,2,-1,12,38,-1,-1,72,3,-1,0,-1,-1,-1,0,40,59,-1,4,-1,1,-1,1,76,27,36,-1,3,21,77,-1,56,-1,-1,78,39,15,6,22,-1,21,37,13,24,-1,-1,1,47,0,-1,-1,19,-1,-1,74,73,1,-1,38,79,76,3,-1,-1,41,-1,-1,-1,6,43,1,3,80,-1,78,-1,6,41,-1,77,18,-1,-1,2,-1,-1,-1,68,-1,-1,10,-1,7,33,-1,8,64,-1,66,32,-1,-1,3,70,0,4,-1,31,7,-1,-1,28,0,80,41,-1,6,-1,9,1,0,0,11,39,18,50,2,79,-1,14,-1,69,0,4,-1,-1,71,-1,-1,-1],"mi":[6,-1,7,-1,0,0,2,2,1,5,2,2,0,0,-1,0,0,0,0,-1,-1,-1,0,3,1,3,1,1,7,4,0,2,1,0,3,5,0,1,4,1,-1,0,4,0,0,1,3,0,1,4,0,-1,4,-1,-1,3,-1,4,0,5,7,-1,5,3,4,7,2,0,0,-1,3,4,-1,4,0,0,1,1,0,0,-1,0,3,2,-1,3,1,5,4,0,-1,-1,8,1,0,0,0,-1,0,-1,1,0,8,0,4,1,-1,5,0,0,-1,0,0,0,3,6,2,2,1,2,9,0,2,5,1,8,5,3,0,3,-1,1,2,-1,-1,1,-1,0,3,6,-1,1,-1,0,1,5,0,-1,0,0,-1,5,-1,-1,3,0,2,0,0,-1,8,1,5,1,-1,5,2,1,0,5,0,0,0,1,0,0,-1,0,5,-1,-1,0,-1,5,-1,1,2,-1,0,-1,2,2,2,4,1,2,2,0,-1,2,-1,0,2,1,-1,2,1,7,0,0,1,-1,1,2,2,-1,2,-1,4,-1,5,-1,4,-1,3,0,0,10,-1,1,1,1,0,-1,10,0,1,8,1,1,2,2,-1,-1,3,-1,1,2,0,3,6,3,1,-1,2,3,4,-1,-1,1,1,2,0,4,0,4,1,0,0,4,1,0,5,-1,0,0,0,0,0,3,0,0,3,0,-1,-1,0,0,3,1,-1,3,3,-1,5,-1,0,0,10,3,0,1,0,2,0,0,4,2,3,3,0,0,3,-1,0,0,8,5,5,1,7,-1,0,4,2,2,-1,4,-1,6,1,3,2,3,0,1,-1,0,-1,0,2,1,9,1,4,-1,1,3,2,2,1,0,-1,5,-1,1,1,0,-1,5,2,2,2,-1,0,0,0,7,4,0,0,1,3,3,0,1,0,4,-1,0,-1,3,3,0,4,0,-1,5,2,1,2,1,1,3,0,-1,4,4,3,-1,1,0,2,0,0,0,6,0,-1,4,3,0,5,1,-1,1,2,0,-1,0,2,0,-1,-1,4,1,0,3,3,1,4,0,-1,0,0,-1,1,6,1,1,4,0,-1,0,-1,6,0,5,3,5,2,4,0,-1,-1,0,1,2,1,1,-1,2,3,-1,0,-1,-1,8,9,-1,-1,4,0,0,5,2,3,2,0,-1,1,0,0,0,1,6,-1,2,1,0,0,4,0,5,0,0,3,-1,0,3,3,0,5,-1,1,0,-1,-1,-1],"cName":["FIX group \u00b7 0.63 (53)","FISV group \u00b7 0.52 (35)","CFG group \u00b7 0.49 (34)","COP group \u00b7 0.53 (28)","PHM group \u00b7 0.43 (28)","UDR group \u00b7 0.53 (16)","CRWD group \u00b7 0.38 (15)","CCL group \u00b7 0.44 (12)"],"tName":["WEC group \u00b7 0.74 (28)","FIX group \u00b7 0.84 (21)","HIG group \u00b7 0.68 (12)","CFG group \u00b7 0.72 (12)","COP group \u00b7 0.74 (11)","CL group \u00b7 0.66 (8)","A group \u00b7 0.59 (7)","ADP group \u00b7 0.64 (7)","EQR group \u00b7 0.79 (7)","WDAY group \u00b7 0.67 (6)","ADI group \u00b7 0.71 (6)","MS group \u00b7 0.63 (6)","PHM group \u00b7 0.74 (6)","GIS group \u00b7 0.68 (6)","MRSH group \u00b7 0.98 (5)","NOC group \u00b7 0.59 (5)","ARES group \u00b7 0.85 (4)","CRWD group \u00b7 0.62 (4)","KMI group \u00b7 0.71 (4)","SPGI group \u00b7 0.65 (4)","ACN group \u00b7 0.65 (3)","RJF group \u00b7 0.62 (3)","AMT group \u00b7 0.81 (3)","AVGO group \u00b7 0.55 (3)","SLB group \u00b7 0.68 (3)","MCK group \u00b7 0.70 (3)","CME group \u00b7 0.64 (3)","CCL group \u00b7 0.77 (3)","VST group \u00b7 0.76 (3)","CNC group \u00b7 0.66 (3)","HOOD group \u00b7 0.69 (3)","MLM group \u00b7 0.84 (3)","NSC group \u00b7 0.72 (3)","DAL group \u00b7 0.69 (3)","DELL group \u00b7 0.59 (3)","DLR group \u00b7 0.62 (3)","FRT group \u00b7 0.72 (3)","LOW group \u00b7 0.68 (3)","SW group \u00b7 0.62 (3)","RSG group \u00b7 0.69 (3)","MET group \u00b7 0.62 (3)","T group \u00b7 0.69 (3)","ADM group \u00b7 0.71 (2)","APH group \u00b7 0.51 (2)","AZO group \u00b7 0.79 (2)","BKNG group \u00b7 0.57 (2)","CARR group \u00b7 0.57 (2)","CDNS group \u00b7 0.65 (2)","CHRW group \u00b7 0.53 (2)","CHTR group \u00b7 0.63 (2)","COST group \u00b7 0.64 (2)","CRL group \u00b7 0.62 (2)","CZR group \u00b7 0.56 (2)","DGX group \u00b7 0.65 (2)","DOW group \u00b7 0.86 (2)","EIX group \u00b7 0.73 (2)","EMR group \u00b7 0.52 (2)","ENPH group \u00b7 0.50 (2)","EQT group \u00b7 0.85 (2)","EXR group \u00b7 0.84 (2)","FIS group \u00b7 0.53 (2)","FOX group \u00b7 0.98 (2)","GE group \u00b7 0.62 (2)","GOOG group \u00b7 1.00 (2)","HCA group \u00b7 0.70 (2)","HLT group \u00b7 0.74 (2)","HUM group \u00b7 0.53 (2)","JBHT group \u00b7 0.60 (2)","JCI group \u00b7 0.56 (2)","LVS group \u00b7 0.61 (2)","MA group \u00b7 0.81 (2)","MCD group \u00b7 0.55 (2)","MO group \u00b7 0.60 (2)","NTRS group \u00b7 0.63 (2)","NUE group \u00b7 0.81 (2)","NWS group \u00b7 0.94 (2)","QCOM group \u00b7 0.52 (2)","RL group \u00b7 0.52 (2)","ROST group \u00b7 0.56 (2)","SWK group \u00b7 0.58 (2)","TFX group \u00b7 0.59 (2)"],"mName":["ED group \u00b7 0.45 (140)","FIX group \u00b7 0.50 (74)","FISV group \u00b7 0.42 (53)","CRH group \u00b7 0.34 (46)","CFG group \u00b7 0.49 (34)","COP group \u00b7 0.51 (29)","TMO group \u00b7 0.56 (9)","AMGN group \u00b7 0.44 (7)","ELV group \u00b7 0.53 (7)","NSC group \u00b7 0.72 (3)","MAR group \u00b7 0.57 (3)"],"nEdges":3882,"eHash":"da40c938d2102f28","cHash":"66efea8d95237878","anchors":{"AMCR":[-430.0,5.265981236333619e-14],"CMI":[430.0,0.0],"MSFT":[-7.898971854500427e-14,-430.0],"NXPI":[430.0,0.0],"PLTR":[-7.898971854500427e-14,-430.0],"ROK":[430.0,0.0],"STX":[430.0,0.0]}},"2103|2165":{"lbl":"3M","M":501,"gate":49,"T":62,"ncol":8,"tk":["A","AAPL","ABBV","ABNB","ABT","ACGL","ACN","ADBE","ADI","ADM","ADP","ADSK","AEE","AEP","AES","AFL","AIG","AIZ","AJG","AKAM","ALB","ALGN","ALL","ALLE","AMAT","AMCR","AMD","AME","AMGN","AMP","AMT","AMZN","ANET","AON","AOS","APA","APD","APH","APO","APP","APTV","ARE","ARES","ATO","AVB","AVGO","AVY","AWK","AXON","AXP","AZO","BA","BAC","BALL","BAX","BBY","BDX","BEN","BF-B","BG","BIIB","BKNG","BKR","BLDR","BLK","BMY","BNY","BR","BRK-B","BRO","BSX","BX","BXP","C","CAG","CAH","CARR","CASY","CAT","CB","CBOE","CBRE","CCI","CCL","CDNS","CDW","CEG","CF","CFG","CHD","CHRW","CHTR","CI","CIEN","CINF","CL","CLX","CMCSA","CME","CMG","CMI","CMS","CNC","CNP","COF","COHR","COIN","COO","COP","COR","COST","CPAY","CPB","CPRT","CPT","CRH","CRL","CRM","CRWD","CSCO","CSGP","CSX","CTAS","CTSH","CTVA","CVNA","CVS","CVX","D","DAL","DASH","DD","DDOG","DE","DECK","DELL","DG","DGX","DHI","DHR","DIS","DLR","DLTR","DOC","DOV","DOW","DPZ","DRI","DTE","DUK","DVA","DVN","DXCM","EBAY","ECL","ED","EFX","EG","EIX","EL","ELV","EME","EMR","EOG","EQIX","EQR","EQT","ERIE","ES","ESS","ETN","ETR","EVRG","EW","EXC","EXE","EXPD","EXPE","EXR","F","FANG","FAST","FCX","FDS","FDX","FDXF","FE","FFIV","FICO","FIS","FISV","FITB","FIX","FOX","FOXA","FRT","FSLR","FTNT","FTV","GD","GDDY","GE","GEHC","GEN","GEV","GILD","GIS","GL","GLW","GM","GNRC","GOOG","GOOGL","GPC","GPN","GRMN","GS","GWW","HAL","HAS","HBAN","HCA","HD","HIG","HII","HLT","HON","HOOD","HPE","HPQ","HRL","HSIC","HST","HSY","HUBB","HUM","HWM","IBKR","IBM","ICE","IDXX","IEX","IFF","INCY","INTC","INTU","INVH","IP","IQV","IR","IRM","ISRG","IT","ITW","IVZ","J","JBHT","JBL","JCI","JKHY","JNJ","JPM","KDP","KEY","KEYS","KHC","KIM","KKR","KLAC","KMB","KMI","KO","KR","KVUE","L","LDOS","LEN","LH","LHX","LII","LIN","LITE","LLY","LMT","LNT","LOW","LRCX","LULU","LUV","LVS","LYB","LYV","MA","MAA","MAR","MAS","MCD","MCHP","MCK","MCO","MDLZ","MDT","MET","META","MGM","MKC","MLM","MMM","MNST","MO","MOS","MPC","MPWR","MRK","MRNA","MRSH","MS","MSCI","MSFT","MSI","MTB","MTD","MU","NCLH","NDAQ","NDSN","NEE","NEM","NFLX","NI","NKE","NOC","NOW","NRG","NSC","NTAP","NTRS","NUE","NVDA","NVR","NWS","NWSA","NXPI","O","ODFL","OKE","OMC","ON","ORCL","ORLY","OTIS","OXY","PANW","PAYX","PCAR","PCG","PEG","PEP","PFE","PFG","PG","PGR","PH","PHM","PKG","PLD","PLTR","PM","PNC","PNR","PNW","PODD","POOL","PPG","PPL","PRU","PSA","PSKY","PSX","PTC","PWR","PYPL","Q","QCOM","RCL","REG","REGN","RF","RJF","RL","RMD","ROK","ROL","ROP","ROST","RSG","RTX","RVTY","SBAC","SBUX","SCHW","SHW","SJM","SLB","SMCI","SNA","SNDK","SNPS","SO","SOLV","SPG","SPGI","SRE","STE","STLD","STT","STX","STZ","SW","SWK","SWKS","SYF","SYK","SYY","T","TAP","TDG","TDY","TECH","TEL","TER","TFC","TGT","TJX","TKO","TMO","TMUS","TPL","TPR","TRGP","TRMB","TROW","TRV","TSCO","TSLA","TSN","TT","TTD","TTWO","TXN","TXT","TYL","UAL","UBER","UDR","UHS","ULTA","UNH","UNP","UPS","URI","USB","V","VEEV","VICI","VLO","VLTO","VMC","VRSK","VRSN","VRT","VRTX","VST","VTR","VTRS","VZ","WAB","WAT","WBD","WDAY","WDC","WEC","WELL","WFC","WM","WMB","WMT","WRB","WSM","WST","WTW","WY","WYNN","XEL","XOM","XYL","XYZ","YUM","ZBH","ZBRA","ZTS"],"gi":[6,-1,-1,7,5,-1,1,1,0,4,1,1,-1,-1,4,-1,-1,-1,-1,0,0,7,-1,6,0,2,0,0,-1,3,1,-1,0,-1,2,4,-1,0,3,-1,0,-1,3,-1,-1,0,2,-1,-1,3,-1,3,3,5,-1,-1,5,3,-1,4,-1,7,4,2,3,-1,3,1,-1,-1,5,3,-1,3,-1,-1,0,4,0,-1,1,-1,1,2,0,1,0,4,3,-1,-1,-1,-1,0,-1,-1,-1,-1,1,-1,0,-1,-1,-1,3,0,-1,5,4,-1,-1,1,-1,5,-1,2,6,1,0,0,1,-1,5,1,-1,-1,-1,4,-1,2,7,0,0,2,7,0,-1,6,2,6,7,-1,-1,-1,0,4,1,-1,-1,-1,-1,4,5,-1,2,-1,1,-1,-1,-1,-1,0,0,4,-1,-1,4,-1,-1,-1,0,-1,-1,1,-1,4,-1,7,-1,-1,4,5,0,1,-1,-1,-1,0,1,1,1,3,0,-1,-1,-1,0,0,2,-1,1,-1,1,1,0,-1,-1,-1,0,-1,0,-1,-1,5,1,1,3,0,4,-1,3,5,2,-1,-1,-1,-1,-1,0,1,-1,-1,-1,-1,0,-1,-1,3,1,1,5,0,7,-1,0,1,-1,2,6,2,-1,5,1,2,3,-1,-1,0,0,1,-1,3,-1,3,0,-1,-1,3,0,-1,4,-1,-1,-1,-1,-1,2,6,-1,2,-1,0,-1,-1,-1,2,0,7,2,-1,4,-1,1,-1,-1,2,-1,0,-1,1,-1,5,-1,-1,1,-1,2,-1,-1,-1,-1,4,0,-1,-1,-1,3,1,1,-1,3,6,0,2,1,0,-1,0,7,-1,7,-1,1,0,-1,0,3,-1,0,2,1,1,0,-1,-1,4,1,0,0,-1,5,4,0,1,2,-1,-1,-1,-1,-1,-1,-1,-1,2,2,-1,-1,-1,3,2,-1,-1,2,2,-1,-1,-1,7,4,1,0,1,0,0,2,-1,-1,3,3,-1,5,0,-1,1,-1,-1,-1,6,1,-1,3,2,-1,4,0,2,0,0,-1,5,-1,1,-1,5,-1,3,0,-1,2,2,0,3,5,-1,-1,-1,-1,0,6,0,0,3,-1,-1,-1,6,-1,4,-1,4,1,-1,-1,-1,0,-1,0,1,-1,0,0,1,2,7,-1,5,-1,-1,-1,-1,0,3,1,1,-1,4,5,2,1,1,0,-1,0,-1,-1,-1,2,6,4,1,0,-1,-1,3,-1,4,-1,-1,2,6,1,-1,-1,-1,4,2,-1,-1,5,-1,5],"ti":[12,-1,18,52,13,4,2,2,0,3,2,2,1,1,-1,4,4,4,4,-1,-1,-1,4,-1,0,5,0,0,53,26,27,28,29,4,19,3,54,0,11,55,56,-1,11,1,7,-1,57,1,55,30,58,-1,6,-1,-1,31,13,11,59,3,60,61,32,5,11,60,6,2,-1,4,-1,11,-1,6,16,33,62,-1,0,4,20,-1,27,14,63,64,34,3,8,15,21,65,66,0,4,15,15,65,20,-1,0,1,22,1,30,0,35,-1,3,33,36,2,16,-1,7,37,12,2,23,29,2,38,-1,2,-1,-1,66,3,-1,14,-1,39,23,40,-1,24,59,67,5,-1,-1,41,31,9,68,3,-1,-1,1,1,69,3,-1,-1,57,1,2,4,1,-1,22,0,42,3,41,7,3,4,1,7,0,1,1,-1,1,3,21,61,7,-1,3,-1,39,2,-1,-1,1,29,-1,2,2,8,0,70,70,9,43,23,19,17,44,71,72,2,0,-1,16,73,0,-1,0,28,28,74,44,72,6,-1,32,-1,8,75,5,4,-1,76,-1,35,24,-1,31,-1,-1,-1,0,22,71,6,-1,20,45,68,77,53,0,2,7,46,12,-1,41,-1,2,47,11,-1,21,0,0,2,18,6,78,8,0,16,9,11,0,15,3,10,36,15,4,-1,5,67,17,19,54,0,18,17,1,5,0,-1,14,79,3,-1,25,7,76,19,48,0,33,49,10,13,50,-1,64,16,37,-1,78,10,-1,3,0,18,-1,4,6,49,-1,-1,8,12,0,14,20,42,1,39,-1,1,77,17,2,34,38,24,6,80,-1,5,25,25,0,9,21,3,-1,0,24,58,74,3,23,2,40,1,1,10,-1,50,15,4,-1,5,46,-1,-1,10,8,-1,1,69,-1,5,1,50,7,-1,3,-1,0,-1,0,43,14,9,-1,8,26,-1,45,56,73,2,81,10,17,82,27,-1,26,5,10,32,-1,47,0,63,1,-1,9,49,1,13,80,6,0,83,46,5,43,30,13,48,51,83,-1,0,82,42,0,8,-1,81,-1,12,51,-1,-1,3,44,-1,4,-1,-1,-1,0,-1,-1,0,-1,2,14,52,7,75,-1,22,38,-1,62,8,25,2,9,3,-1,37,2,-1,0,-1,34,9,-1,51,40,12,-1,2,0,1,9,6,10,3,36,4,5,-1,-1,-1,79,1,3,47,35,48,13,-1,45],"mi":[2,0,0,0,0,0,0,0,1,0,0,0,0,0,0,0,0,0,0,1,1,2,0,2,1,2,1,1,0,0,0,2,1,0,2,0,0,1,1,1,1,0,1,0,0,1,2,0,1,2,0,2,1,2,0,2,0,1,0,0,0,2,0,2,1,0,1,0,0,0,0,1,0,1,0,0,1,0,1,0,0,0,0,2,1,0,1,0,1,0,1,0,0,1,0,0,2,0,0,0,1,0,0,0,2,1,1,0,0,0,0,0,0,0,0,2,2,0,1,1,0,1,0,0,0,2,0,0,0,2,2,1,1,1,2,1,2,0,2,2,0,1,2,0,1,0,0,0,0,0,0,0,0,0,2,0,0,0,0,2,0,1,1,0,1,0,0,0,0,0,1,0,0,-1,0,0,1,2,0,1,0,2,1,0,1,1,0,1,0,0,0,1,1,0,0,0,1,1,2,1,0,2,0,0,1,0,0,0,1,1,1,2,2,2,0,0,1,1,0,-1,1,0,2,0,1,0,2,1,1,0,2,2,0,0,1,0,1,1,0,0,0,1,2,0,1,0,0,2,0,2,1,0,0,2,1,1,1,1,1,0,0,1,0,1,1,0,0,1,1,0,0,0,0,0,0,0,2,0,1,2,0,1,0,1,0,2,1,2,2,0,0,0,0,0,0,2,0,1,0,0,0,0,0,2,0,0,2,-1,0,0,-1,0,1,0,1,0,1,0,0,0,1,2,1,2,0,1,0,1,0,0,2,1,0,1,0,1,1,1,1,2,0,0,1,0,1,0,0,1,1,0,2,0,1,0,1,0,0,0,0,0,0,0,1,2,2,0,1,0,1,0,0,0,2,2,0,0,0,-1,0,0,1,0,1,1,2,0,0,1,0,2,0,1,0,0,0,0,1,2,0,0,0,2,0,0,1,2,1,1,0,0,0,0,0,0,1,1,1,0,2,2,1,2,0,0,0,0,2,1,2,1,1,1,0,0,2,2,0,0,2,0,0,1,0,0,1,0,1,0,0,1,1,0,2,0,0,0,-1,0,0,1,1,1,0,0,0,0,0,2,0,0,1,0,1,0,0,0,1,2,0,0,1,0,0,1,0,0,0,0,2,2,0,2,0,0,0,2,2,0,0,1,0],"cName":["LRCX group \u00b7 0.55 (77)","ADP group \u00b7 0.53 (57)","PHM group \u00b7 0.52 (39)","KEY group \u00b7 0.46 (33)","COP group \u00b7 0.67 (29)","STE group \u00b7 0.46 (23)","TMO group \u00b7 0.55 (13)","BKNG group \u00b7 0.41 (13)"],"tName":["TER group \u00b7 0.74 (38)","WEC group \u00b7 0.79 (26)","ADP group \u00b7 0.67 (24)","CVX group \u00b7 0.75 (22)","CB group \u00b7 0.75 (18)","PHM group \u00b7 0.72 (12)","MS group \u00b7 0.64 (10)","MAA group \u00b7 0.76 (9)","FITB group \u00b7 0.85 (9)","O group \u00b7 0.71 (9)","MDLZ group \u00b7 0.65 (8)","KKR group \u00b7 0.68 (7)","TMO group \u00b7 0.64 (6)","MDT group \u00b7 0.61 (6)","DAL group \u00b7 0.73 (6)","KVUE group \u00b7 0.74 (6)","CAG group \u00b7 0.73 (5)","GD group \u00b7 0.73 (5)","JNJ group \u00b7 0.63 (4)","LII group \u00b7 0.67 (4)","CME group \u00b7 0.64 (4)","JBHT group \u00b7 0.59 (4)","CNC group \u00b7 0.69 (4)","CRWD group \u00b7 0.71 (4)","DELL group \u00b7 0.65 (4)","NWSA group \u00b7 0.70 (4)","RJF group \u00b7 0.79 (3)","CCI group \u00b7 0.90 (3)","GOOG group \u00b7 0.84 (3)","ANET group \u00b7 0.56 (3)","COF group \u00b7 0.69 (3)","DLTR group \u00b7 0.66 (3)","SLB group \u00b7 0.69 (3)","COR group \u00b7 0.71 (3)","VST group \u00b7 0.80 (3)","COIN group \u00b7 0.59 (3)","COST group \u00b7 0.68 (3)","VMC group \u00b7 0.85 (3)","NSC group \u00b7 0.89 (3)","NEM group \u00b7 0.63 (3)","DE group \u00b7 0.59 (3)","EQIX group \u00b7 0.76 (3)","EMR group \u00b7 0.58 (3)","QCOM group \u00b7 0.67 (3)","GPN group \u00b7 0.52 (3)","IDXX group \u00b7 0.55 (3)","IP group \u00b7 0.81 (3)","ITW group \u00b7 0.69 (3)","SYY group \u00b7 0.54 (3)","MCO group \u00b7 0.80 (3)","MET group \u00b7 0.75 (3)","VZ group \u00b7 0.76 (3)","ABNB group \u00b7 0.58 (2)","AMGN group \u00b7 0.54 (2)","APD group \u00b7 0.63 (2)","APP group \u00b7 0.57 (2)","APTV group \u00b7 0.59 (2)","AVY group \u00b7 0.60 (2)","AZO group \u00b7 0.74 (2)","BF-B group \u00b7 0.51 (2)","BIIB group \u00b7 0.58 (2)","BKNG group \u00b7 0.73 (2)","CARR group \u00b7 0.57 (2)","CDNS group \u00b7 0.69 (2)","CDW group \u00b7 0.57 (2)","CHTR group \u00b7 0.69 (2)","CI group \u00b7 0.51 (2)","DGX group \u00b7 0.75 (2)","DOV group \u00b7 0.51 (2)","DVA group \u00b7 0.63 (2)","FOX group \u00b7 0.99 (2)","GE group \u00b7 0.65 (2)","GEHC group \u00b7 0.69 (2)","GL group \u00b7 0.51 (2)","GPC group \u00b7 0.51 (2)","HCA group \u00b7 0.76 (2)","HLT group \u00b7 0.79 (2)","IFF group \u00b7 0.50 (2)","KDP group \u00b7 0.50 (2)","LVS group \u00b7 0.71 (2)","NUE group \u00b7 0.87 (2)","ROST group \u00b7 0.60 (2)","RVTY group \u00b7 0.60 (2)","STZ group \u00b7 0.69 (2)"],"mName":["RSG group \u00b7 0.33 (276)","FIX group \u00b7 0.36 (138)","PHM group \u00b7 0.34 (81)"],"nEdges":8365,"eHash":"edb52dbd817f98ea","cHash":"d1629df4f5415acf","anchors":{"A":[-7.898971854500427e-14,-430.0],"AMCR":[2.6329906181668095e-14,430.0],"CMI":[430.0,0.0],"EXE":[-430.0,5.265981236333619e-14],"GDDY":[304.05591591021545,304.05591591021545],"NDSN":[430.0,0.0],"OTIS":[-304.0559159102155,-304.0559159102154],"SCHW":[-304.0559159102154,304.05591591021545],"TXT":[430.0,0.0],"ZTS":[-304.0559159102155,-304.0559159102154]}},"2145|2165":{"lbl":"1M","M":0,"gate":40,"T":20,"ncol":1,"tk":[],"gi":[],"ti":[],"mi":[],"cName":[],"tName":[],"mName":[],"nEdges":0,"eHash":"da39a3ee5e6b4b0d","cHash":"da39a3ee5e6b4b0d","anchors":{}},"1000|1252":{"lbl":"2022 1y","M":466,"gate":126,"T":252,"ncol":8,"tk":["A","AAL","AAP","AAPL","ABBV","ABT","ACN","ADBE","ADI","ADM","ADP","ADSK","AEE","AEP","AES","AFL","AIG","AIZ","AJG","AKAM","ALB","ALGN","ALK","ALL","ALLE","AMAT","AMCR","AMD","AME","AMGN","AMP","AMT","AMZN","ANET","AON","AOS","APA","APD","APH","APTV","ARE","ATO","AVB","AVGO","AVY","AWK","AXP","AZO","BA","BAC","BALL","BAX","BBWI","BBY","BDX","BEN","BF-B","BIIB","BIO","BKNG","BKR","BLK","BMY","BR","BRK-B","BRO","BSX","BWA","BXP","C","CAG","CAH","CARR","CAT","CB","CBOE","CBRE","CCI","CCL","CDNS","CDW","CE","CEG","CF","CFG","CHD","CHRW","CHTR","CI","CINF","CL","CLX","CMCSA","CME","CMG","CMI","CMS","CNC","CNP","COF","COO","COP","COST","CPB","CPRT","CPT","CRL","CRM","CSCO","CSX","CTAS","CTSH","CTVA","CVS","CVX","CZR","D","DAL","DD","DE","DG","DGX","DHI","DHR","DIS","DLR","DLTR","DOC","DOV","DOW","DPZ","DRI","DTE","DUK","DVA","DVN","DXC","DXCM","EBAY","ECL","ED","EFX","EIX","EL","EMN","EMR","ENPH","EOG","EPAM","EQIX","EQR","ES","ESS","ETN","ETR","ETSY","EVRG","EW","EXC","EXPD","EXPE","EXR","F","FANG","FAST","FCX","FDS","FDX","FE","FFIV","FIS","FISV","FITB","FMC","FOX","FOXA","FRT","FTNT","FTV","GD","GE","GILD","GIS","GL","GLW","GM","GNRC","GOOG","GOOGL","GPC","GPN","GRMN","GS","GWW","HAL","HAS","HBAN","HCA","HD","HIG","HII","HLT","HON","HPE","HPQ","HRL","HSIC","HST","HSY","HUM","HWM","IBM","ICE","IDXX","IEX","IFF","ILMN","INCY","INTC","INTU","INVH","IP","IQV","IR","IRM","ISRG","IT","ITW","IVZ","J","JBHT","JCI","JKHY","JNJ","JPM","KDP","KEY","KEYS","KHC","KIM","KLAC","KMB","KMI","KMX","KO","KR","L","LDOS","LEN","LH","LHX","LIN","LKQ","LLY","LMT","LNC","LNT","LOW","LRCX","LUMN","LUV","LVS","LW","LYB","LYV","MA","MAA","MAR","MAS","MCD","MCHP","MCK","MCO","MDLZ","MDT","MET","META","MGM","MHK","MKC","MKTX","MLM","MMM","MNST","MO","MOH","MOS","MPC","MPWR","MRK","MRNA","MS","MSCI","MSFT","MSI","MTB","MTCH","MTD","MU","NCLH","NDAQ","NDSN","NEE","NEM","NFLX","NI","NKE","NOC","NOW","NRG","NSC","NTAP","NTRS","NUE","NVDA","NVR","NWL","NWS","NWSA","NXPI","O","ODFL","OGN","OKE","OMC","ON","ORCL","ORLY","OTIS","OXY","PAYC","PAYX","PCAR","PEG","PEP","PFE","PFG","PG","PGR","PH","PHM","PKG","PLD","PM","PNC","PNR","PNW","POOL","PPG","PPL","PRU","PSA","PSX","PTC","PVH","PWR","PYPL","QCOM","QRVO","RCL","REG","REGN","RF","RHI","RJF","RL","RMD","ROK","ROL","ROP","ROST","RSG","RTX","SBAC","SBUX","SCHW","SEDG","SHW","SJM","SLB","SNA","SNPS","SO","SPG","SPGI","SRE","STE","STT","STX","STZ","SWK","SWKS","SYF","SYK","SYY","T","TAP","TDG","TDY","TECH","TEL","TER","TFC","TFX","TGT","TJX","TMO","TMUS","TPR","TRMB","TROW","TRV","TSCO","TSLA","TSN","TT","TTWO","TXN","TXT","TYL","UAL","UDR","UHS","ULTA","UNH","UNP","UPS","URI","USB","V","VFC","VICI","VLO","VMC","VNO","VRSK","VRSN","VRTX","VTR","VTRS","VZ","WAB","WAT","WBD","WDC","WEC","WELL","WFC","WHR","WM","WMB","WMT","WRB","WST","WTW","WY","WYNN","XEL","XOM","XRAY","XYL","YUM","ZBH","ZBRA","ZION","ZTS"],"gi":[4,2,-1,0,-1,-1,0,0,0,3,5,0,-1,-1,-1,1,1,1,5,-1,0,0,2,1,7,0,-1,0,6,-1,1,-1,0,0,5,-1,3,-1,0,2,-1,-1,-1,0,6,-1,1,-1,-1,1,-1,-1,-1,7,-1,-1,-1,-1,4,2,3,-1,-1,5,1,5,-1,2,-1,1,-1,-1,6,-1,1,5,-1,-1,2,0,-1,-1,-1,3,1,-1,-1,-1,-1,1,-1,-1,-1,5,2,-1,-1,-1,-1,1,-1,3,-1,-1,0,-1,4,0,-1,-1,5,-1,3,-1,3,2,-1,2,-1,-1,-1,-1,7,4,-1,-1,-1,-1,6,-1,-1,2,-1,-1,-1,3,-1,4,-1,-1,-1,4,-1,-1,-1,-1,0,3,-1,-1,-1,-1,-1,6,-1,0,-1,-1,-1,-1,2,-1,2,3,6,-1,5,-1,-1,-1,-1,-1,1,3,-1,-1,-1,4,6,-1,-1,-1,-1,1,-1,2,0,0,0,-1,-1,7,1,6,3,-1,1,-1,7,1,-1,2,-1,-1,-1,-1,-1,2,-1,-1,-1,-1,5,4,6,-1,4,-1,0,0,-1,-1,4,6,-1,4,-1,6,-1,-1,-1,6,-1,-1,1,-1,1,0,-1,-1,0,-1,3,-1,-1,-1,1,-1,7,-1,-1,-1,-1,-1,-1,-1,-1,7,0,-1,2,2,-1,-1,2,-1,-1,2,7,-1,0,-1,4,-1,-1,1,0,2,2,-1,-1,-1,-1,-1,-1,-1,3,3,0,-1,-1,1,4,0,-1,1,0,4,0,2,5,6,-1,-1,-1,-1,-1,-1,0,-1,-1,-1,1,-1,0,7,7,-1,-1,0,-1,-1,-1,3,-1,0,-1,-1,6,3,0,5,-1,-1,-1,-1,1,-1,1,6,7,-1,-1,-1,1,7,-1,7,2,-1,1,-1,3,0,2,-1,0,0,0,2,-1,-1,1,-1,1,2,-1,-1,5,5,-1,-1,-1,-1,-1,1,0,7,-1,3,-1,0,-1,-1,4,-1,-1,1,-1,-1,-1,0,1,-1,-1,-1,-1,-1,-1,4,0,0,1,-1,7,-1,4,-1,2,0,-1,1,-1,0,-1,6,-1,0,-1,0,2,-1,-1,-1,-1,-1,-1,-1,1,-1,2,-1,3,-1,-1,5,5,-1,-1,-1,-1,-1,4,-1,0,-1,-1,1,7,-1,3,-1,1,4,5,-1,2,-1,3,-1,6,-1,-1,0,1,4],"ti":[20,6,-1,-1,8,-1,-1,-1,3,21,33,7,0,0,-1,10,10,-1,22,-1,-1,-1,6,34,-1,3,-1,3,35,8,23,14,-1,-1,22,-1,2,-1,-1,16,36,0,5,3,-1,0,24,25,-1,11,-1,-1,-1,-1,-1,26,-1,-1,27,15,2,-1,8,-1,-1,22,-1,16,37,11,1,17,38,39,12,-1,-1,14,6,7,-1,40,-1,21,4,1,-1,41,17,12,1,1,41,42,-1,43,0,18,0,24,-1,2,-1,1,-1,5,44,7,-1,28,-1,-1,45,17,2,46,0,6,-1,39,47,48,13,27,-1,14,47,19,-1,49,-1,-1,0,0,-1,2,-1,-1,-1,-1,0,-1,0,-1,40,-1,50,2,-1,14,5,0,5,35,0,-1,0,-1,-1,-1,15,5,16,2,51,-1,52,-1,0,-1,29,-1,4,45,53,53,30,-1,54,9,-1,-1,1,10,-1,16,-1,31,31,25,29,-1,11,51,2,-1,4,55,56,12,9,15,-1,57,57,1,-1,15,1,18,-1,-1,42,58,-1,-1,-1,59,-1,7,5,60,44,61,-1,-1,-1,-1,26,-1,62,-1,-1,8,11,1,4,-1,1,30,3,1,2,-1,1,63,12,9,13,48,9,-1,-1,8,9,29,0,56,3,-1,6,64,-1,49,-1,65,5,15,13,1,3,17,66,1,-1,10,-1,46,-1,1,-1,67,-1,-1,68,18,21,2,3,8,-1,11,-1,31,-1,4,-1,20,69,6,-1,-1,-1,-1,-1,0,-1,9,7,-1,28,-1,-1,-1,3,13,-1,70,70,3,19,62,-1,2,-1,3,-1,25,-1,2,7,33,43,0,1,8,10,1,34,61,13,60,36,68,4,71,0,71,-1,0,10,5,2,-1,32,-1,-1,3,3,6,30,-1,4,-1,23,32,-1,-1,-1,-1,72,0,9,14,-1,23,50,-1,1,2,-1,7,0,-1,66,0,-1,-1,-1,-1,-1,3,24,-1,-1,-1,-1,-1,-1,58,-1,3,4,-1,-1,72,27,-1,32,-1,26,12,-1,-1,-1,38,-1,3,-1,7,6,5,55,-1,18,28,-1,-1,4,65,-1,-1,2,67,37,52,-1,59,19,-1,-1,-1,20,-1,69,0,19,11,13,0,2,63,12,-1,-1,-1,64,0,2,-1,54,-1,-1,-1,4,-1],"mi":[0,0,2,0,1,0,0,0,0,4,0,0,1,1,1,3,3,-1,3,-1,-1,0,0,3,2,0,-1,0,2,1,3,1,0,0,3,2,4,-1,0,0,1,1,1,0,-1,1,3,2,0,3,-1,0,0,2,1,0,1,-1,0,0,4,0,1,0,3,3,0,0,1,3,1,1,2,4,3,1,-1,1,0,0,0,4,-1,4,3,1,5,0,1,3,1,1,0,1,0,3,1,1,1,3,0,4,2,1,0,1,0,0,-1,7,0,0,4,1,4,0,1,0,4,4,2,1,2,0,0,1,2,1,2,4,-1,0,1,1,0,4,-1,0,0,-1,1,2,1,0,4,4,0,4,-1,1,1,1,1,2,1,0,1,0,1,5,0,1,0,4,2,4,0,6,1,-1,0,0,3,4,-1,-1,1,0,2,1,-1,1,1,3,-1,0,0,0,0,2,0,-1,3,2,4,-1,3,-1,2,3,1,0,2,0,0,1,1,0,1,1,0,1,0,0,2,-1,0,1,0,0,1,6,0,2,1,0,0,2,0,-1,5,2,1,1,3,1,3,0,1,1,0,1,4,-1,1,1,3,1,2,0,1,-1,-1,1,1,0,1,2,0,-1,0,0,1,4,0,0,1,0,2,1,0,1,0,1,0,3,0,0,2,1,-1,-1,2,1,1,1,4,4,0,1,-1,3,0,0,-1,3,0,0,0,0,0,-1,1,-1,0,1,0,1,0,-1,7,0,3,4,0,2,-1,-1,-1,0,1,5,-1,4,-1,0,-1,2,-1,4,0,0,3,1,1,1,3,1,1,2,2,6,1,1,3,2,1,2,2,1,3,1,4,0,0,0,0,0,0,0,1,1,3,-1,3,0,0,-1,1,0,-1,1,1,1,0,3,0,2,1,4,2,0,1,1,0,1,0,3,0,1,2,0,3,0,-1,1,1,0,-1,0,0,0,3,0,2,-1,0,-1,0,0,0,3,2,0,1,2,-1,0,-1,0,0,1,-1,-1,1,7,6,-1,3,0,0,1,4,-1,1,0,-1,1,1,-1,1,-1,0,-1,0,1,1,3,2,1,4,1,3,0,3,-1,0,1,4,1,2,1,0,0,3,0],"cName":["NVDA group \u00b7 0.48 (52)","KEY group \u00b7 0.44 (40)","AAL group \u00b7 0.45 (30)","COP group \u00b7 0.69 (22)","TECH group \u00b7 0.44 (20)","AON group \u00b7 0.34 (17)","ETN group \u00b7 0.36 (17)","PHM group \u00b7 0.45 (16)"],"tName":["AEE group \u00b7 0.81 (26)","PEP group \u00b7 0.70 (18)","COP group \u00b7 0.75 (17)","MCHP group \u00b7 0.71 (16)","FITB group \u00b7 0.72 (10)","UDR group \u00b7 0.77 (9)","AAL group \u00b7 0.73 (8)","INTU group \u00b7 0.59 (8)","JNJ group \u00b7 0.66 (7)","LMT group \u00b7 0.78 (7)","MET group \u00b7 0.64 (6)","BAC group \u00b7 0.64 (6)","CB group \u00b7 0.69 (6)","PHM group \u00b7 0.73 (6)","CCI group \u00b7 0.69 (5)","MAR group \u00b7 0.66 (5)","GM group \u00b7 0.62 (4)","MCK group \u00b7 0.61 (4)","UNH group \u00b7 0.63 (4)","WELL group \u00b7 0.62 (4)","A group \u00b7 0.65 (3)","CF group \u00b7 0.66 (3)","AJG group \u00b7 0.64 (3)","RJF group \u00b7 0.57 (3)","COF group \u00b7 0.67 (3)","AZO group \u00b7 0.68 (3)","BEN group \u00b7 0.63 (3)","DHR group \u00b7 0.68 (3)","NSC group \u00b7 0.77 (3)","FIS group \u00b7 0.63 (3)","FRT group \u00b7 0.75 (3)","GOOGL group \u00b7 0.82 (3)","PVH group \u00b7 0.73 (3)","ADP group \u00b7 0.65 (2)","ALL group \u00b7 0.54 (2)","AME group \u00b7 0.53 (2)","ARE group \u00b7 0.53 (2)","BXP group \u00b7 0.69 (2)","CARR group \u00b7 0.52 (2)","CAT group \u00b7 0.53 (2)","CE group \u00b7 0.55 (2)","CHTR group \u00b7 0.63 (2)","CME group \u00b7 0.52 (2)","CMI group \u00b7 0.64 (2)","CRL group \u00b7 0.56 (2)","CTVA group \u00b7 0.59 (2)","CZR group \u00b7 0.66 (2)","DG group \u00b7 0.63 (2)","DGX group \u00b7 0.64 (2)","DOW group \u00b7 0.79 (2)","ENPH group \u00b7 0.77 (2)","FAST group \u00b7 0.63 (2)","FDS group \u00b7 0.56 (2)","FOX group \u00b7 0.99 (2)","FTV group \u00b7 0.54 (2)","HCA group \u00b7 0.63 (2)","HD group \u00b7 0.78 (2)","HPE group \u00b7 0.60 (2)","IDXX group \u00b7 0.65 (2)","INCY group \u00b7 0.51 (2)","IP group \u00b7 0.65 (2)","IR group \u00b7 0.54 (2)","JBHT group \u00b7 0.56 (2)","KR group \u00b7 0.50 (2)","LVS group \u00b7 0.84 (2)","MA group \u00b7 0.81 (2)","MCO group \u00b7 0.69 (2)","MLM group \u00b7 0.84 (2)","MO group \u00b7 0.61 (2)","MU group \u00b7 0.58 (2)","NWS group \u00b7 0.98 (2)","PNR group \u00b7 0.54 (2)","ROST group \u00b7 0.57 (2)"],"mName":["NVDA group \u00b7 0.26 (150)","DUK group \u00b7 0.47 (124)","LOW group \u00b7 0.24 (44)","KEY group \u00b7 0.41 (44)","COP group \u00b7 0.55 (32)","JBHT group \u00b7 0.43 (4)","FDX group \u00b7 0.42 (4)","NSC group \u00b7 0.77 (3)"],"nEdges":4189,"eHash":"fc80d5852bd116ba","cHash":"21368c7823b3a7be","anchors":{"A":[-430.0,5.265981236333619e-14],"AMAT":[430.0,0.0],"CBOE":[-304.0559159102155,-304.0559159102154],"ISRG":[-430.0,5.265981236333619e-14],"MET":[304.05591591021545,304.05591591021545],"NDAQ":[-304.0559159102155,-304.0559159102154],"ON":[430.0,0.0],"PRU":[304.05591591021545,304.05591591021545],"SCHW":[304.05591591021545,304.05591591021545],"TEL":[430.0,0.0],"WMB":[-304.0559159102154,304.05591591021545]}}},"vintages":{"125":{"date":"2018-07-02","M":485,"nGroups":88,"hash":"aa763f9cad00e56c"},"608":{"date":"2020-06-03","M":493,"nGroups":34,"hash":"399bc45dfd0c2fdb"},"1112":{"date":"2022-06-02","M":496,"nGroups":50,"hash":"3711a1906081d172"},"1616":{"date":"2024-06-05","M":502,"nGroups":90,"hash":"99dc8a270438e455"},"2036":{"date":"2026-02-09","M":504,"nGroups":63,"hash":"9060d152e1ad12fb"},"look":126,"stride":21},"own":{"MSFT|rspy":{"n0":false,"none":null,"first":0,"px":{"200":106.0992216081299,"800":162.28801456724486,"1400":196.4410581449318,"2000":188.60656723673245,"2165":171.50817682974042},"pxFirst":85.95,"nThrough2165":2166},"MSFT|rall":{"n0":false,"none":null,"first":0,"px":{"200":95.63734131665571,"800":119.09386630780118,"1400":123.24115842406684,"2000":110.71906890254698,"2165":89.65155802012573},"pxFirst":85.95,"nThrough2165":2166,"use3":true,"betaAt":[1.2515704711440636,0.06950609843368677,0.6809496760173716]},"MSFT|rclu":{"n0":false,"none":null,"first":126,"px":{"200":109.10712339012709,"800":143.502696204492,"1400":168.72105093555965,"2000":150.8749555468618,"2165":128.5513925050591},"pxFirst":100.01,"nThrough2165":2041,"betaAt":0.5277388465371456,"vintOf":97,"gaps2165":null,"nVints2165":98,"vintLast":{"v":2162,"date":"2026-08-11","note":"cluster","members":["APP","AXON","CDNS","COIN","CRWD","DDOG","FTNT","GEN","HOOD","ORCL","PANW","PLTR","SNPS","TTWO"]}},"MSFT|rpair":{"n0":false,"none":null,"first":61,"px":{"200":103.42581356149928,"800":147.7360538510597,"1400":152.4317231846101,"2000":145.52939620127947,"2165":138.9460003144432},"pxFirst":91.27,"nThrough2165":2101,"betaAt":0.5201484969200489,"nAt":{"200":33,"800":94,"1400":17,"2000":9,"2165":10},"cut":0.38,"look":126},"NVDA|rspy":{"n0":false,"none":null,"first":0,"px":{"200":5.822950686396868,"800":8.691273600743886,"1400":27.263680965325253,"2000":70.36075301604167,"2165":77.95070871010164},"pxFirst":4.984,"nThrough2165":2166},"NVDA|rall":{"n0":false,"none":null,"first":0,"px":{"200":4.907691422039721,"800":5.077281887130641,"1400":16.042402683912638,"2000":39.73083235275801,"2165":41.03552457150474},"pxFirst":4.984,"nThrough2165":2166,"use3":true,"betaAt":[1.825116169488775,-0.17930451952832632,0.11120523315247989]},"NVDA|rclu":{"n0":false,"none":null,"first":126,"px":{"200":5.705591509086153,"800":6.237419922964883,"1400":16.525509697978393,"2000":37.57750944251358,"2165":36.131925907353015},"pxFirst":6.056,"nThrough2165":2041,"betaAt":0.5329572756433891,"vintOf":97,"gaps2165":null,"nVints2165":98,"vintLast":{"v":2162,"date":"2026-08-11","note":"cluster","members":["ADI","ALB","AMAT","AMD","AME","ANET","APH","AVGO","CARR","CAT","CIEN","CMI","COHR","DD","DE","DOV","EME","EMR","ETN","FCX","FIX","FSLR","GEV","GLW","GNRC","HUBB","IEX","INTC","IR","JBL","JCI","KEYS","KLAC","LII","LITE","LRCX","MCHP","MPWR","MU","NDSN","NEM","NXPI","ON","PCAR","PH","PWR","Q","QCOM","ROK","SMCI","SNDK","STX","SWK","SWKS","TDY","TEL","TER","TSLA","TT","TXN","TXT","VRT","WAB","WDC"]}},"NVDA|rpair":{"n0":false,"none":null,"first":61,"px":{"200":5.5035039494150455,"800":5.569536548484085,"1400":16.75865006888952,"2000":33.92216712092021,"2165":32.419056950963096},"pxFirst":5.79,"nThrough2165":2106,"betaAt":0.4945855178004905,"nAt":{"200":22,"800":69,"1400":18,"2000":25,"2165":15},"cut":0.38,"look":126},"XOM|rspy":{"n0":false,"none":null,"first":0,"px":{"200":78.10574077375654,"800":41.602877547330756,"1400":62.617369223629375,"2000":45.40271863537958,"2165":55.426845196692454},"pxFirst":85.03,"nThrough2165":2166},"XOM|rall":{"n0":false,"none":null,"first":0,"px":{"200":85.84400463535877,"800":62.494890326708166,"1400":65.28067598106263,"2000":74.03210492215928,"2165":79.6574810601142},"pxFirst":85.03,"nThrough2165":2166,"use3":false,"betaAt":[0.5449688106841785,0.9223018651110745]},"XOM|rclu":{"n0":false,"none":null,"first":126,"px":{"200":82.50085381980305,"800":65.20688929638773,"1400":91.79611013860713,"2000":97.34069128726583,"2165":102.68095182081038},"pxFirst":81.76,"nThrough2165":2041,"betaAt":1.1700704533147517,"vintOf":97,"gaps2165":null,"nVints2165":98,"vintLast":{"v":2162,"date":"2026-08-11","note":"cluster","members":["ADM","APA","APD","BG","BKR","CASY","CBOE","CF","CME","COP","CTVA","CVX","DOW","DVN","EA","EOG","EQT","EXE","FANG","HAL","KMI","LIN","LYB","MPC","OKE","OXY","PSX","SLB","TPL","TRGP","VLO","WBD","WMB"]}},"XOM|rpair":{"n0":false,"none":null,"first":61,"px":{"200":74.09851613272322,"800":64.30928743622067,"1400":74.94984857962626,"2000":82.53089854846611,"2165":88.48212712251325},"pxFirst":74.61,"nThrough2165":2106,"betaAt":1.1018171761677606,"nAt":{"200":16,"800":57,"1400":21,"2000":14,"2165":36},"cut":0.38,"look":126},"TSLA|rspy":{"n0":false,"none":null,"first":699,"px":{"200":null,"800":204.38063540563599,"1400":199.16434683639417,"2000":254.31733380470547,"2165":155.37807674472575},"pxFirst":null,"nThrough2165":1467},"TSLA|rall":{"n0":false,"none":null,"first":699,"px":{"200":null,"800":118.55654576545365,"1400":103.64930340465376,"2000":113.5857849453796,"2165":59.05062855787754},"pxFirst":null,"nThrough2165":1467,"use3":false,"betaAt":[2.15546675645669,-0.2798459746733725]},"TSLA|rclu":{"n0":false,"none":null,"first":798,"px":{"200":null,"800":218.31173837373535,"1400":173.09269941894988,"2000":169.00798908876223,"2165":87.75453074918346},"pxFirst":207.147,"nThrough2165":1369,"betaAt":0.6680725471721264,"vintOf":65,"gaps2165":null,"nVints2165":66,"vintLast":{"v":2162,"date":"2026-08-11","note":"cluster","members":["ADI","ALB","AMAT","AMD","AME","ANET","APH","AVGO","CARR","CAT","CIEN","CMI","COHR","DD","DE","DOV","EME","EMR","ETN","FCX","FIX","FSLR","GEV","GLW","GNRC","HUBB","IEX","INTC","IR","JBL","JCI","KEYS","KLAC","LII","LITE","LRCX","MCHP","MPWR","MU","NDSN","NEM","NVDA","NXPI","ON","PCAR","PH","PWR","Q","QCOM","ROK","SMCI","SNDK","STX","SWK","SWKS","TDY","TEL","TER","TT","TXN","TXT","VRT","WAB","WDC"]}},"TSLA|rpair":{"n0":false,"none":null,"first":760,"px":{"200":null,"800":303.83017817396143,"1400":null,"2000":null,"2165":235.73568430992916},"pxFirst":272.013,"nThrough2165":643,"betaAt":0.5622587315085997,"nAt":{"200":0,"800":10,"1400":0,"2000":0,"2165":17},"cut":0.38,"look":126},"COIN|rspy":{"n0":false,"none":null,"first":1815,"px":{"200":null,"800":null,"1400":null,"2000":213.61725926907968,"2165":109.78908416415506},"pxFirst":null,"nThrough2165":351},"COIN|rall":{"n0":false,"none":null,"first":1815,"px":{"200":null,"800":null,"1400":null,"2000":197.93024418373486,"2165":126.50864368726636},"pxFirst":null,"nThrough2165":351,"use3":true,"betaAt":[2.2950618936362175,0.8637524597285514,1.969452064783303]},"COIN|rclu":{"n0":false,"none":null,"first":1869,"px":{"200":null,"800":null,"1400":null,"2000":207.16099602129412,"2165":67.97481929224358},"pxFirst":256.63,"nThrough2165":298,"betaAt":1.138465381177466,"vintOf":14,"gaps2165":null,"nVints2165":15,"vintLast":{"v":2162,"date":"2026-08-11","note":"cluster","members":["APP","AXON","CDNS","CRWD","DDOG","FTNT","GEN","HOOD","MSFT","ORCL","PANW","PLTR","SNPS","TTWO"]}},"COIN|rpair":{"n0":false,"none":null,"first":1876,"px":{"200":null,"800":null,"1400":null,"2000":162.42120573713066,"2165":68.54791081941615},"pxFirst":295.29,"nThrough2165":290,"betaAt":1.1576016210725133,"nAt":{"200":0,"800":0,"1400":0,"2000":4,"2165":6},"cut":0.38,"look":126},"SPY|rspy":{"n0":false,"none":null,"first":0,"px":{"200":268.77000000000027,"800":268.77000000000083,"1400":268.77000000000055,"2000":268.7700000000012,"2165":268.7700000000014},"pxFirst":268.77,"nThrough2165":2166},"SPY|rall":{"n0":true,"none":"\u00f7all: never enough past to fit the factor stack (no SPY, no sector composite, or under 60 bars)"},"SPY|rclu":{"n0":true,"none":"not an S&P 500 member: \u00f7cluster discovers peers by clustering the members-only universe (ETFs and baskets are factors, not peers), so a non-member has no peer group to divide out"},"SPY|rpair":{"n0":false,"none":null,"first":61,"px":{"200":266.3691294344526,"800":293.9534832214217,"1400":281.07164956198955,"2000":264.11341845037896,"2165":266.5396719999087},"pxFirst":263.15,"nThrough2165":2106,"betaAt":0.30096786850615836,"nAt":{"200":15,"800":124,"1400":26,"2000":32,"2165":45},"cut":0.38,"look":126},"RKLB|rspy":{"n0":false,"none":null,"first":918,"px":{"200":null,"800":null,"1400":6.676753740414149,"2000":36.69335204089155,"2165":46.40367300409626},"pxFirst":null,"nThrough2165":1248},"RKLB|rall":{"n0":false,"none":null,"first":918,"px":{"200":null,"800":null,"1400":4.435701140625289,"2000":20.771874676922312,"2165":18.933814905367896},"pxFirst":null,"nThrough2165":1248,"use3":false,"betaAt":[3.679776317247368,-0.42926743378496485]},"RKLB|rclu":{"n0":true,"none":"not an S&P 500 member: \u00f7cluster discovers peers by clustering the members-only universe (ETFs and baskets are factors, not peers), so a non-member has no peer group to divide out"},"RKLB|rpair":{"n0":false,"none":null,"first":1075,"px":{"200":null,"800":null,"1400":null,"2000":7.566637668528921,"2165":7.759961451542365},"pxFirst":7.93,"nThrough2165":463,"betaAt":1.2182541463107923,"nAt":{"200":0,"800":0,"1400":1,"2000":3,"2165":6},"cut":0.38,"look":126}}};
      const arrEq = (x, y) => x.length === y.length && x.every((v, i) => v === y[i]);
      const sha1 = async s => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-1", s instanceof Uint8Array ? s : new TextEncoder().encode(s)))).map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
      // (a) the structure over the fixed windows: memberships (gi/ti/mi per ticker), names, edge count + hash, the matrix hash, sampled anchors
      for (const key in FIX.structure) {
        const [wa, wb] = key.split("|").map(Number), F = FIX.structure[key];
        const t0 = performance.now();
        const py = await fetch(`/comove?wa=${wa}&wb=${wb}`).then(r => r.json());
        const ms = performance.now() - t0;
        if (py.error) { log(false, `comove:structure ${F.lbl} [${wa},${wb}]`, py.error); continue; }
        const okM = py.M === F.M && py.gate === F.gate && py.T === F.T && py.ncol === F.ncol && arrEq(py.nodes.map(n => n.t), F.tk);
        const okG = arrEq(py.nodes.map(n => n.gi), F.gi), okT = arrEq(py.nodes.map(n => n.ti), F.ti), okC = arrEq(py.nodes.map(n => n.mi), F.mi);
        const okN = arrEq(py.cName, F.cName) && arrEq(py.tName, F.tName) && arrEq(py.mName, F.mName);
        const cBytes = Uint8Array.from(atob(py.C_b64), ch => ch.charCodeAt(0));
        const cH = await sha1(cBytes), eH = await sha1(py.edges.map(e => e.a + ":" + e.b + ":" + Math.floor(e.w * 1e7 + 0.5)).join(";"));   // canonical text (the recorder hashes the same string: no float repr in a hash)
        const okMat = cBytes.length === py.M * py.M * 4 && cH === F.cHash;
        const okE = py.edges.length === F.nEdges && eH === F.eHash;
        const byT = new Map(py.nodes.map(n => [n.t, n]));
        const okAx = Object.keys(F.anchors).every(t => { const n = byT.get(t), a = F.anchors[t]; return n && Math.abs(n.ax - a[0]) < 1e-9 && Math.abs(n.ay - a[1]) < 1e-9; }) && py.nodes.every(n => n.gi < 0 ? n.ax == null : n.ax != null);
        const ok = okM && okG && okT && okC && okN && okMat && okE && okAx;
        log(ok, `comove:structure ${F.lbl} [${wa},${wb}]`,
          ok ? `M ${py.M} · ${py.cName.length} clusters / ${py.tName.length} cores / ${py.mName.length} communities · ${py.edges.length} edges · C ${py.M * py.M} float32 hash ${cH.slice(0, 8)} · ${Object.keys(F.anchors).length} anchors · ${ms.toFixed(0)}ms (compute ${py.ms}ms)`
             : [okM ? "" : `M/gate/order ${py.M}/${py.gate} vs ${F.M}/${F.gate}`, okG ? "" : "gi", okT ? "" : "ti", okC ? "" : "mi", okN ? "" : `names (${py.cName.length}/${py.tName.length}/${py.mName.length} vs ${F.cName.length}/${F.tName.length}/${F.mName.length})`, okMat ? "" : `C hash ${cH.slice(0, 8)} vs ${F.cHash.slice(0, 8)}`, okE ? "" : `edges ${py.edges.length}/${eH.slice(0, 8)} vs ${F.nEdges}/${F.eHash.slice(0, 8)}`, okAx ? "" : "anchors"].filter(Boolean).join(" · "));
      }
      // (b) the PIT vintages at fixed vintage ends: date, M, group count, the (tk, gid) hash
      {
        const py = await fetch("/comove?vintages=1").then(r => r.json());
        const byV = new Map((py.vintages || []).map(v => [v.v, v]));
        let bad = 0; const ex = [], ends = Object.keys(FIX.vintages).filter(k => /^\d+$/.test(k)).map(Number);
        for (const v of ends) {
          const F = FIX.vintages[v], P = byV.get(v);
          const h = P ? await sha1(P.tk.join(",") + "|" + P.gid.join(",")) : "";
          const ok = P && P.date === F.date && P.tk.length === F.M && (P.gid.length ? Math.max(...P.gid) + 1 : 0) === F.nGroups && h === F.hash;
          if (!ok) { bad++; if (ex.length < 4) { ex.push(String(v) + (P ? ` (M ${P.tk.length} vs ${F.M}, groups vs ${F.nGroups}, hash ${h.slice(0, 8)} vs ${F.hash.slice(0, 8)})` : " missing")); } }
        }
        log(bad === 0 && py.look === FIX.vintages.look && py.stride === FIX.vintages.stride, `comove:vintages ×${ends.length} of ${(py.vintages || []).length} (look ${py.look} stride ${py.stride})`,
          `${ends.length - bad} identical (date · M · groups · tk+gid hash) at ends ${ends.join(" ")}` + (ex.length ? " · " + ex.join(" ") : ""));
      }
      // (c) the four lenses on several names: 1D own closes at fixed day indices + first bar + the anchor close, betaAt / vintage / co-mover facts at fixed points; an undefined lens serves NO candles and says why
      const SAMPLE_DI = [200, 800, 1400, 2000, 2165], BETA_DI = 2165;
      const eqNum = (x, y) => (x == null && y == null) || (x != null && y != null && Math.abs(x - y) <= 1e-9 * Math.max(1, Math.abs(x), Math.abs(y)));
      const eqBeta = (x, y) => Array.isArray(x) ? (Array.isArray(y) && x.length === y.length && x.every((v, k) => eqNum(v, y[k]))) : eqNum(x, y);
      for (const key in FIX.own) {
        const [t, kind] = key.split("|"), F = FIX.own[key];
        const t0 = performance.now();
        const py = await fetch(`/candles?ticker=${encodeURIComponent(t)}&res=1D&own=${kind}`).then(r => r.json());
        const ms = performance.now() - t0;
        if (py.error) { log(false, `own:${kind} ${t}`, py.error); continue; }
        const o = py.own || {};
        if (F.n0) {                                                                    // recorded as UNDEFINED for this name -> still no candles, same reason
          const ok = py.n === 0 && !!o.none && o.none === F.none;
          log(ok, `own:${kind} ${t}`, ok ? `undefined, as recorded: "${o.none}" · ${ms.toFixed(0)}ms` : `served ${py.n} candles · none: ${o.none} (recorded: ${F.none})`);
          continue;
        }
        const by = new Map(py.candles.map(c => [c.di, c.c]));
        const okPx = SAMPLE_DI.every(di => eqNum(by.get(di) == null ? null : by.get(di), F.px[String(di)])) && eqNum(by.get(o.first > 0 ? o.first - 1 : 0), F.pxFirst);
        const okFirst = o.first === F.first && py.candles.filter(c => c.di <= 2165).length === F.nThrough2165 && !o.none;
        const okShape = py.candles.every(c => c.o == null && c.h == null && c.l == null && c.vw == null && c.c != null);   // closes only (o/h/l/vw unknown, never fabricated); the raw session volume rides along
        let okMeta = true, det = "";
        if (kind === "rall") { okMeta = o.use3 === F.use3 && eqBeta(o.betaAt[BETA_DI], F.betaAt); det = `use3 ${o.use3} · β@${BETA_DI} ${JSON.stringify(o.betaAt[BETA_DI])}`; }
        else if (kind === "rclu") {
          const P = o.pit || {}, vin = (P.vints || []).filter(v => v.v <= 2165), last = vin[vin.length - 1];
          okMeta = eqNum(P.betaAt[BETA_DI], F.betaAt) && P.vintOf[BETA_DI] === F.vintOf && vin.length === F.nVints2165 && !!last && last.v === F.vintLast.v && last.date === F.vintLast.date && last.note === F.vintLast.note && arrEq(last.members, F.vintLast.members);
          det = `β@${BETA_DI} ${P.betaAt[BETA_DI] != null ? P.betaAt[BETA_DI].toFixed(4) : "—"} · ${vin.length} vintages through 2165 · latest ${last ? last.date + " " + last.members.length + " peers (" + last.note + ")" : "?"}`;
        } else if (kind === "rpair") {
          const P = o.pair || {};
          okMeta = eqNum(P.betaAt[BETA_DI], F.betaAt) && SAMPLE_DI.every(di => P.nAt[di] === F.nAt[String(di)]) && P.cut === F.cut && P.look === F.look;
          det = `β@${BETA_DI} ${P.betaAt[BETA_DI] != null ? P.betaAt[BETA_DI].toFixed(4) : "—"} · nAt ${SAMPLE_DI.map(di => P.nAt[di]).join("/")} · cut ${P.cut} look ${P.look}`;
        }
        const ok = okPx && okFirst && okShape && okMeta;
        log(ok, `own:${kind} ${t}`, ok ? `first ${o.first} · ${py.n} candles · px@${SAMPLE_DI.join("/")} match` + (det ? " · " + det : "") + ` · ${ms.toFixed(0)}ms`
                                       : [okPx ? "" : "px", okFirst ? "" : `first ${o.first} vs ${F.first} / n≤2165 ${py.candles.filter(c => c.di <= 2165).length} vs ${F.nThrough2165}`, okShape ? "" : "shape (o/h/l/vw must be null)", okMeta ? "" : "meta " + det].filter(Boolean).join(" · "));
      }
      // (d) 1W/1M own candles = the 1D own path bucketed by the SAME keys (Monday-week floor((epochDay+3)/7), calendar month): last close of each bucket, the bucket's raw volume summed; intraday refused; /indicators over the own address = the own closes; /profile over it refused; the Signal test reads the own series
      {
        const t = "MSFT", N = dates.length, d1 = await fetch(`/candles?ticker=${t}&res=1D&own=rspy`).then(r => r.json());
        const dailyV = new Map(d1.candles.map(c => [c.di, c.v]));
        for (const [res, keyOf] of [["1W", d => Math.floor((Date.parse(d) / 86400e3 + 3) / 7)], ["1M", d => d.slice(0, 7)]]) {
          const py = await fetch(`/candles?ticker=${t}&res=${res}&own=rspy`).then(r => r.json());
          const exp = []; let lastKey = null;
          for (const c of d1.candles) { const k = keyOf(c.date); if (k === lastKey) { exp[exp.length - 1] = { date: c.date, c: c.c }; } else { exp.push({ date: c.date, c: c.c }); lastKey = k; } }
          const okC = py.n === exp.length && py.candles.every((c, k) => c.date === exp[k].date && c.c === exp[k].c && c.o == null && c.h == null && c.vw == null);
          const okV = py.candles.every(c => { let s = 0, any = false; for (let di = c.diStart; di <= c.di; di++) { const v = dailyV.get(di); if (v != null) { s += v; any = true; } } return any ? Math.abs((c.v || 0) - s) <= 1e-9 * Math.max(1, s) : c.v == null; });   // (a 1D own bar carries the day's raw volume; a bucket sums the days that priced)
          log(okC && okV, `own:rspy ${t} ${res} resample`, `${py.n} candles vs ${exp.length} expected buckets · closes-only` + (okC ? " · every bucket's last own close matches" : " · close MISMATCH") + (okV ? " · bucket volume = Σ daily raw volume" : " · volume MISMATCH"));
        }
        const bad = await fetch(`/candles?ticker=${t}&res=5m&own=rspy&start=${dates[N - 5]}&end=${dates[N - 1]}`).then(r => r.json());
        log(!!bad.error, `own:intraday refused`, bad.error || "SERVED intraday own candles");
        const ind = await fetch(`/indicators?ticker=${t}&res=1D&own=rspy&ind=close:b,ema:20b`).then(r => r.json());   // the same address on /indicators = the SAME own series (close:b echoes the closes)
        const cl = (ind.cols || {})["close:b"] || [], okInd = !ind.error && cl.length === d1.n && cl.every((v, k) => v === d1.candles[k].c) && ((ind.cols || {})["ema:20b"] || []).some(v => v != null);
        log(okInd, `own:indicators share the address`, ind.error ? ind.error : `close:b over /indicators?own=rspy == the ${d1.n} own closes · ema:20b lands on them`);
        const prof = await fetch(`/profile?ticker=${t}&res=1D&own=rspy&src=vol&gran=session&i0=2000&i1=2165`).then(r => r.json());
        log(!!prof.error, `own:profile refused`, prof.error || "SERVED a profile over an own-moves series");
        const sig = await fetch(`/backtest?strategy=signal&W=21&a=0&b=2165&momN=20&momVol=1&exitStop=&exitTime=0&exitCool=0&ticker=${t}&spec=swtrail:2b&col=swtrail:2b:sig&exec=close&own=rspy`).then(r => r.json());
        const sigRaw = await fetch(`/backtest?strategy=signal&W=21&a=0&b=2165&momN=20&momVol=1&exitStop=&exitTime=0&exitCool=0&ticker=${t}&spec=swtrail:2b&col=swtrail:2b:sig&exec=close`).then(r => r.json());
        const okSig = !sig.error && !sigRaw.error && sig.bt.legs.length !== sigRaw.bt.legs.length && sig.bt.eq[2165] !== sigRaw.bt.eq[2165];   // the Signal test on the own address trades a DIFFERENT signal than on the raw one (the chip reads what the chart shows); the raw run is pinned in the engine fixture above
        log(okSig, `own:signal test reads the own series`, sig.error || sigRaw.error || `swtrail:2b on MSFT ÷SPY: ${sig.bt.legs.length} legs, eq[2165] ${sig.bt.eq[2165].toFixed(4)} vs raw ${sigRaw.bt.legs.length} legs, ${sigRaw.bt.eq[2165].toFixed(4)}`);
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
