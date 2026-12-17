"""THE RING (2026-10-27: the video-ring workflow for every machine a person uses - a person works from the laptop's browser as much as the
desktop's, so a desktop recording would miss the person; THE PAGE RECORDS ITSELF. 2026-10-28: NO MARK - the rings are read by time,
"ring 02:10", as the video is). A FRAME is what the page shows at one moment: each visible pane's own SVG, every control's value, the
title / range / status / error lines, the window, the cursor, the asks in flight (the task layer's own list) and the errors met since the
page loaded, with the page's clock; the page's first frame carries its open (core.js pageOpen: when it began, its request, its reply's
end, the page before's unload, its first script, on the machine's clock). The page posts a frame, gzipped, to the server it was loaded
from (POST /ring) whenever what it shows has changed and settled, never the same picture twice. The server keeps each browser's frames under ITS OWN state (paths.STATE /
ring / pages / <browser>: the live server's under the live .local, the dev server's under the dev checkout's verify state), named by the
server's clock and the page life, rolling over the hours the machine's settings give the ring (ORCHARD_RECORDING_HOURS; none given, nothing is kept). A browser is its own id, made once by the page and kept in its storage, so the
laptop's and the desktop's rings never mix; the browser's record (browser.json) says whose it is (the user agent, the address it posts
from, first and last frame). "ring 15:26" is then read here, on the desktop, whichever machine's browser it was: `python ring.py show
<browser> --at 15:26`, or app/ring.html in a browser, which lays the frame's panes out under the page's own stylesheet, exactly as drawn.

  write(browser, gz, page, ua, ip) -> name            a frame as received (gzipped JSON); the browser's record updated
  frames(browser, t0=None, t1=None)                   [{name, t, page, size}] oldest first (t = the server's clock, ms)
  read(browser, name) -> dict                         the frame
  browsers()                                           {browser: {ua, ip, first, last, frames, bytes}}
  turn(state=None)                                     THE RING'S TURN: every browser's frames older than the ring's hours gone, and a
                                                       browser whose ring then holds none gone with its record - run on the clock of the
                                                       server whose state it is (serve.py), whether anyone posts or not
  length(hours=None) -> ms                             how long the rings keep: the machine's setting ORCHARD_RECORDING_HOURS, or the hours a rig names
  keep(browser, t0, t1, dest)                          a span's frames - and the one the page stood on as it began - copied out, with their summaries
  summary(frame, prev=None) -> lines                  a frame for a person: when, what is shown, the controls that differ from the frame
                                                       before, the asks in flight, the errors, the panes

THE VIDEO RING (2026-10-28): see the section below - the machines' Orchard windows, posted by app/ring_capture.py, kept under
paths.RING/video/<machine>, over the same hours, turned by video_turn on the clock of the server that answers the page;
`python ring.py machines`, `python ring.py video --at HH:MM`.

Run: python ring.py                                        the rig
     python ring.py list                                   every browser's record
     python ring.py show <browser> [--at HH:MM[:SS]] [--frame <name>] [--svg <pane> <out.svg>]
                                                           a frame's summary: the one nearest a wall-clock time (and its neighbours), or
                                                           one by name; --svg writes a pane's SVG out"""
import datetime as dt
import gzip
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import fileio
import paths
import settings
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

SEC = 1000                 # a second of the wall clock, in ms (the rings' lengths are the clock's, not market time)
MIN = 60 * SEC             # a minute of it
HOUR = 60 * MIN            # an hour of it
_NAME = re.compile(r"^(\d+)-([A-Za-z0-9]+)\.json\.gz$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_PANE_TAGS = ("rect", "path", "text", "circle", "line")
_TURNING = threading.Lock()  # a write and a turn of this process never meet: a ring's folder is let go only while no write is putting a thing in it


def length(hours=None):
    """HOW LONG THE RINGS KEEP, ONE LENGTH FOR FRAMES AND VIDEO ALIKE (ms): the hours of use the machine's settings give them (ORCHARD_RECORDING_HOURS,
    0 when not given: nothing is kept), or the hours a rig names for a ring of its own making. A thing is written only while it would be kept."""
    return (settings.get("ORCHARD_RECORDING_HOURS") if hours is None else hours) * HOUR


def root(state=None):
    return Path(state or paths.STATE) / "ring" / "pages"   # a server's frame ring: its state's ring/pages/<browser>; the machines' video ring is paths.RING/video


def _browser(b):
    if not _ID.match(b or ""):
        raise ValueError("a browser is named by its id - letters, digits, - and _ (got %r)" % (b,))
    return b


def _dir(browser, state=None):
    return root(state) / _browser(browser)


def write(browser, gz, page="", ua="", ip="", now_ms=None, state=None, hours=None):
    """A frame as the page posted it: gzipped JSON, kept under the browser's own folder, named by the server's clock and the page life
    (<ms>-<page>.json.gz); the browser's record updated. A ring that keeps nothing (length 0) writes nothing, the browser's record neither:
    -> None. What goes is the turn's (turn), on the server's clock, never a write's: a ring nobody posts to any more turns all the same."""
    if not isinstance(gz, (bytes, bytearray)) or bytes(gz[:2]) != b"\x1f\x8b":
        raise ValueError("a frame is gzipped JSON (%d bytes with no gzip head)" % len(gz or b""))
    keep = length(hours)
    if not keep > 0:
        return None
    pg = re.sub(r"[^A-Za-z0-9]", "", page or "")[:16] or "p"
    d = _dir(browser, state)
    t = int(time.time() * 1000) if now_ms is None else int(now_ms)
    name = "%d-%s.json.gz" % (t, pg)
    with _TURNING:
        d.mkdir(parents=True, exist_ok=True)
        fileio.write_bytes(d / name, bytes(gz))
        meta = d / "browser.json"
        m = fileio.read_json(meta) if meta.exists() else {"first": t}
        if ua:
            m["ua"] = str(ua)[:200]
        if ip:
            m["ip"] = str(ip)[:60]
        m["last"] = t
        fileio.write_json(meta, m)
    return name


def frames(browser, t0=None, t1=None, state=None):
    """The browser's frames, oldest first: name, t (the server's clock when it arrived, ms), page, size (bytes)."""
    d = _dir(browser, state)
    out = []
    if not d.exists():
        return out
    with os.scandir(d) as it:
        for e in it:
            m = _NAME.match(e.name)
            if not m:
                continue
            t = int(m.group(1))
            if (t0 is not None and t < t0) or (t1 is not None and t > t1):
                continue
            out.append({"name": e.name, "t": t, "page": m.group(2), "size": e.stat().st_size})
    out.sort(key=lambda r: (r["t"], r["name"]))
    return out


def read(browser, name, state=None):
    if not _NAME.match(name or ""):
        raise ValueError("a frame is named <ms>-<page>.json.gz (got %r)" % (name,))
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
        out[d.name] = {"ua": m.get("ua", ""), "ip": m.get("ip", ""), "first": m.get("first"), "last": m.get("last"), "frames": len(fr), "bytes": sum(f["size"] for f in fr)}
    return out


def _let_go(d, record):
    """A ring's folder that holds nothing more goes with its record: the record first, then the folder, which the system refuses to remove if
    a thing came into it meanwhile (another process's write)."""
    for p in (d / record, d):
        try:
            if p == d:
                p.rmdir()
            elif p.exists():
                p.unlink()
        except OSError:
            return


def turn(now_ms=None, state=None, hours=None):
    """THE RING'S TURN, ONE RULE AT EVERY LENGTH: every browser's frame older than the ring's length is gone, and a browser whose ring then holds
    no frame is gone with its record - so a ring of length 0 holds nothing after its turn, and a browser that posts nothing more is turned all
    the same. Run on the clock of the server whose state it is (serve.py), never by a write. -> how many frames went."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    keep = length(hours)
    r = root(state)
    gone = 0
    if not r.exists():
        return gone
    with _TURNING:
        for d in sorted(r.iterdir()):
            if not d.is_dir() or not _ID.match(d.name):
                continue
            left = 0
            for f in frames(d.name, state=state):
                if now - f["t"] > keep:
                    try:
                        (d / f["name"]).unlink()
                        gone += 1
                        continue
                    except OSError:
                        pass
                left += 1
            if not left:
                _let_go(d, "browser.json")
    return gone


def _when(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S")


def summary(f, prev=None):
    """A frame's lines for a person."""
    L = []
    text = f.get("text") or {}
    L.append("%s  %s  %sx%s %s" % (_when(f.get("t", 0)), f.get("href", ""), f.get("w"), f.get("h"), f.get("theme", "")))
    o = f.get("open")
    if o:
        b = int(o.get("began") or 0)
        rel = lambda x: "+%d ms" % (int(x) - b)
        L.append("  its open (%s): began %s.%03d, the request %s, the reply ended %s, the page before %s, its first script %s" % (
            o.get("how"), _when(b), b % 1000, rel(o.get("request") or b), rel(o.get("replied") or b),
            ("unloaded %s to %s" % (rel(o["unload"][0]), rel(o["unload"][1]))) if o.get("unload") else "none of this origin", rel(o.get("script") or b)))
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
    for s_ in f.get("scroll") or []:
        L.append("  scrolls: %s at %s of %s (%s shown), its box %s-%s" % (s_.get("el"), s_.get("top"), s_.get("height"), s_.get("client"), *(s_.get("box") or ["?", "?"])))
    if f.get("blocks"):
        L.append("  a stack's blocks as laid (%d): %s" % (len(f["blocks"]), ", ".join("%s %s-%s" % (b.get("tk"), *(b.get("box") or ["?", "?"])) for b in f["blocks"])[:900]))
    m = f.get("mem")
    if m:                                                        # THE PAGE'S MEMORY as the frame recorded it: its heap (the browser's word, or none said) and what grows with it
        mb = lambda x: "%.1f MB" % (x / 1e6) if x is not None else "not said"
        L.append("  memory: heap %s of %s (its limit %s) · %s elements · %s svgs · charts stacked %s · list rows %s" % (
            mb(m.get("heap")), mb(m.get("total")), mb(m.get("limit")), m.get("nodes"), m.get("svgs"), m.get("charts"), m.get("rows")))
    for pid, svg in (f.get("panes") or {}).items():
        counts = " ".join("%s %d" % (tag, svg.count("<" + tag)) for tag in _PANE_TAGS if svg.count("<" + tag))
        L.append("  pane %-11s %7d chars  %s" % (pid, len(svg), counts))
    return L


def keep(browser, t0, t1, dest, state=None):
    """A SPAN OF THE RING KEPT ELSEWHERE (a red step keeps what it saw, app/suite.py): the browser's frames that arrived from t0 through t1
    (the server's clock, ms) and the newest before t0 - the page as it stood when the span began - copied to `dest` as they are, with
    frames.txt, each one's summary against the one before. -> the names kept, oldest first."""
    every = frames(browser, None, t1, state=state)
    before = [f for f in every if f["t"] < t0]
    span = before[-1:] + [f for f in every if f["t"] >= t0]
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    lines, prev = [], None
    for f in span:
        fileio.write_bytes(dest / f["name"], fileio.read_bytes(_dir(browser, state) / f["name"]))
        fr = read(browser, f["name"], state=state)
        lines += ["%s%s" % (f["name"], "  (the page as the span began)" if prev is None and before and f is before[-1] else "")] + summary(fr, prev) + [""]
        prev = fr
    (dest / "frames.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [f["name"] for f in span]


# segments) and posts the segments to an Orchard server, which keeps them here, under THE MACHINE'S ring
# (paths.RING/video/<machine>/<start ms>-<length ms>.mp4, the clock the recorder's): over the ring's hours (length), read by time. The machine's
# record beside them says who posts (the address it posts from, this machine's own addresses read as "local") and the skew between its
# clock and ours. The review: the segments around a moment, their frames once a second as contact sheets (ffmpeg) that I look at.
_SEG = re.compile(r"^(\d+)-(\d+)\.mp4$")
_MACHINE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_own_ips = None


def video_root(local=None):
    return Path(local or paths.RING) / "video"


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


def _machine(name):
    if not _MACHINE.match(name or ""):
        raise ValueError("a machine is named by letters, digits, . _ - (got %r)" % (name,))
    return name


def video_write(machine, name, data, ip="", now_ms=None, local=None, hours=None):
    """A segment as the recorder posted it: <start ms>-<length ms>.mp4 (its clock) with an MP4 head; the machine's record updated (who
    posts it, the skew between its clock and ours). A ring that keeps nothing writes nothing: -> None. What goes is the video ring's turn's
    (video_turn), never a write's."""
    m = _SEG.match(name or "")
    if not m:
        raise ValueError("a segment is named <start ms>-<length ms>.mp4 (got %r)" % (name,))
    if not isinstance(data, (bytes, bytearray)) or len(data) < 64 or bytes(data[4:8]) != b"ftyp":
        raise ValueError("a segment is an MP4 file (%d bytes, no ftyp head)" % len(data or b""))
    _machine(machine)
    keep = length(hours)
    if not keep > 0:
        return None
    d = video_root(local) / machine
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    with _TURNING:
        d.mkdir(parents=True, exist_ok=True)
        fileio.write_bytes(d / name, bytes(data))
        meta = d / "machine.json"
        rec = fileio.read_json(meta) if meta.exists() else {"first": now}
        rec.update({"who": who(ip), "last": now, "skew_ms": now - (int(m.group(1)) + int(m.group(2)))})   # skew: our clock at receipt less the segment's end on its clock (the upload's own delay included)
        fileio.write_json(meta, rec)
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


def video_turn(now_ms=None, local=None, hours=None):
    """THE VIDEO RING'S TURN, THE SAME RULE: every machine's segment that ended longer ago than the ring's length is gone, and a machine whose ring
    then holds none is gone with its record. The machine's video ring is turned on the clock of the server that answers the page (the one its
    recorder posts to, serve.py), whether a recorder posts or not. -> how many segments went."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    keep = length(hours)
    r = video_root(local)
    gone = 0
    if not r.exists():
        return gone
    with _TURNING:
        for d in sorted(r.iterdir()):
            if not d.is_dir() or not _MACHINE.match(d.name):
                continue
            left = 0
            for s in video_segments(d.name, local=local):
                if now - s["end"] > keep:
                    try:
                        (d / s["name"]).unlink()
                        gone += 1
                        continue
                    except OSError:
                        pass
                left += 1
            if not left:
                _let_go(d, "machine.json")
    return gone


def video_around(t, before_ms=60 * SEC, after_ms=10 * SEC, machine=None, local=None):
    """The segments covering [t - before, t + after]: of the machine named, else of every machine that has any there."""
    names = [machine] if machine else list(machines(local))
    found = {n: video_segments(n, t - before_ms, t + after_ms, local=local) for n in names}
    return {n: s for n, s in found.items() if s}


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
    frames_ = []
    for s in segs:
        tmp = out / ("_" + s["name"][:-4])
        tmp.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src / s["name"]), "-vf", "fps=%d" % fps, "-q:v", "4", str(tmp / "f_%04d.jpg")], check=False, timeout=300)
        for k, f in enumerate(sorted(tmp.glob("f_*.jpg"))):
            at = s["start"] + int(k * 1000 / fps)
            if t - before_ms <= at <= t + after_ms:
                dst = out / ("%s_%d.jpg" % (dt.datetime.fromtimestamp(at / 1000).strftime("%H%M%S"), at))
                f.replace(dst)
                frames_.append(dst)
            else:
                f.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
    frames_.sort(key=lambda p: int(p.stem.rsplit("_", 1)[1]))
    sheets = []
    for i in range(0, len(frames_), per_sheet):
        chunk = frames_[i:i + per_sheet]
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
    return frames_, sheets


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
            print("%s  %s  frames %d (%.1f MB)  first %s  last %s  %s" % (b, m["ip"], m["frames"], m["bytes"] / 1e6, _when(m["first"] or 0), _when(m["last"] or 0), m["ua"][:80]))
        if not browsers():
            print("no browser has posted to %s" % root())
        return 0
    if a[:1] == ["machines"]:
        for n, r in machines().items():
            print("%s  who %s  segments %d (%.1f MB)  %s .. %s  skew %s ms" % (n, r["who"], r["segments"], r["bytes"] / 1e6, _when(r["from"] or 0), _when(r["to"] or 0), r["skew_ms"]))
        if not machines():
            print("no machine has posted video to %s" % video_root())
        return 0
    if a[:1] == ["video"] and "--at" in a:
        # python ring.py video --at HH:MM[:SS] [--machine NAME] [--before S] [--after S] [--out DIR]: the review of the window around a moment
        t = _at(a[a.index("--at") + 1])
        before = int(float(a[a.index("--before") + 1]) * 1000) if "--before" in a else 60 * SEC
        after = int(float(a[a.index("--after") + 1]) * 1000) if "--after" in a else 10 * SEC
        mach = a[a.index("--machine") + 1] if "--machine" in a else None
        found = video_around(t, before, after, machine=mach)
        if not found:
            print("no video around %s%s (machines: %s)" % (_when(t), " from " + mach if mach else "", ", ".join("%s=%s" % (n, r["who"]) for n, r in machines().items()) or "none")); return 1
        out = Path(a[a.index("--out") + 1]) if "--out" in a else paths.RING_REVIEW / dt.datetime.fromtimestamp(t / 1000).strftime("%m%d_%H%M%S")
        for n, segs in found.items():
            fr, sheets = review(t, segs, n, out / n, before, after)
            print("%s: %d segments %s .. %s -> %d frames, %d sheets under %s" % (n, len(segs), _when(segs[0]["start"]), _when(segs[-1]["end"]), len(fr), len(sheets), out / n))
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
    import scratch
    fails = []

    def check(ok, what):
        print(("PASS " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)

    gz = lambda o: gzip.compress(json.dumps(o).encode("utf-8"))
    hours_was = os.environ.get("ORCHARD_RECORDING_HOURS")
    os.environ["ORCHARD_RECORDING_HOURS"] = "4"                     # the machine's setting as this rig hands it to itself: a ring of four hours
    with scratch.block() as td:
        now = int(time.time() * 1000)
        old = now - 5 * 60 * MIN
        n1 = write("b1", gz({"t": old, "panes": {}}), page="pA", now_ms=old, state=td, ua="UA1", ip="192.0.2.9")
        n2 = write("b1", gz({"t": old, "panes": {}}), page="pA", now_ms=now - 3 * 60 * MIN, state=td)
        n4 = write("b1", gz({"t": now, "panes": {"map": "<svg><rect/><rect/></svg>"}, "controls": {"a": 1}, "asks": [], "errors": [], "text": {}}), page="pB", now_ms=now, state=td)
        check(len(frames("b1", state=td)) == 3, "a write keeps what it is given and turns nothing: the turn is the server's clock's (%d frames)" % len(frames("b1", state=td)))
        turn(now_ms=now, state=td)
        fr = frames("b1", state=td)
        check([f["name"] for f in fr] == [n2, n4], "the ring's turn: the five-hour-old frame gone, the three-hour-old one kept (%s; %s went)" % ([f["name"] for f in fr], n1))
        check(read("b1", n4, state=td)["controls"] == {"a": 1}, "a frame reads back as posted")
        b = browsers(state=td)["b1"]
        check(b["frames"] == 2 and b["ua"] == "UA1" and b["ip"] == "192.0.2.9" and b["last"] == now and b["first"] == old, "the browser's record: ua, ip, first, last, count (%r)" % b)
        check(frames("b1", t0=now, state=td) == [fr[1]] and frames("b1", t1=now - 1, state=td) == [fr[0]], "frames by time")
        lines = summary(read("b1", n4, state=td), read("b1", n2, state=td))
        T = 1794489086600
        opened = summary({"t": T + 23000, "open": {"how": "reload", "began": T, "request": T + 5, "replied": T + 141, "unload": [T + 19897, T + 19921], "script": T + 20030}})
        fresh_open = summary({"t": T + 3000, "open": {"how": "navigate", "began": T, "request": T + 4, "replied": T + 60, "unload": None, "script": T + 210}})
        check(any("its open (reload): began" in ln and ".600, the request +5 ms, the reply ended +141 ms, the page before unloaded +19897 ms to +19921 ms, its first script +20030 ms" in ln for ln in opened)
              and any("the page before none of this origin, its first script +210 ms" in ln for ln in fresh_open) and not any("its open" in ln for ln in lines),
              "A PAGE'S OPEN IS IN ITS FIRST FRAME: the summary says when it began and, from there, its request, its reply's end, the page before's "
              "unload, its start and end, and its first script; a page with none of this origin before it says so (%s)" % [ln for ln in opened + fresh_open if "its open" in ln])
        check(any("rect 2" in ln for ln in lines) and any("controls changed since the frame before (1): a=1" in ln for ln in lines), "the summary counts a pane's shapes and names the controls that changed (%s)" % lines)
        said = summary({"t": now, "mem": {"heap": 412_300_000, "total": 501_000_000, "limit": 4_294_705_152, "nodes": 61_234, "svgs": 222, "charts": 74, "rows": 4509}})
        unsaid = summary({"t": now, "mem": {"heap": None, "total": None, "limit": None, "nodes": 900, "svgs": 3, "charts": 0, "rows": 0}})
        check(any(ln.strip() == "memory: heap 412.3 MB of 501.0 MB (its limit 4294.7 MB) · 61234 elements · 222 svgs · charts stacked 74 · list rows 4509" for ln in said)
              and any("heap not said of not said" in ln for ln in unsaid) and not any("memory" in ln for ln in lines),
              "A FRAME CARRIES THE PAGE'S MEMORY: the summary says its heap, its total and limit, and the counts that grow with it - the charts stacked, the list's rows; a browser that says no heap is said so; a frame with none, none (%s)" % [ln for ln in said + unsaid if "memory" in ln])
        for bad, why in ((lambda: write("..", gz({}), state=td), "an id that is not one"), (lambda: write("b2", b"{}", state=td), "a body that is not gzip"),
                         (lambda: read("b1", "x.json", state=td), "a name that is not a frame's"), (lambda: read("b1", "1-x.json.gz", state=td), "a frame that is not there")):
            try:
                bad()
                check(False, "refused: " + why)
            except ValueError as ex:
                check(True, "refused: %s (%s)" % (why, ex))
        check(frames("nobody", state=td) == [] and browsers(state=td).get("nobody") is None, "a browser that never posted has no frames and no record")
        # THE VIDEO RING: segments by the recorder's clock, the machine's record, the turn, the reach by time
        mp4 = lambda n: (b"\x00\x00\x00\x18ftypisom" + b"\x00" * max(0, n - 12))
        hour = 60 * MIN
        for k in range(6):   # six segments ending 4 h 30 m .. 4 h 5 m ago (10 s each, five minutes apart), all past the four hours at the newest write
            video_write("laptop", "%d-10000.mp4" % (now - 4 * hour - 30 * MIN + k * 5 * MIN), mp4(100), ip="192.0.2.5", now_ms=now - 4 * hour, local=td)
        fresh = video_write("laptop", "%d-10000.mp4" % (now - 20000), mp4(100), ip="192.0.2.5", now_ms=now - 9000, local=td)
        video_write("laptop", "%d-10000.mp4" % (now - 10000), mp4(100), ip="192.0.2.5", now_ms=now, local=td)
        video_write("desk", "%d-10000.mp4" % (now - 15000), mp4(100), ip="127.0.0.1", now_ms=now, local=td)
        video_turn(now_ms=now, local=td)
        segs = video_segments("laptop", local=td)
        check(len(segs) == 2 and segs[0]["name"] == fresh, "the video ring's turn: the six old segments gone, the fresh two kept (%s)" % [s["name"] for s in segs])
        rec = machines(local=td)["laptop"]
        check(rec["who"] == "192.0.2.5" and rec["segments"] == 2 and rec["skew_ms"] == 0 and rec["last"] == now and machines(local=td)["desk"]["who"] == "local", "the machines' records: who, counts, the clock skew (%r)" % rec)
        found = video_around(now - 15000, 2 * SEC, 2 * SEC, local=td)   # [-17 s, -13 s]: the laptop's fresh segment (-20..-10 s) and the desk's (-15..-5 s), not the laptop's newest (-10..0 s)
        check(sorted(found) == ["desk", "laptop"] and [s["name"] for s in found["laptop"]] == [fresh] and len(found["desk"]) == 1, "the segments around a moment, every machine that has any (%s)" % {k: [s["name"] for s in v] for k, v in found.items()})
        check(video_around(now - 15000, 2 * SEC, 2 * SEC, machine="desk", local=td).keys() == {"desk"} and video_around(now - 3 * hour, local=td) == {}, "by one machine; none where nothing was recorded")
        for bad, why in ((lambda: video_write("laptop", "x.mp4", mp4(100), local=td), "a segment name that is not one"), (lambda: video_write("laptop", "1-2.mp4", b"\x00" * 100, local=td), "a body without an MP4 head"),
                         (lambda: video_write("bad name!", "1-2.mp4", mp4(100), local=td), "a machine name that is not one")):
            try:
                bad()
                check(False, "refused: " + why)
            except ValueError as ex:
                check(True, "refused: %s (%s)" % (why, ex))
        check(who("127.0.0.1") == "local" and who("::1") == "local" and who("10.200.0.1") == "10.200.0.1", "who: loopback is local, another address itself")
        # THE RING'S LENGTH IS THE MACHINE'S SETTING, ONE FOR FRAMES AND VIDEO: none given, nothing is kept and nothing is written; a length given is the turn of both
        os.environ.pop("ORCHARD_RECORDING_HOURS")
        z_ = Path(td) / "zero"
        none_f = write("b0", gz({"t": now}), page="p", now_ms=now, state=z_, ua="UA0", ip="192.0.2.9")
        none_v = video_write("m0", "%d-10000.mp4" % (now - 10000), mp4(100), now_ms=now, local=z_)
        check(length() == 0 and none_f is None and none_v is None and not z_.exists() and browsers(state=z_) == {} and machines(local=z_) == {},
              "ORCHARD_RECORDING_HOURS not given: the rings keep nothing - no frame, no segment, no browser's or machine's record written (%s, %s)" % (none_f, none_v))
        os.environ["ORCHARD_RECORDING_HOURS"] = "1.5"
        one_ = Path(td) / "one"
        for age_ in (2 * hour, hour):
            write("b1", gz({"t": now - age_}), page="p", now_ms=now - age_, state=one_)
            video_write("m1", "%d-10000.mp4" % (now - age_ - 10000), mp4(100), now_ms=now - age_, local=one_)
        write("b1", gz({"t": now}), page="p", now_ms=now, state=one_)
        video_write("m1", "%d-10000.mp4" % (now - 10000), mp4(100), now_ms=now, local=one_)
        turn(now_ms=now, state=one_)
        video_turn(now_ms=now, local=one_)
        check(length() == 1.5 * hour and len(frames("b1", state=one_)) == 2 and len(video_segments("m1", local=one_)) == 2 and length(4) == 4 * hour,
              "ORCHARD_RECORDING_HOURS=1.5: frames and segments alike are kept an hour and a half - the two-hour-old ones gone, the hour-old and the new kept; a rig names its own hours (%d frames, %d segments)"
              % (len(frames("b1", state=one_)), len(video_segments("m1", local=one_))))
        # THE TURN AT EVERY LENGTH, FOR A RING NOBODY POSTS TO ANY MORE: kept four hours, then the machine set to 0 - nothing posted after
        still = Path(td) / "still"
        os.environ["ORCHARD_RECORDING_HOURS"] = "4"
        for b_, age_ in (("gone", 5 * hour), ("kept", hour)):
            write(b_, gz({"t": now - age_}), page="p", now_ms=now - age_, state=still, ua="UA", ip="192.0.2.9")
            video_write(b_, "%d-10000.mp4" % (now - age_ - 10000), mp4(100), ip="192.0.2.5", now_ms=now - age_, local=still)
        turn(now_ms=now, state=still)
        video_turn(now_ms=now, local=still)
        check(sorted(browsers(state=still)) == ["kept"] and sorted(machines(local=still)) == ["kept"] and not (root(still) / "gone").exists() and not (video_root(still) / "gone").exists()
              and len(frames("kept", state=still)) == 1 and len(video_segments("kept", local=still)) == 1,
              "THE TURN RUNS FOR A RING NOBODY POSTS TO: with no write after them, the browser and the machine whose frames and segments are all past the four hours are gone with "
              "their records, the hour-old ones kept (%s, %s)" % (sorted(browsers(state=still)), sorted(machines(local=still))))
        os.environ.pop("ORCHARD_RECORDING_HOURS")
        turn(state=still)
        video_turn(local=still)
        check(length() == 0 and browsers(state=still) == {} and machines(local=still) == {} and list(root(still).iterdir()) == [] and list(video_root(still).iterdir()) == [],
              "THE TURN RUNS AT EVERY LENGTH: the machine set to 0, its next turn leaves nothing - no frame, no segment, no browser's or machine's record (%s)"
              % [p_.name for p_ in Path(still).rglob("*") if p_.is_file()])
        never = Path(td) / "never"
        check(turn(state=never) == 0 and video_turn(local=never) == 0 and not never.exists(), "a turn of a ring never written makes nothing")
    os.environ.pop("ORCHARD_RECORDING_HOURS", None)
    if hours_was is not None:
        os.environ["ORCHARD_RECORDING_HOURS"] = hours_was
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(_cli(sys.argv[1:]))
    sys.exit(0 if _selftest() else 1)
