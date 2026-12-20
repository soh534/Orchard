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

FOREGROUND, BACKGROUND, SESSION = "foreground", "background", "session"
STANDINGS = (FOREGROUND, BACKGROUND, SESSION)            # THE MACHINE'S WORK STANDS IN AN ORDER: the user's (the servers on screen: the release on the app's port, the dev server), the landing's (the supervisor's own work: gate, warm, refresh, trader), a session's own (anything nobody named)
_CLASS = {FOREGROUND: 0x20, BACKGROUND: 0x4000, SESSION: 0x40}   # NORMAL_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS, IDLE_PRIORITY_CLASS
_MEMORY = {FOREGROUND: 5, BACKGROUND: 5, SESSION: 2}             # MEMORY_PRIORITY_NORMAL, MEMORY_PRIORITY_LOW
_IO = {FOREGROUND: 2, BACKGROUND: 2, SESSION: 1}                 # IoPriorityNormal, IoPriorityLow (IO_PRIORITY_HINT)
_MEMORY_PRIORITY = 0                                    # ProcessMemoryPriority (PROCESS_INFORMATION_CLASS)
_IO_PRIORITY = 33                                       # ProcessIoPriority (NtSetInformationProcess)


def _kernel():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = ctypes.c_void_p                       # a handle is a pointer's width: as ctypes' default int the pseudo-handle is invalid (the refresh ran at normal priority for days, 2026-11-04)
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    k.GetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    return k


def _ntdll():
    import ctypes
    n = ctypes.WinDLL("ntdll")
    n.NtSetInformationProcess.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    n.NtQueryInformationProcess.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    return n


EXECUTION_SPEED = 0x1                                    # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
_POWER_THROTTLING = 4                                   # ProcessPowerThrottling


def _throttling(control=0, state=0):
    """The process's power-throttling record (PROCESS_POWER_THROTTLING_STATE, version 1)."""
    import ctypes

    class State(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
    return State(1, control, state)


def stand_as(standing):
    """THE MACHINE'S WORK STANDS IN AN ORDER, AND THE SYSTEM KEEPS IT. A gate's verdict leans on time, so whatever runs beside it can bend it; a lock would make every
    session wait through every gate, and a one-off measure has no single entry to lock. The machine knows whose work a process is, and Windows enforces an order of
    classes, so the order is the classes': FOREGROUND, the servers on screen - the release on the app's port and the dev server (normal); BACKGROUND, the landing's and the machine's own - the supervisor, its gate
    and warm, the refresh, the trader, everything they start (below normal); SESSION, a session's own - every suite, rig, measure, walker and helper
    a session starts, and every process nobody named (idle). A process stands where the one that started it says (ORCHARD_PRIORITY), and says it on to what it
    starts (the variable is set here, so its children stand with it unless they are named otherwise). The system keeps the order on all three of what a process
    takes: the processor (an idle-class thread runs only when no thread of a higher class is ready, the scheduler's own law; Scheduling Priorities, Microsoft
    Learn), memory (a low memory priority's pages are trimmed from the working set before a normal one's; SetProcessInformation, ProcessMemoryPriority) and the
    disk (a low I/O priority's requests wait behind normal ones; IO_PRIORITY_HINT) - the pairing Windows' own Task Scheduler gives its background levels (Priority
    element: IDLE or BELOW_NORMAL with IoPriorityLow and MEMORY_PRIORITY_LOW). All three are handed down: Windows gives a child of an idle or below-normal process
    its class (SetPriorityClass, Scheduling Priorities), and on this machine a child and a grandchild through cmd, which never read this module, read back the idle
    class, memory priority 2 and I/O priority 1 of their parent - so a session's browser, git and ffmpeg stand with it. Each is set both ways, so a process named
    above what it inherited takes its standing whole. Not Windows' background mode: its very low disk priority made a lineage rig of 2 s take 144 s and the size
    rig 605 s on an idle machine; low is the level beside it, and the idle class yields only to work that is ready.
    A release beside the one answering waits in the background until it takes the port (serve.py's /landing?do=foreground).
    NOT SLOWED FOR EFFICIENCY: Windows may run a windowless process it judges in the background as EcoQoS - on the efficiency cores, at a lower clock - whatever its class, the release on the app's port
    included: a pairs mix's Strategy pane run took 3.3 s of the processor in a server's child and 1.5 s once the child said it was not to be throttled (pinned to the performance cores, 1.85 s), and
    the warm compared a new release's work and the old one's each at whatever speed it was given. So every process says, beside its class, that it runs at full speed: who yields is the class alone.
    WHAT THE ORDER DOES NOT REMOVE: a lower process holding a lock a higher one wants (a sweep's, the standing server's) makes the higher one wait on it
    at the lower one's pace; and the order is of turns on a processor, not a separation: the processors, their caches and the clock stay shared (a gate's
    suite took 163.3 s beside a session's heaviest load against 116.7 and 117.9 s alone)."""
    if standing not in STANDINGS:
        raise ValueError("a process stands as one of %s: %r" % (", ".join(STANDINGS), standing))
    os.environ["ORCHARD_PRIORITY"] = standing                           # what it starts from now on stands with it
    if os.name != "nt":
        os.nice({FOREGROUND: 0, BACKGROUND: 5, SESSION: 19}[standing])
        return
    import ctypes
    k, n = _kernel(), _ntdll()
    me = k.GetCurrentProcess()
    if not k.SetPriorityClass(me, _CLASS[standing]):
        raise OSError(ctypes.get_last_error(), "SetPriorityClass refused")
    mem = ctypes.c_ulong(_MEMORY[standing])
    if not k.SetProcessInformation(me, _MEMORY_PRIORITY, ctypes.byref(mem), ctypes.sizeof(mem)):
        raise OSError(ctypes.get_last_error(), "SetProcessInformation(ProcessMemoryPriority) refused")
    io = ctypes.c_ulong(_IO[standing])
    status = n.NtSetInformationProcess(me, _IO_PRIORITY, ctypes.byref(io), ctypes.sizeof(io))
    if status != 0:
        raise OSError(status, "NtSetInformationProcess(ProcessIoPriority) refused")
    full = _throttling(EXECUTION_SPEED, 0)                              # its execution speed stated, and not throttled
    if not k.SetProcessInformation(me, _POWER_THROTTLING, ctypes.byref(full), ctypes.sizeof(full)):
        raise OSError(ctypes.get_last_error(), "SetProcessInformation refused")


def at_most(cap):
    """This process's standing, no higher than `cap` in the order (the user's, the landing's, a session's): what a process names its helpers so they never stand
    above it nor above the cap - a session's walker's helpers are a session's own."""
    me = os.environ.get("ORCHARD_PRIORITY") or SESSION
    return STANDINGS[max(STANDINGS.index(me), STANDINGS.index(cap))]


def priority_class():
    """This process's class as the system reads it: 0x20 normal, 0x4000 below normal, 0x40 idle."""
    k = _kernel()
    return k.GetPriorityClass(k.GetCurrentProcess())


def standing():
    """Where this process stands (one of STANDINGS), as stand_as set it at this module's import - its starter's word, else a session's own."""
    return os.environ["ORCHARD_PRIORITY"]


def standing_read():
    """(class, memory priority, I/O priority) of this process as the system reads them back."""
    import ctypes
    k, n = _kernel(), _ntdll()
    me = k.GetCurrentProcess()
    mem, io = ctypes.c_ulong(), ctypes.c_ulong()
    if not k.GetProcessInformation(me, _MEMORY_PRIORITY, ctypes.byref(mem), ctypes.sizeof(mem)):
        raise OSError(ctypes.get_last_error(), "GetProcessInformation(ProcessMemoryPriority) refused")
    status = n.NtQueryInformationProcess(me, _IO_PRIORITY, ctypes.byref(io), ctypes.sizeof(io), None)
    if status != 0:
        raise OSError(status, "NtQueryInformationProcess(ProcessIoPriority) refused")
    return k.GetPriorityClass(me), mem.value, io.value


def standing_of(cls, mem, io):
    """What the system reads back -> the standing it is, or None when it is none of the three."""
    for s in STANDINGS:
        if (cls, mem, io) == (_CLASS[s], _MEMORY[s], _IO[s]):
            return s
    return None


def full_speed():
    """Whether this process has said it runs at full speed - its execution speed stated and not throttled - as the system reads it back."""
    import ctypes
    k = _kernel()
    s = _throttling()
    if not k.GetProcessInformation(k.GetCurrentProcess(), _POWER_THROTTLING, ctypes.byref(s), ctypes.sizeof(s)):
        raise OSError(ctypes.get_last_error(), "GetProcessInformation refused")
    return bool(s.ControlMask & EXECUTION_SPEED) and not s.StateMask & EXECUTION_SPEED


stand_as(os.environ.get("ORCHARD_PRIORITY") or SESSION)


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


def unstood(src):
    """A file's source -> True if a process can start from it (a __main__ block) and it imports this module neither at its top level nor in that block
    before anything else runs there: that process would stand wherever its starter's class put it, not where it was named (a session's shell is normal).
    In the block is for a module an editor's hook imports (fileio, procs, the tripwire): the hook is no Orchard process and stays where it is."""
    import ast
    tree = ast.parse(src)
    is_env = lambda n: isinstance(n, ast.Import) and any(a.name == "env" for a in n.names)
    mains = [n for n in tree.body if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test)]
    if not mains or any(is_env(n) for n in tree.body):
        return False
    first_call = next((k for k, n in enumerate(mains[0].body) if not (isinstance(n, ast.Expr) and "sys.path.insert" in ast.unparse(n)) and not is_env(n)), len(mains[0].body))
    return not any(is_env(n) for n in mains[0].body[:first_call])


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
    chk("the rig catches a file a process starts from that never stands: a __main__ block with no top-level import of this module (a nested one does not count); a module "
        "no process starts from, or one that imports this, passes",
        unstood("import os\n\n\nif __name__ == '__main__':\n    pass\n") and unstood("def f():\n    import env\n\n\nif __name__ == '__main__':\n    f()\n")
        and not unstood("import os\n") and not unstood("import env\n\n\nif __name__ == '__main__':\n    pass\n")
        and not unstood("import os\n\n\nif __name__ == '__main__':\n    import env\n    f()\n") and unstood("import os\n\n\nif __name__ == '__main__':\n    f()\n    import env\n"))
    starts = [p for d in ("app", "library", "library/brokers") for p in sorted((root / d).glob("*.py")) if p.name != "env.py"]
    loose = [str(p.relative_to(root)) for p in starts if unstood(p.read_text(encoding="utf-8"))]
    chk("EVERY PROCESS STANDS WHERE IT WAS NAMED: every file of app/, library/ and library/brokers/ a process can start from imports this module at its top level (%d files)" % len(starts),
        len(starts) > 50 and not loose, loose)
    chk("the setting stands in this process", os.environ.get("OPENBLAS_NUM_THREADS") == "1")
    if os.name == "nt":
        import subprocess
        import sys
        lib = str(root / "library")
        read = "import sys; sys.path.insert(0, %r); import env; print(*env.standing_read(), env.full_speed())" % lib
        raw = ("import ctypes; k = ctypes.WinDLL('kernel32'); n = ctypes.WinDLL('ntdll'); k.GetCurrentProcess.restype = ctypes.c_void_p; h = k.GetCurrentProcess(); "
               "k.GetPriorityClass.argtypes = [ctypes.c_void_p]; k.GetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]; "
               "n.NtQueryInformationProcess.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]; m = ctypes.c_ulong(); i = ctypes.c_ulong(); "
               "k.GetProcessInformation(h, 0, ctypes.byref(m), 4); n.NtQueryInformationProcess(h, 33, ctypes.byref(i), 4, None); print(k.GetPriorityClass(h), m.value, i.value)")
        under = lambda code, name: ("import sys, os, subprocess; sys.path.insert(0, %r); import env; e = dict(os.environ); " % lib
                                    + ("e['ORCHARD_PRIORITY'] = %r; " % name if name else "")
                                    + "print(subprocess.run([sys.executable, '-c', %r], capture_output=True, text=True, env=e).stdout.strip())" % code)
        bare = {k_: v_ for k_, v_ in os.environ.items() if k_ != "ORCHARD_PRIORITY"}

        def got(code, env_):
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env_, timeout=60)
            return r.stdout.strip().split() if r.returncode == 0 else ["exit", str(r.returncode), r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""]
        S, B, F = ["64", "2", "1", "True"], ["16384", "5", "2", "True"], ["32", "5", "2", "True"]
        nobody, landing, user = got(read, bare), got(read, dict(bare, ORCHARD_PRIORITY="background")), got(read, dict(bare, ORCHARD_PRIORITY="foreground"))
        chk("A PROCESS NOBODY NAMED STANDS LOWEST, ON ALL THREE: the idle class, memory priority low, I/O priority low, as the system reads them back; one named the landing's stands below normal "
            "and one named the user's normal, both with normal memory and I/O; each says it runs at full speed", nobody == S and landing == B and user == F, (nobody, landing, user))
        quiet_s, quiet_b = got(under(raw, None), bare), got(under(raw, None), dict(bare, ORCHARD_PRIORITY="background"))
        chk("A SESSION'S WHOLE TREE STANDS WITH IT: what a process nobody named starts, never reading this module (a browser, git, ffmpeg), reads the idle class and the low memory and I/O "
            "priority back (Windows hands all three down); under the landing's it reads below normal and normal", quiet_s == S[:3] and quiet_b == B[:3], (quiet_s, quiet_b))
        named = got(under(read, "background"), bare)
        passed = got("import sys, os, subprocess; sys.path.insert(0, %r); import env; env.stand_as('background'); print(subprocess.run([sys.executable, '-c', %r], capture_output=True, text=True).stdout.strip())" % (lib, read), bare)
        chk("A PROCESS STANDS WHERE THE ONE THAT STARTED IT SAYS, WHOLE: named the landing's by a session that stands lowest, it takes below normal and normal memory and I/O though it inherited "
            "the session's; and what a named process starts without naming it stands with it", named == B and passed == B, (named, passed))
        wrong = got(read, dict(bare, ORCHARD_PRIORITY="normal"))
        chk("...and a name that is none of the three is refused, never read as one of them", wrong[:1] == ["exit"] and "ValueError" in wrong[-1], wrong)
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
