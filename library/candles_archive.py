"""THE CANDLE ARCHIVE (a candle's size is only a parameter, and nothing downloaded is ever downloaded again for a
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
late prints, the vendor's revisions - reaches the archive by asking the newest sessions again, each once it is DUE AGAIN (due_again;
ingest.candle_work's RECENT kind). A session the frame's stretch covers with no candles in it (the name did not trade) is held with none.

ASKED AGAIN (Polygon revises candles after the fact - AAPL, HCA, KHC's minutes of 2026-09-30 changed days later -
so the data is checked periodically): a reply whose settled sessions say exactly what the archive already holds for them is kept as a
CONFIRMATION - a frame with no body ("same"), only what was asked and when - so the archive knows when each session was last asked
(asked()) without storing the candles twice; a reply that says anything new is a frame.

WHEN A HELD SESSION IS DUE AGAIN (2026-12-29): at a moment by which a change is known to be there, never each time a while has passed (the
newest sessions were asked again every hour, round the clock: nine of ten answers were the same). Two such moments: its trading day's end and the
feed's delay (every candle of the day has reached the feed), and REVISED_BY on every date (the night's revisions are there). Measured in
this archive (304 names, sessions of 2026-09-01..12-28): of the revisions of held sessions 34 % came in the night after the session, between
00:00 and 02:59 New York, 5 % around midnight two days on, 55 % between 00:00 and 01:59 three calendar days on, under 1 % later within ten
days. due_again(now) names each session's latest such moment that has passed; one last asked before it is asked again. Nothing is stored
for it: the calendar says when, the pack says when it was asked - so a second pass asks nothing, and a machine that was off asks once.

Frame:  b"OCA1" | uint32 header_len | uint32 body_len | header JSON (utf-8) | body = gzip(page_1 + page_2 + ...)
Header: {"size", "scope", "url", "asked": {"from", "to"}, "asked_at", "got_at", "pages": [byte length of each page], "n", "crc"}
A torn tail (a crash mid-append) fails its length or crc: readers stop before it, the next writer cuts it under the pack's lock.
This module is the format only - no network; the asking is polygon_fetch.candles, what must exist is ingest's.

  add(reply)                 a reply kept (False: the newest frame for the same stretch already says the same)
  still(size, scope)         a block in which no reply is being added to the pack: every frame it reads is one add finished (on the disk)
  count(size, scope)         how many frames the pack holds, confirmations among them: a frame's PLACE is its number in that order
  extent(size, scope)        (how many frames, the place of the newest holding a session settled): what a file made from the pack compares
  bodies(size, scope)        {place: header} of the frames with a body, as the pack says them
  pages(size, scope, place)  a frame's pages, the bytes as sent (a confirmation has none)
  held(size, scope)          {session: place} - the newest frame holding each session settled (confirmations hold nothing)
  asked(size, scope)         {session: when it was last asked settled} - frames and confirmations alike
  due_again(now)             per session of the calendar, the latest moment by now from which it is worth asking again
  read(size, scope, a, b)    the candles of the sessions a..b, each session's from the frame that holds it (Polygon's dicts)
  scopes(size)               the scopes the archive holds for a size

THE INDEX HOLDS WHAT ITS READERS ASK (2026-12-29). A frame says one of two things: the candles of a stretch (a body), or that a stretch was
asked again at a moment and was the same (a confirmation). A body is looked for by its place; a confirmation is never looked for - what it
says is a moment, and only the newest moment of each session is ever asked. So a pack's index is: where each frame WITH A BODY lies; per
session, the place of the body that holds it and the moment it was last asked, every frame folded in (_fold); how many frames there are;
and how far the pack was read. (Every frame was listed until then: nine of ten were confirmations, the indexes together were twice
INDEX_BUDGET, and the refresh's pass over every pack read nearly every index from the disk again, every pass.) It is a pure function of the
pack's bytes up to the end of its last whole frame and of the calendar's sessions settled by the newest ask among them, which it names
(_calendar_word): under a calendar that says those sessions otherwise the pack is read again. Kept in memory as arrays, bounded by their
bytes, every pack's at once; and for every process after this one, all the packs' of a size in one table of the machine's derived folder (told.py;
paths.archive_index; a rig's archive: {root}~index): no pack is opened while its folder's word of it stands, else its last frame is checked to be
the one named and the frames after it are folded on. (Each pack's index was a file of its own until 2027-01-02: a new process opened 24,812 of
them to learn that nothing had moved, 13 ms each where the virus scanner had not seen them.) Left there by who asks the vendor for what
the packs lack, never by a read (keep). The index is derived: a
pack of which nothing is known is read whole at its first ask, that one pack alone.

Run: python candles_archive.py (rigs on a temporary archive)."""
import contextlib
import datetime as _dt
import gzip
import hashlib
import json
import os
import struct
import threading
import time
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
import told

MAGIC = b"OCA1"
WHOLE_MARKET = ("1day",)   # the sizes Polygon serves for the whole market in one reply (grouped daily): the archive keeps them so, every security's taken from there
FEED_BEHIND = "15m"        # HOW FAR POLYGON'S FEED TRAILS THE MARKET, as a count and a unit - one fact, measured from the market's own replies: a session's first trades appear in the reply asked this long after its open and in none before, the bulk of its closing prints this long after its close
FEED_DELAY = XT.size_of(FEED_BEHIND)[0] * XT.size_of(FEED_BEHIND)[1].length   # the same fact in nanoseconds: a reply asked at a moment reaches that moment less this; the page says it in words (served with the data status)
SETTLE_AFTER = "30m"       # HOW LONG AFTER ITS CLOSE A SESSION IS HELD (the module's doc): its closing prints reach the feed up to about twenty minutes after the close, measured in the market's replies; later changes come by asking again (due_again)
SETTLED_AFTER = XT.size_of(SETTLE_AFTER)[0] * XT.size_of(SETTLE_AFTER)[1].length   # the same in nanoseconds: a session is settled at its close plus this (settled_at)
REVISED_BY = "03:00"       # THE CLOCK TIME IN NEW YORK BY WHICH THE NIGHT'S REVISIONS ARE THERE, on every date (the module's doc: measured, they arrive from midnight to 02:59)
_HEAD = struct.Struct("<4sII")
_LOCKS, _LOCKS_GUARD = {}, threading.Lock()      # pack path -> its lock in this process (the pack's FileLock orders the processes): two packs append at once
INDEX_BUDGET = 1024 * 1024 ** 2                  # bytes of the packs' indexes kept in memory: every pack's at once, with room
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
    """A PACK'S INDEX (see the module's doc): the bytes of the pack it covers (`to`), how many frames lie in them (`frames`), the last of them (`last`:
    where it lies, its check, when it was asked - what tells the pack from another under its name), the newest moment any was asked
    (`newest`) and the calendar's word of the sessions settled by it (`word`); and as arrays: the place and the offset of each frame with a
    body (place, off), and from calendar index `k0` on, each session's newest frame holding it settled (held, -1: none) and the epoch second
    it was last asked settled (asked, 0: never). Its arrays are read, never written: a reader may hold them."""
    __slots__ = ("to", "frames", "last", "newest", "word", "k0", "off", "asked", "place", "held")
    ARRAYS = (("off", np.int64), ("asked", np.float64), ("place", np.int32), ("held", np.int32))

    def __init__(self, to=0, frames=0, last=(0, 0, 0.0), newest=0.0, word=0, k0=0, **arrays):
        self.to, self.frames, self.last, self.newest, self.word, self.k0 = int(to), int(frames), last, float(newest), int(word), int(k0)
        for f, t in _Index.ARRAYS:
            setattr(self, f, arrays[f] if f in arrays else np.zeros(0, dtype=t))

    def with_frames(self, found, to, cal):
        """This index followed by the frames `found` [(header, offset)], covering the pack to `to`: only they are folded."""
        o = lambda d: _dt.date.fromisoformat(d).toordinal()
        heads = [h for h, _off in found]
        a0, a1 = (np.array([o(h["asked"][end]) for h in heads], dtype=np.int32) for end in ("from", "to"))
        at, same = np.array([float(h["asked_at"]) for h in heads]), np.array([bool(h.get("same")) for h in heads], dtype=bool)
        k0, held_, asked_ = _fold(self.k0, self.held, self.asked, a0, a1, at, same, self.frames, cal)
        newest, body = max(self.newest, float(at.max())), np.flatnonzero(~same)
        return _Index(to, self.frames + len(found), (found[-1][1], int(heads[-1]["crc"]), float(at[-1])), newest, _calendar_word(cal, newest), k0, held=held_, asked=asked_,
                      off=np.concatenate([self.off, np.array([off for _h, off in found], dtype=np.int64)[body]]),
                      place=np.concatenate([self.place, (self.frames + body).astype(np.int32)]))

    @property
    def nbytes(self):
        return sum(int(getattr(self, f).nbytes) for f, _t in _Index.ARRAYS)


_IDX_FORM = "<qqqqddqqqq"                       # the bytes covered, frames, the last one's offset, check and ask, the newest ask, the calendar's word, k0, how many bodies, how many sessions


def _packed(ix):
    """A pack's index as bytes: its numbers, then its arrays end to end, compressed."""
    return zlib.compress(struct.pack(_IDX_FORM, ix.to, ix.frames, *ix.last, ix.newest, ix.word, ix.k0, len(ix.off), len(ix.held))
                         + b"".join(np.ascontiguousarray(getattr(ix, f), dtype=t).tobytes() for f, t in _Index.ARRAYS), 1)


def _unpacked(raw):
    """_packed()'s inverse."""
    raw = zlib.decompress(raw)
    to, frames, off, crc, at, newest, word, k0, bodies_, sessions_ = struct.unpack_from(_IDX_FORM, raw, 0)
    pos, arrays = struct.calcsize(_IDX_FORM), {}
    for (f, t), n in zip(_Index.ARRAYS, (bodies_, sessions_, bodies_, sessions_)):
        arrays[f] = np.frombuffer(raw, dtype=t, count=n, offset=pos)
        pos += arrays[f].nbytes
    return _Index(to, frames, (off, crc, at), newest, word, k0, **arrays)


_TOLD = {}                                       # str(a size's folder of packs) -> what is known of them (told.Told), this process's one table of it


def _told(folder):
    """WHAT IS KNOWN OF THE PACKS OF A FOLDER, by this process and by those before it (told.py): each one's index, under its folder's word of it,
    in one table a size: in the machine's derived folder for the machine's archive, beside a rig's archive for a rig's."""
    t = _TOLD.get(str(folder))
    if t is None:
        import kept                                      # the one identity of code; imported here - it stands above this layer
        home = paths.archive_index() if folder.parent == paths.ARCHIVE else Path(str(folder.parent) + "~index")
        t = _TOLD.setdefault(str(folder), told.Told(home, folder.name, folder, kept.code_id(_scan, _read_on, _head_at, _is_of, _packed, _unpacked, _Index, _fold, _held_span, _sessions, _calendar_word), _packed, _unpacked))   # one, whichever thread is first
    return t


def keep(root=None):
    """WHAT THIS PROCESS LEARNED OF THE ARCHIVE'S PACKS, LEFT FOR THE NEXT (told.Told.keep): by who looks for what the packs
    lack and asks the vendor for it (ingest.sync_candles), never by a read, nor by a frozen instance."""
    if not XT.frozen():
        for folder, t in list(_TOLD.items()):
            if Path(folder).parent == _root(root):
                t.keep()


def _is_of(path, ix):
    """WHETHER AN INDEX IS OF THE PACK THERE, asked of the pack itself: the last frame it covers is the one it names."""
    try:
        head, end = _head_at(path, ix.last[0])
    except (OSError, ValueError, struct.error):
        return False
    return float(head.get("asked_at", -1)) == ix.last[2] and int(head.get("crc", -1)) == ix.last[1] and end == ix.to


def _scan(path, cal=None):
    """THE PACK'S INDEX (_Index) of its whole frames, over the calendar `cal`; a torn tail ends it. Kept in memory, and among what is known of the
    packs (_told) under the disk's word of it: the pack is not opened while that stands (fileio.under_word). Under another word (it grew, or the
    system was started again) what was known is checked against its last frame, and only what was added since is read."""
    cal = cal or XT.Calendar.xnys()
    k = str(path)
    try:
        st = os.stat(path)
    except OSError:
        return _Index()
    size, word = st.st_size, (st.st_mtime_ns, st.st_size)
    stands = lambda x: x is not None and x.to <= size and (not x.frames or x.word == _calendar_word(cal, x.newest))   # folded over the sessions this calendar says
    ix, known = _SCAN.get(k), _told(path.parent)
    if stands(ix) and ix.to == size:
        return ix

    def read():
        if stands(ix):
            return _read_on(path, size, ix, cal)
        was = known.was(path.name)
        return _read_on(path, size, was if stands(was) and _is_of(path, was) else _Index(), cal)
    got = fileio.under_word(known, path.name, word, read)
    if not stands(got):                                   # kept over another calendar: the pack did not move, what its sessions are did
        known.drop(path.name)
        got = fileio.under_word(known, path.name, word, read)
    _SCAN.put(k, got)
    return got


def _read_on(path, size, ix, cal):
    """The index `ix` followed by the whole frames the pack holds past it, taken in one read: a pack holds some thousand frames, most of them
    a few hundred bytes, so a read a frame is what a pack never read would cost."""
    start, found = ix.to, []
    if start >= size:
        return ix
    with fileio.open_read(path) as fh:
        fh.seek(start)
        raw = fh.read(size - start)
    pos = 0
    while pos + _HEAD.size <= len(raw):
        magic, hl, bl = _HEAD.unpack_from(raw, pos)
        body, end = pos + _HEAD.size + hl, pos + _HEAD.size + hl + bl
        if magic != MAGIC or end > len(raw):
            break
        try:
            head = json.loads(raw[pos + _HEAD.size:body].decode("utf-8"))
        except ValueError:
            break
        if end == len(raw) and zlib.crc32(raw[body:end]) != head.get("crc"):   # only the last frame can be torn (each was whole when added): its body is checked; every body is checked again when read
            break
        found.append((head, start + pos))
        pos = end
    return ix.with_frames(found, start + pos, cal) if found else ix


def _head_at(path, off):
    """(the header of the pack's frame at `off`, where the frame ends)."""
    with fileio.open_read(path) as fh:
        fh.seek(off)
        magic, hl, bl = _HEAD.unpack(fh.read(_HEAD.size))
        if magic != MAGIC:
            raise ValueError("no frame in %s at %d" % (path, off))
        return json.loads(fh.read(hl).decode("utf-8")), off + _HEAD.size + hl + bl


@contextlib.contextmanager
def still(size, scope, root=None):
    """A BLOCK IN WHICH NO REPLY IS BEING ADDED TO THE PACK, by any thread or process: the pack's one lock. add writes a frame, then has the
    disk keep it (fsync), inside it; so what is read inside it are frames add finished, which no power cut takes back. A writer that counts
    frames in a file of its own (candle_store) counts them in here; a reader that keeps nothing needs no lock."""
    path = path_of(size, scope, root)
    with _LOCKS_GUARD:
        lk = _LOCKS.setdefault(str(path), threading.RLock())
    with lk, fileio.FileLock(path.with_suffix(".lock")):
        yield


def count(size, scope, root=None):
    """How many frames the pack holds, confirmations among them."""
    return _scan(path_of(size, scope, root)).frames


def extent(size, scope, root=None):
    """HOW FAR THE PACK REACHES: (how many frames it holds, the place of the newest that holds a session settled; -1: none). A confirmation
    moves the first alone; a frame that brings a session anything new moves both."""
    ix = _scan(path_of(size, scope, root))
    return ix.frames, int(ix.held.max()) if len(ix.held) else -1


def bodies(size, scope, root=None):
    """{place: header} of the frames with a body, in the order added, each header as the pack says it."""
    path = path_of(size, scope, root)
    ix = _scan(path)
    return {int(i): _head_at(path, int(off))[0] for i, off in zip(ix.place, ix.off)}


def pages(size, scope, place, root=None):
    """The pages of the frame at `place` (held()'s word for it), the bytes exactly as Polygon sent them; none for a confirmation."""
    path = path_of(size, scope, root)
    ix = _scan(path)
    if not 0 <= place < ix.frames:
        raise IndexError("%s holds %d frames: none at place %d" % (path, ix.frames, place))
    j = int(np.searchsorted(ix.place, place))
    if j == len(ix.place) or ix.place[j] != place:
        return []
    off = int(ix.off[j])
    with fileio.open_read(path) as fh:
        fh.seek(off)
        _magic, hl, bl = _HEAD.unpack(fh.read(_HEAD.size))
        head = json.loads(fh.read(hl).decode("utf-8"))
        body = fh.read(bl)
    if zlib.crc32(body) != head["crc"]:
        raise ValueError("a damaged frame in %s at %d: its body does not match its check" % (path, off))
    raw = gzip.decompress(body)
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


_WORDS = {}                                      # (id(calendar), how many of its first sessions) -> (the calendar, its word for them)


def _calendar_word(cal, at):
    """THE CALENDAR'S WORD FOR THE SESSIONS AN INDEX WAS FOLDED OVER: a number made of the sessions settled by the moment `at` (epoch seconds),
    each by its date and the moment it is settled. No frame asked by then holds a later session, so the same word means the same fold."""
    _names, ords, ready = _sessions(cal)
    k = int(np.searchsorted(ready, int(at) * XT.NS, side="right"))
    hit = _WORDS.get((id(cal), k))
    if hit is None or hit[0] is not cal:
        hit = _WORDS[(id(cal), k)] = (cal, int.from_bytes(hashlib.sha256(ords[:k].tobytes() + ready[:k].tobytes()).digest()[:8], "little", signed=True))
    return hit[1]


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
    with still(size, scope, root):
        ix = _scan(path, cal)
        if path.exists() and os.path.getsize(path) > ix.to:          # a torn tail from a crash: cut before adding, where the last whole frame ends
            with open(path, "r+b") as fh:
                fh.truncate(ix.to)
        days = _settled(reply, cal)
        new = days and ix.frames and _same_as_held(size, scope, root, cal, new_results, days)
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
    have = {}
    for i in sorted({h[d] for d in days}):
        mine = [d for d in days if h[d] == i]
        have.update(in_sessions(_results(pages(size, scope, i, root)), mine, cal))
    got = in_sessions(new_results, days, cal)
    return all(have.get(d, []) == got.get(d, []) for d in days)


def settled_at(session, cal=None):
    """The moment (nanoseconds, XT.inst) from which a reply holds a session: its regular trading's end plus SETTLED_AFTER (what
    comes later arrives by asking again: due_again)."""
    cal = cal or XT.Calendar.xnys()
    return cal.close(session) + SETTLED_AFTER


def settled_by(t, cal=None):
    """How many of the calendar's sessions, from its first, are settled by the moment t (nanoseconds): settled_at's rule for all at once."""
    return int(np.searchsorted(_sessions(cal or XT.Calendar.xnys())[2], int(t), side="right"))


def revised_by(now):
    """The latest moment not after `now` (nanoseconds) at which a night's revisions are there: REVISED_BY on New York's own clock."""
    date = XT.moment(int(now)).date()
    at = XT.et(date.isoformat(), REVISED_BY)
    if at > int(now):
        at = XT.et((date - _dt.timedelta(days=1)).isoformat(), REVISED_BY)
    return at


def due_again(now, cal=None):
    """THE MOMENT EACH SESSION IS DUE AGAIN, as of the moment `now` (nanoseconds; an array over the calendar's sessions): the latest passed
    of its trading day's end plus the feed's delay and the night's revisions (revised_by). A held session last asked before it is asked again."""
    whole = XT.day_parts(cal or XT.Calendar.xnys())[3] + FEED_DELAY       # from here a reply reaches the day's end
    night = revised_by(now)
    return np.where(whole <= int(now), np.maximum(whole, night), night)


def _fold(k0, hld, ask, a0, a1, at, same, n, cal):
    """(k0, held, asked) with added frames folded onto them, the first of them at place n: each by the stretch it asked (a0, a1: ordinals), when
    (at) and whether it is a confirmation (same) - at once over arrays, no step per frame. Each frame holds the
    sessions [lo, hi) of _held_span's rule; a session's held is the largest place of a frame with a body holding it, its asked the
    largest moment of any frame holding it - both maxima, so a frame's share leaves the others' alone. New arrays: the ones given are
    read, never written (a reader may hold them)."""
    _names, ords, ready = _sessions(cal)
    lo = np.searchsorted(ords, a0, side="left")
    hi = np.maximum(lo, np.minimum(np.searchsorted(ords, a1, side="right"), np.searchsorted(ready, at.astype(np.int64) * XT.NS, side="right")))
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
    np.maximum.at(out_a, s, np.repeat(at[some], ln))
    body = ~np.repeat(same[some], ln)
    np.maximum.at(out_h, s[body], place[body].astype(np.int32))
    return nk0, out_h, out_a


def by_session(size, scope, root=None, cal=None):
    """THE PACK'S SESSIONS BY THE CALENDAR'S TRADING DAYS (2026-11-07: a reach read for every name of a universe at once spent its seconds
    turning these arrays into dates and back): (k0, held, asked) - from calendar index k0 on, each session's newest frame holding it settled
    (-1: none) and the epoch second it was last asked and held settled (0: never). The index's own arrays, kept until frames are added:
    read, never written. held() and asked() are their forms by date."""
    ix = _scan(path_of(size, scope, root), cal)
    return ix.k0, ix.held, ix.asked


def held(size, scope, root=None, cal=None):
    """{session: the frame's place in the pack} - for every session some frame held settled, the newest such frame (a confirmation holds nothing:
    it said the same as the frame already holding). A copy: the caller may keep it."""
    cal = cal or XT.Calendar.xnys()
    k0, hld, _ask = by_session(size, scope, root, cal)
    names = _sessions(cal)[0]
    return {names[k0 + j]: int(hld[j]) for j in np.flatnonzero(hld >= 0).tolist()}


def asked(size, scope, root=None, cal=None):
    """{session: the epoch second it was last asked and held settled} - by a frame or a confirmation. A copy."""
    cal = cal or XT.Calendar.xnys()
    k0, _hld, ask = by_session(size, scope, root, cal)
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


def read_sessions(size, scope, days, root=None, cal=None, places=None):
    """The candles of the sessions `days` (ISO dates), chronological - each session's from the newest frame that holds it settled, chosen from
    that frame by the one rule (in_sessions). A session no frame holds settled gives nothing (the caller asks for it: held() says what is missing).
    `places`: held()'s word as the caller took it (inside still()), so what is read are the frames it counted, whatever is added since."""
    cal = cal or XT.Calendar.xnys()
    hd = held(size, scope, root, cal) if places is None else places
    by_frame = {}
    for d in days:
        if d in hd:
            by_frame.setdefault(hd[d], []).append(d)
    out = []
    for i, ds in by_frame.items():
        for cs in in_sessions(_results(pages(size, scope, i, root)), ds, cal).values():
            out += cs
    out.sort(key=lambda c: (c.get("t", 0), c.get("T", "")))
    return out


def scopes(size, root=None):
    d = _root(root) / size
    if not d.exists():
        return []
    return sorted(scope_of(p.name[:-5]) for p in d.glob("s~*.pack"))


def _told_selftest(chk):
    """WHAT FILES SAID, LEFT FOR THE NEXT PROCESS (told.py), on hand tables and on hand packs: when a word is believed, and what a table costs."""
    import scratch
    import subprocess
    import sys
    d = Path(scratch.folder(prefix="orchard-told-"))
    T = lambda of="files", code="c": told.Told(d, "t", d / of, code, bytes, bytes)
    says = lambda t_, name, word: (t_.was(name), word is not None and (t_.get(name) or (None,))[0] == word)   # what it said, and whether it is believed under `word`
    w = lambda k: (1_000_000_000 * k, 10 + k)
    one = T()
    for k in range(3):
        one["f%d" % k] = w(k), b"v%d" % k
    early = says(T(), "f0", w(0))
    one.keep()
    chk("WHAT A FILE SAID IS KNOWN UNDER ITS FOLDER'S WORD OF IT, AND TO THE NEXT PROCESS ONCE KEPT: another moment, another length or no file is not sure",
        early == (None, False) and [says(T(), "f0", x) for x in (w(0), (w(0)[0] + 1, 10), (w(0)[0], 11), None)] == [(b"v0", True)] + [(b"v0", False)] * 3 and says(T(), "no", w(0)) == (None, False))
    T("bare").keep()
    chk("...a process that learned nothing leaves no table", not T("bare").path.exists())
    chk("...a table of another folder, or of what other code read, is another table: nothing known, and this one untouched by it", says(T("other"), "f0", w(0)) == says(T(code="d"), "f0", w(0)) == (None, False) and len({T("other").path, T(code="d").path, one.path}) == 3)
    run_was = told.procs.system_started
    try:
        told.procs.system_started = lambda: 1
        before = says(T(), "f0", w(0))
        told.procs.system_started = lambda: None
        mute = T()
        mute["m"] = w(7), b"m"
        mute.keep()
        none_ = [says(T(), n, x) for n, x in (("f0", w(0)), ("m", w(7)))] + [says(mute, "m", w(7))]
    finally:
        told.procs.system_started = run_was
    chk("...a word noted in another run of the system is no word now, and where the system does not say its run none is, one noted there among them", before == (b"v0", False) and none_ == [(b"v0", False), (b"m", False), (b"m", False)] and says(T(), "m", w(7)) == (b"m", False), (before, none_))
    chk("...the system's run is one number, the same in another process", run_was() is not None and subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import procs; print(procs.system_started())" % str(Path(__file__).resolve().parent)], capture_output=True, text=True).stdout.split() == [str(run_was())])
    # ONLY EVER ADDED TO
    size, two, reads, read_was = lambda: one.path.stat().st_size, T(), [], fileio.open_read
    says(two, "f0", w(0))
    s0 = size()
    one["f1"] = w(1), b"v1"
    one.keep()
    s1 = size()
    one["f1"] = w(9), b"new"
    one.keep()
    s2 = size()
    chk("A TABLE COSTS WHAT MOVED: nothing learned writes nothing, one file's word one record at its end", s1 == s0 and s2 - s1 == len(told._record("f1", w(9), one.run, b"new")), (s0, s1, s2))

    def counted(p_, *a):
        reads.append(str(p_))
        return read_was(p_, *a)
    fileio.open_read = counted
    try:
        met = [says(two, "f0", w(0)), says(two, "f1", w(9)), says(two, "f1", w(9)), says(two, "f1", w(1))]
    finally:
        fileio.open_read = read_was
    raw = one.path.read_bytes()
    two["mine"] = w(6), b"mine"
    two.keep()
    chk("...read once by a process, at its first ask; what others added since it meets when it keeps, the newest of a name the one that counts", met == [(b"v0", True), (b"v1", False), (b"v1", False), (b"v1", True)] and reads == [] and says(two, "f1", w(9)) == (b"new", True) and says(T(), "mine", w(6)) == (b"mine", True), (met, reads))
    last = len(told._record("f1", w(9), one.run, b"new"))
    torn = {}
    for what, b in {"cut short": raw[:-3], "its last bytes other ones": raw[:-3] + b"???", "zeros after it": raw[:-last] + bytes(last)}.items():
        one.path.write_bytes(b)
        t_ = T()
        was = says(t_, "f1", w(9)), says(t_, "f1", w(1)), says(t_, "f2", w(2))
        t_["f5"] = w(5), b"v5"
        t_.keep()
        torn[what] = (was == ((b"v1", False), (b"v1", True), (b"v2", True)) and says(T(), "f5", w(5)) == (b"v5", True) and says(T(), "f2", w(2)) == (b"v2", True), was)
    chk("...a record not whole ends the table: what it said is not known, what stands before it is, and what is kept next is read", all(x[0] for x in torn.values()), torn)
    one.path.write_bytes(b"no table at all" * 9)
    t_ = T()
    reads.clear()
    fileio.open_read = counted
    try:
        was = [says(t_, "f%d" % k, w(k)) for k in range(3)][0]
    finally:
        fileio.open_read = read_was
    chk("...and is read once, not at every ask", len(reads) == 1, reads)
    t_["f0"] = w(0), b"v0"
    t_.keep()
    chk("...a file that is no table is nothing known, and is one after the next keeping", was == (None, False) and says(T(), "f0", w(0)) == (b"v0", True))
    a_, b_ = T(), T()
    for t_, n in ((a_, "a"), (b_, "b")):
        t_[n] = w(3), n.encode()
    a_.keep(), b_.keep()
    c_, which = T(), one.path.stat().st_ino
    says(c_, "a", w(3))
    a_["a2"] = w(4), b"a2"
    spare, told.SPARE = told.SPARE, -(1 << 40)                 # one of them writes it whole again
    a_.keep()
    told.SPARE = spare
    anew = one.path.stat().st_ino
    for t_, n in ((b_, "b2"), (c_, "c2"), (a_, "a3")):
        t_[n] = w(4), n.encode()
        t_.keep()
    chk("...one of them having written it whole again, the others add to it and do not write it whole in their turn", which != anew == one.path.stat().st_ino and [says(T(), n, w(4)) for n in ("a2", "b2", "c2", "a3")] == [(n.encode(), True) for n in ("a2", "b2", "c2", "a3")])
    chk("...two processes keep what each learned: both are known", [says(T(), n, w(3)) for n in "ab"] == [(b"a", True), (b"b", True)] and says(a_, "b", w(3)) == (b"b", True))
    old, spare = T("gone").path, told.SPARE
    old.write_bytes(b"x")
    os.utime(old, (0, 0))
    lately = T("lately").path
    lately.write_bytes(b"x")
    try:
        told.SPARE, most = 200, 0
        for k in range(40):
            a_["a"] = w(3 + k), b"%d" % k
            a_.keep()
            most = max(most, size())
    finally:
        told.SPARE = spare
    fresh = T()
    says(fresh, "a", w(42))
    b_["b3"] = w(5), b"b3"
    b_.keep()
    chk("...once more than half of it is records a newer one took the place of it is written again whole: never past twice what counts and the spare", size() <= most <= 2 * sum(e[3] for e in fresh._known.values()) + 200, most)
    chk("...every name still known, to a process that read the file before too; a table no program has written for a month went with it, a later one stays", [says(t_, n, x) for t_ in (fresh, b_) for n, x in (("a", w(42)), ("b", w(3)), ("f0", w(0)))] == [(b"39", True), (b"b", True), (b"v0", True)] * 2 and not old.exists() and lately.exists())
    one.path.unlink()
    b_["z"] = w(4), b"z"
    b_.keep()
    chk("...a table taken away is left again whole by a process that knew it", says(T(), "f0", w(0)) == (b"v0", True) and says(T(), "z", w(4)) == (b"z", True))
    # THE PACKS: each way one moves while no process watches, met by one just born
    root = d / "archive"
    cal = XT.Calendar.xnys()
    day, later = "2025-03-03", "2025-03-04"
    at = settled_at(later, cal) // XT.NS + 60
    rep = lambda scope, c, t, day_=day: {"size": "1minute", "scope": scope, "url": "u", "asked": {"from": day_, "to": day_}, "asked_at": t, "got_at": t,
                                         "pages": [json.dumps({"results": [{"t": XT.et(day_, "09:30") // 1_000_000, "c": c}]}).encode()]}
    names = ["A", "B", "C"]
    for n in names:
        add(rep(n, 1.5, at), root)
        add(rep(n, 2.5, at + 1), root)
    P = {n: path_of("1minute", n, root) for n in names}

    def aged():
        for p_ in P.values():
            st_ = os.stat(p_)
            os.utime(p_, ns=(st_.st_atime_ns, st_.st_mtime_ns - 10 * fileio.TICK))

    taken = {}                                                 # name -> the bytes read of its pack by the last looked()

    def looked():
        """A process just born looks at every pack and keeps what it learned: (what it says of each, the packs it opened)."""
        _SCAN.clear(), _TOLD.clear(), taken.clear()
        opened_ = []

        def counted_(p_, *a):
            opened_.append(Path(p_))
            fh, name = read_was(p_, *a), scope_of(Path(p_).stem)

            class Counted:
                __enter__, __exit__, seek = lambda self: self, lambda self, *_: fh.close(), lambda self, *at_: fh.seek(*at_)

                def read(self, *n):
                    b_ = fh.read(*n)
                    taken[name] = taken.get(name, 0) + len(b_)
                    return b_
            return Counted()
        fileio.open_read = counted_
        try:
            out = {n: (count("1minute", n, root), held("1minute", n, root), asked("1minute", n, root)) for n in names}
        finally:
            fileio.open_read = read_was
        keep(root)
        return out, sorted(scope_of(p_.stem) for p_ in opened_ if p_.suffix == ".pack")

    def truth():
        """What the packs say read whole, nothing known of them."""
        _SCAN.clear(), _TOLD.clear()
        t_, hid = _told(P["A"].parent).path, d / "hidden"
        os.replace(t_, hid)
        try:
            return {n: (count("1minute", n, root), held("1minute", n, root), asked("1minute", n, root)) for n in names}
        finally:
            os.replace(hid, t_)
    aged()
    first, again = looked(), looked()
    chk("A NEW PROCESS OPENS NO PACK THAT DID NOT MOVE: the first look opens each, the next process's none, the same said of every one", first[1] == names and again == (first[0], []), (first, again))
    there = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import candles_archive as a, fileio\nn, was = [], fileio.open_read\ndef c(p, *k):\n    n.append(str(p).endswith('.pack')); return was(p, *k)\nfileio.open_read = c\n"
                            "print([a.count('1minute', x, sys.argv[1]) for x in 'ABC'], sum(n), len(n))" % str(Path(__file__).resolve().parent), str(root)], capture_output=True, text=True)
    chk("...another process, truly: no pack opened, the one table read once", there.stdout.strip() == "[2, 2, 2] 0 1", (there.stdout, there.stderr[-300:]))
    ways = {}
    b_raw = P["B"].read_bytes()
    add(rep("B", 9.5, at + 2, later), root)
    got, whole = looked(), P["B"].stat().st_size
    ways["grown, read from where it ended"] = (whole - len(b_raw) <= taken["B"] < whole, (taken, len(b_raw), whole))
    ways["grown"] = (got[1] and set(got[1]) == {"B"} and got[0]["B"][0] == 3 and got[0] == truth(), got)
    aged()
    looked()
    P["C"].write_bytes(P["C"].read_bytes()[:-5])
    got = looked()
    ways["its last frame torn"] = (set(got[1]) == {"C"} and got[0]["C"][0] == 1 and got[0] == truth(), got)
    fileio.remove(P["C"])
    got = looked()
    ways["deleted"] = (got[1] == [] and got[0]["C"] == (0, {}, {}) and got[0]["A"] == first[0]["A"], got)
    P["C"].write_bytes(P["B"].read_bytes())
    got = looked()
    ways["another pack at its name"] = (set(got[1]) == {"C"} and got[0]["C"] == got[0]["B"] and got[0] == truth(), got)
    chk("...a pack grown, torn, deleted or replaced while no process watched is met by one just born, no other pack opened", all(x[0] for x in ways.values()), ways)
    p_ = path_of("1minute", "D", root)
    p_.write_bytes(b_raw[:-5] + b"?????")
    chk("...a pack never read whose last frame's candles are not the ones its check names ends before it", count("1minute", "D", root) == 1)
    fileio.remove(p_)
    # THE SAME MOMENT, THE SAME LENGTH: inside one tick of the disk's clock, and over a power cut
    P["B"].write_bytes(b_raw)
    swapped = b_raw.replace(b"%d" % (at + 1), b"%d" % (at + 4)).replace(b"%d" % at, b"%d" % (at + 3))   # the same frames, asked three seconds later
    same_length = len(swapped) == len(b_raw) and swapped != b_raw
    now_ = time.time_ns()
    os.utime(P["B"], ns=(now_, now_))
    looked()
    P["B"].write_bytes(swapped)
    os.utime(P["B"], ns=(now_, now_))
    got = looked()
    chk("...a pack written again at the very moment its folder said, its length the same, is met by one just born", same_length and got[0] == truth() and max(got[0]["B"][2].values()) == at + 4, (same_length, got))
    aged()
    looked()
    st_ = os.stat(P["B"])
    sound = looked()
    P["B"].write_bytes(b_raw)                                  # what a power cut can leave: the folder's word as it was, the bytes other ones
    os.utime(P["B"], ns=(st_.st_atime_ns, st_.st_mtime_ns))
    try:
        told.procs.system_started = lambda: 1
        cut = looked()
        settled = looked()
    finally:
        told.procs.system_started = run_was
    chk("...THE SYSTEM STARTED AGAIN: each pack is asked whether it still is the one known - its last frame, no more of it - and one that is not is read whole; the next process opens none",
        sound[1] == [] and set(cut[1]) == set(names) and cut[1].count("A") == 1 and cut[0] == truth() and max(cut[0]["B"][2].values()) == at + 1 and settled == (cut[0], []), (sound, cut, settled))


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

    def every(path):                                          # every whole frame's header, confirmations among them, read from the pack's bytes with no index
        raw, pos, out = path.read_bytes(), 0, []
        while pos + _HEAD.size <= len(raw):
            magic, hl, bl = _HEAD.unpack_from(raw, pos)
            if magic != MAGIC or pos + _HEAD.size + hl + bl > len(raw):
                break
            out.append(json.loads(raw[pos + _HEAD.size:pos + _HEAD.size + hl].decode("utf-8")))
            pos += _HEAD.size + hl + bl
        return out
    after = settled_at(d3, cal) // XT.NS + 300               # asked (epoch seconds) five minutes after all three sessions had settled
    p1 = page([bar(d1, "09:30", 10.0), bar(d1, "15:59", 10.5)], nxt="next")
    p2 = page([bar(d2, "09:30", 11.0), bar(d3, "09:31", 12.0, v=36371.557158)])
    r1 = reply("RIG", d1, d3, [p1, p2], after)
    chk("a reply is kept", add(r1, root))
    chk("its pages come back exactly as sent, byte for byte", list(bodies("1minute", "RIG", root)) == [0] and pages("1minute", "RIG", 0, root) == [p1, p2])
    said = add(reply("RIG", d1, d3, [p1, p2], after + 60), root)
    all2 = every(path_of("1minute", "RIG", root))
    chk("asked again with the same candles: a confirmation - no body, the candles not stored twice, the session's last ask moved; still read from the first frame",
        said is False and count("1minute", "RIG", root) == len(all2) == 2 and all2[1].get("same") is True and all2[1]["pages"] == [] and list(bodies("1minute", "RIG", root)) == [0] and held("1minute", "RIG", root) == {d1: 0, d2: 0, d3: 0}
        and asked("1minute", "RIG", root)[d2] == after + 60 and pages("1minute", "RIG", 1, root) == [])
    p2b = page([bar(d2, "09:30", 11.0), bar(d3, "09:31", 12.0, v=36371.557158)])
    said2 = add(reply("RIG", d2, d3, [p2b], after + 90), root)
    chk("...asked again over a different stretch, saying the same: a confirmation too (the comparison is session by session)", said2 is False and every(path_of("1minute", "RIG", root))[-1].get("same") is True)
    got = read("1minute", "RIG", d1, d3, root)
    chk("read: every candle of the stretch, every field, numbers exact (fractional shares, six-decimal VWAPs)",
        [c["c"] for c in got] == [10.0, 10.5, 11.0, 12.0] and got[3]["v"] == 36371.557158 and got[0]["vw"] == 10.000001 and got[0]["n"] == 7 and got[0]["otc"] is False)
    chk("held: each session of the stretch, by that frame", held("1minute", "RIG", root) == {d1: 0, d2: 0, d3: 0})
    # a correction: Polygon changes d2 later -> a newer frame beside the old; d2 is read from it, d1 / d3 from the frame that still holds them newest
    p3 = page([bar(d2, "09:30", 11.25)])
    chk("a correction is a newer frame, the old one kept", add(reply("RIG", d2, d2, [p3], after + 120), root) and count("1minute", "RIG", root) == 4 and list(bodies("1minute", "RIG", root)) == [0, 3])
    chk("...and the newest frame holding a session is the one read", [c["c"] for c in read("1minute", "RIG", d1, d3, root)] == [10.0, 10.5, 11.25, 12.0]
        and pages("1minute", "RIG", 0, root) == [p1, p2])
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
    nfr = count("1minute", "RIG", root)
    with open(pk, "ab") as fh:
        fh.write(_HEAD.pack(MAGIC, 50, 10_000) + b"{" * 20)
    _SCAN.clear()
    chk("a torn tail: readers see only the whole frames", count("1minute", "RIG", root) == nfr and [c["c"] for c in read("1minute", "RIG", d1, d3, root)] == [10.0, 10.5, 11.25, 12.0])
    add(reply("RIG", d1, d1, [page([bar(d1, "09:30", 10.0), bar(d1, "15:59", 10.75)])], after + 300), root)
    chk("...the next writer cuts it and appends a whole frame", count("1minute", "RIG", root) == len(every(pk)) == nfr + 1 and os.path.getsize(pk) > good
        and [c["c"] for c in read("1minute", "RIG", d1, d1, root)] == [10.0, 10.75])
    # a frame damaged in the middle of a pack (not a torn tail): it is still listed, and reading it says so - never wrong candles
    add(reply("QUIET", d3, d3, [page([bar(d3, "11:00", 3.5)])], after), root)     # a second frame: the damaged one is in the middle
    pq = path_of("1minute", "QUIET", root)
    raw_q = bytearray(pq.read_bytes())
    raw_q[_head_at(pq, 0)[1] - 3] ^= 0xFF
    pq.write_bytes(bytes(raw_q))
    _SCAN.clear()
    try:
        pages("1minute", "QUIET", 0, root)
        chk("a damaged frame is said when read", False)
    except ValueError:
        chk("a damaged frame is said when read", count("1minute", "QUIET", root) == 2)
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
    chk("twelve writers at once: twelve whole frames", count("1minute", "MANY", root) == len(every(path_of("1minute", "MANY", root))) == 12)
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
    _told_selftest(chk)
    # KEPT FOR THE NEXT PROCESS: one that never scanned the pack has its index from the table, the pack unopened while unchanged; a pack grown
    # since: the frames after the index read; another pack under the name: scanned whole; frozen: none left
    pr = path_of("1minute", "RIG", root)
    says = lambda scope_: (count("1minute", scope_, root), _scan(path_of("1minute", scope_, root)).place.tolist(), held("1minute", scope_, root), asked("1minute", scope_, root))

    def born():                                               # a process just born: nothing of the packs in its memory
        _SCAN.clear(), _TOLD.clear()

    def stood():                                              # the packs as they stand once a while has passed since they were written
        for p_ in (root / "1minute").glob("*.pack"):
            st_ = os.stat(p_)
            os.utime(p_, ns=(st_.st_atime_ns, st_.st_mtime_ns - 10 * fileio.TICK))
    stood()
    born()
    want = says("RIG")
    tp = _told(pr.parent).path
    chk("A READ LEAVES NOTHING: no table until what was learned is kept", not tp.exists())
    keep(root)
    born()
    opened = []
    open_was = fileio.open_read

    def counted(p, *a, **k):
        opened.append(str(p))
        return open_was(p, *a, **k)
    fileio.open_read = counted
    try:
        got = says("RIG")
    finally:
        fileio.open_read = open_was
    chk("KEPT FOR THE NEXT PROCESS: one that never scanned the pack has its index from the one table - the same count, bodies, sessions and moments, the table read once, the pack never opened",
        got == want and opened == [str(tp)], (opened, got, want))
    add(reply("RIG", d3, d3, [page([bar(d3, "09:31", 12.5)])], after + 400), root)
    born()
    grown = says("RIG")
    chk("...a pack grown since its index was kept: the frames after it read, the new one among them", grown[0] == want[0] + 1 == len(every(pr)) and grown[2][d3] == grown[0] - 1)
    b_was = _scan(pr).nbytes
    add(reply("RIG", d3, d3, [page([bar(d3, "09:31", 12.5)])], after + 500), root)
    born()
    more, b_more = says("RIG"), _scan(pr).nbytes
    chk("...grown by a confirmation: counted, no body more, the session's last ask moved and no other's, the index no longer by a byte",
        more == (grown[0] + 1, grown[1], grown[2], dict(grown[3], **{d3: after + 500})) and b_more == b_was == 12 * (len(grown[1]) + len(grown[3])), (more, grown, b_more))
    stood()
    keep(root)
    tp.unlink()
    born()
    gone = says("RIG")
    keep(root)
    chk("...the table missing: the pack read whole gives the same, and the table is there again", gone == more and tp.exists())

    class Moved:                                              # a calendar that says one settled session closed an hour later than the reply that holds it was asked
        dates = list(cal.dates)
        closes = np.array(cal.closes, dtype=np.int64)
    Moved.closes = Moved.closes.copy()
    Moved.closes[cal.index(d3)] += 3600 * XT.NS
    one = {"size": "1minute", "scope": "CAL", "url": "u", "asked": {"from": d2, "to": d3}, "asked_at": after, "got_at": after, "pages": [page([bar(d2, "09:30", 1.0), bar(d3, "09:30", 1.0)])]}
    add(one, root)
    stood()
    _SCAN.clear()
    by_cal = [held("1minute", "CAL", root), held("1minute", "CAL", root, Moved)]
    _SCAN.clear()
    by_cal += [held("1minute", "CAL", root), held("1minute", "CAL", root, Moved)]
    keep(root)
    born()
    by_cal += [held("1minute", "CAL", root), held("1minute", "CAL", root, Moved)]
    chk("...folded over a calendar that says a settled session otherwise: never read under this one, in memory or from the disk", by_cal == [{d2: 0, d3: 0}, {d2: 0}] * 3, by_cal)
    # A READ INSIDE still() WAITS FOR AN ADD IN FLIGHT: a frame written and not yet kept by the disk is seen by a plain read, never by one in there
    fsync_was, in_flight, let_go, got_still = os.fsync, threading.Event(), threading.Event(), []

    def slow(fd):
        in_flight.set()
        let_go.wait(20)
        return fsync_was(fd)

    def counted_still():
        with still("1minute", "CAL", root):
            got_still.append((let_go.is_set(), count("1minute", "CAL", root)))
    os.fsync = slow
    try:
        writer = threading.Thread(target=add, args=(dict(one, asked_at=after + 9), root))
        writer.start()
        in_flight.wait(20)
        plain = count("1minute", "CAL", root)
        reader = threading.Thread(target=counted_still)
        reader.start()
        reader.join(0.5)
        waited = reader.is_alive() and not got_still
        let_go.set()
        writer.join()
        reader.join()
    finally:
        os.fsync = fsync_was
        let_go.set()
    chk("A READ INSIDE still() WAITS FOR AN ADD IN FLIGHT: the frame not yet on the disk is seen by a plain read and not counted in there until add is done", plain == 2 and waited and got_still == [(True, 2)], (plain, waited, got_still))
    pr.write_bytes(path_of("1minute", "MANY", root).read_bytes())     # another pack under the name (an archive written again)
    born()
    chk("...another pack under the same name: the index naming another frame set aside, the pack scanned whole", count("1minute", "RIG", root) == 12)
    was_pin = XT._PINNED
    tp.unlink()
    stood()
    born()
    try:
        XT._PINNED = str(int(after * 1000))
        n_frozen = count("1minute", "RIG", root)
        keep(root)
    finally:
        XT._PINNED = was_pin
    chk("...a frozen instance reads the pack and leaves no index", n_frozen == 12 and not tp.exists())
    # THE INDEX IS ARRAYS, BOUNDED BY ITS BYTES (2026-10-31): twelve bytes a body and twelve a session; the sessions held, arrays over the calendar
    ix_m = _scan(path_of("1minute", "MANY", root))
    _k0_m, held_m, asked_m = by_session("1minute", "MANY", root, cal)
    chk("THE INDEX IS ARRAYS, BOUNDED BY ITS BYTES: twelve bodies and one session in twelve bytes each, kept in memory by their bytes; the session they hold an array over the calendar - the twelfth frame holding it, asked last at the twelfth ask",
        ix_m.nbytes == 12 * (12 + 1) and _SCAN.get(str(path_of("1minute", "MANY", root))) is ix_m and len(held_m) == 1 and int(held_m[0]) == 11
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
    parts = [p for p in range(len(hand) + 1) if not same3(_fold(*_fold(*empty, h_a0[:p], h_a1[:p], h_at[:p], h_same[:p], 0, cal), h_a0[p:], h_a1[p:], h_at[p:], h_same[p:], p, cal), whole)]
    chk("A PACK'S INDEX IS FOLDED, NOT WALKED AGAIN: over bodies, confirmations, overlapping stretches, an older month added late and a frame asked before the one before, the fold at once, the fold in every two parts and the walk give the same (k0, held, asked)",
        same3(whole, walk(h_a0, h_a1, h_at, h_same)) and not parts and whole[0] == cal.index("2025-01-02") and len(set(whole[1].tolist())) > 3, (parts, whole[0], whole[1].tolist()))
    for j, h in enumerate(hand[:4]):
        add({"size": "1minute", "scope": "FOLD", "url": "u", "asked": {"from": h[0], "to": h[1]}, "asked_at": h[2], "got_at": h[2], "pages": [page([bar(h[0] if h[0] in _sessions(cal)[0] else d1, "09:30", 30.0 + j)])]}, root)
    kept = by_session("1minute", "FOLD", root)
    was = (kept[0], kept[1].copy(), kept[2].copy())
    for j, h in enumerate(hand[4:]):
        add({"size": "1minute", "scope": "FOLD", "url": "u", "asked": {"from": h[0], "to": h[1]}, "asked_at": h[2], "got_at": h[2], "pages": [page([bar(h[0] if h[0] in _sessions(cal)[0] else d1, "09:30", 40.0 + j)])]}, root)
    pf_, pq_ = path_of("1minute", "FOLD", root), path_of("1minute", "FOLD2", root)

    def walked(path):                                         # the walk over every frame the pack's bytes say, no index asked
        hs = every(path)
        return walk(np.array([o_(h["asked"]["from"]) for h in hs], dtype=np.int32), np.array([o_(h["asked"]["to"]) for h in hs], dtype=np.int32),
                    np.array([float(h["asked_at"]) for h in hs]), np.array([bool(h.get("same")) for h in hs], dtype=bool))
    chk("...on a pack: frames added after a read fold onto it, the same as the walk over them all, and the arrays the reader held do not move",
        same3(by_session("1minute", "FOLD", root), walked(pf_)) and same3(kept, was) and count("1minute", "FOLD", root) == len(hand))
    _SCAN.clear()
    ix_f = _scan(pf_)
    held_w = _SCAN._w[str(pf_)]
    arrays_b = sum(int(getattr(ix_f, f).nbytes) for f in ("off", "asked", "place", "held"))
    chk("...the index's memo holds what it says: the pack's weight is its arrays' bytes, the sessions' among them", len(ix_f.held) > 0 and held_w == ix_f.nbytes == arrays_b, (held_w, ix_f.nbytes, arrays_b))
    for j in range(len(hand)):
        add({"size": "1minute", "scope": "FOLD2", "url": "u", "asked": {"from": d1, "to": d1}, "asked_at": after + j, "got_at": after + j, "pages": [page([])]}, root)
    raw_q2 = pq_.read_bytes()
    pf_.write_bytes(raw_q2)                                   # another pack under the name, as many frames, fewer bytes: what was folded no longer stands
    ix_r = _scan(pf_)
    chk("...a pack replaced by another of the same length is folded anew, never read as the one folded", len(raw_q2) < ix_f.to and ix_r.frames == len(hand) and ix_r is not ix_f
        and same3(by_session("1minute", "FOLD", root), walked(pf_)), (len(raw_q2), ix_f.to, ix_r.frames, by_session("1minute", "FOLD", root)[1].tolist()))
    frac = after + 0.4293885
    add({"size": "1minute", "scope": "FRAC", "url": "u", "asked": {"from": d1, "to": d1}, "asked_at": frac, "got_at": frac, "pages": [page([bar(d1, "09:30", 1.0)])]}, root)
    chk("...the moment a session was asked kept exactly as the reply says it, its fraction of a second too", asked("1minute", "FRAC", root) == {d1: frac}
        and bodies("1minute", "FRAC", root)[0]["asked_at"] == frac, asked("1minute", "FRAC", root))
    import re as _re
    page_txt = (Path(__file__).resolve().parent.parent / "app" / "index.html").read_text(encoding="utf-8")
    serve_txt = (Path(__file__).resolve().parent.parent / "app" / "serve.py").read_text(encoding="utf-8")
    _n, _k = _sessions(cal)[1:], cal.index(d3)
    own = _re.findall(r".{30}(?:\d+\s*minutes? behind|\d+-min delayed|FEED_LAG|FEED_TAIL).{10}", page_txt)   # any number of minutes the page would keep for the feed
    chk("THE FEED'S DELAY IS ONE FACT, SAID WHERE IT IS DEFINED: FEED_DELAY is FEED_BEHIND's length, the data status serves it in words and in milliseconds with the settling, the page's words and clock read them, and the page keeps no delay of its own",
        FEED_DELAY == XT.size_of(FEED_BEHIND)[0] * XT.size_of(FEED_BEHIND)[1].length and "feed_behind=XT.words(_arc.FEED_BEHIND), feed_delay_ms=_arc.FEED_DELAY // 1_000_000, settle_ms=_arc.SETTLED_AFTER // 1_000_000" in serve_txt
        and "_dsSeen.feed_behind" in page_txt and "_dsSeen.feed_delay_ms" in page_txt and "_dsSeen.settle_ms" in page_txt and not own, own[:3])
    chk("...AND A SESSION'S SETTLING IS A FACT OF ITS OWN: settled_at and the sessions' moments both its close plus SETTLED_AFTER, SETTLE_AFTER's length",
        settled_at(d3, cal) == cal.close(d3) + SETTLED_AFTER and int(_n[1][_k]) == settled_at(d3, cal) and settled_by(settled_at(d3, cal), cal) == _k + 1 and settled_by(settled_at(d3, cal) - 1, cal) == _k and SETTLED_AFTER == XT.size_of(SETTLE_AFTER)[0] * XT.size_of(SETTLE_AFTER)[1].length,
        (settled_at(d3, cal), int(_n[1][_k])))
    # DUE AGAIN, the expected moments written in UTC by hand: 2025-03-07 is a Friday, New York's clock goes forward on Sunday 03-09 (03:00 is 08:00
    # UTC before, 07:00 after) and back on Sunday 2025-11-02 (07:00 before, 08:00 after)
    utc = lambda s: XT.inst(_dt.datetime.fromisoformat(s + "+00:00"))
    due_at = lambda s, day: int(due_again(utc(s), cal)[cal.index(day)])
    said = [(s, day, due_at(s, day), utc(want)) for s, day, want in (
        ("2025-03-07T21:35", "2025-03-07", "2025-03-07T08:00"),       # Friday 16:35: its day has not ended - the morning's 03:00
        ("2025-03-08T05:14", "2025-03-07", "2025-03-07T08:00"),       # Saturday 00:14: ended, the feed not there yet
        ("2025-03-08T05:15", "2025-03-07", "2025-03-08T05:15"),       # 00:15: the whole day has reached the feed
        ("2025-03-08T05:20", "2025-03-06", "2025-03-07T08:00"),       # ...which says nothing of the session before
        ("2025-03-08T07:59", "2025-03-07", "2025-03-08T05:15"),       # 02:59
        ("2025-03-08T08:00", "2025-03-07", "2025-03-08T08:00"),       # 03:00
        ("2025-03-09T06:59", "2025-03-07", "2025-03-08T08:00"),       # Sunday 01:59, a minute before the clock goes forward
        ("2025-03-09T07:00", "2025-03-07", "2025-03-09T07:00"),       # ...to 03:00
        ("2025-03-10T07:30", "2025-03-07", "2025-03-10T07:00"),       # Monday 03:30
        ("2025-11-02T07:59", "2025-10-31", "2025-11-01T07:00"),       # Sunday 02:59, the clock gone back
        ("2025-11-02T08:00", "2025-10-31", "2025-11-02T08:00"))]      # 03:00
    chk("A SESSION IS DUE AGAIN AT ITS TRADING DAY'S END PLUS THE FEED'S DELAY AND AT %s NEW YORK ON EVERY DATE, on New York's own clock through both its changes: the latest of them that has passed" % REVISED_BY,
        all(got == want for _s, _d, got, want in said), [(s, day, XT.wall(got), XT.wall(want)) for s, day, got, want in said if got != want])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
