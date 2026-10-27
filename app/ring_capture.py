"""THE VIDEO RING'S RECORDER (2026-10-28; the correction the same night: the ring must look at the Orchard app, not the screen). Records THE BROWSER WINDOW
THAT SHOWS ORCHARD - a top-level window of a browser process (chrome, msedge, brave, firefox, chromium, opera, vivaldi) whose title
begins with the page's own title, "Orchard" ("Orchard - Google Chrome"), visible and not minimized; the foreground one when several
(the title alone once matched the Claude desktop app's own window, named after this project, and recorded it: the process decides) -
with ffmpeg at a few frames a second, scaled to a readable width, into ten-second
segments, and posts each finished segment to an Orchard server (POST /ring/video?machine=&name=), which keeps the machine's rolling four
hours (library/ring.py). Nothing else on the screen is recorded, and nothing at all
while no Orchard window is open: the recorder watches for one every two seconds, starts when it appears, stops when it goes, and
starts again when the window moves or is resized (a short gap). Runs on every machine a person looks at the app from: on the desktop as the
supervisor's `capture` child posting to the live server; on the laptop by hand -
    python ring_capture.py --to http://192.168.200.5:8770
(needs ffmpeg on PATH: winget install Gyan.FFmpeg). A segment is named by the wall clock it covers, <start ms>-<length ms>.mp4, read off
the file's close time and its own duration (ffprobe), so a laptop's clock and the server's compare directly; the server notes the skew.
If the server is away, finished segments wait here and go when it answers (at most 120 kept, the oldest dropped). If ffmpeg ends on its
own, it is started again. The cursor is drawn (gdigrab's default): a symptom often lives where the hand was.

  --to URL          the server (required)         --machine NAME   this machine's name (default: the computer name)
  --title TEXT      the window title's beginning to record (default: Orchard)
  --fps 8  --width 1920  --seg 10                 frames a second, the picture's width in pixels, seconds a segment
  --selftest        record the window for three seconds (the primary screen when there is none) into a temporary folder and check a
                    playable segment came out; needs a screen"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

_user32 = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _dpi_aware():
    """This process sees the screen's own pixels (not the scaled ones), as ffmpeg's gdigrab does."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        _user32.SetProcessDPIAware()


def _rect(hwnd):
    """The window's visible frame in screen pixels, (x, y, w, h) from the primary monitor's top-left corner (what gdigrab's offsets count from)."""
    r = wt.RECT()
    if _dwm.DwmGetWindowAttribute(wt.HWND(hwnd), ctypes.c_uint(9), ctypes.byref(r), ctypes.sizeof(r)) != 0:   # 9 = DWMWA_EXTENDED_FRAME_BOUNDS: the frame as seen, without the invisible resize border
        _user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "chromium.exe", "opera.exe", "vivaldi.exe"}   # the processes whose windows show web pages


def _process_image(hwnd):
    """The file name of the process that owns the window (lower case), or "" when it cannot be read."""
    pid = wt.DWORD(0)
    _user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if not ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def app_window(title="Orchard"):
    """The browser window showing the app: a top-level window of a browser process, visible, not minimized, its title beginning with the
    page's own ("Orchard - Google Chrome"); the foreground one when several, else the largest. -> (hwnd, title, rect) or None. The title
    alone is not enough: the Claude desktop app's window is named after this project too."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def each(h, _):
        if not _user32.IsWindowVisible(h) or _user32.IsIconic(h):
            return True
        n = _user32.GetWindowTextLengthW(h)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(h, buf, n + 1)
        t = buf.value
        if t.startswith(title) and " - " in t and _process_image(h) in BROWSERS:   # the page's title, then the browser's name - and a browser's own window
            x, y, w, hh = _rect(h)
            if w >= 200 and hh >= 200:
                found.append((h, t, (x, y, w, hh)))
        return True

    _user32.EnumWindows(each, 0)
    if not found:
        return None
    fg = _user32.GetForegroundWindow()
    for f in found:
        if f[0] == fg:
            return f
    return max(found, key=lambda f: f[2][2] * f[2][3])


def primary_screen():
    return (0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))


def ffmpeg_cmd(rect, fps, width, seg, out_dir):
    x, y, w, h = rect
    w -= w % 2; h -= h % 2   # an even picture for the encoder
    return ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin",
            "-f", "gdigrab", "-framerate", str(fps), "-offset_x", str(x), "-offset_y", str(y), "-video_size", "%dx%d" % (w, h), "-i", "desktop",
            "-vf", "scale=%d:-2" % min(width, w), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
            "-g", str(fps * seg), "-force_key_frames", "expr:gte(t,n_forced*%d)" % seg,
            "-f", "segment", "-segment_time", str(seg), "-reset_timestamps", "1", str(Path(out_dir) / "seg_%06d.mp4")]


def duration_s(path):
    """A segment's own length in seconds (ffprobe), or None when it cannot be read (a file still being written, a broken one)."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=20).stdout.strip()
        return float(out) if out else None
    except Exception:
        return None


def finished_segments(out_dir, recording):
    """The segments ffmpeg has closed, oldest first: every file but the newest while a recording runs; every file once it has stopped."""
    files = sorted(Path(out_dir).glob("seg_*.mp4"), key=lambda p: p.stat().st_mtime)
    return files[:-1] if recording else files


def post(to, machine, name, data, timeout=60):
    req = urllib.request.Request("%s/ring/video?machine=%s&name=%s" % (to.rstrip("/"), urllib.parse.quote(machine), urllib.parse.quote(name)), data=data, method="POST", headers={"Content-Type": "video/mp4"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ship(out_dir, to, machine, sent, recording, log=log):
    """Post every finished segment, named by the wall clock it covers; a posted one is deleted here, a refused one waits (120 at most)."""
    files = finished_segments(out_dir, recording)
    for p in (files[:-120] if len(files) > 120 else []):
        try:
            p.unlink(); log("dropped %s: the server has been away too long" % p.name)
        except OSError:
            pass
    for p in finished_segments(out_dir, recording):
        try:
            d = duration_s(p)
            if d is None or d <= 0:
                if time.time() - p.stat().st_mtime > 30:
                    p.unlink()
                continue
            end_ms = int(p.stat().st_mtime * 1000)
            name = "%d-%d.mp4" % (end_ms - int(d * 1000), int(d * 1000))
            got = post(to, machine, name, p.read_bytes())
            if got.get("error"):
                log("the server refused %s: %s" % (name, got["error"])); p.unlink(); continue
            p.unlink(); sent[0] += 1
        except Exception as ex:
            log("not shipped yet (%s): %s" % (p.name, str(ex)[:120]))
            return False
    return True


class Recorder:
    """One ffmpeg over one window rectangle; stopped and started as the window comes, goes, moves or is resized."""

    def __init__(self, fps, width, seg, out_dir):
        self.fps, self.width, self.seg, self.out_dir = fps, width, seg, out_dir
        self.p = None
        self.key = None    # (hwnd, rect) under recording

    def running(self):
        return self.p is not None and self.p.poll() is None

    def start(self, key, rect, why):
        self.p = subprocess.Popen(ffmpeg_cmd(rect, self.fps, self.width, self.seg, self.out_dir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        self.key = key
        log("recording %s %dx%d at %d,%d (%s) - ffmpeg pid %d" % (why, rect[2], rect[3], rect[0], rect[1], "%d fps, %d px wide, %d s segments" % (self.fps, self.width, self.seg), self.p.pid))

    def stop(self, why):
        if self.p is not None and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(timeout=10)
            except Exception:
                self.p.kill()
        if self.p is not None:
            log("recording stopped: %s" % why)
        self.p, self.key = None, None

    def ended_on_its_own(self):
        if self.p is not None and self.p.poll() is not None:
            err = self.p.stderr.read().decode("utf-8", "replace")[-400:] if self.p.stderr else ""
            log("ffmpeg ended (code %s): %s" % (self.p.returncode, err))
            self.p, self.key = None, None
            return True
        return False


def run(to, machine, title="Orchard", fps=8, width=1920, seg=10):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        log("ffmpeg / ffprobe are not on PATH (winget install Gyan.FFmpeg)"); return 2
    _dpi_aware()
    out_dir = Path(tempfile.gettempdir()) / "orchard_ring_capture" / machine
    out_dir.mkdir(parents=True, exist_ok=True)
    log("watching for a window titled '%s ...' -> %s (machine %s)" % (title, to, machine))
    rec = Recorder(fps, width, seg, out_dir)
    sent = [0]
    last_seen, stable = None, 0
    try:
        while True:
            rec.ended_on_its_own()
            w = app_window(title)
            seen = (w[0], w[2]) if w else None
            stable = stable + 1 if seen == last_seen else 0   # a window being dragged or resized settles before the recording follows it
            last_seen = seen
            if seen is None and rec.key is not None:
                rec.stop("no window titled '%s ...' is open" % title)
            elif seen is not None and seen != rec.key and stable >= 1:
                if rec.key is not None:
                    rec.stop("the window moved or changed")
                rec.start(seen, w[2], "'%s'" % w[1])
            ship(out_dir, to, machine, sent, rec.running())
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        rec.stop("the recorder ends")
        ship(out_dir, to, machine, sent, False)
        log("stopped after %d segments shipped" % sent[0])
    return 0


def _selftest():
    """Three seconds of the app's window (the primary screen when none is open) into a temporary folder: segments come out, play, and
    the newest is never shipped while recording."""
    if not shutil.which("ffmpeg"):
        print("FAIL ffmpeg is not on PATH"); print("RESULT: 1 FAIL"); return False
    _dpi_aware()
    fails = []
    w = app_window()
    rect, what = (w[2], "the window '%s'" % w[1]) if w else (primary_screen(), "the primary screen (no Orchard window open)")
    with tempfile.TemporaryDirectory() as td:
        cmd = ffmpeg_cmd(rect, 8, 960, 1, td)
        cmd[-1:-1] = ["-t", "3.5"]   # an output option: before the output path (after it, it binds to nothing and the recording never ends)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        files = sorted(Path(td).glob("seg_*.mp4"))
        ok = len(files) >= 2 and all(f.stat().st_size > 2000 and b"ftyp" in f.read_bytes()[:64] for f in files[:-1])
        print(("PASS " if ok else "FAIL ") + "ffmpeg records %s %dx%d into one-second segments (%d files%s)" % (what, rect[2], rect[3], len(files), "" if ok else "; " + r.stderr[-300:]))
        if not ok:
            fails.append("record")
        d = duration_s(files[0]) if files else None
        ok2 = d is not None and 0.5 <= d <= 1.6
        print(("PASS " if ok2 else "FAIL ") + "a finished segment's duration reads back (%s s)" % d)
        if not ok2:
            fails.append("duration")
        fin, fin_stopped = finished_segments(td, True), finished_segments(td, False)
        ok3 = len(fin) == max(0, len(files) - 1) and (not files or files[-1] not in fin) and len(fin_stopped) == len(files)
        print(("PASS " if ok3 else "FAIL ") + "the newest file is never shipped while recording (%d finished of %d); all of them once stopped (%d)" % (len(fin), len(files), len(fin_stopped)))
        if not ok3:
            fails.append("finished")
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--selftest" in a:
        sys.exit(0 if _selftest() else 1)
    if "--to" not in a:
        print(__doc__); sys.exit(2)
    arg = lambda k, d: a[a.index(k) + 1] if k in a else d
    sys.exit(run(arg("--to", None), arg("--machine", os.environ.get("COMPUTERNAME") or "machine"), arg("--title", "Orchard"), int(arg("--fps", 8)), int(arg("--width", 1920)), int(arg("--seg", 10))))
