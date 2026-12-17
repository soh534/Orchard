"""THE VIDEO RING'S RECORDER (2026-10-28: a symptom on the screen is looked into afterwards on video; the ring looks at the Orchard
app alone, never the rest of the screen). Records THE BROWSER WINDOW
THAT SHOWS ORCHARD - a top-level window of a browser process (chrome, msedge, brave, firefox, chromium, opera, vivaldi) whose title
begins with the page's own title, "Orchard" ("Orchard - Google Chrome"), visible and not minimized; the foreground one when several
(the title alone once matched the Claude desktop app's own window, named after this project, and recorded it: the process decides) -
with ffmpeg at a few frames a second, scaled to a readable width, into ten-second segments, and posts each finished segment to an
Orchard server (POST /ring/video?machine=&name=), which keeps the hours the machine's ring keeps (library/ring.py, settings RECORDING_HOURS). Nothing else on the
screen is recorded, and nothing at all while no Orchard window is open: the recorder watches for one every two seconds, starts when it
appears, stops when it goes, and starts again when the window moves or is resized (a short gap). Runs on every machine the app is looked
at from: on the desktop as the supervisor's `capture` child posting to the live server; on the laptop by hand -
    python ring_capture.py --to http://<the server>:8770
(needs ffmpeg on PATH: winget install Gyan.FFmpeg).

THE GRAB IS THE DESKTOP DUPLICATION API (ffmpeg's ddagrab, 2026-10-28 05:00, after the cursor was seen blinking): the window's
frame is read out of its monitor's own frame buffer, the cursor drawn from the pointer shape the system reports; the first night's
recorder grabbed with GDI (gdigrab), whose capture blit hides and reshows the real cursor on every frame - the cursor blinked eight
times a second, sixteen with two grabbers - so GDI is gone. The API captures one monitor at a time: the window is recorded on the
monitor that holds it, clipped to that monitor's edge.

THE RECORDER OWNS ITS FFMPEG: every grabber is put in a job that ends with this process (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), so however
the recorder goes - the supervisor's terminate at a restart, a crash - Windows ends its grabber with it. An ffmpeg outliving its
recorder is impossible (the first night's recorder left one behind at the 03:04 restart; it grabbed the window beside the new one, and
the ring took both their segments).

A segment is named by the wall clock it covers, <start ms>-<length ms>.mp4, read off the file's close time and its own duration
(ffprobe), so a laptop's clock and the server's compare directly; the server notes the skew. If the server is away, finished segments
wait here and go when it answers (at most 120 kept, the oldest dropped). If ffmpeg ends on its own, it is started again.

  --to URL          the server (required)         --machine NAME   this machine's name (default: the computer name)
  --title TEXT      the window title's beginning to record (default: Orchard)
  --fps 8  --width 1920  --seg 10                 frames a second, the picture's width in pixels, seconds a segment
  --selftest        record the window for three seconds (the primary screen when there is none) into a temporary folder and check a
                    playable segment came out, that the grabber sits in the recorder's job, and that a recorder ended the way the
                    supervisor ends it takes its grabber with it; needs a screen"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths  # noqa: E402
import scratch  # noqa: E402

_user32 = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi
_k32 = ctypes.windll.kernel32
_k32.CreateJobObjectW.restype = wt.HANDLE
_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
_k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_k32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
_k32.OpenProcess.restype = wt.HANDLE
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_user32.MonitorFromWindow.restype = wt.HANDLE


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _dpi_aware():
    """This process sees the screen's own pixels (not the scaled ones), the pixels the frame buffer holds."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        _user32.SetProcessDPIAware()


def _rect(hwnd):
    """The window's visible frame in screen pixels, (x, y, w, h) from the primary monitor's top-left corner."""
    r = wt.RECT()
    if _dwm.DwmGetWindowAttribute(wt.HWND(hwnd), ctypes.c_uint(9), ctypes.byref(r), ctypes.sizeof(r)) != 0:   # 9 = DWMWA_EXTENDED_FRAME_BOUNDS: the frame as seen, without the invisible resize border
        _user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "chromium.exe", "opera.exe", "vivaldi.exe"}   # the processes whose windows show web pages


def _process_image(hwnd):
    """The file name of the process that owns the window (lower case), or "" when it cannot be read."""
    pid = wt.DWORD(0)
    _user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    h = _k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if not _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        _k32.CloseHandle(h)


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


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


def monitor_of(hwnd):
    """The monitor holding (most of) the window: (its Desktop Duplication output index, its (x, y, w, h) in screen pixels). The API
    numbers outputs as Windows numbers displays, less one: \\\\.\\DISPLAY2 is output 1."""
    hmon = _user32.MonitorFromWindow(wt.HWND(hwnd), 2)    # MONITOR_DEFAULTTONEAREST
    mi = _MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(mi)
    _user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    r = mi.rcMonitor
    return int(mi.szDevice.rsplit("DISPLAY", 1)[1]) - 1, (r.left, r.top, r.right - r.left, r.bottom - r.top)


def region_of(hwnd, rect):
    """What is recorded: the window's frame clipped to its monitor, as (output index, x, y, w, h) with x and y from that monitor's own
    top-left corner - the Desktop Duplication API reads one monitor at a time."""
    idx, (mx, my, mw, mh) = monitor_of(hwnd)
    x0, y0 = max(rect[0], mx), max(rect[1], my)
    x1, y1 = min(rect[0] + rect[2], mx + mw), min(rect[1] + rect[3], my + mh)
    return (idx, x0 - mx, y0 - my, max(0, x1 - x0), max(0, y1 - y0))


def primary_screen():
    return (0, 0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))


def ffmpeg_cmd(region, fps, width, seg, out_dir):
    idx, x, y, w, h = region
    w -= w % 2; h -= h % 2   # an even picture for the encoder
    grab = "ddagrab=output_idx=%d:offset_x=%d:offset_y=%d:video_size=%dx%d:framerate=%d:draw_mouse=1" % (idx, x, y, w, h, fps)
    return ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-init_hw_device", "d3d11va",
            "-filter_complex", grab + ",hwdownload,format=bgra,scale=%d:-2" % min(width, w),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
            "-g", str(fps * seg), "-force_key_frames", "expr:gte(t,n_forced*%d)" % seg,
            "-f", "segment", "-segment_time", str(seg), "-reset_timestamps", "1", str(Path(out_dir) / "seg_%06d.mp4")]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_JOB = None


def own_job():
    """The job every grabber of this process is put in. Its one handle is this process's, so it closes when this process ends, however it
    ends - and Windows then ends every process in it (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)."""
    global _JOB
    if _JOB is None:
        job = _k32.CreateJobObjectW(None, None)
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not job or not _k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # 9 = JobObjectExtendedLimitInformation
            raise OSError("the grabbers' job could not be made (error %d)" % _k32.GetLastError())
        _JOB = job
    return _JOB


def owned(p):
    """Put the process in this recorder's job; True once Windows confirms it is in."""
    if not _k32.AssignProcessToJobObject(own_job(), wt.HANDLE(p._handle)):
        return False
    b = wt.BOOL(0)
    return bool(_k32.IsProcessInJob(wt.HANDLE(p._handle), own_job(), ctypes.byref(b))) and bool(b.value)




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
    """One ffmpeg over one window region, in this process's job; stopped and started as the window comes, goes, moves or is resized."""

    def __init__(self, fps, width, seg, out_dir):
        self.fps, self.width, self.seg, self.out_dir = fps, width, seg, out_dir
        self.p = None
        self.key = None    # (hwnd, rect) under recording

    def running(self):
        return self.p is not None and self.p.poll() is None

    def start(self, key, region, why):
        self.p = subprocess.Popen(ffmpeg_cmd(region, self.fps, self.width, self.seg, self.out_dir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        if not owned(self.p):   # a grabber this recorder cannot take with it must not run
            self.p.kill()
            raise OSError("the grabber could not be put in the recorder's job (error %d)" % _k32.GetLastError())
        self.key = key
        log("recording %s %dx%d at %d,%d on output %d (%s) - ffmpeg pid %d" % (why, region[3], region[4], region[1], region[2], region[0], "%d fps, %d px wide, %d s segments" % (self.fps, self.width, self.seg), self.p.pid))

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
    out_dir = paths.RING_OUTBOX / machine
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
                rec.start(seen, region_of(w[0], w[2]), "'%s'" % w[1])
            ship(out_dir, to, machine, sent, rec.running())
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        rec.stop("the recorder ends")
        ship(out_dir, to, machine, sent, False)
        log("stopped after %d segments shipped" % sent[0])
    return 0


def _record_until_ended(out_dir):
    """The self-test's stand-in for a running recorder: start a grabber over the window (the primary screen when none), say its pid,
    then wait to be ended the way the supervisor ends a child."""
    _dpi_aware()
    w = app_window()
    region = region_of(w[0], w[2]) if w else primary_screen()
    rec = Recorder(8, 960, 10, out_dir)
    rec.start(("selftest", region), region, "the self-test's window")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
    import procs
    print("grabber %s" % procs.said(procs.of(rec.p.pid)), flush=True)     # the grabber as itself: its pid and its moment
    while True:
        time.sleep(1)


def _selftest():
    """Three seconds of the app's window (the primary screen when none is open) into a temporary folder: segments come out, play, the
    newest is never shipped while recording; the grabber sits in the recorder's job; a recorder ended as the supervisor ends it takes its
    grabber with it."""
    if not shutil.which("ffmpeg"):
        print("FAIL ffmpeg is not on PATH"); print("RESULT: 1 FAIL"); return False
    _dpi_aware()
    fails = []
    w = app_window()
    region, what = (region_of(w[0], w[2]), "the window '%s'" % w[1]) if w else (primary_screen(), "the primary screen (no Orchard window open)")
    with scratch.block() as td:
        cmd = ffmpeg_cmd(region, 8, 960, 1, td)
        cmd[-1:-1] = ["-t", "3.5"]   # an output option: before the output path (after it, it binds to nothing and the recording never ends)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        files = sorted(Path(td).glob("seg_*.mp4"))
        ok = len(files) >= 2 and all(f.stat().st_size > 2000 and b"ftyp" in f.read_bytes()[:64] for f in files[:-1])
        print(("PASS " if ok else "FAIL ") + "ffmpeg records %s %dx%d on output %d into one-second segments (%d files%s)" % (what, region[3], region[4], region[0], len(files), "" if ok else "; " + r.stderr[-300:]))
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
    with scratch.block() as td:
        rec = Recorder(8, 960, 10, td)
        rec.start(("selftest", region), region, "the self-test's window")
        b = wt.BOOL(0)
        _k32.IsProcessInJob(wt.HANDLE(rec.p._handle), own_job(), ctypes.byref(b))
        ok4 = rec.running() and bool(b.value)
        print(("PASS " if ok4 else "FAIL ") + "a started grabber sits in the recorder's job (pid %d)" % rec.p.pid)
        if not ok4:
            fails.append("job")
        rec.stop("the self-test")
    with scratch.block() as td:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)   # as the supervisor starts a child
        child = subprocess.Popen([sys.executable, __file__, "--record-until-ended", td], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
        import procs
        pid = None
        for _ in range(20):   # the child logs its start first, then says its grabber as itself
            line = child.stdout.readline().decode("utf-8", "replace").strip()
            if not line or line.startswith("grabber "):
                pid = procs.heard(line.split()[1]) if line else None
                break
        was = procs.running(pid)
        child.terminate()   # as the supervisor ends a child
        child.wait(timeout=10)
        gone_at = None
        t0 = time.time()
        while time.time() - t0 < 5:
            if pid is not None and not procs.running(pid):
                gone_at = time.time() - t0
                break
            time.sleep(0.1)
        ok5 = was and gone_at is not None
        print(("PASS " if ok5 else "FAIL ") + "a recorder ended as the supervisor ends it takes its grabber with it (grabber %s was running: %s; gone %s)" % (pid, was, "%.1f s after" % gone_at if gone_at is not None else "NEVER - an orphan"))
        if not ok5:
            fails.append("orphan")
            if procs.running(pid):
                procs.end(pid)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--selftest" in a:
        sys.exit(0 if _selftest() else 1)
    if "--record-until-ended" in a:
        _record_until_ended(a[a.index("--record-until-ended") + 1])
    if "--to" not in a:
        print(__doc__); sys.exit(2)
    arg = lambda k, d: a[a.index(k) + 1] if k in a else d
    sys.exit(run(arg("--to", None), arg("--machine", os.environ.get("COMPUTERNAME") or "machine"), arg("--title", "Orchard"), int(arg("--fps", 8)), int(arg("--width", 1920)), int(arg("--seg", 10))))
