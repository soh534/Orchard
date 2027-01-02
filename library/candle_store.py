"""THE CANDLE STORE (a candle's size is only a parameter; ONE FORMAT AT EVERY SIZE): the prepared form
of the candle archive - each pack's settled candles as exact integer rows that mean the same thing at every size, built on this machine
from the archive (candles_archive.py) and nothing else, never downloaded: one file per (size, scope) under paths.DERIVED / "store" /
{size} / s~{scope}.bin, the size a size value (1m, 1D - exchange_time.size_named of the archive's Polygon size). The archive is the
record; this is rebuilt from it at will.

A row is int64 x 9: start and end (nanoseconds since the epoch: the stretch of time the candle covers, THE ONE CUT applied to Polygon's
stamp and the record's size - a 1-minute candle its minute, a 1-day candle its trading day 04:00-20:00), o, h, l, c, vw in millionths of a
dollar, v in millionths of a share, n (trades) - every number Polygon sends, exactly; a value past the cell is refused naming it; a
missing value is NULL (the cell's minimum); a candle stamped outside every trading day is refused naming it. Rows are in time order; each
session's rows come from the archive frame that holds it newest and settled (candles_archive.held). THIS IS THE ONE PLACE THAT KNOWS
POLYGON'S REPLIES: its size names, its stamps, its whole-market replies.

KEPT CURRENT FROM THE ARCHIVE (refresh, under the file's lock): no frame in the pack that brings a session anything new - nothing to do, however
often the vendor was asked again and answered the same (_behind_pack); new frames holding only sessions
after the file's last - their rows appended; a frame holding an earlier session (Polygon corrected it) - its rows put in place; which
sessions moved is asked of the file's table, and no row of another session is read or written unless it stands elsewhere from then on (_take_in).

THE HOLDER ASKED LAST IS THE ONE READ: a session of a name asked per name may have two holders, the archive's pack and the feed's last reply, kept
beside the files as a tail of that name and that session ({size}/tails/{name}/{session}.tail). A reader takes each session whole from the one asked
later, two moments compared at every read (_feed_holds); a session is seen as far as the later of the two saw (_standing); and the refresh takes
down a tail the archive was asked later than, telling the fix log (take_down_tails).

THE WHOLE MARKET'S PACK: where the archive holds a whole-market pack for a size (a session's candles of every security in one reply), it
is the source of every security's file of that size - refresh_market writes each session the pack holds into the files of the securities
that traded in it (a later session appended, a corrected one put in place, a security dropped from a session removed), its own state in
{size}/@market.json. So every security's candles of every size are the same kind of file, read the same way.
The session under way of such a size is no file's: it is the market's one reply, {size}/@reply.json and the file it names, every name's candles a slice of it (put_reply, reply).

A KEPT SIZE (sizes are kept per size, 1 day no special case): a size Polygon does not publish whose
candles lie inside a part of the trading day (a fixed length - keepable) is a file of this store like any other - reduced by the one
reducer (candles.reduce_rows) from the security's file of the largest published size that fits inside it (source_of: a
size from the largest published size that fits), every part of the day, raw (splits and identity are the record's, as for a published
file), its VWAP the cell's six decimals - made at the first read of (size, security) and brought up to its source as every file is to its
pack (_refresh_kept, one path): the sessions where what it read differs from what its source holds, and no other, reduced again and those
whose rows come out otherwise written, with its table (the first of them logged); the
source's tail, the session under way, never kept (the accessor reads it from the source per ask); a source row breaking the data's own law
refused at the build, naming the scope and the moment. A size made of trading days (a week, a month) is reduced from the day candles on
each read, as it is: a few hundred rows, and the accessor's cover reads records day by day, which a candle spanning days does not fit. The
header names the source (src) and the whole identity of what it read (src_id). kept_sizes() lists them; published() and keepable() tell
the kinds apart; a kept record serves asks of its own size alone (candles.StoreRecord).

A FILE SAYS WHAT IT HOLDS, SESSION BY SESSION; A FILE BUILT FROM ANOTHER NAMES WHAT IT READ: after the rows, a table - one entry per
session the rows hold (a built file: per session it read of its source), in time order: the session's first moment, the index of its
first row, its identity (a digest of that session's rows as stored: held_sessions, the store's one word for it), and in a built file the
source's identity of that session as read. The header names the count of entries and the file's whole identity (id: a digest of the
entries' moments and identities; a built file's src_id, the same of the identities it read). The table names the generation of the write
that made it, and is the table only when that is the file's generation and the bytes after the rows are exactly it (_bound): rows
written by code that knows no table leave a table that is not this one, and the one writer makes it again from the rows before it is
used. A built file is current exactly when its src_id is its source's id: two headers, nothing asked of the archive (table).

File:   b"OCS2" | uint32 header_len | header JSON padded to HEADER - 16 bytes | int64 generation | float64 its write's start |
        int64 rows [n, 9] | int64 table [k, 4] | int64 trailer [3]: the table's mark, the generation that made it, k
Header: {"size", "scope", "fields", "scales", "null", "rows", "first", "last", "sessions", "id"} and a published file's "frames"
        (how many frames of its pack it took in: _behind_pack), a whole-market file's "source", a built file's "src", "src_id"   rows = the rows a reader trusts

  refresh(size, scope)            the file brought up to its pack (returns the header)
  read(size, scope, t0, t1)       the rows starting in [t0, t1) (nanoseconds) as real-unit columns: start, end int64; o h l c v vw n
                                  float64, NaN = none
  read_ints(size, scope)          the whole file's int64 rows (the dataset build copies cells)
  sessions(size, scope)           (first, last) session the file holds, or None
  head(size, scope)               a file's header as the last bring-up left it (what a reader asks; it writes nothing)
  table(size, scope)              (the header, the table) of one generation: what the file holds, session by session (None where not bound)
  bring_up(log, asked=...)        the refresh's: each file there brought up to its pack or source, each file the serving program's reads asked for made (want_file)
  read_rows(path, t0, t1)         (the header, the rows in the stretch) of one generation: a write where the file stands is never half seen (_steady, _in_place)
  refresh_market(size)            every security's file of `size` brought up to the whole-market pack (returns its state)
  market_restated(size, was, fields)  the sessions of the whole market that say other values of `fields` than the frames `was` names
  version(size, scope, t0, t1)    what a read of the stretch is answered from, looked at: the same words, the same rows (no row read)
  {size}/@said~..told             what the last bring-up learned of each file of the size, under its folder's word of it: the next process opens what moved since (_told)
  Look()                          the store as one look finds it: version's words of any number of names, no file opened
  asked(size, scope)              when each session's data was last seen: the moment the archive last asked it, by trading day
  fix_seq() / fixes_since(seq)    THE FIX LOG, until its last reader goes: every write that changes what a file holds of a session, from
                                  the first such session (no writer decides) - what a cube and a kept run ask to know whether the data they read is still the data
  scopes(size) / sizes()          the securities with a file of `size` / the sizes the archive holds

Run: python candle_store.py (rigs on a temporary archive and store)."""
import contextlib
import hashlib
import json
import bisect
import os
import struct
import threading
import time
from memo import Memo
from pathlib import Path

import asking
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles_archive as arc
import exchange_time as XT
import fileio
import paths
import polygon_fetch as pf
import told

MAGIC = b"OCS2"
HEADER = 4096                                     # bytes: the header is rewritten in place (same length) when rows are appended
FIELDS = ["start", "end", "o", "h", "l", "c", "v", "vw", "n"]
SCALES = {"start": 1, "end": 1, "o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "c": 1_000_000, "v": 1_000_000, "vw": 1_000_000, "n": 1}
NULL = -9223372036854775808
LIMIT = 9.2e18
_ROW = 8 * len(FIELDS)
_GENERATION = struct.Struct("<qd")                # the header's last 16 bytes: the file's generation, and while it is odd when its write began (seconds; 0 when the writer gave up)
_GEN_AT = HEADER - _GENERATION.size
_WRITE_TAKES = 60.0                               # seconds past which an odd generation is a writer that died, not one writing (FileLock's minute; the longest write measured 1.9 s)
_LOCAL = threading.RLock()


def _writes():
    """This process's one writer of the store, its wait named in the asking ask's line (derivations.named)."""
    import derivations as _dv
    return _dv.named(_LOCAL, "the store's writes")


_MS = 1_000_000                                   # nanoseconds in a millisecond: Polygon stamps in milliseconds


def _root(root):
    return Path(root) if root is not None else paths.DERIVED / "store"


def path_of(size, scope, root=None):
    return _root(root) / size / (arc.stem(scope) + ".bin")


def archive_size(size):
    """The archive's (Polygon's) name for the candles of a size value."""
    want = XT.named(size)
    hit = next((k for k, v in pf.SIZES.items() if tuple(v) == want), None)
    if hit is None:
        raise ValueError("Polygon publishes no record of size %s" % size)
    return hit


_SIZES = {}                                       # str(root) -> (the archive folder's mtime when read, the sizes): its size folders read again only when a folder came or went - never a clock's guess (2026-12-17: a minute's memo kept a size the archive had just gained unseen; 2026-11-04: unmemoized, a pass over 521 names made 47,000 file checks)


def sizes(arch=None):
    """The size values the archive holds packs of (Polygon's records, named as sizes)."""
    root = Path(arch) if arch is not None else paths.ARCHIVE
    try:
        key = os.stat(root).st_mtime_ns                                # a size folder made or removed moves its parent's mtime
    except OSError:
        key = None
    hit = _SIZES.get(str(root))
    if hit is not None and hit[0] == key:
        return hit[1]
    out = []
    for k, v in pf.SIZES.items():
        if (root / k).exists():
            out.append(XT.size_named(*v))
    out = sorted(out)
    _SIZES[str(root)] = (key, out)
    return out


def published(size, arch=None):
    """Whether Polygon publishes a record of this size - the archive holds packs of it: the sizes every other is reduced from."""
    return size in sizes(arch)


def keepable(size, arch=None):
    """Whether a size is kept by this store when read: not published, and a fixed length counted inside a part of the trading day (its
    candles lie inside a day - the cover's unit); a size made of trading days is reduced from the day candles on each read."""
    return not published(size, arch) and XT.size_of(size)[1].length is not None


_KEPT = {}                                        # str(root) -> (the root's mtime, its kept sizes)


def kept_sizes(root=None, arch=None):
    """THE SIZES KEPT (2026-10-31): the sizes with a folder under the store that Polygon does not publish - each reduced from a published
    one and kept current like any other (_refresh_kept); made as sizes are read."""
    r = _root(root)
    try:
        key = os.stat(r).st_mtime_ns
    except OSError:
        return []
    hit = _KEPT.get(str(r))
    if hit is not None and hit[0] == key:
        return hit[1]
    pub = set(sizes(arch))
    out = sorted(p.name for p in r.iterdir() if p.is_dir() and p.name not in pub)
    _KEPT[str(r)] = (key, out)
    return out


def source_of(size, cal=None, arch=None):
    """THE PUBLISHED SIZE A KEPT SIZE IS REDUCED FROM: the largest published size whose candles lie inside candles of `size`
    (exchange_time.nests) - the one the most others lie inside, as candles.largest_first orders records."""
    cal = cal or XT.Calendar.xnys()
    fit = [q for q in sizes(arch) if XT.nests(cal, q, size)]
    if not fit:
        raise ValueError("no published size fits inside candles of %s" % size)
    return max(fit, key=lambda q: (sum(1 for z in fit if z != q and XT.nests(cal, z, q)), q))


_MARKET = {}                                      # (size, archive) -> (whether a whole-market pack is there, when looked): a pack, once there, stays (append-only)
_MARKET_LOOK = 60.0                               # s between looks for a pack not there yet (a machine's first sync writes it)


def market(size, arch=None):
    """Whether the archive keeps this size's candles as whole-market replies (the pack a security's file is taken from)."""
    if not published(size, arch):
        return False                                  # a kept size has no pack of its own
    key = (size, str(arch if arch is not None else paths.ARCHIVE))
    hit = _MARKET.get(key)
    if hit is not None and (hit[0] or time.time() - hit[1] < _MARKET_LOOK):
        return hit[0]
    there = arc.path_of(archive_size(size), pf.MARKET, arch).exists()
    _MARKET[key] = (there, time.time())
    return there


def encode(cands, size, where="", cal=None):
    """Polygon's candle dicts (chronological) of a record of `size` -> int64 rows [n, 9]. The one place a stamp becomes a stretch of
    time (the one cut: the candle of `size` holding Polygon's stamp) and a float a cell: prices and volume x 1,000,000 rounded (six
    decimals kept exactly), the trade count as it is; None -> NULL; a value past the cell, or a stamp in no trading day, is refused."""
    cal = cal or XT.Calendar.xnys()
    n = len(cands)
    out = np.empty((n, len(FIELDS)), dtype=np.int64)
    t = np.fromiter((int(c["t"]) for c in cands), dtype=np.int64, count=n) * _MS
    s, e = XT.span_many(cal, t, size)
    if n and (s < 0).any():
        k = int(np.flatnonzero(s < 0)[0])
        raise ValueError("%s: a candle stamped %s lies in no trading day" % (where, XT.wall(int(t[k]), True)))
    out[:, 0], out[:, 1] = s, e
    for j, f in enumerate(FIELDS[2:], 2):
        v = np.fromiter(((np.nan if c.get(f) is None else c[f]) for c in cands), dtype=np.float64, count=n)
        sc = np.round(v * SCALES[f])
        big = ~np.isnan(sc) & (np.abs(sc) >= LIMIT)
        if big.any():
            k = int(np.flatnonzero(big)[0])
            raise ValueError("%s: %s %r at t=%s is past the cell" % (where, f, cands[k].get(f), cands[k].get("t")))
        col = np.full(n, NULL, dtype=np.int64)
        ok = ~np.isnan(sc)
        col[ok] = sc[ok].astype(np.int64)
        out[:, j] = col
    return out


_HEADS = Memo(4096)                               # str(path) -> ((mtime, size), header): a file's header kept while the file is unchanged (memo.py: the request threads share it)


def _generation(fh):
    """The file's (generation, when an odd one's write began). A file written before there was one holds spaces there: an even number like any other."""
    fh.seek(_GEN_AT)
    raw = fh.read(_GENERATION.size)
    return _GENERATION.unpack(raw) if len(raw) == _GENERATION.size else (0, 0.0)


def _file_version(fh, g):
    """WHICH FILE, AS WRITTEN WHEN, THE OPEN FILE AT GENERATION g IS: equal at two moments exactly when no writer wrote it between them. A
    write where the file stands moves its generation (_in_place); a file put in its place is another file of the disk (_new_file writes it
    beside the old one, so the two never share a number), whatever its generation, its size and its time."""
    st = os.fstat(fh.fileno())
    return g, st.st_ino, st.st_mtime_ns, st.st_size


def _head_at(fh, path, g):
    """The header of the open file at generation g, None when it is of another format (kept while the file is the one read: _file_version)."""
    key = _file_version(fh, g)
    hit = _HEADS.get(str(path))
    if hit is not None and hit[0] == key:
        return hit[1]
    fh.seek(0)
    magic, hl = struct.unpack("<4sI", fh.read(8))
    if magic != MAGIC:
        return None
    h = json.loads(fh.read(hl).decode("utf-8"))
    if h.get("fields") != FIELDS or h.get("scales") != SCALES or h.get("null") != NULL:
        return None                                  # another format: rebuilt, never read with this one's arithmetic
    if "src" in h and "src_id" not in h:             # a built file that does not name what it read of its source: another format, never read (its numbers from the source in memory), written again by the bring-up
        return None
    _HEADS.put(str(path), (key, h))
    return h


def _steady(path, read, wait=True):
    """A FILE READ AS ONE GENERATION (see A FILE WRITTEN WHERE IT STANDS in the design log): (its header, read(fh, header)), both of one generation, so whole rows of one version, by construction and under no lock. A write under way, or one that moved under the read, is read again, milliseconds later: what a read raised then is no error, for the rows it read were never a file; raised with the generation even and standing it is one, and goes to the pane. (None, None) when the file has no header of this format, or when a write was left part done: the writer said so, or the generation has stood odd for longer than a write can take, the writer having died. wait=False: an odd generation is that at once (the writer's own view, under its lock)."""
    import derivations as _dv
    while True:
        with fileio.open_read(path, 0) as fh:        # no buffer: a read of the generation is the file's, never an earlier one's
            g, began = _generation(fh)
            if g & 1:
                if not wait or began == 0.0 or time.time() - began > _WRITE_TAKES:
                    return None, None
            else:
                try:
                    h = _head_at(fh, path, g)
                    got = None if read is None or h is None else read(fh, h)
                except (struct.error, ValueError):
                    if _generation(fh)[0] == g:
                        raise
                else:
                    if _generation(fh)[0] == g:
                        return h, got
        _dv.check()
        time.sleep(0.001)


def _head(path):
    return _steady(path, None, wait=False)[0]


def _write_head(fh, h):
    """The header, up to the generation: an in-place write leaves that to _in_place."""
    b = json.dumps(h, separators=(",", ":")).encode("utf-8")
    if len(b) + 8 > _GEN_AT:
        raise ValueError("a candle store header past %d bytes" % _GEN_AT)
    fh.seek(0)
    fh.write(struct.pack("<4sI", MAGIC, len(b)) + b + b" " * (_GEN_AT - 8 - len(b)))


@contextlib.contextmanager
def _in_place(path):
    """THE ONE WRITER'S WRITE WHERE THE FILE STANDS (the caller holds its lock): the generation odd before a row is touched, even after the last; a write that raised says so at once. Yields (the open file, the generation it will stand at when the write ends)."""
    with open(path, "r+b") as fh:
        g = _generation(fh)[0]
        if g & 1:
            raise ValueError("%s: a write was left part done; the file is written again whole, never over" % path)
        fh.seek(_GEN_AT)
        fh.write(_GENERATION.pack(g + 1, time.time()))
        fh.flush()
        try:
            yield fh, g + 2
            fh.flush()
        except BaseException:
            fh.seek(_GEN_AT)
            fh.write(_GENERATION.pack(g + 1, 0.0))
            fh.flush()
            raise
        fh.seek(_GEN_AT)
        fh.write(_GENERATION.pack(g + 2, 0.0))
        fh.flush()


_TABLE = int.from_bytes(b"OCSTABLE", "little", signed=True)   # the table's mark: the first cell of its trailer
_ENTRY = 4                                        # a table's entry, int64 x 4: the session's first moment, the index of its first row, its identity, the identity its source held of it (0 in a file read from a pack)
_TRAILER = 3                                      # after the entries, int64 x 3: the mark, the generation of the write that made the table, the count of entries


def _digest(b):
    return int.from_bytes(hashlib.blake2b(b, digest_size=8).digest(), "little", signed=True)


_NONE_HELD = _digest(b"")                         # the identity of a session read whose rows reduce to none


def held_sessions(rows, base=0):
    """WHAT A FILE HOLDS OF EACH SESSION, THE STORE'S ONE WORD FOR IT: `rows` (in time order, as the file stores them) -> the table's
    entries [n, 4], one per session they hold, in time order: the session's first moment (the calendar's stretch of it), the index of its
    first row (counted from `base`), its identity (a digest of that session's rows exactly as stored), 0 for the source's. What a file
    holds of a session is the rows themselves: two files hold the same of a session exactly when the identities are equal."""
    rows = np.ascontiguousarray(rows, dtype=np.int64)
    if not len(rows):
        return np.empty((0, _ENTRY), dtype=np.int64)
    when = _sessions_of(rows[:, 0])
    cut = np.flatnonzero(when[1:] != when[:-1]) + 1
    firsts = np.concatenate([[0], cut]).astype(np.int64)
    ends = np.concatenate([cut, [len(rows)]]).astype(np.int64)
    out = np.zeros((len(firsts), _ENTRY), dtype=np.int64)
    out[:, 0] = _session_stretches(list(when[firsts]))[:, 0]
    out[:, 1] = firsts + base
    out[:, 2] = [_digest(rows[a:b].tobytes()) for a, b in zip(firsts.tolist(), ends.tolist())]
    return out


def _whole(tab, col):
    """A file's whole identity: a digest of its entries' moments and the identities in `col` (2 its own, 3 what it read of its source)."""
    return _digest(np.ascontiguousarray(tab[:, [0, col]], dtype=np.int64).tobytes())


def _named(h, tab):
    """The header naming its table: the count of entries and the file's whole identity (id); a file built from another also the whole
    identity of what it read (src_id), which is its source's id exactly when it read what the source holds."""
    out = dict(h, sessions=int(len(tab)), id=_whole(tab, 2))
    if "src" in h:
        out["src_id"] = _whole(tab, 3)
    return out


def _ends(tab, n):
    """The first and last session a table's `n` rows hold, {first, last} (None for none)."""
    count = np.diff(np.append(tab[:, 1], n))
    live = tab[count > 0]
    if not len(live):
        return {"first": None, "last": None}
    named = _sessions_of(live[[0, -1], 0])
    return {"first": named[0], "last": named[1]}


def _table_bytes(tab, g):
    return np.ascontiguousarray(tab, dtype=np.int64).tobytes() + struct.pack("<3q", _TABLE, g, len(tab))


def _bound(fh, h, g, whole=True):
    """THE TABLE, BOUND TO ITS ROWS BY ARITHMETIC: the entries after the rows of the open file at generation g, or None when those bytes are
    not the table of these rows - it names another generation (code that knows no table replaced a block where it stands, moving the
    generation alone), or the file's length is not the rows' and the table's (that code appended and cut after its rows, or wrote the
    file whole). The header's count and identities are believed only here, beside it. whole=False: True for a table bound, unread."""
    e = h.get("sessions")
    if not isinstance(e, int) or e < 0:
        return None
    at = HEADER + h["rows"] * _ROW
    if os.fstat(fh.fileno()).st_size != at + (e * _ENTRY + _TRAILER) * 8:
        return None
    fh.seek(at + e * _ENTRY * 8)
    mark, gen, n = struct.unpack("<3q", fh.read(_TRAILER * 8))
    if mark != _TABLE or gen != g or n != e:
        return None
    if not whole:
        return True
    fh.seek(at)
    tab = np.frombuffer(fh.read(e * _ENTRY * 8), dtype=np.int64).reshape(e, _ENTRY)
    if h.get("id") != _whole(tab, 2) or ("src" in h and h.get("src_id") != _whole(tab, 3)):
        return None
    return tab


def _table_at(path, whole=True, wait=True):
    """(the file's header, its table) of one generation (_steady); the table None when it is not bound to the rows; (None, None) with no
    file of this format. wait=False: the writer's own view, under its lock."""
    try:
        return _steady(path, lambda fh, h: _bound(fh, h, _generation(fh)[0], whole), wait)
    except FileNotFoundError:
        return None, None


def table(size, scope, root=None):
    """WHAT A FILE HOLDS, SESSION BY SESSION, as the last bring-up left it: (its header, its table [n, 4]: first moment, first row,
    identity, the source's identity read) of one generation; the table None where the rows were written by code that knows no table (the
    bring-up makes it again); (None, None) with no file of this format. What a keeper asks to know whether what it read is what the store
    holds: a header's id (and a built file's src_id) is the file's whole identity only beside its table, never read alone."""
    return _table_at(path_of(size, scope, root))


def _new_file(path, h, rows, tab):
    """A file written beside its place and put there at once: a reader meets the old one or this one. Header, rows and table of one
    generation (0). Returns the header written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    hh = _named(h, tab)
    with open(tmp, "wb") as fh:
        _write_head(fh, hh)
        fh.write(_GENERATION.pack(0, 0.0))
        fh.write(rows.tobytes())
        fh.write(_table_bytes(tab, 0))
    fileio.replace(tmp, path)
    return hh


def _write_in_place(path, h, tab, runs=()):
    """THE ONE WRITER'S WRITE WHERE THE FILE STANDS (under the file's lock): header, rows and table one generation - each of `runs` (a row's
    place, the rows that stand from it on) written, every other row as it stands, the table after the file's h["rows"] rows, the file cut
    there. Returns the header written."""
    hh = _named(h, tab)
    with _in_place(path) as (fh, g):
        for at, rows in runs:
            fh.seek(HEADER + at * _ROW)
            fh.write(rows.tobytes())
        fh.seek(HEADER + h["rows"] * _ROW)
        fh.write(_table_bytes(tab, g))
        fh.truncate()
        _write_head(fh, hh)
    return hh


def _places(tab, moments):
    """Where a table holds the sessions beginning at `moments`: (the place of each one's entry, whether it has one)."""
    at = np.searchsorted(tab[:, 0], moments)
    there = at < len(tab)
    there[there] = tab[at[there], 0] == moments[there]
    return at, there


def _counts(tab, n):
    """How many of the `n` rows each of a table's entries names."""
    return np.diff(np.append(tab[:, 1], n))


def _rows_of(fh, h, tab, which):
    """The open file's rows of the entries `which` of its table (their places, in order) and no other: entries that stand together in one read."""
    a = tab[which, 1]
    b = a + _counts(tab, h["rows"])[which]
    cut = np.flatnonzero(a[1:] != b[:-1]) + 1
    got = []
    for i, j in zip([0, *cut], [*cut, len(which)]) if len(which) else ():
        fh.seek(HEADER + int(a[i]) * _ROW)
        got.append(fh.read(int(b[j - 1] - a[i]) * _ROW))
    return np.frombuffer(b"".join(got), dtype=np.int64).reshape(-1, len(FIELDS))


def _take_in(path, h, tab, of, new, rows, tell=None, **says):
    """SESSIONS TAKEN IN BY A FILE THAT STANDS, ONE PATH (under its lock; `h`, `tab`: its header and table as they stand): of the sessions
    beginning at the moments `of` the file holds from now on what `new` says (their entries, in time order, each one's first row counted in
    `rows`), one with no entry there no more; of every other what it held; its header `says` beside. A later session, a correction, a
    session gone differ in WHICH ROWS MOVE, and that is asked here of the rows: the file holds a session's rows already exactly when the
    identities are equal (held_sessions). THE WORK IS WHAT MOVED: a row is written when it is another row, or stands elsewhere than it stood
    (behind a session that gained or lost rows), and read only when it has to be put elsewhere. `tell` is given the first session whose rows
    move, before one is touched. With nothing moved and nothing else to say, nothing is written. Returns the header."""
    at, there = _places(tab, new[:, 0])
    held = np.full(len(new), _NONE_HELD, dtype=np.int64)
    held[there] = tab[at[there], 2]
    ours = held != new[:, 2]                                 # the sessions whose rows are other rows than the file's
    stay, gone = ~np.isin(tab[:, 0], of), ~np.isin(tab[:, 0], new[:, 0]) & (tab[:, 2] != _NONE_HELD)
    moved = np.concatenate([new[ours, 0], tab[~stay & gone, 0]])
    from_ = new[:, 1].copy()                                 # where each entry's rows stand now: in `rows`, or in the file
    from_[there & ~ours] = tab[at[there & ~ours], 1]
    tab2 = np.concatenate([tab[stay], new])
    n = np.concatenate([_counts(tab, h["rows"])[stay], _counts(new, len(rows))])
    ours, from_ = np.concatenate([np.zeros(int(stay.sum()), dtype=bool), ours]), np.concatenate([tab[stay, 1], from_])
    order = np.argsort(tab2[:, 0], kind="stable")
    tab2, n, ours, from_ = tab2[order], n[order], ours[order], from_[order]
    tab2[:, 1] = np.cumsum(n) - n
    write = (n > 0) & (ours | (tab2[:, 1] != from_))
    hh = dict(h, **dict(says, rows=int(n.sum()), **_ends(tab2, int(n.sum()))))
    if not write.any() and np.array_equal(tab2, tab) and hh == h:
        return h
    shifted = write & ~ours                                  # the file's own rows that stand elsewhere from now on: read before one is written over
    if shifted.any():
        with fileio.open_read(path) as fh:
            own = _rows_of(fh, h, tab, _places(tab, tab2[shifted, 0])[0])
        from_[shifted] = len(rows) + np.cumsum(n[shifted]) - n[shifted]
        rows = np.concatenate([rows, own])
    to, k = tab2[write, 1], n[write]
    put = rows[np.repeat(from_[write] - (np.cumsum(k) - k), k) + np.arange(int(k.sum()))]
    cut = np.flatnonzero(to[1:] != to[:-1] + k[:-1]) + 1     # the entries that stand together are one write
    runs = list(zip(to[np.append(0, cut)].tolist(), np.split(put, (np.cumsum(k) - k)[cut]))) if len(to) else []
    if len(moved) and tell is not None:
        tell(_sessions_of([int(moved.min())])[0])
    return _write_in_place(path, hh, tab2, runs)


def _tabled(path, h):
    """THE ONE WRITER MAKES THE TABLE AGAIN FROM THE ROWS (under the file's lock), where the bytes after them are not this generation's
    table: the table is a pure function of the rows, so this is its definition, not a second way. -> (the header, the table)."""
    with fileio.open_read(path) as fh:
        fh.seek(HEADER)
        rows = np.frombuffer(fh.read(h["rows"] * _ROW), dtype=np.int64).reshape(h["rows"], len(FIELDS))
    tab = held_sessions(rows)
    return _write_in_place(path, h, tab), tab


def _first_moved(was, now):
    """The first session whose rows differ between two runs of rows read from the same row on, None when they are the same."""
    common = min(len(was), len(now))
    differ = np.flatnonzero((was[:common] != now[:common]).any(axis=1))
    k = int(differ[0]) if len(differ) else (common if len(was) != len(now) else None)
    if k is None:
        return None
    return _sessions_of([min(int(x[k, 0]) for x in (was, now) if k < len(x))])[0]


def _first_unlike(path, rows):
    """A FILE OF ANOTHER FORMAT WRITTEN AGAIN (or one left part done) as `rows`: the first session whose rows differ from the rows it held,
    which are read for that comparison alone (a cube or a kept run can have read them under the code that wrote them); where they cannot
    be read, the first session `rows` hold, or with none the calendar's first. None when they are the same."""
    was = None
    try:
        with fileio.open_read(path) as fh:
            magic, hl = struct.unpack("<4sI", fh.read(8))
            h = json.loads(fh.read(hl).decode("utf-8")) if magic == MAGIC else None
            if isinstance(h, dict) and h.get("fields") == FIELDS and h.get("scales") == SCALES and h.get("null") == NULL and not _generation(fh)[0] & 1:
                n = int(h["rows"])
                fh.seek(HEADER)
                b = fh.read(n * _ROW)
                if len(b) == n * _ROW:
                    was = np.frombuffer(b, dtype=np.int64).reshape(n, len(FIELDS))
    except (OSError, ValueError, struct.error, KeyError, TypeError):
        was = None
    if was is None:
        return _sessions_of(rows[:1, 0] if len(rows) else _session_stretches([""])[:, 0])[0]
    return _first_moved(was, rows)


def _sessions_of(start):
    """The session (ISO date) of each row's start (nanoseconds), as an array of them."""
    cal = XT.Calendar.xnys()
    return np.array(cal.dates, dtype=object)[XT.days_of(cal, np.asarray(start, dtype=np.int64))]


def refresh(size, scope, arch=None, root=None):
    """THE FILE BROUGHT UP TO ITS PACK (see the module's doc), THE REFRESH PROCESS'S ALONE (bring_up; A READER NEVER WRITES A NAME'S FILE, 2026-11-04: a reader reads what the last bring-up left, head). Returns its header (None when the archive holds nothing for the scope).
    A size the archive keeps as whole-market replies: the file as the last finished refresh_market left it - A READER NEVER WRITES THE
    MARKET'S STORE (2026-11-04: a first making died twice on its lock, the 2026-10-28 incident's family; the first reader
    after the close wrote every security's file under one lock, every other reader failing after a minute). The refresh's process alone
    brings it up (ingest.sync); a session it has not taken in yet is read from the market's reply, as it was a minute before, and the
    state moves when the writing ends. What a proving instance has always done, now every process.
    A size Polygon does not publish: the file kept from its source file (_refresh_kept)."""
    path = path_of(size, scope, root)
    if XT.frozen():                                          # THE FROZEN WORLD (2026-10-31): the machine's file as it is - a proving instance never writes it
        return _head(path) if path.exists() else None
    if not published(size, arch):
        if not keepable(size, arch):
            raise ValueError("%s: a size made of trading days is reduced from the day candles on each read, never kept" % size)
        return _refresh_kept(size, scope, arch, root)
    if market(size, arch):
        if path.exists() and _table_at(path, False)[1] is None:   # a file of another format, or rows written by code that knows no table: under the market's lock, the one writer
            with _writes(), fileio.FileLock(_mstate_path(size, root).with_suffix(".lock")):
                h, bound = _table_at(path, False, wait=False)
                if h is None:                            # another format: this security's file written again from the whole pack
                    _whole_from_pack(size, scope, arch, root)
                elif bound is None:
                    _tabled(path, h)
        return _head(path) if path.exists() else None
    asz = archive_size(size)
    if not arc.path_of(asz, scope, arch).exists():
        return None
    h, bound = _table_at(path, False) if path.exists() else (None, None)
    if h is not None and bound and not _behind_pack(h, _pack(size, scope, arch, root)):
        return h
    with _writes(), fileio.FileLock(path.with_suffix(".lock")):
        h, tab = _table_at(path, wait=False) if path.exists() else (None, None)
        with arc.still(asz, scope, arch):                    # THE FILE COUNTS ONLY FRAMES THE DISK KEEPS: read while no add is in flight, so no power cut takes back one it counted
            pack, held = _pack(size, scope, arch, root), arc.held(asz, scope, arch)
        if h is not None and tab is not None and not _behind_pack(h, pack):
            return h
        if h is not None and pack[0] < h["frames"]:          # another pack than the one it was made from: the whole file, from this one
            h = None
        pk = {"frames": pack[0]}
        if h is not None:
            if tab is None:                                  # rows written by code that knows no table: the one writer makes it from them
                h, tab = _tabled(path, h)
            changed = sorted(d for d, i in held.items() if i >= h["frames"])   # new sessions or corrected ones
            rows = encode(arc.read_sessions(asz, scope, changed, arch, places=held) if changed else [], size, "%s %s" % (size, scope))
            # NO WRITER DECIDES WHETHER A CHANGE DESERVES A NOTE: every session whose rows the write changes, appended or put again, from the first - logged before it is written (a session read from the feed's tail until now: take_down_tails)
            return _take_in(path, h, tab, _session_stretches(changed)[:, 0], held_sessions(rows), rows, lambda first: log_fix(size, scope, first, root), **pk)
        rows = encode(arc.read_sessions(asz, scope, sorted(held), arch, places=held), size, "%s %s" % (size, scope))   # the whole file, from the archive
        told = _first_unlike(path, rows) if path.exists() else None
        if told is not None:                                 # a file of another format written again: from the first session whose rows differ from what it held
            log_fix(size, scope, told, root)
        tab = held_sessions(rows)
        h = dict({"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows))}, **pk, **_ends(tab, len(rows)))
        return _new_file(path, h, rows, tab)


def encode_cols(cols):
    """Real-unit columns (candles.reduce_rows's: start, end int64; o h l c v vw n float64, NaN = none) -> int64 rows [n, 9], the cells
    as encode() makes them (six decimals kept exactly, None -> NULL, a value past the cell refused)."""
    n = len(cols["start"])
    out = np.empty((n, len(FIELDS)), dtype=np.int64)
    out[:, 0], out[:, 1] = np.asarray(cols["start"], dtype=np.int64), np.asarray(cols["end"], dtype=np.int64)
    for j, f in enumerate(FIELDS[2:], 2):
        sc = np.round(np.asarray(cols[f], dtype=np.float64) * SCALES[f])
        big = ~np.isnan(sc) & (np.abs(sc) >= LIMIT)
        if big.any():
            raise ValueError("a reduced %s is past the cell" % f)
        col = np.full(n, NULL, dtype=np.int64)
        ok = ~np.isnan(sc)
        col[ok] = sc[ok].astype(np.int64)
        out[:, j] = col
    return out


def _held_frames(size, scope, arch, root):
    """{session: the frame holding it newest and settled} of `scope` in a published size - the archive's (a whole-market size: as the pack's state took it in); the session under way is not among them."""
    if market(size, arch):
        return _read_state(_mstate_path(size, root)).get("held") or {}
    return arc.held(archive_size(size), scope, arch)


def _pack(size, scope, arch, root):
    """HOW FAR THE PACK A PUBLISHED SIZE'S FILE IS BROUGHT UP FROM REACHES (candles_archive.extent): (how many frames, the place of the newest that
    holds a session settled; -1: none) - as it stands; a whole-market size's as the pack's state took it in."""
    if market(size, arch):
        st = _read_state(_mstate_path(size, root))
        return st["frames"], max(st["held"].values(), default=-1)
    return arc.extent(archive_size(size), scope, arch)


def _behind_pack(h, pack):
    """WHETHER A NAME'S FILE IS BEHIND ITS PACK (`h`: its header; `pack`: _pack's word), by what the pack holds and never by its bytes: it holds a
    frame bringing a session anything new, at or past the count of frames the file took in. A vendor's equal reply is a frame that brings
    nothing, so it asks no work of the file. A pack of fewer frames than the file took in is not the pack the file was made from: behind
    too, and made again whole (refresh)."""
    count, newest = pack
    return newest >= h["frames"] or count < h["frames"]


def _session_stretches(of):
    """The sessions `of` (sorted) as moments, [n, 2]: the calendar's door."""
    return np.array(XT.stretches(XT.Calendar.xnys(), [(d, d) for d in of]), dtype=np.int64).reshape(-1, 2)


def _inside(start, spans):
    """Which of the moments `start` lie in `spans` ([n, 2], in time order, apart)."""
    k = np.searchsorted(spans[:, 0], start, side="right") - 1
    return (k >= 0) & (start < spans[np.clip(k, 0, None), 1]) if len(spans) else np.zeros(len(start), dtype=bool)


def _reduced(cols, keep, size, scope):
    """THE KEPT ROWS, ONE PATH (2026-11-04): the source's rows at `keep` through the one reducer, every part of the day, in the file's cells - what a kept file holds and what a reader reduces in memory before there is one are this one function, so they cannot differ."""
    import candles as _cn                                    # the one reducer; imported here - candles reads this store
    bad = keep & ~np.isnan(cols["c"]) & (np.isnan(cols["o"]) | np.isnan(cols["h"]) | np.isnan(cols["l"]))
    if bad.any():                                            # THE DATA'S OWN LAW at the build: a close comes with its open, high and low
        k = int(np.flatnonzero(bad)[0])
        raise ValueError("%s %s: a close without its open, high or low - never a flat candle" % (scope, XT.wall(int(cols["start"][k]), True)))
    return encode_cols(_cn.reduce_rows({k: v[keep] for k, v in cols.items()}, size, XT.Calendar.xnys(), None, None, _cn.EVERY_PART, False))


def _current(h, bound, src, sh, sbound):
    """A BUILT FILE IS CURRENT EXACTLY WHEN WHAT IT READ IS WHAT ITS SOURCE HOLDS: it names the source, and the whole identity of what it
    read is the source's whole identity - two headers, each believed only beside its table (_bound)."""
    return h is not None and bound is not None and sh is not None and sbound is not None and h.get("src") == src and h["src_id"] == sh["id"]


def _refresh_kept(size, scope, arch, root):
    """A FILE BUILT FROM ANOTHER BROUGHT UP TO IT, ONE PATH (a kept size's file from its source file; see the module's doc). Returns its
    header (None when the source holds nothing for the scope). Current - the two headers' identities equal - it is not written at all,
    nothing asked of the archive and no row opened. Not current: the sessions whose identity in the source is not the one the built file
    read, and those the source holds no more - with no table of a read of this source, every session. Those sessions' rows of the source,
    and no other, are reduced again (_reduced: a kept candle lies inside a session) and taken in (_take_in): a session whose built rows come
    out the same is written in the table alone, as what it read, and nothing is logged of it. A file not there, of another format or
    naming another source is a new file of the same rows."""
    src = source_of(size, None, arch)
    if refresh(src, scope, arch, root) is None:              # the source brought up to its pack, its table made where it had none
        return None
    path, sp = path_of(size, scope, root), path_of(src, scope, root)
    sh, sbound = _table_at(sp, False)
    h, bound = _table_at(path, False) if path.exists() else (None, None)
    if _current(h, bound, src, sh, sbound):
        return h
    with _writes(), fileio.FileLock(path.with_suffix(".lock")):
        h, tab = _table_at(path, wait=False) if path.exists() else (None, None)
        if h is not None and h.get("src") != src:            # built from another source: nothing it read is this source's
            tab = None

        def from_source(fh, sh_):
            st = _bound(fh, sh_, _generation(fh)[0])
            if st is None:
                return None
            read_it = np.zeros(len(st), dtype=bool)          # the sessions the file read as the source holds them
            if tab is not None:
                at, read_it = _places(tab, st[:, 0])
                read_it[read_it] = tab[at[read_it], 3] == st[read_it, 2]
            other = np.flatnonzero(~read_it)
            return st, other, _rows_of(fh, sh_, st, other)
        sh, got = _steady(sp, from_source, wait=False)
        if got is None:
            raise ValueError("%s %s: its source %s holds no table of its rows; the bring-up makes it" % (size, scope, src))
        stab, other, src_rows = got
        gone = np.empty(0, dtype=np.int64) if tab is None else tab[~np.isin(tab[:, 0], stab[:, 0]), 0]
        if tab is not None and not len(other) and not len(gone):   # what it read is what the source holds (the source written again meanwhile)
            return h
        rows = _reduced(columns(src_rows), np.ones(len(src_rows), dtype=bool), size, scope)
        part = np.zeros((len(other), _ENTRY), dtype=np.int64)   # ONE ENTRY FOR EVERY SESSION IT READ: the moment, its first built row, the built identity, the source's
        part[:, 0], part[:, 3] = stab[other, 0], stab[other, 2]
        part[:, 1] = np.searchsorted(rows[:, 0], part[:, 0], side="left")
        own = held_sessions(rows)
        at, there = _places(part, own[:, 0])
        if not there.all():
            raise ValueError("%s %s: a built row lies in no session its source holds" % (size, scope))
        part[:, 2] = _NONE_HELD
        part[at, 2] = own[:, 2]
        tell = lambda first: log_fix(size, scope, first, root)
        if tab is not None:
            return _take_in(path, h, tab, np.concatenate([part[:, 0], gone]), part, rows, tell)
        first = _first_unlike(path, rows) if path.exists() else None   # a file made where none stood logs nothing: a reader read the same rows, made in memory by the same function
        if first is not None:
            tell(first)
        return _new_file(path, dict({"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "src": src}, **_ends(part, len(rows))), rows, part)


def read_ints(size, scope, root=None):
    """A security's whole file as its exact int64 rows [n, 9] (FIELDS) - no refresh, no units: for a reader that copies cells (the dataset)."""
    def whole(fh, h):
        fh.seek(HEADER)
        return np.frombuffer(fh.read(h["rows"] * _ROW), dtype=np.int64).reshape(h["rows"], len(FIELDS))
    h, rows = _steady(path_of(size, scope, root), whole)
    if h is None:
        raise ValueError("%s %s: no candle store file of this format" % (size, scope))
    return rows


class _Unreadable(Exception):
    """A file there with no header this format can read."""


def _market_head(size, scope, rows):
    return {"size": size, "scope": scope, "fields": FIELDS, "scales": SCALES, "null": NULL, "rows": int(len(rows)), "source": pf.MARKET,
            "first": _sessions_of(rows[:1, 0])[0] if len(rows) else None, "last": _sessions_of(rows[-1:, 0])[0] if len(rows) else None}


def _put(size, scope, days, rows, root):
    """A security's rows of the sessions `days` of a whole-market size are `rows` (encode()d, in time order) from now on: taken in by its file
    (_take_in), which is made where there is none. Returns the header."""
    path = path_of(size, scope, root)
    if not path.exists():
        return _new_file(path, _market_head(size, scope, rows), rows, held_sessions(rows))
    h, tab = _table_at(path, wait=False)
    if h is None:                                            # another format, or a write left part done: never over with these sessions alone
        raise _Unreadable(path)
    if tab is None:                                          # rows written by code that knows no table: the one writer makes it from them
        h, tab = _tabled(path, h)
    return _take_in(path, h, tab, _session_stretches(days)[:, 0], held_sessions(rows), rows)


_TAILS = Memo(4096)                               # str(its path) -> (its stat, the tail as this process read it)


TAILS = "tails"                                   # the folder of a size's tails: {size}/tails/{the name's file name}/{session}.tail


def _tails_dir(size, scope, root):
    return _root(root) / size / TAILS / arc.stem(scope)


def tail(size, scope, session, since, rows, reach, asked_at, root=None, arch=None):
    """THE FEED'S REPLY FOR ONE SESSION OF A RECORD ASKED PER NAME, A FILE OF ITS OWN (the feed's reply received and added to the one format; 2026-11-04, A READER NEVER WRITES A NAME'S FILE: a live read
    wrote it into the name's file under the store's locks): `rows` (encode()d; the candles of the trading day so far, none when nothing has traded) with the session, that day's start (`since`), how far the reply reaches and when it was asked,
    replaced whole by the session's next reply. A TAIL IS OF A NAME AND A SESSION: a trading day begins at the moment the one before it ends, while the archive has yet to ask that one to its end - the new day's reply takes nothing of the day before.
    Read while the feed is the holder asked last (_standing). A size kept as whole-market replies has none: its session under way is the market's one reply (put_reply). A frozen instance writes nothing."""
    if market(size, arch):
        raise ValueError("%s %s: the session under way of a whole-market size is the market's one reply, never a file's tail" % (size, scope))
    if XT.frozen():
        return
    d = _tails_dir(size, scope, root)
    with fileio.FileLock(d / "tails.lock"):                  # the refresh takes a tail down under it (take_down_tails): never one just written
        fileio.write_bytes(d / (session + ".tail"), json.dumps({"session": session, "since": int(since), "reach": int(reach), "asked": int(asked_at), "rows": len(rows)}).encode("utf-8") + b"\n" + rows.tobytes())
    _answered(size, scope, root)


def _tail_files(size, scope, root=None):
    """The name's tail files as they stand, by session: [(the path, {session, since, reach, asked, rows (int64 [n, 9])})]. One listing an ask."""
    out = []
    try:
        with os.scandir(_tails_dir(size, scope, root)) as it:
            found = sorted(((e.path, e.stat()) for e in it if e.name.endswith(".tail")), key=lambda x: x[0])
    except FileNotFoundError:                            # none
        return out
    for p, st in found:
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _TAILS.get(p)
        if hit is None or hit[0] != stamp:
            try:
                raw = fileio.read_bytes(p)
            except FileNotFoundError:                    # the refresh took it down between the two
                continue
            cut = raw.index(b"\n")
            d = json.loads(raw[:cut].decode("utf-8"))
            d["rows"] = np.frombuffer(raw, dtype=np.int64, offset=cut + 1, count=d["rows"] * len(FIELDS)).reshape(d["rows"], len(FIELDS))
            hit = (stamp, d)
            _TAILS.put(p, hit)
        out.append((Path(p), hit[1]))
    return out


def archive_asked(size, scope, session, arch=None):
    """The moment (nanoseconds) the archive last asked one session of a name asked per name and held it settled, NEVER when it has not: asked()'s fact for one session, by the archive's own name for it."""
    sec = arc.asked(archive_size(size), scope, arch).get(session)
    return NEVER if sec is None else int(np.rint(sec * XT.NS))


def _feed_holds(size, scope, session, asked_at, arch):
    """THE HOLDER ASKED LAST IS THE ONE READ, said here alone: of a session both the feed and the archive are asked for, whether the feed's answer,
    asked at `asked_at`, is the one read - asked later than the archive last asked the session, or the archive never
    asked it settled. A reply holds the trading day so far, so of two the later holds all the earlier does and what came between. Two moments compared, at every read: no file's being there says it."""
    return int(asked_at) > archive_asked(size, scope, session, arch)   # NEVER lies before every moment


def _standing(size, scope, arch, root):
    """THE TAILS READ OF A NAME ASKED PER NAME, by session: each {session, since, reach, asked, rows} whose session the feed holds (_feed_holds). Its
    reach is HOW FAR THE SESSION IS SEEN: the later of how far its own reply reached (its last candle's end, when that is earlier than the ask less the
    delay) and the archive's last ask less the delay - both true, so what a session was seen through never steps back when the feed is asked. A frozen instance has none."""
    if XT.frozen() or market(size, arch) or not published(size, arch):
        return []
    out = []
    for _p, t in _tail_files(size, scope, root):
        if _feed_holds(size, scope, t["session"], t["asked"], arch):
            last = archive_asked(size, scope, t["session"], arch)
            out.append(dict(t, reach=max(t["reach"], last - arc.FEED_DELAY)) if last != NEVER else t)
    return out


def take_down_tails(arch=None, root=None, failed=None):
    """A TAIL WHOSE SESSION THE ARCHIVE WAS ASKED FOR LATER IS TAKEN DOWN, THE REFRESH PROCESS'S ALONE (bring_up): the log told from its session, then the
    file removed - a kept run may have read the feed's numbers, and only the log says they moved. By looking at the tails, never by a file's work: the
    archive's later ask may have been answered by the same candles, which brings a name's file nothing. Looked at again under the tails' lock, so a reply laid
    meanwhile stands; a reader before it is taken down reads the archive by the same rule (_standing). `failed(size, scope, ex)`: one name's failure, said, the rest going on. -> how many."""
    n = 0
    if XT.frozen():
        return n
    for size in sizes(arch):
        if market(size, arch):
            continue
        d = _root(root) / size / TAILS
        for stem in sorted(os.listdir(d)) if d.exists() else []:
            scope = arc.scope_of(stem)
            try:
                fallen = lambda: [(p, t) for p, t in _tail_files(size, scope, root) if not _feed_holds(size, scope, t["session"], t["asked"], arch)]
                if not fallen():
                    continue
                with fileio.FileLock(d / stem / "tails.lock"):
                    for p, t in fallen():
                        log_fix(size, scope, t["session"], root)
                        fileio.remove(p)
                        n += 1
            except Exception as ex:
                if failed is None:
                    raise
                failed(size, scope, ex)
    return n


def tails_of(size, scope, root=None, arch=None, at=None):
    """The record's sessions read from the feed - [(session, reach, asked_at)] by session, none when none is known (a frozen instance has none: the feed is not its): of a size kept as whole-market replies, the market's reply as of `at` (reply: a name it holds no candle of
    has traded nothing yet, as far as the reply reached); of any other, the tails read of it (_standing)."""
    if XT.frozen():
        return []
    if market(size, arch):
        rp = reply(size, root, at)
        if rp is None:
            return []
        got = rp["index"].get(scope)
        reach = rp["asked"] - arc.FEED_DELAY
        if got is not None:
            reach = min(reach, int(np.max(rp["rows"][got[0]:got[1], 1])))
        return [(rp["session"], reach, rp["asked"])]
    return [(t["session"], t["reach"], t["asked"]) for t in _standing(size, scope, arch, root)]


_REPLIES = Memo(8)                                # str(pointer path) -> (its stat, the reply as this process read it)
_KEPT_REPLIES = Memo(8)                           # str(a kept reply's own file) -> the reply as this process read it (a reply never changes once written)


def _reply_path(size, root):
    return _root(root) / size / "@reply.json"


def reply_lock(size, root=None):
    """The one asker of the market's reply on the machine, across processes (ingest.live_market holds it over the ask and put_reply)."""
    return _reply_path(size, root).with_suffix(".lock")


def _grouped(tickers, rows):
    """A whole-market reply's rows name by name: (the rows in that order, [(the name, its first row, past its last)])."""
    tk = np.array(tickers, dtype=object)
    order = np.lexsort((rows[:, 0], tk)) if len(tk) else np.empty(0, dtype=np.int64)
    tk, rows = tk[order], rows[order]
    cuts = np.flatnonzero(np.r_[True, tk[1:] != tk[:-1]]) if len(tk) else np.empty(0, dtype=np.int64)
    ends = np.r_[cuts[1:], len(tk)]
    return rows, [(tk[a], a, b) for a, b in zip(cuts.tolist(), ends.tolist())]


def put_reply(size, session, since, asked_at, tickers, rows, root=None):
    """THE MARKET'S REPLY, ONE FILE ON THE MACHINE (2026-11-04): every process asked Polygon and parsed the whole market at each feed step, and each name's tail was then written into that name's own file, one lock and one write a name a reply. It is one fact
    of one moment, so it is one file: `rows` (encode()d; tickers[i] the name of rows[i]) laid name by name in {size}/@reply~<asked>.bin, int64 rows [n, 9], what it is (the trading day it is of, that day's start, the moment asked, the file, each name's
    rows) beside it in {size}/@reply~<asked>.json, and the pointer {size}/@reply.json - the newest reply's own words - replaced last. A REPLY'S REACH NAMES IT (2026-11-06): every reply of the session under way stays, so a read as of a moment
    that is a reply's reach reads that reply (reply's `at`); the replies of an earlier session go with the first reply of a new one, and one a process still maps refuses the sweep and goes at a later one. A frozen instance writes nothing."""
    if XT.frozen():
        return
    p = _reply_path(size, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows, names = _grouped(tickers, rows)
    file_ = p.with_name("@reply~%d.bin" % int(asked_at))
    tmp = file_.with_name(file_.name + ".%d.tmp" % os.getpid())
    with open(tmp, "wb") as fh:
        fh.write(rows.tobytes())
    fileio.replace(tmp, file_)
    said = {"session": session, "since": int(since), "asked": int(asked_at), "file": file_.name, "rows": len(rows), "index": {t: [a, b] for t, a, b in names}}
    try:
        was = fileio.read_json(p)["session"]                           # the session the newest reply was of until now
    except FileNotFoundError:
        was = None
    fileio.write_json(file_.with_suffix(".json"), said)
    fileio.write_json(p, said)
    _answered(size, pf.MARKET, root)
    if was == session:
        return
    for old in list(p.parent.glob("@reply~*.bin")) + list(p.parent.glob("@reply~*.json")):
        if old.stem != file_.stem:                                     # the first reply of a session: every other is an earlier session's
            try:
                old.unlink()
            except OSError:
                pass


def reply(size, root=None, at=None):
    """THE MARKET'S REPLY FOR THE SESSION UNDER WAY, as the file holds it: {session, since, asked, index (name -> [first row, past its last]), rows (mapped)} - or None when none was taken, on a frozen instance (the feed is not its) and once its
    session is settled in the pack (the store's own rows are the archive's then). The newest; AS OF `at`, THE MARKET'S WORD THROUGH THAT MOMENT: the latest reply whose reach (the moment it was asked less the feed's delay) does not pass it - a
    moment that is a reply's reach reads that reply (2026-11-06, the sector map: a stretch cut at one reply's reach read one reply however many landed after it); a moment between two reaches the earlier (2026-11-07, a mix's runs stood
    60 s: the warm's and the probe's asks name the moment they began, a past moment inside the session under way, and the newest reply's reach passing it sent every name's day to its own feed ask - a reader reads the world and the market's
    kept replies, only the laying reads the feed); a moment before the session's first reply's reach, none. One stat an ask; read again when the pointer moved, the newer pointer when a sweep took the file from under it."""
    if XT.frozen():
        return None
    p = _reply_path(size, root)
    if at is not None:
        kept = _kept_reply(size, p.with_name("@reply~%d.json" % (int(at) + arc.FEED_DELAY)), root)   # a reach names its reply at once
        if kept is not None:
            return kept
    newest = _newest_reply(size, p, root)
    if at is None or newest is None or newest["asked"] - arc.FEED_DELAY <= int(at):
        return newest
    asked = _asked_through(p, newest, int(at) + arc.FEED_DELAY)
    got = None if asked is None else _kept_reply(size, p.with_name("@reply~%d.json" % asked), root)
    return got if got is not None and got["session"] == newest["session"] else None


def reply_columns(rp):
    """THE MARKET'S REPLY AS ONE TABLE: its rows, every name's, as real-unit columns (columns) - decoded once, kept with the reply they
    were read from (the reply as this process holds it, reply); a name's records are its index's rows of them."""
    got = rp.get("columns")
    if got is None:
        got = rp["columns"] = columns(np.asarray(rp["rows"], dtype=np.int64)) if rp["rows"] is not None and len(rp["rows"]) else columns(np.empty((0, len(FIELDS)), dtype=np.int64))
    return got


def _newest_reply(size, p, root):
    """The newest reply, as its pointer holds it (reply)."""
    for _ in range(3):
        try:
            st = fileio.stat(p)
        except FileNotFoundError:
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _REPLIES.get(str(p))
        if hit is None or hit[0] != stamp:
            d = fileio.read_json(p)
            try:
                d["rows"] = np.memmap(p.with_name(d["file"]), dtype=np.int64, mode="r", shape=(d["rows"], len(FIELDS))) if d["rows"] else np.empty((0, len(FIELDS)), dtype=np.int64)
            except FileNotFoundError:
                continue
            hit = (stamp, d)
            _REPLIES.put(str(p), hit)
        if hit[1]["session"] in (market_state(size, root).get("held") or {}):
            return None
        return hit[1]
    return None


_KEPT_ASKED = {}                                  # str(pointer path) -> (the newest reply's moment, the moments the kept replies beside it were asked, in order): listed again when a newer reply lands


def _asked_through(p, newest, limit):
    """The moment the latest kept reply asked at or before `limit` was asked, or None: the folder's kept replies listed once a newest reply (17 ms over 27,703 entries)."""
    hit = _KEPT_ASKED.get(str(p))
    if hit is None or hit[0] != newest["asked"]:
        got = []
        with os.scandir(p.parent) as it:
            for e in it:
                if e.name.startswith("@reply~") and e.name.endswith(".json"):
                    got.append(int(e.name[len("@reply~"):-len(".json")]))
        hit = _KEPT_ASKED[str(p)] = (newest["asked"], sorted(got))
    k = bisect.bisect_right(hit[1], limit) - 1
    return hit[1][k] if k >= 0 else None


def _kept_reply(size, said, root):
    """A kept reply by its own words' file (put_reply), or None when there is none (no reply asked at that moment, or one swept with its session) or its session is settled."""
    hit = _KEPT_REPLIES.get(str(said))
    if hit is None:
        try:
            d = fileio.read_json(said)
            d["rows"] = np.memmap(said.with_name(d["file"]), dtype=np.int64, mode="r", shape=(d["rows"], len(FIELDS))) if d["rows"] else np.empty((0, len(FIELDS)), dtype=np.int64)
        except FileNotFoundError:
            return None
        hit = d
        _KEPT_REPLIES.put(str(said), hit)
    if hit["session"] in (market_state(size, root).get("held") or {}):
        return None
    return hit


def market_tail(size, root=None, at=None):
    """THE WHOLE MARKET'S REPLY FOR THE SESSION UNDER WAY, AS LAST TAKEN (2026-11-01), or as of `at` (reply): (session, asked_at) - the trading day it is of and the moment it was asked (nanoseconds) - or None (reply)."""
    rp = reply(size, root, at)
    return None if rp is None else (rp["session"], rp["asked"])


class Unread(dict):
    """THE FEED'S ASK THAT FAILED, AS A VALUE (2026-12-15): {session, asked, words} - the trading day it asked, the moment it asked (epoch ns)
    and the failure's own words, untouched. An answer of the feed beside its reply, never raised: the reader still reads what the store holds."""


def _unread_path(size, scope, root):
    """Where the feed's failed ask of a record is kept, beside its answer: the market's reply's ({size}/@reply.unread.json) for a whole-market
    size, a name's tail's for a size asked per name."""
    if scope == pf.MARKET:
        return _reply_path(size, root).with_name("@reply.unread.json")
    p = path_of(size, scope, root)
    return p.with_name(p.name[:-4] + ".unread")


def unread(size, scope, session, asked, words, root=None):
    """THE FEED'S ASK OF A RECORD'S SESSION UNDER WAY FAILED (2026-12-15, a chart three days stale with no word: the failure was swallowed
    where it was born): kept beside the answer it stands for - the market's reply (scope pf.MARKET) or a name's tail - so every process that
    reads that answer reads the failure with it (unread_of); the next answer replaces it (tail, put_reply). -> the Unread. A frozen instance
    asks no feed and keeps none."""
    got = Unread(session=session, asked=int(asked), words=str(words))
    if XT.frozen():
        return got
    p = _unread_path(size, scope, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    fileio.write_json(p, got)
    return got


def _answered(size, scope, root):
    """The feed answered the record (its tail or the market's reply laid): a failure kept before this answer is no longer the feed's last word."""
    try:
        fileio.remove(_unread_path(size, scope, root))
    except FileNotFoundError:
        pass


def unread_of(size, scope, root=None, arch=None):
    """THE FEED'S LAST WORD ON A RECORD'S SESSION UNDER WAY, WHEN IT WAS A FAILURE: the Unread kept for it (of the market's reply for a
    whole-market size, whatever name is read), or None - none kept, an answer for its session asked at its moment or later (a second process's reply, or
    the archive's own ask), or a frozen instance (the feed is not its)."""
    if XT.frozen():
        return None
    mk = market(size, arch)
    try:
        got = Unread(fileio.read_json(_unread_path(size, pf.MARKET if mk else scope, root)))
    except FileNotFoundError:
        return None
    if mk:
        rp = reply(size, root)
        if got["session"] in (market_state(size, root).get("held") or {}) or (rp is not None and rp["asked"] >= got["asked"]):
            return None
        return got
    if any(t["session"] == got["session"] and t["asked"] >= got["asked"] for _p, t in _tail_files(size, scope, root)) or not _feed_holds(size, scope, got["session"], got["asked"], arch):
        return None
    return got


_MSTATE = {}                                      # str(state path) -> (its mtime, the state)
MARKET_CHUNK = 200                                # sessions taken in at once (their candles held as integer rows, not dicts)


def _mstate_path(size, root):
    return _root(root) / size / "@market.json"


def _market_pack(size, arch):
    """The size of the whole-market pack of `size` in the archive as it stands: what its files are laid from (None when there is none)."""
    try:
        return os.path.getsize(arc.path_of(archive_size(size), pf.MARKET, arch))
    except OSError:
        return None


def _laid(st, pb):
    """WHETHER A MARKET STATE HOLDS THE PACK: every reply the pack held when the files were last brought up - the one test (refresh_market, market_laid)."""
    return st["pack_bytes"] == pb


def market_laid(size, arch=None, root=None, lays=False):
    """WHETHER EVERY SECURITY'S FILE OF `size` HOLDS WHAT THE WHOLE-MARKET PACK HOLDS: brought up first where the caller writes the store (lays:
    refresh_market); where it does not, the one test (_laid), read and nothing written."""
    if lays:
        refresh_market(size, arch, root)
        return True
    pb = _market_pack(size, arch)
    return pb is None or _laid(_read_state(_mstate_path(size, root)), pb)


def _market_rows(size, session, place, arch, cal):
    """ONE SESSION OF THE WHOLE MARKET AS THE FRAME AT `place` OF ITS PACK SAYS IT: (the securities, their rows: encode), as every security's file takes them in."""
    cands = arc.in_sessions(arc._results(arc.pages(archive_size(size), pf.MARKET, place, arch)), [session], cal)[session]
    return [c["T"] for c in cands], encode(cands, size, "%s %s %s" % (size, pf.MARKET, session), cal)


_RESTATED = Memo(256)                             # (the pack, size, session, the two frames, the fields) -> what differs between the two: a frame never moves, so neither does this


def market_restated(size, was, fields, arch=None, root=None):
    """WHICH SESSIONS OF THE WHOLE MARKET HOLD OTHER VALUES NOW THAN WHEN THEY WERE READ, in the fields that were read. A session's identity is the
    frame of the pack it was taken in from (market_state's `held`): a pack is only ever added to, so a session still held by the frame `was`
    names ({session: frame}) says what it said, and no frame is opened for it. One held by another frame is asked of the two frames themselves:
    a vendor's reply says a session again for one revised volume, and a reader of closes has nothing to read again. -> {session: words where it is
    newly held, held no more, or one of its frames cannot be read (then it is not known to say the same, and is said to have moved); else {"names": how many securities differ, "fields": the
    fields they differ in, "came": how many the new frame alone holds, "gone": how many the old one alone holds}}, a session that says the same
    of `fields` left out."""
    held, cal, out = market_state(size, root)["held"], XT.Calendar.xnys(), {}
    for d in sorted(d for d in set(held) | set(was) if held.get(d) != was.get(d)):
        if d not in held or d not in was:
            out[d] = "taken in" if d in held else "held no more"
            continue
        key = (str(arc.path_of(archive_size(size), pf.MARKET, arch)), size, d, was[d], held[d], tuple(fields))
        said = _RESTATED.get(key)
        if said is None:
            try:
                said = _RESTATED.put(key, _differs(_market_rows(size, d, was[d], arch, cal), _market_rows(size, d, held[d], arch, cal), fields))
            except (OSError, ValueError, LookupError) as e:
                out[d] = "taken in again, and what it said before cannot be told (%s)" % e
                continue
        if said["names"]:
            out[d] = said
    return out


def _differs(was, now, fields):
    """What two readings of one session ((the securities, their rows) each) say differently in `fields` (market_restated's word of it)."""
    a, b = ({t: k for k, t in enumerate(x[0])} for x in (was, now))
    both = [t for t in a if t in b]
    cols = [FIELDS.index(f) for f in fields]
    other = was[1][[a[t] for t in both]][:, cols] != now[1][[b[t] for t in both]][:, cols] if both else np.zeros((0, len(cols)), dtype=bool)
    came, gone = len(b) - len(both), len(a) - len(both)
    return {"names": int(other.any(axis=1).sum()) + came + gone, "fields": [f for f, x in zip(fields, other.any(axis=0)) if x], "came": came, "gone": gone}


def refresh_market(size, arch=None, root=None, progress=None):
    """EVERY SECURITY'S FILE OF `size` BROUGHT UP TO THE WHOLE-MARKET PACK (see the module's doc): the sessions whose holding frame moved
    since the state (newly held, or corrected) are written into the files of the securities that traded in them - and of those that did
    before a correction and no longer do (their old rows removed). Returns the state {pack_bytes, frames, held, asked, tickers}."""
    if XT.frozen():                                          # THE FROZEN WORLD: the market's state as it is, nothing rewritten
        return _read_state(_mstate_path(size, root))
    mk, asz = pf.MARKET, archive_size(size)
    pb = _market_pack(size, arch)
    if pb is None:
        return None
    sp = _mstate_path(size, root)
    st = _read_state(sp)
    if _laid(st, pb):
        return st
    cal = XT.Calendar.xnys()
    with _writes(), fileio.FileLock(sp.with_suffix(".lock")):
        st = _read_state(sp)
        with arc.still(asz, mk, arch):                       # the state counts only frames the disk keeps, as a name's file does (refresh)
            pb, count, held, asked_ = _market_pack(size, arch), arc.count(asz, mk, arch), arc.held(asz, mk, arch), arc.asked(asz, mk, arch)
        if _laid(st, pb):
            return st
        changed = sorted(d for d, i in held.items() if st["held"].get(d) != i)
        if changed and st["held"]:                           # NO WRITER DECIDES WHETHER A CHANGE DESERVES A NOTE: every session a new frame holds, put again or taken in after the newest, from the first - logged once for every security's file, before it is written; the files made where none stood log nothing
            log_fix(size, mk, changed[0], root)
        tickers = set(st["tickers"])
        for c0 in range(0, len(changed), MARKET_CHUNK):
            chunk = changed[c0:c0 + MARKET_CHUNK]
            tk_all, rows_all, old_tk = [], [], set()
            for d in chunk:
                who, its = _market_rows(size, d, held[d], arch, cal)
                tk_all += who
                rows_all.append(its)
                j = st["held"].get(d)
                if j is not None and j < count:                      # a correction: who traded in the session before (their old rows go if they no longer do)
                    old_tk.update(_market_rows(size, d, j, arch, cal)[0])
            rows, names = _grouped(tk_all, np.concatenate(rows_all) if rows_all else np.empty((0, len(FIELDS)), dtype=np.int64))
            seen = set()

            def put(t, its):
                try:
                    _put(size, t, chunk, its, root)
                except _Unreadable:
                    _whole_from_pack(size, t, arch, root)
            for t, a, b in names:
                seen.add(t)
                put(t, rows[a:b])
            for t in old_tk - seen:
                put(t, np.empty((0, len(FIELDS)), dtype=np.int64))
            tickers |= seen
            if progress is not None:
                progress(min(c0 + MARKET_CHUNK, len(changed)), len(changed))
        st = {"pack_bytes": pb, "frames": count, "held": held, "asked": asked_,
              "tickers": sorted(tickers)}
        sp.parent.mkdir(parents=True, exist_ok=True)
        fileio.write_json(sp, st)
        _MSTATE[str(sp)] = (os.path.getmtime(sp), st)
        return st


def _whole_from_pack(size, scope, arch, root):
    """One security's file of a whole-market size written again from every session the pack holds (a file of another format, or a write left part done)."""
    mk, asz = pf.MARKET, archive_size(size)
    held = arc.held(asz, mk, arch)
    cands = []
    for d in sorted(held):
        cands += [c for c in arc.in_sessions(arc._results(arc.pages(asz, mk, held[d], arch)), [d])[d] if c.get("T") == scope]
    rows = encode(cands, size, "%s %s" % (size, scope))
    path = path_of(size, scope, root)
    first = _first_unlike(path, rows) if path.exists() else None
    if first is not None:                                    # a file of another format written again: from the first session whose rows differ from what it held, as every security's file of the size is logged
        log_fix(size, mk, first, root)
    _new_file(path, _market_head(size, scope, rows), rows, held_sessions(rows))


def _read_state(sp):
    try:
        mt = os.path.getmtime(sp)
    except OSError:
        return {"pack_bytes": 0, "frames": 0, "held": {}, "asked": {}, "tickers": []}
    hit = _MSTATE.get(str(sp))
    if hit and hit[0] == mt:
        return hit[1]
    st = fileio.read_json(sp)
    if "asked" not in st:                            # a state of the earlier format (no moments): taken in again - its sessions unchanged, the moments added
        st = dict(st, pack_bytes=0, asked={})
    _MSTATE[str(sp)] = (mt, st)
    return st


def market_state(size, root=None):
    """The whole-market pack's state as last taken in (no refresh): {pack_bytes, frames, held, asked, tickers}."""
    return _read_state(_mstate_path(size, root))


def _fix_path(root=None):
    return _root(root) / "fixes.jsonl"


_FIX_SEQ = {}                                     # str(log path) -> [the handle held open on it, the bytes read through its last whole line, that line's bytes, its entries, the file it holds]
_FIX_PEN = {}                                     # str(log path) -> the handle this process appends to the log through, held open (_fix_pen)
_FIX_LOCK = threading.Lock()                      # the request threads share a log's one handle: its seek and read are one at a time


def _fixes(root=None):
    """The fix log's entries, in order: [{seq, size, scope, first, at}]. THE LOG IS READ BY WHAT WAS APPENDED, THROUGH ONE HANDLE HELD OPEN
    (2026-11-06: every piece of a run asks it, and the refresh appends about once a second. Parsed whole at each growth it cost 152 to 168 s of
    a run over 693 names; and on this machine opening a file another process has just written waits about a quarter of a second at 6.4 MB,
    unless the process already holds it open - read through a held handle, a growth costs 0.03 ms). The bytes after the last whole line read,
    when the line read last still stands just before them; a log cut or rewritten under that line is read again from its start, and a line
    still being written is read when its end has arrived. The handle stops no one (fileio.open_held): a log deleted, or another file at its
    name, is read from that file's start. The entries are the same as a whole read's."""
    p = _fix_path(root)
    with _FIX_LOCK:
        held = _FIX_SEQ.get(str(p))
        try:
            st = os.stat(p)
        except OSError:
            if held is not None:
                _FIX_SEQ.pop(str(p))[0].close()
            return []
        if held is not None and held[4] != (st.st_ino, st.st_dev):
            _FIX_SEQ.pop(str(p))[0].close()
            held = None
        if held is None:
            fh_ = fileio.open_held(p)
            fs_ = os.fstat(fh_.fileno())
            held = _FIX_SEQ[str(p)] = [fh_, 0, b"", [], (fs_.st_ino, fs_.st_dev)]
            if held[4] != (st.st_ino, st.st_dev):              # the name moved between the look and the open: the next ask opens it again
                return []
        n = st.st_size
        fh, at, last, out = held[:4]
        if n == at:
            return out
        if at and n > at:
            fh.seek(at - len(last))
            got = fh.read(n - at + len(last))
            if got.startswith(last):
                return _fixes_more(held, at, got[len(last):])
        fh.seek(0)
        held[1:4] = [0, b"", []]
        return _fixes_more(held, 0, fh.read(n))


def _fixes_more(held, at, got):
    """The whole lines of `got`, read from byte `at` of the log, added to its entries - and where the next read begins."""
    end = got.rfind(b"\n") + 1
    if end:
        whole = got[:end]
        held[3].extend([json.loads(line) for line in whole.decode("utf-8").splitlines() if line.strip()])   # the entries grow where they stand: a copy of them all at each growth cost 15 ms at 923,000
        held[1:3] = [at + end, whole[whole.rfind(b"\n", 0, len(whole) - 1) + 1:]]
    return held[3]


def _fix_pen(p):
    """THE LOG HELD OPEN TO APPEND BY ITS WRITER (under the log's lock), as its readers hold it to read (_fixes): opened at this process's first
    entry, and again when another file stands at the name or none does."""
    held = _FIX_PEN.get(str(p))
    if held is not None:
        try:
            if os.path.samestat(os.stat(p), os.fstat(held.fileno())):
                return held
        except FileNotFoundError:                    # the log was deleted
            pass
        _FIX_PEN.pop(str(p)).close()
    held = _FIX_PEN[str(p)] = fileio.open_held(p, append=True)
    return held


def log_fix(size, scope, first, root=None):
    """A REWRITE OF DATA ALREADY HELD (2026-10-11): `scope`'s file of `size` is about to take the sessions from `first` again (a correction,
    or a session before its last one arriving late) - appended to the fix log before the rows are written, so a reader that saw the old
    rows always finds the entry (a kept run then starts over, or from before `first`). One write of the whole line, the file's when this returns,
    through a handle held open (_fix_pen: the log closed after each entry was nine tenths of a bring-up's time)."""
    p = _fix_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(p.with_suffix(".lock")):
        seq = len(_fixes(root)) + 1
        line = (json.dumps({"seq": seq, "size": size, "scope": scope, "first": first, "at": time.time()}) + "\n").encode("utf-8")
        if _fix_pen(p).write(line) != len(line):
            raise OSError("the fix log %s took part of an entry" % p)


def fix_seq(root=None):
    """How many fixes the log holds: a reader notes it before it reads, and later asks what came after."""
    return len(_fixes(root))


def fixes_since(seq, root=None):
    """The fixes logged after the `seq`-th."""
    return _fixes(root)[seq:]


def fixes_touching(files, seq, root=None):
    """THE STORE'S CLOCK FOR WHAT IT ANSWERED: the fixes logged after the `seq`-th that rewrote one of `files` - {(size, scope)}
    as a record names the files it read (its files(), the very names the log is written under)."""
    files = set(files)
    return [f for f in fixes_since(seq, root) if (f["size"], f["scope"]) in files]


NEVER = -1                                        # a session never asked
_ASKED = Memo(512)                                # (size, the market state's file) -> (the pack's bytes, the moments by trading day)


def asked(size, scope, arch=None, root=None):
    """WHEN EACH SESSION'S DATA WAS SEEN (2026-10-11): the moment (nanoseconds) the archive last asked each session of `scope` and held it
    settled - by a frame or a confirmation (candles_archive.asked) - as an array by the calendar's trading days, NEVER for one never asked.
    The data of a session reaches no further than that moment less the feed's delay (candles.StoreRecord.reach). A size kept as
    whole-market replies: the pack's moments, as refresh_market took them in; another: the archive's own index of the pack, by trading day
    (candles_archive.by_session)."""
    cal = XT.Calendar.xnys()
    if not published(size, arch):
        size = source_of(size, cal, arch)                 # a kept size's sessions were seen when its source's were
    out = np.full(len(cal.dates), NEVER, dtype=np.int64)
    if not market(size, arch):
        k0, _held, sec = arc.by_session(archive_size(size), scope, arch, cal)
        on = np.flatnonzero(sec > 0)
        out[k0 + on] = np.rint(sec[on] * XT.NS).astype(np.int64)   # the moment itself, never its second: what was seen through it is never less than the feed had said before it (_standing)
        return out
    st = _read_state(_mstate_path(size, root))
    key, ck = st["pack_bytes"], (size, str(_mstate_path(size, root)))
    hit = _ASKED.get(ck)
    if hit is not None and hit[0] == key:
        return hit[1]
    for d, sec in st["asked"].items():
        if cal.has(d):
            out[cal.index(d)] = int(sec) * XT.NS
    _ASKED.put(ck, (key, out))
    return out


def _listed(size, root=None):
    """EVERY FILE OF A SIZE AS ITS FOLDER SAYS IT, in the order of their names: {scope: (the moment it was last written, its length)} - one
    listing, no file opened. The disk says it, whoever wrote: a file written, appended to, replaced or cut is another word from the moment its
    writer closes it, with a reader holding it or not (the rig looks)."""
    try:
        with os.scandir(_root(root) / size) as it:
            found = [(arc.scope_of(e.name[:-4]), e.stat()) for e in it if e.name.startswith("s~") and e.name.endswith(".bin")]
    except FileNotFoundError:                        # no file of this size
        return {}
    return {scope: (st.st_mtime_ns, st.st_size) for scope, st in sorted(found, key=lambda x: x[0])}


def scopes(size, root=None):
    """The securities with a file of `size`."""
    return list(_listed(size, root))


_SAID = {}                                        # str(a size's folder) -> what is known of its files (told.Told), this process's one table of it (_told)
_COMPARED = ("frames", "src", "src_id", "id")     # what a bring-up compares of a header (_behind_pack, _current)


def _said_code():
    """The identity of the code that reads what _said keeps."""
    import kept                                              # the one identity of code; imported here - it reads this store
    return kept.code_id(_said, _told, _table_at, _steady, _head_at, _bound, _generation, _file_version, _listed)


def _told(size, root):
    """WHAT IS KNOWN OF A SIZE'S FILES, by this process and by those before it (told.py): what each one's header and table said (_said), under its
    folder's word of it, in a table beside them ({size}/@said~..told) that the bring-up alone leaves."""
    d = _root(root) / size
    if str(d) not in _SAID:
        _SAID[str(d)] = told.Told(d, "@said", d, _said_code(), lambda said: json.dumps(said, separators=(",", ":")).encode("utf-8"), lambda raw: tuple(json.loads(raw)))
    return _SAID[str(d)]


def _said(size, scope, root, listed):
    """WHAT A FILE'S HEADER AND TABLE SAY (_table_at, the table bound and unread; of the header what is compared), THE FILE OPENED ONLY WHEN ITS
    FOLDER SAYS IT IS ANOTHER THAN THE ONE LAST OPENED, by this process or one before it (`listed`: _listed's word, taken before; _told). Kept
    under what was looked at, so no writer has to say that it wrote. The folder's word is the part of a file's version (_file_version)
    that can be read without opening it: the generation cannot, and fileio.TICK stands in for it."""
    def read():
        h, bound = _table_at(path_of(size, scope, root), False)
        return (None if h is None else {k: h[k] for k in _COMPARED if k in h}), bound
    word = listed.get(scope)
    return read() if word is None else fileio.under_word(_told(size, root), scope, word, read)   # no file when its folder was listed: nothing to keep under


def _start_at(fh, k):
    fh.seek(HEADER + k * _ROW)
    return struct.unpack("<q", fh.read(8))[0]


PIECE_ROWS = 8192                                    # rows a read takes at once between two checks of the asking job (72 bytes a row: 590 KB)


UNDER_WAY = _digest(b"the session under way")    # what a read answers of the session under way (the market's reply, the name's tail): the feed's candles, which have no identity - equal to no settled session's, so a keeper that laid them reads the session again once it settles, whatever it settles to


def read(size, scope, t0, t1, arch=None, root=None, at=None):
    """The rows starting in [t0, t1) (nanoseconds) as real-unit columns {start, end: int64; o h l c v vw n: float64 with NaN for none}: A READER NEVER WRITES A NAME'S FILE (2026-11-04: the first reader after a re-asked month rewrote the name's file and every kept size of it
    under the store's one lock, a cluster pane paying for every member it ever had: an ask stood 2,684 s, 1,212 s of it on that lock, and stopped 1,319 s after its cancel). The file as the last bring-up left it; a session the pack holds and the file lacks, from the pack, in memory;
    the session under way from the market's reply (as of `at`: reply) or the name's tails; a session the vendor revised, as the pack says it from the moment it does (_behind). Empty columns when it holds none.
    A built file current with its source and the source with its pack is read as its rows alone: two headers, no entry of a table loaded."""
    return _read(size, scope, t0, t1, arch, root, at, False)[0]


def _read_settled(size, scope, t0, t1, arch, root):
    """read of what the archive holds alone, whatever the feed answered since: what a file built from this one is made of (_behind)."""
    return _read(size, scope, t0, t1, arch, root, None, False, False)[0]


def read_reading(size, scope, t0, t1, arch=None, root=None, at=None):
    """A READ AND WHAT IT WAS MADE OF, ONE GENERATION: (read's columns, its reading - reading's [n, 2] for the same read, the identities of
    exactly the rows answered, the file's rows and table read as one generation (_steady), the sessions behind it made once for both)."""
    return _read(size, scope, t0, t1, arch, root, at, True)


def reading(size, scope, t0, t1, arch=None, root=None, at=None):
    """WHAT A READ OF [t0, t1) IS MADE OF NOW, SESSION BY SESSION, THE STORE'S ONE WORD FOR IT: [n, 2] int64 in time order - each session the
    read answers whose first moment lies in the stretch, its first moment and its identity (held_sessions: a digest of its rows exactly as
    stored), only sessions answered with rows; the session under way (the market's reply or the name's tail) UNDER_WAY. Where the file's
    table is bound its entries say it and no row is read; a session the pack holds and the file lacks, held_sessions of the rows made in
    memory the way the bring-up makes them (_behind), so the bring-up that writes it changes no identity; a table not bound (rows written
    by code that knows no table), held_sessions of the file's rows, which is the table's definition. A keeper that laid a read remembers
    read_reading's answer and compares it with this one: equal, session by session, exactly when the store answers what it read."""
    return _read(size, scope, t0, t1, arch, root, at, None)[1]


def _read(size, scope, t0, t1, arch, root, at, want, feed=True):
    """read (want False), read_reading (True), reading (None: no row read where the table is bound). What it reads from is said by `version`: a source added here is a word added there.
    EACH SESSION FROM ITS ONE HOLDER: a session the feed holds (_standing; the market's reply) is its reply's rows, and no row of it is taken from the file or the pack, wherever in the stretch it lies.
    `feed` False: of the archive alone (_read_settled). A file built from another is made of what the archive holds, and answers that: which record a day is read from is the record's to say (candles.StoreRecord._days)."""
    t1 = XT.by_now(t1)                                       # no row begun after now (a frozen instance's now is its pinned moment; the wall clock holds no later row): the instance's one cut
    t0 = int(t0)
    empty = {f: np.empty(0, dtype=np.int64 if f in ("start", "end") else np.float64) for f in FIELDS}
    path = path_of(size, scope, root)
    rp = reply(size, root, at) if feed and market(size, arch) else None   # THE SESSION UNDER WAY IS THE MARKET'S ONE REPLY, or the name's tails
    if rp is not None:
        got = rp["index"].get(scope)
        under = [(rp["session"], np.asarray(rp["rows"][got[0]:got[1]], dtype=np.int64) if got is not None else None)]
    else:
        under = [(t["session"], t["rows"]) for t in _standing(size, scope, arch, root)] if feed else []
    fed = _session_stretches([d for d, _rows in under])      # the sessions the feed holds, as moments
    on = (fed[:, 0] < t1) & (fed[:, 1] > t0)
    under, fed = [u for u, o in zip(under, on) if o], fed[on]
    whole = _whole_sessions_end(t0, t1) if want is not False else t1   # a reading names whole sessions: the rows of one cut at the end are read through its end
    built = not published(size, arch)

    def settled_of(fh, h_):                                  # the rows, and the table where it is asked: one generation
        g = _generation(fh)[0]
        if want is False:
            bound = _bound(fh, h_, g, False) if built else None
            current = bool(bound) and _current_with_pack(size, scope, h_, arch, root)
            return _rows_in(fh, h_, t0, t1), (None if current or not bound else _bound(fh, h_, g)), current
        tab_ = _bound(fh, h_, g)
        rows_ = _rows_in(fh, h_, t0, t1) if want else None
        own_ = None
        if tab_ is None:                                     # rows written by code that knows no table: what its table would be, from the rows
            got_ = _rows_in(fh, h_, t0, whole)
            own_ = held_sessions(got_) if got_ is not None else np.empty((0, _ENTRY), dtype=np.int64)
        current = built and tab_ is not None and _current_with_pack(size, scope, h_, arch, root)
        return rows_, (tab_, own_), current
    try:
        h, got = _steady(path, settled_of)
    except FileNotFoundError:
        h, got = None, None
    if h is None and market(size, arch) and path.exists():   # no pack of its own to read through: said at the pane, and asked of the refresh
        want_file(size, scope, root)
        raise ValueError("%s %s: its file is of another format, or a write was left part done; the refresh writes it again" % (size, scope))
    settled, tabs, current = (None, None, False) if got is None else got
    tab = tabs if want is False else (None if tabs is None else tabs[0])
    behind, newer = _behind(size, scope, h, tab, current, path, arch, root, t0, whole)
    ours = lambda m, by=fed: m if m is None or not len(by) or not len(m) else m[~_inside(m[:, 0], by)]   # the rows (or entries) of the sessions another holder is not read for: the feed's, and of the file's those the pack says anew
    settled, behind = ours(ours(settled), newer), ours(behind)
    rd = None
    if want is not False:
        held = tab if tab is not None else (None if tabs is None else tabs[1])
        parts_ = [] if held is None else [ours(ours(held[(held[:, 0] >= t0) & (held[:, 0] < t1)]), newer)[:, [0, 2]]]
        if behind is not None and len(behind):
            mine = held_sessions(behind)
            parts_.append(mine[(mine[:, 0] >= t0) & (mine[:, 0] < t1)][:, [0, 2]])
        if len(fed):                                         # the sessions the feed holds: no identity
            parts_.append(np.column_stack([fed[:, 0], np.full(len(fed), UNDER_WAY, dtype=np.int64)]))
        rd = np.concatenate(parts_) if parts_ else np.empty((0, 2), dtype=np.int64)
        rd = rd[rd[:, 1] != _NONE_HELD]
        rd = rd[np.argsort(rd[:, 0], kind="stable")]
        if want is None:
            return None, rd
    if behind is not None and whole != t1:
        behind = behind[behind[:, 0] < t1]
    fed_rows = [rows_[(rows_[:, 0] >= t0) & (rows_[:, 0] < t1)] for _d, rows_ in under if rows_ is not None]
    pieces = [x for x in (settled, behind, *fed_rows) if x is not None and len(x)]
    m = np.concatenate(pieces) if len(pieces) > 1 else (pieces[0] if pieces else None)
    if m is None:
        return empty, rd
    if len(pieces) > 1 and (np.diff(m[:, 0]) < 0).any():
        m = m[np.argsort(m[:, 0], kind="stable")]
    return columns(m), rd


class _BeingWritten(Exception):
    """A file met while its writer is at it, or left part done by one that died: it has no version now."""


class Look:
    """THE STORE AS ONE LOOK FINDS IT: what reads of any number of names are answered from (version), each fact found once and no file opened - a
    file by its folder's word (_listed), the whole folder in one listing. The folder's word is the part of a file's version that can be read
    without opening it (_said's rule): a file written within the last fileio.TICK may be written again inside one tick of the disk's clock, its
    length the same, so its word here carries the look's own moment and equals no other look's. What is written after a look is the next
    look's to find, so a look is made for one piece of work and let go: what is kept under its words was read after they were found."""

    def __init__(self, arch=None, root=None):
        self.arch, self.root, self.at, self._found = arch, root, time.time_ns(), {}
        self.place = str(arch if arch is not None else paths.ARCHIVE), str(_root(root))   # the archive and the store looked at

    def once(self, key, find):
        """find()'s answer, found once in this look."""
        if key not in self._found:
            self._found[key] = find()
        return self._found[key]

    def file(self, size, scope):
        """The word of a name's file of `size`, None where there is none."""
        word = self.once(("files", size), lambda: _listed(size, self.root)).get(scope)
        return word if word is None or self.at - word[0] > fileio.TICK else word + (self.at,)

    def source(self, size):
        """The published size a file of `size` is made of: itself, or the one it is built from."""
        return self.once(("source", size), lambda: size if published(size, self.arch) else source_of(size, None, self.arch))

    def market(self, size):
        return self.once(("market", size), lambda: market(size, self.arch))

    def pack(self, size, scope):
        """_pack's word of the pack `size`'s file is brought up from: (its frames, moved by every ask that held a session settled; the newest that brought one anything new)."""
        src = self.source(size)
        return self.once(("pack", src, None if self.market(src) else scope), lambda: _pack(src, scope, self.arch, self.root))

    def feed(self, size, scope, at=None):
        """The feed's answers a read of a published size takes, by session: the market's reply as of `at`, or the name's tails (_standing)."""
        if not self.market(size):
            return _standing(size, scope, self.arch, self.root)
        rp = self.once(("reply", size, at), lambda: reply(size, self.root, at))
        return [] if rp is None else [rp]


class _Opened(Look):
    """A LOOK THAT OPENS EACH FILE: its version as written (_file_version), true at any moment and under a writer's hand - for a reader of a few names while the store is being written."""

    def file(self, size, scope):
        try:
            with fileio.open_read(path_of(size, scope, self.root), 0) as fh:
                g = _generation(fh)[0]
                if g & 1:
                    raise _BeingWritten
                return _file_version(fh, g)
        except FileNotFoundError:
            return None


def version(size, scope, t0, t1, arch=None, root=None, at=None, look=None):
    """WHAT A READ OF [t0, t1) IS ANSWERED FROM, LOOKED AT AND NEVER STAMPED: (the words, whether the stretch reaches a session the feed is
    still filling). Equal words at two moments: read answers the same rows at both. The words: the file as the look finds it (`look`: many
    names at once from the folders' listings, Look; without one each file is opened, _Opened), and of a file built from another its source's; the newest frame of the pack that holds a session settled
    (both an append-only list's: a frame that holds one stands after every frame before it, so any session newly held or put again moves
    it, and a confirmation, which holds nothing, does not); and, where the stretch reaches a session the feed holds, the market's reply as of
    `at` or each of the name's tails read, by the moment it was asked - a built size's source's too, as they stand now: the days they hold are the
    source's to serve (candles.StoreRecord._days). None while a file is being written, or was left part done by a writer that died:
    nothing read then is kept. No writer is asked to say that it wrote."""
    look = look or _Opened(arch, root)
    src = look.source(size)
    try:
        words = [(z, look.file(z, scope)) for z in dict.fromkeys((size, src))]
    except _BeingWritten:
        return None
    words.append(look.pack(size, scope)[1])
    t1 = XT.by_now(t1)
    fed = [(u["session"], int(u["asked"]), len(u["rows"])) for u in (look.feed(size, scope, at) if src == size else look.feed(src, scope)) if int(u["since"]) < t1]
    return tuple(words + fed), bool(fed)


def _whole_sessions_end(t0, stop):
    """The end of the last session beginning before `stop` (at least `stop`): a reading's rows are its sessions' whole rows."""
    if stop <= t0:
        return stop
    return max(stop, int(_session_stretches(list(_sessions_of([stop - 1])))[0, 1]))


def _current_with_pack(size, scope, h, arch, root):
    """A BUILT FILE BEHIND NOTHING: current with its source (two headers, each beside its table, unread) and the source with its pack."""
    src = source_of(size, None, arch)
    sh, sbound = _table_at(path_of(src, scope, root), False)
    return _current(h, True, src, sh, sbound) and (market(src, arch) or not _behind_pack(sh, _pack(src, scope, arch, root)))


_LACKS = Memo(budget=64 * 1024 * 1024, weigh=lambda v: 4 * v[2].nbytes)   # str(path) -> (what it read: the pack's newest frame and what the file holds, the sessions the file lacks, their stretches)
_BEHIND = Memo(budget=256 * 1024 * 1024, weigh=lambda v: v[3].nbytes)   # str(path) -> (what it read, as _LACKS's, the first of the lacking sessions made, past the last, their rows in the file's cells)


def _behind(size, scope, h, tab, current, path, arch, root, t0, t1):
    """THE SESSIONS THE PACK SAYS OTHERWISE THAN THE FILE, OR THE FILE DOES NOT HOLD: (their rows in [t0, t1), those sessions as moments [n, 2] - the read takes no row of them from the file, so a session the pack now says with
    no candle has none; None and none where it is behind nothing). Made in memory the way the file would make them (encode from the pack; a kept size _reduced from its source), written nowhere, kept here while what they were made from stands; what memory holds grows, so a making that reads a name's history at growing moments pays one reduce in all.
    What lies behind a file between two bring-ups (an old month asked just now, a day just taken in, a day asked again and answered with more: THE HOLDER ASKED LAST IS THE ONE READ, and it is the pack - its answer is read from the moment it stands, not from the bring-up's) and a file not made yet. A file not there is asked of the refresh (want_file).
    A published file: the pack's own derivation, the sessions of the frames it has not seen. A file built from another (`tab` its table of the read's generation, None where not bound or not loaded): behind nothing when `current` (_current_with_pack, asked by the read in the same generation: two headers, no entry loaded); else the sessions whose identity
    in the source, as its file holds it, is not the one the built file read, or that the source's own file is behind for (a table not bound: those it holds no row of). A reader never makes a table: where its source's is not bound it asks the pack, as it always has."""
    nothing = None, np.empty((0, 2), dtype=np.int64)
    still = XT.frozen()                                      # THE FROZEN WORLD reads the machine's file as it is: what the archive was answered since is not its - only a session the file holds nothing of is read from the pack
    if market(size, arch):
        return nothing
    own = published(size, arch)
    if not own and not keepable(size, arch):
        raise ValueError("%s: a size made of trading days is reduced from the day candles on each read, never kept" % size)
    if current:                                              # a built file current with its source, and the source with its pack (the read's own word)
        return nothing
    src = size if own else source_of(size, None, arch)
    pack = _pack(src, scope, arch, root)
    if not pack[0]:
        return nothing
    if h is None:
        want_file(size, scope, root)
    if own:
        n = 0 if h is None or pack[0] < h["frames"] else h["frames"]
        if h is not None and not _behind_pack(h, pack):
            return nothing
        key = (pack[1], n, still)
    else:
        n = 0
        read_it = tab is not None and h.get("src") == src          # its table says which identity of each session it read
        sh = _head(path_of(src, scope, root)) if read_it and path_of(src, scope, root).exists() else None
        key = (pack[1], None if h is None else ((h["src_id"], None if sh is None else (sh["id"], sh.get("frames"))) if read_it else ("rows", h["rows"], os.stat(path).st_mtime_ns)), still)
    hit = _LACKS.get(str(path))
    if hit is None or hit[0] != key:
        places = _held_frames(src, scope, arch, root)          # by what the archive holds alone: a session the feed holds is told apart by the read, every read (_read)
        lack = sorted(d for d, i in places.items() if i >= n)
        if not own and read_it:                                # those the built file read otherwise than the source has them now, or never read
            sh, stab = _table_at(path_of(src, scope, root))
            seen = 0 if sh is None or stab is None else sh["frames"] if pack[0] >= sh.get("frames", pack[0] + 1) else pack[0] if market(src, arch) else 0   # the frames the source's own file took in (a whole market's file is brought up with the state its pack is read by)
            now_ = {} if stab is None else dict(zip(_sessions_of(stab[:, 0]).tolist(), stab[:, 2].tolist()))
            read_ = dict(zip(_sessions_of(tab[:, 0]).tolist(), tab[:, 3].tolist()))
            lack = [x for x in lack if x not in read_ or (not still and (places[x] >= seen or now_.get(x) != read_[x]))]
        spans = _session_stretches(lack)
        if h is not None and (still if own else not read_it):   # those the file holds no row of
            none = [k for k in range(len(lack)) if read_rows(path, int(spans[k, 0]), int(spans[k, 1]))[1] is None]
            lack, spans = [lack[k] for k in none], spans[none]
        hit = (key, lack, spans)
        _LACKS.put(str(path), hit)
    lack, spans = hit[1], hit[2]
    i0, i1 = int(np.searchsorted(spans[:, 1], t0, side="right")), int(np.searchsorted(spans[:, 0], t1, side="left"))
    if i0 >= i1:
        return nothing

    def made(a, b):
        if own:
            return encode(arc.read_sessions(archive_size(size), scope, lack[a:b], arch), size, "%s %s" % (size, scope))
        cols = _read_settled(src, scope, int(spans[a, 0]), int(spans[b - 1, 1]), arch, root)
        return _reduced(cols, _inside(cols["start"], spans[a:b]), size, scope)
    kept_ = _BEHIND.get(str(path))
    a, b, rows = kept_[1:] if kept_ is not None and kept_[0] == hit[0] else (i0, i0, np.empty((0, len(FIELDS)), dtype=np.int64))
    if i0 < a or i1 > b:
        rows = np.concatenate(([made(i0, a)] if i0 < a else []) + [rows] + ([made(b, i1)] if i1 > b else []))
        a, b = min(a, i0), max(b, i1)
        _BEHIND.put(str(path), (hit[0], a, b, rows))
    return rows[(rows[:, 0] >= t0) & (rows[:, 0] < t1)], spans[i0:i1]


def _rows_in(fh, h, t0, t1):
    """The open file's rows starting in [t0, t1), or None when it holds none: in pieces, the asking job checked between them."""
    n = h["rows"]
    if not n:
        return None

    def first_at_or_after(tv):
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if _start_at(fh, mid) < tv:
                lo = mid + 1
            else:
                hi = mid
        return lo
    a, b = first_at_or_after(t0), first_at_or_after(t1)
    if b <= a:
        return None
    fh.seek(HEADER + a * _ROW)
    import derivations as _dv
    chunks = []
    for i in range(a, b, PIECE_ROWS):                 # A READ IS PIECES OF ROWS, the asking job checked between them (2026-10-14): one rule for every record - a few hundred kilobytes a piece, so a cancelled ask stops within a disk read's worth under any load (a piece of 128 trading days was 128 rows of one record and 50,000 of another)
        _dv.check()
        k = min(PIECE_ROWS, b - i)
        chunks.append(np.frombuffer(fh.read(k * _ROW), dtype=np.int64).reshape(k, len(FIELDS)))
    return chunks[0] if len(chunks) == 1 else np.concatenate(chunks)


def read_rows(path, t0, t1):
    """(the file's header, its rows starting in [t0, t1) or None), both of one generation (_steady); (None, None) when it has no file or no header to read."""
    try:
        return _steady(path, lambda fh, h: _rows_in(fh, h, t0, t1))
    except FileNotFoundError:
        return None, None


def columns(m):
    """Integer rows [n, 9] as real-unit columns {start, end: int64; o h l c v vw n: float64 with NaN for none}."""
    out = {"start": m[:, 0].copy(), "end": m[:, 1].copy()}
    for j, f in enumerate(FIELDS[2:], 2):
        col = m[:, j].astype(np.float64)
        col[m[:, j] == NULL] = np.nan
        out[f] = col / SCALES[f]
    return out


def head(size, scope, root=None):
    """A file's header as the last bring-up left it, None when it has no file of this format. What a reader asks: it writes nothing."""
    try:
        return _steady(path_of(size, scope, root), None)[0]
    except FileNotFoundError:
        return None


WANTED_FILES = {}                                 # (size, scope) -> True: the files of this process's reads that found none


def want_file(size, scope, root=None):
    """A name's file of a size it has none of, asked for by a read here: a note in this process's memory, as a cube's want is (world.want). The serving program answers /wants from it and the refresh makes the file (bring_up), so a suite or a script makes no file of the machine's, whatever it reads: no mark exists to write. It reads through _behind meanwhile."""
    if asking.allowed():                                     # a read that may not ask for more wants nothing made: it is answered through the pack, as this one is
        WANTED_FILES[(size, scope)] = True


def bring_up(log=print, arch=None, root=None, asked=()):
    """THE REFRESH PROCESS BRINGS THE FILES UP, AFTER TAKING REPLIES IN (2026-11-04): each file that exists of a size asked per name to its pack, each kept file to its source, each file the serving program's reads asked for (`asked`, the refresh's queue). A pass costs what moved: every file is compared, and only one its folder says was written since it was last opened, by this process or one before it, is opened (_said, _told). A pack nobody read gets no file. One name's failure is said and the rest go on. A frozen instance has nothing to do here. -> {what it did}."""
    done = {"tails": 0, "files": 0, "kept": 0, "wanted": 0, "failed": 0}
    if XT.frozen():
        return done
    t0 = t_said = time.time()

    def failed(size, scope, ex):
        done["failed"] += 1
        log("the store: %s %s: %s: %s" % (size, scope, type(ex).__name__, str(ex)[:200]))

    def up(size, scope, kind, behind):
        """One name's file looked at, and brought up where it is behind: what either raises is that name's failure."""
        nonlocal t_said
        try:
            if behind():
                done[kind] += refresh(size, scope, arch, root) is not None
        except Exception as ex:
            failed(size, scope, ex)
        if time.time() - t_said > 60:
            t_said = time.time()
            log("the store: %s (%.0f s)" % (done, time.time() - t0))

    def keep(size):
        """What was learned of a size's files left for the next process, size by size: a pass stopped part done leaves the sizes it finished."""
        try:
            _told(size, root).keep()
        except Exception as ex:
            failed(size, "@said", ex)
    done["tails"] = take_down_tails(arch, root, failed)       # first, by looking at the tails: the log told before the files are brought up
    for size in sizes(arch):                                 # EVERY FILE OF EVERY SIZE HAS ITS TABLE: a whole market's file is brought up by refresh_market, and made its table here where it has none
        mk = market(size, arch)
        files = _listed(size, root)

        def behind():
            h, bound = _said(size, scope, root, files)
            return h is None or bound is None or (not mk and _behind_pack(h, _pack(size, scope, arch, root)))
        for scope in files:
            up(size, scope, "files", behind)
        keep(size)
    for size in kept_sizes(root, arch):
        src = source_of(size, None, arch)
        files, sources = _listed(size, root), _listed(src, root)   # the sources as they stand now: an earlier size's bring-up may have written one
        for scope in files:
            up(size, scope, "kept", lambda: not _current(*_said(size, scope, root, files), src, *_said(src, scope, root, sources)))
        keep(size)
    wanted = {}
    for size, scope in asked:
        wanted.setdefault(size, []).append(scope)
    for size, names in wanted.items():
        files = _listed(size, root)
        for scope in names:
            up(size, scope, "wanted", lambda: _said(size, scope, root, files)[0] is None)
    log("the store brought up: %s in %.0f s" % (done, time.time() - t0))
    return done


def sessions(size, scope, arch=None, root=None):
    h = head(size, scope, root)
    return (h["first"], h["last"]) if h and h["rows"] else None


def _holder_selftest(chk):
    """THE HOLDER ASKED LAST IS THE ONE READ, on a hand archive and store: Tuesday's minutes of T kept by the archive once Tuesday settled, then the feed and
    the archive asked in turn through the evening - a tail rising and falling again and again - and over the day's turn."""
    import scratch
    cal, td, size = XT.Calendar.xnys(), Path(scratch.folder(prefix="orchard-holder-")), "1m"
    A, S = td / "archive", td / "store"
    mon, tue, wed = "2025-03-03", "2025-03-04", "2025-03-05"
    built = XT.size_named(5, "minute")
    end, quiet = int(XT.parts_ns(cal, wed)[3]), lambda *_: None

    def bar(day, hhmm, c):
        return {"t": XT.et(day, hhmm) // _MS, "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": 10.0, "vw": c, "n": 1}

    def packed(day, bars, at):
        arc.add({"size": archive_size(size), "scope": "T", "url": "u", "asked": {"from": day, "to": day}, "asked_at": at / XT.NS, "got_at": at / XT.NS, "pages": [json.dumps({"results": bars}).encode()]}, A)

    def fed(day, bars, at):
        rows = encode(bars, size, "rig", cal)
        tail(size, "T", day, int(XT.parts_ns(cal, day)[0]), rows, min([at - arc.FEED_DELAY] + [int(x) for x in rows[-1:, 1]]), at, S, A)

    def closes(z=size):
        return list(read(z, "T", 0, end, A, S)["c"])

    def looked():
        """What the two say now: each session's identity (a reading, and the same of a read), and version's words."""
        a_, b_ = reading(size, "T", 0, end, A, S), read_reading(size, "T", 0, end, A, S)[1]
        return a_.tolist(), np.array_equal(a_, b_), version(size, "T", 0, end, A, S)
    settled = arc.settled_at(tue, cal)
    step = 10 * arc.FEED_LEN
    day_bars = [bar(tue, "09:30", 2.0), bar(tue, "15:59", 3.0)]
    packed(mon, [bar(mon, "09:30", 1.0)], arc.settled_at(mon, cal) + XT.NS)
    packed(tue, day_bars, settled + XT.NS)
    refresh(size, "T", A, S)
    refresh(built, "T", A, S)
    was, seq, late = looked(), fix_seq(S), []
    chk("the hand case: Monday and Tuesday settled, read from the file, a reading what a read is made of", closes() == [1.0, 2.0, 3.0] and closes(built) == [1.0, 2.0, 3.0] and was[1] and not was[2][1], (closes(), closes(built), was))
    unmade = XT.size_named(2, "minute")                      # a size no file is kept of yet: made in memory at each read
    turns = []
    for k in range(4):                                           # THE EVENING: the feed asked, then the archive asked again - twice answered by the very same candles, twice by what came since
        late = late + [bar(tue, "16:%02d" % (20 + k), 4.0 + k)]
        t_feed, t_pack = settled + (2 * k + 1) * step, settled + (2 * k + 2) * step
        words_was, b_held = looked()[2], closes(unmade)
        of_built = lambda: [version(built, "T", 0, end, A, S), version(built, "T", 0, end, A, S, look=Look(A, S))]   # a built file's words: its source's tail among them, whichever way the files are looked at
        built_was = of_built()
        fed(tue, day_bars + late, t_feed)
        _LACKS.clear(), _BEHIND.clear()                           # as a process that read nothing before the tail rose: what it makes now is what it keeps after the fall
        m_up = closes(unmade)
        up, tails_up, c_up, b_up = looked(), tails_of(size, "T", S, A), closes(), closes(built)
        built_up = of_built()
        bring_up(quiet, A, S)
        stands = len(_tail_files(size, "T", S)) == 1 and closes() == c_up
        now_ = day_bars + (late if k % 2 else late[:max(k, 0)])     # k even: what the pack already holds (an equal reply, a confirmation)
        packed(tue, now_, t_pack)
        built_down = of_built()
        down, c_down, on_disk, seq_d = looked(), closes(), len(_tail_files(size, "T", S)), fix_seq(S)
        m_down = closes(unmade)
        b_down = closes(built)                                    # before the bring-up: the built file's reader reads what the archive says now too
        done = bring_up(quiet, A, S)
        b_down = b_down == closes(built) == [1.0, 2.0, 3.0] + ([] if k == 0 else [5.0] if k < 3 else [7.0])
        after, again = looked(), take_down_tails(A, S)
        turns.append({"built words": all(u_[0] not in (w_[0], d_[0]) and u_[1] and not w_[1] and not d_[1] for w_, u_, d_ in zip(built_was, built_up, built_down)),
                      "up": c_up == [1.0, 2.0, 3.0] + [4.0 + j for j in range(k + 1)] and up[1] and up[2][1] and up[0][1][1] == UNDER_WAY and [x[0] for x in tails_up] == [tue] and tails_up[0][2] == t_feed,
                      "built": b_up == [1.0, 2.0, 3.0] + ([] if k < 2 else [5.0]) and closes(built)[:3] == [1.0, 2.0, 3.0], "stands": stands, "unmade": m_up == b_held and m_down == closes(size)[:1] + list({XT.span(cal, x["t"] * _MS, unmade)[0]: x["c"] for x in now_}.values()), "words": len({repr(x) for x in (words_was, up[2], down[2])}) == 3 or (k % 2 == 0 and words_was[0] == down[2][0] != up[2][0]),
                      "down": b_down and c_down == [1.0, 2.0] + [x["c"] for x in now_[1:]] and on_disk == 1 and tails_of(size, "T", S, A) == [] and not down[2][1] and down[1] and down[0][1][1] != UNDER_WAY,
                      "taken": done["tails"] == 1 and _tail_files(size, "T", S) == [] and fixes_since(seq_d, S)[0]["first"] == tue and again == 0 and closes() == c_down and after[0] == down[0],
                      "equal": k % 2 == 1 or done["files"] == 0, "n": [(f["size"], f["first"]) for f in fixes_since(seq_d, S)]})
    chk("THE HOLDER ASKED LAST IS THE ONE READ: four times over one evening the feed asked after the archive is read - every candle once, the one after the close among them, the session with no identity and its moment among the read's words - and stands through a bring-up",
        all(t_["up"] and t_["stands"] for t_ in turns), turns)
    chk("...the archive asked later is read from that ask on, the older tail still on the disk: by the two moments, whether it answered the same candles or more", all(t_["down"] for t_ in turns), turns)
    chk("...the refresh then takes the tail down: the log told from its session once, the file gone, a second look finding nothing; after an equal reply no name's file is brought up", all(t_["taken"] and t_["equal"] for t_ in turns) and [t_["n"] for t_ in turns] == [[(size, tue)], [(size, tue)] * 2 + [(built, tue)]] * 2, turns)
    chk("...a file built from the minutes answers what the archive holds alone, the tail standing or not - one with no file yet too, made in memory", all(t_["built"] and t_["unmade"] for t_ in turns), turns)
    chk("...and every rise and fall moves the words a read is answered from, back to the very ones they were when the archive answered the same", all(t_["words"] for t_ in turns), turns)
    chk("...OF A FILE BUILT FROM THE MINUTES TOO: the days its source's tail holds are the source's to serve, so a tail's rise and its fall move the built file's words, by a look that opens the files and by one that lists them", all(t_["built words"] for t_ in turns), turns)
    ids_a = looked()[0]
    fed(tue, day_bars + late, settled + 9 * step)
    ids_b = looked()[0]
    packed(tue, day_bars + late, settled + 10 * step)
    chk("...AND THE IDENTITY MOVES BOTH WAYS: with the tail's rise and back with its fall to the very one it had, no other session's with it", looked()[0] == ids_a and ids_a[0] == ids_b[0] and ids_a[1] != ids_b[1], (ids_a, ids_b, looked()[0]))
    take_down_tails(A, S)
    # AN OLDER TAIL, AND ONE ASKED AT THE ARCHIVE'S OWN MOMENT
    fed(tue, day_bars, settled + 10 * step - 1)
    old = tails_of(size, "T", S, A)
    fed(tue, day_bars, settled + 10 * step)
    chk("a tail asked before the archive, or at its very moment, is not read: the archive's is", old == [] and tails_of(size, "T", S, A) == [] and closes() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0], (old, closes()))
    # HOW FAR THE SESSION IS SEEN: never back, never past what either saw
    fed(tue, day_bars[:1], settled + 11 * step)
    thin = tails_of(size, "T", S, A)[0][1]
    fed(tue, day_bars + late + [bar(tue, "18:10", 9.0)], settled + 12 * step)
    full = tails_of(size, "T", S, A)[0][1]
    chk("A SESSION IS SEEN THROUGH THE LATER OF THE TWO: a reply whose last candle ended in the morning leaves it seen as far as the archive's ask saw, less the delay; one whose last candle ended after that, through that candle",
        thin == settled + 10 * step - arc.FEED_DELAY and full == XT.et(tue, "18:11") and full <= settled + 12 * step - arc.FEED_DELAY, (thin, full, settled))
    # THE DAY'S TURN
    turn = int(XT.parts_ns(cal, tue)[3])
    fed(tue, day_bars + late + [bar(tue, "19:59", 10.0)], turn - arc.FEED_LEN)
    fed(wed, [], turn + arc.FEED_DELAY + arc.FEED_LEN)
    two = [x[0] for x in tails_of(size, "T", S, A)]
    c_two = closes()
    fed(wed, [bar(wed, "00:01", 11.0)], turn + arc.FEED_DELAY + 120 * XT.NS)
    c_two2, r_two, only_wed = closes(), looked(), list(read(size, "T", turn, end, A, S)["c"])
    packed(tue, day_bars + late + [bar(tue, "19:59", 10.0)], turn + arc.FEED_DELAY + 300 * XT.NS)
    c_wed, one = closes(), [x[0] for x in tails_of(size, "T", S, A)]
    n_wed = take_down_tails(A, S)
    base = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 10.0]
    chk("THE DAY'S TURN: the new day's reply takes nothing of the day before - two tails of one name stand at once, every candle once, both sessions without identity",
        two == [tue, wed] and c_two == base and c_two2 == base + [11.0] and only_wed == [11.0] and r_two[1] and [x[1] for x in r_two[0][1:]] == [UNDER_WAY] * 2, (two, c_two, c_two2, only_wed, r_two))
    chk("...the archive asked for the day that ended, that day is the archive's and the new one still the feed's; the refresh takes down the one", c_wed == base + [11.0] and one == [wed] and n_wed == 1 and [t["session"] for _p, t in _tail_files(size, "T", S)] == [wed], (c_wed, one, n_wed))
    unread(size, "T", tue, turn + arc.FEED_DELAY + 290 * XT.NS, "refused", S)
    old_un = unread_of(size, "T", S, A)
    # A REPLY LAID WHILE THE REFRESH TAKES THE OLDER ONE DOWN
    fed(tue, day_bars, turn + arc.FEED_DELAY + 200 * XT.NS)
    real, laid, seq_r = fileio.FileLock, [], fix_seq(S)

    def lock(path, *a, **k):
        if Path(path).name == "tails.lock" and not laid:
            laid.append(1)
            fed(tue, day_bars, turn + arc.FEED_DELAY + 400 * XT.NS)
        return real(path, *a, **k)
    fileio.FileLock = lock
    try:
        n_r = take_down_tails(A, S)
    finally:
        fileio.FileLock = real
    chk("a reply laid between the refresh's look and its lock stands: nothing taken down, nothing logged", laid == [1] and n_r == 0 and fix_seq(S) == seq_r and [x[0] for x in tails_of(size, "T", S, A)] == [tue, wed], (laid, n_r, tails_of(size, "T", S, A)))
    # THE FEED'S FAILURE, BY THE SAME RULE
    said = []
    for at in (300, 500):                                        # before the archive's last ask is over (it was asked at 300 s), and after every answer
        unread(size, "T", tue, turn + arc.FEED_DELAY + at * XT.NS, "refused", S)
        said.append(unread_of(size, "T", S, A) is not None)
    chk("a failure of the feed is its last word only when asked after the archive and after its own reply", old_un is None and said == [False, True], (old_un, said))


def rig_aged(root):
    """A rig's store files under `root` as they stand once a while has passed since they were written: a file just written has no word of its own yet (fileio.TICK)."""
    for p_ in Path(root).rglob("s~*.bin"):
        st = os.stat(p_)
        os.utime(p_, ns=(st.st_atime_ns, st.st_mtime_ns - 10 * fileio.TICK))


def _pass_selftest(chk):
    """A PASS COSTS WHAT MOVED: three names' files of a published size and two built ones, and the files of a whole market, on a hand archive and
    store - what a bring-up opens counted, and every way a file or its pack can move while nobody says so, by this process or another."""
    import scratch
    import subprocess
    import sys
    cal, td = XT.Calendar.xnys(), Path(scratch.folder(prefix="orchard-pass-"))
    A, S, quiet = td / "archive", td / "store", lambda *_: None
    days = [x for x in cal.dates if x >= "2025-03-03"][:4]
    src, whole, built = arc.FEED_SIZE, "1D", [XT.size_named(5, "minute"), XT.size_named(15, "minute")]
    names, every = ["A", "B", "C"], [src] + built

    def reply_(asz, scope, day, c, **more):
        at = arc.settled_at(day, cal) / XT.NS + 60
        bar = lambda hhmm, x: dict({"t": XT.et(day, hhmm) // _MS, "o": x, "h": x + 0.5, "l": x - 0.5, "c": x, "v": 10.0, "vw": x, "n": 1}, **more)
        return {"size": asz, "scope": scope, "url": "u", "asked": {"from": day, "to": day}, "asked_at": at, "got_at": at, "pages": [json.dumps({"results": [bar("09:30", c), bar("09:31", c + 1)] if not more else [bar("09:30", c)]}).encode()]}

    def closes(z, name):
        return read_ints(z, name, S)[:, 5].tolist()

    def aged():
        rig_aged(S)

    def passed():
        """A bring-up, and the files of the store it opened."""
        opened, was = [], fileio.open_read

        def counted(path, *a, **k):
            if Path(path).suffix == ".bin":
                opened.append("%s %s" % (Path(path).parent.name, arc.scope_of(Path(path).stem)))
            return was(path, *a, **k)
        fileio.open_read = counted
        try:
            return bring_up(quiet, A, S), sorted(set(opened))
        finally:
            fileio.open_read = was

    def elsewhere(code, *args):
        """Another process does it, and says nothing."""
        return subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(Path(__file__).resolve().parent), code)] + [str(x) for x in args], check=True, timeout=120, stdout=subprocess.PIPE, text=True).stdout

    def born():
        """passed() with nothing in this process's memory of the store or the archive: what a process just born knows, without its two seconds of making the calendar."""
        for memory in (_SAID, _HEADS, _SIZES, _KEPT, _MARKET, _TAILS, _LACKS, _BEHIND, _MSTATE, arc._SCAN, arc._TOLD):
            memory.clear()
        return passed()

    def another():
        """passed() by another process, truly just born: it knows what the disk tells it and nothing else."""
        did, opened = json.loads(elsewhere("import json, candle_store as cs, fileio; from pathlib import Path\nopened, was = set(), fileio.open_read\n"
            "def counted(path, *a, **k):\n    p = Path(path)\n    if p.suffix == '.bin':\n        opened.add('%s %s' % (p.parent.name, cs.arc.scope_of(p.stem)))\n    return was(path, *a, **k)\n"
            "fileio.open_read = counted\ndid = cs.bring_up(lambda *_: None, sys.argv[1], sys.argv[2])\nprint(json.dumps([did, sorted(opened)]))", A, S).splitlines()[-1])
        return did, opened
    arc.add(dict(reply_(archive_size(whole), pf.MARKET, days[0], 7.0, T="A")), A)
    refresh_market(whole, A, S)
    for k, n in enumerate(names):
        arc.add(reply_(archive_size(src), n, days[0], 10.0 * (k + 1)), A)
        for z in every:
            refresh(z, n, A, S)
    all_ = sorted(["%s %s" % (z, n) for z in every for n in names] + ["%s A" % whole])
    aged()
    first, again = passed(), passed()
    none = {"tails": 0, "files": 0, "kept": 0, "wanted": 0, "failed": 0}
    chk("A PASS COSTS WHAT MOVED: a store nothing is known of has every file of every size opened once, the next pass opens none", first == (none, all_) and again == (none, []), (first, again))
    after_ = another()
    chk("...A PROCESS JUST BORN KNOWS WHAT THE ONE BEFORE IT LEARNED: its first pass over a store where nothing moved opens no file", after_ == (none, []) and born() == (none, []), after_)
    chk("...the files of a size are listed as their folder says them: every one, its moment and length the file's own", all(_listed(z, S) == {n: (os.stat(path_of(z, n, S)).st_mtime_ns, os.stat(path_of(z, n, S)).st_size) for n in scopes(z, S)} for z in every + [whole])
        and scopes(src, S) == names and _listed(XT.size_named(7, "minute"), S) == {}, [_listed(z, S) for z in every])
    arc.add(reply_(archive_size(src), "B", days[1], 50.0), A)
    grew, after = passed(), passed()
    chk("...one name's pack grew: its files are brought up in that very pass, no other name's opened; the next pass opens those written and writes nothing",
        grew[0] == dict(none, files=1, kept=2) and {x.split()[1] for x in grew[1]} == {"B"} and after[0] == none and {x.split()[1] for x in after[1]} <= {"B"} and all(closes(z, "B")[-1] == 51_000_000 for z in every), (grew, after))
    aged()
    passed()
    # A PACK MOVED WHILE NO PASS RAN, BY ANOTHER PROCESS - met by the process that looked before, and by one just born
    (td / "reply.json").write_text(json.dumps(dict(reply_(archive_size(src), "C", days[1], 60.0), pages=None)), encoding="utf-8")
    (td / "page.json").write_bytes(reply_(archive_size(src), "C", days[1], 60.0)["pages"][0])
    elsewhere("import json, candles_archive as a; from pathlib import Path\na.add(dict(json.loads(Path(sys.argv[1]).read_text()), pages=[Path(sys.argv[2]).read_bytes()]), sys.argv[3])", td / "reply.json", td / "page.json", A)
    other = passed()
    arc.add(reply_(archive_size(src), "A", days[1], 70.0), A)
    fresh_ = another()
    chk("...a pack another process added to is met at the first pass after, by the process that looked before and by one just born", other[0] == dict(none, files=1, kept=2) and fresh_[0] == dict(none, files=1, kept=2) and {x.split()[1] for x in fresh_[1]} <= {"A", "C"} and closes(built[1], "C")[-1] == 61_000_000 and closes(built[1], "A")[-1] == 71_000_000, (other, fresh_))
    # A TABLE MISSING OR BROKEN, AND ROWS REPLACED WHERE THEY STAND, BY ANOTHER PROCESS WHILE A READER HOLDS THE FILE OPEN
    hurt = {"its table cut off": "import os\nos.truncate(sys.argv[1], os.path.getsize(sys.argv[1]) - 8)",
            "its table's bytes other ones, the length the same": "f = open(sys.argv[1], 'r+b'); f.seek(-16, 2); f.write(b'12345678'); f.close()",
            "a header of another format": "f = open(sys.argv[1], 'r+b'); f.write(b'OCS0'); f.close()"}
    found = {}
    for what, code in hurt.items():
        for z in every + [whole]:
            aged()
            passed()
            fresh = closes(z, "A")
            with open(path_of(z, "A", S), "rb"):
                elsewhere(code, path_of(z, "A", S))
                made = _listed(z, S)["A"]
            broken = _table_at(path_of(z, "A", S), False)[1] is None
            did = passed()
            found[what, z] = broken and did[0]["files"] + did[0]["kept"] == 1 and did[0]["failed"] == 0 and _table_at(path_of(z, "A", S))[1] is not None and closes(z, "A") == fresh and made != _listed(z, S)["A"]
    chk("...a file whose table is missing or broken is found by the next pass and made again, at every size, a whole market's too - written by another process, its length the same or not, a reader holding it", len(found) == 12 and all(found.values()), found)
    # WHAT MOVED WHILE NO PROCESS WATCHED, MET BY THE FIRST PASS OF ONE JUST BORN: that file alone opened (and the file it is built from or that is built from it)
    flip = "f = open(sys.argv[1], 'r+b'); f.seek(-16, 2); f.write(b'12345678'); f.close()"
    dies = "import os\nf = open(sys.argv[1], 'r+b', 0); f.seek(%d); f.write(%r); os._exit(0)" % (_GEN_AT, _GENERATION.pack(7, 0.0))
    other_file = "import os, shutil\nshutil.copyfile(sys.argv[1], sys.argv[1] + '.tmp')\nf = open(sys.argv[1] + '.tmp', 'r+b'); f.seek(-16, 2); f.write(b'12345678'); f.close()\nos.replace(sys.argv[1] + '.tmp', sys.argv[1])"
    unwatched = {}
    for what, code in {"written where it stands": flip, "another file of the same length put in its place": other_file, "a write its writer died in": dies, "deleted": "import os\nos.remove(sys.argv[1])"}.items():
        aged()
        passed(), passed()
        had = closes(src, "B")
        elsewhere(code, path_of(src, "B", S))
        did = another() if code is flip else born()
        unwatched[what] = (sum(did[0].values()) == 1 and did[0]["failed"] == 0 and {x.split()[1] for x in did[1]} == {"B"} and _table_at(path_of(src, "B", S))[1] is not None and closes(src, "B") == had, did)
    aged()
    passed(), passed()
    arc.add(reply_(archive_size(src), "NEW", days[0], 30.0), A)
    elsewhere("import candle_store as cs, os\ncs.refresh(sys.argv[1], 'NEW', sys.argv[2], sys.argv[3]); p = cs.path_of(sys.argv[1], 'NEW', sys.argv[3]); os.truncate(p, os.path.getsize(p) - 8)", src, A, S)
    did = born()
    unwatched["a file of a name there was none of"] = (did == (dict(none, files=1), ["%s NEW" % src]) and closes(src, "NEW") == [30_000_000, 31_000_000], did)
    fileio.remove(path_of(src, "NEW", S))
    chk("...each way a file moves while no process watches is met by the first pass of one just born, no other name's file opened", len(unwatched) == 5 and all(x[0] for x in unwatched.values()), unwatched)
    # THE SAME INSIDE ONE TICK OF THE DISK'S CLOCK: the moment and the length the last process saw
    aged()
    passed(), passed()
    p_, now_ = path_of(src, "B", S), time.time_ns()
    os.utime(p_, ns=(now_, now_))
    passed()
    was = _listed(src, S)["B"]
    elsewhere(flip + "\nimport os; os.utime(sys.argv[1], ns=(int(sys.argv[2]), int(sys.argv[2])))", p_, now_)
    same, did = _listed(src, S)["B"] == was, born()
    chk("...a file written again at the very moment its folder told the process before, its length the same, is met by one just born", same and did[0] == dict(none, files=1) and _table_at(p_)[1] is not None, (same, did))
    # WHAT IS KNOWN THAT MAY NOT BE BELIEVED IS NOTHING KNOWN: every file of its size opened, and it is known again
    aged()
    passed(), passed()
    t_, run_was = _told(src, S).path, told.procs.system_started
    lie = None, None                                          # what every file said, told wrong: believed, each would be brought up again

    def lied(of=S / src, code=None, run=run_was):
        """A table that says it, for the files of `of`, read by `code`, in `run` of the system; the sound one taken away."""
        t_.unlink(missing_ok=True)
        told.procs.system_started = run
        try:
            x = told.Told(S / src, "@said", of, code or _said_code(), _told(src, S).pack, _told(src, S).unpack)
        finally:
            told.procs.system_started = run_was
        for n, word in _listed(src, S).items():
            x[n] = word, lie
        x.keep()
        return x.path
    whole_look = (none, ["%s %s" % (src, n) for n in names])
    mute, seen = lambda: None, {}
    for what, kw in {"another folder's": {"of": S / "other"}, "other code's": {"code": "0" * 32}, "another run of the system's": {"run": lambda: 1}, "of a system that did not say its run": {"run": mute}}.items():
        at_path = lied(**kw)
        did = another() if what == "other code's" else born()
        seen[what] = (did == whole_look and born() == (none, []), did)
        if at_path != t_:
            at_path.unlink()
    lied(run=mute)
    told.procs.system_started = mute
    try:
        did = born(), born()
    finally:
        told.procs.system_started = run_was
    seen["this system not saying its run"] = ([x[0] for x in did] == [none, none] and [[y for y in x[1] if y.startswith(src + " ")] for x in did] == [whole_look[1]] * 2, did)
    born()
    t_.unlink()
    did = born()
    seen["missing"] = (did == whole_look and t_.exists(), did)
    t_.write_bytes(b"?" + t_.read_bytes()[1:])
    did = born()
    seen["torn"] = (did == whole_look and born() == (none, []), did)
    chk("...what is known that is torn, missing, another folder's, other code's, of another run of the system or of one that did not say which it was is nothing known: that size's files are opened, and it is known again", len(seen) == 7 and all(x[0] for x in seen.values()), seen)
    lied()
    did = born()
    chk("...the rig's own check: the same words under the right name are believed", did[0]["files"] == len(names) and did[0]["failed"] == 0, did)
    t_.unlink()
    born()
    at_ = {z: os.stat(_told(z, S).path).st_mtime_ns for z in every + [whole]}
    passed(), born()
    chk("...a pass that learned nothing writes no table", at_ == {z: os.stat(_told(z, S).path).st_mtime_ns for z in every + [whole]}, at_)
    # THE PACKS ARE THE ARCHIVE'S TO KNOW (candles_archive.keep): what it left, the store's pass asks there
    arc.keep(A)
    packs, open_was = [], fileio.open_read
    fileio.open_read = lambda p_, *a: (packs.append(Path(p_).suffix), open_was(p_, *a))[1]
    try:
        born()
    finally:
        fileio.open_read = open_was
    chk("...no pack is opened either, once the archive's own pass left what it learned of them: a table a size and one of the packs, read once each", ".pack" not in packs and packs.count(".told") == len(every) + 1 + 1, packs)
    # A TABLE THAT CANNOT BE WRITTEN: that failure said, the files brought up all the same
    t_.unlink()
    t_.mkdir()
    os.truncate(path_of(src, "A", S), os.path.getsize(path_of(src, "A", S)) - 8)
    said = []
    _SAID.clear()
    did = bring_up(said.append, A, S)
    t_.rmdir()
    chk("...a table that cannot be written is a failure said, and no file waits for it", did["files"] == 1 and did["failed"] >= 1 and any("%s @said" % src in x for x in said) and _table_at(path_of(src, "A", S))[1] is not None, (did, said))
    # A SOURCE WRITTEN IN THE MIDDLE OF A PASS: one built file wants its table, and its name's pack grows as it is brought up
    os.truncate(path_of(built[1], "B", S), os.path.getsize(path_of(built[1], "B", S)) - 8)
    aged()
    for z in (src, built[0]):
        _said(z, "B", S, _listed(z, S))
    real, grown = globals()["refresh"], []

    def meanwhile(size, scope, *a, **k):
        if (size, scope) == (built[1], "B") and not grown:
            grown.append(arc.add(reply_(archive_size(src), "B", days[3], 90.0), A))
        return real(size, scope, *a, **k)
    globals()["refresh"] = meanwhile
    try:
        mid = passed()
    finally:
        globals()["refresh"] = real
    chk("...a source brought further on in the middle of a pass is met by every built size after it in that pass", grown == [True] and built[1] < built[0] and mid[0] == dict(none, kept=2) and all(closes(z, "B")[-1] == 91_000_000 for z in every), (grown, mid, {z: closes(z, "B")[-1] for z in every}))
    # WRITTEN AGAIN INSIDE ONE TICK OF THE DISK'S CLOCK: the same moment, the same length
    passed()
    p_ = path_of(src, "C", S)
    now_ = time.time_ns()
    os.utime(p_, ns=(now_, now_))
    passed()
    was = _listed(src, S)["C"]
    with open(p_, "r+b") as fh:
        fh.seek(-16, 2)
        fh.write(b"12345678")
    os.utime(p_, ns=(now_, now_))
    lately = Look(A, S).file(src, "C"), Look(A, S).file(src, "C")
    same, did = _listed(src, S)["C"] == was, passed()
    chk("...a file written again at the very moment its folder said, its length the same, is found", same and did[0]["files"] == 1 and _table_at(p_)[1] is not None, (same, did))
    aged()
    one_, two_ = Look(A, S), Look(A, S)
    chk("...so a file just written has no word two looks share, one that has stood has (Look)", lately[0] != lately[1] and one_.file(src, "C") == two_.file(src, "C") is not None and one_.file(src, "NONE") is None, (lately, one_.file(src, "C")))
    # ONE NAME'S FILE THAT CANNOT BE READ: its failure is said, the names after it go on
    aged()
    passed()
    for z in (src, whole):
        sound = path_of(z, "A", S).read_bytes()
        with open(path_of(z, "A", S), "r+b") as fh:
            fh.seek(8)
            fh.write(b"?")
        arc.add(reply_(archive_size(src), "C", days[2 + (z == whole)], 92.0), A)
        said = []
        try:
            torn = bring_up(said.append, A, S)
        except ValueError as ex:
            torn = dict(none, stopped=str(ex))
        chk("...a name whose header cannot be read is that name's failure, said by name; the names after it are brought up in the same pass (%s)" % ("a whole market's file" if z == whole else "a name's own"),
            torn["failed"] >= 1 and torn["files"] == 1 and torn["kept"] == 2 and any("%s A:" % z in x for x in said) and closes(built[0], "C")[-1] == 93_000_000 and _sessions_of(read_ints(src, "C", S)[-1:, 0])[0] == days[2 + (z == whole)], (torn, said))
        path_of(z, "A", S).write_bytes(sound)
    # WHAT WAS ASKED FOR, AND A FROZEN INSTANCE
    aged()
    passed()
    fileio.remove(path_of(built[0], "C", S))
    want = bring_up(quiet, A, S, asked=[(built[0], "C"), (built[1], "C"), (src, "NONE")])
    chk("...a file asked for that is gone is made, one that stands is not", want == dict(none, wanted=1) and closes(built[0], "C")[-1] == 93_000_000, want)
    arc.add(reply_(archive_size(src), "C", days[2], 95.0), A)
    bytes_, pin = {str(x): x.read_bytes() for x in S.rglob("s~*.bin")}, XT._PINNED
    try:
        XT._PINNED = str(int(XT.parts_ns(cal, days[3])[3]) // _MS)
        froze = passed()
    finally:
        XT._PINNED = pin
    chk("...a frozen instance does nothing: no file opened, none written", froze == (none, []) and bytes_ == {str(x): x.read_bytes() for x in S.rglob("s~*.bin")}, froze)


def _log_selftest(chk):
    """THE FIX LOG WRITTEN THROUGH ONE HANDLE: what its other readers and writers find while it is held."""
    import scratch
    import subprocess
    import sys
    cal, td = XT.Calendar.xnys(), Path(scratch.folder(prefix="orchard-log-"))
    A, S, size = td / "archive", td / "store", arc.FEED_SIZE
    days = [x for x in cal.dates if x >= "2025-03-03"][:3]
    p, opened, real = _fix_path(S), [], fileio.open_held
    lib = "import sys; sys.path.insert(0, %r); import candle_store as cs; from pathlib import Path; S = Path(sys.argv[1])\n" % str(Path(__file__).resolve().parent)

    def counted(path, append=False):
        opened.append(append)
        return real(path, append)
    other = subprocess.Popen([sys.executable, "-c", lib + "for line in sys.stdin:\n    print(cs.fix_seq(S), (cs.fixes_since(0, S) or [{}])[-1].get('scope'), flush=True)", str(S)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    fileio.open_held = counted
    seen = []
    try:
        for k in range(6):
            log_fix(size, "N%d" % k, days[0], S)
            other.stdin.write("?\n")
            other.stdin.flush()
            seen.append(other.stdout.readline().split())
        once = list(opened)
        # a log deleted, and another file at its name, while it is held to append
        fileio.remove(p)
        gone = p.exists()
        log_fix(size, "AFTER", days[0], S)
        again = [(f["seq"], f["scope"]) for f in fixes_since(0, S)]
        p.unlink(missing_ok=True)
        fileio.write_text(p, json.dumps({"seq": 1, "size": size, "scope": "OTHER", "first": days[0], "at": 1.0}) + "\n")
        log_fix(size, "LAST", days[0], S)
        put = [(f["seq"], f["scope"]) for f in fixes_since(0, S)]
    finally:
        fileio.open_held = real
        other.stdin.close()
        other.wait(60)
    chk("THE FIX LOG IS HELD OPEN BY ITS WRITER: six entries, the log opened to append once", once.count(True) == 1, once)
    chk("...another process finds each entry the moment log_fix returns, the writer still holding the log", seen == [[str(k + 1), "N%d" % k] for k in range(6)], seen)
    chk("...a log deleted while held is begun again, another file at its name is the one appended to", not gone and again == [(1, "AFTER")] and put == [(1, "OTHER"), (2, "LAST")], (gone, again, put))
    writers = [subprocess.Popen([sys.executable, "-c", lib + "print('ready', flush=True); sys.stdin.readline()\nfor k in range(150):\n    cs.log_fix(sys.argv[3], '%s%d' % (sys.argv[2], k), '2025-03-03', S)", str(S), w, size], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for w in "XY"]
    for w in writers:
        w.stdout.readline()
    for w in writers:
        w.stdin.write("go\n")
        w.stdin.flush()
    for k in range(50):
        log_fix(size, "Z%d" % k, days[0], S)
    ended = [w.wait(120) for w in writers]
    lines = [json.loads(x) for x in p.read_bytes().decode("utf-8").split("\n")[:-1]]
    chk("...three processes append at once, each through its own handle: every entry whole, none lost, each with its own place in the log",
        ended == [0, 0] and [f["seq"] for f in lines] == list(range(1, 353)) and {f["scope"] for f in lines[2:]} == {"X%d" % k for k in range(150)} | {"Y%d" % k for k in range(150)} | {"Z%d" % k for k in range(50)} and fix_seq(S) == 352, (ended, len(lines), fix_seq(S)))
    # THE ENTRY BEFORE THE ROWS: at the moment a file's rows are touched, the log on the disk already names them
    bar = lambda day, c: {"t": XT.et(day, "09:30") // _MS, "o": c, "h": c, "l": c, "c": c, "v": 1.0, "vw": c, "n": 1}

    def packed(day, c):
        at = arc.settled_at(day, cal) / XT.NS + 60
        arc.add({"size": archive_size(size), "scope": "T", "url": "u", "asked": {"from": day, "to": day}, "asked_at": at, "got_at": at, "pages": [json.dumps({"results": [bar(day, c)]}).encode()]}, A)
    packed(days[0], 1.0)
    refresh(size, "T", A, S)
    was, told = globals()["_in_place"], []

    def looking(path):
        told.append(json.loads(p.read_bytes().decode("utf-8").split("\n")[-2]))
        return was(path)
    globals()["_in_place"] = looking
    try:
        packed(days[1], 2.0)
        refresh(size, "T", A, S)
    finally:
        globals()["_in_place"] = was
    chk("...an entry is the log's, whole, before a row it speaks of is touched", [(f["scope"], f["first"]) for f in told] == [("T", days[1])], told)


def _selftest():
    """A temporary archive and store; replies built by hand; the calendar's real sessions."""
    import scratch
    fails = []
    read_plain = globals()["read"]

    def read(size_, scope_, t0_, t1_, arch_=None, root_=None, at=None):         # the store's own tests: the file brought up, then read
        refresh(size_, scope_, arch_, root_)
        return read_plain(size_, scope_, t0_, t1_, arch_, root_, at)

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    td = Path(scratch.folder(prefix="orchard-cstore-"))
    A, S = td / "archive", td / "store"
    cal = XT.Calendar.xnys()
    d = [x for x in cal.dates if x >= "2025-03-03"][:8]
    M1 = XT.span(cal, XT.parts_ns(cal, d[0])[1], "1m")[1] - XT.parts_ns(cal, d[0])[1]   # one minute, as the one cut measures it
    END = 2 ** 62

    _holder_selftest(chk)
    _pass_selftest(chk)
    _log_selftest(chk)

    def tail_of(*a, **k):                                    # the newest of its sessions read from the feed
        return (tails_of(*a, **k) or [None])[-1]

    def ns(day, k):                                          # the k-th minute of a session
        return XT.parts_ns(cal, day)[1] + k * M1

    def ms(day, k):                                          # ... as Polygon stamps it (milliseconds)
        return ns(day, k) // _MS

    def rep(scope, frm, to, cands, asked=None):
        t = arc.settled_at(to, cal) // XT.NS + 60 if asked is None else asked
        return {"size": "1minute", "scope": scope, "url": "u", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": cands}).encode()]}

    def bar(day, k, c, v=100.5, vw=None):
        return {"t": ms(day, k), "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": v, "vw": c if vw is None else vw, "n": 4}
    arc.add(rep("R", d[0], d[1], [bar(d[0], 0, 10.0), bar(d[0], 389, 10.25), bar(d[1], 0, 11.0, v=36371.557158, vw=11.000001)]), A)
    got = read("1m", "R", 0, END, A, S)
    chk("built from the archive: every row, numbers exact (fractional shares, six-decimal VWAPs, the trade count); each row its minute's start and end in nanoseconds",
        list(got["c"]) == [10.0, 10.25, 11.0] and got["v"][2] == 36371.557158 and got["vw"][2] == 11.000001 and list(got["n"]) == [4, 4, 4]
        and list(got["start"]) == [ns(d[0], 0), ns(d[0], 389), ns(d[1], 0)] and list(got["end"] - got["start"]) == [M1] * 3, got)
    chk("a window reads only the rows starting in it", list(read("1m", "R", ns(d[0], 389), ns(d[1], 0), A, S)["c"]) == [10.25])
    refresh("1m", "R", A, S)
    arc.add(rep("R", d[2], d[3], [bar(d[2], 5, 12.0), bar(d[3], 7, 13.0)]), A)
    h1 = refresh("1m", "R", A, S)
    chk("later sessions are appended, the earlier rows untouched", h1["rows"] == 5 and h1["last"] == d[3] and h1["first"] == d[0]
        and list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.0, 12.0, 13.0])
    log_appends = [(f["scope"], f["first"]) for f in fixes_since(0, S)]
    arc.add(rep("R", d[1], d[1], [bar(d[1], 0, 11.5)]), A)        # Polygon corrects an earlier session
    chk("a correction of an earlier session: the newest frame's candles read", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0])
    chk("THE FIX LOG, NO WRITER DECIDING: the file made where none stood logs nothing; later sessions appended are logged from the first of them, the correction of an earlier one from its first session",
        log_appends == [("R", d[2])] and [(f["size"], f["scope"], f["first"]) for f in fixes_since(0, S)] == [("1m", "R", d[2]), ("1m", "R", d[1])] and fix_seq(S) == 2, fixes_since(0, S))
    mid = (XT.parts_ns(cal, d[5])[1] // XT.NS) + 30 * 60
    arc.add(rep("R", d[4], d[5], [bar(d[4], 1, 14.0), bar(d[5], 2, 15.0)], asked=mid), A)
    chk("a frame asked inside a session adds the sessions it holds settled, never the one under way",
        list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0])
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.5)]), A)
    chk("...and once it settles, it is appended", list(read("1m", "R", 0, END, A, S)["c"])[-2:] == [15.0, 15.5])
    arc.add(rep("R", d[5], d[5], [bar(d[5], 2, 15.0), bar(d[5], 3, 15.75), bar(d[5], 380, 16.0)]), A)   # the last session asked again: an after-hours candle more, a price revised
    chk("a correction of the file's last session: its rows replaced at the tail, every earlier row untouched", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.0, 13.0, 14.0, 15.0, 15.75, 16.0]
        and sessions("1m", "R", A, S) == (d[0], d[5]))
    # AN EQUAL REPLY MAKES NO FILE WORK: a file is behind its pack by the frames that bring a session anything, never by the pack's bytes
    import threading
    AQ, SQ, said_q, zq = td / "archive_eq", td / "store_eq", lambda *_: None, sizes(A)[0]   # the size the archive holds, whatever it is
    first_q = [bar(d[0], 0, 1.0), bar(d[1], 0, 2.0)]
    settled_q = arc.settled_at(d[2], cal) // XT.NS
    seen_q = lambda: int(asked(zq, "EQ", AQ, SQ)[cal.index(d[1])]) // XT.NS
    reads_q = lambda: list(read_plain(zq, "EQ", 0, END, AQ, SQ)["c"])
    word_of_q = lambda: version(zq, "EQ", 0, END, AQ, SQ)
    pack_q, path_q = arc.path_of(archive_size(zq), "EQ", AQ), path_of(zq, "EQ", SQ)
    arc.add(rep("EQ", d[0], d[1], first_q, asked=settled_q), AQ)
    refresh(zq, "EQ", AQ, SQ)
    raw_q, word_q, bytes_q = path_q.read_bytes(), word_of_q(), pack_q.stat().st_size
    arc.add(rep("EQ", d[0], d[1], first_q, asked=settled_q + 600), AQ)
    did_q = bring_up(said_q, AQ, SQ)
    chk("AN EQUAL REPLY MAKES NO FILE WORK: the vendor asked again and answering the same moves the moment each session was seen; no file is brought up, the file's bytes and a read's words as they were",
        pack_q.stat().st_size > bytes_q and seen_q() == settled_q + 600 and did_q == {"tails": 0, "files": 0, "kept": 0, "wanted": 0, "failed": 0} and path_q.read_bytes() == raw_q
        and word_of_q() == word_q, (did_q, seen_q() - settled_q, path_q.read_bytes() == raw_q))
    arc.add(rep("EQ", d[1], d[1], [bar(d[1], 0, 2.5)], asked=settled_q + 1200), AQ)
    word_q2 = word_of_q()                                        # the pack's word, moved before the file did
    did_q = bring_up(said_q, AQ, SQ)
    head_q = head(zq, "EQ", SQ)
    chk("...an answer that differs is taken in: one file brought up, its header counting every frame of the pack and naming its bytes nowhere",
        did_q["files"] == 1 and word_q2 != word_q and reads_q() == [1.0, 2.5] and head_q["frames"] == 3 and "pack_bytes" not in head_q, (did_q, head_q))
    # brought up while a reply is being added (its frame written, not yet kept by the disk)
    fsync_q, in_flight_q, let_go_q = os.fsync, threading.Event(), threading.Event()
    writer_q = threading.Thread(target=arc.add, args=(rep("EQ", d[2], d[2], [bar(d[2], 0, 3.0)], asked=settled_q + 1800), AQ))

    def slow_q(fd):
        if threading.current_thread() is writer_q:
            in_flight_q.set()
            let_go_q.wait(20)
        return fsync_q(fd)
    os.fsync = slow_q
    try:
        writer_q.start()
        in_flight_q.wait(20)
        taker_q = threading.Thread(target=refresh, args=(zq, "EQ", AQ, SQ))
        taker_q.start()
        taker_q.join(0.5)
        waits_q = (taker_q.is_alive(), head(zq, "EQ", SQ)["frames"])
        let_go_q.set()
        writer_q.join()
        taker_q.join()
    finally:
        let_go_q.set()
        os.fsync = fsync_q
    head_q = head(zq, "EQ", SQ)
    chk("A FILE COUNTS ONLY FRAMES THE DISK KEEPS: brought up while a reply is being added, it waits for the add, then takes its frame in",
        waits_q == (True, 3) and head_q["frames"] == 4 and reads_q() == [1.0, 2.5, 3.0], (waits_q, head_q["frames"]))
    arc.add(rep("EQ2", d[0], d[1], [bar(d[0], 0, 1.0), bar(d[1], 0, 9.0)], asked=settled_q), AQ)
    pack_q.write_bytes(arc.path_of(archive_size(zq), "EQ2", AQ).read_bytes())
    seq_q = fix_seq(SQ)
    did_q = bring_up(said_q, AQ, SQ)
    head_q = head(zq, "EQ", SQ)
    chk("A PACK OF FEWER FRAMES THAN THE FILE TOOK IN is not the pack it was made from: the file made again whole from this one, the first session that moved logged",
        did_q["files"] == 1 and head_q["frames"] == 1 and reads_q() == [1.0, 9.0] and [f["first"] for f in fixes_since(seq_q, SQ)] == [d[1]], (did_q, head_q, fixes_since(seq_q, SQ)))
    # A KEPT SIZE (2026-10-31): a size the archive does not publish is a file of the store, reduced from the published size that fits, kept current with it
    import candles as _cn
    KS = XT.size_named(4, "hour")
    g4 = read(KS, "R", 0, END, A, S)
    want = _cn.reduce_rows(read("1m", "R", 0, END, A, S), KS, cal, None, None, _cn.EVERY_PART, False)
    chk("A KEPT SIZE: a size the archive does not publish is a file of the store, reduced from the published size that fits; its rows the one reducer's over every stored row, every part of the day",
        list(g4["start"]) == list(want["start"]) and np.allclose(g4["c"], want["c"]) and np.allclose(g4["v"], want["v"]) and np.allclose(g4["n"], want["n"]) and len(g4["start"]) > 1
        and kept_sizes(S, A) == [KS] and scopes(KS, S) == ["R"] and sizes(A) == ["1m"] and source_of(KS, cal, A) == sizes(A)[0] and not published(KS, A) and keepable(KS, A) and not market(KS, A), (list(g4["c"]), list(want["c"])))
    mt = os.path.getmtime(path_of(KS, "R", S))
    held_was, asked_arc = arc.held, []
    arc.held = lambda *a, **k: (asked_arc.append(a), held_was(*a, **k))[1]
    try:
        read(KS, "R", 0, END, A, S)
    finally:
        arc.held = held_was
    chk("read again with its source unchanged: nothing rewritten, nothing asked of the archive (the kept file names the pack its source was brought up to)",
        os.path.getmtime(path_of(KS, "R", S)) == mt and asked_arc == [], asked_arc)
    arc.add(rep("R", d[6], d[6], [bar(d[6], 1, 17.0)]), A)
    g4 = read(KS, "R", 0, END, A, S)
    chk("a session the source gains is reduced and appended", sessions(KS, "R", A, S) == (d[0], d[6]) and g4["c"][-1] == 17.0 and len(g4["start"]) == len(want["start"]) + 1, (sessions(KS, "R", A, S), list(g4["c"])))
    nf = fix_seq(S)
    arc.add(rep("R", d[2], d[2], [bar(d[2], 5, 12.5)]), A)   # the source corrects an earlier session
    g4 = read(KS, "R", 0, END, A, S)
    k2 = [i for i, x in enumerate(g4["start"]) if _sessions_of([int(x)])[0] == d[2]]
    chk("a session the source puts again is reduced and put in place, every other row untouched, the kept file's own fix logged after the source's",
        len(k2) == 1 and g4["c"][k2[0]] == 12.5 and len(g4["start"]) == len(want["start"]) + 1 and g4["c"][-1] == 17.0
        and [(f["size"], f["scope"], f["first"]) for f in fixes_since(nf, S)] == [("1m", "R", d[2]), (KS, "R", d[2])], (list(g4["c"]), [(f["size"], f["scope"], f["first"]) for f in fixes_since(nf, S)]))
    tail("1m", "R", d[7], ns(d[7], 0), encode([bar(d[7], 0, 18.0)], "1m", "rig", cal), ns(d[7], 1), ns(d[7], 1), S, A)
    chk("the source's tail - the session under way - is never kept: the kept file ends at the last settled session while the source's own tail stands",
        sessions(KS, "R", A, S) == (d[0], d[6]) and tail_of("1m", "R", S, A)[0] == d[7], (sessions(KS, "R", A, S), tail_of("1m", "R", S, A)))
    arc.add(rep("TS", d[0], d[0], [bar(d[0], 0, 4.0)]), A)
    read("1m", "TS", 0, END, A, S)
    tail("1m", "TS", d[1], ns(d[1], 0), encode([bar(d[1], 0, 5.0)], "1m", "rig", cal), ns(d[1], 1), ns(d[1], 1), S, A)
    seq_ts = fix_seq(S)
    was_ts = list(read("1m", "TS", 0, END, A, S)["c"])
    arc.add(rep("TS", d[1], d[1], [bar(d[1], 0, 5.5)]), A)
    now_ts = list(read("1m", "TS", 0, END, A, S)["c"])
    take_down_tails(A, S)
    chk("A TAIL THAT SETTLES IS A LOGGED REWRITE: a cube may have laid the feed's numbers, and with no entry it would hold them for good; the settled rows replace them, the log naming the session",
        was_ts == [4.0, 5.0] and now_ts == [4.0, 5.5] and [(f["size"], f["scope"], f["first"]) for f in fixes_since(seq_ts, S)][-1:] == [("1m", "TS", d[1])] and {f["first"] for f in fixes_since(seq_ts, S)} == {d[1]}, (was_ts, now_ts, fixes_since(seq_ts, S)))
    was_c = list(read(KS, "R", 0, END, A, S)["c"])
    raw4 = path_of(KS, "R", S).read_bytes()
    arc.add(rep("R", d[7], d[7], [bar(d[7], 0, 18.0)], asked=(XT.parts_ns(cal, d[7])[1] // XT.NS) + 30 * 60), A)   # a frame asked inside the session under way: the pack moves, no session settles
    g4 = read(KS, "R", 0, END, A, S)
    h4, hs = _head(path_of(KS, "R", S)), _head(path_of("1m", "R", S))
    arc.held, asked_arc = (lambda *a, **k: (asked_arc.append(a), held_was(*a, **k))[1]), []
    try:
        read(KS, "R", 0, END, A, S)
    finally:
        arc.held = held_was
    chk("a frame of the session under way moves the source's pack and settles nothing: it moves no identity, so the kept file is not written at all (its bytes as they were, what it read the source's whole identity), the next read asks nothing of the archive",
        list(g4["c"]) == was_c and path_of(KS, "R", S).read_bytes() == raw4 and h4["src_id"] == hs["id"] and asked_arc == [], (list(g4["c"]), was_c, h4.get("src_id"), hs.get("id"), asked_arc))
    arc.add(rep("N", d[0], d[0], [{"t": ms(d[0], 0), "o": None, "h": None, "l": None, "c": 5.0, "v": 0, "vw": None, "n": 0}]), A)
    g = read("1m", "N", 0, END, A, S)
    chk("a missing value is none (NaN), never zero", np.isnan(g["o"][0]) and np.isnan(g["vw"][0]) and g["c"][0] == 5.0 and g["v"][0] == 0)
    refused = 0
    for bad in ([{"t": ms(d[0], 0), "o": 1e13, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}],
                [{"t": XT.et("2025-03-01", "12:00") // _MS, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "vw": 1, "n": 1}]):
        try:
            encode(bad, "1m", "rig", cal)
        except ValueError:
            refused += 1
    chk("a value past the cell, and a candle stamped on a Saturday (in no trading day), are refused", refused == 2)
    pth = path_of("1m", "R", S)
    raw = bytearray(pth.read_bytes())
    raw[:4] = b"OCS0"
    pth.write_bytes(bytes(raw))
    chk("a file of another format is rebuilt, never read (from the archive: the corrected and the gained sessions; the session under way is a file of its own and stands)", list(read("1m", "R", 0, END, A, S)["c"]) == [10.0, 10.25, 11.5, 12.5, 13.0, 14.0, 15.0, 15.75, 16.0, 17.0, 18.0], list(read("1m", "R", 0, END, A, S)["c"]))
    chk("a scope the archive does not hold reads nothing", len(read("1m", "NONE", 0, END, A, S)["start"]) == 0 and sessions("1m", "NONE", A, S) is None)
    chk("the sizes the archive holds, named as size values; every Polygon record named back to its own name",
        sizes(A) == ["1m"] and all(archive_size(XT.size_named(*v)) == k for k, v in pf.SIZES.items()))
    # THE WHOLE MARKET'S PACK: three sessions of two securities (B absent on the second) - each security's file holds its own days, each
    # row its trading day 04:00-20:00; a later session appended; a corrected session put in place, one that drops a security removes its
    # row; a pack unchanged writes nothing
    M = td / "marchive"
    MS = td / "mstore"

    def mrep(day, bars, asked=None):
        t = arc.settled_at(day, cal) // XT.NS + 60 if asked is None else asked
        return {"size": "1day", "scope": "@market", "url": "g", "asked": {"from": day, "to": day}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": bars}).encode()]}

    def dbar(T, day, c):
        return {"T": T, "t": XT.parts_ns(cal, day)[2] // _MS, "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1000.25, "vw": c, "n": 9}
    for k, day in enumerate(d[:3]):
        arc.add(mrep(day, [dbar("A", day, 10.0 + k)] + ([] if k == 1 else [dbar("BBw", day, 20.0 + k)])), M)
    st = refresh_market("1D", M, MS)
    ga = read("1D", "A", 0, END, M, MS)
    gb = read("1D", "BBw", 0, END, M, MS)
    chk("the whole market's days into each security's file: A three days, BBw the two it traded (case kept); each row its trading day 04:00-20:00",
        list(ga["c"]) == [10.0, 11.0, 12.0] and list(gb["c"]) == [20.0, 22.0] and scopes("1D", MS) == ["A", "BBw"] and sorted(st["held"]) == d[:3]
        and [(int(a), int(b)) for a, b in zip(ga["start"], ga["end"])] == [(XT.parts_ns(cal, x)[0], XT.parts_ns(cal, x)[3]) for x in d[:3]])
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)
    refresh_market("1D", M, MS)
    chk("a later session appended", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.0, 12.0, 13.0] and list(read("1D", "BBw", 0, END, M, MS)["c"]) == [20.0, 22.0, 23.0])
    arc.add(mrep(d[1], [dbar("A", d[1], 11.5)]), M)                     # a correction, same rows: A's second day in place
    arc.add(mrep(d[2], [dbar("A", d[2], 12.0)]), M)                     # a correction that drops BBw from the third day
    refresh_market("1D", M, MS)
    chk("a corrected session put in place; one that drops a security removes its row", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.5, 12.0, 13.0]
        and list(read("1D", "BBw", 0, END, M, MS)["c"]) == [20.0, 23.0])
    chk("...the whole market's writes logged once for every security's file, no writer deciding: the first making nothing, the later session appended from it, the corrections from the earliest session put again",
        [(f["size"], f["scope"], f["first"]) for f in fixes_since(0, MS)] == [("1D", pf.MARKET, d[3]), ("1D", pf.MARKET, d[1])], fixes_since(0, MS))
    mt0 = os.path.getmtime(path_of("1D", "A", MS))
    arc.add(mrep(d[3], [dbar("A", d[3], 13.0), dbar("BBw", d[3], 23.0)]), M)   # asked again, the same: a confirmation
    refresh_market("1D", M, MS)
    chk("asked again with the same answer: nothing rewritten", os.path.getmtime(path_of("1D", "A", MS)) == mt0)
    MQ, MT, VALUES_ = td / "marchive_said", td / "mstore_said", ("h", "l", "c")   # WHAT A SESSION SAYS AGAIN, asked by who read some of its fields
    for day in d[:3]:
        arc.add(mrep(day, [dbar("A", day, 10.0), dbar("BBw", day, 20.0)]), MQ)
    was_q = dict(refresh_market(sizes(MQ)[0], MQ, MT)["held"])
    ask_q = lambda fields, was=was_q: market_restated(sizes(MQ)[0], was, fields, MQ, MT)
    pages_q, opened_q = arc.pages, []
    arc.pages = lambda *a, **k: (opened_q.append(a), pages_q(*a, **k))[1]
    try:
        none_q = (ask_q(FIELDS), list(opened_q))
        arc.add(mrep(d[1], [dict(dbar("A", d[1], 10.0), v=7.0), dbar("BBw", d[1], 20.0)]), MQ)
        refresh_market(sizes(MQ)[0], MQ, MT)
        volume_q = (ask_q(VALUES_), ask_q(FIELDS))
        opened_q.clear()
        again_q = (ask_q(VALUES_), list(opened_q))
        arc.add(mrep(d[0], [dict(dbar("A", d[0], 10.0), h=99.0), dbar("CC", d[0], 5.0)]), MQ)
        arc.add(mrep(d[3], [dbar("A", d[3], 10.0)]), MQ)
        refresh_market(sizes(MQ)[0], MQ, MT)
        values_q = ask_q(VALUES_)
    finally:
        arc.pages = pages_q
    chk("WHAT A SESSION SAYS AGAIN IS ASKED IN THE FIELDS THAT WERE READ (market_restated): nothing moved, no frame opened; a volume restated says nothing to who read high, low and close and is said to who read it, and is not read a second time; "
        "a high restated, a security come and one gone, and a session taken in are each said",
        none_q == ({}, []) and volume_q == ({}, {d[1]: {"names": 1, "fields": ["v"], "came": 0, "gone": 0}}) and again_q == ({}, [])
        and values_q == {d[0]: {"names": 3, "fields": ["h"], "came": 1, "gone": 1}, d[3]: "taken in"}, (none_q, volume_q, again_q, values_q))
    lost_q = ask_q(VALUES_, dict(was_q, **{d[2]: 99}))
    chk("...a frame that cannot be read is not known to say the same: its session is said to have moved", "cannot be told" in str(lost_q.get(d[2])), lost_q)
    MF = td / "mstore_fresh"                                 # g. the whole market's files: each file's table is its rows', and every file is a fresh store's
    refresh_market(sizes(M)[0], M, MF)
    g_bad = []
    for sc_ in scopes(sizes(M)[0], MS):
        (hm_, tm_), (hf_, tf_) = table(sizes(M)[0], sc_, MS), table(sizes(M)[0], sc_, MF)
        if tm_ is None or not np.array_equal(tm_, held_sessions(read_ints(sizes(M)[0], sc_, MS))) or not np.array_equal(read_ints(sizes(M)[0], sc_, MS), read_ints(sizes(M)[0], sc_, MF)) or tf_ is None or not np.array_equal(tm_, tf_) or hm_["id"] != hf_["id"]:
            g_bad.append(sc_)
    chk("THE WHOLE MARKET'S FILES: after a session appended, one put in place and one dropping a security, each file's table is the table of its rows, bound, and every file is a fresh store's",
        g_bad == [] and len(scopes(sizes(M)[0], MS)) == 2, g_bad)
    chk("a security's file of a whole-market size is read through refresh like any other", list(read("1D", "A", 0, END, M, MS)["c"]) == [10.0, 11.5, 12.0, 13.0]
        and sizes(M) == ["1D"])
    KW = XT.size_named(1, "week")
    refused = None
    try:
        read(KW, "A", 0, END, M, MS)
    except ValueError as ex:
        refused = str(ex)
    chk("A SIZE MADE OF TRADING DAYS IS NEVER KEPT: it is reduced from the day candles on each read (the accessor's cover reads records day by day); the store refuses to keep it, naming it",
        not keepable(KW, M) and refused is not None and KW in refused and kept_sizes(MS, M) == [], refused)
    # A READER NEVER WRITES A NAME'S FILE (2026-11-04)
    arc.add(rep("NW", d[0], d[1], [bar(d[0], 0, 4.0), bar(d[1], 0, 5.0)]), A)
    refresh("1m", "NW", A, S)
    p_nw = path_of("1m", "NW", S)
    mt_nw, hd_nw, seq_nw = os.path.getmtime(p_nw), _head(p_nw), fix_seq(S)
    arc.add(rep("NW", d[2], d[2], [bar(d[2], 0, 6.0)]), A)                      # a new session lands in the pack
    arc.add(rep("NW", d[1], d[1], [bar(d[1], 0, 5.5)]), A)                      # the vendor revises one the file holds
    seen_nw = list(read_plain("1m", "NW", 0, END, A, S)["c"])
    chk("A READER NEVER WRITES A NAME'S FILE: the pack moved, the file not touched and no fix logged; the new session and the revised one read from the pack, the holder asked last",
        seen_nw == [4.0, 5.5, 6.0] and os.path.getmtime(p_nw) == mt_nw and _head(p_nw) == hd_nw and fix_seq(S) == seq_nw, (seen_nw, _head(p_nw) == hd_nw))
    done_nw = bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    chk("...THE REFRESH BRINGS IT UP (bring_up): the revision in the file, logged, the reader's next read the new numbers", done_nw["failed"] == 0 and done_nw["files"] >= 1 and list(read_plain("1m", "NW", 0, END, A, S)["c"]) == [4.0, 5.5, 6.0] and fix_seq(S) == seq_nw + 1, done_nw)
    arc.add(rep("NEVER", d[0], d[0], [bar(d[0], 0, 7.0)]), A)
    arc.add(rep("UNREAD", d[0], d[0], [bar(d[0], 0, 7.0)]), A)
    chk("...a name with no file at all reads its pack, and gets no file", list(read_plain("1m", "NEVER", 0, END, A, S)["c"]) == [7.0] and not path_of("1m", "NEVER", S).exists())
    bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    chk("...the refresh makes the file a reader asked for, and none for a pack nobody read", path_of("1m", "NEVER", S).exists() and list(read_plain("1m", "NEVER", 0, END, A, S)["c"]) == [7.0] and not path_of("1m", "UNREAD", S).exists())
    tail("1m", "NW", d[3], ns(d[3], 0), np.empty((0, len(FIELDS)), dtype=np.int64), ns(d[3], 0), ns(d[3], 0), S, A)
    chk("...a session under way with nothing traded yet: its moment said, no row", tail_of("1m", "NW", S, A) == (d[3], ns(d[3], 0), ns(d[3], 0)) and list(read_plain("1m", "NW", 0, END, A, S)["c"]) == [4.0, 5.5, 6.0], (tail_of("1m", "NW", S, A), list(read_plain("1m", "NW", 0, END, A, S)["c"])))
    tail("1m", "NW", d[3], ns(d[3], 0), encode([bar(d[3], 0, 8.0)], "1m", "rig", cal), ns(d[3], 1), ns(d[3], 1), S, A)
    mt_nw2, hd_nw2 = os.path.getmtime(p_nw), _head(p_nw)
    chk("...THE SESSION UNDER WAY IS A FILE OF ITS OWN: read after the name's rows, its reach and moment said, the name's file not touched", list(read_plain("1m", "NW", 0, END, A, S)["c"]) == [4.0, 5.5, 6.0, 8.0] and tail_of("1m", "NW", S, A) == (d[3], ns(d[3], 1), ns(d[3], 1)) and os.path.getmtime(p_nw) == mt_nw2 and _head(p_nw) == hd_nw2)
    seq_nw2 = fix_seq(S)
    arc.add(rep("NW", d[3], d[3], [bar(d[3], 0, 8.5)]), A)
    settled_nw = list(read_plain("1m", "NW", 0, END, A, S)["c"])
    gone_nw = tail_of("1m", "NW", S, A)
    stood_nw = len(_tail_files("1m", "NW", S))
    done_nw2 = bring_up(lambda *_: None, A, S)
    chk("...THE SESSION SETTLED: the pack's numbers from that moment, no tail; the bring-up logs it (a kept run may have read the feed's) and the tail file goes", stood_nw == 1 and done_nw2["tails"] == 1 and settled_nw == [4.0, 5.5, 6.0, 8.5] and gone_nw is None and [(f["scope"], f["first"]) for f in fixes_since(seq_nw2, S)] [:1] == [("NW", d[3])] and _tail_files("1m", "NW", S) == [], (settled_nw, gone_nw, fixes_since(seq_nw2, S)))
    wrote_was = {str(p_): os.path.getmtime(p_) for p_ in S.rglob("s~*.bin")}
    KN = XT.size_named(2, "minute")
    mem_k = read_plain(KN, "NW", 0, END, A, S)
    chk("...A KEPT SIZE WITH NO FILE is read from its source, reduced in memory; no file is written", len(mem_k["start"]) == 4 and head(KN, "NW", S) is None and {str(p_): os.path.getmtime(p_) for p_ in S.rglob("s~*.bin")} == wrote_was, list(mem_k["c"]))
    bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    file_k = read_plain(KN, "NW", 0, END, A, S)
    chk("...the refresh makes the file it was asked for, and THE FILE AND THE MEMORY SAY THE SAME TO THE BIT (one path, _reduced)", head(KN, "NW", S) is not None and all(np.array_equal(mem_k[k], file_k[k], equal_nan=True) for k in mem_k), (head(KN, "NW", S), list(file_k["c"])))
    said_w = None
    try:
        read_plain(XT.size_named(1, "week"), "NW", 0, END, A, S)
    except ValueError as ex:
        said_w = str(ex)
    chk("...a size made of trading days is refused at the read, as it is never kept", said_w is not None and "never kept" in said_w, said_w)
    arc.add(rep("WIDE", d[0], d[3], [bar(d[0], 0, 1.0), bar(d[1], 0, 2.0), bar(d[2], 0, 3.0), bar(d[3], 0, 4.0)]), A)
    reduced_was, reduced_n = globals()["_reduced"], []

    def counted(cols, keep, size_, scope_):
        reduced_n.append(int(keep.sum()))
        return reduced_was(cols, keep, size_, scope_)
    globals()["_reduced"] = counted
    try:
        narrow = read_plain(KN, "WIDE", ns(d[1], 0), ns(d[2], 0), A, S)
        whole_w = read_plain(KN, "WIDE", 0, END, A, S)
        again_w = read_plain(KN, "WIDE", ns(d[0], 0), ns(d[3], 0), A, S)
    finally:
        globals()["_reduced"] = reduced_was
    chk("...a stretch asked is what comes back: one session of four, then all four, with no file", list(narrow["c"]) == [2.0] and list(whole_w["c"]) == [1.0, 2.0, 3.0, 4.0] and not path_of(KN, "WIDE", S).exists(), (list(narrow["c"]), list(whole_w["c"])))
    chk("...WHAT MEMORY HOLDS GROWS: the wider ask reduces only what it lacked, a third ask inside them nothing", sum(reduced_n) == 4 and list(again_w["c"]) == [1.0, 2.0, 3.0], (reduced_n, list(again_w["c"])))
    was_pin = XT._PINNED
    try:
        XT._PINNED = str((ns(d[1], 1)) // _MS)
        frozen_k = list(read_plain(KN, "WIDE", 0, END, A, S)["c"])
        arc.add(rep("WIDE2", d[0], d[0], [bar(d[0], 0, 1.5)]), A)
        frozen_n = list(read_plain(KN, "WIDE2", 0, END, A, S)["c"])
        chk("...A FROZEN INSTANCE reads a kept size the same way, as of its moment, and has no file made for it", frozen_k == [1.0, 2.0] and frozen_n == [1.5] and not path_of(KN, "WIDE2", S).exists(), (frozen_k, frozen_n))
    finally:
        XT._PINNED = was_pin
    mt_k, hd_k = os.path.getmtime(path_of(KN, "NW", S)), head(KN, "NW", S)
    arc.add(rep("NW", d[4], d[4], [bar(d[4], 0, 9.0)]), A)                      # a new session in the source
    arc.add(rep("NW", d[0], d[0], [bar(d[0], 0, 4.5)]), A)                      # a revision of one the kept file holds
    seen_k = list(read_plain(KN, "NW", 0, END, A, S)["c"])
    chk("...A KEPT FILE BEHIND ITS SOURCE: the new session from the source, the revised one as the source says it now, the file not touched", seen_k == [4.5, 5.5, 6.0, 8.5, 9.0] and os.path.getmtime(path_of(KN, "NW", S)) == mt_k and head(KN, "NW", S) == hd_k, seen_k)
    bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    chk("...and the bring-up takes both", list(read_plain(KN, "NW", 0, END, A, S)["c"]) == [4.5, 5.5, 6.0, 8.5, 9.0], list(read_plain(KN, "NW", 0, END, A, S)["c"]))
    # A KEPT FILE FROM BEFORE ITS HEADER NAMED ITS SOURCE'S STATE (2026-11-04: a read of one raised KeyError at the pane): another format, read through the source, written again by the refresh
    KO = XT.size_named(3, "minute")
    arc.add(rep("OLD", d[0], d[1], [bar(d[0], 0, 3.0), bar(d[1], 0, 4.0)]), A)
    refresh(KO, "OLD", A, S)
    p_o = path_of(KO, "OLD", S)
    h_o = _head(p_o)                                         # e. THE DOOR: the header a kept file had before it named what it read, its rows lacking the source's last session
    raw_o = p_o.read_bytes()
    with open(p_o, "wb") as fh:
        _write_head(fh, dict({k_: v_ for k_, v_ in h_o.items() if k_ not in ("src_id", "sessions", "id")}, rows=1, last=d[0], frames=0,
                             src_pack=[1, 1], src_n=2, src_last=d[1], src_fix=0))
        fh.write(raw_o[_GEN_AT:HEADER + _ROW])
    _HEADS.clear()
    mt_o, raw_o = os.path.getmtime(p_o), p_o.read_bytes()
    seen_o = list(read_plain(KO, "OLD", 0, END, A, S)["c"])
    chk("THE DOOR: a kept file with the header of before (src_pack, src_n, src_last, src_fix, no src_id) whose rows lack a session its source holds is another format: no error at the pane, the session answered from the source in memory, the file not touched by the read",
        seen_o == [3.0, 4.0] and head(KO, "OLD", S) is None and os.path.getmtime(p_o) == mt_o and p_o.read_bytes() == raw_o, seen_o)
    seq_o = fix_seq(S)
    bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    h_o2 = head(KO, "OLD", S) or {}
    chk("...the bring-up writes it again, naming what it read and no key of before, logs the fix naming that session, and it reads as any other",
        h_o2.get("src_id") == head(source_of(KO, cal, A), "OLD", S)["id"] and not {"src_pack", "src_n", "src_last", "src_fix"} & set(h_o2) and list(read_plain(KO, "OLD", 0, END, A, S)["c"]) == [3.0, 4.0]
        and [(f["size"], f["scope"], f["first"]) for f in fixes_since(seq_o, S) if f["scope"] == "OLD"] == [(KO, "OLD", d[1])], (h_o2, fixes_since(seq_o, S)))
    # A FIX NAMES WHAT MOVED (2026-11-04): one frame putting three sessions again, one of them with another number
    arc.add(rep("FX", d[0], d[3], [bar(d[0], 0, 1.0), bar(d[1], 0, 2.0), bar(d[2], 0, 3.0), bar(d[3], 0, 4.0)]), A)
    refresh("1m", "FX", A, S)
    KF = XT.size_named(4, "minute")
    refresh(KF, "FX", A, S)
    seq_f = fix_seq(S)
    arc.add(rep("FX", d[1], d[3], [bar(d[1], 0, 2.0), bar(d[2], 0, 3.5), bar(d[3], 0, 4.0)]), A)
    refresh("1m", "FX", A, S)
    refresh(KF, "FX", A, S)
    logged = [(f["size"], f["first"]) for f in fixes_since(seq_f, S) if f["scope"] == "FX"]
    chk("A FIX NAMES WHAT MOVED: a frame putting three sessions again where one moved logs that one, not the frame's first; the kept file's own the same", logged == [("1m", d[2]), (KF, d[2])] and list(read_plain("1m", "FX", 0, END, A, S)["c"]) == [1.0, 2.0, 3.5, 4.0] and list(read_plain(KF, "FX", 0, END, A, S)["c"]) == [1.0, 2.0, 3.5, 4.0], logged)
    seq_n = fix_seq(S)
    arc.add(rep("FX", d[0], d[1], [bar(d[0], 0, 1.0), bar(d[1], 0, 2.0)]), A)
    refresh("1m", "FX", A, S)
    refresh(KF, "FX", A, S)
    none_moved = [(f["size"], f["first"]) for f in fixes_since(seq_n, S) if f["scope"] == "FX"]
    chk("...A FRAME THAT MOVED NOTHING LOGS NOTHING: the same numbers put again in another frame, no fix at either size, the numbers as they were", none_moved == [] and list(read_plain("1m", "FX", 0, END, A, S)["c"]) == [1.0, 2.0, 3.5, 4.0], none_moved)
    # A FILE WRITTEN WHERE IT STANDS IS READ AS ONE GENERATION (2026-11-04): a write stopped half way by hand
    arc.add(rep("GEN", d[0], d[1], [bar(d[0], 0, 1.0), bar(d[1], 0, 2.0)]), A)
    refresh("1m", "GEN", A, S)
    p_g = path_of("1m", "GEN", S)
    rows_g = read_ints("1m", "GEN", S)
    new_g = rows_g.copy()
    new_g[:, FIELDS.index("c")] = 9_000_000
    import threading
    half, on = threading.Event(), threading.Event()

    def stops_half_way():
        with _in_place(p_g) as (fh, _g):
            fh.seek(HEADER)
            fh.write(new_g[:1].tobytes())
            fh.flush()
            half.set()
            on.wait(5.0)
            fh.write(new_g[1:].tobytes())
    th_w = threading.Thread(target=stops_half_way)
    th_w.start()
    half.wait(5.0)
    box_g = []
    th_r = threading.Thread(target=lambda: box_g.append(list(read_plain("1m", "GEN", 0, END, A, S)["c"])))
    th_r.start()
    th_r.join(0.2)
    stood_g = th_r.is_alive() and not box_g
    on.set()
    th_w.join()
    th_r.join()
    chk("A FILE WRITTEN WHERE IT STANDS: a reader beside a write half done waits for it and gets one version whole", stood_g and box_g == [[9.0, 9.0]], (stood_g, box_g))
    raw_g = p_g.read_bytes()
    p_g.write_bytes(raw_g[:_GEN_AT] + b" " * 16 + raw_g[HEADER:])
    chk("...a file written before there was a generation holds spaces there and reads as any other", list(read_plain("1m", "GEN", 0, END, A, S)["c"]) == [9.0, 9.0])
    with _in_place(p_g) as (fh, _g):
        pass
    chk("...and takes one at its next write", _head(p_g) is not None and list(read_plain("1m", "GEN", 0, END, A, S)["c"]) == [9.0, 9.0])
    try:
        with _in_place(p_g) as (fh, _g):
            fh.seek(HEADER)
            fh.write(rows_g[:1].tobytes())
            raise OSError("the disk is full")
    except OSError:
        pass
    t_g = time.time()
    left_g = list(read_plain("1m", "GEN", 0, END, A, S)["c"])
    chk("A WRITE THAT FAILED says so: the reader does not wait, reads through the pack, never the rows left half way, and asks the refresh", time.time() - t_g < 1.0 and left_g == [1.0, 2.0] and head("1m", "GEN", S) is None and ("1m", "GEN") in WANTED_FILES, left_g)
    bring_up(lambda *_: None, A, S, asked=list(WANTED_FILES))
    chk("...which writes it again whole", head("1m", "GEN", S) is not None and list(read_plain("1m", "GEN", 0, END, A, S)["c"]) == [1.0, 2.0], head("1m", "GEN", S))
    raw_g = p_g.read_bytes()
    g_g = _GENERATION.unpack(raw_g[_GEN_AT:HEADER])[0]
    p_g.write_bytes(raw_g[:_GEN_AT] + _GENERATION.pack(g_g + 1, time.time() - 10 * _WRITE_TAKES) + raw_g[HEADER:])
    chk("A WRITER THAT DIED: a generation odd for longer than a write can take is a file left part done, read through the pack", list(read_plain("1m", "GEN", 0, END, A, S)["c"]) == [1.0, 2.0] and head("1m", "GEN", S) is None)
    p_g.write_bytes(raw_g[:HEADER + _ROW + 8])
    said_g = None
    try:
        read_plain("1m", "GEN", 0, END, A, S)
    except (ValueError, struct.error) as ex:
        said_g = str(ex)
    chk("A READ THAT FAILS WITH THE GENERATION EVEN AND STANDING is an error at the pane: the rows are not there", said_g is not None, said_g)
    p_g.write_bytes(raw_g)
    pm_u = path_of("1D", "A", MS)
    raw_u = pm_u.read_bytes()
    pm_u.write_bytes(b"OCS0" + raw_u[4:])
    put_u = None
    try:
        _put("1D", "A", [d[0]], encode([dbar("A", d[0], 1.0)], "1D", "rig", cal), MS)
    except _Unreadable as ex:
        put_u = ex
    chk("...and a market file nobody can read is never written over with one session's rows", put_u is not None and pm_u.read_bytes()[:4] == b"OCS0")
    pm_u.write_bytes(raw_u)
    # THE MARKET'S REPLY, ONE FILE ON THE MACHINE (2026-11-04): the session under way is one file every process maps, a name's tail its slice, no name's file written
    MP, MR = td / "mpack", td / "mreply"
    for day in d[:2]:
        arc.add(mrep(day, [dbar("A", day, 10.0), dbar("Z", day, 30.0)]), MP)
    refresh_market("1D", MP, MR)
    sd, seq_r = d[2], fix_seq(MR)
    since_r, end_r = XT.parts_ns(cal, sd)[0], XT.parts_ns(cal, sd)[3]
    file_a, asked_r = path_of("1D", "A", MR), end_r - 3_600 * XT.NS
    mt_a, hd_a = os.path.getmtime(file_a), _head(file_a)
    bars_r = [dbar("Z", sd, 31.0), dbar("N", sd, 5.0), dbar("A", sd, 11.0)]
    chk("...no reply taken: no session under way, the file's rows", reply("1D", MR) is None and tail_of("1D", "A", MR, MP) is None and market_tail("1D", MR) is None and list(read("1D", "A", 0, END, MP, MR)["c"]) == [10.0, 10.0])
    put_reply("1D", sd, since_r, asked_r, [c["T"] for c in bars_r], encode(bars_r, "1D", "rig", cal), MR)
    rd_c = lambda sc, t0=0, t1=END: list(read("1D", sc, t0, t1, MP, MR)["c"])
    chk("THE MARKET'S REPLY, ONE FILE: a name's session under way is its slice, after its settled rows; a name with no file yet reads its slice and gets no file; a name the reply does not hold reads what it holds; no name's file written",
        rd_c("A") == [10.0, 10.0, 11.0] and rd_c("Z") == [30.0, 30.0, 31.0] and rd_c("N") == [5.0] and rd_c("Q") == []
        and os.path.getmtime(file_a) == mt_a and _head(file_a) == hd_a and not path_of("1D", "N", MR).exists() and not path_of("1D", "Q", MR).exists(), (rd_c("A"), rd_c("Z"), rd_c("N")))
    chk("...cut by the stretch asked like any read: before the day's start the settled rows alone, from it the slice alone", rd_c("A", 0, since_r) == [10.0, 10.0] and rd_c("A", since_r) == [11.0], (rd_c("A", 0, since_r), rd_c("A", since_r)))
    chk("...its session and reach: the moment asked less the feed's delay, for a name with a candle and one with none; the market's stamp the same moment",
        tail_of("1D", "A", MR, MP) == (sd, asked_r - arc.FEED_DELAY, asked_r) and tail_of("1D", "Q", MR, MP) == (sd, asked_r - arc.FEED_DELAY, asked_r) and market_tail("1D", MR) == (sd, asked_r), tail_of("1D", "A", MR, MP))
    tail_refused = None
    try:
        tail("1D", "A", sd, since_r, encode([dbar("A", sd, 99.0)], "1D", "rig", cal), asked_r, asked_r, MR, MP)
    except ValueError as ex:
        tail_refused = str(ex)
    chk("...a whole-market size has no file's tail: writing one is refused, nothing written", tail_refused is not None and "one reply" in tail_refused and os.path.getmtime(file_a) == mt_a and rd_c("A")[-1] == 11.0, tail_refused)
    import subprocess as _sp
    import sys as _sys
    other = _sp.run([_sys.executable, "-c", "import sys, json; sys.path.insert(0, %r); import candle_store as cs; print(json.dumps([list(cs.read('1D', t, 0, 2 ** 62, %r, %r)['c']) for t in ('A', 'N')] + [cs.tails_of('1D', 'A', %r, %r)[-1]]))"
                     % (str(Path(__file__).resolve().parent), str(MP), str(MR), str(MR), str(MP))], capture_output=True, text=True, timeout=120)
    chk("...another process reads the one file, the same", other.returncode == 0 and json.loads(other.stdout) == [[10.0, 10.0, 11.0], [5.0], [sd, asked_r - arc.FEED_DELAY, asked_r]], (other.stdout[-200:], other.stderr[-300:]))
    held_view = reply("1D", MR)["rows"]                          # a reader in the middle of the old reply
    held_old = np.array(held_view)
    asked_r2 = end_r + 3 * 3_600 * XT.NS
    bars_r2 = [dbar("A", sd, 11.5)]
    put_reply("1D", sd, since_r, asked_r2, ["A"], encode(bars_r2, "1D", "rig", cal), MR)
    chk("...A REPLY IS SWAPPED UNDER A READER: the map it holds reads what it read; the next read the new reply, a name it no longer holds its settled rows; reach never past a name's last candle",
        np.array_equal(np.asarray(held_view), held_old) and rd_c("A") == [10.0, 10.0, 11.5] and rd_c("Z") == [30.0, 30.0] and rd_c("N") == []
        and tail_of("1D", "A", MR, MP) == (sd, end_r, asked_r2) and tail_of("1D", "Z", MR, MP) == (sd, asked_r2 - arc.FEED_DELAY, asked_r2), tail_of("1D", "A", MR, MP))
    r1 = asked_r - arc.FEED_DELAY
    rd_at = lambda sc, at: list(read("1D", sc, 0, END, MP, MR, at=at)["c"])
    chk("A REPLY'S REACH NAMES IT (2026-11-06): as of the first reply's reach, after the next landed, the first is read - its candles, a name only it held, its reach and moment; THE MARKET'S WORD THROUGH A MOMENT (2026-11-07): a moment between the two reaches the first, one at or past the second's the newest, one before the first's none",
        rd_at("A", r1) == [10.0, 10.0, 11.0] and rd_at("Z", r1) == [30.0, 30.0, 31.0] and rd_at("N", r1) == [5.0] and tail_of("1D", "A", MR, MP, at=r1) == (sd, r1, asked_r) and market_tail("1D", MR, at=r1) == (sd, asked_r)
        and rd_at("A", r1 + 1) == [10.0, 10.0, 11.0] and market_tail("1D", MR, at=r1 + 1) == (sd, asked_r) and rd_at("A", asked_r2 - arc.FEED_DELAY + 1) == [10.0, 10.0, 11.5]
        and market_tail("1D", MR, at=asked_r2) == (sd, asked_r2) and rd_at("Z", r1 - 1) == [30.0, 30.0] and market_tail("1D", MR, at=r1 - 1) is None and market_tail("1D", MR) == (sd, asked_r2),
        (rd_at("A", r1), rd_at("Z", r1), rd_at("N", r1), tail_of("1D", "A", MR, MP, at=r1), rd_at("A", r1 + 1)))
    del held_view
    _REPLIES.clear()                                             # the reader let go
    put_reply("1D", sd, since_r, asked_r2 + 1, ["A"], encode(bars_r2, "1D", "rig", cal), MR)
    left = sorted(x.name for x in (MR / "1D").glob("@reply~*.bin"))
    chk("...every reply of the session under way stays, each with its own words beside it", left == ["@reply~%d.bin" % x for x in (asked_r, asked_r2, asked_r2 + 1)]
        and sorted(x.name for x in (MR / "1D").glob("@reply~*.json")) == ["@reply~%d.json" % x for x in (asked_r, asked_r2, asked_r2 + 1)], left)
    (MR / "1D" / ("@reply~%d.bin" % (asked_r2 + 1))).rename(MR / "1D" / "moved.bin")
    chk("...a pointer whose file is gone reads no reply, never a failure", reply("1D", MR) is None and rd_c("A") == [10.0, 10.0], rd_c("A"))
    (MR / "1D" / "moved.bin").rename(MR / "1D" / ("@reply~%d.bin" % (asked_r2 + 1)))
    was_r = XT._PINNED
    try:
        XT._PINNED = str(int(end_r) // _MS)
        froze = reply("1D", MR) is None and market_tail("1D", MR) is None and tail_of("1D", "A", MR, MP) is None and rd_c("A") == [10.0, 10.0]
        put_reply("1D", sd, since_r, asked_r2 + 3, ["A"], encode(bars_r2, "1D", "rig", cal), MR)
        froze = froze and not (MR / "1D" / ("@reply~%d.bin" % (asked_r2 + 3))).exists()
    finally:
        XT._PINNED = was_r
    chk("...a frozen instance has none, reads the file as it is and writes none", froze)
    arc.add(mrep(sd, [dbar("A", sd, 11.75), dbar("Z", sd, 31.75)]), MP)
    refresh_market("1D", MP, MR)
    chk("...THE DAY SETTLED IN THE PACK: the reply is over (no session under way, no stamp); the reads are the archive's rows; the settling logged like every session a write takes in (a cube can have laid the reply's numbers)",
        reply("1D", MR) is None and market_tail("1D", MR) is None and tail_of("1D", "A", MR, MP) is None and rd_c("A") == [10.0, 10.0, 11.75] and rd_c("Z") == [30.0, 30.0, 31.75]
        and [(f["scope"], f["first"]) for f in fixes_since(seq_r, MR)] == [(pf.MARKET, sd)], (rd_c("A"), fixes_since(seq_r, MR)))
    chk("...as of a reach of its replies too: a settled day's reply is never read", reply("1D", MR, r1) is None and market_tail("1D", MR, at=r1) is None and rd_at("A", r1) == [10.0, 10.0, 11.75], rd_at("A", r1))
    _REPLIES.clear()
    _KEPT_REPLIES.clear()                                        # the readers let go
    nd = d[3]
    asked_n = XT.parts_ns(cal, nd)[1] + 3_600 * XT.NS
    put_reply("1D", nd, XT.parts_ns(cal, nd)[0], asked_n, ["A"], encode([dbar("A", nd, 12.0)], "1D", "rig", cal), MR)
    left_n = sorted(x.name for x in (MR / "1D").glob("@reply~*"))
    chk("...the first reply of the next session takes the earlier session's replies with it; its own stands", left_n == ["@reply~%d.bin" % asked_n, "@reply~%d.json" % asked_n], left_n)
    # A READER NEVER WRITES THE MARKET'S STORE (2026-11-04): the pack grows, the writer holds the lock for as long as it takes - a reader answers at once, from the last state; the session arrives when the writer is done
    import threading
    M2, MS2 = td / "archive_r", td / "store_r"
    arc.add(mrep(d[0], [dbar("A", d[0], 10.0)]), M2)
    refresh_market("1D", M2, MS2)
    arc.add(mrep(d[1], [dbar("A", d[1], 11.0)]), M2)
    locked, release = threading.Event(), threading.Event()

    def writer_holds():
        with fileio.FileLock(_mstate_path("1D", MS2).with_suffix(".lock")):
            locked.set()
            release.wait(30)
    held_by = threading.Thread(target=writer_holds, daemon=True)
    held_by.start()
    locked.wait(10)
    t_read = time.perf_counter()
    before_writer = list(read("1D", "A", 0, END, M2, MS2)["c"])
    t_read = time.perf_counter() - t_read
    sessions_read = sorted(_held_frames("1D", "A", M2, MS2))
    release.set()
    held_by.join(10)
    chk("A READER NEVER WRITES THE MARKET'S STORE: the pack has a new session and the writer holds the lock - a read answers at once from the last state, the session absent, the state not moved",
        before_writer == [10.0] and t_read < 5.0 and sessions_read == [d[0]] and sorted(market_state("1D", MS2)["held"]) == [d[0]], (before_writer, t_read, sessions_read))
    refresh_market("1D", M2, MS2)
    chk("...and once the refresh's process has taken it in, the session reads", list(read("1D", "A", 0, END, M2, MS2)["c"]) == [10.0, 11.0], list(read("1D", "A", 0, END, M2, MS2)["c"]))
    pm_f = path_of("1D", "A", MS)
    raw_f = pm_f.read_bytes()
    pm_f.write_bytes(b"OCS0" + raw_f[4:])
    said_f = None
    try:
        read_plain("1D", "A", 0, END, M, MS)
    except ValueError as ex:
        said_f = str(ex)
    chk("A MARKET FILE OF ANOTHER FORMAT is said at the pane, never read as no candles, and asked of the refresh", said_f is not None and "another format" in said_f and ("1D", "A") in WANTED_FILES, said_f)
    done_f = bring_up(lambda *_: None, M, MS, asked=list(WANTED_FILES))
    chk("...which writes it again: the bring-up walks every file of the market's size too, and writes this one before the wants are asked", done_f["files"] == 1 and done_f["wanted"] == 0 and _table_at(pm_f)[1] is not None and len(read_plain("1D", "A", 0, END, M, MS)["start"]) > 0, done_f)
    # THE FROZEN WORLD (2026-10-31): a proving instance (exchange_time pinned) reads the machine's files as they are - never brought up to
    # the archive, never written - and every read, every session's asked moment, is cut at its moment; no tail is its
    was = XT._PINNED
    full, asked_free = read("1m", "R", 0, END, A, S), asked("1m", "R", A, S)
    p1, pm = path_of("1m", "R", S), path_of("1D", "A", MS)
    mt1, hd1, mtm, seq0, seqm = os.path.getmtime(p1), _head(p1), os.path.getmtime(pm), fix_seq(S), fix_seq(MS)
    arc.add(rep("R", d[1], d[1], [bar(d[1], 0, 99.0)]), A)       # a correction of a held session lands in the archive
    arc.add(mrep(d[4], [dbar("A", d[4], 14.0)]), M)               # a later session lands in the whole market's pack
    try:
        XT._PINNED = str((ns(d[4], 1) + M1 // 2) // _MS)         # half a minute into d[4]'s second minute
        now = XT.now_ns()
        fz = read("1m", "R", 0, END, A, S)
        want = [c for s0, c in zip(full["start"], full["c"]) if s0 < now]
        mkt = refresh_market("1D", M, MS)
        fm = read("1D", "A", 0, END, M, MS)
        c1 = (list(fz["c"]) == want and want[-1] == 14.0 and len(want) < len(full["c"]) and os.path.getmtime(p1) == mt1 and _head(p1) == hd1
              and fix_seq(S) == seq0)
        c2 = np.array_equal(asked("1m", "R", A, S), asked_free) and tail_of("1m", "R", S) is None
        c3 = mkt == market_state("1D", MS) and os.path.getmtime(pm) == mtm and list(fm["c"]) == [10.0, 11.5, 12.0, 13.0] and fix_seq(MS) == seqm
    finally:
        XT._PINNED = was
    chk("THE FROZEN WORLD: pinned, a security's file is read as it is (a correction in the archive not taken in, nothing written, no fix logged) and the read holds no row begun at or after the moment",
        c1, (list(fz["c"]), want))
    chk("...each session's asked moment is the machine's fact, read as it stands (a reader's cut bounds how far the data reaches - capping the fact had left the last candle unreached), and the file has no tail of the instance's", c2)
    chk("...the whole market's pack is not taken in: its state as it stands, no security's file written, its later session unread", c3, list(fm["c"]))
    refresh_market("1D", M, MS)                                  # the refresh's process takes the market's later session in
    after, am = read("1m", "R", 0, END, A, S), read("1D", "A", 0, END, M, MS)
    chk("...unpinned, a security's file is brought up at its read and the market's by its refresh (the correction read and logged; the market's later session appended)",
        99.0 in list(after["c"]) and fix_seq(S) == seq0 + 1 and list(am["c"]) == [10.0, 11.5, 12.0, 13.0, 14.0], (list(after["c"]), list(am["c"])))
    # THE LOG IS READ BY WHAT WAS APPENDED (2026-11-06): equal to a whole read of its whole lines however it grows, is cut or is rewritten
    FL = td / "fixlog"
    flp = _fix_path(FL)

    def whole():                                             # what a whole read finds: every whole line
        return [json.loads(x) for x in flp.read_bytes().decode("utf-8").split("\n")[:-1] if x.strip()] if flp.exists() else []
    parsed = [0]
    was_loads = json.loads

    def counting(s_, *a_, **k_):
        parsed[0] += 1
        return was_loads(s_, *a_, **k_)
    json.loads = counting
    try:
        for k_ in range(3):
            log_fix("1m", "R%d" % k_, "2025-03-0%d" % (k_ + 3), FL)
        c1 = _fixes(FL) == whole() and len(_fixes(FL)) == 3
        parsed[0] = 0
        log_fix("1m", "R3", "2025-03-06", FL)
        log_fix("1D", "@market", "2025-03-07", FL)
        was_open, opened = fileio.open_held, [0]
        fileio.open_held = lambda *a_, **k_: (opened.__setitem__(0, opened[0] + 1), was_open(*a_, **k_))[1]
        try:
            got = _fixes(FL)
        finally:
            fileio.open_held = was_open
        n_parsed = parsed[0]                                  # log_fix reads the log for its sequence too: each appended line parsed once, by whoever read first
        c2 = n_parsed == 2 and opened[0] == 0 and got == whole() and len(got) == 5 and _FIX_SEQ[str(flp)][1] == flp.stat().st_size
        with open(flp, "ab") as fh_:
            fh_.write(b'{"seq": 6, "size": "1m", "sco')        # a line still being written
        c3 = _fixes(FL) == whole() and len(_fixes(FL)) == 5
        with open(flp, "ab") as fh_:
            fh_.write(b'pe": "R4", "first": "2025-03-07", "at": 1.0}\n')
        c4 = _fixes(FL) == whole() and len(_fixes(FL)) == 6 and _fixes(FL)[-1]["scope"] == "R4"
        lines_ = flp.read_bytes().split(b"\n")
        flp.write_bytes(b"\n".join(lines_[:2]) + b"\n")         # cut shorter
        c5 = _fixes(FL) == whole() and len(_fixes(FL)) == 2
        flp.write_bytes(b"".join(json.dumps({"seq": k_ + 1, "size": "1h", "scope": "Z%d" % k_, "first": "2025-03-03", "at": 2.0}).encode() + b"\n" for k_ in range(9)))   # rewritten longer, other lines
        c6 = _fixes(FL) == whole() and [f_["scope"] for f_ in _fixes(FL)] == ["Z%d" % k_ for k_ in range(9)]
        flp.unlink()                                          # deleted while this process holds it: the name goes at once
        c7 = _fixes(FL) == [] and not flp.exists()
        log_fix("1m", "N0", "2025-03-03", FL)                 # another file at its name
        log_fix("1m", "N1", "2025-03-04", FL)
        c8 = _fixes(FL) == whole() and [f_["scope"] for f_ in _fixes(FL)] == ["N0", "N1"]
    finally:
        json.loads = was_loads
    chk("THE FIX LOG IS READ BY WHAT WAS APPENDED: equal to a whole read of its whole lines", c1)
    chk("...an append parses the appended lines alone, read through the handle held open: no file opened for it", c2, (n_parsed, opened[0], len(got)))
    chk("...a line still being written is read when its end has arrived", c3 and c4)
    chk("...a log cut shorter, or rewritten longer under other lines, is read again from its start", c5 and c6)
    chk("...THE HANDLE STOPS NO ONE: the log deleted while held goes at once and reads as none; another file at its name is read from its start", c7 and c8)
    # A FILE SAYS WHAT IT HOLDS, SESSION BY SESSION; A FILE BUILT FROM ANOTHER NAMES WHAT IT READ: every file of a store against a store made
    # fresh from the same archive, after every step of a sequence of the vendor's answers
    quiet = lambda *_: None
    KA, KB = XT.size_named(5, "minute"), XT.size_named(15, "minute")
    zs = ["1m", KA, KB]

    def ints(z, name, root_):
        try:
            return read_ints(z, name, root_)
        except (ValueError, FileNotFoundError):
            return None

    def days_held(z, name, root_):
        r_ = ints(z, name, root_)
        return [] if r_ is None else sorted(set(_sessions_of(r_[:, 0])))

    def first_moved(was_, now_):
        """The first session whose rows differ between two versions of a file, None when none does."""
        was_ = np.empty((0, len(FIELDS)), dtype=np.int64) if was_ is None else was_
        now_ = np.empty((0, len(FIELDS)), dtype=np.int64) if now_ is None else now_
        common_ = min(len(was_), len(now_))
        dif_ = np.flatnonzero((was_[:common_] != now_[:common_]).any(axis=1))
        k_ = int(dif_[0]) if len(dif_) else (common_ if len(was_) != len(now_) else None)
        if k_ is None:
            return None
        at_ = [int(x_[k_, 0]) for x_ in (was_, now_) if k_ < len(x_)]
        return _sessions_of([min(at_)])[0]

    def bars_at(day, ks, c0):
        return [bar(day, k_, c0 + 0.01 * k_) for k_ in ks]

    def _oracle_table(z, name, root_, arch_):
        """A file's table as the rig says it from the file's own rows, session by session, by hand: [moment, first row, a digest of the
        session's rows, the digest of the source's rows of that session (0 for a file read from a pack)]."""
        r_ = read_ints(z, name, root_)
        src_ = None if published(z, arch_) else read_ints(source_of(z, cal, arch_), name, root_)
        out_ = []
        names_ = list(_sessions_of(r_[:, 0])) if len(r_) else []
        for s_ in sorted(set(names_)) if src_ is None else sorted(set(_sessions_of(src_[:, 0]))):
            a_, b_ = _session_stretches([s_])[0]
            mine_ = r_[(r_[:, 0] >= a_) & (r_[:, 0] < b_)]
            theirs_ = 0 if src_ is None else _digest(src_[(src_[:, 0] >= a_) & (src_[:, 0] < b_)].tobytes())
            out_.append([a_, int(np.searchsorted(r_[:, 0], a_)), _digest(mine_.tobytes()), theirs_])
        return np.array(out_, dtype=np.int64).reshape(-1, _ENTRY)
    # a. THE REPORT'S CASE: three settled sessions, files at the published size and two kept sizes; the last session answered empty, then in full again
    AE, SE = td / "archive_e", td / "store_e"
    arc.add(rep("E", d[0], d[2], bars_at(d[0], [0, 1, 7], 1.0) + bars_at(d[1], [0, 1, 7], 2.0) + bars_at(d[2], [0, 1, 7], 3.0)), AE)
    for z in zs:
        refresh(z, "E", AE, SE)
    arc.add(rep("E", d[2], d[2], [], asked=arc.settled_at(d[2], cal) // XT.NS + 120), AE)
    bring_up(quiet, AE, SE)
    out_e = {z: days_held(z, "E", SE) for z in zs}
    arc.add(rep("E", d[2], d[2], bars_at(d[2], [0, 1, 7], 3.0), asked=arc.settled_at(d[2], cal) // XT.NS + 180), AE)
    bring_up(quiet, AE, SE)
    back_e = {z: days_held(z, "E", SE) for z in zs}
    chk("THE REPORT'S CASE: a session held, answered empty by a later frame, then in full again - every file, at the published size and at each kept size, holds it again",
        all(out_e[z] == d[:2] for z in zs) and all(back_e[z] == d[:3] for z in zs), (out_e, back_e))
    # b and c. THE ORACLE AND THE LOG at every step of two sequences: emptied and returned at the file's last session, and in its middle
    full_ = {d[0]: [0, 1, 7], d[1]: [0, 1, 2], d[2]: [0, 5, 20], d[3]: [0, 3, 16]}

    def seq_of(gone):
        return [("the first sessions", [(d[0], d[2], bars_at(d[0], full_[d[0]], 1.0) + bars_at(d[1], full_[d[1]], 2.0) + bars_at(d[2], full_[d[2]], 3.0))]),
                ("a new session", [(d[3], d[3], bars_at(d[3], full_[d[3]], 4.0))]),
                ("a correction of equal length", [(d[1], d[1], bars_at(d[1], full_[d[1]], 2.5))]),
                ("a correction that comes back thinner", [(d[2], d[2], bars_at(d[2], [0], 3.0))]),
                ("a session emptied", [(gone, gone, [])]),
                ("the session returned", [(gone, gone, bars_at(gone, full_[gone], 9.0))]),
                ("a confirmation", [(gone, gone, bars_at(gone, full_[gone], 9.0))]),
                ("a frame putting several sessions again, one moved", [(d[1], d[3], bars_at(d[1], full_[d[1]], 2.5 if gone != d[1] else 9.0) + bars_at(d[2], [0, 1], 3.0)
                                                                         + bars_at(d[3], full_[d[3]], 4.0 if gone != d[3] else 9.0))]),
                ("a frame of the session under way alone", [(d[4], d[4], bars_at(d[4], [0], 5.0), (XT.parts_ns(cal, d[4])[1] // XT.NS) + 30 * 60)])]
    oracle_bad, log_bad = [], []
    for si, gone in enumerate([d[3], d[1]]):
        AQ, SQ = td / ("archive_q%d" % si), td / ("store_q%d" % si)
        step_at = arc.settled_at(d[3], cal) // XT.NS + 60
        for k, (what, replies) in enumerate(seq_of(gone)):
            was_q = {z: ints(z, "Q", SQ) for z in zs}
            seq_q = fix_seq(SQ)
            for rp_ in replies:
                step_at += 60
                arc.add(rep("Q", rp_[0], rp_[1], rp_[2], asked=rp_[3] if len(rp_) > 3 else step_at), AQ)
            if k == 0:
                for z in zs:
                    refresh(z, "Q", AQ, SQ)
            else:
                bring_up(quiet, AQ, SQ)
            FQ = td / ("fresh_q%d_%d" % (si, k))
            for z in zs:
                refresh(z, "Q", AQ, FQ)
            logged_q = fixes_since(seq_q, SQ)
            for z in zs:
                now_q, fresh_q = ints(z, "Q", SQ), ints(z, "Q", FQ)
                if now_q is None or fresh_q is None or not np.array_equal(now_q, fresh_q):
                    oracle_bad.append((gone, what, z, "rows", None if now_q is None else len(now_q), None if fresh_q is None else len(fresh_q)))
                (hq, tq), (hf, tf) = table(z, "Q", SQ), table(z, "Q", FQ)
                if tq is None or tf is None or not np.array_equal(tq, tf) or not np.array_equal(tq, _oracle_table(z, "Q", SQ, AQ)):
                    oracle_bad.append((gone, what, z, "table"))
                elif (hq["id"], hq.get("src_id")) != (hf["id"], hf.get("src_id")) or (not published(z, AQ) and hq["src_id"] != table(hq["src"], "Q", SQ)[0]["id"]):
                    oracle_bad.append((gone, what, z, "identity"))
                moved_q = first_moved(was_q[z], now_q) if k else None
                if moved_q is not None and not any(f_["size"] == z and f_["scope"] == "Q" and f_["first"] <= moved_q for f_ in logged_q):
                    log_bad.append((gone, what, z, moved_q, [(f_["size"], f_["first"]) for f_ in logged_q]))
    chk("THE ORACLE: after every step - a new session, corrections of equal length and thinner, a session emptied and returned at the file's last session and in its middle, a confirmation, a frame putting several again, a frame of the session under way - every file holds the rows of a store made fresh from the same archive",
        oracle_bad == [], oracle_bad)
    chk("THE LOG: every file whose rows changed in a step is named by an entry logged in that step at or before the first session that changed", log_bad == [], log_bad)
    # d. THE TABLE IS BOUND TO ITS ROWS: rows written by a writer that knows no table (the code that answers until the switch, and after a step back)
    P1 = zs[0]
    AB, SB = td / "archive_b", td / "store_b"
    step_b = arc.settled_at(d[3], cal) // XT.NS + 60
    arc.add(rep("B", d[0], d[1], bars_at(d[0], [0, 1, 7], 1.0) + bars_at(d[1], [0, 1, 7], 2.0), asked=step_b), AB)
    for z in zs:
        refresh(z, "B", AB, SB)
    pb_b = path_of(P1, "B", SB)

    def knows_no_table(lo_, new_):
        """The older writer: rows written from row lo_, the file cut after them when they reach its end, the header written again keeping every key it does not know."""
        h_ = _head(pb_b)
        n_ = max(h_["rows"], lo_ + len(new_))
        with _in_place(pb_b) as (fh_, _g):
            fh_.seek(HEADER + lo_ * _ROW)
            fh_.write(new_.tobytes())
            if lo_ + len(new_) >= h_["rows"]:
                fh_.truncate()
            _write_head(fh_, dict(h_, rows=n_, last=_sessions_of(new_[-1:, 0])[0], frames=arc.count(archive_size(P1), "B", AB)))
    arc.add(rep("B", d[2], d[2], bars_at(d[2], [0, 3], 3.0), asked=step_b + 60), AB)
    knows_no_table(_head(pb_b)["rows"], encode(bars_at(d[2], [0, 3], 3.0), P1, "rig", cal))
    stale_a = table(P1, "B", SB)
    bring_up(quiet, AB, SB)
    FB = td / "fresh_b1"
    for z in zs:
        refresh(z, "B", AB, FB)
    same_a = all(np.array_equal(ints(z, "B", SB), ints(z, "B", FB)) and np.array_equal(table(z, "B", SB)[1], table(z, "B", FB)[1]) for z in zs)
    arc.add(rep("B", d[1], d[1], bars_at(d[1], [0, 1, 7], 2.5), asked=step_b + 120), AB)
    knows_no_table(3, encode(bars_at(d[1], [0, 1, 7], 2.5), P1, "rig", cal))
    stale_b = table(P1, "B", SB)
    bring_up(quiet, AB, SB)
    FB2 = td / "fresh_b2"
    for z in zs:
        refresh(z, "B", AB, FB2)
    same_b = all(np.array_equal(ints(z, "B", SB), ints(z, "B", FB2)) and np.array_equal(table(z, "B", SB)[1], table(z, "B", FB2)[1]) for z in zs)
    chk("THE TABLE IS BOUND TO ITS ROWS: rows appended and the file cut after them by a writer that knows no table - the stale table is never read as the table, the next bring-up makes it again and the built files follow (every file as a fresh store's)",
        stale_a[0] is not None and stale_a[1] is None and same_a, (stale_a[1], same_a))
    chk("...a block of equal length replaced where it stands, only the generation moved: the same", stale_b[0] is not None and stale_b[1] is None and same_b, (stale_b[1], same_b))
    # f. CURRENT IS TWO HEADERS: a bring-up with nothing changed opens no row and asks nothing of the archive; a frame of the session under way alone writes no built file
    counted_f = {"rows": 0, "archive": 0, "reduced": 0, "table made": 0}
    was_f = {"_rows_in": globals()["_rows_in"], "_reduced": globals()["_reduced"], "_tabled": globals()["_tabled"], "held_sessions": globals()["held_sessions"]}
    was_arc = (arc.held, arc.read_sessions, arc.pages)

    def counting_f(name_, what_):
        def f_(*a_, **k_):
            counted_f[what_] += 1
            return was_f[name_](*a_, **k_)
        return f_

    def counting_arc(fn_):
        def f_(*a_, **k_):
            counted_f["archive"] += 1
            return fn_(*a_, **k_)
        return f_
    built_f = [p_ for z in zs[1:] for p_ in (SB / z).glob("s~*.bin")]
    bytes_f = {str(p_): p_.read_bytes() for p_ in built_f}
    src_f = pb_b.read_bytes()
    globals().update({"_rows_in": counting_f("_rows_in", "rows"), "_reduced": counting_f("_reduced", "reduced"), "_tabled": counting_f("_tabled", "table made"), "held_sessions": counting_f("held_sessions", "table made")})
    arc.held, arc.read_sessions, arc.pages = (counting_arc(x_) for x_ in was_arc)
    try:
        done_f = bring_up(quiet, AB, SB)
        quiet_f = dict(counted_f)
        arc.held, arc.read_sessions, arc.pages = was_arc
        arc.add(rep("B", d[4], d[4], bars_at(d[4], [0], 5.0), asked=(XT.parts_ns(cal, d[4])[1] // XT.NS) + 30 * 60), AB)
        arc.held, arc.read_sessions, arc.pages = (counting_arc(x_) for x_ in was_arc)
        counted_f.update({k_: 0 for k_ in counted_f})
        bring_up(quiet, AB, SB)
        under_f = dict(counted_f)
    finally:
        globals().update(was_f)
        arc.held, arc.read_sessions, arc.pages = was_arc
    chk("CURRENT IS TWO HEADERS: a bring-up with nothing changed opens no row, makes no table, reads no candle of the archive and writes nothing",
        quiet_f == {"rows": 0, "archive": 0, "reduced": 0, "table made": 0} and done_f["failed"] == 0 and done_f["files"] == 0 and done_f["kept"] == 0, (quiet_f, done_f))
    chk("...a pack moved by a frame of the session under way alone brings no session anything: no file is written, the source's nor a built one's, and nothing is reduced",
        set(under_f.values()) == {0} and len(bytes_f) == 2 and all(p_.read_bytes() == bytes_f[str(p_)] for p_ in built_f) and pb_b.read_bytes() == src_f, under_f)
    # g. THE IDENTITIES A READ ANSWERS: of every settled session, held_sessions of the rows answered (the file's, its table's); a session
    # answered from behind has the identity the bring-up then writes for it, and the bring-up changes no identity a reading answers
    settled_g = lambda r_: r_[r_[:, 1] != UNDER_WAY]
    g_bad = []
    for z in zs:
        _cols_g, rd_g = read_reading(z, "B", 0, END, AB, SB)
        own_g = held_sessions(ints(z, "B", SB))[:, [0, 2]]
        own_g = own_g[own_g[:, 1] != _NONE_HELD]
        if not np.array_equal(settled_g(rd_g), own_g) or not np.array_equal(settled_g(rd_g), table(z, "B", SB)[1][:, [0, 2]][table(z, "B", SB)[1][:, 2] != _NONE_HELD]) or not np.array_equal(reading(z, "B", 0, END, AB, SB), rd_g):
            g_bad.append((z, "read", settled_g(rd_g).tolist(), own_g.tolist()))
    arc.add(rep("B", d[3], d[3], bars_at(d[3], [0, 2, 7], 4.0), asked=step_b + 180), AB)   # a settled session the files do not hold yet: answered from behind
    first_g = int(_session_stretches([d[3]])[0, 0])
    behind_g = {z: reading(z, "B", 0, END, AB, SB) for z in zs}
    lacked_g = [z for z in zs if first_g in held_sessions(ints(z, "B", SB))[:, 0].tolist()]   # the files hold it not yet: what was answered was made in memory
    bring_up(quiet, AB, SB)
    for z in zs:
        after_g = reading(z, "B", 0, END, AB, SB)
        ent_g = table(z, "B", SB)[1]
        ent_g = ent_g[ent_g[:, 0] == first_g]
        if first_g not in settled_g(behind_g[z])[:, 0].tolist() or not np.array_equal(behind_g[z], after_g) or len(ent_g) != 1 or int(ent_g[0, 2]) != int(behind_g[z][behind_g[z][:, 0] == first_g][0, 1]):
            g_bad.append((z, "behind", behind_g[z].tolist(), after_g.tolist()))
    chk("THE IDENTITIES A READ ANSWERS: at every size, read_reading's identity of each settled session is held_sessions of the rows it answered and the table's entry, reading answers the same "
        "without the rows; a session answered from behind (the pack holds it, the files not yet) has the identity the bring-up then writes, and that bring-up changes no identity a reading answers",
        g_bad == [] and lacked_g == [], (g_bad, lacked_g))
    # A READ OF A CURRENT BUILT FILE: two headers, each beside its bound table unread - no entry loaded, nothing digested
    loaded_g = {"entries": 0, "digested": 0}
    was_g = {"_bound": globals()["_bound"], "_whole": globals()["_whole"]}

    def bound_g(fh_, h_, g_, whole=True):
        loaded_g["entries"] += 1 if whole else 0
        return was_g["_bound"](fh_, h_, g_, whole)

    def whole_g(*a_, **k_):
        loaded_g["digested"] += 1
        return was_g["_whole"](*a_, **k_)
    globals().update({"_bound": bound_g, "_whole": whole_g})
    try:
        cur_g = [z for z in zs[1:] if _current_with_pack(z, "B", table(z, "B", SB)[0], AB, SB)]
        loaded_g.update({k_: 0 for k_ in loaded_g})
        rows_g = [len(read(z, "B", 0, END, AB, SB)["start"]) for z in zs[1:]]
    finally:
        globals().update(was_g)
    chk("A READ OF A CURRENT BUILT FILE loads no entry of any table and digests nothing: two headers, each beside its table bound and unread",
        cur_g == zs[1:] and loaded_g == {"entries": 0, "digested": 0} and all(n_ > 0 for n_ in rows_g), (cur_g, loaded_g, rows_g))
    # h. A CORRECTION COSTS WHAT MOVED: after every kind of change each file against one made whole from the same replies, byte for byte but the
    # generation, and the rows its bring-up read and wrote against those that moved, worked out by hand from the file before and after
    AC, SC = td / "archive_c", td / "store_c"
    ks = [0, 1, 7, 20]
    bars_c = lambda i_, c0, more=(): bars_at(d[i_], ks + list(more), c0)
    step_c = [arc.settled_at(d[6], cal) // XT.NS]

    def answers(said):
        """The vendor says each session d[i] of {i: its candles} again."""
        step_c[0] += 60
        for i_, cands in said.items():
            arc.add(rep("C", d[i_], d[i_], cands, asked=step_c[0]), AC)
    touched = {"read": [], "written": []}
    left_c = []                                              # every state a write left its file in before it ended

    class Watched:
        """An open file whose reads and writes are noted: (its path, the byte, how many)."""
        def __init__(self, fh_, path):
            self.fh_, self.path = fh_, path

        def __getattr__(self, what_):
            return getattr(self.fh_, what_)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            self.fh_.close()

        def read(self, *n_):
            at_, got_ = self.fh_.tell(), self.fh_.read(*n_)
            touched["read"].append((str(self.path), at_, len(got_)))
            return got_

        def write(self, b_):
            touched["written"].append((str(self.path), self.fh_.tell(), len(b_)))
            self.fh_.write(b_)
            self.fh_.flush()
            left_c.append((self.path, Path(self.path).read_bytes()))
    was_c = (_in_place, fileio.open_read)

    @contextlib.contextmanager
    def watched_write(path):
        with was_c[0](path) as (fh_, g_):
            left_c.append((path, Path(path).read_bytes()))
            yield Watched(fh_, path), g_

    def watched_bring_up():
        for noted in (*touched.values(), left_c):
            noted.clear()
        globals()["_in_place"], fileio.open_read = watched_write, lambda path, *a_: Watched(was_c[1](path, *a_), path)
        try:
            return bring_up(quiet, AC, SC)
        finally:
            globals()["_in_place"], fileio.open_read = was_c

    def rows_touched(what_, z, n_):
        """Which of the first n_ rows of C's file of a size were read, or written."""
        return {i_ for path, at_, len_ in touched[what_] if path == str(path_of(z, "C", SC)) and at_ >= HEADER
                for i_ in range((at_ - HEADER) // _ROW, min(n_, (at_ - HEADER + len_ + _ROW - 1) // _ROW))}

    def by_hand(r_):
        """{session: (its rows' places, their bytes)} of a file's rows."""
        at_ = {}
        for i_, x_ in enumerate(_sessions_of(r_[:, 0]).tolist()):
            at_.setdefault(x_, []).append(i_)
        return {x_: (v_, r_[v_].tobytes()) for x_, v_ in at_.items()}

    def but_the_generation(z, root_):
        raw_ = path_of(z, "C", root_).read_bytes()
        return raw_[:_GEN_AT], raw_[HEADER:-16], raw_[-8:]
    answers({i_: bars_c(i_, 10.0 * (i_ + 1)) for i_ in range(5)})
    for z in zs:
        refresh(z, "C", AC, SC)
    bring_up(quiet, AC, SC)
    under_it = bars_c(1, 22.0)
    under_it[0]["h"] -= 0.25                                 # the high of a minute that is not the highest of the candles built of it
    unlike_c, more_c, none_c = [], [], {}
    for k, (what, said) in enumerate([("one session corrected in the middle", {1: bars_c(1, 21.0)}),
                                      ("two apart corrected, the one between them said again the same", {1: bars_c(1, 22.0), 2: bars_c(2, 30.0), 3: bars_c(3, 41.0)}),
                                      ("a correction under every built candle", {1: under_it}),
                                      ("a session that gained a candle", {1: bars_c(1, 22.0, [40])}),
                                      ("one that lost a candle and a later one that gained one", {1: bars_c(1, 22.0), 3: bars_c(3, 41.0, [40])}),
                                      ("a session answered empty", {2: []}),
                                      ("the same session back", {2: bars_c(2, 30.0)}),
                                      ("a later session and a correction of the first", {0: bars_c(0, 11.0), 5: bars_c(5, 60.0)}),
                                      ("the last session corrected", {5: bars_c(5, 61.0)})]):
        then_c, seq_c = {z: by_hand(ints(z, "C", SC)) for z in zs}, fix_seq(SC)
        answers(said)
        watched_bring_up()
        FC = td / ("fresh_c%d" % k)
        for z in zs:
            refresh(z, "C", AC, FC)
            if but_the_generation(z, SC) != but_the_generation(z, FC):
                unlike_c.append((what, z))
            then_, now_ = then_c[z], by_hand(ints(z, "C", SC))
            n_then, n_now = (sum(len(v_[0]) for v_ in x_.values()) for x_ in (then_, now_))
            wrote, read_ = rows_touched("written", z, n_now), rows_touched("read", z, min(n_then, n_now))
            moved_ = {i_ for x_, v_ in now_.items() if then_.get(x_) != v_ for i_ in v_[0]}
            elsewhere = {i_ for x_, v_ in now_.items() if x_ in then_ and then_[x_][1] == v_[1] and then_[x_][0] != v_[0] for i_ in then_[x_][0]}
            again = {i_ for x_, v_ in now_.items() if z == P1 and (x_ not in then_ or then_[x_][1] != v_[1]) for i_ in v_[0]}   # a source's sessions that moved, read by the files built of it
            if wrote != moved_ or not read_ <= elsewhere | again:
                more_c.append((what, z, sorted(wrote), sorted(moved_), sorted(read_), sorted(elsewhere | again)))
            if then_ == now_:
                none_c[(what, z)] = (len(wrote), [f_ for f_ in fixes_since(seq_c, SC) if f_["size"] == z])
    chk("A CORRECTION COSTS WHAT MOVED: after a correction in the middle, two apart, a candle gained, lost, lost and gained, a session emptied and back, a later session with a correction - every file is byte for byte the file made whole from the same replies (its generation apart)",
        unlike_c == [], unlike_c)
    chk("...and its bring-up wrote the rows that moved or stand elsewhere and no other, and read none but those put elsewhere and the sessions a built file reads again", more_c == [], more_c)
    chk("...a correction that moves no built candle writes no row of a built file and logs no fix of it; the file says what it read, in its table alone",
        [none_c.get(("a correction under every built candle", z)) for z in zs[1:]] == [(0, []), (0, [])], none_c)
    words_c = {z: _listed(z, SC) for z in zs}
    done_c = watched_bring_up()
    chk("...and the next pass has nothing to do: no file's word moves", done_c["files"] == done_c["kept"] == done_c["failed"] == 0 and not touched["written"] and words_c == {z: _listed(z, SC) for z in zs}, (done_c, touched["written"]))
    MZ = next(z_ for z_ in sizes(M) if market(z_, M))
    AW, SW = td / "archive_w", td / "store_w"                # a whole market's day said again: every name of it is taken in again, one of them says something else
    for day in d[:3]:
        arc.add(mrep(day, [dbar("A", day, 10.0), dbar("B", day, 20.0)]), AW)
    refresh_market(MZ, AW, SW)
    words_w = _listed(MZ, SW)
    arc.add(mrep(d[1], [dbar("A", d[1], 10.5), dbar("B", d[1], 20.0)], asked=arc.settled_at(d[1], cal) // XT.NS + 9000), AW)
    refresh_market(MZ, AW, SW)
    now_w = _listed(MZ, SW)
    chk("...a market's session said again: the file of a name it says the same of is not written (its word stands), the corrected one's is",
        now_w["B"] == words_w["B"] and now_w["A"] != words_w["A"] and read_ints(MZ, "A", SW)[:, FIELDS.index("c")].tolist() == [10_000_000, 10_500_000, 10_000_000], (words_w, now_w))
    # a writer that dies at any point of a correction that moves rows along: each state it can leave, put in the file's place
    closes_c = lambda z: list(read_plain(z, "C", 0, END, AC, SC)["c"])
    old_c = {z: closes_c(z) for z in zs}
    answers({1: bars_c(1, 23.0, [40])})
    watched_bring_up()
    new_c, whole_c, states = {z: closes_c(z) for z in zs}, {z: but_the_generation(z, SC) for z in zs}, list(left_c)
    half_c, takes_c = [], _WRITE_TAKES
    globals()["_WRITE_TAKES"] = -1.0                         # the writer is dead, not writing
    try:
        for k, (path, raw_) in enumerate(states):
            z = Path(path).parent.name
            Path(path).write_bytes(raw_)
            if closes_c(z) not in (old_c[z], new_c[z]):
                half_c.append((k, z, "read", closes_c(z)))
            bring_up(quiet, AC, SC)
            if but_the_generation(z, SC) != whole_c[z]:
                half_c.append((k, z, "brought up"))
    finally:
        globals()["_WRITE_TAKES"] = takes_c
    chk("...A WRITER THAT DIES ANYWHERE IN IT leaves no half file: at every write of it a reader gets the rows of before or of after, whole, and the next bring-up makes the file",
        len(states) >= 4 * len(zs) and all(old_c[z] != new_c[z] for z in zs) and half_c == [], (len(states), half_c))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
