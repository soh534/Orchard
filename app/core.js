// THE PAGE'S CORE (2026-11-01, THE PAGE IS STATE, VIEW-MODELS AND VIEWS: every control, view and derivation reads one store, so none
// keeps a copy that drifts and nothing redraws that did not change). STATE: one reactive store (Vue's reactivity, the standalone package): every read is tracked,
// every write - deep, a rule's row edited in place included - notifies exactly its readers. CONTROLS are views of state: a bound
// control's value IS its field. DATA: a reply is raw (never proxied); a store's map is shallow-reactive, so a landing notifies the
// readers of that address alone. VIEW-MODELS: pure derivations, memoized by what they read and compared structurally - an input
// change that leaves a view-model the same yields the same object. VIEWS: draw(vm) writes the DOM from the view-model alone (tracking
// paused), at most once a frame. flush() runs the pending views now.
function wallAt(t) { return performance.timeOrigin + t; }   // THE PERSON'S CLOCK, ONE DEFINITION: a moment of the page's own timeline (performance.now, an entry's start) on the browser's clock - when the page did or showed something (a frame's stamp, 'as of' a read, a view written between tabs). Never a moment of the market: what moment it is in the world the page shows is the instance's (instanceNow, app/index.html)
function wallNow() { return wallAt(performance.now()); }   // the person's clock now
const FIRST_SCRIPT = wallNow();   // THE PAGE'S OPEN: the moment its own first script ran, on the machine's clock (pageOpen)
const { reactive, shallowReactive, computed, ReactiveEffect, markRaw, toRaw, pauseTracking, resetTracking } = VueReactivity;
// THE PAGE ESCAPES EVERY WORD IT WRITES (2026-12-20): a value written into the page is text - a saved name, a mix's, a book's words, the
// vendor's, the server's error, a typed name alike - unless it is the code's own markup. There is ONE way markup is made: the tag html`...`,
// whose literal text is the code's and whose every interpolated value is text, escaped as it is put in - except a part made by html`` itself.
// Its result is a string that carries the page's mark around each part it made (a mark no reply can hold: it is born at the page's open), so
// markup still composes as strings do (+, join, a template) and a word joined to it loose stays a word. ONE SETTER writes markup into the
// page (setHtml): only the marked parts are written as markup, every other character as text. A value cannot go into an element's handler
// or an unquoted attribute (refused as the template is first used: escaping cannot keep a word a word there). The tripwire refuses any other
// write of markup in the page's own code (page-markup, app/tripwire.py).
const { html, setHtml } = (() => {
  const r = new Uint32Array(2);
  crypto.getRandomValues(r);
  const OPEN = "\uE000" + r[0].toString(36) + r[1].toString(36) + "\uE001", CLOSE = "\uE002";
  const PART = new RegExp(OPEN + "([^\uE000-\uE002]*)" + CLOSE, "g");
  const REF = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const text = s => s.replace(/[&<>"'\uE000-\uE002]/g, c => REF[c] || "&#x" + c.charCodeAt(0).toString(16) + ";");
  function markupOf(v) {                             // a value as markup: the parts html`` made as they are, every other character as text
    const s = String(v);
    if (!s.includes("\uE000")) { return text(s); }
    let out = "", at = 0;
    for (const m of s.matchAll(PART)) { out += text(s.slice(at, m.index)) + m[1]; at = m.index + m[0].length; }
    return out + text(s.slice(at));
  }
  function unsafeAt(lit) {                           // the literal text before a value ends inside a tag, in a handler's value or where an unquoted value begins
    let st = 0, q = "", tagAt = 0, valAt = 0;          // 0 text, 1 inside a tag, 2 inside a quoted value
    for (let i = 0; i < lit.length; i++) {
      const c = lit[i];
      if (st === 0) { if (c === "<" && /[a-zA-Z]/.test(lit[i + 1] || "")) { st = 1; tagAt = i; } }
      else if (st === 1) { if (c === '"' || c === "'") { st = 2; q = c; valAt = i; } else if (c === ">") { st = 0; } }
      else if (c === q) { st = 1; }
    }
    if (st === 2) { return /\son[a-zA-Z]+\s*=\s*$/.test(lit.slice(tagAt, valAt)); }
    return st === 1 && /=\s*$/.test(lit);
  }
  const checked = new WeakSet();
  function html(strings, ...vals) {
    if (!Array.isArray(strings) || !Array.isArray(strings.raw) || !Object.isFrozen(strings)) { throw new Error("html is a template tag: html`...` - markup is the code's own literal text"); }
    if (!checked.has(strings)) {
      let lit = "";
      for (let i = 0; i < vals.length; i++) {
        lit += strings[i];
        if (unsafeAt(lit)) { throw new Error("html`` refuses a value inside an element's handler or an unquoted attribute (escaping cannot keep it a word there): " + lit.slice(-80)); }
        lit += " ";                                  // the value, as a space: it ends no tag and opens no quote
      }
      checked.add(strings);
    }
    let out = strings[0];
    for (let i = 0; i < vals.length; i++) { out += markupOf(vals[i]) + strings[i + 1]; }
    return OPEN + out + CLOSE;
  }
  function setHtml(el, v) { el.innerHTML = v == null ? "" : markupOf(v); }   // THE ONE WRITE OF MARKUP INTO THE PAGE
  return { html, setHtml };
})();
// A LINE'S WORDS ARE CUT BY THE LAYOUT AND WHOLE IN ITS TITLE: the two halves of the page's one rule for the words a frame writes (.oneline,
// app/index.html). The title is the whole of what the line says, then what stands behind it where the line has more to tell (data-more).
function lineTitle(el, whole = el.textContent.trim()) { el.title = whole + (el.dataset.more ? " - " + el.dataset.more : ""); }
function lineSays(el, words) { el.textContent = words; lineTitle(el, words); }

const S = reactive({});                              // THE PAGE'S STATE: every fact the reader chose or the page decided
let _drawing = null;                                 // the view drawing now (null outside a draw)
const DRAW_LEAKS = [];                               // A DRAW READS ITS VIEW-MODEL ALONE: every state name or control a draw read besides it (the suite asserts none)
function _leak(what) { if (_drawing && DRAW_LEAKS.length < 200 && !DRAW_LEAKS.includes(_drawing + " read " + what)) { DRAW_LEAKS.push(_drawing + " read " + what); } }
function stateNames(init) {                          // the page's state names are S's fields: `stackMode` reads and writes S.stackMode - every reader tracked, no rename
  for (const k of Object.keys(init)) {
    S[k] = init[k];
    Object.defineProperty(window, k, { get() { _leak(k); return S[k]; }, set(v) { S[k] = v; }, enumerable: true, configurable: false });
  }
}
function derivedNames(defs) {                       // A PAGE NAME THAT IS DERIVED: read, it is its derivation's value (tracked); written, it refuses - what it says is decided where it is derived
  for (const k of Object.keys(defs)) {
    const c = computed(() => noNeed(defs[k]));      // a derivation asks for no need
    Object.defineProperty(window, k, { get() { _leak(k); return _fresh ? defs[k]() : c.value; }, set() { throw new Error(k + " is derived - change what it is derived from"); }, enumerable: true, configurable: false });
  }
}
function stateShallow(init) {                        // A REGISTRY HELD AS STATE (the instruments, the tree's record): its fields tracked - one added, replaced or deleted is a tracked write - their values read as they are; replaced whole, it is tracked too
  for (const k of Object.keys(init)) {
    S[k] = markRaw(shallowReactive(init[k]));
    Object.defineProperty(window, k, { get() { _leak(k); return S[k]; }, set(v) { S[k] = v && typeof v === "object" ? markRaw(shallowReactive(v)) : v; }, enumerable: true, configurable: false });
  }
}
// THE PAGE'S MEMORY (2026-11-02, state is marked explicitly): what a draw, a handler, a gesture or the transport keeps for itself -
// its hit list, its last painted frame, a timer, a drag under way, a counter. It is not state: nothing derived from state may read it (a
// view-model, a derivation or a need that read it would not follow it). Each name is an accessor, so such a read is recorded (the suite
// asserts none); a draw reads its own memory freely. Every top-level name of the page is state, a store, a constant or memory - declared.
const MEMORY_READS = [];
let _deriving = 0;                                   // a derivation computing now (its reads are its inputs)
const _CORE_FNS = new Set(["get", "_memLeak", "noNeed", "fn", "run", "get value", "computed", "refreshComputed", "ReactiveEffect.run", "ComputedRefImpl.get value", "Object.get"]);
function _readWhere() {                              // the page's functions that made a read, innermost first (the first three), for the record
  const out = [];
  for (const ln of String(new Error().stack || "").split("\n").slice(1)) {
    const m = /^\s*at\s+(?:async\s+)?([\w$.<> ]+?)\s+\(/.exec(ln);
    if (m && !_CORE_FNS.has(m[1]) && !/^(?:Object|Array|Map|Set|Reflect|Proxy)\./.test(m[1])) { out.push(m[1]); if (out.length === 3) { break; } }
  }
  return out.length ? " (" + out.join(" < ") + ")" : "";
}
function _memLeak(k) { const s = (NEED_NOW ? "the need '" + NEED_NOW.name + "'" : "a derivation") + " read " + k + _readWhere(); if (MEMORY_READS.length < 200 && !MEMORY_READS.includes(s)) { MEMORY_READS.push(s); } }
function memory(init) {
  const M = {};
  for (const k of Object.keys(init)) {
    M[k] = init[k];
    Object.defineProperty(window, k, { get() { if ((_deriving > 0 || NEED_NOW) && !_drawing) { _memLeak(k); } return M[k]; }, set(v) { M[k] = v; }, enumerable: true, configurable: false });
  }
}
function stateRaw(init) {                            // DATA HELD AS STATE (a tree, a registry): replaced whole, never proxied - the name is tracked, its contents are read as they are
  for (const k of Object.keys(init)) {
    S[k] = init[k] && typeof init[k] === "object" ? markRaw(init[k]) : init[k];
    Object.defineProperty(window, k, { get() { _leak(k); return S[k]; }, set(v) { S[k] = v && typeof v === "object" ? markRaw(v) : v; }, enumerable: true, configurable: false });
  }
}

function chipOf(o) { return reactive(o); }           // A CHIP IS STATE FROM ITS BIRTH: its maker's reference and the chip list's element are one object, every field a tracked read and write

const ctl = reactive({});                            // THE CONTROLS' VALUES, by element id: ctl.viewMode is the view-mode select's value
function _nativeProp(el, prop) {                     // the browser's own accessor of an element's value / checked
  for (let p = Object.getPrototypeOf(el); p; p = Object.getPrototypeOf(p)) {
    const d = Object.getOwnPropertyDescriptor(p, prop);
    if (d && d.get) { return d; }
  }
  return null;
}
function bind(el) {                                  // A CONTROL IS A VIEW OF ITS FIELD: its value (a checkbox: checked) reads ctl[id] - a tracked read - and a write
  const id = el.id, prop = el.type === "checkbox" || el.type === "radio" ? "checked" : "value", nat = _nativeProp(el, prop);   // through code or the reader's hand sets the element and the field together
  if (!id || !nat || Object.prototype.hasOwnProperty.call(el, prop)) { return; }
  ctl[id] = nat.get.call(el);
  Object.defineProperty(el, prop, {
    get() { _leak("#" + id); void ctl[id]; return nat.get.call(el); },   // a tracked read of the field; what the element holds is the answer (a select whose options were just written reads true before its field catches up)
    set(v) { nat.set.call(el, v); ctl[id] = nat.get.call(el); },   // the element decides what a value becomes (a select given an option it lacks holds "")
    configurable: true,
  });
  const take = () => { const v = nat.get.call(el); if (ctl[id] !== v) { ctl[id] = v; } };
  el.addEventListener("input", take, true); el.addEventListener("change", take, true);   // the reader's hand: the field first, before any handler reads it
  if (el.tagName === "SELECT") { new MutationObserver(take).observe(el, { childList: true, subtree: true }); }   // its options written again: what it holds now
}
function bindAll(root) { for (const el of (root || document).querySelectorAll("select[id], input[id], textarea[id]")) { bind(el); } }
function bindControls() {                            // every control of the page bound now, and every one added later (a panel's own select made by its draw) bound as it arrives
  bindAll(document);
  new MutationObserver(muts => {
    for (const m of muts) { for (const n of m.addedNodes) { if (n.nodeType !== 1 || n.namespaceURI !== "http://www.w3.org/1999/xhtml") { continue; } if (n.id && /^(SELECT|INPUT|TEXTAREA)$/.test(n.tagName)) { bind(n); } if (n.firstElementChild) { bindAll(n); } } }
  }).observe(document.body, { childList: true, subtree: true });
}

const NONE = Symbol("none");
let _fresh = false;                                  // THE STALENESS PROBE evaluating (staleViews): every derived value is computed afresh from what it reads, never its memo
function same(a, b) {                                // STRUCTURAL EQUALITY over plain data; a raw object (a reply, a DOM node) is the same only as itself
  if (a === b) { return true; }
  if (typeof a === "number" && typeof b === "number") { return a !== a && b !== b; }
  if (!a || !b || typeof a !== "object" || typeof b !== "object") { return false; }
  if (a.__v_skip || b.__v_skip || a instanceof Node || b instanceof Node) { return false; }
  if (Array.isArray(a)) {
    if (!Array.isArray(b) || a.length !== b.length) { return false; }
    for (let i = 0; i < a.length; i++) { if (!same(a[i], b[i])) { return false; } }
    return true;
  }
  if (Array.isArray(b) || Object.getPrototypeOf(a) !== Object.getPrototypeOf(b)) { return false; }
  if (a instanceof Map || a instanceof Set) { return false; }
  const ka = Object.keys(a), kb = Object.keys(b);
  if (ka.length !== kb.length) { return false; }
  for (const k of ka) { if (!Object.prototype.hasOwnProperty.call(b, k) || !same(a[k], b[k])) { return false; } }
  return true;
}
function derive(fn) {                                // A VIEW-MODEL: recomputed when what it read changes; the same object back while its value is the same
  let last = NONE;
  const c = computed(() => { const v = noNeed(fn); if (last !== NONE && same(v, last)) { return last; } last = v; return v; });   // what it asks (if it asks) is no need's: a derivation computed inside a need's run is not that need's ask
  return { get value() { return _fresh ? fn() : c.value; } };   // read: the memo (tracked) - or, while the probe evaluates, its value afresh
}

const _pending = new Set();
let _frame = 0, _frameTo = 0, _viewSeq = 0;
const PERF = { frames: [], long: [], ring: [] };     // THE PAGE RECORDS WHAT IT COSTS (2026-11-03, after the browser reported the page not responding): the slow frames (their time by view family, the slowest views), the browser's long tasks, the ring's own frames - the newest kept, each ring frame carries and clears them
const PERF_KEEP = 60, PERF_SLOW_MS = 50;
function pageOpen() {                                // THE PAGE'S OPEN, on the machine's clock (ms), from the browser's own record of it: when it began, its request, its reply's end, the page before's unload (its start and end; none when no page of this origin stood before it), its first script - so a slow open says which side of the page before's leaving it waited on (it rides the page's first frame: ringPost)
  const n = performance.getEntriesByType("navigation")[0];
  if (!n) { return null; }
  const at = x => Math.round(wallAt(x));
  return { how: n.type, began: at(0), request: at(n.requestStart), replied: at(n.responseEnd), unload: n.unloadEventEnd > 0 ? [at(n.unloadEventStart), at(n.unloadEventEnd)] : null, script: Math.round(FIRST_SCRIPT) };
}
let _flushCost = null;                               // the frame being measured: {fam: {family: {n, vm, draw, drawn}}, top: [[vm, draw, view]]}
try { new PerformanceObserver(l => { for (const e of l.getEntries()) { PERF.long.push({ t: Math.round(wallAt(e.startTime)), ms: Math.round(e.duration) }); } if (PERF.long.length > PERF_KEEP) { PERF.long.splice(0, PERF.long.length - PERF_KEEP); } }).observe({ entryTypes: ["longtask"] }); } catch (e) {}   // a browser without it has only the frames
const VIEWS = new Set();                             // every live view, for the suite and the ring
function _schedule() {                               // the next frame - or, where frames are frozen (a hidden or headless tab), a timer's turn: whichever comes first draws
  if (_frame || _frameTo) { return; }
  _frame = requestAnimationFrame(() => flush(FRAME_BUDGET_MS)); _frameTo = setTimeout(() => flush(FRAME_BUDGET_MS), 100);
}
// A FRAME WRITES, READS ONCE, THEN PAINTS (2026-11-03, the page stopped responding; the flight recorder: 86 charts in one task, 92% of it the layouts their size reads forced): what a view can paint only at its box's size - a chart - writes
// its structure in its draw and leaves here how to measure it and how to paint it. After every view has written, the frame measures all that wait (one layout: no write between the reads) and paints them, those on screen first; a frame on the
// clock stops at its budget and the next goes on (input is served between); flush() called by hand paints all. A newer paint under a key replaces the one waiting: only the latest picture is drawn.
const _paints = new Map();                            // key -> {measure, paint, on}
const FRAME_BUDGET_MS = 40;
function afterLayout(key, measure, paint) { _paints.delete(key); _paints.set(key, { measure, paint, on: null }); _schedule(); }
// THE LAYOUT SEVERAL VIEWS SHARE IS WRITTEN ONCE, AFTER THEM: what lays out the structures many views wrote together (the chart area's shares
// among its blocks) runs once in the frame, after every view has written and before the measures - never inside a draw, so a draw reads its
// view-model alone and the layout is written once however many views asked for it.
const _lays = new Map();                              // key -> its writer, once in this frame
function layAfterViews(key, fn) { _lays.set(key, fn); _schedule(); }
function perfPart(part, ms) { if (_flushCost) { _flushCost.parts[part] = (_flushCost.parts[part] || 0) + ms; } }   // a part of a draw, in the frame being measured
function _costOf(fam, name, vm, draw) {               // a view's part of the frame being measured
  if (!_flushCost) { return; }
  const f = _flushCost.fam[fam] || (_flushCost.fam[fam] = { n: 0, vm: 0, draw: 0, drawn: 0 });
  f.n++; f.vm += vm; f.draw += draw; if (draw > 0) { f.drawn++; }
  if (vm + draw > 20) { _flushCost.top.push([Math.round(vm), Math.round(draw), name]); }
}
function uiView(name, vmOf, draw) {                    // A VIEW: draw(vm) runs when its view-model changed - once a frame at most, the DOM written from the view-model alone
  const vmc = typeof vmOf === "function" ? derive(vmOf) : vmOf, vmFn = typeof vmOf === "function" ? vmOf : () => vmOf.value;
  const v = { name, vmc, vmFn, draw, drawn: NONE, draws: 0, dead: false, err: null, seq: ++_viewSeq };   // seq: views are drawn in the order they were made (a chart's picture before its cursor)
  const fam = name.split(" ")[0];                    // the family it is counted under (a chart's picture: "chart", its cursor: "cursor")
  const run = () => {
    const t0 = performance.now();
    const m = vmc.value;                             // tracked: the view follows its view-model
    const t1 = performance.now();
    if (m === v.drawn) { _costOf(fam, name, t1 - t0, 0); return; }
    v.drawn = m;
    pauseTracking(); _drawing = v.name;              // the draw reads nothing else: what it shows is its view-model (a read of state besides it is recorded)
    try { draw(m); v.draws++; v.err = null; }
    catch (e) { v.err = e; throw e; }                // recorded on the view; the frame draws the others, then throws it
    finally { _drawing = null; resetTracking(); _costOf(fam, name, t1 - t0, performance.now() - t1); }
  };
  v.effect = new ReactiveEffect(run);
  v.effect.scheduler = () => { if (!v.dead) { _pending.add(v); _schedule(); } };   // something it read may have changed: drawn at the frame, if its view-model did
  v.dispose = () => { v.dead = true; _pending.delete(v); v.effect.stop(); VIEWS.delete(v); };
  VIEWS.add(v);
  _pending.add(v); _schedule();                      // its first picture on the next frame (or the next flush)
  return v;
}
const _needPending = new Set();
const NEEDS = new Set();
// THE PAGE'S VIEW STANDS BEFORE ANYTHING IS ASKED (2026-11-07: every reload booted into the default view, asked the map for it,
// and the restore of the kept view then cancelled those asks - the server's child held 5.6 s for nothing). What a need asks is what the
// page's view requires, and the page has no view of its own until the boot restores the one last left (or takes the default when none
// was kept): until then no need runs - each stays pending and runs at the first frame after viewStands(), on the view as restored.
// The views draw meanwhile (the menus the restore lands its picks in); they ask nothing.
const _stood = shallowReactive({ on: false });      // the page's view stands: read by the needs' pass, and by what may write the view (a page that has none writes none)
function viewStands() { _stood.on = true; _schedule(); }
function viewStood() { return _stood.on; }
// A NEED OWNS ITS ASKS (2026-11-02, the page's rebuild, its eighth step): each run of a need records the channels it asked (or found
// answered); an ask lives while some need asks it - a channel the last of its needs no longer asks is the page's to stop at once
// (onUnasked), when that need runs, not at the end of a pass. Who asks what is state (ASKED: a channel -> the labels of its needs, the
// panes they ask for), so a view can say what a pane's asks met.
let NEED_NOW = null;                                 // the need running now: what it asks is its own
const ASKERS = new Map();                            // channel -> the needs asking it now
const ASKED = shallowReactive({});                   // channel -> the labels of the needs asking it now (sorted, comma-joined)
let onUnasked = null;                                // the page's: a channel no need asks any more (its work in flight is stopped)
function noNeed(fn) { const up = NEED_NOW; NEED_NOW = null; _deriving++; try { return fn(); } finally { _deriving--; NEED_NOW = up; } }   // a derivation computing: no need attributed, and what it reads is its input (the page's memory is recorded)
function needAsk(channel) { if (NEED_NOW) { NEED_NOW.asks.set(channel, NEED_NOW.pane || ""); } }   // the need running now asks this channel, for the pane it asks for now
function asking(pane) { if (NEED_NOW) { NEED_NOW.pane = pane; } }   // THE PANE A NEED ASKS FOR is the need's own: its asks from here on are for this pane (null: for none); a run begins asking for none
function needPane() { return NEED_NOW ? NEED_NOW.pane : null; }   // the pane the running need asks for (a task carries it: the ring and the suite read who asked)
function needRunning() { return NEED_NOW !== null; }   // an ask made now is a need's: the need owns it, and stops it when it asks it no more (onUnasked)
function _asksChanged(n, was) {                      // a need's asks after its run against those before: the askers, ASKED, and the channels no need asks any more
  const changed = new Set();
  for (const [ch, lb] of n.asks) { if (was.get(ch) !== lb) { let s = ASKERS.get(ch); if (!s) { s = new Set(); ASKERS.set(ch, s); } s.add(n); changed.add(ch); } }
  for (const ch of was.keys()) { if (!n.asks.has(ch)) { const s = ASKERS.get(ch); if (s) { s.delete(n); if (!s.size) { ASKERS.delete(ch); } } changed.add(ch); } }
  for (const ch of changed) {
    const s = ASKERS.get(ch);
    if (!s) { if (ch in ASKED) { delete ASKED[ch]; } if (onUnasked) { onUnasked(ch); } continue; }
    const labels = [...new Set([...s].map(m => m.asks.get(ch)))].sort().join(",");
    if (ASKED[ch] !== labels) { ASKED[ch] = labels; }
  }
}
function need(name, fn) {                            // A NEED: what the state requires of the server, asked (and what it no longer requires, cancelled) - run at the frame before the views, again when what it read changes
  const n = { name, dead: false, runs: 0, asks: new Map(), pane: null };
  n.effect = new ReactiveEffect(() => {
    n.runs++;
    const was = n.asks, up = NEED_NOW;
    n.asks = new Map(); n.pane = null; NEED_NOW = n;
    try { fn(); }
    finally { NEED_NOW = up; pauseTracking(); try { _asksChanged(n, was); } finally { resetTracking(); } }   // the bookkeeping is no dependency of the need
  });
  n.effect.scheduler = () => { if (!n.dead) { _needPending.add(n); _schedule(); } };
  n.dispose = () => { n.dead = true; _needPending.delete(n); n.effect.stop(); NEEDS.delete(n); const was = n.asks; n.asks = new Map(); _asksChanged(n, was); };
  NEEDS.add(n); _needPending.add(n); _schedule();
  return n;
}
const FRAME_ENDS = [];                               // WHAT THE PAGE READS OF ITSELF AS A FRAME ENDS (every need asked, every view drawn): the task layer's rest
function frameEnd(fn) { FRAME_ENDS.push(fn); }
const FRAME_READS = [];                              // WHAT THE FRAME READS OF THE PAGE BEFORE IT DRAWS (a box's size): the layout's facts become state at the frame's start, whether or not the browser has said they changed
function frameRead(fn) { FRAME_READS.push(fn); }
function flush(budget) {                             // THE FRAME: the page's boxes read, the needs asked, then every pending view drawn, in the order asked; what one asks or draws for another runs in this flush too
  if (_frame) { cancelAnimationFrame(_frame); _frame = 0; }
  if (_frameTo) { clearTimeout(_frameTo); _frameTo = 0; }
  let first = null;
  const go = f => { try { f(); } catch (e) { if (!first) { first = e; } } };   // one that throws does not stop the others
  const t0 = performance.now(); let tNeeds = 0;
  _flushCost = { fam: {}, top: [], parts: {} };
  const tr = performance.now();
  for (const f of FRAME_READS) { go(f); }
  perfPart("reads", performance.now() - tr);
  for (let round = 0; round < 4; round++) {          // WHAT THE MEASURE MOVED RUNS IN ITS FRAME (2026-11-10, THE STACK ASKS WHAT IS IN VIEW): the layout's facts the measure takes as state (a chart's place, its panes' sizes) move needs and views - they run before any paint, so a frame that ends with nothing in flight has nothing more to ask
    const tPass = performance.now();
    for (let guard = 0; ((_stood.on && _needPending.size) || _pending.size) && guard < 100; guard++) {
      if (_stood.on) {                               // the needs first - once the page's view stands (viewStands)
        const needs = [..._needPending]; _needPending.clear();
        const tn = performance.now();
        for (const n of needs) { if (!n.dead && (n.runs === 0 || n.effect.dirty)) { go(() => n.effect.run()); } }
        tNeeds += performance.now() - tn;
        if (_needPending.size) { continue; }
      }
      const list = [..._pending].sort((p, q) => p.seq - q.seq); _pending.clear();
      for (const v of list) { if (!v.dead && (v.drawn === NONE || v.effect.dirty)) { go(() => v.effect.run()); } }
    }
    for (const [k, f] of [..._lays]) { _lays.delete(k); go(f); }   // the layouts the views left: each once, after them all, before the measures read
    perfPart("pass", performance.now() - tPass);          // the needs and the views, the reads their view-models make included: what the families' own times leave out
    const tm = performance.now();
    for (const it of _paints.values()) { if (it.on === null) { go(() => { it.on = !!it.measure(); }); } }   // one layout: nothing is written between these reads
    perfPart("measure", performance.now() - tm);
    if (!((_stood.on && _needPending.size) || _pending.size)) { break; }
  }
  if (_paints.size) {
    const tp = performance.now(), stop = typeof budget === "number" ? tp + budget : Infinity;
    const order = [..._paints.entries()].sort((p, q) => (q[1].on ? 1 : 0) - (p[1].on ? 1 : 0));   // those on screen first, in the order asked (a chart before its cursor)
    for (const [k, it] of order) {
      if (performance.now() >= stop) { break; }
      _paints.delete(k);
      go(it.paint);
    }
    perfPart("paint", performance.now() - tp);
    if (_paints.size) { _schedule(); }
  }
  const ms = performance.now() - t0, C = _flushCost; _flushCost = null;
  if (ms >= PERF_SLOW_MS) {
    const fam = {}; for (const [k, f] of Object.entries(C.fam)) { fam[k] = { n: f.n, drawn: f.drawn, vm: Math.round(f.vm), draw: Math.round(f.draw) }; }
    PERF.frames.push({ t: wallNow(), ms: Math.round(ms), needs: Math.round(tNeeds), parts: Object.fromEntries(Object.entries(C.parts).map(([k, v]) => [k, Math.round(v)])), fam, top: C.top.sort((p, q) => (q[0] + q[1]) - (p[0] + p[1])).slice(0, 5) });
    if (PERF.frames.length > PERF_KEEP) { PERF.frames.shift(); }
  }
  for (const f of FRAME_ENDS) { go(f); }
  if (first) { throw first; }                        // AN ERROR TRAVELS UP UNTOUCHED: after the frame, to whoever asked for it (the page's error handler, the suite's catch)
}
function staleViews() {                             // A VIEW-MODEL IS NEVER STALE (the rig at the seam of state and screen): each live view's memoized view-model against one computed afresh from what it reads - a difference names a view reading something that is not state (its memo kept a value the page has left)
  const out = [];
  for (const v of VIEWS) {
    if (v.dead) { continue; }
    let memo, fresh;
    pauseTracking();
    try { memo = v.vmc.value; _fresh = true; fresh = v.vmFn(); }
    catch (e) { out.push(v.name + " (threw: " + (e && e.message) + ")"); continue; }
    finally { _fresh = false; resetTracking(); }
    if (!same(memo, fresh)) { out.push(v.name); }
  }
  return out;
}
function untracked(fn) { pauseTracking(); try { return fn(); } finally { resetTracking(); } }   // a read that is not a dependency (a handler's look at the state it is about to change)

// A PAGE STAYS ON THE RELEASE THAT SERVED IT (2026-11-10 - the page's half; the server's is serve.py's door, its
// releases and its lives). The page is the version of the page files it was loaded with: PAGE, the meta the server stamps it with
// (orchard-page). It names that version on every ask - window.fetch itself is the one way an ask leaves, so none can leave without it; a
// beacon and its life's stream name it in their address - and the release that served it answers its reads wherever the port has moved.
// Every reply names the version the release answering the port serves (X-Orchard-Page-Current): a page of another one MOVES - reloads into the
// current one - when its tab goes hidden, so the user never sees it go, and its view and unsaved work come back with it (index.html: a tab that
// reloads comes back as it left). A 409 {reload} - a write from a page that is not the current one, a page whose release has gone - is
// never handed to the ask that met it: nothing lands from it, and the page reloads at its first rest, a frame that ends with no ask of
// its in flight. THE PAGE'S LIFE is one stream while it is open (/life, an EventSource), counted by its release; told to move (the server
// holding it has left the port), the page opens its next life through the app's port and lets the first go once the next is open, so
// its release never counts none between the two; a life refused is a release gone, and the page reloads at its first rest. The life
// holds one of the browser's six connections to the host (the task layer's heavy asks leave room for it).
const PAGE = (() => {
  const m = document.querySelector('meta[name="orchard-page"]');
  if (!m || !m.content) { throw new Error("the page carries no version (its orchard-page meta): it was not served by serve.py"); }
  return m.content;
})();
// THE PAGE HOLDS WHAT ITS SERVER ANSWERS IT, AND NOTHING ELSE. Who each ask answers is the server's (serve.py's tables); the page it serves is told,
// with its version, every ask that answers the one it is served to (orchard-answers: "GET /saved, POST /saved, ..."). A control names the asks it
// makes (data-asks, as they are named there), and stands while every one of them is answered: one that is not is no part of the page - taken out as
// the page is read, before any line of the page's own script runs or anything is drawn. Code that makes a control, or asks with none, reads the same
// fact (answers).
const answers = (() => {
  const m = document.querySelector('meta[name="orchard-answers"]');
  if (!m || !m.content) { throw new Error("the page does not say what answers it (its orchard-answers meta): it was not served by serve.py"); }
  const told = new Set(m.content.split(", "));
  const all = (...asks) => asks.every(a => told.has(a));
  const stand = () => { for (const el of document.querySelectorAll("[data-asks]")) { if (!all(...el.dataset.asks.split(", "))) { el.remove(); } } };
  const read = new MutationObserver(stand);
  read.observe(document, { childList: true, subtree: true });
  document.addEventListener("DOMContentLoaded", () => { stand(); read.disconnect(); }, { once: true });
  return all;
})();
const { pageRelease, askServer, heldWords, heldSay, heldAgain, HELD_AGAIN, waiters, startAsk, bootEnded, startOver, AGAIN_MS } = (() => {   // pageRelease() -> the page's release as it stands: {page, current, out, leaving, life, opened, unanswered (the moment the server stopped answering, or null), held (the addresses of the reads waiting), waiting (the server's words for the reads it said were of the moment)} (the ring's frame, the rigs); askServer: the page's one way to ask its server (below); heldWords / heldSay(of): why the held reads a waiter waits on are held (below); waiters(names), pageStarted(): the waiters the page has and the end of its start (below)
  const net = window.fetch.bind(window), beacon = navigator.sendBeacon.bind(navigator);
  let out = 0, current = null, leaving = null, gone = false, life = null, opened = 0;   // asks sent and not answered; the version the last reply named current; why the page reloads at its first rest; the life now; lives opened
  const ours = u => { try { return new URL(u, location.href).origin === location.origin; } catch (e) { return false; } };
  const named = u => { const a = new URL(u, location.href); a.searchParams.set("orchard_page", PAGE); return a.href; };
  function reload() { if (!gone) { gone = true; location.reload(); } }
  // AN ASK THE SERVER DID NOT ANSWER WAITS AT THE DOOR: a refused or dropped connection - never an answer of refusal, which travels up
  // untouched. A READ (GET, HEAD) is held and asked again once the server answers; a WRITE (the server's writes are POSTs) is never sent
  // again - whether it landed is not known, and its caller says so at the control that sent it (an Unanswered). While the server does not
  // answer the page says so in one line, since the moment the first ask met no answer, and one probe for every held ask learns when it
  // answers again. No caller writes a retry of its own: the page's start waits here the same way (askServer below holds what the server said passes).
  const PROBE_MS = 1000;                           // between two looks at whether the server answers
  let since = null, back = null;                   // the moment the server stopped answering (null while it answers); the one wait every held ask shares
  const held = shallowReactive(new Set());         // THE READS HELD, as state, one entry each {url, why, of, since}: why null - the server did not answer (the door); why its words - the server said the failure passes (askServer); of - its waiter (or waiters). An entry is never changed: a new reason is a new entry. What waits is named, never only counted
  // EVERY READ HAS A WAITER, BY CONSTRUCTION: the one its caller names (of), else the pane the need running now asks for (the task layer
  // names its need's pane, or its store's own waiter). A waiter is one the page registered (waiters: each with its one place where a held
  // read's words are said - a pane's wait, a panel's line, the data chip, the page's body while its start runs - every waiter's then,
  // for no pane is laid yet); "page" waits only during the start. THE START'S END IS DERIVED, never stamped: boot's own reads answered (bootEnded) and no read of the page's still out (asked, not answered) - so a read of the page held past boot keeps the start, and its words the body, until it is answered: no read of the page is ever out after the start. A read that names none is REFUSED, never sent: no read can be held with nobody to say why (its
  // refusal travels up to its caller, and pageRelease().waiterless lists it). WHY A HELD READ WAITS IS ITS WAITER'S: read here while the
  // hold lasts - heldWords(of) the distinct words of every read that waiter waits on, heldSay(of) the one line every place draws from
  // them; heldWords() every waiter's. The page's one line (lineSay) and pageRelease().waiting read the same entries.
  const WAITERS = new Set(), waiterless = [], start = shallowReactive({ booted: false }), startOut = shallowReactive(new Set());   // start: boot's own reads answered; startOut: the page's reads out now - state, read by the page's body
  function waiters(names) { for (const n of names) { WAITERS.add(n); } }   // the page's waiters, each with its place (index.html: HELD_PLACES)
  function bootEnded() { start.booted = true; }     // boot's own reads are answered: the start ends once no read of the page is out
  function startOver() { return start.booted && startOut.size === 0; }   // the page's start is over: "page" waits no more
  const waiterOf = init => (init && init.of != null) ? init.of : needPane();
  const START = Symbol("the page's start");      // the mark only startAsk puts on an ask: THE PAGE IS THE WAITER ONLY OF THE READS ITS START AWAITS
  const isWaiter = (w, init) => Array.isArray(w) ? w.length > 0 && w.every(x => isWaiter(x, init)) : WAITERS.has(w) && !(w === "page" && (startOver() || !(init && init[START])));   // the page: only through startAsk, only during the start
  function startAsk(url) { return askServer(url, { of: "page", [START]: true }).then(r => r.json()); }   // THE PAGE'S START ASKS THROUGH THIS ALONE: the page is the waiter of its reads, so boot awaits every one before its end (bootEnded) - each call awaited, alone or in an awaited Promise.all (the tripwire's start-read); a read boot does not await names its readers
  const waitsOn = (h, of) => Array.isArray(h.of) ? h.of.includes(of) : h.of === of;
  const heldSaid = h => h.why !== null ? h.why : "the server is not answering since " + new Date(h.since).toLocaleTimeString([], { hour12: false }) + " - asked again when it answers";
  function heldWords(of, person) { return [...new Set([...held].filter(h => (of === undefined || waitsOn(h, of)) && (person === undefined || !!h.person === person)).map(heldSaid))]; }   // person: only the reads that wait on a person (true), or only those that do not (false)
  function heldPerson(of) { return [...held].some(h => h.person && (of === undefined || waitsOn(h, of))); }   // WHETHER A READ THAT WAITER WAITS ON WAITS ON A PERSON (the server said so, as the failure was born: person) - every waiter's when none is named
  function heldAgain(of) { return heldPerson(of) ? HELD_PERSON : HELD_AGAIN; }   // what follows a waiter's held words: that they are asked again, and - when one waits on a person - that it goes on once the person has done what they say
  function heldSay(of) { const w = heldWords(of); return w.length ? w.join("  \u00b7  ") + "  \u00b7  " + heldAgain(of) : ""; }   // THE ONE LINE OF A WAITER'S HELD READS: why, in the server's words, and that it is asked again - every place draws this
  const HELD_AGAIN = "asked again by itself", HELD_PERSON = "asked again by itself, and goes on once that is done";
  class NoWaiter extends Error { constructor(url, of) { super("an ask with no waiter: " + url.split("?")[0] + " named " + JSON.stringify(of === undefined ? null : of) + " - every read names the pane, panel or chip that waits on it (askServer's of, or the need's pane)"); this.name = "no waiter"; } }
  class Unanswered extends Error { constructor() { super("whether it landed is not known"); this.name = "the server did not answer"; } }
  function waitingWords() { return [...new Set([...held].filter(h => h.why !== null).map(h => h.why))]; }   // the server's own words for every read it said passes, each once
  function lineSay() {                              // THE PAGE'S ONE LINE WHILE A READ IS HELD: the server not answering since when, else the server's own words for what passes; gone when nothing is held
    let el = document.getElementById("askHeld");
    const words = waitingWords();
    if (since === null && !words.length) { if (el) { el.remove(); } return; }
    if (!el) {                                       // THE HELD LINE COVERS NO CONTROL (2026-12-21): a row of the page's own column, at its foot under the stage - laid, never laid over, so nothing a person picks is under it at any width or length of its words; the bar, the timeline and every pane's head stay where they are while it comes and goes, only the stage's foot rises by its rows
      el = document.createElement("div");
      el.id = "askHeld";
      el.style.cssText = "flex:0 0 auto;background:var(--warn-bg);color:var(--amber);border-top:1px solid var(--warn-line);font:12px/19px Consolas,monospace;padding:2px 12px;overflow-wrap:anywhere";   // its rows on whole pixels (19 px, not 1.6 of 12: 19.2), so the stage it leaves stays whole
      (document.body || document.documentElement).appendChild(el);
    }
    const text = since !== null ? "the server is not answering since " + new Date(since).toLocaleTimeString([], { hour12: false }) + " \u00b7 the page asks again and draws when it answers" : words.join("  \u00b7  ");
    if (el.textContent !== text) { el.textContent = text; }
  }
  function notAnswering() {                         // -> the wait for the server to answer again: one probe, whatever number of asks hold
    if (back) { return back; }
    since = wallNow();
    lineSay();
    back = new Promise(res => {
      const probe = () => net("/ping", { cache: "no-store", headers: { "X-Orchard-Page": PAGE } }).then(() => { since = null; back = null; lineSay(); res(); }, () => setTimeout(probe, PROBE_MS));
      setTimeout(probe, PROBE_MS);
    });
    return back;
  }
  function answering(signal) {                      // a held read's wait: until the server answers, or its own cancel (the task system's: an ask made pointless stops at once, held or not)
    const b = notAnswering(), cancelled = () => signal.reason || new DOMException("the ask was cancelled", "AbortError");
    if (!signal) { return b; }
    if (signal.aborted) { return Promise.reject(cancelled()); }
    return new Promise((res, rej) => {
      const stop = () => rej(cancelled());
      signal.addEventListener("abort", stop, { once: true });
      b.then(() => { signal.removeEventListener("abort", stop); if (!signal.aborted) { res(); } });
    });
  }
  function moveIfHidden() { if (document.visibilityState === "hidden" && current !== null && current !== PAGE) { reload(); } }   // THE MOVE: the tab hidden, and the release answering the port serves another version
  function leaveAtRest(why) { if (!leaving) { leaving = why; } _schedule(); }
  frameEnd(() => { if (leaving && !out) { reload(); } });   // the first rest after a refusal: a frame that ends with no ask of the page's in flight
  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (!ours(url)) { return net(input, init); }
    const headers = new Headers((init && init.headers) || (input instanceof Request ? input.headers : undefined));
    headers.set("X-Orchard-Page", PAGE);
    const method = String((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const reads = method === "GET" || method === "HEAD", signal = (init && init.signal) || (input instanceof Request ? input.signal : null);
    out++;
    let open = true;
    const answered = () => { if (open) { open = false; out--; if (leaving) { _schedule(); } } };
    const send = () => net(input, Object.assign({}, init, { headers })).then(async r => {
      const cur = r.headers.get("X-Orchard-Page-Current");
      if (cur && cur !== current) { current = cur; moveIfHidden(); }
      if (r.status === 409) {
        let said = null;
        try { said = await r.clone().json(); } catch (e) {}
        if (said && said.reload) { answered(); leaveAtRest("409 for " + url.split("?")[0] + ": " + (said.current && said.current !== PAGE ? "the current page is " + said.current : "its release has gone")); return new Promise(() => {}); }
      }
      answered();
      if (r.status === 401) { reload(); return new Promise(() => {}); }   // THE SESSION HAS ENDED: nobody signed in here any more, and the server gives one who is not the sign-in alone - whichever ask met it, none is answered, and the page goes where the server sends it
      return r;
    }, e => {
      if ((signal && signal.aborted) || (e && e.name === "AbortError")) { answered(); throw e; }   // the page's own cancel: no unanswered ask
      notAnswering();                                 // no answer: the page's line, and the probe that learns when the server answers
      if (!reads) { answered(); throw new Unanswered(); }   // A WRITE IS NEVER SENT AGAIN: said at the control that sent it
      const entry = { url, why: null, of: waiterOf(init), since };
      held.add(entry);
      const release = () => { held.delete(entry); };
      return answering(signal).then(() => { release(); return send(); }, ex => { release(); answered(); throw ex; });   // A READ WAITS, and is asked again once the server answers
    });
    return send();
  };
  // THE PAGE'S ONE WAY TO ASK ITS SERVER (askServer: fetch's own arguments, its Response back): every ask the page makes - at its start, on
  // a timer, on an input, through the task layer - goes through it, over the door above (the page's version on it, a 409's move, an ask
  // the server did not answer). A FAILURE BORN OF THE MOMENT IS THE SERVER'S WORD (transient: a research bench waiting on the supervisor's
  // run, no dataset yet, a lock another process held past its wait, the compute child unreachable): a READ so answered is never handed to
  // its asker - it is held here, the server's own words in the page's one line, and asked again AGAIN_MS later, until the server answers
  // (a value, or an error that stands: the answer to its ask, which travels up untouched and is shown at the pane that asked) or its asker
  // cancels it (the task system: an ask made pointless stops at once, held or not). Wherever an ask was made it meets this one rule: the
  // page's first asks, a pane's, a poll's. A WRITE is never sent again: its reply, whatever it says, is its sender's.
  const AGAIN_MS = 5000;                           // between two asks of a read the server said passes: the one rhythm the page asked such a read again at (a store's failure expired in 5 s), and the period a bench reads the supervisor at (supervisor_doing.KEEP_S) - a sooner ask meets the same reading
  async function passing(r) {                      // -> {why: the server's words, person: whether it waits on a person} when its reply says the failure passes (transient), else null: the reply as written, whatever its status
    if (r.ok) { return null; }
    let said = null;
    try { said = await r.clone().json(); } catch (e) { return null; }
    return said && said.transient === true ? { why: String(said.error), person: said.person === true } : null;
  }
  function pause(ms, signal) {                     // the wait between two asks of a held read: ended early by its asker's cancel
    if (!signal) { return new Promise(res => setTimeout(res, ms)); }
    const cancelled = () => signal.reason || new DOMException("the ask was cancelled", "AbortError");
    if (signal.aborted) { return Promise.reject(cancelled()); }
    return new Promise((res, rej) => {
      const t = setTimeout(() => { signal.removeEventListener("abort", stop); res(); }, ms);
      const stop = () => { clearTimeout(t); rej(cancelled()); };
      signal.addEventListener("abort", stop, { once: true });
    });
  }
  function askServer(input, init) {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const method = String((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const reads = method === "GET" || method === "HEAD", signal = (init && init.signal) || (input instanceof Request ? input.signal : null);
    const of = waiterOf(init);
    if (reads && !isWaiter(of, init)) { waiterless.push({ url, of: of === undefined ? null : of }); return Promise.reject(new NoWaiter(url, of)); }   // A READ WITH NO WAITER IS NEVER SENT
    const slot = init && init.slot;                // a connection slot the caller holds for it (the task layer's heavy asks): a held read does no work, so it gives its slot back while held and takes one again before it is asked again
    const ofStart = reads && (Array.isArray(of) ? of.includes("page") : of === "page"), mark = {};   // a read of the page's start: out until answered, and the start lasts while it is
    if (ofStart) { startOut.add(mark); }
    init = Object.assign({}, init, { of });        // its waiter, named once on the ask: the door holds it for the same waiter
    let entry = null;
    const release = () => { if (entry) { held.delete(entry); entry = null; lineSay(); } };
    const once = async () => {
      const r = await window.fetch(input, init);   // THE ONE CALL OF THE TRANSPORT: the door above, or what a rig puts in its place
      const said = reads ? await passing(r) : null;
      if (said === null) { release(); return r; }
      if (!entry || entry.why !== said.why || entry.person !== said.person) { if (entry) { held.delete(entry); } entry = { url, why: said.why, person: said.person, of, since: wallNow() }; held.add(entry); }   // held for the server's reason, for its waiter; a new reason is a new entry
      lineSay();
      if (slot) { slot.free(); }
      try { await pause(AGAIN_MS, signal); } finally { if (slot) { await slot.take(); } }
      return once();
    };
    return once().finally(() => { release(); if (ofStart) { startOut.delete(mark); } });
  }
  navigator.sendBeacon = (u, data) => beacon(ours(u) ? named(u) : u, data);
  function lifeOpen() {
    const es = new EventSource(named("/life"));
    opened++;
    es.addEventListener("move", () => {              // the server holding this life has left the port: the next opens through the app's port (relayed to the page's release), then this one goes
      if (es !== life) { return; }
      const next = lifeOpen();
      next.addEventListener("open", () => es.close(), { once: true });
    });
    es.addEventListener("signed-out", reload);       // the same end, told to a page that asks nothing
    es.addEventListener("error", () => { if (es === life && es.readyState === EventSource.CLOSED) { leaveAtRest("its life was refused: the release that served it has gone"); } });   // a dropped connection is retried by the stream itself; a refusal closes it
    life = es;
    return es;
  }
  lifeOpen();
  document.addEventListener("visibilitychange", moveIfHidden);
  return { pageRelease: () => ({ page: PAGE, current, out, leaving, life: life ? life.readyState : null, opened, unanswered: since, held: [...held].map(h => h.url), waiting: waitingWords(), waiterless: waiterless.slice() }), askServer, heldWords, heldSay, heldAgain, HELD_AGAIN, waiters, startAsk, bootEnded, startOver, AGAIN_MS };
})();
// A PRESS OF A CONTROL THAT WRITES IS SAID AT THAT CONTROL, UNTIL ITS NEXT PRESS: the outcome of a write is a fact about the last press
// of the control that sent it, held here as state (WRITES: control -> {url, out, said, refused}) - out: the write on its way; said: why it
// did not land, and refused whether it is known not to have: refused, the server's own words (its reply's error, untouched); not answered,
// the door's words (whether it landed is not known); a reply that could not be read, its reader's (not known either). It stands until that
// control's next press; a write that lands takes it away and hands its reply to its caller (landed), who never sees a refusal and so cannot
// forget one. The control's view reads writeSaid(control, url) - {said, refused} of its last press when that press asked what a press would
// ask now (the same name, the same act), else null - and writeOut(control), and draws them at the control; the passing status line never
// carries them.
const WRITES = shallowReactive({});
function writeFrom(control, url, init, landed) {
  if (WRITES[control] && WRITES[control].out) { return WRITES[control].out; }   // a click on a control the frame had not redrawn yet: the press on its way is the one
  const out = askServer(url, Object.assign({}, init, { method: "POST" })).then(r => r.json()).then(d => {
    if (d.error) { WRITES[control] = { url, out: null, said: String(d.error), refused: true }; return; }
    delete WRITES[control];
    landed(d);
  }, e => { WRITES[control] = { url, out: null, said: String(e), refused: false }; });
  WRITES[control] = { url, out, said: null, refused: false };
  return out;
}
function writeSaid(control, url) { const w = WRITES[control]; return w && w.said !== null && w.url === url ? { said: w.said, refused: w.refused } : null; }
function writeOut(control) { return !!(WRITES[control] && WRITES[control].out); }
