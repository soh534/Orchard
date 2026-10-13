"""THE MACHINE'S PROCESS FACTS, in one place (2026-10-03, the cleanup's I/O step): is a process alive, who listens on a port, which commit
a checkout is at - each had two copies (the gateway's and the server's, the gateway's and the trader's) that differed in the edge cases.

  pid_alive(pid)       True while the process runs (Windows: an OpenProcess + a zero wait - WAIT_TIMEOUT means still running; never
                       os.kill, which TERMINATES on Windows)
  port_owners(port)    the pids LISTENING on a TCP port (netstat), [] when none or netstat cannot be asked
  kill_tree(pid)       the process and every descendant ended (Windows: taskkill /T /F; elsewhere the process group) - a rig or a
                       suite stopped at its timeout leaves no server of its own behind (2026-10-14: the gate's suite, killed at the
                       cap, left its servers in the worktree folder, and the next gate could not make its worktree)
  head(root)           the checkout's HEAD commit, or None where git is not at hand

Run: python procs.py"""
import ctypes
import os
import subprocess
import sys


def kill_tree(pid):
    """End the process and every descendant; True when nothing of it is alive afterwards."""
    import time
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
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
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)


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
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=20)
    except Exception:
        return []
    out = []
    for ln in r.stdout.splitlines():
        f = ln.split()
        if len(f) >= 5 and f[0] == "TCP" and f[1].endswith(":%d" % int(port)) and f[3] == "LISTENING" and f[4].isdigit() and f[4] != "0":
            if int(f[4]) not in out:
                out.append(int(f[4]))
    return out


def head(root):
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        return None


def _selftest():
    import socket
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
    if os.name == "nt" and os.getpid() not in port_owners(port):
        fails.append("this process owns the port it listens on: %s" % port_owners(port))
    s.close()
    h = head(Path(__file__).resolve().parent.parent)
    if not (h is None or (len(h) == 40 and all(c in "0123456789abcdef" for c in h))):
        fails.append("head: a commit id or None: %r" % h)
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
