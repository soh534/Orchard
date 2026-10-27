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

THE VIDEO RING (2026-10-28): see the section below - the machines' screens, posted by app/ring_capture.py, kept under
paths.RING/video/<machine>, a mark (the page's m) keeping its stretch a week; `python ring.py machines`, `python ring.py video --mark`.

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
    return Path(state or paths.STATE) / "ring" / "pages"   # a server's frame ring: its state's ring/pages/<browser>; the machine's video ring and marks are paths.RING (video/, marks.jsonl)


def _browser(b):
    if not _ID.match(b or ""):
        raise ValueError("a browser is named by its id - letters, digits, - and _ (got %r)" % (b,))
    return b


def _dir(browser, state=None):
    return root(state) / _browser(browser)


def write(browser, gz, marked=False, page="", ua="", ip="", now_ms=None, state=None, origin="", local=None):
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
    if marked:
        mark(t, ip, browser=browser, origin=origin, local=local)   # THE MARK IS THE MACHINE'S TOO: the video ring keeps the screen around it a week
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




# the segments to an Orchard server, which keeps them here, under THE MACHINE'S ring (paths.RING/video/<machine>/<start ms>-<length ms>.mp4,
# a week. A mark is the machine's as much as the page's: it is appended to paths.RING/marks.jsonl by whichever server received it (the dev
# server shares the machine's LOCAL), with who pressed it (the address it came from, this machine's own addresses read as "local"), and
# the video ring matches a mark to a machine by that: the laptop's browser and the laptop's recorder post from one address. The review:
# the segments around a moment, their frames once a second as contact sheets (ffmpeg) that I look at.
SEC = 1000                 # a second of the wall clock, in ms (the ring's lengths are the clock's, not market time)
MIN = 60 * SEC             # a minute of it
MARK_BEFORE = 180 * SEC    # the screen kept before a mark (ms)
MARK_AFTER = 20 * SEC      # .. and after it
_SEG = re.compile(r"^(\d+)-(\d+)\.mp4$")
_MACHINE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_own_ips = None


def video_root(local=None):
    return Path(local or paths.RING) / "video"


def marks_path(local=None):
    return Path(local or paths.RING) / "marks.jsonl"


def who(ip):
    """A poster's machine as an address: this machine's own addresses (loopback, its interfaces) read as "local"; any other as itself."""
    global _own_ips
    if _own_ips is None:
        import socket
        own = {"127.0.0.1", "::1", "localhost"}
        try:
            own.update(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            pass
        _own_ips = own
    ip = str(ip or "")
    return "local" if ip in _own_ips else ip


def mark(t, ip, browser="", origin="", local=None):
    p = marks_path(local)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as h:
        h.write(json.dumps({"t": int(t), "who": who(ip), "browser": browser, "origin": origin}) + "\n")


def marks(since_ms=None, local=None):
    """Every mark pressed (newest last), since a moment when given; a line that is not one is skipped."""
    p = marks_path(local)
    out = []
    if not p.exists():
        return out
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        if isinstance(m, dict) and isinstance(m.get("t"), int) and (since_ms is None or m["t"] >= since_ms):
            out.append(m)
    return out


def _machine(name):
    if not _MACHINE.match(name or ""):
        raise ValueError("a machine is named by letters, digits, . _ - (got %r)" % (name,))
    return name


def video_write(machine, name, data, ip="", now_ms=None, local=None):
    """A segment as the recorder posted it: <start ms>-<length ms>.mp4 (its clock) with an MP4 head; the machine's record updated (who
    posts it, the skew between its clock and ours); then the video ring's turn."""
    m = _SEG.match(name or "")
    if not m:
        raise ValueError("a segment is named <start ms>-<length ms>.mp4 (got %r)" % (name,))
    if not isinstance(data, (bytes, bytearray)) or len(data) < 64 or bytes(data[4:8]) != b"ftyp":
        raise ValueError("a segment is an MP4 file (%d bytes, no ftyp head)" % len(data or b""))
    d = video_root(local) / _machine(machine)
    d.mkdir(parents=True, exist_ok=True)
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    fileio.write_bytes(d / name, bytes(data))
    meta = d / "machine.json"
    rec = fileio.read_json(meta) if meta.exists() else {"first": now}
    rec.update({"who": who(ip), "last": now, "skew_ms": now - (int(m.group(1)) + int(m.group(2)))})   # skew: our clock at receipt less the segment's end on its clock (the upload's own delay included)
    fileio.write_json(meta, rec)
    video_sweep(machine, now_ms=now, local=local)
    return name


def video_segments(machine, t0=None, t1=None, local=None):
    """The machine's segments, oldest first: name, start, end (its clock, ms), size - those overlapping [t0, t1] when given."""
    d = video_root(local) / _machine(machine)
    out = []
    if not d.exists():
        return out
    with os.scandir(d) as it:
        for e in it:
            m = _SEG.match(e.name)
            if not m:
                continue
            s, n = int(m.group(1)), int(m.group(2))
            if (t1 is not None and s > t1) or (t0 is not None and s + n < t0):
                continue
            out.append({"name": e.name, "start": s, "end": s + n, "size": e.stat().st_size})
    out.sort(key=lambda r: r["start"])
    return out


def machines(local=None):
    """Every machine that has posted video: who it is, first and last receipt, the clock skew, what its ring holds."""
    r = video_root(local)
    out = {}
    if not r.exists():
        return out
    for d in sorted(r.iterdir()):
        if not d.is_dir() or not _MACHINE.match(d.name):
            continue
        meta = d / "machine.json"
        rec = fileio.read_json(meta) if meta.exists() else {}
        segs = video_segments(d.name, local=local)
        out[d.name] = {"who": rec.get("who", ""), "first": rec.get("first"), "last": rec.get("last"), "skew_ms": rec.get("skew_ms"),
                       "segments": len(segs), "bytes": sum(s["size"] for s in segs), "from": segs[0]["start"] if segs else None, "to": segs[-1]["end"] if segs else None}
    return out


def _mark_windows(machine, now, local=None):
    """The stretches a mark keeps for this machine: [t - MARK_BEFORE, t + MARK_AFTER] of every mark within KEEP_MARKED pressed from the
    machine's own address (its recorder's and its browser's are one)."""
    rec_p = video_root(local) / machine / "machine.json"
    w = (fileio.read_json(rec_p) if rec_p.exists() else {}).get("who")
    return [(m["t"] - MARK_BEFORE, m["t"] + MARK_AFTER) for m in marks(now - KEEP_MARKED, local) if m.get("who") == w]


def video_sweep(machine, now_ms=None, local=None):
    """The video ring's turn: a segment older than KEEP is gone unless a mark's stretch overlaps it (kept KEEP_MARKED). Returns how many went."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    keep = _mark_windows(machine, now, local)
    d = video_root(local) / machine
    gone = 0
    for s in video_segments(machine, local=local):
        if now - s["end"] <= KEEP:
            continue
        if any(a <= s["end"] and s["start"] <= b for a, b in keep):
            continue
        try:
            (d / s["name"]).unlink()
            gone += 1
        except OSError:
            pass
    return gone


def video_around(t, before_ms=60 * SEC, after_ms=10 * SEC, machine=None, who_=None, local=None):
    """The segments covering [t - before, t + after]: of the machine named, else of every machine whose address is who_ (a mark's)."""
    ms = machines(local)
    names = [machine] if machine else [n for n, r in ms.items() if who_ is None or r.get("who") == who_]
    return {n: video_segments(n, t - before_ms, t + after_ms, local=local) for n in names if video_segments(n, t - before_ms, t + after_ms, local=local)}


def review(t, segs, machine, out_dir, before_ms=60 * SEC, after_ms=10 * SEC, local=None, fps=1, tile_w=640, per_sheet=12):
    """The frames once a second over [t - before, t + after] from the machine's segments, each named by the moment it shows, and contact
    sheets of them (3 across, 12 a sheet) under out_dir - the review I look at; a single frame is read at its full width. Returns (frame paths, sheet paths)."""
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not on PATH")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = video_root(local) / machine
    frames = []
    for s in segs:
        tmp = out / ("_" + s["name"][:-4])
        tmp.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src / s["name"]), "-vf", "fps=%d" % fps, "-q:v", "4", str(tmp / "f_%04d.jpg")], check=False, timeout=300)
        for k, f in enumerate(sorted(tmp.glob("f_*.jpg"))):
            at = s["start"] + int(k * 1000 / fps)
            if t - before_ms <= at <= t + after_ms:
                dst = out / ("%s_%d.jpg" % (dt.datetime.fromtimestamp(at / 1000).strftime("%H%M%S"), at))
                f.replace(dst)
                frames.append(dst)
            else:
                f.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
    frames.sort(key=lambda p: int(p.stem.rsplit("_", 1)[1]))
    sheets = []
    for i in range(0, len(frames), per_sheet):
        chunk = frames[i:i + per_sheet]
        seq = out / ("_seq%02d" % (i // per_sheet))
        seq.mkdir(exist_ok=True)
        for k, f in enumerate(chunk):
            shutil.copyfile(f, seq / ("s_%04d.jpg" % k))
        rows = (len(chunk) + 2) // 3
        sheet = out / ("sheet_%02d_%s_to_%s.jpg" % (i // per_sheet, chunk[0].stem.split("_")[0], chunk[-1].stem.split("_")[0]))
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(seq / "s_%04d.jpg"), "-vf", "scale=%d:-2,tile=3x%d:padding=4:margin=4" % (tile_w, rows), "-frames:v", "1", "-q:v", "4", str(sheet)], check=False, timeout=300)
        shutil.rmtree(seq, ignore_errors=True)
        if sheet.exists():
            sheets.append(sheet)
    return frames, sheets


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
    if a[:1] == ["machines"]:
        for n, r in machines().items():
            print("%s  who %s  segments %d (%.1f MB)  %s .. %s  skew %s ms" % (n, r["who"], r["segments"], r["bytes"] / 1e6, _when(r["from"] or 0), _when(r["to"] or 0), r["skew_ms"]))
        mk = marks(int(time.time() * 1000) - KEEP_MARKED)
        print("marks (%d, a week): %s" % (len(mk), "  ".join("%s %s" % (_when(m["t"]), m["who"]) for m in mk[-12:])))
        return 0
    if a[:1] == ["video"]:
        # python ring.py video [--mark [n] | --at HH:MM[:SS]] [--machine NAME] [--before S] [--after S] [--out DIR]: the review of the screen around a moment
        import tempfile
        now = int(time.time() * 1000)
        if "--at" in a:
            t, w = _at(a[a.index("--at") + 1]), None
        else:
            k = a.index("--mark") if "--mark" in a else -1
            n = int(a[k + 1]) if k >= 0 and k + 1 < len(a) and a[k + 1].isdigit() else 1
            mk = marks(now - KEEP_MARKED)
            if len(mk) < n:
                print("no such mark: %d pressed in the week" % len(mk)); return 1
            m = mk[-n]
            t, w = m["t"], m["who"]
            print("mark %s by %s (%s, %s)" % (_when(t), w, m.get("browser"), m.get("origin")))
        before = int(float(a[a.index("--before") + 1]) * 1000) if "--before" in a else 60 * SEC
        after = int(float(a[a.index("--after") + 1]) * 1000) if "--after" in a else 10 * SEC
        mach = a[a.index("--machine") + 1] if "--machine" in a else None
        found = video_around(t, before, after, machine=mach, who_=w)
        if not found:
            print("no video around %s%s (machines: %s)" % (_when(t), " from " + mach if mach else (" by " + w if w else ""), ", ".join("%s=%s" % (n, r["who"]) for n, r in machines().items()) or "none")); return 1
        out = Path(a[a.index("--out") + 1]) if "--out" in a else Path(tempfile.gettempdir()) / "orchard_ring_review" / dt.datetime.fromtimestamp(t / 1000).strftime("%m%d_%H%M%S")
        for n, segs in found.items():
            frames, sheets = review(t, segs, n, out / n, before, after)
            print("%s: %d segments %s .. %s -> %d frames, %d sheets under %s" % (n, len(segs), _when(segs[0]["start"]), _when(segs[-1]["end"]), len(frames), len(sheets), out / n))
            for sh in sheets:
                print("  ", sh)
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
        n1 = write("b1", gz({"t": old, "panes": {}}), page="pA", now_ms=old, state=td, ua="UA1", ip="192.168.200.6", local=td)
        n2 = write("b1", gz({"t": old, "panes": {}}), marked=True, page="pA", now_ms=old + 1, state=td, local=td)
        write("b1", gz({"t": week_old}), marked=True, page="pA", now_ms=week_old, state=td, local=td)
        n4 = write("b1", gz({"t": now, "panes": {"map": "<svg><rect/><rect/></svg>"}, "controls": {"a": 1}, "asks": [], "errors": [], "text": {}}), page="pB", now_ms=now, state=td, local=td)
        fr = frames("b1", state=td)
        check([f["name"] for f in fr] == [n2, n4], "the ring's turn at the newest write: the five-hour-old unmarked frame gone, the marked one kept, the week-old marked one gone (%s; %s went)" % ([f["name"] for f in fr], n1))
        check(read("b1", n4, state=td)["controls"] == {"a": 1}, "a frame reads back as posted")
        b = browsers(state=td)["b1"]
        check(b["frames"] == 2 and b["marks"] == 1 and b["ua"] == "UA1" and b["ip"] == "192.168.200.6" and b["last"] == now and b["first"] == old, "the browser's record: ua, ip, first, last, counts (%r)" % b)
        check(frames("b1", marks=True, state=td) == [fr[0]] and frames("b1", t0=now, state=td) == [fr[1]] and frames("b1", t1=old + 1, state=td) == [fr[0]], "frames by marks and by time")
        lines = summary(read("b1", n4, state=td), read("b1", n2, state=td))
        check(any("rect 2" in ln for ln in lines) and any("controls changed since the frame before (1): a=1" in ln for ln in lines), "the summary counts a pane's shapes and names the controls that changed (%s)" % lines)
        for bad, why in ((lambda: write("..", gz({}), state=td), "an id that is not one"), (lambda: write("b2", b"{}", state=td, local=td), "a body that is not gzip"),
                         (lambda: read("b1", "x.json", state=td), "a name that is not a frame's"), (lambda: read("b1", "1-x.json.gz", state=td), "a frame that is not there")):
            try:
                bad()
                check(False, "refused: " + why)
            except ValueError as ex:
                check(True, "refused: %s (%s)" % (why, ex))
        check(frames("nobody", state=td) == [] and browsers(state=td).get("nobody") is None, "a browser that never posted has no frames and no record")
        # THE VIDEO RING: segments by the recorder's clock, the machine's record, the turn with and without a mark, the mark's reach by address
        mp4 = lambda n: (b"\x00\x00\x00\x18ftypisom" + b"\x00" * max(0, n - 12))
        hour = 3600 * 1000
        for k in range(6):   # six segments ending 4 h 30 m .. 4 h 5 m ago (10 s each, five minutes apart), all past KEEP at the newest write
            video_write("laptop", "%d-10000.mp4" % (now - 4 * hour - 30 * MIN + k * 5 * MIN), mp4(100), ip="192.168.200.3", now_ms=now - 4 * hour, local=td)
        write("lap", gz({"t": now - 4 * hour - 20 * MIN}), marked=True, page="pL", now_ms=now - 4 * hour - 20 * MIN, state=td, ip="192.168.200.3", origin="x:8790", local=td)   # a mark pressed on the laptop's page 4 h 20 m ago
        write("desk", gz({"t": now - 4 * hour - 10 * MIN}), marked=True, page="pD", now_ms=now - 4 * hour - 10 * MIN, state=td, ip="127.0.0.1", origin="x:8770", local=td)   # .. and one on the desktop's, 4 h 10 m ago: not the laptop's
        mk = [m for m in marks(local=td) if m["browser"] in ("lap", "desk")]   # the two presses above (the frame section's b1 marks are on the list too, with no address)
        check([m["who"] for m in mk] == ["192.168.200.3", "local"] and mk[0]["browser"] == "lap", "a marked frame appends the mark to the machine's list with who pressed it (%s)" % [(m["who"], m["browser"]) for m in mk])
        fresh = video_write("laptop", "%d-10000.mp4" % (now - 20000), mp4(100), ip="192.168.200.3", now_ms=now - 9000, local=td)
        video_write("laptop", "%d-10000.mp4" % (now - 10000), mp4(100), ip="192.168.200.3", now_ms=now, local=td)   # the newest write sweeps
        segs = video_segments("laptop", local=td)
        kept = [(s["start"] - now) // 1000 for s in segs]
        check(len(segs) == 3 and segs[0]["start"] == now - 4 * hour - 20 * MIN and segs[1]["name"] == fresh,
              "the video ring's turn: of six old segments only the one under the laptop's mark (4 h 20 m ago, -3 m .. +20 s) stays; the desktop's mark keeps nothing here; the fresh ones stay (starts %s s)" % kept)
        rec = machines(local=td)["laptop"]
        check(rec["who"] == "192.168.200.3" and rec["segments"] == 3 and rec["skew_ms"] == 0 and rec["last"] == now, "the machine's record: who, counts, the clock skew (%r)" % rec)
        found = video_around(now - 4 * hour - 20 * MIN, 60 * SEC, 10 * SEC, who_="192.168.200.3", local=td)
        check(list(found) == ["laptop"] and len(found["laptop"]) == 1, "the segments around a mark are found by who pressed it (%s)" % {k: [s["name"] for s in v] for k, v in found.items()})
        check(video_around(now - 4 * hour - 10 * MIN, who_="local", local=td) == {}, "the desktop's mark finds no laptop video")
        for bad, why in ((lambda: video_write("laptop", "x.mp4", mp4(100), local=td), "a segment name that is not one"), (lambda: video_write("laptop", "1-2.mp4", b"\x00" * 100, local=td), "a body without an MP4 head"),
                         (lambda: video_write("bad name!", "1-2.mp4", mp4(100), local=td), "a machine name that is not one")):
            try:
                bad()
                check(False, "refused: " + why)
            except ValueError as ex:
                check(True, "refused: %s (%s)" % (why, ex))
        check(who("127.0.0.1") == "local" and who("::1") == "local" and who("10.200.0.1") == "10.200.0.1", "who: loopback is local, another address itself")
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(_cli(sys.argv[1:]))
    sys.exit(0 if _selftest() else 1)
