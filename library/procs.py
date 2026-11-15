"""THE MACHINE'S PROCESS FACTS, in one place (2026-10-03, the cleanup's I/O step): is a process alive, who listens on a port, which commit
a checkout is at - each had two copies (the gateway's and the server's, the gateway's and the trader's) that differed in the edge cases.

  pid_alive(pid)       True while the process runs (Windows: an OpenProcess + a zero wait - WAIT_TIMEOUT means still running; never
                       os.kill, which TERMINATES on Windows)
  port_owners(port)    the pids listening on a TCP port (the OS's own table of listeners), [] when none or the table cannot be asked
  tree(pid)            the process and every descendant, read from the system's own table now (Windows: a ToolHelp snapshot;
                       elsewhere: ps) - the process first, [] when it is not running
  kill_tree(pid)       the process and every descendant ended (Windows: taskkill /T /F; elsewhere the process group), True when none
                       of its tree as read before is alive - a rig or a suite stopped at its timeout leaves no server of its own
                       behind (2026-10-14: the gate's suite, killed at the cap, left its servers in the worktree folder, and the next
                       gate could not make its worktree); A PROCESS STOPPED IS STOPPED WHOLE: judged by its whole tree, never its root
  head(root)           the checkout's HEAD commit, or None where git is not at hand

Run: python procs.py"""
import ctypes
import os
import socket
import struct
import subprocess
import sys


def tree(pid):
    """THE PROCESS AND EVERY DESCENDANT, read from the system's own table now -> [pid, ...], the process first; [] when it is not running.
    Read while the process runs, every link is a living parent's, so no pid a dead parent left behind is taken for a child."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return []
    if pid <= 0 or not pid_alive(pid):
        return []
    kids = {}
    for p_, parent in _table():
        kids.setdefault(parent, []).append(p_)
    out, todo = [], [pid]
    while todo:
        p_ = todo.pop(0)
        if p_ in out:
            continue
        out.append(p_)
        todo.extend(k_ for k_ in kids.get(p_, []) if k_ != p_)
    return out


def _table():
    """The system's processes now: [(pid, parent pid)]."""
    if os.name != "nt":
        got = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=30).stdout.split()
        return [(int(got[i]), int(got[i + 1])) for i in range(0, len(got) - 1, 2)]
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
        out = []
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID)))
            ok = k.Process32NextW(snap, ctypes.byref(e))
        return out
    finally:
        k.CloseHandle(snap)


def kill_tree(pid):
    """End the process and every descendant; True when none of its tree, as read before, is alive afterwards."""
    import time
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    whole = tree(pid)
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, timeout=60)
    else:
        try:
            os.killpg(os.getpgid(pid), 9)
        except OSError:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
    for _ in range(50):
        if not any(pid_alive(p_) for p_ in whole):
            return True
        time.sleep(0.1)
    return not any(pid_alive(p_) for p_ in whole)


def pid_alive(pid):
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


def port_owners(port):
    """THE PIDS LISTENING ON A TCP PORT, from the OS's own table of listeners (iphlpapi.GetExtendedTcpTable, TCP_TABLE_OWNER_PID_LISTENER), IPv4 and
    IPv6 - the OS chooses which sockets listen, never a state read from text (2026-11-07: since the Windows update of 2026-11-06 this build names a
    listening socket's state wrongly - netstat called 445 FIN_WAIT_1 and 8700 CLOSED and left 0.0.0.0:8770, answering a person, out entirely, so every
    port read as nobody's: the gateway's owner, a straggler on a server's port)."""
    out = []
    for lp, pid in _listeners(socket.AF_INET, 24, 8, 20) + _listeners(socket.AF_INET6, 56, 20, 52):
        if socket.ntohs(lp & 0xFFFF) == int(port) and pid and pid not in out:
            out.append(pid)
    return out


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
    fails = []
    if not pid_alive(os.getpid()) or pid_alive(0) or pid_alive("x") or pid_alive(-1):
        fails.append("this process is alive; 0, a word and a negative are not")
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    if pid_alive(child.pid):
        fails.append("a process that ended is not alive")
    s = socket.socket()
    s.bind(("127.0.0.1", 0)); s.listen(1)
    port = s.getsockname()[1]
    if os.name == "nt" and port_owners(port) != [os.getpid()]:
        fails.append("this process owns the port it listens on: %s" % port_owners(port))
    s.close()
    if os.name == "nt" and port_owners(port):
        fails.append("a port closed has no owner: %s" % port_owners(port))
    s6 = socket.socket(socket.AF_INET6)
    s6.bind(("::1", 0)); s6.listen(1)
    port6 = s6.getsockname()[1]
    if os.name == "nt" and port_owners(port6) != [os.getpid()]:
        fails.append("an IPv6 listener names its owner too: %s" % port_owners(port6))
    s6.close()
    c = socket.socket()
    c.bind(("127.0.0.1", 0))
    if os.name == "nt" and port_owners(c.getsockname()[1]):
        fails.append("a socket bound but not listening has no owner as a listener: %s" % port_owners(c.getsockname()[1]))
    c.close()
    # A PROCESS STOPPED IS STOPPED WHOLE: a process that starts a child that starts its own (the server and its compute children, by hand),
    # read as its tree from the system; ended by kill_tree, none of it is left. Broken on purpose - the root alone ended - the rest runs on.
    import time
    nest = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)"
    family = lambda: subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r]); time.sleep(120)" % nest])
    for broken in (False, True):
        root = family()
        whole = []
        for _ in range(100):                                      # until the grandchild stands
            whole = tree(root.pid)
            if len(whole) >= 3:
                break
            time.sleep(0.1)
        if broken:
            root.kill(); root.wait()
            time.sleep(0.5)
            left = [p_ for p_ in whole if pid_alive(p_)]
            if not left:
                fails.append("the root alone ended leaves the rest of its tree running (%s)" % whole)
            for p_ in left:
                kill_tree(p_)
        else:
            ended = kill_tree(root.pid)
            left = [p_ for p_ in whole if pid_alive(p_)]
            if len(whole) < 3 or whole[0] != root.pid or not ended or left:
                fails.append("a tree of three, read from the system and ended whole: %s ended %s, left %s" % (whole, ended, left))
    if tree(os.getpid())[:1] != [os.getpid()] or tree(-1) != [] or tree("x") != []:
        fails.append("a tree begins at its process; none for what is not one")
    h = head(Path(__file__).resolve().parent.parent)
    if not (h is None or (len(h) == 40 and all(c in "0123456789abcdef" for c in h))):
        fails.append("head: a commit id or None: %r" % h)
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
