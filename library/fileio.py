"""THE ONE WAY A FILE IS WRITTEN WHOLE (2026-10-03, the cleanup's I/O step): a temp file beside the destination, then an atomic replace -
a crash mid-write never leaves a half file (the 2026-07-07 watchlist data-loss mode), and two writers never read each other's halves.
On Windows a replace is refused while another process holds the destination open (a reader mid-read, another writer mid-replace) with
PermissionError for milliseconds (2026-09-22: 11 of 24,384 identity-ledger replaces met each other) - it is tried again for up to two
seconds; after that it is a real failure and raises. The temp name carries the process and the thread, so two writers never share one.

  replace(tmp, dest)            the commit
  write_text(path, text)        text, utf-8
  write_json(path, obj, **kw)   JSON (json.dumps keywords pass through)
  write_bytes(path, data)

Run: python fileio.py"""
import json
import os
import sys
import threading
import time
from pathlib import Path


def replace(tmp, dest):
    for attempt in range(20):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.1)


def _tmp(path):
    return path.with_name("%s.%d.%d.tmp" % (path.name, os.getpid(), threading.get_ident()))


def write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp(path)
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    replace(tmp, path)


def write_text(path, text):
    write_bytes(path, text.encode("utf-8"))


def write_json(path, obj, **kw):
    write_text(path, json.dumps(obj, **kw))


ROLL_AT = 5_000_000                                           # bytes: a rolling log keeps one previous file of about this size


def roll(path, limit=ROLL_AT):
    """A ROLLING LOG'S TURN (2026-10-03, one rule for every log - the supervisor's, the trader's, the gateway's Java output): past `limit`
    bytes the file becomes <name>.1 (the previous one replaced) and the next line starts a new one."""
    path = Path(path)
    if path.exists() and path.stat().st_size > limit:
        replace(path, path.with_suffix(path.suffix + ".1"))


def append_line(path, line, limit=ROLL_AT):
    """One line appended to a rolling log (its folder made, the log rolled first when it is full)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    roll(path, limit)
    with open(path, "a", encoding="utf-8", errors="replace") as h:
        h.write(str(line).rstrip("\r\n") + "\n")


def _selftest():
    import tempfile
    fails = []
    d = Path(tempfile.mkdtemp(prefix="orchard-fileio-"))
    p = d / "sub" / "a.json"
    write_json(p, {"x": 1})
    if json.loads(p.read_text(encoding="utf-8")) != {"x": 1}:
        fails.append("a JSON written whole, its folder made")
    write_text(p, "two")
    if p.read_text(encoding="utf-8") != "two" or [x.name for x in p.parent.iterdir()] != ["a.json"]:
        fails.append("rewritten in place, no temp file left")
    held = open(p, "rb")                                       # Windows: a reader holding the file - the replace waits for it, then lands
    t = threading.Timer(0.3, held.close)
    t.start()
    try:
        write_text(p, "three")
    except PermissionError:
        fails.append("a replace refused for a moment is tried again")
    t.join()
    if p.read_text(encoding="utf-8") != "three":
        fails.append("the retried replace landed")
    lg = d / "logs" / "x.log"
    for k in range(30):
        append_line(lg, "line %d" % k, limit=100)
    if not (lg.with_suffix(".log.1").exists() and lg.stat().st_size <= 100 + 10 and lg.read_text(encoding="utf-8").splitlines()[-1] == "line 29"):
        fails.append("a rolling log: past its limit it becomes .1 and the next line starts a new one")
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
