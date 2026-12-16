"""THE CANDLE ARCHIVE (2026-10-08: a candle's size is only a parameter, and nothing downloaded is ever downloaded again for a
format change): every reply Polygon sends for candles of ANY size, kept EXACTLY AS SENT - every page's bytes, every field (the trade
count and whatever else Polygon adds), compressed losslessly - in one append-only pack per (size, scope): `{size}/{scope}.pack` under
paths.ARCHIVE. Two kinds of reply today: the whole market's 1-day candles of one session (scope polygon_fetch.MARKET) and one
security's 1-minute candles over a stretch (scope = the ticker as Polygon names it). A pack is only ever added to: a correction Polygon
makes later is a newer frame beside the old one, and a reader takes the newest frame that held the session settled. Every derived form
(the dataset, the fast form the app reads) is rebuilt from here, on this machine.

WHEN A FACT IS KNOWN: a frame records the stretch asked for and when it was asked. A session is HELD by a frame asked SETTLE_AFTER past its
regular trading's end (the calendar's close, an early one included) - one rule at every size: the day's open, high, low and close are
final then, as are the session's minutes. That is a fact of its own beside the feed's delay (FEED_BEHIND): the closing prints are
reported after the close (the exchanges' closing auctions up to about five minutes later) and reach the feed FEED_BEHIND after that. What comes after - the after-hours candles, the day's growing volume,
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

THE INDEX IS ARRAYS, BOUNDED BY ITS BYTES (2026-10-31, the live worker at 12.6 GB: the refresh's pass reads the index of every
security's minute pack, some 26,000, every five minutes, and each pack's frame headers and its sessions were kept in plain dicts for
the life of the process - 0.42 MB a pack). A pack's index - its whole frames: where each lies, the stretch it asked, when, whether a
confirmation, its trade count, its pages' lengths - is a pure function of the pack's bytes up to the end of its last whole frame
(append-only), kept as arrays (a few dozen bytes a frame); the sessions a pack holds and when each was asked are arrays over the
calendar, worked out again when frames were added. Both are memos bounded by their bytes, sized to hold every pack's index at once
(about 30 KB a pack), so the pass never scans a pack twice and never holds more than its budget. KEPT BESIDE IT, ONE READ (2026-11-01:
a process's first read of a pack parsed every frame's header - 14 ms a pack, 18 s of a cold stack's 38 after every restart): the
index is also one raw file under the machine's derived folder (archive/{size}/{stem}.idx; a rig's archive: {root}~index), its arrays
end to end with the pack's size and moment they describe - read back in one read; the pack not opened while it is that size and
moment, else its frame at the index's last offset checked and the frames after it read; written again whenever frames were added -
never by a frozen instance.

Run: python candles_archive.py (rigs on a temporary archive)."""
import datetime as _dt
import gzip
import json
import os
import struct
import threading
import zlib
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

from memo import Memo

import exchange_time as XT

FEED_SIZE = "1m"                                         # the size of the candles Polygon's feed sends for the session under way
FEED_LEN = XT.size_of(FEED_SIZE)[0] * XT.size_of(FEED_SIZE)[1].length   # its length (nanoseconds): a reply older than this may lack the feed's next candle
import fileio
import paths

MAGIC = b"OCA1"
WHOLE_MARKET = ("1day",)   # the sizes Polygon serves for the whole market in one reply (grouped daily): the archive keeps them so, every security's taken from there
FEED_BEHIND = "15m"        # HOW FAR POLYGON'S FEED TRAILS THE MARKET, as a count and a unit - one fact, measured from the market's own replies: a session's first trades appear in the reply asked this long after its open and in none before, the bulk of its closing prints this long after its close
FEED_DELAY = XT.size_of(FEED_BEHIND)[0] * XT.size_of(FEED_BEHIND)[1].length   # the same fact in nanoseconds: a reply asked at a moment reaches that moment less this; the page says it in words (served with the data status)
SETTLE_AFTER = "30m"       # HOW LONG AFTER ITS CLOSE A SESSION IS HELD (the module's doc): its closing prints reach the feed up to about twenty minutes after the close, measured in the market's replies; later changes come by the re-check of the newest sessions
SETTLED_AFTER = XT.size_of(SETTLE_AFTER)[0] * XT.size_of(SETTLE_AFTER)[1].length   # the same in nanoseconds: a session is settled at its close plus this (settled_at)
_HEAD = struct.Struct("<4sII")
_LOCKS, _LOCKS_GUARD = {}, threading.Lock()      # pack path -> its lock in this process (the pack's FileLock orders the processes): two packs append at once
INDEX_BUDGET = 1024 * 1024 ** 2                  # bytes of the packs' indexes kept in memory, each with what its frames were folded into: every pack's at once, the two together (what main's two memos of 512 MB held)
_SCAN = Memo(budget=INDEX_BUDGET, weigh=lambda ix: ix.nbytes)   # str(path) -> its _Index (memo.py: the request threads share it)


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


class _Index:
    """A PACK'S INDEX (2026-10-31, see the module's doc): its whole frames in the order added, as arrays - where each lies (off, end), the
    stretch it asked (a0, a1: the sessions' ordinals), when (at, epoch seconds as kept), whether a confirmation (same), its trade count (n), its
    check (crc), its pages' lengths (pg, from pg_at[i] to pg_at[i + 1]) - and the bytes it covers (to). And what its frames were folded
    into (fold: the calendar, how many frames, k0, held, asked - _index's), carried by an index made from it with frames added, never by
    one read or begun anew (2026-12-16)."""
    __slots__ = ("to", "off", "end", "a0", "a1", "at", "same", "n", "crc", "pg", "pg_at", "fold")
    FIELDS = ("off", "end", "a0", "a1", "at", "same", "n", "crc", "pg", "pg_at")

    def __init__(self, to, fold=None, **arrays):
        self.to = int(to)
        self.fold = fold
        for f in _Index.FIELDS:
            setattr(self, f, arrays[f])

    @classmethod
    def of(cls, found, to, base=None):
        """`base` (an index) followed by the frames `found` [(header, offset, end)], covering the pack to `to`."""
        o = lambda d: _dt.date.fromisoformat(d).toordinal()
        new = {"off": [f[1] for f in found], "end": [f[2] for f in found], "a0": [o(f[0]["asked"]["from"]) for f in found],
               "a1": [o(f[0]["asked"]["to"]) for f in found], "at": [float(f[0]["asked_at"]) for f in found],
               "same": [bool(f[0].get("same")) for f in found], "n": [int(f[0].get("n") or 0) for f in found], "crc": [int(f[0].get("crc") or 0) for f in found]}
        typ = {"off": np.int64, "end": np.int64, "a0": np.int32, "a1": np.int32, "at": np.float64, "same": bool, "n": np.int64, "crc": np.int64}
        out = {f: np.concatenate([getattr(base, f) if base is not None else np.zeros(0, dtype=typ[f]), np.array(new[f], dtype=typ[f])]) for f in typ}
        lens = [len(f[0].get("pages") or []) for f in found]
        pg_new = np.array([p for f in found for p in (f[0].get("pages") or [])], dtype=np.int64)
        at0 = base.pg_at if base is not None else np.zeros(1, dtype=np.int64)
        out["pg"] = np.concatenate([base.pg if base is not None else np.zeros(0, dtype=np.int64), pg_new])
        out["pg_at"] = np.concatenate([at0, at0[-1] + np.cumsum(np.array(lens, dtype=np.int64))])
        return cls(to, fold=base.fold if base is not None else None, **out)   # the frames added follow base's: its fold is continued over them

    def __len__(self):
        return len(self.off)

    def head(self, i):
        """The frame's header as readers read it: the stretch asked, when, its pages' lengths, its trade count; a confirmation says so."""
        d = lambda x: _dt.date.fromordinal(int(x)).isoformat()
        h = {"asked": {"from": d(self.a0[i]), "to": d(self.a1[i])}, "asked_at": float(self.at[i]), "pages": self.pg[self.pg_at[i]:self.pg_at[i + 1]].tolist(),
             "n": int(self.n[i]), "crc": int(self.crc[i])}
        if self.same[i]:
            h["same"] = True
        return h

    @property
    def nbytes(self):
        return sum(int(getattr(self, f).nbytes) for f in _Index.FIELDS) + (int(self.fold[3].nbytes + self.fold[4].nbytes) if self.fold is not None else 0)


_IDX_MAGIC = b"OCAIDX01"
_IDX_HEAD = struct.Struct("<8sqqqq")                    # magic, the bytes covered, the pack's moment then (ns), frames, pages
_IDX_TYPES = (("off", np.int64), ("end", np.int64), ("a0", np.int32), ("a1", np.int32), ("at", np.float64), ("same", np.bool_), ("n", np.int64), ("crc", np.int64))


def _index_path(path):
    """Where a pack's index is kept: the machine's derived folder for the machine's archive, beside a rig's archive for a rig's."""
    root = path.parent.parent
    base = paths.DERIVED / "archive" if root == paths.ARCHIVE else Path(str(root) + "~index")
    return base / path.parent.name / (path.name[:-5] + ".idx")


def _read_index(path, size, mtime):
    """The index kept for the pack, when it covers no more than the pack holds and, the pack having grown or been written since, the
    pack's frame at its last offset is the one it names; else None."""
    try:
        with fileio.open_read(_index_path(path)) as fh:
            raw = fh.read()
        magic, to, at_mt, nf, npg = _IDX_HEAD.unpack_from(raw, 0)
        if magic != _IDX_MAGIC:
            return None
        pos, arrays = _IDX_HEAD.size, {}
        for f, t in _IDX_TYPES:
            arrays[f] = np.frombuffer(raw, dtype=t, count=nf, offset=pos)
            pos += nf * np.dtype(t).itemsize
        arrays["pg"] = np.frombuffer(raw, dtype=np.int64, count=npg, offset=pos)
        arrays["pg_at"] = np.frombuffer(raw, dtype=np.int64, count=nf + 1, offset=pos + npg * 8)
        ix = _Index(to, **arrays)
    except (OSError, ValueError, struct.error):
        return None
    if ix.to > size:
        return None
    if (size, mtime) != (ix.to, at_mt) and len(ix):                      # the pack grew or was written since: its frame at the last offset must be the one named
        try:
            with fileio.open_read(path) as fh:
                fh.seek(int(ix.off[-1]))
                magic, hl, bl = _HEAD.unpack(fh.read(_HEAD.size))
                head = json.loads(fh.read(hl).decode("utf-8")) if magic == MAGIC else {}
        except (OSError, ValueError, struct.error):
            return None
        if float(head.get("asked_at", -1)) != float(ix.at[-1]) or int(head.get("crc", -1)) != int(ix.crc[-1]) or int(ix.off[-1]) + _HEAD.size + hl + bl != int(ix.end[-1]):
            return None                                                  # another pack under this name: its index is not this one
    return ix


def _write_index(path, ix, mtime):
    """The pack's index written beside the archive, its arrays end to end (a frozen instance writes nothing)."""
    if XT.frozen():
        return
    p = _index_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = fileio.tmp_of(p)
    with open(tmp, "wb") as fh:
        fh.write(_IDX_HEAD.pack(_IDX_MAGIC, ix.to, int(mtime), len(ix), len(ix.pg)))
        for f, t in _IDX_TYPES:
            fh.write(np.ascontiguousarray(getattr(ix, f), dtype=t).tobytes())
        fh.write(np.ascontiguousarray(ix.pg, dtype=np.int64).tobytes())
        fh.write(np.ascontiguousarray(ix.pg_at, dtype=np.int64).tobytes())
    fileio.replace(tmp, p)


def _scan(path):
    """THE PACK'S INDEX (_Index) of its whole frames, in order; a torn tail ends it. Kept in memory and beside the archive (one read); only
    what was added since is read from the pack."""
    k = str(path)
    try:
        st = os.stat(path)
    except OSError:
        return _Index.of([], 0)
    size = st.st_size
    ix = _SCAN.get(k)
    if ix is None or ix.to > size:
        ix = _read_index(path, size, st.st_mtime_ns) or _Index.of([], 0)
    pos, found = ix.to, []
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
                found.append((head, pos, end))
                pos = end
    if found:
        ix = _Index.of(found, pos, ix)
        _write_index(path, ix, st.st_mtime_ns if pos == size else 0)   # the pack's moment named only when the index covers it whole
    _SCAN.put(k, ix)
    return ix


def frames(size, scope, root=None):
    ix = _scan(path_of(size, scope, root))
    return [(ix.head(i), int(ix.off[i])) for i in range(len(ix))]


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


_CAL = {}                                        # id(calendar) -> (the calendar, its sessions' ordinals, the moments each is settled at): one per calendar the process reads


def _sessions(cal):
    """A calendar's sessions as the archive reads them: their names, their ordinals and the moments each is settled at (settled_at), as
    arrays - read once per calendar."""
    hit = _CAL.get(id(cal))
    if hit is None or hit[0] is not cal:
        names = list(cal.dates)
        hit = _CAL[id(cal)] = (cal, names, np.array([_dt.date.fromisoformat(d).toordinal() for d in names], dtype=np.int32),
                               np.array(cal.closes, dtype=np.int64) + SETTLED_AFTER)
    return hit[1], hit[2], hit[3]


def _held_span(cal, a0, a1, at):
    """The calendar indexes [k0, k1) of the sessions a frame holds settled: those of its stretch (ordinals a0..a1) whose data had ended (plus
    the feed's delay) when it was asked (at, epoch seconds)."""
    _names, ords, ready = _sessions(cal)
    k0 = int(np.searchsorted(ords, a0, side="left"))
    return k0, max(k0, min(int(np.searchsorted(ords, a1, side="right")), int(np.searchsorted(ready, int(at) * XT.NS, side="right"))))


def _settled(head, cal):
    """The sessions a frame holds settled: those of its stretch whose data had ended (plus the feed's delay) when it was asked."""
    o = lambda d: _dt.date.fromisoformat(d).toordinal()
    k0, k1 = _held_span(cal, o(head["asked"]["from"]), o(head["asked"]["to"]), head["asked_at"])
    return _sessions(cal)[0][k0:k1]


def in_sessions(results, days, cal=None):
    """THE CANDLES OF EACH TRADING DAY IN A REPLY, BY THE CALENDAR'S ONE RULE (2026-12-15): {session: its candles (as sent, in time order)} for
    each session of `days` - a candle is in the trading day the calendar puts its stamp in (exchange_time.days_of: a session's whole New York
    date), whatever the reply was asked for; a candle stamped in no trading day, or in one not among `days`, is in none. Since 2026-12-06 the
    vendor's reply for one date D begins at 21:00 New York the evening before (the exchanges trade 23 hours a day), so a reply asked for D
    holds candles of another date: a frame asked for one session was handed whole as that session's, which the settled path then cut by the
    candle's date and the feed's laying did not (its reply refused whole for a Sunday evening's candle). THE ONE CHOICE of a session's
    candles from a reply: the archive's reads (read_sessions), the store's laying of them, and the feed's laying of the session under way
    (ingest.live_tail, live_market) all ask this."""
    cal = cal or XT.Calendar.xnys()
    out = {d: [] for d in days}
    if not results:
        return out
    names = _sessions(cal)[0]
    ks = XT.days_of(cal, np.fromiter((int(c["t"]) for c in results), dtype=np.int64, count=len(results)) * 1_000_000).tolist()
    for c, k in zip(results, ks):
        got = out.get(names[k]) if k >= 0 else None
        if got is not None:
            got.append(c)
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
        whole = len(_scan(path)) > 0
        if whole:
            try:
                tail = os.path.getsize(path)
            except OSError:
                tail = 0
            if tail > _scan(path).to:                                # a torn tail from a crash: cut before adding
                with open(path, "r+b") as fh:
                    fh.truncate(_scan(path).to)
                _SCAN.pop(str(path), None)
        elif path.exists() and os.path.getsize(path) > 0:
            with open(path, "r+b") as fh:
                fh.truncate(0)
            _SCAN.pop(str(path), None)
        days = _settled(reply, cal)
        new = days and whole and _same_as_held(size, scope, root, cal, new_results, days)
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


def _same_as_held(size, scope, root, cal, new_results, days):
    """Whether every session `days` of the reply is held and its candles are exactly the held ones."""
    h = held(size, scope, root, cal)
    if any(d not in h for d in days):
        return False
    fr = frames(size, scope, root)
    have = {}
    for i in sorted({h[d] for d in days}):
        mine = [d for d in days if h[d] == i]
        have.update(in_sessions(_results(pages(size, scope, fr[i], root)), mine, cal))
    got = in_sessions(new_results, days, cal)
    return all(have.get(d, []) == got.get(d, []) for d in days)


def settled_at(session, cal=None):
    """The moment (nanoseconds, XT.inst) from which a reply holds a session: its regular trading's end plus SETTLED_AFTER (what
    comes later arrives through the re-check of the newest sessions)."""
    cal = cal or XT.Calendar.xnys()
    return cal.close(session) + SETTLED_AFTER


_FOLDED = ("a0", "a1", "at", "same")             # what the fold reads of each frame: its share depends on these and its place alone


def _fold(k0, hld, ask, a0, a1, at, same, n, cal):
    """(k0, held, asked) with the frames from n on folded onto them - at once over arrays, no step per frame. Each frame holds the
    sessions [lo, hi) of _held_span's rule; a session's held is the largest place of a frame with a body holding it, its asked the
    largest moment of any frame holding it - both maxima, so a frame's share leaves the others' alone. New arrays: the ones given are
    read, never written (a reader may hold them)."""
    _names, ords, ready = _sessions(cal)
    lo = np.searchsorted(ords, a0[n:], side="left")
    hi = np.maximum(lo, np.minimum(np.searchsorted(ords, a1[n:], side="right"), np.searchsorted(ready, at[n:].astype(np.int64) * XT.NS, side="right")))
    some = np.flatnonzero(hi > lo)
    if not len(some):
        return k0, hld, ask
    lo, ln = lo[some], (hi - lo)[some]
    nk0, nk1 = int(lo.min()), int((lo + ln).max())
    if len(hld):
        nk0, nk1 = min(nk0, k0), max(nk1, k0 + len(hld))
    out_h, out_a = np.full(nk1 - nk0, -1, dtype=np.int32), np.zeros(nk1 - nk0, dtype=np.float64)
    out_h[k0 - nk0:k0 - nk0 + len(hld)] = hld
    out_a[k0 - nk0:k0 - nk0 + len(ask)] = ask
    s = np.repeat(lo - nk0 - (np.cumsum(ln) - ln), ln) + np.arange(int(ln.sum()))   # every (session, frame) pair the new frames hold
    place = np.repeat(some + n, ln)
    np.maximum.at(out_a, s, np.repeat(at[some + n], ln))
    body = ~np.repeat(same[some + n], ln)
    np.maximum.at(out_h, s[body], place[body].astype(np.int32))
    return nk0, out_h, out_a


def _index(size, scope, root, cal):
    """(k0, held, asked) of a pack: from calendar index k0 on, each session's newest frame holding it settled (-1: none) and the epoch
    second it was last asked settled (0: never) - arrays (2026-10-08, step 4: a reader asked "what is missing" once per month read). A
    FOLD OF AN APPEND-ONLY LIST (2026-12-16): the pack's index carries what its frames were folded into, and an index made from it with
    frames added carries it on (_Index.of), so only the added frames are folded; an index read or begun anew carries none and is folded
    whole. Kept in the index's memo and weighed there with it."""
    p = path_of(size, scope, root)
    ix = _scan(p)
    n, k0, hld, ask = 0, 0, np.full(0, -1, dtype=np.int32), np.zeros(0, dtype=np.float64)
    if ix.fold is not None and ix.fold[0] is cal:
        n, k0, hld, ask = ix.fold[1:]
    if n == len(ix):
        return k0, hld, ask
    k0, hld, ask = _fold(k0, hld, ask, *(getattr(ix, f) for f in _FOLDED), n, cal)
    ix.fold = (cal, len(ix), k0, hld, ask)             # two threads folding one index give the same; no array is written in place
    if _SCAN.get(str(p)) is ix:
        _SCAN.put(str(p), ix)                          # weighed again with its fold
    return k0, hld, ask


def by_session(size, scope, root=None, cal=None):
    """THE PACK'S SESSIONS BY THE CALENDAR'S TRADING DAYS (2026-11-07: a reach read for every name of a universe at once spent its seconds
    turning these arrays into dates and back): (k0, held, asked) - from calendar index k0 on, each session's newest frame holding it settled
    (-1: none) and the epoch second it was last asked and held settled (0: never). The index's own arrays, kept until frames are added:
    read, never written. held() and asked() are their forms by date."""
    return _index(size, scope, root, cal or XT.Calendar.xnys())


def held(size, scope, root=None, cal=None):
    """{session: index into frames()} - for every session some frame held settled, the newest such frame (a confirmation holds nothing:
    it said the same as the frame already holding). A copy: the caller may keep it."""
    cal = cal or XT.Calendar.xnys()
    k0, hld, _ask = _index(size, scope, root, cal)
    names = _sessions(cal)[0]
    return {names[k0 + j]: int(hld[j]) for j in np.flatnonzero(hld >= 0).tolist()}


def asked(size, scope, root=None, cal=None):
    """{session: the epoch second it was last asked and held settled} - by a frame or a confirmation. A copy."""
    cal = cal or XT.Calendar.xnys()
    k0, _hld, ask = _index(size, scope, root, cal)
    names = _sessions(cal)[0]
    return {names[k0 + j]: float(ask[j]) for j in np.flatnonzero(ask > 0).tolist()}


def market_replies(root=None, cal=None):
    """THE MARKET'S WHOLE REPLIES (2026-11-10: a reader of them names no size - Polygon's whole-market reply is one of its two shapes, its
    grouped session reply, kept here as sent): {session: the epoch second its reply was last asked and held settled}."""
    import polygon_fetch as pf
    return asked("1day", pf.MARKET, root, cal)


def market_entries(session, root=None, cal=None):
    """The tickers the market's whole reply of a session lists - the securities that traded in it, as Polygon names them (a dot, not a dash);
    none when the archive holds no reply of that session."""
    import polygon_fetch as pf
    return {c["T"] for c in read("1day", pf.MARKET, session, session, root, cal)}


def read(size, scope, start, end, root=None, cal=None):
    """The candles of the sessions start..end (ISO dates), chronological - each session's from the newest frame that holds it settled.
    A session no frame holds settled gives nothing (the caller asks for it: held() says what is missing)."""
    cal = cal or XT.Calendar.xnys()
    return read_sessions(size, scope, [d for d in held(size, scope, root, cal) if start <= d <= end], root, cal)


def read_sessions(size, scope, days, root=None, cal=None):
    """The candles of the sessions `days` (ISO dates), chronological - each session's from the newest frame that holds it settled, chosen from
    that frame by the one rule (in_sessions). A session no frame holds settled gives nothing (the caller asks for it: held() says what is missing)."""
    cal = cal or XT.Calendar.xnys()
    hd = held(size, scope, root, cal)
    by_frame = {}
    for d in days:
        if d in hd:
            by_frame.setdefault(hd[d], []).append(d)
    if not by_frame:
        return []
    fr = frames(size, scope, root)
    out = []
    for i, ds in by_frame.items():
        for cs in in_sessions(_results(pages(size, scope, fr[i], root)), ds, cal).values():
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
    import scratch
    import time as _t
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    root = Path(scratch.folder(prefix="orchard-archive-"))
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
    ix_q = _scan(pq)
    off0, end0 = int(ix_q.off[0]), int(ix_q.end[0])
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
    # KEPT BESIDE IT, ONE READ (2026-11-01): a process that never scanned the pack reads its index back in one read, the pack unopened
    # while unchanged; a pack grown since: the frames after the index read; another pack under the name: scanned whole; frozen: none written
    pr = path_of("1minute", "RIG", root)
    want_fr, want_held = [(h["asked_at"], o) for h, o in frames("1minute", "RIG", root)], held("1minute", "RIG", root)
    _SCAN.clear()
    opened = []
    open_was = fileio.open_read

    def counted(p, *a, **k):
        opened.append(str(p))
        return open_was(p, *a, **k)
    fileio.open_read = counted
    try:
        got_fr, got_held = [(h["asked_at"], o) for h, o in frames("1minute", "RIG", root)], held("1minute", "RIG", root)
    finally:
        fileio.open_read = open_was
    chk("KEPT BESIDE IT, ONE READ: a process that never scanned the pack reads its index back - the same frames and sessions, the index file read once, the pack never opened",
        got_fr == want_fr and got_held == want_held and opened == [str(_index_path(pr))], (opened, len(got_fr), got_held))
    add(reply("RIG", d3, d3, [page([bar(d3, "09:31", 12.5)])], after + 400), root)
    n_now = len(frames("1minute", "RIG", root))
    _SCAN.clear()
    chk("...a pack grown since its index was written: the frames after it read, the new one among them", len(frames("1minute", "RIG", root)) == n_now == len(want_fr) + 1
        and held("1minute", "RIG", root)[d3] == n_now - 1)
    ip = _index_path(pr)
    pr.write_bytes(path_of("1minute", "MANY", root).read_bytes())     # another pack under the name (an archive written again)
    _SCAN.clear()
    chk("...another pack under the same name: the index naming another frame set aside, the pack scanned whole", len(frames("1minute", "RIG", root)) == 12)
    was_pin = XT._PINNED
    ip.unlink()
    _SCAN.clear()
    try:
        XT._PINNED = str(int(after * 1000))
        n_frozen = len(frames("1minute", "RIG", root))
    finally:
        XT._PINNED = was_pin
    chk("...a frozen instance reads the pack and writes no index", n_frozen == 12 and not ip.exists())
    # THE INDEX IS ARRAYS, BOUNDED BY ITS BYTES (2026-10-31): a few dozen bytes a frame; the sessions held, arrays over the calendar
    ix_m = _scan(path_of("1minute", "MANY", root))
    k0_m, held_m, asked_m = _index("1minute", "MANY", root, cal)
    chk("THE INDEX IS ARRAYS, BOUNDED BY ITS BYTES: twelve frames in a few dozen bytes each, kept in memory by their bytes; the session they hold an array over the calendar - the twelfth frame holding it, asked last at the twelfth ask",
        0 < ix_m.nbytes < 200 * len(ix_m) and _SCAN.get(str(path_of("1minute", "MANY", root))) is ix_m and len(held_m) == 1 and int(held_m[0]) == 11
        and int(asked_m[0]) == after + 11 and held("1minute", "MANY", root) == {d1: 11}, (ix_m.nbytes, held_m.tolist(), asked_m.tolist()))
    # A PACK'S INDEX IS FOLDED, NOT WALKED AGAIN (2026-12-16): the fold at once, in every two parts, and the walk it replaced give the same
    # three values; an array a reader holds never moves; a pack replaced under its name, of the same length, is folded anew
    def walk(a0, a1, at, same):                               # the walk before the fold, written out: a Python step per frame
        _nm, ords, ready = _sessions(cal)
        lo = np.searchsorted(ords, a0, side="left")
        hi = np.maximum(lo, np.minimum(np.searchsorted(ords, a1, side="right"), np.searchsorted(ready, at.astype(np.int64) * XT.NS, side="right")))
        some = hi > lo
        w0 = int(lo[some].min()) if some.any() else 0
        w1 = int(hi[some].max()) if some.any() else w0
        wh, wa = np.full(w1 - w0, -1, dtype=np.int32), np.zeros(w1 - w0, dtype=np.float64)
        for i in np.flatnonzero(some).tolist():
            if not same[i]:
                wh[int(lo[i]) - w0:int(hi[i]) - w0] = i
            np.maximum(wa[int(lo[i]) - w0:int(hi[i]) - w0], at[i], out=wa[int(lo[i]) - w0:int(hi[i]) - w0])
        return w0, wh, wa

    def same3(x, y):
        return x[0] == y[0] and np.array_equal(x[1], y[1]) and np.array_equal(x[2], y[2])
    o_ = lambda d: _dt.date.fromisoformat(d).toordinal()
    s_ = lambda d: settled_at(d, cal) // XT.NS
    hand = [("2025-03-03", "2025-03-07", s_("2025-03-07") + 60, False),     # a body over a week
            ("2025-03-05", "2025-03-05", s_("2025-03-05") + 900, True),     # a confirmation inside it
            ("2025-03-06", "2025-03-12", s_("2025-03-10") + 5, False),      # overlapping, asked mid-stretch: holds through the 10th only
            ("2025-01-02", "2025-01-10", s_("2025-01-10") + 7, False),      # an older month added late: k0 moves down
            ("2025-03-04", "2025-03-06", s_("2025-03-06") - 3600, False),   # asked before the frame before it (its at is earlier)
            ("2025-03-10", "2025-03-11", s_("2025-03-11") + 99, True),      # a confirmation reaching past what any body holds
            ("2025-03-08", "2025-03-09", s_("2025-03-10") + 1, False),      # a weekend: holds nothing
            ("2025-03-12", "2025-03-12", s_("2025-03-12") - 1, False)]      # asked before the session settled: holds nothing
    h_a0, h_a1 = np.array([o_(h[0]) for h in hand], dtype=np.int32), np.array([o_(h[1]) for h in hand], dtype=np.int32)
    h_at, h_same = np.array([float(h[2]) for h in hand]), np.array([h[3] for h in hand], dtype=bool)
    empty = (0, np.full(0, -1, dtype=np.int32), np.zeros(0, dtype=np.float64))
    whole = _fold(*empty, h_a0, h_a1, h_at, h_same, 0, cal)
    parts = [p for p in range(len(hand) + 1) if not same3(_fold(*_fold(*empty, h_a0[:p], h_a1[:p], h_at[:p], h_same[:p], 0, cal), h_a0, h_a1, h_at, h_same, p, cal), whole)]
    chk("A PACK'S INDEX IS FOLDED, NOT WALKED AGAIN: over bodies, confirmations, overlapping stretches, an older month added late and a frame asked before the one before, the fold at once, the fold in every two parts and the walk give the same (k0, held, asked)",
        same3(whole, walk(h_a0, h_a1, h_at, h_same)) and not parts and whole[0] == cal.index("2025-01-02") and len(set(whole[1].tolist())) > 3, (parts, whole[0], whole[1].tolist()))
    for j, h in enumerate(hand[:4]):
        add({"size": "1minute", "scope": "FOLD", "url": "u", "asked": {"from": h[0], "to": h[1]}, "asked_at": h[2], "got_at": h[2], "pages": [page([bar(h[0] if h[0] in _sessions(cal)[0] else d1, "09:30", 30.0 + j)])]}, root)
    kept = by_session("1minute", "FOLD", root)
    was = (kept[0], kept[1].copy(), kept[2].copy())
    for j, h in enumerate(hand[4:]):
        add({"size": "1minute", "scope": "FOLD", "url": "u", "asked": {"from": h[0], "to": h[1]}, "asked_at": h[2], "got_at": h[2], "pages": [page([bar(h[0] if h[0] in _sessions(cal)[0] else d1, "09:30", 40.0 + j)])]}, root)
    ix_f = _scan(path_of("1minute", "FOLD", root))
    chk("...on a pack: frames added after a read fold onto it, the same as the walk over them all, and the arrays the reader held do not move",
        same3(by_session("1minute", "FOLD", root), walk(ix_f.a0, ix_f.a1, ix_f.at, ix_f.same)) and same3(kept, was) and len(ix_f) == len(hand))
    pf_, pq_ = path_of("1minute", "FOLD", root), path_of("1minute", "FOLD2", root)
    _SCAN.clear()
    ix_f = _scan(pf_)
    by_session("1minute", "FOLD", root)
    held_w = _SCAN._w[str(pf_)]                               # weighed as it stands after the fold, before any read puts it again
    arrays_b = sum(int(getattr(ix_f, f).nbytes) for f in _Index.FIELDS) + int(ix_f.fold[3].nbytes + ix_f.fold[4].nbytes)
    chk("...the index's memo holds what it says: after a fold, the pack's weight is its arrays' bytes, the fold's among them",
        ix_f.fold is not None and ix_f.fold[1] == len(hand) and held_w == ix_f.nbytes == arrays_b, (held_w, ix_f.nbytes, arrays_b))
    for j in range(len(hand)):
        add({"size": "1minute", "scope": "FOLD2", "url": "u", "asked": {"from": d1, "to": d1}, "asked_at": after + j, "got_at": after + j, "pages": [page([])]}, root)
    raw_q2 = pq_.read_bytes()
    pf_.write_bytes(raw_q2)                                   # another pack under the name, as many frames, fewer bytes: what was folded no longer stands
    ix_r = _scan(pf_)
    chk("...a pack replaced by another of the same length is folded anew, never read as the one folded", len(raw_q2) < ix_f.to and len(ix_r) == len(hand) and ix_r is not ix_f
        and same3(by_session("1minute", "FOLD", root), walk(ix_r.a0, ix_r.a1, ix_r.at, ix_r.same)), (len(raw_q2), ix_f.to, len(ix_r), by_session("1minute", "FOLD", root)[1].tolist()))
    frac = after + 0.4293885
    add({"size": "1minute", "scope": "FRAC", "url": "u", "asked": {"from": d1, "to": d1}, "asked_at": frac, "got_at": frac, "pages": [page([bar(d1, "09:30", 1.0)])]}, root)
    chk("...the moment a session was asked kept exactly as the reply says it, its fraction of a second too", asked("1minute", "FRAC", root) == {d1: frac}
        and frames("1minute", "FRAC", root)[0][0]["asked_at"] == frac, asked("1minute", "FRAC", root))
    import re as _re
    page_txt = (Path(__file__).resolve().parent.parent / "app" / "index.html").read_text(encoding="utf-8")
    serve_txt = (Path(__file__).resolve().parent.parent / "app" / "serve.py").read_text(encoding="utf-8")
    _n, _k = _sessions(cal)[1:], cal.index(d3)
    own = _re.findall(r".{30}(?:\d+\s*minutes? behind|\d+-min delayed|FEED_LAG|FEED_TAIL).{10}", page_txt)   # any number of minutes the page would keep for the feed
    chk("THE FEED'S DELAY IS ONE FACT, SAID WHERE IT IS DEFINED: FEED_DELAY is FEED_BEHIND's length, the data status serves it in words and in milliseconds with the settling, the page's words and clock read them, and the page keeps no delay of its own",
        FEED_DELAY == XT.size_of(FEED_BEHIND)[0] * XT.size_of(FEED_BEHIND)[1].length and "feed_behind=XT.words(_arc.FEED_BEHIND), feed_delay_ms=_arc.FEED_DELAY // 1_000_000, settle_ms=_arc.SETTLED_AFTER // 1_000_000" in serve_txt
        and "_dsSeen.feed_behind" in page_txt and "_dsSeen.feed_delay_ms" in page_txt and "_dsSeen.settle_ms" in page_txt and not own, own[:3])
    chk("...AND A SESSION'S SETTLING IS A FACT OF ITS OWN: settled_at and the sessions' moments both its close plus SETTLED_AFTER, SETTLE_AFTER's length",
        settled_at(d3, cal) == cal.close(d3) + SETTLED_AFTER and int(_n[1][_k]) == settled_at(d3, cal) and SETTLED_AFTER == XT.size_of(SETTLE_AFTER)[0] * XT.size_of(SETTLE_AFTER)[1].length,
        (settled_at(d3, cal), int(_n[1][_k])))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
