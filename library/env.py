"""THE PROCESS'S ENVIRONMENT, SET BEFORE ANY NATIVE LIBRARY LOADS (2026-11-04, the machine's map: an idle compute child held 954 MB private and 343 MB
of working set). OpenBLAS reads its thread count once, as numpy loads it, and commits a buffer for each thread: 749 MB and 23 idle threads in every
process, none of it ever touched, and with many processes side by side each of those threads would contend with the others for the same cores. The
app's one heavy BLAS product (comove's P @ C @ P.T at 2,433 names, three times) takes 0.23 s on 24 threads and 0.29 s on one, so one thread is what
every process runs on: `import numpy` then commits 17 MB.

Every file under app/ and library/ that imports numpy, pandas or scipy imports this module first, at its top level, wherever in the file its own import
is - a process's first native import may be any of them, a rig or a lone `python app/serve.py` included. The rig reads the code, so a file that
forgets is a red gate.

Run: python env.py (the rig)."""
import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"

FOREGROUND, BACKGROUND = "foreground", "background"


def _kernel():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = ctypes.c_void_p                       # a handle is a pointer's width: as ctypes' default int the pseudo-handle is invalid (the refresh ran at normal priority for days, 2026-11-04)
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    k.GetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    return k


EXECUTION_SPEED = 0x1                                    # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
_POWER_THROTTLING = 4                                   # ProcessPowerThrottling


def _throttling(control=0, state=0):
    """The process's power-throttling record (PROCESS_POWER_THROTTLING_STATE, version 1)."""
    import ctypes

    class State(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
    return State(1, control, state)


def stand_as(standing):
    """NOTHING THE MACHINE DOES CAN BE FELT BY A PERSON (2026-11-06: things must not interfere with each other): every Orchard process stands below normal on the processor, and every process it
    starts after it (Windows hands a below-normal class down: a gate's browser, ffmpeg, git), unless it answers a person: ORCHARD_PRIORITY=foreground, the release on its port, its children after it. A release
    beside it waits below normal until it takes the port (serve.py's /landing?do=foreground). So no job needs to wait for another and no rule says when to run. The processor alone: Windows' background
    mode, which lowers the disk and memory too, made a lineage rig of 2 s take 144 s and the size rig 605 s on an idle machine, so the background's own work would wait on anything at all.
    NOT SLOWED FOR EFFICIENCY: Windows may run a windowless process it judges in the background as EcoQoS - on the efficiency cores, at a lower clock - whatever its class, the release on its port
    included: a pairs mix's Strategy pane run took 3.3 s of the processor in a server's child and 1.5 s once the child said it was not to be throttled (pinned to the performance cores, 1.85 s), and
    the warm compared a new release's work and the old one's each at whatever speed it was given. So every process says, beside its class, that it runs at full speed: who yields is the class alone."""
    if os.name != "nt":
        os.nice(0 if standing == FOREGROUND else 5)
        return
    import ctypes
    k = _kernel()
    if not k.SetPriorityClass(k.GetCurrentProcess(), 0x00000020 if standing == FOREGROUND else 0x00004000):   # NORMAL_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS
        raise OSError(ctypes.get_last_error(), "SetPriorityClass refused")
    full = _throttling(EXECUTION_SPEED, 0)                              # its execution speed stated, and not throttled
    if not k.SetProcessInformation(k.GetCurrentProcess(), _POWER_THROTTLING, ctypes.byref(full), ctypes.sizeof(full)):
        raise OSError(ctypes.get_last_error(), "SetProcessInformation refused")


def priority_class():
    """This process's class as the system reads it: 0x20 normal, 0x4000 below normal."""
    k = _kernel()
    return k.GetPriorityClass(k.GetCurrentProcess())


def full_speed():
    """Whether this process has said it runs at full speed - its execution speed stated and not throttled - as the system reads it back."""
    import ctypes
    k = _kernel()
    s = _throttling()
    if not k.GetProcessInformation(k.GetCurrentProcess(), _POWER_THROTTLING, ctypes.byref(s), ctypes.sizeof(s)):
        raise OSError(ctypes.get_last_error(), "GetProcessInformation refused")
    return bool(s.ControlMask & EXECUTION_SPEED) and not s.StateMask & EXECUTION_SPEED


stand_as(os.environ.get("ORCHARD_PRIORITY") or BACKGROUND)


NATIVE = ("numpy", "pandas", "scipy")                    # the libraries that load OpenBLAS as they are imported


def missing(src):
    """A file's source -> the line of its first native import if it does not import this module at its top level before that line, else None."""
    import ast
    tree = ast.parse(src)
    first = None
    for n in ast.walk(tree):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and n.module and not n.level else []
        if any(x.split(".")[0] in NATIVE for x in names) and (first is None or n.lineno < first):
            first = n.lineno
    if first is None:
        return None
    for n in tree.body:
        if isinstance(n, ast.Import) and any(a.name == "env" for a in n.names) and n.lineno < first:
            return None
    return first


def _private_mb(code):
    """What a fresh process's private commit is after `code`, in MB, with no thread count handed down: the second process's own measure."""
    import subprocess
    import sys
    measure = ("import ctypes, ctypes.wintypes as w\n"
               "class P(ctypes.Structure):\n"
               "    _fields_ = [('cb', w.DWORD), ('f', w.DWORD)] + [(x, ctypes.c_size_t) for x in 'pw ws a b c d e g private'.split()]\n"
               "p = P(); p.cb = ctypes.sizeof(P)\n"
               "k = ctypes.WinDLL('kernel32'); k.GetCurrentProcess.restype = w.HANDLE\n"
               "a = ctypes.WinDLL('psapi'); a.GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(P), w.DWORD]\n"
               "a.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(p), p.cb)\n"
               "print(p.private / 2**20)\n")
    child = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    r = subprocess.run([sys.executable, "-c", code + "\n" + measure], capture_output=True, text=True, timeout=120, env=child)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-400:])
    return float(r.stdout.strip().splitlines()[-1])


def _selftest():
    from pathlib import Path
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    chk("the rig catches a file that forgets: numpy first, a nested numpy, pandas, scipy.linalg, a from-import; a nested env does not count, nor one after",
        missing("import numpy as np\n") == 1 and missing("import os\n\n\ndef f():\n    import numpy as np\n") == 5 and missing("import pandas as pd\n") == 1
        and missing("import scipy.linalg\n") == 1 and missing("from numpy import nan\n") == 1 and missing("def f():\n    import env\n\n\nimport numpy\n") == 5
        and missing("import numpy\nimport env\n") == 1)
    chk("...and passes one that imports this first, or has no native import",
        missing("import env\nimport numpy as np\n") is None and missing("import env\n\n\ndef f():\n    import numpy as np\n") is None and missing("import os\n") is None
        and missing("import env as _env\nimport numpy\n") is None)
    root = Path(__file__).resolve().parent.parent
    files = [p for d in ("app", "library") for p in sorted((root / d).glob("*.py"))]
    forgot = {p.name: missing(p.read_text(encoding="utf-8")) for p in files}
    forgot = {k: v for k, v in forgot.items() if v is not None}
    chk("EVERY FILE THAT IMPORTS A NATIVE LIBRARY IMPORTS THIS FIRST: all of app/ and library/ (%d files)" % len(files), len(files) > 50 and not forgot, forgot)
    chk("the setting stands in this process", os.environ.get("OPENBLAS_NUM_THREADS") == "1")
    if os.name == "nt":
        import subprocess
        import sys
        lib = str(root / "library")
        read = "import sys; sys.path.insert(0, %r); import env; print(env.priority_class(), env.full_speed())" % lib
        quiet = "import sys, subprocess; sys.path.insert(0, %r); import env; print(subprocess.run([sys.executable, '-c', 'import ctypes; k = ctypes.WinDLL(\"kernel32\"); k.GetCurrentProcess.restype = ctypes.c_void_p; k.GetPriorityClass.argtypes = [ctypes.c_void_p]; print(k.GetPriorityClass(k.GetCurrentProcess()))'], capture_output=True, text=True).stdout.strip())" % lib
        bare = {k_: v_ for k_, v_ in os.environ.items() if k_ != "ORCHARD_PRIORITY"}
        got = lambda code, env_: subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env_, timeout=60).stdout.strip()
        back, fore, handed = got(read, bare), got(read, dict(bare, ORCHARD_PRIORITY="foreground")), got(quiet, bare)
        chk("A PROCESS STANDS IN THE BACKGROUND unless it answers a person: below normal with nothing said, normal as the release on its port, and what a background process starts is below normal though it never reads this module (a gate's browser, ffmpeg)",
            back.split()[0] == str(0x4000) and fore.split()[0] == str(0x20) and handed == str(0x4000), (back, fore, handed))
        chk("...AND EVERY ONE RUNS AT FULL SPEED: in the background and as the release on its port alike, the process has said it is not to be throttled for efficiency (EcoQoS), as the system reads it back",
            back.split()[1:] == ["True"] and fore.split()[1:] == ["True"], (back, fore))
    if os.name == "nt":
        lib = str(root / "library")
        through = _private_mb("import sys; sys.path.insert(0, %r); import world, numpy" % lib)
        chk("A SECOND PROCESS WITH NOTHING HANDED DOWN, THE WORLD'S MODULES IMPORTED: its buffers are not committed (under 300 MB private: %.0f MB)" % through, through < 300, through)
        if (os.cpu_count() or 1) >= 8:
            bare = _private_mb("import numpy")
            chk("...and the rig measures what it says: numpy alone with OpenBLAS's own thread count commits more than the whole world's modules on one (%.0f MB, %.0f MB)" % (bare, through),
                bare > through, (bare, through))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
