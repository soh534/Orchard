"""THE CANDLE ARCHIVE (2026-10-08: a candle's size is only a parameter, and nothing downloaded is ever downloaded again for a
format change): every reply Polygon sends for candles of ANY size, kept EXACTLY AS SENT - every page's bytes, every field (the trade
count and whatever else Polygon adds), compressed losslessly - in one append-only pack per (size, scope): `{size}/{scope}.pack` under
paths.ARCHIVE. Two kinds of reply today: the whole market's 1-day candles of one session (scope polygon_fetch.MARKET) and one
security's 1-minute candles over a stretch (scope = the ticker as Polygon names it). A pack is only ever added to: a correction Polygon
makes later is a newer frame beside the old one, and a reader takes the newest frame that held the session settled. Every derived form
(the dataset, the fast form the app reads) is rebuilt from here, on this machine.

WHEN A FACT IS KNOWN: a frame records the stretch asked for and when it was asked. A session is HELD by a frame asked after its regular
trading ended (the calendar's close, an early one included) plus the feed's delay (FEED_DELAY) - one rule at every size: the day's open,
high, low and close are final then, as are the session's minutes. What comes after - the after-hours candles, the day's growing volume,
late prints - reaches the archive through the hourly re-check of the newest sessions (ingest.candle_work's RECENT kind), as the day
store's hourly re-settle did. A session the frame's stretch covers with no candles in it (the name did not trade) is held with none.

ASKED AGAIN (2026-10-08: Polygon revises candles after the fact - AAPL, HCA, KHC's minutes of 2026-09-30 changed days later -
so the data is checked periodically): a reply whose settled sessions say exactly what the archive already holds for them is kept as a
CONFIRMATION - a frame with no body ("same"), only what was asked and when - so the archive knows when each session was last asked
(asked()) without storing the candles twice; a reply that says anything new is a frame.

Frame:  b"OCA1" | uint32 header_len | uint32 body_len | header JSON (utf-8) | body = gzip(page_1 + page_2 + ...)
Header: {"size", "scope", "url", "asked": {"from", "to"}, "asked_at", "got_at", "pages": [byte length of each page], "n", "crc"}
A torn tail (a crash mid-append) fails its length or crc: readers stop before it, the next writer cuts it under the pack's lock.
This module is the format only - no network; the asking is polygon_fetch.candles, what must exist is ingest's.

  add(reply)                 a reply kept (False: the newest frame for the same stretch already says the same)
  frames(size, scope)        [(header, offset)] in the order added
  pages(size, scope, f)      a frame's pages, the bytes as sent
  held(size, scope)          {session: frame index} - the newest frame holding each session settled (confirmations hold nothing)
  asked(size, scope)         {session: when it was last asked settled} - frames and confirmations alike
  read(size, scope, a, b)    the candles of the sessions a..b, each session's from the frame that holds it (Polygon's dicts)
  scopes(size)               the scopes the archive holds for a size

Run: python candles_archive.py (rigs on a temporary archive)."""
import gzip
import json
import os
import struct
import threading
import zlib
from pathlib import Path

import exchange_time as XT

FEED_SIZE = "1m"                                         # the size of the candles Polygon's feed sends for the session under way
FEED_LEN = XT.size_of(FEED_SIZE)[0] * XT.size_of(FEED_SIZE)[1].length   # its length (nanoseconds): a reply older than this may lack the feed's next candle
import fileio
import paths

MAGIC = b"OCA1"
WHOLE_MARKET = ("1day",)   # the sizes Polygon serves for the whole market in one reply (grouped daily): the archive keeps them so, every security's taken from there
FEED_DELAY = 1800 * XT.NS  # thirty minutes: Polygon's feed trails the market (~15 min); a candle exists in the feed this long after its stretch ended
_HEAD = struct.Struct("<4sII")
_LOCKS, _LOCKS_GUARD = {}, threading.Lock()      # pack path -> its lock in this process (the pack's FileLock orders the processes): two packs append at once
_SCAN = {}                                       # str(path) -> (size_bytes, [(header, offset, end)]) - a pack is scanned once, then only what was added


def _root(root):
    return Path(root) if root is not None else paths.ARCHIVE


def stem(scope):
    """A scope's file name without its ending: as Polygon names it, behind a prefix no Windows device name (CON, PRN, AUX, NUL, COM1 ..)
    can take, every lowercase letter marked with "_" before it (2026-10-08: Windows does not tell DDw from DDW - a when-issued ticker and
    a ticker - nor SACHpA, a preferred share, from SACHPA). No ticker has an "_"."""
    if not scope or any(c in scope for c in '\\/:*?"<>|_'):
        raise ValueError("not a scope a file can carry: %r" % scope)
    return "s~" + "".join("_" + c if c.islower() else c for c in scope)


def scope_of(stem_):
    """stem()'s inverse."""
    out, k, rest = [], 0, stem_[2:]
    while k < len(rest):
        if rest[k] == "_":
            out.append(rest[k + 1])
            k += 2
        else:
            out.append(rest[k])
            k += 1
    return "".join(out)


def _name(scope):
    return stem(scope) + ".pack"


def path_of(size, scope, root=None):
    return _root(root) / size / _name(scope)


def _scan(path):
    """[(header, offset, end)] of a pack's whole frames, in order; a torn tail ends the list. Re-reads only what was added since."""
    k = str(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    have = _SCAN.get(k)
    frames = list(have[1]) if have and have[0] <= size else []
    pos = frames[-1][2] if frames else 0
    if pos < size:
        with fileio.open_read(path) as fh:
            while pos + _HEAD.size <= size:
                fh.seek(pos)
                magic, hl, bl = _HEAD.unpack(fh.read(_HEAD.size))
                end = pos + _HEAD.size + hl + bl
                if magic != MAGIC or end > size:
                    break
                try:
                    head = json.loads(fh.read(hl).decode("utf-8"))
                except ValueError:
                    break
                if end == size and zlib.crc32(fh.read(bl)) != head.get("crc"):   # only the last frame can be torn (each was whole when added): its body is checked; every body is checked again when read
                    break
                frames.append((head, pos, end))
                pos = end
    _SCAN[k] = (size, frames)
    return frames


def frames(size, scope, root=None):
    return [(h, off) for h, off, _e in _scan(path_of(size, scope, root))]


def _body(path, off):
    with fileio.open_read(path) as fh:
        fh.seek(off)
        magic, hl, bl = _HEAD.unpack(fh.read(_HEAD.size))
        head = json.loads(fh.read(hl).decode("utf-8"))
        body = fh.read(bl)
    if zlib.crc32(body) != head["crc"]:
        raise ValueError("a damaged frame in %s at %d: its body does not match its check" % (path, off))
    return gzip.decompress(body)


def pages(size, scope, frame, root=None):
    """A frame's pages - (header, offset) from frames() - the bytes exactly as Polygon sent them."""
    head, off = frame
    raw = _body(path_of(size, scope, root), off)
    out, k = [], 0
    for n in head["pages"]:
        out.append(raw[k:k + n])
        k += n
    return out


def _results(pgs):
    out = []
    for b in pgs:
        out += json.loads(b).get("results") or []
    return out


def _settled(head, cal):
    """The sessions a frame holds settled: those of its stretch whose data had ended (plus the feed's delay) when it was asked."""
    import bisect
    asked = int(head["asked_at"]) * XT.NS                 # the header keeps the epoch second it was asked at
    a, b = head["asked"]["from"], head["asked"]["to"]
    return [d for d in cal.dates[bisect.bisect_left(cal.dates, a):bisect.bisect_right(cal.dates, b)] if settled_at(d, cal) <= asked]


def _by_session(results, head, days):
    """{session: its candles (as sent, in order)} for the sessions `days` of a frame - a frame asked for one session holds its candles alone."""
    a = head["asked"]
    if a["from"] == a["to"]:
        return {a["from"]: sorted(results, key=lambda c: (c.get("t", 0), c.get("T", "")))} if a["from"] in days else {}
    out = {d: [] for d in days}
    for c in results:
        d = XT.at_ms(c["t"]).date().isoformat()
        if d in out:
            out[d].append(c)
    for d in out:
        out[d].sort(key=lambda c: (c.get("t", 0), c.get("T", "")))
    return out


def add(reply, root=None, cal=None):
    """KEEP A REPLY (polygon_fetch.candles' shape). Under the pack's lock: a torn tail is cut; then, when every session the reply holds
    settled is already held and its candles are exactly the archive's, a CONFIRMATION is appended (what was asked and when, no body);
    otherwise the frame. Returns whether the reply said anything new (a frame was added)."""
    cal = cal or XT.Calendar.xnys()
    size, scope = reply["size"], reply["scope"]
    path = path_of(size, scope, root)
    raw = b"".join(reply["pages"])
    new_results = _results(reply["pages"])
    body = gzip.compress(raw, 6)                                     # packed before the lock: only the append is one writer at a time
    with _LOCKS_GUARD:
        lk = _LOCKS.setdefault(str(path), threading.RLock())
    with lk, fileio.FileLock(path.with_suffix(".lock")):
        whole = _scan(path)
        if whole:
            try:
                tail = os.path.getsize(path)
            except OSError:
                tail = 0
            if tail > whole[-1][2]:                                  # a torn tail from a crash: cut before adding
                with open(path, "r+b") as fh:
                    fh.truncate(whole[-1][2])
                _SCAN.pop(str(path), None)
                whole = _scan(path)
        elif path.exists() and os.path.getsize(path) > 0:
            with open(path, "r+b") as fh:
                fh.truncate(0)
            _SCAN.pop(str(path), None)
        days = _settled(reply, cal)
        new = days and whole and _same_as_held(size, scope, root, cal, reply, new_results, days)
        head = {"size": size, "scope": scope, "url": reply["url"], "asked": reply["asked"], "asked_at": reply["asked_at"], "got_at": reply["got_at"]}
        if new:
            body = b""
            head.update(same=True, pages=[], n=0)
        else:
            head.update(pages=[len(b) for b in reply["pages"]], n=len(new_results))
        head["crc"] = zlib.crc32(body)
        hb = json.dumps(head, separators=(",", ":")).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "ab") as fh:
            fh.write(_HEAD.pack(MAGIC, len(hb), len(body)) + hb + body)
            fh.flush()
            os.fsync(fh.fileno())
    return not new


def _same_as_held(size, scope, root, cal, reply, new_results, days):
    """Whether every session `days` of the reply is held and its candles are exactly the held ones."""
    h = held(size, scope, root, cal)
    if any(d not in h for d in days):
        return False
    fr = frames(size, scope, root)
    have = {}
    for i in sorted({h[d] for d in days}):
        mine = [d for d in days if h[d] == i]
        have.update(_by_session(_results(pages(size, scope, fr[i], root)), fr[i][0], set(mine)))
    got = _by_session(new_results, reply, set(days))
    return all(have.get(d, []) == got.get(d, []) for d in days)


def settled_at(session, cal=None):
    """The moment (nanoseconds, XT.inst) from which a reply holds a session: its regular trading's end plus the feed's delay (what
    comes later arrives through the re-check of the newest sessions)."""
    cal = cal or XT.Calendar.xnys()
    return cal.close(session) + FEED_DELAY


_INDEX = {}                                             # pack path -> (its frame count, held, asked): a pure function of an append-only file


def _index(size, scope, root, cal):
    """(held, asked) of a pack, worked out again only when frames were added (2026-10-08, step 4: a reader asked "what is missing" once per
    month read, and every frame's sessions were settled again each time - 415,000 settle times in one chart's run)."""
    fr = _scan(path_of(size, scope, root))
    k = str(path_of(size, scope, root))
    hit = _INDEX.get(k)
    if hit is not None and hit[0] == len(fr):
        return hit[1], hit[2]
    hld, ask = {}, {}
    for i, (h, _off, _e) in enumerate(fr):
        for d in _settled(h, cal):
            if not h.get("same"):
                hld[d] = i
            if h["asked_at"] > ask.get(d, -1):
                ask[d] = h["asked_at"]
    _INDEX[k] = (len(fr), hld, ask)
    return hld, ask


def held(size, scope, root=None, cal=None):
    """{session: index into frames()} - for every session some frame held settled, the newest such frame (a confirmation holds nothing:
    it said the same as the frame already holding). A copy: the caller may keep it."""
    return dict(_index(size, scope, root, cal or XT.Calendar.xnys())[0])


def asked(size, scope, root=None, cal=None):
    """{session: the epoch second it was last asked and held settled} - by a frame or a confirmation. A copy."""
    return dict(_index(size, scope, root, cal or XT.Calendar.xnys())[1])


def read(size, scope, start, end, root=None, cal=None):
    """The candles of the sessions start..end (ISO dates), chronological - each session's from the newest frame that holds it settled.
    A session no frame holds settled gives nothing (the caller asks for it: held() says what is missing)."""
    cal = cal or XT.Calendar.xnys()
    h = {d: i for d, i in held(size, scope, root, cal).items() if start <= d <= end}
    if not h:
        return []
    fr = frames(size, scope, root)
    by_frame = {}
    for d, i in h.items():
        by_frame.setdefault(i, set()).add(d)
    out = []
    for i, days in by_frame.items():
        for cs in _by_session(_results(pages(size, scope, fr[i], root)), fr[i][0], days).values():
            out += cs
    out.sort(key=lambda c: (c.get("t", 0), c.get("T", "")))
    return out


def scopes(size, root=None):
    d = _root(root) / size
    if not d.exists():
        return []
    return sorted(scope_of(p.name[:-5]) for p in d.glob("s~*.pack"))


def _selftest():
    """A temporary archive; replies built by hand (no network); the calendar's real sessions."""
    import tempfile
    import time as _t
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    root = Path(tempfile.mkdtemp(prefix="orchard-archive-"))
    cal = XT.Calendar.xnys()
    d1, d2, d3 = "2025-03-03", "2025-03-04", "2025-03-05"

    def ms(day, hhmm):                                        # a wall time of a session's day -> Polygon's epoch ms (the session opens 09:30)
        return XT.et(day, hhmm) // 1_000_000

    def page(cands, nxt=None):
        d = {"ticker": "RIG", "status": "OK", "request_id": "r%d" % len(cands), "resultsCount": len(cands), "results": cands}
        if nxt:
            d["next_url"] = nxt
        return json.dumps(d).encode()

    def bar(day, hhmm, c, v=100.5, n=7):
        return {"t": ms(day, hhmm), "o": c, "h": c + 0.01, "l": c - 0.01, "c": c, "v": v, "vw": c + 0.000001, "n": n, "otc": False}

    def reply(scope, frm, to, pgs, asked_at):
        return {"size": "1minute", "scope": scope, "url": "u/%s/%s" % (frm, to), "asked": {"from": frm, "to": to}, "asked_at": asked_at,
                "got_at": asked_at + 1, "pages": pgs}
    after = settled_at(d3, cal) // XT.NS + 300                # asked (epoch seconds) five minutes after all three sessions had settled
    p1 = page([bar(d1, "09:30", 10.0), bar(d1, "15:59", 10.5)], nxt="next")
    p2 = page([bar(d2, "09:30", 11.0), bar(d3, "09:31", 12.0, v=36371.557158)])
    r1 = reply("RIG", d1, d3, [p1, p2], after)
    chk("a reply is kept", add(r1, root))
    fr = frames("1minute", "RIG", root)
    chk("its pages come back exactly as sent, byte for byte", len(fr) == 1 and pages("1minute", "RIG", fr[0], root) == [p1, p2])
    said = add(reply("RIG", d1, d3, [p1, p2], after + 60), root)
    fr2 = frames("1minute", "RIG", root)
    chk("asked again with the same candles: a confirmation - no body, the candles not stored twice, the session's last ask moved; still read from the first frame",
        said is False and len(fr2) == 2 and fr2[1][0].get("same") is True and fr2[1][0]["pages"] == [] and held("1minute", "RIG", root) == {d1: 0, d2: 0, d3: 0}
        and asked("1minute", "RIG", root)[d2] == after + 60 and pages("1minute", "RIG", fr2[1], root) == [])
    p2b = page([bar(d2, "09:30", 11.0), bar(d3, "09:31", 12.0, v=36371.557158)])
    said2 = add(reply("RIG", d2, d3, [p2b], after + 90), root)
    chk("...asked again over a different stretch, saying the same: a confirmation too (the comparison is session by session)", said2 is False and frames("1minute", "RIG", root)[-1][0].get("same") is True)
    got = read("1minute", "RIG", d1, d3, root)
    chk("read: every candle of the stretch, every field, numbers exact (fractional shares, six-decimal VWAPs)",
        [c["c"] for c in got] == [10.0, 10.5, 11.0, 12.0] and got[3]["v"] == 36371.557158 and got[0]["vw"] == 10.000001 and got[0]["n"] == 7 and got[0]["otc"] is False)
    chk("held: each session of the stretch, by that frame", held("1minute", "RIG", root) == {d1: 0, d2: 0, d3: 0})
    # a correction: Polygon changes d2 later -> a newer frame beside the old; d2 is read from it, d1 / d3 from the frame that still holds them newest
    p3 = page([bar(d2, "09:30", 11.25)])
    chk("a correction is a newer frame, the old one kept", add(reply("RIG", d2, d2, [p3], after + 120), root) and len(frames("1minute", "RIG", root)) == 4 and frames("1minute", "RIG", root)[-1][0].get("same") is None)
    chk("...and the newest frame holding a session is the one read", [c["c"] for c in read("1minute", "RIG", d1, d3, root)] == [10.0, 10.5, 11.25, 12.0]
        and pages("1minute", "RIG", frames("1minute", "RIG", root)[0], root) == [p1, p2])
    # WHEN A FACT IS KNOWN: a frame asked in the middle of d3's session does not hold d3; asked after d3 settled it does
    mid = cal.open(d3) // XT.NS + 7200                        # two hours into the session (epoch seconds)
    add({"size": "1minute", "scope": "MID", "url": "u", "asked": {"from": d2, "to": d3}, "asked_at": mid, "got_at": mid, "pages": [page([bar(d2, "10:00", 5.0), bar(d3, "09:45", 6.0)])]}, root)
    chk("a frame asked mid-session holds the sessions settled before it, never the one under way", held("1minute", "MID", root) == {d2: 0}
        and [c["c"] for c in read("1minute", "MID", d2, d3, root)] == [5.0])
    late = settled_at(d3, cal) // XT.NS
    add({"size": "1minute", "scope": "MID", "url": "u", "asked": {"from": d3, "to": d3}, "asked_at": late, "got_at": late, "pages": [page([bar(d3, "09:45", 6.0), bar(d3, "15:59", 6.5)])]}, root)
    chk("...asked once its data ended plus the feed's delay, it holds it", held("1minute", "MID", root) == {d2: 0, d3: 1}
        and [c["c"] for c in read("1minute", "MID", d2, d3, root)] == [5.0, 6.0, 6.5])
    # a session the stretch covers with no candles is held with none (the name did not trade)
    add(reply("QUIET", d1, d2, [page([bar(d1, "11:00", 3.0)])], after), root)
    chk("a session the reply covers without candles is held, with none", held("1minute", "QUIET", root) == {d1: 0, d2: 0} and len(read("1minute", "QUIET", d2, d2, root)) == 0)
    # a torn tail: readers stop before it; the next writer cuts it
    pk = path_of("1minute", "RIG", root)
    good = os.path.getsize(pk)
    nfr = len(frames("1minute", "RIG", root))
    with open(pk, "ab") as fh:
        fh.write(_HEAD.pack(MAGIC, 50, 10_000) + b"{" * 20)
    _SCAN.clear()
    chk("a torn tail: readers see only the whole frames", len(frames("1minute", "RIG", root)) == nfr and [c["c"] for c in read("1minute", "RIG", d1, d3, root)] == [10.0, 10.5, 11.25, 12.0])
    add(reply("RIG", d1, d1, [page([bar(d1, "09:30", 10.0), bar(d1, "15:59", 10.75)])], after + 300), root)
    chk("...the next writer cuts it and appends a whole frame", len(frames("1minute", "RIG", root)) == nfr + 1 and os.path.getsize(pk) > good
        and [c["c"] for c in read("1minute", "RIG", d1, d1, root)] == [10.0, 10.75])
    # a frame damaged in the middle of a pack (not a torn tail): it is still listed, and reading it says so - never wrong candles
    add(reply("QUIET", d3, d3, [page([bar(d3, "11:00", 3.5)])], after), root)     # a second frame: the damaged one is in the middle
    pq = path_of("1minute", "QUIET", root)
    raw_q = bytearray(pq.read_bytes())
    h0, off0, end0 = _scan(pq)[0]
    raw_q[end0 - 3] ^= 0xFF
    pq.write_bytes(bytes(raw_q))
    _SCAN.clear()
    try:
        pages("1minute", "QUIET", frames("1minute", "QUIET", root)[0], root)
        chk("a damaged frame is said when read", False)
    except ValueError:
        chk("a damaged frame is said when read", len(frames("1minute", "QUIET", root)) == 2)
    # many writers at once (threads here; the FileLock orders processes): every frame whole
    def w(k):
        add({"size": "1minute", "scope": "MANY", "url": "u", "asked": {"from": d1, "to": d1}, "asked_at": after + k, "got_at": after + k,
             "pages": [page([bar(d1, "09:30", 20.0 + k)])]}, root)
    ths = [threading.Thread(target=w, args=(k,)) for k in range(12)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    _SCAN.clear()
    chk("twelve writers at once: twelve whole frames", len(frames("1minute", "MANY", root)) == 12)
    # the whole market's 1-day candles of a session: the same pack, the same rules
    mk = {"size": "1day", "scope": "@market", "url": "g/%s" % d1, "asked": {"from": d1, "to": d1}, "asked_at": after, "got_at": after,
          "pages": [json.dumps({"results": [{"T": "AAA", "t": ms(d1, "00:00"), "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10, "vw": 1.2, "n": 3}]}).encode()]}
    chk("the market's 1-day candles of a session are kept and held by the same rules", add(mk, root) and held("1day", "@market", root) == {d1: 0}
        and scopes("1day", root) == ["@market"] and set(scopes("1minute", root)) == {"RIG", "MID", "QUIET", "MANY"})
    try:
        path_of("1minute", "A/B", root)
        chk("a scope no file can carry is refused", False)
    except ValueError:
        chk("a scope no file can carry is refused", True)
    chk("case kept in a file name Windows reads without case: DDw and DDW, SACHpA and SACHPA are four files; every name read back",
        len({stem(x).lower() for x in ("DDw", "DDW", "SACHpA", "SACHPA")}) == 4 and all(scope_of(stem(x)) == x for x in ("DDw", "DDW", "SACHpA", "BRK.B", "@market")))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
