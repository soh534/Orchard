// study.js — THE CONTINUITY STUDY of the co-move pane: how far clusters move from frame to frame, so
// the drawing can be made more continuous — presentation only, the clustering result is never touched).
// Loaded by /?study=1 (like selftest.js), driven from the console: await __study.run(26, { layout: "ttb" }).
//
// THE RULE, stated before the first run: step the pane's own clock N times (one step = one candle of its move-by size;
// a frame is named by its window's end, a moment - 2026-11-02, rebuilt on moments); after every frame has LANDED (structure + layout + colours, the pane's one readiness definition) read every
// object's position in LAYOUT units from the painted layout, everything open ("circle only"); match objects to the
// previous frame — masses by the SERVER's lineage (shared-member matching, the same map the carry uses), atoms by
// ticker when their mass continues; report each continuing object's displacement in units of ITS OWN drawn radius.
// A hop (an atom whose mass did not continue), a re-parent, a birth and a death are FACTUAL events and are counted,
// not scored. The base rate is whatever layout is shipped when the study first runs; a candidate layout is judged
// against that number from the same run of frames.
(function () {
  const $ = id => document.getElementById(id);
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const q = (arr, p) => { if (!arr.length) { return null; } const s = arr.slice().sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };

  async function landed(b, timeout) {            // the frame atom for THIS window's end: the tree adopted for it, structure + layout + colours landed, and the frame painted is the adopted one
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      try { flush(); } catch (e) { return "THREW: " + (e && e.message || e); }
      if (_cmw.b === b && paneFrameReady() && _cmvShown && String(_cmvShown.sig).indexOf(_cmw.key + "|") === 0 && paneVis.value && !(_cmwColor(paneVis.value.ids).loading)) { return true; }
      await wait(300);
    }
    return false;
  }

  function snapshot() {                          // every item of the painted layout, in layout units; the radius each is DRAWN with (an open mass: its ring; an atom: its dot)
    const items = {};
    for (const it of _cmw.lay.items.values()) {
      items[it.id] = { x: it.x, y: it.y, r: it.t ? it.R : (it.Rr != null ? it.Rr : it.R), par: it.par, t: !!it.t, depth: it.depth, cnt: it.cnt, u: it.u, v: it.v, tg: it.tg || null };   // u/v = the server's level coordinate; tg = [target x, target y, push x, push y, box]
    }
    return { b: _cmw.b, root: _cmw.tree.root.id, lineage: Object.assign({}, _cmw.tree.lineage || {}), prevB: _cmw.tree.prevB, items, kind: _cmw.lay.kind, sig: _cmvShown && _cmvShown.sig, pane: $("comovemap").clientWidth + "x" + $("comovemap").clientHeight };
  }

  function compare(prev, cur) {                  // continuing masses via the server's lineage (cur id -> prev id); continuing atoms = the same ticker whose mass continues the mass it sat in
    const lin = cur.lineage;
    const cont = id => (id === cur.root ? prev.root : lin[id]);   // the root continues the root
    const out = { masses: [], atoms: [], hops: 0, born: 0, died: 0, reparent: 0, prevMasses: 0, curMasses: 0 };
    const taken = new Set();
    for (const [id, it] of Object.entries(cur.items)) {
      if (it.t || id === cur.root) { continue; }
      out.curMasses += 1;
      const pid = lin[id], pit = pid != null ? prev.items[pid] : null;
      if (!pit) { out.born += 1; continue; }
      taken.add(pid);
      const rp = cont(it.par) !== pit.par ? 1 : 0;   // its parent must continue its previous parent, else the move is a re-parent (factual)
      out.reparent += rp;
      out.masses.push({ id, d: Math.hypot(it.x - pit.x, it.y - pit.y), r: it.r, depth: it.depth, rp, cnt: it.cnt, pcnt: pit.cnt });
    }
    for (const [id, it] of Object.entries(prev.items)) { if (!it.t && id !== prev.root) { out.prevMasses += 1; if (!taken.has(id)) { out.died += 1; } } }
    for (const [id, it] of Object.entries(cur.items)) {
      if (!it.t) { continue; }
      const pit = prev.items[id];
      if (!pit) { continue; }                      // a name that was not in the previous frame at all (gated or born): not a continuity fact
      if (cont(it.par) !== pit.par) { out.hops += 1; continue; }   // moved to another mass: factual
      out.atoms.push({ id, d: Math.hypot(it.x - pit.x, it.y - pit.y), r: it.r });
    }
    return out;
  }

  function summarise(c, cur) {
    const mr = c.masses.filter(m => !m.rp).map(m => m.d / m.r), ar = c.atoms.map(a => a.d / a.r);
    return { b: cur.b, at: nyLabel(cur.b), masses: { n: mr.length, med: q(mr, 0.5), p90: q(mr, 0.9), max: q(mr, 1), over1: mr.filter(v => v > 1).length, over3: mr.filter(v => v > 3).length },
             atoms: { n: ar.length, med: q(ar, 0.5), p90: q(ar, 0.9), max: q(ar, 1), over1: ar.filter(v => v > 1).length },
             events: { born: c.born, died: c.died, reparent: c.reparent, hops: c.hops, prevMasses: c.prevMasses, curMasses: c.curMasses },
             raw: { mr, ar } };
  }

  function pooled(steps) {
    const mr = [].concat(...steps.map(s => s.raw.mr)), ar = [].concat(...steps.map(s => s.raw.ar));
    const ev = steps.reduce((o, s) => { for (const k of Object.keys(s.events)) { o[k] = (o[k] || 0) + s.events[k]; } return o; }, {});
    ev.resized = steps.filter(s => s.resized).length;
    return { steps: steps.length,
             masses: { n: mr.length, med: q(mr, 0.5), p90: q(mr, 0.9), max: q(mr, 1), over1: mr.filter(v => v > 1).length, over3: mr.filter(v => v > 3).length, frac1: mr.length ? mr.filter(v => v > 1).length / mr.length : null },
             atoms: { n: ar.length, med: q(ar, 0.5), p90: q(ar, 0.9), max: q(ar, 1), over1: ar.filter(v => v > 1).length, frac1: ar.length ? ar.filter(v => v > 1).length / ar.length : null },
             events: ev };
  }

  async function run(n, opts) {                  // n frames after the first, each one step of the pane's own clock; opts: universe, layout, end (a moment: the last frame's cursor - else the cursor as it stands), timeout
    opts = opts || {};
    const rec = { n, opts, t0: Date.now(), frames: [], steps: [], progress: 0, err: null, done: false };
    window.__studyState = rec;
    const was = { map: _dockOpen.map, comove: _dockOpen.comove, universe: $("cmUniverse").value, layout: $("cmLayout").value, node: $("cmNode").value, cur: _cur.pane };   // restored at the end
    const frameOf = c => ({ b: c.b, at: nyLabel(c.b), masses: Object.values(c.items).filter(i => !i.t).length - 1, atoms: Object.values(c.items).filter(i => i.t).length, kind: c.kind });
    try {
      if (!_dockOpen.comove) { $("dockComove").click(); flush(); }
      if (opts.universe) { $("cmUniverse").value = opts.universe; $("cmUniverse").dispatchEvent(new Event("input")); }
      if (opts.layout) { $("cmLayout").value = opts.layout; $("cmLayout").dispatchEvent(new Event("input")); }
      $("cmNode").value = "ring"; $("cmNode").dispatchEvent(new Event("input"));   // everything open: the study reads the full layout, not a camera's cut
      if (opts.end != null) { paneSet("pane", opts.end); }
      for (let k = 0; k < n; k++) { paneStep("pane", -1); }   // back n steps of the pane's own clock: the first frame
      flush();
      rec.moveBy = $("cmCurRes").value; rec.layout = $("cmLayout").value; rec.universe = $("cmUniverse").value;
      const first = comoveWindow("pane").b;
      rec.start = first;
      const ok0 = await landed(first, opts.timeout || 600000);
      if (ok0 !== true) { rec.err = "first frame (" + nyLabel(first) + ") never landed: " + ok0; return rec; }
      let prev = snapshot();
      rec.raw = [prev];
      rec.frames.push(frameOf(prev));
      for (let k = 1; k <= n; k++) {
        paneStep("pane", 1); flush();              // one step of the pane's own clock
        const b = comoveWindow("pane").b;
        const ok = await landed(b, opts.timeout || 600000);
        if (ok !== true) { rec.err = "frame " + k + " (" + nyLabel(b) + ") never landed: " + ok; break; }
        flush();
        const cur = snapshot();
        if (cur.prevB !== prev.b) { rec.err = "frame " + k + ": lineage against " + (cur.prevB == null ? "none" : nyLabel(cur.prevB)) + ", expected " + nyLabel(prev.b); break; }   // the server matched against a different window than the one this study just showed: the measurement would be wrong
        rec.frames.push(Object.assign(frameOf(cur), { continued: Object.keys(cur.lineage).length }));
        const st = summarise(compare(prev, cur), cur);
        st.pane = cur.pane; st.resized = cur.pane !== prev.pane;   // a step across a pane resize is flagged; its displacement is the layout re-shaping, not the frame changing
        rec.steps.push(st);
        rec.raw.push(cur);
        prev = cur; rec.progress = k;
      }
      rec.end = prev.b;
      if (!rec.err) { rec.summary = pooled(rec.steps); }
    } catch (e) { rec.err = "THREW: " + (e && e.stack || e); }
    try {
      $("cmUniverse").value = was.universe; $("cmUniverse").dispatchEvent(new Event("input"));
      $("cmLayout").value = was.layout; $("cmLayout").dispatchEvent(new Event("input"));
      $("cmNode").value = was.node; $("cmNode").dispatchEvent(new Event("input"));
      _cur.pane = was.cur;                         // the pane's cursor back at its moment (null: the live edge)
      if (_dockOpen.map !== was.map) { $("dockMap").click(); }
      if (_dockOpen.comove !== was.comove) { $("dockComove").click(); }
      flush();
    } catch (e) { rec.restoreErr = String(e && e.message || e); }
    rec.secs = Math.round((Date.now() - rec.t0) / 1000); rec.done = true;
    return rec;
  }

  function purity() {                            // RIGGED: the same tree placed twice gives the same positions (the layout is a pure function of its inputs)
    const lay = _cmw.lay; if (!lay || !lay.place) { return { skipped: "no re-placeable layout" }; }
    const W = $("comovemap").clientWidth - 40, H = $("comovemap").clientHeight - 70;
    lay.place(() => 1, W, H); const a = new Map(); for (const it of lay.items.values()) { a.set(it.id, [it.x, it.y]); }
    lay.place(() => 1, W, H); let moved = 0; for (const it of lay.items.values()) { const p = a.get(it.id); if (Math.hypot(it.x - p[0], it.y - p[1]) > 1e-9) { moved += 1; } }
    return { items: lay.items.size, moved };
  }

  function brief(rec) {                          // one line for the eye
    rec = rec || window.__studyState; if (!rec || !rec.summary) { return rec && rec.err || "not run"; }
    const s = rec.summary, f = v => v == null ? "-" : (+v).toFixed(2);
    return rec.layout + " · " + rec.universe + " · " + rec.steps.length + " steps of one " + rec.moveBy + " candle from " + nyLabel(rec.start) + " · masses n=" + s.masses.n + " med " + f(s.masses.med) + " p90 " + f(s.masses.p90) + " max " + f(s.masses.max) + " >1r " + s.masses.over1 + " (" + f(100 * s.masses.frac1) + "%) >3r " + s.masses.over3 +
      " · atoms n=" + s.atoms.n + " med " + f(s.atoms.med) + " p90 " + f(s.atoms.p90) + " >1r " + s.atoms.over1 + " (" + f(100 * s.atoms.frac1) + "%)" +
      " · events born " + s.events.born + " died " + s.events.died + " reparent " + s.events.reparent + " hops " + s.events.hops + (s.events.resized ? " · PANE RESIZED in " + s.events.resized + " steps" : "") + " · pane " + (rec.steps.length ? rec.steps[rec.steps.length - 1].pane : "?") + " · " + rec.secs + "s";
  }

  function decompose(rec) {                    // WHERE DOES THE MOTION COME FROM: for every continuing fan (parent continues, >= 3 of its child masses continue without re-parenting), fit shift + rotation + uniform scale of last frame's child positions onto this frame's (Procrustes, closed form); the residual is the motion no whole-cloud transform explains. -> pooled shares + per-fan rotation/scale distributions
    rec = rec || window.__studyState;
    const fans = [], rawAll = [], resAll = [];
    for (let k = 1; k < rec.raw.length; k++) {
      const prev = rec.raw[k - 1], cur = rec.raw[k], lin = cur.lineage;
      const cont = id => (id === cur.root ? prev.root : lin[id]);
      const byPar = new Map();
      for (const [id, it] of Object.entries(cur.items)) {
        if (it.t || id === cur.root) { continue; }
        const pid = lin[id], pit = pid != null ? prev.items[pid] : null;
        if (!pit) { continue; }
        if (cont(it.par) !== pit.par) { continue; }
        if (!byPar.has(it.par)) { byPar.set(it.par, []); }
        byPar.get(it.par).push({ id, p: [pit.x, pit.y], q: [it.x, it.y], r: it.r });
      }
      for (const [par, ch] of byPar) {
        if (ch.length < 3) { continue; }
        let pm = [0, 0], qm = [0, 0];
        for (const c of ch) { pm[0] += c.p[0] / ch.length; pm[1] += c.p[1] / ch.length; qm[0] += c.q[0] / ch.length; qm[1] += c.q[1] / ch.length; }
        let nr = 0, ni = 0, den = 0;                 // conj(p) * q summed, over centred points: s * e^{i theta} = sum / sum |p|^2
        for (const c of ch) { const px = c.p[0] - pm[0], py = c.p[1] - pm[1], qx = c.q[0] - qm[0], qy = c.q[1] - qm[1]; nr += px * qx + py * qy; ni += px * qy - py * qx; den += px * px + py * py; }
        const sc = den > 0 ? Math.hypot(nr, ni) / den : 1, th = den > 0 ? Math.atan2(ni, nr) : 0, cs = Math.cos(th), sn = Math.sin(th);
        let raw2 = 0, res2 = 0;
        for (const c of ch) { const px = c.p[0] - pm[0], py = c.p[1] - pm[1]; const fx = qm[0] + sc * (cs * px - sn * py), fy = qm[1] + sc * (sn * px + cs * py); const dr = Math.hypot(c.q[0] - c.p[0], c.q[1] - c.p[1]) / c.r, de = Math.hypot(c.q[0] - fx, c.q[1] - fy) / c.r; rawAll.push(dr); resAll.push(de); raw2 += dr * dr; res2 += de * de; }
        fans.push({ step: k, par, n: ch.length, shift: Math.hypot(qm[0] - pm[0], qm[1] - pm[1]), rotDeg: th * 180 / Math.PI, scale: sc, explained: raw2 > 0 ? 1 - res2 / raw2 : null });
      }
    }
    const relA = [];                             // ATOMS RELATIVE TO THEIR MASS: an atom that stays in a continuing mass, its displacement minus its mass's displacement, in atom radii - the blob's own re-arrangement, the mass's travel removed
    for (let k = 1; k < rec.raw.length; k++) {
      const prev = rec.raw[k - 1], cur = rec.raw[k], lin = cur.lineage;
      const cont = id => (id === cur.root ? prev.root : lin[id]);
      for (const [id, it] of Object.entries(cur.items)) {
        if (!it.t) { continue; }
        const pit = prev.items[id]; if (!pit || cont(it.par) !== pit.par) { continue; }
        const P = cur.items[it.par], PP = prev.items[pit.par]; if (!P || !PP) { continue; }
        relA.push(Math.hypot((it.x - pit.x) - (P.x - PP.x), (it.y - pit.y) - (P.y - PP.y)) / it.r);
      }
    }
    const attr = { coord: [], target: [], push: [], final: [] };   // ATTRIBUTION for continuing masses whose parent continues: the server coordinate's motion (in member-RMS units), the target's motion (units), the push's change (units), the final motion in the parent's frame (units) - all in the mass's own radii
    for (let k = 1; k < rec.raw.length; k++) {
      const prev = rec.raw[k - 1], cur = rec.raw[k], lin = cur.lineage;
      const cont = id => (id === cur.root ? prev.root : lin[id]);
      for (const [id, it] of Object.entries(cur.items)) {
        if (it.t || id === cur.root || !it.tg) { continue; }
        const pid = lin[id], pit = pid != null ? prev.items[pid] : null;
        if (!pit || !pit.tg || cont(it.par) !== pit.par) { continue; }
        attr.coord.push(Math.hypot(it.u - pit.u, it.v - pit.v) * it.tg[4] / 4 / it.r);   // the coordinate's motion scaled by this frame's box: what the frame + membership did
        attr.target.push(Math.hypot(it.tg[0] - pit.tg[0], it.tg[1] - pit.tg[1]) / it.r);   // the target's motion: coordinate motion + box rescale
        attr.push.push(Math.hypot(it.tg[2] - pit.tg[2], it.tg[3] - pit.tg[3]) / it.r);      // the push's change
        attr.final.push(Math.hypot((it.tg[0] + it.tg[2]) - (pit.tg[0] + pit.tg[2]), (it.tg[1] + it.tg[3]) - (pit.tg[1] + pit.tg[3])) / it.r);   // the mass's motion within its parent's cloud
      }
    }
    const rot = fans.map(f => Math.abs(f.rotDeg)), scl = fans.map(f => Math.abs(Math.log(f.scale))), expl = fans.filter(f => f.explained != null).map(f => f.explained);
    const totRaw = rawAll.reduce((a, b) => a + b * b, 0), totRes = resAll.reduce((a, b) => a + b * b, 0);
    return { attribution: { n: attr.coord.length, coordMed: q(attr.coord, 0.5), coordP90: q(attr.coord, 0.9), targetMed: q(attr.target, 0.5), targetP90: q(attr.target, 0.9), pushMed: q(attr.push, 0.5), pushP90: q(attr.push, 0.9), finalMed: q(attr.final, 0.5), finalP90: q(attr.final, 0.9) }, fans: fans.length, children: rawAll.length, raw: { med: q(rawAll, 0.5), p90: q(rawAll, 0.9) }, residual: { med: q(resAll, 0.5), p90: q(resAll, 0.9) }, atomsInBlob: { n: relA.length, med: q(relA, 0.5), p90: q(relA, 0.9), over1: relA.filter(v => v > 1).length }, explainedByWholeCloud: totRaw > 0 ? 1 - totRes / totRaw : null, rotationDeg: { med: q(rot, 0.5), p90: q(rot, 0.9), max: q(rot, 1) }, logScale: { med: q(scl, 0.5), p90: q(scl, 0.9), max: q(scl, 1) }, explainedPerFan: { med: q(expl, 0.5), p10: q(expl, 0.1) }, worst: fans.slice().sort((a, b) => (a.explained == null ? 0 : a.explained) - (b.explained == null ? 0 : b.explained)).slice(0, 5) };
  }

  window.__study = { run, purity, brief, decompose, state: () => window.__studyState };
  console.log("study.js loaded: await __study.run(26, { layout: \"ttb\" }) · __study.brief() · __study.purity()");
})();
