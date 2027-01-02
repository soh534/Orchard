"""THE MACHINE'S PROCESS FACTS, in one place (2026-10-03, the cleanup's I/O step): is a process alive, who listens on a port, which commit
a checkout is at - each had two copies (the gateway's and the server's, the gateway's and the trader's) that differed in the edge cases.

A PROCESS IS ITS PID AND THE MOMENT IT WAS CREATED (Proc(pid, born)): a pid alone names whoever holds it now, and Windows hands a pid
to a new process as soon as the old one is gone - so nothing here acts on a bare pid read from a table, a file or an environment, and
nothing outside this module can: every fact below takes or gives a Proc, carried in text as said(p) and read back by heard(text).

  me() / of(pid)       this process; the process holding `pid` now - for a pid a live handle holds (a Popen's), read at once
  starter(text)        the supervisor that started this process, from its environment, read once at its start (the landing's transition)
  said(p) / heard(t)   a Proc as text ("pid@born", for a file or an environment) and back (None for anything else: an old bare pid is no one)
  gone(p)              True only when it provably runs no more (no such pid, the pid another's, or exited); a process this one may not open
                       is not gone - what is removed because its owner ended (scratch's sweep) is never a living unreadable process's
  running(p)           True while that process runs: the pid running AND created at that moment (Windows: an OpenProcess + a zero wait -
                       WAIT_TIMEOUT means still running - and its creation time; never os.kill, which TERMINATES on Windows)
  port_owners(port)    the processes listening on a TCP port (the OS's own table of listeners), [Proc], [] when none or the table cannot be asked
  listens(p)           the TCP ports a process listens on, from the same table - [port], [] when it listens on none or is not running as itself
  command(p)           the command line it was started with, only while it is that process; born_at(p) its birth on the wall clock (epoch seconds)
  program(p)           the program it runs: the full path of its image, only while it is that process (None for anyone else)
  tree(p)              the process and every descendant, read from the system's own table now (Windows: a ToolHelp snapshot and each
                       process's own creation time; elsewhere: ps) - [Proc], the process first, [] when it is not running
  parent(p)            the process that started it, while both run as themselves; None where it has ended, or its pid is another's now
  every()              every process of the machine whose birth can be read, from the same table - [Proc]
  alive(procs)         those of them still running as themselves; kinds(procs) their program names, counted
  end(p)               the process ended by its own handle, only while it is that process
  kill_tree(p)         the process and every descendant ended, each by its own handle and only while it is the process read; True when
                       none of its tree is alive - a rig or a suite stopped at its timeout leaves no server of its own behind (2026-10-14:
                       the gate's suite, killed at the cap, left its servers in the worktree folder, and the next gate could not make its
                       worktree); A PROCESS STOPPED IS STOPPED WHOLE: judged by its whole tree, never its root
  head(root)           the checkout's HEAD commit, or None where git is not at hand
  system_started()     which run of the system this is: a number that stands until it starts again, None where the system does not say
  free_memory()        what the machine can still hold now, in bytes: the least of its free physical memory and its free commit
  peak_private(p)      the most private memory the process has held, in bytes (its peak commit), only while it is that process; None otherwise
  held(procs)          the private memory those processes hold now, in bytes, summed - held(tree(p)) is what a process holds WHOLE

A CHILD IS BORN AFTER ITS PARENT. The system's table names each process's parent by pid alone, and a pid is reused: a process whose parent
ended long ago names a pid that another, newer process may hold now. So a link is taken only when the child was born at or after its
parent and, where another process now holds the parent's pid, before that holder was born - a process older than the holder of its
parent's pid is that holder's child in no world. A process whose birth cannot be read (the system's own) is no one's child here.

Run: python procs.py"""
import collections
import ctypes
import os
import socket
import struct
import subprocess
import sys
import time

Proc = collections.namedtuple("Proc", "pid born")                 # a process as read: its pid and its birth (Windows: 100 ns since 1601; elsewhere: seconds)


def _born(pid):
    """When the process now holding `pid` was born, or None (not running, or its birth not readable)."""
    if os.name != "nt":
        try:
            got = subprocess.run(["ps", "-o", "etimes=", "-p", str(int(pid))], capture_output=True, text=True, timeout=30).stdout.strip()
            return int(time.time()) - int(got) if got else None
        except (OSError, ValueError):
            return None
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(pid))                    # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        return _created(k, h)
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def _created(k, h):
    """The creation moment of the process a handle holds (GetProcessTimes' first time, 100 ns since 1601, read as one 64-bit number), or None."""
    from ctypes import wintypes
    c, e, kt, ut = (ctypes.c_ulonglong() for _ in range(4))
    if not k.GetProcessTimes(wintypes.HANDLE(h), ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
        return None
    return int(c.value)


def _now_born():
    """This moment on the clock _born reads."""
    if os.name != "nt":
        return int(time.time())
    return int(time.time() * 10_000_000) + 116444736000000000


def _table():
    """The system's processes now: [(pid, parent pid, born)]. A process born after the table was read is not in it (its pid was reused
    between the read and its birth's): its parent link is another process's."""
    at = _now_born()
    if os.name != "nt":
        got = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,etimes="], capture_output=True, text=True, timeout=30).stdout.split()
        now = int(time.time())
        return [(int(got[i]), int(got[i + 1]), now - int(got[i + 2])) for i in range(0, len(got) - 2, 3)]
    out = []
    for p_, parent, _exe in _snapshot():
        b = _born(p_)
        out.append((p_, parent, b if b is not None and b <= at else None))
    return out


def _snapshot():
    """Windows' own table of processes now: [(pid, parent pid, its program's name)]."""
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k.CreateToolhelp32Snapshot(0x00000002, 0)                # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise OSError("the system's process table could not be read")
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(Entry)
        links = []
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            links.append((int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return links


def kinds(procs_):
    """{program name: how many} of those of `procs_` still running as themselves - what a tree is made of, for a person."""
    if os.name != "nt":
        return {"process": len(alive(procs_))}
    names = {p_: exe for p_, _pp, exe in _snapshot()}
    out = {}
    for p_ in alive(procs_):
        nm = names.get(p_.pid, "?")
        out[nm] = out.get(nm, 0) + 1
    return out


def _descendants(table, roots):
    """Every process of `table` [(pid, parent pid, born)] descended from `roots` [Proc] by links a child born after its parent makes, roots
    excluded -> [Proc]. A link from a parent pid another process holds now is taken only for a child born before that holder."""
    holder = {p_: b for p_, _pp, b in table}
    kids = {}
    for p_, parent, b in table:
        if b is not None and p_ != parent:
            kids.setdefault(parent, []).append(Proc(p_, b))
    seen = {r.pid for r in roots}
    out, todo = [], list(roots)
    while todo:
        par = todo.pop(0)
        if par.born is None:
            continue
        now_held = holder.get(par.pid)
        for c in kids.get(par.pid, []):
            if c.pid in seen or c.born < par.born:
                continue
            if now_held is not None and now_held != par.born and not c.born < now_held:
                continue                                        # the pid is another process's now, and this one was born after it: that one's child
            seen.add(c.pid)
            out.append(c)
            todo.append(c)
    return out


def tree(p):
    """THE PROCESS AND EVERY DESCENDANT, read from the system's own table now -> [Proc], the process first; [] when it is not running as
    itself. A CHILD IS BORN AFTER ITS PARENT (see the module's doc): a process older than the holder of its parent's pid is not taken."""
    if not isinstance(p, Proc) or p.born is None:
        return []
    table = _table()
    if not any(p_ == p.pid and b == p.born for p_, _pp, b in table):
        return []
    return [p] + _descendants(table, [p])


def _parent(table, p):
    """The process of `table` [(pid, parent pid, born)] that started `p`: the holder of its parent's pid, when it was born no later than `p` (born
    after it, the pid was taken again and the parent is gone) -> Proc or None."""
    up = next((parent for p_, parent, b in table if p_ == p.pid and b == p.born), None)
    got = next((Proc(p_, b) for p_, _pp, b in table if p_ == up and p_ != p.pid), None)
    return got if got is not None and got.born is not None and got.born <= p.born else None


def parent(p):
    """THE PROCESS THAT STARTED IT, read from the system's own table now -> Proc; None when `p` is not running as itself, or what started it is gone."""
    if not isinstance(p, Proc) or p.born is None:
        return None
    return _parent(_table(), p)


def every():
    """Every process of the machine now whose birth can be read (the system's own say none)."""
    return [Proc(pid, born) for pid, _parent, born in _table() if born is not None]


def alive(procs_):
    """Those of `procs_` [Proc] still running as themselves: the pid running and born when it was read."""
    return [p_ for p_ in procs_ if running(p_)]


def me():
    """This process."""
    return Proc(os.getpid(), _born(os.getpid()))


def of(pid):
    """The process holding `pid` now - for a pid a live handle holds (a Popen's: the pid cannot pass to another process while it is held)."""
    return Proc(int(pid), _born(int(pid)))


def said(p):
    """A Proc as text, for a file or an environment: "pid@born"."""
    return "%d@%d" % (p.pid, p.born)


def heard(text):
    """A Proc from said()'s text; None for anything else (a bare pid names whoever holds it now - no one)."""
    pid, at, born = str(text or "").strip().partition("@")
    if not at or not pid.isdigit() or not born.isdigit():
        return None
    return Proc(int(pid), int(born))


def starter(text):
    """THE SUPERVISOR THAT STARTED THIS PROCESS, as its environment names it (ORCHARD_SUP_PID), read ONCE, at this process's start -> a Proc,
    or None. Its said() text is heard. THE LANDING'S ONE TRANSITION: a supervisor of the code before this one names itself by a bare pid,
    and at this process's start that pid is held by that supervisor (it runs while it starts us), so the pid is bound to the process holding
    it at this moment, its moment read now - never later, when the pid may be another's. Deleted in the change after this one lands, when
    no supervisor names itself bare."""
    p = heard(text)
    if p is None and str(text or "").strip().isdigit():
        p = of(int(str(text).strip()))
    return p if p is not None and p.born is not None else None


def running(p):
    """True while the process runs as itself: its pid running and created at its moment."""
    return isinstance(p, Proc) and p.born is not None and _pid_alive(p.pid) and _born(p.pid) == p.born


def gone(p):
    """True only when the process is PROVABLY no longer running as itself: no process holds its pid, the one holding it was born at another
    moment, or it has exited. A process this one may not open (another account's, a protected one) is not provably gone: False - so what is
    removed because its owner is gone is never a living process's that cannot be read (running() says False for both)."""
    if not isinstance(p, Proc) or p.born is None:
        return False
    if os.name != "nt":
        try:
            os.kill(int(p.pid), 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        b = _born(p.pid)
        return b is not None and b != p.born
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(p.pid))                    # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 87                          # ERROR_INVALID_PARAMETER: no process holds the pid (a refusal is ERROR_ACCESS_DENIED: alive, unreadable)
    try:
        b = _created(k, h)
        if b is not None and b != p.born:
            return True
        code = wintypes.DWORD()
        return b == p.born and bool(k.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(code))) and code.value != 259   # STILL_ACTIVE: running
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def end(p):
    """The process ended by its own handle, only while it is that process."""
    _end(p)


def _end(p_):
    """End the process read as p_, by its own handle and only while the pid is still that process."""
    if os.name != "nt":
        if alive([p_]):
            try:
                os.kill(p_.pid, 9)
            except OSError:
                pass
        return
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x0001 | 0x1000, False, int(p_.pid))       # PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return
    try:
        if _created(k, h) == p_.born:
            k.TerminateProcess(wintypes.HANDLE(h), 1)
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def kill_tree(p):
    """End the process and every descendant, the root first so it starts no more; a child its descendants started while they were ended is
    read again and ended too. True when none of its tree is alive afterwards."""
    whole = tree(p)
    known, todo = list(whole), list(whole)
    for _ in range(10):
        for p_ in todo:
            _end(p_)
        todo = [c for c in _descendants(_table(), known) if c not in known]
        if not todo:
            break
        known += todo
    for _ in range(50):
        if not alive(known):
            return True
        time.sleep(0.1)
    return not alive(known)


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x00100000, False, pid)                     # SYNCHRONIZE
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, 0) == 0x102               # WAIT_TIMEOUT = still running
    finally:
        k.CloseHandle(h)


def born_at(p):
    """The moment the process was born, in seconds since the epoch, as a clock on the wall reads it (its birth is kept on the system's own clock)."""
    if os.name != "nt":
        return float(p.born)
    return (p.born - 116444736000000000) / 10_000_000


def command(p):
    """THE COMMAND LINE THE PROCESS WAS STARTED WITH, only while it is that process (read through its own handle, its birth checked on it);
    None for anyone else, or where the system will not say (Windows: NtQueryInformationProcess, ProcessCommandLineInformation)."""
    if not isinstance(p, Proc) or p.born is None:
        return None
    if os.name != "nt":
        try:
            with open("/proc/%d/cmdline" % p.pid, "rb") as f:
                raw = f.read()
        except OSError:
            return None
        return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip() if running(p) else None
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(p.pid))                 # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        if _created(k, h) != p.born:
            return None
        q = ctypes.WinDLL("ntdll").NtQueryInformationProcess
        q.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        q.restype = ctypes.c_long
        need = ctypes.c_ulong(0)
        q(wintypes.HANDLE(h), 60, None, 0, ctypes.byref(need))     # 60 = ProcessCommandLineInformation: the size it needs
        buf = ctypes.create_string_buffer(max(need.value, 64))
        if q(wintypes.HANDLE(h), 60, buf, len(buf), ctypes.byref(need)) != 0:
            return None

        class _Text(ctypes.Structure):                            # UNICODE_STRING, its characters in the same buffer
            _fields_ = [("length", ctypes.c_ushort), ("most", ctypes.c_ushort), ("at", ctypes.c_void_p)]
        t = _Text.from_buffer(buf)
        return ctypes.wstring_at(t.at, t.length // 2) if t.at else ""
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def program(p):
    """THE PROGRAM THE PROCESS RUNS: the full path of its image, only while it is that process (read through its own handle, its birth checked
    on it); None for anyone else, or where the system will not say (Windows: QueryFullProcessImageNameW; elsewhere: /proc/<pid>/exe)."""
    if not isinstance(p, Proc) or p.born is None:
        return None
    if os.name != "nt":
        try:
            path = os.readlink("/proc/%d/exe" % p.pid)
        except OSError:
            return None
        return path if running(p) else None
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(p.pid))                 # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        if _created(k, h) != p.born:
            return None
        q = k.QueryFullProcessImageNameW
        q.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        q.restype = wintypes.BOOL
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not q(wintypes.HANDLE(h), 0, buf, ctypes.byref(size)):    # 0: the Win32 path
            return None
        return buf.value or None
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def system_started():
    """WHICH RUN OF THE SYSTEM THIS IS, as a number: the moment it started as its clock said it then, the clock's corrections since taken out
    (Windows: BootTime less BootTimeBias), or the run's own id elsewhere; None where the system does not say."""
    if os.name != "nt":
        try:
            with open("/proc/sys/kernel/random/boot_id") as fh:
                return int(fh.read().strip().replace("-", "")[:15], 16)
        except (OSError, ValueError):
            return None
    got = (ctypes.c_longlong * 6)()                               # SYSTEM_TIMEOFDAY_INFORMATION: BootTime, CurrentTime, TimeZoneBias, TimeZoneId, BootTimeBias, SleepTimeBias
    return int(got[0] - got[4]) if ctypes.WinDLL("ntdll").NtQuerySystemInformation(3, got, ctypes.sizeof(got), None) == 0 else None


def free_memory():
    """WHAT THE MACHINE CAN STILL HOLD, NOW, in bytes: the least of its free physical memory and its free commit (Windows:
    GlobalMemoryStatusEx) - private memory is charged to the commit and wants the physical memory to stand in. Elsewhere: MemAvailable."""
    if os.name != "nt":
        with open("/proc/meminfo") as f:
            return int(next(ln for ln in f if ln.startswith("MemAvailable:")).split()[1]) * 1024
    from ctypes import wintypes

    class _Status(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [(x, ctypes.c_ulonglong) for x in "phys free_phys commit free_commit virt free_virt free_ext".split()]
    st = _Status()
    st.length = ctypes.sizeof(_Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        raise OSError("the machine's memory could not be read (GlobalMemoryStatusEx)")
    return min(st.free_phys, st.free_commit)


def _memory(p_):
    """(private memory now, its peak) of the process read as p_, in bytes, only while the pid is still that process; None otherwise."""
    if os.name != "nt":
        try:
            with open("/proc/%d/status" % p_.pid) as f:
                kb = {ln.split(":")[0]: int(ln.split()[1]) for ln in f if ln.startswith(("VmRSS", "VmHWM"))}
            return kb["VmRSS"] * 1024, kb["VmHWM"] * 1024
        except (OSError, KeyError, ValueError):
            return None
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(x, ctypes.c_size_t) for x in "peak_ws ws peak_paged paged peak_nonpaged nonpaged commit peak_commit private".split()]
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(p_.pid))                 # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        if _created(k, h) != p_.born:
            return None
        c = _Counters()
        c.cb = ctypes.sizeof(_Counters)
        a = ctypes.WinDLL("psapi")
        a.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
        if not a.GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(c), c.cb):
            return None
        return int(c.private), int(c.peak_commit)
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def peak_private(p):
    """The most private memory the process has held, in bytes (its peak commit), only while it is that process; None otherwise."""
    m = _memory(p) if isinstance(p, Proc) else None
    return None if m is None else m[1]


def held(procs_):
    """The private memory those processes [Proc] hold now, in bytes, summed over the ones still running as themselves: held(tree(p)) is what a process holds whole."""
    return sum(m[0] for m in (_memory(p_) for p_ in procs_ if isinstance(p_, Proc)) if m is not None)


def port_owners(port):
    """THE PROCESSES LISTENING ON A TCP PORT ([Proc]), from the OS's own table of listeners (iphlpapi.GetExtendedTcpTable, TCP_TABLE_OWNER_PID_LISTENER), IPv4 and
    IPv6 - the OS chooses which sockets listen, never a state read from text (2026-11-07: since the Windows update of 2026-11-06 this build names a
    listening socket's state wrongly - netstat called 445 FIN_WAIT_1 and 8700 CLOSED and left 0.0.0.0:8770, the live app's, out entirely, so every
    port read as nobody's: the gateway's owner, a straggler on a server's port)."""
    pids = []
    for lp, pid in _listeners(socket.AF_INET, 24, 8, 20) + _listeners(socket.AF_INET6, 56, 20, 52):
        if socket.ntohs(lp & 0xFFFF) == int(port) and pid and pid not in pids:
            pids.append(pid)
    return [p_ for p_ in (of(x) for x in pids) if p_.born is not None]


def listens(p):
    """THE PORTS A PROCESS LISTENS ON ([port], sorted), from the OS's own table of listeners, IPv4 and IPv6 - port_owners read the other way: the
    pid's rows, taken only while the pid is that process (before the read and after it), [] for anyone else."""
    if not running(p):
        return []
    ports = sorted({socket.ntohs(lp & 0xFFFF) for lp, pid in _listeners(socket.AF_INET, 24, 8, 20) + _listeners(socket.AF_INET6, 56, 20, 52) if pid == p.pid})
    return ports if running(p) else []


_LISTENERS = 3                                  # TCP_TABLE_OWNER_PID_LISTENER
_TOO_SMALL = 122                                # ERROR_INSUFFICIENT_BUFFER


def _listeners(af, row, at_port, at_pid):
    """(the local port as the table holds it, the owning pid) of every listening socket of an address family: rows of `row` bytes after the count,
    the port and the pid at their offsets (MIB_TCPROW_OWNER_PID, MIB_TCP6ROW_OWNER_PID). [] where the table cannot be asked."""
    try:
        get = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    except (OSError, AttributeError):
        return []
    size = ctypes.c_ulong(0)
    get(None, ctypes.byref(size), False, af, _LISTENERS, 0)
    for _ in range(3):                          # the table can grow between the ask for its size and the read
        buf = ctypes.create_string_buffer(max(size.value, 4))
        rc = get(buf, ctypes.byref(size), False, af, _LISTENERS, 0)
        if rc == 0:
            n = struct.unpack_from("I", buf, 0)[0]
            return [struct.unpack_from("I", buf, 4 + row * k + at_port) + struct.unpack_from("I", buf, 4 + row * k + at_pid) for k in range(n)]
        if rc != _TOO_SMALL:
            return []
    return []


def head(root):
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        return None


def _selftest():
    from pathlib import Path
    import scratch
    fails = []
    if not running(me()) or running(Proc(0, 1)) or running(heard("x")) or running(Proc(-1, 1)) or running(os.getpid()):
        fails.append("this process runs; 0, a word, a negative and a bare pid do not")
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    cp = of(child.pid)
    child.wait()
    if running(cp):
        fails.append("a process that ended is not running")
    # A PROCESS'S COMMAND LINE IS ITS OWN: read through its handle while it is that process - a child's marker word, this rig's own file; the
    # same pid under another moment, an ended process and a bare pid say none. Its birth on the wall clock is now, for this process.
    held_ = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "the-marker-word"])
    hp = of(held_.pid)
    said_ = command(hp)
    ran_ = program(hp)
    held_.kill(); held_.wait()
    # THE PROGRAM A PROCESS RUNS IS ITS OWN: the full path of its image, read through its handle while it is that process - the child's, this
    # interpreter's own file; the same pid under another moment, an ended process and a bare pid say none
    if not ran_ or os.path.normcase(os.path.realpath(ran_)) != os.path.normcase(os.path.realpath(sys.executable)) or program(hp) is not None \
            or program(Proc(me().pid, me().born + 1)) is not None or program(os.getpid()) is not None or not os.path.isabs(program(me()) or ""):
        fails.append("the program a process runs is its own image, read while it is that process: %r %r %r" % (ran_, sys.executable, program(me())))
    shell = os.environ.get("ComSpec") if os.name == "nt" else "/bin/sh"           # ...and another program's child says that program, not this interpreter
    if shell and os.path.exists(shell):
        other = subprocess.Popen([shell], cwd=os.path.dirname(shell), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # waits on its input: a process of its own
        ran_other = program(of(other.pid))
        other.kill(); other.wait()
        if not ran_other or os.path.normcase(os.path.realpath(ran_other)) != os.path.normcase(os.path.realpath(shell)):
            fails.append("another program's process says that program: %r for %r" % (ran_other, shell))
    if not said_ or "the-marker-word" not in said_ or "procs.py" not in (command(me()) or "") or command(Proc(me().pid, me().born + 1)) is not None \
            or command(hp) is not None or command(os.getpid()) is not None:
        fails.append("a command line is its process's own, read while it is that process: %r %r" % (said_, command(me())))
    if abs(born_at(me()) - time.time()) > 600:
        fails.append("this process was born moments ago on the wall clock: %s" % born_at(me()))
    # A PID ALIVE AGAIN UNDER ANOTHER MOMENT IS NOT "STILL RUNNING": this process's pid with another creation moment is another process -
    # the one a reused pid would be. Broken on purpose (the moment ignored), red. And the moment travels as text and comes back whole.
    mine = me()
    reborn = Proc(mine.pid, mine.born + 1)
    by_pid = lambda p_: _pid_alive(p_.pid)
    if running(reborn) or alive([reborn, mine]) != [mine] or not by_pid(reborn):
        fails.append("a pid alive again under another moment is not still running: %s" % (alive([reborn, mine]),))
    if heard(said(mine)) != mine or heard(str(mine.pid)) is not None or heard("12@x") is not None:
        fails.append("a Proc as text and back; a bare pid heard is no one")
    # THE LANDING'S ONE TRANSITION: a supervisor of the code before names itself bare in its children's environment; read once at the
    # child's start, while that supervisor runs, the pid is bound to it with its moment; said text is heard; anything else is no one
    if starter(said(mine)) != mine or starter(str(mine.pid)) != mine or starter("x") is not None or starter(None) is not None or starter(str(2 ** 22 + 7)) is not None:
        fails.append("the starter: said text heard, a bare pid of a running process bound at once, one no process holds none")
    s = socket.socket()
    s.bind(("127.0.0.1", 0)); s.listen(1)
    port = s.getsockname()[1]
    if os.name == "nt" and port_owners(port) != [me()]:
        fails.append("this process owns the port it listens on: %s" % port_owners(port))
    if os.name == "nt" and (port not in listens(me()) or listens(reborn) or listens(Proc(mine.pid, None))):
        fails.append("a process listens on its port; the same pid under another moment listens on none: %s %s" % (listens(me()), listens(reborn)))
    s.close()
    if os.name == "nt" and port_owners(port):
        fails.append("a port closed has no owner: %s" % port_owners(port))
    if os.name == "nt" and port in listens(me()):
        fails.append("a port closed is listened on by no one: %s" % listens(me()))
    s6 = socket.socket(socket.AF_INET6)
    s6.bind(("::1", 0)); s6.listen(1)
    port6 = s6.getsockname()[1]
    if os.name == "nt" and port_owners(port6) != [me()]:
        fails.append("an IPv6 listener names its owner too: %s" % port_owners(port6))
    s6.close()
    c = socket.socket()
    c.bind(("127.0.0.1", 0))
    if os.name == "nt" and port_owners(c.getsockname()[1]):
        fails.append("a socket bound but not listening has no owner as a listener: %s" % port_owners(c.getsockname()[1]))
    c.close()
    # A PROCESS STOPPED IS STOPPED WHOLE: a process that starts a child that starts its own (the server and its compute children, by hand),
    # read as its tree from the system; ended by kill_tree, none of it is left. Broken on purpose - the root alone ended - the rest runs on.
    nest ="import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; print(1, flush=True); time.sleep(120)']); time.sleep(120)"
    family = lambda: subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r]); time.sleep(120)" % nest], stdout=subprocess.PIPE)
    for broken in (False, True):
        root = family()
        root.stdout.readline()                                    # the grandchild stands: its word comes up the one pipe of them all
        whole = tree(of(root.pid))
        if broken:
            root.kill(); root.wait()
            time.sleep(0.5)
            left = alive(whole)
            if not left:
                fails.append("the root alone ended leaves the rest of its tree running (%s)" % (whole,))
            for p_ in left:
                kill_tree(p_)
        else:
            ended = kill_tree(of(root.pid))
            left = alive(whole)
            if len(whole) < 3 or whole[0].pid != root.pid or not ended or left:
                fails.append("a tree of three, read from the system and ended whole: %s ended %s, left %s" % (whole, ended, left))
    if tree(me())[:1] != [me()] or tree(reborn) != [] or tree(-1) != [] or tree(os.getpid()) != []:
        fails.append("a tree begins at its process; none for another moment, a number or a bare pid")
    # A CHILD IS BORN AFTER ITS PARENT, by construction: a hand table where a dead parent's pid is reused. The root 100 (born 50) has a child
    # 200 (born 60); 300 names 100 as its parent but was born at 10, before the root - another, dead process's child whose pid came back;
    # its own child 400 follows it. A dead root 500 (born 20) whose pid a newer process holds now (born 80): its orphan 600 (born 30, before
    # the holder) is its child; 700 (born 90, after the holder) is the holder's. Broken on purpose - a walk by parent pid alone - takes them.
    def naive(table, roots):
        kids, out, todo, seen = {}, [], list(roots), {r_.pid for r_ in roots}
        for p_, par, b in table:
            kids.setdefault(par, []).append(Proc(p_, b))
        while todo:
            for c in kids.get(todo.pop(0).pid, []):
                if c.pid not in seen:
                    seen.add(c.pid); out.append(c); todo.append(c)
        return out
    hand = [(100, 1, 50), (200, 100, 60), (300, 100, 10), (400, 300, 70), (500, 1, 80), (600, 500, 30), (700, 500, 90)]
    holds = lambda walk: (sorted(c.pid for c in walk(hand, [Proc(100, 50)])) == [200] and sorted(c.pid for c in walk(hand, [Proc(500, 20)])) == [600])
    if not holds(_descendants):
        fails.append("a child is born after its parent: the older 'child' of a reused pid and the holder's own child taken: %s %s" % (_descendants(hand, [Proc(100, 50)]), _descendants(hand, [Proc(500, 20)])))
    if holds(naive):
        fails.append("the rig is blind: a walk by parent pid alone passes it")
    # THE PARENT IS THE SAME LINK READ UPWARD: the root's child names it; the older process naming a reused pid, the orphan whose dead parent's pid
    # a newer process holds, a process under another moment and one not there name no one; the holder's own child names the holder.
    up = [_parent(hand, p_) for p_ in (Proc(200, 60), Proc(300, 10), Proc(600, 30), Proc(700, 90), Proc(200, 61), Proc(999, 5))]
    if up != [Proc(100, 50), None, None, Proc(500, 80), None, None]:
        fails.append("a parent is born no later than its child, and is the process that holds the pid: %s" % (up,))
    mid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    mp = of(mid.pid)
    up = (parent(mp), parent(Proc(mp.pid, mp.born + 1)), parent(mid.pid))
    kill_tree(mp)
    if up != (me(), None, None) or parent(mp) is not None:
        fails.append("this process started its child, and no one's is another moment, a bare pid or one ended: %s" % (up,))
    # ...and on real processes: a parent that starts a child and ends, the child left naming a dead pid - still that parent's child by its
    # birth, and no tree of an unrelated process takes it, nor ends it
    script = ("import os, subprocess, sys; sys.path.insert(0, %r); import procs; "
            "print(os.getpid(), procs._born(os.getpid()), subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid)" % str(Path(__file__).resolve().parent))
    orphan_of = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    a_pid, a_born, kid = (int(x_) for x_ in orphan_of.stdout.readline().split())
    orphan_of.wait()
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(0.3)
    took = [c.pid for c in _descendants(_table(), [Proc(a_pid, a_born)])]
    other_p = of(other.pid)
    kill_tree(other_p)
    still = alive([Proc(kid, _born(kid))])
    if kid not in took or not still or tree(other_p):
        fails.append("a real orphan: its dead parent's child by birth %s (took %s), untouched by another's tree %s" % (kid, took, still))
    for p_ in still:
        kill_tree(p_)
    # THE MACHINE'S MEMORY: a process that held 300 MB and let it go has a peak of at least that and holds less now; a parent whose child
    # holds 200 MB holds it whole (its tree), not alone; the machine's free memory is a number of bytes. Broken on purpose (a tree read as
    # its root), red.
    G = 2 ** 20
    kid_m = subprocess.Popen([sys.executable, "-c", "import sys, time, subprocess; b = bytearray(300 * 2**20); del b; "
                              "c = subprocess.Popen([sys.executable, '-c', 'import time; b = bytearray(200 * 2**20); print(1, flush=True); time.sleep(60)'], stdout=subprocess.PIPE); "
                              "c.stdout.readline(); import os; print(os.getpid(), flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
    km = of(int(kid_m.stdout.readline()))               # the interpreter's own pid: a virtual environment's python.exe is a launcher, its child the interpreter
    whole, alone, peak_k = held(tree(km)), held([km]), peak_private(km)
    free = free_memory()
    if not (peak_k is not None and peak_k >= 300 * G and alone < 100 * G and whole >= 200 * G > alone and isinstance(free, int) and free > 0
            and peak_private(Proc(km.pid, km.born + 1)) is None and held([Proc(km.pid, km.born + 1)]) == 0):
        fails.append("the machine's memory: a peak of 300 MB let go %s, held alone %s, held whole %s, free %s" % (peak_k, alone, whole, free))
    kill_tree(of(kid_m.pid))
    with scratch.block() as d_:                              # a hand checkout: none before it is one, then the commit it is at, and the next
        none_, said_h = head(d_), []
        for k_ in range(2):
            for words in (["init", "-q"], ["-c", "user.name=rig", "-c", "user.email=rig@example.com", "commit", "-q", "--allow-empty", "-m", str(k_)]):
                subprocess.run(["git", *words], cwd=d_, check=True, capture_output=True)
            at_ = [p_ for p_ in Path(d_, ".git", "refs", "heads").iterdir()][0].read_text(encoding="utf-8").strip()
            said_h.append(head(d_) == at_ and len(at_) == 40 and at_)
        if none_ is not None or not all(said_h) or said_h[0] == said_h[1]:
            fails.append("head: the commit a checkout is at, None where there is none: %r %r" % (none_, said_h))
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    import env  # noqa: F401                         # a process started here stands where its starter named it (env.stand_as); a hook importing this module stays where it is
    sys.exit(0 if _selftest() else 1)
