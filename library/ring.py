"""THE RING (2026-10-27: the video-ring workflow for every machine a person uses - a person works from the laptop's browser as much as the
desktop's, so a desktop recording would miss the person; THE PAGE RECORDS ITSELF). A FRAME is what the page shows at one moment: each visible
pane's own SVG, every control's value, the title / range / status / error lines, the window, the cursor, the asks in flight (the task
layer's own list) and the errors met since the page loaded, with the page's clock. The page posts a frame, gzipped, to the server it
was loaded from (POST /ring) whenever what it shows has changed and settled, never the same picture twice, and at once - flagged - when
a person presses the mark key (m, no text field focused: "the one I marked"). The server keeps each browser's frames under ITS OWN state
(paths.STATE / ring / <browser>: the live server's under the live .local, the dev server's under the dev checkout's verify state), named
by the server's clock and the page life, a rolling four hours; a marked frame stays a week. A browser is its own id, made once by the
page and kept in its storage, so the laptop's and the desktop's rings never mix; the browser's record (browser.json) says whose it is
(the user agent, the address it posts from, first and last frame). "ring 15:26" or "the one I marked" is then read here, on the
desktop, whichever machine's browser it was: `python ring.py show <browser> --at 15:26`, or app/ring.html in a browser, which lays the
frame's panes out under the page's own stylesheet, exactly as drawn.

  write(browser, gz, marked, page, ua, ip) -> name    a frame as received (gzipped JSON); the browser's record updated; the ring's turn
  frames(browser, t0=None, t1=None, marks=False)     [{name, t, marked, page, size}] oldest first (t = the server's clock, ms)
  read(browser, name) -> dict                         the frame
  browsers()                                           {browser: {ua, ip, first, last, frames, marks, bytes}}
  sweep(browser)                                       unmarked frames older than KEEP gone, marked ones older than KEEP_MARKED
  summary(frame, prev=None) -> lines                  a frame for a person: when, what is shown, the controls that differ from the frame
                                                       before, the asks in flight, the errors, the panes

Run: python ring.py                                        the rig
     python ring.py list                                   every browser's record
     python ring.py show <browser> [--at HH:MM[:SS]] [--mark [n]] [--frame <name>] [--svg <pane> <out.svg>]
                                                           a frame's summary: the one nearest a wall-clock time (and its neighbours), the
                                                           n-th most recent marked one (default the last), or one by name; --svg writes a
                                                           pane's SVG out"""
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
from pathlib import Path

import fileio
import paths

KEEP = 4 * 3600 * 1000              # a frame lives four hours (ms)
KEEP_MARKED = 7 * 24 * 3600 * 1000  # a marked frame a week
_NAME = re.compile(r"^(\d+)-([A-Za-z0-9]+)(\.mark)?\.json\.gz$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_PANE_TAGS = ("rect", "path", "text", "circle", "line")


def root(state=None):
    return Path(state or paths.STATE) / "ring"


def _browser(b):
    if not _ID.match(b or ""):
        raise ValueError("a browser is named by its id - letters, digits, - and _ (got %r)" % (b,))
    return b


def _dir(browser, state=None):
    return root(state) / _browser(browser)


def write(browser, gz, marked=False, page="", ua="", ip="", now_ms=None, state=None):
    """A frame as the page posted it: gzipped JSON, kept under the browser's own folder, named by the server's clock and the page life
    (<ms>-<page>[.mark].json.gz); the browser's record updated; then the ring's turn."""
    if not isinstance(gz, (bytes, bytearray)) or bytes(gz[:2]) != b"\x1f\x8b":
        raise ValueError("a frame is gzipped JSON (%d bytes with no gzip head)" % len(gz or b""))
    pg = re.sub(r"[^A-Za-z0-9]", "", page or "")[:16] or "p"
    d = _dir(browser, state)
    d.mkdir(parents=True, exist_ok=True)
    t = int(time.time() * 1000) if now_ms is None else int(now_ms)
    name = "%d-%s%s.json.gz" % (t, pg, ".mark" if marked else "")
    fileio.write_bytes(d / name, bytes(gz))
    meta = d / "browser.json"
    m = fileio.read_json(meta) if meta.exists() else {"first": t}
    if ua:
        m["ua"] = str(ua)[:200]
    if ip:
        m["ip"] = str(ip)[:60]
    m["last"] = t
    fileio.write_json(meta, m)
    sweep(browser, now_ms=t, state=state)
    return name


def frames(browser, t0=None, t1=None, marks=False, state=None):
    """The browser's frames, oldest first: name, t (the server's clock when it arrived, ms), marked, page, size (bytes)."""
    d = _dir(browser, state)
    out = []
    if not d.exists():
        return out
    with os.scandir(d) as it:
        for e in it:
            m = _NAME.match(e.name)
            if not m:
                continue
            t, mk = int(m.group(1)), bool(m.group(3))
            if marks and not mk:
                continue
            if (t0 is not None and t < t0) or (t1 is not None and t > t1):
                continue
            out.append({"name": e.name, "t": t, "marked": mk, "page": m.group(2), "size": e.stat().st_size})
    out.sort(key=lambda r: (r["t"], r["name"]))
    return out


def read(browser, name, state=None):
    if not _NAME.match(name or ""):
        raise ValueError("a frame is named <ms>-<page>[.mark].json.gz (got %r)" % (name,))
    p = _dir(browser, state) / name
    if not p.exists():
        raise ValueError("no frame %s for browser %s" % (name, browser))
    return json.loads(gzip.decompress(fileio.read_bytes(p)).decode("utf-8"))


def browsers(state=None):
    """Every browser that has posted: its record and what its ring holds."""
    r = root(state)
    out = {}
    if not r.exists():
        return out
    for d in sorted(r.iterdir()):
        if not d.is_dir() or not _ID.match(d.name):
            continue
        meta = d / "browser.json"
        m = fileio.read_json(meta) if meta.exists() else {}
        fr = frames(d.name, state=state)
        out[d.name] = {"ua": m.get("ua", ""), "ip": m.get("ip", ""), "first": m.get("first"), "last": m.get("last"),
                       "frames": len(fr), "marks": sum(1 for f in fr if f["marked"]), "bytes": sum(f["size"] for f in fr)}
    return out


def sweep(browser, now_ms=None, state=None):
    """The ring's turn: an unmarked frame older than KEEP is gone, a marked one older than KEEP_MARKED. Returns how many went."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    gone = 0
    d = _dir(browser, state)
    for f in frames(browser, state=state):
        if now - f["t"] > (KEEP_MARKED if f["marked"] else KEEP):
            try:
                (d / f["name"]).unlink()
                gone += 1
            except OSError:
                pass
    return gone


def _when(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S")


def summary(f, prev=None):
    """A frame's lines for a person."""
    L = []
    text = f.get("text") or {}
    L.append("%s%s  %s  %sx%s %s" % (_when(f.get("t", 0)), "  MARKED" if f.get("marked") else "", f.get("href", ""), f.get("w"), f.get("h"), f.get("theme", "")))
    L.append("  shown: %s  ·  title: %s  ·  range: %s" % (f.get("selected"), (text.get("stockTk") or "").strip()[:120], (text.get("stockRange") or "").strip()[:80]))
    L.append("  window: %s  ·  cursor: %s  ·  dock: %s" % (json.dumps(f.get("view")), json.dumps(f.get("cursor")), ",".join(k for k, v in (f.get("dock") or {}).items() if v)))
    if text.get("status"):
        L.append("  status: %s" % text["status"].strip()[:160])
    for e in text.get("paneErr") or []:
        L.append("  PANE ERROR: %s" % e[:200])
    c, pc = f.get("controls") or {}, (prev or {}).get("controls") or {}
    diff = {k: v for k, v in c.items() if pc.get(k) != v} if prev else {}
    if prev:
        L.append("  controls changed since the frame before (%d): %s" % (len(diff), ", ".join("%s=%s" % kv for kv in sorted(diff.items()))[:400]))
    asks = f.get("asks") or []
    L.append("  asks in flight (%d): %s" % (len(asks), "; ".join("%s%s %s (%s ms)" % (a.get("channel"), " queued" if a.get("queued") else "", (a.get("url") or "")[:90], a.get("ms")) for a in asks)[:600]))
    cnd = f.get("candles") or []
    if cnd:
        L.append("  candles loading (%d): %s" % (len(cnd), "; ".join(str(x)[:60] for x in cnd)[:300]))
    errs = f.get("errors") or []
    if errs:
        L.append("  errors met (%d): %s" % (len(errs), " | ".join("%s %s" % (_when(e.get("t", 0)), e.get("m", "")) for e in errs[-5:])[:600]))
    for pid, svg in (f.get("panes") or {}).items():
        counts = " ".join("%s %d" % (tag, svg.count("<" + tag)) for tag in _PANE_TAGS if svg.count("<" + tag))
        L.append("  pane %-11s %7d chars  %s" % (pid, len(svg), counts))
    return L


def _at(text):
    """HH:MM[:SS] on the local clock -> ms: the most recent such wall time (in the past)."""
    h, mi, s = (list(map(int, text.split(":"))) + [0, 0])[:3]
    now = dt.datetime.now()
    at = dt.datetime.combine(now, dt.time(h, mi, s))
    if at > now + dt.timedelta(seconds=60):
        at -= dt.timedelta(1)
    return int(at.timestamp() * 1000)


def _cli(a):
    if a[:1] == ["list"]:
        for b, m in browsers().items():
            print("%s  %s  frames %d (%d marked, %.1f MB)  first %s  last %s  %s" % (b, m["ip"], m["frames"], m["marks"], m["bytes"] / 1e6, _when(m["first"] or 0), _when(m["last"] or 0), m["ua"][:80]))
        if not browsers():
            print("no browser has posted to %s" % root())
        return 0
    if a[:1] == ["show"] and len(a) >= 2:
        b = a[1]
        fr = frames(b)
        if not fr:
            print("no frames for %s under %s" % (b, root()))
            return 1
        pick = []
        if "--frame" in a:
            pick = [f for f in fr if f["name"] == a[a.index("--frame") + 1]]
        elif "--mark" in a:
            k = a.index("--mark")
            n = int(a[k + 1]) if k + 1 < len(a) and a[k + 1].isdigit() else 1
            mk = [f for f in fr if f["marked"]]
            pick = mk[-n:-n + 1 or None] if len(mk) >= n else []
        elif "--at" in a:
            t = _at(a[a.index("--at") + 1])
            i = min(range(len(fr)), key=lambda k: abs(fr[k]["t"] - t))
            pick = fr[max(0, i - 2):i + 3]
        else:
            pick = fr[-3:]
        if not pick:
            print("no such frame among %d" % len(fr))
            return 1
        for f in pick:
            i = fr.index(f)
            prev = read(b, fr[i - 1]["name"]) if i > 0 else None
            d = read(b, f["name"])
            print("\n".join(["%s  (%s, %d bytes gz)" % (f["name"], "frame %d of %d" % (i + 1, len(fr)), f["size"])] + summary(d, prev)))
            print()
            if "--svg" in a:
                k = a.index("--svg")
                pane, out = a[k + 1], a[k + 2]
                svg = (d.get("panes") or {}).get(pane)
                if svg:
                    Path(out).write_text(svg, encoding="utf-8")
                    print("wrote %s's SVG to %s" % (pane, out))
                else:
                    print("the frame holds no pane %r (has %s)" % (pane, list((d.get("panes") or {}).keys())))
        return 0
    print(__doc__)
    return 2


def _selftest():
    import tempfile
    fails = []

    def check(ok, what):
        print(("PASS " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)

    gz = lambda o: gzip.compress(json.dumps(o).encode("utf-8"))
    with tempfile.TemporaryDirectory() as td:
        now = int(time.time() * 1000)
        old = now - 5 * 3600 * 1000
        week_old = now - 8 * 24 * 3600 * 1000
        n1 = write("b1", gz({"t": old, "panes": {}}), page="pA", now_ms=old, state=td, ua="UA1", ip="192.168.200.6")
        n2 = write("b1", gz({"t": old, "panes": {}}), marked=True, page="pA", now_ms=old + 1, state=td)
        write("b1", gz({"t": week_old}), marked=True, page="pA", now_ms=week_old, state=td)
        n4 = write("b1", gz({"t": now, "panes": {"map": "<svg><rect/><rect/></svg>"}, "controls": {"a": 1}, "asks": [], "errors": [], "text": {}}), page="pB", now_ms=now, state=td)
        fr = frames("b1", state=td)
        check([f["name"] for f in fr] == [n2, n4], "the ring's turn at the newest write: the five-hour-old unmarked frame gone, the marked one kept, the week-old marked one gone (%s; %s went)" % ([f["name"] for f in fr], n1))
        check(read("b1", n4, state=td)["controls"] == {"a": 1}, "a frame reads back as posted")
        b = browsers(state=td)["b1"]
        check(b["frames"] == 2 and b["marks"] == 1 and b["ua"] == "UA1" and b["ip"] == "192.168.200.6" and b["last"] == now and b["first"] == old, "the browser's record: ua, ip, first, last, counts (%r)" % b)
        check(frames("b1", marks=True, state=td) == [fr[0]] and frames("b1", t0=now, state=td) == [fr[1]] and frames("b1", t1=old + 1, state=td) == [fr[0]], "frames by marks and by time")
        lines = summary(read("b1", n4, state=td), read("b1", n2, state=td))
        check(any("rect 2" in ln for ln in lines) and any("controls changed since the frame before (1): a=1" in ln for ln in lines), "the summary counts a pane's shapes and names the controls that changed (%s)" % lines)
        for bad, why in ((lambda: write("..", gz({}), state=td), "an id that is not one"), (lambda: write("b2", b"{}", state=td), "a body that is not gzip"),
                         (lambda: read("b1", "x.json", state=td), "a name that is not a frame's"), (lambda: read("b1", "1-x.json.gz", state=td), "a frame that is not there")):
            try:
                bad()
                check(False, "refused: " + why)
            except ValueError as ex:
                check(True, "refused: %s (%s)" % (why, ex))
        check(frames("nobody", state=td) == [] and browsers(state=td).get("nobody") is None, "a browser that never posted has no frames and no record")
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(_cli(sys.argv[1:]))
    sys.exit(0 if _selftest() else 1)
